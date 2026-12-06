---
title: Attachments and documents
summary: Attach PDFs, scans and photos as proof to any record, file them in folders with tags, and find every file of a company in one place.
section: Bookkeeping
order: 3
screens: [attachments:archive]
keywords: [map, mappen, folder, tag, label, bijlage, bijlagen, bewijs, bonnetje, scan, pdf, documenten, archief, bewaarplicht, proof, attachment, upload, receipt]
---

# Attachments and documents

## What it is for

Dutch law (the *bewaarplicht*) requires a company to keep its records for
**7 years**: every purchase invoice and receipt, a copy of every sales
invoice, bank statements, contracts, filings and the resolutions behind them.
Without the supplier's invoice the Belastingdienst can refuse the VAT you
deducted, and without a copy of an employee's ID you can be fined.

In Ledgerax you keep that proof **on the record it belongs to**: the scan of a
bill on the bill, the receipt on the expense, the signed contract on the
customer, the KvK extract on the company. Every record that needs proof has an
**Attachments** card:

| Where | What to attach |
| --- | --- |
| Company details | Deeds, articles of association, KvK extract, UBO proof, insurance policies |
| Customers and suppliers (shown as *Customer* or *Supplier*) | Contracts, framework agreements, KvK extract |
| Employees | Copy of ID (required), signed contract, loonheffingen form |
| Shareholders | Share register extract, transfer deed |
| Bills | The supplier's invoice (PDF, e-invoice XML or scan) |
| Expenses | The receipt (photo or scan) |
| Invoices and credit notes | Purchase order, signed timesheet, proof of delivery |
| Bank lines | Payment proof, loan statement |
| Journal entries | The source document behind a manual booking |
| VAT returns | Filing confirmation, assessment, payment proof |
| Year-end | Signed annual accounts, adoption resolution, KvK filing receipt |
| Corporate tax (Vpb) | Returns and (provisional) assessments |
| Dividends | Signed resolution, distribution test, dividend tax return |
| Payroll month, customary salary, management fee | Wage tax receipt, benchmark evidence, signed agreement |
| Compliance calendar tasks | Proof the task was done, e.g. the insurance policy |

The **Documents** screen holds every file of the active company. Organise it
the way your accountant would: **folders** (and folders inside folders, up to
8 levels, e.g. *Tax → 2026 → VAT*) and **tags** on files and folders (e.g.
*insurance*, *2026*, *Brenntag*). A file always stays attached to its record;
the folder and tags only help you find it.

## How to do it in Ledgerax

### Attach a file

1. Open the record, for example a bill.
2. In the **Attachments** card click **Choose files** and pick one or more
   files. Accepted: PDF, JPG, PNG, HEIC, TIFF, e-invoice XML, Word, Excel,
   e-mail files; up to 20 MB each.
3. Optional: type a note, such as *Signed copy*, tags separated by commas,
   and pick a **folder** (once the company has folders).
4. Click **Attach**.
   Check: the file is listed with its size, date, your name, folder and tags.

On a **new bill** or **new expense** you can pick the supplier's invoice or
the receipt straight away in the form, before you save.

### Open, find or remove a file

* Click the file name to open it. PDFs and photos open in the browser; other
  files are downloaded.
* *Accounting → Documents* opens at the top level: your folders and the files
  not yet in a folder. Click a folder to open it; the path above the list
  takes you back up. Tick **All files** to see every file of the folder and
  the folders below it.
* Filter by record type (customer, supplier, bill, ...), type a **tag**, or
  search by file name or note. Click a tag anywhere to see everything with
  that tag. Click the record to jump to it.
* **Remove** takes a file off a record that is not booked yet (a draft bill or
  invoice, a contact, an employee). Removed files stay in the archive: tick
  **Show removed files** to see them, with who removed them and when.
* Once a record is **booked** (approved bill, finalised invoice, posted
  expense, bank line, finalised VAT return, closed year), its files are proof.
  You can still remove a wrong file **within 24 hours** of adding it; after
  that it shows a lock and is kept until the date in *Kept until*.

### Folders and tags

1. In *Documents*, open the folder you want to work in (or stay at the top).
2. Click **New folder**, type a name and optional tags, and click
   **Create folder**. Check: you are now inside the new folder.
3. To file documents: tick them in the list, pick the folder under **Move
   ticked files to** and click **Move**. Or click **Edit** next to one file
   (also on a record's Attachments card) to set its folder, tags and note.
4. To rename, move or tag a folder: open it and click **Rename, move or
   tag**. A folder can only be deleted when it holds no folders or files.
5. **Upload** in *Documents* adds files that belong to the company as a whole
   (statutes, policies) straight into the open folder. Proof for a bill,
   expense or invoice belongs on that record: upload it there.

Moving a file or changing its tags never changes the file, the record it
proves or how long it is kept, so this works on booked records too.

## Good to know

* Files are stored in the Ledgerax documents vault on AWS in Frankfurt
  (eu-central-1) under a 7-year lock; in production nobody can lift it, not
  even the Ledgerax team. Removing a file in the app only hides it.
* The same file can't be attached twice to one record.
* Only users of the company can open its files. Salary-related files (employees,
  payroll, management fee) are visible only to owners, accountants and customer
  admins, the same people who see [payroll](payroll.md).
* Read-only users can open files but not add or remove them.
* Adding, removing, moving and re-tagging files, and folder changes, are recorded in the [activity log](activity-log.md).
