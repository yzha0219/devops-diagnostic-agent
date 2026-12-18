"""Global pytest fixtures to keep local .env security settings from leaking into unrelated tests."""
from __future__ import annotations

import pytest

from app.security import rate_limiter


@pytest.fixture(autouse=True)
def _isolate_security_env(monkeypatch):
    """Reset the in-memory rate limiter and clear public security toggles before each test."""
    rate_limiter.reset()
    monkeypatch.delenv("LLM_DEMO_PASSCODE", raising=False)
    monkeypatch.delenv("PUBLIC_DEMO_MODE", raising=False)
    monkeypatch.delenv("TRUST_PROXY_HEADERS", raising=False)
    yield
    rate_limiter.reset()
