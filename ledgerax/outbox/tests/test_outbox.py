"""E-mailing documents: the texts, the PDF, sending once, limits, screens and isolation."""

import datetime as dt
import io
import uuid
from decimal import Decimal

import pytest
from botocore.exceptions import ClientError
from django.conf import settings as django_settings
from django.core import mail
from django.urls import reverse
from django.utils import timezone

from ledgerax.core.models import AuditEvent
from ledgerax.core.rls import tenant_context
from ledgerax.outbox import services
from ledgerax.outbox.forms import EmailForm
from ledgerax.outbox.models import SentMail
from ledgerax.quotes import services as quotes
from ledgerax.quotes.models import Quote, QuoteLine
from ledgerax.sales.models import Invoice, InvoiceLine, InvoiceReminder
from ledgerax.sales.pdf import invoice_pdf
from ledgerax.sales.services import create_credit_note, finalise
from ledgerax.tenancy.models import Membership

IBAN = "NL91 ABNA 0417 1643 00"
S = SentMail.Status


def make_invoice(books, days_overdue=-14, contact="customer", final=True):
    due = timezone.localdate() - dt.timedelta(days=days_overdue)
    invoice = Invoice.objects.create(
        account=books["acme"],
        company=books["company"],
        contact=books[contact],
        issue_date=due - dt.timedelta(days=14),
        due_date=due,
    )
    code = "S21" if contact == "customer" else "SEU"
    InvoiceLine.objects.create(
        invoice=invoice, description="Work", quantity=1, unit_price=Decimal(100), vat_code=code
    )
    return finalise(invoice) if final else invoice


@pytest.fixture
def seller(books):
    """Acme Ops with an IBAN and an e-mail address, and a customer with one."""
    books["company"].iban = IBAN
    books["company"].email = "info@acme.example"
    books["company"].save()
    books["customer"].email = "kim@klant.example"
    books["customer"].save()
    return books


@pytest.fixture
def invoice(seller):
    return make_invoice(seller)


@pytest.fixture
def quote(seller):
    q = Quote.objects.create(
        account=seller["acme"], company=seller["company"], contact=seller["customer"], title="Site"
    )
    QuoteLine.objects.create(quote=q, description="Design", quantity=1, unit_price=Decimal(950))
    return quotes.send(q)


@pytest.fixture
def bob(client, seller):
    """Bob (member of Acme Ops) signed in."""
    client.force_login(seller["bob"])
    return client


@pytest.fixture
def real_mailer(settings):
    """Our own mail backends: pytest-django puts its test mailbox in their place."""
    from config.settings import base

    settings.MAILERS = base.MAILERS


def form_data(page, **changes):
    """What a browser would post from the page's form."""
    form = page.context["mail_form"]
    data = {
        name: form[name].value() or ""
        for name in form.fields
        if name not in {"copy_to_me", "save_address"}
    }
    return {**data, **changes}


def send(draft, user, **kwargs):
    kwargs = {
        "to": "kim@klant.example",
        "subject": draft.subject,
        "body": draft.body,
        "key": uuid.uuid4(),
        **kwargs,
    }
    return services.send(draft, user=user, **kwargs)


# --- the PDF


@pytest.mark.parametrize("template", ["classic", "modern", "compact"])
def test_pdf_in_every_design(invoice, template):
    from ledgerax.sales.models import InvoiceSettings

    InvoiceSettings.objects.create(
        account_id=invoice.account_id, company=invoice.company, template=template, accent="#3d4df5"
    )
    invoice.contact.name = "Łódź & <b>Škoda</b>"
    pdf = invoice_pdf(invoice)
    assert pdf.startswith(b"%PDF") and pdf == invoice_pdf(invoice)


def test_pdf_screen(bob, invoice):
    answer = bob.get(reverse("sales:pdf", args=[invoice.pk]))
    assert answer["Content-Type"] == "application/pdf"
    assert f"Factuur-{invoice.number}.pdf" in answer["Content-Disposition"]


# --- the texts


def test_invoice_text_has_what_the_customer_needs(invoice):
    draft = services.draft_invoice(invoice)
    assert draft.language == "nl"
    assert draft.subject == f"Factuur {invoice.number} van Acme Ops B.V."
    assert "€ 121,00" in draft.body and IBAN in draft.body and "QR-code" in draft.body
    assert f"{invoice.due_date:%d-%m-%Y}" in draft.body
    english = services.draft_invoice(invoice, "en")
    assert english.subject.startswith("Invoice") and "€ 121.00" in english.body
    assert "{" not in draft.body + english.body


def test_paid_invoice_and_credit_note_ask_for_no_money(invoice):
    note = finalise(create_credit_note(invoice))
    body = services.draft_invoice(note).body
    assert "creditfactuur" in body and invoice.number in body and IBAN not in body
    invoice.status = Invoice.Status.PAID
    assert "al betaald" in services.draft_invoice(invoice).body


# --- sending


def test_send_an_invoice_from_the_screen(bob, invoice, seller, mailoutbox):
    url = reverse("outbox:invoice", args=[invoice.pk])
    page = bob.get(url)
    assert "info@acme.example" in page.content.decode()
    assert not mailoutbox  # looking sends nothing
    answer = bob.post(url, form_data(page, cc="a@x.example; b@x.example", copy_to_me="on"))
    assert answer.url == reverse("sales:detail", args=[invoice.pk])
    (message,) = mailoutbox
    assert message.from_email == '"Acme Ops B.V." <mail@ledgerax.test>'
    assert message.to == ["kim@klant.example"]
    assert message.cc == ["a@x.example", "b@x.example"] and message.bcc == ["bob@example.com"]
    assert message.reply_to == ["info@acme.example"]
    attachment = message.attachments[0]
    assert attachment.filename == f"Factuur-{invoice.number}.pdf"
    assert attachment.content.startswith(b"%PDF")
    row = SentMail.objects.get()
    assert row.status == S.SENT and row.sent_by == seller["bob"]
    assert message.tags == {"account": str(row.account_id), "mail": str(row.pk)}
    detail = bob.get(answer.url).content.decode()
    assert "E-mail sent" in detail and "Send again" in detail
    assert AuditEvent.objects.filter(action="invoice.email").exists()
    assert "kim@klant.example" in bob.get(reverse("sales:invoices")).content.decode()


def test_the_same_form_sends_once(bob, invoice, mailoutbox):
    url = reverse("outbox:invoice", args=[invoice.pk])
    data = form_data(bob.get(url))
    bob.post(url, data)
    bob.post(url, data)
    assert len(mailoutbox) == 1 and SentMail.objects.count() == 1


def test_company_name_cannot_inject_headers(invoice, seller, mailoutbox):
    invoice.company.name = 'Evil"\r\nBcc: x@evil.example'
    send(services.draft_invoice(invoice), seller["bob"], subject="Hi")
    message = mailoutbox[0].message()
    assert message["Bcc"] is None and "mail@ledgerax.test" in message["From"]


def test_replies_go_to_the_user_without_a_company_address(invoice, seller, mailoutbox):
    invoice.company.email = ""
    send(services.draft_invoice(invoice), seller["bob"])
    assert mailoutbox[0].reply_to == ["bob@example.com"]


def test_quote_mail_keeps_its_link(bob, quote, mailoutbox):
    url = reverse("outbox:quote", args=[quote.pk])
    page = bob.get(url)
    data = form_data(page)
    assert quote.link_key in data["body"]
    refused = bob.post(url, {**data, "body": "Here is our quote"})
    assert "Keep the link" in refused.content.decode() and not mailoutbox
    bob.post(url, data)
    assert mailoutbox[0].attachments == []
    assert SentMail.objects.get().kind == SentMail.Kind.QUOTE


def test_reminder_goes_on_the_timeline(bob, seller, mailoutbox):
    late = make_invoice(seller, days_overdue=5)
    page = bob.get(reverse("sales:reminder", args=[late.pk]))
    url = reverse("outbox:reminder", args=[late.pk])
    data = form_data(page, level="1", language="nl", body="Mijn eigen tekst")
    bob.post(url, data)
    assert mailoutbox[0].body == "Mijn eigen tekst"
    row = InvoiceReminder.objects.get()
    assert row.status == "sent" and row.body == "Mijn eigen tekst"
    assert row.mail == SentMail.objects.get()
    # A reminder that really went out can't be taken off the timeline.
    bob.post(reverse("sales:reminder_remove", args=[late.pk, row.pk]))
    assert InvoiceReminder.objects.filter(pk=row.pk).exists()


def test_reminder_errors_keep_the_text(bob, seller, mailoutbox):
    late = make_invoice(seller, days_overdue=5)
    page = bob.get(reverse("sales:reminder", args=[late.pk]))
    data = form_data(page, level="2", language="en", to="nobody", body="Keep me")
    html = bob.post(reverse("outbox:reminder", args=[late.pk]), data).content.decode()
    assert "Keep me" in html and "valid email" in html
    assert not mailoutbox and not InvoiceReminder.objects.exists()


def test_address_is_saved_with_a_customer_without_one(bob, seller):
    seller["customer"].email = ""
    seller["customer"].save()
    doc = make_invoice(seller)
    url = reverse("outbox:invoice", args=[doc.pk])
    page = bob.get(url)
    bob.post(url, form_data(page, to="new@klant.example", save_address="on"))
    seller["customer"].refresh_from_db()
    assert seller["customer"].email == "new@klant.example"


@pytest.mark.parametrize("cc", ["nonsense", "a@x.nl,b@x.nl,c@x.nl,d@x.nl,e@x.nl"])
def test_bad_copies_are_refused(invoice, cc):
    draft = services.draft_invoice(invoice)
    data = {"to": "a@b.nl", "cc": cc, "subject": "x", "body": "x", "key": uuid.uuid4()}
    assert "cc" in EmailForm(data, draft=draft).errors


# --- when it may not be sent


def test_no_drafts_and_no_answered_quotes(seller, quote):
    draft = make_invoice(seller, final=False)
    with pytest.raises(services.SendError, match="Finalise"):
        send(services.draft_invoice(draft), seller["bob"])
    quote = quotes.decide(quote, accept=True, name="Kim")
    with pytest.raises(services.SendError, match="not waiting"):
        send(services.draft_quote(quote, "http://x"), seller["bob"])
    assert not SentMail.objects.exists()


def test_not_connected_hides_the_button_and_refuses(bob, invoice, settings, seller):
    settings.LEDGERAX_CUSTOMER_EMAIL_BACKEND = ""
    page = bob.get(reverse("sales:detail", args=[invoice.pk])).content.decode()
    assert "Send by e-mail" not in page
    with pytest.raises(services.SendError, match="connected"):
        send(services.draft_invoice(invoice), seller["bob"])


def test_production_does_not_send_unless_it_is_connected():
    """Without a mail service the default is off, not "printed in the log"."""
    import importlib
    import os

    import config.settings.base as base

    assert "LEDGERAX_CUSTOMER_EMAIL_BACKEND" not in os.environ
    assert importlib.reload(base).LEDGERAX_CUSTOMER_EMAIL_BACKEND == ""


@pytest.mark.usefixtures("real_mailer")
def test_demo_companies_only_reach_the_test_address(invoice, seller, settings, mailoutbox):
    invoice.company.account.is_demo = True
    with pytest.raises(services.SendError, match="demo"):
        send(services.draft_invoice(invoice), seller["bob"])
    settings.LEDGERAX_EMAIL_REDIRECT_TO = "test@ledgerax.example"
    send(services.draft_invoice(invoice), seller["bob"], cc=["x@y.example"], copy_to_me=True)
    (message,) = mailoutbox
    assert message.recipients() == ["test@ledgerax.example"]


def test_daily_limit_counts_the_whole_account(invoice, seller, settings):
    settings.LEDGERAX_CUSTOMER_EMAILS_PER_DAY = 1
    send(services.draft_invoice(invoice), seller["bob"])
    with pytest.raises(services.SendError, match="limit"):
        send(services.draft_invoice(invoice), seller["bob"])
    SentMail.objects.update(created_at=timezone.now() - dt.timedelta(hours=25))
    send(services.draft_invoice(invoice), seller["bob"])


def test_read_only_users_cannot_send(client, invoice, seller, mailoutbox):
    Membership.objects.filter(user=seller["bob"]).update(role=Membership.Role.READ_ONLY)
    client.force_login(seller["bob"])
    url = reverse("outbox:invoice", args=[invoice.pk])
    assert client.get(url).status_code == 403
    assert client.post(url, {}).status_code == 403
    assert (
        "Send by e-mail"
        not in client.get(reverse("sales:detail", args=[invoice.pk])).content.decode()
    )
    assert not mailoutbox


# --- when it goes wrong


def fail_with(monkeypatch, error):
    def send_messages(self, messages):
        raise error

    monkeypatch.setattr("ledgerax.core.mail.CustomerEmailBackend.send_messages", send_messages)


@pytest.mark.usefixtures("real_mailer")
def test_a_refused_mail_says_so_and_warns(bob, invoice, monkeypatch):
    error = ClientError({"Error": {"Code": "MessageRejected", "Message": "not verified"}}, "Send")
    fail_with(monkeypatch, error)
    url = reverse("outbox:invoice", args=[invoice.pk])
    page = bob.post(url, form_data(bob.get(url)), follow=True).content.decode()
    row = SentMail.objects.get()
    assert row.status == S.FAILED and "was not sent" in row.problem
    assert "I&#x27;ve handled this" in page or "I've handled this" in page
    assert "did not arrive" in bob.get(reverse("web:dashboard")).content.decode()
    assert invoice.number in bob.get(reverse("outbox:list") + "?show=problems").content.decode()
    bob.post(reverse("outbox:handled", args=[row.pk]))
    assert services.problems(invoice.company) == []
    assert "did not arrive" not in bob.get(reverse("web:dashboard")).content.decode()


@pytest.mark.usefixtures("real_mailer")
def test_a_lost_answer_is_not_called_a_refusal(invoice, seller, monkeypatch):
    fail_with(monkeypatch, TimeoutError())
    row = send(services.draft_invoice(invoice), seller["bob"])
    assert row.status == S.FAILED and "don't know" in row.problem


@pytest.mark.usefixtures("real_mailer")
def test_a_failed_reminder_is_not_on_the_timeline(seller, monkeypatch):
    from ledgerax.sales import reminders

    fail_with(monkeypatch, TimeoutError())
    late = make_invoice(seller, days_overdue=5)
    send(services.draft_reminder(reminders.draft(late)), seller["bob"])
    assert not InvoiceReminder.objects.exists()


def test_problems_end_with_a_new_mail_or_a_payment(invoice, seller):
    draft = services.draft_invoice(invoice)
    row = send(draft, seller["bob"])
    SentMail.objects.filter(pk=row.pk).update(status=S.FAILED, problem="kim@klant.example bounced")
    assert services.problems(invoice.company) == [row]
    assert services.earlier_failure(invoice.company, "KIM@klant.example") == row
    send(draft, seller["bob"])
    assert services.problems(invoice.company) == []
    SentMail.objects.update(status=S.FAILED)
    Invoice.objects.filter(pk=invoice.pk).update(status=Invoice.Status.PAID)
    assert services.problems(invoice.company) == []


# --- isolation


def test_other_accounts_see_and_send_nothing(client, invoice, seller, mailoutbox):
    send(services.draft_invoice(invoice), seller["bob"])
    with tenant_context(seller["beta"].pk):
        assert not SentMail.objects.exists()
    with tenant_context(seller["acme"].pk):
        assert SentMail.objects.count() == 1
    client.force_login(seller["carol"])
    row = SentMail.objects.get()
    for url in (
        reverse("outbox:invoice", args=[invoice.pk]),
        reverse("sales:pdf", args=[invoice.pk]),
    ):
        assert client.get(url).status_code == 404
    assert client.post(reverse("outbox:handled", args=[row.pk])).status_code == 404
    assert "kim@" not in client.get(reverse("outbox:list")).content.decode()


# --- Amazon SES


@pytest.mark.usefixtures("real_mailer")
def test_ses_gets_every_recipient_and_the_labels(settings, monkeypatch, invoice, seller):
    from ledgerax.core import ses

    calls = []

    class Client:
        def send_email(self, **kwargs):
            calls.append(kwargs)
            return {"MessageId": "ses-1"}

    settings.LEDGERAX_CUSTOMER_EMAIL_BACKEND = "ledgerax.core.ses.SesEmailBackend"
    settings.LEDGERAX_SES_CONFIGURATION_SET = "ledgerax-test"
    monkeypatch.setattr(ses, "client", Client)
    row = send(services.draft_invoice(invoice), seller["bob"], cc=["c@x.nl"], copy_to_me=True)
    assert row.provider_id == "ses-1" and row.status == S.SENT
    (call,) = calls
    assert call["Destination"] == {
        "ToAddresses": ["kim@klant.example"],
        "CcAddresses": ["c@x.nl"],
        "BccAddresses": ["bob@example.com"],
    }
    assert call["ConfigurationSetName"] == "ledgerax-test"
    assert {"Name": "mail", "Value": str(row.pk)} in call["EmailTags"]
    raw = call["Content"]["Raw"]["Data"]
    assert b"bob@example.com" not in raw and b"application/pdf" in raw


@pytest.mark.usefixtures("real_mailer")
def test_real_ses_client_accepts_the_request(settings, invoice, seller, monkeypatch):
    """Check the call against botocore's own description of the API, without a network."""
    import boto3
    from botocore.stub import ANY, Stubber

    from ledgerax.core import ses

    client = boto3.client(
        "sesv2", region_name="eu-central-1", aws_access_key_id="x", aws_secret_access_key="x"
    )
    settings.LEDGERAX_CUSTOMER_EMAIL_BACKEND = "ledgerax.core.ses.SesEmailBackend"
    monkeypatch.setattr(ses, "client", lambda: client)
    with Stubber(client) as stub:
        stub.add_response(
            "send_email",
            {"MessageId": "ses-2"},
            {"Destination": ANY, "Content": ANY, "EmailTags": ANY},
        )
        assert send(services.draft_invoice(invoice), seller["bob"]).provider_id == "ses-2"


def test_demo_history_sends_nothing(invoice, quote, seller):
    from ledgerax.demo.outbox_demo import seed_sent_mails

    assert django_settings.LEDGERAX_CUSTOMER_EMAIL_BACKEND
    assert seed_sent_mails(seller["company"], seller["alice"]) == 2
    assert not mail.outbox
    assert len(services.problems(seller["company"])) == 1


def test_pdf_of_a_long_invoice_has_page_numbers(invoice):
    for n in range(60):
        InvoiceLine.objects.create(
            invoice=invoice, description=f"Line {n}", quantity=1, unit_price=1, vat_code="S21"
        )
    pdf = io.BytesIO(invoice_pdf(invoice)).getvalue()
    assert pdf.count(b"/Type /Page\n") + pdf.count(b"/Type /Page ") >= 2
