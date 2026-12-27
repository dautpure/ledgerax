---
title: Employees
summary: Put a person on the payroll with the data that decides their tax, premiums, pension, car and allowances, including a DGA.
section: Payroll and DGA
order: 1
screens: [payroll:employees, payroll:employee_create, payroll:employee, payroll:employment, payroll:employee_payslips, payroll:employee_payslips_zip, payroll:employee_jaaropgaven, payroll:employee_jaaropgave_file, payroll:employee_wkr, payroll:employee_wkr_remove]
audience: owners, accountants and customer admins
keywords: [werknemer, personeel, medewerker, dga, directeur-grootaandeelhouder, bsn, loonheffingskorting, 30%-regeling, auto van de zaak, bijtelling, pensioen]
---

# Employees

## What it is for

As soon as a company pays someone a salary, including the director who owns
it (the **DGA**), it becomes an employer. It must withhold wage tax, pay
employer premiums and file a monthly wage tax return. What exactly is
withheld depends on the person: their age (state pension age), whether the
**payroll tax credit** (loonheffingskorting) applies, whether they are a DGA
(no unemployment and disability insurance), a company car, the 30% ruling
and pension. The employee record holds exactly those facts.

## How to do it in Ledgerax

1. Go to *Payroll → Employees* and click **New employee**.
2. **Person**: name, address, date of birth, **BSN** (checked with the eleven
   test) and IBAN.
3. **Job and pay**: start date, contract type (a written permanent contract
   gets the low WW premium), hours per week, **gross monthly salary** and the
   holiday allowance percentage (8% by default). Tick *Pay holiday allowance
   every month* to pay it monthly.
4. Tick **Apply the payroll tax credit** only if this is the person's main
   job; it may be applied at one employer at a time.
5. **Director and group**: tick *Statutory director* and, for a
   director-shareholder with 5% or more of the shares, *Director-shareholder
   (DGA)*. If the person is employed here but works for another group company
   (a DGA employed by the holding who runs the werk-BV), pick it under
   **Works for**.
6. **Pension, 30% ruling and company car**: pension percentages over the
   salary above the franchise; the 30% ruling and its end date; the car's
   list price, whether it is zero-emission and what the employee pays for
   private use.
7. **Travel and home allowances**: usual kilometres and working-from-home days
   per month. The rate per kilometre is a company setting; see
   [Payroll](payroll.md).
8. Click **Save**. Check: the employee is in the list with their salary.

### Copy of ID, contract and other files

Open the employee and click the **Documents** tab. Upload the signed contract,
the copy of their ID (keep it for 5 years after the employment ends) and the
loonheffingen form there; payslips and jaaropgaven are filed for you. See
[Employee documents](employee-documents.md).

### The employee page

Click an employee to open their page. The top shows whether they are on the
payroll (**Active payroll** or *Left*), a **Latest payslip** button and a
**Signed agreement** button (the uploaded signed copy; until you upload one
it opens the template). Below it a strip shows what decides their pay:
salary per month and per year, pension, company car, 30% ruling and whether
they have reached **state pension age (AOW)**, which changes the tax and
premiums. Then five tabs:

* **Details & contract**: everything above, in cards. Click **Save changes**
  at the bottom. Check: the summary strip shows the new figures.
* **Payslips**: the year's gross and net pay, the pay schedule, and one row
  per month with gross wage, tax and pension, tax-free reimbursements and net
  payout. **Preview** opens the payslip, **PDF** the copy saved when the month
  was booked; **Download all (ZIP)** gives every saved payslip of the year.
* **Jaaropgaven**: a card per year (*Year to date* or *Final*) with the
  figures for the income tax return, and a list of all years. **Save PDF**
  stores the statement in the documents; **Download PDF** gets it. See
  [Salary statements](jaaropgave.md).
* **WKR budget**: perks given to this person outside the payslip. Click **Add
  WKR perk**, enter the date, description, amount and whether it uses the
  **free space** (vrije ruimte) or is a **targeted exemption** (gerichte
  vrijstelling, e.g. a sports subscription at work). Check: the amount appears
  in the list and free-space perks are added to the company's budget on
  *Payroll → WKR budget*. See [WKR](wkr.md).
* **Documents & contracts**: the signed files. See
  [Employee documents](employee-documents.md).

## Documents

**Agreement** prints an employment agreement, or a director's agreement for a
director, filled in from the data. It is a template: have your adviser check
it before signing.

## Good to know

* Changes apply to months you prepare or recalculate afterwards; booked months
  stay as they are.
* An employee with payslips can't be removed: set an **end date** instead.
* Only owners, accountants and customer admins can open the payroll screens,
  because they show salaries.
