"""Tests for LangGraph interrupt() + Checkpointer HITL remediation and audit logging."""
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_propose_disallowed_action_is_denied_and_audited(monkeypatch, tmp_path):
    audit_file = tmp_path / "audit.jsonl"
    monkeypatch.setenv("REMEDIATION_AUDIT_LOG", str(audit_file))

    resp = client.post("/remediation/propose", json={
        "action": "delete_secret",
        "cluster": "prod-cluster",
        "namespace": "default",
        "target": "payment-db-secret",
        "reason": "尝试删除 Secret",
        "requester": "oncall-alice",
    })
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "policy_denied"
    assert data["dry_run"] is True

    audit = client.get("/remediation/audit", params={"change_id": data["change_id"]}).json()
    assert len(audit) == 1
    assert audit[0]["event"] == "policy_denied"
    assert audit[0]["action"] == "delete_secret"


def test_hitl_interrupt_maker_checker_and_dry_run_approval(monkeypatch, tmp_path):
    audit_file = tmp_path / "audit.jsonl"
    monkeypatch.setenv("REMEDIATION_AUDIT_LOG", str(audit_file))

    # 1. Propose an allow-listed change -> pauses at LangGraph interrupt()
    prop = client.post("/remediation/propose", json={
        "action": "rollout_restart_deployment",
        "cluster": "prod-cluster",
        "namespace": "default",
        "target": "payment-api",
        "reason": "凭据更新后执行受控滚动重启验证",
        "requester": "oncall-alice",
        "ticket_id": "CHG-1001",
    })
    assert prop.status_code == 200
    pdata = prop.json()
    cid = pdata["change_id"]
    assert pdata["status"] == "pending_approval"
    assert pdata["dry_run"] is True
    assert "--dry-run=server" in pdata["dry_run_plan"]
    assert "rollout undo" in pdata["rollback_plan"]

    # 2. Maker-Checker enforcement: requester cannot approve own change
    self_approve = client.post(f"/remediation/{cid}/decision", json={
        "decision": "approved",
        "approver": "oncall-alice",
        "comment": "self approval attempt",
    })
    assert self_approve.status_code == 400
    assert "Maker-Checker" in self_approve.json()["detail"]

    # 3. Different approver approves -> resumes Checkpointer via Command(resume=...)
    approved = client.post(f"/remediation/{cid}/decision", json={
        "decision": "approved",
        "approver": "sre-lead-bob",
        "comment": "证据充分，批准 Dry-Run",
    })
    assert approved.status_code == 200
    adata = approved.json()
    assert adata["status"] == "executed_dry_run"
    assert adata["approver"] == "sre-lead-bob"
    assert adata["dry_run"] is True
    assert "DRY-RUN" in adata["message"]

    # 4. Audit trail records both approval_requested and executed_dry_run
    audit = client.get("/remediation/audit", params={"change_id": cid}).json()
    assert [e["event"] for e in audit] == ["approval_requested", "executed_dry_run"]
    assert audit[1]["approver"] == "sre-lead-bob"

    # 5. Re-deciding an already completed change returns 404
    again = client.post(f"/remediation/{cid}/decision", json={
        "decision": "rejected",
        "approver": "sre-lead-bob",
    })
    assert again.status_code == 404


def test_hitl_rejection_branch_is_audited(monkeypatch, tmp_path):
    audit_file = tmp_path / "audit.jsonl"
    monkeypatch.setenv("REMEDIATION_AUDIT_LOG", str(audit_file))

    prop = client.post("/remediation/propose", json={
        "action": "scale_deployment",
        "cluster": "prod-cluster",
        "namespace": "default",
        "target": "analytics-api",
        "reason": "CPU 节流期间申请临时扩容",
        "requester": "oncall-alice",
        "replicas": 4,
    }).json()
    cid = prop["change_id"]
    assert prop["status"] == "pending_approval"

    rej = client.post(f"/remediation/{cid}/decision", json={
        "decision": "rejected",
        "approver": "sre-lead-bob",
        "comment": "先排查热点查询，暂不扩容",
    })
    assert rej.status_code == 200
    rdata = rej.json()
    assert rdata["status"] == "rejected"
    assert "已拒绝" in rdata["message"]

    audit = client.get("/remediation/audit", params={"change_id": cid}).json()
    assert [e["event"] for e in audit] == ["approval_requested", "rejected"]


def test_all_hitl_evaluation_cases_pass(monkeypatch, tmp_path):
    import json
    from pathlib import Path
    from scripts.evaluate_hitl import CASES_FILE, run_hitl_case

    monkeypatch.setenv("REMEDIATION_AUDIT_LOG", str(tmp_path / "hitl_cases_audit.jsonl"))
    cases = json.loads(Path(CASES_FILE).read_text(encoding="utf-8"))
    assert len(cases) >= 5
    for case in cases:
        result = run_hitl_case(case)
        assert result["passed"] is True, f"HITL case failed: {result}"


def test_ui_and_endpoint_expose_hitl_cases():
    resp = client.get("/remediation/cases")
    assert resp.status_code == 200
    cases = resp.json()
    assert len(cases) == 5
    assert any(c["id"] == "hitl-restart-approved-001" for c in cases)

    home = client.get("/")
    assert home.status_code == 200
    assert "hitl-restart-approved-001" in home.text
    assert "hitl-delete-namespace-denied-001" in home.text
