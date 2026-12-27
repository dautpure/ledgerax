# Demo data

For development and staging only. Production settings hard-disable it.

* **Platform area**: `/platform/` → *Development tools* → *Demo data*.
  *Generate* creates demo accounts. *Delete all demo data* removes them. To
  look inside one, use *Support → Log in as* (read-only).
  Both buttons run in the background (`ledgerax/demo/jobs.py`) because
  generating takes longer than the 30 seconds a web request may run on
  staging. The page shows *Working on it* and refreshes every 5 seconds until
  the job ends, then shows what it did or why it failed. One job runs at a
  time; a job cut off by a deploy stops blocking the buttons after 15 minutes.
* **Command line**: `python manage.py seed_demo --accounts 3` and
  `python manage.py purge_demo`.

Each demo account is a Dutch group: a holding B.V. with one or two operating
B.V.s (fake KvK and VAT numbers), an owner (who is also the customer admin),
a member, an accountant and a read-only user. Demo users sign in
with password `ledgerax-demo`.

Only rows flagged `is_demo` are deleted. Real accounts and users are never
touched, even if a real user was linked to a demo account (only that link goes).
Each operating B.V. also gets about four months of books
(`ledgerax/demo/books_demo.py`): customers in the Netherlands, Germany,
Belgium and the UK, suppliers including an EU one, daily timesheets invoiced
month by month, paid, open and overdue invoices, a credit note, a draft
invoice, monthly bills (the latest still open) and expenses paid by bank, cash
or privately. All of it is posted to the ledger, so the dashboard, the trial
balance and the VAT quarters show real figures.

`ledgerax/demo/bank_demo.py` then finalises the VAT quarters that have
ended, imports a CAMT.053 bank statement with the customer receipts,
supplier payments, expenses, bank charges and the VAT payment, and presses
*Run auto-match* once, and then uploads a newer MT940 file without matching it, so there
are suggestions to confirm. A savings account with its own statement shows one
finished transfer and one still in transit. The statement balances agree with
the books once every line is matched. A few lines stay unmatched on purpose. The holding and the
first operating B.V. form a VAT unity.

`ledgerax/demo/quotes_demo.py` adds six quotes per operating company, one in
each status, and three recurring invoices; the monthly one is due today and has
made its first draft.

`ledgerax/demo/attachments_demo.py` attaches small generated PDFs (marked
*DEMO DOCUMENT*) to a few bills and expenses, one customer and each
operating B.V. *Delete all demo data* removes the attachment rows; on staging
the files themselves stay in the documents bucket until its Object Lock
(governance mode) expires or an AWS admin removes them with the governance
bypass. They are a few hundred bytes each.

As later modules arrive, each adds its own demo data to the generator.
