---
title: Send by e-mail
summary: E-mail an invoice, credit note, quote or reminder to your customer, and see whether it arrived.
section: Sales
order: 4
screens: [outbox:invoice, outbox:quote, outbox:reminder, outbox:list]
keywords: [e-mailen, mailen, versturen, verzenden, factuur mailen, email, bounce, niet aangekomen, bijlage, pdf]
---

# Send by e-mail

## What it is for

An invoice only starts to count for your customer when they have it. Ledgerax
e-mails it for you and remembers when you sent it and whether it arrived. That
matters when a customer says they never got it.

You can e-mail four things:

| What | What the customer gets |
| --- | --- |
| Invoice | The PDF, with the amount, due date and IBAN in the text |
| Credit note | The PDF, with the number of the invoice it corrects |
| Quote | A link to read and accept it online |
| Payment reminder | The reminder text, with the invoice as PDF |

**Nothing is sent until you click Send.** Ledgerax never e-mails a customer by
itself.

## How to do it in Ledgerax

### Send an invoice, credit note or quote

1. Open the final invoice or credit note, or a quote that has its link, and
   click **Send by e-mail**.
2. Check the address under **To**. It comes from the customer. If the customer
   has none yet, type it and leave **Save this address with the customer**
   ticked.
3. Choose **Dutch** or **English**, then read the text and change what you like.
   Choose the language first: switching starts the text again.
4. Click the name of the PDF to see exactly what the customer gets.
5. Tick **Send me a copy** if you want it in your own mailbox too.
6. Click **Send**.
   Check: *E-mail sent* is next to the status, with the date.

For a reminder see [Payment reminders](payment-reminders.md).

### See whether it arrived

1. Open the invoice or quote and look at the **E-mails** card.
2. Check the status:

| Status | Meaning |
| --- | --- |
| Sent | On its way. This usually lasts less than a minute |
| Delivered | The customer's mail server took it |
| Not delivered | It didn't arrive. The reason is below it |
| Marked as spam | The customer reported it as spam. Call them first |
| Unknown | Sending was interrupted. Ask the customer |

For all your e-mails go to *Sales → Invoices* and click **Sent e-mails**.

### When an e-mail didn't arrive

You see a warning on the invoice or quote, in the list and on the dashboard.

1. Open the invoice or quote and read the reason.
2. Click **Open customer** and correct the address.
3. Go back and click **Send again**.
   Check: the warning is gone.

Did you solve it another way, for example by phone? Click **I've handled
this**.

## What to check

* **Settings → Company details**: your company's e-mail address. Customers'
  replies go there. If it is empty, they go to the person who clicked Send.
* *Sent e-mails → Needs attention* should be empty.

## Good to know

* The customer sees your company name as the sender, with an address of
  Ledgerax behind it. Their reply still goes to your own mailbox.
* *Delivered* doesn't prove that somebody read it. It can also be in the spam
  folder.
* A wrong address is sometimes reported only after some minutes.
* An address that failed before, or that reported spam, may be refused at once
  the next time. Ask support to release it if the address is right.
* You can send up to 200 e-mails in 24 hours, for all your companies together.
* The PDF follows your [Invoice design](invoice-design.md). Change the design
  later and a new e-mail uses the new design; the contents stay the same.
* [Recurring invoices](recurring-invoices.md) are not e-mailed by themselves.
  Open the new invoice and send it.
* Roles that can only read see the history but can't send.
