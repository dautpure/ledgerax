"""Suppletie helper screens: corrections of filed VAT returns, box by box."""

from __future__ import annotations

import datetime as dt
from typing import Any

from django import forms
from django.contrib import messages
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from ledgerax.books import vat_correction, vat_correction_export
from ledgerax.books.models import JournalEntry, VatCorrection, VatPeriod
from ledgerax.books.posting import PostingError
from ledgerax.books.vat_return import unity_of
from ledgerax.web.access import company_view, shell
from ledgerax.web.forms import DateInput, StyledFormMixin


class AssignForm(StyledFormMixin, forms.Form):
    """Say that a posting dated in a later quarter corrects an older one."""

    number = forms.CharField(
        label="Posting number",
        max_length=30,
        help_text="As shown in the general ledger. Its VAT quarter must still be open.",
    )
    period = forms.ModelChoiceField(
        VatPeriod.objects.none(), label="Quarter it corrects", empty_label="Choose a quarter"
    )

    def __init__(self, *args: Any, company: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.company = company
        self.fields["period"].queryset = VatPeriod.objects.filter(  # type: ignore[attr-defined]
            company=company
        ).exclude(status=VatPeriod.Status.OPEN)

    def clean_number(self) -> JournalEntry:
        """Find the posting.

        Returns:
            The posting with that number.

        Raises:
            forms.ValidationError: If the company has no such posting.
        """
        number = self.cleaned_data["number"].strip()
        entry = JournalEntry.objects.filter(company=self.company, number__iexact=number).first()
        if entry is None:
            raise forms.ValidationError("There is no posting with this number.")
        return entry


class RouteForm(StyledFormMixin, forms.Form):
    """Choose where the correction is declared, and when the error was found."""

    route = forms.ChoiceField(
        choices=[
            (VatCorrection.Route.NEXT_RETURN, "In my next regular VAT return"),
            (VatCorrection.Route.SUPPLETIE, "In a separate suppletie"),
        ],
        label="Declare it",
    )
    found_on = forms.DateField(
        label="Error found on",
        widget=DateInput(),
        help_text="The 8 weeks to file a suppletie start on this day.",
    )


class FiledForm(StyledFormMixin, forms.Form):
    """Record that the suppletie was filed."""

    filed_on = forms.DateField(label="Filed on", widget=DateInput())
    reference = forms.CharField(label="Reference from the receipt", max_length=60, required=False)


def _old_period(request: HttpRequest, year: int, quarter: int) -> VatPeriod:
    """A quarter of the active company.

    Args:
        request: The current request.
        year: Calendar year.
        quarter: 1 to 4.

    Returns:
        The quarter.
    """
    company = request.company  # type: ignore[attr-defined]
    return get_object_or_404(
        VatPeriod.objects.select_related("company"), company=company, year=year, quarter=quarter
    )


def _case(request: HttpRequest, year: int, quarter: int) -> vat_correction.Case | None:
    """The correction a page or export is about.

    Args:
        request: The request; ``?id=`` names a filed suppletie, otherwise the
            quarter's undeclared correction is meant.
        year: Calendar year.
        quarter: 1 to 4.

    Returns:
        The case, or None when nothing is open.

    Raises:
        Http404: If the filed suppletie doesn't exist.
    """
    period = _old_period(request, year, quarter)
    pk = request.GET.get("id", "")
    if pk:
        if not pk.isdigit():
            raise Http404
        filed = VatCorrection.objects.filter(period=period, status=VatCorrection.Status.FILED)
        return vat_correction.filed_case(get_object_or_404(filed, pk=int(pk)))
    return vat_correction.open_case(period)


def _show(form: forms.Form, request: HttpRequest) -> None:
    """Put a form's errors in the page messages.

    Args:
        form: An invalid form.
        request: The current request.
    """
    for errors in form.errors.values():
        for error in errors:
            messages.error(request, str(error))


@company_view("vat")
def vat_corrections(request: HttpRequest) -> HttpResponse:
    """The Suppletie helper: corrections to declare, and suppleties filed.

    Args:
        request: GET.

    Returns:
        The page.
    """
    company = request.company  # type: ignore[attr-defined]
    cases = vat_correction.open_cases(company)
    context = {
        "cases": cases,
        "filed": vat_correction.filed_cases(company),
        "unity": unity_of(company),
        "form": AssignForm(company=company),
        "today": timezone.localdate(),
        "total": sum(c.net for c in cases),
    }
    return shell(request, "books/vat_corrections.html", context, "vat")


@company_view("vat")
@require_POST
def vat_correction_assign(request: HttpRequest) -> HttpResponse:
    """Assign a posting dated in a later quarter to the quarter it corrects.

    Args:
        request: POST with ``number`` and ``period``.

    Returns:
        A redirect to the correction, or back to the list.
    """
    form = AssignForm(request.POST, company=request.company)  # type: ignore[attr-defined]
    if not form.is_valid():
        _show(form, request)
        return redirect("books:vat_corrections")
    entry, period = form.cleaned_data["number"], form.cleaned_data["period"]
    try:
        vat_correction.assign_entry(entry, period, request.user)  # type: ignore[arg-type]
    except PostingError as exc:
        messages.error(request, str(exc))
        return redirect("books:vat_corrections")
    messages.success(request, f"{entry.number} now corrects VAT return {period}.")
    return redirect("books:vat_correction", period.year, period.quarter)


@company_view("vat")
def vat_correction_detail(request: HttpRequest, year: int, quarter: int) -> HttpResponse:
    """One correction: the verdict, the boxes side by side, exports and filing.

    Args:
        request: GET; ``?id=`` shows a filed suppletie.
        year: Calendar year of the corrected quarter.
        quarter: 1 to 4.

    Returns:
        The page, or a redirect to the list when nothing is open.
    """
    case = _case(request, year, quarter)
    if case is None:
        messages.info(request, f"There are no open corrections for Q{quarter} {year}.")
        return redirect("books:vat_corrections")
    today = timezone.localdate()
    suggested = VatCorrection.Route.SUPPLETIE if case.required else VatCorrection.Route.NEXT_RETURN
    route = case.route if case.route != VatCorrection.Route.UNDECIDED else suggested
    context = {
        "case": case,
        "period": case.period,
        "today": today,
        "copy_text": vat_correction_export.copy_text(case),
        "route_form": RouteForm(initial={"route": route, "found_on": case.found_on}),
        "filed_form": FiledForm(initial={"filed_on": today}),
        "query": f"?id={case.row.pk}" if case.is_filed and case.row else "",
        "sent": case.period.status == VatPeriod.Status.FILED,
    }
    return shell(request, "books/vat_correction.html", context, "vat")


@company_view("vat")
@require_POST
def vat_correction_route(request: HttpRequest, year: int, quarter: int) -> HttpResponse:
    """Record where the quarter's correction is declared.

    Args:
        request: POST with ``route`` and ``found_on``.
        year: Calendar year of the corrected quarter.
        quarter: 1 to 4.

    Returns:
        A redirect to the correction.
    """
    period = _old_period(request, year, quarter)
    form = RouteForm(request.POST)
    if not form.is_valid():
        _show(form, request)
        return redirect("books:vat_correction", year, quarter)
    route = form.cleaned_data["route"]
    try:
        vat_correction.choose_route(period, route, form.cleaned_data["found_on"], request.user)  # type: ignore[arg-type]
    except PostingError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(
            request,
            f"The correction of {period} goes into a separate suppletie."
            if route == VatCorrection.Route.SUPPLETIE
            else f"The correction of {period} stays in your next regular VAT return.",
        )
    return redirect("books:vat_correction", year, quarter)


@company_view("vat")
@require_POST
def vat_correction_filed(request: HttpRequest, year: int, quarter: int) -> HttpResponse:
    """Mark the quarter's suppletie as filed.

    Args:
        request: POST with ``filed_on`` and optional ``reference``.
        year: Calendar year of the corrected quarter.
        quarter: 1 to 4.

    Returns:
        A redirect to the filed suppletie, or back to the correction.
    """
    period = _old_period(request, year, quarter)
    here = redirect("books:vat_correction", year, quarter)
    form = FiledForm(request.POST)
    if not form.is_valid():
        _show(form, request)
        return here
    case = vat_correction.open_case(period)
    if case is None or case.row is None:
        messages.error(request, "Choose the suppletie route first.")
        return here
    try:
        row = vat_correction.mark_suppletie_filed(
            case.row,
            form.cleaned_data["filed_on"],
            form.cleaned_data["reference"].strip(),
            request.user,  # type: ignore[arg-type]
        )
    except PostingError as exc:
        messages.error(request, str(exc))
        return here
    messages.success(request, f"Suppletie {period} marked as filed.")
    return redirect(f"{reverse('books:vat_correction', args=[year, quarter])}?id={row.pk}")


@company_view("vat")
@require_POST
def vat_correction_undo(request: HttpRequest, year: int, quarter: int) -> HttpResponse:
    """Undo "marked filed" (``?id=``), or undo the choice of an open correction.

    Args:
        request: POST.
        year: Calendar year of the corrected quarter.
        quarter: 1 to 4.

    Returns:
        A redirect to the correction or the list.
    """
    case = _case(request, year, quarter)
    if case is None or case.row is None:
        messages.error(request, "There is nothing to undo.")
        return redirect("books:vat_corrections")
    try:
        if case.is_filed:
            vat_correction.undo_filed(case.row, request.user)  # type: ignore[arg-type]
            messages.success(request, f"Suppletie {case.period} is open again.")
        else:
            vat_correction.clear_route(case.row, request.user)  # type: ignore[arg-type]
            messages.success(request, "Choice undone.")
    except PostingError as exc:
        messages.error(request, str(exc))
        return redirect(request.get_full_path().replace("undo/", ""))
    if vat_correction.open_case(case.period) is None:
        return redirect("books:vat_corrections")
    return redirect("books:vat_correction", year, quarter)


@company_view("vat")
def vat_correction_export_file(
    request: HttpRequest, year: int, quarter: int, extension: str
) -> HttpResponse:
    """Download the box-by-box comparison.

    Args:
        request: GET; ``?id=`` names a filed suppletie.
        year: Calendar year of the corrected quarter.
        quarter: 1 to 4.
        extension: ``csv`` or ``pdf``.

    Returns:
        The file.

    Raises:
        Http404: If there is nothing to export.
    """
    case = _case(request, year, quarter)
    if case is None:
        raise Http404
    if extension == "csv":
        body, kind = vat_correction_export.case_csv(case), "text/csv; charset=utf-8"
    else:
        body = vat_correction_export.case_pdf(case, dt.date.today())
        kind = "application/pdf"
    name = vat_correction_export.filename(case, extension)
    return HttpResponse(
        body,
        content_type=kind,
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )
