"""Row-level security: receipts are visible only inside their own account."""

from django.db import migrations

from ledgerax.core.rls import enable_rls_sql


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0001_rls_functions"),
        ("receipts", "0001_initial"),
    ]
    operations = [
        migrations.RunSQL(*enable_rls_sql("receipts_receipt", "account_id = ledgerax_current_account()"))
    ]
