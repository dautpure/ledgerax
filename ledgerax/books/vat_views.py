"""VAT return screens: the quarters list, one return, finalising and filing, VAT unity."""

from __future__ import annotations

import datetime as dt
from typing import Any

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST

from ledgerax.books import vat_return
from ledgerax.books.models import VatPeriod, VatUnity, VatUnityMember
from ledgerax.books.posting import PostingError, period_for
from ledgerax.books.vat_correction import open_cases
from ledgerax.tenancy.impersonation import system_setup
from ledgerax.tenancy.models import Company
from ledgerax.vatschemes.icp import listings_for
from ledgerax.vatschemes.status import status_on
from ledgerax.web.access import can_write, company_view, shell
from ledgerax.web.forms import StyledFormMixin


def _quarter_start(day: dt.date) -> dt.date:
    """First day of the quarter containing a date.

    Args:
        day: Any date.

    Returns:
        1 January, April, July or October.
    """
    return dt.date(day.year, 3 * ((day.month - 1) // 3) + 1, 1)


def _period(request: HttpRequest, year: int, quarter: int) -> VatPeriod:
    """The active company's quarter, created on first view.

    Args:
        request: The current request.
        year: Calendar year.
        quarter: 1 to 4.

    Returns:
        The VAT period.
    """
    quarter = max(1, min(4, quarter))
    with system_setup():  # an empty quarter is set-up, allowed in a read-only session
        return period_for(request.company, dt.date(year, 3 * quarter - 2, 1))  # type: ignore[attr-defined]


@company_view("vat")
def vat_returns(request: HttpRequest) -> HttpResponse:
    """List the company's VAT quarters with status, amount and payment.

    Shows every quarter from the first one with postings up to the current
    one, newest first.

    Args:
        request: GET.

    Returns:
        The VAT returns page.
    """
    from ledgerax.bank.services import vat_open_amount

    company = request.company  # type: ignore[attr-defined]
    today = dt.date.today()
    first = VatPeriod.objects.filter(company=company).order_by("year", "quarter").first()
    start = dt.date(first.year, 3 * first.quarter - 2, 1) if first else _quarter_start(today)
    rows: list[dict[str, Any]] = []
    day = _quarter_start(today)
    while day >= start and len(rows) < 16:
        period = VatPeriod.objects.filter(
            company=company, year=day.year, quarter=(day.month - 1) // 3 + 1
        ).first() or VatPeriod(company=company, year=day.year, quarter=(day.month - 1) // 3 + 1)
        if period.pk and period.is_final:
            amount = period.payable
            open_amount = vat_open_amount(period)
        elif period.pk:
            amount = vat_return.build_return(period).form_payable
            open_amount = None
        else:
            amount, open_amount = None, None
        rows.append({"period": period, "amount": amount, "open": open_amount})
        day = _quarter_start(day - dt.timedelta(days=1))
    context = {
        "rows": rows,
        "unity": vat_return.unity_of(company),
        "today": today,
        "corrections": [c for c in open_cases(company) if c.needs_action],
    }
    return shell(request, "books/vat_returns.html", context, "vat")


@company_view("vat")
def vat_period(request: HttpRequest, year: int, quarter: int) -> HttpResponse:
    """One VAT return: the form figures, actions, payment, ICP listing and documents.

    Args:
        request: GET.
        year: Calendar year.
        quarter: 1 to 4.

    Returns:
        The VAT return page.
    """
    from ledgerax.bank.services import document_box
    from ledgerax.purchases.models import Bill, Expense
    from ledgerax.sales.models import Invoice

    company = request.company  # type: ignore[attr-defined]
    period = _period(request, year, quarter)
    ret = vat_return.build_return(period)
    blocker = ""
    if period.is_open:
        try:
            vat_return.check_can_finalise(period)
        except PostingError as exc:
            blocker = str(exc)
    unity = vat_return.unity_of(company)
    context = {
        "period": period,
        "ret": ret,
        "blocker": blocker,
        "corrections": [c for c in open_cases(company) if period in c.reported_in],
        "unity": unity,
        "icp": listings_for(company, [(year, period.quarter)])[(year, period.quarter)],
        "status": status_on(company, period.end),
        "bank": document_box(period)
        if period.is_final and (unity is None or unity.representative_id == company.pk)
        else None,
        "invoices": Invoice.objects.filter(vat_period=period).select_related("contact"),
        "bills": Bill.objects.filter(vat_period=period).select_related("contact"),
        "expenses": Expense.objects.filter(vat_period=period),
        "periods": VatPeriod.objects.filter(company=company)[:12],
    }
    return shell(request, "books/vat_period.html", context, "vat")


@company_view("vat")
@require_POST
def vat_finalise(request: HttpRequest, year: int, quarter: int) -> HttpResponse:
    """Finalise and lock a quarter's return.

    Args:
        request: POST.
        year: Calendar year.
        quarter: 1 to 4.

    Returns:
        A redirect to the return.
    """
    period = _period(request, year, quarter)
    try:
        period = vat_return.finalise_period(period, request.user)  # type: ignore[arg-type]
    except PostingError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(
            request,
            f"VAT return {period} is final and locked. Enter the figures in Mijn Belastingdienst "
            "Zakelijk, then mark it filed.",
        )
    return redirect("books:vat_period", year, quarter)


@company_view("vat")
@require_POST
def vat_reopen(request: HttpRequest, year: int, quarter: int) -> HttpResponse:
    """Reopen a finalised (not yet filed) quarter.

    Args:
        request: POST.
        year: Calendar year.
        quarter: 1 to 4.

    Returns:
        A redirect to the return.
    """
    period = _period(request, year, quarter)
    try:
        vat_return.reopen_period(period, request.user)  # type: ignore[arg-type]
    except PostingError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"VAT return {period} is open again.")
    return redirect("books:vat_period", year, quarter)


@company_view("vat")
@require_POST
def vat_file(request: HttpRequest, year: int, quarter: int) -> HttpResponse:
    """Record that the finalised return was submitted to the Belastingdienst.

    Args:
        request: POST with optional ``reference``.
        year: Calendar year.
        quarter: 1 to 4.

    Returns:
        A redirect to the return.
    """
    period = _period(request, year, quarter)
    try:
        vat_return.mark_filed(period, request.POST.get("reference", "").strip(), request.user)  # type: ignore[arg-type]
    except PostingError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"VAT return {period} marked as filed.")
    return redirect("books:vat_period", year, quarter)


# --- VAT unity ----------------------------------------------------------------


def _visible_companies(request: HttpRequest) -> list[Company]:
    """Companies the user may open in the active account.

    Args:
        request: The current request.

    Returns:
        The companies.
    """
    return list(request.tenant.companies)  # type: ignore[attr-defined]


def _unity_for(request: HttpRequest, pk: int) -> VatUnity:
    """Load a unity the user may see: it must contain only companies they can open.

    Args:
        request: The current request.
        pk: Unity id.

    Returns:
        The unity.

    Raises:
        PermissionDenied: If a member company is hidden from the user.
    """
    unity = get_object_or_404(VatUnity.objects.all(), pk=pk)
    visible = {c.pk for c in _visible_companies(request)}
    members = set(unity.members.values_list("company_id", flat=True))
    if not members <= visible:
        raise PermissionDenied("You don't have access to every company in this VAT unity.")
    return unity


class VatUnityForm(StyledFormMixin, forms.ModelForm):
    """Set up a VAT unity (btw-eenheid) and pick its members."""

    members = forms.ModelMultipleChoiceField(
        queryset=Company.objects.none(), widget=forms.CheckboxSelectMultiple
    )

    class Meta:
        model = VatUnity
        fields = ("name", "vat_number", "representative")
        help_texts = {
            "vat_number": "The unity's own VAT number from the Belastingdienst decision.",
            "representative": "Files the combined return and pays the VAT.",
        }

    def __init__(self, *args: Any, companies: list[Company], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        ids = [c.pk for c in companies]
        self.fields["representative"].queryset = Company.objects.filter(pk__in=ids)  # type: ignore[attr-defined]
        self.fields["members"].queryset = Company.objects.filter(pk__in=ids).order_by("name")  # type: ignore[attr-defined]
        self.fields["members"].widget.attrs["class"] = "checkbox"
        if self.instance.pk:
            self.fields["members"].initial = [m.company_id for m in self.instance.members.all()]

    def clean(self) -> dict[str, Any]:
        """Check the representative is a member and members aren't in another unity.

        Returns:
            The cleaned data.
        """
        data = super().clean() or {}
        members = list(data.get("members") or [])
        rep = data.get("representative")
        if rep and rep not in members:
            self.add_error("members", "The representative must be one of the members.")
        if len(members) < 2:
            self.add_error("members", "A VAT unity has at least two companies.")
        taken = VatUnityMember.objects.filter(company__in=members)
        if self.instance.pk:
            taken = taken.exclude(unity=self.instance)
        for link in taken.select_related("company"):
            self.add_error("members", f"{link.company} is already in another VAT unity.")
        return data


def _require_admin(request: HttpRequest) -> None:
    """Only customer admins with write access set up VAT unities.

    Args:
        request: The current request.

    Raises:
        PermissionDenied: For anyone else.
    """
    if not (request.tenant.is_account_admin and can_write(request)):  # type: ignore[attr-defined]
        raise PermissionDenied("Only customer admins set up VAT unities.")


@company_view("vat")
def vat_unities(request: HttpRequest) -> HttpResponse:
    """List the account's VAT unities.

    Args:
        request: GET.

    Returns:
        The VAT unity page.
    """
    unities = VatUnity.objects.select_related("representative").prefetch_related("members__company")
    context = {
        "unities": unities,
        "may_edit": request.tenant.is_account_admin and can_write(request),  # type: ignore[attr-defined]
        "year": dt.date.today().year,
        "quarter": (dt.date.today().month - 1) // 3 + 1,
    }
    return shell(request, "books/vat_unities.html", context, "vat")


def _unity_form(request: HttpRequest, unity: VatUnity | None) -> HttpResponse:
    """Shared create/edit screen for a VAT unity.

    Args:
        request: GET or POST.
        unity: The unity to edit, or None.

    Returns:
        The form, or a redirect to the list.
    """
    _require_admin(request)
    form = VatUnityForm(request.POST or None, instance=unity, companies=_visible_companies(request))
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            obj = form.save(commit=False)
            obj.account_id = request.tenant.account.pk  # type: ignore[attr-defined]
            obj.save()
            obj.members.all().delete()
            for company in form.cleaned_data["members"]:
                VatUnityMember.objects.create(account_id=obj.account_id, unity=obj, company=company)
        messages.success(request, f"VAT unity {obj} saved.")
        return redirect("books:vat_unities")
    return shell(request, "books/vat_unity_form.html", {"form": form, "unity": unity}, "vat")


@company_view("vat")
def vat_unity_create(request: HttpRequest) -> HttpResponse:
    """Set up a VAT unity.

    Args:
        request: GET or POST.

    Returns:
        The form, or a redirect.
    """
    return _unity_form(request, None)


@company_view("vat")
def vat_unity_edit(request: HttpRequest, pk: int) -> HttpResponse:
    """Change a VAT unity's details or members.

    Args:
        request: GET or POST.
        pk: Unity id.

    Returns:
        The form, or a redirect.
    """
    return _unity_form(request, _unity_for(request, pk))


@company_view("vat")
def vat_unity_return(request: HttpRequest, pk: int, year: int, quarter: int) -> HttpResponse:
    """The combined return of a VAT unity with each member's figures.

    Args:
        request: GET.
        pk: Unity id.
        year: Calendar year.
        quarter: 1 to 4.

    Returns:
        The combined return page.
    """
    unity = _unity_for(request, pk)
    quarter = max(1, min(4, quarter))
    with system_setup():
        ur = vat_return.unity_return(unity, year, quarter)
    blocker = ""
    if ur.is_open:
        for _, p, _ in ur.members:
            if not p.is_open:
                continue
            try:
                vat_return.check_can_finalise(p)
            except PostingError as exc:
                blocker = f"{p.company}: {exc}"
                break
    boxes = [(row, ur.column(row.box)) for row in ur.combined.rows]
    prev = (year - 1, 4) if quarter == 1 else (year, quarter - 1)
    nxt = (year + 1, 1) if quarter == 4 else (year, quarter + 1)
    context = {
        "ur": ur,
        "boxes": boxes,
        "blocker": blocker,
        "icp": [
            (company, listing)
            for company, _, _ in ur.members
            for listing in listings_for(company, [(year, quarter)])[(year, quarter)]
        ],
        "prev": prev,
        "next": nxt,
        "start": dt.date(year, 3 * quarter - 2, 1),
        "due": ur.periods[0].due_date if ur.periods else None,
    }
    return shell(request, "books/vat_unity_return.html", context, "vat")


@company_view("vat")
@require_POST
def vat_unity_finalise(request: HttpRequest, pk: int, year: int, quarter: int) -> HttpResponse:
    """Finalise every member's quarter of a unity together.

    Args:
        request: POST.
        pk: Unity id.
        year: Calendar year.
        quarter: 1 to 4.

    Returns:
        A redirect to the combined return.
    """
    unity = _unity_for(request, pk)
    try:
        vat_return.finalise_unity(unity, year, quarter, request.user)  # type: ignore[arg-type]
    except PostingError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"Combined VAT return Q{quarter} {year} is final and locked.")
    return redirect("books:vat_unity_return", pk, year, quarter)


@company_view("vat")
@require_POST
def vat_unity_file(request: HttpRequest, pk: int, year: int, quarter: int) -> HttpResponse:
    """Mark a unity's finalised combined return as filed.

    Args:
        request: POST with optional ``reference``.
        pk: Unity id.
        year: Calendar year.
        quarter: 1 to 4.

    Returns:
        A redirect to the combined return.
    """
    unity = _unity_for(request, pk)
    vat_return.mark_unity_filed(
        unity,
        year,
        quarter,
        request.POST.get("reference", "").strip(),
        request.user,  # type: ignore[arg-type]
    )
    messages.success(request, f"Combined VAT return Q{quarter} {year} marked as filed.")
    return redirect("books:vat_unity_return", pk, year, quarter)
