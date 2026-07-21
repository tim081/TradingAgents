from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
    return value.astimezone(timezone.utc)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Direction(int, Enum):
    SHORT = -1
    FLAT = 0
    LONG = 1


class SessionState(StrictModel):
    asia_active: bool = False
    europe_active: bool = False
    us_active: bool = False
    overlap_count: int = Field(default=0, ge=0, le=3)
    transition_risk: float = Field(default=0.0, ge=0.0, le=1.0)


class MarketObservation(StrictModel):
    symbol: str
    observed_at_utc: datetime
    age_seconds: float = Field(ge=0.0)
    mid_price: float = Field(gt=0.0)
    spread_bps: float = Field(ge=0.0)
    imbalance_10bps: float = Field(ge=-1.0, le=1.0)
    funding_rate: float
    open_interest: float | None = Field(default=None, ge=0.0)
    orderbook_stale: bool
    funding_stale: bool

    _utc_observed = field_validator("observed_at_utc")(ensure_utc)


class ResearchItem(StrictModel):
    schema_version: Literal[1] = 1
    source_id: str
    provider: str
    title: str
    source_url: str
    published_at_utc: datetime
    available_at_utc: datetime
    retrieved_at_utc: datetime
    source_html_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    asset: str
    research_only: Literal[True] = True
    direct_execution_signal: Literal[False] = False
    summary: str
    structured_findings: dict[str, Any]
    causality_note: str

    _utc_published = field_validator("published_at_utc")(ensure_utc)
    _utc_available = field_validator("available_at_utc")(ensure_utc)
    _utc_retrieved = field_validator("retrieved_at_utc")(ensure_utc)


class GlassnodeMetric(StrictModel):
    metric: str
    metric_time_utc: datetime
    available_at_utc: datetime
    value: float
    retrieval_gated: Literal[True] = True
    point_in_time: bool = False

    _utc_metric = field_validator("metric_time_utc")(ensure_utc)
    _utc_available = field_validator("available_at_utc")(ensure_utc)


class FreqAISignal(StrictModel):
    symbol: str
    asof_utc: datetime
    direction: Direction = Direction.FLAT
    prediction_z: float = 0.0
    do_predict: Literal[0, 1] = 0
    out_of_distribution: bool = True
    source: str = "unavailable"

    _utc_asof = field_validator("asof_utc")(ensure_utc)


class GeminiAssessment(StrictModel):
    asof_utc: datetime
    bias: Direction = Direction.FLAT
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    macro_risk: float = Field(default=1.0, ge=0.0, le=1.0)
    geopolitical_risk: float = Field(default=1.0, ge=0.0, le=1.0)
    volatility_risk: float = Field(default=1.0, ge=0.0, le=1.0)
    veto: bool = True
    estimated_win_rate_pct: float = Field(default=50.0, ge=0.0, le=100.0)
    rationale: str = "Gemini assessment unavailable; fail closed."
    data_quality: Literal["high", "medium", "low", "unavailable"] = "unavailable"
    provider_status: str = "unavailable"
    prompt_injection_detected: bool = False

    _utc_asof = field_validator("asof_utc")(ensure_utc)


class RiskState(StrictModel):
    kill_switch_latched: bool = False
    macro_entry_block: bool = False
    baseline_leverage_cap: float = Field(default=2.0, ge=0.0, le=20.0)
    source_fresh: bool = False


class MarketSnapshot(StrictModel):
    schema_version: Literal[1] = 1
    asof_utc: datetime
    symbol: str
    session: SessionState
    market: MarketObservation | None = None
    freqai: FreqAISignal
    risk: RiskState
    research: list[ResearchItem] = Field(default_factory=list)
    glassnode_metrics: list[GlassnodeMetric] = Field(default_factory=list)
    snapshot_hash: str = ""

    _utc_asof = field_validator("asof_utc")(ensure_utc)


class ExecutionPolicy(StrictModel):
    schema_version: Literal[1] = 1
    policy_id: str
    symbol: str
    asof_utc: datetime
    expires_at_utc: datetime
    snapshot_hash: str
    shadow_only: Literal[True] = True
    execution_authorized: Literal[False] = False
    allow_entry: bool = False
    direction: Direction = Direction.FLAT
    threshold_multiplier: float = Field(default=1.5, ge=1.0, le=1.5)
    stake_multiplier: float = Field(default=0.0, ge=0.0, le=1.0)
    leverage_cap: float = Field(default=0.0, ge=0.0, le=10.0)
    estimated_win_rate_pct: float = Field(default=44.0, ge=0.0, le=100.0)
    win_rate_status: Literal["baseline_prior_unverified", "frozen_oos_verified"] = (
        "baseline_prior_unverified"
    )
    deny_reasons: list[str] = Field(default_factory=list)
    gemini: GeminiAssessment

    _utc_asof = field_validator("asof_utc")(ensure_utc)
    _utc_expires = field_validator("expires_at_utc")(ensure_utc)

    @model_validator(mode="after")
    def enforce_fail_closed_shape(self):
        if not self.allow_entry:
            if self.direction != Direction.FLAT:
                raise ValueError("blocked policy must be flat")
            if self.stake_multiplier != 0.0 or self.leverage_cap != 0.0:
                raise ValueError("blocked policy must have zero exposure")
        return self


class GateEvidence(StrictModel):
    frozen_rolling_oos: bool
    trades: int = Field(ge=0)
    roundtrip_costs_included: bool
    historical_funding_included: bool
    portfolio_max_open_trades_replay: bool
    profit_factor: float = Field(ge=0.0)
    max_drawdown_pct: float = Field(ge=0.0)
    expectancy: float
    session_profit_factors: dict[str, float]
    session_trade_counts: dict[str, int] = Field(default_factory=dict)
    session_expectancies: dict[str, float] = Field(default_factory=dict)
    failure_tests: dict[str, bool]
    shadow_days: int = Field(ge=0)
    shadow_qualified_minutes: int = Field(default=0, ge=0)
    shadow_required_minutes: int = Field(default=43_200, ge=1)
    source_result_sha256: str | None = None
    source_result_path: str | None = None
    max_open_trades: int = Field(default=0, ge=0)
    observed_max_concurrent_trades: int = Field(default=0, ge=0)
    pull_request_url: str | None = None
    human_approved: bool = False


class GateReport(StrictModel):
    generated_at_utc: datetime
    passed: bool
    promotion_allowed: Literal[False] = False
    checks: dict[str, bool]
    failures: list[str]

    _utc_generated = field_validator("generated_at_utc")(ensure_utc)
