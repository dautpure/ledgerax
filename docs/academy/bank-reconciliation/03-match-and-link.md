---
title: Match and link
summary: Let auto-match do the certain ones, then link the rest by hand.
minutes: 6
---

# Match and link

## Do it in Ledgerax

1. On *Bookkeeping → Bank & reconciliation* click **Run auto-match**. Every
   line with exactly one certain match (same amount plus invoice number or
   customer name) is linked. Check: those lines are under **Matched**.
2. Click the first line still under **To match**. **Match and link** on the
   right shows what it could pay.
3. If the **best suggestion** is right, click **Confirm match**. The next line
   opens by itself.
   Quicker for many lines: tick the rows whose blue suggestion is right and
   click **Confirm selected**.
4. If not, click **Search for a document or link part of the amount**: choose Invoices, Bills, Expenses or VAT
   returns, search, and click **Link**. Type an amount to link only part.
5. Check: the line leaves *To match*; the invoice or bill shows **Paid** once
   it is fully linked.
6. Linked the wrong thing? Open the line under **Matched** and click **Remove** next to the
   link. The posting is reversed.

## What it books

Linking an invoice books *bank* against *accounts receivable*; a bill books
*accounts payable* against *bank*; a VAT return books the *VAT settlement
account (1530)* against *bank*. An expense paid from the bank books nothing
new, because the expense already did.

## Check yourself

<details><summary>A customer paid € 900 on a € 1.000 invoice. How do you link it?</summary>
Link the bank line to the invoice for € 900. The invoice stays open for the remaining € 100.
</details>

<details><summary>A supermarket receipt was booked from the receipt inbox as two expenses (21% and 9%), paid with one card payment. What do you link?</summary>
The suggestion of kind *Receipt*: **Confirm match** links the bank line to both expenses.
</details>

<details><summary>Does auto-match change links you made yourself?</summary>
No. It skips anything that already has a link.
</details>
