---
title: Group structure
summary: See your holding and its subsidiaries as a tree with each company's key figures, and set who owns whom.
section: Getting started
order: 7
screens: [web:group, web:company_link]
keywords: [holding, deelneming, subsidiary, dochter, werk-bv, ownership, aandeelhouder, tree]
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

### Look at the group

1. Go to *Overview → Group structure*. The tree starts at the top company
   (usually your holding). The label on a line is the share the parent owns,
   for example **100%**.
2. Hover over or click a company to open its popup: receivable, payable, VAT
   to pay for this quarter, bank balance, unbilled time and open items such
   as overdue invoices or a missing VAT number.
3. Click **Open company** to switch to that company's dashboard.

### Link a company to its parent (customer admins)

1. Open the company's popup and choose **Change link**, or click **Link** at
   the top for the active company.
2. Pick the **parent company** and enter the **ownership %** (more than 0,
   at most 100). Choose *None (top of the group)* for the top company.
3. Click **Save link**. Check: the tree redraws with the new line and its
   percentage.

## What to check

* The totals at the top are **simple sums** of each company's own books, not
  consolidated accounts: amounts the companies owe each other are not
  eliminated.
* The *All companies* table below the tree lists the same figures in rows,
  easier to scan or print.

## Good to know

* The parent list leaves out the company itself and the companies it owns,
  so a group can never loop.
* You only see companies you have access to. If you can't open a company's
  parent, it appears at the top of its own tree.
