from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo
from src.briefing.pit import week_end_cutoff_utc, is_pit_compliant


def test_week_end_cutoff_returns_friday_1615_ET_in_utc():
    cutoff = week_end_cutoff_utc(date(2026, 5, 15))
    expected = datetime(2026, 5, 15, 16, 15, tzinfo=ZoneInfo("America/New_York")).astimezone(timezone.utc)
    assert cutoff == expected


def test_pit_rejects_publish_after_cutoff():
    assert is_pit_compliant(datetime(2026, 5, 16, 0, 0, tzinfo=timezone.utc),
                            week_end=date(2026, 5, 15)) is False


def test_pit_accepts_publish_at_or_before_cutoff():
    cutoff = week_end_cutoff_utc(date(2026, 5, 15))
    assert is_pit_compliant(cutoff, week_end=date(2026, 5, 15)) is True
    assert is_pit_compliant(cutoff.replace(hour=0), week_end=date(2026, 5, 15)) is True


def test_pit_accepts_naive_date_as_of():
    assert is_pit_compliant(date(2026, 5, 15), week_end=date(2026, 5, 15)) is True
    assert is_pit_compliant(date(2026, 5, 16), week_end=date(2026, 5, 15)) is False
