from __future__ import annotations

import json
import logging
import os

from fastapi import FastAPI, HTTPException, Response
from fastapi.responses import HTMLResponse, StreamingResponse

from app.agent import run_agent, run_agent_stream
from app.remediation import decide_remediation, propose_remediation, read_audit_events
from app.schemas import (
    DiagnoseRequest,
    DiagnosisResponse,
    RemediationDecisionRequest,
    RemediationProposalRequest,
    RemediationResponse,
)
from app.ui import load_demo_cases, load_hitl_cases, render_home_html

log_level = os.getenv("LOG_LEVEL", "INFO").upper()

logging.basicConfig(
    level=getattr(logging, log_level, logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s - %(message)s",
)
app = FastAPI(
    title="DevOps Diagnostic Agent",
    description="面向 Kubernetes 故障排查的只读 Agent Demo。默认使用模拟数据。",
    version="0.2.0",
)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "app": "devops-diagnostic-agent"}


@app.get("/", response_class=HTMLResponse)
def home() -> str:
    return render_home_html()


@app.get("/cases")
def list_demo_cases() -> list[dict]:
    return load_demo_cases()


@app.post("/diagnose", response_model=DiagnosisResponse)
def diagnose(request: DiagnoseRequest, response: Response) -> DiagnosisResponse:
    try:
        result = run_agent(request)
        if result.trace_id:
            response.headers["X-Trace-Id"] = result.trace_id
        return result
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        # Keep a friendly API error; production apps should log exception details privately.
        raise HTTPException(status_code=502, detail=f"诊断失败：{type(exc).__name__}: {exc}") from exc


@app.post("/diagnose/stream")
def diagnose_stream(request: DiagnoseRequest) -> StreamingResponse:
    """Stream diagnostic progress, RAG chunk hits, and the final report via SSE."""
    def event_generator():
        try:
            for event in run_agent_stream(request):
                yield f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"
        except Exception as exc:
            error_event = {"type": "error", "detail": f"诊断失败：{type(exc).__name__}: {exc}"}
            yield f"data: {json.dumps(error_event, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/remediation/propose", response_model=RemediationResponse)
def remediation_propose(request: RemediationProposalRequest) -> RemediationResponse:
    """Propose a controlled change; pauses at LangGraph interrupt() for human approval."""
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
def remediation_decision(change_id: str, request: RemediationDecisionRequest) -> RemediationResponse:
    """Resume a paused LangGraph HITL change workflow after Maker-Checker validation."""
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
def remediation_audit(change_id: str | None = None, limit: int = 50) -> list[dict]:
    """Read append-only JSONL audit log entries for controlled change proposals."""
    return read_audit_events(change_id=change_id, limit=limit)
