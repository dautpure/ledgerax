---
title: Tax rates
summary: The VAT rates you can use on invoices, bills and expenses, and which box of the VAT return each one feeds.
section: Settings and access
order: 6
screens: [books:tax_rates, books:tax_rate_create, books:tax_rate_edit]
keywords: [btw-tarief, vat rate, 21%, 9%, 0%, verlegd, reverse charge, vrijgesteld, exempt, icp, export]
---

# Tax rates

## What it is for

The Netherlands has three VAT rates: **21%** (general), **9%** (food, books,
some services) and **0%** (mainly exports). On top of that, some supplies
are **exempt** (vrijgesteld) and in some cases the VAT is **reverse-charged**
(verlegd) to the buyer. Each rate ends up in a different box of the
[VAT return](vat-returns.md). A tax rate in Ledgerax ties a percentage to
that box, to the VAT account it is booked on and to the text printed on the
invoice.

## Ready to use

Every company starts with the Dutch rates, marked **standard**:

| Sales | Purchases |
| --- | --- |
| 21% high rate, 9% low rate, 0% zero rate | 21% and 9% input VAT, no VAT |
| Reverse charge in the Netherlands (btw verlegd) | Reverse charge received in the Netherlands |
| EU business: service (reverse charge) or goods (0%), both on the ICP listing | EU supplier, reverse charge |
| Export outside the EU, service taxed outside the EU, exempt (vrijgesteld), KOR | Service from outside the EU, reverse charge |

## How to do it in Ledgerax

### Change a percentage (when the law changes)

1. Go to *Settings → Tax rates* and click **Edit** on the rate.
2. Enter the new percentage and click **Save**.
   Check: new lines use it. Finalised invoices, approved bills and posted
   expenses keep the rate they were made with, and a credit note always
   credits the rate its invoice used.

### Add a rate

1. Click **New tax rate**.
2. Enter a name, a percentage and the **VAT treatment**. The treatment decides
   the box, whether the VAT is reverse-charged and the VAT account.
3. For a sales percentage other than 21%, 9% or 0%, pick **Other rate
   (overige tarieven)**: box 1c and its own VAT account (1505).
4. Click **Save**. Ledgerax tells you if the percentage doesn't fit the
   treatment (zero-rated, exempt, export and reverse charge must stay 0%).

### VAT of other EU countries

Rates such as *Germany 19%* are for the [one-stop shop](oss.md). They appear
by themselves on the first sale; add a reduced rate on the OSS screen. Their
percentage is fixed: when a country changes its rate, new invoices get a new
rate and old ones keep theirs.

### Switch a rate off

Untick **Active** to hide a rate from new lines. A rate you added yourself
can be deleted if nothing uses it; otherwise it is switched off, so past
documents stay correct. Standard rates can be renamed and switched off but
not deleted.

## Where the starting rate of a line comes from

* [Products and services](products-and-services.md) have a rate for
  invoices and one for bills;
* [customers and suppliers](customers-and-suppliers.md) decide it from their
  country and VAT number;
* cost accounts in the [chart of accounts](chart-of-accounts.md) carry a usual
  purchase rate.

Every line still shows the rate as a choice, so you can always pick another.
