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
os.environ["GRAFANA_URL"] = "http://127.0.0.1:13000"
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.real_data import get_active_alerts, get_pod_logs, get_pod_status, query_metrics  # noqa: E402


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
wait_for("http://127.0.0.1:13000/healthz")
wait_for("http://127.0.0.1:18001/healthz")
time.sleep(7)  # allow Prometheus to scrape at least twice for rate() queries

httpx.post("http://127.0.0.1:13100/loki/api/v1/push", json={
    "streams": [{
        "stream": {"namespace": "default", "pod": "payment-api-7d9c7d"},
        "values": [
            [str(time.time_ns()), 'FATAL: password authentication failed for user "app_user"'],
            [str(time.time_ns() + 1), "ERROR local Loki test log"],
        ],
    }, {
        "stream": {"namespace": "default", "pod": "inventory-api-6f8c9d"},
        "values": [[str(time.time_ns() + 2), "WARN memory consumption approaching container limit"]],
    }]
}).raise_for_status()

status = get_pod_status("local-test", "default", "payment-api-7d9c7d")
logs = get_pod_logs("local-test", "default", "payment-api-7d9c7d", 20)
metrics = query_metrics("local-test", "default", "payment-api-7d9c7d")
unknown = get_pod_status("local-test", "default", "unknown-api-123")
inventory = get_pod_status("local-test", "default", "inventory-api-6f8c9d")
inventory_logs = get_pod_logs("local-test", "default", "inventory-api-6f8c9d", 20)
inventory_metrics = query_metrics("local-test", "default", "inventory-api-6f8c9d")
payment_alerts = get_active_alerts("prod-cluster", "default", "payment-api-7d9c7d")
inventory_alerts = get_active_alerts("prod-cluster", "default", "inventory-api-6f8c9d")

assert status["found"] and status["container_status"] == "CrashLoopBackOff", status
assert logs["found"] and any("password authentication failed" in line and "app_user" in line for line in logs["lines"]), logs
assert metrics["found"] and metrics["memory_usage_bytes"] == 125829120, metrics
assert payment_alerts["found"] and payment_alerts["count"] == 1 and payment_alerts["alerts"][0]["name"] == "DatabaseAuthenticationFailure", payment_alerts
assert not unknown["found"], unknown
assert inventory["found"] and inventory["last_termination_reason"] == "OOMKilled" and inventory["last_exit_code"] == 137, inventory
assert inventory_logs["found"] and any("memory consumption" in line.lower() for line in inventory_logs["lines"]), inventory_logs
assert inventory_metrics["found"] and inventory_metrics["memory_usage_bytes"] == 102550323, inventory_metrics
assert inventory_alerts["found"] and inventory_alerts["count"] == 1 and inventory_alerts["alerts"][0]["name"] == "ContainerMemoryNearLimit", inventory_alerts
print({"payment_case": {"pod_status": status, "logs": logs, "metrics": metrics},
       "payment_alerts": payment_alerts,
       "unknown_case": unknown,
       "inventory_case": {"pod_status": inventory, "logs": inventory_logs, "metrics": inventory_metrics},
       "inventory_alerts": inventory_alerts})
