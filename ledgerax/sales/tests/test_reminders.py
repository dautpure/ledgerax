"""Reminder drafts: which tone, the texts, marking them, screens and isolation."""

import datetime as dt
from decimal import Decimal
from urllib.parse import unquote

import pytest
from django.urls import reverse
from django.utils import timezone

from ledgerax.bank.models import BankTransaction
from ledgerax.bank.services import default_bank_account, link_invoice
from ledgerax.core.models import AuditEvent
from ledgerax.core.rls import tenant_context
from ledgerax.sales import reminders
from ledgerax.sales.models import Invoice, InvoiceLine, InvoiceReminder
from ledgerax.sales.services import create_credit_note, finalise, record_payment
from ledgerax.tenancy.models import Membership

IBAN = "NL91 ABNA 0417 1643 00"
L = InvoiceReminder.Level


def _invoice(books, days_overdue, contact="customer", price="100"):
    today = timezone.localdate()
    due = today - dt.timedelta(days=days_overdue)
    inv = Invoice.objects.create(
        account=books["acme"],
        company=books["company"],
        contact=books[contact],
        issue_date=due - dt.timedelta(days=14),
        due_date=due,
    )
    code = "S21" if contact == "customer" else "SEU"
    InvoiceLine.objects.create(
        invoice=inv, description="Work", quantity=1, unit_price=Decimal(price), vat_code=code
    )
    return finalise(inv)


@pytest.fixture
def seller(books):
    """Acme Ops with a valid IBAN."""
    books["company"].iban = IBAN
    books["company"].save()
    return books


@pytest.fixture
def bob(client, seller):
    """Bob (member of Acme Ops) signed in."""
    client.force_login(seller["bob"])
    return client


@pytest.mark.parametrize(
    ("days", "sent", "level"),
    [
        (1, [], L.FIRST),
        (13, [], L.FIRST),
        (14, [], L.SECOND),
        (29, [], L.SECOND),
        (30, [], L.FINAL),
        (5, [1], L.SECOND),  # firmer than what was sent
        (16, [1, 2], L.FINAL),
        (90, [1, 2, 3], L.FINAL),
    ],
)
def test_suggested_level(days, sent, level):
    assert reminders.suggested_level(days, sent) == level


def test_dutch_text_has_every_fact(seller):
    inv = _invoice(seller, 5)
    today = timezone.localdate()
    d = reminders.draft(inv)
    assert d.language == "nl" and d.level == L.FIRST
    assert d.subject == f"Herinnering: factuur {inv.number}"
    assert f"{inv.due_date:%d-%m-%Y}" in d.body and "€ 121,00" in d.body
    assert f"{today + dt.timedelta(days=7):%d-%m-%Y}" in d.body
    assert IBAN in d.body and seller["company"].name in d.body
    assert "QR-code" in d.body
    assert "{" not in d.body


@pytest.mark.parametrize("level", L.values)
@pytest.mark.parametrize("language", ["nl", "en"])
def test_every_text_is_complete_and_claims_no_costs(seller, level, language):
    inv = _invoice(seller, 40, "eu_customer")
    d = reminders.draft(inv, level, language)
    text = f"{d.subject}\n{d.body}"
    assert "{" not in text and inv.number in d.subject
    for word in ("kosten", "rente", "costs", "interest"):
        assert word not in text


def test_language_follows_the_invoice(seller):
    d = reminders.draft(_invoice(seller, 20, "eu_customer", "1250"))
    assert d.language == "en" and "€ 1,250.00" in d.body and "Second reminder" in d.subject


def test_without_iban_it_points_at_the_invoice(books):
    books["company"].iban = ""
    books["company"].save()
    d = reminders.draft(_invoice(books, 5))
    assert "ten name van" not in d.body and "QR" not in d.body
    assert "De betaalgegevens staan op de factuur" in d.body and not d.has_iban


def test_earlier_reminder_is_only_mentioned_when_sent(seller):
    inv = _invoice(seller, 20)
    reminders.record(reminders.draft(inv, 1), "drafted")
    assert "eerdere herinnering" not in reminders.draft(inv).body
    reminders.record(reminders.draft(inv, 1), "sent")
    d = reminders.draft(inv)
    assert d.level == L.SECOND and "ondanks onze eerdere herinnering" in d.body


def test_partly_paid_asks_for_the_rest(seller):
    inv = _invoice(seller, 20)
    account = default_bank_account(seller["company"])
    tx = BankTransaction.objects.create(
        account=seller["acme"],
        company=seller["company"],
        bank_account=account,
        date=timezone.localdate(),
        amount=Decimal("21.00"),
        description="part",
    )
    link_invoice(tx, inv)
    d = reminders.draft(Invoice.objects.get(pk=inv.pk))
    assert d.amount == Decimal("100.00") and "€ 100,00" in d.body


def test_only_overdue_unpaid_invoices(seller):
    late = _invoice(seller, 3)
    _invoice(seller, 0)
    paid = _invoice(seller, 10)
    record_payment(paid, timezone.localdate())
    credited = _invoice(seller, 10)
    finalise(create_credit_note(credited))
    assert reminders.overdue_invoices(seller["company"]) == [late]
    assert reminders.can_remind(late) and not reminders.can_remind(paid)


def test_mailto_is_safe():
    link = reminders.mailto("a+b@x.nl", "Één & twee", "Regel 1\nRegel 2?&bcc=evil@x.nl")
    assert link.startswith("mailto:a%2Bb@x.nl?subject=")
    assert link.count("&") == 1 and "%0D%0A" in link
    assert unquote(link).endswith("Regel 1\r\nRegel 2?&bcc=evil@x.nl")


# --- Screens ------------------------------------------------------------------


def test_invoice_list_and_dashboard_lead_to_the_drafts(bob, seller):
    inv = _invoice(seller, 3)
    page = bob.get(reverse("sales:invoices") + "?status=overdue").content.decode()
    assert reverse("sales:reminder", args=[inv.pk]) in page and "Draft all overdue" in page
    assert reverse("sales:reminders") in bob.get(reverse("web:dashboard")).content.decode()


def test_mark_keeps_the_changed_text(bob, seller):
    inv = _invoice(seller, 3)
    url = reverse("sales:reminder", args=[inv.pk])
    assert "Friendly reminder" in bob.get(url).content.decode()
    assert "Final notice: invoice" in bob.get(f"{url}?level=3&language=en").content.decode()
    assert bob.get(f"{url}?level=99&language=xx").status_code == 200
    data = {"level": 1, "language": "nl", "status": "sent", "subject": "Hoi", "body": "Mijn tekst"}
    r = bob.post(reverse("sales:reminder_mark", args=[inv.pk]), data, follow=True)
    row = InvoiceReminder.objects.get()
    assert (row.body, row.status, row.created_by) == ("Mijn tekst", "sent", seller["bob"])
    assert "Mijn tekst" in r.content.decode()
    event = AuditEvent.objects.filter(action="invoice.reminder").get()
    assert inv.number in event.summary and event.object_id == str(inv.pk)
    bob.post(reverse("sales:reminder_remove", args=[inv.pk, row.pk]))
    assert not InvoiceReminder.objects.exists()
    assert AuditEvent.objects.filter(action="invoice.reminder_removed").exists()


def test_mark_many(bob, seller):
    a, b, c = _invoice(seller, 3), _invoice(seller, 15), _invoice(seller, 31)
    page = bob.get(reverse("sales:reminders")).content.decode()
    assert all(i.number in page for i in (a, b, c)) and "3 overdue invoices" in page
    data = {"invoice": [a.pk, c.pk, 999999], "status": "sent"}
    bob.post(reverse("sales:reminders_mark"), data)
    assert {(r.invoice_id, r.level) for r in InvoiceReminder.objects.all()} == {
        (a.pk, 1),
        (c.pk, 3),
    }
    bob.post(reverse("sales:reminders_mark"), {"invoice": [b.pk], "status": "bogus"})
    bob.post(reverse("sales:reminders_mark"), {"status": "sent"})
    assert InvoiceReminder.objects.count() == 2


def test_not_overdue_redirects(bob, seller):
    inv = _invoice(seller, 0)
    assert bob.get(reverse("sales:reminder", args=[inv.pk])).status_code == 302
    bob.post(reverse("sales:reminder_mark", args=[inv.pk]), {"status": "sent"})
    assert not InvoiceReminder.objects.exists()
    assert "No overdue invoices" in bob.get(reverse("sales:reminders")).content.decode()


@pytest.mark.parametrize("role", ["read_only", "accountant_read"])
def test_read_only_roles_see_but_do_not_mark(bob, seller, role):
    inv = _invoice(seller, 3)
    Membership.objects.filter(company=seller["company"], user=seller["bob"]).update(role=role)
    page = bob.get(reverse("sales:reminders")).content.decode()
    assert "Copy text" in page and "Mark as sent" not in page
    data = {"invoice": [inv.pk], "status": "sent"}
    assert bob.post(reverse("sales:reminders_mark"), data).status_code == 403


def test_isolation(client, seller):
    inv = _invoice(seller, 3)
    row = reminders.record(reminders.draft(inv), "sent")
    with tenant_context(seller["beta"].pk, seller["carol"].pk):
        assert InvoiceReminder.objects.count() == 0
    with tenant_context(seller["acme"].pk, seller["alice"].pk):
        assert list(InvoiceReminder.objects.all()) == [row]
    client.force_login(seller["carol"])
    assert client.get(reverse("sales:reminder", args=[inv.pk])).status_code == 404
