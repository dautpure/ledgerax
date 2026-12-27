"""Row-level security: tax reserves are visible only inside their own account."""

from django.db import migrations

from ledgerax.core.rls import enable_rls_sql

POLICY = "account_id = ledgerax_current_account()"


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0001_rls_functions"),
        ("reserves", "0001_initial"),
    ]
    operations = [
        migrations.RunSQL(*enable_rls_sql("reserves_reservesetting", POLICY)),
        migrations.RunSQL(*enable_rls_sql("reserves_reservemove", POLICY)),
    ]
