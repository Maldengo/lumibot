import pandas as pd

from lumibot.tools.indicators import _build_market_session_rangebreaks


def _breaks(start: str, end: str) -> list[dict]:
    lines = pd.DataFrame({"datetime": pd.to_datetime([start, end])})
    return _build_market_session_rangebreaks(
        None,
        lines,
        None,
        {"exchange": "NYSE", "timezone": "America/New_York"},
    )


def test_market_session_breaks_are_absolute_across_dst():
    breaks = _breaks("2026-03-06 14:45", "2026-03-10 19:45")

    assert breaks
    assert all(item["pattern"] == "" for item in breaks)
    assert not any(item.get("pattern") == "hour" for item in breaks)
    assert ["2026-03-06T21:00:00", "2026-03-09T13:30:00"] in [
        item["bounds"] for item in breaks
    ]
    assert ["2026-03-09T20:00:00", "2026-03-10T13:30:00"] in [
        item["bounds"] for item in breaks
    ]


def test_market_session_breaks_preserve_regular_session_points():
    breaks = _breaks("2026-01-02 14:45", "2026-06-16 19:45")
    market_points = pd.to_datetime(
        [
            "2026-01-05 14:30",  # winter open
            "2026-01-05 20:45",  # winter final completed 15-minute bar
            "2026-06-15 13:30",  # summer open
            "2026-06-15 19:45",  # summer final completed 15-minute bar
        ]
    )

    for point in market_points:
        assert not any(
            pd.Timestamp(item["bounds"][0]) < point < pd.Timestamp(item["bounds"][1])
            for item in breaks
        )


def test_market_session_break_spans_early_close_to_next_open():
    breaks = _breaks("2026-11-27 14:45", "2026-11-30 19:45")

    assert ["2026-11-27T18:00:00", "2026-11-30T14:30:00"] in [
        item["bounds"] for item in breaks
    ]
