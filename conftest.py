"""Shared pytest fixtures.

The test database role is an ordinary (non-superuser) table owner and every
tenant table uses FORCE ROW LEVEL SECURITY, so policies apply in tests just as
in production. Fixtures create data with the platform bypass on; tests that
check isolation switch to a tenant context explicitly, and requests through
the test client get their context from the real middleware.
"""

import pytest

from ledgerax.core.rls import RlsContext, set_context


@pytest.fixture(autouse=True)
def _platform_bypass(db):
    """Give fixtures the platform RLS bypass, and clear it afterwards."""
    set_context(RlsContext(bypass=True))
    yield
    set_context(RlsContext())


@pytest.fixture
def two_tenants():
    """Two accounts (Acme with two companies, Beta with one) and three users."""
    from ledgerax.demo.factories import (
        AccountFactory,
        AccountUserFactory,
        CompanyFactory,
        MembershipFactory,
        UserFactory,
    )
    from ledgerax.tenancy.models import Membership

    acme = AccountFactory(name="Acme", is_demo=False)
    beta = AccountFactory(name="Beta", is_demo=False)
    acme_hold = CompanyFactory(account=acme, name="Acme Holding B.V.")
    acme_ops = CompanyFactory(account=acme, name="Acme Ops B.V.", parent=acme_hold)
    beta_co = CompanyFactory(account=beta, name="Beta B.V.")
    alice = UserFactory(email="alice@example.com", is_demo=False)  # acme admin
    bob = UserFactory(email="bob@example.com", is_demo=False)  # acme member, ops only
    carol = UserFactory(email="carol@example.com", is_demo=False)  # beta owner
    AccountUserFactory(account=acme, user=alice, is_admin=True)
    AccountUserFactory(account=acme, user=bob)
    AccountUserFactory(account=beta, user=carol, is_admin=True)
    MembershipFactory(company=acme_hold, user=alice, role=Membership.Role.OWNER)
    MembershipFactory(company=acme_ops, user=alice, role=Membership.Role.OWNER)
    MembershipFactory(company=acme_ops, user=bob, role=Membership.Role.MEMBER)
    MembershipFactory(company=beta_co, user=carol, role=Membership.Role.OWNER)
    return {
        "acme": acme,
        "beta": beta,
        "acme_hold": acme_hold,
        "acme_ops": acme_ops,
        "beta_co": beta_co,
        "alice": alice,
        "bob": bob,
        "carol": carol,
    }
