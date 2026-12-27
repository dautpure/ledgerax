---
title: Bills
summary: Record supplier invoices you pay by bank transfer, reclaim their VAT, and see what you still owe.
section: Purchases
order: 1
screens: [purchases:bills, purchases:bill_create, purchases:bill_detail, purchases:bill_edit]
keywords: [e-factuur, scannen, inkoopfactuur, inkoop, leverancier, crediteuren, payable, voorbelasting, input vat]
---

# Bills

## What it is for

A **bill** (inkoopfactuur) is an invoice you receive from a supplier. Booking
it does three things: the cost lowers your profit, the VAT on it is
**input VAT** (voorbelasting) that you deduct on your VAT return, and the
amount becomes a debt to the supplier until you pay. You may only deduct VAT
when you have a proper invoice in the company's name, so keep the PDF.

## How to do it in Ledgerax

1. Go to *Purchases → Bills* and click **New bill**.
2. Pick the **supplier**, type **their invoice number** and the **date on
   their invoice**.
3. Add a line per cost: description, **cost account**, **VAT rate** and the
   amount **excluding VAT**. Picking a [product or service](products-and-services.md)
   fills these in; picking a cost account switches the VAT to that account's
   usual rate (meals 9%, insurance no VAT). You can change everything.
4. Compare the total with the supplier's invoice.
5. Click **Save and approve** (or **Save draft** to finish later).
   Check: the bill is *Open* and shows its **VAT quarter**.

### Pay it

1. Pay the supplier from your bank.
2. After uploading the statement, click **Find bank payment** on the bill,
   or link the bank line by hand (see [Bank and reconciliation](bank.md)).
   Check: the bill shows **Paid**.

### Got the invoice as a PDF, photo or e-invoice?

Put it in the [Receipt inbox](receipts.md) instead of typing it: Ledgerax reads
the supplier, number, dates and VAT, and **Book as: Bill** creates and approves
the bill with the file attached. E-invoices (UBL XML) are read exactly.

### Attach the supplier's invoice

1. In the bill form, pick the PDF, e-invoice (XML) or scan under
   **Supplier's invoice** before you save. Or open the bill later and use the
   **Attachments** card.
   Check: the file is listed in the card.
2. Once the bill is approved the file is proof for your VAT deduction and is
   kept for 7 years. A wrong file can be removed within 24 hours. See [Attachments and documents](documents.md).

## What approving books

Costs and input VAT (debit) against accounts payable (credit), in the VAT
quarter of the bill date.

## Good to know

* Ledgerax refuses the same supplier invoice number twice, so a bill can't be
  booked double.
* **EU supplier**: use *Purchase from EU business, reverse charge*. The bill
  has no VAT to pay; Ledgerax declares the 21% VAT (box 4b) and deducts it
  again (box 5b) for you.
* Under the [KOR](kor.md), or without VAT rights, VAT can't be deducted:
  Ledgerax adds it to the cost. Reverse-charged VAT is then still owed.
* *Paid another way* → **Mark paid** is only for a payment that will never
  show on a bank statement.
* Paid on the spot with a card or cash? Use [Expenses](expenses.md) instead.
