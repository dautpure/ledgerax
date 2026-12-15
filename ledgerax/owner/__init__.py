"""The owner's side of a sole proprietorship (eenmanszaak) or partnership (VOF).

The profit of these businesses is not taxed in the business but in the
owner's personal income tax (inkomstenbelasting, IB), box 1. This app gives
the owner what that needs:

* an **income tax estimate** per year: profit from the ledger, the
  entrepreneur's deductions (zelfstandigenaftrek, startersaftrek), the
  small-business profit exemption (MKB-winstvrijstelling), the small
  investment deduction (KIA), box 1 tax with the general and labour tax
  credits, and the income-related Zvw contribution (:mod:`.income_tax`);
* the **hours criterion** (urencriterium) tracker: at least 1,225 hours a
  year on the business, fed from the timesheets plus a log of other
  business hours (:mod:`.hours`);
* the **private account**: money the owner takes out or puts in, and the
  yearly correction for private use of the car and phone (:mod:`.private`);
* the **move to a BV**: deadlines, a checklist, and the opening balance of
  the BV carried over from the eenmanszaak (:mod:`.conversion`).

Rates and amounts per year live in :mod:`.rates`. Ledgerax prepares the
figures; the owner or their adviser files the return.
"""
