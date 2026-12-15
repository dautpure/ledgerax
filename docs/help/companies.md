---
title: Companies
summary: See the companies in your account, open one, and add a new company to the group.
section: Getting started
order: 5
screens: [web:companies, web:company_new, web:company_view, web:company_edit]
keywords: [bv, holding, add company, bedrijf toevoegen, legal form, rechtsvorm]
---

# Companies

## What it is for

A customer account in Ledgerax can hold several companies: your holding,
your operating B.V., perhaps a second business or a former eenmanszaak.
Each company has its own chart of accounts, VAT returns and annual accounts,
but people and the [plan](plan.md) are managed once for the whole account.

## How to do it in Ledgerax

### See and open a company

1. Go to *Settings → Companies*. You see every company in the account (as
   customer admin) or the ones you have a role in, with legal form, KvK and
   VAT numbers, the parent company and your role.
2. Click a company to view its details, its place in the group (*owned by*,
   *owns*) and who has access.
3. Click **Open this company** to make it the active company.

### Add a company (customer admins)

1. Click **New company**.
2. Enter the name, KvK and VAT number and the first month of the financial
   year, and pick the **legal form**: eenmanszaak, VOF, BV, holding BV or
   stichting. A holding is a BV too; pick *Holding B.V.* when it owns shares.
3. Answer the **Modules** questions. *Has employees* must be answered,
   because a BV can have staff or none. The other switches start from the
   legal form: a holding starts without sales and VAT, an eenmanszaak with
   sales, VAT and timesheets. Check: the panel on the right lists what the
   company will see.
4. If an existing company owns it, pick that **parent** and the ownership
   percentage (for example 100% for a werk-BV owned by your holding).
5. Click **Add company**. Check: the company appears in the list with its
   company ID. It starts with the standard Dutch chart of accounts and tax
   rates, ready to use.
6. Give people a role in it under [Users and access](users-and-access.md).

### Change a company

Owners and customer admins click **Edit** on the company page to change the
name, legal form, KvK and VAT numbers, the financial year, the module
switches and the details printed on invoices. See
[Modules and your legal form](modules-and-legal-form.md).

## Good to know

* Every company has a **company ID** such as `LX-7K3M9Q`. Quote it in
  [service requests](service-requests.md) and when you contact support.

* Two companies in one account can't share a name.
* To change who owns whom later, use **Change** in the *Group* card or the
  [Group structure](group-structure.md) screen.
