"""Which records accept attachments, and the rules for each.

Every screen that shows an attachments card is listed here. A record is
*final* once it is in the books (an approved bill, a finalised invoice, a
booked pay run, a closed year): from then on its attachments are proof for
the tax authorities and can only be removed within a short grace period
after upload (see :mod:`ledgerax.attachments.services`).
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from django.db.models import Model
from django.urls import reverse

from ledgerax.payroll import doc_types
from ledgerax.vatschemes.periods import quarter_of


def _never(obj: Any) -> bool:
    """Records that never become final (contacts, employees, the company).

    Args:
        obj: The record.

    Returns:
        Always False.
    """
    return False


def _always(obj: Any) -> bool:
    """Records that are final as soon as they exist (posted expenses, bank lines).

    Args:
        obj: The record.

    Returns:
        Always True.
    """
    return True


def _own_company(obj: Any) -> tuple[int, ...]:
    """Companies that may see a record with a ``company`` field: that company.

    Args:
        obj: The record.

    Returns:
        The company id.
    """
    return (obj.company_id,)


def _contact_kind(contact: Any) -> str:
    """Call a contact by its role: customer, supplier or both.

    Args:
        contact: A :class:`~ledgerax.crm.models.Contact`.

    Returns:
        "Customer", "Supplier" or "Customer and supplier".
    """
    if contact.is_customer and contact.is_supplier:
        return "Customer and supplier"
    return "Supplier" if contact.is_supplier else "Customer"


@dataclass(frozen=True)
class Target:
    """A kind of record that accepts attachments.

    Attributes:
        label: ``app_label.modelname``, as in the attachment URLs.
        title: What the record is called on screen, e.g. "Bill".
        url: Link to the record's page.
        is_final: Whether the record is booked, which locks its attachments.
        companies: Ids of the companies whose users may see the record.
        owner: The company that owns the record (stored on the attachment).
        payroll: Only users who may see salaries may open these attachments.
        hint: What to attach, shown under the upload button.
        describe: What this particular record is called, when that depends on
            the record (a contact is a customer, a supplier or both).
        group_wide: The record is a company itself: its files may be opened
            and added from any company the user can see (the group overview),
            not only while it is the active company.
        categories: Document types a file of this record can have, as
            ``(code, label)`` pairs; empty when the record has no types.
        keep_until: Extra retention on top of the general 7 years, given the
            record and the document type (an employee's ID copy is kept until
            5 years after the employment ends). None for the general rule.
    """

    label: str
    title: str
    url: Callable[[Any], str]
    is_final: Callable[[Any], bool] = _never
    companies: Callable[[Any], tuple[int, ...]] = _own_company
    owner: Callable[[Any], int] = field(default=lambda obj: obj.company_id)
    payroll: bool = False
    hint: str = "PDF, scan or photo."
    describe: Callable[[Any], str] | None = None
    group_wide: bool = False
    categories: tuple[tuple[str, str], ...] = ()
    keep_until: Callable[[Any, str], dt.date | None] | None = None

    def kind(self, obj: Any) -> str:
        """Name of the kind of record, as shown next to its files.

        Args:
            obj: The record.

        Returns:
            E.g. "Bill", or "Customer" / "Supplier" for a contact.
        """
        return self.describe(obj) if self.describe else self.title


TARGETS: dict[str, Target] = {
    t.label: t
    for t in (
        Target(
            "tenancy.company",
            "Company",
            lambda c: reverse("web:company"),
            companies=lambda c: (c.pk,),
            owner=lambda c: c.pk,
            hint="Deeds, KvK extract, articles, insurance policies, UBO proof.",
            group_wide=True,
        ),
        Target(
            "crm.contact",
            "Customer or supplier",
            lambda c: reverse("crm:detail", args=[c.pk]),
            hint="Contracts, framework agreements, KvK extract, ID check.",
            describe=_contact_kind,
        ),
        Target(
            "corporate.shareholder",
            "Shareholder",
            lambda s: reverse("corporate:shareholder_edit", args=[s.pk]),
            hint="Share register extract, transfer deed, ID.",
        ),
        Target(
            "payroll.employee",
            "Employee",
            lambda e: reverse("payroll:employee", args=[e.pk]),
            payroll=True,
            hint="Copy of ID (required), signed contract, loonheffingen form.",
            categories=doc_types.ALL_CHOICES,
            keep_until=doc_types.keep_until,
        ),
        Target(
            "purchases.bill",
            "Bill",
            lambda b: reverse("purchases:bill_detail", args=[b.pk]),
            is_final=lambda b: not b.is_draft,
            hint="The supplier's invoice: PDF, e-invoice (XML) or scan.",
        ),
        Target(
            "purchases.expense",
            "Expense",
            lambda e: reverse("purchases:expense_detail", args=[e.pk]),
            is_final=_always,
            hint="The receipt: photo, scan or PDF.",
        ),
        Target(
            "receipts.receipt",
            "Receipt",
            lambda r: reverse("receipts:review", args=[r.pk]),
            is_final=lambda r: r.status == "booked",
            hint="A photo, PDF or e-invoice in the receipt inbox.",
        ),
        Target(
            "quotes.quote",
            "Quote",
            lambda q: reverse("quotes:detail", args=[q.pk]),
            is_final=lambda q: q.status == "accepted",
            hint="Specification, planning, or the signed quote or e-mail.",
        ),
        Target(
            "sales.invoice",
            "Invoice",
            lambda i: reverse("sales:detail", args=[i.pk]),
            is_final=lambda i: not i.is_draft,
            hint="Purchase order, signed timesheet, proof of delivery.",
        ),
        Target(
            "bank.banktransaction",
            "Bank line",
            lambda t: reverse("bank:transaction", args=[t.pk]),
            is_final=_always,
            hint="Payment proof, bank advice, loan statement.",
        ),
        Target(
            "bank.bankimport",
            "Bank statement",
            lambda i: f"{reverse('bank:transactions')}?status=all&upload={i.pk}",
            is_final=_always,
            hint="The statement file as downloaded from the bank.",
        ),
        Target(
            "books.journalentry",
            "Journal entry",
            lambda e: reverse("books:entry", args=[e.pk]),
            is_final=_always,
            hint="The source document behind this booking.",
        ),
        Target(
            "books.vatperiod",
            "VAT return",
            lambda p: reverse("books:vat_period", args=[p.year, p.quarter]),
            is_final=lambda p: p.is_final,
            hint="Filing confirmation, assessment, payment proof.",
        ),
        Target(
            "vatschemes.icpfiling",
            "ICP listing",
            lambda f: reverse("vatschemes:icp_quarter", args=quarter_of(f.start)),
            is_final=_always,
            hint="The receipt from Mijn Belastingdienst Zakelijk.",
        ),
        Target(
            "vatschemes.ossfiling",
            "OSS return",
            lambda f: reverse("vatschemes:oss_return", args=quarter_of(f.start)),
            is_final=_always,
            hint="The receipt from Mijn Belastingdienst Zakelijk, payment proof.",
        ),
        Target(
            "books.fiscalyear",
            "Financial year",
            lambda y: reverse("books:year", args=[y.year]),
            is_final=lambda y: y.is_closed,
            hint="Signed annual accounts, adoption resolution, KvK filing receipt.",
        ),
        Target(
            "corporate.vpbestimate",
            "Corporate tax year",
            lambda v: reverse("corporate:vpb_year", args=[v.year]),
            is_final=lambda v: v.provision_entry_id is not None,
            hint="Vpb return, (provisional) assessments, payment proof.",
        ),
        Target(
            "corporate.dividend",
            "Dividend",
            lambda d: reverse("corporate:dividend", args=[d.pk]),
            is_final=lambda d: d.is_booked,
            hint="Signed resolution, distribution test, dividend tax return.",
        ),
        Target(
            "assettax.property",
            "Property",
            lambda p: reverse("assettax:property", args=[p.pk]),
            hint="Deed of transfer, rental agreement, WOZ decisions.",
        ),
        Target(
            "assettax.propertyassessment",
            "OZB assessment",
            lambda a: reverse("assettax:assessment", args=[a.pk]),
            companies=lambda a: (a.estate.company_id,),
            owner=lambda a: a.estate.company_id,
            is_final=lambda a: a.bill is not None and not a.bill.is_draft,
            hint="The municipal assessment and WOZ decision, objection letter, decision.",
        ),
        Target(
            "assettax.vehicle",
            "Vehicle",
            lambda v: reverse("assettax:vehicle", args=[v.pk]),
            hint="Registration card, purchase or lease contract, road tax bills.",
        ),
        Target(
            "compliance.compliancetask",
            "Compliance task",
            lambda t: reverse("compliance:task", args=[t.pk]),
            is_final=lambda t: t.status == "done",
            hint="Proof it was done: filing receipt, policy, confirmation.",
        ),
        Target(
            "payroll.payrun",
            "Pay run",
            lambda r: reverse("payroll:run", args=[r.year, r.month]),
            is_final=lambda r: r.is_booked,
            payroll=True,
            hint="Wage tax filing receipt, payment proof.",
        ),
        Target(
            "payroll.salarycheck",
            "Customary salary check",
            lambda c: reverse("payroll:salary_check", args=[c.year, c.employee_id]),
            companies=lambda c: (c.employee.company_id,),
            owner=lambda c: c.employee.company_id,
            payroll=True,
            hint="Comparable vacancies, benchmark reports, signed resolution.",
        ),
        Target(
            "payroll.managementagreement",
            "Management agreement",
            lambda a: reverse("payroll:agreement", args=[a.pk]),
            companies=lambda a: (a.company_id, a.client_id),
            payroll=True,
            hint="The signed agreement and its annexes.",
        ),
    )
}


def label_of(obj: Model) -> str:
    """Return the registry label of a record.

    Args:
        obj: A model instance.

    Returns:
        ``app_label.modelname``.
    """
    return obj._meta.label_lower


def target_for(obj: Model) -> Target | None:
    """Look up the rules for a record.

    Args:
        obj: A model instance.

    Returns:
        Its :class:`Target`, or None if it does not take attachments.
    """
    return TARGETS.get(label_of(obj))
