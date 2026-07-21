from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

from .contracts import MarketSnapshot
from .data_sources import (
    BinanceLocalAdapter,
    FreqtradeSignalAdapter,
    GlassnodeClient,
    StaticResearchCatalog,
    load_freqai_signal,
    load_risk_state,
    session_state,
    snapshot_hash,
)


class SnapshotBuilder:
    def __init__(self, workspace: Path, output_dir: Path):
        self.workspace = workspace
        self.output_dir = output_dir
        self.binance = BinanceLocalAdapter(workspace)
        self.freqtrade = FreqtradeSignalAdapter()
        self.research = StaticResearchCatalog()
        self.glassnode = GlassnodeClient(output_dir)

    def build(self, symbol: str, asof: datetime) -> MarketSnapshot:
        market = None
        try:
            market = self.binance.snapshot(symbol, asof)
        except (OSError, ValueError, KeyError):
            market = None
        baseline_cap = float(os.getenv("SHADOW_BASELINE_LEVERAGE_CAP", "2"))
        risk_path = Path(
            os.getenv(
                "SHADOW_RISK_STATE_PATH",
                str(self.workspace / "user_data" / "data" / "risk_control.json"),
            )
        )
        freqai = self.freqtrade.signal(symbol, asof)
        if freqai.source in {
            "freqtrade_api_disabled",
            "freqtrade_api_stale",
        } or freqai.source.startswith("freqtrade_api_error:"):
            recorded = load_freqai_signal(self.output_dir / "freqai_signal.json", symbol, asof)
            if recorded.do_predict == 1:
                freqai = recorded
        payload = MarketSnapshot(
            asof_utc=asof,
            symbol=symbol,
            session=session_state(asof),
            market=market,
            freqai=freqai,
            risk=load_risk_state(
                risk_path,
                baseline_cap,
                asof=asof,
                macro_path=self.workspace / "user_data" / "data" / "macro_events.csv",
            ),
            research=self.research.available(asof, asset=symbol.removesuffix("USDT")),
            glassnode_metrics=self.glassnode.fetch(asof),
        )
        digest_payload = payload.model_dump(mode="json", exclude={"snapshot_hash"})
        return payload.model_copy(update={"snapshot_hash": snapshot_hash(digest_payload)})
