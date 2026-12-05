"""General ledger: chart of accounts, VAT codes and periods, balanced journal entries.

Every other module (invoices, bills, expenses, later bank and payroll) posts
to the ledger through :func:`ledgerax.books.posting.post_entry`.
"""
