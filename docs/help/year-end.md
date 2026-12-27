---
title: Year-end close
summary: Close a financial year step by step, lock it, and record when the annual accounts were adopted and filed.
section: Accounting
order: 4
screens: [books:years, books:year]
keywords: [jaarafsluiting, boekjaar, afsluiten, year end, closing, slotboeking, vaststelling, deponering]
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
    2. **Corporate income tax booked**: book the Vpb estimate (see
       [Corporate tax](corporate-tax.md)).
    3. Click **Close 2026** (the button shows the year). One closing entry,
       dated on the last day of the year, moves the year's result to
       *Other reserves* (0600). Check: the status is *Closed*.
3. Click **Annual accounts** to check the balance sheet and profit and loss.
4. After the shareholders' meeting, enter the **adoption date**, and after
   filing, the **KvK filing date**. Click **Save dates**. Check: the
   compliance calendar ticks off both tasks.

### Hand the books to your accountant

Click **Audit file (XAF)** at the top of the year to download all postings of
the year in one file. See [Audit file](audit-file.md).

### Keep the signed accounts

Open the year and use the **Attachments** card for the signed annual accounts,
the shareholders' adoption resolution and the KvK filing receipt. See [Attachments and documents](documents.md).

## An eenmanszaak or VOF

A sole proprietorship closes its year too, but it has no shareholders and
files nothing at the KvK. The checklist then asks for:

1. the VAT returns, as above;
2. **Depreciation booked** (see [Fixed assets](fixed-assets.md));
3. **Private use corrected** (see [Private account](private-account.md));
4. the **income tax estimate** checked (see [Income tax](income-tax.md)).

Closing moves the result **and** the year's private withdrawals and deposits
into **0700 Owner's capital**, so the next year starts with an empty private
account. The balance sheet and profit and loss go with your income tax
return, due 1 May.

## Reopening

**Reopen to make changes** reverses the closing entry and unlocks the year.
Once the annual accounts are **adopted**, the year can no longer be reopened:
corrections then go into the next year.

## Good to know

* A closed year is locked for every screen and import, even payroll and bank.
* Years are closed in order. Only owners, accountants and customer admins can
  close and reopen a year.
* The page shows until when the year's records must be kept (7 years).
