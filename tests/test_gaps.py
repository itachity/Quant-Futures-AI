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
