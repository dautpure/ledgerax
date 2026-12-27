"""Income tax (box 1), entrepreneur's deductions and Zvw amounts per year.

Figures for people below the state pension (AOW) age, from the
Belastingdienst's tables. Add a year to :data:`RATES` when the Belastingplan
is published; a later year without known figures uses the latest known ones
and the screen says so.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from ledgerax.core.money import ZERO, money

D = Decimal


@dataclass(frozen=True)
class Bracket:
    """One box 1 tax bracket.

    Attributes:
        upto: Upper limit of the bracket; ``None`` for the last one.
        rate: Combined tax and social premium rate, as a fraction.
    """

    upto: Decimal | None
    rate: Decimal

    @property
    def percent(self) -> str:
        """The rate as text, e.g. "35.75"."""
        return percent(self.rate)


def percent(rate: Decimal) -> str:
    """A fraction as a percentage text without trailing zeros.

    Args:
        rate: E.g. ``Decimal("0.3575")``.

    Returns:
        E.g. ``"35.75"``.
    """
    return f"{(rate * 100).normalize():f}"


@dataclass(frozen=True)
class LabourBand:
    """One band of the labour tax credit (arbeidskorting).

    Attributes:
        upto: Upper limit of labour income in the band; ``None`` for the last.
        base: Credit at the start of the band.
        rate: Credit added (or, when negative, taken off) per euro above the band's start.
    """

    upto: Decimal | None
    base: Decimal
    rate: Decimal


@dataclass(frozen=True)
class CarRates:
    """Addition for private use of a business car (bijtelling).

    Attributes:
        standard: Percentage of the list price for a car with CO2 emission.
        zero_emission: Lower percentage for a fully electric car, up to the cap.
        zero_emission_cap: List price up to which the lower percentage applies.
    """

    standard: Decimal
    zero_emission: Decimal
    zero_emission_cap: Decimal


@dataclass(frozen=True)
class YearRates:
    """Everything the income tax estimate needs for one year.

    Attributes:
        brackets: Box 1 brackets.
        deduction_max_rate: Highest rate at which deductions count (the
            tariefsaanpassing takes back the rest of the top rate).
        general_credit: Maximum general tax credit (algemene heffingskorting).
        general_from: Income above which the general credit is reduced.
        general_reduction: Reduction per euro above :attr:`general_from`.
        labour: Labour tax credit bands.
        self_employed: Self-employed deduction (zelfstandigenaftrek).
        starter: Extra starter's deduction (startersaftrek).
        sme_exemption: SME profit exemption rate (MKB-winstvrijstelling).
        hours: Hours criterion (urencriterium).
        zvw_rate: Income-related Zvw contribution rate for entrepreneurs.
        zvw_max: Maximum income the Zvw contribution is charged on.
        car: Private use addition for a business car.
    """

    brackets: tuple[Bracket, ...]
    deduction_max_rate: Decimal
    general_credit: Decimal
    general_from: Decimal
    general_reduction: Decimal
    labour: tuple[LabourBand, ...]
    self_employed: Decimal
    starter: Decimal
    sme_exemption: Decimal
    hours: Decimal
    zvw_rate: Decimal
    zvw_max: Decimal
    car: CarRates

    @property
    def sme_percent(self) -> str:
        """The SME profit exemption as text, e.g. "12.7"."""
        return percent(self.sme_exemption)

    @property
    def zvw_percent(self) -> str:
        """The Zvw rate as text, e.g. "4.85"."""
        return percent(self.zvw_rate)

    @property
    def deduction_max_percent(self) -> str:
        """The highest rate for deductions as text, e.g. "37.56"."""
        return percent(self.deduction_max_rate)

    @property
    def top_from(self) -> Decimal:
        """Income above which the top rate applies."""
        return max((b.upto for b in self.brackets if b.upto is not None), default=ZERO)

    def deduction_cap(self, income: Decimal, deductions: Decimal) -> tuple[Decimal, Decimal]:
        """Extra tax because deductions don't count at the top rate (tariefsaanpassing).

        Article 2.10 Wet IB 2001: the part of the deductions that came off
        income in the top bracket counts at :attr:`deduction_max_rate` only.

        Args:
            income: Taxable income from work and home, after the deductions.
            deductions: The deductions the cap applies to.

        Returns:
            ``(deductions that fall in the top bracket, extra tax)``.
        """
        in_top = max(min(deductions, income + deductions - self.top_from), ZERO)
        return in_top, money(in_top * (self.brackets[-1].rate - self.deduction_max_rate))

    def box1_tax(self, income: Decimal) -> list[tuple[Bracket, Decimal, Decimal]]:
        """Tax per bracket on a box 1 income.

        Args:
            income: Taxable income from work and home (whole euros).

        Returns:
            ``(bracket, amount in the bracket, tax)`` for each bracket used.
        """
        out = []
        lower = ZERO
        for b in self.brackets:
            if income <= lower:
                break
            top = income if b.upto is None else min(income, b.upto)
            part = top - lower
            out.append((b, part, money(part * b.rate)))
            if b.upto is None:
                break
            lower = b.upto
        return out

    def general_tax_credit(self, income: Decimal) -> Decimal:
        """The general tax credit on a taxable income.

        Args:
            income: Taxable income (verzamelinkomen).

        Returns:
            The credit, never negative.
        """
        over = max(income - self.general_from, ZERO)
        return money(max(self.general_credit - over * self.general_reduction, ZERO))

    def labour_tax_credit(self, labour_income: Decimal) -> Decimal:
        """The labour tax credit on income from work.

        Args:
            labour_income: Labour income (arbeidsinkomen): wages, other work and the
                profit before the entrepreneur's deduction and SME profit exemption.

        Returns:
            The credit, never negative.
        """
        if labour_income <= 0:
            return ZERO
        lower = ZERO
        for band in self.labour:
            if band.upto is None or labour_income <= band.upto:
                return money(max(band.base + (labour_income - lower) * band.rate, ZERO))
            lower = band.upto
        return ZERO


#: Known figures per year.
RATES: dict[int, YearRates] = {
    2025: YearRates(
        brackets=(
            Bracket(D(38441), D("0.3582")),
            Bracket(D(76817), D("0.3748")),
            Bracket(None, D("0.4950")),
        ),
        deduction_max_rate=D("0.3748"),
        general_credit=D(3068),
        general_from=D(28406),
        general_reduction=D("0.06337"),
        labour=(
            LabourBand(D(12169), ZERO, D("0.08053")),
            LabourBand(D(26288), D(980), D("0.30030")),
            LabourBand(D(43071), D(5220), D("0.02258")),
            LabourBand(D(129078), D(5599), D("-0.06510")),
            LabourBand(None, ZERO, ZERO),
        ),
        self_employed=D(2470),
        starter=D(2123),
        sme_exemption=D("0.1270"),
        hours=D(1225),
        zvw_rate=D("0.0526"),
        zvw_max=D(75864),
        car=CarRates(D("0.22"), D("0.17"), D(30000)),
    ),
    2026: YearRates(
        brackets=(
            Bracket(D(38883), D("0.3575")),
            Bracket(D(78426), D("0.3756")),
            Bracket(None, D("0.4950")),
        ),
        deduction_max_rate=D("0.3756"),
        general_credit=D(3115),
        general_from=D(29736),
        general_reduction=D("0.06398"),
        labour=(
            LabourBand(D(11965), ZERO, D("0.08324")),
            LabourBand(D(25845), D(996), D("0.31009")),
            LabourBand(D(45592), D(5300), D("0.01950")),
            LabourBand(D(132920), D(5685), D("-0.06510")),
            LabourBand(None, ZERO, ZERO),
        ),
        self_employed=D(1200),
        starter=D(2123),
        sme_exemption=D("0.1270"),
        hours=D(1225),
        zvw_rate=D("0.0485"),
        zvw_max=D(79409),
        car=CarRates(D("0.22"), D("0.18"), D(30000)),
    ),
}


def rates_for(year: int) -> tuple[YearRates, bool]:
    """The figures of a year.

    Args:
        year: Calendar year.

    Returns:
        ``(rates, known)``; ``known`` is False when the latest known year stands in.
    """
    if year in RATES:
        return RATES[year], True
    known = max((y for y in RATES if y <= year), default=min(RATES))
    return RATES[known], False
