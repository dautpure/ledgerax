---
title: Platform admin
summary: "For the Ledgerax operator only. What the /platform/ area does: customers, customer admins, plans, sign-ups, demo data and support."
section: Settings and access
order: 9
audience: the platform admin
keywords: [platform, admin, beheer, operator, support, demo, plans, features, console, log in as, billing, facturen, errors, performance]
---

# Platform admin

## What it is for

The platform area is where the Ledgerax operator runs the service: customers,
pricing plans, sign-ups and support. It is kept apart from customer data on
purpose: the platform admin has its own address and sign-in
(**`/platform/`**), is never linked to a customer account, and sees customer
data only during a read-only, logged support session.

## How to do it in Ledgerax

Sign in at `/platform/`. The console has three areas. The left tree is the
menu; the middle shows either the **Overview** (how the platform is doing) or
the section you clicked in the tree.

1. **Sections and models** (left): every section (Support, Tenancy, Users,
   Sign-ups, Pricing plans, Modules and service requests, Bank, General
   ledger, ...) with its models and the number of rows in each. Click a model
   to open it. *Overview* brings you back to the start page.
2. **The open section** (middle): the section's models as tabs, a few key
   figures for the open model (for customer accounts: accounts, monthly plan
   revenue without demo accounts, users and accounts near a plan limit), then
   the list with a search box and filter buttons (*Plan: All* ▾).
3. **Recent actions and queues** (right): your last changes, the *attention
   queues* (sign-ups this week, join requests waiting for a decision, open
   service requests; click one to see the filtered list) and *Quick add*
   buttons for a customer, company, user, plan and more.

Check: the section you are in is marked *Open* in the left tree and the model
is highlighted.

### Read the overview

Click *Overview* at the top of the tree. At the top right, pick the period:
**Last 24 hours**, **Last 7 days** or **Last 30 days**. **Refresh** loads the
figures again and shows how old they are, for example *(3m ago)*. You see:

* Four cards, each with a small trend line: **new customers** in the last 30
  days with the change against the 30 days before (real accounts; the badge
  shows the totals and the demo ones), **user sign-ins** with failed attempts,
  **server errors** (green *Healthy* when there are none) and the **average
  response time**. Its mini bars are one per hour or day: green under 300 ms,
  amber under a second, red slower.
* **Traffic**: requests per hour (or day), blue for the customer app and green
  for the platform. The grey bar is the hour or day that is still running.
  Hover a bar for its response time and errors. The line under the chart
  gives the total, the busiest hour or day, the share answered without a
  server error and the average time. *Show as table* lists the numbers.
* **Revenue and payments**: monthly plan revenue, payments received in the
  last 30 days, payments due and overdue, with the overdue invoices listed.
* **New customers** and **Open service and join requests**: open service
  requests, and the join requests that wait for a customer admin. Check: a
  yellow box names who asked to join which company; *Review pending join
  requests* opens the list.
* **System and database health**: *Optimal* or *Degraded* (server errors in
  the period, success rate under 99% or a slow database), the database round
  trip, size and connections, the release, the environment and the success
  rate. The latest server errors show here when there are any, with where in
  the code they happened (the full traceback is in CloudWatch).
* **Recent sign-ins and audit feed**: the newest sign-ins, failed sign-ins and
  changes, with who, which customer and the IP address.

Errors and request times are kept for 90 days under *Platform health*.

### Bill customers each month

Ledgerax invoices every customer on a paid plan once a month: the plan's
monthly price plus 21% VAT, due in 14 days, numbered `LXB-<year>-0001` on.

1. Set the prices first under *Pricing plans → Plans* (a plan at € 0 is never
   invoiced).
2. Open *Billing → Create monthly invoices*. Pick the month and click **Show
   who will be invoiced**. Check: the list shows each customer with plan,
   amount, VAT and total. Customers that already have an invoice for that
   month, demo customers and free plans are left out.
3. Click **Create … invoices**. The customer sees them on *Settings → Plan*.
4. When a payment arrives, open *Billing → Customer invoices*, tick the
   invoice(s) and choose **Mark as paid today** (or open one and fill in the
   payment date and bank reference). Check: the status shows *Paid*.
5. A wrong invoice: tick it and choose **Void (cancel) open invoices**, then
   create the month again. Invoices are never deleted.

Overdue invoices show in red on the overview and in the attention queue.
Demo invoices are numbered `LXD-…` so they never use up real numbers.

### Find a screen fast

Press **/** (or click the box at the top), type part of a name such as `bank`
or `plan`. The tree shows only what matches; **Enter** opens the first match,
**Esc** clears the box.

### Look at the app as a customer user

1. In the bar at the top, under *Customer impersonation*, pick the customer.
   The choice stays while you move between sections.
2. A second list appears: pick one of its users (the customer admin is listed first) and click
   **View app as user →**. Check: the app opens with the yellow *Read-only
   session* banner. Click *End session* to come back.
3. *Companies and roles* next to it opens the customer's companies with each
   user's role, where you choose the customer admin. See [Log in as](log-in-as.md).

### Other screens

* **Development tools → Demo data** (not in production): the yellow *Demo
  data* box in the top bar has *+ Generate* (three demo customers) and
  *Delete* (asks first). All demo users use the password `ledgerax-demo`.
* **Tenancy → Customer accounts**: every customer with its account ID
  (`ACC-…`), plan, companies and users and a status: *Active*, *Demo* or *Near
  plan limit*. *Open →* goes to its companies and roles. To give a new
  customer its first user, add the person under *Users*, then link them to
  the account with *customer admin* ticked.
* **Pricing plans → Plans and Features**: the Core, Advanced and Enterprise
  plans (price, limits, included features). Untick *Available now* for
  features not built yet; plans show them as "coming soon". The plan ticked
  *Default for new sign-ups* is where self sign-ups start.
  *AI receipt scans per month* is the receipt inbox limit per account (empty
  = no limit; Core starts at 50). Going over only warns, unless the
  installation sets `LEDGERAX_RECEIPT_SCAN_LIMIT_MODE=enforce`.
* **Sign-ups → Sign-ups and Join requests**: read-only lists. The customer's
  own admin decides on a request.
* **Users**: everyone who can sign in. Open a user and use the *password* link
  to set or reset a password.
* **Audit log → Audit events**: the activity log across all customers.

### Switch AI receipt reading on for one customer

AI reading of receipts costs money per receipt, so it is **off for every new
customer**. The customer sees in the receipt inbox that it exists and can ask for
it, but can't switch it on and never sees which model reads the receipts. It
counts for all companies in the account.

1. The customer clicks **Ask for AI reading**. You get an e-mail, and the
   request is under *Modules and service requests → Service requests*; filter on the
   topic *AI reading of receipts*.
2. Tick the request and choose **Switch on AI receipt reading for that
   account**. This sets the standard model, Claude Haiku 4.5. Check: the request
   shows *Done*, and the account shows *Claude Haiku 4.5* in the list under
   *Tenancy → Customer accounts*.
3. Without a request, or for another model: open the account under *Tenancy →
   Customer accounts*, set **AI receipt reading** and save. Open requests are
   answered by themselves. Check: the column *AI receipts* shows the model.
4. To switch it off, choose *Off*. What was already read stays.

A change works at once, without a deployment, for receipts read from then on.
Before you pick another model than Haiku 4.5, check that AWS allows it for our
account: see *Reading receipts with AI* in the operations docs. If AWS refuses
it, the customer's receipts are kept but not read.

### Switch on a module for one company

Customers file [service requests](service-requests.md) quoting their
company ID (`LX-…`). Each new request is e-mailed to the platform admins.

1. Open *Platform → Service requests*. Search by the company ID.
2. Tick the request and choose the action **Grant the requested module to
   that company**. Check: the request shows *Done*, and the customer sees
   the module in their sidebar and *added by support* on the company page.
3. To grant without a request, open *Platform → Module grants → Add*, find
   the company by its ID, pick the module and add a note.
4. To take a module away again, tick the grant and choose **Revoke**. The
   grant stays as history; the customer's data is never deleted.

Grants and requests are recorded in the activity log.

## Going live

Set `LEDGERAX_PLATFORM_LOGIN_AS=false` on the web service to switch the
platform "log in as" off; production has it off unless switched on. Demo data
and sample bank statements are off in production too.

## Good to know

A platform admin opening a customer screen is sent back to `/platform/`.
