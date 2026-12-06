---
title: Set up customers and items once
summary: The customer's country and VAT number decide the VAT; items fill in every line for you.
minutes: 6
---

# Set up customers and items once

## Why it matters

Which VAT you charge depends on **who** the customer is:

| Customer | VAT on your invoice | VAT return box |
|---|---|---|
| Dutch business or consumer | 21% (or 9%) | 1a / 1b |
| Business in another EU country, with VAT number | 0%, reverse-charged | 3b + ICP listing |
| Outside the EU | 0% (export / service abroad) | 3a or not in NL |

Getting this wrong means paying VAT you didn't charge, or a customer who
can't deduct it. Record it once on the customer, and Ledgerax picks the right
rate on every line. Items do the same for what you sell: text, price, VAT,
revenue account.

## Do it in Ledgerax

1. Go to *Sales → Customers* and click **New customer**.
2. Enter name and **country**. For an EU business also the **VAT number**.
   Set the **payment terms** (for example 30 days). Click **Save**.
3. Go to *Sales → Products & services* and click **Add suggested items**.
4. Open *Consulting (per hour)* and set **your** hourly price excluding VAT.
   Click **Save**.

## Check yourself

<details><summary>A German company with a valid VAT number buys your consulting. What VAT do you charge?</summary>
None: the VAT is reverse-charged to the customer. Ledgerax picks that rate automatically because of the country and VAT number, and reports the sale in box 3b and on the ICP listing.
</details>

<details><summary>You sell a book at 9% to a Belgian business. The item says 9%. Which rate wins?</summary>
The customer's reverse-charge rate. For foreign customers the customer's rate wins over the item's rate.
</details>

## Learn more

[Customers and suppliers](../../help/customers-and-suppliers.md) ·
[Products and services](../../help/products-and-services.md)
