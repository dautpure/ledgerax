---
title: VAT unity (btw-eenheid)
summary: File one combined VAT return for a holding and its subsidiaries when the Belastingdienst has granted a VAT unity.
section: Bank and VAT
order: 3
screens: [books:vat_unities, books:vat_unity_create, books:vat_unity_edit, books:vat_unity_return]
audience: customer admins
keywords: [btw-eenheid, fiscale eenheid btw, vat group, combined return, holding, management fee]
---

# VAT unity (btw-eenheid)

## What it is for

Companies that are closely linked financially, economically and
organisationally (typically a holding and its 100% werk-BV) can be treated as
**one taxpayer for VAT**: a *btw-eenheid*. The Belastingdienst grants it in a
decision (beschikking) with its own VAT number. Then:

* the group files **one combined VAT return**, by the representative;
* invoices **between** the members carry no VAT, for example the
  [management fee](management-fee.md) from the holding to the werk-BV;
* every member is jointly liable for the unity's VAT.

## How to do it in Ledgerax

### Set it up (customer admins)

1. Go to *Accounting → VAT returns* and open the **VAT unity** tab.
2. Click **New VAT unity**.
3. Enter the name and the **VAT number** from the Belastingdienst decision.
4. Tick the **members** (at least two companies; a company can be in only one
   unity) and pick the **representative**: the member that files and pays.
5. Click **Save**. Check: each member's VAT return page now links to the
   combined return.

### File the combined return each quarter

1. After the quarter ends, open the unity and click **Combined return**.
   Check each member's column and the combined form in whole euros.
2. Click **Finalise combined return**. Every member's quarter locks at once;
   each member books its own VAT to its settlement account and the
   representative also books the rounding.
3. Copy the combined boxes into Mijn Belastingdienst Zakelijk under the
   unity's VAT number and submit.
4. Click **Mark as filed**.
5. Pay from the representative's bank account and link the payment on the
   representative's VAT return page.

## Good to know

* Members no longer finalise on their own VAT return page; it shows their
  share and links to the combined return.
* Settling the other members' shares between the companies is a manual
  journal entry for now (see [General ledger](general-ledger.md)).
