"""Row-level security: an e-mail is visible only inside its own account."""

from django.db import migrations

from ledgerax.core.rls import enable_rls_sql


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0001_rls_functions"),
        ("outbox", "0001_initial"),
    ]
    operations = [
        migrations.RunSQL(
            *enable_rls_sql("outbox_sentmail", "account_id = ledgerax_current_account()")
        )
    ]
