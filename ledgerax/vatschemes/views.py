"""Screens for the KOR, the ICP listing and the one-stop shop (OSS)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from django.contrib import messages
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.views.decorators.http import require_POST

from ledgerax.books.models import TaxRate, VatPeriod
from ledgerax.books.posting import PostingError
from ledgerax.books.reports import balance
from ledgerax.books.vat import OSS_CODES
from ledgerax.books.vat_return import build_return, unity_of
from ledgerax.core.money import ZERO
from ledgerax.tenancy.models import Company
from ledgerax.vatschemes import icp, kor, oss, rates
from ledgerax.vatschemes.eu_rates import CHECKED_ON, TEDB_URL
from ledgerax.vatschemes.forms import KorDatesForm, OssDatesForm, OssRateForm
from ledgerax.vatschemes.models import IcpFiling, OssFiling
from ledgerax.vatschemes.periods import add_quarters, quarter_bounds, quarter_of
from ledgerax.vatschemes.services import save_kor_dates
from ledgerax.vatschemes.status import oss_active, scheme_or_new, status_from
from ledgerax.vatschemes.vat_ids import VIES_URL
from ledgerax.web.access import company_view, shell

#: Most quarters shown in a list.
MAX_QUARTERS = 12


def _check_quarter(year: int, quarter: int) -> tuple[int, int]:
    """Refuse a quarter that doesn't exist.

    Args:
        year: Calendar year from the URL.
        quarter: Quarter from the URL.

    Returns:
        Both, unchanged.

    Raises:
        Http404: If it isn't a real quarter.
    """
    if not (2000 <= year <= 2100 and 1 <= quarter <= 4):
        raise Http404
    return year, quarter


def _quarters_back(first: dt.date | None, today: dt.date) -> list[tuple[int, int]]:
    """Quarters from today back to the first one of interest.

    Args:
        first: A date in the oldest quarter wanted; None for only the current one.
        today: Reference date.

    Returns:
        ``(year, quarter)`` pairs, newest first.
    """
    key = quarter_of(today)
    oldest = quarter_of(first) if first else key
    out = [key]
    while key > oldest and len(out) < MAX_QUARTERS:
        key = add_quarters(*key, -1)
        out.append(key)
    return out


# --- KOR


@company_view("vat")
def kor_page(request: HttpRequest) -> HttpResponse:
    """The small business scheme: status, turnover limit, dates and what to declare.

    Args:
        request: GET, or POST with the first and last day.

    Returns:
        The page, or a redirect after saving.
    """
    company = request.company  # type: ignore[attr-defined]
    today = dt.date.today()
    scheme = scheme_or_new(company)
    form = KorDatesForm(request.POST or None, instance=scheme)
    if request.method == "POST" and form.is_valid():
        for note in save_kor_dates(company, form.instance, today):
            messages.warning(request, note)
        messages.success(request, "KOR dates saved. Invoices follow them by invoice date.")
        return redirect("vatschemes:kor")
    if request.method == "POST":
        # The failed form changed the record in memory; show what is saved.
        scheme = scheme_or_new(company)
    context = {
        "form": form,
        "scheme": scheme,
        "status": status_from(company, scheme, today),
        "starts_later": bool(scheme.kor_from and scheme.kor_from > today),
        "meters": kor.meters(company, today.year),
        "options": kor.start_options(scheme, today),
        "earliest_return": kor.earliest_return(scheme),
        "duties": kor.duties(company, scheme)
        if scheme.kor_from or company.vat_status == Company.VatStatus.KOR
        else [],
        "conflicts": kor.conflicts(company, scheme),
        "unity": unity_of(company),
        "today": today,
    }
    return shell(request, "vatschemes/kor.html", context, "vat")


# --- ICP


@company_view("vat")
def icp_list(request: HttpRequest) -> HttpResponse:
    """The ICP listings, newest first, with status, total and deadline.

    Args:
        request: GET.

    Returns:
        The page.
    """
    company = request.company  # type: ignore[attr-defined]
    today = dt.date.today()
    sales = icp.icp_sales(company)
    starts = [s.day for s in sales[:1]]
    starts += IcpFiling.objects.filter(company=company).values_list("start", flat=True)
    keys = _quarters_back(min(starts, default=None), today)
    found = icp.listings_for(company, keys, today)
    rows = [
        {"key": key, "listing": listing, "ended": listing.has_ended(today)}
        for key in keys
        for listing in reversed(found[key])
    ]
    context = {"rows": rows, "today": today, "unity": unity_of(company)}
    return shell(request, "vatschemes/icp_list.html", context, "vat")


def _box_3b(company: Company, year: int, quarter: int) -> Decimal:
    """Turnover in box 3b of a quarter's VAT return.

    Args:
        company: The company.
        year: Calendar year.
        quarter: 1 to 4.

    Returns:
        The exact amount; zero when nothing was posted in the quarter.
    """
    period = VatPeriod.objects.filter(company=company, year=year, quarter=quarter).first()
    if period is None:
        return ZERO
    row = next((r for r in build_return(period).rows if r.box == "3b"), None)
    return (row.turnover or ZERO) if row else ZERO


@company_view("vat")
def icp_quarter(request: HttpRequest, year: int, quarter: int) -> HttpResponse:
    """The ICP listing(s) of a quarter in the layout of the official form.

    Args:
        request: GET.
        year: Calendar year.
        quarter: 1 to 4.

    Returns:
        The page.
    """
    _check_quarter(year, quarter)
    company = request.company  # type: ignore[attr-defined]
    today = dt.date.today()
    listings = icp.listings_for(company, [(year, quarter)], today)[(year, quarter)]
    total = icp.books_total(company, year, quarter)
    box = _box_3b(company, year, quarter)
    context = {
        "year": year,
        "quarter": quarter,
        "listings": [{"x": x, "ended": x.has_ended(today)} for x in listings],
        "box_3b": box,
        "books_total": total,
        "difference": box - total,
        "previous": add_quarters(year, quarter, -1),
        "next": add_quarters(year, quarter, 1),
        "unity": unity_of(company),
        "vies_url": VIES_URL,
        "today": today,
    }
    return shell(request, "vatschemes/icp_quarter.html", context, "vat")


@company_view("vat")
@require_POST
def icp_file(request: HttpRequest, year: int, month: int) -> HttpResponse:
    """Record that a listing was filed in Mijn Belastingdienst Zakelijk, or undo that.

    Args:
        request: POST with an optional ``reference``, or ``undo=1``.
        year: Year of the listing's first month.
        month: Its first month.

    Returns:
        A redirect to the quarter.
    """
    if not 1 <= month <= 12:
        raise Http404
    company = request.company  # type: ignore[attr-defined]
    _check_quarter(year, (month + 2) // 3)
    start = dt.date(year, month, 1)
    try:
        if request.POST.get("undo"):
            icp.undo_filed(company, start)
            messages.success(request, "The listing is open again.")
        else:
            filing = icp.mark_filed(
                company,
                start,
                request.POST.get("reference", ""),
                request.user,  # type: ignore[arg-type]
            )
            messages.success(request, f"{filing} is marked filed.")
    except PostingError as exc:
        messages.error(request, str(exc))
    return redirect("vatschemes:icp_quarter", *quarter_of(start))


# --- OSS


@company_view("vat")
def oss_page(request: HttpRequest) -> HttpResponse:
    """The one-stop shop: threshold, dates, returns and rates per country.

    Args:
        request: GET, or POST with the first and last day.

    Returns:
        The page, or a redirect after saving.
    """
    company = request.company  # type: ignore[attr-defined]
    today = dt.date.today()
    scheme = scheme_or_new(company)
    form = OssDatesForm(request.POST or None, instance=scheme)
    if request.method == "POST" and form.is_valid():
        form.instance.account_id = company.account_id
        form.save()
        messages.success(request, "One-stop-shop dates saved.")
        return redirect("vatschemes:oss")
    if request.method == "POST":
        scheme = scheme_or_new(company)
    filed = list(OssFiling.objects.filter(company=company).values_list("start", flat=True))
    starts = filed + ([scheme.oss_from] if scheme.oss_from and scheme.oss_from <= today else [])
    keys = []
    if starts:
        keys = [
            k
            for k in _quarters_back(min(starts), today)
            if oss_active(scheme, *quarter_bounds(*k)) or quarter_bounds(*k)[0] in filed
        ]
    context = {
        "form": form,
        "scheme": scheme,
        "active": oss_active(scheme, today),
        "meters": [oss.consumer_sales(company, y) for y in (today.year, today.year - 1)],
        "threshold": oss.OSS_THRESHOLD,
        "returns": [
            {"r": r, "ended": r.has_ended(today)} for r in oss.returns_for(company, keys, today)
        ],
        "rates": TaxRate.objects.filter(company=company, treatment__in=OSS_CODES).order_by(
            "country", "treatment", "-rate"
        ),
        "rate_form": OssRateForm(),
        "rates_checked_on": CHECKED_ON,
        "tedb_url": TEDB_URL,
        "balance": -balance(company, "vat_oss"),
        "today": today,
    }
    return shell(request, "vatschemes/oss.html", context, "vat")


@company_view("vat")
@require_POST
def oss_rate_add(request: HttpRequest) -> HttpResponse:
    """Add a country's VAT rate, for example a reduced one, to the tax rates.

    Args:
        request: POST with ``treatment`` and ``country_rate``.

    Returns:
        A redirect to the one-stop-shop page.
    """
    form = OssRateForm(request.POST)
    if form.is_valid():
        rate = rates.oss_rate(request.company, *form.picked())  # type: ignore[attr-defined]
        messages.success(request, f"“{rate.name}” can now be picked on invoice lines.")
    else:
        messages.error(request, "Pick what you sell, and a country and rate.")
    return redirect("vatschemes:oss")


@company_view("vat")
def oss_return(request: HttpRequest, year: int, quarter: int) -> HttpResponse:
    """One one-stop-shop return in the layout of the official form.

    Args:
        request: GET.
        year: Calendar year.
        quarter: 1 to 4.

    Returns:
        The page.
    """
    _check_quarter(year, quarter)
    company = request.company  # type: ignore[attr-defined]
    today = dt.date.today()
    ret = oss.returns_for(company, [(year, quarter)], today)[0]
    context = {
        "ret": ret,
        "ended": ret.has_ended(today),
        "active": oss_active(scheme_or_new(company), ret.start, ret.end),
        "balance": -balance(company, "vat_oss"),
        "previous": add_quarters(year, quarter, -1),
        "next": add_quarters(year, quarter, 1),
        "today": today,
    }
    return shell(request, "vatschemes/oss_return.html", context, "vat")


@company_view("vat")
@require_POST
def oss_file(request: HttpRequest, year: int, quarter: int) -> HttpResponse:
    """Record that a one-stop-shop return was filed, or undo that.

    Args:
        request: POST with an optional ``reference``, or ``undo=1``.
        year: Calendar year.
        quarter: 1 to 4.

    Returns:
        A redirect to the return.
    """
    _check_quarter(year, quarter)
    company = request.company  # type: ignore[attr-defined]
    try:
        if request.POST.get("undo"):
            oss.undo_filed(company, year, quarter)
            messages.success(request, "The return is open again.")
        else:
            filing = oss.mark_filed(
                company,
                year,
                quarter,
                request.POST.get("reference", ""),
                request.user,  # type: ignore[arg-type]
            )
            messages.success(request, f"{filing} is marked filed.")
    except PostingError as exc:
        messages.error(request, str(exc))
    return redirect("vatschemes:oss_return", year, quarter)
