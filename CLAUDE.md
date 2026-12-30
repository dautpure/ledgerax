# Ledgerax: conventions for Claude Code and humans

Ledgerax is a Django 6 + HTMX + Tailwind app on AWS (ECS Fargate, RDS
PostgreSQL, Cognito) for Dutch freelancers and small companies. Roadmap:
8 phases; the ledger is the core and every module posts to it.

## Non-negotiables

- **Money is `Decimal`**, never `float`. Store amounts in `DecimalField(max_digits=18, decimal_places=2)`;
  round with `ROUND_HALF_UP` only at presentation or where the law says so.
- **Every posting is balanced**: a journal entry's debits equal its credits, enforced in code and by a DB constraint/trigger.
- **Every function, class and module has a Google-style docstring.** CI fails below 100% (`interrogate`) and on
  ruff `D` rules. Docstrings feed the generated docs and, later, the AI assistant.
- **Every user-facing screen has a help page** in `docs/help/`: front matter (`screens:` = its URL names, for the
  contextual Help button), then the business process in plain words, then exact clicks and what to check. Add an
  academy lesson in `docs/academy/` for new processes. See `docs/architecture/help-center.md`.
- **Tenant isolation is in the database.** Every tenant table inherits `TenantModel` (has `account_id`), and its
  migration enables RLS with `ledgerax.core.rls.enable_rls_sql`. Add an isolation test. Use `bypass_rls()` only for
  platform work (migrations, admin console, demo tools).
- **Never run the app or tests as a PostgreSQL superuser**: superusers ignore RLS (`test_db_role_is_subject_to_rls`).
- **Migrations are expand/contract** so the previous release still runs against the new schema (rollback by tag).
- **Demo data**: each new module extends `ledgerax/demo/services.py` so `seed_demo` covers it; demo rows hang off
  `is_demo` accounts so `purge_demo` removes them. Demo tools are off in production.
- **Audit**: changes to important models are recorded (`ledgerax.core.audit.AUDITED_MODELS` or `audit.record`).
- **UI**: compose the component classes in `assets/app.css` (`btn`, `card`, `table`, `badge-*`, `input`); tokens
  come from the Gemini design brief (`docs/design/gemini-design-brief.md`). Money right-aligned, `tabular-nums`,
  formatted with the `eur` filter (`€ 1.250,00`). No third-party CDNs (GDPR); assets are self-hosted.

## Roles

- **Platform admin** (`is_staff`, e.g. info@forcelocker.com) works only under `/platform/` (the Django admin) and
  is never linked to a customer account; customer screens redirect there.
- **Customer admin** (`AccountUser.is_admin`) sees every company in their account; **users** see only companies
  with a `Membership`. "Log in as" is read-only and audited; `LEDGERAX_PLATFORM_LOGIN_AS` turns off the platform one.
- Staging sends all mail to `LEDGERAX_EMAIL_REDIRECT_TO` (`ledgerax.core.mail`).

## Commands

```bash
uv sync && npm install && npm run build
uv run pytest                      # needs Postgres; see docs/getting-started.md
uv run ruff check . && uv run ruff format --check . && uv run mypy . && uv run interrogate -c pyproject.toml .
uv run mkdocs build --strict
cd infra && npx aws-cdk@2 synth -c imageTag=dev
```

## Layout

- `config/settings/{base,dev,test,deployed,staging,prod}.py`
- `ledgerax/core`: RLS helpers, `pdf.py` and `csv_export.py` for downloads, audit log, health check, `migrate_locked`
- `ledgerax/users`: e-mail `User`, Cognito OIDC backend
- `ledgerax/tenancy`: `Account`, `Company`, `AccountUser`, `Membership`, tenant middleware, customer admins
  (`admins.py`: an existing user flagged `is_admin`, never an extra login) and read-only "log in as" (`impersonation.py`)
- `ledgerax/plans`: pricing plans and features (platform tables, no RLS)
- `ledgerax/demo`: factories, `seed_demo` / `purge_demo`, admin buttons
- `ledgerax/books`: chart of accounts, VAT codes and quarters, per-company `TaxRate`s (`books/tax.py`; lines copy
  the percentage when saved), `post_entry` (the only way to write to the ledger), reports,
  and the XAF 4.0 audit file (`audit_file.py`, schema in `books/tests/schemas`)
- `ledgerax/catalog`: products and services (`Item`) with default price, tax rate and account for line prefill
- `ledgerax/quotes`: quotes with a public accept page (`public.py`, link = account id + secret, no RLS bypass);
  `ledgerax/recurring`: schedules that make invoices (`run_daily_jobs`, 06:00 UTC; one run per date). Lines of both
  extend `sales/lines.py` `SalesLine`; `copy_lines` turns them into invoice lines
- `ledgerax/outbox`: e-mails invoices (PDF from `sales/pdf.py`, keep it equal to `sales/print.html`), quotes (link) and
  reminders to customers. `services.send` is the only way out, only after a click, once per form key. Mailer `customers`
  (`core/ses.py` on AWS); delivery reports come back signed at `/outbound/events/` and update `SentMail`
- `ledgerax/crm`: customers and suppliers; `ledgerax/sales`: invoices and credit notes (`layout.py` builds the
  `PrintDocument` that `sales/print.html` prints, `texts.py` the Dutch/English texts, `InvoiceSettings` the design,
  `credit.py` the credit check, `reminders.py` the reminder texts); `ledgerax/timesheets`: time to invoice;
  `ledgerax/purchases`: bills and expenses; `ledgerax/bank`: statement import (CSV, CAMT.053, MT940; `statement_files.py`), bank
  links (`BankMatch`), transfers via 1190 Money in transit, balance checks (`reconcile.py`) and the Match buttons
  (never automatic, never overwrite a link). VAT returns, locking and btw-eenheid live in
  `books/vat_return.py`, corrections of filed returns (suppletie helper) in `books/vat_correction.py`; KOR dates and limit, ICP listing and OSS return in `ledgerax/vatschemes` (ask
  `vatschemes.status.status_on(company, date)` whether a company charges VAT, never `vat_status`). Module screens use `ledgerax.web.access.company_view`
- `ledgerax/receipts`: receipt inbox (photo, upload, Email-in), reading and booking. AI reading is off per account until the platform
  admin picks a model (`Account.receipt_ai_model`; `ai_access.model_for(account)`, models in `ai_models.py` and the CDK role). `inbound.ingest` is the only way in for
  mail: one mailbox, a label per company that holds the account id (no RLS bypass), signed `POST /inbound/email/`
- `ledgerax/mileage`: mileage log: vehicles (`Car`, linked by plate to the road tax register), trips, allowance per km
  for private vehicles (`rates.py`, booked on 4220), odometer/500 km check for business vehicles (`car_log`, feeds private
  use), free PDOK address lookup (`lookup.py`; no paid map service)
- `ledgerax/readiness`: year-end score (5 points for an eenmanszaak/VOF, 3 for others), shown on Year-end and Move to a BV;
  `check_year(fy)`. It only warns: closing with open points needs a ticked box; hard rules stay in `year_end.close_blockers`.
  `accountant_pack.py`: zip with XAF, trial balance, open items on the last day of the year and notes (not for members)
- `ledgerax/reserves`: money set aside for tax: `reserve_for(company)` gives the target (all unpaid VAT + IB/Zvw or Vpb
  estimate), what people marked, and what the books show has left the bank; the dashboard's free cash uses it. Never pays
- `ledgerax/payroll`: employees, pay runs and payslips (`calc.py`, rates per year in `rates.py`), travel at the company's own
  km rate (`PayrollProfile.km_rate`; above the legal maximum it is taxed as wage), wage tax return
  figures (prepared, never filed), jaaropgave, WKR, DGA customary salary (`dga.py`) and the group management fee
  (`fees.py`: draft invoice in the provider, draft bill in the client; no VAT inside a VAT unity, code `SFE`).
  Payroll screens (own sidebar section) are open only to owners, accountants and customer admins (`TenantContext.sees_payroll`).
  Employee file: typed attachments (`doc_types.py`, retention after employment ends), payslip/jaaropgave PDFs filed on booking
  (`documents.py`, `pdf.py`, ReportLab)
- `ledgerax/attachments`: one generic `Attachment` (proof files) for every record listed in `registry.py`;
  `{% attachments_card obj %}` on the screen. Never deleted within 7 years (DB trigger + S3 Object Lock); "remove" hides
- `ledgerax/helpcenter`: `/help/` and `/academy/`, rendered from `docs/help` and `docs/academy` (`export_help` for AI)
- `ledgerax/web`: app shell, dashboard, navigation, company details, Companies screen, Users & access
- `infra/`: CDK (Python) stacks (`mail_stack.py` + `mail_receiver/`: SES, S3, SQS, Lambda to `/inbound/email/`; SES sending and its reports); `.github/workflows/`: CI, deploy, rollback

## Workflow

One branch and one PR per story; CI must be green; the owner reviews and merges. `main` deploys to staging;
a GitHub Release deploys to production; rerunning Deploy with an older tag rolls back.
