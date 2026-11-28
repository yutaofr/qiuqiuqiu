"""Calendar and environment helpers with point-in-time week semantics."""

from __future__ import annotations

from datetime import date, timedelta
import os
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv


def _easter_sunday(year: int) -> date:
    """Return Gregorian Easter Sunday using the Anonymous Gregorian algorithm."""

    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def _observed_fixed_holiday(year: int, month: int, day: int) -> date:
    """Apply NYSE/NASDAQ weekend observance (Sat->Fri, Sun->Mon)."""

    dt = date(year, month, day)
    if dt.weekday() == 5:  # Saturday
        return dt - timedelta(days=1)
    if dt.weekday() == 6:  # Sunday
        return dt + timedelta(days=1)
    return dt


def _nth_weekday_of_month(year: int, month: int, weekday: int, n: int) -> date:
    """Return the n-th (1-based) occurrence of `weekday` (0=Mon..6=Sun)."""

    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + 7 * (n - 1))


def _last_weekday_of_month(year: int, month: int, weekday: int) -> date:
    """Return the last occurrence of `weekday` (0=Mon..6=Sun) in a month."""

    next_month = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    last_day = next_month - timedelta(days=1)
    offset = (last_day.weekday() - weekday) % 7
    return last_day - timedelta(days=offset)


def _observed_new_years_day(year: int) -> date | None:
    """Apply NYSE/NASDAQ New Year's Day observance.

    NYSE Rule 7.2 does NOT observe a Saturday New Year's Day on the preceding
    Friday Dec 31 (end of yearly accounting period). Sunday Jan 1 is observed
    on Monday Jan 2.
    """

    dt = date(year, 1, 1)
    if dt.weekday() == 5:  # Saturday: unobserved on Friday Dec 31
        return None
    if dt.weekday() == 6:  # Sunday -> Monday Jan 2
        return dt + timedelta(days=1)
    return dt


def us_equity_market_holidays(year: int) -> frozenset[date]:
    """Return standard NYSE/NASDAQ full-day market holidays for `year`.

    Input:
        year: Calendar year.
    Output:
        Frozenset of observed US equity market holiday dates falling in `year`.
    Time semantics:
        Pure calendar rules; no market data is read.
    """

    holidays: set[date] = {
        _nth_weekday_of_month(year, 1, 0, 3),  # Martin Luther King Jr. Day
        _nth_weekday_of_month(year, 2, 0, 3),  # Presidents' Day
        _easter_sunday(year) - timedelta(days=2),  # Good Friday
        _last_weekday_of_month(year, 5, 0),    # Memorial Day
        _observed_fixed_holiday(year, 7, 4),   # Independence Day
        _nth_weekday_of_month(year, 9, 0, 1),  # Labor Day
        _nth_weekday_of_month(year, 11, 3, 4), # Thanksgiving Day
        _observed_fixed_holiday(year, 12, 25), # Christmas Day
    }
    nyd = _observed_new_years_day(year)
    if nyd is not None:
        holidays.add(nyd)
    if year >= 2022:
        holidays.add(_observed_fixed_holiday(year, 6, 19))  # Juneteenth
    return frozenset(d for d in holidays if d.year == year)


def is_us_equity_market_holiday(day: date | pd.Timestamp) -> bool:
    """Return True if `day` is a standard NYSE/NASDAQ full-day holiday."""

    d = day.date() if isinstance(day, pd.Timestamp) else day
    return d in us_equity_market_holidays(d.year)


def us_equity_trading_days(
    start: str | date | pd.Timestamp,
    end: str | date | pd.Timestamp,
) -> pd.DatetimeIndex:
    """Return weekdays in [start, end] excluding standard US equity holidays.

    Input:
        start, end: Inclusive calendar date bounds.
    Output:
        Monotonic DatetimeIndex of expected NYSE/NASDAQ trading days.
    Time semantics:
        Pure deterministic calendar calculation; never looks ahead at market data.
    """

    start_ts = pd.Timestamp(start).normalize()
    end_ts = pd.Timestamp(end).normalize()
    if end_ts < start_ts:
        return pd.DatetimeIndex([])
    bdays = pd.bdate_range(start=start_ts, end=end_ts)
    holidays: set[date] = set()
    for yr in range(start_ts.year, end_ts.year + 1):
        holidays.update(us_equity_market_holidays(yr))
    return pd.DatetimeIndex([ts for ts in bdays if ts.date() not in holidays])


def load_fred_api_key(env_path: str | Path = ".env") -> str:
    """Return FRED API key from `.env` without hardcoding or printing it.

    Input:
        env_path: Path to an environment file.
    Output:
        Non-empty FRED API key string.
    Time semantics:
        No market data is loaded; this only reads process configuration.
    """

    load_dotenv(env_path)
    key = os.getenv("FRED_API_KEY", "")
    if not key:
        raise RuntimeError("FRED_API_KEY is missing from .env")
    return key


def validate_monotonic_index(index: pd.DatetimeIndex, name: str = "index") -> None:
    """Validate a timestamp index before PIT alignment.

    Raises:
        ValueError if the index is not a DatetimeIndex, has nulls, duplicates,
        or is not monotonic increasing.
    """

    if not isinstance(index, pd.DatetimeIndex):
        raise ValueError(f"{name} must be a pandas DatetimeIndex")
    if index.hasnans:
        raise ValueError(f"{name} contains NaT values")
    if not index.is_monotonic_increasing:
        raise ValueError(f"{name} must be monotonic increasing")
    if not index.is_unique:
        raise ValueError(f"{name} must be unique")


def build_weekly_decision_index(timestamps: pd.DatetimeIndex) -> pd.DatetimeIndex:
    """Return the last available timestamp in each Friday-ending week.

    Input:
        timestamps: Observation timestamps already constrained to knowable data.
    Output:
        WeekIndex where each item is that week's decision timestamp.
    As-of semantics:
        The decision timestamp is selected from existing observations only; no
        synthetic future week-end is introduced.
    """

    validate_monotonic_index(timestamps, "timestamps")
    if len(timestamps) == 0:
        return pd.DatetimeIndex([])
    series = pd.Series(timestamps, index=timestamps)
    weekly = series.groupby(timestamps.to_period("W-FRI")).max()
    return pd.DatetimeIndex(weekly.to_list())
