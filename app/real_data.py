"""Read-only adapters for Kubernetes, Prometheus and Loki."""
from __future__ import annotations

import logging
import os
from typing import Any
from urllib.parse import quote

import httpx

from app.config import loki_url, observability_timeout_seconds, observability_token, prometheus_url

logger = logging.getLogger(__name__)


def _headers(service: str) -> dict[str, str]:
    token = observability_token(service)
    return {"Authorization": f"Bearer {token}"} if token else {}


def _client() -> httpx.Client:
    return httpx.Client(timeout=observability_timeout_seconds())


def _kube_core_v1():
    try:
        from kubernetes import client, config
    except ImportError as exc:
        raise RuntimeError("真实数据模式需要安装 kubernetes Python 客户端") from exc
    try:
        config.load_incluster_config()
    except config.ConfigException:
        config.load_kube_config(config_file=os.getenv("KUBECONFIG") or None)
    return client.CoreV1Api()


def get_pod_status(cluster: str, namespace: str = "default", pod_name: str | None = None) -> dict[str, Any]:
    api = _kube_core_v1()
    try:
        pods = [api.read_namespaced_pod(pod_name, namespace)] if pod_name else api.list_namespaced_pod(namespace).items
    except Exception as exc:
        # Kubernetes ApiException uses status=404 for a missing Pod; avoid hiding auth/network errors.
        if getattr(exc, "status", None) == 404 and pod_name:
            return {"cluster": cluster, "namespace": namespace, "pod_name": pod_name, "found": False}
        raise
    if pod_name:
        pod = pods[0]
        return {"cluster": cluster, "found": True, **_pod_summary(pod)}
    return {"cluster": cluster, "namespace": namespace, "found": bool(pods), "pods": [_pod_summary(p) for p in pods]}


def _pod_summary(pod: Any) -> dict[str, Any]:
    status = pod.status
    statuses = status.container_statuses or []
    primary = statuses[0] if statuses else None
    last_state = primary.last_state if primary else None
    terminated = last_state.terminated if last_state else None
    reason = terminated.reason if terminated else None
    container_state = primary.state if primary else None
    waiting = container_state.waiting if container_state else None
    return {
        "pod_name": pod.metadata.name,
        "namespace": pod.metadata.namespace,
        "phase": status.phase,
        "container_status": waiting.reason if waiting else ("Running" if primary and primary.ready else status.phase),
        "ready": bool(primary and primary.ready),
        "restart_count": primary.restart_count if primary else 0,
        "last_exit_code": terminated.exit_code if terminated else None,
        "last_termination_reason": reason,
        "node": pod.spec.node_name,
        "events": [],
    }


def get_pod_logs(cluster: str, namespace: str, pod_name: str, tail_lines: int = 50) -> dict[str, Any]:
    safe_tail = max(1, min(int(tail_lines), 100))
    if loki_url():
        return _loki_logs(cluster, namespace, pod_name, safe_tail)
    text = _kube_core_v1().read_namespaced_pod_log(
        pod_name, namespace, tail_lines=safe_tail, timestamps=True, _preload_content=True
    )
    return {"cluster": cluster, "namespace": namespace, "pod_name": pod_name, "found": True,
            "lines": str(text).splitlines()[-safe_tail:]}


def _loki_logs(cluster: str, namespace: str, pod_name: str, tail_lines: int) -> dict[str, Any]:
    endpoint = loki_url()
    selector = '{namespace="' + _prom_escape(namespace) + '",pod="' + _prom_escape(pod_name) + '"}'
    with _client() as client:
        response = client.get(f"{endpoint}/loki/api/v1/query_range", params={"query": selector, "limit": tail_lines, "direction": "backward"}, headers=_headers("loki"))
        response.raise_for_status()
    payload = response.json()
    rows = payload.get("data", {}).get("result", [])
    lines = [entry[1] for stream in rows for entry in stream.get("values", [])]
    lines.reverse()  # Loki returns newest-first for direction=backward; present logs chronologically.
    return {"cluster": cluster, "namespace": namespace, "pod_name": pod_name, "found": bool(rows), "lines": lines[-tail_lines:]}


def query_metrics(cluster: str, namespace: str, pod_name: str) -> dict[str, Any]:
    endpoint = prometheus_url()
    if not endpoint:
        raise RuntimeError("真实数据模式需要配置 PROMETHEUS_URL")
    labels = f'namespace="{_prom_escape(namespace)}",pod="{_prom_escape(pod_name)}"'
    defaults = {
        "cpu_usage_cores": f"sum(rate(container_cpu_usage_seconds_total{{{labels},container!~\"POD|\"}}[5m]))",
        "memory_usage_bytes": f"sum(container_memory_working_set_bytes{{{labels},container!~\"POD|\"}})",
        "http_5xx_rate_per_second": f'sum(rate(http_requests_total{{{labels},status=~"5.."}}[5m]))',
        "request_rate_per_second": f'sum(rate(http_requests_total{{{labels}}}[5m]))',
    }
    queries = {key: os.getenv(f"PROMQL_{key.upper()}", query) for key, query in defaults.items()}
    results: dict[str, float | None] = {}
    with _client() as client:
        for key, query in queries.items():
            response = client.get(f"{endpoint}/api/v1/query", params={"query": query}, headers=_headers("prometheus"))
            response.raise_for_status()
            body = response.json()
            if body.get("status") != "success":
                raise RuntimeError(f"Prometheus query failed for {key}")
            values = body.get("data", {}).get("result", [])
            results[key] = float(values[0]["value"][1]) if values else None
    return {"cluster": cluster, "namespace": namespace, "pod_name": pod_name,
            "found": any(value is not None for value in results.values()), "window": "5m", **results}


def _prom_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
