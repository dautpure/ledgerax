"""Export a financial year as an XML Auditfile Financieel (XAF 4.0).

The audit file is the Dutch exchange format for a complete set of books: the
chart of accounts, customers and suppliers, the opening balance and every
posting of one year. Accountants import it in their own software and the
Belastingdienst asks for it in a tax audit. From 1 January 2027 the
Belastingdienst accepts only version 4.0, for every financial year, so older
versions are not offered. The schema (package 4.0.3) is kept next to the tests.

Three choices the format leaves to the software:

* **Opening balance.** One line per balance sheet account. While earlier
  years are still open in Ledgerax their profit sits on the revenue and cost
  accounts; it is added to the equity account it will be closed to, so the
  opening balance always balances.
* **Year-end closing entry.** It empties the revenue and cost accounts, so a
  reader would see no profit. It is left out unless asked for, and then goes
  in its own journal in period 13.
* **VAT.** The ledger books VAT on separate lines. The file reports it with
  the turnover or cost line it belongs to, shared out over the lines of an
  entry so that it adds up to exactly the booked VAT.
"""

from __future__ import annotations

import datetime as dt
import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal

from django.conf import settings
from django.db.models import Q, QuerySet, Sum
from django.db.models.functions import Coalesce

from ledgerax.books.models import FiscalYear, JournalEntry, JournalLine, LedgerAccount, TaxRate
from ledgerax.books.vat import RULES, VARIABLE_RATE_CODES, VatCode, vat_account_key
from ledgerax.books.year_end import add_months, equity_target
from ledgerax.core.money import ZERO, money
from ledgerax.crm.models import Contact
from ledgerax.tenancy.models import Company

NAMESPACE = (
    "http://www.odb.belastingdienst.nl/Belastingdienst/BCPP/1.1/structures/XmlauditfileXAF_4.0"
)
VERSION = "4.0"
#: Period number of the year-end closing entry, after the twelve months.
CLOSING_PERIOD = 13

S = JournalEntry.Source
#: Journals in the file: ``(id, description, XAF journal type, sources)``.
JOURNALS: tuple[tuple[str, str, str, frozenset[str]], ...] = (
    ("SALES", "Sales (verkoopboek)", "S", frozenset({S.INVOICE, S.CREDIT_NOTE})),
    ("PURCHASES", "Purchases (inkoopboek)", "P", frozenset({S.BILL, S.EXPENSE})),
    ("BANK", "Bank and payments (bankboek)", "B", frozenset({S.BANK, S.PAYMENT})),
    ("PAYROLL", "Payroll (salarisjournaal)", "Y", frozenset({S.PAYROLL})),
    ("CLOSING", "Year-end closing (jaarafsluiting)", "M", frozenset({S.CLOSING})),
    # Everything else, so a new source can never be missing from the file.
    ("GENERAL", "General journal (memoriaal)", "M", frozenset()),
)

_CLOSING = Q(source=S.CLOSING) | Q(reversal_of__source=S.CLOSING)
_VAT_KEYS = frozenset({"vat_input", "vat_reverse", *(vat_account_key(c) for c in RULES)})
_PNL_TYPES = frozenset({LedgerAccount.Type.REVENUE, LedgerAccount.Type.EXPENSE})
_ILLEGAL_XML = re.compile("[^\t\n\r\u0020-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")
_STREET = re.compile(r"^(?P<street>.*\D)\s+(?P<number>\d+)\s*(?P<extra>\D.*)?$")


@dataclass(frozen=True)
class AuditFile:
    """A finished audit file.

    Attributes:
        filename: Suggested file name.
        content: The XML document, UTF-8.
        entries: Number of journal entries in it.
        lines: Number of journal lines in it.
        total: Total debit, equal to the total credit.
    """

    filename: str
    content: bytes
    entries: int
    lines: int
    total: Decimal


def _add(parent: ET.Element, tag: str, value: object, limit: int | None = None) -> None:
    """Append ``<tag>value</tag>``, without characters XML can't hold.

    Args:
        parent: Element to append to.
        tag: Element name.
        value: Text, number or date.
        limit: Longest text the schema allows; longer text is cut.
    """
    text = _ILLEGAL_XML.sub("", str(value))
    ET.SubElement(parent, tag).text = text[:limit].strip() if limit else text


def _add_if(parent: ET.Element, tag: str, value: object, limit: int | None = None) -> None:
    """Append an optional element only when it has a value.

    Args:
        parent: Element to append to.
        tag: Element name.
        value: The value; nothing is written when it is empty.
        limit: Longest text the schema allows.
    """
    if value:
        _add(parent, tag, value, limit)


def _add_amount(parent: ET.Element, tag: str, type_tag: str, signed: Decimal) -> None:
    """Append an amount and its debit or credit marker.

    Args:
        parent: Element to append to.
        tag: Element name of the amount.
        type_tag: Element name of the D/C marker.
        signed: Debit minus credit.
    """
    _add(parent, tag, abs(signed))
    _add(parent, type_tag, "C" if signed < 0 else "D")


def _add_address(
    parent: ET.Element, address_line: str, city: str, postal_code: str, country: str
) -> None:
    """Append a street address, split into street, number and extension.

    Args:
        parent: Element to append to.
        address_line: Street and number as one text.
        city: City.
        postal_code: Postcode.
        country: ISO country code.
    """
    if not (address_line or city or postal_code):
        return
    node = ET.SubElement(parent, "streetAddress")
    match = _STREET.match(address_line.strip())
    if match:
        _add(node, "streetname", match["street"], 100)
        _add(node, "number", match["number"], 15)
        _add_if(node, "numberExtension", match["extra"], 999)
    else:
        _add_if(node, "streetname", address_line, 100)
    _add_if(node, "city", city, 50)
    _add_if(node, "postalCode", postal_code, 10)
    _add_if(node, "country", _country(country))


def _country(code: str) -> str:
    """Return a two-letter country code the schema accepts, or "".

    Args:
        code: Country as stored.

    Returns:
        The upper-case code, or "" when it is not two letters.
    """
    code = (code or "").strip().upper()
    return code if len(code) == 2 and code.isalpha() else ""


def year_entries(fy: FiscalYear, *, include_closing: bool = False) -> QuerySet[JournalEntry]:
    """The journal entries that belong in the audit file of a year.

    Args:
        fy: The financial year.
        include_closing: Also return the year-end closing entry (and, after a
            reopening, its reversal).

    Returns:
        Entries in date order.
    """
    qs = JournalEntry.objects.filter(company=fy.company, date__gte=fy.start, date__lte=fy.end)
    if not include_closing:
        # Not exclude(): that would also drop rows whose reversal_of is NULL-joined.
        qs = qs.exclude(pk__in=qs.filter(_CLOSING).values("pk"))
    return qs.order_by("date", "id")


def _balances(lines: QuerySet[JournalLine], key: str) -> dict[int, Decimal]:
    """Add up lines per account or contact.

    Args:
        lines: Journal lines.
        key: ``ledger_account`` or ``contact``.

    Returns:
        ``{id: debit minus credit}`` without zero balances.
    """
    rows = (
        lines.order_by()
        .values(key)
        .annotate(d=Coalesce(Sum("debit"), ZERO), c=Coalesce(Sum("credit"), ZERO))
    )
    return {r[key]: r["d"] - r["c"] for r in rows if r["d"] != r["c"]}


def opening_balances(fy: FiscalYear) -> dict[int, Decimal]:
    """Balance of every balance sheet account at the start of a year.

    Args:
        fy: The financial year.

    Returns:
        ``{ledger_account_id: debit minus credit}``; the values add up to zero.
    """
    before = JournalLine.objects.filter(entry__company=fy.company, entry__date__lt=fy.start)
    balances = _balances(before.exclude(ledger_account__type__in=_PNL_TYPES), "ledger_account")
    unclosed = -sum(balances.values(), ZERO)
    if unclosed:
        target = equity_target(fy.company).pk
        balances[target] = balances.get(target, ZERO) + unclosed
    return {pk: bal for pk, bal in balances.items() if bal}


def _rates(company: Company) -> dict[str, set[Decimal]]:
    """The percentages a company may have used per VAT code.

    Args:
        company: The company.

    Returns:
        VAT code to percentages.
    """
    rates: dict[str, set[Decimal]] = {code: {rule.rate} for code, rule in RULES.items()}
    for treatment, rate in TaxRate.objects.filter(company=company).values_list("treatment", "rate"):
        rates[treatment].add(rate)
    return rates


def _percentage(vat: Decimal, base: Decimal, known: Iterable[Decimal]) -> Decimal:
    """Work out the VAT percentage of a line, which the ledger does not store.

    Args:
        vat: VAT of the whole entry for one code.
        base: Turnover or cost of the whole entry for that code.
        known: Percentages the company uses for the code.

    Returns:
        The known percentage that gives this VAT within 5 cents of rounding,
        otherwise the calculated one.
    """
    if not vat or not base:
        return ZERO
    actual = abs(vat) * 100 / abs(base)
    nearest = min(known, key=lambda rate: abs(rate - actual))
    if abs(abs(base) * nearest / 100 - abs(vat)) <= Decimal("0.05"):
        return nearest
    return min(actual.quantize(Decimal("0.001")), Decimal("99999.999"))


def line_vat(
    lines: list[JournalLine], rates: dict[str, set[Decimal]]
) -> dict[int, list[tuple[str, Decimal, Decimal]]]:
    """Attach the VAT of an entry to the turnover and cost lines it belongs to.

    A reverse-charged purchase owes and deducts the same VAT, so its line gets
    both amounts. VAT without a turnover or cost line in the same entry (a
    correction) stays with the VAT line itself.

    Args:
        lines: All lines of one entry.
        rates: Percentages per VAT code, from :func:`_rates`.

    Returns:
        ``{line id: [(VAT code, percentage, VAT as debit minus credit)]}``.
    """
    base: dict[str, list[JournalLine]] = defaultdict(list)
    vat: dict[str, dict[str, list[JournalLine]]] = defaultdict(lambda: defaultdict(list))
    for line in lines:
        if not line.vat_code:
            continue
        key = line.ledger_account.system_key
        if key in _VAT_KEYS:
            vat[line.vat_code]["input" if key == "vat_input" else "due"].append(line)
        else:
            base[line.vat_code].append(line)
    out: dict[int, list[tuple[str, Decimal, Decimal]]] = defaultdict(list)
    for code in {*base, *vat}:
        targets = base.get(code)
        if not targets:
            for ln in (ln for side in vat[code].values() for ln in side):
                out[ln.pk].append((code, RULES[code].rate, ln.debit - ln.credit))
            continue
        weights = [ln.debit - ln.credit for ln in targets]
        total = sum(weights, ZERO)
        sides = [sum((v.debit - v.credit for v in side), ZERO) for side in vat[code].values()]
        for amount in sides or [ZERO]:
            rate = _percentage(amount, total, rates[code])
            running, given = ZERO, ZERO
            for i, (ln, weight) in enumerate(zip(targets, weights, strict=True)):
                running += weight
                # Rounding the running total keeps the shares adding up to the VAT.
                upto = money(amount * running / total) if total else (amount if i == 0 else given)
                if i == len(targets) - 1:
                    upto = amount
                out[ln.pk].append((code, rate, upto - given))
                given = upto
    return out


def _header(root: ET.Element, fy: FiscalYear, today: dt.date) -> None:
    """Write the header: which year, which software.

    Args:
        root: The ``auditfile`` element.
        fy: The financial year.
        today: Creation date.
    """
    head = ET.SubElement(root, "header")
    label = str(fy.year) if fy.end.year == fy.year else f"{fy.year}-{fy.end.year}"
    _add(head, "fiscalYear", label)
    _add(head, "startDate", fy.start)
    _add(head, "endDate", fy.end)
    _add(head, "curCode", "EUR")
    _add(head, "dateCreated", today)
    _add(head, "softwareDesc", "Ledgerax")
    _add(head, "softwareVersion", settings.LEDGERAX_VERSION, 20)


def _contacts(parent: ET.Element, fy: FiscalYear) -> None:
    """Write the customers and suppliers used up to the end of the year.

    Their opening and closing balances are what the receivable and payable
    lines in the ledger say.

    Args:
        parent: The ``company`` element.
        fy: The financial year.
    """
    lines = JournalLine.objects.filter(
        entry__company=fy.company, entry__date__lte=fy.end, contact__isnull=False
    )
    opening = _balances(lines.filter(entry__date__lt=fy.start), "contact")
    closing = _balances(lines, "contact")
    used = set(lines.filter(entry__date__gte=fy.start).order_by().values_list("contact", flat=True))
    contacts = Contact.objects.filter(pk__in=used | set(opening)).order_by("pk")
    if not contacts:
        return
    group = ET.SubElement(parent, "customersSuppliers")
    for c in contacts:
        node = ET.SubElement(group, "customerSupplier")
        _add(node, "custSupID", c.pk)
        _add(node, "custSupName", c.name, 50)
        _add_if(node, "eMail", c.email)
        _add_if(node, "commerceNr", c.kvk_number)
        _add_if(node, "taxRegistrationCountry", _country(c.vat_number[:2] or c.country))
        _add_if(node, "taxRegIdent", c.vat_number, 30)
        both = c.is_customer and c.is_supplier
        _add(node, "custSupTp", "B" if both else "C" if c.is_customer else "S")
        _add_amount(node, "opBalDesc", "opBalTp", opening.get(c.pk, ZERO))
        _add_amount(node, "clBalDesc", "clBalTp", closing.get(c.pk, ZERO))
        _add_address(node, c.address_line, c.city, c.postal_code, c.country)


def _accounts(parent: ET.Element, accounts: list[LedgerAccount]) -> None:
    """Write the chart of accounts.

    Args:
        parent: The ``company`` element.
        accounts: Every ledger account of the company.
    """
    ledger = ET.SubElement(parent, "generalLedger")
    for account in accounts:
        node = ET.SubElement(ledger, "ledgerAccount")
        _add(node, "accID", account.code)
        _add(node, "accDesc", account.name)
        _add(node, "accTp", "B" if account.is_balance_sheet else "P")


def _vat_codes(parent: ET.Element, accounts: list[LedgerAccount]) -> None:
    """Write the VAT codes with the accounts their VAT is booked on.

    Args:
        parent: The ``company`` element.
        accounts: Every ledger account of the company.
    """
    by_key = {a.system_key: a.code for a in accounts if a.system_key}
    group = ET.SubElement(parent, "vatCodes")
    for code in VatCode:
        rule = RULES[code.value]
        node = ET.SubElement(group, "vatCode")
        _add(node, "vatID", code.value)
        _add(node, "vatDesc", code.label, 100)
        purchase = rule.side == "purchase"
        if purchase:
            due = "vat_reverse" if rule.reverse_charge else ""
        else:
            due = vat_account_key(code.value) if rule.rate or code in VARIABLE_RATE_CODES else ""
        _add_if(node, "vatToPayAccID", by_key.get(due))
        if purchase and rule.rate:
            _add_if(node, "vatToClaimAccID", by_key.get("vat_input"))


def _periods(parent: ET.Element, fy: FiscalYear, *, include_closing: bool) -> None:
    """Write the twelve months, plus period 13 for the closing entry.

    Args:
        parent: The ``company`` element.
        fy: The financial year.
        include_closing: Whether period 13 is needed.
    """
    group = ET.SubElement(parent, "periods")
    periods = [
        (n + 1, add_months(fy.start, n), add_months(fy.start, n + 1) - dt.timedelta(days=1))
        for n in range(12)
    ]
    if include_closing:
        periods.append((CLOSING_PERIOD, fy.end, fy.end))
    for number, start, end in periods:
        node = ET.SubElement(group, "period")
        _add(node, "periodNumber", number)
        _add(node, "startDatePeriod", start)
        _add(node, "endDatePeriod", end)


def _opening(parent: ET.Element, fy: FiscalYear, accounts: list[LedgerAccount]) -> None:
    """Write the opening balance.

    Args:
        parent: The ``company`` element.
        fy: The financial year.
        accounts: Every ledger account of the company, by code.
    """
    balances = opening_balances(fy)
    group = ET.SubElement(parent, "openingBalance")
    _add(group, "linesCount", len(balances))
    _add(group, "totalDebit", sum((b for b in balances.values() if b > 0), ZERO))
    _add(group, "totalCredit", -sum((b for b in balances.values() if b < 0), ZERO))
    for nr, account in enumerate((a for a in accounts if a.pk in balances), 1):
        node = ET.SubElement(group, "obLine")
        _add(node, "nr", nr)
        _add(node, "accID", account.code)
        _add_amount(node, "amnt", "amntTp", balances[account.pk])


def _transaction(
    journal: ET.Element, entry: JournalEntry, fy: FiscalYear, rates: dict[str, set[Decimal]]
) -> None:
    """Write one journal entry with its lines.

    Args:
        journal: The ``journal`` element.
        entry: The entry, with lines, accounts and author prefetched.
        fy: The financial year.
        rates: Percentages per VAT code.
    """
    node = ET.SubElement(journal, "transaction")
    _add(node, "nr", entry.number)
    _add(node, "desc", entry.description)
    months = (entry.date.year - fy.start.year) * 12 + entry.date.month - fy.start.month
    _add(node, "periodNumber", CLOSING_PERIOD if _is_closing(entry) else months + 1)
    _add(node, "trDt", entry.date)
    _add(node, "Source", entry.get_source_display())
    if entry.created_by:
        _add(node, "User", entry.created_by.display_name, 999)
    lines = list(entry.lines.all())
    vat = line_vat(lines, rates)
    for nr, line in enumerate(lines, 1):
        item = ET.SubElement(node, "trLine")
        _add(item, "nr", nr)
        _add(item, "accID", line.ledger_account.code)
        _add(item, "docRef", entry.reference or entry.number)
        _add(item, "effDate", entry.date)
        _add(item, "desc", line.description or entry.description)
        _add_amount(item, "amnt", "amntTp", line.debit - line.credit)
        if line.contact_id:
            _add(item, "custSupID", line.contact_id)
            _add_if(item, "invRef", entry.reference)
        for code, rate, amount in vat.get(line.pk, []):
            part = ET.SubElement(item, "vat")
            _add(part, "vatID", code)
            _add(part, "vatPerc", rate)
            # Without VAT there is no side of its own: follow the line.
            _add(part, "vatAmnt", abs(amount))
            _add(part, "vatAmntTp", "C" if (amount or line.debit - line.credit) < 0 else "D")


def _is_closing(entry: JournalEntry) -> bool:
    """Whether an entry is the year-end closing entry or its reversal.

    Args:
        entry: The entry, with ``reversal_of`` loaded.

    Returns:
        True for either.
    """
    original = entry.reversal_of
    return entry.source == S.CLOSING or bool(original and original.source == S.CLOSING)


def _journal_id(entry: JournalEntry) -> str:
    """The journal an entry goes in; a reversal follows the entry it cancels.

    Args:
        entry: The entry, with ``reversal_of`` loaded.

    Returns:
        An id from :data:`JOURNALS`.
    """
    source = entry.reversal_of.source if entry.reversal_of else entry.source
    return next((j[0] for j in JOURNALS if source in j[3]), "GENERAL")


def build(
    fy: FiscalYear, *, include_closing: bool = False, today: dt.date | None = None
) -> AuditFile:
    """Build the audit file of one financial year.

    The company's chart of accounts must exist (:func:`ledgerax.books.chart.ensure_chart`).

    Args:
        fy: The financial year. A year that is still running gives the
            postings so far.
        include_closing: Also export the year-end closing entry.
        today: Creation date in the header (defaults to today).

    Returns:
        The file.
    """
    company = fy.company
    accounts = list(LedgerAccount.objects.filter(company=company).order_by("code"))
    root = ET.Element("auditfile", {"xmlns": NAMESPACE})
    _header(root, fy, today or dt.date.today())
    node = ET.SubElement(root, "company")
    _add_if(node, "Commercenr", company.kvk_number)
    _add(node, "companyName", company.name)
    _add(node, "taxRegistrationCountry", "NL")
    _add(node, "taxRegIdent", company.vat_number)
    _add_address(node, company.address_line, company.city, company.postal_code, "NL")
    _contacts(node, fy)
    _accounts(node, accounts)
    _vat_codes(node, accounts)
    _periods(node, fy, include_closing=include_closing)
    _opening(node, fy, accounts)

    entries = list(
        year_entries(fy, include_closing=include_closing)
        .select_related("created_by", "reversal_of")
        .prefetch_related("lines__ledger_account")
    )
    lines = [line for entry in entries for line in entry.lines.all()]
    total = sum((line.debit for line in lines), ZERO)
    group = ET.SubElement(node, "transactions")
    _add(group, "linesCount", len(lines))
    _add(group, "totalDebit", total)
    _add(group, "totalCredit", sum((line.credit for line in lines), ZERO))
    by_journal: dict[str, list[JournalEntry]] = defaultdict(list)
    for entry in entries:
        by_journal[_journal_id(entry)].append(entry)
    rates = _rates(company)
    for journal_id, description, kind, _ in JOURNALS:
        if journal_id not in by_journal:
            continue
        journal = ET.SubElement(group, "journal")
        _add(journal, "jrnID", journal_id)
        _add(journal, "desc", description)
        _add(journal, "jrnTp", kind)
        for entry in by_journal[journal_id]:
            _transaction(journal, entry, fy, rates)
    ET.indent(root)
    return AuditFile(
        filename=f"XAF{VERSION}-{company.kvk_number or company.reference}-{fy.year}.xaf",
        content=ET.tostring(root, encoding="UTF-8", xml_declaration=True),
        entries=len(entries),
        lines=len(lines),
        total=total,
    )
