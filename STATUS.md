# LUMIBOT WORKSPACE STATUS

Global operational status for active LumiBot work, decisions, verification, blockers, and artifacts.

Last Updated: 2026-06-20

Status: Kickoff initiative active on `kickoff`

Audience: Maintainers, strategy developers, reviewers, CI owners, and future AI agents

## Overview

This is the repository-wide operational status document. Every active
initiative should have an entry here with its current state, governing plan,
latest verification, blockers, and evidence. Detailed architecture and
implementation plans remain in `docs/`; this file provides the global view
across those efforts.

## Status Update Rules

- Update this file after every meaningful implementation milestone, test run,
  external-data run, CI result, or blocker.
- Reference stable work-item IDs from the governing implementation plan.
- Include full artifact paths for reproducible evidence.
- Distinguish unit tests, smoke tests, acceptance tests, and live-broker replay.
- Do not report backtesting accuracy until a live-traded interval reproduces
  broker fills and PnL within documented tolerances.
- Preserve failed-run summaries when they explain a later design decision.

## Active Initiatives

| Initiative | Governing plan | Status | Next gate |
| --- | --- | --- | --- |
| BigQuery EMA pullback kickoff | `docs/BIGQUERY_EMA_PULLBACK_KICKOFF_PLAN.md` | Baseline implemented and verified on QQQ; hardening planned | `DATA-001` completeness validation |

## Repository State

| Field | Current value |
| --- | --- |
| Working branch | `kickoff` |
| PR base | Unresolved; confirm `main`, `dev`, or active `version/*` before publishing |
| Local environment | Ignored `.venv`, Python 3.12 |
| Latest focused tests | 9 passed |
| Latest focused lint | Ruff passed |

## BIGQUERY EMA PULLBACK KICKOFF

### Current State

The harness replays regular-session 15-minute bars from
`maldengo-454502.quant.bars_15min` through LumiBot's
`PandasDataBacktesting` engine. The current strategy uses only EMA21 and EMA89
calculated from completed 15-minute bars. It has no daily-bar, daily-EMA, or
daily-license dependency.

The traceable implementation and CI/CD roadmap is maintained in
`docs/BIGQUERY_EMA_PULLBACK_KICKOFF_PLAN.md`. Work-item status, decisions, and
acceptance evidence are updated there; concrete operational results are
recorded here.

### North Star And Objectives

The North Star is a reproducible backtest whose decisions and fills use only
information that would have been available in the corresponding live broker
path.

Current objectives:

- authenticate through a standard BigQuery client using Application Default Credentials;
- reject unexplained missing sessions or bars without fabricating data;
- prove prefix invariance for signals and fills;
- enforce next-bar execution for completed-bar decisions;
- retain LumiBot order lifecycle and portfolio accounting behavior; and
- record query inputs, parameters, trades, logs, reports, and test evidence.

### Strategy Decisions

| Decision | Current choice | Reason |
| --- | --- | --- |
| Strategy | 15-minute EMA pullback with partial TP | Explicit user choice |
| Source bars | Regular-session 15-minute OHLCV | Matches the source backtest default |
| Source timestamps | Bar starts, shifted +15 minutes for simulation | A decision can only use a completed bar |
| Intraday information | Current and earlier completed 15-minute bars | Prevents feature-level future leakage |
| Trend | EMA89 greater than its prior 15-minute value | Simple causal definition of rising EMA89 |
| Bullish alignment | EMA21 above EMA89 and close above EMA89 | Uses only requested 15-minute EMAs |
| Pullback | Bar low touches EMA21 within 0.5% | Preserves the source pullback concept |
| TP1 | Close 50% at +5% | First profit-taking point |
| TP2 | Close the runner at +10% | Second profit-taking point |
| Stop | Exit all remaining shares at -3% | Risk exit takes precedence in ambiguous OHLC bars |
| Trend exit | Exit remaining shares when EMA89 stops rising | Replaces the removed daily-license exit |
| Maximum hold | 200 observed bars | Existing kickoff parameter; gap semantics require hardening |
| Cooldown | 5 observed bars | Source strategy default |
| Position allocation | 95% of available cash | Leaves room for price movement |

### BigQuery Data Observations

- Client project: `maldengo-454502`
- Table rows observed: 341,807
- Tickers observed: 24
- Columns: `ticker`, `datetime`, OHLCV, `bar_interval`, `session`, `source`, `uploaded_at`
- Duplicate `(ticker, datetime)` values observed: none
- Data coverage observed: June 2024 through June 2025
- Known gap: the current loader does not yet detect missing non-holiday sessions
  or individual 15-minute bars (`DATA-001`).

### Run Command

Long backtests use the repository timeout wrapper:

```bash
/Users/robertgrzesik/bin/safe-timeout 1200s \
  .venv/bin/python -m scripts.bigquery_ema_pullback.run_backtest \
  --ticker QQQ
```

Where that canonical wrapper is unavailable, the kickoff used:

```bash
/usr/bin/perl -e 'alarm shift; exec @ARGV' 1200 \
  .venv/bin/python -m scripts.bigquery_ema_pullback.run_backtest \
  --ticker QQQ
```

Artifacts are written under `artifacts/bigquery_ema_pullback/`, which is
gitignored. Each run prints paths for `tearsheet.html` and `indicators.html`.

### Verification

- Ruff passed for the harness and focused tests.
- Targeted harness tests: 9 passed.
- Current tests cover EMA seed parity, bar-close timestamp conversion, feature
  prefix invariance, absence of daily inputs, and the TP1/TP2 exit state
  machine.
- `CAUSAL-001` and `EXEC-001` remain open because fill-level prefix invariance
  and guaranteed next-bar-open execution have not yet been proven.

### Run History

The initial QQQ run wrote
`artifacts/bigquery_ema_pullback/QQQ_20260621T003850Z`. It is rejected as a
valid result: LumiBot's default 60-minute pre-open lifecycle tick caused
resting bracket orders to inspect Friday's stale bar on three post-weekend
mornings. The log rejected those fabricated fills with `[FILL][REJECT]`.

The harness subsequently shifted BigQuery bar-start timestamps forward 15
minutes and set both pre-open and pre-close lifecycle offsets to zero.

Run `artifacts/bigquery_ema_pullback/QQQ_20260621T004606Z` completed after the
timestamp correction, but its indicators CSV contained only headers because
the strategy had not called LumiBot's chart APIs.

The verified baseline wrote
`artifacts/bigquery_ema_pullback/QQQ_20260621T021405Z`. Its quality tearsheet is
a 508 KB QuantStats report, and its 6 MB signal chart contains 11,905 indicator
rows. The run completed 49 entries and exercised TP1 three times. Reported
observations were 23.05% total return, 2.56 Sharpe, and 8.27% maximum drawdown.
These are smoke-backtest observations, not live-broker accuracy claims.

## Global Blockers And Next Actions

1. `DATA-001`: implement exchange-calendar completeness validation.
2. `EXEC-001`: guarantee and test next-bar-open execution.
3. `EXEC-002`: harden partial-TP cancellation, rejection, and quantity handling.
4. `CAUSAL-001`: extend causality tests through order submission and fills.
5. `OPT-001`: add walk-forward optimization only after the accuracy gates pass.
6. `CI-001`: add secret-free PR checks for `scripts/bigquery_ema_pullback/**`.
7. `CI-002`: add a protected, bounded BigQuery acceptance workflow.
8. `GIT-001`: confirm the kickoff PR base before publishing.

## Completed Milestones

- Created the `kickoff` branch at the user's request.
- Created the Python 3.12 development environment.
- Added a standard BigQuery client and bounded table query.
- Implemented the 15-minute EMA21/EMA89 strategy and partial TP lifecycle.
- Generated nonempty quality and signal reports.
- Created the traceable kickoff implementation and CI/CD plan.
- Promoted operational status tracking to this repository-level document.
