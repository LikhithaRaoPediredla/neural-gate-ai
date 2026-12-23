"""Calendar periods. Days and months are those of India, where the teams are."""

from datetime import datetime, timedelta, timezone
from enum import StrEnum

IST = timezone(timedelta(hours=5, minutes=30))


class Period(StrEnum):
    TODAY = "today"
    YESTERDAY = "yesterday"
    LAST_7_DAYS = "last_7_days"
    THIS_MONTH = "this_month"


def bounds(period: Period, now: datetime) -> tuple[datetime, datetime]:
    """Start (included) and end (excluded) of a period."""
    now = now.astimezone(IST)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if period is Period.YESTERDAY:
        return today - timedelta(days=1), today
    starts = {
        Period.TODAY: today,
        Period.LAST_7_DAYS: today - timedelta(days=6),
        Period.THIS_MONTH: today.replace(day=1),
    }
    return starts[period], now
