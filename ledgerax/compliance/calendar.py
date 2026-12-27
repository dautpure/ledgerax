"""Build each company's compliance calendar from what Ledgerax knows.

:func:`sync_calendar` works out the deadlines that apply (see
:func:`wanted_tasks`), adds the missing ones, updates open ones whose date
or text changed, and removes open generated tasks that no longer apply (for
example after a setting was switched off). Tasks the user added, and tasks
already done, are never removed.

Some tasks tick themselves off when the app sees the work done: a VAT
return marked filed, a year closed, accounts adopted or filed with the KvK.
If that is undone (a year reopened), the task opens again.

Deadlines used (calendar-year companies; other years shift with them):

* VAT return, ICP listing and one-stop-shop (OSS) return: end of the month
  after each quarter (the ICP listing per month above EUR 50,000 of goods).
* Wage tax return: end of the month after each month; salary statements
  (jaaropgave) by 31 January.
* Year-end close (suggested): 4 months after the year end.
* Annual accounts prepared and adopted: 5 months after the year end
  (31 May), extendable by up to 5 months by the shareholders.
* KvK filing: 8 days after adoption, at the latest 12 months after the year end.
* Vpb return: 1 June (5 months), later with an adviser's extension.
* Dividend tax return: one month after a dividend is made available.
* Yearly checks in January (DGA salary norm, management fee, Wet DBA), the
  UBO register in March, the DGA's income tax return by 1 May.
* Sole proprietorship or partnership: the owner's income tax return by
  1 May, the provisional income tax and Zvw (voorlopige aanslag) in monthly
  terms, a check of that assessment in February, and a year-end close
  without annual accounts at the KvK.
* Property tax (OZB) and road tax (MRB) from the property and vehicle
  registers: see :mod:`ledgerax.assettax.services`.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from django.db import transaction
from django.urls import reverse

from ledgerax.assettax.services import calendar_tasks as assettax_tasks
from ledgerax.books.models import FiscalYear, VatPeriod
from ledgerax.books.year_end import add_months, is_owner_business, year_bounds, year_of
from ledgerax.compliance.models import ComplianceProfile, ComplianceTask
from ledgerax.tenancy.models import Company

K = ComplianceTask.Kind

#: Generated tasks are kept for deadlines in this window around today.
DAYS_BACK = 90
DAYS_AHEAD = 365


@dataclass(frozen=True)
class Wanted:
    """A generated task as it should be.

    Attributes:
        key: Stable identifier.
        kind: Kind of obligation.
        title: What to do.
        due_date: Deadline.
        period_label: Period covered.
        detail: Explanation.
        link: In-app path.
        done: True when the app already sees the work done; None when it
            can't tell (the user ticks it off).
        done_on: When it was done, if known.
    """

    key: str
    kind: str
    title: str
    due_date: dt.date
    period_label: str = ""
    detail: str = ""
    link: str = ""
    done: bool | None = None
    done_on: dt.date | None = None


def profile_for(company: Company) -> ComplianceProfile:
    """Return a company's compliance settings, creating sensible defaults.

    Salary follows the company's "Has employees" switch; operating BVs
    default to working for clients, holdings don't. The first time the profile is created the
    management fee is switched on for companies in a group.

    Args:
        company: The company.

    Returns:
        The profile.
    """
    profile = ComplianceProfile.objects.filter(company=company).first()
    if profile:
        return profile
    operating = company.legal_form == Company.LegalForm.BV
    in_group = company.parent_id is not None or company.subsidiaries.exists()
    owner = is_owner_business(company)
    return ComplianceProfile.objects.create(
        account_id=company.account_id,
        company=company,
        runs_payroll=company.has_employees,
        works_for_clients=operating or owner,
        has_management_fee=in_group,
        provisional_income_tax=owner,
    )


def _month_end(year: int, month: int) -> dt.date:
    """Last day of a month.

    Args:
        year: Year.
        month: 1 to 12.

    Returns:
        The date.
    """
    return add_months(dt.date(year, month, 1), 1) - dt.timedelta(days=1)


def _vat_tasks(company: Company, profile: ComplianceProfile, years: range) -> list[Wanted]:
    """VAT returns, ICP listings and one-stop-shop returns per quarter.

    A quarter under the small business scheme (KOR) has a VAT return only when
    something must be declared in it (see :mod:`ledgerax.vatschemes.kor`). The
    ICP listing is wanted when the setting says so or when there are EU sales,
    and is split per month above EUR 50,000 of goods.

    Args:
        company: The company.
        profile: Its settings.
        years: Calendar years to cover.

    Returns:
        The tasks.
    """
    from ledgerax.books.vat_return import unity_of
    from ledgerax.vatschemes.icp import listings_for
    from ledgerax.vatschemes.kor import duty_quarters
    from ledgerax.vatschemes.models import OssFiling
    from ledgerax.vatschemes.periods import quarter_bounds
    from ledgerax.vatschemes.status import VS, oss_active, scheme_of, status_from

    quarters = [(y, q) for y in years for q in range(1, 5)]
    scheme = scheme_of(company)
    duties = duty_quarters(company, scheme)
    icp = listings_for(company, quarters)
    oss_filed = {f.start: f for f in OssFiling.objects.filter(company=company)}
    periods = {
        (p.year, p.quarter): p
        for p in VatPeriod.objects.filter(company=company, year__in=list(years))
    }
    unity = unity_of(company)
    via = f" (combined return of {unity})" if unity else ""
    out = []
    for year in years:
        for q in range(1, 5):
            due = _month_end(year + (q == 4), 1 if q == 4 else 3 * q + 1)
            p = periods.get((year, q))
            filed = bool(p and p.status == VatPeriod.Status.FILED)
            label = f"Q{q} {year}"
            start, end = quarter_bounds(year, q)
            charges = any(status_from(company, scheme, d) == VS.CHARGES for d in (start, end))
            if oss_active(scheme, start, end):
                sent = oss_filed.get(start)
                out.append(
                    Wanted(
                        key=f"oss-{year}-Q{q}",
                        kind=K.OSS,
                        title=f"File and pay the OSS return {label}",
                        due_date=due,
                        period_label=label,
                        detail="VAT of other EU countries on sales to consumers. File it in Mijn "
                        "Belastingdienst Zakelijk, also when there were no sales.",
                        link=reverse("vatschemes:oss_return", args=[year, q]),
                        done=bool(sent),
                        done_on=sent.filed_at.date() if sent else None,
                    )
                )
            for listing in icp[(year, q)]:
                if not (listing.is_needed or listing.filing or (charges and profile.files_icp)):
                    continue
                whole = listing.start == start and listing.end == end
                out.append(
                    Wanted(
                        key=f"icp-{year}-Q{q}" if whole else f"icp-{listing.start:%Y-%m}",
                        kind=K.ICP,
                        title=f"File the ICP listing {listing.label}",
                        due_date=listing.due_date,
                        period_label=listing.label,
                        detail="List supplies to EU businesses (box 3b) per customer VAT number.",
                        link=reverse("vatschemes:icp_quarter", args=[year, q]),
                        # Without a filing the user may still have ticked it off by hand.
                        done=True if listing.filing else None,
                        done_on=listing.filing.filed_at.date() if listing.filing else None,
                    )
                )
            if not charges and (year, q) not in duties:
                continue
            out.append(
                Wanted(
                    key=f"vat-{year}-Q{q}",
                    kind=K.VAT,
                    title=f"File and pay the VAT return {label}{via}",
                    due_date=due,
                    period_label=label,
                    detail="Finalise the return in Ledgerax, enter the boxes in Mijn "
                    "Belastingdienst Zakelijk and pay the VAT.",
                    link=reverse("books:vat_period", args=[year, q]),
                    done=filed,
                    done_on=p.filed_at.date() if filed and p and p.filed_at else None,
                )
            )
    return out


def _year_tasks(company: Company, years: range) -> list[Wanted]:
    """Year-end close, annual accounts, KvK filing and the Vpb return per financial year.

    Args:
        company: The company.
        years: Financial years to cover.

    Returns:
        The tasks.
    """
    from ledgerax.corporate.vpb import unity_of_member
    from ledgerax.modules.rules import FILES_ACCOUNTS

    files_accounts = company.legal_form in FILES_ACCOUNTS
    owner = is_owner_business(company)
    stored = {
        fy.year: fy for fy in FiscalYear.objects.filter(company=company, year__in=list(years))
    }
    in_unity = unity_of_member(company)
    out = []
    for year in years:
        _, end = year_bounds(company, year)
        fy = stored.get(year)
        label = f"FY{year}"
        link = reverse("books:year", args=[year])
        out.append(
            Wanted(
                key=f"close-{year}",
                kind=K.YEAR_CLOSE,
                title=f"Close the books for {label}",
                due_date=add_months(end, 4),
                period_label=label,
                detail=(
                    "Suggested date, before the income tax return is due on 1 May. Finalise "
                    "the last VAT return, book depreciation and private use, then close the "
                    "year."
                )
                if owner
                else "Suggested date, leaving time for the annual accounts. Finalise the "
                "last VAT return, book the Vpb, then close the year.",
                link=link,
                done=bool(fy and fy.is_closed),
                done_on=fy.closed_at.date() if fy and fy.closed_at else None,
            )
        )
        if fy and fy.is_closed:
            out.append(_retention_task(fy, label, link))
        if not files_accounts:
            continue
        adopted = fy.adopted_on if fy else None
        out.append(
            Wanted(
                key=f"accounts-{year}",
                kind=K.ANNUAL_ACCOUNTS,
                title=f"Prepare and adopt the annual accounts {label}",
                due_date=add_months(end, 5),
                period_label=label,
                detail="The directors prepare the accounts within 5 months of the year end "
                "and the shareholders adopt them. The shareholders can extend this by up to "
                "5 months. With one shareholder who is also the director, signing adopts them.",
                link=reverse("books:annual_accounts", args=[year]),
                done=bool(adopted),
                done_on=adopted,
            )
        )
        kvk_due = (
            min(adopted + dt.timedelta(days=8), add_months(end, 12))
            if adopted
            else add_months(end, 12)
        )
        out.append(
            Wanted(
                key=f"kvk-{year}",
                kind=K.KVK_FILING,
                title=f"File the annual accounts {label} with the KvK",
                due_date=kvk_due,
                period_label=label,
                detail="File within 8 days after adoption, and no later than 12 months after "
                "the year end. Small companies file a balance sheet and notes only.",
                link=link,
                done=bool(fy and fy.kvk_filed_on),
                done_on=fy.kvk_filed_on if fy else None,
            )
        )
        if not in_unity:
            out.append(
                Wanted(
                    key=f"vpb-{year}",
                    kind=K.VPB,
                    title=f"File the corporate income tax return (Vpb) {label}",
                    due_date=add_months(end + dt.timedelta(days=1), 5),
                    period_label=label,
                    detail="Due 5 months after the year end. A tax adviser's extension "
                    "(uitstelregeling) gives more time.",
                    link=reverse("corporate:vpb_year", args=[year]),
                )
            )
    return out


def _retention_task(fy: FiscalYear, label: str, link: str) -> Wanted:
    """The date after which a closed year's records may be deleted.

    Args:
        fy: A closed financial year.
        label: Its label, e.g. "FY2026".
        link: Path to the year.

    Returns:
        The task.
    """
    return Wanted(
        key=f"retention-{fy.year}",
        kind=K.RETENTION,
        title=f"Records of {label} may be deleted after this date",
        due_date=fy.keep_records_until,
        period_label=label,
        detail="The legal retention period (bewaarplicht) is 7 years; property records 10 years.",
        link=link,
    )


def _yearly_checks(company: Company, profile: ComplianceProfile, years: range) -> list[Wanted]:
    """Yearly reviews and returns that depend on the settings.

    Args:
        company: The company.
        profile: Its settings.
        years: Calendar years to cover.

    Returns:
        The tasks.
    """
    is_bv = company.legal_form in (Company.LegalForm.BV, Company.LegalForm.HOLDING_BV)
    out = []
    for year in years:
        if is_bv:
            out.append(
                Wanted(
                    key=f"ubo-{year}",
                    kind=K.UBO,
                    title=f"Check the UBO register is up to date ({year})",
                    due_date=dt.date(year, 3, 31),
                    period_label=str(year),
                    detail="Changes in who ultimately owns or controls the company must be "
                    "registered with the KvK within 7 days.",
                )
            )
        if profile.runs_payroll:
            out.append(
                Wanted(
                    key=f"salary-{year}",
                    kind=K.SALARY_NORM,
                    title=f"Set the DGA salary for {year} (customary salary norm)",
                    due_date=dt.date(year, 1, 31),
                    period_label=str(year),
                    detail="A director-shareholder's salary must be at least the customary "
                    "salary (gebruikelijk loon) unless a lower amount can be justified.",
                    link=reverse("payroll:salary_checks", args=[year]),
                )
            )
            out.append(
                Wanted(
                    key=f"jaaropgave-{year}",
                    kind=K.JAAROPGAVE,
                    title=f"Give employees their salary statement (jaaropgave) {year}",
                    due_date=dt.date(year + 1, 1, 31),
                    period_label=str(year),
                    link=reverse("payroll:jaaropgaven", args=[year]),
                )
            )
            for month in range(1, 13):
                nxt = add_months(dt.date(year, month, 1), 1)
                out.append(
                    Wanted(
                        key=f"payroll-{year}-{month:02d}",
                        kind=K.PAYROLL,
                        title=f"File and pay the wage tax return {dt.date(year, month, 1):%B %Y}",
                        due_date=_month_end(nxt.year, nxt.month),
                        period_label=f"{dt.date(year, month, 1):%m-%Y}",
                        detail="Ledgerax prepares the figures on the pay run; you file them "
                        "in your payroll tax software.",
                        link=f"{reverse('payroll:index')}?year={year}",
                    )
                )
        if profile.has_management_fee:
            out.append(
                Wanted(
                    key=f"mgmt-fee-{year}",
                    kind=K.MANAGEMENT_FEE,
                    title=f"Review the management fee agreement ({year})",
                    due_date=dt.date(year, 1, 31),
                    period_label=str(year),
                    detail="Check the fee is still at arm's length and the agreement matches "
                    "what happens in practice.",
                    link=reverse("payroll:agreements"),
                )
            )
        if profile.works_for_clients:
            out.append(
                Wanted(
                    key=f"dba-{year}",
                    kind=K.DBA,
                    title=f"Check client work against the Wet DBA ({year})",
                    due_date=dt.date(year, 1, 31),
                    period_label=str(year),
                    detail="Review contracts and how the work is done, so it is not seen as "
                    "employment (schijnzelfstandigheid).",
                )
            )
        if profile.provisional_vpb:
            for month in range(1, 13):
                out.append(
                    Wanted(
                        key=f"vpb-term-{year}-{month:02d}",
                        kind=K.PROVISIONAL_VPB,
                        title=f"Pay the provisional Vpb term {dt.date(year, month, 1):%B %Y}",
                        due_date=_month_end(year, month),
                        period_label=f"{dt.date(year, month, 1):%m-%Y}",
                        detail="Check the dates on the provisional assessment; they can differ.",
                    )
                )
        owner = is_owner_business(company)
        if profile.dga_income_tax or owner:
            out.append(
                Wanted(
                    key=f"income-tax-{year}",
                    kind=K.INCOME_TAX,
                    title=f"File the personal income tax return {year}",
                    due_date=dt.date(year + 1, 5, 1),
                    period_label=str(year),
                    detail="Profit from the business goes in this return, with the "
                    "entrepreneur's deductions. Ledgerax prepares the figures."
                    if owner
                    else "Box 1 salary and box 2 dividends of the director-shareholder.",
                    link=reverse("owner:income_tax_year", args=[year]) if owner else "",
                )
            )
        if owner and profile.provisional_income_tax:
            out += _provisional_income_tax(year)
    if profile.insurance_expires_on:
        day = profile.insurance_expires_on
        out.append(
            Wanted(
                key=f"insurance-{day:%Y%m%d}",
                kind=K.INSURANCE,
                title=f"Renew {profile.insurance_name or 'professional liability insurance'} "
                "and send proof to clients",
                due_date=day,
                period_label=str(day.year),
                link=reverse("compliance:settings"),
            )
        )
    return out


def _provisional_income_tax(year: int) -> list[Wanted]:
    """Monthly terms of the provisional income tax and Zvw, and a yearly check.

    The Belastingdienst sends one provisional assessment (voorlopige aanslag)
    for income tax and the income-related Zvw contribution, usually early in
    the year, payable in monthly terms until the end of the year.

    Args:
        year: Calendar year.

    Returns:
        The tasks.
    """
    link = reverse("owner:income_tax_year", args=[year])
    out = [
        Wanted(
            key=f"ib-va-check-{year}",
            kind=K.PROVISIONAL_IB,
            title=f"Check the provisional income tax and Zvw assessment {year}",
            due_date=dt.date(year, 2, 28),
            period_label=str(year),
            detail="Compare the expected profit on the assessment with the income tax "
            "estimate in Ledgerax. If it is too low or too high, change it in Mijn "
            "Belastingdienst: paying too little now means interest later.",
            link=link,
        )
    ]
    for month in range(2, 13):
        first = dt.date(year, month, 1)
        out.append(
            Wanted(
                key=f"ib-term-{year}-{month:02d}",
                kind=K.PROVISIONAL_IB,
                title=f"Pay the provisional income tax and Zvw term {first:%B %Y}",
                due_date=_month_end(year, month),
                period_label=f"{dt.date(year, month, 1):%m-%Y}",
                detail="One assessment covers income tax and the Zvw contribution. Check the "
                "dates on the assessment; the number of terms depends on when it was sent.",
                link=link,
            )
        )
    return out


def _dividend_tasks(company: Company) -> list[Wanted]:
    """A dividend tax return for each booked dividend.

    Args:
        company: The company.

    Returns:
        The tasks.
    """
    from ledgerax.corporate.dividends import tax_due_date
    from ledgerax.corporate.models import Dividend

    out = []
    for d in Dividend.objects.filter(company=company, status=Dividend.Status.BOOKED):
        exempt = all(s.exempt for s in d.shares.all())
        out.append(
            Wanted(
                key=f"divtax-{d.number}",
                kind=K.DIVIDEND_TAX,
                title=f"File the dividend tax return for {d.number}",
                due_date=tax_due_date(d),
                period_label=d.number,
                detail="No tax is due (exempt group holding), but the return is still filed."
                if exempt
                else "File and pay the 15% dividend tax withheld.",
                link=reverse("corporate:dividend", args=[d.pk]),
            )
        )
    return out


def _generate(company: Company, years: range, fy_years: range) -> list[Wanted]:
    """Every generated deadline for the given years, without a date filter.

    Args:
        company: The company.
        years: Calendar years to cover.
        fy_years: Financial years to cover.

    Returns:
        The tasks, unsaved.
    """
    from ledgerax.modules.rules import modules_for

    profile = profile_for(company)
    on = modules_for(company)
    vat = on.has("vat") or on.has("kor")
    tasks = _vat_tasks(company, profile, years) if vat else []
    tasks += _yearly_checks(company, profile, years)
    if on.has("property"):
        tasks += assettax_tasks(company, years)
    if on.has("year_end"):
        tasks += _year_tasks(company, fy_years)
    if on.has("dividends"):
        tasks += _dividend_tasks(company)
    return [
        t
        for t in tasks
        if on.has(MODULE_OF_KIND.get(t.kind, "")) or (vat and MODULE_OF_KIND.get(t.kind) == "vat")
    ]


#: Deadlines that belong to a module: they leave the calendar and the
#: dashboard timeline when the company doesn't see that module.
MODULE_OF_KIND: dict[str, str] = {
    K.VAT: "vat",
    K.ICP: "vat",
    K.OSS: "vat",
    K.ANNUAL_ACCOUNTS: "year_end",
    K.KVK_FILING: "year_end",
    K.YEAR_CLOSE: "year_end",
    K.VPB: "vpb",
    K.PROVISIONAL_VPB: "vpb",
    K.DIVIDEND_TAX: "dividends",
    K.PAYROLL: "payroll",
    K.JAAROPGAVE: "payroll",
    K.SALARY_NORM: "customary_salary",
    K.MANAGEMENT_FEE: "management_fee",
    K.OZB: "property",
    K.MRB: "property",
    K.PROVISIONAL_IB: "income_tax",
}


def wanted_tasks(company: Company, today: dt.date | None = None) -> list[Wanted]:
    """Every generated deadline that applies to a company, within the window.

    Args:
        company: The company.
        today: Reference date (defaults to today).

    Returns:
        The tasks, unsaved.
    """
    today = today or dt.date.today()
    first, last = today - dt.timedelta(days=DAYS_BACK), today + dt.timedelta(days=DAYS_AHEAD)
    if company.created_at:
        # Deadlines from before the company was added to Ledgerax were handled elsewhere.
        first = max(first, company.created_at.date())
    fy_now = year_of(company, today)
    tasks = _generate(company, range(today.year - 1, today.year + 2), range(fy_now - 2, fy_now + 1))
    return [t for t in tasks if first <= t.due_date <= last or t.kind == K.DIVIDEND_TAX]


def projected_tasks(company: Company, first: dt.date, last: dt.date) -> list[Wanted]:
    """The deadlines that the current settings give for any date range.

    Unlike :func:`wanted_tasks` nothing is limited to the sync window, so the
    dashboard timeline can show years further back or ahead. Nothing is saved.

    Args:
        company: The company.
        first: First due date to include.
        last: Last due date to include.

    Returns:
        The tasks due between ``first`` and ``last``, unsaved.
    """
    tasks = _generate(
        company,
        range(first.year - 1, last.year + 1),
        range(year_of(company, first) - 2, year_of(company, last) + 1),
    )
    return [t for t in tasks if first <= t.due_date <= last]


FIELDS = ("kind", "title", "due_date", "period_label", "detail", "link")


def sync_calendar(company: Company, today: dt.date | None = None) -> int:
    """Bring a company's generated tasks in line with :func:`wanted_tasks`.

    Args:
        company: The company.
        today: Reference date (defaults to today).

    Returns:
        The number of tasks created.
    """
    today = today or dt.date.today()
    wanted = {w.key: w for w in wanted_tasks(company, today)}
    created = 0
    with transaction.atomic():
        existing = {
            t.key: t for t in ComplianceTask.objects.filter(company=company).exclude(key="")
        }
        for key, w in wanted.items():
            task = existing.get(key)
            if task is None:
                task = ComplianceTask(account_id=company.account_id, company=company, key=key)
                created += 1
            changed = task.pk is None
            for f in FIELDS:
                if getattr(task, f) != getattr(w, f):
                    setattr(task, f, getattr(w, f))
                    changed = True
            if w.done and task.is_open:
                task.status, task.done_on = ComplianceTask.Status.DONE, w.done_on or today
                changed = True
            elif w.done is False and task.status == "done" and task.done_by_id is None:
                # The app ticked it off and the work was undone (e.g. a year reopened).
                task.status, task.done_on = ComplianceTask.Status.OPEN, None
                changed = True
            if changed:
                task.save()
        first = today - dt.timedelta(days=DAYS_BACK)
        stale = [
            t.pk
            for key, t in existing.items()
            if key not in wanted and t.is_open and t.due_date >= first
        ]
        ComplianceTask.objects.filter(pk__in=stale).delete()
    return created
