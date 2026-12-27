"""One-stop shop: rates per country, threshold, return, corrections, filing and screens."""

import datetime as dt
from decimal import Decimal

import pytest
from django.urls import reverse

from ledgerax.books.models import TaxRate
from ledgerax.books.posting import PostingError, period_for
from ledgerax.books.reports import balance
from ledgerax.books.vat import EU_COUNTRIES
from ledgerax.books.vat_return import build_return
from ledgerax.catalog.models import Item
from ledgerax.compliance.calendar import projected_tasks
from ledgerax.crm.models import Contact
from ledgerax.sales.models import Invoice, InvoiceLine
from ledgerax.sales.services import create_credit_note, finalise
from ledgerax.tenancy.models import Company
from ledgerax.vatschemes import oss
from ledgerax.vatschemes.checks import invoice_warnings
from ledgerax.vatschemes.eu_rates import EU_RATES
from ledgerax.vatschemes.models import OssFiling, VatScheme
from ledgerax.vatschemes.rates import oss_rate, sales_rate_for, sales_rate_map

D = Decimal
DAY = dt.date(2026, 5, 4)
AFTER = dt.date(2026, 7, 10)


@pytest.fixture
def shop(books):
    """Acme Ops with consumers in Germany and France, a product and a course; not in the OSS."""
    company = books["company"]
    made = {"company": company}
    for key, country in (("hans", "DE"), ("claire", "FR")):
        made[key] = Contact.objects.create(
            account=company.account, company=company, name=key, country=country
        )
    for key, kind in (("poster", Item.Kind.PRODUCT), ("course", Item.Kind.DIGITAL)):
        made[key] = Item(company=company, name=key, kind=kind, sales_price=D(1))
        made[key].save()
    return {**books, **made}


@pytest.fixture
def scheme(shop):
    """The shop in the OSS from 1 April 2026."""
    company = shop["company"]
    return VatScheme.objects.create(
        account_id=company.account_id, company=company, oss_from=dt.date(2026, 4, 1)
    )


def _sell(shop, contact, item, price, day=DAY, rate=None):
    """Finalise an invoice for one item at the rate Ledgerax picks."""
    company = shop["company"]
    inv = Invoice.objects.create(
        account=company.account, company=company, contact=shop[contact], issue_date=day
    )
    InvoiceLine.objects.create(
        invoice=inv,
        item=shop[item],
        description=item,
        quantity=D(1),
        unit_price=D(price),
        tax_rate=rate or sales_rate_for(company, shop[contact], day, shop[item].kind),
    )
    return finalise(inv)


def test_every_eu_country_has_a_rate():
    assert set(EU_RATES) >= set(EU_COUNTRIES)
    assert all(15 <= r.standard <= 27 for r in EU_RATES.values())


def test_rates_before_and_in_the_one_stop_shop(shop, scheme):
    company, hans = shop["company"], shop["hans"]
    before = dt.date(2026, 3, 31)
    assert sales_rate_for(company, hans, before, "product").treatment == "S21"
    rate = sales_rate_for(company, hans, DAY, "product")
    assert (rate.treatment, rate.country, rate.rate) == ("SOG", "DE", D(19))
    assert sales_rate_for(company, hans, DAY, "digital").treatment == "SOS"
    assert sales_rate_for(company, hans, DAY).treatment == "S21"  # other services: Dutch VAT
    assert sales_rate_for(company, shop["eu_customer"], DAY, "product").treatment == "SEG"
    assert oss_rate(company, "SOG", "DE").pk == rate.pk  # made once
    with pytest.raises(ValueError, match="no VAT rate of"):
        oss_rate(company, "SOG", "DE", D(12))
    with pytest.raises(ValueError, match="no one-stop-shop rate"):
        oss_rate(company, "SOG", "US")


def test_browser_prefill_knows_the_kinds(shop, scheme):
    VatScheme.objects.filter(pk=scheme.pk).update(oss_from=dt.date(2020, 1, 1))
    hans = shop["hans"]
    row = sales_rate_map(shop["company"], [hans])[str(hans.pk)]
    goods = TaxRate.objects.get(pk=row["goods"])
    assert (goods.treatment, goods.country) == ("SOG", "DE")
    assert TaxRate.objects.get(pk=row["digital"]).treatment == "SOS"
    assert row["override"] is False


def test_foreign_vat_stays_out_of_the_dutch_return(shop, scheme):
    inv = _sell(shop, "hans", "poster", "100")
    assert inv.vat_total == D(19) and inv.total == D(119)
    assert balance(shop["company"], "vat_oss") == D(-19)
    ret = build_return(period_for(shop["company"], DAY))
    assert not any(r.turnover or r.vat for r in ret.rows)


def test_return_per_country_and_rate(shop, scheme):
    company = shop["company"]
    _sell(shop, "hans", "poster", "100.01")
    _sell(shop, "hans", "course", "50")
    _sell(shop, "claire", "poster", "200", rate=oss_rate(company, "SOG", "FR", D("5.5")))
    _sell(shop, "claire", "poster", "10")
    (ret,) = oss.returns_for(company, [(2026, 2)], AFTER)
    assert [(r.country, r.rate_type, r.base, r.vat) for r in ret.goods] == [
        ("FR", "Standard", D(10), D(2)),
        ("FR", "Reduced", D(200), D(11)),
        ("DE", "Standard", D("100.01"), D("19.00")),
    ]
    assert [(r.country, r.vat) for r in ret.services] == [("DE", D("9.50"))]
    assert ret.vat == ret.due == D("41.50") == -balance(company, "vat_oss")
    assert ret.due_date == dt.date(2026, 7, 31)


def test_corrections_are_per_country_and_never_offset(shop, scheme):
    company = shop["company"]
    inv = _sell(shop, "hans", "poster", "100")
    _sell(shop, "claire", "poster", "100")
    with pytest.raises(PostingError, match="runs until"):
        oss.mark_filed(company, 2026, 2, today=dt.date(2026, 6, 30))
    filing = oss.mark_filed(company, 2026, 2, "R1", today=AFTER)
    assert filing.figures["due"] == "39.00"
    note = create_credit_note(inv)
    note.issue_date = dt.date(2026, 8, 3)
    note.save()
    finalise(note)
    _sell(shop, "claire", "poster", "50", dt.date(2026, 8, 4))
    q2, q3 = oss.returns_for(company, [(2026, 2), (2026, 3)], AFTER)
    assert q2.vat == D(39)  # as filed
    (fix,) = q3.corrections
    assert (fix.label, fix.country, fix.vat, fix.too_old) == ("Q2 2026", "DE", D(-19), False)
    assert q3.due == D(10) and [b.vat for b in q3.refunds] == [D(-19)]
    oss.mark_filed(company, 2026, 3, today=dt.date(2026, 10, 2))
    assert not oss.returns_for(company, [(2026, 4)], dt.date(2026, 10, 2))[0].corrections
    with pytest.raises(PostingError, match="undo that one first"):
        oss.undo_filed(company, 2026, 2)
    oss.undo_filed(company, 2026, 3)
    # More than three years after the deadline it goes to the country itself.
    late = dt.date(2029, 8, 1)
    key = (2029, 3)
    (fix,) = oss.returns_for(company, [key], late)[0].corrections
    assert fix.too_old and oss.returns_for(company, [key], late)[0].due == 0


def test_a_nil_return_is_still_a_return(shop, scheme):
    company = shop["company"]
    assert oss.returns_for(company, [(2026, 2)], AFTER)[0].is_nil
    oss.mark_filed(company, 2026, 2, today=AFTER)
    with pytest.raises(PostingError, match="already filed"):
        oss.mark_filed(company, 2026, 2, today=AFTER)
    with pytest.raises(PostingError, match="not in the one-stop shop"):
        oss.mark_filed(company, 2026, 1, today=AFTER)
    tasks = {
        t.key: t
        for t in projected_tasks(company, dt.date(2026, 2, 1), dt.date(2027, 2, 1))
        if t.kind == "oss"
    }
    assert set(tasks) == {"oss-2026-Q2", "oss-2026-Q3", "oss-2026-Q4"}
    assert tasks["oss-2026-Q2"].done and not tasks["oss-2026-Q3"].done


def test_finalising_checks_the_oss_lines(shop, scheme):
    company = shop["company"]
    german = oss_rate(company, "SOG", "DE")
    with pytest.raises(PostingError, match="not in the one-stop shop"):
        _sell(shop, "hans", "poster", "10", dt.date(2026, 3, 1), rate=german)
    with pytest.raises(PostingError, match="has the VAT rate of DE"):
        _sell(shop, "claire", "poster", "10", rate=german)
    with pytest.raises(PostingError, match="for consumers"):
        _sell(shop, "eu_customer", "poster", "10", rate=german)


def test_threshold_counts_goods_and_digital_services(shop):
    company = shop["company"]
    first = _sell(shop, "hans", "poster", "6000")
    _sell(shop, "claire", "course", "4000")
    _sell(shop, "eu_customer", "poster", "9000")  # a business
    assert not oss.consumer_sales(company, 2026).is_over and invoice_warnings(first) == []
    last = _sell(shop, "claire", "poster", "1")
    sales = oss.consumer_sales(company, 2026)
    assert sales.is_over and sales.total == D(10001) and sales.percent == 100
    assert "over € 10.000" in invoice_warnings(last)[0]


def test_kor_does_not_cover_oss_sales(shop, scheme):
    company = shop["company"]
    company.vat_status = Company.VatStatus.KOR
    company.save()
    assert _sell(shop, "hans", "poster", "100").vat_total == D(19)


@pytest.fixture
def owner(client, shop):
    """Alice, signed in with Acme Ops active."""
    client.force_login(shop["alice"])
    session = client.session
    session["active_company_id"] = shop["company"].pk
    session.save()
    return client


def test_oss_screens(owner, shop):
    company = shop["company"]
    page = reverse("vatschemes:oss")
    assert "Not used" in owner.get(page).content.decode()
    r = owner.post(page, {"oss_from": "2026-04-01", "oss_until": "2026-01-01"})
    assert r.status_code == 200 and b"before the first" in r.content
    assert owner.post(page, {"oss_from": "2026-04-01", "oss_until": ""}).status_code == 302
    _sell(shop, "hans", "poster", "100")
    html = owner.get(page).content.decode()
    assert "Q2 2026" in html and "Germany 19% goods (OSS)" in html
    add = reverse("vatschemes:oss_rate_add")
    owner.post(add, {"treatment": "SOG", "country_rate": "FR:5.5"})
    assert TaxRate.objects.filter(company=company, country="FR", rate=D("5.5")).exists()
    owner.post(add, {"treatment": "SOG", "country_rate": "FR:99"})
    assert TaxRate.objects.filter(company=company, country="FR").count() == 1
    url = reverse("vatschemes:oss_return", args=[2026, 2])
    html = owner.get(url).content.decode()
    assert "2b. Goods sent from the Netherlands" in html and "€ 19,00" in html
    file_url = reverse("vatschemes:oss_file", args=[2026, 2])
    assert owner.post(file_url, {"reference": "X1"}).status_code == 302
    assert OssFiling.objects.get().reference == "X1"
    assert "book that bank line" in owner.get(url).content.decode()
    owner.post(file_url, {"undo": "1"})
    assert not OssFiling.objects.exists()
    assert owner.get(reverse("vatschemes:oss_return", args=[2026, 5])).status_code == 404
    rate = TaxRate.objects.get(company=company, country="DE")
    assert owner.get(reverse("books:tax_rate_edit", args=[rate.pk])).status_code == 200
