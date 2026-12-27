"""Row-level security for e-mailed receipts: addresses and mails stay inside their account."""

from django.db import migrations

from ledgerax.core.rls import enable_rls_sql

POLICY = "account_id = ledgerax_current_account()"


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0001_rls_functions"),
        ("receipts", "0003_email_in"),
    ]
    operations = [
        migrations.RunSQL(*enable_rls_sql("receipts_inboundaddress", POLICY)),
        migrations.RunSQL(*enable_rls_sql("receipts_inboundemail", POLICY)),
    ]
