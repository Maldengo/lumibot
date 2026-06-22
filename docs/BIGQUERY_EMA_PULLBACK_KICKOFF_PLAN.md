# BIGQUERY EMA PULLBACK KICKOFF PLAN

Implementation and delivery plan for a trustworthy BigQuery-backed 15-minute EMA pullback research harness.

Last Updated: 2026-06-21

Status: Implementation in progress; foundational helpers added, integration acceptance open

Audience: Strategy developers, reviewers, CI maintainers, and future AI agents

## Overview

This document is the source of truth for the kickoff PR that turns the existing
BigQuery EMA pullback prototype into a trustworthy, reproducible research
harness. Accuracy and auditability come before parameter optimization. The PR
must first detect incomplete market data and enforce causal execution, then add
walk-forward optimization and GitHub automation.

The implementation lives under `scripts/bigquery_ema_pullback/`. Operational
progress and run evidence are recorded in the repository-level `STATUS.md`,
which is the global status source for all active initiatives.

## North Star And Objectives

The North Star is a backtest whose decisions and fills reproduce information
that would have been available in a live broker path at that instant.

Kickoff objectives:

1. Reject unexplained gaps without fabricating or forward-filling market data.
2. Prove that appending future bars cannot change prior signals or fills.
3. Fill completed-bar signals no earlier than the next tradable price.
4. Evaluate parameters only with out-of-sample, walk-forward results.
5. Make every change, decision, test, and generated artifact traceable in Git.

## Traceability Contract

Every implementation item below has a stable identifier. Agents working on this
project must:

1. Update the item's status in this document: `Planned`, `In Progress`,
   `Blocked`, or `Complete`.
2. Record material design choices in the Decision Log before or with the code.
3. Link changed files, tests, and artifact paths in the Evidence Log.
4. Update root `STATUS.md` after every meaningful test or BigQuery run.
5. Never mark an item complete without its acceptance criteria and tests.
6. Preserve failed-run evidence when it explains a correctness decision.
7. Add new scope as a new stable item rather than silently expanding an
   existing item.

Commit messages and PR descriptions should reference the relevant identifiers,
for example `DATA-001` or `EXEC-002`.

## Implementation Workstream

### DATA-001: Exchange-Calendar Completeness Validation

Status: In Progress

Implement validation before feature calculation using the NYSE calendar:

- recognize holidays, early closes, and daylight-saving transitions;
- identify missing regular trading sessions and individual 15-minute bars;
- validate duplicate timestamps, null values, nonpositive prices, and invalid
  OHLC relationships;
- never synthesize, interpolate, or forward-fill missing bars;
- support explicit `fail` and `warn` policies through function or CLI
  parameters, not new environment variables; and
- write a `data_quality.json` artifact for every run.

Acceptance criteria:

- an unexplained missing session or bar fails by default;
- valid holidays and early closes pass;
- the report lists expected, observed, and missing timestamps;
- tests cover a holiday, half-day, missing session, missing bar, DST boundary,
  invalid OHLC, null value, and duplicate timestamp.

Acceptance audit notes:

- The validator and focused tests are implemented.
- Requested leading/trailing sessions are not yet validated because the
  calendar range is derived from the first and last observed bar rather than
  `data_start` and `data_end`.
- A failed validation raises before the artifact directory is created, so the
  required `data_quality.json` is not preserved for failed runs.
- `expected_bars_per_session` currently reports the 15-minute interval rather
  than the expected session bar count.

### EXEC-001: Strict Signal-To-Fill Timing

Status: In Progress

Enforce this contract:

```text
Bar N completes -> calculate signal -> queue order -> fill at Bar N+1 open
```

Entries and discretionary exits must not fill against a close that was needed
to produce their signal. Missing next bars must not produce stale fills.
Broker-native stop and limit behavior must remain explicit and separately
tested.

Acceptance criteria:

- no entry or discretionary exit fills during its signal bar;
- the first eligible fill is the next available bar open;
- a missing next bar does not reuse a stale price;
- emitted trade events preserve signal time, submission time, and fill time;
- a deterministic regression test verifies the exact event sequence.

Acceptance audit notes:

- `SignalFillTracker` detects a same-bar fill, but the strategy still submits
  its market order on the signal bar. Detection does not enforce next-bar-open
  execution.
- The helper tests construct valid next-bar events manually; they do not run
  the integrated strategy and prove its actual event sequence or fill price.
- `Strategy.backtest()` returns metrics without the strategy instance, so the
  current post-run lookup through `results.get("strategy")` cannot retrieve the
  tracker. Signal/fill artifacts therefore remain empty unless the integration
  path is redesigned.

### EXEC-002: Partial Take-Profit Lifecycle

Status: In Progress

Harden the two-stage exit lifecycle:

- TP1 closes the configured fraction, currently 50% at +5%;
- TP2 closes the runner, currently at +10%;
- stop loss applies to all remaining shares;
- define and test priority when one OHLC bar crosses both stop and target;
- define whether the runner moves to breakeven or retains the original stop;
- prevent duplicate exits and orphaned orders.

Acceptance criteria:

- quantities reconcile exactly after TP1 and final exit;
- stop-versus-target priority is documented and deterministic;
- canceled/rejected partial exits leave recoverable local state;
- chart markers and trade artifacts distinguish TP1, TP2, stop, trend, and
  maximum-hold exits.

Acceptance audit notes:

- Quantity reconciliation helpers and focused tests are implemented.
- The post-run strategy-instance retrieval issue prevents the integrated
  position history from being written by the current runner.
- Final exits are recorded with the generic reason `final`, so the history
  does not yet distinguish TP2, stop, trend, and maximum-hold exits.
- Cancellation resets flags, but rejected-order recovery and integrated
  cancellation/rejection quantity reconciliation remain unproven.

### CAUSAL-001: Causality Proof Suite

Status: In Progress

Extend the existing prefix-invariance tests to cover features, signals, order
submission, and fills. Test truncated datasets at multiple split points rather
than only one prefix.

Acceptance criteria:

- appending any suffix leaves all prior feature values and signals unchanged;
- fills never appear before their originating signal;
- the suite covers warm-up boundaries for EMA21 and EMA89;
- the suite runs without BigQuery credentials.

Acceptance audit notes:

- Multi-split feature and signal prefix invariance plus EMA warm-up coverage
  are implemented.
- Order-submission and fill invariance are represented by standalone tracker
  examples, not truncated integrated strategy replays. Fill-level causality is
  therefore still open alongside `EXEC-001`.

### EMA-AUDIT-001: Independent EMA Formula Parity

Status: In Progress

Verify that the strategy's 15-minute EMA21 and EMA89 use the standard recursive
EMA definition on regular-session closes:

```text
alpha = 2 / (period + 1)
EMA_initial = SMA(first period closes)
EMA_t = alpha * close_t + (1 - alpha) * EMA_(t-1)
```

Validation result:

- queried all 3,525 QLD regular-session 15-minute bars used by
  `QLD_20260621T162758Z`;
- independently constructed the SMA seed and delegated subsequent recursive
  calculation to pandas `ewm(adjust=False)`;
- EMA21 maximum absolute error: `0`;
- EMA89 maximum absolute error: `0`; and
- after the full warm-up history, the latest value also matched pandas' common
  first-close-seeded convention with difference `0` at displayed precision.

Interpretation:

- the formula is correct for the requested 15-minute strategy;
- a 15-minute EMA21 covers 21 bars, or about 5.25 trading hours, and EMA89
  covers about 22.25 trading hours, or 3.4 regular sessions;
- the comparison phone screenshot shows QQQ with `Daily` selected, so its EMA21
  and EMA89 cover 21 and 89 trading days and are expected to look substantially
  smoother; and
- exact visual parity with a broker app additionally requires the same symbol,
  timeframe, session policy, corporate-action adjustment, history window, and
  bar-close convention.

### VIZ-001: Market-Hours-Only Final Plot

Status: In Progress

Implementation: Native Plotly rangebreaks in `lumibot.tools.indicators.plot_indicators()`.
Candlestick appearance and density are explicitly deferred; this item changes
the time axis and filtering only. The reporting path must not alter strategy
inputs, signals, orders, fills, or PnL.

Native correction required:

- implement this in the existing `lumibot.tools.indicators.plot_indicators()`
  renderer rather than a new Plotly module;
- add an explicit optional session-plot configuration and preserve current
  behavior for callers that do not provide one;
- thread the option through the existing Strategy backtest/reporting path;
- remove `_filter_to_market_hours()` from the strategy data pipeline; filtering
  rows before feature calculation changes EMA values, signals, fills, and PnL;
- do not treat row filtering as x-axis compression: Plotly date axes retain
  overnight/weekend width unless native `rangebreaks` are configured; and
- account for source timestamps being bar starts. Dropping 09:30 before the
  +15-minute completion shift incorrectly removes the valid 09:30–09:45 bar.

Audit of `QLD_20260621T171317Z` found a defect in the first native-rangebreak
implementation. Trace timestamps have already been converted to UTC-naive, but
the recurring hourly rangebreaks use New York wall-clock strings such as
`16:00:00` to `09:30:00`. Plotly interprets both in one coordinate system, so
the breaks hide valid market data and connect the EMA across those hidden
points, producing the sharp apparent jumps. The artifact also contains 115
mostly duplicate hourly breaks. Replace them with explicit NYSE
close-to-next-open bounds converted to UTC-naive, matching the traces; this also
handles DST, holidays, and early closes without recurring half-day rules.

The follow-up `QLD_20260621T172120Z` converted the recurring pairs to UTC and
deduplicated them, but still used `pattern="hour"`. Because the run spans EST
and EDT, Plotly applied both UTC hour pairs globally and hid about one valid
hour from every session. The correction uses one absolute UTC-naive
close-to-next-open interval per pair of consecutive NYSE sessions, with no
recurring hour, weekend, or holiday patterns.

Implementation plan:

1. Convert every plotted timestamp to `America/New_York` wall time before
   constructing traces. Do not use fixed UTC market hours because daylight
   saving time changes the UTC offset.
2. Build the allowed plotting intervals from the NYSE schedule already used by
   `DATA-001`, including holidays and early closes.
3. Retain only completed regular-session bars: normally 09:45 through 16:00
   Eastern for 15-minute bar-close timestamps, and through the scheduled close
   on half-days.
4. Apply the identical timestamp filter to EMA21, EMA89, candlestick data, and
   every entry/exit marker so traces cannot drift onto different axes.
5. Add Plotly range breaks inside the native renderer's existing
   `fig.update_xaxes()` call for weekends, exchange holidays, and the nightly
   interval between one session close and the next session open. Preserve all
   historical market sessions; range breaks remove blank time rather than data.
6. Keep the range slider and full-history option, but ensure neither reintroduces
   overnight or closed-session whitespace.
7. Record the timezone, session policy, and range-break configuration in the
   run manifest.

Acceptance criteria:

- no plotted timestamp is outside its NYSE regular-session interval;
- normal sessions contain only completed-bar timestamps from 09:45 through
  16:00 Eastern;
- early-close sessions end at their exchange-scheduled close;
- weekends, holidays, and overnight periods occupy no visible x-axis width;
- winter and summer samples render at the same Eastern wall-clock hours despite
  DST changes;
- every price, EMA, and marker trace uses the same filtered timestamp domain;
- selecting the full-history range still shows market hours only; and
- structural tests inspect the generated Plotly layout and trace timestamps,
  including normal-day, half-day, holiday, weekend, and DST cases.

Deferred scope:

- improving candlestick styling, width, or default zoom;
- resolving the strategy-callback omission of the final completed bar solely
  for visual smoothness; and
- changing EMA calculations or trading behavior.

Diagnosis from `QLD_20260621T162758Z`:

- the HTML contains a `candlestick` trace on the same `x`/`y` axes as both EMA
  traces;
- 2,850 candles across roughly five and a half months are displayed at once,
  making the candle bodies effectively subpixel;
- exactly 25 bars are plotted for each of 114 normal sessions, omitting the
  16:00 completed bar even though it contributes to EMA state; and
- all 113 apparent EMA recurrence discontinuities occur at session openings,
  matching that hidden prior-session bar rather than corrupted EMA math.

### OPT-001: Walk-Forward Optimization Harness

Status: Planned

Add a reproducible optimization entry point under
`scripts/bigquery_ema_pullback/`. Independent parameter/window runs should use
process-level concurrency while each LumiBot simulation remains serial.

Initial search dimensions:

- pullback tolerance;
- EMA89 slope lookback and minimum slope;
- TP1, TP2, partial fraction, and stop loss;
- cooldown and maximum hold;
- optional breakeven or trailing stop for the runner.

Acceptance criteria:

- training, validation, and final holdout windows are explicit and nonoverlapping;
- the final holdout is never used for parameter selection;
- results include return, Sharpe, maximum drawdown, trade count, turnover, and
  parameter stability across windows and tickers;
- realistic fees and slippage assumptions are recorded;
- the selected result is a stable parameter region, not merely the single
  highest score;
- the manifest records input query, data-quality result, parameters, code
  revision, random seed if applicable, and artifact paths.

### OPT-002: Candidate Experiments

Status: Planned

After the trustworthy baseline is complete, evaluate:

- EMA21 rising and minimum EMA21/EMA89 separation;
- close recovery above EMA21 after a pullback;
- multi-bar or regression-based EMA89 slope;
- volume and time-of-day filters;
- ATR-based stops, targets, and position sizing;
- breakeven or EMA21/ATR trailing runner exits; and
- volatility or broad-market regime filters.

Each experiment must be isolated, compared to the same baseline, and reported
out of sample. Experiments that do not improve a prespecified North Star metric
must not become defaults.

## GitHub CI/CD Workstream

### CI-001: Deterministic Pull-Request Checks

Status: Planned

The current main CI path filter does not include `scripts/**`. Add focused
coverage for:

```text
scripts/bigquery_ema_pullback/**
tests/test_bigquery_ema_pullback_harness.py
.github/workflows/**
```

Required checks:

- Ruff for the harness and tests;
- data-quality, causality, and exit-state unit tests;
- Python 3.10 and 3.12 compatibility;
- a deterministic smoke backtest using a small checked-in real-data fixture
  with documented provenance; and
- artifact assertions proving the tearsheet and indicator outputs are nonempty.

PR checks must not require secrets, BigQuery, a downloader, or network access.
Do not fabricate market data to make the smoke backtest pass.

### CI-002: Credentialed BigQuery Acceptance Workflow

Status: Planned

Add an opt-in `workflow_dispatch` workflow, with a scheduled run only after the
manual path is stable:

- authenticate through GitHub OIDC/Workload Identity when available;
- use a protected GitHub environment and least-privilege read access;
- query a bounded ticker/date window with a maximum bytes-billed guard;
- apply a 20-minute command timeout;
- never run credentialed jobs for untrusted fork PRs;
- upload manifest, logs, trades, data-quality report, tearsheet, and signal chart;
- retain enough history to compare regression runs without committing artifacts.

Acceptance criteria:

- the manual workflow succeeds on QQQ;
- authentication values never appear in logs or artifacts;
- data or simulation failure is distinguished from report-generation failure;
- uploaded artifacts can reproduce the reported metrics.

### CD-001: Research Artifact Promotion Boundary

Status: Planned

This kickoff has no production trading deployment. Continuous delivery means:

- preserving validated artifacts after merge;
- running scheduled regression backtests;
- surfacing metric and data-quality regressions; and
- gating any future release on deterministic CI and acceptance evidence.

Automatic strategy deployment or live trading is explicitly out of scope. That
requires a separate PR and live-broker replay against fills and realized PnL.

### GIT-001: Kickoff PR Delivery

Status: Blocked

Work remains on the explicitly requested `kickoff` branch. Before publishing,
confirm the PR base because repository automation currently differs by branch:
main CI targets `main`, documentation targets `dev`, and repository release
instructions prefer the active `version/*` branch.

Planned commit sequence:

1. `test: define data quality and execution causality contracts`
2. `feat: validate exchange-calendar bar completeness`
3. `fix: enforce next-bar strategy execution`
4. `feat: add walk-forward optimization harness`
5. `ci: add deterministic and BigQuery acceptance workflows`
6. `docs: document methodology, artifacts, and CI runbook`

The PR description must list every work-item identifier, its status, test
evidence, known limitations, and the exact artifact paths from the acceptance
run.

## Documentation Workstream

### DOC-001: Engineering Documentation

Status: In Progress

- Keep this plan current as the implementation source of truth.
- Keep root `STATUS.md` current as the global operational log, with evidence
  filed under the relevant initiative.
- Update `docs/BACKTESTING_ARCHITECTURE.md` for any execution-model or data-flow
  changes that generalize beyond this harness.
- Add a dated handoff under `docs/handoffs/` when work crosses sessions or agents.

### DOC-002: Public Documentation Review

Status: Planned

Review `docsrc/` for a suitable public page when the harness becomes a supported
user-facing example. Until then, do not present an experimental project script
as a stable LumiBot API. Record the review decision in the Decision Log.

## Decision Log

| Date | ID | Decision | Reason | Status |
| --- | --- | --- | --- | --- |
| 2026-06-20 | D-001 | Accuracy and data integrity precede optimization | Optimizing optimistic or incomplete simulations produces misleading parameters | Accepted |
| 2026-06-20 | D-002 | Missing data is reported or rejected, never filled | LumiBot's backtesting architecture forbids fabricated market data | Accepted |
| 2026-06-20 | D-003 | PR CI is deterministic and secret-free | Forks and reviewers must be able to validate correctness safely | Accepted |
| 2026-06-20 | D-004 | BigQuery validation is a separate protected acceptance workflow | External credentials and cost should not gate ordinary unit tests | Accepted |
| 2026-06-20 | D-005 | No automatic production strategy deployment in kickoff | Live-broker replay is required before an accuracy or production claim | Accepted |
| 2026-06-20 | D-006 | Runner retains original stop loss (no breakeven move) | Simpler behavior reduces surprise; breakeven can be added as OPT-002 experiment | Accepted |
| 2026-06-20 | D-007 | Stop loss always takes priority over take-profit in ambiguous OHLC bars | `determine_exit_action` checks low <= stop_price before high >= tp_price | Accepted |
| 2026-06-20 | D-008 | Data quality default policy is `fail` | Unexplained gaps must halt loudly; `--data-policy warn` available for exploration | Accepted |
| 2026-06-20 | D-009 | SignalFillTracker records signal bar, submission bar, and fill bar separately | Enables post-hoc validation without changing LumiBot order lifecycle | Accepted |
| 2026-06-21 | D-010 | VIZ-001 is limited to NYSE market-hour filtering and time-axis compression | User deferred candlestick work; a narrow reporting-only change is easier to verify and cannot affect trading semantics | Accepted |
| 2026-06-21 | D-011 | Strategy EMA21 and EMA89 remain 15-minute regular-session indicators | This matches the explicit strategy requirement; a Daily broker-app chart is not a like-for-like reference | Accepted |
| 2026-06-21 | D-012 | Implement market-hours compression in LumiBot's native indicator renderer | `plot_indicators()` already owns the axes; an opt-in native option avoids a duplicate plotting stack and protects non-equity markets | Accepted |

## Evidence Log

| Date | Work item | Evidence | Result |
| --- | --- | --- | --- |
| 2026-06-20 | Baseline | `tests/test_bigquery_ema_pullback_harness.py` | 9 tests passed before kickoff hardening |
| 2026-06-20 | Baseline | `artifacts/bigquery_ema_pullback/QQQ_20260621T021405Z` | QQQ smoke run produced trades, tearsheet, and signal chart |
| 2026-06-20 | DOC-001 | `docs/BIGQUERY_EMA_PULLBACK_KICKOFF_PLAN.md` | Traceable implementation plan created |
| 2026-06-20 | DATA-001 through CAUSAL-001 | `tests/test_bigquery_ema_pullback_harness.py` | 45 focused tests passed; Ruff passed |
| 2026-06-20 | Acceptance audit | Strategy, runner, tracker, reconciler, and validator integration review | Foundations implemented; DATA-001, EXEC-001, EXEC-002, and CAUSAL-001 remain in progress |
| 2026-06-20 | DATA-001 | `lumibot/tools/data_quality.py` | NYSE-calendar validation, fail/warn policy, `data_quality.json` artifact |
| 2026-06-20 | DATA-001 | `tests/test_bigquery_ema_pullback_harness.py::TestDataQualityValidation` | 12 tests: holiday, half-day, missing bar, missing session, null, nonpositive, invalid OHLC, duplicate, DST, fail/warn policies |
| 2026-06-20 | EXEC-001 | `lumibot/tools/signal_fill_tracker.py` | SignalFillTracker records signal→submission→fill with violation detection |
| 2026-06-20 | EXEC-001 | `tests/test_bigquery_ema_pullback_harness.py::TestSignalFillTracker` | 6 tests: entry/exit tracking, same-bar violation, multi-event ordering |
| 2026-06-20 | EXEC-002 | `lumibot/tools/position_reconciler.py` | PositionHistory tracks entry/partial/final exits with quantity reconciliation |
| 2026-06-20 | EXEC-002 | `tests/test_bigquery_ema_pullback_harness.py::TestPositionReconciler` | 4 tests: reconcile, mismatch detection, orphaned detection, dict serialization |
| 2026-06-20 | CAUSAL-001 | `tests/test_bigquery_ema_pullback_harness.py::TestCausalityProofs` | 7 tests: multi-split prefix invariance, EMA warmup, signal causality, bar_number monotonicity |
| 2026-06-20 | Integration | `scripts/bigquery_ema_pullback/run_backtest.py` | DATA-001/EXEC-001/EXEC-002 artifacts written to output directory |
| 2026-06-21 | VIZ-001 | `artifacts/bigquery_ema_pullback/QLD_20260621T162758Z` structural chart audit | Candlestick exists but is over-compressed; one chart bar per session is omitted, producing apparent EMA opening kinks |
| 2026-06-21 | EMA-AUDIT-001 | Read-only BigQuery QLD query plus independent pandas `ewm` reference over 3,525 bars | EMA21 and EMA89 each matched with maximum absolute error `0` |
| 2026-06-21 | VIZ-001 (native) | `lumibot/tools/indicators.py::_build_market_session_rangebreaks` | Plotly rangebreaks: weekends, holidays, overnight gaps |
| 2026-06-21 | VIZ-001 (native) | `lumibot/tools/indicators.py::plot_indicators` | `market_session` param threads rangebreaks into `fig.update_xaxes()` |
| 2026-06-21 | VIZ-001 (native) | `lumibot/strategies/_strategy.py` | `market_session` kwarg → strategy attr → `plot_indicators()` |
| 2026-06-21 | VIZ-001 (native) | `scripts/bigquery_ema_pullback/run_backtest.py` | Passes `market_session={"exchange":"NYSE","timezone":...}`; removed pre-feature filter |
| 2026-06-21 | VIZ-001 audit | `artifacts/bigquery_ema_pullback/QLD_20260621T171317Z/indicators.html` | UTC-naive traces conflict with 115 mostly duplicate New York wall-clock rangebreaks, hiding valid intraday points and creating apparent EMA jumps |
| 2026-06-21 | VIZ-001 audit | `artifacts/bigquery_ema_pullback/QLD_20260621T172120Z/indicators.html` | Recurring EST and EDT UTC hour patterns both apply globally, hiding valid session data; replaced with absolute schedule intervals |
| 2026-06-21 | VIZ-001 tests | `tests/test_indicators_market_session_rangebreaks.py` | Absolute-break coverage for DST transition, winter/summer session points, and NYSE early close |

## Definition Of Done

The kickoff plan is complete only when:

- unexplained missing non-holiday data fails loudly;
- prefix-invariance and next-bar execution tests pass;
- no synthetic bars or stale-price fills are introduced;
- TP1 and runner quantities reconcile under fill, cancellation, and rejection;
- optimization reports only valid out-of-sample selection results;
- PR CI works without secrets;
- the protected BigQuery workflow produces inspectable artifacts;
- documentation, decisions, and evidence are current; and
- the PR base and release path are explicitly approved.
