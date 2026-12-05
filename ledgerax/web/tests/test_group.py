"""Group structure: linking companies, the tree, the popup figures, and access rules."""

import datetime as dt
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.urls import reverse

from ledgerax.demo.factories import CompanyFactory, MembershipFactory
from ledgerax.sales.models import Invoice, InvoiceLine
from ledgerax.sales.services import finalise
from ledgerax.tenancy.models import Company, Membership
from ledgerax.web.company_forms import CompanyLinkForm
from ledgerax.web.group import build_tree, totals
from ledgerax.web.templatetags.ui import initials, pct


def _login(client, user, company):
    """Sign in ``user`` with ``company`` active."""
    client.force_login(user)
    session = client.session
    session["active_company_id"] = company.pk
    session.save()
    return client


@pytest.fixture
def group(two_tenants):
    """Acme Holding > (Acme Ops 100%, Acme Participaties 100% > Acme Ventures 51%)."""
    acme, hold = two_tenants["acme"], two_tenants["acme_hold"]
    ops = two_tenants["acme_ops"]
    ops.ownership_percentage = Decimal(100)
    ops.save()
    part = CompanyFactory(
        account=acme, name="Acme Participaties B.V.", parent=hold, ownership_percentage=100
    )
    venture = CompanyFactory(
        account=acme, name="Acme Ventures B.V.", parent=part, ownership_percentage=51
    )
    for c in (part, venture):
        MembershipFactory(company=c, user=two_tenants["alice"], role=Membership.Role.OWNER)
    return {**two_tenants, "part": part, "venture": venture}


def test_pct_filter():
    assert pct(Decimal("100.00")) == "100%"
    assert pct(Decimal("60.50")) == "60,5%"
    assert pct(None) == ""


def test_initials_filter():
    assert initials("Forcelocker Holding B.V.") == "FH"
    assert initials("Forcelocker B.V.") == "FO"


def test_tree_has_three_levels_from_topmost_parent(group):
    roots = build_tree(Company.objects.filter(account=group["acme"]), dt.date(2026, 12, 5))
    assert [r.company.name for r in roots] == ["Acme Holding B.V."]
    hold = roots[0]
    assert [c.company.name for c in hold.children] == ["Acme Ops B.V.", "Acme Participaties B.V."]
    venture = hold.children[1].children[0]
    assert venture.company == group["venture"] and venture.depth == 2
    assert totals(roots).companies == 4


def test_company_without_visible_parent_becomes_a_root(group):
    roots = build_tree([group["acme_ops"], group["venture"]], dt.date(2026, 12, 5))
    assert {r.company.name for r in roots} == {"Acme Ops B.V.", "Acme Ventures B.V."}


def test_model_refuses_loops_and_other_accounts(group):
    hold = group["acme_hold"]
    hold.parent = group["venture"]
    with pytest.raises(ValidationError, match="subsidiaries"):
        hold.full_clean()
    venture = group["venture"]
    venture.parent = group["beta_co"]
    with pytest.raises(ValidationError, match="same account"):
        venture.full_clean()
    lone = Company(account=group["acme"], name="Lone B.V.", ownership_percentage=50)
    with pytest.raises(ValidationError):
        lone.full_clean()


def test_database_constraints(group):
    with pytest.raises(IntegrityError), transaction.atomic():
        Company.objects.filter(pk=group["venture"].pk).update(ownership_percentage=150)
    with pytest.raises(IntegrityError), transaction.atomic():
        Company.objects.filter(pk=group["venture"].pk).update(parent=group["venture"].pk)


def test_link_form_hides_self_and_subsidiaries(group):
    form = CompanyLinkForm(instance=group["part"])
    names = set(form.fields["parent"].queryset.values_list("name", flat=True))  # type: ignore[attr-defined]
    assert names == {"Acme Holding B.V.", "Acme Ops B.V."}


def test_group_page_renders_tree_and_popup_figures(client, group, books):
    company = books["company"]
    inv = Invoice.objects.create(
        account=company.account,
        company=company,
        contact=books["customer"],
        issue_date=dt.date(2026, 10, 2),
        due_date=dt.date(2026, 10, 16),
    )
    InvoiceLine.objects.create(
        invoice=inv, description="Consulting", quantity=Decimal(2), unit_price=Decimal(100)
    )
    finalise(inv)
    html = (
        _login(client, group["alice"], group["acme_hold"])
        .get(reverse("web:group"))
        .content.decode()
    )
    assert "Acme Ventures B.V." in html and "51%" in html
    assert f'id="card-{group["venture"].pk}"' in html
    assert "€ 242,00" in html  # Acme Ops receivable, in its popup and the totals
    assert "1 invoice overdue" in html
    assert "Beta B.V." not in html  # other tenant
    assert reverse("web:company_link", args=[group["venture"].pk]) in html


def test_member_sees_only_own_companies_and_cannot_link(client, group):
    c = _login(client, group["bob"], group["acme_ops"])
    html = c.get(reverse("web:group")).content.decode()
    assert "Acme Ops B.V." in html and "Acme Holding B.V." not in html
    assert c.get(reverse("web:company_link", args=[group["acme_ops"].pk])).status_code == 403


def test_admin_changes_parent_and_share(client, group):
    c = _login(client, group["alice"], group["acme_hold"])
    url = reverse("web:company_link", args=[group["venture"].pk])
    assert c.get(url).status_code == 200
    r = c.post(url, {"parent": group["acme_hold"].pk, "ownership_percentage": "75"})
    assert r.status_code == 302 and r.url == reverse("web:group")
    group["venture"].refresh_from_db()
    assert group["venture"].parent == group["acme_hold"]
    assert group["venture"].ownership_percentage == Decimal(75)
    # Clearing the parent clears the share too
    c.post(url + "?next=company", {"parent": "", "ownership_percentage": "75"})
    group["venture"].refresh_from_db()
    assert group["venture"].parent is None and group["venture"].ownership_percentage is None


def test_admin_cannot_create_a_loop_or_link_other_account(client, group):
    c = _login(client, group["alice"], group["acme_hold"])
    url = reverse("web:company_link", args=[group["acme_hold"].pk])
    r = c.post(url, {"parent": group["venture"].pk, "ownership_percentage": "10"})
    assert r.status_code == 200  # form re-shown with an error
    group["acme_hold"].refresh_from_db()
    assert group["acme_hold"].parent is None
    other = reverse("web:company_link", args=[group["beta_co"].pk])
    assert c.get(other).status_code == 404


def test_company_details_shows_group_card(client, group):
    c = _login(client, group["alice"], group["part"])
    html = c.get(reverse("web:company")).content.decode()
    assert "Acme Holding B.V." in html and "Acme Ventures B.V. (51%)" in html
    assert "?next=company" in html
