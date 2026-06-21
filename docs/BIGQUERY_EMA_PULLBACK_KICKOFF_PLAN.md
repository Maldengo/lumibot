# BIGQUERY EMA PULLBACK KICKOFF PLAN

Implementation and delivery plan for a trustworthy BigQuery-backed 15-minute EMA pullback research harness.

Last Updated: 2026-06-20

Status: Approved for planning; implementation not started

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

Status: Planned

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

### EXEC-001: Strict Signal-To-Fill Timing

Status: Planned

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

### EXEC-002: Partial Take-Profit Lifecycle

Status: Planned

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

### CAUSAL-001: Causality Proof Suite

Status: Planned

Extend the existing prefix-invariance tests to cover features, signals, order
submission, and fills. Test truncated datasets at multiple split points rather
than only one prefix.

Acceptance criteria:

- appending any suffix leaves all prior feature values and signals unchanged;
- fills never appear before their originating signal;
- the suite covers warm-up boundaries for EMA21 and EMA89;
- the suite runs without BigQuery credentials.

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

## Evidence Log

| Date | Work item | Evidence | Result |
| --- | --- | --- | --- |
| 2026-06-20 | Baseline | `tests/test_bigquery_ema_pullback_harness.py` | 9 tests passed before kickoff hardening |
| 2026-06-20 | Baseline | `artifacts/bigquery_ema_pullback/QQQ_20260621T021405Z` | QQQ smoke run produced trades, tearsheet, and signal chart |
| 2026-06-20 | DOC-001 | `docs/BIGQUERY_EMA_PULLBACK_KICKOFF_PLAN.md` | Traceable implementation plan created |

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
