"""Run the full Agent evaluation across multiple configured LLM providers and compare results.

Reads model credentials from .env / environment variables:
  - default (mimo): LLM_API_KEY, LLM_BASE_URL, LLM_MODEL
  - deepseek:       DEEPSEEK_API_KEY, DEEPSEEK_BASE_URL, DEEPSEEK_MODEL
  - gemini:         GEMINI_API_KEY, GEMINI_BASE_URL, GEMINI_MODEL

Usage:
    python scripts/run_model_benchmark.py
    python scripts/run_model_benchmark.py --models deepseek,gemini
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from dotenv import load_dotenv
    load_dotenv(dotenv_path=ROOT / ".env", override=False)
except ImportError:
    pass

from scripts.compare_models import render_markdown_table, summarize_report


@dataclass(frozen=True)
class ModelProfile:
    name: str
    api_key: str
    base_url: str
    model: str
    output_file: Path


def discover_profiles(selected: list[str] | None = None) -> list[ModelProfile]:
    """Discover configured LLM provider profiles from environment variables, optionally filtered by name."""
    candidates = [
        (
            "mimo",
            os.getenv("LLM_API_KEY", "").strip(),
            os.getenv("LLM_BASE_URL", "").strip(),
            os.getenv("LLM_MODEL", "mimo-v2.6-flash").strip(),
        ),
        (
            "deepseek",
            os.getenv("DEEPSEEK_API_KEY", "").strip(),
            os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1").strip(),
            os.getenv("DEEPSEEK_MODEL", "deepseek-chat").strip(),
        ),
        (
            "gemini",
            os.getenv("GEMINI_API_KEY", "").strip(),
            os.getenv("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/").strip(),
            os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip(),
        ),
    ]
    wanted = {name.strip().lower() for name in selected} if selected else None
    profiles: list[ModelProfile] = []
    for name, api_key, base_url, model in candidates:
        if wanted is not None and name not in wanted:
            continue
        if not api_key or api_key == "your_api_key_here":
            continue
        profiles.append(
            ModelProfile(
                name=name,
                api_key=api_key,
                base_url=base_url,
                model=model,
                output_file=ROOT / "evaluation" / f"results_{name}.json",
            )
        )
    return profiles


def _free_port() -> int:
    """Allocate an ephemeral local TCP port for an isolated benchmark uvicorn instance."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for_health(port: int, timeout_s: float = 20.0) -> None:
    """Poll /health until the temporary uvicorn server is ready or timeout expires."""
    deadline = time.time() + timeout_s
    url = f"http://127.0.0.1:{port}/health"
    while time.time() < deadline:
        try:
            with urlopen(url, timeout=2) as resp:
                if resp.status == 200:
                    return
        except Exception:
            time.sleep(0.3)
    raise RuntimeError(f"Timed out waiting for API server on port {port}")


def run_profile(profile: ModelProfile) -> dict:
    """Boot an isolated uvicorn server for one model profile, run evaluate_agent.py, and return its report."""
    port = _free_port()
    env = os.environ.copy()
    env["LLM_API_KEY"] = profile.api_key
    env["LLM_BASE_URL"] = profile.base_url
    env["LLM_MODEL"] = profile.model
    env["DATA_SOURCE_MODE"] = "demo"

    print(f"\n========== Benchmarking [{profile.name}] model={profile.model} ==========")
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        _wait_for_health(port)
        eval_env = env.copy()
        eval_env["AGENT_API_URL"] = f"http://127.0.0.1:{port}/diagnose"
        eval_env["EVAL_OUTPUT_FILE"] = str(profile.output_file)
        subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "evaluate_agent.py")],
            cwd=str(ROOT),
            env=eval_env,
            check=True,
        )
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()

    return json.loads(profile.output_file.read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Benchmark MiMo, DeepSeek, and Gemini on evaluation/cases.json")
    parser.add_argument(
        "--models",
        help="Comma-separated subset of profiles to run (e.g. mimo,deepseek,gemini). Defaults to all configured.",
    )
    args = parser.parse_args(argv)
    selected = [m for m in args.models.split(",") if m.strip()] if args.models else None
    profiles = discover_profiles(selected)
    if not profiles:
        print(
            "No configured model API keys found. Set LLM_API_KEY / DEEPSEEK_API_KEY / GEMINI_API_KEY in .env.",
            file=sys.stderr,
        )
        return 1

    rows = []
    for profile in profiles:
        report = run_profile(profile)
        rows.append(summarize_report(f"{profile.name} ({profile.model})", report))

    print("\n========== Multi-Model Benchmark Comparison ==========")
    print(render_markdown_table(rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
