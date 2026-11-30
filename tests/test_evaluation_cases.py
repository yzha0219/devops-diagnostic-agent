"""Offline consistency checks for evaluation/cases.json against demo fixtures."""
import json
from pathlib import Path

import pytest

from app.tools import LLM_TOOLS, execute_tool

CASES = json.loads((Path(__file__).resolve().parents[1] / "evaluation" / "cases.json").read_text(encoding="utf-8"))
TOOL_NAMES = {tool["function"]["name"] for tool in LLM_TOOLS}
REQUIRED_KEYS = {
    "id", "question", "cluster", "namespace", "pod_name", "max_steps", "expected_first_tool",
    "required_tools", "allowed_tools", "required_evidence_sources", "expected_findings",
    "min_recommendations",
}


def test_evaluation_set_has_at_least_20_unique_cases():
    ids = [case["id"] for case in CASES]
    assert len(ids) >= 20
    assert len(ids) == len(set(ids))


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_case_is_well_formed(case):
    assert REQUIRED_KEYS <= case.keys()
    assert set(case["required_tools"]) <= set(case["allowed_tools"]) <= TOOL_NAMES
    assert not set(case["required_tools"]) & set(case.get("forbidden_tools", []))
    assert set(case["required_evidence_sources"]) <= set(case["required_tools"])
    assert case["expected_first_tool"] in case["allowed_tools"]
    assert all(alternatives and all(isinstance(t, str) and t for t in alternatives)
               for alternatives in case["expected_findings"])


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_required_tools_return_data_from_demo_fixtures(case, monkeypatch):
    monkeypatch.setenv("DATA_SOURCE_MODE", "demo")
    base = {"cluster": case["cluster"], "namespace": case["namespace"], "pod_name": case["pod_name"]}
    status = execute_tool("get_pod_status", base)
    if case["id"] in {"unknown-pod-001", "wrong-namespace-001"}:
        assert status["found"] is False
        return
    assert status["found"] is True
    if "get_pod_logs" in case["required_tools"]:
        assert execute_tool("get_pod_logs", base)["found"] is True
    if "query_metrics" in case["required_tools"]:
        assert execute_tool("query_metrics", base)["found"] is True
