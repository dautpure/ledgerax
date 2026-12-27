---
title: Property and vehicles (OZB and road tax)
summary: Keep a register of the buildings and vehicles of the company, enter the yearly OZB assessment, book OZB and road tax as bills and never miss an objection or payment date.
section: Accounting
order: 11
screens: [assettax:index, assettax:property, assettax:property_create, assettax:property_edit, assettax:assessment_create, assettax:assessment, assettax:vehicle, assettax:vehicle_create, assettax:vehicle_edit]
keywords: [ozb, onroerendezaakbelasting, woz, woz-waarde, bezwaar, gemeentelijke belastingen, aanslag, mrb, motorrijtuigenbelasting, wegenbelasting, road tax, property tax, kenteken, lease, auto, bestelauto]
---

# Property and vehicles (OZB and road tax)

## What it is for

Two taxes depend on what the company owns rather than on what it earns.

**Onroerendezaakbelasting (OZB)** is a municipal tax on buildings and land.

* The municipality values every property each year: the **WOZ value**, on
  1 January of the year before.
* Whoever **owns** the property on **1 January** pays the owner's part. For
  business premises (a *niet-woning*) whoever **uses** it on 1 January also
  pays the user's part. Renting an office can therefore mean OZB too.
* The **assessment** (aanslag gemeentelijke belastingen) usually arrives in
  February, often with sewerage or waste charges on the same paper.
* You can **object** (bezwaar) to the WOZ value or the tax within **6 weeks**
  of the date on the assessment. Pay it within **2 months**, or in instalments
  by direct debit if the municipality offers that. Objecting does not stop the
  payment term.

**Motorrijtuigenbelasting (MRB)**, or road tax, is due on every vehicle
registered in the company's name.

* It is paid in **periods of 3 months**, counted from the date on the
  registration card. A bill must be paid within **30 days** after a period
  starts; with a **monthly direct debit** the Belastingdienst collects a third
  of the quarterly amount around the 27th of each month.
* With an **operational lease** the lease company is the registered holder and
  pays the road tax; it is in the lease price. With a **financial lease** or a
  bought vehicle, the company pays.
* Vans (bestelauto's) of entrepreneurs have a lower rate; the
  Belastingdienst's bill shows the amount that applies.

Both taxes are business costs without VAT. Ledgerax books them on
**4110 Property taxes** and **4210 Road tax**.

## How to do it in Ledgerax

### Add a property

1. Go to *Accounting → Property & vehicles* and click **Add property**.
2. Enter a short name, the address and the **municipality**. Choose whether it
   is business premises or a home, and whether the company is the owner, the
   user, or both.
3. If the assessment is paid in instalments, tick **Paid in instalments by
   direct debit** and enter the number of terms.
4. Click **Save**. Check: the compliance calendar shows **Enter the OZB
   assessment** for this year, due 31 March.

### Enter and book the yearly assessment

1. Open the property and click **Enter assessment**.
2. Copy from the paper: the **date on the assessment**, the assessment number,
   the **WOZ value**, the **OZB** and any **other municipal charges**. Click
   **Save**.
3. Check the box on the right: Ledgerax shows the **last day to object** and
   the **payment date**, and puts both on the calendar. The task to enter the
   assessment is ticked off.
4. Attach the assessment and WOZ decision under **Attachments**.
5. Compare the WOZ value with similar buildings. If it is too high, send an
   objection to the municipality before the last day and tick **Objection
   sent**.
6. Click **Book as bill**. Ledgerax opens a **draft bill** from the
   municipality (supplier "Gemeente …", created the first time) without VAT on
   account 4110. Check the amounts and click **Approve**.
7. When the payment shows on the bank screen, link it to the bill. Check: the
   payment task on the calendar turns green.

### Add a vehicle

1. Click **Add vehicle**. Enter the registration number, make and model, and
   the type.
2. Choose how it is held. For an **operational lease** no road tax is due by
   the company and there are no reminders.
3. Enter the date the **tax periods start** (the date on the registration
   card), how you pay, and the **road tax per 3 months** from the
   Belastingdienst's bill.
4. Click **Save**. Check: with quarterly bills the calendar shows **Pay the
   road tax** for each period, 30 days after it starts.

### Keep a mileage log for it

Open the vehicle and click **Start a log** (or **Open**) to record its trips
in the [mileage log](mileage-log.md). A complete log proves how little it is
driven privately.

### Book road tax

1. Open the vehicle. The table shows the periods of the last 12 months and the
   next 6.
2. Click **Book as bill** on a period. Ledgerax opens a **draft bill** from the
   supplier "Belastingdienst" without VAT on account 4210. Approve it, and link
   the payment on the bank screen.
3. Sold the car or ended the lease? Edit the vehicle and enter the **sold or
   deregistered** date; no periods follow after it.
