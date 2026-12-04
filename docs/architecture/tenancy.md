# Tenancy and row-level security

```text
Account (billed customer, the tenant)
 ├── Company  (legal entity: holding BV, werk-BV, eenmanszaak; own ledger, KvK, VAT)
 ├── AccountUser (user ↔ account; is_admin = manages the account, sees all companies)
 └── Membership  (user ↔ company; role = owner | member | accountant | read_only)
User (global sign-in identity; can belong to several accounts, e.g. an accountant)
```

Every tenant table carries `account_id` (bookkeeping tables will also carry
`company_id`). Isolation is enforced **in the database** with PostgreSQL
row-level security (RLS), not only in Django querysets, so a forgotten filter
cannot leak another customer's data.

## How it works

1. `TenantContextMiddleware` resolves the active account and company from the
   session and calls `set_config('app.account_id', …)` and
   `set_config('app.user_id', …)` on the database connection.
2. Each table has a policy such as
   `ledgerax_rls_bypass() OR account_id = ledgerax_current_account()`,
   with `FORCE ROW LEVEL SECURITY` so even the table owner is subject to it.
3. After the response, the previous context is restored, so a pooled
   connection never carries one tenant's context into the next request.

| Table | Visible when |
| --- | --- |
| `tenancy_account` | it is the active account, or the user is linked to it |
| `tenancy_accountuser`, `tenancy_membership` | in the active account, or the row is the user's own |
| `tenancy_company` | in the active account, or the user has a membership in it |
| `core_auditevent` | in the active account (platform events: bypass only) |

Within an account, which companies a user may *open* is decided in
`ledgerax.tenancy.context.companies_for`: account admins see all, others only
companies where they have a membership.

## The bypass

`ledgerax.core.rls.bypass_rls()` sets `app.rls_bypass = on`. It is used only
for platform work: migrations (`migrate_locked`), the admin console (staff
only, `/admin/` paths) and the demo-data tools.

## Database roles on AWS

* `ledgerax_owner` (RDS master): owns the tables; used only by the `migrate`
  container.
* `ledgerax_app`: what the web container connects as. Created by
  `migrate_locked` with `NOSUPERUSER NOBYPASSRLS` and data-only grants.

## Adding a tenant table

1. Inherit from `ledgerax.tenancy.models.TenantModel`.
2. In the migration, add
   `migrations.RunSQL(*enable_rls_sql("app_table", "account_id = ledgerax_current_account()"))`.
3. Add a test in the style of `ledgerax/tenancy/tests/test_row_level_security.py`.
