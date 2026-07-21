# Crypto Shadow Research Rules

- This repository is a research fork. Never place exchange orders or authorize live execution.
- Keep `shadow_only=true` and `execution_authorized=false` structurally enforced.
- Never modify the parent Freqtrade runtime, `.env`, credentials, or `V8_DYNAMIC_EXECUTION_POLICY`.
- Glassnode research and metrics must be gated by `available_at_utc`; never backfill a later publication or retrieval into earlier candles.
- Gemini may veto, raise thresholds, reduce stake, or reduce leverage. It may not originate trades or relax the deterministic envelope.
- Codex work must occur in a disposable branch/worktree and remain uncommitted until tests, frozen validation, and human PR review.
- Promotion requires at least 200 frozen rolling-OOS trades, full round-trip costs and historical funding, portfolio-level `max_open_trades` replay, PF >= 1.50, MDD <= 1%, positive expectancy, healthy Asia/Europe/US slices, all failure tests, 30 paper days, a PR, and human approval.
- Run `python -m pytest -q tests/test_crypto_shadow.py` and `python -m compileall -q tradingagents/crypto_shadow` after crypto-shadow changes.
