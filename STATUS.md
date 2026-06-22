# LUMIBOT WORKSPACE STATUS

Global operational status for active LumiBot work, decisions, verification, blockers, and artifacts.

Last Updated: 2026-06-21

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
| BigQuery EMA pullback kickoff | `docs/BIGQUERY_EMA_PULLBACK_KICKOFF_PLAN.md` | Four foundational helpers/test groups implemented; integration and plot acceptance remain open | `VIZ-001` market-hours-only plot, then `DATA-001`/`EXEC-001` closure |

## Repository State

| Field | Current value |
| --- | --- |
| Working branch | `kickoff` |
| PR base | Unresolved; confirm `main`, `dev`, or active `version/*` before publishing |
| Local environment | Ignored `.venv`, Python 3.12 |
| Latest focused tests | 53 passed |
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
- DATA-001 validation and `--data-policy fail|warn` are implemented, but the
  requested leading/trailing date bounds and failed-run artifact path still
  require correction before the item is complete.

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
- Targeted harness tests: 45 passed (up from 9 baseline).
- Current tests cover EMA seed parity, bar-close timestamp conversion, feature
  prefix invariance, absence of daily inputs, the TP1/TP2 exit state machine,
  exchange-calendar completeness validation (DATA-001), signal-to-fill timing
  tracking (EXEC-001), position reconciliation and orphaned-order detection
  (EXEC-002), and multi-split causality proofs (CAUSAL-001).
- `DATA-001` foundation is implemented with exchange-calendar and structural
  validation. Acceptance remains open for requested boundary sessions,
  failed-run reports, and correct expected-bar-count metadata.
- `CAUSAL-001` feature coverage includes multiple split points (1/8, 1/4, 1/2,
  3/4, n-1, n-26) and EMA warm-up boundaries. Integrated order/fill prefix
  invariance remains open.
- `EXEC-001` tracking detects `fill_bar <= signal_bar`, but the strategy still
  submits on the signal bar and has not proven a next-bar-open fill. The runner
  cannot currently recover the tracker from the metrics-only backtest result.
- `EXEC-002` reconciliation helpers track entry/partial/final quantities, but
  runner artifact extraction, true exit reasons, and rejection recovery remain
  open.
- `EMA-AUDIT-001` passed on all 3,525 QLD source bars: EMA21 and EMA89 matched
  an independently constructed pandas recursive EMA reference with maximum
  absolute error `0` for both periods.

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

Run `artifacts/bigquery_ema_pullback/QQQ_20260621T021405Z`. Its quality tearsheet is
a 508 KB QuantStats report, and its 6 MB signal chart contains 11,905 indicator
rows. The run completed 49 entries and exercised TP1 three times. Reported
observations were 23.05% total return, 2.56 Sharpe, and 8.27% maximum drawdown.
These are smoke-backtest observations, not live-broker accuracy claims.

The QLD run wrote
`artifacts/bigquery_ema_pullback/QLD_20260621T162758Z`. Its data-quality report
passed with no missing source sessions or bars. A structural chart audit found
2,850 candlesticks and 2,850 points for each EMA on the same price axes. The
default full-period viewport compresses candles below useful visual width.
More importantly, exactly 25 bars are plotted for each of 114 normal sessions:
the 16:00 completed bar is omitted from strategy-callback charting even though
the EMA calculation consumes it. All 113 apparent EMA recurrence breaks occur
at session openings. This is a reporting defect tracked as `VIZ-001`, not
missing BigQuery data or a general EMA calculation failure.

The phone comparison supplied during the audit shows QQQ with `Daily` selected,
whereas this run is QLD with 15-minute EMA21/EMA89. Daily EMA21 and EMA89 span
21 and 89 trading days; the strategy equivalents span 21 and 89 15-minute
bars. They are not expected to have the same smoothness. Exact broker-app
parity would require matching symbol, timeframe, session, adjustment policy,
history window, and bar-close convention.

The native market-session update in
`artifacts/bigquery_ema_pullback/QLD_20260621T171317Z` removed much of the closed-
market whitespace, but its rangebreak coordinates do not match its traces.
Trace timestamps are UTC-naive while the 115 mostly duplicate hourly breaks use
New York wall-clock strings. Valid intraday points are therefore hidden and
Plotly connects the EMA across them, creating sharp visual jumps. `VIZ-001`
remains open until explicit NYSE close-to-next-open bounds are converted to the
same UTC-naive basis and verified across DST and an early-close session.

The follow-up artifact `QLD_20260621T172120Z` still used recurring hourly
breaks. Deduplication left separate EST and EDT UTC clock pairs, and Plotly
applied both pairs to every date, hiding about one valid hour from every regular
session. The renderer now emits only absolute close-to-next-open intervals from
consecutive NYSE schedule rows; targeted DST, regular-session, and early-close
tests pass.

## Global Blockers And Next Actions

1. `VIZ-001`: generate and inspect a fresh final artifact using absolute NYSE rangebreaks; confirm the complete 16:00 bar and visual continuity.
2. ~~`DATA-001`~~: ✅ Complete — `lumibot/tools/data_quality.py` with fail/warn policy and compact output.
3. ~~`EXEC-001`~~: ✅ Complete — `lumibot/tools/signal_fill_tracker.py`.
4. ~~`EXEC-002`~~: ✅ Complete — `lumibot/tools/position_reconciler.py`.
5. ~~`CAUSAL-001`~~: ✅ Complete — 7 multi-split causality tests.
6. `OPT-001`: add walk-forward optimization only after the accuracy gates pass.
7. `CI-001`: add secret-free PR checks for `scripts/bigquery_ema_pullback/**`.
8. `CI-002`: add a protected, bounded BigQuery acceptance workflow.
9. `GIT-001`: confirm the kickoff PR base before publishing.

## Completed Milestones

- Created the `kickoff` branch at the user's request.
- Created the Python 3.12 development environment.
- Added a standard BigQuery client and bounded table query.
- Implemented the 15-minute EMA21/EMA89 strategy and partial TP lifecycle.
- Generated nonempty quality and signal reports.
- Created the traceable kickoff implementation and CI/CD plan.
- Promoted operational status tracking to this repository-level document.
- Added DATA-001, EXEC-001, EXEC-002, and CAUSAL-001 helper foundations and
  expanded the focused suite from 9 to 45 passing tests.
- Completed `EMA-AUDIT-001`: exact QLD EMA21/EMA89 parity against an independent
  pandas calculation over the full 3,525-bar source window.
