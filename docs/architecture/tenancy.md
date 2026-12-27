# Tenancy and row-level security

```text
Account (billed customer, the tenant)
 ├── Company  (legal entity: holding BV, werk-BV, eenmanszaak; own ledger, KvK, VAT)
 ├── AccountUser (user ↔ account; is_admin = customer admin, sees all companies)
 └── Membership  (user ↔ company; role = owner | member | accountant | accountant_read | read_only)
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
`ledgerax.tenancy.context.companies_for`: customer admins see all, others only
companies where they have a membership.

## Who is who

| Person | How they are recognised | What they see |
| --- | --- | --- |
| Platform admin | `User.is_staff` (e.g. info@forcelocker.com); no account links | Only `/platform/`; customer screens redirect there |
| Customer admin | `AccountUser.is_admin` on one of the account's own users (`tenancy/admins.py`) | Every company in their account; Users & access |
| User | `AccountUser` + a `Membership` per company | Only companies with a membership |

An accountant's `accountant_read` role sees what `accountant` sees (payroll
included) but is not in `WRITE_ROLES`. People with only accountant roles are not
counted against the plan's user limit (`plans.usage.free_accountants`;
`LEDGERAX_ACCOUNTANTS_FREE=false` counts them). `TenantContext.other_clients`
lists the companies a user can open in their other accounts, for the switcher.

Platform admins are never linked to customer accounts. Migration
`tenancy.0007_customer_admins` moved their old links to generated
`admin@<name>.com` logins; `tenancy.0008` then made an existing user (the
one owning most companies) customer admin and deleted those logins, because
customers pay per user.

## Read-only "log in as"

`ledgerax.tenancy.impersonation.ImpersonationMiddleware` runs before
`TenantContextMiddleware`. When the session holds a valid "log in as", it keeps
the real person in `request.real_user` and swaps `request.user` for the target
user outside `/platform/`. A customer admin's session is pinned to their
account (`resolve(..., account_id=...)`), so a user who works for two
customers never exposes the other one. Writes are refused in two layers: any
non-GET request (except stop, switch company and sign out) is rejected, and a
`pre_save`/`pre_delete` guard raises `ReadOnlySessionError` for ORM writes
during the request (lifted only for the standard chart/tax-rate set-up via
`system_setup()`). Start and stop are audited in each account involved, with
the real person as actor. `LEDGERAX_PLATFORM_LOGIN_AS` switches the platform
variant off (default off in production).

## The bypass

`ledgerax.core.rls.bypass_rls()` sets `app.rls_bypass = on`. It is used only
for platform work: migrations (`migrate_locked`), the platform area (staff
only, `/platform/` paths) and the demo-data tools.

## Requests without a signed-in user

The public quote page and the inbound e-mail endpoint have no user, so no
tenant. Both carry the account id in the link or address next to a random part
(`receipts+acme-1k7q2mz@…`: account `1`). The code opens `tenant_context` for
that account and then looks for the full link or label with ordinary RLS. A
made-up account id finds nothing; the bypass is never used.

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
