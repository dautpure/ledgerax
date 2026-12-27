"""ICP listing: lines, goods and services, monthly filing, corrections, screens, isolation."""

import datetime as dt
from decimal import Decimal

import pytest
from django.urls import reverse

from ledgerax.books.models import TaxRate
from ledgerax.books.posting import PostingError
from ledgerax.catalog.models import Item
from ledgerax.compliance.calendar import projected_tasks
from ledgerax.core.rls import tenant_context
from ledgerax.crm.models import Contact
from ledgerax.sales.models import Invoice, InvoiceLine
from ledgerax.sales.services import create_credit_note, finalise
from ledgerax.vatschemes import icp
from ledgerax.vatschemes.models import IcpFiling, OssFiling, VatScheme
from ledgerax.vatschemes.rates import sales_rate_for
from ledgerax.vatschemes.vat_ids import vat_id_problem

D = Decimal
Q2 = [(2026, 2)]
AFTER = dt.date(2026, 7, 10)


def _sale(company, contact, price, code, day, item=None):
    """Finalise a one-line invoice."""
    inv = Invoice.objects.create(
        account=company.account, company=company, contact=contact, issue_date=day
    )
    InvoiceLine.objects.create(
        invoice=inv,
        description="Sale",
        quantity=D(1),
        unit_price=D(price),
        vat_code=code,
        item=item,
    )
    return finalise(inv)


def test_goods_and_services_per_vat_number(books):
    company, de = books["company"], books["eu_customer"]
    twin = Contact.objects.create(
        account=company.account,
        company=company,
        name="Kunde Zweigstelle",
        country="DE",
        vat_number="de 123.456.789",
    )
    product = Item(company=company, name="Box", kind=Item.Kind.PRODUCT, sales_price=D(1))
    product.save()
    day = dt.date(2026, 5, 4)
    _sale(company, de, "500.60", "SEU", day)
    _sale(company, twin, "100.60", "SEG", day)
    _sale(company, de, "50", "SEU", day, item=product)  # an older invoice: a product is goods
    _sale(company, books["customer"], "999", "S21", day)
    (listing,) = icp.listings_for(company, Q2, AFTER)[Q2[0]]
    (line,) = listing.lines
    assert (line.prefix, line.number) == ("DE", "123456789")
    assert line.names == ["Kunde GmbH", "Kunde Zweigstelle"]
    assert (line.form_goods, line.form_services) == (D(150), D(500))
    assert listing.exact_total == D("651.20") == icp.books_total(company, 2026, 2)
    assert listing.label == "Q2 2026" and listing.due_date == dt.date(2026, 7, 31)


def test_rate_choice_for_goods_and_services(books):
    company, de, day = books["company"], books["eu_customer"], dt.date(2026, 5, 4)
    assert sales_rate_for(company, de, day).treatment == "SEU"
    assert sales_rate_for(company, de, day, "digital").treatment == "SEU"
    assert sales_rate_for(company, de, day, "product").treatment == "SEG"


@pytest.mark.parametrize(
    ("country", "number", "ok"),
    [
        ("DE", "DE123456789", True),
        ("GR", "EL123456789", True),
        ("GR", "GR123456789", False),
        ("BE", "BE 0123.456.789", True),
        ("FR", "DE123456789", False),
        ("DE", "", False),
        ("US", "US123", False),
    ],
)
def test_vat_number_shapes(country, number, ok):
    assert (vat_id_problem(country, number) == "") is ok


def test_eu_business_invoice_needs_a_vat_number(books):
    company, de = books["company"], books["eu_customer"]
    de.vat_number = ""
    de.save()
    with pytest.raises(PostingError, match="VAT number"):
        _sale(company, de, "10", "SEU", dt.date(2026, 5, 4))
    with pytest.raises(PostingError, match="other EU countries"):
        _sale(company, books["customer"], "10", "SEG", dt.date(2026, 5, 4))


def test_monthly_above_50000_of_goods():
    m = {(2026, 4): D(50001)}
    spans = icp.filing_ranges(m, 2026, 2)
    assert [(a.month, b.month) for a, b in spans] == [(4, 4), (5, 5), (6, 6)]
    # The four quarters after it stay monthly, the fifth is quarterly again.
    assert len(icp.filing_ranges(m, 2027, 2)) == 3
    assert len(icp.filing_ranges(m, 2027, 3)) == 1
    spans = icp.filing_ranges({(2026, 4): D(30000), (2026, 5): D(30000)}, 2026, 2)
    assert [(a.month, b.month) for a, b in spans] == [(4, 5), (6, 6)]
    m = {(2026, 4): D(30000), (2026, 6): D(30000)}
    assert len(icp.filing_ranges(m, 2026, 2)) == 1
    assert len(icp.filing_ranges(m, 2026, 3)) == 3
    assert len(icp.filing_ranges({(2026, 4): D(50000)}, 2026, 2)) == 1
    # A month that was filed keeps its own listing.
    april = (dt.date(2026, 4, 1), dt.date(2026, 4, 30))
    spans = icp.filing_ranges({}, 2026, 2, [april])
    assert [(a.month, b.month) for a, b in spans] == [(4, 4), (5, 5), (6, 6)]


def test_later_changes_become_corrections_on_the_next_listing(books):
    company, de = books["company"], books["eu_customer"]
    inv = _sale(company, de, "500", "SEU", dt.date(2026, 5, 4))
    start = dt.date(2026, 4, 1)
    with pytest.raises(PostingError, match="runs until"):
        icp.mark_filed(company, start, today=dt.date(2026, 6, 30))
    filing = icp.mark_filed(company, start, "REF1", today=AFTER)
    assert str(filing) == "ICP listing Q2 2026"
    with pytest.raises(PostingError, match="already filed"):
        icp.mark_filed(company, start, today=AFTER)
    # A credit note in Q3 belongs to Q3 itself: no correction.
    note = create_credit_note(inv)
    note.issue_date = dt.date(2026, 8, 1)
    note.save()
    finalise(note)
    found = icp.listings_for(company, [(2026, 2), (2026, 3)], AFTER)
    assert found[(2026, 2)][0].total == D(500) and not found[(2026, 3)][0].corrections
    assert found[(2026, 3)][0].total == D(-500)
    # A late invoice and a corrected VAT number change the filed quarter.
    _sale(company, de, "80", "SEU", dt.date(2026, 6, 20))
    de.vat_number = "DE987654321"
    de.save()
    q3 = icp.listings_for(company, [(2026, 3)], AFTER)[(2026, 3)][0]
    assert [(c.vat_number, c.services) for c in q3.corrections] == [
        ("DE123456789", D(-500)),
        ("DE987654321", D(580)),
    ]
    # Once those are filed too, nothing is left.
    icp.mark_filed(company, q3.start, today=dt.date(2026, 10, 5))
    q4 = icp.listings_for(company, [(2026, 4)], dt.date(2026, 10, 5))[(2026, 4)][0]
    assert not q4.corrections and not q4.is_needed
    with pytest.raises(PostingError, match="undo that one first"):
        icp.undo_filed(company, start)
    icp.undo_filed(company, q3.start)
    icp.undo_filed(company, start)
    assert not IcpFiling.objects.exists()
    with pytest.raises(PostingError, match="isn't marked filed"):
        icp.undo_filed(company, start)


def test_nothing_to_file_and_wrong_numbers(books):
    company, de = books["company"], books["eu_customer"]
    with pytest.raises(PostingError, match="nothing to file"):
        icp.mark_filed(company, dt.date(2026, 4, 1), today=AFTER)
    with pytest.raises(PostingError, match="no ICP listing that starts"):
        icp.mark_filed(company, dt.date(2026, 5, 1), today=AFTER)
    _sale(company, de, "500", "SEU", dt.date(2026, 5, 4))
    Contact.objects.filter(pk=de.pk).update(vat_number="")
    with pytest.raises(PostingError, match="Correct the customer"):
        icp.mark_filed(company, dt.date(2026, 4, 1), today=AFTER)


def test_calendar_follows_the_listings(books):
    company, de = books["company"], books["eu_customer"]
    _sale(company, de, "60000", "SEG", dt.date(2026, 4, 4))
    icp.mark_filed(company, dt.date(2026, 4, 1), today=AFTER)
    tasks = {
        t.key: t
        for t in projected_tasks(company, dt.date(2026, 2, 1), dt.date(2027, 2, 1))
        if t.kind == "icp"
    }
    assert tasks["icp-2026-04"].done is True
    assert tasks["icp-2026-04"].due_date == dt.date(2026, 5, 31)
    assert "icp-2026-Q2" not in tasks


@pytest.fixture
def owner(client, books):
    """Alice, signed in with Acme Ops active."""
    client.force_login(books["alice"])
    session = client.session
    session["active_company_id"] = books["company"].pk
    session.save()
    return client


def test_icp_screens(owner, books):
    company, de = books["company"], books["eu_customer"]
    _sale(company, de, "500.40", "SEU", dt.date(2026, 5, 4))
    html = owner.get(reverse("vatschemes:icp")).content.decode()
    assert "Q2 2026" in html and "To file" in html
    url = reverse("vatschemes:icp_quarter", args=[2026, 2])
    html = owner.get(url).content.decode()
    assert "123456789" in html and "Box 3b of the VAT return shows" not in html
    assert "Open listing" in owner.get(reverse("books:vat_period", args=[2026, 2])).content.decode()
    file_url = reverse("vatschemes:icp_file", args=[2026, 4])
    assert owner.post(file_url, {"reference": "ABC"}).status_code == 302
    html = owner.get(url).content.decode()
    assert "Reference ABC" in html and "Not filed after all" in html
    assert owner.post(file_url, {"undo": "1"}).status_code == 302
    assert not IcpFiling.objects.exists()
    assert owner.get(reverse("vatschemes:icp_quarter", args=[2026, 7])).status_code == 404
    assert owner.post(reverse("vatschemes:icp_file", args=[2026, 13])).status_code == 404


def test_read_only_users_cannot_file(client, books):
    from ledgerax.tenancy.models import Membership

    company = books["company"]
    Membership.objects.filter(company=company, user=books["bob"]).update(
        role=Membership.Role.READ_ONLY
    )
    client.force_login(books["bob"])
    session = client.session
    session["active_company_id"] = company.pk
    session.save()
    assert client.get(reverse("vatschemes:icp")).status_code == 200
    for name, args in (("icp_file", [2026, 4]), ("oss_file", [2026, 2]), ("kor", [])):
        assert client.post(reverse(f"vatschemes:{name}", args=args)).status_code == 403


def test_rows_are_isolated_per_account(books):
    company = books["company"]
    dates = {"start": dt.date(2026, 4, 1), "end": dt.date(2026, 6, 30)}
    VatScheme.objects.create(account_id=company.account_id, company=company)
    for model in (IcpFiling, OssFiling):
        model.objects.create(account_id=company.account_id, company=company, **dates)
    models = (VatScheme, IcpFiling, OssFiling)
    with tenant_context(books["beta"].pk, books["carol"].pk):
        assert [m.objects.count() for m in models] == [0, 0, 0]
    with tenant_context(books["acme"].pk, books["alice"].pk):
        assert [m.objects.count() for m in models] == [1, 1, 1]
    assert TaxRate.objects.filter(company=books["beta_co"]).count() == 0
