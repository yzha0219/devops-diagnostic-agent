from __future__ import annotations

import json
import logging
import os

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, StreamingResponse

from app.agent import run_agent, run_agent_stream
from app.config import (
    cors_allow_origins,
    disable_docs,
    llm_max_concurrency,
    public_demo_mode,
)
from app.remediation import decide_remediation, propose_remediation, read_audit_events
from app.schemas import (
    DiagnoseRequest,
    DiagnosisResponse,
    RemediationDecisionRequest,
    RemediationProposalRequest,
    RemediationResponse,
)
from app.security import (
    SecurityHardeningMiddleware,
    enforce_llm_access,
    enforce_remediation_rate_limit,
    llm_concurrency_guard,
    rate_limiter,
)
from app.ui import load_demo_cases, load_hitl_cases, render_home_html

log_level = os.getenv("LOG_LEVEL", "INFO").upper()

logging.basicConfig(
    level=getattr(logging, log_level, logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s - %(message)s",
)
logger = logging.getLogger("devops_agent.api")

_docs_disabled = disable_docs()
app = FastAPI(
    title="DevOps Diagnostic Agent",
    description="面向 Kubernetes 故障排查的只读 Agent Demo。默认使用模拟数据。",
    version="0.2.0",
    docs_url=None if _docs_disabled else "/docs",
    redoc_url=None if _docs_disabled else "/redoc",
    openapi_url=None if _docs_disabled else "/openapi.json",
)
app.add_middleware(SecurityHardeningMiddleware)

_cors_origins = cors_allow_origins()
if _cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "X-Demo-Passcode", "Authorization"],
    )


def _format_upstream_error(exc: Exception) -> str:
    """Log the full server-side traceback and sanitize client-facing error details in public mode."""
    logger.exception("diagnosis_upstream_error error_type=%s", type(exc).__name__)
    if public_demo_mode():
        return f"诊断服务暂时不可用（{type(exc).__name__}），请稍后重试或切换为 mode='demo'。"
    return f"诊断失败：{type(exc).__name__}: {exc}"


@app.get("/health")
def health() -> dict[str, str]:
    """Lightweight liveness probe used by Docker HEALTHCHECK and CI smoke tests."""
    return {"status": "ok", "app": "devops-diagnostic-agent"}


@app.get("/", response_class=HTMLResponse)
def home() -> str:
    """Serve the self-contained interactive diagnostic Web UI."""
    return render_home_html()


@app.get("/cases")
def list_demo_cases() -> list[dict]:
    """Return all evaluation scenarios synced from evaluation/cases.json for UI quick selection."""
    return load_demo_cases()


@app.post("/diagnose", response_model=DiagnosisResponse)
def diagnose(request: DiagnoseRequest, http_request: Request, response: Response) -> DiagnosisResponse:
    """Synchronous JSON diagnosis endpoint for benchmarks, CI regression gates, and API integrations."""
    # Enforce passcode and quota controls only on LLM mode; offline demo mode remains open.
    if request.mode == "llm":
        rate_headers = enforce_llm_access(http_request)
        for header_name, header_val in rate_headers.items():
            response.headers[header_name] = header_val
    try:
        if request.mode == "llm":
            # Acquire a concurrency slot and guarantee release when the run finishes or raises.
            with llm_concurrency_guard():
                result = run_agent(request)
        else:
            result = run_agent(request)
        if result.trace_id:
            response.headers["X-Trace-Id"] = result.trace_id
        return result
    except HTTPException:
        # Preserve explicit HTTP errors (401/429) instead of converting them into 502.
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=_format_upstream_error(exc)) from exc


@app.post("/diagnose/stream")
def diagnose_stream(request: DiagnoseRequest, http_request: Request) -> StreamingResponse:
    """SSE streaming diagnosis endpoint for live node progress, RAG hits, and trace waterfall UI."""
    headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    slot_acquired = False
    # Validate passcode, rate limits, and concurrency synchronously before opening the SSE stream
    # so 401/429 rejections are returned as proper HTTP status codes.
    if request.mode == "llm":
        rate_headers = enforce_llm_access(http_request)
        headers.update(rate_headers)
        rate_limiter.acquire_llm_slot(llm_max_concurrency())
        slot_acquired = True

    def event_generator():
        try:
            for event in run_agent_stream(request):
                yield f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"
        except ValueError as exc:
            error_event = {"type": "error", "detail": str(exc)}
            yield f"data: {json.dumps(error_event, ensure_ascii=False)}\n\n"
        except Exception as exc:
            error_event = {"type": "error", "detail": _format_upstream_error(exc)}
            yield f"data: {json.dumps(error_event, ensure_ascii=False)}\n\n"
        finally:
            # Always release the concurrency slot on completion, error, or client disconnect.
            if slot_acquired:
                rate_limiter.release_llm_slot()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers=headers,
    )


@app.post("/remediation/propose", response_model=RemediationResponse)
def remediation_propose(request: RemediationProposalRequest, http_request: Request) -> RemediationResponse:
    """Propose a controlled change; pauses at LangGraph interrupt() for human approval."""
    enforce_remediation_rate_limit(http_request)
    return RemediationResponse(
        **propose_remediation(
            action=request.action,
            cluster=request.cluster,
            namespace=request.namespace,
            target=request.target,
            reason=request.reason,
            requester=request.requester,
            ticket_id=request.ticket_id,
            replicas=request.replicas,
        )
    )


@app.post("/remediation/{change_id}/decision", response_model=RemediationResponse)
def remediation_decision(
    change_id: str,
    request: RemediationDecisionRequest,
    http_request: Request,
) -> RemediationResponse:
    """Resume a paused LangGraph HITL change workflow after Maker-Checker validation."""
    enforce_remediation_rate_limit(http_request)
    try:
        return RemediationResponse(
            **decide_remediation(
                change_id=change_id,
                decision=request.decision,
                approver=request.approver,
                comment=request.comment,
            )
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/remediation/cases")
def remediation_cases() -> list[dict]:
    """List HITL approval evaluation cases synced from evaluation/hitl_cases.json."""
    return load_hitl_cases()


@app.get("/remediation/audit")
def remediation_audit(
    change_id: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[dict]:
    """Read append-only JSONL audit log entries for controlled change proposals."""
    return read_audit_events(change_id=change_id, limit=limit)
