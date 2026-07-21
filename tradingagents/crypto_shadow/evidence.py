from __future__ import annotations

import argparse
import hashlib
import json
import math
import zipfile
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .contracts import GateEvidence
from .data_sources import atomic_json, parse_utc
from .fault_harness import write_fault_report
from .gate_validator import validate_gate
from .shadow_clock import analyze_shadow_coverage

SESSIONS = ("asia", "europe", "us")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _profit_factor(values: list[float]) -> float:
    gross_profit = sum(value for value in values if value > 0.0)
    gross_loss = -sum(value for value in values if value < 0.0)
    if not values:
        return 0.0
    if gross_loss == 0.0:
        return 1_000_000.0 if gross_profit > 0.0 else 0.0
    return gross_profit / gross_loss


def _session(opened: datetime) -> str:
    """Assign every UTC hour to one of three non-overlapping 8-hour sessions."""
    hour = opened.astimezone(timezone.utc).hour
    if hour < 8:
        return "asia"
    if hour < 16:
        return "europe"
    return "us"


def _load_result(path: Path, strategy: str) -> tuple[dict[str, Any], dict[str, Any]]:
    with zipfile.ZipFile(path) as archive:
        result_members = [
            name
            for name in archive.namelist()
            if name.endswith(".json") and "config" not in name and "market_change" not in name
        ]
        config_members = [name for name in archive.namelist() if name.endswith("_config.json")]
        if len(result_members) != 1 or len(config_members) != 1:
            raise ValueError("backtest archive must contain one result and one embedded config")
        payload = json.loads(archive.read(result_members[0]))
        config = json.loads(archive.read(config_members[0]))
    return payload["strategy"][strategy], config


def evaluate_frozen_portfolio(
    source: Path,
    *,
    strategy: str,
    slippage_bps_per_fill: float,
    expected_sha256: str,
    manifest_frozen: bool,
) -> dict[str, Any]:
    actual_hash = sha256_file(source)
    result, config = _load_result(source, strategy)
    trades = list(result.get("trades", []))
    if int(result.get("total_trades", -1)) != len(trades):
        raise ValueError("raw trade count does not match Freqtrade summary")
    slippage_rate = slippage_bps_per_fill / 10_000.0
    adjusted: list[float] = []
    sessions: dict[str, list[float]] = {name: [] for name in SESSIONS}
    closes: dict[datetime, float] = defaultdict(float)
    events: dict[datetime, dict[str, int]] = defaultdict(lambda: {"open": 0, "close": 0})
    instant_trades: dict[datetime, int] = defaultdict(int)
    duplicates: set[tuple[Any, ...]] = set()
    seen: set[tuple[Any, ...]] = set()
    pairs: set[str] = set()
    commission_total = 0.0
    slippage_total = 0.0
    funding_total = 0.0
    timestamps_valid = True

    for trade in trades:
        opened = parse_utc(trade["open_date"])
        closed = parse_utc(trade["close_date"])
        if closed < opened:
            timestamps_valid = False
        key = (
            trade.get("pair"),
            trade.get("open_date"),
            trade.get("close_date"),
            trade.get("enter_tag"),
        )
        if key in seen:
            duplicates.add(key)
        seen.add(key)
        pairs.add(str(trade["pair"]))
        amount = float(trade["amount"])
        open_rate = float(trade["open_rate"])
        close_rate = float(trade["close_rate"])
        fee_open = float(trade.get("fee_open") or 0.0)
        fee_close = float(trade.get("fee_close") or 0.0)
        slippage = amount * (open_rate + close_rate) * slippage_rate
        value = float(trade["profit_abs"]) - slippage
        if not math.isfinite(value):
            raise ValueError("non-finite adjusted trade result")
        adjusted.append(value)
        sessions[_session(opened)].append(value)
        closes[closed] += value
        if opened == closed:
            instant_trades[opened] += 1
        else:
            events[opened]["open"] += 1
            events[closed]["close"] += 1
        commission_total += amount * (open_rate * fee_open + close_rate * fee_close)
        slippage_total += slippage
        funding_total += float(trade.get("funding_fees") or 0.0)

    active = 0
    observed_max = 0
    concurrency_valid = True
    for moment in sorted(set(events) | set(instant_trades)):
        active -= events[moment]["close"]
        if active < 0:
            concurrency_valid = False
            active = 0
        if instant_trades[moment]:
            observed_max = max(observed_max, active + 1)
        active += events[moment]["open"]
        observed_max = max(observed_max, active)

    starting_balance = float(result["starting_balance"])
    equity = starting_balance
    peak = starting_balance
    max_drawdown = 0.0
    for moment in sorted(closes):
        equity += closes[moment]
        peak = max(peak, equity)
        max_drawdown = max(max_drawdown, (peak - equity) / peak if peak else 0.0)

    freqai = config.get("freqai", {})
    split = freqai.get("data_split_parameters", {})
    rolling_oos = bool(
        manifest_frozen
        and actual_hash.lower() == expected_sha256.lower()
        and freqai.get("enabled") is True
        and float(freqai.get("train_period_days", 0)) > 0
        and float(freqai.get("backtest_period_days", 0)) > 0
        and split.get("shuffle") is False
    )
    max_open = int(config.get("max_open_trades", 0))
    portfolio_replay = bool(
        max_open > 0
        and len(pairs) >= 2
        and concurrency_valid
        and observed_max <= max_open
        and not duplicates
        and timestamps_valid
    )
    roundtrip_costs = bool(
        slippage_bps_per_fill > 0
        and trades
        and all(float(item.get("fee_open") or 0.0) > 0 for item in trades)
        and all(float(item.get("fee_close") or 0.0) > 0 for item in trades)
    )
    funding_included = bool(
        config.get("trading_mode") == "futures"
        and trades
        and all("funding_fees" in item for item in trades)
    )
    session_metrics = {
        name: {
            "trades": len(values),
            "profit_factor": _profit_factor(values),
            "expectancy_quote": sum(values) / len(values) if values else 0.0,
            "net_profit_quote": sum(values),
            "win_rate_pct": 100.0 * sum(value > 0 for value in values) / len(values)
            if values
            else 0.0,
        }
        for name, values in sessions.items()
    }
    return {
        "schema_version": 1,
        "source_result_path": str(source),
        "source_result_sha256": actual_hash,
        "strategy": strategy,
        "frozen_rolling_oos": rolling_oos,
        "rolling_oos_config": {
            "identifier": freqai.get("identifier"),
            "train_period_days": freqai.get("train_period_days"),
            "backtest_period_days": freqai.get("backtest_period_days"),
            "shuffle": split.get("shuffle"),
        },
        "cost_model": {
            "commission_included_by_freqtrade": roundtrip_costs,
            "commission_total_quote": commission_total,
            "slippage_bps_per_fill": slippage_bps_per_fill,
            "slippage_sides": 2,
            "added_slippage_total_quote": slippage_total,
            "historical_funding_included": funding_included,
            "historical_funding_pnl_quote": funding_total,
        },
        "portfolio_replay": {
            "validated": portfolio_replay,
            "max_open_trades": max_open,
            "observed_max_concurrent_trades": observed_max,
            "pairs": sorted(pairs),
        },
        "metrics": {
            "trades": len(adjusted),
            "wins": sum(value > 0 for value in adjusted),
            "win_rate_pct": 100.0 * sum(value > 0 for value in adjusted) / len(adjusted)
            if adjusted
            else 0.0,
            "profit_factor": _profit_factor(adjusted),
            "max_drawdown_pct": max_drawdown * 100.0,
            "expectancy_quote": sum(adjusted) / len(adjusted) if adjusted else 0.0,
            "net_profit_quote": sum(adjusted),
        },
        "sessions": session_metrics,
        "data_quality": {
            "raw_trade_count_matches_summary": int(result.get("total_trades", -1)) == len(trades),
            "duplicate_trade_keys": len(duplicates),
            "timestamps_valid": timestamps_valid,
            "zero_duration_trades_treated_as_atomic": sum(instant_trades.values()),
            "source_hash_matches_manifest": actual_hash.lower() == expected_sha256.lower(),
        },
    }


def _human_approval(path: Path, source_hash: str, pull_request_url: str | None) -> bool:
    if not path.exists():
        return False
    try:
        approval = json.loads(path.read_text(encoding="utf-8"))
        approved_at = parse_utc(approval["approved_at_utc"])
        return bool(
            approval.get("approved") is True
            and str(approval.get("approver", "")).strip()
            and str(approval.get("source_result_sha256", "")).lower() == source_hash.lower()
            and str(approval.get("pull_request_url", "")) == str(pull_request_url or "")
            and approved_at <= datetime.now(timezone.utc)
        )
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return False


def build_gate_evidence(workspace: Path, output_dir: Path) -> tuple[GateEvidence, dict[str, Any]]:
    manifest_path = output_dir / "frozen_oos_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    source = (workspace / str(manifest["source_result_path"])).resolve()
    workspace_resolved = workspace.resolve()
    if not source.is_relative_to(workspace_resolved):
        raise ValueError("frozen OOS source must stay inside SHADOW_WORKSPACE")
    portfolio = evaluate_frozen_portfolio(
        source,
        strategy=str(manifest.get("strategy", "InstitutionalFreqaiStrategy")),
        slippage_bps_per_fill=float(manifest.get("slippage_bps_per_fill", 5.0)),
        expected_sha256=str(manifest["source_result_sha256"]),
        manifest_frozen=manifest.get("frozen") is True,
    )
    now = datetime.now(timezone.utc)
    fault = write_fault_report(output_dir / "fault_report.json", now)
    shadow = analyze_shadow_coverage(output_dir / "shadow_heartbeat.jsonl", asof=now)
    atomic_json(output_dir / "shadow_coverage.json", shadow)
    metrics = portfolio["metrics"]
    sessions = portfolio["sessions"]
    source_hash = str(portfolio["source_result_sha256"])
    pull_request_url = manifest.get("pull_request_url")
    evidence = GateEvidence(
        frozen_rolling_oos=bool(portfolio["frozen_rolling_oos"]),
        trades=int(metrics["trades"]),
        roundtrip_costs_included=bool(portfolio["cost_model"]["commission_included_by_freqtrade"]),
        historical_funding_included=bool(portfolio["cost_model"]["historical_funding_included"]),
        portfolio_max_open_trades_replay=bool(portfolio["portfolio_replay"]["validated"]),
        profit_factor=float(metrics["profit_factor"]),
        max_drawdown_pct=float(metrics["max_drawdown_pct"]),
        expectancy=float(metrics["expectancy_quote"]),
        session_profit_factors={name: float(sessions[name]["profit_factor"]) for name in SESSIONS},
        session_trade_counts={name: int(sessions[name]["trades"]) for name in SESSIONS},
        session_expectancies={name: float(sessions[name]["expectancy_quote"]) for name in SESSIONS},
        failure_tests={name: bool(value["passed"]) for name, value in fault["tests"].items()},
        shadow_days=int(shadow["shadow_days"]),
        shadow_qualified_minutes=int(shadow["qualified_minutes"]),
        shadow_required_minutes=int(shadow["required_minutes"]),
        source_result_sha256=source_hash,
        source_result_path=str(manifest["source_result_path"]),
        max_open_trades=int(portfolio["portfolio_replay"]["max_open_trades"]),
        observed_max_concurrent_trades=int(
            portfolio["portfolio_replay"]["observed_max_concurrent_trades"]
        ),
        pull_request_url=str(pull_request_url) if pull_request_url else None,
        human_approved=_human_approval(
            output_dir / "human_approval.json", source_hash, pull_request_url
        ),
    )
    detail = {
        "schema_version": 1,
        "generated_at_utc": now.isoformat().replace("+00:00", "Z"),
        "manifest": manifest,
        "portfolio": portfolio,
        "faults": fault,
        "shadow": shadow,
        "evidence": evidence.model_dump(mode="json"),
    }
    atomic_json(output_dir / "portfolio_validation.json", portfolio)
    atomic_json(output_dir / "gate_evidence.json", evidence.model_dump(mode="json"))
    atomic_json(output_dir / "gate_evidence_detail.json", detail)
    report = validate_gate(evidence)
    atomic_json(output_dir / "gate_report.json", report.model_dump(mode="json"))
    return evidence, detail


def main() -> int:
    parser = argparse.ArgumentParser(description="Build audited crypto-shadow gate evidence")
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    evidence, _ = build_gate_evidence(args.workspace, args.output_dir)
    report = validate_gate(evidence)
    print(json.dumps(report.model_dump(mode="json"), sort_keys=True))
    return 0 if report.passed else 2


if __name__ == "__main__":
    raise SystemExit(main())
