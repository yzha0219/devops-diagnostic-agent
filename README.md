# DevOps 故障诊断 Agent（MVP）

这是一个面向学习与面试展示的、可在本地运行的 DevOps 故障诊断 Agent。第一版使用**模拟数据**，不会连接或修改真实 Kubernetes 集群。

## 当前功能

- FastAPI HTTP API 与一个简单的中文网页。
- 5 个只读工具：Pod 状态、Pod 日志、监控指标、Grafana 告警和运维知识库检索。
- `demo` 模式：无 API Key 也能运行，用固定演示数据走完工具调用链路。
- `llm` 模式：可选接入支持 OpenAI-compatible Chat Completions + tool calling 的模型服务。
- 数据源默认使用 `demo` fixture；可配置为 `real`，只读查询 Kubernetes、Prometheus，并可选使用 Loki 查询日志。
- 可选配置 Grafana 后，LLM 诊断会先读取与目标 Pod 相关的活跃告警，并把告警作为独立证据。
- 工具白名单、基础参数限制、最大 Agent 步骤数。
- pytest 自动化测试。

> `search_runbook` 使用本地 TF-IDF 稀疏向量检索 Markdown 运维手册，并把相关段落、文件和章节来源交给 Agent 作为生成上下文。此实现无需外部模型或向量数据库；语义召回能力有限，后续可替换为 Embedding 向量检索。

## 环境要求

- Python 3.11 或更高版本（推荐 Python 3.12）
- macOS、Linux 或 Windows

## 1. 创建虚拟环境并安装依赖

```bash
cd devops-diagnostic-agent
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Windows PowerShell 激活方式：

```powershell
.venv\\Scripts\\Activate.ps1
```

## 2. 启动服务

```bash
uvicorn app.main:app --reload
```

打开以下地址：

- 网页：<http://127.0.0.1:8000/>
- Swagger API 文档：<http://127.0.0.1:8000/docs>
- 健康检查：<http://127.0.0.1:8000/health>

## 3. 调用诊断 API

```bash
curl -X POST http://127.0.0.1:8000/diagnose \\
  -H 'Content-Type: application/json' \\
  -d '{
    "question": "payment-api 为什么频繁重启？请检查状态、日志、指标并查找处理手册。",
    "cluster": "prod-cluster",
    "namespace": "default",
    "pod_name": "payment-api-7d9c7d",
    "mode": "demo"
  }'
```

期望观察到：

- `summary` 提示 Pod 为 `CrashLoopBackOff`，日志里出现数据库认证失败。
- `evidence` 有 4 类证据。
- `tool_calls` 记录调用了哪些工具以及参数。
- `recommendations` 给出先核对 Secret 引用、凭据轮换记录和数据库认证日志等只读排查建议。

这些是**预设的模拟数据**，不是实际集群观测结果。

## 4. 运行测试

在项目根目录执行：

```bash
pytest -q
```

## 5. 可选：连接真实模型

复制环境变量模板：

```bash
cp .env.example .env
```

将 `.env` 中的 `LLM_API_KEY`、`LLM_BASE_URL` 和 `LLM_MODEL` 设置为你的模型服务提供的值。应用会通过 `python-dotenv` 自动加载项目根目录的 `.env` 文件。

修改 `.env` 后重启服务即可。也可以直接通过环境变量配置：

```bash
export LLM_API_KEY='你的 API Key'
export LLM_BASE_URL='你的 OpenAI-compatible API 地址'
export LLM_MODEL='该服务支持的模型名'
uvicorn app.main:app --reload
```

然后在网页中选 `LLM` 模式，或在请求 JSON 中设置 `"mode": "llm"`。

不要把 Key 提交到 Git，也不要在真实生产环境中直接接入具有写权限的工具。

## 6. 配置真实只读数据源

复制 `.env.example` 中的数据源设置到 `.env`，配置 `DATA_SOURCE_MODE=real`、`PROMETHEUS_URL` 和可选的 `LOKI_URL`。Kubernetes 客户端优先使用集群内 ServiceAccount；本地开发时使用当前 kubeconfig（也可通过 `KUBECONFIG` 指定）。给该身份只授予目标 namespace 的 Pod 和 Pod 日志读取权限。

Prometheus 指标查询使用项目内的默认 PromQL 模板，按 `namespace` 与 `pod` 标签筛选。不同集群的指标名或标签可能不同，可用 `PROMQL_CPU_USAGE_CORES`、`PROMQL_MEMORY_USAGE_BYTES`、`PROMQL_HTTP_5XX_RATE_PER_SECOND` 和 `PROMQL_REQUEST_RATE_PER_SECOND` 覆盖查询。若配置 Loki，Pod 日志会从 Loki 查询；否则从 Kubernetes Pod 日志 API 查询。

Prometheus、Loki、Grafana 可分别配置 `PROMETHEUS_TOKEN` / `LOKI_TOKEN` / `GRAFANA_TOKEN`；也可设置共享的 `OBSERVABILITY_TOKEN`。Grafana 使用服务账号 Token 和内置 Alertmanager 的只读告警接口；令牌只需具备读取告警实例的权限。默认 Alertmanager UID 为 `grafana`，如使用其他 UID 可通过 `GRAFANA_ALERTMANAGER_UID` 指定。网络超时由 `OBSERVABILITY_TIMEOUT_SECONDS` 控制（1–30 秒）。LLM 模式在配置 `GRAFANA_URL` 后会先查活跃告警；未配置时跳过此步骤。当前是诊断时拉取告警作为上下文，不会由 Grafana webhook 自动触发诊断。Demo 数据源使用 fixture。真实模式仅包含只读查询，不应向 Agent 授予集群写权限。

## 7. Docker 运行

```bash
docker build -t devops-diagnostic-agent .
docker run --rm -p 8000:8000 devops-diagnostic-agent
```

## 8. 本地真实数据源适配器测试

本地测试栈位于 `dev/local-observability`，包含 Prometheus、Loki、Grafana Alertmanager API 测试替身、固定指标 exporter 和 Kubernetes API 测试替身；它不会访问真实集群。启动后，在项目根目录运行：

```bash
docker compose -f dev/local-observability/docker-compose.yml up -d
.venv/bin/python dev/local-observability/run-smoke.py
pytest -q
```

Prometheus、Loki、Grafana API 和 Kubernetes 测试 API 分别映射到本机 `19090`、`13100`、`13000` 和 `18001`。测试通过后可用以下命令停止并清理容器：

```bash
docker compose -f dev/local-observability/docker-compose.yml down
```

## 架构概览

```text
用户 / Web UI
    |
    v
FastAPI /diagnose
    |
    v
LangGraph StateGraph（Demo 保持确定性流程；LLM 模式按图状态运行）
    |
    +--> get_pod_status   (模拟 Kubernetes)
    +--> get_active_alerts (可选 Grafana 告警)
    +--> get_pod_logs     (模拟日志)
    +--> query_metrics    (模拟 Prometheus)
    +--> search_runbook   (本地 TF-IDF 运维知识库检索，返回来源)
    |
    v
汇总摘要、可能原因、建议、证据、工具调用记录
```

### Agent 路由规则

LLM 模式由 `app/agent_graph.py` 的 LangGraph `StateGraph` 编排，节点分别处理 Pod 状态、路由、前置查询、模型调用和工具执行；`app/routing.py` 提供路由规则。Pod 不存在时直接结束并停止后续查询；配置 Grafana 时先查活跃告警；`OOMKilled` 必须查指标；`CrashLoopBackOff` 必须查日志；其他状态由模型根据证据选择只读工具。路由会阻止重复执行已成功的工具。`max_steps` 限制模型交互轮数，前置查询单独执行并计入工具调用指标。

## 下一阶段路线

1. 用 `kubectl` 或 Kubernetes Python client 实现只读的真实 Pod 查询。
2. 对接 Prometheus HTTP API 和日志平台查询 API。
3. 为本地 RAG 增加检索评测；按需要再接入 Embedding 与向量数据库以提升语义召回。
4. 增加可观测性：每个请求的耗时、模型用量、工具失败率和 trace ID。
5. 建立 30–50 个故障案例，量化工具选择成功率、诊断正确率、延迟和成本。
6. 任何重启、删除、修改配置等写操作都应保持关闭，直到有明确的权限、审计和人工审批设计。

### 本地 RAG 知识库

将运维手册以 Markdown 文件放在 `knowledge/runbooks/`。检索器按标题和章节切分段落，使用中文字符 n-gram 与英文词项构建 TF-IDF 稀疏向量，并在本地计算相似度；每条结果包含 `source`、`section` 和 `chunk_id`，可用于在诊断建议中引用。无需下载模型或启动向量数据库。修改手册后下次检索会重新读取文件。

检索结果是一般运维知识，不代表当前集群观测；Agent 应继续以 Kubernetes、Prometheus、日志和 Grafana 工具结果作为实时证据。该轻量检索适合当前小型知识库，若文档量或同义表达召回要求提高，再评估 Embedding 检索。
