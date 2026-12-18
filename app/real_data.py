"""Read-only adapters for Kubernetes, Prometheus and Loki."""
from __future__ import annotations

import logging
import os
from typing import Any
from urllib.parse import quote

import httpx

from app.config import (
    grafana_alertmanager_uid,
    grafana_url,
    loki_url,
    observability_timeout_seconds,
    observability_token,
    prometheus_url,
)

logger = logging.getLogger(__name__)


def _headers(service: str) -> dict[str, str]:
    """Build Bearer auth header for Prometheus, Loki, or Grafana when a token is configured."""
    token = observability_token(service)
    return {"Authorization": f"Bearer {token}"} if token else {}


def _client() -> httpx.Client:
    """Create a bounded-timeout HTTP client for observability queries."""
    return httpx.Client(timeout=observability_timeout_seconds())


def _kube_core_v1():
    """Load in-cluster Kubernetes credentials first, falling back to local KUBECONFIG."""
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
    """Read live Pod status from Kubernetes CoreV1Api (strictly read-only)."""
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
    """Extract normalized phase, waiting/termination state, exit code, and restart count from a V1Pod."""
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
    """Fetch bounded recent Pod logs from Loki (if LOKI_URL is set) or directly via Kubernetes API."""
    safe_tail = max(1, min(int(tail_lines), 100))
    if loki_url():
        return _loki_logs(cluster, namespace, pod_name, safe_tail)
    text = _kube_core_v1().read_namespaced_pod_log(
        pod_name, namespace, tail_lines=safe_tail, timestamps=True, _preload_content=True
    )
    return {"cluster": cluster, "namespace": namespace, "pod_name": pod_name, "found": True,
            "lines": str(text).splitlines()[-safe_tail:]}


def _loki_logs(cluster: str, namespace: str, pod_name: str, tail_lines: int) -> dict[str, Any]:
    """Query Loki range API for recent log lines matching namespace and pod labels."""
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
    """Query 5m CPU, memory working set, HTTP 5xx, and request rate from Prometheus."""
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


def get_active_alerts(cluster: str, namespace: str, pod_name: str | None = None) -> dict[str, Any]:
    """Read active Grafana Alertmanager alerts and keep only relevant labels."""
    endpoint = grafana_url()
    if not endpoint:
        raise RuntimeError("查询 Grafana 告警需要配置 GRAFANA_URL")
    alertmanager_uid = quote(grafana_alertmanager_uid(), safe="")
    url = f"{endpoint}/api/alertmanager/{alertmanager_uid}/api/v2/alerts"
    params = {"active": "true", "silenced": "false", "inhibited": "false"}
    with _client() as client:
        response = client.get(url, params=params, headers=_headers("grafana"))
        response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, list):
        raise RuntimeError("Grafana alerts API returned an unexpected response")

    selected: list[dict[str, Any]] = []
    for alert in payload:
        if not isinstance(alert, dict):
            continue
        labels = alert.get("labels") or {}
        if not isinstance(labels, dict) or not _alert_matches_scope(labels, cluster, namespace, pod_name):
            continue
        annotations = alert.get("annotations") or {}
        if not isinstance(annotations, dict):
            annotations = {}
        safe_annotations = {
            key: str(annotations[key])[:1000]
            for key in ("summary", "description", "message", "runbook_url", "dashboard_url", "panel_url")
            if annotations.get(key)
        }
        safe_labels = {str(key)[:128]: str(value)[:256] for key, value in list(labels.items())[:30]}
        status = alert.get("status") or {}
        selected.append({
            "name": safe_labels.get("alertname") or safe_labels.get("alert_name") or "unnamed",
            "labels": safe_labels,
            "annotations": safe_annotations,
            "state": status.get("state", "active") if isinstance(status, dict) else "active",
            "starts_at": alert.get("startsAt"),
            "updated_at": alert.get("updatedAt"),
            "generator_url": str(alert.get("generatorURL", ""))[:1000],
        })

    cap = 20
    return {
        "cluster": cluster,
        "namespace": namespace,
        "pod_name": pod_name,
        "found": bool(selected),
        "count": min(len(selected), cap),
        "truncated": len(selected) > cap,
        "alerts": selected[:cap],
    }


def _alert_matches_scope(
    labels: dict[str, Any],
    cluster: str,
    namespace: str,
    pod_name: str | None,
) -> bool:
    """Return True if present alert labels do not conflict with the requested cluster/namespace/pod scope."""
    scopes = (
        (cluster, ("cluster", "cluster_name", "k8s_cluster")),
        (namespace, ("namespace", "kubernetes_namespace", "k8s_namespace")),
        (pod_name, ("pod", "pod_name", "k8s_pod")),
    )
    for expected, aliases in scopes:
        if expected is None:
            continue
        actual = next((labels[key] for key in aliases if labels.get(key) not in (None, "")), None)
        if actual is not None and str(actual) != expected:
            return False
    return True


def _prom_escape(value: str) -> str:
    """Escape backslashes, quotes, and newlines before interpolating a label value into PromQL/LogQL."""
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
