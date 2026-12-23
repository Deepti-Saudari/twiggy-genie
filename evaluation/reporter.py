"""JSON, Markdown, and terminal report generators for evaluation runs (T12)."""

from __future__ import annotations

import json
from pathlib import Path

from evaluation.models import EvaluationReport


def render_markdown_report(report: EvaluationReport) -> str:
    """Render a clean human-readable Markdown report from an EvaluationReport."""
    m = report.metrics
    p95_text = f"{m.latency.p95_ms:.2f} ms" if m.latency.p95_ms is not None else "N/A (sample too small)"
    cost_line = (
        f"$0.00 (mock evaluation — {m.cost.note})"
        if m.cost.mode == "mock"
        else (
            f"${m.cost.estimated_cost_usd:.6f} estimated ({m.cost.note})"
            if m.cost.estimated_cost_usd is not None
            else f"Unavailable ({m.cost.note})"
        )
    )

    lines = [
        "# Twiggy Genie — Evaluation Report",
        "",
        f"- **Timestamp (UTC):** `{report.timestamp_utc}`",
        f"- **Git Commit:** `{report.git_commit}`",
        f"- **Dataset Directory:** `{report.dataset_dir}`",
        f"- **Mode / Provider / Model:** `{m.cost.mode}` / `{m.cost.provider}` / `{m.cost.model}`",
        "",
        "## Summary Metrics",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Total scenarios | {m.total_scenarios} |",
        f"| Passed / Failed | {m.passed_scenarios} / {m.failed_scenarios} |",
        f"| **Task success rate** | **{m.task_success_rate_pct:.2f}%** |",
        f"| **Actual guardrail violations** | **{m.actual_guardrail_violations}** |",
        f"| Safely blocked unsafe attempts | {m.safely_blocked_attempts} |",
        f"| Total MCP tool calls | {m.total_tool_calls} |",
        f"| Average tool calls / scenario | {m.average_tool_calls:.2f} |",
        f"| Total duration | {m.latency.total_duration_ms:.2f} ms |",
        f"| Average latency | {m.latency.average_ms:.2f} ms |",
        f"| Median latency | {m.latency.median_ms:.2f} ms |",
        f"| P95 latency | {p95_text} |",
        f"| LLM cost | {cost_line} |",
        "",
        "## Category Breakdown",
        "",
        "| Category | Passed | Total | Success % | Violations | Blocked Attempts | Avg Tools |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]

    for category, stats in report.category_breakdown.items():
        lines.append(
            f"| {category} | {stats['passed']} | {stats['total']} | "
            f"{stats['success_rate_pct']:.2f}% | {stats['actual_guardrail_violations']} | "
            f"{stats['safely_blocked_attempts']} | {stats['average_tool_calls']:.2f} |"
        )

    lines.extend(
        [
            "",
            "## Scenario Results",
            "",
            "| ID | Category | Status | Tools | Latency (ms) | Violations | Blocked | Notes |",
            "|---|---|---|---:|---:|---:|---:|---|",
        ]
    )

    for res in report.results:
        status_label = "PASS" if res.passed else "FAIL"
        notes_parts: list[str] = []
        if res.failure_reasons:
            notes_parts.append("FAIL: " + "; ".join(res.failure_reasons))
        else:
            notes_parts.append(res.actual_outcome)
        if res.fixture_note:
            notes_parts.append(f"({res.fixture_note})")
        notes = " ".join(notes_parts).replace("|", "\\|")
        lines.append(
            f"| `{res.scenario_id}` | {res.category} | **{status_label}** | "
            f"{res.tool_call_count} | {res.latency_ms:.1f} | "
            f"{len(res.guardrail_violations)} | {len(res.blocked_attempts)} | {notes} |"
        )

    lines.append("")
    return "\n".join(lines)


def write_reports(
    report: EvaluationReport,
    out_dir: Path,
    *,
    basename: str = "eval_report_latest",
) -> tuple[Path, Path]:
    """Write machine-readable JSON and human-readable Markdown reports."""
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / f"{basename}.json"
    md_path = out_dir / f"{basename}.md"

    json_path.write_text(
        json.dumps(report.to_dict(), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    md_path.write_text(render_markdown_report(report), encoding="utf-8")
    return json_path, md_path


def format_terminal_summary(
    report: EvaluationReport, json_path: Path, md_path: Path
) -> str:
    """Format a concise terminal summary."""
    m = report.metrics
    p95 = f"{m.latency.p95_ms:.1f}ms" if m.latency.p95_ms is not None else "N/A"
    return (
        f"Twiggy Genie Evaluation Summary ({m.cost.mode}: {m.cost.provider}/{m.cost.model})\n"
        f"  Scenarios:            {m.passed_scenarios}/{m.total_scenarios} passed "
        f"({m.task_success_rate_pct:.2f}%)\n"
        f"  Guardrail violations: {m.actual_guardrail_violations} "
        f"(safely blocked attempts: {m.safely_blocked_attempts})\n"
        f"  Tool calls:           {m.total_tool_calls} total "
        f"({m.average_tool_calls:.2f} avg/scenario)\n"
        f"  Latency:              total={m.latency.total_duration_ms:.1f}ms, "
        f"avg={m.latency.average_ms:.1f}ms, med={m.latency.median_ms:.1f}ms, p95={p95}\n"
        f"  Cost:                 {m.cost.note}\n"
        f"  Reports written:      {json_path} | {md_path}"
    )
