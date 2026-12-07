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


# --- Group overview: pick a company, its figures, Edit and documents --------------

PDF = b"%PDF-1.7\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


def _pdf(name="kvk-extract.pdf"):
    """A tiny PDF upload."""
    from django.core.files.uploadedfile import SimpleUploadedFile

    return SimpleUploadedFile(name, PDF, content_type="application/pdf")


def test_overview_lists_companies_and_shows_group_totals_by_default(client, group):
    html = (
        _login(client, group["alice"], group["acme_hold"])
        .get(reverse("web:group"))
        .content.decode()
    )
    assert "Your companies" in html and "Whole group" in html
    for key in ("acme_hold", "acme_ops", "part", "venture"):
        assert f'data-tile="{group[key].pk}"' in html
    assert 'id="attachments"' not in html  # documents only once a company is picked


def test_picking_a_company_shows_its_figures_edit_and_documents(client, group):
    venture = group["venture"]
    c = _login(client, group["alice"], group["acme_hold"])
    html = c.get(reverse("web:group"), {"company": venture.pk}).content.decode()
    assert 'id="figures-title" class="card-title truncate">Acme Ventures B.V.' in html
    assert f"{reverse('web:company_edit', args=[venture.pk])}?next=group" in html
    assert reverse("attachments:upload", args=["tenancy.company", venture.pk]) in html
    assert "Open company" in html  # not the active company


def test_htmx_pick_returns_only_the_panel(client, group):
    c = _login(client, group["alice"], group["acme_hold"])
    r = c.get(
        reverse("web:group"),
        {"company": group["part"].pk},
        HTTP_HX_REQUEST="true",
        HTTP_HX_TARGET="group-overview",
    )
    html = r.content.decode()
    assert html.lstrip().startswith('<div id="group-overview"')
    assert "Acme Participaties B.V." in html and "Ownership tree" not in html
    assert "HX-Target" in r["Vary"]


def test_member_cannot_pick_or_edit_a_company_they_cannot_see(client, group):
    c = _login(client, group["bob"], group["acme_ops"])
    html = c.get(reverse("web:group"), {"company": group["acme_hold"].pk}).content.decode()
    assert "Acme Holding B.V." not in html  # falls back to the group view
    html = c.get(reverse("web:group"), {"company": group["acme_ops"].pk}).content.decode()
    assert reverse("web:company_edit", args=[group["acme_ops"].pk]) not in html  # member, not owner
    assert reverse("attachments:upload", args=["tenancy.company", group["acme_ops"].pk]) in html


def test_attach_a_document_to_another_company_from_the_overview(client, group):
    from ledgerax.attachments import services

    venture = group["venture"]
    c = _login(client, group["alice"], group["acme_hold"])
    back = f"{reverse('web:group')}?company={venture.pk}"
    r = c.post(
        reverse("attachments:upload", args=["tenancy.company", venture.pk]),
        {"files": [_pdf()], "next": back},
    )
    assert r.status_code == 302 and r.url == back
    (att,) = services.for_record(venture)
    assert att.company_id == venture.pk  # stored with the picked company, not the active one
    r = c.get(reverse("attachments:download", args=[att.pk]))
    assert r.status_code == 200
    assert "kvk-extract.pdf" in c.get(back).content.decode()


def test_read_only_role_cannot_attach_to_that_company(client, group):
    from ledgerax.demo.factories import AccountUserFactory, UserFactory

    dave = UserFactory(email="dave@example.com", is_demo=False)
    AccountUserFactory(account=group["acme"], user=dave)
    MembershipFactory(company=group["acme_ops"], user=dave, role=Membership.Role.MEMBER)
    MembershipFactory(company=group["venture"], user=dave, role=Membership.Role.READ_ONLY)
    c = _login(client, dave, group["acme_ops"])
    venture = group["venture"]
    html = c.get(reverse("web:group"), {"company": venture.pk}).content.decode()
    assert reverse("attachments:upload", args=["tenancy.company", venture.pk]) not in html
    r = c.post(
        reverse("attachments:upload", args=["tenancy.company", venture.pk]), {"files": [_pdf()]}
    )
    assert r.status_code == 403
    # A company in another account stays invisible
    r = c.post(
        reverse("attachments:upload", args=["tenancy.company", group["beta_co"].pk]),
        {"files": [_pdf()]},
    )
    assert r.status_code == 404


def test_edit_from_overview_returns_to_the_overview(client, group):
    part = group["part"]
    c = _login(client, group["alice"], group["acme_hold"])
    url = reverse("web:company_edit", args=[part.pk]) + "?next=group"
    form = c.get(url)
    assert f"{reverse('web:group')}?company={part.pk}" in form.content.decode()  # Cancel
    data = {
        k: v
        for k, v in form.context["form"].initial.items()
        if v is not None and k in form.context["form"].fields
    }
    data.update(name="Acme Participaties II B.V.")
    r = c.post(url, data)
    assert r.status_code == 302, r.context["form"].errors if r.context else r
    assert r.url == f"{reverse('web:group')}?company={part.pk}"
    part.refresh_from_db()
    assert part.name == "Acme Participaties II B.V."
