---
title: Users and access
summary: Invite people, give them a role per company, make someone customer admin, and take access away again.
section: Settings and access
order: 1
screens: [web:users, web:user_invite, web:accountant_invite, web:user_edit, signup:join_request]
audience: customer admins
keywords: [gebruikers, rechten, rollen, roles, permissions, invite, uitnodigen, accountant, boekhouder, read-only, admin]
---

# Users and access

## What it is for

Books are shared work: you, perhaps a partner or office manager, and your
accountant (boekhouder). Each needs the right access to the right company,
and no more. Salaries in particular should only be seen by a few people.
Ledgerax gives each person a **role per company**, and one or more **customer
admins** manage the whole account.

## The roles

| Role | Can |
|---|---|
| **Customer admin** | Everything in every company of the account; add companies, invite users, choose their roles, [log in as](log-in-as.md) any of them (read-only), change the [plan](plan.md) |
| **Owner** | Everything in that company, including its details and payroll |
| **Accountant** | Day-to-day bookkeeping, payroll, year-end |
| **Member** | Day-to-day bookkeeping (no payroll screens) |
| **Accountant (read-only)** | See everything the accountant sees, payroll included, and download the [audit file](audit-file.md); change nothing |
| **Read-only** | Look, change nothing; no payroll screens |

A customer admin is one of your own users (usually the owner), not an extra
login. Payroll screens are open only to owners, accountants (also
read-only ones) and customer admins.

## How to do it in Ledgerax

### Invite your accountant

1. Go to *Settings → Users & access* and click **Invite accountant**.
2. Enter their e-mail address and, optionally, their name.
3. Choose **Look only** (the default) or **Look and book**. Looking is enough
   for an accountant who checks the books or prepares your annual accounts in
   their own software.
4. Untick any company they should not see. Click **Send invitation**.
   Check: they appear in the list with *Accountant (read-only)* per company.

They get an e-mail with a one-time link to choose a password. An accountant
who works for several customers keeps one login and picks the customer in the
[company switcher](switch-company.md).

An accountant does **not count as a user** of your [plan](plan.md), as long as
they have no other role and are not customer admin.

### Invite someone else

1. Go to *Settings → Users & access* and click **Invite user**.
2. Enter their e-mail address and, optionally, a name.
3. Per company pick a role, or *No access* to hide the company.
4. Tick *Customer admin* only to give them the whole account.
5. Click **Send invitation**. Check: they appear in the list as invited. They
   get an e-mail with a one-time link to choose a password.

### Change or remove access

* Click **Edit** next to a user to change their roles or customer admin tick,
  then **Save**.
* Click **Remove access** to take them out of the account. Their login stays
  for any other account they use.

### Requests to join

People who sign up with the KvK number of one of your companies appear at the
top under **Requests to join**. See [Requests to join](join-requests.md).

## Good to know

* The account always keeps at least one customer admin, and you can't remove
  yourself.
* Every change is written to the [activity log](activity-log.md).
* On staging every e-mail goes to the platform owner's address, and the
  invitation link is also shown on screen.
