"""LangGraph workflow for LLM-backed DevOps diagnosis."""
from __future__ import annotations

import json
import logging
import time
from typing import Any, Callable, TypedDict

from langgraph.graph import END, START, StateGraph

from app.routing import RoutePlan
from app.schemas import DiagnoseRequest, EvidenceItem, ToolCallRecord
from app.tracing import start_span

logger = logging.getLogger(__name__)
MAX_TOOL_CALLS_PER_TURN = 4


def _limit_turn_tool_calls(tool_calls: list[Any], max_calls: int = MAX_TOOL_CALLS_PER_TURN) -> list[Any]:
    """Deduplicate repeated tool names within one model turn and cap total calls."""
    selected: list[Any] = []
    seen_names: set[str] = set()
    for call in tool_calls:
        name = getattr(getattr(call, "function", None), "name", None)
        if name and name in seen_names:
            continue
        if name:
            seen_names.add(name)
        selected.append(call)
        if len(selected) >= max_calls:
            break
    return selected


class DiagnosticState(TypedDict, total=False):
    request: DiagnoseRequest
    client: Any
    model_name: str
    tool_schemas: list[dict[str, Any]]
    messages: list[dict[str, Any]]
    calls: list[ToolCallRecord]
    evidence: list[EvidenceItem]
    pod_status: dict[str, Any] | None
    route: RoutePlan
    final_text: str
    status: str
    pending_tool_calls: list[Any]
    llm_call_count: int
    llm_latency_ms_total: float
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    token_usage_available: bool


PreflightExecutor = Callable[[str, dict[str, Any], list, list, list], Any]
TimedToolExecutor = Callable[[str, dict[str, Any]], tuple[Any, float, Exception | None]]
EvidenceFactory = Callable[[str, dict[str, Any]], EvidenceItem]
RouteFactory = Callable[[dict[str, Any] | None], RoutePlan]
PreflightArguments = Callable[[str, DiagnoseRequest], dict[str, Any]]
ToolDenial = Callable[[str, RoutePlan, set[str]], str | None]


def build_diagnostic_graph(
    *,
    request: DiagnoseRequest,
    client: Any,
    model_name: str,
    tool_schemas: list[dict[str, Any]],
    initial_messages: list[dict[str, Any]],
    execute_preflight: PreflightExecutor,
    execute_timed: TimedToolExecutor,
    make_evidence: EvidenceFactory,
    route_after_status: RouteFactory,
    make_preflight_arguments: PreflightArguments,
    deny_tool_call: ToolDenial,
):
    """Build a per-run graph while keeping provider/tool adapters injectable."""

    def get_pod_status(state: DiagnosticState) -> dict[str, Any]:
        """Entry node: fetch Pod status deterministically before invoking the LLM."""
        with start_span("node.get_pod_status", attributes={"langgraph.node": "get_pod_status"}) as span:
            messages = list(state["messages"])
            calls = list(state["calls"])
            evidence = list(state["evidence"])
            result = execute_preflight(
                "get_pod_status",
                {"cluster": request.cluster, "namespace": request.namespace, "pod_name": request.pod_name},
                messages,
                calls,
                evidence,
            )
            if isinstance(result, dict):
                span.set_attribute("k8s.pod.found", bool(result.get("found", False)))
                if result.get("container_status"):
                    span.set_attribute("k8s.pod.container_status", str(result["container_status"]))
            return {"messages": messages, "calls": calls, "evidence": evidence, "pod_status": result}

    def select_route(state: DiagnosticState) -> dict[str, Any]:
        """Choose the deterministic RoutePlan (short-circuit, preflight tools, or direct LLM)."""
        with start_span("node.select_route", attributes={"langgraph.node": "select_route"}) as span:
            route = route_after_status(state.get("pod_status"))
            span.set_attribute("routing.reason", route.reason)
            span.set_attribute("routing.terminal", route.terminal)
            span.set_attribute("routing.required_tools", ",".join(route.required_tools))
            logger.info(
                "agent_routing reason=%s required_tools=%s terminal=%s",
                route.reason,
                list(route.required_tools),
                route.terminal,
            )
            return {"route": route}

    def route_from_status(state: DiagnosticState) -> str:
        """Conditional edge selector after select_route: branch to not_found, preflight, or call_model."""
        route = state["route"]
        if route.terminal:
            return "not_found"
        if route.required_tools:
            return "preflight"
        return "model"

    def run_preflight(state: DiagnosticState) -> dict[str, Any]:
        """Execute router-mandated read-only tools deterministically and inject results into history."""
        with start_span("node.preflight", attributes={"langgraph.node": "preflight", "preflight.tool_count": len(state["route"].required_tools)}):
            messages = list(state["messages"])
            calls = list(state["calls"])
            evidence = list(state["evidence"])
            pod_status = state.get("pod_status")
            for name in state["route"].required_tools:
                if name == "search_runbook":
                    args = make_preflight_arguments(name, request, pod_status=pod_status, evidence=evidence)
                else:
                    args = make_preflight_arguments(name, request)
                execute_preflight(
                    name,
                    args,
                    messages,
                    calls,
                    evidence,
                )
            return {"messages": messages, "calls": calls, "evidence": evidence}

    def stop_not_found(_state: DiagnosticState) -> dict[str, Any]:
        """Terminal short-circuit node when the target Pod does not exist (0 LLM calls)."""
        with start_span("node.not_found", attributes={"langgraph.node": "not_found", "routing.short_circuit": True}):
            return {"status": "completed"}

    def call_model(state: DiagnosticState) -> dict[str, Any]:
        """Invoke the LLM in JSON mode to either request additional read-only tools or emit the final report."""
        step_index = state["llm_call_count"]
        started = time.perf_counter()
        with start_span(
            "node.call_model",
            observation_type="generation",
            attributes={
                "langgraph.node": "call_model",
                "gen_ai.system": "openai_compatible",
                "gen_ai.request.model": model_name,
                "llm.step": step_index + 1,
            },
        ) as span:
            try:
                response = client.chat.completions.create(
                    model=model_name,
                    messages=state["messages"],
                    tools=tool_schemas,
                    tool_choice="auto",
                    max_completion_tokens=4096,
                    response_format={"type": "json_object"},
                )
            except Exception as exc:
                elapsed_ms = (time.perf_counter() - started) * 1000
                logger.warning(
                    "agent_llm_call_failed step=%d error_type=%s latency_ms=%.2f",
                    step_index + 1,
                    type(exc).__name__,
                    elapsed_ms,
                )
                raise

            elapsed_ms = (time.perf_counter() - started) * 1000
            choice = response.choices[0]
            message = choice.message
            usage = getattr(response, "usage", None)
            prompt_value = getattr(usage, "prompt_tokens", None)
            completion_value = getattr(usage, "completion_tokens", None)
            total_value = getattr(usage, "total_tokens", None)
            prompt_tokens = state["prompt_tokens"]
            completion_tokens = state["completion_tokens"]
            total_tokens = state["total_tokens"]
            usage_available = state["token_usage_available"]
            if any(value is not None for value in (prompt_value, completion_value, total_value)):
                usage_available = True
                prompt_count = int(prompt_value or 0)
                completion_count = int(completion_value or 0)
                total_count = int(total_value) if total_value is not None else prompt_count + completion_count
                prompt_tokens += prompt_count
                completion_tokens += completion_count
                total_tokens += total_count
                span.set_attribute("gen_ai.usage.input_tokens", prompt_count)
                span.set_attribute("gen_ai.usage.output_tokens", completion_count)
                span.set_attribute("gen_ai.usage.total_tokens", total_count)

            raw_tool_calls = list(message.tool_calls or [])
            tool_calls = _limit_turn_tool_calls(raw_tool_calls)
            finish_reason = getattr(choice, "finish_reason", "unknown")
            span.set_attribute("gen_ai.response.finish_reason", str(finish_reason))
            span.set_attribute("llm.tool_calls_count", len(tool_calls))
            if len(tool_calls) < len(raw_tool_calls):
                span.set_attribute("llm.tool_calls_trimmed", len(raw_tool_calls) - len(tool_calls))
                logger.warning(
                    "agent_llm_tool_calls_trimmed step=%d raw=%d kept=%d",
                    step_index + 1,
                    len(raw_tool_calls),
                    len(tool_calls),
                )
            logger.info(
                "agent_llm_call step=%d latency_ms=%.2f finish_reason=%s tool_calls=%d "
                "usage_reported=%s prompt_tokens=%d completion_tokens=%d total_tokens=%d",
                step_index + 1,
                elapsed_ms,
                finish_reason,
                len(tool_calls),
                usage is not None and usage_available,
                int(prompt_value or 0),
                int(completion_value or 0),
                int(total_value) if total_value is not None else int(prompt_value or 0) + int(completion_value or 0),
            )

            messages = list(state["messages"])
            assistant_message: dict[str, Any] = {"role": "assistant", "content": message.content or ""}
            # Preserve DeepSeek thinking-mode reasoning_content so follow-up tool turns pass API validation.
            reasoning_content = getattr(message, "reasoning_content", None)
            if reasoning_content is not None:
                assistant_message["reasoning_content"] = reasoning_content
            # Record only the deduplicated/capped tool calls so assistant/tool message IDs stay paired.
            if tool_calls:
                assistant_message["tool_calls"] = [call.model_dump(exclude_none=True) for call in tool_calls]
            messages.append(assistant_message)
            status = "running"
            final_text = state["final_text"]
            pending_tool_calls = list(tool_calls)
            if not tool_calls:
                final_text = message.content if message.content and message.content.strip() else message.content or "模型没有返回文本内容。"
                status = "completed" if message.content and message.content.strip() else "no_final_answer"

            return {
                "messages": messages,
                "pending_tool_calls": pending_tool_calls,
                "final_text": final_text,
                "status": status,
                "llm_call_count": step_index + 1,
                "llm_latency_ms_total": state["llm_latency_ms_total"] + elapsed_ms,
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": total_tokens,
                "token_usage_available": usage_available,
            }

    def route_after_model(state: DiagnosticState) -> str:
        """Continue to execute_tools if the model issued tool calls; otherwise terminate the graph."""
        return "execute_tools" if state["pending_tool_calls"] else "end"

    def execute_tools(state: DiagnosticState) -> dict[str, Any]:
        """Execute LLM-requested tools under policy checks, server-side scope locking, and error isolation."""
        with start_span("node.execute_tools", attributes={"langgraph.node": "execute_tools", "tools.pending_count": len(state["pending_tool_calls"])}):
            messages = list(state["messages"])
            calls = list(state["calls"])
            evidence = list(state["evidence"])
            route = state["route"]
            for tool_call in state["pending_tool_calls"]:
                name = tool_call.function.name
                arguments: dict[str, Any] = {}
                started = time.perf_counter()
                duration_ms: float | None = None
                error_type: str | None = None
                with start_span(f"tool.{name}", observation_type="tool", attributes={"tool.name": name, "tool.origin": "llm"}) as tool_span:
                    try:
                        arguments = json.loads(tool_call.function.arguments or "{}")
                        if not isinstance(arguments, dict):
                            raise ValueError("Tool arguments must be a JSON object")
                        denial = deny_tool_call(name, route, {call.tool for call in calls if call.success})
                        if denial:
                            result = {"error": denial, "tool": name}
                            success = False
                            error_type = "RoutingPolicyError"
                        else:
                            if name in {"get_pod_status", "get_pod_logs", "query_metrics", "get_active_alerts"}:
                                # Enforce trusted request scope to prevent cross-cluster or cross-namespace access.
                                arguments["cluster"] = request.cluster
                                arguments["namespace"] = request.namespace
                                if request.pod_name:
                                    arguments["pod_name"] = request.pod_name
                            result, duration_ms, error = execute_timed(name, arguments)
                            if error:
                                result = {"error": str(error), "tool": name}
                                success = False
                                error_type = type(error).__name__
                            else:
                                success = True
                                evidence.append(make_evidence(name, result))
                    except Exception as exc:
                        result = {"error": str(exc), "tool": name}
                        success = False
                        error_type = type(exc).__name__

                    tool_span.set_attribute("tool.success", success)
                    if error_type:
                        tool_span.set_attribute("tool.error_type", error_type)

                if duration_ms is None:
                    duration_ms = (time.perf_counter() - started) * 1000
                duration_ms = round(duration_ms, 2)
                if success:
                    logger.info("agent_tool mode=llm name=%s success=true latency_ms=%.2f", name, duration_ms)
                else:
                    logger.warning(
                        "agent_tool mode=llm name=%s success=false error_type=%s latency_ms=%.2f",
                        name,
                        error_type or "UnknownError",
                        duration_ms,
                    )
                calls.append(ToolCallRecord(
                    tool=name,
                    arguments=arguments,
                    success=success,
                    result_preview=json.dumps(result, ensure_ascii=False, default=str)[:400],
                    duration_ms=duration_ms,
                ))
                messages.append({"role": "tool", "tool_call_id": tool_call.id,
                                 "content": json.dumps(result, ensure_ascii=False, default=str)})
            return {"messages": messages, "calls": calls, "evidence": evidence, "pending_tool_calls": []}

    def route_after_tools(state: DiagnosticState) -> str:
        """Loop back to call_model unless the per-request max_steps circuit breaker has been reached."""
        if state["llm_call_count"] >= request.max_steps:
            return "step_limit"
        return "model"

    def finish_at_step_limit(_state: DiagnosticState) -> dict[str, Any]:
        """Circuit-breaker node that stops runaway reasoning loops cleanly at max_steps."""
        with start_span("node.finish_at_step_limit", attributes={"langgraph.node": "finish_at_step_limit", "max_steps": request.max_steps}):
            return {
                "final_text": "达到本次诊断的最大步骤数，已停止继续调用工具。请查看已有证据并谨慎判断。",
                "status": "max_steps_reached",
            }

    graph = StateGraph(DiagnosticState)
    graph.add_node("get_pod_status", get_pod_status)
    graph.add_node("select_route", select_route)
    graph.add_node("preflight", run_preflight)
    graph.add_node("not_found", stop_not_found)
    graph.add_node("call_model", call_model)
    graph.add_node("execute_tools", execute_tools)
    graph.add_node("finish_at_step_limit", finish_at_step_limit)
    graph.add_edge(START, "get_pod_status")
    graph.add_edge("get_pod_status", "select_route")
    graph.add_conditional_edges(
        "select_route",
        route_from_status,
        {"not_found": "not_found", "preflight": "preflight", "model": "call_model"},
    )
    graph.add_edge("not_found", END)
    graph.add_edge("preflight", "call_model")
    graph.add_conditional_edges("call_model", route_after_model,
                                {"execute_tools": "execute_tools", "end": END})
    graph.add_conditional_edges("execute_tools", route_after_tools,
                                {"model": "call_model", "step_limit": "finish_at_step_limit"})
    graph.add_edge("finish_at_step_limit", END)
    return graph.compile()
