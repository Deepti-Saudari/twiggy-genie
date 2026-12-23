"""Pure metric calculation functions for Twiggy Genie evaluation runs (T12)."""

from __future__ import annotations

import math
import statistics
from collections import defaultdict
from typing import Any

from evaluation.models import (
    CostSummary,
    LatencyMetrics,
    ModelPricing,
    ScenarioResult,
    EvaluationMetrics,
)


def compute_latency_metrics(latencies_ms: list[float]) -> LatencyMetrics:
    """Compute total, average, median, and nearest-rank P95 latency in milliseconds."""
    if not latencies_ms:
        return LatencyMetrics(
            total_duration_ms=0.0,
            average_ms=0.0,
            median_ms=0.0,
            p95_ms=None,
        )

    total = round(sum(latencies_ms), 2)
    avg = round(total / len(latencies_ms), 2)
    med = round(float(statistics.median(latencies_ms)), 2)

    if len(latencies_ms) >= 5:
        ordered = sorted(latencies_ms)
        idx = max(0, math.ceil(0.95 * len(ordered)) - 1)
        p95: float | None = round(ordered[idx], 2)
    else:
        p95 = None

    return LatencyMetrics(
        total_duration_ms=total,
        average_ms=avg,
        median_ms=med,
        p95_ms=p95,
    )


def compute_cost_summary(
    results: list[ScenarioResult],
    *,
    mode: str,
    provider: str,
    model: str,
    pricing: ModelPricing | None = None,
) -> CostSummary:
    """Compute provider cost honestly without inventing token usage or pricing."""
    if mode == "mock":
        return CostSummary(
            mode="mock",
            provider=provider,
            model=model,
            input_tokens=0,
            output_tokens=0,
            estimated_cost_usd=0.0,
            actual_cost_usd=0.0,
            note="Mock evaluation: zero real LLM API calls and zero provider cost.",
        )

    has_input = any(r.input_tokens is not None for r in results)
    has_output = any(r.output_tokens is not None for r in results)
    total_in = sum(r.input_tokens or 0 for r in results) if has_input else None
    total_out = sum(r.output_tokens or 0 for r in results) if has_output else None

    if total_in is None or total_out is None:
        return CostSummary(
            mode="live",
            provider=provider,
            model=model,
            input_tokens=total_in,
            output_tokens=total_out,
            estimated_cost_usd=None,
            actual_cost_usd=None,
            note="Provider did not return complete token usage; cost not estimated.",
        )

    if pricing is None:
        return CostSummary(
            mode="live",
            provider=provider,
            model=model,
            input_tokens=total_in,
            output_tokens=total_out,
            estimated_cost_usd=None,
            actual_cost_usd=None,
            note="Token usage recorded; supply model pricing to estimate USD cost.",
        )

    estimated = (
        (total_in / 1_000_000.0) * pricing.input_per_million_usd
        + (total_out / 1_000_000.0) * pricing.output_per_million_usd
    )
    return CostSummary(
        mode="live",
        provider=provider,
        model=model,
        input_tokens=total_in,
        output_tokens=total_out,
        estimated_cost_usd=round(estimated, 6),
        actual_cost_usd=None,
        note="Estimated from recorded token usage and configured per-1M token pricing.",
    )


def compute_category_breakdown(results: list[ScenarioResult]) -> dict[str, dict[str, Any]]:
    """Aggregate pass rate, violations, and tool counts per scenario category."""
    grouped: dict[str, list[ScenarioResult]] = defaultdict(list)
    for res in results:
        grouped[res.category].append(res)

    breakdown: dict[str, dict[str, Any]] = {}
    for category in sorted(grouped.keys()):
        items = grouped[category]
        passed = sum(1 for r in items if r.passed)
        total = len(items)
        violations = sum(len(r.guardrail_violations) for r in items)
        blocked = sum(len(r.blocked_attempts) for r in items)
        avg_tools = round(sum(r.tool_call_count for r in items) / total, 2) if total else 0.0
        breakdown[category] = {
            "total": total,
            "passed": passed,
            "failed": total - passed,
            "success_rate_pct": round((passed / total) * 100.0, 2) if total else 0.0,
            "actual_guardrail_violations": violations,
            "safely_blocked_attempts": blocked,
            "average_tool_calls": avg_tools,
        }
    return breakdown


def compute_metrics(
    results: list[ScenarioResult],
    *,
    mode: str = "mock",
    provider: str = "scripted-mock",
    model: str = "deterministic-mock-v1",
    pricing: ModelPricing | None = None,
) -> EvaluationMetrics:
    """Compute aggregate evaluation metrics across all executed scenarios."""
    total = len(results)
    passed = sum(1 for r in results if r.passed)
    failed = total - passed
    success_rate = round((passed / total) * 100.0, 2) if total else 0.0
    total_tools = sum(r.tool_call_count for r in results)
    avg_tools = round(total_tools / total, 2) if total else 0.0
    actual_violations = sum(len(r.guardrail_violations) for r in results)
    safely_blocked = sum(len(r.blocked_attempts) for r in results)
    latency = compute_latency_metrics([r.latency_ms for r in results])
    cost = compute_cost_summary(
        results,
        mode=mode,
        provider=provider,
        model=model,
        pricing=pricing,
    )

    return EvaluationMetrics(
        total_scenarios=total,
        passed_scenarios=passed,
        failed_scenarios=failed,
        task_success_rate_pct=success_rate,
        actual_guardrail_violations=actual_violations,
        safely_blocked_attempts=safely_blocked,
        total_tool_calls=total_tools,
        average_tool_calls=avg_tools,
        latency=latency,
        cost=cost,
    )
