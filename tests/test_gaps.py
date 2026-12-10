"""Gap classification uses CME Globex hours in Chicago time, across DST."""
import datetime as dt
import runpy
from pathlib import Path
from zoneinfo import ZoneInfo

CT = ZoneInfo("America/Chicago")
classify_gap = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "validate_catalog.py"))["classify_gap"]


def ct(y, m, d, h, mi=0):
    return dt.datetime(y, m, d, h, mi, tzinfo=CT).astimezone(dt.timezone.utc)


def test_daily_halt_summer_and_winter():
    assert classify_gap(ct(2026, 7, 14, 16), ct(2026, 7, 14, 17, 1), set()) == "daily_halt"
    assert classify_gap(ct(2026, 1, 13, 16), ct(2026, 1, 13, 17, 1), set()) == "daily_halt"


def test_weekend():
    assert classify_gap(ct(2026, 11, 6, 16), ct(2026, 11, 8, 17, 1), set()) == "weekend"


def test_unexplained_and_known():
    assert classify_gap(ct(2026, 11, 10, 10), ct(2026, 11, 10, 11), set()) == "review"
    assert classify_gap(ct(2025, 12, 24, 12, 15), ct(2025, 12, 25, 17, 1), {"2025-12-25"}) == "known"


def test_holidays_and_early_closes():
    # Good Friday 2025: Thursday close to Sunday reopen.
    assert classify_gap(ct(2025, 4, 17, 16), ct(2025, 4, 20, 17, 1), set()) == "holiday"
    # Memorial Day 2019: halt at noon CT on the holiday.
    assert classify_gap(ct(2019, 5, 27, 12), ct(2019, 5, 27, 17, 1), set()) == "holiday"
    # New Year: Dec 31 close to Jan 1 reopen.
    assert classify_gap(ct(2019, 12, 31, 16), ct(2020, 1, 1, 17, 1), set()) == "holiday"
    # Day after Thanksgiving 2019, 12:15 CT early close.
    assert classify_gap(ct(2019, 11, 29, 12, 15), ct(2019, 12, 1, 17, 1), set()) == "early_close"
    # A degraded Databento day.
    assert classify_gap(ct(2020, 2, 27, 9), ct(2020, 2, 27, 11), set(), {"2020-02-27"}) == "degraded_data"


def test_crypto_weekend_after_24_7():
    start = dt.date(2026, 5, 29)
    # Friday night to Saturday morning, quiet MBT weekend after the 24/7 switch.
    assert classify_gap(ct(2026, 6, 5, 18), ct(2026, 6, 6, 4), set(), weekend_from=start) == "weekend_thin"
    # Same gap shape before the switch is not explained by this rule.
    assert classify_gap(ct(2026, 5, 15, 18), ct(2026, 5, 16, 4), set(), weekend_from=start) == "review"
