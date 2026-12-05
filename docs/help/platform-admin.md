# Platform admin

The platform area is where the Ledgerax owner runs the service. It has its own
address and sign-in: **`/platform/`** (the old `/admin/` address forwards
there). Only platform admins can sign in; customer users are refused.

A platform admin sees **only** platform screens. Opening a customer screen
(for example the dashboard) sends you back to `/platform/`. Customer data
shows up only during a read-only "log in as" session (see below).

The home page has one card per area:

* **Support → Log in as a customer user**: search a user by e-mail, name or
  customer and click *Log in as (read-only)*. See [Log in as](log-in-as.md).
* **Development tools → Demo data** (not in production): generate or delete
  demo customers. Each demo customer gets its own `admin@<name>.com` customer
  admin; all demo users use the password `ledgerax-demo`.
* **Tenancy → Customer accounts**: every customer, its plan, companies and
  users. Adding a customer account also creates its customer admin
  `admin@<account name>.com` (see [Users and access](users-and-access.md)).
* **Pricing plans → Plans and Features**: define plans (price per month,
  company and user limits, included features) and the features they can
  include. Pick a customer's plan on its account page.
* **Users**: everyone who can sign in. Open a user and use the *password*
  link ("this form") to set or reset their password, for example for a new
  `admin@<name>.com` login.
* **Core → Audit events**: the full activity log across all customers.

## Switching "log in as" off at go-live

Set the environment variable `LEDGERAX_PLATFORM_LOGIN_AS=false` on the web
service. Production has it off unless you switch it on explicitly. When off,
the Support card disappears and any running session ends on its next click.
