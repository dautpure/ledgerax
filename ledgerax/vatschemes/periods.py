"""Small date helpers for months and quarters."""

from __future__ import annotations

import datetime as dt


def month_end(year: int, month: int) -> dt.date:
    """Last day of a month.

    Args:
        year: Year.
        month: 1 to 12.

    Returns:
        The date.
    """
    nxt = dt.date(year + month // 12, month % 12 + 1, 1)
    return nxt - dt.timedelta(days=1)


def quarter_of(day: dt.date) -> tuple[int, int]:
    """The quarter a date is in.

    Args:
        day: Any date.

    Returns:
        ``(year, quarter)``.
    """
    return day.year, (day.month + 2) // 3


def quarter_bounds(year: int, quarter: int) -> tuple[dt.date, dt.date]:
    """First and last day of a quarter.

    Args:
        year: Calendar year.
        quarter: 1 to 4.

    Returns:
        ``(first day, last day)``.
    """
    return dt.date(year, 3 * quarter - 2, 1), month_end(year, 3 * quarter)


def add_quarters(year: int, quarter: int, count: int) -> tuple[int, int]:
    """Move a number of quarters forward or back.

    Args:
        year: Calendar year.
        quarter: 1 to 4.
        count: Quarters to add (negative to go back).

    Returns:
        ``(year, quarter)``.
    """
    index = year * 4 + quarter - 1 + count
    return index // 4, index % 4 + 1


def filing_deadline(end: dt.date) -> dt.date:
    """Deadline of a return: the last day of the month after its period.

    Args:
        end: Last day of the period.

    Returns:
        The deadline.
    """
    nxt = end + dt.timedelta(days=1)
    return month_end(nxt.year, nxt.month)
