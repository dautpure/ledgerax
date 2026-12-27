"""Row-level security: readiness marks are visible only inside their own account."""

from django.db import migrations

from ledgerax.core.rls import enable_rls_sql


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0001_rls_functions"),
        ("readiness", "0001_initial"),
    ]
    operations = [
        migrations.RunSQL(
            *enable_rls_sql("readiness_readinessmark", "account_id = ledgerax_current_account()")
        )
    ]
