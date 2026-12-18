from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import app.main as main_module
from app.main import app
from app.schemas import DiagnosisResponse
from app.security import rate_limiter

client = TestClient(app)


@pytest.fixture(autouse=True)
def _reset_security_state(monkeypatch):
    rate_limiter.reset()
    monkeypatch.delenv("LLM_DEMO_PASSCODE", raising=False)
    monkeypatch.setenv("LLM_RATE_LIMIT_EXEMPT_LOCAL", "false")
    monkeypatch.setenv("LLM_RATE_LIMIT_PER_MINUTE", "6")
    monkeypatch.setenv("LLM_RATE_LIMIT_PER_DAY", "30")
    monkeypatch.setenv("LLM_GLOBAL_DAILY_LIMIT", "200")
    monkeypatch.setenv("LLM_MAX_CONCURRENCY", "4")
    monkeypatch.setenv("TRUST_PROXY_HEADERS", "false")
    monkeypatch.setenv("PUBLIC_DEMO_MODE", "false")
    monkeypatch.setenv("REMEDIATION_RATE_LIMIT_PER_MINUTE", "20")
    yield
    rate_limiter.reset()


def _mock_llm_response(request) -> DiagnosisResponse:
    return DiagnosisResponse(
        mode="llm",
        question=request.question,
        summary="mocked llm summary",
        probable_causes=["mocked cause"],
        recommendations=["mocked rec 1", "mocked rec 2"],
    )


def _mock_llm_stream(request):
    yield {"type": "step", "node": "start", "detail": "mocked", "tools": [], "rag_chunks": []}
    yield {"type": "final", "response": _mock_llm_response(request).model_dump()}


LLM_PAYLOAD = {
    "question": "payment-api 为什么频繁重启？",
    "cluster": "prod-cluster",
    "namespace": "default",
    "pod_name": "payment-api-7d9c7d",
    "mode": "llm",
}

DEMO_PAYLOAD = {**LLM_PAYLOAD, "mode": "demo"}


def test_passcode_unset_keeps_local_dev_frictionless(monkeypatch):
    monkeypatch.setattr(main_module, "run_agent", _mock_llm_response)
    resp = client.post("/diagnose", json=LLM_PAYLOAD)
    assert resp.status_code == 200
    assert resp.headers["X-RateLimit-Limit"] == "6"
    assert resp.headers["X-RateLimit-Remaining"] == "5"

    home = client.get("/")
    assert "const PASSCODE_REQUIRED = false;" in home.text


def test_passcode_protects_llm_on_both_endpoints_while_demo_stays_open(monkeypatch):
    monkeypatch.setenv("LLM_DEMO_PASSCODE", "s3cr3t-demo-2026")
    monkeypatch.setattr(main_module, "run_agent", _mock_llm_response)
    monkeypatch.setattr(main_module, "run_agent_stream", _mock_llm_stream)

    # Demo mode stays open without passcode
    assert client.post("/diagnose", json=DEMO_PAYLOAD).status_code == 200
    assert client.post("/diagnose/stream", json=DEMO_PAYLOAD).status_code == 200

    # LLM mode rejects missing or wrong passcode with 401
    r1 = client.post("/diagnose", json=LLM_PAYLOAD)
    assert r1.status_code == 401
    assert r1.headers.get("WWW-Authenticate") == "Bearer"

    r2 = client.post("/diagnose/stream", json=LLM_PAYLOAD, headers={"X-Demo-Passcode": "wrong"})
    assert r2.status_code == 401

    # Valid X-Demo-Passcode and Authorization Bearer both pass
    r3 = client.post("/diagnose", json=LLM_PAYLOAD, headers={"X-Demo-Passcode": "s3cr3t-demo-2026"})
    assert r3.status_code == 200

    r4 = client.post(
        "/diagnose/stream",
        json=LLM_PAYLOAD,
        headers={"Authorization": "Bearer s3cr3t-demo-2026"},
    )
    assert r4.status_code == 200
    assert '"type": "final"' in r4.text

    home = client.get("/")
    assert "const PASSCODE_REQUIRED = true;" in home.text


def test_per_ip_rate_limit_blocks_excess_llm_and_keeps_demo_open(monkeypatch):
    monkeypatch.setenv("LLM_RATE_LIMIT_PER_MINUTE", "2")
    monkeypatch.setattr(main_module, "run_agent", _mock_llm_response)
    monkeypatch.setattr(main_module, "run_agent_stream", _mock_llm_stream)

    r1 = client.post("/diagnose", json=LLM_PAYLOAD)
    assert r1.status_code == 200
    assert r1.headers["X-RateLimit-Remaining"] == "1"

    r2 = client.post("/diagnose/stream", json=LLM_PAYLOAD)
    assert r2.status_code == 200
    assert r2.headers["X-RateLimit-Remaining"] == "0"

    r3 = client.post("/diagnose", json=LLM_PAYLOAD)
    assert r3.status_code == 429
    assert int(r3.headers["Retry-After"]) >= 1

    r4 = client.post("/diagnose/stream", json=LLM_PAYLOAD)
    assert r4.status_code == 429

    # Demo mode is still unaffected
    assert client.post("/diagnose", json=DEMO_PAYLOAD).status_code == 200


def test_spoofed_xff_cannot_bypass_rate_limit_unless_proxy_trusted(monkeypatch):
    monkeypatch.setenv("LLM_RATE_LIMIT_PER_MINUTE", "1")
    monkeypatch.setattr(main_module, "run_agent", _mock_llm_response)

    # TRUST_PROXY_HEADERS=false (default): changing X-Forwarded-For does NOT bypass
    assert client.post("/diagnose", json=LLM_PAYLOAD, headers={"X-Forwarded-For": "1.1.1.1"}).status_code == 200
    assert client.post("/diagnose", json=LLM_PAYLOAD, headers={"X-Forwarded-For": "2.2.2.2"}).status_code == 429

    # TRUST_PROXY_HEADERS=true: distinct client IPs get separate buckets, bounded by global daily limit
    rate_limiter.reset()
    monkeypatch.setenv("TRUST_PROXY_HEADERS", "true")
    monkeypatch.setenv("LLM_GLOBAL_DAILY_LIMIT", "2")
    assert client.post("/diagnose", json=LLM_PAYLOAD, headers={"X-Forwarded-For": "1.1.1.1"}).status_code == 200
    assert client.post("/diagnose", json=LLM_PAYLOAD, headers={"CF-Connecting-IP": "2.2.2.2"}).status_code == 200
    # 3rd distinct IP hits global daily circuit breaker
    r_global = client.post("/diagnose", json=LLM_PAYLOAD, headers={"X-Forwarded-For": "3.3.3.3"})
    assert r_global.status_code == 429
    assert "今日全站" in r_global.json()["detail"]


def test_llm_concurrency_limit_returns_429(monkeypatch):
    monkeypatch.setenv("LLM_MAX_CONCURRENCY", "1")
    monkeypatch.setattr(main_module, "run_agent", _mock_llm_response)

    rate_limiter.acquire_llm_slot(1)
    try:
        r = client.post("/diagnose", json=LLM_PAYLOAD)
        assert r.status_code == 429
        assert "并发" in r.json()["detail"]
    finally:
        rate_limiter.release_llm_slot()

    assert client.post("/diagnose", json=LLM_PAYLOAD).status_code == 200


def test_security_headers_and_hsts_over_forwarded_https():
    r = client.get("/health", headers={"X-Forwarded-Proto": "https"})
    assert r.status_code == 200
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["Referrer-Policy"] == "no-referrer"
    assert "camera=()" in r.headers["Permissions-Policy"]
    assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
    assert "max-age=31536000" in r.headers["Strict-Transport-Security"]


def test_oversized_request_body_rejected_with_413(monkeypatch):
    monkeypatch.setenv("MAX_REQUEST_BODY_BYTES", "1024")
    big_payload = {**DEMO_PAYLOAD, "question": "a" * 1500}
    r = client.post("/diagnose", json=big_payload)
    assert r.status_code == 413


def test_public_demo_mode_sanitizes_upstream_errors(monkeypatch):
    monkeypatch.setenv("PUBLIC_DEMO_MODE", "true")

    def boom(_request):
        raise RuntimeError("secret internal url http://10.0.0.5:8080/internal-token=xyz")

    monkeypatch.setattr(main_module, "run_agent", boom)
    r = client.post("/diagnose", json=LLM_PAYLOAD)
    assert r.status_code == 502
    detail = r.json()["detail"]
    assert "RuntimeError" in detail
    assert "10.0.0.5" not in detail
    assert "internal-token" not in detail


def test_remediation_rate_limit_and_audit_limit_validation(monkeypatch):
    monkeypatch.setenv("REMEDIATION_RATE_LIMIT_PER_MINUTE", "1")
    proposal = {
        "action": "rollout_restart_deployment",
        "cluster": "prod-cluster",
        "namespace": "default",
        "target": "payment-api",
        "reason": "test rate limit",
        "requester": "oncall-alice",
    }
    assert client.post("/remediation/propose", json=proposal).status_code == 200
    assert client.post("/remediation/propose", json=proposal).status_code == 429

    # Audit limit out of bounds is rejected with 422
    assert client.get("/remediation/audit?limit=999").status_code == 422
