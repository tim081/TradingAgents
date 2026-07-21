# Crypto perpetual shadow control plane

This fork supplies a shadow-only governance plane for a workspace that already contains Freqtrade/FreqAI. It never submits exchange orders and the `ExecutionPolicy` schema fixes `shadow_only=true` and `execution_authorized=false`.

## Evidence chain

The workspace manifest locks a single Freqtrade ZIP by SHA-256. `tradingagents.crypto_shadow.evidence` reopens its raw trades and embedded config and independently recomputes:

- rolling-OOS configuration and `shuffle=false`;
- one portfolio replay with the embedded `max_open_trades` limit;
- commission, two fills of adverse slippage, and historical funding;
- PF, portfolio equity-curve MDD, expectancy, and win rate;
- non-overlapping Asia 00:00-07:59, Europe 08:00-15:59, and US 16:00-23:59 UTC slices.

The validator requires 200 trades, PF 1.50, MDD 1%, positive expectancy, at least 20 trades and non-collapsing PF/expectancy in each session, five fail-closed fault tests, 43,200 qualified real shadow minutes, a PR, and explicit human review.

The heartbeat ledger is hash-chained. A minute qualifies only when every configured symbol has fresh Binance L2/funding, a valid FreqAI result, a fresh paper-risk state, and a working risk advisor. The elapsed wall clock and distinct qualified minutes must both cover 30 days.

## Zero-cost mode

`SHADOW_ADVISOR_MODE=offline_deterministic` does not call OpenAI, Gemini, or Glassnode APIs. It mirrors the FreqAI direction and can only tighten or veto. The strict Gemini implementation remains in the fault harness so an unavailable provider is verified to produce zero stake, zero leverage, flat direction, and no execution authorization.

The Glassnode Week 30, 2026 article is bundled as publication-time-gated research. Paid Glassnode metrics remain disabled unless an operator deliberately supplies a separate key.

## Runtime separation

The workspace deployment uses four isolated services:

1. a Binance perpetual data collector writing only under `user_data/data/shadow_control`;
2. a Freqtrade dry-run service that extracts the exact frozen strategy source from the locked ZIP and uses a separate model identifier and SQLite database;
3. a 1% MDD risk monitor attached only to that dry-run API;
4. this control plane and local monitor.

The frozen runner refuses to start unless `FREQTRADE__DRY_RUN=true`, `V8_DYNAMIC_EXECUTION_POLICY=false`, and `MAX_LEVERAGE<=2`. Code candidates are reviewed through a PR; no process overwrites a running strategy or execution image.

On a 16 GiB workstation, do not train this live shadow model concurrently with a rolling-OOS research container. `scripts/wait_and_start_workspace_shadow.ps1` waits until `git-trader-run-*` has been absent continuously for ten minutes, then starts the isolated paper services. The wait period never qualifies for the 30-day clock.

Useful module entry points:

```bash
python -m tradingagents.crypto_shadow.evidence --workspace /workspace --output-dir /workspace/user_data/data/shadow_control
python -m tradingagents.crypto_shadow.monitor
python -m tradingagents.crypto_shadow.approval --help
```

Human approval only records the review decision. `promotion_allowed` remains false and no automatic live transition exists.
