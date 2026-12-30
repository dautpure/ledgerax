---
title: Invoices
summary: Bill a customer with a legally correct, gap-free numbered invoice that posts itself to the books and the VAT quarter.
section: Sales
order: 4
screens: [sales:invoices, sales:create, sales:detail, sales:edit, sales:print, sales:pdf]
keywords: [factuur, facturen, verkoopfactuur, sales invoice, factuurnummer, debiteuren, receivable, finalise, qr-code, betaal-qr, payment QR]
---

# Invoices

## What it is for

An invoice is the legal document that tells your customer what to pay and
tells the Belastingdienst how much VAT you charged. Dutch rules require,
among other things:

* a **unique, consecutive number** without gaps;
* your name, address, KvK and VAT number, and the customer's name and
  address (plus their VAT number for reverse charge);
* the date, a description of what you delivered, the amount excluding VAT,
  the VAT rate and the VAT amount per rate.

Once sent, an invoice may not be changed; a mistake is corrected with a
[credit note](credit-notes.md). The VAT on the invoice belongs to the VAT
quarter of the invoice date, even if the customer pays later.

## How to do it in Ledgerax

### Create and send an invoice

1. Go to *Sales → Invoices* and click **New invoice**.
2. Pick the **customer**, the **invoice date**, optionally a **due date**
   (otherwise the customer's payment terms apply) and their reference, such
   as a purchase order number. A box shows what this customer owes you, how
   they pay and when this invoice will be due.
3. Add lines. Pick a **product or service** to fill in description, price,
   VAT rate and revenue account at once, or type them yourself. Prices are
   **excluding VAT**. **Add line** adds a row; tick the box at the end of a
   line to remove it.
4. Check the totals at the bottom: subtotal, VAT per rate and total.
5. Click **Save draft** to finish later, or **Save and finalise**.
   Check: the invoice now has a number like `2026-0001`, the status is
   *Open* and a **VAT quarter** is shown.
6. Click **Send by e-mail**, check the address and the text, and click
   **Send**. The PDF is attached for you. See
   [Send by e-mail](send-by-email.md).
   Check: *E-mail sent* is next to the status, with the date.

Do you send it yourself, for example through a customer's portal? Click
**Print / PDF** and then **Open as PDF**, and save the file.

### Send an invoice in Dutch or English

Customers in the Netherlands get a **Dutch** invoice, customers abroad an
**English** one. In English the amounts are written the English way
(`€ 1,250.00`), the month is written out and both countries are named.

* To always use one language for a customer, set **Invoice language** on the
  [customer](customers-and-suppliers.md).
* To change one invoice, pick the **Language** on the draft.

Ledgerax translates its own headings and the standard VAT remarks. Your line
descriptions and notes are printed as you typed them. The language is fixed
once the invoice is final. Invoices from before this feature stay in English.

Your logo, colours and closing text come from
[Invoice design](invoice-design.md).

### Let the customer pay with a QR code

The printed invoice has a **payment QR code**. The customer scans it with
their banking app and gets a filled-in transfer: your name and IBAN, the
amount and the invoice number. They only check it and approve. The money goes
straight to your bank account; there is no payment provider and no fee.

1. Fill in your **IBAN** under *Settings → Company details*. You do this once.
2. Finalise the invoice and click **Print / PDF**.
   Check: *Scan en betaal met uw bankapp* (in English *Scan to pay with your
   banking app*) is on the invoice, with the
   right amount and IBAN next to the code.

Not every bank app can read the code. According to a
[Dutch overview of July 2026](https://mijnqrcode.nl/blog/betaal-qr-code-maken),
ING, bunq, Knab and ASN Bank can, and Rabobank, ABN AMRO and Triodos can't.
The payment details stay next to the code, so those customers type them in as
usual.

There is no QR code on a draft, a credit note or a paid invoice, or when your
IBAN is empty or mistyped. The invoice screen tells you when the IBAN is the
reason.

### When the customer pays

1. Upload your bank statement (see [Bank and reconciliation](bank.md)).
2. On the invoice click **Find bank payment**, or open the bank line and link
   it. Check: the invoice shows **Paid**.

### When the customer doesn't pay

Open the **Overdue** tab and click **Draft reminder**, or **Draft all
overdue**. See [Payment reminders](payment-reminders.md).

### Attach supporting documents

Use the **Attachments** card on the invoice for the customer's purchase order,
a signed timesheet or proof of delivery. Once the invoice is finalised these
files are kept for 7 years. See [Attachments and documents](documents.md).

## What happens when you finalise

Finalising cannot be undone. It:

* gives the invoice the next number in the year's series. Numbers are
  gap-free and never reused;
* posts it to the general ledger: accounts receivable (debit) against revenue
  and VAT payable (credit);
* links it to the **VAT quarter** of its date. If that quarter's return is
  already final, the invoice is reported in the next open quarter.

## What to check

* Your company details (name, address, KvK, VAT number, IBAN) on the printed
  invoice. Fill them in under [Company details](company-details.md).
* Reverse-charged invoices need the customer's VAT number and print the
  mandatory *"VAT reverse-charged"* text.
* The **Credit check** card on a draft: it warns when the customer is over
  their credit limit or pays late. It never stops you from invoicing.
* The *Overdue* tab: invoices past their due date that are not paid.

## Good to know

* The QR code does not mark the invoice as paid. That happens when you upload
  the bank statement and match the payment.
* If the customer already paid part of the invoice and you linked that
  payment, a new print asks for the amount that is **still open**.
* VAT is calculated per rate on the total of the lines, as Dutch invoices
  normally show it.
* New lines start at the customer's usual rate; for foreign customers that
  rate wins over the item's rate. Rates are managed under
  [Tax rates](tax-rates.md).
* Drafts can be deleted; time entries on a deleted draft become unbilled
  again.
* *Paid another way* → **Mark paid** is only for a payment that will never
  show on a bank statement, such as cash.
* Same invoice every month? Click **Make recurring** on a final invoice. See
  [Recurring invoices](recurring-invoices.md). An accepted [quote](quotes.md)
  becomes a draft invoice with one click.
* **Credit** on a final invoice starts a [credit note](credit-notes.md).
