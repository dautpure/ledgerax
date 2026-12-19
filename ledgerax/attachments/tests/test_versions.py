"""Generated files are versioned: a new run adds v2, v1 is kept, nothing is overwritten."""

import pytest
from django.db import connection

from ledgerax.attachments import services
from ledgerax.attachments.models import Attachment

PDF = b"%PDF-1.4\n%test\n"


@pytest.fixture
def company(two_tenants):
    """Acme Ops B.V."""
    return two_tenants["acme_ops"]


def _file(company, content, user=None):
    return services.file_generated(
        company,
        content,
        document="test-doc",
        period="2026-Q4",
        reference="test:1",
        process="vat-return",
        note="Test document Q4 2026",
        user=user,
        company_slug=services.company_slug(company),
    )


def test_versions_are_added_never_overwritten(company):
    first = _file(company, PDF + b"1")
    assert first.version == 1 and first.name == "test-doc_acme-ops_2026-Q4_v1.pdf"
    assert (first.process, first.period) == ("vat-return", "2026-Q4")
    assert _file(company, PDF + b"1") is None  # same content: nothing new
    second = _file(company, PDF + b"2")
    assert second.version == 2 and second.name.endswith("_v2.pdf")
    first.refresh_from_db()
    assert first.is_removed and first.file.name != second.file.name
    assert [a.version for a in services.versions(second)] == [2, 1]
    # Going back to the first content still makes a new version.
    assert _file(company, PDF + b"1").version == 3


def test_company_slug_drops_the_legal_form(company):
    company.name = "Mansvelt Holding B.V."
    assert services.company_slug(company) == "mansvelt-holding"


def test_version_cannot_be_changed_afterwards(company):
    from django.db import DatabaseError, transaction

    from ledgerax.core.rls import RlsContext, set_context

    att = _file(company, PDF + b"x")
    set_context(RlsContext(account_id=company.account_id))
    try:
        with pytest.raises(DatabaseError), transaction.atomic():
            Attachment.objects.filter(pk=att.pk).update(version=9)
        with pytest.raises(DatabaseError), transaction.atomic():
            Attachment.objects.filter(pk=att.pk).update(period="2027-Q1")
    finally:
        set_context(RlsContext(bypass=True))
    assert connection.is_usable()
