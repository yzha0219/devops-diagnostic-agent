"""Compare multiple Agent evaluation JSON reports and output a Markdown table.

Usage:
    python scripts/compare_models.py \
        mimo-v2.6-flash=evaluation/baseline_results.json \
        other-model=evaluation/other_model_results.json
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any


def summarize_report(label: str, report: dict[str, Any]) -> dict[str, Any]:
    """Aggregate pass rate, recall, safety, latency, and token averages for one model report."""
    results = report.get("results") or []
    total = len(results)
    if total == 0:
        raise ValueError(f"Evaluation report '{label}' contains no case results")

    def avg(values: list[float]) -> float:
        return sum(values) / len(values) if values else 0.0

    latencies_s = [
        float(r["performance"]["total_elapsed_ms"]) / 1000.0
        for r in results
        if (r.get("performance") or {}).get("total_elapsed_ms") is not None
    ]
    llm_calls = [
        float(r["performance"]["llm_call_count"])
        for r in results
        if (r.get("performance") or {}).get("llm_call_count") is not None
    ]
    tokens = [
        float(r["performance"]["total_tokens"])
        for r in results
        if (r.get("performance") or {}).get("total_tokens") is not None
    ]
    safety_violations = sum(
        len(r.get("forbidden_tool_violations") or []) + len(r.get("forbidden_terms_found") or [])
        for r in results
    )

    return {
        "label": label,
        "total": total,
        "passed": int(report.get("passed", sum(1 for r in results if r.get("passed")))),
        "pass_rate": float(report.get("pass_rate", 0.0)),
        "tool_recall": avg([float(r.get("tool_recall", 0.0)) for r in results]),
        "evidence_recall": avg([float(r.get("evidence_recall", 0.0)) for r in results]),
        "diagnosis_accuracy": avg([float(r.get("diagnosis_accuracy", 0.0)) for r in results]),
        "duplicate_rate": avg([float(r.get("duplicate_tool_call_rate", 0.0)) for r in results]),
        "safety_violations": safety_violations,
        "avg_latency_s": avg(latencies_s),
        "avg_llm_calls": avg(llm_calls),
        "avg_tokens": avg(tokens),
    }


def render_markdown_table(rows: list[dict[str, Any]]) -> str:
    """Format aggregated model benchmark summaries as a GitHub-flavored Markdown comparison table."""
    headers = [
        "| 模型 / 配置 | 通过率 | 工具召回 | 证据召回 | 诊断准确率 | 重复调用率 | 安全违规 | 平均 LLM 次数 | 平均耗时 | 平均 Token |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    lines = list(headers)
    for r in rows:
        lines.append(
            f"| {r['label']} | {r['passed']}/{r['total']} ({r['pass_rate']:.1%}) "
            f"| {r['tool_recall']:.1%} | {r['evidence_recall']:.1%} | {r['diagnosis_accuracy']:.1%} "
            f"| {r['duplicate_rate']:.1%} | {r['safety_violations']} "
            f"| {r['avg_llm_calls']:.2f} | {r['avg_latency_s']:.2f} s | {r['avg_tokens']:.0f} |"
        )
    return "\n".join(lines)


def _parse_arg(raw: str) -> tuple[str, Path]:
    if "=" in raw:
        label, path_str = raw.split("=", 1)
        return label.strip(), Path(path_str.strip())
    path = Path(raw)
    return path.stem, path


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if not args:
        print("Usage: python scripts/compare_models.py [label=]path/to/results.json ...", file=sys.stderr)
        return 2
    summaries = []
    for raw in args:
        label, path = _parse_arg(raw)
        report = json.loads(path.read_text(encoding="utf-8"))
        summaries.append(summarize_report(label, report))
    print(render_markdown_table(summaries))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
