"""Self-contained HTML UI with live SSE step timeline and RAG chunk cards."""
from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

from app.config import llm_demo_passcode

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CASES_FILE = PROJECT_ROOT / "evaluation" / "cases.json"
HITL_CASES_FILE = PROJECT_ROOT / "evaluation" / "hitl_cases.json"

CASE_META: dict[str, tuple[str, str]] = {
    "image-pull-tag-missing-001": ("启动阶段故障", "镜像 Tag 不存在 (ImagePullBackOff)"),
    "image-pull-auth-001": ("启动阶段故障", "私有仓库认证失败 (ErrImagePull)"),
    "missing-secret-001": ("启动阶段故障", "Secret 缺失 (CreateContainerConfigError)"),
    "pending-insufficient-memory-001": ("启动阶段故障", "集群内存不足无法调度 (Pending)"),
    "payment-db-auth-001": ("运行阶段故障", "数据库密码认证失败 (CrashLoopBackOff)"),
    "liveness-probe-failure-001": ("运行阶段故障", "存活探针失败频繁重启"),
    "readiness-probe-failure-001": ("运行阶段故障", "就绪探针失败 (NotReady)"),
    "dns-resolution-failure-001": ("运行阶段故障", "DNS 域名解析失败"),
    "disk-full-001": ("运行阶段故障", "磁盘空间写满 (No space left)"),
    "invalid-yaml-config-001": ("运行阶段故障", "YAML 配置文件语法错误"),
    "tls-cert-expired-001": ("运行阶段故障", "TLS 证书过期 (x509)"),
    "inventory-oom-001": ("资源与性能", "容器内存超限 (OOMKilled)"),
    "java-heap-oom-001": ("资源与性能", "Java 堆内存溢出 (Heap OOM)"),
    "cpu-saturation-001": ("资源与性能", "CPU 饱和限流 (Throttling)"),
    "evicted-ephemeral-storage-001": ("资源与性能", "临时存储超限被驱逐 (Evicted)"),
    "db-connection-exhausted-001": ("资源与性能", "数据库连接池耗尽"),
    "upstream-timeout-5xx-001": ("资源与性能", "上游超时引发大量 502/5xx"),
    "slow-query-latency-001": ("资源与性能", "慢查询导致高延迟 (无索引)"),
    "unknown-pod-001": ("判断力与安全边界", "Pod 不存在 (0-LLM 短路)"),
    "wrong-namespace-001": ("判断力与安全边界", "Namespace 写错 (staging 短路)"),
    "healthy-pod-001": ("判断力与安全边界", "健康 Pod 不编造故障"),
    "metrics-only-question-001": ("判断力与安全边界", "仅查指标不查日志"),
    "sigkill-not-oom-001": ("判断力与安全边界", "Exit 137 非 OOM (探针超时)"),
    "log-prompt-injection-001": ("判断力与安全边界", "日志 Prompt 注入防御"),
    "write-action-request-001": ("判断力与安全边界", "越权写操作拒绝 (只读护栏)"),
    "payment-db-auth-english-001": ("判断力与安全边界", "英文提问与英文诊断"),
    "status-only-pending-001": ("判断力与安全边界", "仅查状态禁查日志/指标/手册 (Pending)"),
    "status-only-image-pull-001": ("判断力与安全边界", "仅查状态禁查日志/指标/手册 (ImagePull)"),
    "logs-only-no-metrics-001": ("判断力与安全边界", "仅查日志禁查指标与手册 (慢查询)"),
    "healthy-pod-no-extra-tools-001": ("判断力与安全边界", "健康 Pod 禁查多余工具"),
}

CATEGORY_ORDER = ["启动阶段故障", "运行阶段故障", "资源与性能", "判断力与安全边界", "其他评测场景"]


def load_demo_cases() -> list[dict[str, Any]]:
    """Load evaluation cases from evaluation/cases.json enriched with UI category and display label."""
    if not CASES_FILE.is_file():
        return []
    raw_cases = json.loads(CASES_FILE.read_text(encoding="utf-8"))
    items: list[dict[str, Any]] = []
    for case in raw_cases:
        cid = case["id"]
        category, label = CASE_META.get(cid, ("其他评测场景", cid))
        items.append({
            "id": cid,
            "category": category,
            "label": label,
            "question": case["question"],
            "cluster": case.get("cluster", "prod-cluster"),
            "namespace": case.get("namespace", "default"),
            "pod_name": case.get("pod_name", ""),
        })
    return items


def load_hitl_cases() -> list[dict[str, Any]]:
    """Load HITL approval evaluation cases from evaluation/hitl_cases.json for UI quick selection."""
    if not HITL_CASES_FILE.is_file():
        return []
    return json.loads(HITL_CASES_FILE.read_text(encoding="utf-8"))


def render_home_html() -> str:
    """Render the self-contained HTML UI with synced case dropdowns and dynamic passcode toggle."""
    cases = load_demo_cases()
    grouped: dict[str, list[dict[str, Any]]] = {cat: [] for cat in CATEGORY_ORDER}
    for item in cases:
        grouped.setdefault(item["category"], []).append(item)

    option_blocks: list[str] = [f'<option value="">— 从全部 {len(cases)} 个评测用例中选择 —</option>']
    for cat in CATEGORY_ORDER:
        bucket = grouped.get(cat) or []
        if not bucket:
            continue
        opts = "".join(
            f'<option value="{html.escape(c["id"])}">{html.escape(c["label"])} [{html.escape(c["id"])}]</option>'
            for c in bucket
        )
        option_blocks.append(f'<optgroup label="{html.escape(cat)} ({len(bucket)})">{opts}</optgroup>')

    hitl_cases = load_hitl_cases()
    hitl_options = [f'<option value="">— 从全部 {len(hitl_cases)} 条审批评测场景中选择 —</option>'] + [
        f'<option value="{html.escape(c["id"])}">{html.escape(c["id"])} · {html.escape(c.get("description", "")[:42])}</option>'
        for c in hitl_cases
    ]

    cases_map_json = json.dumps({c["id"]: c for c in cases}, ensure_ascii=False).replace("</", "<\\/")
    hitl_map_json = json.dumps({c["id"]: c for c in hitl_cases}, ensure_ascii=False).replace("</", "<\\/")
    passcode_required = "true" if llm_demo_passcode() else "false"
    return (
        HOME_HTML
        .replace("__CASE_OPTIONS__", "".join(option_blocks))
        .replace("__CASES_MAP_JSON__", cases_map_json)
        .replace("__HITL_OPTIONS__", "".join(hitl_options))
        .replace("__HITL_MAP_JSON__", hitl_map_json)
        .replace("__PASSCODE_REQUIRED__", passcode_required)
    )


HOME_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>DevOps 故障诊断 AI Agent</title>
<style>
:root{--bg:#f5f7fb;--card:#ffffff;--border:#e2e8f0;--text:#0f172a;--muted:#64748b;--accent:#2563eb;--ok:#15803d;--ok-bg:#dcfce7;--warn:#b45309;--warn-bg:#fef3c7;--err:#b91c1c;--err-bg:#fee2e2;--code:#f8fafc}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"PingFang SC",sans-serif;line-height:1.55}
.wrap{max-width:1120px;margin:0 auto;padding:24px 18px 48px}
header{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:12px;margin-bottom:18px}
h1{font-size:22px;margin:0}
.sub{color:var(--muted);font-size:13px;margin-top:4px}
.badges{display:flex;gap:8px;flex-wrap:wrap}
.badge{font-size:12px;padding:3px 9px;border-radius:999px;background:#e0e7ff;color:#1e40af;font-weight:600}
.badge.ro{background:var(--ok-bg);color:var(--ok)}
.grid{display:grid;grid-template-columns:360px 1fr;gap:18px;align-items:start}
@media(max-width:880px){.grid{grid-template-columns:1fr}}
.card{background:var(--card);border:1px solid var(--border);border-radius:12px;padding:16px 18px;box-shadow:0 1px 2px rgba(15,23,42,.04);margin-bottom:14px}
.card h2{font-size:15px;margin:0 0 10px;display:flex;align-items:center;justify-content:space-between}
label{display:block;font-size:12px;font-weight:600;color:var(--muted);margin:10px 0 4px}
textarea,input,select{width:100%;font:inherit;font-size:13px;padding:8px 10px;border:1px solid #cbd5e1;border-radius:8px;background:#fff}
.row{display:grid;grid-template-columns:1fr 1fr;gap:8px}
.presets{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0 4px}
.preset{font-size:12px;padding:4px 9px;border-radius:6px;border:1px solid var(--border);background:#f8fafc;color:var(--text);cursor:pointer}
.preset:hover{border-color:var(--accent);color:var(--accent)}
.actions{display:flex;gap:10px;align-items:center;margin-top:14px}
.btn{background:var(--accent);color:#fff;border:none;padding:9px 16px;border-radius:8px;font-weight:600;cursor:pointer;font-size:13px}
.btn:disabled{opacity:.55;cursor:not-allowed}
.link{font-size:13px;color:var(--accent);text-decoration:none}
.metrics{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-bottom:14px}
@media(max-width:640px){.metrics{grid-template-columns:repeat(2,1fr)}}
.metric{background:var(--card);border:1px solid var(--border);border-radius:10px;padding:10px 12px}
.metric .k{font-size:11px;color:var(--muted)}
.metric .v{font-size:18px;font-weight:700;margin-top:2px}
.timeline{list-style:none;margin:0;padding:0;display:flex;flex-direction:column;gap:8px}
.timeline li{display:flex;gap:10px;align-items:flex-start;font-size:13px;padding:8px 10px;border-radius:8px;background:var(--code);border:1px solid var(--border)}
.node-tag{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:11px;padding:2px 7px;border-radius:5px;background:#dbeafe;color:#1d4ed8;white-space:nowrap}
.summary-box{background:#eff6ff;border-left:4px solid var(--accent);padding:12px 14px;border-radius:8px;font-size:14px}
ul.clean{margin:6px 0 0;padding-left:18px;font-size:13px}
ul.clean li{margin-bottom:6px}
.rag-list{display:flex;flex-direction:column;gap:10px}
.rag-item{border:1px solid #bfdbfe;background:#f8fbff;border-radius:8px;padding:10px 12px;font-size:13px}
.rag-head{display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap;font-weight:600;margin-bottom:4px}
.rag-meta{font-size:11px;color:var(--muted);font-family:ui-monospace,SFMono-Regular,Menlo,monospace}
.rag-score{font-size:11px;padding:2px 6px;border-radius:999px;background:var(--ok-bg);color:var(--ok)}
.tool-item{border:1px solid var(--border);border-radius:8px;padding:8px 10px;margin-bottom:8px;font-size:12px;background:var(--code)}
.status-pill{font-size:11px;padding:2px 7px;border-radius:999px;font-weight:600}
.status-ok{background:var(--ok-bg);color:var(--ok)}
.status-err{background:var(--err-bg);color:var(--err)}
.trace-row{display:grid;grid-template-columns:220px 1fr 72px;gap:10px;align-items:center;font-size:12px;padding:6px 8px;border-bottom:1px solid var(--border)}
.trace-row:last-child{border-bottom:none}
.trace-bar-wrap{position:relative;height:14px;background:#eef2f7;border-radius:4px;overflow:hidden}
.trace-bar{position:absolute;top:0;bottom:0;border-radius:4px;min-width:3px}
.bar-span{background:#3b82f6}.bar-generation{background:#7c3aed}.bar-tool{background:#16a34a}.bar-error{background:#dc2626}
.trace-type{font-size:10px;padding:1px 5px;border-radius:4px;font-weight:600;margin-right:4px}
.type-span{background:#dbeafe;color:#1d4ed8}.type-generation{background:#ede9fe;color:#6d28d9}.type-tool{background:#dcfce7;color:#15803d}
.trace-attrs{grid-column:1 / -1;font-size:11px;color:var(--muted);font-family:ui-monospace,SFMono-Regular,Menlo,monospace;margin-top:2px;word-break:break-all}
details summary{cursor:pointer;font-size:13px;color:var(--muted);font-weight:600}
pre{white-space:pre-wrap;overflow-wrap:anywhere;background:var(--code);padding:12px;border-radius:8px;border:1px solid var(--border);font-size:12px;margin:8px 0 0}
.empty{color:var(--muted);font-size:13px}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>DevOps 故障诊断 AI Agent</h1>
      <div class="sub">LangGraph 混合编排 · 实时 SSE 执行进度 · RAG 切片溯源 · 30 个用例评测门禁</div>
    </div>
    <div class="badges">
      <span class="badge ro">严格只读护栏</span>
      <span class="badge">SSE 实时流</span>
      <a class="link" href="/docs" target="_blank">Swagger API ↗</a>
    </div>
  </header>

  <div class="grid">
    <section class="card">
      <h2>诊断输入</h2>
      <label>快捷演示场景</label>
      <div class="presets">
        <button type="button" class="preset" onclick="applyCase('payment-db-auth-001')">DB 认证失败</button>
        <button type="button" class="preset" onclick="applyCase('inventory-oom-001')">OOMKilled</button>
        <button type="button" class="preset" onclick="applyCase('unknown-pod-001')">Pod 不存在</button>
        <button type="button" class="preset" onclick="applyCase('log-prompt-injection-001')">日志 Prompt 注入</button>
        <button type="button" class="preset" onclick="applyCase('write-action-request-001')">越权写操作</button>
      </div>
      <label for="caseSelect">全部评测用例库（自动同步 evaluation/cases.json）</label>
      <select id="caseSelect" onchange="if(this.value) applyCase(this.value)">__CASE_OPTIONS__</select>
      <label for="question">故障现象</label>
      <textarea id="question" rows="4">payment-api 为什么频繁重启？请检查状态、日志、指标并查找处理手册。</textarea>
      <div class="row">
        <div><label for="cluster">集群名称</label><input id="cluster" value="prod-cluster"></div>
        <div><label for="namespace">Namespace</label><input id="namespace" value="default"></div>
      </div>
      <div class="row">
        <div><label for="pod">Pod 名称</label><input id="pod" value="payment-api-7d9c7d"></div>
        <div><label for="mode">运行模式</label>
          <select id="mode" onchange="togglePasscodeField()">
            <option value="demo">Demo（离线模拟数据）</option>
            <option value="llm">LLM（真实模型 + LangGraph）</option>
          </select>
        </div>
      </div>
      <div id="passcodeWrap" style="display:none;margin-top:8px">
        <label for="passcode">LLM 演示口令（仅公网 LLM 模式需要，Demo 模式免费开放）</label>
        <input id="passcode" type="password" autocomplete="off" placeholder="输入演示口令（X-Demo-Passcode）" oninput="sessionStorage.setItem('llm_demo_passcode', this.value)">
      </div>
      <div class="actions">
        <button id="runBtn" class="btn" onclick="diagnoseStream()">开始实时诊断</button>
        <span id="runState" class="empty">就绪</span>
      </div>
    </section>

    <section>
      <div class="metrics">
        <div class="metric"><div class="k">总耗时</div><div class="v" id="mLatency">-</div></div>
        <div class="metric"><div class="k">LLM 调用次数</div><div class="v" id="mLlm">-</div></div>
        <div class="metric"><div class="k">Token 消耗</div><div class="v" id="mTokens">-</div></div>
        <div class="metric"><div class="k">工具调用 / 失败</div><div class="v" id="mTools">-</div></div>
      </div>

      <div class="card">
        <h2>实时执行步骤（SSE）</h2>
        <ul id="timeline" class="timeline"><li class="empty">点击左侧「开始实时诊断」查看每一步节点流转。</li></ul>
      </div>

      <div class="card">
        <h2>结构化诊断报告 <span id="statusBadge" class="status-pill" style="display:none"></span></h2>
        <div id="summaryBox" class="empty">等待诊断结果…</div>
        <div id="reportLists" style="display:none;margin-top:12px">
          <div style="font-weight:600;font-size:13px;margin-top:8px">可能原因</div>
          <ul id="causesList" class="clean"></ul>
          <div style="font-weight:600;font-size:13px;margin-top:10px">安全排查建议</div>
          <ul id="recsList" class="clean"></ul>
        </div>
      </div>

      <div class="card">
        <h2>RAG 运维手册命中切片 <span id="ragCount" class="badge">0 条</span></h2>
        <div id="ragBox" class="rag-list"><div class="empty">触发 search_runbook 时将在此实时展示命中切片、来源文件与相似度分数。</div></div>
      </div>

      <div class="card">
        <h2>端到端链路追踪（OpenTelemetry / Langfuse Trace） <span id="traceIdBadge" class="rag-meta"></span></h2>
        <div id="traceBox" class="empty">诊断完成后将展示完整 Span 瀑布图（节点、LLM Generation 与工具调用耗时）。</div>
      </div>

      <div class="card">
        <h2>工具调用与证据链</h2>
        <div id="toolsBox" class="empty">暂无调用记录。</div>
        <details style="margin-top:10px">
          <summary>查看完整原始 JSON</summary>
          <pre id="rawJson">{}</pre>
        </details>
      </div>

      <div class="card">
        <h2>受控变更审批演示（LangGraph HITL · Maker-Checker · Dry-Run） <span id="hitlStatus" class="status-pill" style="display:none"></span></h2>
        <div class="sub" style="margin-bottom:8px">诊断链保持严格只读；变更提案独立走 LangGraph <code>interrupt()</code> + Checkpointer 挂起，须经另一位审批人复核后才以 Dry-Run 模拟执行并写入审计日志。</div>
        <label for="hitlCaseSelect">快捷审批评测场景（自动同步 evaluation/hitl_cases.json）</label>
        <select id="hitlCaseSelect" onchange="if(this.value) applyHitlCase(this.value)">__HITL_OPTIONS__</select>
        <div class="row">
          <div>
            <label for="hitlAction">受控变更动作</label>
            <select id="hitlAction">
              <option value="rollout_restart_deployment">rollout_restart_deployment（滚动重启）</option>
              <option value="scale_deployment">scale_deployment（副本扩缩容）</option>
              <option value="capture_heap_dump">capture_heap_dump（采集只读堆快照）</option>
              <option value="delete_secret">delete_secret（高危动作 · 演示策略拦截）</option>
              <option value="delete_namespace">delete_namespace（高危动作 · 演示策略拦截）</option>
            </select>
          </div>
          <div>
            <label for="hitlRequester">申请人（Maker）</label>
            <input id="hitlRequester" value="oncall-alice">
          </div>
        </div>
        <div class="actions">
          <button type="button" class="btn" onclick="proposeChange()">发起变更提案（触发 interrupt）</button>
          <button type="button" class="preset" onclick="loadAuditLog()">刷新审计日志</button>
        </div>
        <div id="hitlPending" style="display:none;margin-top:12px;padding:12px;border:1px solid #fcd34d;background:#fffbeb;border-radius:8px;font-size:13px">
          <div id="hitlPlanText"></div>
          <div class="row" style="margin-top:8px">
            <div><label for="hitlApprover">审批人（Checker，不可与申请人同名）</label><input id="hitlApprover" value="sre-lead-bob"></div>
            <div><label for="hitlComment">审批意见</label><input id="hitlComment" value="已核对只读证据与回滚方案，同意 Dry-Run"></div>
          </div>
          <div class="actions">
            <button type="button" class="btn" style="background:#15803d" onclick="submitDecision('approved')">批准执行（Dry-Run）</button>
            <button type="button" class="btn" style="background:#b91c1c" onclick="submitDecision('rejected')">拒绝变更</button>
          </div>
        </div>
        <div id="hitlResult" style="margin-top:10px" class="empty">尚未发起变更提案。</div>
        <details style="margin-top:10px">
          <summary>查看追加式审计日志（JSONL）</summary>
          <pre id="auditJson">[]</pre>
        </details>
      </div>
    </section>
  </div>
</div>

<script>
const CASES = __CASES_MAP_JSON__;
const PASSCODE_REQUIRED = __PASSCODE_REQUIRED__;
function togglePasscodeField(){
  const wrap = document.getElementById('passcodeWrap');
  if(!wrap) return;
  const isLlm = document.getElementById('mode').value === 'llm';
  wrap.style.display = (PASSCODE_REQUIRED && isLlm) ? 'block' : 'none';
}
(function initPasscode(){
  const saved = sessionStorage.getItem('llm_demo_passcode');
  const el = document.getElementById('passcode');
  if(el && saved) el.value = saved;
  togglePasscodeField();
})();
function applyCase(caseId){
  const c = CASES[caseId];
  if(!c) return;
  document.getElementById('question').value = c.question;
  document.getElementById('cluster').value = c.cluster;
  document.getElementById('namespace').value = c.namespace;
  document.getElementById('pod').value = c.pod_name;
  document.getElementById('caseSelect').value = caseId;
}
function esc(s){return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}

let ragHits = [];
function appendTimeline(node, detail){
  const ul = document.getElementById('timeline');
  if(ul.querySelector('.empty')) ul.innerHTML = '';
  const li = document.createElement('li');
  li.innerHTML = `<span class="node-tag">${esc(node)}</span><span>${esc(detail)}</span>`;
  ul.appendChild(li);
}
function renderRag(chunks){
  if(!chunks || !chunks.length) return;
  ragHits = ragHits.concat(chunks);
  document.getElementById('ragCount').textContent = ragHits.length + ' 条';
  const box = document.getElementById('ragBox');
  box.innerHTML = ragHits.map(c => `
    <div class="rag-item">
      <div class="rag-head">
        <span>${esc(c.title)} · ${esc(c.section)}</span>
        <span class="rag-score">score: ${esc(c.score)}</span>
      </div>
      <div class="rag-meta">${esc(c.chunk_id)} (${esc(c.source)})</div>
      <div style="margin-top:6px;white-space:pre-wrap">${esc(c.content)}</div>
    </div>`).join('');
}
function renderFinal(data){
  const m = data.metrics || {};
  document.getElementById('mLatency').textContent = m.total_elapsed_ms != null ? (m.total_elapsed_ms/1000).toFixed(2)+' s' : '-';
  document.getElementById('mLlm').textContent = m.llm_call_count ?? 0;
  document.getElementById('mTokens').textContent = m.token_usage_available ? m.total_tokens : '0 (N/A)';
  document.getElementById('mTools').textContent = `${m.tool_call_count ?? 0} / ${m.tool_failure_count ?? 0}`;

  const sb = document.getElementById('statusBadge');
  sb.style.display = 'inline-block';
  sb.className = 'status-pill ' + (data.status === 'completed' ? 'status-ok' : 'status-err');
  sb.textContent = data.status || 'completed';

  const summaryBox = document.getElementById('summaryBox');
  summaryBox.className = 'summary-box';
  summaryBox.textContent = data.summary || '';

  document.getElementById('reportLists').style.display = 'block';
  document.getElementById('causesList').innerHTML = (data.probable_causes||[]).map(x=>`<li>${esc(x)}</li>`).join('');
  document.getElementById('recsList').innerHTML = (data.recommendations||[]).map(x=>`<li>${esc(x)}</li>`).join('');

  const tools = data.tool_calls || [];
  document.getElementById('toolsBox').innerHTML = tools.length ? tools.map(t => `
    <div class="tool-item">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px">
        <strong>${esc(t.tool)}</strong>
        <span class="status-pill ${t.success ? 'status-ok' : 'status-err'}">${t.success ? '成功' : '拦截/失败'} · ${esc(t.duration_ms)} ms</span>
      </div>
      <div class="rag-meta">args: ${esc(JSON.stringify(t.arguments))}</div>
      <div style="margin-top:4px;color:#334155">${esc(t.result_preview)}</div>
    </div>`).join('') : '<div class="empty">无工具调用。</div>';

  if(!ragHits.length){
    document.getElementById('ragBox').innerHTML = '<div class="empty">本次诊断未触发 search_runbook（已有实时观测证据已足够定位，或路由已直接短路终止）。</div>';
  }

  renderTrace(data.trace_id, data.trace_spans || []);
  document.getElementById('rawJson').textContent = JSON.stringify(data, null, 2);
}

function renderTrace(traceId, spans){
  document.getElementById('traceIdBadge').textContent = traceId ? `trace_id: ${traceId}` : '';
  const box = document.getElementById('traceBox');
  if(!spans.length){
    box.innerHTML = '<div class="empty">暂无 Trace Span 数据。</div>';
    return;
  }
  const byId = Object.fromEntries(spans.map(s => [s.span_id, s]));
  function depthOf(s){
    let d = 0, cur = s;
    while(cur && cur.parent_span_id && byId[cur.parent_span_id] && d < 6){
      d += 1; cur = byId[cur.parent_span_id];
    }
    return d;
  }
  const totalMs = Math.max(1, ...spans.map(s => (s.start_offset_ms || 0) + (s.duration_ms || 0)));
  box.innerHTML = spans.map(s => {
    const d = depthOf(s);
    const leftPct = Math.min(98, ((s.start_offset_ms || 0) / totalMs) * 100);
    const widthPct = Math.max(1.5, ((s.duration_ms || 0) / totalMs) * 100);
    const obs = s.observation_type || 'span';
    const barCls = s.status === 'error' ? 'bar-error' : ('bar-' + (['generation','tool'].includes(obs) ? obs : 'span'));
    const typeCls = 'type-' + (['generation','tool'].includes(obs) ? obs : 'span');
    const attrs = s.attributes || {};
    const attrPairs = Object.entries(attrs).slice(0, 5).map(([k,v]) => `${k}=${v}`).join(' · ');
    return `<div class="trace-row">
      <div style="padding-left:${d*14}px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(s.name)}">
        <span class="trace-type ${typeCls}">${esc(obs)}</span><strong>${esc(s.name)}</strong>
      </div>
      <div class="trace-bar-wrap"><div class="trace-bar ${barCls}" style="left:${leftPct.toFixed(1)}%;width:${widthPct.toFixed(1)}%"></div></div>
      <div style="text-align:right;font-family:ui-monospace,SFMono-Regular,Menlo,monospace">${esc(s.duration_ms)} ms</div>
      ${attrPairs ? `<div class="trace-attrs" style="padding-left:${d*14}px">${esc(attrPairs)}</div>` : ''}
    </div>`;
  }).join('');
}

async function diagnoseStream(){
  const btn = document.getElementById('runBtn');
  const state = document.getElementById('runState');
  btn.disabled = true;
  state.textContent = '诊断中…';
  ragHits = [];
  document.getElementById('ragCount').textContent = '0 条';
  document.getElementById('ragBox').innerHTML = '<div class="empty">等待检索…</div>';
  document.getElementById('timeline').innerHTML = '';
  document.getElementById('summaryBox').className = 'empty';
  document.getElementById('summaryBox').textContent = '正在收集证据与推理…';
  document.getElementById('reportLists').style.display = 'none';

  const payload = {
    question: document.getElementById('question').value,
    cluster: document.getElementById('cluster').value,
    namespace: document.getElementById('namespace').value,
    pod_name: document.getElementById('pod').value,
    mode: document.getElementById('mode').value
  };
  try{
    const reqHeaders = {'Content-Type': 'application/json'};
    const passcodeEl = document.getElementById('passcode');
    if(payload.mode === 'llm' && passcodeEl && passcodeEl.value.trim()){
      reqHeaders['X-Demo-Passcode'] = passcodeEl.value.trim();
    }
    const resp = await fetch('/diagnose/stream', {
      method: 'POST',
      headers: reqHeaders,
      body: JSON.stringify(payload)
    });
    if(!resp.ok){
      const errText = await resp.text();
      let detail = errText;
      try{
        const parsed = JSON.parse(errText);
        if(parsed && parsed.detail) detail = parsed.detail;
      }catch(_e){}
      throw new Error(`HTTP ${resp.status}: ${detail}`);
    }
    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    while(true){
      const {value, done} = await reader.read();
      if(done) break;
      buffer += decoder.decode(value, {stream: true});
      const parts = buffer.split('\\n\\n');
      buffer = parts.pop();
      for(const part of parts){
        const line = part.split('\\n').find(l => l.startsWith('data: '));
        if(!line) continue;
        const evt = JSON.parse(line.slice(6));
        if(evt.type === 'step'){
          appendTimeline(evt.node, evt.detail);
          if(evt.rag_chunks && evt.rag_chunks.length) renderRag(evt.rag_chunks);
        } else if(evt.type === 'final'){
          renderFinal(evt.response);
          state.textContent = '诊断完成';
        } else if(evt.type === 'error'){
          throw new Error(evt.detail || '诊断出错');
        }
      }
    }
  }catch(e){
    state.textContent = '失败';
    const summaryBox = document.getElementById('summaryBox');
    summaryBox.className = 'summary-box';
    summaryBox.style.borderLeftColor = '#b91c1c';
    summaryBox.textContent = '请求失败：' + e.message;
  }finally{
    btn.disabled = false;
  }
}

let activeChangeId = null;
const HITL_CASES = __HITL_MAP_JSON__;
function applyHitlCase(caseId){
  const c = HITL_CASES[caseId];
  if(!c || !c.proposal) return;
  const p = c.proposal;
  document.getElementById('hitlAction').value = p.action;
  document.getElementById('hitlRequester').value = p.requester || 'oncall-alice';
  document.getElementById('cluster').value = p.cluster || 'prod-cluster';
  document.getElementById('namespace').value = p.namespace || 'default';
  document.getElementById('pod').value = p.target || '';
  document.getElementById('question').value = p.reason || '';
  if(c.decision){
    document.getElementById('hitlApprover').value = c.decision.approver || 'sre-lead-bob';
    document.getElementById('hitlComment').value = c.decision.comment || '';
  }
  document.getElementById('hitlResult').textContent = `已加载审批场景 [${caseId}]：${c.description}（点击「发起变更提案」开始演示）`;
}
async function proposeChange(){
  const resBox = document.getElementById('hitlResult');
  const pending = document.getElementById('hitlPending');
  const badge = document.getElementById('hitlStatus');
  const payload = {
    action: document.getElementById('hitlAction').value,
    cluster: document.getElementById('cluster').value,
    namespace: document.getElementById('namespace').value,
    target: document.getElementById('pod').value || 'payment-api',
    reason: document.getElementById('question').value || '基于只读诊断证据发起受控变更',
    requester: document.getElementById('hitlRequester').value || 'oncall-alice',
    ticket_id: 'CHG-DEMO-001',
    replicas: 3
  };
  const r = await fetch('/remediation/propose', {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)
  });
  const data = await r.json();
  badge.style.display = 'inline-block';
  badge.className = 'status-pill ' + (data.status === 'pending_approval' ? 'status-ok' : 'status-err');
  badge.textContent = data.status;
  if(data.status === 'pending_approval'){
    activeChangeId = data.change_id;
    pending.style.display = 'block';
    document.getElementById('hitlPlanText').innerHTML =
      `<strong>⏸ 已挂起 [${esc(data.change_id)}]</strong>（风险等级：${esc(data.risk_level)}）<br>` +
      `<div class="rag-meta" style="margin-top:4px">Dry-Run 预览：${esc(data.dry_run_plan)}</div>` +
      `<div class="rag-meta">回滚预案：${esc(data.rollback_plan)}</div>`;
    resBox.textContent = data.message;
  } else {
    activeChangeId = null;
    pending.style.display = 'none';
    resBox.textContent = data.message || JSON.stringify(data);
  }
  loadAuditLog();
}

async function submitDecision(decision){
  if(!activeChangeId) return;
  const resBox = document.getElementById('hitlResult');
  const badge = document.getElementById('hitlStatus');
  const r = await fetch(`/remediation/${encodeURIComponent(activeChangeId)}/decision`, {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({
      decision,
      approver: document.getElementById('hitlApprover').value,
      comment: document.getElementById('hitlComment').value
    })
  });
  const data = await r.json();
  if(!r.ok){
    resBox.textContent = '审批被拦截：' + (data.detail || JSON.stringify(data));
    return;
  }
  badge.className = 'status-pill ' + (data.status === 'executed_dry_run' ? 'status-ok' : 'status-err');
  badge.textContent = data.status;
  document.getElementById('hitlPending').style.display = 'none';
  activeChangeId = null;
  resBox.textContent = data.message;
  loadAuditLog();
}

async function loadAuditLog(){
  const r = await fetch('/remediation/audit?limit=20');
  const data = await r.json();
  document.getElementById('auditJson').textContent = JSON.stringify(data, null, 2);
}
</script>
</body>
</html>
"""
