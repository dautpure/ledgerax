"""Turn on row-level security for join requests.

A customer account sees its own requests; the person who asked sees theirs.
"""

from django.db import migrations

from ledgerax.core.rls import enable_rls_sql


class Migration(migrations.Migration):
    """Enable RLS on ``signup_joinrequest``."""

    dependencies = [("signup", "0001_initial")]

    operations = [
        migrations.RunSQL(
            *enable_rls_sql(
                "signup_joinrequest",
                "account_id = ledgerax_current_account() OR user_id = ledgerax_current_user()",
            )
        )
    ]
