from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .data_sources import parse_utc

ZERO_HASH = "0" * 64


def _canonical(payload: dict[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


def _record_hash(payload: dict[str, Any]) -> str:
    unsigned = {key: value for key, value in payload.items() if key != "record_hash"}
    return hashlib.sha256(_canonical(unsigned).encode("utf-8")).hexdigest()


def _last_record(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    for raw in reversed(path.read_text(encoding="utf-8").splitlines()):
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    return None


def append_heartbeat(path: Path, payload: dict[str, Any]) -> dict[str, Any]:
    """Append an auditable heartbeat whose hash commits to the previous record."""
    path.parent.mkdir(parents=True, exist_ok=True)
    previous = _last_record(path)
    record = {
        **payload,
        "sequence": int(previous.get("sequence", -1)) + 1 if previous else 0,
        "previous_hash": str(previous.get("record_hash", ZERO_HASH)) if previous else ZERO_HASH,
    }
    record["record_hash"] = _record_hash(record)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, sort_keys=True, ensure_ascii=False) + "\n")
        handle.flush()
    return record


def analyze_shadow_coverage(
    path: Path,
    *,
    asof: datetime | None = None,
    required_minutes: int = 30 * 24 * 60,
) -> dict[str, Any]:
    current = (asof or datetime.now(timezone.utc)).astimezone(timezone.utc)
    expected_previous = ZERO_HASH
    expected_sequence = 0
    chain_valid = True
    qualified_minutes: set[int] = set()
    first_time: datetime | None = None
    last_time: datetime | None = None
    valid_records = 0
    invalid_records = 0

    if path.exists():
        for raw in path.read_text(encoding="utf-8").splitlines():
            try:
                record = json.loads(raw)
                timestamp = parse_utc(record["asof_utc"])
                valid = (
                    int(record["sequence"]) == expected_sequence
                    and str(record["previous_hash"]) == expected_previous
                    and str(record["record_hash"]) == _record_hash(record)
                    and timestamp <= current
                    and (last_time is None or timestamp >= last_time)
                )
            except (KeyError, TypeError, ValueError, json.JSONDecodeError):
                valid = False
                record = {}
                timestamp = current
            if not valid:
                chain_valid = False
                invalid_records += 1
                continue
            expected_previous = str(record["record_hash"])
            expected_sequence += 1
            valid_records += 1
            first_time = first_time or timestamp
            last_time = timestamp
            if bool(record.get("qualified", False)):
                qualified_minutes.add(int(timestamp.timestamp()) // 60)

    qualified = len(qualified_minutes) if chain_valid else 0
    elapsed_minutes = 0
    if first_time is not None and last_time is not None:
        elapsed_minutes = max(0, math.floor((last_time - first_time).total_seconds() / 60))
    completed_by_minutes = qualified // (24 * 60)
    completed_by_time = elapsed_minutes // (24 * 60)
    shadow_days = min(completed_by_minutes, completed_by_time)
    return {
        "schema_version": 1,
        "asof_utc": current.isoformat().replace("+00:00", "Z"),
        "source": str(path),
        "chain_valid": chain_valid,
        "valid_records": valid_records,
        "invalid_records": invalid_records,
        "first_heartbeat_utc": first_time.isoformat().replace("+00:00", "Z")
        if first_time
        else None,
        "last_heartbeat_utc": last_time.isoformat().replace("+00:00", "Z") if last_time else None,
        "elapsed_minutes": elapsed_minutes,
        "qualified_minutes": qualified,
        "required_minutes": required_minutes,
        "coverage_ratio": qualified / elapsed_minutes if elapsed_minutes else 0.0,
        "shadow_days": shadow_days,
        "passed": chain_valid
        and qualified >= required_minutes
        and elapsed_minutes >= required_minutes,
    }
