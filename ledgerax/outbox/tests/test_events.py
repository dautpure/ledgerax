"""Delivery reports: through the AWS function, in any order, and only for the right account."""

import importlib.util
import json
import sys
import time
import uuid
from pathlib import Path

import pytest
from django.conf import settings
from django.urls import reverse

from ledgerax.outbox import events
from ledgerax.outbox.models import SentMail
from ledgerax.receipts.webhook import sign

S = SentMail.Status
PATH = Path(settings.BASE_DIR) / "infra/ledgerax_infra/mail_receiver/receiver.py"


@pytest.fixture
def row(books):
    from ledgerax.quotes.models import Quote

    company = books["company"]
    quote = Quote.objects.create(
        account=company.account, company=company, contact=books["customer"], title="Site"
    )
    return SentMail.objects.create(
        account=company.account,
        company=company,
        kind=SentMail.Kind.QUOTE,
        quote=quote,
        to="kim@klant.example",
        reply_to="info@acme.example",
        subject="s",
        body="b",
        status=S.SENT,
        provider_id="ses-1",
        key=uuid.uuid4(),
    )


def report(row, kind, message_id="ses-1", **details):
    return {
        "eventType": kind,
        "mail": {
            "messageId": message_id,
            "tags": {"account": [str(row.account_id)], "mail": [str(row.pk)]},
        },
        **details,
    }


def bounce(row, kind="Permanent", subtype="NoEmail", **kw):
    who = [{"emailAddress": row.to}]
    details = {"bounceType": kind, "bounceSubType": subtype, "bouncedRecipients": who}
    return report(row, "Bounce", bounce=details, **kw)


def after(row, *reports):
    for r in reports:
        assert events.handle(r)
    row.refresh_from_db()
    return row


def test_delivered(row):
    row = after(row, report(row, "Delivery"))
    assert row.status == S.DELIVERED and row.delivered_at and not row.has_problem


def test_a_wrong_address_is_explained(row):
    row = after(row, bounce(row))
    assert row.status == S.FAILED and row.has_problem
    assert "kim@klant.example" in row.problem and "doesn't exist" in row.problem


def test_a_bounce_wins_in_any_order(row):
    assert after(row, report(row, "Delivery"), bounce(row)).status == S.FAILED
    assert after(row, report(row, "Delivery")).status == S.FAILED


def test_out_of_office_is_not_a_failure(row):
    away = bounce(row, "Transient", "AutoReply")
    assert after(row, away).status == S.SENT
    late = bounce(row, "Transient", "General")
    assert after(row, report(row, "Delivery"), late).status == S.DELIVERED


def test_delay_then_delivery(row):
    row = after(row, report(row, "DeliveryDelay"))
    assert row.status == S.SENT and "delayed" in row.problem and not row.has_problem
    row = after(row, report(row, "Delivery"))
    assert row.status == S.DELIVERED and row.problem == ""


def test_spam_complaint(row):
    row = after(row, report(row, "Delivery"), report(row, "Complaint"))
    assert row.status == S.SPAM and row.has_problem


def test_a_report_settles_a_lost_answer(row):
    SentMail.objects.filter(pk=row.pk).update(status=S.FAILED, provider_id="", problem="unknown")
    row = after(row, report(row, "Delivery"))
    assert (row.status, row.problem, row.provider_id) == (S.DELIVERED, "", "ses-1")


def test_reports_about_other_mail_change_nothing(row, books):
    assert not events.handle(report(row, "Delivery", message_id="other"))
    wrong_account = report(row, "Delivery")
    wrong_account["mail"]["tags"]["account"] = [str(books["beta"].pk)]
    assert not events.handle(wrong_account)
    for odd in ({}, {"mail": {"tags": {"account": ["x"], "mail": []}}}, {"mail": {"tags": None}}):
        assert not events.handle(odd)
    row.refresh_from_db()
    assert row.status == S.SENT


# --- the web address


def post(client, body, sender=events.SENDER, secret=None):
    now = str(int(time.time()))
    secret = secret or settings.LEDGERAX_INBOUND_EMAIL_SECRET
    return client.generic(
        "POST",
        reverse("mail_events"),
        body,
        headers={
            "X-Ledgerax-Recipients": sender,
            "X-Ledgerax-Timestamp": now,
            "X-Ledgerax-Signature": sign(secret, now, sender, body),
        },
    )


def test_only_signed_reports_are_taken(client, row, settings):
    body = json.dumps(report(row, "Delivery")).encode()
    assert post(client, body, secret="wrong").status_code == 403
    # A signature made for an incoming mail is no good here.
    assert post(client, body, sender="receipts+x@in.ledgerax.test").status_code == 403
    assert post(client, b"[1]").json() == {"handled": False}
    assert post(client, b"no json").json() == {"handled": False}
    assert post(client, b"x" * (events.MAX_BYTES + 1)).status_code == 413
    assert post(client, body).json() == {"handled": True}
    settings.LEDGERAX_INBOUND_EMAIL_SECRET = ""
    assert client.post(reverse("mail_events")).status_code == 404


@pytest.fixture
def forwarder(monkeypatch):
    """The Lambda code, with the secret replaced."""
    spec = importlib.util.spec_from_file_location("mail_receiver", PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setenv("EVENTS_URL", "https://app.test/outbound/events/")
    monkeypatch.setattr(
        module, "secret", lambda *, fresh=False: settings.LEDGERAX_INBOUND_EMAIL_SECRET
    )
    return module


def test_the_app_accepts_what_the_function_forwards(client, row, forwarder, monkeypatch, capsys):
    assert forwarder.EVENTS_SENDER == events.SENDER

    def to_app(url, headers, body):
        headers = dict(headers)
        content_type = headers.pop("Content-Type")
        answer = client.generic(
            "POST", reverse("mail_events"), body, content_type=content_type, headers=headers
        )
        return answer.status_code, answer.content

    monkeypatch.setattr(forwarder, "post", to_app)
    forwarder.events_handler({"Records": [{"body": json.dumps(bounce(row))}]}, None)
    row.refresh_from_db()
    assert row.status == S.FAILED
    assert "@" not in capsys.readouterr().out  # logs hold no addresses


def test_a_report_the_app_did_not_take_is_tried_again(row, forwarder, monkeypatch):
    monkeypatch.setattr(forwarder, "post", lambda *a: (302, b""))
    with pytest.raises(forwarder.NotTakenError):
        forwarder.events_handler({"Records": [{"body": json.dumps(bounce(row))}]}, None)
    # The test message SES sends at set-up is no report.
    forwarder.events_handler({"Records": [{"body": "Successfully validated SNS topic"}]}, None)


# --- what may be deployed


def test_staging_never_mails_customers_and_production_always_does():
    path = Path(settings.BASE_DIR) / "infra/ledgerax_infra/config.py"
    spec = importlib.util.spec_from_file_location("infra_config", path)
    assert spec is not None and spec.loader is not None
    config = importlib.util.module_from_spec(spec)
    sys.modules["infra_config"] = config  # dataclasses look their module up
    spec.loader.exec_module(config)
    raw = json.loads((Path(settings.BASE_DIR) / "infra/cdk.json").read_text())
    raw = raw["context"]["ledgerax"]
    envs = config.load(raw).environments
    assert envs["staging"].mail_redirect_to and envs["prod"].sending_domain is None
    redirect = raw["environments"]["staging"].pop("mail_redirect_to")
    with pytest.raises(ValueError, match="mail_redirect_to"):
        config.load(raw)
    raw["environments"]["staging"]["mail_redirect_to"] = redirect
    raw["environments"]["prod"]["mail_redirect_to"] = redirect
    with pytest.raises(ValueError, match="staging only"):
        config.load(raw)
