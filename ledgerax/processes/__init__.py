"""Processes: everything a company has to do, and where to do it in Ledgerax.

A *process* is a piece of recurring or one-off business work, such as filing
the VAT return, paying a dividend or registering a new employee. The
framework has three parts:

* :mod:`ledgerax.processes.registry`: the building blocks (``Process``,
  ``Step``, ``Document``) and the sections they are grouped in;
* :mod:`ledgerax.processes.catalogue`: the processes themselves, as plain
  data. Adding a process means adding one entry there;
* :mod:`ledgerax.processes.services`: which processes apply to a company and
  their status, taken from the compliance calendar.

The Processes page, the process detail panel and the sidebar section panels
and badges are built from these.
"""
