from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _inside(root: Path, value: Path) -> Path:
    resolved = value.resolve()
    if not resolved.is_relative_to(root.resolve()):
        raise ValueError(f"path escapes workspace: {value}")
    return resolved


def prepare_frozen_strategy(
    workspace: Path, manifest_path: Path, output_dir: Path
) -> tuple[Path, str]:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    source = _inside(workspace, workspace / str(manifest["source_result_path"]))
    expected_hash = str(manifest["source_result_sha256"]).lower()
    if _sha256(source).lower() != expected_hash:
        raise ValueError("frozen backtest hash does not match manifest")
    strategy = str(manifest.get("strategy", "InstitutionalFreqaiStrategy"))
    with zipfile.ZipFile(source) as archive:
        members = [name for name in archive.namelist() if name.endswith(f"_{strategy}.py")]
        if len(members) != 1:
            raise ValueError("frozen archive must contain exactly one strategy source")
        source_code = archive.read(members[0])
    output_dir.mkdir(parents=True, exist_ok=True)
    target = _inside(output_dir, output_dir / f"{strategy}.py")
    temporary = target.with_suffix(".py.tmp")
    temporary.write_bytes(source_code)
    temporary.replace(target)
    provenance = {
        "schema_version": 1,
        "source_result_path": str(source),
        "source_result_sha256": expected_hash,
        "strategy": strategy,
        "strategy_source_sha256": hashlib.sha256(source_code).hexdigest(),
        "dry_run_enforced": True,
        "dynamic_execution_policy_enforced_false": True,
        "maximum_leverage": 2.0,
    }
    (output_dir / "provenance.json").write_text(
        json.dumps(provenance, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return target, strategy


def main() -> int:
    workspace = Path(os.getenv("SHADOW_WORKSPACE", "/freqtrade/project"))
    manifest = Path(
        os.getenv(
            "SHADOW_RUNNER_MANIFEST",
            "/freqtrade/project/user_data/data/shadow_control/frozen_oos_manifest.json",
        )
    )
    strategy_dir = Path(
        os.getenv(
            "SHADOW_FROZEN_STRATEGY_DIR",
            "/freqtrade/project/user_data/data/shadow_control/frozen_strategy",
        )
    )
    _, strategy = prepare_frozen_strategy(workspace, manifest, strategy_dir)
    if os.getenv("FREQTRADE__DRY_RUN", "").lower() != "true":
        raise RuntimeError("shadow FreqAI runner requires FREQTRADE__DRY_RUN=true")
    if os.getenv("V8_DYNAMIC_EXECUTION_POLICY", "").lower() != "false":
        raise RuntimeError("shadow FreqAI runner requires V8_DYNAMIC_EXECUTION_POLICY=false")
    if float(os.getenv("MAX_LEVERAGE", "2")) > 2.0:
        raise RuntimeError("shadow FreqAI runner leverage cap cannot exceed 2x")
    base_config = os.getenv("SHADOW_RUNNER_BASE_CONFIG", "user_data/config.json")
    universe_config = os.getenv(
        "SHADOW_RUNNER_UNIVERSE_CONFIG",
        "user_data/config.minor8-zec-bch-research.json",
    )
    command = [
        "freqtrade",
        "trade",
        "--config",
        base_config,
        "--config",
        universe_config,
        "--strategy-path",
        str(strategy_dir),
        "--strategy",
        strategy,
        "--freqaimodel",
        os.getenv("SHADOW_FREQAI_MODEL", "PyTorchMLPRegressor"),
    ]
    return subprocess.call(command)


if __name__ == "__main__":
    sys.exit(main())
