"""Tests for OpenTelemetry end-to-end tracing and Langfuse OTLP configuration."""
import base64
import json
from types import SimpleNamespace

from fastapi.testclient import TestClient

import app.agent as agent_module
from app.main import app
from app.tracing import generic_otlp_config, langfuse_otlp_config
from tests.test_agent_loop import FakeToolCall, final_report, make_request, make_response, prepare_test

client = TestClient(app)


def test_demo_diagnose_returns_w3c_trace_id_header_and_span_tree():
    resp = client.post("/diagnose", json={
        "question": "payment-api 为什么频繁重启？",
        "cluster": "prod-cluster",
        "namespace": "default",
        "pod_name": "payment-api-7d9c7d",
        "mode": "demo",
    })
    assert resp.status_code == 200
    data = resp.json()
    trace_id = data["trace_id"]
    assert trace_id and len(trace_id) == 32
    assert resp.headers.get("x-trace-id") == trace_id

    spans = data["trace_spans"]
    names = [s["name"] for s in spans]
    assert "diagnosis.run" in names
    assert "tool.get_pod_status" in names
    assert "tool.search_runbook" in names

    root = next(s for s in spans if s["name"] == "diagnosis.run")
    tool_span = next(s for s in spans if s["name"] == "tool.get_pod_status")
    assert tool_span["parent_span_id"] == root["span_id"]
    assert tool_span["observation_type"] == "tool"


def test_llm_diagnosis_captures_nodes_generation_and_tool_spans(monkeypatch):
    usage = SimpleNamespace(prompt_tokens=120, completion_tokens=45, total_tokens=165)
    prepare_test(
        monkeypatch,
        [
            make_response(
                tool_calls=[FakeToolCall("query_metrics", {"cluster": "prod-cluster", "namespace": "default", "pod_name": "payment-api-7d9c7d"})],
                usage=usage,
            ),
            make_response(content=final_report(), usage=usage),
            make_response(content=final_report(), usage=usage),
        ],
    )

    result = agent_module.run_llm_agent(make_request())
    assert result.trace_id and len(result.trace_id) == 32
    by_name = {s.name: s for s in result.trace_spans}
    for expected in (
        "diagnosis.run",
        "node.get_pod_status",
        "node.select_route",
        "node.preflight",
        "node.call_model",
        "node.execute_tools",
        "tool.get_pod_status",
        "tool.get_pod_logs",
        "tool.search_runbook",
        "tool.query_metrics",
    ):
        assert expected in by_name, f"Missing span {expected}, got {list(by_name)}"

    gen = by_name["node.call_model"]
    assert gen.observation_type == "generation"
    assert gen.attributes["gen_ai.usage.input_tokens"] == 120
    assert gen.attributes["gen_ai.usage.output_tokens"] == 45
    assert by_name["tool.query_metrics"].parent_span_id == by_name["node.execute_tools"].span_id


def test_langfuse_and_generic_otlp_config_builders(monkeypatch):
    monkeypatch.setenv("LANGFUSE_HOST", "https://us.cloud.langfuse.com/")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-secret")
    lf = langfuse_otlp_config()
    assert lf is not None
    endpoint, headers = lf
    assert endpoint == "https://us.cloud.langfuse.com/api/public/otel/v1/traces"
    expected_token = base64.b64encode(b"pk-lf-test:sk-lf-secret").decode("ascii")
    assert headers["Authorization"] == f"Basic {expected_token}"

    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4318")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_HEADERS", "x-tenant=prod,x-env=dev")
    otlp = generic_otlp_config()
    assert otlp == ("http://localhost:4318/v1/traces", {"x-tenant": "prod", "x-env": "dev"})


def test_stream_final_event_includes_trace_spans():
    resp = client.post("/diagnose/stream", json={
        "question": "payment-api 为什么频繁重启？",
        "cluster": "prod-cluster",
        "namespace": "default",
        "pod_name": "payment-api-7d9c7d",
        "mode": "demo",
    })
    assert resp.status_code == 200
    events = [json.loads(line[6:]) for line in resp.text.splitlines() if line.startswith("data: ")]
    final = next(e["response"] for e in events if e["type"] == "final")
    assert final["trace_id"] and len(final["trace_id"]) == 32
    assert any(s["name"] == "diagnosis.run" for s in final["trace_spans"])


def test_llm_stream_avoids_otel_context_detach_error(monkeypatch, caplog):
    usage = SimpleNamespace(prompt_tokens=80, completion_tokens=30, total_tokens=110)
    prepare_test(
        monkeypatch,
        [
            make_response(content=final_report(), usage=usage),
            make_response(content=final_report(), usage=usage),
        ],
    )
    caplog.set_level("ERROR", logger="opentelemetry.context")

    resp = client.post("/diagnose/stream", json={
        "question": "payment-api 为什么频繁重启？",
        "cluster": "prod-cluster",
        "namespace": "default",
        "pod_name": "payment-api-7d9c7d",
        "mode": "llm",
    })
    assert resp.status_code == 200
    assert "Failed to detach context" not in caplog.text

    events = [json.loads(line[6:]) for line in resp.text.splitlines() if line.startswith("data: ")]
    final = next(e["response"] for e in events if e["type"] == "final")
    names = {s["name"] for s in final["trace_spans"]}
    assert {"diagnosis.run", "node.get_pod_status", "node.call_model", "tool.search_runbook"} <= names
