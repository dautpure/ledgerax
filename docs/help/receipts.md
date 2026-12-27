---
title: Receipt inbox
summary: Snap or upload receipts and supplier invoices; Ledgerax reads them, checks them and books them as expenses or bills after you confirm.
section: Purchases
order: 0
screens: [receipts:inbox, receipts:review]
keywords: [bonnetje, kassabon, scannen, foto, receipt scanning, e-factuur, UBL, inbox, AI]
---

# Receipt inbox

## What it is for

Typing receipts in is slow and easy to get wrong. The **receipt inbox** lets
you take a photo of a receipt (or upload a PDF or e-invoice) the moment you
get it. Ledgerax suggests the cost account, checks the sums, and waits for you to confirm. **Nothing is
booked until you press Book.**

How it is read:

* **E-invoices** (UBL XML, also when embedded in a PDF) are read exactly,
  field by field. They never count as an AI scan.
* **Photos and PDFs** are read by AI (Claude, running in Ledgerax's own AWS
  account in the EU) **if AI reading is on for your account**. It is off until
  you ask for it; then you type the supplier, date, total and VAT rate in
  yourself. When it is on, your plan includes a number of AI scans per month
  (Core 50, Advanced and Enterprise unlimited); the inbox shows how many you
  used. See [Plan](plan.md).

## How to do it in Ledgerax

### Ask for AI reading

1. Go to *Purchases → Receipt inbox*. The card **AI reading** shows *Off*.
2. Click **Ask for AI reading**. Check: the card says when you asked, with the
   number of your [service request](service-requests.md).
3. Ledgerax support switches it on for all companies in your account. Check:
   the card changes to **AI scans this month**.
4. Receipts that were already in the inbox are not read by themselves: open one
   and click **Read again**.

You can't switch it on or off yourself. To have it switched off again, file a
service request.

### Add and book a receipt

1. Go to *Purchases → Receipt inbox*.
2. Click **Take photo** (on a phone this opens the camera), or drop files on
   the upload area. Check: the receipt shows under *To review*, for a few
   seconds as **Reading…**.
3. Click the receipt. The file shows on the left, the details on the right.
4. Check the **details** against the receipt, or type them in when AI reading
   is off. Fields the AI found hard to
   read are listed under *Checks*; correct them and tick *I checked the
   highlighted fields*.
5. Under **Cost and VAT**, pick the **VAT rate**. You only type the *Total
   including VAT*; Ledgerax works out the amount excluding VAT and the VAT,
   and shows them under the line. Check: they match the receipt.
6. Check the **cost account** per line. It is the account you used last
   time for this supplier; a new supplier gets *General costs* (or *Meals
   and representation* for 9% VAT).
7. Choose **Book as**:
    * *Expense: already paid*, and **Paid from** (company bank, cash, or
      privately). A receipt with 21% and 9% items becomes two expenses, one
      per VAT rate.
    * *Bill: still to pay*. The supplier is added to your suppliers if it is
      new, and the bill is approved.
8. Click **Book**. Check: the next receipt to review opens, and the booked
   one is under *Booked* with links to its expenses or bill. The photo is
   attached to each as proof.

### A receipt with two VAT rates

1. Click **Add another VAT rate**. An amount column appears.
2. On the first line, type the amount **including VAT** for that rate.
3. Leave the amount on the last line empty: it gets the rest of the total.
   Pick its rate and cost account.

Added a line by mistake? Tick the box at the end of the line. It is removed
when you save.

### The VAT on the receipt is a cent different

Shops often round per item. Click **Correct the VAT** under the line and type
the VAT printed on the receipt. That amount is booked. When Ledgerax read
another VAT amount than it would calculate, the amount it read is already
filled in. If you change the total or the rate afterwards, the VAT is worked
out again.

### Reverse charge, no VAT and the KOR

| Situation | What Ledgerax does |
|---|---|
| Reverse-charged VAT (a foreign supplier, or *btw verlegd*) | There is no VAT on the receipt: the whole total is the cost. You declare the VAT yourself and deduct it again. |
| No VAT or 0% | The whole total is the cost. |
| You use the small business scheme (KOR) | You can't deduct the VAT, so it is part of the cost. |

### What the checks mean

| Check | What to do |
|---|---|
| Lines don't add up to the total | Correct a line or the total; booking is blocked until they match. |
| VAT is not the rate times the amount | Usually rounding per item on the receipt. Look again; you can still book. |
| Possible duplicate | Open the other one. If it is the same receipt, **Reject** this one as *Duplicate*; if not, press **Not a duplicate**. |
| Possible duplicate: Bill … | The supplier's invoice number is already on a bill, even if the amount or date differs. Reject this one, unless the supplier used the number twice. |
| VAT quarter already final | The VAT goes into the next open quarter. |
| The AI doubts that this is a receipt or invoice | The details it read are filled in anyway. Look at the file: book it if it is a real receipt, **Reject** it if it is something else. |
| This is a credit note | The supplier gives money back, so the amounts are negative. Check them, and choose **Book as** *Bill*. |
| This looks like a payment reminder | The invoice itself should be in your books. **Reject** the reminder; if you never got the invoice, ask the supplier for it. |
| This looks like a quote, order or pro forma | There is nothing to book yet. **Reject** it and wait for the invoice. |
| VAT number format | Only the format is checked, not the EU VIES register. |

### Paid from the company bank

After you upload the bank statement, the bank line suggests the expense. A
receipt booked as two expenses is suggested as one match for the total.

## Made a mistake?

* Before booking: correct the fields and click **Save**, or **Read again**.
* A private purchase or not a receipt: choose a reason and click
  **Reject**. The file is kept.
* After booking: void the expense (or work with the bill) as usual; the
  receipt stays in *Booked* as a record.

## Good to know

* The AI never books anything by itself and never sees other companies'
  receipts. What it read is stored with the receipt.
* A file the AI read counts as a scan, also when it turns out not to be a
  receipt. A reading that failed doesn't count.
* When the month's AI scans are used up you see a warning. Receipts are
  still read.
* Only euro receipts can be booked from the inbox. Enter foreign currency
  receipts as an expense with the euro amount from your bank.
* You can also forward receipts by e-mail: see [Receipts by e-mail](receipts-by-email.md).
