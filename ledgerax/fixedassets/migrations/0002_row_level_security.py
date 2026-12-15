"""Row-level security: fixed asset rows are visible only inside their own account."""

from django.db import migrations

from ledgerax.core.rls import enable_rls_sql

TABLES = ["fixedassets_fixedasset", "fixedassets_depreciationrun"]


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0001_rls_functions"),
        ("fixedassets", "0001_initial"),
    ]
    operations = [
        migrations.RunSQL(*enable_rls_sql(table, "account_id = ledgerax_current_account()"))
        for table in TABLES
    ]
