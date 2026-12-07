---
title: Group structure
summary: See every company you can open with its receivable, payable and VAT, edit a company and keep its documents, and set who owns whom.
section: Getting started
order: 7
screens: [web:group, web:company_link]
keywords: [holding, deelneming, subsidiary, dochter, werk-bv, ownership, aandeelhouder, tree, groep, overzicht, debiteuren, crediteuren, documenten]
---

# Group structure

## What it is for

A common Dutch set-up is a **holding B.V.** owned by the entrepreneur, which
owns 100% of an operating **werk-B.V.** The holding keeps profits and assets
at a distance from the business risk, and dividends from the werk-BV to the
holding are tax-free under the participation exemption (deelnemingsvrijstelling).
Ownership matters for tax: a VAT unity, a fiscal unity for corporate tax and
dividend tax exemptions all depend on who owns whom. Ledgerax records those
links and draws the group.

## How to do it in Ledgerax

### See all your companies at once

1. Go to *Overview → Group structure*. The **Your companies** panel at the top
   shows a tile for every company you can open, with its receivable, payable
   and VAT to pay. A yellow badge counts its open items. Your role
   (owner, member, customer admin) and the active company are marked.
2. **Whole group** is picked when you arrive. The section below shows the
   group's receivable and payable (with the overdue part), VAT to pay for this
   quarter, bank balance and open items.
3. Click a company tile. Only the section below changes: Check: the tile is
   outlined and the figures are now that company's own, with its open items
   next to them. The address bar keeps the pick, so you can bookmark it or
   go back with the browser.

### Edit a company (owners and customer admins)

1. Pick the company, then click **Edit company**.
2. Change the name, KvK or VAT number, address or IBAN and click **Save**.
   Check: you are back on Group structure with the same company picked.
3. **Details & access** opens the company page with who has access.
   **Open company** makes it the active company and opens its dashboard.

### Keep documents with a company

1. Pick the company. Its **Attachments** card is next to the open items.
2. Choose one or more files (deeds, KvK extract, articles of association,
   insurance policies, UBO proof), add a note or tags and click **Attach**.
3. Check: the file is listed with its size and date. It is stored with the
   company you picked, not the active one, and kept for 7 years.

You can add files if your role in that company may change data (owner,
member, accountant or customer admin). With a read-only role you see the
files but not the upload form.

### Look at the ownership tree

1. Below the panel, the tree starts at the top company (usually your
   holding). The label on a line is the share the parent owns, for example
   **100%**.
2. Hover over or click a company to open its popup with the key figures.
   **Figures & documents** picks it in the panel above.

### Link a company to its parent (customer admins)

1. Pick the company and click **Change link**, or use **Change link** in its
   popup, or click **Link** at the top for the active company.
2. Pick the **parent company** and enter the **ownership %** (more than 0,
   at most 100). Choose *None (top of the group)* for the top company.
3. Click **Save link**. Check: the tree redraws with the new line and its
   percentage.

## What to check

* The **Whole group** figures are **simple sums** of each company's own
  books, not consolidated accounts: amounts the companies owe each other
  (such as the management fee) are not eliminated.
* Each company files its own VAT return unless it is in a VAT unity.

## Good to know

* The parent list leaves out the company itself and the companies it owns,
  so a group can never loop.
* You only see companies you have access to. If you can't open a company's
  parent, it appears at the top of its own tree.
* To work inside a company (invoices, bank, VAT), use **Open company** or the
  company switcher in the sidebar.
