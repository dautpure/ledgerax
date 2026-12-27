---
title: Customers and suppliers
summary: Keep the organisations you sell to and buy from, with the country and VAT number that decide the VAT on every line.
section: Sales
order: 1
screens: [crm:customers, crm:suppliers, crm:create, crm:detail, crm:edit, crm:person_create]
keywords: [klant, leverancier, relatie, contact, debiteur, crediteur, vat number, btw-nummer, payment terms]
---

# Customers and suppliers

## What it is for

Who you trade with decides how you invoice and which VAT applies:

* a **Dutch** customer pays Dutch VAT (usually 21%);
* an **EU business** with a valid VAT number gets the invoice **without VAT**
  (reverse charge, *btw verlegd*), and you report the sale in box 3b and on
  the ICP listing;
* an EU **consumer** (no VAT number) pays Dutch VAT, or the VAT of their own
  country under the [one-stop shop](oss.md);
* a customer **outside the EU** gets an export or service invoice at 0%.

Recording each relation once, with country and VAT number, lets Ledgerax pick
the right VAT on every invoice and bill. It also holds payment terms (when an
invoice is due) and a default hourly rate for timesheets.

## How to do it in Ledgerax

1. Go to *Sales → Customers* (or *Purchases → Suppliers*) and click **New
   customer** (**New supplier**).
2. Enter the **name** and **country**. For an EU business also enter the
   **VAT number**; reverse charge needs it.
3. Set the **payment terms** in days (for example 14 or 30) and, for
   customers you bill by the hour, the **default hourly rate**.
4. Click **Save**. Check: the contact page opens and shows the details.
5. Under *People* click **Add person** for the people you deal with there and
   mark one as primary.

### Keep contracts with the contact

Open the customer or supplier and use the **Attachments** card for contracts,
framework agreements, a KvK extract or a signed order. Check: the file is
listed. See [Attachments and documents](documents.md).

## What to check

* New invoice lines start at the rate that fits the customer: 21% for Dutch
  customers, reverse charge for EU businesses with a VAT number, export for
  customers outside the EU.
* The contact page shows their invoices, bills and **unbilled time**, with an
  **Invoice this time** button.

## Good to know

* One contact can be both a customer and a supplier.
* Untick **Active** to archive a contact. It stays in the books and on old
  documents but no longer appears in pickers.
* Missing VAT numbers of EU customers show in red on the ICP listing of the
  quarter. See [ICP listing](icp-listing.md).
