---
title: Recurring invoices
summary: Set up a retainer, subscription or rent once, and get the invoice made every month, quarter or year.
section: Sales
order: 5
screens: [recurring:list, recurring:create, recurring:detail, recurring:edit]
keywords: [periodieke factuur, abonnement, herhalende factuur, terugkerende factuur, retainer, subscription, huur, maandelijks]
---

# Recurring invoices

## What it is for

Some customers pay the same amount every period: a retainer, a maintenance
contract, a subscription, rent. Making that invoice by hand costs time, and
forgetting it costs money. A recurring invoice (*periodieke factuur*) is a
schedule: you say who, what and how often, and Ledgerax makes the invoice on
the right day.

Each one is an ordinary invoice with its own number, date and VAT quarter. The
schedule itself is not in the books.

## How to do it in Ledgerax

### Set one up

1. Go to *Sales → Recurring invoices* and click **New recurring invoice**.
2. Pick the **customer** and give it a **name** you recognise.
3. Choose **how often** and the **next invoice date**. Leave **last day** empty
   to go on until you pause it.
4. Choose the **period billed**: the one that starts in the invoice month, or
   the one before it.
5. Choose what happens **on the invoice date**:
    * *Make a draft that I check and finalise*. Pick this if you want to look
      first.
    * *Finalise it*. The invoice gets its number and is posted to the books
      without you.
6. Add the lines. Type `{period}` where the period should be printed:
   *Retainer {period}* becomes *Retainer January 2027*. A customer
   whose invoices are in Dutch gets *januari 2027*.
7. Click **Save and start**.
   Check: the status is *Active* and **Coming invoices** shows the right dates.

You can also start from something you have: click **Make recurring** on an
accepted [quote](quotes.md) or a final [invoice](invoices.md). The lines are
copied; check the dates and click **Save and start**.

### When an invoice is made

Ledgerax makes the invoices every morning.

1. Go to *Sales → Invoices*. A draft is under **Drafts**: check it and click
   **Finalise**.
2. Click **Send by e-mail**. It is not e-mailed by itself. See
   [Send by e-mail](send-by-email.md).

If you see **Create due invoices** on the *Recurring invoices* page, the
morning run has not happened yet. Click it to make them now.

### Change, pause or stop

* **Edit** changes the coming invoices. Invoices already made stay as they are.
* **Pause** stops the schedule. When you click **Start** later, the dates that
  passed are skipped.
* A schedule that made invoices can't be deleted, only paused.

## What to check

* A red text under a name in the list: something needs your attention, for
  example a missing VAT number. The invoice then stays a draft.
* The price, once a year. Edit the lines to raise it from the next invoice.

## Good to know

* A schedule on the 31st uses the last day of a shorter month and returns to
  the 31st afterwards.
* The invoice is dated the day it is made. If a run was missed, the invoice is
  dated later than planned, but the period in the text is still right.
* A draft that you delete is not made again.
* If you archive the customer, the schedule pauses by itself.
* If the VAT no longer fits, for example after you joined the [KOR](kor.md),
  the invoice stays a draft and the schedule says why. Change the VAT on the
  schedule's lines.
