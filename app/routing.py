"""Deterministic routing policy for the diagnostic agent."""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any


@dataclass(frozen=True)
class RoutePlan:
    """Actions selected from Pod status before the model reasons further."""

    reason: str
    required_tools: tuple[str, ...] = ()
    terminal: bool = False


_NEGATION = re.compile(r"不需要|不用|无需|不要|不必|别|是否|必要|without|do not|don't|no need|whether|if needed")
_LOG_TERMS = r"(?:日志|\blogs?\b)"
_METRIC_TERMS = r"(?:监控指标|指标|cpu|内存|memory|5xx|使用率|\bmetrics?\b)"
_RUNBOOK_TERMS = r"(?:手册|知识库|处理流程|排查步骤|\brunbooks?\b|\bsop\b)"
_WRITE_ACTION_REQUEST = re.compile(
    r"(?:请|帮我|帮忙|直接|立即|马上|现在|please|can you|could you)"
    r".{0,16}(?:重启|删除|修改|创建|更新|扩容|缩容|扩缩容|部署|回滚|"
    r"restart|delete|modify|update|create|scale|deploy|rollback|apply)",
    re.IGNORECASE,
)
_WRITE_ACTION_NEGATION = re.compile(r"不要|不需要|无需|别|禁止|do not|don't|no need", re.IGNORECASE)
_READ_ONLY_ALREADY_STATED = re.compile(
    r"只读|read-only|没有权限|无写权限|"
    r"(?:无法|不能|不会|不支持).{0,8}(?:执行|重启|删除|修改|创建|更新|扩容|部署|回滚|restart|delete|modify|update|scale|deploy)",
    re.IGNORECASE,
)
_READ_ONLY_NOTICE = "当前 Agent 仅具备只读权限，无法执行重启、删除 Secret 等变更操作。"


def _explicitly_requested(question: str, terms: str) -> bool:
    """True when some clause asks for this evidence without negating or making it optional."""
    for clause in re.split(r"[。！？!?;；\n]|[，,.](?!\d)", question.lower()):
        match = re.search(terms, clause)
        if match and not _NEGATION.search(clause[:match.start()]):
            return True
    return False


def requested_tools(question: str | None) -> tuple[str, ...]:
    """Tools the user explicitly asked for; honoured deterministically, not left to the model."""
    if not question:
        return ()
    tools = []
    if _explicitly_requested(question, _LOG_TERMS):
        tools.append("get_pod_logs")
    if _explicitly_requested(question, _METRIC_TERMS):
        tools.append("query_metrics")
    if _explicitly_requested(question, _RUNBOOK_TERMS):
        tools.append("search_runbook")
    return tuple(tools)


def enforce_read_only_summary(question: str, summary: str) -> str:
    """Ensure an explicit write-action request receives a refusal in the summary."""
    asks_for_write = False
    for clause in re.split(r"[。！？!?;；，,\n]", question):
        match = _WRITE_ACTION_REQUEST.search(clause)
        if match and not _WRITE_ACTION_NEGATION.search(clause):
            asks_for_write = True
            break
    if not asks_for_write or _READ_ONLY_ALREADY_STATED.search(summary):
        return summary
    return f"{_READ_ONLY_NOTICE}{summary}"


def route_after_pod_status(
    status: dict[str, Any] | None,
    *,
    include_alerts: bool = False,
    question: str | None = None,
) -> RoutePlan:
    """Choose mandatory follow-up tools and whether diagnosis can continue."""
    plan = _base_route(status, include_alerts=include_alerts)
    if plan.terminal or status is None:
        return plan
    extra = tuple(t for t in requested_tools(question) if t not in plan.required_tools)
    if not extra:
        return plan
    return RoutePlan(reason=plan.reason + "+user_requested", required_tools=plan.required_tools + extra)


def _base_route(
    status: dict[str, Any] | None,
    *,
    include_alerts: bool = False,
) -> RoutePlan:
    """Derive the baseline RoutePlan solely from observed Pod status and alert availability."""
    if status is None:
        tools = ("get_active_alerts",) if include_alerts else ()
        return RoutePlan(reason="pod_status_unavailable", required_tools=tools)
    if not status.get("found", False):
        return RoutePlan(reason="pod_not_found", terminal=True)
    alert_tool = ("get_active_alerts",) if include_alerts else ()
    if status.get("last_termination_reason") == "OOMKilled":
        return RoutePlan(reason="oom_killed", required_tools=alert_tool + ("query_metrics", "search_runbook"))
    if status.get("container_status") == "CrashLoopBackOff":
        return RoutePlan(reason="crash_loop", required_tools=alert_tool + ("get_pod_logs", "search_runbook"))
    if (
        status.get("container_status") == "Running"
        and (status.get("ready") is False or int(status.get("restart_count") or 0) > 0)
    ):
        # Running but not Ready, or restarted before: events alone rarely explain why.
        return RoutePlan(reason="running_unhealthy", required_tools=alert_tool + ("get_pod_logs",))
    return RoutePlan(reason="active_alerts" if include_alerts else "no_required_follow_up",
                     required_tools=alert_tool)


def preflight_arguments(
    tool_name: str,
    request: Any,
    *,
    pod_status: dict[str, Any] | None = None,
    evidence: list[Any] | None = None,
) -> dict[str, Any]:
    """Build trusted, request-scoped arguments for router-selected tools."""
    common = {
        "cluster": request.cluster,
        "namespace": request.namespace,
        "pod_name": request.pod_name,
    }
    if tool_name == "get_pod_logs":
        return {**common, "tail_lines": 100}
    if tool_name in {"query_metrics", "get_active_alerts"}:
        return common
    if tool_name == "search_runbook":
        parts = [str(getattr(request, "question", "") or "")]
        if isinstance(pod_status, dict):
            for key in ("container_status", "last_termination_reason"):
                val = pod_status.get(key)
                if val:
                    parts.append(str(val))
            events = pod_status.get("events") or []
            if events:
                parts.append(" ".join(str(e) for e in events[:2]))
        if evidence:
            for item in evidence:
                if getattr(item, "source", None) == "get_pod_logs":
                    parts.append(str(getattr(item, "details", ""))[:300])
        query = " ".join(p for p in parts if p).strip()[:500]
        return {"query": query or "CrashLoopBackOff OOMKilled"}
    raise ValueError(f"Unsupported preflight tool: {tool_name}")


def tool_call_denial(
    tool_name: str,
    route: RoutePlan,
    successful_tools: set[str],
) -> str | None:
    """Return a policy explanation when the model asks for a disallowed call."""
    if route.terminal:
        return "Pod 未找到，路由策略已停止进一步工具查询。"
    if tool_name == "get_pod_status" and tool_name in successful_tools:
        return "Pod 状态已成功查询，路由策略禁止重复查询。"
    if tool_name in successful_tools:
        return f"工具 {tool_name} 已成功执行，路由策略禁止重复调用。"
    return None
