---
title: Upload a bank statement
summary: Download a statement from your bank and upload it without creating doubles.
minutes: 4
---

# Upload a bank statement

## Do it in Ledgerax

1. In your online banking, download the transactions for the period as
   **CAMT.053** or **MT940** if your bank offers it, otherwise as **CSV**.
2. Go to *Bookkeeping → Bank & reconciliation* and click **Upload statement**.
3. Pick the **bank account** and drag the file onto the dashed box.
4. Click **Upload and auto-match**, or **Upload only** to link nothing yet.
5. Check: the message says how many lines were imported and matched; the rest
   is under **To match**.
6. Check: under *Recent uploads* the **Closing balance** column says **No lines
   missing** (or **Starting point** for your first statement).

## Good to know

* CAMT.053 and MT940 carry the balance at the bank. If a period is missing, the
  upload page says for how much.
* The file itself is kept for 7 years; click its name to download it.
* Overlapping periods are fine: lines you uploaded before are skipped.
* A file for a different IBAN is refused, so you can't upload into the wrong
  account.
* Wrong file? **Remove** the upload on the same page, as long as none of its
  lines is linked yet.
* Another bank: download the **Ledgerax CSV template** from the upload page.

## Check yourself

<details><summary>You uploaded October and December. The column says € 1.200 missing. What do you do?</summary>
Upload November. The amount is the total of the lines between the two statements.
</details>

<details><summary>You uploaded January, then upload January to March. Do the January lines appear twice?</summary>
No. Lines uploaded before are skipped.
</details>
