"""
AstraQuant – NYSE market hours, holiday calendar, and early-close schedule.

Zero-dependency US equities trading calendar (accurate NYSE observed holidays
plus 1:00 PM ET early-close sessions). Uses US/Eastern timezone via pytz
when installed (falling back to zoneinfo on Python 3.9+).
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

try:
    import pytz
    EASTERN = pytz.timezone("US/Eastern")
except ImportError:
    try:
        from zoneinfo import ZoneInfo
        EASTERN = ZoneInfo("America/New_York")
    except Exception:
        EASTERN = None


def now_eastern() -> datetime:
    if EASTERN is not None:
        return datetime.now(EASTERN)
    return datetime.now(timezone.utc)


def _easter_sunday(year: int) -> date:
    """Gregorian Easter Sunday (Meeus/Jones/Butcher algorithm)."""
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


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    """Return the nth occurrence (1-indexed) of weekday (0=Mon..6=Sun) in month."""
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + (n - 1) * 7)


def _last_weekday(year: int, month: int, weekday: int) -> date:
    """Return the last occurrence of weekday (0=Mon..6=Sun) in month."""
    if month == 12:
        next_first = date(year + 1, 1, 1)
    else:
        next_first = date(year, month + 1, 1)
    last = next_first - timedelta(days=1)
    offset = (last.weekday() - weekday) % 7
    return last - timedelta(days=offset)


def _observed(d: date) -> date:
    """NYSE observance: Saturday -> Friday, Sunday -> Monday."""
    if d.weekday() == 5:
        return d - timedelta(days=1)
    if d.weekday() == 6:
        return d + timedelta(days=1)
    return d


def nyse_holidays(year: int) -> set[date]:
    """Return observed NYSE market-closed holiday dates for `year`."""
    holidays: set[date] = set()

    # New Year's Day (note: if next year's Jan 1 is Sat, NYSE observes Fri Dec 31 of `year`)
    nyd = _observed(date(year, 1, 1))
    if nyd.year == year:
        holidays.add(nyd)
    next_nyd = _observed(date(year + 1, 1, 1))
    if next_nyd.year == year:
        holidays.add(next_nyd)

    holidays.add(_nth_weekday(year, 1, 0, 3))             # MLK Day (3rd Mon Jan)
    holidays.add(_nth_weekday(year, 2, 0, 3))             # Presidents' Day (3rd Mon Feb)
    holidays.add(_easter_sunday(year) - timedelta(days=2))  # Good Friday
    holidays.add(_last_weekday(year, 5, 0))               # Memorial Day (last Mon May)
    if year >= 2022:
        holidays.add(_observed(date(year, 6, 19)))        # Juneteenth
    holidays.add(_observed(date(year, 7, 4)))             # Independence Day
    holidays.add(_nth_weekday(year, 9, 0, 1))             # Labor Day (1st Mon Sep)
    holidays.add(_nth_weekday(year, 11, 3, 4))            # Thanksgiving (4th Thu Nov)
    holidays.add(_observed(date(year, 12, 25)))           # Christmas Day
    return holidays


def nyse_early_closes(year: int) -> set[date]:
    """Return NYSE 1:00 PM ET early-close dates for `year`."""
    holidays = nyse_holidays(year)
    early: set[date] = set()

    # Day before Independence Day (July 3 if weekday and not a holiday)
    jul3 = date(year, 7, 3)
    if jul3.weekday() < 5 and jul3 not in holidays:
        early.add(jul3)

    # Day after Thanksgiving (Black Friday)
    thanksgiving = _nth_weekday(year, 11, 3, 4)
    black_friday = thanksgiving + timedelta(days=1)
    if black_friday not in holidays:
        early.add(black_friday)

    # Christmas Eve (Dec 24 if weekday and not a holiday)
    dec24 = date(year, 12, 24)
    if dec24.weekday() < 5 and dec24 not in holidays:
        early.add(dec24)

    return early


def is_trading_day(d: date) -> bool:
    """Return True if NYSE is open for trading on date `d`."""
    if d.weekday() >= 5:
        return False
    return d not in nyse_holidays(d.year)


def market_close_minutes(d: date) -> int | None:
    """Return market close time in minutes since midnight ET (960=16:00, 780=13:00), or None if closed."""
    if not is_trading_day(d):
        return None
    if d in nyse_early_closes(d.year):
        return 13 * 60   # 1:00 PM ET
    return 16 * 60       # 4:00 PM ET


def is_market_open(
    now: datetime | None = None,
    open_buffer_min: int = 5,
    close_buffer_min: int = 30,
) -> bool:
    """
    Return True if `now` (ET) is within the active trading window:
      - Normal day: 9:30 + open_buffer_min  to  16:00 - close_buffer_min (default 9:35–15:30 ET)
      - Early close: 9:30 + open_buffer_min to  13:00 - close_buffer_min (default 9:35–12:30 ET)
      - Weekends & NYSE holidays: False
    """
    dt = now if now is not None else now_eastern()
    close_mins = market_close_minutes(dt.date())
    if close_mins is None:
        return False
    open_mins = 9 * 60 + 30 + open_buffer_min
    cutoff_mins = close_mins - close_buffer_min
    mins = dt.hour * 60 + dt.minute
    return open_mins <= mins <= cutoff_mins


def is_news_monitor_active(now: datetime | None = None) -> bool:
    """Return True during trading days from 9:25 AM ET until 15 min after market close."""
    dt = now if now is not None else now_eastern()
    close_mins = market_close_minutes(dt.date())
    if close_mins is None:
        return False
    mins = dt.hour * 60 + dt.minute
    return (9 * 60 + 25) <= mins <= (close_mins + 15)
