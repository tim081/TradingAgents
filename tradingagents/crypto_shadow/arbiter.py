from __future__ import annotations

import uuid
from datetime import timedelta

from .contracts import Direction, ExecutionPolicy, GeminiAssessment, MarketSnapshot


class DeterministicArbiter:
    """Merge agents under a one-way, fail-closed risk envelope."""

    def decide(
        self, snapshot: MarketSnapshot, gemini: GeminiAssessment
    ) -> ExecutionPolicy:
        reasons: list[str] = []
        market = snapshot.market
        if snapshot.risk.kill_switch_latched:
            reasons.append("kill_switch_latched")
        if not snapshot.risk.source_fresh:
            reasons.append("risk_state_missing_or_stale")
        if snapshot.risk.macro_entry_block:
            reasons.append("scheduled_macro_blackout")
        if market is None:
            reasons.append("market_snapshot_unavailable")
        else:
            if market.orderbook_stale:
                reasons.append("l2_stale")
            if market.funding_stale:
                reasons.append("funding_stale")
            if abs(market.funding_rate) >= 0.001:
                reasons.append("funding_extreme")
            if market.spread_bps > 5.0:
                reasons.append("spread_abnormal")
        if snapshot.freqai.do_predict != 1:
            reasons.append("freqai_do_predict_false")
        if snapshot.freqai.out_of_distribution:
            reasons.append("freqai_out_of_distribution")
        if snapshot.freqai.direction == Direction.FLAT:
            reasons.append("freqai_no_direction")
        if gemini.veto:
            reasons.append("gemini_veto")
        if gemini.provider_status.startswith(("unavailable", "disabled", "provider_error")):
            reasons.append("gemini_unavailable")
        if gemini.confidence < 0.60:
            reasons.append("gemini_low_confidence")
        if gemini.prompt_injection_detected:
            reasons.append("prompt_injection_detected")
        if gemini.bias not in (Direction.FLAT, snapshot.freqai.direction):
            reasons.append("agent_direction_conflict")

        risk = max(gemini.macro_risk, gemini.geopolitical_risk, gemini.volatility_risk)
        tightening = 1.0 + 0.50 * risk
        tightening += 0.08 * snapshot.session.transition_risk
        tightening += 0.05 * float(snapshot.session.overlap_count >= 2)
        threshold_multiplier = min(1.5, max(1.0, tightening))

        allow = not reasons
        baseline_cap = min(snapshot.risk.baseline_leverage_cap, 10.0)
        if allow:
            stake = 1.0
            if gemini.confidence < 0.75 or risk >= 0.40:
                stake = 0.5
            if risk >= 0.60:
                baseline_cap = min(baseline_cap, 3.0)
            direction = snapshot.freqai.direction
            leverage = baseline_cap
        else:
            stake = 0.0
            direction = Direction.FLAT
            leverage = 0.0

        return ExecutionPolicy(
            policy_id=str(uuid.uuid4()),
            symbol=snapshot.symbol,
            asof_utc=snapshot.asof_utc,
            expires_at_utc=snapshot.asof_utc + timedelta(minutes=15),
            snapshot_hash=snapshot.snapshot_hash,
            allow_entry=allow,
            direction=direction,
            threshold_multiplier=threshold_multiplier,
            stake_multiplier=stake,
            leverage_cap=leverage,
            estimated_win_rate_pct=44.0,
            win_rate_status="baseline_prior_unverified",
            deny_reasons=sorted(set(reasons)),
            gemini=gemini,
        )
