---
title: Year-end close
summary: Close a financial year step by step, lock it, and record when the annual accounts were adopted and filed.
section: Accounting
order: 7
screens: [books:years, books:year, readiness:missing_proof]
keywords: [accountant pack, accountantspakket, saldibalans, openstaande posten, jaarafsluiting, boekjaar, afsluiten, year end, closing, slotboeking, readiness, compleet, ontbrekende bonnen, vaststelling, deponering]
---

# Year-end close

## What it is for

After the financial year ends, the books of that year must be completed,
checked and **closed**: nothing may change any more once the shareholders
have **adopted** (vastgesteld) the annual accounts. The yearly cycle of a
Dutch B.V. is:

1. finish the bookkeeping and the last VAT return;
2. book the corporate tax (Vpb) of the year;
3. close the year: the profit or loss moves to equity;
4. prepare the [annual accounts](annual-accounts.md); the shareholders adopt
   them within **5 months** (extendable by 5);
5. file them with the **KvK** within 8 days after adoption and at the latest
   12 months after the year end.

## How to do it in Ledgerax

1. Go to *Accounting → Year-end & accounts* and open the year that has ended.
2. Follow the checklist:
    1. **VAT returns finalised**: every quarter of the year with VAT postings
       must be final (see [VAT returns](vat-returns.md)).
    2. **Corporate income tax booked** (BV and holding): book the Vpb estimate
       (see [Corporate tax](corporate-tax.md)).
    3. Click **Close 2026** (the button shows the year). One closing entry,
       dated on the last day of the year, moves the year's result to
       *Other reserves* (0600). Check: the status is *Closed*.
3. Click **Annual accounts** to check the balance sheet and profit and loss.
4. After the shareholders' meeting, enter the **adoption date**, and after
   filing, the **KvK filing date**. Click **Save dates**. Check: the
   compliance calendar ticks off both tasks.

### Give the year to your accountant

Owners, customer admins and accountants (also with a look-only login) can
download everything an accountant asks for in one zip file.

1. Open the year and click **Download accountant pack**. The button is also in
   the list of years, and under **Accountant pack** on *Documents*.
2. Open the zip file. Check: it holds four folders.

| Folder | What is in it |
|---|---|
| 1 Audit file | The [audit file](audit-file.md) (XAF), for the accountant's own software. |
| 2 Trial balance | Every account with opening balance, debit, credit and closing balance, as CSV and PDF. |
| 3 Open items | Unpaid invoices, unpaid bills and bank lines that are not linked, as CSV and one PDF. |
| 4 Year-end notes | The readiness score, VAT returns, VAT corrections (suppletie) and private use. |

3. Send it in a safe way: it holds names and amounts of your customers and
   suppliers. Ledgerax sends nothing itself.

*Open items* shows what was unpaid on the **last day of the year**, also when
it was paid later. Under each list you see whether the total agrees with the
ledger. For a running year you get the figures up to today. Receipts and
invoices themselves are not in the pack; your accountant can open those in
Ledgerax. Each download is in the [activity log](activity-log.md).

### Is the year complete?

The card **Is 2026 complete?** at the top of the year counts what is in order,
for example *3 / 5 ready*. An eenmanszaak or VOF has five points, other
companies the first three.

| Point | Ready when | To fix it |
|---|---|---|
| Bank lines linked | Every bank line of the year is linked in full. | Click **Open bank & reconciliation**; the list shows only this year's open lines. |
| Receipts and invoices attached | Every approved bill and every expense has a file. | Click **See which ones**, open each and add the file under *Attachments*. |
| No open VAT corrections | No suppletie is waiting for this year. See [VAT corrections](vat-corrections.md). | Click **Open VAT corrections**. |
| Private use corrected | Private use is booked, or you marked that there is none. | Click **Open private use** and book it, or click **No private use**. |
| Hours criterion proof | You checked the hours and kept the overview, or you don't claim the deduction. | Click **Open hours**, print the overview, then click **Overview checked and saved**. |

1. Work through the points with a warning sign. Check: the count goes up.
2. Ticked something off by mistake? Click **Undo** under that point.
3. If the hours change after you ticked them off, the tick no longer counts:
   print the overview again.

You may **close with open points**. The *Next step* card then lists them, and
you must tick **I know these points are open and want to close the year
anyway**. Check: the [activity log](activity-log.md) shows which points were
open. The VAT returns and the order of the years are hard rules and can't be
skipped.

### Hand the books to your accountant

Click **Audit file (XAF)** at the top of the year to download all postings of
the year in one file. See [Audit file](audit-file.md).

### Keep the signed accounts

Open the year and use the **Attachments** card for the signed annual accounts,
the shareholders' adoption resolution and the KvK filing receipt. See [Attachments and documents](documents.md).

## An eenmanszaak or VOF

A sole proprietorship closes its year too, but it has no shareholders and
files nothing at the KvK. Next to the five points above, the checklist asks for:

1. the VAT returns, as above;
2. **Depreciation booked** (see [Fixed assets](fixed-assets.md));
3. the **income tax estimate** checked (see [Income tax](income-tax.md)).

Closing moves the result **and** the year's private withdrawals and deposits
into **0700 Owner's capital**, so the next year starts with an empty private
account. The balance sheet and profit and loss go with your income tax
return, due 1 May.

## A stichting

A stichting pays corporate tax (Vpb) only when it runs a business and no
exemption applies. Its checklist therefore has no Vpb step. A profit of at most
€ 15.000 in the year is exempt, and so is a higher profit when this year and
the four years before it add up to at most € 75.000.

Does your stichting have to file a Vpb return, for example because the
Belastingdienst sent an invitation? Ask for the **Corporate tax (Vpb)** module
with a [service request](service-requests.md). Check: the year then shows
**Corporate income tax booked** in the checklist and a **Vpb** button at the top.

## Reopening

**Reopen to make changes** reverses the closing entry and unlocks the year.
Once the annual accounts are **adopted**, the year can no longer be reopened:
corrections then go into the next year.

## Good to know

* A closed year is locked for every screen and import, even payroll and bank.
* Years are closed in order. Only owners, accountants and customer admins can
  close and reopen a year.
* The page shows until when the year's records must be kept (7 years).
