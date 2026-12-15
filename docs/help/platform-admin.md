---
title: Platform admin
summary: "For the Ledgerax operator only. What the /platform/ area does: customers, customer admins, plans, sign-ups, demo data and support."
section: Settings and access
order: 9
audience: the platform admin
keywords: [platform, admin, beheer, operator, support, demo, plans, features]
---

# Platform admin

## What it is for

The platform area is where the Ledgerax operator runs the service: customers,
pricing plans, sign-ups and support. It is kept apart from customer data on
purpose: the platform admin has its own address and sign-in
(**`/platform/`**), is never linked to a customer account, and sees customer
data only during a read-only, logged support session.

## How to do it in Ledgerax

Sign in at `/platform/`. The home page has one card per area:

* **Support → Customers and users**: pick a customer to see its companies with
  each user and their role. Choose the **customer admin** (*Make customer
  admin* / *Remove as customer admin*; the customer keeps at least one) and
  click *Log in as (read-only)* next to a user. See [Log in as](log-in-as.md).
* **Development tools → Demo data** (not in production): generate or delete
  demo customers. All demo users use the password `ledgerax-demo`.
* **Tenancy → Customer accounts**: every customer with its plan, companies and
  users. To give a new customer its first user, add the person under *Users*,
  then link them to the account with *customer admin* ticked.
* **Pricing plans → Plans and Features**: the Core, Advanced and Enterprise
  plans (price, limits, included features). Untick *Available now* for
  features not built yet; plans show them as "coming soon". The plan ticked
  *Default for new sign-ups* is where self sign-ups start.
* **Sign-ups → Sign-ups and Join requests**: read-only lists. The customer's
  own admin decides on a request.
* **Users**: everyone who can sign in. Open a user and use the *password* link
  to set or reset a password.
* **Core → Audit events**: the activity log across all customers.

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
