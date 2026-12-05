# Tax rates

*Settings → Tax rates* lists the VAT rates you can put on invoices, bills
and expenses, split into sales rates and purchase rates.

## Ready to use

Every company starts with the Dutch rates, so there is nothing to set up:

| Sales | Purchases |
| --- | --- |
| 21% high rate, 9% low rate, 0% zero rate | 21% and 9% input VAT, no VAT |
| Reverse charge in the Netherlands (btw verlegd) | Reverse charge received in the Netherlands |
| EU business, reverse charge (ICP) | EU supplier, reverse charge |
| Export outside the EU, exempt (vrijgesteld) | Service from outside the EU, reverse charge |

These are marked **standard**. You can rename them, change the percentage,
change the text printed on the invoice, or switch them off. They can't be
deleted.

## Changing a percentage

**Edit** a rate and enter the new percentage, for example when the law
changes. The new percentage applies to new lines and to drafts when you save
or finalise them. Finalised invoices, approved bills and posted expenses keep
the rate they were made with. A credit note for an invoice always credits
the rate that invoice used.

## Adding a rate

**New tax rate** asks for a name, a percentage and a **VAT treatment**. The
treatment tells Ledgerax where the rate belongs:

* which box of the VAT return it adds up in (for example 1a for 21%, 1c for
  other rates, 3b for EU supplies);
* whether the VAT is reverse-charged to the buyer;
* which VAT account it is posted to.

For a sales percentage other than 21%, 9% or 0%, pick **Other rate
(overige tarieven)**: it goes to box 1c and its own VAT account (1505).
Zero-rated, exempt, export and reverse-charged sales must stay at 0%;
Ledgerax will tell you if a percentage doesn't fit the treatment.

## Switching off or deleting

Untick **Active** to hide a rate from new lines. A rate you added yourself
can be deleted if no document or product uses it; otherwise it is switched
off instead, so past documents stay correct.

## Where rates are picked

* **Products & services** have a default rate for invoices and one for
  bills.
* **Customers and suppliers** decide the starting rate of a new line from
  their country and VAT number.
* **Cost accounts** in the chart of accounts carry a usual purchase rate.

Every line still shows the rate as a choice, so you can always pick another.
