# Payroll

*Team → Payroll* shows the payroll year of the active company: one row per
month with its status, gross pay, net pay and the amount of the wage tax
return.

Ledgerax calculates the payslips and books them, and lays out the monthly
wage tax return (aangifte loonheffingen) for you to copy into your payroll
tax software or the Belastingdienst's portal. **It never files anything
itself.**

## A month's payroll

1. **Prepare** creates a payslip for everyone employed that month. Part
   months are paid pro rata by calendar day.
2. Click a payslip to add a **bonus**, **reimbursements**, **kilometres**,
   **working-from-home days** or **perks under the WKR**. To use a figure
   from elsewhere, type it in the **Type over a figure** box; leave it
   empty to let Ledgerax calculate it. Typed figures are kept when you
   recalculate.
3. **Book payroll** posts the month, dated on the pay date: salaries
   (4000), holiday allowance earned (4020, reserved on 1840), employer
   premiums (4010), pension (4030) and tax-free allowances (4040) against
   wage tax payable (1820), pension payable (1850) and net wages payable
   (1830). Months are booked in order.
4. Pay the net salaries and the wage tax from the bank and link the
   payments on the bank screen.

**Undo booking** reverses the entry and makes the month a draft again
(the latest month first).

## How the figures are worked out

* **Wage tax**: the month's wage times 12, taxed over the year's brackets,
  less the general and labour tax credits when the payroll tax credit
  applies, divided by 12. Past state pension age the lower first bracket
  and credits apply.
* **One-off pay** (holiday allowance paid out, bonus) is taxed at the
  marginal rate, like the special-payments table.
* **Premiums**: WW (low or high), WIA (small or large employer) and your
  own Whk rate on the premium wage, and the Zvw levy for everyone. The
  maximum premium wage is applied cumulatively over the year. A DGA and
  employees past state pension age pay no WW and WIA premiums.
* **Holiday allowance** is reserved each month and paid in the month set
  in the payroll settings (May by default), or when someone leaves.
* **Company car**: the yearly addition (22%, or 18% up to EUR 30,000 for a
  zero-emission car in 2026) less the employee's own contribution.
* **30% ruling**: up to 30% of the pay is tax-free, as long as the taxable
  salary stays above the year's norm.

Rates are kept per year. If a year's official figures are not in Ledgerax
yet, the latest known year is used and the screen says so. Results can
differ by a few cents from the Belastingdienst's tables; type the figure
over if you need the exact table amount.

## Documents

* **Payslips**: one per page, to print or save as PDF.
* **Wage tax return figures**: per employee and in total, with the due date
  (the end of the next month).

See also [Salary statements](jaaropgave.md), [Staff perks budget
(WKR)](wkr.md), [DGA customary salary](customary-salary.md) and
[Payroll documents](payroll-documents.md).

## Settings

**Settings** holds the payroll tax number, whether you are a large
employer, your Whk premium from the Belastingdienst's yearly notice, the
pay day and the holiday allowance month.

The monthly wage tax return and the salary statements also appear in the
[compliance calendar](compliance-calendar.md), linked to these screens.
