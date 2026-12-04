"""Turn on row-level security for every tenancy table.

* Accounts are visible inside their own context, and to users linked to them
  (so the account picker can list them).
* Account links and memberships are visible inside their account, and to the
  user they belong to (so sign-in can find the user's accounts).
* Companies are visible inside their account, and to users with a membership.
"""

from django.db import migrations

from ledgerax.core.rls import enable_rls_sql

POLICIES = {
    "tenancy_account": (
        "id = ledgerax_current_account() OR id IN ("
        "SELECT account_id FROM tenancy_accountuser WHERE user_id = ledgerax_current_user())"
    ),
    "tenancy_accountuser": (
        "account_id = ledgerax_current_account() OR user_id = ledgerax_current_user()"
    ),
    "tenancy_membership": (
        "account_id = ledgerax_current_account() OR user_id = ledgerax_current_user()"
    ),
    "tenancy_company": (
        "account_id = ledgerax_current_account() OR id IN ("
        "SELECT company_id FROM tenancy_membership WHERE user_id = ledgerax_current_user())"
    ),
}


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0001_rls_functions"),
        ("tenancy", "0002_initial"),
    ]
    operations = [
        migrations.RunSQL(*enable_rls_sql(table, using)) for table, using in POLICIES.items()
    ]
