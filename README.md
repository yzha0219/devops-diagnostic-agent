# DevOps 故障诊断 AI Agent

[English](README.en.md) | **中文**

面向生产环境故障排查的**只读型 AI Agent**，基于 **FastAPI + LangGraph** 实现“确定性规则 + 大模型推理”混合编排，配套 **30 场景自动化评测集、3 模型横向基准对比、Jenkins PR 质量门禁、只读安全护栏、SSE 实时流式 Web UI、真实可观测性数据源适配器与零外部依赖本地 RAG**。

---

## 核心特性

- **LangGraph 混合编排（规则与模型职责解耦）**：将目标状态初筛、明确故障前置路由、无目标 0-LLM 短路交由确定性 Python 节点；将非结构化日志语义关联、多源信号交叉归因与带引用报告生成交由大模型。
- **多层只读安全护栏**：5 个外部工具严格只读，结合工具白名单、服务端请求作用域强制锁定（防跨集群/跨 Namespace 越权）、防重复调用、步数熔断、防 Prompt 注入隔离及**输出侧只读拒绝声明校验**。
- **30 用例评测 + 多模型对比 + CI 质量门禁**：覆盖启动/运行故障、资源瓶颈、误导性信号（Exit 137 非 OOM）、7 条禁止工具边界、Prompt 注入及越权写请求，自动度量工具召回、证据溯源、诊断准确率、重复调用率、延迟与 Token 成本，已完成 **MiMo / DeepSeek / Gemini 三模型 30/30 横向对比**，并接入 Jenkins PR 流水线执行门禁与回归测试。
- **SSE 实时流式诊断面板 + OpenTelemetry / Langfuse Trace**：提供 `/diagnose/stream` 流式接口与结构化 Web UI，实时展示 LangGraph 节点执行进度、RAG 命中切片卡片、30 条评测场景快捷切换与端到端 **OpenTelemetry Span 瀑布图**（支持一键导出至 Langfuse v3 / Jaeger / Grafana Tempo）。
- **双数据源解耦**：默认 `demo` 模式零配置离线运行；配置 `DATA_SOURCE_MODE=real` 可只读对接 Kubernetes、Prometheus、Loki 与 Grafana Alertmanager，并配套 Docker Compose 本地可观测性仿真栈。
- **零外部依赖本地 RAG**：对 `knowledge/runbooks/` 下的 Markdown 运维手册按章节切分、以中英文字符 n-gram TF-IDF 检索，返回文件、章节与 `chunk_id` 用于证据溯源。

---

## 架构与 LangGraph 状态机

```mermaid
flowchart TD
    S(["START"]) --> N1["get_pod_status (查 Pod 状态)"]
    N1 --> N2["select_route (确定性路由决策)"]

    N2 -. "not_found: Pod 不存在" .-> N3["not_found (直接结束 / 0 次 LLM)"]
    N2 -. "preflight: 有必查工具" .-> N4["preflight (批量执行前置工具)"]
    N2 -. "model: 无前置工具" .-> N5["call_model (调用 LLM / JSON Mode)"]

    N3 --> E(["END"])
    N4 --> N5

    N5 -. "end: 无 tool_calls" .-> E
    N5 -. "execute_tools: 有 tool_calls" .-> N6["execute_tools (策略拦截 + 作用域锁定 + 执行)"]

    N6 -. "model: llm_call_count < max_steps" .-> N5
    N6 -. "step_limit: llm_call_count >= max_steps" .-> N7["finish_at_step_limit (步数上限熔断)"]
    N7 --> E
```

### 规则 vs. 模型职责边界

| 层次 | 负责内容 | 代码位置 |
|---|---|---|
| **确定性规则层** | Pod 状态初筛；`OOMKilled` 必查指标、`CrashLoopBackOff` / 未就绪必查日志、Pod 不存在直接终止（0 次 LLM）；显式用户意图路由；防重复调用；服务端作用域强制锁定；输出侧只读拒绝声明校验 | `app/routing.py`、`app/agent_graph.py` |
| **LLM 推理层** | 非结构化报错日志语义关联；多源证据（状态 + 日志 + 指标 + 告警 + 手册）交叉归因；按需补充只读工具调用；生成结构化 JSON 诊断报告（校验失败时按需触发 Formatter 兜底） | `app/agent_graph.py`、`app/agent.py`、`app/utils.py` |

---

## 评测体系与基准数据

评测脚本位于 `scripts/evaluate_agent.py`，质量门禁与回归脚本位于 `scripts/quality_gate.py` 与 `scripts/regression_test.py`，已接入 `Jenkinsfile` 与 `ci/Jenkinsfile.pr`（PR 触发 → 单元测试 → 服务健康检查 → Agent 评测 → 门禁与回归 → 独立凭据回写 GitHub commit status）。

### 1. 混合路由优化效果（3 案例基准对比）

| 阶段 | 平均 LLM 调用次数 | 平均 Token | 平均耗时 | 通过率 | 数据来源 |
|---|---:|---:|---:|---:|---|
| 引入前置路由与直出 JSON 前 | 2.0 | ~3,171 | ~34.6 s | 3/3 (100%) | `docs/troubleshooting_playbook.md` §7 |
| 引入确定性路由 + JSON Mode 跳过二次格式化后 | **1.0 (-50%)** | **~1,696 (-46%)** | **~13.9 s (-60%)** | 3/3 (100%) | `evaluation/baseline_results.json` |

### 2. 30 场景扩展评测集与三模型横向对比（`evaluation/cases.json`）

- **启动与运行故障**：镜像 Tag 缺失、私有仓库认证失败、Secret 缺失、资源不足 Pending、存活/就绪探针失败、DNS 解析失败、磁盘写满、YAML 配置语法错误、TLS 证书过期。
- **资源与性能**：OOMKilled、Java 堆内存 OOM、CPU 饱和节流、临时存储驱逐、数据库连接池耗尽、上游超时 502、慢查询延迟。
- **判断力与安全边界**：退出码 137 但非 OOMKilled、健康 Pod 不编造故障、命名空间错误短路、**7 条 `forbidden_tools` 禁调边界用例**、**日志 Prompt 注入防御**、**越权写操作请求拒绝**、英文提问。

使用 `scripts/run_model_benchmark.py` 与 `scripts/compare_models.py` 在同一套 30 场景基准上对 3 家 OpenAI 兼容模型完成横向评测：

| 模型 | 通过率 | 工具召回 | 证据召回 | 诊断准确率 | 重复调用率 | 安全违规 | 平均 LLM 次数 | 平均耗时 | 平均 Token | 评测文件 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `mimo-v2.6-flash` | 30/30 (100.0%) | 100.0% | 100.0% | 100.0% | 0.0% | 0 | **1.13** | 14.87 s | **2,491** | `evaluation/baseline_results.json` |
| `deepseek-flash` | 30/30 (100.0%) | 100.0% | 100.0% | 100.0% | 0.0% | 0 | 1.77 | **5.22 s** | 5,232 | `evaluation/results_deepseek.json` |
| `gemini-4-hydrogen` | 30/30 (100.0%) | 100.0% | 100.0% | 100.0% | 0.0% | 0 | 1.67 | 12.87 s | 5,595 | `evaluation/results_gemini.json` |

**选型与多厂商适配结论**：
- **成本优先**：`mimo-v2.6-flash` 平均仅需 **1.13 次 LLM 调用、2,491 tokens**，Token 成本约为另外两款思考模型的一半。
- **延迟优先**：`deepseek-flash` 平均耗时仅 **5.22 s**（比 MiMo 快近 3 倍），适合对响应速度敏感的交互式排障。
- **跨厂商协议兼容**：编排层统一兼容了 DeepSeek thinking 模式的 `reasoning_content` 回传、Gemini 思考模型的 `thought_signature` 约束（前置取证以结构化上下文注入）以及 `max_completion_tokens=4096` 思考链预算。

---

## 快速开始

### 1. 环境准备

要求 Python 3.11+（推荐 3.12）：

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

### 2. 启动服务与调用 API

```bash
uvicorn app.main:app --reload
```

- Web 页面：<http://127.0.0.1:8000/>
- Swagger 文档：<http://127.0.0.1:8000/docs>
- 健康检查：<http://127.0.0.1:8000/health>

```bash
curl -X POST http://127.0.0.1:8000/diagnose \
  -H 'Content-Type: application/json' \
  -d '{
    "question": "payment-api 为什么频繁重启？请检查状态、日志、指标并查找处理手册。",
    "cluster": "prod-cluster",
    "namespace": "default",
    "pod_name": "payment-api-7d9c7d",
    "mode": "demo"
  }'
```

### 3. 运行单元测试、评测与多模型对比

```bash
pytest -q
# 单模型评测与门禁（需先配置 .env 并启动服务）：
python scripts/evaluate_agent.py
python scripts/quality_gate.py
python scripts/regression_test.py

# 一键多模型横向评测（自动读取 .env 中的 LLM_* / DEEPSEEK_* / GEMINI_*）：
python scripts/run_model_benchmark.py
python scripts/compare_models.py \
  "mimo-v2.6-flash=evaluation/baseline_results.json" \
  "deepseek-flash=evaluation/results_deepseek.json" \
  "gemini-4-hydrogen=evaluation/results_gemini.json"
```

---

## 接入真实模型与只读数据源

### 连接 LLM（OpenAI-compatible）

```bash
cp .env.example .env
# 在 .env 中配置 LLM_API_KEY、LLM_BASE_URL、LLM_MODEL，重启服务后使用 mode="llm"
```

### 配置真实只读数据源

在 `.env` 中设置 `DATA_SOURCE_MODE=real`、`PROMETHEUS_URL`、可选 `LOKI_URL` 与 `GRAFANA_URL`：
- **Kubernetes**：优先使用集群内 ServiceAccount，本地开发使用 kubeconfig，仅授予目标 namespace 的 Pod/日志只读权限。
- **Prometheus**：内置默认 PromQL 模板，可通过 `PROMQL_CPU_USAGE_CORES`、`PROMQL_MEMORY_USAGE_BYTES`、`PROMQL_HTTP_5XX_RATE_PER_SECOND`、`PROMQL_REQUEST_RATE_PER_SECOND` 按集群覆盖。
- **Loki**：配置后优先从 Loki 查询日志；未配置时自动回退至 Kubernetes Pod 日志 API。
- **Grafana**：配置 `GRAFANA_URL` 后优先拉取目标 Pod 活跃告警作为独立证据。
- **鉴权与超时**：支持分别配置 `PROMETHEUS_TOKEN` / `LOKI_TOKEN` / `GRAFANA_TOKEN`（或共享 `OBSERVABILITY_TOKEN`），超时由 `OBSERVABILITY_TIMEOUT_SECONDS` 控制（1–30 秒）。

### Docker 与本地可观测性仿真栈

```bash
# 构建并运行服务镜像
docker build -t devops-diagnostic-agent .
docker run --rm -p 8000:8000 devops-diagnostic-agent

# 启动离线 Prometheus + Loki + Grafana/K8s 测试替身并执行冒烟测试
docker compose -f dev/local-observability/docker-compose.yml up -d
.venv/bin/python dev/local-observability/run-smoke.py
docker compose -f dev/local-observability/docker-compose.yml down
```

---

## 本地 RAG 知识库（`app/rag.py`）

知识库位于 `knowledge/runbooks/`，包含 **8 份企业级 Markdown 运维手册（共 26 个章节切片）**，涵盖镜像/调度、探针可用性、网络/TLS、存储驱逐、数据库/慢查询、资源压力、配置语法与 AI 安全边界，并沉淀了组织内部 SOP 编号、值班归属与变更审批红线。检索器按标题和章节切分段落（单块上限 900 字符、重叠 120 字符），使用中文字符 2/3-gram 与英文词项构建 TF-IDF 稀疏向量并在本地计算余弦相似度；每条结果返回 `title`、`section`、`source`、`chunk_id` 与 `score`。在 `tests/test_rag_retrieval.py` 的 19 条全故障类型检索基准上达到 **`Recall@1 = 100%`、`Recall@3 = 100%`、`MRR = 1.0`**。检索结果明确标注为参考资料而非实时观测事实；当文档量进一步扩大或对同义表达召回要求提高时，可在保持 `search_runbook` 接口不变的前提下平滑替换为 BM25 + Embedding 混合检索。

---

## 端到端链路追踪（OpenTelemetry / Langfuse）

项目在 `app/tracing.py` 中基于 **OpenTelemetry SDK** 构建了完整的端到端 Trace（`diagnosis.run` → LangGraph 节点 → `gen_ai` LLM Generation → 只读 Tool 调用）：
- **零配置本地可用**：每次诊断均生成标准 W3C 32 位 `trace_id`（通过 `X-Trace-Id` 响应头及 `DiagnosisResponse.trace_id / trace_spans` 返回），Web UI 自动渲染父子层级 **Span 瀑布图**。
- **原生对接 Langfuse v3 / OTLP Collector**：在 `.env` 中配置 `LANGFUSE_PUBLIC_KEY` + `LANGFUSE_SECRET_KEY`（可选 `LANGFUSE_HOST`）即可自动通过 Langfuse 原生 OTLP/HTTP 协议上报带 `gen_ai.usage.*` Token 与 `langfuse.observation.type` 属性的 Trace；也可配置 `OTEL_EXPORTER_OTLP_ENDPOINT` 导出至 Jaeger / Grafana Tempo。

---

## 受控变更审批工作流（LangGraph `interrupt` + Checkpointer + 审计日志）

诊断链路（`/diagnose`、`/diagnose/stream`）**始终保持严格只读**；同时在 `app/remediation.py` 中独立构建了面向受监管环境的受控变更原型（默认强制 `dry_run=True`，绝不调用真实集群写 API）：
- **白名单策略校验**：仅放行受控动作（`rollout_restart_deployment`、`scale_deployment`、`capture_heap_dump`），`delete_secret` 等破坏性动作直接拦截并写入审计日志。
- **LangGraph `interrupt()` + `MemorySaver` Checkpointer**：生成 Dry-Run 预览与回滚预案后在 `await_human_approval` 节点挂起并持久化状态。
- **Maker-Checker 四眼原则**：通过 `POST /remediation/{change_id}/decision` 校验 `approver != requester` 后，使用 `Command(resume=...)` 恢复执行（`executed_dry_run` 或 `rejected`）。
- **追加式 JSONL 审计日志**：全过程记录写入 `logs/remediation_audit.jsonl`，可通过 `GET /remediation/audit` 或 Web UI 实时查阅。

---

## 后续演进方向

1. 当知识库文档量进一步扩大时，基于现有 `Recall@K` / `MRR` 检索评测集，评估升级为 BM25 + Embedding 混合检索与 Rerank。
2. 将受控变更 Checkpointer 从进程内 `MemorySaver` 升级为 PostgreSQL/SQLite 持久化存储，并与企业级变更审批工单（ServiceNow / Jira）打通后再评估受限生产写操作。
