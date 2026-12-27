---
title: Audit file (XAF)
summary: Download the full books of a year in one file for your accountant or the Belastingdienst.
section: Accounting
order: 6
screens: [books:audit_files]
keywords: [auditfile, xaf, xml auditfile financieel, accountant, boekhouder, belastingcontrole, export, grootboek exporteren]
---

# Audit file (XAF)

## What it is for

An **audit file** (auditfile) holds the complete books of one financial year:
the chart of accounts, the customers and suppliers, the opening balance and
every posting. It is a Dutch standard, the **XML Auditfile Financieel (XAF)**,
so every accounting program can read it. You need it when:

* your **accountant** wants your books in their own software, for example to
  make the annual accounts;
* the **Belastingdienst** asks for it in a tax audit (belastingcontrole);
* you want a readable copy of a year for your own archive.

Ledgerax makes version **4.0**. From **1 January 2027** that is the only
version the Belastingdienst accepts, also for earlier years.

## How to do it in Ledgerax

1. Finish the bookkeeping of the year first: match the bank and finalise the
   [VAT returns](vat-returns.md).
2. Go to *Bookkeeping → General ledger* and open the **Audit file** tab.
3. Click **Download** next to the year. Check: your browser saves a file such
   as `XAF4.0-12345678-2026.xaf`.
4. Send the file to your accountant in a safe way. It holds names, addresses
   and amounts, so prefer their client portal to plain e-mail.

An accountant with their own [login](users-and-access.md) can download it
themselves; a read-only role is enough. The **accountant pack** on
[Year-end](year-end.md#give-the-year-to-your-accountant) holds this file together
with the trial balance and the open items.

## Good to know

* **Closing entry.** When a year is closed, one entry moves the profit to
  equity and empties the revenue and cost accounts. The file leaves it out, so
  your accountant sees the year's profit. Choose **With closing entry** when
  someone needs every entry number, such as a tax inspector; the entry is then
  in period 13.
* **Earlier years still open.** Their profit is added to the equity account in
  the opening balance, so the opening balance always balances.
* **A running year** gives the postings so far.
* **VAT number.** The file needs the company's VAT number. Fill it in under
  [Company details](company-details.md) if the page asks for it.
* The scans of bills and receipts are not in the file; they stay in
  [Documents](documents.md).
* Every download is recorded in the [activity log](activity-log.md).
