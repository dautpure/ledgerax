"""Row-level security: one account can never read or write another's rows."""

import pytest
from django.db import DatabaseError, transaction

from ledgerax.core.models import AuditEvent
from ledgerax.core.rls import tenant_context
from ledgerax.tenancy.models import Account, AccountUser, Company, Membership


def test_db_role_is_subject_to_rls(django_db_setup, db):
    from django.db import connection

    with connection.cursor() as cur:
        cur.execute("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
        assert cur.fetchone() == (False, False), "tests must run as a role that RLS applies to"


def test_no_context_sees_nothing(two_tenants):
    with tenant_context(None, None):
        assert Account.objects.count() == 0
        assert Company.objects.count() == 0
        assert Membership.objects.count() == 0
        assert AccountUser.objects.count() == 0


def test_account_context_sees_only_its_rows(two_tenants):
    t = two_tenants
    with tenant_context(t["acme"].pk):
        assert set(Company.objects.values_list("name", flat=True)) == {
            "Acme Holding B.V.",
            "Acme Ops B.V.",
        }
        assert list(Account.objects.values_list("name", flat=True)) == ["Acme"]
        assert not Membership.objects.filter(company=t["beta_co"]).exists()
    with tenant_context(t["beta"].pk):
        assert list(Company.objects.values_list("name", flat=True)) == ["Beta B.V."]


def test_lookup_by_id_across_accounts_fails(two_tenants):
    t = two_tenants
    with tenant_context(t["acme"].pk), pytest.raises(Company.DoesNotExist):
        Company.objects.get(pk=t["beta_co"].pk)


def test_cannot_write_into_another_account(two_tenants):
    t = two_tenants
    with tenant_context(t["acme"].pk):
        with pytest.raises(DatabaseError), transaction.atomic():
            Company.objects.create(account=t["beta"], name="Sneaky B.V.")
        # Updates to invisible rows silently affect nothing.
        assert Company.objects.filter(pk=t["beta_co"].pk).update(name="Hacked") == 0
    with tenant_context(t["beta"].pk):
        assert Company.objects.get(pk=t["beta_co"].pk).name == "Beta B.V."


def test_user_context_sees_own_links_across_accounts(two_tenants):
    t = two_tenants
    with tenant_context(None, t["bob"].pk):
        assert list(AccountUser.objects.values_list("account__name", flat=True)) == ["Acme"]
        assert list(Membership.objects.values_list("company__name", flat=True)) == ["Acme Ops B.V."]
        assert list(Company.objects.values_list("name", flat=True)) == ["Acme Ops B.V."]


def test_audit_events_are_isolated(two_tenants):
    t = two_tenants
    with tenant_context(t["beta"].pk):
        assert AuditEvent.objects.exists()
        assert not AuditEvent.objects.filter(account=t["acme"]).exists()
    with tenant_context(None, None):
        # Platform events (no account) are written via the audit helper but
        # cannot be read without the bypass.
        from ledgerax.core import audit

        audit.record("login_failed", summary="x")
        assert AuditEvent.objects.count() == 0
        with pytest.raises(DatabaseError), transaction.atomic():
            AuditEvent.objects.create(action="forged", summary="x", account=t["acme"])
