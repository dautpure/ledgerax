"""Row-level security: a reminder is visible only inside its own account."""

from django.db import migrations

from ledgerax.core.rls import enable_rls_sql


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0001_rls_functions"),
        ("sales", "0009_invoice_reminders"),
    ]
    operations = [
        migrations.RunSQL(
            *enable_rls_sql("sales_invoicereminder", "account_id = ledgerax_current_account()")
        )
    ]
