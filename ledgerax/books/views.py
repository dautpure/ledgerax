"""Ledger screens: journal, entries, chart of accounts, account ledger, trial balance, VAT."""

from __future__ import annotations

import datetime as dt

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q, QuerySet, RestrictedError
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST

from ledgerax.books import reports
from ledgerax.books.chart import ensure_chart
from ledgerax.books.forms import EntryForm, EntryLineFormSet, LedgerAccountForm, TaxRateForm
from ledgerax.books.models import JournalEntry, LedgerAccount, TaxRate, VatPeriod
from ledgerax.books.posting import Line, PostingError, post_entry, reverse_entry
from ledgerax.books.tax import ensure_tax_rates
from ledgerax.web.access import company_view, shell


def _entries(request: HttpRequest) -> QuerySet[JournalEntry]:
    """Journal entries of the active company.

    Args:
        request: The current request.

    Returns:
        A queryset.
    """
    return JournalEntry.objects.filter(company=request.company)  # type: ignore[attr-defined]


def _accounts(request: HttpRequest) -> QuerySet[LedgerAccount]:
    """Ledger accounts of the active company, creating the default chart on first use.

    Args:
        request: The current request.

    Returns:
        A queryset ordered by code.
    """
    ensure_chart(request.company)  # type: ignore[attr-defined]
    return LedgerAccount.objects.filter(company=request.company).order_by("code")  # type: ignore[attr-defined]


def _dates(request: HttpRequest) -> tuple[dt.date | None, dt.date | None]:
    """Read ``start`` and ``end`` ISO dates from the query string.

    Args:
        request: The current request.

    Returns:
        ``(start, end)``; None where absent or invalid.
    """
    out: list[dt.date | None] = []
    for key in ("start", "end"):
        try:
            out.append(dt.date.fromisoformat(request.GET.get(key, "")))
        except ValueError:
            out.append(None)
    return out[0], out[1]


@company_view("ledger")
def journal(request: HttpRequest) -> HttpResponse:
    """List journal entries, newest first, with search and a source filter.

    Args:
        request: GET with optional ``q``, ``source``, ``start``, ``end`` and ``page``.

    Returns:
        The journal page.
    """
    qs = _entries(request).select_related("vat_period", "created_by").prefetch_related("lines")
    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(
            Q(number__icontains=q) | Q(description__icontains=q) | Q(reference__icontains=q)
        )
    source = request.GET.get("source", "")
    if source:
        qs = qs.filter(source=source)
    start, end = _dates(request)
    if start:
        qs = qs.filter(date__gte=start)
    if end:
        qs = qs.filter(date__lte=end)
    page = Paginator(qs, 50).get_page(request.GET.get("page"))
    context = {"page": page, "q": q, "source": source, "sources": JournalEntry.Source.choices}
    return shell(request, "books/journal.html", context, "ledger")


@company_view("ledger")
def entry_detail(request: HttpRequest, pk: int) -> HttpResponse:
    """Show one journal entry with its lines and the documents it came from.

    Args:
        request: The current request.
        pk: Entry id.

    Returns:
        The entry page.
    """
    entry = get_object_or_404(
        _entries(request).select_related("vat_period", "created_by", "reversal_of"), pk=pk
    )
    lines = entry.lines.select_related("ledger_account", "contact")
    reversed_by = JournalEntry.objects.filter(reversal_of=entry).first()
    context = {"entry": entry, "lines": lines, "reversed_by": reversed_by}
    return shell(request, "books/entry.html", context, "ledger")


@company_view("ledger")
def entry_create(request: HttpRequest) -> HttpResponse:
    """Post a manual journal entry (memoriaalpost), e.g. an opening balance or a correction.

    Args:
        request: GET or POST.

    Returns:
        The form, or a redirect to the posted entry.
    """
    company = request.company  # type: ignore[attr-defined]
    ensure_chart(company)
    form = EntryForm(request.POST or None)
    formset = EntryLineFormSet(request.POST or None, form_kwargs={"company": company})
    if request.method == "POST" and form.is_valid() and formset.is_valid():
        lines = [
            Line(
                account=f.cleaned_data["account"],
                debit=f.cleaned_data["debit"],
                credit=f.cleaned_data["credit"],
                description=f.cleaned_data.get("description", ""),
                vat_code=f.cleaned_data.get("vat_code", ""),
            )
            for f in formset
            if f.cleaned_data.get("account")
        ]
        try:
            entry = post_entry(
                company,
                form.cleaned_data["date"],
                form.cleaned_data["description"],
                lines,
                reference=form.cleaned_data["reference"],
                user=request.user,  # type: ignore[arg-type]
            )
        except PostingError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, f"{entry.number} posted.")
            return redirect("books:entry", pk=entry.pk)
    return shell(request, "books/entry_form.html", {"form": form, "formset": formset}, "ledger")


@company_view("ledger")
@require_POST
def entry_reverse(request: HttpRequest, pk: int) -> HttpResponse:
    """Reverse a manual journal entry.

    Entries made by invoices, bills and expenses are corrected through those
    documents (credit note, void) so the document and the books stay in step.

    Args:
        request: POST.
        pk: Entry id.

    Returns:
        A redirect to the reversal (or back on error).
    """
    entry = get_object_or_404(_entries(request), pk=pk)
    if entry.source not in {JournalEntry.Source.MANUAL, JournalEntry.Source.OPENING}:
        messages.error(request, "Correct this posting from its document (credit note or void).")
        return redirect("books:entry", pk=pk)
    try:
        rev = reverse_entry(entry, user=request.user)  # type: ignore[arg-type]
    except PostingError as exc:
        messages.error(request, str(exc))
        return redirect("books:entry", pk=pk)
    messages.success(request, f"{entry.number} reversed by {rev.number}.")
    return redirect("books:entry", pk=rev.pk)


@company_view("accounts")
def accounts(request: HttpRequest) -> HttpResponse:
    """The chart of accounts with each account's balance.

    Args:
        request: The current request.

    Returns:
        The chart page grouped by account type.
    """
    rows = {r.account.pk: r for r in reports.trial_balance(request.company)}  # type: ignore[attr-defined]
    groups: dict[str, list[tuple[LedgerAccount, object]]] = {}
    for account in _accounts(request):
        row = rows.get(account.pk)
        groups.setdefault(account.get_type_display(), []).append(
            (account, row.natural_balance if row else None)
        )
    return shell(request, "books/accounts.html", {"groups": groups}, "accounts")


def _account_form(request: HttpRequest, account: LedgerAccount | None) -> HttpResponse:
    """Shared create/edit screen for a ledger account.

    Args:
        request: GET or POST.
        account: The account to edit, or None.

    Returns:
        The form, or a redirect to the chart.
    """
    company = request.company  # type: ignore[attr-defined]
    form = LedgerAccountForm(request.POST or None, instance=account, company=company)
    if request.method == "POST" and form.is_valid():
        obj = form.save(commit=False)
        if account is None:
            obj.company = company
            obj.account_id = company.account_id
        obj.save()
        messages.success(request, f"Account {obj} saved.")
        return redirect("books:accounts")
    return shell(request, "books/account_form.html", {"form": form, "account": account}, "accounts")


@company_view("accounts")
def account_create(request: HttpRequest) -> HttpResponse:
    """Add an account to the chart.

    Args:
        request: GET or POST.

    Returns:
        The form, or a redirect to the chart.
    """
    return _account_form(request, None)


@company_view("accounts")
def account_edit(request: HttpRequest, pk: int) -> HttpResponse:
    """Rename or switch off an account.

    Args:
        request: GET or POST.
        pk: Account id.

    Returns:
        The form, or a redirect to the chart.
    """
    return _account_form(request, get_object_or_404(_accounts(request), pk=pk))


@company_view("accounts")
def account_detail(request: HttpRequest, pk: int) -> HttpResponse:
    """The ledger card of one account: every posting with a running balance.

    Args:
        request: GET with optional ``start`` and ``end``.
        pk: Account id.

    Returns:
        The account ledger page.
    """
    account = get_object_or_404(_accounts(request), pk=pk)
    start, end = _dates(request)
    opening, rows = reports.account_ledger(account, start, end)
    sign = 1 if account.is_debit_normal else -1
    context = {
        "account": account,
        "opening": opening * sign,
        "rows": [(line, bal * sign) for line, bal in rows],
        "closing": (rows[-1][1] if rows else opening) * sign,
        "start": start,
        "end": end,
    }
    return shell(request, "books/account_detail.html", context, "accounts")


@company_view("ledger")
def trial_balance(request: HttpRequest) -> HttpResponse:
    """Trial balance (proef- en saldibalans) for a date range, default this year.

    Args:
        request: GET with optional ``start`` and ``end``.

    Returns:
        The trial balance page.
    """
    start, end = _dates(request)
    if start is None and end is None:
        today = dt.date.today()
        start, end = dt.date(today.year, 1, 1), dt.date(today.year, 12, 31)
    rows = reports.trial_balance(request.company, start, end)  # type: ignore[attr-defined]
    result = sum((-r.balance for r in rows if not r.account.is_balance_sheet), reports.ZERO)
    context = {
        "rows": rows,
        "start": start,
        "end": end,
        "total_debit": sum((r.debit for r in rows), reports.ZERO),
        "total_credit": sum((r.credit for r in rows), reports.ZERO),
        "result": result,
    }
    return shell(request, "books/trial_balance.html", context, "ledger")


@company_view("ledger")
def vat_period(request: HttpRequest, year: int, quarter: int) -> HttpResponse:
    """VAT quarter overview: boxes of the return and the documents in it.

    The full VAT return with filing arrives in phase 3; this page already
    shows the figures and the documents that make them up.

    Args:
        request: The current request.
        year: Calendar year.
        quarter: 1 to 4.

    Returns:
        The VAT period page.
    """
    company = request.company  # type: ignore[attr-defined]
    period = VatPeriod.objects.filter(company=company, year=year, quarter=quarter).first()
    if period is None:
        period = VatPeriod(company=company, year=year, quarter=max(1, min(4, quarter)))
        boxes: list[reports.VatBox] = []
        payable = reports.ZERO
    else:
        boxes, payable = reports.vat_summary(period)
    from ledgerax.purchases.models import Bill, Expense
    from ledgerax.sales.models import Invoice

    context = {
        "period": period,
        "boxes": boxes,
        "payable": payable,
        "invoices": Invoice.objects.filter(vat_period=period).select_related("contact")
        if period.pk
        else [],
        "bills": Bill.objects.filter(vat_period=period).select_related("contact")
        if period.pk
        else [],
        "expenses": Expense.objects.filter(vat_period=period) if period.pk else [],
        "periods": VatPeriod.objects.filter(company=company)[:12],
    }
    return shell(request, "books/vat_period.html", context, "ledger")


def _tax_rates(request: HttpRequest) -> QuerySet[TaxRate]:
    """Tax rates of the active company, creating the Dutch starting set on first use.

    Args:
        request: The current request.

    Returns:
        A queryset in picker order.
    """
    ensure_tax_rates(request.company)  # type: ignore[attr-defined]
    return TaxRate.objects.filter(company=request.company)  # type: ignore[attr-defined]


@company_view("tax-rates")
def tax_rates(request: HttpRequest) -> HttpResponse:
    """List the company's sales and purchase tax rates.

    Args:
        request: The current request.

    Returns:
        The tax rate page.
    """
    rates = list(_tax_rates(request))
    groups = {
        "Sales rates": [r for r in rates if r.side == "sales"],
        "Purchase rates": [r for r in rates if r.side == "purchase"],
    }
    return shell(request, "books/tax_rates.html", {"groups": groups}, "tax-rates")


def _tax_rate_form(request: HttpRequest, rate: TaxRate | None) -> HttpResponse:
    """Shared create/edit screen for a tax rate.

    Args:
        request: GET or POST.
        rate: The rate to edit, or None to add one.

    Returns:
        The form, or a redirect to the list.
    """
    company = request.company  # type: ignore[attr-defined]
    initial = {}
    if rate is None:
        initial = {"treatment": request.GET.get("treatment", "SOT")}
    form = TaxRateForm(request.POST or None, instance=rate, company=company, initial=initial)
    if request.method == "POST" and form.is_valid():
        obj = form.save(commit=False)
        if rate is None:
            obj.company = company
            obj.account_id = company.account_id
        obj.save()
        messages.success(request, f"Tax rate {obj} saved.")
        return redirect("books:tax_rates")
    return shell(request, "books/tax_rate_form.html", {"form": form, "rate": rate}, "tax-rates")


@company_view("tax-rates")
def tax_rate_create(request: HttpRequest) -> HttpResponse:
    """Add a tax rate.

    Args:
        request: GET (``?treatment=<code>`` preselects the treatment) or POST.

    Returns:
        The form, or a redirect to the list.
    """
    return _tax_rate_form(request, None)


@company_view("tax-rates")
def tax_rate_edit(request: HttpRequest, pk: int) -> HttpResponse:
    """Rename, re-rate or switch off a tax rate.

    Args:
        request: GET or POST.
        pk: Rate id.

    Returns:
        The form, or a redirect to the list.
    """
    return _tax_rate_form(request, get_object_or_404(_tax_rates(request), pk=pk))


@company_view("tax-rates")
@require_POST
def tax_rate_delete(request: HttpRequest, pk: int) -> HttpResponse:
    """Delete a custom tax rate, or switch it off if documents or items use it.

    Args:
        request: POST.
        pk: Rate id.

    Returns:
        A redirect to the list.
    """
    rate = get_object_or_404(_tax_rates(request), pk=pk)
    if rate.is_system:
        messages.error(request, "Starting rates can't be deleted. Switch them off instead.")
        return redirect("books:tax_rates")
    try:
        rate.delete()
        messages.success(request, f"Tax rate {rate} deleted.")
    except RestrictedError:
        rate.is_active = False
        rate.save(update_fields=["is_active"])
        messages.info(request, f"{rate} is in use, so it was switched off instead.")
    return redirect("books:tax_rates")
