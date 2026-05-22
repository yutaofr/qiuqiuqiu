from datetime import date, timedelta
from src.adapters.macro_calendar import fetch_macro_calendar


def test_macro_calendar_returns_events_in_look_ahead_window():
    # week_end 2026-05-15; look_ahead_weeks=4 → window closes 2026-06-12
    src = fetch_macro_calendar(week_end=date(2026, 5, 15))
    assert src.status == "ok"
    for item in src.items:
        assert item.as_of > date(2026, 5, 15), "events must be forward-looking"
        assert item.as_of <= date(2026, 5, 15) + timedelta(weeks=4)


def test_macro_calendar_excludes_past_events():
    # Use a far-future week_end so all configured dates are in the past
    src = fetch_macro_calendar(week_end=date(2030, 1, 1))
    # All manual_events are before 2030 → window is 2030-01-01 + 4w; nothing should match
    # (events must be strictly after week_end)
    for item in src.items:
        assert item.as_of > date(2030, 1, 1)


def test_macro_calendar_engine_signal_is_s_t():
    src = fetch_macro_calendar(week_end=date(2026, 5, 15))
    for item in src.items:
        assert item.engine_corresponds_to == "s_t"
