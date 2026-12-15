"""Row-level security: a customer sees only its own invoices from Ledgerax."""

from django.db import migrations

from ledgerax.core.rls import enable_rls_sql


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0001_rls_functions"),
        ("billing", "0001_initial"),
    ]
    operations = [
        migrations.RunSQL(
            *enable_rls_sql("billing_subscriptioninvoice", "account_id = ledgerax_current_account()")
        )
    ]
