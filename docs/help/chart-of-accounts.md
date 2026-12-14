---
title: Chart of accounts
summary: The ledger accounts (grootboekrekeningen) of the company, their balances and every posting on them.
section: Bookkeeping
order: 3
screens: [books:accounts, books:account_create, books:account_detail, books:account_edit]
keywords: [rekeningschema, grootboekrekening, ledger account, balance, saldo, rgs]
---

# Chart of accounts

## What it is for

The **chart of accounts** (rekeningschema) is the list of buckets your
bookkeeping sorts money into: bank, receivables, VAT, equity, revenue, each
kind of cost. Dutch accountants use a familiar numbering by class:

| Class | Holds |
|---|---|
| 0 | Fixed assets, equity and long-term debts |
| 1 | Bank, receivables, payables, VAT, wage tax, the director's current account |
| 4 | Costs (salaries, housing, car, office, advice) |
| 7 | Cost of sales |
| 8 | Revenue |
| 9 | Financial income, participations, corporate tax |

Every company in Ledgerax starts with this standard Dutch chart, so your
accountant will recognise it.

## How to do it in Ledgerax

### Look at an account

1. Go to *Bookkeeping → Chart of accounts*. Accounts are grouped by type with
   their balance.
2. Click an account to see every posting on it with a running balance. Pick a
   period at the top.

### Add an account

1. Click **New account**.
2. Enter the code (for example `4610`), the name and the type. For a cost
   account you can set the usual purchase VAT rate.
3. Click **Save**. Check: it appears in its group and in the account pickers.

### Rename or switch off

Click **Edit** on the account. Untick *Active* to stop new postings; the
history stays.

## Good to know

Accounts marked **system** (bank, receivables, payables, VAT, rounding and
others) are used by invoices, bills, VAT and payroll. They can be renamed but
not switched off.
