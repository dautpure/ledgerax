"""Screens for the fixed asset register, depreciation and the KIA."""

from __future__ import annotations

import datetime as dt

from django.contrib import messages
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST

from ledgerax.books.chart import ensure_chart
from ledgerax.books.models import FiscalYear
from ledgerax.books.posting import PostingError
from ledgerax.books.year_end import year_of
from ledgerax.fixedassets import services
from ledgerax.fixedassets.forms import FixedAssetForm
from ledgerax.fixedassets.kia import MINIMUM_PER_ASSET
from ledgerax.fixedassets.models import DepreciationRun, FixedAsset
from ledgerax.web.access import company_view, shell

NAV = "fixed-assets"


@company_view(NAV)
def index(request: HttpRequest, year: int | None = None) -> HttpResponse:
    """The register with one financial year's depreciation and KIA.

    Args:
        request: GET.
        year: Financial year; the current one when left out.

    Returns:
        The page.
    """
    company = request.company  # type: ignore[attr-defined]
    current = year_of(company, dt.date.today())
    year = year or current
    first = FixedAsset.objects.filter(company=company).order_by("purchase_date").first()
    oldest = year_of(company, first.purchase_date) if first else current
    fy = FiscalYear.objects.filter(company=company, year=year).first()
    context = {
        "year": year,
        "years": list(range(max(current, year), min(oldest, year) - 1, -1))[:8],
        "sched": services.schedule(company, year),
        "kia": services.kia(company, year),
        "kia_minimum": MINIMUM_PER_ASSET,
        "closed": bool(fy and fy.is_closed),
        "disposed": FixedAsset.objects.filter(company=company, disposed_on__isnull=False).count(),
    }
    return shell(request, "fixedassets/index.html", context, NAV)


@company_view(NAV)
def asset_form(request: HttpRequest, pk: int | None = None) -> HttpResponse:
    """Add or change an asset; POST ``delete`` removes one that was never depreciated.

    Args:
        request: GET or POST.
        pk: Asset id when editing.

    Returns:
        The form, or a redirect to the register after saving.
    """
    company = request.company  # type: ignore[attr-defined]
    ensure_chart(company)
    asset = (
        get_object_or_404(FixedAsset, pk=pk, company=company)
        if pk
        else FixedAsset(account_id=company.account_id, company=company)
    )
    form = FixedAssetForm(request.POST or None, instance=asset, company=company)
    booked = bool(
        asset.pk
        and DepreciationRun.objects.filter(
            company=company, year__gte=year_of(company, asset.purchase_date)
        ).exists()
    )
    if request.method == "POST":
        if "delete" in request.POST and asset.pk:
            if booked:
                messages.error(
                    request,
                    "Depreciation of this asset is booked. Enter the date it was sold or "
                    "scrapped instead.",
                )
                return redirect("fixedassets:edit", asset.pk)
            name = asset.name
            asset.delete()
            messages.success(request, f"{name} removed from the register.")
            return redirect("fixedassets:index")
        if form.is_valid():
            form.save()
            messages.success(request, f"{asset.name} saved.")
            return redirect("fixedassets:year", year_of(company, asset.purchase_date))
    return shell(
        request,
        "fixedassets/asset_form.html",
        {"form": form, "asset": asset, "booked": booked},
        NAV,
    )


@company_view(NAV)
@require_POST
def book(request: HttpRequest, year: int) -> HttpResponse:
    """Book a year's depreciation.

    Args:
        request: POST.
        year: Financial year.

    Returns:
        A redirect to the year.
    """
    try:
        run = services.book_depreciation(request.company, year, request.user)  # type: ignore[attr-defined,arg-type]
    except PostingError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"{run} booked in {run.entry.number}.")
    return redirect("fixedassets:year", year)


@company_view(NAV)
@require_POST
def undo(request: HttpRequest, year: int) -> HttpResponse:
    """Reverse a year's booked depreciation.

    Args:
        request: POST.
        year: Financial year.

    Returns:
        A redirect to the year.
    """
    run = get_object_or_404(DepreciationRun, company=request.company, year=year)  # type: ignore[attr-defined]
    try:
        services.undo_depreciation(run, request.user)  # type: ignore[arg-type]
    except PostingError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"The depreciation of FY{year} was reversed.")
    return redirect("fixedassets:year", year)
