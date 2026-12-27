# Ledger and documents

The general ledger (`ledgerax.books`) is the core of Ledgerax. Every module
writes to it through one function, `ledgerax.books.posting.post_entry`, and
every figure on screen is read back from posted journal lines.

## Model

| Model | Purpose |
|---|---|
| `LedgerAccount` | Chart of accounts per company. `system_key` marks accounts the software relies on (`bank`, `receivables`, `payables`, `vat_high`, `vat_low`, `vat_reverse`, `vat_input`, `dga_current`, ...). |
| `VatPeriod` | A VAT quarter per company: open, locked (finalised) or filed, with the frozen figures and settlement entry. |
| `JournalEntry` | A balanced posting with a gap-free number (`JE2026-0001`), date, source module and VAT quarter. |
| `JournalLine` | One debit or credit on one account, with optional VAT code and contact. |
| `NumberSequence` | Gap-free counters for journal, invoice and credit-note numbers. |

## Rules enforced by the database

Migration `books/0003_ledger_rules` adds, besides row-level security:

* **Balanced entries.** A `DEFERRABLE INITIALLY DEFERRED` constraint trigger
  checks at commit that every entry has at least two lines and that its
  debits equal its credits. Lines are written in one transaction with their
  entry, so the check sees the complete entry.
* **One side per line.** Check constraints: amounts are never negative and
  a line is either a debit or a credit.
* **Append-only.** `BEFORE UPDATE OR DELETE` triggers refuse changes to
  posted entries and lines unless the RLS platform bypass is on (demo purge,
  deleting an account in the admin console). Clearing `created_by` when a
  user is deleted is allowed. Corrections are reversal entries
  (`reverse_entry`).

Gap-free numbers come from `INSERT ... ON CONFLICT DO UPDATE ... RETURNING`
on `NumberSequence`. The counter row stays locked until commit, so concurrent
users never share a number and a rolled-back transaction returns its number.

## VAT

`ledgerax.books.vat` defines the Dutch VAT codes with their rate, whether
they are reverse-charged, and the VAT return box they feed. Revenue and cost
lines carry the code (turnover per box); lines on the VAT accounts carry it
too (VAT per box). `reports.vat_summary` adds up a quarter from the ledger
alone; `ledgerax.books.vat_return` turns that into the return form (whole
euros, rounded in the taxpayer's favour), finalises a quarter (settlement
entry to `vat_settlement`, rounding to `rounding`, status `locked`) and builds
the combined return of a VAT unity.

### KOR, ICP and OSS

`ledgerax.vatschemes` holds what differs from a normal Dutch sale:

* `status.status_on(company, date)` is the only way to ask whether a company
  charges VAT: the KOR dates (`VatScheme`) decide per date, and the company's
  `vat_status` switch when there are none.
* `rates.sales_treatment` picks the VAT code from the customer, the date and
  the kind of item. `checks.check_schemes` refuses an invoice that doesn't fit
  when it is finalised, including the one that passes the KOR limit.
* When VAT can't be deducted, purchases post it to the cost account;
  reverse-charged VAT is still credited to `vat_reverse`.
* OSS rates are `TaxRate` rows with a `country` (treatments `SOS`, `SOG`). Their
  VAT goes to 1525 `vat_oss` and feeds no box of the Dutch return.
* The ICP listing and the OSS return are worked out from final invoices. Once
  marked filed, `IcpFiling` and `OssFiling` keep the figures; a later
  difference with the books becomes a correction on the next one.

### Locked quarters and late postings

`post_entry` never refuses a date. An entry **with VAT lines** dated in a
locked or filed quarter is linked to the next open quarter
(`posting.next_open_period`), which is how Dutch late corrections up to
EUR 1,000 work. Entries without VAT lines keep the quarter of their date, since
the return only adds up VAT-coded lines. Returns are finalised in order.

Above EUR 1,000 a separate supplementary return (suppletie) is required.
`books/vat_correction.py` groups late postings per corrected quarter, compares
the boxes as declared with the boxes as corrected and records the choice. A
posted entry can't be changed (its `vat_period` is guarded by a trigger), so
`VatCorrectionEntry` links it to a `VatCorrection`. With route `suppletie`,
`reports.vat_lines` leaves the linked postings out of the regular return.
Marking the suppletie filed freezes both sets of figures and moves the VAT to
1530. A next correction of that quarter compares with those figures. The
regular return can't be finalised while a correction above the limit has no
route. The limit is tested per quarter **and** on all open corrections
together, because the Belastingdienst does not say which one counts.

### Tax rates

The percentage is not hard-wired. Each company has `TaxRate` rows
(`ledgerax.books.tax.ensure_tax_rates` creates the Dutch set lazily, like
the chart). A rate has an editable percentage and a *treatment*, which is one
of the VAT codes above. The treatment decides the box, reverse charge and VAT
account; the percentage decides the amount. Custom sales percentages use the
`SOT` treatment (box 1c, account 1505 `vat_other`).

Invoice lines, bill lines and expenses store `tax_rate`, the derived
`vat_code`, and a snapshot `vat_rate`. Drafts are refreshed to the rate's
current percentage on save and finalise; finalised documents never change,
and credit notes keep the percentage of the invoice they credit. Lines saved
before tax rates existed have no `vat_rate` and fall back to the code's
standard rate.

Products and services (`ledgerax.catalog.Item`) hold a default sales and
purchase rate; line forms prefill from them, and a customer or supplier whose
treatment is not the standard 21% (EU, export, foreign supplier) overrides
the item's rate.

Rounding: line totals, VAT amounts and document totals are rounded to cents
half-up (`ledgerax.core.money`). VAT is computed per rate on the document
total, not per line.

## How documents post

| Document | Debit | Credit |
|---|---|---|
| Invoice | Receivables (total) | Revenue per line; VAT payable per rate |
| Credit note | mirror image of an invoice | |
| Invoice payment (bank link) | Bank | Receivables |
| Bill | Cost per line; input VAT | Payables (amount to pay) |
| Bill, EU reverse charge | Cost; input VAT | Payables; VAT payable (reverse charge) |
| Bill payment (bank link) | Payables | Bank |
| VAT return finalised | VAT accounts (to zero) | VAT settlement; rounding |
| VAT payment (bank link) | VAT settlement | Bank |
| Bank line booked to an account | that account / Bank | Bank / that account |
| Expense | Cost; input VAT | Bank, cash or director's current account |
| Expense void | mirror image (reversal) | |

## Traceability

`TimeEntry.invoice_line → InvoiceLine.invoice → Invoice.vat_period` links
every billed hour to the invoice and VAT quarter it ended up in. Invoices,
bills and expenses also keep their `journal_entry` (and `payment_entry`),
so each screen links to the postings behind it. Bank links
(`ledgerax.bank.models.BankMatch`) tie each bank line to the invoice, bill,
expense, VAT quarter or account it paid and to the posting the link made;
removing a link reverses that posting.

## Deleting

Internal foreign keys use `RESTRICT`, not `PROTECT`: a contact with
invoices, or an account with postings, can't be deleted on its own, but
deleting a whole tenant account (or purging demo data) removes everything
together.
