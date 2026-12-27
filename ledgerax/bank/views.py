"""Bank screens: bank lines, upload, linking, Match buttons, bank accounts and rules."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from django.conf import settings
from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import QuerySet
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from ledgerax.bank import reconcile, samples, services
from ledgerax.bank.csv_import import TEMPLATE_HEADER, StatementError
from ledgerax.bank.forms import (
    BankAccountForm,
    BankRuleForm,
    ClosingBalanceForm,
    LedgerLinkForm,
    UploadForm,
)
from ledgerax.bank.models import BankAccount, BankImport, BankMatch, BankRule, BankTransaction
from ledgerax.bank.sample_formats import FORMATS
from ledgerax.bank.statement_files import EXTENSIONS
from ledgerax.books.models import VatPeriod
from ledgerax.books.posting import PostingError
from ledgerax.core import audit
from ledgerax.core.money import ZERO
from ledgerax.purchases.models import Bill, Expense
from ledgerax.receipts.models import Receipt
from ledgerax.sales.models import Invoice
from ledgerax.web.access import can_write, company_view, shell
from ledgerax.web.templatetags.ui import eur

#: Document kinds that can be linked, with their model.
KINDS = {
    "invoice": Invoice,
    "bill": Bill,
    "expense": Expense,
    "vat": VatPeriod,
}
#: What a suggestion may link to besides :data:`KINDS`.
SUGGESTED_KINDS = {
    **KINDS,
    "receipt": Receipt,
    "transfer": BankTransaction,
    "own_account": BankAccount,
}


def _back(request: HttpRequest, fallback: str, *args: object, stay: bool = False) -> HttpResponse:
    """Redirect to the safe ``next`` URL of a form, or to a fallback view.

    Args:
        request: The POST request.
        fallback: URL name to use when ``next`` is absent or unsafe.
        *args: Arguments for the fallback URL.
        stay: Use the form's ``stay`` URL if it has one: the bank line isn't
            done yet, so the reconciliation screen keeps it open.

    Returns:
        The redirect.
    """
    nxt = (stay and request.POST.get("stay", "")) or request.POST.get("next", "")
    if nxt and url_has_allowed_host_and_scheme(nxt, {request.get_host()}):
        return redirect(nxt)
    return redirect(fallback, *args)


def _transactions(request: HttpRequest) -> QuerySet[BankTransaction]:
    """Bank lines of the active company.

    Args:
        request: The current request.

    Returns:
        A queryset.
    """
    return BankTransaction.objects.filter(company=request.company)  # type: ignore[attr-defined]


def _accounts(request: HttpRequest) -> QuerySet[BankAccount]:
    """Bank accounts of the active company, creating the first one on first use.

    Args:
        request: The current request.

    Returns:
        A queryset.
    """
    services.default_bank_account(request.company)  # type: ignore[attr-defined]
    return BankAccount.objects.filter(company=request.company).select_related("ledger_account")  # type: ignore[attr-defined]


def _other_accounts(tx: BankTransaction) -> list[BankAccount]:
    """The company's other bank accounts, for booking a transfer.

    Args:
        tx: The bank line.

    Returns:
        The active accounts besides the line's own.
    """
    return list(
        BankAccount.objects.filter(company=tx.company_id, is_active=True).exclude(
            pk=tx.bank_account_id
        )
    )


def _panel(
    request: HttpRequest, tx: BankTransaction, proposal: services.Proposal | None
) -> dict[str, Any]:
    """Context of the "Match and link" panel for the opened bank line.

    Args:
        request: The current request.
        tx: The bank line.
        proposal: Its suggestions, if it is still open.

    Returns:
        Links, suggestions, the applying rule and the "book to an account" form.
    """
    docs = [reconcile.describe(s) for s in proposal.suggestions] if proposal else []
    transfer = any(d.suggestion.kind in {"transfer", "own_account"} for d in docs)
    return {
        "tx": tx,
        "remaining": tx.remaining,
        "best": docs[0] if docs else None,
        "others": docs[1:],
        "rule": proposal.rule if proposal else None,
        "own_accounts": [] if transfer else _other_accounts(tx),
        "ledger_form": LedgerLinkForm(
            company=request.company,  # type: ignore[attr-defined]
            exclude_pk=tx.bank_account.ledger_account_id,
            initial={"description": tx.description[:200]},
        ),
    }


@company_view("bank")
def transactions(request: HttpRequest) -> HttpResponse:
    """The reconciliation screen: bank lines on the left, the opened line on the right.

    Args:
        request: GET with the optional filters of
            :class:`~ledgerax.bank.reconcile.LineFilter` and ``page``.

    Returns:
        The reconciliation page.
    """
    _accounts(request)
    company = request.company  # type: ignore[attr-defined]
    chosen = reconcile.LineFilter.from_query(request.GET)
    cards = reconcile.account_cards(company)
    card = next((c for c in cards if c.account.pk == chosen.account), None)
    if card is None and len(cards) == 1:
        card = cards[0]
    lines = _transactions(request)
    if card is not None:
        lines = lines.filter(bank_account=card.account)
    upload_obj = None
    if chosen.upload:
        upload_obj = BankImport.objects.filter(company=company, pk=chosen.upload).first()
        lines = lines.filter(bank_import=upload_obj) if upload_obj else lines
    totals = reconcile.overview(company, lines)

    shown = chosen.narrow(
        lines.select_related(
            "bank_account__ledger_account", "bank_import", "company"
        ).prefetch_related(
            "matches__invoice",
            "matches__bill__contact",
            "matches__expense",
            "matches__vat_period",
            "matches__ledger_account",
            "matches__journal_entry",
            "matches__transfer_account",
        )
    )
    if chosen.status == "todo":
        shown = shown.exclude(status=BankTransaction.Status.MATCHED)
    elif chosen.status == "suggested":
        shown = shown.filter(pk__in=totals.suggested)
    elif chosen.status == "matched":
        shown = shown.filter(status=BankTransaction.Status.MATCHED)
    page = Paginator(shown, 25).get_page(request.GET.get("page"))
    rows = [(tx, totals.proposals.get(tx.pk)) for tx in page]

    on_page = [tx.pk for tx in page]
    current = next((tx for tx in page if tx.pk == chosen.line), None)
    if current is None and chosen.line:
        current = _transactions(request).filter(pk=chosen.line).first()
    if current is None and rows:
        current = rows[0][0]
    after = None  # the line to open once this one is done
    if current is not None and current.pk in on_page:
        i = on_page.index(current.pk)
        after = next(iter(on_page[i + 1 :] or on_page[:i][-1:]), None)
    panel = None
    if current is not None:
        proposal = totals.proposals.get(current.pk)
        if proposal is None and current.status != BankTransaction.Status.MATCHED:
            proposal = services.proposals(company, [current])[current.pk]
        panel = _panel(request, current, proposal)
    can_pick = can_write(request) and any(p.pick for _, p in rows if p)
    context = {
        "pickable": can_pick,
        "cards": cards,
        "card": card,
        "all_ledger": sum((c.ledger for c in cards), ZERO),
        "all_imported": sum((c.imported for c in cards), ZERO),
        "totals": totals,
        "tabs": [(key, label, totals.counts[key]) for key, label in reconcile.TABS],
        "chosen": chosen,
        "upload": upload_obj,
        "page": page,
        "rows": rows,
        "current": current,
        "after": after,
        "panel": panel,
        "check": reconcile.books_check(card.account, reconcile.balance_checks(company))
        if card
        else None,
        "transit": reconcile.in_transit(company),
        "pending": services.pending_count(company),
    }
    return shell(request, "bank/transactions.html", context, "bank")


@company_view("bank")
def transaction_detail(request: HttpRequest, pk: int) -> HttpResponse:
    """One bank line: its links, suggestions, and forms to link it by hand.

    Args:
        request: GET with optional ``kind`` and ``q`` for the document picker.
        pk: Bank line id.

    Returns:
        The bank line page.
    """
    tx = get_object_or_404(
        _transactions(request).select_related("bank_account__ledger_account", "company"), pk=pk
    )
    company = request.company  # type: ignore[attr-defined]
    kind = request.GET.get("kind", "invoice" if tx.amount > 0 else "bill")
    kind = kind if kind in KINDS else "invoice"
    q = request.GET.get("q", "")
    remaining = tx.remaining
    context = {
        "tx": tx,
        "matches": tx.matches.select_related(
            "invoice__contact",
            "bill__contact",
            "expense",
            "vat_period",
            "ledger_account",
            "journal_entry",
            "transfer_account",
            "other_side",
        ),
        "own_accounts": _other_accounts(tx),
        "remaining": remaining,
        "suggestions": services.suggestions(tx) if remaining else [],
        "kind": kind,
        "kinds": [
            ("invoice", "Invoices"),
            ("bill", "Bills"),
            ("expense", "Expenses"),
            ("vat", "VAT returns"),
        ],
        "q": q,
        "results": services.search_documents(company, kind, q) if remaining else [],
        "ledger_form": LedgerLinkForm(
            company=company,
            exclude_pk=tx.bank_account.ledger_account_id,
            initial={"description": tx.description[:200]},
        ),
    }
    return shell(request, "bank/transaction.html", context, "bank")


def _get_doc(request: HttpRequest, kind: str, pk: str) -> object:
    """Load a document of the active company for linking.

    Args:
        request: The current request.
        kind: Key of :data:`SUGGESTED_KINDS`.
        pk: Its id.

    Returns:
        The document.
    """
    model = SUGGESTED_KINDS[kind]
    return get_object_or_404(model.objects.filter(company=request.company), pk=pk)  # type: ignore[attr-defined]


def _amount(request: HttpRequest) -> Decimal | None:
    """Read an optional amount typed in a form.

    Args:
        request: The POST request.

    Returns:
        The amount, or None when left empty.

    Raises:
        services.BankError: If it isn't a number.
    """
    raw = request.POST.get("amount", "").strip().replace(",", ".")
    if not raw:
        return None
    try:
        return Decimal(raw)
    except InvalidOperation as exc:
        raise services.BankError("Enter the amount as a number.") from exc


@company_view("bank")
@require_POST
def link(request: HttpRequest, pk: int) -> HttpResponse:
    """Link a bank line to a document picked by hand.

    Args:
        request: POST with ``kind``, ``doc`` (id), optional ``amount`` and ``next``.
        pk: Bank line id.

    Returns:
        A redirect back.
    """
    tx = get_object_or_404(_transactions(request), pk=pk)
    kind = request.POST.get("kind", "")
    if kind not in SUGGESTED_KINDS:
        messages.error(request, "Pick what this bank line pays.")
        return _back(request, "bank:transaction", pk)
    doc = _get_doc(request, kind, request.POST.get("doc", ""))
    user = request.user
    try:
        amount = _amount(request)
        if amount is not None:
            # People type positive numbers; the document decides the direction.
            open_amount = {
                "invoice": services.invoice_open_amount,
                "bill": services.bill_open_amount,
                "vat": services.vat_open_amount,
            }.get(kind, lambda d: tx.amount)(doc)  # type: ignore[operator]
            amount = abs(amount) if open_amount > 0 else -abs(amount)
        if kind == "invoice":
            m = services.link_invoice(tx, doc, amount, user)  # type: ignore[arg-type]
        elif kind == "bill":
            m = services.link_bill(tx, doc, amount, user)  # type: ignore[arg-type]
        elif kind == "expense":
            m = services.link_expense(tx, doc, user)  # type: ignore[arg-type]
        elif kind == "receipt":
            m = services.link_receipt(tx, doc, user)[-1]  # type: ignore[arg-type]
        elif kind == "transfer":
            m = services.link_transfer(tx, doc.bank_account, doc, user=user)  # type: ignore[attr-defined,arg-type]
        elif kind == "own_account":
            m = services.link_transfer(tx, doc, user=user)  # type: ignore[arg-type]
        else:
            m = services.link_vat(tx, doc, amount, user)  # type: ignore[arg-type]
    except (services.BankError, PostingError) as exc:
        messages.error(request, str(exc))
        return _back(request, "bank:transaction", pk, stay=True)
    messages.success(request, f"Linked to {m.target_label}.")
    tx.refresh_from_db()
    return _back(request, "bank:transaction", pk, stay=bool(tx.remaining))


@company_view("bank")
@require_POST
def link_ledger(request: HttpRequest, pk: int) -> HttpResponse:
    """Book a bank line to a ledger account, optionally saving a bank rule.

    Args:
        request: POST with the :class:`LedgerLinkForm` fields and optional ``next``.
        pk: Bank line id.

    Returns:
        A redirect back.
    """
    tx = get_object_or_404(_transactions(request).select_related("bank_account"), pk=pk)
    company = request.company  # type: ignore[attr-defined]
    form = LedgerLinkForm(
        request.POST, company=company, exclude_pk=tx.bank_account.ledger_account_id
    )
    if not form.is_valid():
        messages.error(request, "Pick an account to book to.")
        return _back(request, "bank:transaction", pk, stay=True)
    data = form.cleaned_data
    try:
        m = services.link_ledger(
            tx,
            data["ledger_account"],
            data["amount"],
            data["description"],
            request.user,  # type: ignore[arg-type]
        )
    except (services.BankError, PostingError) as exc:
        messages.error(request, str(exc))
        return _back(request, "bank:transaction", pk, stay=True)
    if m.transfer_account is not None:
        messages.success(
            request,
            f"Booked as a {m.target_label}. It is complete once that account's line is linked too.",
        )
    else:
        messages.success(request, f"Booked to {data['ledger_account']}.")
    text = (tx.counterparty_name or tx.description).strip()[:100]
    if data["make_rule"] and text:
        BankRule.objects.create(
            account_id=company.account_id,
            company=company,
            name=text[:100],
            match_text=text,
            direction=BankRule.Direction.IN if tx.amount > 0 else BankRule.Direction.OUT,
            ledger_account=data["ledger_account"],
        )
        messages.info(
            request,
            f"Rule saved: lines with “{text}” go to {data['ledger_account']} on auto-match.",
        )
    tx.refresh_from_db()
    return _back(request, "bank:transaction", pk, stay=bool(tx.remaining))


@company_view("bank")
@require_POST
def unlink(request: HttpRequest, pk: int) -> HttpResponse:
    """Remove a link and reverse its posting.

    Args:
        request: POST with optional ``next``.
        pk: Link id.

    Returns:
        A redirect back.
    """
    match = get_object_or_404(BankMatch.objects.filter(transaction__company=request.company), pk=pk)  # type: ignore[attr-defined]
    tx_pk = match.transaction_id
    try:
        services.unlink(match, request.user)  # type: ignore[arg-type]
    except PostingError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "Link removed and its posting reversed.")
    return _back(request, "bank:transaction", tx_pk)


@company_view("bank")
@require_POST
def match_all(request: HttpRequest) -> HttpResponse:
    """The Run auto-match button: link unlinked bank lines that have one certain match.

    Args:
        request: POST.

    Returns:
        A redirect to the bank lines.
    """
    result = services.auto_match(request.company, request.user)  # type: ignore[attr-defined,arg-type]
    if result.linked:
        messages.success(
            request,
            f"Matched {len(result.linked)} bank line{'s' if len(result.linked) != 1 else ''}. "
            f"{result.skipped} need{'s' if result.skipped == 1 else ''} a look.",
        )
    else:
        messages.info(request, "No certain matches found. Open a line to link it by hand.")
    return redirect("bank:transactions")


@company_view("bank")
@require_POST
def confirm_selected(request: HttpRequest) -> HttpResponse:
    """Confirm the suggestions ticked in the list.

    Args:
        request: POST with ``pick`` values ``<line>:<kind>:<id>`` and ``next``.

    Returns:
        A redirect back to the list.
    """
    picks = []
    for raw in request.POST.getlist("pick")[:200]:
        line, _, rest = raw.partition(":")
        kind, _, pk = rest.partition(":")
        if line.isdecimal() and pk.isdecimal():
            picks.append((int(line), kind, int(pk)))
    if not picks:
        messages.info(request, "Tick the lines you want to confirm first.")
        return _back(request, "bank:transactions")
    result = services.confirm_many(request.company, picks, request.user)  # type: ignore[attr-defined,arg-type]
    n = len(result.linked)
    if n:
        messages.success(request, f"Confirmed {n} match{'es' if n != 1 else ''}.")
    if result.skipped:
        messages.warning(
            request,
            f"{result.skipped} line{'s' if result.skipped != 1 else ''} skipped, because the "
            "suggestion changed since you opened the list. Look at them again.",
        )
    return _back(request, "bank:transactions")


@company_view("bank")
@require_POST
def match_document(request: HttpRequest, kind: str, pk: int) -> HttpResponse:
    """The Find bank payment button on a document page.

    Args:
        request: POST with ``next``.
        kind: ``invoice``, ``bill``, ``expense`` or ``vat``.
        pk: Document id.

    Returns:
        A redirect back to the document.
    """
    if kind not in KINDS:
        return redirect("bank:transactions")
    doc = _get_doc(request, kind, str(pk))
    try:
        m = services.match_document(doc, request.user)  # type: ignore[arg-type]
    except (services.BankError, PostingError) as exc:
        messages.error(request, str(exc))
    else:
        if m is None:
            messages.info(
                request, "No single bank line fits for certain. Pick one from the list below."
            )
        else:
            messages.success(
                request, f"Matched with the bank line of {m.transaction.date:%d-%m-%Y}."
            )
    return _back(request, "bank:transactions")


@company_view("bank")
def upload(request: HttpRequest) -> HttpResponse:
    """Upload a statement, and list earlier uploads.

    Args:
        request: GET, or POST with the :class:`UploadForm` fields; the
            "Upload and auto-match" button adds ``match``.

    Returns:
        The upload page, or a redirect to the bank lines.
    """
    company = request.company  # type: ignore[attr-defined]
    _accounts(request)
    form = UploadForm(request.POST or None, request.FILES or None, company=company)
    if request.method == "POST" and form.is_valid():
        f = form.cleaned_data["file"]
        try:
            result = services.import_statement(
                form.cleaned_data["bank_account"],
                f.read(),
                f.name,
                request.user,  # type: ignore[arg-type]
            )
        except (StatementError, services.BankError) as exc:
            form.add_error("file", str(exc))
        else:
            done = f"Imported {result.new} new line{'s' if result.new != 1 else ''}" + (
                f"; {result.duplicates} were already there." if result.duplicates else "."
            )
            if "match" in request.POST and result.new:
                matched = services.auto_match(
                    company,
                    request.user,  # type: ignore[arg-type]
                    upload=result.bank_import,
                )
                n = result.new - matched.skipped
                done += f" {n} matched, {matched.skipped} left to match."
            messages.success(request, done)
            if result.gap:
                messages.warning(
                    request,
                    f"The lines in {f.name} don't add up to its closing balance: "
                    f"{eur(result.gap)} is missing. Download the statement again.",
                )
            check = reconcile.balance_checks(company).get(result.bank_import.pk)
            if check is not None and check.gap and not result.gap:
                messages.warning(
                    request,
                    f"Lines for {eur(check.gap)} are missing between the previous statement and "
                    "this one. Upload the period in between.",
                )
            account = result.bank_import.bank_account_id
            return redirect(f"{reverse('bank:transactions')}?account={account}")
    uploads = list(reconcile.upload_history(company))
    checks, files = reconcile.balance_checks(company), reconcile.upload_files(uploads)
    ctx = {
        "form": form,
        "uploads": uploads,
        "rows": [(u, checks.get(u.pk), files.get(u.pk)) for u in uploads],
        "accept": ",".join(EXTENSIONS),
        "cards": reconcile.account_cards(company),
        "samples_enabled": samples_enabled(),
        "sample_banks": samples.BANKS,
    }
    return shell(request, "bank/upload.html", ctx, "bank")


def samples_enabled() -> bool:
    """Tell whether sample statements may be downloaded here (demo tools on, never production).

    Returns:
        True on development and staging.
    """
    return bool(settings.LEDGERAX_DEMO_TOOLS_ENABLED) and settings.LEDGERAX_ENV != "prod"


def _sample_account(request: HttpRequest) -> BankAccount | None:
    """The bank account chosen for a sample download, if any.

    Args:
        request: GET with an optional ``account`` id.

    Returns:
        The account, or None.
    """
    pk = request.GET.get("account", "")
    if not pk.isdigit():
        return None
    return BankAccount.objects.filter(company=request.company, pk=int(pk)).first()  # type: ignore[attr-defined]


@company_view("bank")
def sample_csv(request: HttpRequest, bank: str) -> HttpResponse:
    """Download a sample statement in one bank's layout that pays the company's open items.

    Args:
        request: GET with an optional ``account`` id (its IBAN goes into the
            file) and ``format`` (``csv``, ``camt`` or ``mt940``).
        bank: Bank key from :data:`ledgerax.bank.samples.BANKS`.

    Returns:
        The file.

    Raises:
        Http404: If sample files are off here or the bank is unknown.
    """
    if not samples_enabled() or bank not in samples.BANKS:
        raise Http404
    company = request.company  # type: ignore[attr-defined]
    account = _sample_account(request)
    chosen = request.GET.get("format", "")
    if chosen in FORMATS:
        data, name = samples.sample_standard_file(company, bank, chosen, account)
        response = HttpResponse(data, content_type="application/octet-stream")
    else:
        data, name = samples.sample_file(company, bank, account), samples.file_name(bank, company)
        response = HttpResponse(data, content_type="text/csv")
    response["Content-Disposition"] = f'attachment; filename="{name}"'
    return response


@company_view("bank")
def sample_zip(request: HttpRequest) -> HttpResponse:
    """Download all five sample statements as one zip file.

    Args:
        request: GET with an optional ``account`` id.

    Returns:
        A zip file.

    Raises:
        Http404: If sample files are off here.
    """
    if not samples_enabled():
        raise Http404
    company = request.company  # type: ignore[attr-defined]
    data = samples.sample_zip(company, _sample_account(request))
    name = samples.file_name("all", company).replace(".csv", ".zip")
    response = HttpResponse(data, content_type="application/zip")
    response["Content-Disposition"] = f'attachment; filename="{name}"'
    return response


@company_view("bank")
@require_POST
def upload_delete(request: HttpRequest, pk: int) -> HttpResponse:
    """Remove an upload and its lines (only while none of them is linked).

    Args:
        request: POST.
        pk: Upload id.

    Returns:
        A redirect to the upload page.
    """
    upload_obj = get_object_or_404(BankImport.objects.filter(company=request.company), pk=pk)  # type: ignore[attr-defined]
    try:
        n = services.delete_import(upload_obj, request.user)  # type: ignore[arg-type]
    except services.BankError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"Removed the upload and its {n} lines.")
    return redirect("bank:upload")


@company_view("bank")
def upload_balance(request: HttpRequest, pk: int) -> HttpResponse:
    """Type the closing balance of an upload whose file didn't have one.

    Args:
        request: GET, or POST with the :class:`ClosingBalanceForm` fields.
        pk: Upload id.

    Returns:
        The form, or a redirect to the upload page.
    """
    upload_obj = get_object_or_404(BankImport.objects.filter(company=request.company), pk=pk)  # type: ignore[attr-defined]
    last = upload_obj.transactions.order_by("-date").values_list("date", flat=True).first()  # type: ignore[attr-defined]
    form = ClosingBalanceForm(
        request.POST or None,
        instance=upload_obj,
        initial={} if upload_obj.closing_date else {"closing_date": last},
    )
    if request.method == "POST" and form.is_valid():
        form.save()
        audit.record(
            "bank.closing_balance",
            obj=upload_obj,
            summary=f"Closing balance of {upload_obj} set to {upload_obj.closing_balance}",
        )
        messages.success(request, "Closing balance saved.")
        return redirect("bank:upload")
    ctx = {"form": form, "upload": upload_obj}
    return shell(request, "bank/balance_form.html", ctx, "bank")


@company_view("bank")
def template_csv(request: HttpRequest) -> HttpResponse:
    """Download the Ledgerax CSV template with two example lines.

    Args:
        request: GET.

    Returns:
        A CSV file.
    """
    rows = [
        ",".join(TEMPLATE_HEADER),
        "2026-11-20,1149.50,Klant B.V.,NL20RABO0123456789,Invoice 2026-0001,",
        "2026-11-21,-12.95,ING Bank,,Bank charges,",
    ]
    response = HttpResponse("\n".join(rows) + "\n", content_type="text/csv")
    response["Content-Disposition"] = 'attachment; filename="ledgerax-bank-template.csv"'
    return response


@company_view("bank")
def accounts(request: HttpRequest) -> HttpResponse:
    """List the company's bank accounts.

    Args:
        request: GET.

    Returns:
        The bank accounts page.
    """
    _accounts(request)
    cards = reconcile.account_cards(request.company)  # type: ignore[attr-defined]
    ctx = {"cards": cards, "transit": reconcile.in_transit(request.company)}  # type: ignore[attr-defined]
    return shell(request, "bank/accounts.html", ctx, "bank")


def _account_form(request: HttpRequest, account: BankAccount | None) -> HttpResponse:
    """Shared create/edit screen for a bank account.

    Args:
        request: GET or POST.
        account: The account to edit, or None.

    Returns:
        The form, or a redirect to the list.
    """
    company = request.company  # type: ignore[attr-defined]
    form = BankAccountForm(request.POST or None, instance=account, company=company)
    if request.method == "POST" and form.is_valid():
        obj = form.save(commit=False)
        if account is None:
            obj.company = company
            obj.account_id = company.account_id
        obj.save()
        messages.success(request, f"Bank account {obj} saved.")
        return redirect("bank:accounts")
    return shell(request, "bank/account_form.html", {"form": form, "account": account}, "bank")


@company_view("bank")
def account_create(request: HttpRequest) -> HttpResponse:
    """Add a bank account.

    Args:
        request: GET or POST.

    Returns:
        The form, or a redirect.
    """
    return _account_form(request, None)


@company_view("bank")
def account_edit(request: HttpRequest, pk: int) -> HttpResponse:
    """Edit a bank account.

    Args:
        request: GET or POST.
        pk: Bank account id.

    Returns:
        The form, or a redirect.
    """
    return _account_form(request, get_object_or_404(_accounts(request), pk=pk))


def _rules(request: HttpRequest) -> QuerySet[BankRule]:
    """Bank rules of the active company.

    Args:
        request: The current request.

    Returns:
        A queryset.
    """
    return BankRule.objects.filter(company=request.company).select_related("ledger_account")  # type: ignore[attr-defined]


@company_view("bank")
def rules(request: HttpRequest) -> HttpResponse:
    """List the bank rules used by auto-match.

    Args:
        request: GET.

    Returns:
        The rules page.
    """
    return shell(request, "bank/rules.html", {"rules": _rules(request)}, "bank")


def _rule_form(request: HttpRequest, rule: BankRule | None) -> HttpResponse:
    """Shared create/edit screen for a bank rule.

    Args:
        request: GET or POST.
        rule: The rule to edit, or None.

    Returns:
        The form, or a redirect to the list.
    """
    company = request.company  # type: ignore[attr-defined]
    form = BankRuleForm(request.POST or None, instance=rule, company=company)
    if request.method == "POST" and form.is_valid():
        obj = form.save(commit=False)
        if rule is None:
            obj.company = company
            obj.account_id = company.account_id
        obj.save()
        messages.success(request, f"Rule {obj} saved.")
        return redirect("bank:rules")
    return shell(request, "bank/rule_form.html", {"form": form, "rule": rule}, "bank")


@company_view("bank")
def rule_create(request: HttpRequest) -> HttpResponse:
    """Add a bank rule.

    Args:
        request: GET or POST.

    Returns:
        The form, or a redirect.
    """
    return _rule_form(request, None)


@company_view("bank")
def rule_edit(request: HttpRequest, pk: int) -> HttpResponse:
    """Edit a bank rule.

    Args:
        request: GET or POST.
        pk: Rule id.

    Returns:
        The form, or a redirect.
    """
    return _rule_form(request, get_object_or_404(_rules(request), pk=pk))


@company_view("bank")
@require_POST
def rule_delete(request: HttpRequest, pk: int) -> HttpResponse:
    """Delete a bank rule (links it made stay).

    Args:
        request: POST.
        pk: Rule id.

    Returns:
        A redirect to the list.
    """
    rule = get_object_or_404(_rules(request), pk=pk)
    rule.delete()
    messages.success(request, f"Rule {rule} deleted.")
    return redirect("bank:rules")
