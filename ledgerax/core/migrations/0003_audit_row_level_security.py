"""Row-level security for the audit log.

Tenant events are visible only inside their account. Platform events (no
account, e.g. a failed sign-in) are written and read only with the platform
bypass (see ``ledgerax.core.audit.record``).
"""

from django.db import migrations

FORWARD = """
ALTER TABLE core_auditevent ENABLE ROW LEVEL SECURITY;
ALTER TABLE core_auditevent FORCE ROW LEVEL SECURITY;
CREATE POLICY core_auditevent_tenant_isolation ON core_auditevent
    USING (ledgerax_rls_bypass() OR account_id = ledgerax_current_account())
    WITH CHECK (ledgerax_rls_bypass() OR account_id = ledgerax_current_account());
"""

REVERSE = """
DROP POLICY IF EXISTS core_auditevent_tenant_isolation ON core_auditevent;
ALTER TABLE core_auditevent NO FORCE ROW LEVEL SECURITY;
ALTER TABLE core_auditevent DISABLE ROW LEVEL SECURITY;
"""


class Migration(migrations.Migration):
    dependencies = [("core", "0002_initial")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]
