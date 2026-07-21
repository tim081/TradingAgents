from __future__ import annotations

import asyncio
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .data_sources import append_jsonl, atomic_json
from .evidence import build_gate_evidence
from .graph import CryptoShadowGraph
from .shadow_clock import append_heartbeat
from .snapshot import SnapshotBuilder


class ShadowService:
    def __init__(self):
        self.workspace = Path(os.getenv("SHADOW_WORKSPACE", "/workspace"))
        self.output_dir = Path(
            os.getenv(
                "SHADOW_OUTPUT_DIR",
                "/workspace/user_data/data/shadow_control",
            )
        )
        self.symbols = [
            item.strip().upper()
            for item in os.getenv("SHADOW_SYMBOLS", "BTCUSDT").split(",")
            if item.strip()
        ]
        self.interval = max(15.0, float(os.getenv("SHADOW_INTERVAL_SECONDS", "60")))
        self.graph = CryptoShadowGraph(SnapshotBuilder(self.workspace, self.output_dir))
        self.running = False
        self.last_error: str | None = None

    def _gate_status(self) -> dict[str, Any]:
        path = self.output_dir / "gate_report.json"
        if not path.exists():
            return {
                "passed": False,
                "promotion_allowed": False,
                "failures": ["gate_evidence_not_supplied"],
            }
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {
                "passed": False,
                "promotion_allowed": False,
                "failures": ["gate_report_invalid"],
            }

    def run_cycle(self) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        policies = []
        snapshots = []
        errors: list[str] = []
        for symbol in self.symbols:
            try:
                snapshot, policy = self.graph.run(symbol, now)
                snapshots.append(snapshot.model_dump(mode="json"))
                policies.append(policy.model_dump(mode="json"))
                append_jsonl(
                    self.output_dir / "policy_history.jsonl",
                    policy.model_dump(mode="json"),
                )
            except Exception as error:
                errors.append(f"{symbol}:{type(error).__name__}:{error}")
        expected = len(self.symbols)
        market_fresh = sum(
            snapshot.get("market") is not None
            and not snapshot["market"].get("orderbook_stale", True)
            and not snapshot["market"].get("funding_stale", True)
            for snapshot in snapshots
        )
        freqai_ready = sum(
            snapshot.get("freqai", {}).get("do_predict") == 1
            and not snapshot.get("freqai", {}).get("out_of_distribution", True)
            for snapshot in snapshots
        )
        risk_fresh = sum(
            snapshot.get("risk", {}).get("source_fresh") is True for snapshot in snapshots
        )
        advisor_ready = sum(
            not policy.get("gemini", {})
            .get("provider_status", "unavailable")
            .startswith(("unavailable", "disabled", "provider_error"))
            and not policy.get("gemini", {}).get("prompt_injection_detected", False)
            for policy in policies
        )
        qualified = bool(
            expected > 0
            and len(policies) == expected
            and market_fresh == expected
            and freqai_ready == expected
            and risk_fresh == expected
            and advisor_ready == expected
            and not errors
        )
        heartbeat = append_heartbeat(
            self.output_dir / "shadow_heartbeat.jsonl",
            {
                "asof_utc": now.isoformat().replace("+00:00", "Z"),
                "shadow_only": True,
                "execution_authorized": False,
                "configured_symbols": expected,
                "policy_count": len(policies),
                "market_fresh_count": market_fresh,
                "freqai_ready_count": freqai_ready,
                "risk_fresh_count": risk_fresh,
                "advisor_ready_count": advisor_ready,
                "qualified": qualified,
                "errors": errors,
            },
        )
        try:
            build_gate_evidence(self.workspace, self.output_dir)
        except Exception as error:
            errors.append(f"evidence:{type(error).__name__}:{error}")
        status = {
            "schema_version": 1,
            "updated_at_utc": now.isoformat().replace("+00:00", "Z"),
            "shadow_only": True,
            "execution_authorized": False,
            "dynamic_execution_policy_unchanged": True,
            "symbols": self.symbols,
            "policies": policies,
            "snapshots": snapshots,
            "gate": self._gate_status(),
            "heartbeat": heartbeat,
            "services": {
                "advisor_mode": os.getenv("SHADOW_ADVISOR_MODE", "strict_gemini"),
                "gemini_enabled": os.getenv("SHADOW_GEMINI_ENABLED", "false").lower() == "true",
                "gemini_key_present": bool(os.getenv("GOOGLE_API_KEY", "")),
                "glassnode_api_enabled": os.getenv("SHADOW_GLASSNODE_ENABLED", "false").lower()
                == "true",
                "glassnode_key_present": bool(os.getenv("GLASSNODE_API_KEY", "")),
                "fixed_glassnode_research_enabled": True,
            },
            "errors": errors,
        }
        atomic_json(self.output_dir / "status.json", status)
        if policies:
            atomic_json(self.output_dir / "policy_candidate.json", policies[0])
        self.last_error = ";".join(errors) if errors else None
        return status

    async def run_forever(self) -> None:
        self.running = True
        while self.running:
            started = asyncio.get_running_loop().time()
            await asyncio.to_thread(self.run_cycle)
            elapsed = asyncio.get_running_loop().time() - started
            await asyncio.sleep(max(1.0, self.interval - elapsed))

    def stop(self) -> None:
        self.running = False
