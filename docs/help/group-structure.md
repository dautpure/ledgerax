# Group structure

*Overview → Group structure* draws every company you can open as a tree,
starting from the topmost parent (usually your holding B.V.). Each line
shows who owns whom; the small label on a line is the share the parent owns,
for example **100%** for a wholly owned werk-BV.

## How companies are linked

Each company has one **parent company** (the company that owns it) and an
optional **ownership %**. A company without a parent is the top of a group.
Following the parents upwards from any company reaches the top.

To set or change a link:

- On this screen, open a company's popup and choose **Change link**, or use
  **Link** at the top for the company you are working in.
- Or go to *Settings → Company details* and use **Set parent** / **Change**
  in the *Group* card.

Pick the parent from the list and enter the share (more than 0, at most 100).
Choose *None (top of the group)* to make a company the top of its own group.
The list leaves out the company itself and the companies it owns, so a group
can never loop. Only **account admins** can change links, because they see
every company in the account.

## The popup

Hover over a company, tab to it, or click it to keep the popup open. It shows:

- **Receivable**: open invoices minus open credit notes, and how much is overdue.
- **Payable**: open supplier bills, and how much is overdue.
- **VAT to pay** for the current quarter, the period's status and its deadline
  (the last day of the month after the quarter).
- **Bank balance** per the ledger, and the value of unbilled time.
- **Open items**: overdue invoices and bills, VAT returns that are late or
  due within a month, draft invoices and bills, unbilled hours, and missing
  KvK or VAT numbers. The full compliance calendar (annual accounts, Vpb,
  payroll) arrives in roadmap phase 4.

**Open company** switches to that company's dashboard. Press *Esc* or click
elsewhere to close the popup.

## Totals and the table

The figures at the top add up every company shown. They are simple sums of
each company's own books, not consolidated accounts: amounts the companies
owe each other are not eliminated, and each company still files its own VAT
return (unless you form a fiscal unity, which a later phase supports).

The *All companies* table below the tree lists the same figures in rows,
which is easier to scan or print.

You only see companies you have access to. If you can't open a company's
parent, that company appears at the top of its own tree.
