"""Database rules for the ledger: tenant isolation, balanced entries, append-only.

* Row-level security on every ledger table (rows visible only in their account).
* A deferred constraint trigger rejects, at commit, any journal entry whose
  lines don't add up to zero or that has fewer than two lines.
* Posted entries and lines can't be updated or deleted, except by platform
  tasks running with the RLS bypass (demo purge, deleting an account).
  Clearing ``created_by`` when a user is deleted is allowed.
"""

from django.db import migrations

from ledgerax.core.rls import enable_rls_sql

TABLES = [
    "books_ledgeraccount",
    "books_vatperiod",
    "books_journalentry",
    "books_journalline",
    "books_numbersequence",
]

RULES = """
CREATE OR REPLACE FUNCTION books_assert_entry_balanced(eid bigint) RETURNS void
    LANGUAGE plpgsql AS $$
DECLARE
    diff numeric;
    n integer;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM books_journalentry WHERE id = eid) THEN
        RETURN;  -- the whole entry was deleted
    END IF;
    SELECT coalesce(sum(debit - credit), 0), count(*) INTO diff, n
        FROM books_journalline WHERE entry_id = eid;
    IF n < 2 THEN
        RAISE EXCEPTION 'Journal entry % needs at least two lines (has %)', eid, n
            USING ERRCODE = 'check_violation';
    END IF;
    IF diff <> 0 THEN
        RAISE EXCEPTION 'Journal entry % is not balanced: debit - credit = %', eid, diff
            USING ERRCODE = 'check_violation';
    END IF;
END $$;

CREATE OR REPLACE FUNCTION books_check_line_balance() RETURNS trigger
    LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP IN ('INSERT', 'UPDATE') THEN
        PERFORM books_assert_entry_balanced(NEW.entry_id);
    END IF;
    IF TG_OP = 'DELETE' OR (TG_OP = 'UPDATE' AND OLD.entry_id <> NEW.entry_id) THEN
        PERFORM books_assert_entry_balanced(OLD.entry_id);
    END IF;
    RETURN NULL;
END $$;

CREATE OR REPLACE FUNCTION books_check_entry_balance() RETURNS trigger
    LANGUAGE plpgsql AS $$
BEGIN
    PERFORM books_assert_entry_balanced(NEW.id);
    RETURN NULL;
END $$;

CREATE CONSTRAINT TRIGGER books_journalline_balanced
    AFTER INSERT OR UPDATE OR DELETE ON books_journalline
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION books_check_line_balance();

CREATE CONSTRAINT TRIGGER books_journalentry_balanced
    AFTER INSERT ON books_journalentry
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION books_check_entry_balance();

CREATE OR REPLACE FUNCTION books_append_only() RETURNS trigger
    LANGUAGE plpgsql AS $$
BEGIN
    IF ledgerax_rls_bypass() THEN
        RETURN coalesce(NEW, OLD);
    END IF;
    RAISE EXCEPTION 'Posted ledger entries cannot be changed or deleted; post a reversal instead'
        USING ERRCODE = 'restrict_violation';
END $$;

CREATE OR REPLACE FUNCTION books_entry_append_only() RETURNS trigger
    LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE'
       AND ROW(NEW.id, NEW.account_id, NEW.company_id, NEW.number, NEW.date, NEW.description,
               NEW.source, NEW.reference, NEW.vat_period_id, NEW.reversal_of_id)
           IS NOT DISTINCT FROM
           ROW(OLD.id, OLD.account_id, OLD.company_id, OLD.number, OLD.date, OLD.description,
               OLD.source, OLD.reference, OLD.vat_period_id, OLD.reversal_of_id) THEN
        RETURN NEW;  -- only created_by changed (a user was deleted)
    END IF;
    IF ledgerax_rls_bypass() THEN
        RETURN coalesce(NEW, OLD);
    END IF;
    RAISE EXCEPTION 'Posted ledger entries cannot be changed or deleted; post a reversal instead'
        USING ERRCODE = 'restrict_violation';
END $$;

CREATE TRIGGER books_journalentry_append_only
    BEFORE UPDATE OR DELETE ON books_journalentry
    FOR EACH ROW EXECUTE FUNCTION books_entry_append_only();

CREATE TRIGGER books_journalline_append_only
    BEFORE UPDATE OR DELETE ON books_journalline
    FOR EACH ROW EXECUTE FUNCTION books_append_only();
"""

RULES_REVERSE = """
DROP TRIGGER IF EXISTS books_journalline_append_only ON books_journalline;
DROP TRIGGER IF EXISTS books_journalentry_append_only ON books_journalentry;
DROP TRIGGER IF EXISTS books_journalentry_balanced ON books_journalentry;
DROP TRIGGER IF EXISTS books_journalline_balanced ON books_journalline;
DROP FUNCTION IF EXISTS books_entry_append_only();
DROP FUNCTION IF EXISTS books_append_only();
DROP FUNCTION IF EXISTS books_check_entry_balance();
DROP FUNCTION IF EXISTS books_check_line_balance();
DROP FUNCTION IF EXISTS books_assert_entry_balanced(bigint);
"""


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0001_rls_functions"),
        ("books", "0002_initial"),
    ]
    operations = [
        *(
            migrations.RunSQL(*enable_rls_sql(table, "account_id = ledgerax_current_account()"))
            for table in TABLES
        ),
        migrations.RunSQL(RULES, RULES_REVERSE),
    ]
