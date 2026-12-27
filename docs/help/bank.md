---
title: Bank and reconciliation
summary: Upload your bank statement and link every line to the invoice, bill, expense, VAT return or account it belongs to.
section: Bookkeeping
order: 1
screens: [bank:transactions, bank:upload, bank:transaction, bank:accounts, bank:account_create, bank:account_edit, bank:rules, bank:rule_create, bank:rule_edit]
keywords: [bank, afschrift, statement, csv, reconciliation, afletteren, matchen, ing, rabobank, abn amro, bunq, knab, payment, betaling]
---

# Bank and reconciliation

## What it is for

Your books say what *should* have happened; the bank statement says what
*did* happen. **Reconciliation** (afletteren) links each bank line to what it
pays: a customer paying an invoice, you paying a bill, the VAT payment, bank
costs. When every line is linked:

* paid invoices and bills are marked paid, so you know who still owes what;
* the bank balance in the books equals the balance at the bank;
* costs without a document (bank charges, interest) are booked too.

Ledgerax never links anything on its own: you decide, or you press a button
that links only certain matches.

## How to do it in Ledgerax

### 1. Upload a statement

1. In your online banking, download the transactions as a **CSV** file.
   ING, Rabobank, ABN AMRO, bunq and Knab are recognised.
2. In Ledgerax go to *Bookkeeping → Bank & reconciliation* and click
   **Upload statement**.
3. Pick the **bank account** and drag the file onto the dashed box, or click
   the box to browse.
4. Click **Upload and auto-match** to link the certain lines of this file
   straight away (see step 2), or **Upload only** to link nothing yet.
   Check: the message says how many lines were imported and matched; the rest
   is under **To match**.

Lines uploaded before are skipped, so overlapping periods never create
doubles. A statement for a different IBAN is refused.

**Recent uploads** on the same page shows per file how many lines are matched.
**Match** opens the lines of that file. The bin removes an upload, as long as
none of its lines is linked yet.

### 2. Let Ledgerax link the certain ones

Click **Run auto-match**. The number on the button is how many lines have no
link yet, on all your bank accounts. It links every line with exactly one
certain match (same amount plus the invoice number or the customer's name)
and applies your [rules](#rules). Links you made yourself are never changed.

### 3. Confirm or link the rest

The *Reconciliation* tab shows the bank lines on the left. Click a line to see
what it could pay in **Match and link** on the right:

* **Confirm match** links the **best suggestion**. The percentage says how well
  it fits: 100% is the same amount and the document number, 90% the same amount
  and the name, 50% only the amount. **Review** opens the document first. Other
  documents that fit are listed below it. A receipt from the
  [Receipt inbox](receipts.md) with two VAT rates is two expenses but one card
  payment: it is suggested as one **Receipt** match for the total and links
  both expenses;
* **Apply this rule** books the line to the account of the rule that fits;
* **Book to an account instead** is for anything without a document: bank
  charges, interest, tax, salary, a loan or a transfer to savings. Tick
  *Create an auto-match rule for this counterparty* to save a rule;
* **Search for a document or link part of the amount** opens the full line:
  pick Invoices, Bills, Expenses or VAT returns, search, and click **Link**.
  Type an amount to link only part.

After you confirm, the next line opens by itself.

To find a line, use the tabs (**To match**, **Suggested**, **Matched**,
**All**), search by name, reference or amount, pick dates with the calendar
button, or show only **Money in** or **Money out**. With more than one bank
account, pick one at the top left.

Check: the line moves out of *To match*, and the linked invoice or bill shows
**Paid** once it is fully linked.

### Attach payment proof

Open a bank line, click **Open full line** and use the **Attachments** card for a payment confirmation,
loan statement or bank advice that explains the line. See [Attachments and documents](documents.md).

## What linking books

| Linked to | Posting |
|---|---|
| Invoice | Bank against accounts receivable |
| Credit note (refund) | Accounts receivable against bank |
| Bill | Accounts payable against bank |
| Expense paid from the bank | Nothing new: the expense already booked it |
| Receipt (several expenses) | Nothing new: each expense is linked for its own amount |
| VAT return | VAT settlement account (1530) against bank |
| Account | That account against bank |

**Remove** a link to undo it: the posting is reversed and the document is
open again.

## Rules

*Matching rules* book recurring lines, such as "Kosten zakelijk betalingsverkeer", to
a fixed account. Click **New rule**, enter the text to look for and the
account. Rules run only when you click **Run auto-match** or **Upload and auto-match**.

## Bank accounts

The first bank account books to *1100 Bank*. For a savings account or a
second bank, first add an asset account in the
[chart of accounts](chart-of-accounts.md), then click **Register bank account**
and pick that ledger account.

## What to check

* The top of the screen shows the **balance in the books** next to the total of
  the imported lines. The balance in the books should agree with the balance in
  your banking app once every line is matched.
* One bank line can pay several invoices, and one invoice can be paid in
  parts. A customer who pays an invoice minus a credit note: link the credit
  note first, then the invoice.

## Sample statements (test environments only)

On development and staging the upload page has a **Sample statements** card
that writes CSV files in the ING, Rabobank, ABN AMRO, bunq and Knab layouts
paying what the active company has open now, including some deliberately
harder lines (part payments, missing invoice numbers, bank charges, an unknown
sender). Pick the bank account first so the files carry its IBAN. The card is
never shown in production.

Another bank? Download the **Ledgerax CSV template** from the upload page and
fill in date, amount (minus for money out), counterparty name, IBAN,
description and reference.
