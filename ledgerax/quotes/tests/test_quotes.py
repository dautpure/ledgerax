"""Quotes: sending, the client's page, decisions, isolation and invoicing."""

import datetime as dt
import re
from decimal import Decimal

import pytest
from django.core import mail
from django.db import DatabaseError, transaction
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from ledgerax.books.models import JournalEntry
from ledgerax.books.tax import default_tax_rate
from ledgerax.core.models import AuditEvent
from ledgerax.core.rls import tenant_context
from ledgerax.quotes import services
from ledgerax.quotes.models import Quote, QuoteLine
from ledgerax.sales.models import Invoice

D = Decimal


def _quote(books, **kwargs):
    company = books["company"]
    quote = Quote.objects.create(
        account=company.account,
        company=company,
        contact=kwargs.pop("contact", books["customer"]),
        title=kwargs.pop("title", "Website redesign"),
        **kwargs,
    )
    QuoteLine.objects.create(
        quote=quote,
        description="Design",
        quantity=D(10),
        unit_price=D("95.00"),
        tax_rate=default_tax_rate(company, quote.contact.sales_vat_code),
    )
    return services.recalculate(quote)


@pytest.fixture
def quote(books):
    """A draft quote of € 950 excl. VAT."""
    return _quote(books)


@pytest.fixture
def sent(quote):
    """The same quote, sent."""
    return services.send(quote)


@pytest.fixture
def owner(client, books):
    """Alice signed in with Acme Ops active."""
    client.force_login(books["alice"])
    session = client.session
    session["active_company_id"] = books["company"].pk
    session.save()
    return client


def _url(quote):
    return reverse("quotes:public", args=[quote.link_key])


def _accept(quote, **extra):
    return {
        "decision": "accept",
        "accept-version": quote.version,
        "accept-name": "Kim Klant",
        "accept-note": "",
        "accept-agree": "on",
        **extra,
    }


def test_send_numbers_the_quote_and_posts_nothing(books, quote):
    assert quote.total == D("1149.50")
    before = JournalEntry.objects.count()
    sent = services.send(quote)
    year = timezone.localdate().year
    assert sent.number == f"Q{year}-0001" and sent.is_open
    assert services.send(_quote(books)).number == f"Q{year}-0002"
    assert JournalEntry.objects.count() == before
    with pytest.raises(services.QuoteError, match="already sent"):
        services.send(sent)


def test_send_needs_lines_and_a_future_last_day(books, quote):
    quote.lines.all().delete()
    with pytest.raises(services.QuoteError, match="at least one line"):
        services.send(quote)
    today = timezone.localdate()
    old = _quote(books, issue_date=today - dt.timedelta(9), valid_until=today - dt.timedelta(1))
    with pytest.raises(services.QuoteError, match="last day has passed"):
        services.send(old)


def test_client_accepts_without_a_login(books, sent):
    visitor = Client()
    page = visitor.get(_url(sent))
    html = page.content.decode()
    assert "Website redesign" in html and "€ 1.149,50" in html and "Accept quote" in html
    assert page["X-Robots-Tag"] == "noindex, nofollow" and "no-store" in page["Cache-Control"]
    sent.refresh_from_db()
    assert sent.opened_at is not None
    response = visitor.post(_url(sent), _accept(sent), REMOTE_ADDR="203.0.113.7")
    assert response.status_code == 302
    sent.refresh_from_db()
    assert sent.status == Quote.Status.ACCEPTED
    assert (sent.decided_by, sent.decided_online, sent.decided_ip) == (
        "Kim Klant",
        True,
        "203.0.113.7",
    )
    assert "Kim Klant accepted this quote" in visitor.get(_url(sent)).content.decode()
    event = AuditEvent.objects.get(action="quote.accept")
    assert event.account_id == sent.account_id and event.actor_id is None
    assert [m.to for m in mail.outbox] == [["alice@example.com"]]
    assert "accepted" in mail.outbox[0].subject
    # A second answer changes nothing.
    again = visitor.post(
        _url(sent), {"decision": "decline", "decline-version": 1, "decline-name": "X"}
    )
    assert "not waiting for a decision" in again.content.decode()
    sent.refresh_from_db()
    assert sent.status == Quote.Status.ACCEPTED


def test_accept_needs_a_name_and_the_tick(sent):
    response = Client().post(_url(sent), _accept(sent, **{"accept-name": "", "accept-agree": ""}))
    assert "Tick the box to accept." in response.content.decode()
    sent.refresh_from_db()
    assert sent.status == Quote.Status.SENT


def test_client_declines_with_a_reason(sent):
    Client().post(
        _url(sent),
        {
            "decision": "decline",
            "decline-version": sent.version,
            "decline-name": "Kim",
            "decline-note": "Too expensive",
        },
    )
    sent.refresh_from_db()
    assert sent.status == Quote.Status.DECLINED and sent.decision_note == "Too expensive"


def test_a_mail_failure_does_not_undo_the_decision(sent, monkeypatch):
    def broken(*args):
        raise OSError("mail server down")

    monkeypatch.setattr(services, "notify_seller", broken)
    assert Client().post(_url(sent), _accept(sent)).status_code == 302
    sent.refresh_from_db()
    assert sent.status == Quote.Status.ACCEPTED


def test_changed_quote_cannot_be_accepted_from_an_old_page(sent):
    old = _accept(sent)
    draft = services.revise(sent)
    page = Client().get(_url(draft)).content.decode()
    assert "is changing this quote" in page and "Website redesign" not in page
    Client().post(_url(draft), old)
    draft.refresh_from_db()
    assert draft.is_draft
    again = services.send(draft)
    assert (again.number, again.version) == (sent.number, 2)
    assert "was changed after you opened it" in Client().post(_url(again), old).content.decode()
    again.refresh_from_db()
    assert again.status == Quote.Status.SENT


def test_expired_quote_cannot_be_accepted_online_but_can_by_hand(sent):
    today = timezone.localdate()
    Quote.objects.filter(pk=sent.pk).update(
        issue_date=today - dt.timedelta(40), valid_until=today - dt.timedelta(1)
    )
    sent.refresh_from_db()
    assert sent.display_status == "Expired"
    html = Client().get(_url(sent)).content.decode()
    assert "Expired" in html and "Accept quote" not in html
    assert "has expired" in Client().post(_url(sent), _accept(sent)).content.decode()
    done = services.decide(sent, accept=True, name="Kim", note="By phone")
    assert done.status == Quote.Status.ACCEPTED and not done.decided_online


def test_last_day_still_counts(sent):
    Quote.objects.filter(pk=sent.pk).update(valid_until=timezone.localdate())
    assert Client().post(_url(sent), _accept(sent)).status_code == 302


def test_wrong_links_show_nothing(books, sent, quote):
    beta = books["beta"].pk
    fresh = _quote(books)  # a draft that was never sent
    for key in (
        "nonsense",
        f"{sent.account_id}-{'x' * 43}",
        f"{beta}-{sent.token}",  # right secret, other account
        f"{'9' * 18}-{sent.token}",
        fresh.link_key,
    ):
        response = Client().get(reverse("quotes:public", args=[key]))
        assert response.status_code == 404, key
        assert "Website redesign" not in response.content.decode()


def test_seller_previews_but_cannot_accept(owner, sent):
    html = owner.get(_url(sent)).content.decode()
    assert "This is what your customer sees" in html and "Accept quote" not in html
    owner.post(_url(sent), _accept(sent))
    sent.refresh_from_db()
    assert sent.status == Quote.Status.SENT and sent.opened_at is None


def test_customer_signed_in_to_their_own_account_can_accept(client, books, sent):
    client.force_login(books["carol"])
    assert client.post(_url(sent), _accept(sent)).status_code == 302
    sent.refresh_from_db()
    assert sent.status == Quote.Status.ACCEPTED


def test_accepted_quote_becomes_one_invoice(owner, books, sent):
    Quote.objects.filter(pk=sent.pk).update(reference="PO-7")
    url = reverse("quotes:invoice", args=[sent.pk])
    owner.post(url)
    assert not Invoice.objects.exists()  # not accepted yet
    services.decide(sent, accept=True, name="Kim")
    owner.post(url)
    owner.post(url)
    invoice = Invoice.objects.get()
    assert invoice.is_draft and invoice.total == sent.total and invoice.reference == "PO-7"
    assert invoice.language == "nl"
    assert invoice.notes.startswith(f"Zoals overeengekomen in offerte {sent.number} van ")
    line = invoice.lines.get()
    assert (line.description, line.quantity, line.unit_price) == ("Design", D(10), D(95))
    sent.refresh_from_db()
    assert sent.display_status == "Invoiced"
    # Deleting the draft makes it possible to invoice again.
    owner.post(reverse("sales:delete", args=[invoice.pk]))
    sent.refresh_from_db()
    assert sent.invoice is None and sent.display_status == "Accepted"


def test_accepted_quote_is_locked_but_can_be_copied(owner, sent):
    services.decide(sent, accept=True, name="Kim")
    with pytest.raises(services.QuoteError, match="can't be changed"):
        services.revise(sent)
    owner.post(reverse("quotes:edit", args=[sent.pk]), {"title": "Changed"})
    sent.refresh_from_db()
    assert sent.title == "Website redesign"
    copy = services.duplicate(sent)
    assert copy.is_draft and copy.number == "" and copy.token != sent.token
    assert copy.total == sent.total


def test_eu_customer_gets_reverse_charge(books):
    quote = _quote(books, contact=books["eu_customer"])
    assert (quote.vat_total, quote.total) == (D(0), D("950.00"))


def test_create_and_send_through_the_form(owner, books):
    today = timezone.localdate()
    data = {
        "contact": books["customer"].pk,
        "title": "Training",
        "issue_date": today,
        "valid_until": today + dt.timedelta(14),
        "lines-TOTAL_FORMS": 1,
        "lines-INITIAL_FORMS": 0,
        "lines-0-description": "Training day",
        "lines-0-quantity": "2",
        "lines-0-unit_price": "1100",
        "lines-0-tax_rate": default_tax_rate(books["company"], "S21").pk,
        "send": "1",
    }
    wrong = owner.post(
        reverse("quotes:create"), {**data, "valid_until": today - dt.timedelta(1)}
    ).content.decode()
    assert "expire before its own date" in wrong
    response = owner.post(reverse("quotes:create"), data, follow=True)
    quote = Quote.objects.get()
    assert quote.is_open and quote.total == D("2662.00")
    html = response.content.decode()
    assert f"http://testserver{_url(quote)}" in html and "mailto:" in html


def test_screens_render_in_every_status(owner, books, quote):
    urls = [reverse("quotes:list") + f"?status={s}&q=Q" for s in ("", "expired", "junk")]
    urls += [reverse("quotes:create"), reverse("quotes:edit", args=[quote.pk])]
    for url in urls:
        assert owner.get(url).status_code == 200, url
    for step in (
        lambda q: q,
        services.send,
        lambda q: services.decide(q, accept=True, name="Kim"),
    ):
        quote = step(quote)
        for name in ("detail", "print"):
            assert owner.get(reverse(f"quotes:{name}", args=[quote.pk])).status_code == 200
    found = owner.get(reverse("web:search") + "?q=redesign").content.decode()
    assert "Quotes" in found and quote.number in found


def test_only_never_sent_drafts_are_deleted(owner, books, sent):
    draft = services.revise(sent)
    owner.post(reverse("quotes:delete", args=[draft.pk]))
    assert Quote.objects.filter(pk=draft.pk).exists()
    other = _quote(books)
    owner.post(reverse("quotes:delete", args=[other.pk]))
    assert not Quote.objects.filter(pk=other.pk).exists()


def test_other_companies_and_tenants_cannot_reach_a_quote(client, books, sent):
    client.force_login(books["carol"])
    assert client.get(reverse("quotes:detail", args=[sent.pk])).status_code == 404
    with tenant_context(books["beta"].pk):
        assert not Quote.objects.exists() and not QuoteLine.objects.exists()
        with pytest.raises(DatabaseError), transaction.atomic():
            Quote.objects.create(
                account=books["acme"],
                company=books["company"],
                contact=books["customer"],
                title="x",
            )
    with tenant_context(None):
        assert not Quote.objects.exists()


def test_platform_console_hides_the_link_secret(client, books, sent):
    from ledgerax.demo.factories import UserFactory

    client.force_login(UserFactory(is_staff=True, is_superuser=True))
    html = client.get(reverse("admin:quotes_quote_change", args=[sent.pk])).content.decode()
    assert sent.number in html and sent.token not in html
    assert not re.search(r"/offer/\d", html)
