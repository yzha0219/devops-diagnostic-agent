"""Small environment-based configuration, intentionally avoiding extra settings dependencies."""
from __future__ import annotations

import os

try:
    from dotenv import load_dotenv
    from pathlib import Path
    env_path = Path(__file__).resolve().parent.parent / ".env"
    print("__file__       =", __file__)
    print("env_path       =", env_path)
    print("exists         =", env_path.exists())
    print("is_file        =", env_path.is_file())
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
