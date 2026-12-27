"""Modules by legal form, switches, group and grants; service requests and isolation."""

import datetime as dt
from typing import Any, cast

import pytest

from ledgerax.compliance.calendar import wanted_tasks
from ledgerax.core.rls import tenant_context
from ledgerax.demo.factories import CompanyFactory as _CompanyFactory
from ledgerax.modules.models import ModuleGrant, ServiceRequest
from ledgerax.modules.rules import modules_for
from ledgerax.modules.services import file_request, grant_module, revoke_grant
from ledgerax.tenancy.models import Company
from ledgerax.users.models import User
from ledgerax.web.navigation import navigation_for

LF = Company.LegalForm


def CompanyFactory(**kwargs: Any) -> Company:  # noqa: N802 - reads like the factory
    """Create a company with the demo factory, typed as a Company."""
    return cast(Company, _CompanyFactory(**kwargs))


def _labels(company):
    return {i.label for s in navigation_for(modules_for(company)) for i in s.items}


def _switch(client, company):
    client.post("/switch-company/", {"company_id": company.pk, "next": "/"})


def test_eenmanszaak_has_owner_screens_but_no_vpb_or_dividends(two_tenants):
    sole = CompanyFactory(account=two_tenants["acme"], legal_form=LF.EENMANSZAAK)
    on = modules_for(sole)
    assert {"sales", "vat", "timesheets", "year_end", "income_tax", "bv_conversion"} <= on.enabled
    assert not {"vpb", "dividends", "payroll", "group"} & on.enabled
    labels = _labels(sole)
    assert "Invoices" in labels and "Bank & reconciliation" in labels
    assert "Corporate tax (Vpb)" not in labels and "Dividends" not in labels
    assert "Group structure" not in labels and "Employees" not in labels


def test_bv_payroll_follows_has_employees(two_tenants):
    bv = CompanyFactory(account=two_tenants["beta"])
    assert "payroll" not in modules_for(bv).enabled
    assert {"vpb", "dividends", "year_end"} <= modules_for(bv).enabled
    assert not {"income_tax", "bv_conversion"} & modules_for(bv).enabled
    bv.has_employees = True
    assert {"payroll", "customary_salary"} <= modules_for(bv).enabled
    assert "Pay runs" in _labels(bv)


def test_group_features_appear_by_themselves(two_tenants):
    ops = two_tenants["acme_ops"]  # owned by Acme Holding
    on = modules_for(ops)
    assert {"group", "management_fee"} <= on.enabled
    beta = two_tenants["beta_co"]  # alone in its account
    assert not {"group", "management_fee"} & modules_for(beta).enabled


def test_holding_switches_sales_and_vat(two_tenants):
    holding = CompanyFactory(
        account=two_tenants["acme"],
        legal_form=LF.HOLDING_BV,
        sells_to_customers=False,
        vat_status=Company.VatStatus.NONE,
    )
    on = modules_for(holding)
    assert not {"sales", "vat", "timesheets"} & on.enabled
    assert {"dividends", "vpb"} <= on.enabled
    holding.sells_to_customers = True
    holding.vat_status = Company.VatStatus.CHARGES
    assert {"sales", "vat", "timesheets"} <= modules_for(holding).enabled


def test_kor_hides_vat_returns_and_their_deadlines(two_tenants):
    sole = CompanyFactory(
        account=two_tenants["acme"], legal_form=LF.EENMANSZAAK, vat_status=Company.VatStatus.KOR
    )
    sole.created_at = dt.datetime(2025, 1, 1, tzinfo=dt.UTC)
    assert "vat" not in modules_for(sole).enabled
    kinds = {t.kind for t in wanted_tasks(sole, dt.date(2026, 12, 15))}
    assert "vat" not in kinds and "vpb" not in kinds and "annual_accounts" not in kinds
    assert "income_tax" in kinds


def test_timeline_deadlines_follow_the_legal_form(two_tenants):
    bv = CompanyFactory(account=two_tenants["beta"])
    bv.created_at = dt.datetime(2025, 1, 1, tzinfo=dt.UTC)
    kinds = {t.kind for t in wanted_tasks(bv, dt.date(2026, 12, 15))}
    assert {"vat", "vpb", "annual_accounts"} <= kinds
    bv.legal_form = LF.EENMANSZAAK
    kinds = {t.kind for t in wanted_tasks(bv, dt.date(2026, 12, 15))}
    assert "vpb" not in kinds and "annual_accounts" not in kinds and "vat" in kinds


def test_grant_adds_a_module_for_one_company_and_revoke_hides_it(two_tenants, mailoutbox):
    staff = User.objects.create_superuser("info@forcelocker.com", "platform-pass-123")
    a = CompanyFactory(account=two_tenants["acme"], legal_form=LF.EENMANSZAAK)
    b = CompanyFactory(account=two_tenants["acme"], legal_form=LF.EENMANSZAAK)
    req = file_request(a, two_tenants["alice"], subject="Dividends", module="dividends")
    assert req.status == ServiceRequest.Status.OPEN
    assert mailoutbox and a.reference in mailoutbox[0].subject
    grant = grant_module(a, "dividends", staff, request=req)
    req.refresh_from_db()
    assert req.status == ServiceRequest.Status.DONE and req.answered_by == staff
    assert "dividends" in modules_for(a).enabled and "dividends" in modules_for(a).granted
    assert "dividends" not in modules_for(b).enabled  # only the one company
    assert grant_module(a, "dividends", staff) == grant  # no duplicates
    revoke_grant(grant)
    assert "dividends" not in modules_for(a).enabled
    assert ModuleGrant.objects.filter(pk=grant.pk).exists()  # kept as history
    with pytest.raises(ValueError):
        grant_module(a, "nonsense", staff)


def test_company_ids_are_unique_and_readable(two_tenants):
    refs = {c.reference or "" for c in Company.objects.all()}
    assert len(refs) == Company.objects.count()
    for ref in refs:
        assert ref.startswith("LX-") and len(ref) == 9
        assert not set(ref[3:]) & set("01ILO")


def test_first_employee_switches_payroll_on(two_tenants):
    from ledgerax.payroll.models import Employee

    bv = CompanyFactory(account=two_tenants["beta"])
    assert not bv.has_employees
    Employee.objects.create(
        account_id=bv.account_id,
        company=bv,
        number="1",
        name="Ada Lovelace",
        start_date=dt.date(2026, 1, 1),
    )
    bv.refresh_from_db()
    assert bv.has_employees


def test_sidebar_and_company_page_follow_the_rules(client, two_tenants):
    t = two_tenants
    sole = CompanyFactory(account=t["acme"], legal_form=LF.EENMANSZAAK, name="Acme Advies")
    client.force_login(t["alice"])
    _switch(client, sole)
    html = client.get("/").content.decode()
    assert "Eenmanszaak" in html and "modules hidden" in html
    assert "Corporate tax (Vpb)" not in html and "Invoices" in html
    page = client.get(f"/companies/{sole.pk}/").content.decode()
    assert sole.reference in page and "Hidden for this company" in page
    assert f"/support/new/?company={sole.pk}&module=vpb" in page


def test_year_end_asks_a_stichting_for_vpb_only_with_the_module(client, two_tenants):
    t = two_tenants
    staff = User.objects.create_superuser("info@forcelocker.com", "platform-pass-123")
    client.force_login(t["alice"])

    def year_page(company):
        _switch(client, company)
        response = client.get("/year-end/2025/")
        assert response.status_code == 200
        return response.content.decode()

    stichting = CompanyFactory(account=t["acme"], legal_form=LF.STICHTING)
    html = year_page(stichting)
    assert "Year-end checklist" in html and "Filed with the KvK" in html
    assert "Corporate income tax booked" not in html and "Vpb 2025" not in html

    grant_module(stichting, "vpb", staff)
    html = year_page(stichting)
    assert "Corporate income tax booked" in html and "Vpb 2025" in html

    html = year_page(CompanyFactory(account=t["acme"], legal_form=LF.BV))
    assert "Corporate income tax booked" in html and "Vpb 2025" in html

    html = year_page(CompanyFactory(account=t["acme"], legal_form=LF.EENMANSZAAK))
    assert "Income tax estimate checked" in html
    assert "Corporate income tax booked" not in html


def test_customer_files_a_request_and_sees_it(client, two_tenants, mailoutbox):
    t = two_tenants
    staff = User.objects.create_superuser("info@forcelocker.com", "platform-pass-123")
    client.force_login(t["alice"])
    ops = t["acme_ops"]
    form = client.get(f"/support/new/?company={ops.pk}&module=property").content.decode()
    assert "Please switch on Property &amp; vehicles" in form
    resp = client.post(
        "/support/new/",
        {"company": ops.pk, "module": "property", "subject": "Need it", "message": "Van"},
    )
    assert resp.status_code == 302
    req = ServiceRequest.objects.get()
    assert req.company == ops and req.requested_by == t["alice"]
    assert mailoutbox[0].to == [staff.email]
    listing = client.get("/support/").content.decode()
    assert req.number in listing and ops.reference in listing
    # Another account's company can't be picked.
    resp = client.post("/support/new/", {"company": t["beta_co"].pk, "subject": "x", "module": ""})
    assert resp.status_code == 200 and ServiceRequest.objects.count() == 1


def test_read_only_session_cannot_file(client, two_tenants):
    from ledgerax.tenancy.models import Membership

    t = two_tenants
    Membership.objects.filter(user=t["bob"]).update(role=Membership.Role.READ_ONLY)
    client.force_login(t["bob"])
    assert client.get("/support/new/").status_code == 403


def test_platform_admin_grants_from_the_request_list(client, two_tenants):
    staff = User.objects.create_superuser("info@forcelocker.com", "platform-pass-123")
    sole = CompanyFactory(account=two_tenants["acme"], legal_form=LF.EENMANSZAAK)
    req = file_request(sole, two_tenants["alice"], subject="Dividends", module="dividends")
    client.force_login(staff)
    found = client.get(f"/platform/modules/servicerequest/?q={sole.reference}")
    assert found.status_code == 200 and req.subject in found.content.decode()
    resp = client.post(
        "/platform/modules/servicerequest/",
        {"action": "grant_requested_module", "_selected_action": [req.pk]},
    )
    assert resp.status_code == 302
    assert "dividends" in modules_for(sole).granted


def test_other_accounts_see_no_requests_or_grants(two_tenants):
    acme_ops = two_tenants["acme_ops"]
    req = file_request(acme_ops, two_tenants["alice"], subject="x", module="property")
    grant_module(acme_ops, "property", None, request=req)
    with tenant_context(two_tenants["beta"].pk):
        assert not ServiceRequest.objects.exists()
        assert not ModuleGrant.objects.exists()
    with tenant_context(two_tenants["acme"].pk):
        assert ServiceRequest.objects.count() == 1 and ModuleGrant.objects.count() == 1
