# Bank and reconciliation

*Accounting → Bank & reconciliation* is where the money that really came in
and went out meets your books. You upload a statement, then link each bank
line to what it pays. Linking books the payment for you.

## Upload a statement

1. In your online banking, download the transactions as a **CSV** file.
   ING, Rabobank, ABN AMRO (CSV export), bunq and Knab are recognised by
   their column names.
2. Open **Upload statement**, pick the bank account and the file, and press
   **Upload**.

Lines you uploaded before are skipped, so you can upload overlapping periods
without creating doubles. A statement for a different IBAN is refused. Made
a mistake? **Remove** an upload on the same page, as long as none of its
lines is linked yet.

Another bank? Download the **Ledgerax CSV template** from the upload page
and fill in: date, amount (minus for money out), counterparty name, IBAN,
description and reference.

### Sample statements (test environments only)

On development and staging the upload page also has a **Sample statements**
card. It writes CSV files in the ING, Rabobank, ABN AMRO, bunq and Knab
layouts that pay what the active company has open right now: invoices,
credit notes, bills, expenses paid from the bank and finalised VAT quarters.
Each open item is in one file only, so you can upload all five (download them
one by one or as a zip). Some lines are deliberately harder: a part payment,
customers who left out the invoice number, bank charges, interest, a transfer
to savings, everyday costs with no bill (rent, insurance, lease, software) and
money from an unknown sender. Pick the bank account first so
the files carry its IBAN. A payment that is already on an uploaded line
waiting to be linked is left out, so nothing is paid twice. The card is never
shown in production.

## Link a bank line

Open a line from the list. You can:

* click **Link** next to a **suggestion**. Ledgerax suggests open invoices,
  bills, expenses and VAT returns by amount, invoice number and name;
* **find a document** yourself: pick Invoices, Bills, Expenses or VAT
  returns, search, and click **Link**. Type an amount to link only part of
  the line or of the document;
* **book to an account** for anything without a document: bank charges,
  interest, tax, salary, a loan, or a transfer to your own savings account.
  Tick *Do this for similar lines* to save a rule.

One bank line can pay several invoices, and one invoice can be paid in
several parts. An invoice or bill is marked **paid** once it is fully
linked. A customer who pays an invoice minus a credit note: link the credit
note first, then the invoice.

What is booked:

| Linked to | Posting |
|---|---|
| Invoice | Bank against accounts receivable |
| Credit note (refund) | Accounts receivable against bank |
| Bill | Accounts payable against bank |
| Expense paid from the bank | Nothing new: the expense already booked it |
| VAT return | VAT settlement account (1530) against bank |
| Account | That account against bank |

**Remove** a link to undo it: the posting is reversed and the document is
open again.

## Match buttons

Nothing is ever matched on its own. Two buttons do it when you ask:

* **Match all** on the bank page links every line that has exactly one
  certain match (same amount plus the invoice number or the customer's
  name), and applies your rules to the rest;
* **Find bank payment** on an invoice, bill, expense or VAT return does the
  same for that one document.

Both skip anything that already has a link, so they never overwrite what you
linked yourself. Lines without a certain match stay in **To match** for
you. Links made by a button show a small sparkle.

## Rules

*Rules* book recurring lines, such as "Kosten zakelijk betalingsverkeer", to
a fixed account. They run only when you press **Match all**.

## Bank accounts

The first bank account books to *1100 Bank*. To add another account (a
savings account, a second bank), first add an asset account for it in the
chart of accounts, then add the bank account and pick that ledger account.
Each bank card shows the balance in the books next to the total of the
imported lines.
