---
title: What makes a Dutch invoice valid
summary: The legal requirements, gap-free numbering, and why a sent invoice can never be changed.
minutes: 5
---

# What makes a Dutch invoice valid

## Why it matters

Your invoice is not just a payment request. It is the document the
Belastingdienst uses to check your VAT, and your customer needs it to deduct
VAT. A Dutch invoice must show, among other things:

* a **unique number** in a consecutive series, without gaps;
* the **invoice date** and the date of delivery if different;
* your **name, address, KvK number and VAT number**;
* the **customer's name and address** (and VAT number for reverse charge);
* a clear **description**, quantity and price;
* the amount **excluding VAT**, the **VAT rate** and **VAT amount** per rate,
  and the total;
* for reverse charge: the text *"btw verlegd"* / *"VAT reverse-charged"*.

Once an invoice is final, you may **not change or delete** it. A mistake is
corrected with a credit note, and a new invoice if needed.

## How Ledgerax handles it

* An invoice stays a **draft** (no number) until you finalise it. Drafts can
  be changed and deleted freely.
* **Finalise** gives the next number (`2026-0001`, `2026-0002`, ...), never
  reused, and locks the invoice.
* Your details come from *Settings → Company details*; the VAT rate per line
  comes from the customer and item.

## Check yourself

<details><summary>You finalised invoice 2026-0007 with a wrong price. Can you edit it?</summary>
No. Credit it (fully or partly) with a credit note and, if needed, send a new invoice.
</details>

<details><summary>Why does Ledgerax only give a number when you finalise?</summary>
So drafts that are thrown away never leave a gap in the numbering.
</details>
