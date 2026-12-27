"""Row-level security for corrections of filed VAT returns."""

from django.db import migrations

from ledgerax.core.rls import enable_rls_sql

TABLES = ["books_vatcorrection", "books_vatcorrectionentry"]


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0001_rls_functions"),
        ("books", "0011_vat_corrections"),
    ]
    operations = [
        migrations.RunSQL(*enable_rls_sql(table, "account_id = ledgerax_current_account()"))
        for table in TABLES
    ]
