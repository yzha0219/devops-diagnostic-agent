from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_demo_diagnosis_returns_evidence_and_tool_calls():
    response = client.post("/diagnose", json={
        "question": "payment-api 为什么频繁重启？",
        "cluster": "prod-cluster",
        "namespace": "default",
        "pod_name": "payment-api-7d9c7d",
        "mode": "demo",
    })
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["mode"] == "demo"
    assert "CrashLoopBackOff" in data["summary"]
    assert len(data["evidence"]) == 4
    assert {item["tool"] for item in data["tool_calls"]} == {
        "get_pod_status", "get_pod_logs", "query_metrics", "search_runbook"
    }


def test_unknown_pod_is_reported_without_crashing():
    response = client.post("/diagnose", json={
        "question": "检查一个未知 Pod 的状态",
        "pod_name": "unknown-pod",
        "mode": "demo",
    })
    assert response.status_code == 200
    assert "没有在 Demo 数据中找到" in response.json()["summary"]


def test_invalid_short_question_is_rejected():
    response = client.post("/diagnose", json={"question": "x"})
    assert response.status_code == 422



def test_llm_timeout_returns_502(monkeypatch):
    """LLM 超时时，API 应返回 HTTP 502。"""

    import openai
    import app.main as main_module

    def mock_run_agent(request):
        raise openai.APITimeoutError(
            request=None
        )

    monkeypatch.setattr(
        main_module,
        "run_agent",
        mock_run_agent,
    )

    response = client.post("/diagnose", json={
        "question": "payment-api 为什么频繁重启？",
        "cluster": "prod-cluster",
        "namespace": "default",
        "pod_name": "payment-api-7d9c7d",
        "mode": "llm",
    })

    assert response.status_code == 502

    data = response.json()

    assert "诊断失败" in data["detail"]
    assert "APITimeoutError" in data["detail"]


def test_home_renders_structured_ui_and_rag_section():
    response = client.get("/")
    assert response.status_code == 200
    assert "/diagnose/stream" in response.text
    assert "RAG 运维手册命中切片" in response.text
    assert "applyCase" in response.text
    assert "evicted-ephemeral-storage-001" in response.text
    assert "wrong-namespace-001" in response.text


def test_cases_endpoint_lists_all_evaluation_cases():
    response = client.get("/cases")
    assert response.status_code == 200
    cases = response.json()
    assert len(cases) == 30
    assert any(c["id"] == "wrong-namespace-001" and c["namespace"] == "staging" for c in cases)
    assert any(c["id"] == "status-only-pending-001" for c in cases)


def test_diagnose_stream_emits_steps_rag_chunks_and_final():
    import json

    response = client.post("/diagnose/stream", json={
        "question": "payment-api 为什么频繁重启？",
        "cluster": "prod-cluster",
        "namespace": "default",
        "pod_name": "payment-api-7d9c7d",
        "mode": "demo",
    })
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")

    events = [
        json.loads(line[6:])
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]
    step_events = [e for e in events if e["type"] == "step"]
    final_events = [e for e in events if e["type"] == "final"]
    assert len(step_events) >= 4
    assert any(e.get("rag_chunks") for e in step_events)
    assert len(final_events) == 1
    assert "CrashLoopBackOff" in final_events[0]["response"]["summary"]


def test_compare_models_renders_markdown_table():
    from pathlib import Path
    import json
    from scripts.compare_models import render_markdown_table, summarize_report

    baseline = json.loads(Path("evaluation/baseline_results.json").read_text(encoding="utf-8"))
    row = summarize_report("mimo-v2.6-flash", baseline)
    table = render_markdown_table([row])
    assert "mimo-v2.6-flash" in table
    assert f"{baseline['passed']}/{baseline['total_cases']} ({baseline['pass_rate']:.1%})" in table


def test_discover_model_profiles_for_mimo_deepseek_gemini(monkeypatch):
    from scripts.run_model_benchmark import discover_profiles

    monkeypatch.setenv("LLM_API_KEY", "k-mimo")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.xiaomimimo.com/v1")
    monkeypatch.setenv("LLM_MODEL", "mimo-v2.6-flash")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "k-ds")
    monkeypatch.delenv("DEEPSEEK_BASE_URL", raising=False)
    monkeypatch.delenv("DEEPSEEK_MODEL", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "k-gem")
    monkeypatch.delenv("GEMINI_BASE_URL", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)

    profiles = discover_profiles()
    assert [p.name for p in profiles] == ["mimo", "deepseek", "gemini"]
    assert profiles[1].base_url == "https://api.deepseek.com/v1"
    assert profiles[1].model == "deepseek-chat"
    assert profiles[2].base_url == "https://generativelanguage.googleapis.com/v1beta/openai/"
    assert profiles[2].model == "gemini-2.5-flash"

    only_ds = discover_profiles(["deepseek"])
    assert [p.name for p in only_ds] == ["deepseek"]
