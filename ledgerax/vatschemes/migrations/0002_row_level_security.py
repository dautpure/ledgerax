"""Row-level security: KOR, ICP and one-stop-shop rows are visible only inside their own account."""

from django.db import migrations

from ledgerax.core.rls import enable_rls_sql

TABLES = ["vatschemes_vatscheme", "vatschemes_icpfiling", "vatschemes_ossfiling"]


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0001_rls_functions"),
        ("vatschemes", "0001_initial"),
    ]
    operations = [
        migrations.RunSQL(*enable_rls_sql(table, "account_id = ledgerax_current_account()"))
        for table in TABLES
    ]
