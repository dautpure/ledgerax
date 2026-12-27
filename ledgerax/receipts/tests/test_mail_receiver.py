"""The AWS mail receiver (infra/) against the app's own inbound address."""

import importlib.util
import json
from pathlib import Path

import pytest
from django.conf import settings
from django.urls import reverse

from ledgerax.receipts import inbound
from ledgerax.receipts.models import InboundEmail
from ledgerax.receipts.sample_mail import sample_mail

PATH = Path(settings.BASE_DIR) / "infra/ledgerax_infra/mail_receiver/receiver.py"


@pytest.fixture
def receiver(monkeypatch):
    """The Lambda code, with S3, the secret and the network replaced."""
    spec = importlib.util.spec_from_file_location("mail_receiver", PATH)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setenv("INBOUND_URL", "https://app.test/inbound/email/")
    monkeypatch.setattr(module, "read_mail", lambda bucket, key: b"raw mail")
    monkeypatch.setattr(
        module, "secret", lambda *, fresh=False: settings.LEDGERAX_INBOUND_EMAIL_SECRET
    )
    return module


def notice(recipients=("receipts+x@in.ledgerax.test",), spam="PASS", virus="PASS", **kw):
    return {
        "notificationType": "Received",
        "mail": {"messageId": "m1"},
        "receipt": {
            "recipients": list(recipients),
            "spamVerdict": {"status": spam},
            "virusVerdict": {"status": virus},
            "action": {"type": "S3", "bucketName": "b", "objectKey": "mail/m1"},
        },
        **kw,
    }


def test_the_app_accepts_what_the_receiver_sends(client, two_tenants, receiver, monkeypatch):
    address = inbound.address_for(two_tenants["acme_ops"])
    to = inbound.full_address(address)
    raw = sample_mail("a@b.test", to)
    monkeypatch.setattr(receiver, "read_mail", lambda bucket, key: raw)

    def post(url, headers, body):
        headers = dict(headers)
        content_type = headers.pop("Content-Type")
        answer = client.generic(
            "POST", reverse("inbound_email"), body, content_type=content_type, headers=headers
        )
        return answer.status_code, answer.content

    monkeypatch.setattr(receiver, "post", post)
    event = {"Records": [{"body": json.dumps(notice([to]))}]}
    receiver.handler(event, None)
    receiver.handler(event, None)  # SQS may offer a mail twice
    assert InboundEmail.objects.filter(company=two_tenants["acme_ops"]).count() == 1


@pytest.mark.parametrize(
    ("status", "answer"),
    [
        (0, b""),
        (302, b""),
        (500, b""),
        (503, b""),
        (200, b"<html>Wake staging</html>"),  # some other page, not the app
        (200, b'{"status": "ok"}'),
    ],
)
def test_a_mail_the_app_did_not_take_is_tried_again(receiver, monkeypatch, status, answer):
    monkeypatch.setattr(receiver, "post", lambda *a: (status, answer))
    with pytest.raises(receiver.NotTakenError):
        receiver.deliver(notice())


def test_a_changed_secret_is_read_again(receiver, monkeypatch):
    seen = []

    def secret(*, fresh=False):
        seen.append(fresh)
        return "s"

    monkeypatch.setattr(receiver, "secret", secret)
    answers = iter([(403, b""), (200, b'{"companies": 1}')])
    monkeypatch.setattr(receiver, "post", lambda *a: next(answers))
    assert receiver.deliver(notice()) == "taken"
    assert seen == [False, True]


@pytest.mark.parametrize(
    ("message", "result"),
    [
        (notice(spam="FAIL"), "refused"),
        (notice(virus="FAIL"), "refused"),
        (notice(recipients=()), "ignored"),
        (notice(notificationType="AmazonSnsSubscriptionSucceeded"), "ignored"),
        ({"Service": "Amazon SES", "Event": "test"}, "ignored"),
    ],
)
def test_spam_viruses_and_other_messages_never_reach_the_app(
    receiver, monkeypatch, message, result
):
    monkeypatch.setattr(receiver, "post", lambda *a: pytest.fail("posted"))
    assert receiver.deliver(message) == result


def test_logs_hold_no_addresses(receiver, monkeypatch, capsys):
    monkeypatch.setattr(receiver, "post", lambda *a: (500, b""))
    with pytest.raises(receiver.NotTakenError):
        receiver.handler({"Records": [{"body": json.dumps(notice())}]}, None)
    assert "@" not in capsys.readouterr().out


def test_redirects_are_not_followed(receiver, live_server):
    status, _ = receiver.post(f"{live_server.url}/", {}, b"x")  # "/" sends people to sign in
    assert status in {302, 403}
    assert receiver.post("http://127.0.0.1:9/", {}, b"x") == (0, b"")
