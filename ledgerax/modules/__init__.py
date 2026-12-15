"""Which modules each company sees, and how customers ask for more.

The legal form, the company's place in a group and a few switches decide
the modules (:mod:`ledgerax.modules.rules`). When a customer needs a module
the rules don't give, they file a service request quoting the company ID;
the platform admin can then grant that module to that one company
(:class:`~ledgerax.modules.models.ModuleGrant`).
"""
