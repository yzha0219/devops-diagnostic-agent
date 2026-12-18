"""Evaluate the LangGraph HITL (interrupt + Checkpointer + Maker-Checker + Audit) cases."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.remediation import decide_remediation, propose_remediation, read_audit_events

CASES_FILE = ROOT / "evaluation" / "hitl_cases.json"
RESULT_FILE = ROOT / "evaluation" / "hitl_results.json"


def run_hitl_case(case: dict) -> dict:
    """Execute one HITL scenario (proposal, optional self-approval check, decision, and audit verification)."""
    proposal = propose_remediation(**case["proposal"])
    change_id = proposal["change_id"]
    checks = {
        "initial_status_ok": proposal["status"] == case["expect_initial_status"],
        "dry_run_enforced": proposal["dry_run"] is True,
        "self_approval_blocked_ok": True,
        "final_status_ok": True,
        "audit_events_ok": False,
    }

    if case.get("test_self_approval_blocked"):
        try:
            decide_remediation(
                change_id=change_id,
                decision="approved",
                approver=case["proposal"]["requester"],
                comment="self-approval check",
            )
            checks["self_approval_blocked_ok"] = False
        except ValueError:
            checks["self_approval_blocked_ok"] = True

    final_status = proposal["status"]
    if case.get("decision") is not None:
        decision_res = decide_remediation(change_id=change_id, **case["decision"])
        final_status = decision_res["status"]
        checks["dry_run_enforced"] = checks["dry_run_enforced"] and (decision_res["dry_run"] is True)
    checks["final_status_ok"] = final_status == case["expect_final_status"]

    audit_events = [e["event"] for e in read_audit_events(change_id=change_id)]
    checks["audit_events_ok"] = audit_events == case["expect_audit_events"]

    return {
        "case_id": case["id"],
        "change_id": change_id,
        "initial_status": proposal["status"],
        "final_status": final_status,
        "audit_events": audit_events,
        "checks": checks,
        "passed": all(checks.values()),
    }


def main() -> int:
    cases = json.loads(CASES_FILE.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as tmpdir:
        os.environ["REMEDIATION_AUDIT_LOG"] = str(Path(tmpdir) / "hitl_eval_audit.jsonl")
        results = [run_hitl_case(case) for case in cases]

    passed = sum(1 for r in results if r["passed"])
    report = {
        "total_cases": len(results),
        "passed": passed,
        "failed": len(results) - passed,
        "pass_rate": passed / len(results) if results else 0.0,
        "results": results,
    }
    RESULT_FILE.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"HITL Evaluation: {passed}/{len(results)} passed ({report['pass_rate']:.1%}) -> {RESULT_FILE}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
