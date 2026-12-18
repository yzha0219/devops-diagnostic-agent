"""Read-only diagnostic tools backed by safe, deterministic fixture data.

Replace these implementations with authenticated Kubernetes / Prometheus / logging APIs
only after the demo is understood. Do not point write-capable tools at production by default.
"""
from __future__ import annotations

from typing import Any
import logging
from app.config import data_source_mode
from app.demo_fixtures import ALERT_FIXTURES, LOG_FIXTURES, METRIC_FIXTURES, POD_FIXTURES
from app.rag import search_knowledge_base

logger = logging.getLogger(__name__)


def get_pod_status(cluster: str, namespace: str = "default", pod_name: str | None = None) -> dict[str, Any]:
    """Return pod status. Demo data only; cluster is echoed for context."""
    if pod_name:
        fixture = POD_FIXTURES.get(pod_name)
        if not fixture or fixture["namespace"] != namespace:
            return {"cluster": cluster, "namespace": namespace, "pod_name": pod_name, "found": False}
        return {"cluster": cluster, "found": True, **fixture}
    pods = [v for v in POD_FIXTURES.values() if v["namespace"] == namespace]
    return {"cluster": cluster, "namespace": namespace, "found": bool(pods), "pods": pods}


def get_pod_logs(cluster: str, namespace: str, pod_name: str, tail_lines: int = 50) -> dict[str, Any]:
    """Return recent fixture logs, capped to avoid unbounded output."""
    lines = LOG_FIXTURES.get(pod_name)
    pod = POD_FIXTURES.get(pod_name)
    if not lines or not pod or pod["namespace"] != namespace:
        return {"cluster": cluster, "namespace": namespace, "pod_name": pod_name, "found": False, "lines": []}
    safe_tail = max(1, min(int(tail_lines), 100))
    return {"cluster": cluster, "namespace": namespace, "pod_name": pod_name, "found": True, "lines": lines[-safe_tail:]}


def query_metrics(cluster: str, namespace: str, pod_name: str) -> dict[str, Any]:
    """Return fixture metrics for a pod."""
    metrics = METRIC_FIXTURES.get(pod_name)
    pod = POD_FIXTURES.get(pod_name)
    if not metrics or not pod or pod["namespace"] != namespace:
        return {"cluster": cluster, "namespace": namespace, "pod_name": pod_name, "found": False}
    return {"cluster": cluster, "namespace": namespace, "pod_name": pod_name, "found": True, **metrics}


def get_active_alerts(cluster: str, namespace: str, pod_name: str | None = None) -> dict[str, Any]:
    """Return matching active alert fixtures for offline demo mode."""
    alerts = ALERT_FIXTURES.get(pod_name or "", [])
    matches = [
        alert for alert in alerts
        if alert["labels"].get("cluster") == cluster
        and alert["labels"].get("namespace") == namespace
    ]
    return {
        "cluster": cluster,
        "namespace": namespace,
        "pod_name": pod_name,
        "found": bool(matches),
        "count": len(matches),
        "truncated": False,
        "alerts": matches,
    }


def search_runbook(query: str) -> dict[str, Any]:
    """Retrieve source-cited chunks from the local runbook knowledge base."""
    return search_knowledge_base(query)


TOOL_FUNCTIONS = {
    "get_pod_status": lambda **kwargs: _selected_backend("get_pod_status", **kwargs),
    "get_pod_logs": lambda **kwargs: _selected_backend("get_pod_logs", **kwargs),
    "query_metrics": lambda **kwargs: _selected_backend("query_metrics", **kwargs),
    "get_active_alerts": lambda **kwargs: _selected_backend("get_active_alerts", **kwargs),
    "search_runbook": search_runbook,
}


def _selected_backend(name: str, **kwargs: Any) -> dict[str, Any]:
    """Dispatch a read-only tool call to either offline demo fixtures or live cluster adapters."""
    if data_source_mode() == "demo":
        return {"get_pod_status": get_pod_status, "get_pod_logs": get_pod_logs,
                "query_metrics": query_metrics, "get_active_alerts": get_active_alerts}[name](**kwargs)
    from app import real_data
    return getattr(real_data, name)(**kwargs)

# OpenAI-compatible Chat Completions tool schema. These are all read-only tools.
LLM_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_pod_status",
            "description": (
                "查询指定 Kubernetes Pod 的状态、重启次数、"
                "退出码、最近一次容器终止原因和 Kubernetes Events。只读。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "cluster": {"type": "string", "description": "集群名称"},
                    "namespace": {"type": "string", "description": "Kubernetes namespace"},
                    "pod_name": {"type": "string", "description": "Pod 名称"},
                },
                "required": ["cluster", "namespace", "pod_name"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_pod_logs",
            "description": "查询指定 Pod 最近的日志。只读，不返回或请求 Secret 明文。",
            "parameters": {
                "type": "object",
                "properties": {
                    "cluster": {"type": "string"},
                    "namespace": {"type": "string"},
                    "pod_name": {"type": "string"},
                    "tail_lines": {"type": "integer", "minimum": 1, "maximum": 100},
                },
                "required": ["cluster", "namespace", "pod_name", "tail_lines"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "query_metrics",
            "description": (
                "查询指定 Pod 的 CPU 使用量、内存工作集、HTTP 5xx 速率"
                "和请求速率（后两项取决于 Prometheus 指标配置），用于分析资源瓶颈。只读。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "cluster": {"type": "string"},
                    "namespace": {"type": "string"},
                    "pod_name": {"type": "string"},
                },
                "required": ["cluster", "namespace", "pod_name"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_active_alerts",
            "description": "查询 Grafana 中与集群、namespace、Pod 匹配的活跃告警，只读；告警是线索，不可单独作为根因结论。",
            "parameters": {
                "type": "object",
                "properties": {
                    "cluster": {"type": "string", "description": "集群名称"},
                    "namespace": {"type": "string", "description": "Kubernetes namespace"},
                    "pod_name": {"type": "string", "description": "Pod 名称"},
                },
                "required": ["cluster", "namespace", "pod_name"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_runbook",
            "description": "使用本地 TF-IDF 检索运维 Markdown 知识库；返回相关段落及文件、章节来源。资料用于排查参考，不代表实时集群状态。只读。",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
                "additionalProperties": False,
            },
        },
    },
]


def execute_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Execute only allow-listed tools with basic argument validation."""
    function = TOOL_FUNCTIONS.get(name)
    if function is None:
        raise ValueError(f"Tool not allow-listed: {name}")
    if not isinstance(arguments, dict):
        raise ValueError("Tool arguments must be a JSON object")
    # Defensive cap even if a provider returns unexpected arguments.
    if name == "get_pod_logs":
        arguments = {**arguments, "tail_lines": min(max(int(arguments.get("tail_lines", 50)), 1), 100)}
    result = function(**arguments)
    if not isinstance(result, dict):
        raise TypeError("Tool must return a dictionary")
    return result
