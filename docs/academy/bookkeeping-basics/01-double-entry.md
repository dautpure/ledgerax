---
title: Debit and credit in plain words
summary: Every transaction is written twice, and the two sides always balance.
minutes: 5
---

# Debit and credit in plain words

## Why it matters

**Double entry** means every transaction touches at least two accounts: where
the value goes (**debit**) and where it comes from (**credit**). The totals
of both sides are always equal. That is what makes bookkeeping checkable.

| Transaction | Debit | Credit |
|---|---|---|
| You invoice € 1.210 (incl. 21% VAT) | Receivables € 1.210 | Revenue € 1.000, VAT payable € 210 |
| The customer pays | Bank € 1.210 | Receivables € 1.210 |
| You pay rent € 800 | Rent (cost) € 800 | Bank € 800 |

A simple memory aid: **assets and costs grow on the debit side**; **debts,
equity and revenue grow on the credit side**.

## Do it in Ledgerax

1. Open any final invoice and look at its posting.
2. Go to *Bookkeeping → General ledger* and open the same entry. Check: total
   debit equals total credit.

## Check yourself

<details><summary>You buy a laptop for € 1.000 + € 210 VAT and pay at once from the bank. Which accounts?</summary>
Debit equipment (or costs) € 1.000 and input VAT € 210; credit bank € 1.210.
</details>

<details><summary>Can Ledgerax save an entry where debit and credit differ?</summary>
No. The database itself refuses an unbalanced entry.
</details>
