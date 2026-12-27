"""AI reading per account: off by default, asked for by the customer, set by the platform admin."""

import re
from pathlib import Path

import pytest
from django.conf import settings as django_settings
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from ledgerax.demo.receipts_demo import receipt_png
from ledgerax.modules.models import ServiceRequest
from ledgerax.receipts import ai_access, ai_models, reader, services
from ledgerax.receipts.models import Receipt
from ledgerax.receipts.tests.test_receipts import AH_ANSWER, FakeClient, login
from ledgerax.tenancy.models import Account, Membership
from ledgerax.users.models import User

INBOX = reverse("receipts:inbox")
ASK = reverse("receipts:ask_ai")


@pytest.fixture
def bedrock_on(settings, monkeypatch):
    """AI reading available on the installation, answered by a fake client."""
    settings.LEDGERAX_RECEIPT_AI = "bedrock"
    fake = FakeClient(AH_ANSWER)
    monkeypatch.setattr(reader, "_client", lambda: fake)
    return fake


@pytest.fixture
def staff():
    """A platform admin."""
    return User.objects.create_superuser(email="ops@example.com", password="x")


def add_photo(books, on_commit):
    """Put a photo in the inbox and read it."""
    photo = SimpleUploadedFile("a.png", receipt_png(["TOTAAL 48,40"]))
    with on_commit(execute=True):
        r = services.add_files(books["company"], [photo], books["alice"])[0]
    r.refresh_from_db()
    return r


def set_model(client, staff, account, code):
    """Save the account's admin form with another AI setting."""
    client.force_login(staff)
    url = reverse("admin:tenancy_account_change", args=[account.pk])
    form = client.get(url).context["adminform"].form
    data = {k: v for k, v in form.initial.items() if v not in (None, False)}
    for formset in client.get(url).context["inline_admin_formsets"]:
        fs = formset.formset
        for f in [fs.management_form, *fs.forms]:
            for name, field in f.fields.items():
                value = f.initial.get(name, field.initial)
                if value not in (None, False):
                    data[f.add_prefix(name)] = value
    data["receipt_ai_model"] = code
    r = client.post(url, data)
    assert r.status_code == 302, r.context["errors"]
    account.refresh_from_db()


def test_new_account_has_no_ai_reading(books, bedrock_on, django_capture_on_commit_callbacks):
    r = add_photo(books, django_capture_on_commit_callbacks)
    assert r.read_method == Receipt.ReadMethod.NONE and not bedrock_on.calls
    assert "off for your account" in r.read_note


@pytest.mark.parametrize("model", ai_models.MODELS, ids=lambda m: m.code)
def test_account_is_read_with_its_own_model(
    books, bedrock_on, model, django_capture_on_commit_callbacks
):
    Account.objects.filter(pk=books["acme"].pk).update(receipt_ai_model=model.code)
    books["company"].account.refresh_from_db()
    r = add_photo(books, django_capture_on_commit_callbacks)
    assert r.read_method == Receipt.ReadMethod.AI
    assert [c["model"] for c in bedrock_on.calls] == [model.profile]


def test_main_switch_and_unknown_model_mean_off(books, settings):
    account = books["acme"]
    account.receipt_ai_model = "haiku-4-5"
    assert ai_access.model_for(account) is None  # LEDGERAX_RECEIPT_AI is off in tests
    settings.LEDGERAX_RECEIPT_AI = "bedrock"
    assert ai_access.model_for(account) == ai_models.DEFAULT
    account.receipt_ai_model = "gone"
    assert ai_access.model_for(account) is None


def test_customer_is_told_and_asks_once(client, books, bedrock_on, staff):
    login(client, books["alice"], books["company"])
    page = client.get(INBOX).content.decode()
    assert "Ask for AI reading" in page and "Haiku" not in page and "AI scans" not in page
    client.post(ASK)
    client.post(ASK)
    req = ServiceRequest.objects.get()
    assert req.topic == ServiceRequest.Topic.RECEIPT_AI and req.company == books["company"]
    assert len(mail.outbox) == 1 and mail.outbox[0].to == [staff.email]
    page = client.get(INBOX).content.decode()
    assert "You asked for AI reading" in page and "Ask for AI reading" not in page
    books["acme"].refresh_from_db()
    assert books["acme"].receipt_ai_model == ""  # Asking doesn't switch it on.


def test_no_offer_when_the_installation_has_no_ai(client, books):
    login(client, books["alice"], books["company"])
    assert "Ask for AI reading" not in client.get(INBOX).content.decode()
    client.post(ASK)
    assert not ServiceRequest.objects.exists()


def test_read_only_user_cannot_ask(client, books, bedrock_on):
    Membership.objects.filter(company=books["company"], user=books["bob"]).update(
        role=Membership.Role.READ_ONLY
    )
    login(client, books["bob"], books["company"])
    assert "Ask for AI reading" not in client.get(INBOX).content.decode()
    assert client.post(ASK).status_code == 403


def test_platform_admin_switches_on_changes_and_switches_off(client, books, bedrock_on, staff):
    account = books["acme"]
    req = ai_access.ask(books["company"], books["alice"])
    set_model(client, staff, account, "haiku-4-5")
    req.refresh_from_db()
    assert req.status == ServiceRequest.Status.DONE and req.answered_by == staff
    assert "Haiku" not in req.answer  # The customer reads this.
    listing = client.get(reverse("admin:tenancy_account_changelist")).content.decode()
    assert "Claude Haiku 4.5" in listing
    set_model(client, staff, account, "sonnet-5-5")
    assert ai_access.model_for(account) == ai_models.BY_CODE["sonnet-5-5"]
    books["beta"].refresh_from_db()
    assert ai_access.model_for(books["beta"]) is None
    set_model(client, staff, account, "")
    assert ai_access.model_for(account) is None


def test_switch_on_from_the_request(client, books, bedrock_on, staff):
    req = ai_access.ask(books["company"], books["alice"])
    other = ServiceRequest.objects.create(
        account=books["beta"], company=books["beta_co"], subject="A question"
    )
    client.force_login(staff)
    client.post(
        reverse("admin:modules_servicerequest_changelist"),
        {"action": "switch_on_receipt_ai", "_selected_action": [req.pk, other.pk]},
    )
    books["acme"].refresh_from_db()
    books["beta"].refresh_from_db()
    assert books["acme"].receipt_ai_model == "haiku-4-5" and books["beta"].receipt_ai_model == ""
    req.refresh_from_db()
    other.refresh_from_db()
    assert (req.status, other.status) == ("done", "open")
    login(client, books["alice"], books["company"])
    assert "AI scans this month" in client.get(INBOX).content.decode()


def test_the_app_may_call_every_model_on_offer():
    """The task role (CDK) lists the same models as the admin console."""
    config = Path(django_settings.BASE_DIR) / "infra/ledgerax_infra/config.py"
    block = re.search(r"RECEIPT_AI_MODELS = \((.*?)\n\)", config.read_text(), re.S)
    assert block is not None
    assert re.findall(r'"([^"]+)"', block[1]) == [m.model for m in ai_models.MODELS]


def test_doubted_receipt_keeps_its_details_and_counts_once_ai_is_on(
    client, books, bedrock_on, django_capture_on_commit_callbacks
):
    """Off: typed in by hand. On: a doubted receipt is filled in, can be booked and counts."""
    bedrock_on.answer = {**AH_ANSWER, "document_kind": "other", "seen": "A test invoice."}
    account = books["company"].account
    r = add_photo(books, django_capture_on_commit_callbacks)
    assert r.total is None and services.scan_usage(account).used == 0
    ai_access.switch_on(account, None)
    with django_capture_on_commit_callbacks(execute=True):
        services.read_again(r, books["alice"])
    r.refresh_from_db()
    assert r.read_note.startswith(reader.DOUBT) and str(r.total) == "48.40"
    assert services.scan_usage(account).used == 1
    login(client, books["alice"], books["company"])
    page = client.get(reverse("receipts:review", args=[r.pk]))
    amounts = page.context["formset"]
    assert reader.DOUBT in page.content.decode() and len(amounts.initial) == 2
    inbox = client.get(INBOX).content.decode()
    assert "AI scans this month" in inbox and "To review" in inbox
    assert len(services.book(r, books["alice"])) == 2
