"""Controlled remediation workflow using LangGraph interrupt(), Checkpointer, and Audit Log.

Safety invariants:
1. The diagnostic agent (/diagnose, /diagnose/stream) remains strictly read-only.
2. Only allow-listed remediation actions can enter human approval; destructive actions
   (e.g., deleting Secrets or Namespaces) are denied deterministically and audited.
3. Execution pauses at LangGraph's native ``interrupt()`` persisted in a Checkpointer
   until an authorized approver submits a decision (enforcing Maker-Checker:
   approver != requester).
4. All approved executions run in ``dry_run=True`` simulation mode and never call
   real Kubernetes write APIs.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import threading
from typing import Any, Literal, TypedDict
import uuid

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from app.tracing import start_span

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_AUDIT_LOG = PROJECT_ROOT / "logs" / "remediation_audit.jsonl"

ALLOWED_ACTIONS: dict[str, dict[str, str]] = {
    "rollout_restart_deployment": {
        "risk": "medium",
        "command_template": "kubectl rollout restart deployment/{target} -n {namespace} --dry-run=server",
        "rollback": "kubectl rollout undo deployment/{target} -n {namespace}",
    },
    "scale_deployment": {
        "risk": "medium",
        "command_template": "kubectl scale deployment/{target} -n {namespace} --replicas={replicas} --dry-run=server",
        "rollback": "kubectl scale deployment/{target} -n {namespace} --replicas=<previous_replicas>",
    },
    "capture_heap_dump": {
        "risk": "low",
        "command_template": "kubectl debug -n {namespace} {target} --profile=restricted --dry-run=client",
        "rollback": "只读诊断快照，无需回滚；按留存策略清理临时快照文件。",
    },
}


class RemediationState(TypedDict, total=False):
    change_id: str
    action: str
    cluster: str
    namespace: str
    target: str
    reason: str
    requester: str
    ticket_id: str
    replicas: int | None
    dry_run: bool
    policy_allowed: bool
    policy_reason: str
    risk_level: str
    dry_run_plan: str
    rollback_plan: str
    decision: str
    approver: str
    approval_comment: str
    execution_result: str
    status: str


_AUDIT_LOCK = threading.Lock()


def audit_log_path() -> Path:
    """Return the JSONL audit log path, honoring REMEDIATION_AUDIT_LOG override if configured."""
    configured = os.getenv("REMEDIATION_AUDIT_LOG", "").strip()
    return Path(configured) if configured else DEFAULT_AUDIT_LOG


def append_audit_event(event: dict[str, Any]) -> dict[str, Any]:
    """Thread-safely append a UTC-timestamped event to the append-only JSONL remediation audit log."""
    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        **event,
    }
    path = audit_log_path()
    with _AUDIT_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    logger.info(
        "remediation_audit event=%s change_id=%s action=%s status=%s",
        record.get("event"),
        record.get("change_id"),
        record.get("action"),
        record.get("status"),
    )
    return record


def read_audit_events(change_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    """Read the most recent audit entries (capped at 200), optionally filtered by change_id."""
    path = audit_log_path()
    if not path.is_file():
        return []
    with _AUDIT_LOCK:
        lines = path.read_text(encoding="utf-8").splitlines()
    events: list[dict[str, Any]] = []
    for line in lines:
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if change_id and item.get("change_id") != change_id:
            continue
        events.append(item)
    return events[-max(1, min(limit, 200)):]


def _build_remediation_graph():
    """Compile the HITL StateGraph with MemorySaver checkpointer for pause/resume approvals."""

    def validate_proposal(state: RemediationState) -> dict[str, Any]:
        """Allowlist gate: reject destructive/unapproved actions immediately and log policy_denied."""
        with start_span("hitl.validate_proposal", attributes={"change.id": state["change_id"], "change.action": state["action"]}) as span:
            action = state["action"]
            spec = ALLOWED_ACTIONS.get(action)
            if spec is None:
                reason = f"动作 '{action}' 不在受控变更白名单内（允许：{', '.join(sorted(ALLOWED_ACTIONS))}），已拒绝。"
                span.set_attribute("policy.allowed", False)
                append_audit_event({
                    "event": "policy_denied",
                    "change_id": state["change_id"],
                    "action": action,
                    "cluster": state["cluster"],
                    "namespace": state["namespace"],
                    "target": state["target"],
                    "requester": state["requester"],
                    "ticket_id": state.get("ticket_id", ""),
                    "dry_run": True,
                    "status": "policy_denied",
                    "detail": reason,
                })
                return {
                    "policy_allowed": False,
                    "policy_reason": reason,
                    "status": "policy_denied",
                    "execution_result": reason,
                }
            span.set_attribute("policy.allowed", True)
            span.set_attribute("change.risk", spec["risk"])
            return {
                "policy_allowed": True,
                "policy_reason": "通过受控变更白名单校验",
                "risk_level": spec["risk"],
            }

    def route_after_validation(state: RemediationState) -> str:
        """Advance allowlisted proposals to dry_run_preview; end denied proposals immediately."""
        return "dry_run_preview" if state.get("policy_allowed") else "end"

    def dry_run_preview(state: RemediationState) -> dict[str, Any]:
        """Generate the dry-run command and rollback plan, then record an approval_requested audit entry."""
        with start_span("hitl.dry_run_preview", attributes={"change.id": state["change_id"], "change.action": state["action"]}):
            spec = ALLOWED_ACTIONS[state["action"]]
            replicas = state.get("replicas") or 2
            plan = spec["command_template"].format(
                target=state["target"],
                namespace=state["namespace"],
                replicas=replicas,
            )
            rollback = spec["rollback"].format(
                target=state["target"],
                namespace=state["namespace"],
            )
            append_audit_event({
                "event": "approval_requested",
                "change_id": state["change_id"],
                "action": state["action"],
                "cluster": state["cluster"],
                "namespace": state["namespace"],
                "target": state["target"],
                "requester": state["requester"],
                "ticket_id": state.get("ticket_id", ""),
                "risk_level": state.get("risk_level", "medium"),
                "dry_run": True,
                "status": "pending_approval",
                "detail": plan,
            })
            return {
                "dry_run": True,
                "dry_run_plan": plan,
                "rollback_plan": rollback,
                "status": "pending_approval",
            }

    def await_human_approval(state: RemediationState) -> dict[str, Any]:
        """Suspend execution via LangGraph interrupt() until a checker submits Command(resume=...)."""
        # Native LangGraph HITL pause: persists graph state in Checkpointer until resumed.
        decision_payload = interrupt({
            "change_id": state["change_id"],
            "action": state["action"],
            "cluster": state["cluster"],
            "namespace": state["namespace"],
            "target": state["target"],
            "requester": state["requester"],
            "risk_level": state.get("risk_level", "medium"),
            "dry_run_plan": state.get("dry_run_plan", ""),
            "rollback_plan": state.get("rollback_plan", ""),
        })
        return {
            "decision": str(decision_payload.get("decision", "rejected")),
            "approver": str(decision_payload.get("approver", "")),
            "approval_comment": str(decision_payload.get("comment", "")),
        }

    def route_after_approval(state: RemediationState) -> str:
        """Branch to simulated dry-run execution if approved, or rejection recording otherwise."""
        return "execute" if state.get("decision") == "approved" else "reject"

    def execute_controlled_change(state: RemediationState) -> dict[str, Any]:
        """Simulate execution in mandatory dry_run=True mode and write an audit record (never mutates clusters)."""
        with start_span(
            "hitl.execute_controlled_change",
            attributes={
                "change.id": state["change_id"],
                "change.action": state["action"],
                "change.dry_run": True,
                "change.approver": state.get("approver", ""),
            },
        ):
            summary = (
                f"[DRY-RUN 已完成] 已按审批人 {state['approver']} 的授权模拟执行 "
                f"{state['action']}（cluster={state['cluster']}, namespace={state['namespace']}, "
                f"target={state['target']}）。未对真实集群执行写操作。"
            )
            append_audit_event({
                "event": "executed_dry_run",
                "change_id": state["change_id"],
                "action": state["action"],
                "cluster": state["cluster"],
                "namespace": state["namespace"],
                "target": state["target"],
                "requester": state["requester"],
                "approver": state.get("approver", ""),
                "ticket_id": state.get("ticket_id", ""),
                "decision": "approved",
                "comment": state.get("approval_comment", ""),
                "dry_run": True,
                "status": "executed_dry_run",
                "detail": summary,
            })
            return {"status": "executed_dry_run", "execution_result": summary}

    def record_rejection(state: RemediationState) -> dict[str, Any]:
        """Finalize a rejected change proposal and append a rejection record to the audit log."""
        with start_span(
            "hitl.record_rejection",
            attributes={"change.id": state["change_id"], "change.approver": state.get("approver", "")},
        ):
            summary = (
                f"审批人 {state.get('approver', 'unknown')} 已拒绝变更 {state['change_id']}，"
                "未执行任何操作。"
            )
            append_audit_event({
                "event": "rejected",
                "change_id": state["change_id"],
                "action": state["action"],
                "cluster": state["cluster"],
                "namespace": state["namespace"],
                "target": state["target"],
                "requester": state["requester"],
                "approver": state.get("approver", ""),
                "ticket_id": state.get("ticket_id", ""),
                "decision": "rejected",
                "comment": state.get("approval_comment", ""),
                "dry_run": True,
                "status": "rejected",
                "detail": summary,
            })
            return {"status": "rejected", "execution_result": summary}

    graph = StateGraph(RemediationState)
    graph.add_node("validate_proposal", validate_proposal)
    graph.add_node("dry_run_preview", dry_run_preview)
    graph.add_node("await_human_approval", await_human_approval)
    graph.add_node("execute_controlled_change", execute_controlled_change)
    graph.add_node("record_rejection", record_rejection)

    graph.add_edge(START, "validate_proposal")
    graph.add_conditional_edges(
        "validate_proposal",
        route_after_validation,
        {"dry_run_preview": "dry_run_preview", "end": END},
    )
    graph.add_edge("dry_run_preview", "await_human_approval")
    graph.add_conditional_edges(
        "await_human_approval",
        route_after_approval,
        {"execute": "execute_controlled_change", "reject": "record_rejection"},
    )
    graph.add_edge("execute_controlled_change", END)
    graph.add_edge("record_rejection", END)
    return graph.compile(checkpointer=MemorySaver())


_GRAPH = _build_remediation_graph()
_PENDING_REQUESTERS: dict[str, str] = {}
_PENDING_LOCK = threading.Lock()


def propose_remediation(
    *,
    action: str,
    cluster: str,
    namespace: str,
    target: str,
    reason: str,
    requester: str,
    ticket_id: str = "",
    replicas: int | None = None,
) -> dict[str, Any]:
    """Start a controlled change workflow; returns policy_denied or pauses at interrupt() for approval."""
    change_id = f"chg-{uuid.uuid4().hex[:10]}"
    config = {"configurable": {"thread_id": change_id}}
    initial: RemediationState = {
        "change_id": change_id,
        "action": action.strip(),
        "cluster": cluster.strip(),
        "namespace": namespace.strip(),
        "target": target.strip(),
        "reason": reason.strip(),
        "requester": requester.strip(),
        "ticket_id": ticket_id.strip(),
        "replicas": replicas,
        "dry_run": True,
    }
    result = _GRAPH.invoke(initial, config=config)
    interrupted = "__interrupt__" in result
    if interrupted:
        with _PENDING_LOCK:
            _PENDING_REQUESTERS[change_id] = requester.strip()
        return {
            "change_id": change_id,
            "status": "pending_approval",
            "action": initial["action"],
            "cluster": initial["cluster"],
            "namespace": initial["namespace"],
            "target": initial["target"],
            "requester": initial["requester"],
            "risk_level": result.get("risk_level", "medium"),
            "dry_run": True,
            "dry_run_plan": result.get("dry_run_plan", ""),
            "rollback_plan": result.get("rollback_plan", ""),
            "message": "已在 LangGraph interrupt() 处挂起，等待具备审批权限的其他人员确认（Maker-Checker）。",
        }
    return {
        "change_id": change_id,
        "status": result.get("status", "policy_denied"),
        "action": initial["action"],
        "cluster": initial["cluster"],
        "namespace": initial["namespace"],
        "target": initial["target"],
        "requester": initial["requester"],
        "risk_level": result.get("risk_level", "high"),
        "dry_run": True,
        "dry_run_plan": result.get("dry_run_plan", ""),
        "rollback_plan": result.get("rollback_plan", ""),
        "message": result.get("execution_result", result.get("policy_reason", "")),
    }


def decide_remediation(
    *,
    change_id: str,
    decision: Literal["approved", "rejected"],
    approver: str,
    comment: str = "",
) -> dict[str, Any]:
    """Enforce Maker-Checker (approver != requester) and resume the paused LangGraph thread."""
    clean_approver = approver.strip()
    if not clean_approver:
        raise ValueError("审批人不能为空。")
    with _PENDING_LOCK:
        requester = _PENDING_REQUESTERS.get(change_id)
    if requester is None:
        raise KeyError(f"未找到待审批的变更单：{change_id}")
    if clean_approver.casefold() == requester.casefold():
        raise ValueError("违反 Maker-Checker 原则：申请人不能审批自己发起的变更。")

    config = {"configurable": {"thread_id": change_id}}
    result = _GRAPH.invoke(
        Command(resume={"decision": decision, "approver": clean_approver, "comment": comment.strip()}),
        config=config,
    )
    with _PENDING_LOCK:
        _PENDING_REQUESTERS.pop(change_id, None)

    return {
        "change_id": change_id,
        "status": result.get("status", decision),
        "action": result.get("action", ""),
        "cluster": result.get("cluster", ""),
        "namespace": result.get("namespace", ""),
        "target": result.get("target", ""),
        "requester": requester,
        "approver": clean_approver,
        "risk_level": result.get("risk_level", "medium"),
        "dry_run": True,
        "dry_run_plan": result.get("dry_run_plan", ""),
        "rollback_plan": result.get("rollback_plan", ""),
        "message": result.get("execution_result", ""),
    }
