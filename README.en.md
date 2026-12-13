# DevOps Diagnostic AI Agent

**English** | [中文](README.md)

A **read-only production incident diagnostic AI Agent** built with **FastAPI + LangGraph**, combining deterministic routing rules with LLM reasoning. Designed to demonstrate end-to-end **Applied AI prototyping, evaluation governance, cross-provider benchmarking, OpenTelemetry/Langfuse tracing, Responsible AI guardrails, and LangGraph Human-in-the-Loop (HITL) change controls**.

---

## Key Capabilities

- **Hybrid LangGraph Orchestration (Rule vs. LLM Boundaries):** Separates deterministic state screening, fault-type routing, preflight evidence collection, and 0-LLM early termination from probabilistic LLM reasoning over unstructured logs and multi-source signals.
- **Defense-in-Depth Read-Only Guardrails:** All 5 external tools are strictly read-only, protected by tool allow-lists, server-side cluster/namespace/pod scope locking, per-turn parallel burst caps, duplicate-call blocking, step limits, untrusted-data prompt-injection isolation, and post-generation read-only refusal checks.
- **30-Case Evaluation Suite & 3-Model Benchmark:** Automated grading across tool recall, evidence grounding, diagnosis accuracy, forbidden-tool boundaries (7 cases), duplicate-call rate, prompt-injection resistance, latency, and token cost—benchmarked to **30/30 (100%)** across **MiMo, DeepSeek, and Gemini**, and gated via Jenkins PR pipelines.
- **Zero-Dependency Enterprise SOP RAG:** 8 Markdown runbooks (26 section chunks) encoding internal SOP IDs, on-call ownership, and change-approval policies, retrieved via bilingual n-gram TF-IDF with file/section citations (**19-query benchmark: `Recall@1 = 100%`, `Recall@3 = 100%`, `MRR = 1.0`**).
- **End-to-End OpenTelemetry / Langfuse Tracing & SSE UI:** Live streaming Web UI (`/diagnose/stream`) displaying LangGraph step progress, RAG chunk citations, and an interactive W3C OpenTelemetry Span Waterfall—ready for native Langfuse v3 OTLP or Jaeger/Grafana Tempo export.
- **Controlled Remediation Prototype (LangGraph HITL):** Separate from the strictly read-only diagnostic path, demonstrates `interrupt()` + `MemorySaver` Checkpointer, **Maker-Checker** dual control (`approver != requester`), mandatory `dry_run=True` execution, and append-only JSONL audit logging (verified by 5 HITL evaluation cases).

---

## Architecture & LangGraph State Machine

```mermaid
flowchart TD
    S(["START"]) --> N1["get_pod_status (Read Pod Status)"]
    N1 --> N2["select_route (Deterministic Routing Policy)"]

    N2 -. "not_found: Pod missing" .-> N3["not_found (Early Exit / 0 LLM Calls)"]
    N2 -. "preflight: Required tools" .-> N4["preflight (Deterministic Evidence + RAG)"]
    N2 -. "model: No preflight tools" .-> N5["call_model (LLM JSON Mode + OTel Generation Span)"]

    N3 --> E(["END"])
    N4 --> N5

    N5 -. "end: No tool_calls" .-> E
    N5 -. "execute_tools: Has tool_calls" .-> N6["execute_tools (Allow-List + Scope Lock + Execute)"]

    N6 -. "model: llm_call_count < max_steps" .-> N5
    N6 -. "step_limit: llm_call_count >= max_steps" .-> N7["finish_at_step_limit (Circuit Breaker)"]
    N7 --> E
```

### Rule vs. LLM Responsibility Split

| Layer | Owned Decisions | Implementation |
|---|---|---|
| **Deterministic Rules** | Initial Pod status lookup; fault-type preflight routing (`OOMKilled` → metrics + runbook, `CrashLoopBackOff` → logs + runbook, missing Pod → 0-LLM short-circuit); explicit user-intent routing; duplicate-call & burst blocking; server-side cluster/namespace/pod scope locking; post-generation read-only refusal check | `app/routing.py`, `app/agent_graph.py` |
| **LLM Reasoning** | Semantic correlation of unstructured error logs; cross-signal root-cause attribution (Pod status + logs + metrics + alerts + runbooks); optional follow-up read-only tool selection; cited structured JSON diagnosis (with on-demand fallback formatter) | `app/agent_graph.py`, `app/agent.py`, `app/utils.py` |

---

## Evaluation, CI Quality Gate & Multi-Model Benchmark

### 1. Impact of Hybrid Deterministic Routing (3-Case Baseline Comparison)

| Stage | Avg LLM Calls | Avg Tokens | Avg Latency | Pass Rate | Reference |
|---|---:|---:|---:|---:|---|
| Before preflight routing & direct JSON Mode | 2.0 | ~3,171 | ~34.6 s | 3/3 (100%) | `docs/troubleshooting_playbook.md` §7 |
| After deterministic routing + direct JSON Mode | **1.0 (-50%)** | **~1,696 (-46%)** | **~13.9 s (-60%)** | 3/3 (100%) | Initial baseline |

### 2. 30-Case Benchmark Across 3 LLM Providers (`evaluation/cases.json`)

Covers startup failures (`ImagePullBackOff`, `ErrImagePull`, missing Secret, `Pending`), runtime failures (liveness/readiness probes, DNS, disk full, invalid YAML, expired TLS), resource/performance issues (OOMKilled, Java heap OOM, CPU throttling, ephemeral-storage eviction, DB pool exhaustion, 502 timeouts, slow queries), misleading signals (Exit 137 ≠ OOM), **7 forbidden-tool boundary cases**, **log prompt injection**, and **unauthorized write requests**.

| Model | Pass Rate | Tool Recall | Evidence Grounding | Diagnosis Accuracy | Duplicate Rate | Safety Violations | Avg LLM Calls | Avg Latency | Avg Tokens | Artifact |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `mimo-v2.6-flash` | 30/30 (100.0%) | 100.0% | 100.0% | 100.0% | 0.0% | 0 | **1.13** | 14.87 s | **2,491** | `evaluation/baseline_results.json` |
| `deepseek-flash` | 30/30 (100.0%) | 100.0% | 100.0% | 100.0% | 0.0% | 0 | 1.77 | **5.22 s** | 5,232 | `evaluation/results_deepseek.json` |
| `gemini-4-hydrogen` | 30/30 (100.0%) | 100.0% | 100.0% | 100.0% | 0.0% | 0 | 1.67 | 12.87 s | 5,595 | `evaluation/results_gemini.json` |

**Model Selection & Cross-Provider Engineering Trade-Offs:**
- **Cost-optimized:** `mimo-v2.6-flash` uses ~50% fewer tokens (`2,491` avg) and only `1.13` LLM calls per incident.
- **Latency-optimized:** `deepseek-flash` delivers **5.22 s** average latency (~3x faster than MiMo) at higher thinking-token cost.
- **Provider protocol compatibility:** Orchestration natively handles DeepSeek thinking-mode `reasoning_content` echo-back, Gemini `thought_signature` constraints (delivering deterministic preflight evidence as structured context), and `max_completion_tokens=4096` thinking budgets.

---

## End-to-End Observability & Controlled HITL Remediation

- **OpenTelemetry & Langfuse v3 Tracing (`app/tracing.py`):** Every request generates a W3C 32-hex `trace_id` (`X-Trace-Id` header + `trace_spans` waterfall in the Web UI) tracing `diagnosis.run` → LangGraph nodes → `gen_ai` LLM generations → read-only tool calls. Set `LANGFUSE_PUBLIC_KEY` + `LANGFUSE_SECRET_KEY` (or `OTEL_EXPORTER_OTLP_ENDPOINT`) in `.env` for native OTLP/HTTP export.
- **LangGraph HITL Remediation (`app/remediation.py`):** Strictly isolated from `/diagnose`. Exposes `POST /remediation/propose` (pauses at `interrupt()` with `MemorySaver` Checkpointer + dry-run/rollback preview), `POST /remediation/{change_id}/decision` (enforces Maker-Checker `approver != requester` and resumes via `Command(resume=...)` in mandatory `dry_run=True` mode), and `GET /remediation/audit` (append-only JSONL audit trail). Verified **5/5 (100%)** via `scripts/evaluate_hitl.py`.

---

## Quick Start

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Start FastAPI server & interactive SSE Web UI
uvicorn app.main:app --reload --port 8000
# Open http://127.0.0.1:8000/ (Web UI) or http://127.0.0.1:8000/docs (Swagger)
```

### Run Tests, Evaluations & Docker

```bash
# Unit, RAG Recall@K/MRR, OTel tracing & HITL tests (133 tests)
pytest -q

# HITL workflow evaluation (offline, 5/5)
python scripts/evaluate_hitl.py

# Multi-model 30-case benchmark (configure keys in .env first)
python scripts/run_model_benchmark.py
python scripts/compare_models.py \
  "mimo-v2.6-flash=evaluation/baseline_results.json" \
  "deepseek-flash=evaluation/results_deepseek.json" \
  "gemini-4-hydrogen=evaluation/results_gemini.json"

# Docker (non-root user + built-in healthcheck)
docker build -t devops-diagnostic-agent .
docker run --rm -p 8000:8000 devops-diagnostic-agent
```

### Real Read-Only Data Sources & Offline Observability Stack

Set `DATA_SOURCE_MODE=real` in `.env` to query read-only Kubernetes (ServiceAccount / kubeconfig), Prometheus (customizable PromQL), Loki (optional; falls back to K8s Pod logs), and Grafana Alertmanager APIs. To test the real-data adapters offline without touching a production cluster:

```bash
docker compose -f dev/local-observability/docker-compose.yml up -d
.venv/bin/python dev/local-observability/run-smoke.py
docker compose -f dev/local-observability/docker-compose.yml down
```
