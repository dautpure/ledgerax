"""Row-level security: a company's invoice design is visible only inside its own account."""

from django.db import migrations

from ledgerax.core.rls import enable_rls_sql


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0001_rls_functions"),
        ("sales", "0006_invoice_design_and_terms"),
    ]
    operations = [
        migrations.RunSQL(
            *enable_rls_sql("sales_invoicesettings", "account_id = ledgerax_current_account()")
        )
    ]
