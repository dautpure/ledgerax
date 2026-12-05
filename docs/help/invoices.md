# Invoices

*Sales → Invoices* lists your sales invoices with tabs for drafts, open,
overdue and paid invoices, and a total of the final invoices shown.

## Creating an invoice

1. **New invoice**, pick the customer, the invoice date and (optionally) a
   due date and their reference (purchase order).
2. Add lines. Pick a **product or service** to fill in the description,
   price, VAT rate and revenue account in one go, or type them yourself.
   Everything an item fills in can still be changed on the line. Prices are
   **excluding VAT**. Without a revenue account, one is picked from the VAT
   rate. **Add line** adds a row; tick the box at the end to remove one.
3. **Save draft** to finish later, or **Save and finalise**.

VAT is calculated per rate on the total of the lines, which is how Dutch
invoices are normally shown.

New lines start at the customer's usual rate: 21% for Dutch customers,
reverse charge for EU businesses with a VAT number, export for customers
outside the EU. For those foreign customers the customer's rate also wins
over the rate of a picked item. The rates themselves are managed under
*Settings → Tax rates*.

## Finalising

Finalising cannot be undone. It:

* gives the invoice the next number in the year's series (`2026-0001`, ...).
  Numbers are gap-free and never reused, as Dutch law requires;
* posts it to the general ledger: accounts receivable against revenue and
  VAT payable;
* links it to the **VAT quarter** of its date, so it shows up in that
  quarter's VAT figures. If that quarter's return is already final, the
  invoice is reported in the next open quarter instead.

Reverse-charged invoices need the customer's VAT number and print the
mandatory "VAT reverse-charged" text.

## After finalising

* **Print / PDF** opens a printable invoice with your company details
  (set them under *Settings → Company details*): name, address, KvK, VAT
  number and IBAN. Use your browser's *Save as PDF*.
* The **Bank** card shows the payment. Press **Find bank payment** to link
  the bank line that fits, or pick one of the possible lines (see
  [Bank and reconciliation](bank.md)). *Paid another way* is only for a
  payment that will never show on a bank statement, such as cash.
* **Credit** starts a credit note to correct the invoice (see
  [Credit notes](credit-notes.md)).

Drafts can be deleted; time entries on a deleted draft become unbilled again.
