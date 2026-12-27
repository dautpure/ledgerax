"""Dutch wage tax and premium figures per calendar year.

Add a new year by copying the latest :class:`YearRates` and changing the
figures. A year without its own row uses the latest one and the screens say
so (see :func:`rates_for`).

Sources for 2026: Belastingdienst "Heffingskortingen 2026" (fiscale
informatie), and the 2026 payroll figures as published by the Belastingdienst
in the Nieuwsbrief Loonheffingen 2026 (premiums, maximum premium wage,
customary salary, company car, WKR). The kilometre maximum went from € 0.23 to
€ 0.25 during 2026, with effect from 1 January 2026.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

D = Decimal


@dataclass(frozen=True)
class Bracket:
    """One income tax bracket (schijf).

    Attributes:
        upto: Upper limit of the bracket per year; None for the top bracket.
        rate: Combined wage tax and national insurance rate in percent.
    """

    upto: Decimal | None
    rate: Decimal


@dataclass(frozen=True)
class CreditStep:
    """One segment of a tax credit formula: ``base + pct * (wage - start)``.

    Attributes:
        start: Wage where the segment starts.
        base: Credit at ``start``.
        pct: Change per euro above ``start`` in percent (negative for the phase-out).
    """

    start: Decimal
    base: Decimal
    pct: Decimal


@dataclass(frozen=True)
class YearRates:
    """Every figure the payroll calculation needs for one year.

    Attributes:
        year: Calendar year.
        brackets: Tax brackets below state pension (AOW) age.
        brackets_aow: Tax brackets once the employee reached AOW age (no AOW premium).
        general_credit: Algemene heffingskorting segments below AOW age.
        general_credit_aow: Algemene heffingskorting segments at AOW age.
        labour_credit: Arbeidskorting segments below AOW age.
        labour_credit_aow: Arbeidskorting segments at AOW age.
        aow_age_months: State pension age in months (67 years and 3 months is 807).
        awf_low: Unemployment premium (AWf) for a written permanent contract.
        awf_high: AWf premium for other contracts.
        aof_small: Disability premium (Aof) for a small employer.
        aof_large: Aof premium for a large employer.
        whk_default: Average Whk premium (the Belastingdienst sends each
            employer its own rate; enter it in the payroll settings).
        zvw_employer: Employer health insurance levy (werkgeversheffing Zvw).
        max_premium_wage: Maximum premium wage per year (SV and Zvw).
        customary_salary: Customary salary norm for a DGA (gebruikelijk loon).
        ruling_salary_norm: Minimum taxable salary per year for the 30% ruling.
        ruling_max_salary: Salary above which the 30% ruling allowance is
            capped (the WNT norm).
        car_rate: Company car addition (bijtelling) in percent of the list price.
        car_rate_electric: Addition for a zero-emission car up to ``car_electric_cap``.
        car_electric_cap: List price up to which the lower electric rate applies.
        km_allowance: Most an employer may pay tax-free per kilometre. What a company
            really pays is its own setting (``PayrollProfile.km_rate``).
        home_allowance: Tax-free working-from-home allowance per day.
        wkr_low: WKR free space over the wage bill up to ``wkr_threshold``.
        wkr_high: WKR free space over the rest of the wage bill.
        wkr_threshold: Wage bill limit for the higher free space percentage.
        wkr_levy: Final levy on WKR costs above the free space.
        max_pensionable: Maximum pensionable salary per year.
        pension_franchise: Default pension franchise per year.
    """

    year: int
    brackets: tuple[Bracket, ...]
    brackets_aow: tuple[Bracket, ...]
    general_credit: tuple[CreditStep, ...]
    general_credit_aow: tuple[CreditStep, ...]
    labour_credit: tuple[CreditStep, ...]
    labour_credit_aow: tuple[CreditStep, ...]
    aow_age_months: int
    awf_low: Decimal
    awf_high: Decimal
    aof_small: Decimal
    aof_large: Decimal
    whk_default: Decimal
    zvw_employer: Decimal
    max_premium_wage: Decimal
    customary_salary: Decimal
    ruling_salary_norm: Decimal
    ruling_max_salary: Decimal
    car_rate: Decimal
    car_rate_electric: Decimal
    car_electric_cap: Decimal
    km_allowance: Decimal
    home_allowance: Decimal
    wkr_low: Decimal
    wkr_high: Decimal
    wkr_threshold: Decimal
    wkr_levy: Decimal
    max_pensionable: Decimal
    pension_franchise: Decimal


RATES: dict[int, YearRates] = {
    2026: YearRates(
        year=2026,
        brackets=(
            Bracket(D(38883), D("35.75")),
            Bracket(D(78426), D("37.56")),
            Bracket(None, D("49.50")),
        ),
        brackets_aow=(
            Bracket(D(38883), D("17.90")),
            Bracket(D(78426), D("37.56")),
            Bracket(None, D("49.50")),
        ),
        general_credit=(
            CreditStep(D(0), D(3115), D(0)),
            CreditStep(D(29736), D(3115), D("-6.398")),
        ),
        general_credit_aow=(
            CreditStep(D(0), D(1556), D(0)),
            CreditStep(D(29736), D(1556), D("-3.195")),
        ),
        labour_credit=(
            CreditStep(D(0), D(0), D("8.324")),
            CreditStep(D(11965), D(996), D("31.009")),
            CreditStep(D(25845), D(5300), D("1.950")),
            CreditStep(D(45592), D(5685), D("-6.510")),
        ),
        labour_credit_aow=(
            CreditStep(D(0), D(0), D("4.156")),
            CreditStep(D(11965), D(498), D("15.483")),
            CreditStep(D(25845), D(2647), D("0.974")),
            CreditStep(D(45592), D(2840), D("-3.250")),
        ),
        aow_age_months=67 * 12 + 3,
        awf_low=D("2.74"),
        awf_high=D("7.74"),
        aof_small=D("6.27"),
        aof_large=D("7.63"),
        whk_default=D("1.52"),
        zvw_employer=D("6.10"),
        max_premium_wage=D(79409),
        customary_salary=D(58000),
        ruling_salary_norm=D(48013),
        ruling_max_salary=D(262000),
        car_rate=D(22),
        car_rate_electric=D(18),
        car_electric_cap=D(30000),
        km_allowance=D("0.25"),
        home_allowance=D("2.45"),
        wkr_low=D("1.92"),
        wkr_high=D("1.18"),
        wkr_threshold=D(400000),
        wkr_levy=D(80),
        max_pensionable=D(137800),
        pension_franchise=D(19172),
    ),
}


def rates_for(year: int) -> tuple[YearRates, bool]:
    """Figures for a year.

    Args:
        year: Calendar year.

    Returns:
        The rates and True when the year has its own figures; for a year
        without them the nearest known year and False.
    """
    if year in RATES:
        return RATES[year], True
    known = sorted(RATES)
    nearest = known[-1] if year > known[-1] else known[0]
    return RATES[nearest], False


def bracket_tax(annual: Decimal, brackets: tuple[Bracket, ...]) -> Decimal:
    """Tax on a yearly wage over the brackets, before credits.

    Args:
        annual: Yearly taxable wage (whole euros).
        brackets: The brackets to use.

    Returns:
        The tax, unrounded.
    """
    tax, lower = D(0), D(0)
    for b in brackets:
        top = annual if b.upto is None else min(annual, b.upto)
        if top > lower:
            tax += (top - lower) * b.rate / 100
        if b.upto is None or annual <= b.upto:
            break
        lower = b.upto
    return tax


def credit(annual: Decimal, steps: tuple[CreditStep, ...]) -> Decimal:
    """A tax credit for a yearly wage, never below zero.

    Args:
        annual: Yearly wage.
        steps: The credit's segments, in order of ``start``.

    Returns:
        The credit, unrounded.
    """
    step = steps[0]
    for s in steps:
        if annual >= s.start:
            step = s
    return max(D(0), step.base + (annual - step.start) * step.pct / 100)
