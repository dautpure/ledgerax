"""Row-level security: bank rows are visible only inside their own account."""

from django.db import migrations

from ledgerax.core.rls import enable_rls_sql

TABLES = [
    "bank_bankaccount",
    "bank_bankimport",
    "bank_banktransaction",
    "bank_bankmatch",
    "bank_bankrule",
]


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0001_rls_functions"),
        ("bank", "0001_initial"),
    ]
    operations = [
        migrations.RunSQL(*enable_rls_sql(table, "account_id = ledgerax_current_account()"))
        for table in TABLES
    ]
