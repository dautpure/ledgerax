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
3. Pick the **bank account** and the file, then click **Upload**.
   Check: the new lines appear under **To match**.

Lines uploaded before are skipped, so overlapping periods never create
doubles. A statement for a different IBAN is refused. **Remove** an upload on
the same page as long as none of its lines is linked yet.

### 2. Let Ledgerax link the certain ones

Click **Match all**. It links every line with exactly one certain match (same
amount plus the invoice number or the customer's name) and applies your
[rules](#rules). Links made by a button show a small sparkle.

### 3. Link the rest by hand

Open a line under **To match** and choose one of:

* **Link** next to a **suggestion** (open invoices, bills, expenses and VAT
  returns that fit by amount, number and name). A receipt from the
  [Receipt inbox](receipts.md) with two VAT rates is two expenses but one card
  payment: it is suggested as one **Receipt** match for the total and links
  both expenses;
* **find a document** yourself: pick Invoices, Bills, Expenses or VAT
  returns, search, and click **Link**. Type an amount to link only part;
* **book to an account** for anything without a document: bank charges,
  interest, tax, salary, a loan or a transfer to savings. Tick *Do this for
  similar lines* to save a rule.

Check: the line moves out of *To match*, and the linked invoice or bill shows
**Paid** once it is fully linked.

### Attach payment proof

Open a bank line and use the **Attachments** card for a payment confirmation,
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

*Rules* book recurring lines, such as "Kosten zakelijk betalingsverkeer", to
a fixed account. Click **New rule**, enter the text to look for and the
account. Rules run only when you press **Match all**.

## Bank accounts

The first bank account books to *1100 Bank*. For a savings account or a
second bank, first add an asset account in the
[chart of accounts](chart-of-accounts.md), then click **New bank account**
and pick that ledger account.

## What to check

* Each bank card shows the **balance in the books** next to the total of the
  imported lines. They should agree with the balance in your banking app.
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
