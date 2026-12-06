---
title: Credit notes
summary: Correct or cancel a final invoice, fully or partly, with its own numbered credit note.
section: Sales
order: 4
screens: [sales:credit_notes]
keywords: [creditnota, creditfactuur, correction, correctie, refund, terugbetaling]
---

# Credit notes

## What it is for

A sent invoice may not be edited or deleted: the Belastingdienst wants an
unbroken trail. When the price was wrong, the customer returned something or
the invoice should not have been sent at all, you issue a **credit note**
(creditnota): a negative invoice that refers to the original. It reduces your
revenue and the VAT you owe in the quarter of the credit note's date.

## How to do it in Ledgerax

1. Open the final invoice (*Sales → Invoices*) and click **Credit**.
   Ledgerax creates a draft credit note with the same lines.
2. To credit only part, change the quantities or amounts, or remove lines.
3. Click **Save and finalise**. Check: the credit note has its own number
   like `CN2026-0001` and refers to the invoice.

### Settle it

* **Invoice not paid yet**, whole amount credited: both are settled at once
  and the invoice shows **Credited**.
* **Customer pays the invoice minus the credit note**: on the bank line,
  link the credit note first, then the invoice.
* **Customer had already paid**: refund the money, then link the outgoing
  bank line to the credit note (see [Bank and reconciliation](bank.md)).
  *Refunded another way* → **Mark paid** is only for a refund that will never
  show on a bank statement.

### Attach the reason

Use the **Attachments** card on the credit note for the customer's complaint,
the agreement on the discount or the returned goods note. See [Attachments and documents](documents.md).

## What to check

* *Sales → Credit notes* lists them all with their status.
* The credit note appears with a minus sign in the VAT quarter of its date.

## Good to know

A credit note always credits the VAT rate the invoice used, even if the rate
has changed since.
