---
title: Correct a filed VAT return (suppletie)
summary: See which boxes of a filed return change, whether you need a separate suppletie, and copy the figures.
section: Accounting
order: 3
screens: [books:vat_corrections, books:vat_correction]
keywords: [suppletie, btw correctie, suppletie omzetbelasting, vat correction, belastingrente, tax interest, 1000 euro, supplementary return, correct vat return]
---

# Correct a filed VAT return (suppletie)

## What it is for

Sometimes an invoice or a bill turns up after its quarter's VAT return was
filed. The return you sent is then wrong, and the law asks you to correct it.
There are two ways:

* **€ 1.000 VAT or less** (to pay or to get back): include the correction in
  your **next regular VAT return**.
* **More than € 1.000 VAT**: file a separate **suppletie** (suppletie
  omzetbelasting) for the old quarter in Mijn Belastingdienst Zakelijk.

For a suppletie three dates matter:

* File within **8 weeks** after you found the error. If you had declared too
  little, filing late can lead to a fine.
* File within **3 months after the end of the year** you correct, and you pay
  no **tax interest** (belastingrente) on the amount.
* You can correct up to **5 years** back.

The suppletie form does not ask for differences. It asks for the **full
corrected amount** of every box, and the VAT you declared before.

## How to do it in Ledgerax

### See what changed

1. Book the forgotten document with its real date, as usual. Its quarter is
   final, so Ledgerax counts the VAT in your next open return for now.
2. Go to *Accounting → VAT returns* and open the tab **Suppletie helper**.
   Check: the old quarter is listed with the net VAT of the correction, and
   says *Next return is fine* or *Suppletie required*.
3. Click the quarter. The table **Box by box** shows for boxes 1a to 5g what
   you **previously filed**, the **corrected** amount and the **difference**.
   Boxes that change are marked.

### Up to € 1.000: the next return

1. Read the blue message: it names the boxes to adjust and the return that
   already includes the correction. You don't add anything by hand.
2. You may click **Save choice** to record it, but you don't have to.
3. Finalise and file that return as usual. Check: the correction disappears
   from the Suppletie helper.

### Above € 1.000: the suppletie

1. The old return must be marked *Filed*. If it isn't, open it and mark it.
2. Under **How will you declare it?** choose *In a separate suppletie*, enter
   the day you found the error and click **Save choice**. Check: your next
   return no longer includes these postings.
3. Click **Copy figures for Mijn Belastingdienst Zakelijk**, or download the
   **CSV** or **PDF** for your accountant.
4. Log in to Mijn Belastingdienst Zakelijk, open the suppletie form for the
   year and quarter, and fill in the figures. Submit.
5. Back in Ledgerax enter the date and the reference, and click **Mark
   suppletie filed**. Check: it moves to *Suppleties filed*, and the amount is
   on ledger account *VAT settlement* (1530).
6. When you have paid the assessment, open the bank line and link it to
   ledger account 1530.

### The year is already closed

You can't post in a closed year. Book the correction with a date in this
year. Then, in the Suppletie helper under **Add a posting with a later
date**, enter the posting number and the quarter it corrects.

## Good to know

* **Ledgerax never files a suppletie for you.** It prepares the figures; you
  or your accountant send them.
* Corrections of several quarters: the Belastingdienst does not say whether
  € 1.000 counts per quarter or for all of them together. Ledgerax takes the
  safe reading: a suppletie is required when one quarter, **or all open
  corrections together**, are above it. Ask a tax adviser when in doubt.
* You can't finalise the next return while a correction above € 1.000 has no
  choice yet. This prevents declaring the VAT in the wrong place.
* A new posting for the same quarter reopens the choice, so nothing slips in
  unnoticed.
* Filed by mistake? Open the filed suppletie and click **Undo filing**.
* Companies in a [VAT unity](vat-unity.md) correct the combined return; the
  helper does not work those out.
* Roles that can only read see the page and can download the files, but can't
  choose or mark anything.
