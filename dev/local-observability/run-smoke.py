"""Exercise the real data adapters against the local Compose test stack."""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import httpx

os.environ["DATA_SOURCE_MODE"] = "real"
os.environ["KUBECONFIG"] = os.path.join(os.path.dirname(__file__), "kubeconfig.yaml")
os.environ["PROMETHEUS_URL"] = "http://127.0.0.1:19090"
os.environ["LOKI_URL"] = "http://127.0.0.1:13100"
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.real_data import get_pod_logs, get_pod_status, query_metrics  # noqa: E402


def wait_for(url: str, attempts: int = 30) -> None:
    for _ in range(attempts):
        try:
            httpx.get(url, timeout=2).raise_for_status()
            return
        except httpx.HTTPError:
            time.sleep(1)
    raise RuntimeError(f"Local service did not become ready: {url}")


wait_for("http://127.0.0.1:19090/-/ready")
wait_for("http://127.0.0.1:13100/ready")
wait_for("http://127.0.0.1:18001/healthz")
time.sleep(7)  # allow Prometheus to scrape at least twice for rate() queries

httpx.post("http://127.0.0.1:13100/loki/api/v1/push", json={
    "streams": [{
        "stream": {"namespace": "default", "pod": "payment-api-7d9c7d"},
        "values": [[str(time.time_ns()), "ERROR local Loki test log"]],
    }]
}).raise_for_status()

status = get_pod_status("local-test", "default", "payment-api-7d9c7d")
logs = get_pod_logs("local-test", "default", "payment-api-7d9c7d", 20)
metrics = query_metrics("local-test", "default", "payment-api-7d9c7d")

assert status["found"] and status["container_status"] == "CrashLoopBackOff", status
assert logs["found"] and any("local Loki test log" in line for line in logs["lines"]), logs
assert metrics["found"] and metrics["memory_usage_bytes"] == 125829120, metrics
print({"pod_status": status, "logs": logs, "metrics": metrics})
