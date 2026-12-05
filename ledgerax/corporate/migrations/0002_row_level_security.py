"""Row-level security: corporate rows are visible only inside their own account."""

from django.db import migrations

from ledgerax.core.rls import enable_rls_sql

TABLES = [
    "corporate_shareholder",
    "corporate_dividend",
    "corporate_dividendshare",
    "corporate_vpbestimate",
    "corporate_fiscalunity",
    "corporate_fiscalunitymember",
]


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0001_rls_functions"),
        ("corporate", "0001_initial"),
    ]
    operations = [
        migrations.RunSQL(*enable_rls_sql(table, "account_id = ledgerax_current_account()"))
        for table in TABLES
    ]
