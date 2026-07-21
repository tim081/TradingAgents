from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from .data_sources import atomic_json
from .evidence import build_gate_evidence
from .gate_validator import validate_gate

CONFIRMATION = "APPROVE SHADOW PROMOTION REVIEW"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Record human review only after every non-human shadow gate passes"
    )
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--approver", required=True)
    parser.add_argument("--confirm", required=True)
    args = parser.parse_args()
    if args.confirm != CONFIRMATION:
        raise SystemExit(f"confirmation must be exactly: {CONFIRMATION}")
    evidence, _ = build_gate_evidence(args.workspace, args.output_dir)
    report = validate_gate(evidence)
    remaining = [failure for failure in report.failures if failure != "human_approved"]
    if remaining:
        print(json.dumps({"approved": False, "blocked_by": remaining}, sort_keys=True))
        return 2
    approval = {
        "schema_version": 1,
        "approved": True,
        "approved_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "approver": args.approver.strip(),
        "source_result_sha256": evidence.source_result_sha256,
        "pull_request_url": evidence.pull_request_url,
        "confirmation": CONFIRMATION,
        "scope": "human review recorded; live execution remains unauthorized",
    }
    atomic_json(args.output_dir / "human_approval.json", approval)
    updated, _ = build_gate_evidence(args.workspace, args.output_dir)
    updated_report = validate_gate(updated)
    print(json.dumps(updated_report.model_dump(mode="json"), sort_keys=True))
    return 0 if updated_report.passed else 2


if __name__ == "__main__":
    raise SystemExit(main())
