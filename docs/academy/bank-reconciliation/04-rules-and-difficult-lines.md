---
title: Rules and lines without a document
summary: Bank charges, interest, tax payments, transfers to savings and recurring direct debits.
minutes: 5
---

# Rules and lines without a document

## Why it matters

Some bank lines have no invoice behind them: bank charges, interest, a
transfer to your savings account, a tax payment, salaries. These are booked
**directly to a ledger account**. Lines that come back every month can be
booked by a **rule**.

## Do it in Ledgerax

1. Open such a line under **To match**.
2. Use **book to an account** and pick the account, for example:
    * bank charges → *bank costs*;
    * transfer to savings → the savings account's ledger account;
    * corporate tax payment → *1800* (Vpb payable);
    * net salaries → *1830* (net wages payable).
3. Tick **Do this for similar lines** to save a rule, and confirm.
4. Next time, **Match all** applies the rule.
5. Manage rules under the **Rules** tab: **New rule**, edit or delete.

## Savings account

To keep a savings account in the books: first add an asset account in
*Bookkeeping → Chart of accounts* (**New account**), then under *Bank accounts*
click **New bank account** and pick that ledger account. Then upload its
statements too.

## Check yourself

<details><summary>Do rules run automatically when you upload?</summary>
No. Rules only run when you press Match all.
</details>

## Learn more

[Bank and reconciliation](../../help/bank.md)
