"""Small environment-based configuration, intentionally avoiding extra settings dependencies."""
from __future__ import annotations

import os

try:
    from dotenv import load_dotenv
    from pathlib import Path
    env_path = Path(__file__).resolve().parent.parent / ".env"
    load_dotenv(dotenv_path=env_path, override=False)
except ImportError:
    # Environment variables may still be exported by the shell.
    pass


def llm_api_key() -> str | None:
    return os.getenv("LLM_API_KEY") or os.getenv("OPENAI_API_KEY")


def llm_base_url() -> str | None:
    # For providers exposing an OpenAI-compatible Chat Completions API.
    return os.getenv("LLM_BASE_URL") or os.getenv("OPENAI_BASE_URL")


def llm_model() -> str:
    return os.getenv("LLM_MODEL", "gpt-4o-mini")


def data_source_mode() -> str:
    mode = os.getenv("DATA_SOURCE_MODE", "demo").strip().lower()
    if mode not in {"demo", "real"}:
        raise ValueError("DATA_SOURCE_MODE must be 'demo' or 'real'")
    return mode


def prometheus_url() -> str | None:
    return os.getenv("PROMETHEUS_URL", "").rstrip("/") or None


def loki_url() -> str | None:
    return os.getenv("LOKI_URL", "").rstrip("/") or None


def grafana_url() -> str | None:
    return os.getenv("GRAFANA_URL", "").rstrip("/") or None


def grafana_alertmanager_uid() -> str:
    return os.getenv("GRAFANA_ALERTMANAGER_UID", "grafana").strip() or "grafana"


def observability_token(service: str) -> str | None:
    return os.getenv(f"{service.upper()}_TOKEN") or os.getenv("OBSERVABILITY_TOKEN")


def observability_timeout_seconds() -> float:
    return max(1.0, min(float(os.getenv("OBSERVABILITY_TIMEOUT_SECONDS", "8")), 30.0))


def _env_bool(name: str, default: bool = False) -> bool:
    """Parse a boolean environment variable (1/true/yes/on), falling back to default when unset."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int, *, minimum: int = 0, maximum: int = 1_000_000) -> int:
    """Parse an integer environment variable clamped to [minimum, maximum], falling back on invalid values."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw.strip())
    except ValueError:
        return default
    return max(minimum, min(value, maximum))


def llm_demo_passcode() -> str | None:
    """Optional passcode protecting public LLM mode; returns None when unset for frictionless local dev."""
    value = os.getenv("LLM_DEMO_PASSCODE", "").strip()
    return value or None


def llm_rate_limit_per_minute() -> int:
    """Per-IP 1-minute LLM diagnosis quota (0 disables this dimension)."""
    return _env_int("LLM_RATE_LIMIT_PER_MINUTE", 6, minimum=0, maximum=1000)


def llm_rate_limit_per_day() -> int:
    """Per-IP 24-hour sliding-window LLM diagnosis quota (0 disables this dimension)."""
    return _env_int("LLM_RATE_LIMIT_PER_DAY", 30, minimum=0, maximum=50000)


def llm_global_daily_limit() -> int:
    """Global 24-hour LLM diagnosis budget across all IPs to cap total API spend."""
    return _env_int("LLM_GLOBAL_DAILY_LIMIT", 200, minimum=0, maximum=500000)


def llm_max_concurrency() -> int:
    """Maximum number of simultaneously active LLM diagnostic requests."""
    return _env_int("LLM_MAX_CONCURRENCY", 4, minimum=1, maximum=100)


def llm_rate_limit_exempt_local() -> bool:
    """Whether loopback clients (127.0.0.1 / ::1) bypass rate limiting for local evaluation runs."""
    return _env_bool("LLM_RATE_LIMIT_EXEMPT_LOCAL", True)


def remediation_rate_limit_per_minute() -> int:
    """Per-IP 1-minute rate limit for /remediation/* endpoints."""
    return _env_int("REMEDIATION_RATE_LIMIT_PER_MINUTE", 20, minimum=0, maximum=1000)


def trust_proxy_headers() -> bool:
    """Whether to trust proxy-forwarded IP headers (enable only behind a trusted reverse proxy/CDN)."""
    return _env_bool("TRUST_PROXY_HEADERS", False)


def public_demo_mode() -> bool:
    """When true, sanitizes upstream error details on 502 / SSE errors to avoid leaking internals."""
    return _env_bool("PUBLIC_DEMO_MODE", False)


def disable_docs() -> bool:
    """Whether to disable Swagger/ReDoc/OpenAPI routes in public deployments."""
    return _env_bool("DISABLE_DOCS", False)


def max_request_body_bytes() -> int:
    """Maximum allowed HTTP request body size in bytes (default 32 KiB; rejects larger payloads with 413)."""
    return _env_int("MAX_REQUEST_BODY_BYTES", 32768, minimum=1024, maximum=10_485_760)


def cors_allow_origins() -> list[str]:
    """Comma-separated CORS origin allowlist; empty by default (same-origin only)."""
    raw = os.getenv("CORS_ALLOW_ORIGINS", "").strip()
    if not raw:
        return []
    return [origin.strip() for origin in raw.split(",") if origin.strip()]

