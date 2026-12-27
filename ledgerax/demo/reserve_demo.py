"""Demo data for the tax set-aside: a savings account that lags behind, and a virtual pot."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from ledgerax.reserves.models import ReserveSetting
from ledgerax.reserves.services import record_move, reserve_for, suggested_setting
from ledgerax.tenancy.models import Company
from ledgerax.users.models import User


def seed_reserve(company: Company, owner: User, *, pot: bool, today: dt.date | None = None) -> None:
    """Choose where a demo company keeps its tax money and mark some as put aside.

    Args:
        company: A demo company with books and bank statements.
        owner: The demo owner.
        pot: True for a virtual pot that is on track; False for the savings
            account, with the first transfer of the demo bank statements.
        today: Reference date (defaults to today).
    """
    today = today or dt.date.today()
    setting = suggested_setting(company)
    if pot:
        setting.kind, setting.iban = ReserveSetting.Kind.POT, ""
    setting.save()
    reserve = reserve_for(company, today)
    # The savings account got a second transfer yesterday that is not marked yet.
    day, amount = (
        (today, reserve.target) if pot else (today - dt.timedelta(days=45), Decimal("1500.00"))
    )
    if amount:
        record_move(company, amount, reserve.description, owner, today=day)
