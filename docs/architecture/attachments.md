# Attachments

One generic model, `ledgerax.attachments.models.Attachment`, keeps every
uploaded file (supplier invoices, receipts, contracts, filings) with the record
it proves. There are no per-module file models.

## Data model

| Column | Purpose |
| --- | --- |
| `account_id`, `company_id` | Tenant (RLS) and the company that owns the record |
| `content_type_id`, `object_id` | The record (generic relation) |
| `file` | Storage key `attachments/<account>/<company>/<yyyy>/<mm>/<uuid><ext>`; never the user's name |
| `name`, `mime_type`, `size`, `sha256` | Original name; type from the extension; hash proves the file is unchanged |
| `retain_until` | 31 December, 7 years after the upload year |
| `removed_at`, `removed_by` | "Remove" only hides; the file is kept |

## Folders and tags

`Folder` (per company, RLS, `parent` for nesting up to `MAX_FOLDER_DEPTH` = 8,
names unique per level case-insensitively) and `tags` (`ArrayField`, GIN
index) on both `Folder` and `Attachment`. Folder and tags are organisational
only: the retention trigger does not protect them, so files on booked records
can be re-filed. Logic in `ledgerax/attachments/folders.py`; deleting a folder
needs it empty. Customer/supplier contacts are labelled by role
(`Target.describe`) and the archive filter splits them.

## Which records

`ledgerax/attachments/registry.py` lists every record type that takes files
(`TARGETS`), with:

* `is_final(obj)`: the record is booked (approved bill, finalised invoice,
  posted expense, bank line, finalised VAT return, closed year, booked
  dividend or pay run, done compliance task). Files on a final record can be
  removed only within 24 hours of upload (`services.GRACE`).
* `companies(obj)`: which active companies may see it (a management agreement
  is shared by provider and client).
* `payroll`: only `TenantContext.sees_payroll` roles may open the files.

To add attachments to a new screen: add a `Target`, then
`{% load attachments %}{% attachments_card obj %}` in the template, and a line
in the screen's help page.

## Rules and where they are enforced

* **Tenant isolation**: RLS on `attachments_attachment`
  (`account_id = ledgerax_current_account()`), plus a company and payroll
  check in every view (`views.may_open`). Downloads always stream through the
  app; there are no public or pre-signed S3 links.
* **Retention**: the trigger `attachments_protect` refuses to delete a row
  before `retain_until`, and refuses changes to the file, hash, record,
  company or upload time (only the note and "removed" may change). Platform
  tasks with the RLS bypass (migrations, demo purge) are exempt.
* **Storage**: `STORAGES["attachments"]` is the S3 documents bucket when
  `DOCUMENTS_BUCKET` is set (staging and production), else the local disk.
  The bucket has versioning and S3 Object Lock with a default retention of
  7 years: `GOVERNANCE` on staging, `COMPLIANCE` in production
  (`infra/cdk.json`). Even an AWS admin cannot delete a production file early.
* **Uploads**: extension allow-list with magic-byte check (`services.FILE_TYPES`),
  20 MB per file, 10 files per upload, the same file (SHA-256) only once per
  record. PDFs and common images open inline with `nosniff`; everything else
  downloads.
* **Audit**: `attachment.add` and `attachment.remove` events.
