---
title: Receipts by e-mail
summary: Forward supplier invoices to your company's own address; the attachments land in the receipt inbox to review.
section: Purchases
order: 1
screens: [receipts:email]
keywords: [e-mail, mail, forward, doorsturen, factuur mailen, inbox, email-in, bijlage, spam]
---

# Receipts by e-mail

## What it is for

Most supplier invoices arrive by e-mail. Instead of saving and uploading each
one, forward the mail to your company's **receipt address**. Every PDF, photo
or e-invoice attached to it becomes a receipt in the
[Receipt inbox](receipts.md), with the source **Email-in**. You review and
book it like any other receipt. **Nothing is booked by itself.**

There is no mailbox to sign in to and no password. The address looks like
`receipts+acme-1k7q2mz@in.ledgerax.com`; the part after the `+` tells
Ledgerax which company the mail is for. If you have more companies, each has
its own address.

## How to do it in Ledgerax

1. Go to *Purchases → Receipt inbox*. The address is in the card **Or
   forward them by e-mail**.
2. Click **Copy address** and save it as a contact in your mail program.
   Check: the button says *Copied*.
3. Forward a supplier's mail to that address, with the invoice attached.
4. Open *Receipt inbox*. Check: the receipt is under *To review* with
   *Email-in* next to it, usually within a minute.
5. Click it, compare it with the file, and click **Book**.

For a supplier who invoices every month, make a **forwarding rule** in your
own mail program, or give the supplier this address.

### See what arrived

1. In the receipt inbox click **E-mails received and settings**.
2. The list shows each mail, the receipts made from it, and what was skipped
   and why. Check: a mail you sent is in the list.

### What is used and what is skipped

| In the mail | What happens |
|---|---|
| PDF, photo (JPG, PNG, WebP, HEIC) or UBL e-invoice | Becomes a receipt to review. |
| Small pictures, such as a logo in a signature | Skipped. |
| Word, Excel, zip and other files | Skipped. Save them as PDF and forward again. |
| No attachment, the receipt is the text itself | No receipt. Print the mail to PDF and upload it. |
| The same mail twice | Handled once. |
| An invoice number that is already on a bill of that supplier | Marked as *Possible duplicate*. |

A supplier who sends both a PDF and an e-invoice gives two receipts. Book one
(the e-invoice is read exactly) and reject the other as *Duplicate*.

## Unknown sender

A receipt gets the badge **Unknown sender** when the mail does not come from
one of your users or from the e-mail address of a contact. It is only a
warning. Before you book or pay:

1. Check that you ordered it.
2. Compare the bank account number with an earlier invoice, or call the
   supplier on a number you already had.

Even a known sender can be faked in an e-mail, so always look at the invoice
itself. To stop the badge for a supplier, add their e-mail address to the
supplier's details under *Suppliers*.

## Made a mistake?

* Sent to the wrong company: **Reject** the receipt there and forward the
  mail to the other company's address.
* Too much junk: open **E-mails received and settings** and click **Make a new
  address**. Check: the address changes. The old one stops at once, so update
  your forwarding rules.

## Good to know

* The text of the mail is not kept: only the sender, the subject, the time and
  the attachments used.
* At most 30 files per mail and 200 receipts by e-mail per company per day.
  Files up to 20 MB each.
* Photos and PDFs are read by AI only when that is on for your account, and
  then count as AI scans, like uploaded ones. E-invoices are always read.
* Accountants with read-only access see the received mails but can't change the
  address.
