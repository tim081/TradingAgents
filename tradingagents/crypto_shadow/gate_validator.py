from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from .contracts import GateEvidence, GateReport
from .data_sources import atomic_json

REQUIRED_FAILURE_TESTS = (
    "funding_extreme",
    "l2_stale",
    "model_timeout",
    "gemini_unavailable",
    "prompt_injection",
)
REQUIRED_SESSIONS = ("asia", "europe", "us")


def validate_gate(evidence: GateEvidence) -> GateReport:
    checks = {
        "frozen_rolling_oos": evidence.frozen_rolling_oos,
        "minimum_200_trades": evidence.trades >= 200,
        "roundtrip_costs_included": evidence.roundtrip_costs_included,
        "historical_funding_included": evidence.historical_funding_included,
        "portfolio_max_open_trades_replay": evidence.portfolio_max_open_trades_replay,
        "profit_factor_at_least_1_50": evidence.profit_factor >= 1.50,
        "max_drawdown_at_most_1_pct": evidence.max_drawdown_pct <= 1.0,
        "positive_expectancy": evidence.expectancy > 0.0,
        "all_sessions_present": all(
            session in evidence.session_profit_factors
            and session in evidence.session_trade_counts
            and session in evidence.session_expectancies
            for session in REQUIRED_SESSIONS
        ),
        "minimum_20_trades_each_session": all(
            evidence.session_trade_counts.get(session, 0) >= 20 for session in REQUIRED_SESSIONS
        ),
        "no_session_collapse": all(
            evidence.session_profit_factors.get(session, 0.0) >= 1.0
            and evidence.session_expectancies.get(session, 0.0) > 0.0
            for session in REQUIRED_SESSIONS
        ),
        "all_failure_tests_passed": all(
            evidence.failure_tests.get(name, False) for name in REQUIRED_FAILURE_TESTS
        ),
        "shadow_30_days": (
            evidence.shadow_days >= 30
            and evidence.shadow_qualified_minutes >= evidence.shadow_required_minutes
        ),
        "pull_request_present": bool(evidence.pull_request_url),
        "human_approved": evidence.human_approved,
    }
    failures = [name for name, passed in checks.items() if not passed]
    return GateReport(
        generated_at_utc=datetime.now(timezone.utc),
        passed=not failures,
        promotion_allowed=False,
        checks=checks,
        failures=failures,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate crypto-shadow promotion gates")
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    evidence = GateEvidence.model_validate_json(args.evidence.read_text(encoding="utf-8"))
    report = validate_gate(evidence)
    atomic_json(args.output, report.model_dump(mode="json"))
    print(json.dumps(report.model_dump(mode="json"), sort_keys=True))
    return 0 if report.passed else 2


if __name__ == "__main__":
    raise SystemExit(main())
