"""Horizon periods. A period is identified by its canonical start date; its end is always derived.

The SPA has a twin in web/src/lib/periods.ts. Both are tested against tests/periods_vectors.json.
"""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

HORIZONS = ("day", "week", "month", "quarter", "year", "life")
_MONTHS = {"month": 1, "quarter": 3, "year": 12}


def period_start(horizon: str, d: date) -> date | None:
    """Snap any date to the start of the period containing it. Life has no period."""
    if horizon == "day":
        return d
    if horizon == "week":
        return d - timedelta(days=d.weekday())
    if horizon == "month":
        return d.replace(day=1)
    if horizon == "quarter":
        return date(d.year, (d.month - 1) // 3 * 3 + 1, 1)
    if horizon == "year":
        return date(d.year, 1, 1)
    if horizon == "life":
        return None
    raise ValueError(f"unknown horizon {horizon!r}")


def shift(horizon: str, start: date, n: int) -> date:
    """The start of the period n periods after the one starting at `start` (n may be negative)."""
    if horizon == "day":
        return start + timedelta(days=n)
    if horizon == "week":
        return start + timedelta(weeks=n)
    months = start.year * 12 + start.month - 1 + n * _MONTHS[horizon]
    return date(months // 12, months % 12 + 1, 1)


def period_end(horizon: str, start: date) -> date:
    """Inclusive last day of the period starting at `start`."""
    return shift(horizon, start, 1) - timedelta(days=1)


def today(tz: str, now: datetime | None = None) -> date:
    """Today's date in the configured timezone. `now` must be timezone-aware when given."""
    return (now or datetime.now(ZoneInfo(tz))).astimezone(ZoneInfo(tz)).date()
