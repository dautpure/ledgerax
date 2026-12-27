"""CSV files that open well in a Dutch Excel and carry no formulas."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable
from decimal import Decimal

#: First characters a spreadsheet reads as the start of a formula.
_FORMULA = ("=", "+", "-", "@", "\t", "\r")


def cell(value: object) -> str:
    """Write one value the way a Dutch spreadsheet reads it.

    Args:
        value: A Decimal (decimal comma), a date-like value, text or None.

    Returns:
        The text of the cell. Text that a spreadsheet would run as a formula
        gets a leading apostrophe.
    """
    if value is None:
        return ""
    if isinstance(value, Decimal | int):
        return str(value).replace(".", ",")
    text = str(value)
    return f"'{text}" if text.startswith(_FORMULA) else text


def csv_bytes(rows: Iterable[Iterable[object]]) -> bytes:
    """Build a CSV file: semicolons, decimal commas, UTF-8 with a byte order mark.

    Args:
        rows: The rows, the heading first.

    Returns:
        The file.
    """
    out = io.StringIO()
    csv.writer(out, delimiter=";", lineterminator="\r\n").writerows(
        [cell(v) for v in row] for row in rows
    )
    return out.getvalue().encode("utf-8-sig")
