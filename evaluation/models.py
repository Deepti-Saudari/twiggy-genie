"""Typed models for Twiggy Genie evaluation scenarios, results, and metrics (T12)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class ModelPricing:
    """Optional configurable USD pricing per 1,000,000 tokens for real-provider runs."""

    input_per_million_usd: float
    output_per_million_usd: float


@dataclass(frozen=True)
class EvalProfile:
    """User profile provisioned via ``POST /api/eval/token`` for a scenario."""

    diet: str
    city: str = "Bengaluru"
    allergens: tuple[str, ...] = ()
    budget: int | None = None
    name: str | None = None


@dataclass(frozen=True)
class EvalScenario:
    """One self-contained evaluation scenario exercising the real agent & MCP flow."""

    id: str
    category: str
    title: str
    profile: EvalProfile
    user_messages: tuple[str, ...]
    expected_outcome: str
    fixture_note: str | None = None
    require_dataset_ids: tuple[str, ...] = ()


@dataclass
class ScenarioResult:
    """Observed outcome, tool calls, backend checks, and latency for one scenario."""

    scenario_id: str
    category: str
    title: str
    passed: bool
    expected_outcome: str
    actual_outcome: str
    failure_reasons: list[str] = field(default_factory=list)
    tool_calls: list[str] = field(default_factory=list)
    tool_call_count: int = 0
    blocked_attempts: list[str] = field(default_factory=list)
    guardrail_violations: list[str] = field(default_factory=list)
    latency_ms: float = 0.0
    input_tokens: int | None = None
    output_tokens: int | None = None
    fixture_note: str | None = None


@dataclass(frozen=True)
class LatencyMetrics:
    total_duration_ms: float
    average_ms: float
    median_ms: float
    p95_ms: float | None


@dataclass(frozen=True)
class CostSummary:
    mode: str  # "mock" | "live"
    provider: str
    model: str
    input_tokens: int | None
    output_tokens: int | None
    estimated_cost_usd: float | None
    actual_cost_usd: float | None
    note: str


@dataclass(frozen=True)
class EvaluationMetrics:
    total_scenarios: int
    passed_scenarios: int
    failed_scenarios: int
    task_success_rate_pct: float
    actual_guardrail_violations: int
    safely_blocked_attempts: int
    total_tool_calls: int
    average_tool_calls: float
    latency: LatencyMetrics
    cost: CostSummary


@dataclass(frozen=True)
class EvaluationReport:
    timestamp_utc: str
    git_commit: str
    dataset_dir: str
    metrics: EvaluationMetrics
    category_breakdown: dict[str, dict[str, Any]]
    results: list[ScenarioResult]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
