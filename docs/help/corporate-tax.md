---
title: Corporate tax (Vpb)
summary: Estimate the corporate income tax of a year from the ledger, book it, and get the figures for the Vpb return.
section: Year-end and tax
order: 4
screens: [corporate:vpb, corporate:vpb_unity, corporate:vpb_year]
keywords: [vennootschapsbelasting, vpb, corporate income tax, deelnemingsvrijstelling, participation exemption, fiscale eenheid, voorlopige aanslag, provisional assessment]
---

# Corporate tax (Vpb)

## What it is for

A B.V. pays **corporate income tax** (vennootschapsbelasting, Vpb) on its
taxable profit: **19%** on the first € 200.000 and **25,8%** above (2025 and
2026). The taxable profit starts from the profit in the books, with a few
fiscal adjustments:

* dividends from subsidiaries of 5% or more are **exempt** (participation
  exemption, deelnemingsvrijstelling);
* some costs are **not deductible** (for example part of business lunches or
  fines);
* **losses** of earlier years can be set off.

During the year the Belastingdienst usually sends **provisional assessments**
(voorlopige aanslagen) that you pay in terms. The return is due **5 months
after the year end** (1 June), extendable when an adviser files for you.

## How to do it in Ledgerax

1. Go to *Year-end → Corporate tax (Vpb)*. It opens on the last year that has
   ended; pick another year at the top.
2. Check the calculation:
    1. **Commercial result before tax**, from the ledger;
    2. less **income from participations** (account 9100);
    3. plus **non-deductible costs** and **other adjustments** you enter;
    4. less **losses of earlier years** you set off;
    5. the **taxable amount** in whole euros, taxed at 19% / 25,8%;
    6. less what you **paid on provisional assessments**: what is still to pay
       or to get back.
3. Enter your adjustments and click **Save**.
4. Click **Book** (the button shows the tax). It posts the tax as a cost of
   the year: 9500 against 1800, dated on the last day of the year. Book it
   **before** closing the year. Check: the year-end checklist ticks *Corporate
   income tax booked*.
5. Copy the figures into the Vpb return in Mijn Belastingdienst Zakelijk, or
   send them to your adviser.
6. Link the payment to the Belastingdienst to account 1800 on the bank screen.

**Undo booking** reverses it, for example after changing an adjustment.

### Keep returns and assessments

Use the **Attachments** card on the year's Vpb page for the filed return and
the (provisional) assessments (voorlopige aanslagen). See [Attachments and documents](documents.md).

## Fiscal unity

A holding that forms a **fiscal unity** for Vpb with its subsidiaries files
one return for all of them, and profits and losses within the group set off.
Customer admins set it up under **Set up a fiscal unity** on the holding's
page: the first year and the subsidiaries. The holding's estimate then adds
up every member's result; members don't book Vpb themselves.

## Good to know

Ledgerax does not file the return. Rates are kept per year; new years are
added when they are published.
