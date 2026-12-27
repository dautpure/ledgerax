---
title: Rules and lines without a document
summary: Bank charges, interest, tax payments, transfers to savings and recurring direct debits.
minutes: 5
---

# Rules and lines without a document

## Why it matters

Some bank lines have no invoice behind them: bank charges, interest, a tax payment, salaries. These are booked
**directly to a ledger account**. Lines that come back every month can be
booked by a **rule**.

## Do it in Ledgerax

1. Click such a line under **To match**.
2. Use **Book to an account instead** and pick the account, for example:
    * bank charges → *bank costs*;
    * corporate tax payment → *1800* (Vpb payable);
    * net salaries → *1830* (net wages payable).
3. Tick **Create an auto-match rule for this counterparty** to save a rule, and
   click **Book**.
4. Next time, **Run auto-match** applies the rule.
5. Manage rules under the **Matching rules** tab: **New rule**, edit or delete.

## Savings account

To keep a savings account in the books: first add an asset account in
*Bookkeeping → Chart of accounts* (**New account**), then under *Bank accounts*
click **Register bank account** and pick that ledger account. Then upload its
statements too.

A transfer to savings is on both statements but happened once. Open the line,
choose **Transfer between your own accounts**, pick the savings account and click
**Book as transfer**, or confirm the suggestion when both statements are in.
Both sides pass through *1190 Money in transit*. Check: the grey *in transit* bar
disappears once both lines are linked.

## Check yourself

<details><summary>Do rules run automatically when you upload?</summary>
Only if you click Upload and auto-match. Upload only links nothing; you can run auto-match later.
</details>

<details><summary>€ 2.500 has been in transit for three weeks. What is likely wrong?</summary>
The statement of the other account isn't uploaded, or its line isn't linked yet.
</details>

## Learn more

[Bank and reconciliation](../../help/bank.md)
