from datetime import UTC, datetime

from neural_gate.common.periods import Period, bounds


def test_days_change_at_midnight_in_india():
    # 19:00 UTC on 24 December is 00:30 on 25 December in India.
    now = datetime(2026, 12, 24, 19, tzinfo=UTC)
    start, end = bounds(Period.YESTERDAY, now)
    assert start == datetime(2026, 12, 23, 18, 30, tzinfo=UTC)
    assert end == datetime(2026, 12, 24, 18, 30, tzinfo=UTC)
    assert bounds(Period.TODAY, now) == (end, now)


def test_longer_periods():
    now = datetime(2026, 12, 24, 6, tzinfo=UTC)
    assert bounds(Period.LAST_7_DAYS, now)[0] == datetime(2026, 12, 17, 18, 30, tzinfo=UTC)
    assert bounds(Period.THIS_MONTH, now)[0] == datetime(2026, 11, 30, 18, 30, tzinfo=UTC)
