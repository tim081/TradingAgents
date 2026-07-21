from __future__ import annotations

import asyncio
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .data_sources import append_jsonl, atomic_json
from .graph import CryptoShadowGraph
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
            "services": {
                "gemini_enabled": os.getenv("SHADOW_GEMINI_ENABLED", "false").lower()
                == "true",
                "gemini_key_present": bool(os.getenv("GOOGLE_API_KEY", "")),
                "glassnode_api_enabled": os.getenv(
                    "SHADOW_GLASSNODE_ENABLED", "false"
                ).lower()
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
