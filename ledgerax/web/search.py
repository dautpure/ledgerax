"""Search across the active company: bank lines, invoices, quotes, bills, expenses, and help pages.

The search box in the top bar leads here. A number is also looked up as an
amount, so ``1.149,50`` finds the invoice, the bank line and the bill of that
amount. Only records of the active company are searched, and sales documents
only when the company has the sales module.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from decimal import Decimal

from django.db.models import Model, Q, QuerySet
from django.http import HttpRequest, HttpResponse
from django.urls import reverse
from django.utils.http import urlencode

from ledgerax.bank.models import BankTransaction
from ledgerax.bank.reconcile import typed_amount
from ledgerax.helpcenter.content import library
from ledgerax.purchases.models import Bill, Expense
from ledgerax.quotes.models import Quote
from ledgerax.sales.models import Invoice
from ledgerax.tenancy.models import Company
from ledgerax.web.access import company_view, shell

#: Results shown per group.
LIMIT = 10


@dataclass(frozen=True)
class Hit:
    """One record found.

    Attributes:
        url: Its page.
        title: Number and name.
        note: Second line, such as the description.
        date: Its date.
        amount: Its amount.
        status: Status shown as a badge.
    """

    url: str
    title: str
    note: str
    date: dt.date
    amount: Decimal
    status: str


@dataclass(frozen=True)
class Group:
    """Results of one kind.

    Attributes:
        title: Heading, e.g. "Bank lines".
        hits: The newest :data:`LIMIT` results.
        count: How many there are in all.
        more_url: Page that lists them all, if it can be filtered by the query.
    """

    title: str
    hits: list[Hit]
    count: int
    more_url: str = ""


def _where(q: str, texts: tuple[str, ...], amounts: tuple[str, ...]) -> Q:
    """Condition for a text in any of the fields, or an amount.

    Args:
        q: What the user typed.
        texts: Text fields to look in.
        amounts: Amount fields; the sign doesn't matter.

    Returns:
        The condition.
    """
    found = Q()
    for name in texts:
        found |= Q(**{f"{name}__icontains": q})
    amount = typed_amount(q)
    if amount is not None:
        for name in amounts:
            found |= Q(**{f"{name}__in": [amount, -amount]})
    return found


def _group[M: Model](title: str, rows: QuerySet[M], hits: list[Hit], more_url: str = "") -> Group:
    """Build a group, counting only when there are more results than shown.

    Args:
        title: Heading.
        rows: All results.
        hits: The first :data:`LIMIT` of them.
        more_url: Page that lists them all.

    Returns:
        The group.
    """
    return Group(title, hits, rows.count() if len(hits) == LIMIT else len(hits), more_url)


def search(company: Company, q: str, *, sales: bool = True) -> list[Group]:
    """Find records of a company.

    Args:
        company: The company to search.
        q: Name, number, reference, description or amount.
        sales: Whether to search invoices, credit notes and quotes.

    Returns:
        The groups that have results.
    """
    q = q.strip()
    if not q:
        return []
    groups = []
    lines = BankTransaction.objects.filter(
        _where(q, ("counterparty_name", "description", "reference"), ("amount",)), company=company
    ).select_related("bank_account")
    groups.append(
        _group(
            "Bank lines",
            lines,
            [
                Hit(
                    reverse("bank:transaction", args=[tx.pk]),
                    tx.counterparty_name or "Bank line",
                    tx.description or str(tx.bank_account),
                    tx.date,
                    tx.amount,
                    tx.get_status_display(),
                )
                for tx in lines[:LIMIT]
            ],
            f"{reverse('bank:transactions')}?{urlencode({'status': 'all', 'q': q})}",
        )
    )
    if sales:
        invoices = (
            Invoice.objects.filter(
                _where(q, ("number", "reference", "contact__name"), ("total", "subtotal")),
                company=company,
            )
            .select_related("contact")
            .order_by("-issue_date", "-id")
        )
        groups.append(
            _group(
                "Invoices and credit notes",
                invoices,
                [
                    Hit(
                        reverse("sales:detail", args=[inv.pk]),
                        f"{inv} · {inv.contact.name}",
                        inv.reference,
                        inv.issue_date,
                        inv.signed_total,
                        inv.display_status,
                    )
                    for inv in invoices[:LIMIT]
                ],
            )
        )
        quotes = Quote.objects.filter(
            _where(q, ("number", "title", "reference", "contact__name"), ("total", "subtotal")),
            company=company,
        ).select_related("contact")
        groups.append(
            _group(
                "Quotes",
                quotes,
                [
                    Hit(
                        reverse("quotes:detail", args=[quote.pk]),
                        f"{quote.number or 'Draft quote'} · {quote.contact.name}",
                        quote.title,
                        quote.issue_date,
                        quote.total,
                        quote.display_status,
                    )
                    for quote in quotes[:LIMIT]
                ],
                f"{reverse('quotes:list')}?{urlencode({'q': q})}",
            )
        )
    bills = (
        Bill.objects.filter(
            _where(q, ("supplier_reference", "contact__name"), ("total", "subtotal")),
            company=company,
        )
        .select_related("contact")
        .order_by("-bill_date", "-id")
    )
    groups.append(
        _group(
            "Bills",
            bills,
            [
                Hit(
                    reverse("purchases:bill_detail", args=[bill.pk]),
                    f"{bill.supplier_reference} · {bill.contact.name}",
                    "",
                    bill.bill_date,
                    bill.total,
                    bill.get_status_display(),
                )
                for bill in bills[:LIMIT]
            ],
        )
    )
    expenses = Expense.objects.filter(
        _where(q, ("merchant", "description"), ("gross_amount",)), company=company
    ).order_by("-date", "-id")
    groups.append(
        _group(
            "Expenses",
            expenses,
            [
                Hit(
                    reverse("purchases:expense_detail", args=[exp.pk]),
                    exp.merchant,
                    exp.description,
                    exp.date,
                    exp.gross_amount,
                    "Void" if exp.is_void else "",
                )
                for exp in expenses[:LIMIT]
            ],
        )
    )
    return [g for g in groups if g.hits]


@company_view("")
def search_page(request: HttpRequest) -> HttpResponse:
    """Show what the top bar's search box found.

    Args:
        request: GET with ``q``.

    Returns:
        The results page.
    """
    q = request.GET.get("q", "").strip()[:100]
    company = request.company  # type: ignore[attr-defined]
    sales = request.tenant.modules.has("sales")  # type: ignore[attr-defined]
    context = {
        "query": q,
        "groups": search(company, q, sales=sales),
        "help_hits": library().search(q)[:5] if q else [],
        "sales": sales,
    }
    return shell(request, "web/search.html", context, "")
