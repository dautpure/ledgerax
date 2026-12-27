"""Recurring invoices: dates, periods, the daily job, start and pause, isolation."""

import datetime as dt
from decimal import Decimal
from io import StringIO

import pytest
from django.core import mail
from django.core.management import CommandError, call_command
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from ledgerax.books.tax import default_tax_rate
from ledgerax.core.management.commands import run_daily_jobs
from ledgerax.core.rls import tenant_context
from ledgerax.crm.models import Contact
from ledgerax.quotes.models import Quote, QuoteLine
from ledgerax.recurring import services
from ledgerax.recurring.models import RecurringInvoice, RecurringLine, RecurringRun, add_months
from ledgerax.sales.models import Invoice

D = Decimal
Date = dt.date


def _schedule(books, **kwargs):
    company = books["company"]
    schedule = RecurringInvoice.objects.create(
        account=company.account,
        company=company,
        contact=kwargs.pop("contact", books["customer"]),
        name=kwargs.pop("name", "Retainer"),
        next_date=kwargs.pop("next_date", Date(2027, 1, 1)),
        status=kwargs.pop("status", "active"),
        **kwargs,
    )
    RecurringLine.objects.create(
        recurring=schedule,
        description="Retainer {period}",
        unit_price=D("1000.00"),
        tax_rate=default_tax_rate(company, schedule.contact.sales_vat_code),
    )
    return schedule


@pytest.fixture
def owner(client, books):
    """Alice signed in with Acme Ops active."""
    client.force_login(books["alice"])
    session = client.session
    session["active_company_id"] = books["company"].pk
    session.save()
    return client


def test_add_months():
    assert add_months(Date(2027, 1, 31), 1) == Date(2027, 2, 28)
    assert add_months(Date(2027, 2, 28), 1, 31) == Date(2027, 3, 31)
    assert add_months(Date(2027, 11, 15), 3) == Date(2028, 2, 15)
    assert add_months(Date(2027, 1, 1), -1) == Date(2026, 12, 1)
    assert add_months(Date(2028, 2, 29), 12) == Date(2029, 2, 28)


@pytest.mark.parametrize(
    ("months", "billed", "date", "english", "dutch"),
    [
        (1, "current", Date(2027, 1, 31), "January 2027", "januari 2027"),
        (1, "previous", Date(2027, 1, 1), "December 2026", "december 2026"),
        (3, "current", Date(2027, 1, 1), "January to March 2027", "januari tot en met maart 2027"),
        (
            3,
            "previous",
            Date(2027, 2, 1),
            "November 2026 to January 2027",
            "november 2026 tot en met januari 2027",
        ),
        (12, "current", Date(2027, 1, 1), "2027", "2027"),
        (
            12,
            "current",
            Date(2027, 3, 1),
            "March 2027 to February 2028",
            "maart 2027 tot en met februari 2028",
        ),
    ],
)
def test_period_label_in_the_customers_language(months, billed, date, english, dutch):
    for country, label in (("DE", english), ("NL", dutch)):
        contact = Contact(country=country)
        schedule = RecurringInvoice(contact=contact, every_months=months, billed_period=billed)
        assert schedule.period_label(date) == label


def test_end_of_month_schedule_returns_to_the_31st(books):
    schedule = _schedule(books, next_date=Date(2027, 1, 31))
    assert schedule.upcoming() == [
        Date(2027, 1, 31),
        Date(2027, 2, 28),
        Date(2027, 3, 31),
        Date(2027, 4, 30),
    ]


def test_run_makes_a_draft_once(books):
    schedule = _schedule(books, reference="PO-1", notes="For {period}.")
    assert services.run_one(schedule, Date(2026, 12, 31)) == []
    [invoice] = services.run_one(schedule, Date(2027, 1, 1))
    assert invoice.is_draft and invoice.number == "" and invoice.total == D("1210.00")
    assert (invoice.reference, invoice.notes) == ("PO-1", "For januari 2027.")
    assert invoice.lines.get().description == "Retainer januari 2027"
    schedule.refresh_from_db()
    assert schedule.next_date == Date(2027, 2, 1)
    assert services.run_one(schedule, Date(2027, 1, 1)) == []
    assert Invoice.objects.count() == 1


def test_database_refuses_a_second_run_for_a_date(books):
    schedule = _schedule(books)
    services.run_one(schedule, Date(2027, 1, 1))
    with pytest.raises(IntegrityError), transaction.atomic():
        RecurringRun.objects.create(
            account=books["acme"], recurring=schedule, scheduled_for=Date(2027, 1, 1)
        )


def test_run_can_finalise(books):
    [invoice] = services.run_one(_schedule(books, on_due="finalise"), Date(2027, 1, 1))
    assert invoice.number == "2027-0001" and invoice.status == Invoice.Status.OPEN
    assert invoice.due_date == Date(2027, 1, 15)  # 14 days


def test_invoice_that_cannot_be_finalised_stays_a_draft(books):
    contact = books["eu_customer"]
    schedule = _schedule(books, contact=contact, on_due="finalise")
    contact.vat_number = ""
    contact.save()
    [invoice] = services.run_one(schedule, Date(2027, 1, 1))
    schedule.refresh_from_db()
    assert invoice.is_draft and schedule.is_active and "VAT number" in schedule.problem
    contact.vat_number = "DE123456789"
    contact.save()
    services.run_one(schedule, Date(2027, 2, 1))
    schedule.refresh_from_db()
    assert schedule.problem == ""


def test_late_job_makes_every_missed_invoice_dated_today(books):
    invoices = services.run_one(_schedule(books), Date(2027, 3, 5))
    assert [i.lines.get().description for i in invoices] == [
        "Retainer januari 2027",
        "Retainer februari 2027",
        "Retainer maart 2027",
    ]
    assert {i.issue_date for i in invoices} == {Date(2027, 3, 5)}


def test_schedule_ends_after_its_last_day(books):
    schedule = _schedule(books, end_date=Date(2027, 2, 15))
    assert schedule.upcoming() == [Date(2027, 1, 1), Date(2027, 2, 1)]
    assert len(services.run_one(schedule, Date(2027, 12, 1))) == 2
    schedule.refresh_from_db()
    assert schedule.status == "ended" and schedule.upcoming() == []


def test_blocked_schedule_is_paused_with_the_reason(books):
    schedule = _schedule(books)
    books["customer"].is_active = False
    books["customer"].save()
    assert services.run_one(schedule, Date(2027, 1, 1)) == []
    schedule.refresh_from_db()
    assert schedule.status == "paused" and "archived" in schedule.problem
    with pytest.raises(services.RecurringError, match="archived"):
        services.start(schedule)


def test_resuming_skips_the_dates_that_passed(books):
    schedule = _schedule(books, status="paused", next_date=Date(2027, 1, 31))
    schedule = services.start(schedule, Date(2027, 3, 10))
    assert schedule.next_date == Date(2027, 3, 31)
    assert services.run_one(schedule, Date(2027, 3, 10)) == []


def test_daily_job_runs_all_accounts_and_mails_owners(books, monkeypatch):
    good = _schedule(books, name="Good")
    bad = _schedule(books, name="Bad")
    original = services._make_one

    def make(schedule, today):
        if schedule.pk == bad.pk:
            raise RuntimeError("boom")
        return original(schedule, today)

    monkeypatch.setattr(services, "_make_one", make)
    with tenant_context(None):  # as in the job: no tenant, no bypass
        result = services.run_all(Date(2027, 1, 1))
    assert (result.invoices, result.failed, result.mails) == (1, [bad.pk], 1)
    assert mail.outbox[0].to == ["alice@example.com"]
    assert "Good" in mail.outbox[0].body and "Bad" not in mail.outbox[0].body
    bad.refresh_from_db()
    assert bad.next_date == Date(2027, 1, 1)  # tried again tomorrow
    good.refresh_from_db()
    assert good.next_date == Date(2027, 2, 1)


def test_daily_jobs_command_runs_every_job(monkeypatch):
    out = StringIO()
    call_command("run_daily_jobs", stdout=out)
    assert "invoice(s)" in out.getvalue() and "reminder e-mail(s)" in out.getvalue()
    monkeypatch.setattr(run_daily_jobs, "DAILY_JOBS", ("no_such_job", "create_recurring_invoices"))
    out = StringIO()
    with pytest.raises(CommandError, match="no_such_job"):
        call_command("run_daily_jobs", stdout=out)
    assert "invoice(s)" in out.getvalue()


def _post(books, **extra):
    return {
        "contact": books["customer"].pk,
        "name": "Hosting",
        "every_months": 1,
        "next_date": timezone.localdate(),
        "billed_period": "current",
        "on_due": "draft",
        "lines-TOTAL_FORMS": 1,
        "lines-INITIAL_FORMS": 0,
        "lines-0-description": "Hosting {period}",
        "lines-0-quantity": "1",
        "lines-0-unit_price": "185",
        "lines-0-tax_rate": default_tax_rate(books["company"], "S21").pk,
        **extra,
    }


def test_create_start_pause_and_delete_through_the_screens(owner, books):
    past = _post(books, next_date=timezone.localdate() - dt.timedelta(1))
    html = owner.post(reverse("recurring:create"), past).content.decode()
    assert "Pick today or a later date." in html
    owner.post(reverse("recurring:create"), _post(books, start="1"))
    schedule = RecurringInvoice.objects.get()
    assert schedule.is_active and Invoice.objects.count() == 1  # due today, so made at once
    for url in (
        reverse("recurring:list"),
        reverse("recurring:detail", args=[schedule.pk]),
        reverse("recurring:edit", args=[schedule.pk]),
    ):
        assert owner.get(url).status_code == 200
    owner.post(reverse("recurring:pause", args=[schedule.pk]))
    owner.post(reverse("recurring:delete", args=[schedule.pk]))
    schedule.refresh_from_db()  # it made an invoice, so it stays
    assert schedule.status == "paused"


def test_editing_other_fields_keeps_the_day_of_the_month(owner, books):
    schedule = _schedule(books, next_date=Date(2099, 2, 28), day_of_month=31)
    line = schedule.lines.get()
    owner.post(
        reverse("recurring:edit", args=[schedule.pk]),
        _post(
            books,
            name="New name",
            next_date="2099-02-28",
            **{"lines-INITIAL_FORMS": 1, "lines-0-id": line.pk},
        ),
    )
    schedule.refresh_from_db()
    assert (schedule.name, schedule.day_of_month) == ("New name", 31)


def test_create_due_invoices_button(owner, books):
    today = timezone.localdate()
    _schedule(books, next_date=today)
    assert "Create due invoices (1)" in owner.get(reverse("recurring:list")).content.decode()
    owner.post(reverse("recurring:run"))
    assert Invoice.objects.count() == 1
    assert "Create due invoices" not in owner.get(reverse("recurring:list")).content.decode()


def test_from_quote_and_from_invoice(owner, books):
    company = books["company"]
    quote = Quote.objects.create(
        account=company.account,
        company=company,
        contact=books["customer"],
        title="Support",
        number="Q1",
        status="sent",
    )
    QuoteLine.objects.create(quote=quote, description="Support", unit_price=D(500))
    url = reverse("recurring:from_quote", args=[quote.pk])
    owner.post(url)
    assert not RecurringInvoice.objects.exists()
    Quote.objects.filter(pk=quote.pk).update(status="accepted")
    owner.post(url)
    schedule = RecurringInvoice.objects.get()
    assert schedule.status == "paused" and schedule.next_date.day == 1
    assert schedule.subtotal == D(500)
    [invoice] = services.run_one(_schedule(books), Date(2027, 1, 1))
    owner.post(reverse("recurring:from_invoice", args=[invoice.pk]))
    assert RecurringInvoice.objects.filter(name="Retainer januari 2027").exists()


def test_other_tenants_cannot_reach_a_schedule(client, books):
    schedule = _schedule(books)
    services.run_one(schedule, Date(2027, 1, 1))
    client.force_login(books["carol"])
    assert client.get(reverse("recurring:detail", args=[schedule.pk])).status_code == 404
    with tenant_context(books["beta"].pk):
        for model in (RecurringInvoice, RecurringLine, RecurringRun):
            assert not model.objects.exists()


def test_deleting_a_draft_keeps_the_run_so_it_is_not_made_again(owner, books):
    schedule = _schedule(books)
    [invoice] = services.run_one(schedule, Date(2027, 1, 1))
    owner.post(reverse("sales:delete", args=[invoice.pk]))
    assert schedule.runs.get().invoice is None
    assert services.run_one(schedule, Date(2027, 1, 1)) == []


def test_a_schedule_from_before_the_kor_waits_as_a_draft(books):
    """After joining the KOR, a line at 21% isn't sent out: the user sets the exemption first."""
    from ledgerax.vatschemes.models import VatScheme

    company = books["company"]
    VatScheme.objects.create(
        account_id=company.account_id, company=company, kor_from=Date(2027, 1, 1)
    )
    schedule = _schedule(books, on_due="finalise")
    (invoice,) = services.run_one(schedule, Date(2027, 1, 1))
    schedule.refresh_from_db()
    assert invoice.is_draft and "you charge no VAT" in schedule.problem
