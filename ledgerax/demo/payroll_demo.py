"""Demo data for phase 5: payroll in the holding and the werk-BV, and the management fee.

The owner is the DGA, employed by the holding and working as director of
the first werk-BV, which pays the holding a monthly management fee (cost
plus 5%). The werk-BV has two employees of its own. Every month of the
running year up to last month is booked; this month is a draft. The last
three months of the fee are invoiced: the older two finalised and approved,
the latest still a draft. The DGA's customary salary check and the year's
arm's-length review are filled in.

Booking the months files each payslip as a PDF in the employee's documents.
The demo also uploads signed documents for everyone (with a few comments),
but leaves the second employee's loonheffingen form missing, so the
"missing" warning can be seen.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile

from ledgerax.attachments import services as attachments
from ledgerax.compliance.calendar import profile_for as compliance_profile
from ledgerax.compliance.calendar import sync_calendar
from ledgerax.demo.attachments_demo import simple_pdf
from ledgerax.demo.factories import fake
from ledgerax.payroll import dga, doc_types, fees, services
from ledgerax.payroll.models import Employee, ManagementAgreement, WkrBenefit
from ledgerax.purchases.services import approve_bill
from ledgerax.sales.services import finalise
from ledgerax.tenancy.models import Company
from ledgerax.users.models import User

D = Decimal


def _staff(company: Company, number: int, start: dt.date, **kw: object) -> Employee:
    """Create a demo employee.

    Args:
        company: The employer.
        number: Personnel number.
        start: Start date.
        **kw: Other fields.

    Returns:
        The employee.
    """
    return Employee.objects.create(
        account_id=company.account_id,
        company=company,
        number=f"{number:03d}",
        name=fake.name(),
        address=fake.street_address(),
        postal_code=fake.postcode(),
        city=fake.city(),
        birth_date=fake.date_of_birth(minimum_age=25, maximum_age=58),
        start_date=start,
        iban=fake.iban(),
        **kw,
    )


def seed_company_payroll(
    holding: Company, werk_bv: Company, owner: User, today: dt.date | None = None
) -> int:
    """Create the phase 5 demo rows for one demo group.

    Args:
        holding: The top holding (employs the DGA).
        werk_bv: The first operating company (pays the management fee).
        owner: The demo owner, who is the DGA.
        today: Reference date (defaults to today).

    Returns:
        The number of employees created.
    """
    today = today or dt.date.today()
    year = today.year
    jan = dt.date(year, 1, 1)
    for company in (holding, werk_bv):
        profile = services.profile_for(company)
        profile.payroll_tax_number = f"{fake.numerify('#########')}L01"
        # The two companies pay a different amount per kilometre.
        profile.km_rate = D("0.19") if company == werk_bv else D("0.23")
        profile.save()
        cp = compliance_profile(company)
        cp.runs_payroll, cp.has_management_fee = True, True
        cp.save()
    director = Employee.objects.create(
        account_id=holding.account_id,
        company=holding,
        number="001",
        name=owner.get_full_name() or owner.email,
        address=fake.street_address(),
        postal_code=fake.postcode(),
        city=fake.city(),
        birth_date=fake.date_of_birth(minimum_age=38, maximum_age=55),
        start_date=jan,
        job_title="Managing director",
        monthly_salary=D("4600.00"),
        is_director=True,
        is_dga=True,
        works_at=werk_bv,
        car_list_price=D("48500.00"),
        car_electric=True,
        home_days=8,
    )
    consultant = _staff(
        werk_bv,
        1,
        dt.date(year - 1, 9, 1),
        job_title="Senior consultant",
        monthly_salary=D(fake.random_int(38, 46) * 100),
        travel_km=D(fake.random_int(20, 60) * 10),
        pension_employee_pct=D("5.000"),
        pension_employer_pct=D("10.000"),
    )
    office = _staff(
        werk_bv,
        2,
        dt.date(year, 3, 1),
        job_title="Office manager",
        monthly_salary=D(fake.random_int(28, 33) * 100),
        hours_per_week=D("32.00"),
        contract_type=Employee.Contract.FLEXIBLE,
        holiday_monthly=True,
    )
    for company in (holding, werk_bv):
        for month in range(1, today.month + 1):
            run = services.prepare(company, year, month)
            if month < today.month:
                services.book(run, owner)

    check = dga.check_for(director, year)
    check.comparable_salary = D(62000)
    check.comparable_description = (
        "Managing director of a consultancy with 5 to 10 staff: salary survey for the region, "
        "between EUR 58,000 and EUR 70,000 including holiday allowance."
    )
    check.resolution_date = jan
    check.save()

    agreement = ManagementAgreement.objects.create(
        account_id=holding.account_id,
        company=holding,
        client=werk_bv,
        director=director,
        start_date=jan,
        fee_basis=ManagementAgreement.Basis.COST_PLUS,
        markup_pct=D("5.00"),
        other_costs=D("2400.00"),
        signed_at=holding.city or "Utrecht",
    )
    for month in range(max(1, today.month - 3), today.month):
        charge = fees.create_charge(agreement, year, month, owner)
        if month < today.month - 1:
            if charge.invoice:
                finalise(charge.invoice, owner)
            if charge.bill:
                approve_bill(charge.bill, owner)
    review = fees.review_for(agreement, year)
    review.market_hourly_rate = D("125.00")
    review.market_source = "Interim managers in the same sector charge EUR 110 to EUR 140 per hour."
    review.functions = (
        "The director runs the operating company. The operating company carries the business "
        "risk and owns the client contracts; the holding only provides the director."
    )
    review.save()
    _seed_employee_files(director, consultant, office, owner)
    for company in (holding, werk_bv):
        sync_calendar(company, today)
    return 3


def _doc(name: str, *lines: str) -> SimpleUploadedFile:
    """A small demo PDF.

    Args:
        name: File name.
        *lines: Text on the page.

    Returns:
        The upload.
    """
    return SimpleUploadedFile(name, simple_pdf(["DEMO DOCUMENT", "", *lines]), "application/pdf")


def _seed_employee_files(
    director: Employee, consultant: Employee, office: Employee, owner: User
) -> None:
    """Upload signed demo documents to each employee's file, with comments.

    Args:
        director: The DGA.
        consultant: The first werk-BV employee (complete file).
        office: The second werk-BV employee (loonheffingen form missing).
        owner: The demo owner, who uploads them.
    """
    year = director.start_date.year
    plan: list[tuple[Employee, str, str, str]] = [
        (director, doc_types.CONTRACT, "director-agreement-signed.pdf", "Director agreement"),
        (director, doc_types.ID_COPY, "passport.pdf", "Passport, front and back"),
        (director, doc_types.WAGE_TAX_FORM, "loonheffingen-form.pdf", "Opgaaf loonheffingen"),
        (
            director,
            doc_types.SALARY_RESOLUTION,
            f"salary-resolution-{year}.pdf",
            f"Shareholders' resolution on the salary {year}",
        ),
        (consultant, doc_types.CONTRACT, "employment-contract-signed.pdf", "Employment contract"),
        (consultant, doc_types.ID_COPY, "id-card.pdf", "ID card, front and back"),
        (consultant, doc_types.WAGE_TAX_FORM, "loonheffingen-form.pdf", "Opgaaf loonheffingen"),
        (consultant, doc_types.HR, f"appraisal-{year}.pdf", f"Annual appraisal {year}"),
        (office, doc_types.CONTRACT, "employment-contract-signed.pdf", "Employment contract"),
        (office, doc_types.ID_COPY, "passport.pdf", "Passport, front and back"),
    ]
    files = {}
    for employee, category, name, title in plan:
        (att,) = attachments.add(
            employee,
            [_doc(name, f"{title}: {employee.name}", employee.company.name)],
            owner,
            note=title if category != doc_types.ID_COPY else "",
            category=category,
        )
        files[(employee.pk, category)] = att
    attachments.add_comment(
        files[(director.pk, doc_types.ID_COPY)], owner, "Original seen in person on 2 January."
    )
    attachments.add_comment(
        files[(director.pk, doc_types.SALARY_RESOLUTION)],
        owner,
        "Signed by all shareholders; copy sent to the accountant.",
    )
    for month, description, kind, amount in (
        (3, "Sports subscription at the office gym", WkrBenefit.Kind.TARGETED, D("240.00")),
        (9, "Share of the autumn team outing", WkrBenefit.Kind.FREE_SPACE, D("170.00")),
        (12, "Christmas hamper", WkrBenefit.Kind.FREE_SPACE, D("75.00")),
    ):
        day = dt.date(year, month, 14)
        if day <= dt.date.today():
            WkrBenefit.objects.create(
                account_id=consultant.account_id,
                employee=consultant,
                date=day,
                description=description,
                kind=kind,
                amount=amount,
            )
    attachments.add_comment(
        files[(office.pk, doc_types.CONTRACT)],
        owner,
        "Temporary contract: decide on renewal two months before it ends.",
    )
