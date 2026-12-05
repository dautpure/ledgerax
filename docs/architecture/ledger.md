# Ledger and documents

The general ledger (`ledgerax.books`) is the core of Ledgerax. Every module
writes to it through one function, `ledgerax.books.posting.post_entry`, and
every figure on screen is read back from posted journal lines.

## Model

| Model | Purpose |
|---|---|
| `LedgerAccount` | Chart of accounts per company. `system_key` marks accounts the software relies on (`bank`, `receivables`, `payables`, `vat_high`, `vat_low`, `vat_reverse`, `vat_input`, `dga_current`, ...). |
| `VatPeriod` | A VAT quarter per company: open, filed or locked. |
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
alone, which the phase 3 VAT return will build on.

Rounding: line totals, VAT amounts and document totals are rounded to cents
half-up (`ledgerax.core.money`). VAT is computed per rate on the document
total, not per line.

## How documents post

| Document | Debit | Credit |
|---|---|---|
| Invoice | Receivables (total) | Revenue per line; VAT payable per rate |
| Credit note | mirror image of an invoice | |
| Invoice payment | Bank | Receivables |
| Bill | Cost per line; input VAT | Payables (amount to pay) |
| Bill, EU reverse charge | Cost; input VAT | Payables; VAT payable (reverse charge) |
| Bill payment | Payables | Bank |
| Expense | Cost; input VAT | Bank, cash or director's current account |
| Expense void | mirror image (reversal) | |

## Traceability

`TimeEntry.invoice_line → InvoiceLine.invoice → Invoice.vat_period` links
every billed hour to the invoice and VAT quarter it ended up in. Invoices,
bills and expenses also keep their `journal_entry` (and `payment_entry`),
so each screen links to the postings behind it.

## Deleting

Internal foreign keys use `RESTRICT`, not `PROTECT`: a contact with
invoices, or an account with postings, can't be deleted on its own, but
deleting a whole tenant account (or purging demo data) removes everything
together.
