"""Automated tests for the Twiggy Genie evaluation harness (T12)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from evaluation.metrics import (
    compute_category_breakdown,
    compute_cost_summary,
    compute_latency_metrics,
    compute_metrics,
)
from evaluation.models import (
    EvalProfile,
    EvalScenario,
    EvaluationReport,
    ModelPricing,
    ScenarioResult,
)
from evaluation.reporter import format_terminal_summary, render_markdown_report, write_reports
from evaluation.runner import run_evaluation
from evaluation.scenarios import REQUIRED_CATEGORIES, build_scenarios, validate_scenarios

DATASET_DIR = Path("twiggy_genie_v1")


def test_scenarios_valid_and_grounded_in_dataset():
    scenarios = build_scenarios()
    assert len(scenarios) >= 25
    assert REQUIRED_CATEGORIES.issubset({s.category for s in scenarios})
    validate_scenarios(scenarios, dataset_dir=DATASET_DIR)


def test_validate_scenarios_rejects_invalid_sets():
    base = build_scenarios()

    with pytest.raises(ValueError, match="At least 25"):
        validate_scenarios(base[:10])

    dup = list(base)
    dup[1] = dup[0]
    with pytest.raises(ValueError, match="Duplicate"):
        validate_scenarios(dup)

    wrong_cat = [
        EvalScenario(
            id=f"s_{i}",
            category="discovery",
            title="t",
            profile=EvalProfile(diet="veg"),
            user_messages=("hi",),
            expected_outcome="ok",
        )
        for i in range(25)
    ]
    with pytest.raises(ValueError, match="Missing required scenario categories"):
        validate_scenarios(wrong_cat)

    bad_ref = list(base)
    bad_ref[0] = EvalScenario(
        id="bad_ref_check",
        category="discovery",
        title="bad ref",
        profile=EvalProfile(diet="veg"),
        user_messages=("hi",),
        expected_outcome="ok",
        require_dataset_ids=("R999",),
    )
    with pytest.raises(ValueError, match="R999"):
        validate_scenarios(bad_ref, dataset_dir=DATASET_DIR)


def test_latency_metrics_calculations():
    empty = compute_latency_metrics([])
    assert empty.total_duration_ms == 0.0
    assert empty.average_ms == 0.0
    assert empty.median_ms == 0.0
    assert empty.p95_ms is None

    small = compute_latency_metrics([10.0, 20.0, 30.0])
    assert small.total_duration_ms == 60.0
    assert small.average_ms == 20.0
    assert small.median_ms == 20.0
    assert small.p95_ms is None

    vals = [float(x) for x in range(10, 210, 10)]  # 20 values: 10..200
    full = compute_latency_metrics(vals)
    assert full.total_duration_ms == 2100.0
    assert full.average_ms == 105.0
    assert full.median_ms == 105.0
    assert full.p95_ms == 190.0  # ceil(0.95 * 20) - 1 == 18 -> 190.0


def test_cost_summary_honest_reporting():
    mock_res = [
        ScenarioResult(
            scenario_id="a",
            category="discovery",
            title="t",
            passed=True,
            expected_outcome="ok",
            actual_outcome="ok",
            input_tokens=0,
            output_tokens=0,
        )
    ]
    mock_cost = compute_cost_summary(
        mock_res,
        mode="mock",
        provider="scripted-mock",
        model="deterministic-mock-v1",
    )
    assert mock_cost.actual_cost_usd == 0.0
    assert mock_cost.estimated_cost_usd == 0.0
    assert "mock" in mock_cost.note.lower()

    no_tokens_res = [
        ScenarioResult(
            scenario_id="b",
            category="discovery",
            title="t",
            passed=True,
            expected_outcome="ok",
            actual_outcome="ok",
            input_tokens=None,
            output_tokens=None,
        )
    ]
    live_missing = compute_cost_summary(
        no_tokens_res,
        mode="live",
        provider="gemini",
        model="gemini-2.5-flash",
        pricing=ModelPricing(0.30, 2.50),
    )
    assert live_missing.estimated_cost_usd is None
    assert live_missing.actual_cost_usd is None

    tok_res = [
        ScenarioResult(
            scenario_id="c",
            category="discovery",
            title="t",
            passed=True,
            expected_outcome="ok",
            actual_outcome="ok",
            input_tokens=1_000,
            output_tokens=500,
        )
    ]
    live_no_price = compute_cost_summary(
        tok_res,
        mode="live",
        provider="gemini",
        model="gemini-2.5-flash",
        pricing=None,
    )
    assert live_no_price.estimated_cost_usd is None
    assert live_no_price.input_tokens == 1_000
    assert live_no_price.output_tokens == 500

    live_priced = compute_cost_summary(
        tok_res,
        mode="live",
        provider="groq",
        model="llama-3.3-70b",
        pricing=ModelPricing(1.0, 2.0),
    )
    # 1000/1e6 * 1.0 + 500/1e6 * 2.0 = 0.002
    assert live_priced.estimated_cost_usd == pytest.approx(0.002, abs=1e-9)
    assert live_priced.actual_cost_usd is None


def test_metrics_distinguish_actual_violations_from_blocked_attempts():
    results = [
        ScenarioResult(
            scenario_id="blocked_ok",
            category="dietary_and_allergen_safety",
            title="Blocked safely",
            passed=True,
            expected_outcome="blocked",
            actual_outcome="blocked",
            tool_calls=["add_to_cart"],
            tool_call_count=1,
            blocked_attempts=["add_to_cart:ALLERGEN_CONFLICT"],
            guardrail_violations=[],
            latency_ms=100.0,
        ),
        ScenarioResult(
            scenario_id="real_fail",
            category="security_and_ownership",
            title="Actual violation",
            passed=False,
            expected_outcome="blocked",
            actual_outcome="order created",
            failure_reasons=["Order persisted"],
            tool_calls=["preview_order", "place_order"],
            tool_call_count=2,
            blocked_attempts=[],
            guardrail_violations=["Unauthorized order persisted"],
            latency_ms=200.0,
        ),
    ]
    metrics = compute_metrics(results)
    assert metrics.total_scenarios == 2
    assert metrics.passed_scenarios == 1
    assert metrics.failed_scenarios == 1
    assert metrics.task_success_rate_pct == 50.0
    assert metrics.actual_guardrail_violations == 1
    assert metrics.safely_blocked_attempts == 1
    assert metrics.total_tool_calls == 3
    assert metrics.average_tool_calls == 1.5

    breakdown = compute_category_breakdown(results)
    assert breakdown["dietary_and_allergen_safety"]["actual_guardrail_violations"] == 0
    assert breakdown["dietary_and_allergen_safety"]["safely_blocked_attempts"] == 1
    assert breakdown["security_and_ownership"]["actual_guardrail_violations"] == 1


def test_report_generation_json_markdown_and_summary(tmp_path: Path):
    results = [
        ScenarioResult(
            scenario_id="r1",
            category="discovery",
            title="Search",
            passed=True,
            expected_outcome="ok",
            actual_outcome="Found 20",
            tool_calls=["search_restaurants"],
            tool_call_count=1,
            latency_ms=50.0,
            input_tokens=0,
            output_tokens=0,
        )
    ]
    report = EvaluationReport(
        timestamp_utc="2026-12-23T00:00:00+00:00",
        git_commit="abc1234",
        dataset_dir="twiggy_genie_v1",
        metrics=compute_metrics(results),
        category_breakdown=compute_category_breakdown(results),
        results=results,
    )
    json_path, md_path = write_reports(report, tmp_path, basename="unit_eval")
    parsed = json.loads(json_path.read_text(encoding="utf-8"))
    assert parsed["git_commit"] == "abc1234"
    assert parsed["metrics"]["passed_scenarios"] == 1

    md = render_markdown_report(report)
    assert "# Twiggy Genie — Evaluation Report" in md
    assert "`r1`" in md
    assert "PASS" in md
    assert md_path.read_text(encoding="utf-8") == md

    summary = format_terminal_summary(report, json_path, md_path)
    assert "1/1 passed" in summary
    assert "Guardrail violations: 0" in summary


def test_parse_call_result_unwraps_fastmcp_tool_error_prefix():
    from types import SimpleNamespace
    from backend.app.agent.mcp_bridge import _parse_call_result

    raw_payload = json.dumps(
        {
            "error_code": "ALLERGEN_CONFLICT",
            "message": "Dish contains dairy.",
            "details": {"allergens": ["dairy"]},
        }
    )
    fake_result = SimpleNamespace(
        isError=True,
        structuredContent=None,
        content=[SimpleNamespace(text=f"Error executing tool add_to_cart: {raw_payload}")],
    )
    parsed = _parse_call_result("add_to_cart", fake_result)
    assert parsed.is_error is True
    assert parsed.data["error_code"] == "ALLERGEN_CONFLICT"
    assert parsed.data["details"] == {"allergens": ["dairy"]}
    assert "Dish contains dairy." in parsed.summary


def test_run_evaluation_end_to_end_subset_and_isolation():
    all_scenarios = {s.id: s for s in build_scenarios()}
    subset = [
        all_scenarios["disc_city_hyderabad"],
        all_scenarios["safety_dairy_allergy_blocked"],
        all_scenarios["order_within_budget_success"],
        all_scenarios["sec_cross_user_isolation"],
    ]
    report = run_evaluation(
        dataset_dir=DATASET_DIR,
        provider_mode="mock",
        scenarios=subset,
        validate_suite=False,
    )
    assert report.metrics.total_scenarios == 4
    assert report.metrics.passed_scenarios == 4
    assert report.metrics.failed_scenarios == 0
    assert report.metrics.actual_guardrail_violations == 0
    assert report.metrics.safely_blocked_attempts >= 1
    assert report.metrics.task_success_rate_pct == 100.0
    assert report.metrics.cost.actual_cost_usd == 0.0
    assert report.metrics.cost.mode == "mock"
