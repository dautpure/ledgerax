---
title: General ledger
summary: The journal of every posting in the books, manual journal entries for corrections, and the trial balance.
section: Bookkeeping
order: 2
screens: [books:journal, books:entry_create, books:entry, books:trial_balance]
keywords: [grootboek, journaal, memoriaal, memoriaalboeking, journal entry, debit, credit, debet, proefbalans, trial balance]
---

# General ledger

## What it is for

Bookkeeping in the Netherlands, as everywhere, is **double entry**: every
transaction is written down twice, as a **debit** on one account and a
**credit** on another, for the same amount. An invoice of € 121 debits
receivables € 121 and credits revenue € 100 and VAT payable € 21. The list of
all those postings is the **general ledger** (grootboek). Your accountant,
your annual accounts and your tax returns are all built from it, and you must
keep it for 7 years.

To hand all postings of a year to your accountant, use the
[audit file](audit-file.md).

## How to do it in Ledgerax

### Read the journal

1. Go to *Bookkeeping → General ledger*. Every posting is listed, newest
   first: from invoices, credit notes, bills, expenses, bank links, VAT,
   payroll, year-end and your own entries.
2. Click an entry to see its lines, the document it came from and its VAT
   quarter.

### Make a manual entry (memoriaalboeking)

Use it for opening balances, accruals, corrections, or moving money between
group companies.

1. Click **Manual entry**.
2. Enter the date and a description.
3. Per line pick an **account** and enter a **debit** or a **credit**.
4. Check the totals at the bottom: debit must equal credit.
5. Click **Post entry**. Check: the entry is in the journal.

To undo a manual entry, open it and click **Reverse**. Entries made by
documents are corrected from the document instead (credit note, void expense,
undo booking).

### Trial balance

Click the **Trial balance** tab for the debit and credit totals per account
over a period (this calendar year by default) and the result. Accountants use
it to check the books before the year-end.

### Attach the source document

Every manual journal entry needs a reason on paper: open the entry and use the
**Attachments** card for the contract, calculation or letter behind it. See
[Attachments and documents](documents.md).

## Good to know

* Every entry **balances**; the database itself refuses one that doesn't.
* Entries are **never changed or deleted**. A correction is a new entry that
  reverses the old one, so the trail stays complete.
* Postings in a **locked VAT quarter** or a **closed year** are refused or
  moved, see [VAT returns](vat-returns.md) and [Year-end close](year-end.md).
