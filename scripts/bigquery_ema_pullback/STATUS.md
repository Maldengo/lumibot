# BIGQUERY EMA PULLBACK KICKOFF STATUS

BigQuery-backed LumiBot test harness for a causal 15-minute EMA pullback strategy.

Last Updated: 2026-06-20

Status: 15-minute-only partial-TP revision implemented and verified on QQQ

Audience: Strategy developers and backtest reviewers

## Overview

This harness replays regular-session 15-minute bars from
`maldengo-454502.quant.bars_15min` through LumiBot's `PandasDataBacktesting`
engine. The current revision uses only EMA21 and EMA89 calculated from completed
15-minute bars. It has no daily-bar, daily-EMA, or daily-license dependency.

## North Star And Kickoff Objectives

The North Star is a reproducible backtest whose decision at each simulated bar
is unchanged when future bars are appended. The kickoff objectives are:

- authenticate through a standard BigQuery client using Application Default Credentials;
- retain LumiBot order lifecycle and portfolio accounting behavior;
- record query inputs, strategy parameters, trades, logs, and tearsheet metrics;
- prove prefix invariance for all signal features with deterministic tests.

## Decisions

| Decision | Current choice | Reason |
| --- | --- | --- |
| Working branch | `kickoff` | Explicit user choice |
| Strategy variant | 15-minute EMA pullback with partial TP | Explicit user choice |
| Source bars | Regular-session 15-minute OHLCV | Matches the source backtest default |
| Source timestamps | Bar starts, shifted +15 minutes for simulation | A decision can only use a completed bar |
| Intraday information | Current and earlier completed 15-minute bars | Prevents future-bar leakage |
| Trend | EMA89 greater than its prior 15-minute value | Simple causal definition of rising EMA89 |
| Bullish alignment | EMA21 above EMA89 and close above EMA89 | Uses only requested 15-minute EMAs |
| Pullback | Bar low touches EMA21 within 0.5% | Preserves the source pullback concept |
| Entry execution | LumiBot market order after the completed signal bar | Uses broker-style next-bar execution |
| TP1 | Close 50% at +5% | Preserves the latest staged kickoff parameter |
| TP2 | Close the runner at +10% | Implements “the rest runs to the next point” |
| Stop | Exit all remaining shares at -3% | Risk exit takes precedence inside ambiguous OHLC bars |
| Trend exit | Exit all remaining shares when EMA89 stops rising | Replaces the removed daily-license exit |
| Maximum hold | 200 bars | Preserves the latest staged kickoff parameter |
| Cooldown | 5 bars | Source strategy default |
| Position allocation | 95% of available cash | Leaves room for next-bar price movement |

## BigQuery Validation

- Client project: `maldengo-454502`
- Table rows observed: 341,807
- Tickers observed: 24
- Columns: `ticker`, `datetime`, OHLCV, `bar_interval`, `session`, `source`, `uploaded_at`
- Duplicate `(ticker, datetime)` values observed: none
- Data coverage observed: June 2024 through June 2025

## Local Environment

The ignored `.venv` uses Python 3.12 because LumiBot advertises Python 3.10-3.12.
It was installed with:

```bash
.venv/bin/python -m pip install -e . -r requirements_dev.txt \
  -r scripts/bigquery_ema_pullback/requirements.txt
```

## Run Command

Long backtests must use the repository safe-timeout wrapper:

```bash
/Users/robertgrzesik/bin/safe-timeout 1200s \
  .venv/bin/python -m scripts.bigquery_ema_pullback.run_backtest \
  --ticker QQQ
```

Run artifacts are written beneath `artifacts/bigquery_ema_pullback/`, which is
gitignored.

Each run prints two report paths:

- `tearsheet.html` — strategy-quality metrics, returns, and drawdown;
- `indicators.html` — candlesticks, EMA21, EMA89, and entry/TP/exit markers.

On machines where the canonical wrapper path is unavailable, the equivalent
portable 20-minute guard used during this kickoff is:

```bash
/usr/bin/perl -e 'alarm shift; exec @ARGV' 1200 \
  .venv/bin/python -m scripts.bigquery_ema_pullback.run_backtest \
  --ticker QQQ
```

## Verification

- `ruff`: passed for the harness and its test module.
- Targeted harness tests: 9 passed.
- Tests cover EMA seed parity, bar-close timestamp conversion, prefix
  invariance, removal of daily inputs, and the TP1/TP2 exit state machine.

## Run History

The initial QQQ run wrote
`artifacts/bigquery_ema_pullback/QQQ_20260621T003850Z`. It is retained locally
for diagnosis but rejected as a valid result. LumiBot's default 60-minute
pre-open lifecycle tick caused resting bracket orders to inspect Friday's stale
bar on three post-weekend mornings. The log correctly refused those fabricated
fills with `[FILL][REJECT]`.

The harness now:

- shifts BigQuery's bar-start timestamps forward 15 minutes so every simulated
  timestamp means "this bar has completed"; and
- sets both pre-open and pre-close lifecycle offsets to zero for this bar-driven
  harness.

The later `QQQ_20260621T004606Z` run completed after the timestamp correction,
but its indicators CSV contained only headers because the strategy had not
called LumiBot's chart APIs. The revised strategy now records OHLC candles,
EMA21, EMA89, and entry/exit markers on every completed bar.

The verified revision wrote
`artifacts/bigquery_ema_pullback/QQQ_20260621T021405Z`. Its quality tearsheet is
a 508 KB QuantStats report, and its 6 MB signal chart is backed by 11,905
indicator rows. The run completed 49 entries and exercised TP1 three times. The
reported total return is 23.05%, Sharpe is 2.56, and maximum drawdown is 8.27%.
These are backtest observations, not live-broker accuracy claims.

## Open Items

- Decide whether to expand from QQQ to all 24 tickers after the smoke run.
- Replay a live-traded interval before making any backtesting-accuracy claim.
