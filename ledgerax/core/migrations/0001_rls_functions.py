"""SQL helper functions used by every row-level security policy."""

from django.db import migrations

FORWARD = """
CREATE OR REPLACE FUNCTION ledgerax_current_account() RETURNS bigint
    LANGUAGE sql STABLE AS
    $$ SELECT NULLIF(current_setting('app.account_id', true), '')::bigint $$;
CREATE OR REPLACE FUNCTION ledgerax_current_user() RETURNS bigint
    LANGUAGE sql STABLE AS
    $$ SELECT NULLIF(current_setting('app.user_id', true), '')::bigint $$;
CREATE OR REPLACE FUNCTION ledgerax_rls_bypass() RETURNS boolean
    LANGUAGE sql STABLE AS
    $$ SELECT coalesce(current_setting('app.rls_bypass', true), '') = 'on' $$;
"""

REVERSE = """
DROP FUNCTION IF EXISTS ledgerax_current_account();
DROP FUNCTION IF EXISTS ledgerax_current_user();
DROP FUNCTION IF EXISTS ledgerax_rls_bypass();
"""


class Migration(migrations.Migration):
    initial = True
    dependencies: list = []
    operations = [migrations.RunSQL(FORWARD, REVERSE)]
