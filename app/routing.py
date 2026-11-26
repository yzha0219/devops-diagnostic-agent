"""Deterministic routing policy for the diagnostic agent."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class RoutePlan:
    """Actions selected from Pod status before the model reasons further."""

    reason: str
    required_tools: tuple[str, ...] = ()
    terminal: bool = False


def route_after_pod_status(status: dict[str, Any] | None) -> RoutePlan:
    """Choose mandatory follow-up tools and whether diagnosis can continue."""
    if status is None:
        return RoutePlan(reason="pod_status_unavailable")
    if not status.get("found", False):
        return RoutePlan(reason="pod_not_found", terminal=True)
    if status.get("last_termination_reason") == "OOMKilled":
        return RoutePlan(reason="oom_killed", required_tools=("query_metrics",))
    if status.get("container_status") == "CrashLoopBackOff":
        return RoutePlan(reason="crash_loop", required_tools=("get_pod_logs",))
    return RoutePlan(reason="no_required_follow_up")


def preflight_arguments(tool_name: str, request: Any) -> dict[str, Any]:
    """Build trusted, request-scoped arguments for router-selected tools."""
    common = {
        "cluster": request.cluster,
        "namespace": request.namespace,
        "pod_name": request.pod_name,
    }
    if tool_name == "get_pod_logs":
        return {**common, "tail_lines": 100}
    if tool_name == "query_metrics":
        return common
    raise ValueError(f"Unsupported preflight tool: {tool_name}")


def tool_call_denial(
    tool_name: str,
    route: RoutePlan,
    successful_tools: set[str],
) -> str | None:
    """Return a policy explanation when the model asks for a disallowed call."""
    if route.terminal:
        return "Pod 未找到，路由策略已停止进一步工具查询。"
    if tool_name == "get_pod_status" and tool_name in successful_tools:
        return "Pod 状态已成功查询，路由策略禁止重复查询。"
    if tool_name in successful_tools:
        return f"工具 {tool_name} 已成功执行，路由策略禁止重复调用。"
    return None
