# Demo data

For development and staging only. Production settings hard-disable it.

* **Admin console**: `/admin/` → *Development tools* → *Demo data*.
  *Generate* creates demo accounts (optionally making you admin of each, so you
  can open them in the app). *Delete all demo data* removes them.
* **Command line**: `python manage.py seed_demo --accounts 3 [--admin-email you@example.com]`
  and `python manage.py purge_demo`.

Each demo account is a Dutch group: a holding B.V. with one or two operating
B.V.s (fake KvK and VAT numbers), an owner, a member, an accountant and a
read-only user. Demo users sign in with password `ledgerax-demo`.

Only rows flagged `is_demo` are deleted. Real accounts and users are never
touched, even if you linked yourself to a demo account (only that link goes).
As later modules arrive, each adds its own demo data to the generator.
