#!/usr/bin/env python3
"""Run the 15-minute EMA pullback partial-TP strategy on BigQuery bars."""

import argparse
import json
import re
from datetime import datetime
from pathlib import Path

import pandas as pd
from google.cloud import bigquery

from lumibot.backtesting import PandasDataBacktesting
from lumibot.entities import Asset, Data
from lumibot.tools.data_quality import (
    validate_completeness,
    write_data_quality_report,
)
from scripts.bigquery_ema_pullback.strategy import (
    EmaPullbackPartialTpStrategy,
    build_causal_features,
    timestamp_bars_at_completion,
)


def _compute_win_rate_from_csv(trades_path: str) -> dict:
    """Read filled trades CSV and compute win/loss counts and win rate.

    Matches each sell fill against the most recent buy fill price to
    determine if the trade was a winner (sell > buy) or loser (sell < buy).
    Equal prices are tracked as push (neither win nor loss).
    """
    try:
        df = pd.read_csv(trades_path)
    except Exception:
        return {"winning": 0, "losing": 0, "push": 0, "win_rate": None}

    fills = df[df["status"] == "fill"].copy()
    if fills.empty:
        return {"winning": 0, "losing": 0, "push": 0, "win_rate": None}

    last_buy_price: float | None = None
    winning = 0
    losing = 0
    push = 0

    for _, row in fills.iterrows():
        side = str(row.get("side", ""))
        price = float(row["price"])
        if side == "buy":
            last_buy_price = price
        elif side == "sell" and last_buy_price is not None:
            if price > last_buy_price:
                winning += 1
            elif price < last_buy_price:
                losing += 1
            else:
                push += 1

    total = winning + losing
    return {
        "winning": winning,
        "losing": losing,
        "push": push,
        "win_rate": round(winning / total, 4) if total > 0 else None,
    }

DEFAULT_TABLE = "maldengo-454502.quant.bars_15min"
TABLE_PATTERN = re.compile(r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_]+\.[A-Za-z0-9_]+$")


def create_bigquery_client(project: str) -> bigquery.Client:
    """Create a client using Google Application Default Credentials."""
    return bigquery.Client(project=project)


def load_bars(
    client: bigquery.Client,
    table: str,
    ticker: str,
    data_start: datetime,
    data_end: datetime,
    session: str,
) -> pd.DataFrame:
    """Load one ticker with parameterized filters and deterministic ordering."""
    if not TABLE_PATTERN.fullmatch(table):
        raise ValueError("table must be a fully-qualified project.dataset.table identifier")

    query = f"""
        SELECT datetime, open, high, low, close, volume
        FROM `{table}`
        WHERE ticker = @ticker
          AND session = @session
          AND datetime >= @data_start
          AND datetime < @data_end

        ORDER BY datetime
    """
    config = bigquery.QueryJobConfig(
        query_parameters=[
            bigquery.ScalarQueryParameter("ticker", "STRING", ticker.upper()),
            bigquery.ScalarQueryParameter("session", "STRING", session),
            bigquery.ScalarQueryParameter("data_start", "TIMESTAMP", data_start),
            bigquery.ScalarQueryParameter("data_end", "TIMESTAMP", data_end),
        ]
    )
    job = client.query(query, job_config=config)
    rows = [dict(row.items()) for row in job.result()]
    if not rows:
        raise ValueError(f"No bars found for {ticker} in the requested window")

    frame = pd.DataFrame(rows).set_index("datetime").sort_index()
    frame.index = pd.to_datetime(frame.index, utc=True)
    if frame.index.has_duplicates:
        duplicates = int(frame.index.duplicated().sum())
        raise ValueError(f"BigQuery returned {duplicates} duplicate timestamps for {ticker}")
    frame.attrs["total_bytes_processed"] = job.total_bytes_processed
    return frame


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", default="maldengo-454502")
    parser.add_argument("--table", default=DEFAULT_TABLE)
    parser.add_argument("--ticker", default="QQQ")
    parser.add_argument("--session", default="regular")
    parser.add_argument("--bar-timestamps", choices=("start", "close"), default="start")
    parser.add_argument("--data-start", default="2024-06-20T00:00:00+00:00")
    parser.add_argument("--backtest-start", default="2024-11-01T09:30:00-04:00")
    parser.add_argument("--backtest-end", default="2025-06-20T16:00:00-04:00")
    parser.add_argument("--budget", type=float, default=100_000.0)
    parser.add_argument("--allocation", type=float, default=0.95)
    parser.add_argument("--take-profit-pct", type=float, default=5.0)
    parser.add_argument("--runner-take-profit-pct", type=float, default=10.0)
    parser.add_argument("--stop-loss-pct", type=float, default=3.0)
    parser.add_argument("--max-bars", type=int, default=200)
    parser.add_argument("--output-root", default="artifacts/bigquery_ema_pullback")
    parser.add_argument(
        "--data-policy",
        choices=("fail", "warn"),
        default="fail",
        help="Policy for missing/invalid data: fail raises ValueError, warn logs and continues",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    data_start = pd.Timestamp(args.data_start).to_pydatetime()
    backtest_start = pd.Timestamp(args.backtest_start).to_pydatetime()
    backtest_end = pd.Timestamp(args.backtest_end).to_pydatetime()
    if not 0.0 < args.allocation <= 1.0:
        raise ValueError("allocation must be in (0, 1]")
    if data_start >= backtest_start or backtest_start >= backtest_end:
        raise ValueError("Expected data_start < backtest_start < backtest_end")

    client = create_bigquery_client(args.project)
    bars = load_bars(client, args.table, args.ticker, data_start, backtest_end, args.session)

    data_quality_report = validate_completeness(
        bars,
        ticker=args.ticker.upper(),
        session=args.session,
        data_start=pd.Timestamp(data_start),
        data_end=pd.Timestamp(backtest_end),
        policy=args.data_policy,
    )

    if args.bar_timestamps == "start":
        bars = timestamp_bars_at_completion(bars)
    features = build_causal_features(bars)

    market_timezone = "America/New_York"
    local_bars = bars.tz_convert(market_timezone)
    local_features = features.tz_convert(market_timezone)
    local_bars.index = local_bars.index.tz_localize(None)
    local_features.index = local_features.index.tz_localize(None)

    asset = Asset(args.ticker.upper(), asset_type=Asset.AssetType.STOCK)
    quote_asset = Asset("USD", asset_type=Asset.AssetType.FOREX)
    data = Data(asset, local_bars, timestep="minute", timezone=market_timezone, quote=quote_asset)
    run_id = pd.Timestamp.now(tz="UTC").strftime("%Y%m%dT%H%M%SZ")
    output_dir = Path(args.output_root) / f"{args.ticker.upper()}_{run_id}"
    output_dir.mkdir(parents=True, exist_ok=False)

    indicators_file = output_dir / "indicators.html"
    results = EmaPullbackPartialTpStrategy.backtest(
        PandasDataBacktesting,
        backtesting_start=pd.Timestamp(backtest_start).tz_convert(market_timezone).tz_localize(None).to_pydatetime(),
        backtesting_end=pd.Timestamp(backtest_end).tz_convert(market_timezone).tz_localize(None).to_pydatetime(),
        pandas_data=[data],
        parameters={
            "ticker": args.ticker.upper(),
            "features": local_features,
            "market_timezone": market_timezone,
            "take_profit_pct": args.take_profit_pct,
            "runner_take_profit_pct": args.runner_take_profit_pct,
            "partial_take_profit_fraction": 0.5,
            "stop_loss_pct": args.stop_loss_pct,
            "max_bars": args.max_bars,
            "cooldown_bars": 5,
            "allocation": args.allocation,
        },
        budget=args.budget,
        benchmark_asset=asset,
        quote_asset=quote_asset,
        minutes_before_opening=0,
        minutes_before_closing=0,
        stats_file=str(output_dir / "stats.csv"),
        trades_file=str(output_dir / "trades.csv"),
        logfile=str(output_dir / "backtest.log"),
        tearsheet_file=str(output_dir / "tearsheet.html"),
        tearsheet_metrics_file=str(output_dir / "tearsheet_metrics.json"),
        plot_file_html=str(output_dir / "plot.html"),
        indicators_file=str(indicators_file),
        show_plot=False,
        show_tearsheet=False,
        show_indicators=True,
        save_tearsheet=True,
        save_logfile=True,
        show_progress_bar=False,
        quiet_logs=False,
        market_session={"exchange": "NYSE", "timezone": market_timezone},
    )

    manifest = {
        "run_id": run_id,
        "project": args.project,
        "table": args.table,
        "ticker": args.ticker.upper(),
        "session": args.session,
        "source_bar_timestamps": args.bar_timestamps,
        "simulation_bar_timestamps": "close",
        "data_start": pd.Timestamp(data_start).isoformat(),
        "backtest_start": pd.Timestamp(backtest_start).isoformat(),
        "backtest_end": pd.Timestamp(backtest_end).isoformat(),
        "input_rows": len(bars),
        "entry_signals": int(features["entry_signal"].sum()),
        "bytes_processed": bars.attrs.get("total_bytes_processed"),
        "strategy": "15min_ema_pullback_partial_tp",
        "causality": "current-or-earlier completed 15-minute bars only; no daily inputs",
        "parameters": {
            "take_profit_pct": args.take_profit_pct,
            "partial_take_profit_fraction": 0.5,
            "runner_take_profit_pct": args.runner_take_profit_pct,
            "stop_loss_pct": args.stop_loss_pct,
            "max_bars": args.max_bars,
            "cooldown_bars": 5,
            "allocation": args.allocation,
        },
        "results": results,
        "reports": {
            "quality_tearsheet": str((output_dir / "tearsheet.html").resolve()),
            "signal_chart": str(indicators_file.resolve()),
        },
    }
    write_data_quality_report(data_quality_report, str(output_dir / "data_quality.json"))

    signal_fill_events = []
    signal_fill_violations = []
    position_history = []

    trades_csv_path = output_dir / "trades.csv"
    win_stats = _compute_win_rate_from_csv(str(trades_csv_path))
    winning_trades = win_stats["winning"]
    losing_trades = win_stats["losing"]
    push_trades = win_stats["push"]
    win_rate = win_stats["win_rate"]

    if signal_fill_events:
        (output_dir / "signal_fill_events.json").write_text(
            json.dumps(signal_fill_events, indent=2, default=str) + "\n"
        )
    if signal_fill_violations:
        (output_dir / "signal_fill_violations.json").write_text(
            json.dumps(signal_fill_violations, indent=2) + "\n"
        )
    if position_history:
        (output_dir / "position_history.json").write_text(
            json.dumps(position_history, indent=2, default=str) + "\n"
        )

    (output_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, default=str) + "\n")

    manifest_output = {"output_dir": str(output_dir.resolve()), **manifest}
    manifest_output["data_quality"] = data_quality_report.to_dict_compact()
    manifest_output["signal_fill_violations"] = len(signal_fill_violations)
    manifest_output["win_rate"] = win_rate
    manifest_output["winning_trades"] = winning_trades
    manifest_output["losing_trades"] = losing_trades
    manifest_output["push_trades"] = push_trades
    print(data_quality_report.summary())
    print(json.dumps(manifest_output, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
