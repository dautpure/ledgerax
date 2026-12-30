---
title: Send your first invoice
summary: Create, check, finalise and send an invoice, and see what it booked.
minutes: 6
---

# Send your first invoice

## Why it matters

Finalising does three things at once: it numbers the invoice, books revenue
and VAT in the ledger, and puts the VAT in the quarter of the invoice date.
You owe that VAT even if the customer pays late, so invoice promptly and
correctly.

## Do it in Ledgerax

1. Go to *Sales → Invoices* and click **New invoice**.
2. Pick the customer and the invoice date. Leave the due date empty to use the
   customer's payment terms.
3. On the first line pick the item *Consulting (per hour)*, enter the number
   of hours. Check: description, price and VAT are filled in.
4. Click **Add line** for another line if you need one.
5. Check the totals: subtotal, VAT per rate, total.
6. Click **Save and finalise**.
7. Check on the invoice page:
    * the number, like `2026-0001`, and status *Open*;
    * the **VAT quarter** it belongs to;
    * the due date.
8. Click **Send by e-mail**. Check the address and the text, look at the
   attached PDF, and click **Send**.
9. Look at the **E-mails** card on the invoice a minute later. Check: it says
   *Delivered*.

## What was booked

| Account | Debit | Credit |
|---|---|---|
| Accounts receivable | total incl. VAT | |
| Revenue | | amount excl. VAT |
| VAT payable | | VAT |

Open *Bookkeeping → General ledger* to see the entry.

## Check yourself

<details><summary>The E-mails card says Not delivered: the address doesn't exist. What do you do?</summary>
Correct the address on the customer, then click Send again on the invoice. Until then your customer has no invoice, so don't count on being paid on time.
</details>

<details><summary>You invoice on 30 September and the customer pays on 15 October. In which VAT quarter is the VAT?</summary>
Q3, the quarter of the invoice date.
</details>

## Learn more

[Send by e-mail](../../help/send-by-email.md) · [Invoices](../../help/invoices.md)
