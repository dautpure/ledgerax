# Invoices

*Sales → Invoices* lists your sales invoices with tabs for drafts, open,
overdue and paid invoices, and a total of the final invoices shown.

## Creating an invoice

1. **New invoice**, pick the customer, the invoice date and (optionally) a
   due date and their reference (purchase order).
2. Add lines: description, quantity, price **excluding VAT**, VAT code and,
   if you want, a specific revenue account (otherwise one is picked from the
   VAT code). **Add line** adds a row; tick the box at the end to remove one.
3. **Save draft** to finish later, or **Save and finalise**.

VAT is calculated per rate on the total of the lines, which is how Dutch
invoices are normally shown.

## Finalising

Finalising cannot be undone. It:

* gives the invoice the next number in the year's series (`2026-0001`, ...).
  Numbers are gap-free and never reused, as Dutch law requires;
* posts it to the general ledger: accounts receivable against revenue and
  VAT payable;
* links it to the **VAT quarter** of its date, so it shows up in that
  quarter's VAT figures. A quarter that has been filed accepts no new
  invoices.

Reverse-charged invoices need the customer's VAT number and print the
mandatory "VAT reverse-charged" text.

## After finalising

* **Print / PDF** opens a printable invoice with your company details
  (set them under *Settings → Company details*): name, address, KvK, VAT
  number and IBAN. Use your browser's *Save as PDF*.
* **Record payment** books the amount from receivables to the bank. In
  phase 3 this happens automatically when the bank transaction is matched.
* **Credit** starts a credit note to correct the invoice (see
  [Credit notes](credit-notes.md)).

Drafts can be deleted; time entries on a deleted draft become unbilled again.
