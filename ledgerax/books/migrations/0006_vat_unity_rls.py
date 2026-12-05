"""Row-level security for VAT unities (btw-eenheid)."""

from django.db import migrations

from ledgerax.core.rls import enable_rls_sql

TABLES = ["books_vatunity", "books_vatunitymember"]


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0001_rls_functions"),
        ("books", "0005_vat_returns_and_unity"),
    ]
    operations = [
        migrations.RunSQL(*enable_rls_sql(table, "account_id = ledgerax_current_account()"))
        for table in TABLES
    ]
