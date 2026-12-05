# Platform admin

The platform area is where the Ledgerax owner runs the service. It has its own
address and sign-in: **`/platform/`** (the old `/admin/` address forwards
there). Only platform admins can sign in; customer users are refused.

A platform admin sees **only** platform screens. Opening a customer screen
(for example the dashboard) sends you back to `/platform/`. Customer data
shows up only during a read-only "log in as" session (see below).

The home page has one card per area:

* **Support → Customers and users**: pick a customer, then see its companies
  with each user and their role. Here you choose the **customer admin**
  (*Make customer admin* / *Remove as customer admin*; the customer keeps at
  least one) and click *Log in as (read-only)* next to a user to open that
  company as them. See [Log in as](log-in-as.md).
* **Development tools → Demo data** (not in production): generate or delete
  demo customers. Each demo customer's owner is its customer admin; all demo
  users use the password `ledgerax-demo`.
* **Tenancy → Customer accounts**: every customer, its plan, companies and
  users. A new customer has no users: add the person under *Users* first,
  then link them to the account with *customer admin* ticked. No extra
  login is ever created, because customers pay per user.
* **Pricing plans → Plans and Features**: the Core, Advanced and Enterprise
  plans (price per month, company and user limits, included features) and
  the features they can include. Prices start at € 0 until you set them.
  Untick *Available now* for features that are planned but not built; plans
  list them as "coming soon". The plan ticked *Default for new sign-ups*
  (Core) is where self sign-ups start. Pick a customer's plan on its account
  page; customer admins can also switch it themselves under *Settings → Plan*.
  You get an e-mail when a customer reaches 80% of a company or user limit.
* **Sign-ups → Sign-ups and Join requests**: read-only lists of everyone who
  signed up themselves and of requests to join an existing customer. The
  customer's own admin decides on a request, not the platform admin.
* **Users**: everyone who can sign in. Open a user and use the *password*
  link ("this form") to set or reset their password.
* **Core → Audit events**: the full activity log across all customers.

## Switching "log in as" off at go-live

Set the environment variable `LEDGERAX_PLATFORM_LOGIN_AS=false` on the web
service. Production has it off unless you switch it on explicitly. When off,
the *Log in as* buttons disappear and any running session ends on its next
click. Choosing customer admins keeps working.
