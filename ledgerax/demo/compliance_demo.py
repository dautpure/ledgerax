"""Demo data for phase 4: shareholders, compliance calendar, Vpb estimate, a draft dividend.

The demo group gets a shareholder register (the owner holds the top
holding; group links fill in the rest, with an outside investor for the
part of the venture the group doesn't own), compliance settings and a
calendar with one own task per company and a history of deadlines handled
since 1 January of last year (so the dashboard timeline has a past), a Vpb
estimate for the running year
on each operating company, and a draft dividend on the first werk-BV when
it has reserves to pay one from.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from ledgerax.books.year_end import year_of
from ledgerax.compliance.calendar import profile_for, projected_tasks, sync_calendar
from ledgerax.compliance.models import ComplianceTask
from ledgerax.corporate import dividends as divs
from ledgerax.corporate.models import Dividend, Shareholder
from ledgerax.corporate.vpb import estimate_for
from ledgerax.demo.factories import fake
from ledgerax.tenancy.models import Company
from ledgerax.users.models import User


def seed_company_compliance(
    holding: Company,
    companies: list[Company],
    operating: list[Company],
    owner: User,
    today: dt.date | None = None,
) -> int:
    """Create the phase 4 demo rows for one demo group.

    Args:
        holding: The top holding.
        companies: Every company of the group.
        operating: The companies with books.
        owner: The demo owner (holds the top holding, creates the dividend).
        today: Reference date (defaults to today).

    Returns:
        The number of compliance tasks created.
    """
    today = today or dt.date.today()
    Shareholder.objects.create(
        account_id=holding.account_id,
        company=holding,
        name=owner.get_full_name() or owner.email,
        percentage=Decimal(100),
        is_director=True,
        address=f"{fake.street_address()}, {fake.city()}",
    )
    for company in companies:
        divs.sync_group_shareholder(company)
        if company.ownership_percentage and company.ownership_percentage < 100:
            Shareholder.objects.create(
                account_id=company.account_id,
                company=company,
                name=f"{fake.last_name()} Investments B.V.",
                percentage=100 - company.ownership_percentage,
            )
    tasks = 0
    since = dt.date(today.year - 1, 1, 1)
    Company.objects.filter(pk__in=[c.pk for c in companies]).update(
        created_at=dt.datetime(since.year, 1, 1, tzinfo=dt.UTC)
    )
    for company in companies:
        company.refresh_from_db(fields=["created_at"])
        profile = profile_for(company)
        profile.insurance_name = "Beroepsaansprakelijkheid (demo)"
        profile.insurance_expires_on = today + dt.timedelta(days=fake.random_int(20, 200))
        profile.save()
        tasks += sync_calendar(company, today)
        ComplianceTask.objects.create(
            account_id=company.account_id,
            company=company,
            title="Send proof of insurance to the client's procurement team",
            due_date=today + dt.timedelta(days=fake.random_int(5, 40)),
            detail="Own task: the client asks for it once a year.",
        )
        tasks += 1
    year = year_of(holding, today)
    for company in operating:
        if company.legal_form == Company.LegalForm.EENMANSZAAK:
            continue  # income tax, no Vpb
        est = estimate_for(company, year)
        est.non_deductible = Decimal(fake.random_int(2, 20) * 50)
        est.save(update_fields=["non_deductible"])
    first = operating[0]
    free = divs.free_reserves(first, today)
    if free > 1000:
        gross = max(Decimal(1000), (free / 2 // 1000) * 1000)
        Dividend.objects.create(
            account_id=first.account_id,
            company=first,
            number=divs.new_number(first, today.year),
            fiscal_year=year,
            decision_date=today,
            payable_date=today + dt.timedelta(days=7),
            gross_amount=gross,
            liquidity_confirmed=True,
            notes="Demo: interim dividend to the holding.",
            created_by=owner,
        )
    return tasks


def seed_handled_history(
    companies: list[Company], owner: User, today: dt.date | None = None
) -> int:
    """Save each company's past deadlines, since 1 January last year, as done.

    A real company gets these tasks one by one as the calendar is synced
    over time; the demo gets them at once, each ticked off a few days early.
    Run it after the payroll demo, which switches payroll on.

    Args:
        companies: The demo group's companies.
        owner: Who ticked them off.
        today: Reference date (defaults to today).

    Returns:
        The number of tasks created.
    """
    today = today or dt.date.today()
    since = dt.date(today.year - 1, 1, 1)
    return sum(_handled_history(c, owner, since, today) for c in companies)


def _handled_history(company: Company, owner: User, since: dt.date, today: dt.date) -> int:
    """Save one company's deadlines from ``since`` until yesterday as done by the owner.

    Args:
        company: The company.
        owner: Who ticked them off.
        since: First due date.
        today: Reference date.

    Returns:
        The number of tasks created.
    """
    created = 0
    existing = {t.key: t for t in ComplianceTask.objects.filter(company=company).exclude(key="")}
    for w in projected_tasks(company, since, today - dt.timedelta(days=1)):
        task = existing.get(w.key)
        if task is None:
            task = ComplianceTask(
                account_id=company.account_id,
                company=company,
                key=w.key,
                kind=w.kind,
                title=w.title,
                due_date=w.due_date,
                period_label=w.period_label,
                detail=w.detail,
                link=w.link,
            )
            created += 1
        elif not task.is_open:
            continue
        task.status = ComplianceTask.Status.DONE
        task.done_on = w.done_on or w.due_date - dt.timedelta(days=fake.random_int(1, 10))
        task.done_by = owner
        task.save()
    return created
