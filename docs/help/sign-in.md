# Signing in

Ledgerax has two sign-in pages:

* **Customers** (customer admins and their users) sign in at **`/login`** on
  the Ledgerax address.
* **The platform admin** signs in at **`/platform/`**. Customer logins are
  refused there, and the platform admin is sent back to `/platform/` from
  customer screens.

Ledgerax is invite-only: a customer admin must invite you first. The
invitation e-mail has a one-time link to choose your password (at least 12
characters). Each customer account's own admin signs in as
`admin@<account name>.com`; the platform admin sets its first password.

* Once Amazon Cognito is switched on, you sign in through the Ledgerax sign-in
  page hosted by Cognito and confirm with an authenticator app code.

If you are signed in but see *"You're signed in, but not part of an account
yet"*, ask your customer admin to add you and give you a role in a company.
