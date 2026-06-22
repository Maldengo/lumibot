"""Exchange-calendar completeness validation for OHLCV bar data.

Validates that bar data is complete and free of structural errors before
it reaches strategy code.  Never synthesizes, interpolates, or forward-fills
missing data.  Works with any OHLCV DataFrame and any pandas_market_calendars
exchange.
"""

import json
from dataclasses import dataclass, field
from typing import Literal

import pandas as pd
import pandas_market_calendars as mcal

Policy = Literal["fail", "warn"]


@dataclass
class DataQualityReport:
    """Structured result of a completeness validation pass."""

    ticker: str
    session: str
    data_start: str
    data_end: str
    policy: Policy
    passed: bool = True

    total_rows: int = 0
    duplicate_timestamps: int = 0
    null_values: dict[str, int] = field(default_factory=dict)
    nonpositive_prices: dict[str, int] = field(default_factory=dict)
    invalid_ohlc: int = 0

    expected_sessions: int = 0
    observed_sessions: list[str] = field(default_factory=list)
    missing_sessions: list[str] = field(default_factory=list)
    half_day_sessions: list[str] = field(default_factory=list)
    holiday_sessions: list[str] = field(default_factory=list)

    missing_bars: dict[str, list[str]] = field(default_factory=dict)
    bar_minutes: int = 15

    issues: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    # ── summary / detailed output ──────────────────────────────────────

    def summary(self) -> str:
        """One-line summary suitable for success output."""
        if self.passed:
            return (
                f"Data quality PASSED: {self.total_rows} rows across "
                f"{len(self.observed_sessions)} sessions, "
                f"{len(self.holiday_sessions)} holidays, 0 issues"
            )
        total_missing = sum(len(v) for v in self.missing_bars.values())
        parts = [f"Data quality FAILED: {len(self.errors)} errors, {len(self.issues)} issues"]
        if self.missing_sessions:
            parts.append(f"{len(self.missing_sessions)} missing sessions")
        if total_missing:
            parts.append(f"{total_missing} missing bars across {len(self.missing_bars)} sessions")
        if self.null_values:
            parts.append(f"nulls in {sorted(self.null_values)}")
        if self.invalid_ohlc:
            parts.append(f"{self.invalid_ohlc} invalid OHLC rows")
        return "; ".join(parts)

    def detailed_report(self) -> str:
        """Multi-line detailed report for failure diagnostics.

        Shows exact time ranges where data is missing, per session.
        """
        lines = [self.summary(), "─" * 60]

        if self.errors:
            lines.append("Errors:")
            for e in self.errors:
                lines.append(f"  • {e}")

        if self.missing_sessions:
            lines.append(f"\nMissing sessions ({len(self.missing_sessions)}):")
            for s in self.missing_sessions:
                lines.append(f"  • {s}")

        if self.half_day_sessions:
            lines.append(f"\nHalf-day / early-close sessions ({len(self.half_day_sessions)}):")
            for s in self.half_day_sessions:
                lines.append(f"  • {s}")

        if self.missing_bars:
            lines.append(f"\nMissing bars by session ({len(self.missing_bars)} affected):")
            for date_str, times in sorted(self.missing_bars.items()):
                lines.append(f"  {date_str}: {len(times)} missing bars")
                if len(times) <= 10:
                    lines.append(f"    Times: {', '.join(times)}")
                else:
                    lines.append(f"    First 5: {', '.join(times[:5])}")
                    lines.append(f"    Last 5:  {', '.join(times[-5:])}")

        if self.null_values:
            lines.append(f"\nNull values by column: {self.null_values}")

        if self.nonpositive_prices:
            lines.append(f"\nNon-positive prices by column: {self.nonpositive_prices}")

        if self.issues:
            lines.append("\nAll issues:")
            for i in self.issues:
                lines.append(f"  • {i}")

        if self.holiday_sessions:
            lines.append(f"\nHolidays in range ({len(self.holiday_sessions)}):")
            for h in self.holiday_sessions:
                lines.append(f"  • {h}")

        lines.append("─" * 60)
        return "\n".join(lines)

    def to_dict(self) -> dict:
        result = {
            "passed": self.passed,
            "ticker": self.ticker,
            "session": self.session,
            "data_start": self.data_start,
            "data_end": self.data_end,
            "policy": self.policy,
            "total_rows": self.total_rows,
            "duplicate_timestamps": self.duplicate_timestamps,
            "null_values": self.null_values,
            "nonpositive_prices": self.nonpositive_prices,
            "invalid_ohlc": self.invalid_ohlc,
            "expected_sessions": self.expected_sessions,
            "observed_sessions": self.observed_sessions,
            "missing_sessions": self.missing_sessions,
            "half_day_sessions": self.half_day_sessions,
            "holiday_sessions": self.holiday_sessions,
            "missing_bars": self.missing_bars,
            "bar_minutes": self.bar_minutes,
            "issues": self.issues,
            "errors": self.errors,
        }
        if self.missing_bars:
            result["missing_bars_total"] = sum(len(v) for v in self.missing_bars.values())
        else:
            result["missing_bars_total"] = 0
        return result

    def to_dict_compact(self) -> dict:
        """Return a minimal dict suitable for console/log output.

        On success, suppresses verbose arrays (observed_sessions, holidays, etc.).
        On failure, returns the full detail.
        """
        if self.passed:
            return {
                "passed": True,
                "ticker": self.ticker,
                "summary": self.summary(),
                "total_rows": self.total_rows,
                "observed_sessions": len(self.observed_sessions),
                "expected_sessions": self.expected_sessions,
                "holidays": len(self.holiday_sessions),
                "half_days": len(self.half_day_sessions),
            }
        return self.to_dict()


# ── helpers ────────────────────────────────────────────────────────────


def _trading_schedule(
    start: pd.Timestamp, end: pd.Timestamp, tz: str = "America/New_York"
) -> pd.DataFrame:
    """Return NYSE trading schedule for the date range."""
    cal = mcal.get_calendar("NYSE")
    return cal.schedule(start_date=start, end_date=end, tz=tz)


def _expected_bar_times_for_session(
    session_date: pd.Timestamp,
    schedule: pd.DataFrame,
    bar_minutes: int = 15,
    tz: str = "America/New_York",
) -> list[pd.Timestamp]:
    """Return the list of expected bar-start times for one session."""
    if session_date not in schedule.index:
        return []

    row = schedule.loc[session_date]
    market_open = pd.Timestamp(row["market_open"])
    market_close = pd.Timestamp(row["market_close"])

    if pd.isna(market_open) or pd.isna(market_close):
        return []

    if market_open.tz is None:
        market_open = market_open.tz_localize(tz)
    if market_close.tz is None:
        market_close = market_close.tz_localize(tz)

    bar_times = []
    current = market_open
    delta = pd.Timedelta(minutes=bar_minutes)
    while current < market_close:
        bar_times.append(current)
        current += delta

    return bar_times


def _validate_ohlc_relationships(frame: pd.DataFrame) -> tuple[int, list[str]]:
    """Check that OHLC values satisfy basic ordering constraints."""
    issues: list[str] = []
    required = {"open", "high", "low", "close"}
    if not required.issubset(frame.columns):
        return 0, []

    opn, high, low, cls = frame["open"], frame["high"], frame["low"], frame["close"]

    high_lt_open = (high < opn).sum()
    high_lt_close = (high < cls).sum()
    low_gt_open = (low > opn).sum()
    low_gt_close = (low > cls).sum()
    high_lt_low = (high < low).sum()

    total = int(high_lt_open + high_lt_close + low_gt_open + low_gt_close + high_lt_low)
    if high_lt_open:
        issues.append(f"{high_lt_open} rows where high < open")
    if high_lt_close:
        issues.append(f"{high_lt_close} rows where high < close")
    if low_gt_open:
        issues.append(f"{low_gt_open} rows where low > open")
    if low_gt_close:
        issues.append(f"{low_gt_close} rows where low > close")
    if high_lt_low:
        issues.append(f"{high_lt_low} rows where high < low")

    return total, issues


def _validate_null_values(frame: pd.DataFrame) -> dict[str, int]:
    """Count null values per OHLCV column."""
    result: dict[str, int] = {}
    for col in ("open", "high", "low", "close", "volume"):
        if col in frame.columns:
            n = int(frame[col].isna().sum())
            if n > 0:
                result[col] = n
    return result


def _validate_nonpositive_prices(frame: pd.DataFrame) -> dict[str, int]:
    """Count rows with non-positive OHLC values."""
    result: dict[str, int] = {}
    for col in ("open", "high", "low", "close"):
        if col in frame.columns:
            n = int((frame[col] <= 0).sum())
            if n > 0:
                result[col] = n
    return result


# ── main public API ────────────────────────────────────────────────────


def validate_completeness(
    bars: pd.DataFrame,
    *,
    ticker: str = "",
    session: str = "regular",
    data_start: pd.Timestamp | None = None,
    data_end: pd.Timestamp | None = None,
    policy: Policy = "fail",
    market_timezone: str = "America/New_York",
    bar_minutes: int = 15,
) -> DataQualityReport:
    """Validate bar completeness against the NYSE calendar.

    Parameters
    ----------
    bars : pd.DataFrame
        OHLCV data with a DatetimeIndex.
    ticker : str
        Symbol for reporting.
    session : str
        Session label (e.g. "regular").
    data_start, data_end : pd.Timestamp or None
        Expected data window bounds.
    policy : "fail" | "warn"
        ``"fail"`` raises ``ValueError`` on any unexplained gap.
        ``"warn"`` logs a warning and returns the report.
    market_timezone : str
        Timezone for the market calendar (e.g. "America/New_York").
    bar_minutes : int
        Expected bar duration in minutes (default 15).

    Returns
    -------
    DataQualityReport
    """
    if not isinstance(bars.index, pd.DatetimeIndex):
        raise ValueError("bars must have a DatetimeIndex")
    if bars.index.has_duplicates:
        raise ValueError("bars index contains duplicate timestamps")

    report = DataQualityReport(
        ticker=ticker,
        session=session,
        data_start=str(data_start) if data_start is not None else "",
        data_end=str(data_end) if data_end is not None else "",
        policy=policy,
        total_rows=len(bars),
        bar_minutes=bar_minutes,
    )

    # ── structural checks ──────────────────────────────────────────

    dup_count = int(bars.index.duplicated().sum())
    report.duplicate_timestamps = dup_count
    if dup_count > 0:
        report.errors.append(f"{dup_count} duplicate timestamps")

    report.null_values = _validate_null_values(bars)
    if report.null_values:
        report.issues.append(f"Null values: {report.null_values}")

    report.nonpositive_prices = _validate_nonpositive_prices(bars)
    if report.nonpositive_prices:
        report.issues.append(f"Non-positive prices: {report.nonpositive_prices}")

    invalid_count, ohlc_issues = _validate_ohlc_relationships(bars)
    report.invalid_ohlc = invalid_count
    report.issues.extend(ohlc_issues)

    # ── calendar-based completeness ─────────────────────────────────

    tz = market_timezone
    if bars.index.tz is not None:
        local_bars = bars.tz_convert(tz)
    else:
        local_bars = bars.tz_localize("UTC").tz_convert(tz)

    min_ts = local_bars.index.min()
    max_ts = local_bars.index.max()

    if min_ts is pd.NaT or max_ts is pd.NaT:
        report.errors.append("Cannot determine date range from bar index")
        report.passed = False
        return report

    schedule_start = min_ts.normalize() - pd.Timedelta(days=1)
    schedule_end = max_ts.normalize() + pd.Timedelta(days=1)
    schedule = _trading_schedule(schedule_start, schedule_end, tz=tz)

    observed_dates = local_bars.index.normalize().unique().sort_values()
    observed_date_set = set(observed_dates)

    calendar_dates = schedule.index
    bar_start_date = min_ts.normalize().tz_localize(None)
    bar_end_date = max_ts.normalize().tz_localize(None)

    for cal_date in calendar_dates:
        cal_date_naive = cal_date.tz_localize(None) if cal_date.tz is not None else cal_date
        cal_date_tz = (
            pd.Timestamp(cal_date).tz_localize(tz)
            if cal_date.tz is None
            else pd.Timestamp(cal_date).tz_convert(tz)
        )
        if cal_date_tz in observed_date_set:
            report.observed_sessions.append(str(cal_date.date()))
        elif bar_start_date <= cal_date_naive <= bar_end_date:
            report.missing_sessions.append(str(cal_date.date()))

    report.expected_sessions = len(calendar_dates)

    early_close_dates: list[str] = []
    regular_close = pd.Timedelta(hours=16, minutes=0)
    for cal_date in calendar_dates:
        cal_date_tz = (
            pd.Timestamp(cal_date).tz_localize(tz)
            if cal_date.tz is None
            else pd.Timestamp(cal_date).tz_convert(tz)
        )
        if cal_date_tz not in observed_date_set:
            continue
        close_time = pd.Timestamp(schedule.loc[cal_date, "market_close"])
        if close_time.tz is None:
            close_time = close_time.tz_localize(tz)
        else:
            close_time = close_time.tz_convert(tz)
        close_delta = close_time - close_time.normalize()
        if close_delta < regular_close - pd.Timedelta(minutes=1):
            early_close_dates.append(str(cal_date.date()))
    report.half_day_sessions = early_close_dates

    holiday_dates: list[str] = []
    all_dates = pd.date_range(bar_start_date, bar_end_date, freq="D")
    calendar_naive_set = set(
        calendar_dates.tz_localize(None) if calendar_dates.tz is not None else calendar_dates
    )
    for d in all_dates:
        if d.weekday() < 5 and d not in calendar_naive_set:
            holiday_dates.append(str(d.date()))
    report.holiday_sessions = holiday_dates

    for obs_date in observed_dates:
        obs_date_naive = obs_date.tz_localize(None)
        if obs_date_naive not in calendar_dates:
            continue
        expected_times = _expected_bar_times_for_session(
            obs_date_naive, schedule, bar_minutes=bar_minutes, tz=tz
        )
        if not expected_times:
            continue

        # For the last observed session, only expect bars up to the data
        # end time — the user may have intentionally truncated mid-session.
        if data_end is not None:
            data_end_tz = (
                data_end.tz_convert(tz)
                if data_end.tzinfo is not None
                else data_end.tz_localize(tz)
            )
            if obs_date == max_ts.normalize():
                expected_times = [t for t in expected_times if t <= data_end_tz]

        expected_set = set(expected_times)
        day_bars = local_bars[local_bars.index.normalize() == obs_date]
        observed_times = set(day_bars.index)

        missing = sorted(expected_set - observed_times)
        if missing:
            report.missing_bars[str(obs_date.date())] = [str(t.time()) for t in missing]

    if report.missing_bars:
        total_missing = sum(len(v) for v in report.missing_bars.values())
        report.issues.append(
            f"{total_missing} missing {bar_minutes}-minute bars across "
            f"{len(report.missing_bars)} sessions"
        )

    if report.missing_sessions:
        report.issues.append(
            f"{len(report.missing_sessions)} missing regular trading sessions"
        )

    has_problems = bool(
        report.duplicate_timestamps
        or report.null_values
        or report.nonpositive_prices
        or report.invalid_ohlc
        or report.missing_sessions
        or report.missing_bars
    )

    report.passed = not has_problems

    if not report.passed:
        if policy == "fail":
            raise ValueError(report.detailed_report())
        else:
            import logging

            logging.warning(report.detailed_report())

    return report


def write_data_quality_report(report: DataQualityReport, path: str) -> None:
    """Serialize the data-quality report to a JSON file."""
    with open(path, "w") as fh:
        json.dump(report.to_dict(), fh, indent=2, default=str)
        fh.write("\n")
