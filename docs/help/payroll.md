---
title: Payroll
summary: Prepare, check and book each month's payslips, then copy the wage tax return figures into your payroll portal.
section: Payroll and DGA
order: 2
screens: [payroll:index, payroll:settings, payroll:run, payroll:payslips, payroll:wage_return, payroll:payslip, payroll:payslip_list]
audience: owners, accountants and customer admins
keywords: [salaris, loon, loonstrook, salarisstrook, payslip, loonheffingen, aangifte loonheffingen, wage tax, premies, vakantiegeld, holiday allowance, bonus]
---

# Payroll

## What it is for

Each month an employer:

1. works out every employee's **gross to net** pay: wage tax (loonbelasting
   and national insurance together, *loonheffing*), employee pension, tax-free
   allowances;
2. calculates its own **employer premiums**: unemployment (WW/AWf), disability
   (WIA/Aof), Whk and the Zvw health insurance levy;
3. gives each employee a **payslip** and pays the net salary;
4. files the **wage tax return** (aangifte loonheffingen) and pays the wage
   tax and premiums by the **end of the next month**.

Ledgerax calculates the payslips, books them and lays out the return. **It
never files anything itself**: you copy the figures into your payroll
software or the Belastingdienst's portal.

## How to do it in Ledgerax

### Once: settings

1. Go to *Payroll → Payroll settings* (or **Settings** on *Payroll → Pay runs*).
2. Enter the **payroll tax number** (loonheffingennummer), whether you are a
   large employer, your **Whk premium** from the Belastingdienst's yearly
   notice, the pay day and the holiday allowance month (May by default).
3. Under **Travel allowance per km (€)**, enter what your company pays its
   employees per kilometre, for example 0.19 or 0.23. A new company starts at
   0.23.
4. Click **Save**. If a month is still a draft, open it and click
   **Recalculate** so its payslips use the new settings. Check: the payslip
   shows the kilometres at your rate. Booked months stay as they are.

### Every month

1. On *Payroll → Pay runs*, click **Prepare** on the month. A payslip is made for
   everyone employed that month; part months are paid pro rata.
2. Click a payslip to add a **bonus**, **reimbursements**, **kilometres**,
   **working-from-home days** or **perks under the [WKR](wkr.md)**. To use a
   figure from elsewhere, type it in the **Type over a figure** box; leave it
   empty to let Ledgerax calculate it. Click **Save and recalculate**.
3. Check the month: gross, net and the wage tax return total. Open
   **Payslips** to see them as the employee will.
4. Click **Book payroll**. It posts the month on the pay date: salaries
   (4000), holiday allowance (4020, reserved on 1840), employer premiums
   (4010), pension (4030) and allowances (4040) against wage tax payable
   (1820), pension payable (1850) and net wages payable (1830).
   Check: the month shows *Booked*. Each employee's payslip is now also
   saved as a PDF on their **Documents** tab (see
   [Employee documents](employee-documents.md)).
5. Open **Wage tax return figures** and copy them into your payroll portal
   before the end of the next month.
6. Pay the net salaries and the wage tax from the bank, and link the
   payments on the bank screen.

**Undo booking** reverses the latest booked month and makes it a draft again.
The payslip PDFs it saved are withdrawn (kept, but hidden); booking again saves
new ones.

### The whole year at a glance

*Payroll → Payslips & wage tax* shows every payslip of the year: one row per
month, one column per employee, with the wage tax return total on the right.
Click an amount to open that payslip or that month's return figures.

### Keep the wage tax proof

Use the **Attachments** card on the month for the wage tax filing receipt and
payment proof. See [Attachments and documents](documents.md).

## How the figures are worked out

* **Wage tax**: the month's wage × 12, taxed over the year's brackets, less
  the general and labour tax credits when the payroll tax credit applies,
  divided by 12. Past state pension age the lower first bracket and credits
  apply.
* **One-off pay** (holiday allowance paid out, a bonus) is taxed at the
  marginal rate, like the special-payments table.
* **Premiums** on the premium wage, with the maximum premium wage applied
  cumulatively over the year. A DGA and employees past state pension age pay
  no WW and WIA premiums.
* **Company car**: the yearly addition (22%, or 18% up to € 30.000 for a
  zero-emission car in 2026) less the employee's own contribution.
* **Travel allowance**: kilometres × your company's rate. You may pay up to
  **€ 0,25** per km tax-free (2026, for the whole year). You are free to pay
  less. If you pay more, the part above € 0,25 is taxed as wage and shown on
  its own line of the payslip.
* **30% ruling**: up to 30% of the pay tax-free, as long as the taxable
  salary stays above the year's norm.

Rates are kept per year. If a year's official figures are not in Ledgerax
yet, the latest known year is used and the screen says so. Results can
differ by a few cents from the Belastingdienst's tables; type the figure over
if you need the exact table amount.

## Related

[Employees](employees.md) · [Salary statements](jaaropgave.md) ·
[Staff perks budget (WKR)](wkr.md) · [DGA customary salary](customary-salary.md) ·
[Payroll documents](payroll-documents.md)
