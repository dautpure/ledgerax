"""Health check, audit log, migrations lock and UI helpers."""

import pytest
from django.core.management import call_command

from ledgerax.core.models import AuditEvent
from ledgerax.core.rls import RlsContext, get_context, tenant_context
from ledgerax.web.templatetags.ui import eur, icon


def test_healthz(client, settings):
    settings.LEDGERAX_VERSION = "abc123"
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "version": "abc123", "env": "test", "database": "ok"}


def test_tenant_context_restores_previous():
    before = get_context()
    with tenant_context(5, 7):
        assert get_context() == RlsContext(5, 7, False)
    assert get_context() == before


def test_middleware_restores_context(client, two_tenants):
    client.force_login(two_tenants["alice"])
    client.get("/")
    assert get_context() == RlsContext(bypass=True)


def test_company_changes_are_audited(two_tenants):
    t = two_tenants
    t["acme_ops"].name = "Acme Operations B.V."
    t["acme_ops"].save()
    ev = AuditEvent.objects.filter(action="update", object_type="tenancy.company").latest(
        "created_at"
    )
    assert ev.account_id == t["acme"].pk
    assert ev.changes["name"] == "Acme Operations B.V."


def test_login_is_audited(client, two_tenants):
    from ledgerax.users.models import User

    User.objects.filter(pk=two_tenants["bob"].pk).update(password="")
    two_tenants["bob"].set_password("correct horse battery")
    two_tenants["bob"].save()
    assert client.login(username="bob@example.com", password="correct horse battery")
    assert not client.login(username="bob@example.com", password="wrong")
    assert AuditEvent.objects.filter(action="login", actor=two_tenants["bob"]).exists()
    assert AuditEvent.objects.filter(action="login_failed").exists()


def test_login_page_and_form(client, two_tenants):
    assert "Sign in to Ledgerax" in client.get("/login/").content.decode()
    two_tenants["bob"].set_password("correct horse battery")
    two_tenants["bob"].save()
    resp = client.post(
        "/login/", {"username": "bob@example.com", "password": "correct horse battery"}
    )
    assert resp.status_code == 302
    resp = client.post("/logout/")
    assert resp.status_code == 302


def test_migrate_locked_is_idempotent(capsys):
    call_command("migrate_locked")
    assert "Waiting for migration lock" in capsys.readouterr().out


def test_ensure_app_role_requires_password():
    from django.core.management import CommandError

    from ledgerax.core.management.commands.migrate_locked import ensure_app_role

    with pytest.raises(CommandError):
        ensure_app_role("ledgerax_app_test", "")


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0, "€ 0,00"),
        ("1250", "€ 1.250,00"),
        ("-12.5", "€ -12,50"),
        ("1234567.891", "€ 1.234.567,89"),
        ("x", ""),
    ],
)
def test_eur(value, expected):
    assert eur(value) == expected


def test_icon():
    assert "<svg" in icon("home")
    assert icon("nope") == ""


def test_healthz_ignores_host_header(client):
    resp = client.get("/healthz", HTTP_HOST="10.0.3.17:8000")
    assert resp.status_code == 200


def test_other_urls_still_validate_host(client):
    assert client.get("/login/", HTTP_HOST="evil.example").status_code == 400


def test_aws_database_settings(monkeypatch):
    """On AWS, DB_HOST/DB_USER/DB_PASSWORD (from ECS + Secrets Manager) configure the DB."""
    import runpy

    monkeypatch.setenv("DB_HOST", "db.internal")
    monkeypatch.setenv("DB_NAME", "ledgerax")
    monkeypatch.setenv("DB_USER", "ledgerax_app")
    monkeypatch.setenv("DB_PASSWORD", "pw")
    db = runpy.run_path("config/settings/base.py")["DATABASES"]["default"]
    assert (db["HOST"], db["USER"], db["NAME"]) == ("db.internal", "ledgerax_app", "ledgerax")
    assert db["OPTIONS"]["sslmode"] == "require"


def test_mail_redirect_readdresses_every_message(settings, mailoutbox):
    from django.core.mail import EmailMessage

    from ledgerax.core.mail import RedirectingEmailBackend

    settings.LEDGERAX_EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    settings.LEDGERAX_EMAIL_REDIRECT_TO = "info@forcelocker.com"
    msg = EmailMessage("Invoice 1", "Body", to=["klant@example.com"], cc=["x@example.com"])
    assert RedirectingEmailBackend().send_messages([msg]) == 1
    sent = mailoutbox[-1]
    assert sent.to == ["info@forcelocker.com"] and sent.cc == []
    assert sent.subject == "[to klant@example.com, x@example.com] Invoice 1"
    assert sent.extra_headers["X-Ledgerax-Original-To"] == "klant@example.com, x@example.com"


def test_staging_redirects_mail_to_platform_owner():
    import importlib

    import config.settings.staging as staging

    importlib.reload(staging)
    assert staging.LEDGERAX_EMAIL_REDIRECT_TO == "info@forcelocker.com"


def test_django_system_checks_pass():
    from django.core.management import call_command

    call_command("check", fail_level="ERROR")


def test_activity_signal_only_for_signed_in_users(client, settings, two_tenants, caplog):
    settings.LEDGERAX_ACTIVITY_SIGNAL = True
    with caplog.at_level("INFO", logger="ledgerax.activity"):
        client.get("/login/")
        assert "LEDGERAX_ACTIVITY" not in caplog.text
        client.force_login(two_tenants["alice"])
        client.get("/")
        client.get("/")  # throttled: one line a minute per process
    assert caplog.text.count("LEDGERAX_ACTIVITY") == 1


def test_activity_signal_off_by_default(client, two_tenants, caplog):
    client.force_login(two_tenants["alice"])
    with caplog.at_level("INFO", logger="ledgerax.activity"):
        client.get("/")
    assert "LEDGERAX_ACTIVITY" not in caplog.text


def test_sleep_staging_button_only_when_configured(client, settings, two_tenants):
    client.force_login(two_tenants["alice"])
    assert "Sleep staging" not in client.get("/").content.decode()
    settings.LEDGERAX_STAGING_POWER_URL = "https://abc.lambda-url.eu-central-1.on.aws"
    html = client.get("/").content.decode()
    assert "Sleep staging" in html
    assert 'action="https://abc.lambda-url.eu-central-1.on.aws/sleep"' in html


def test_production_never_has_a_sleep_button(monkeypatch):
    import importlib

    import config.settings.prod as prod

    monkeypatch.setenv("LEDGERAX_STAGING_POWER_URL", "https://abc.lambda-url.eu-central-1.on.aws")
    monkeypatch.setenv("LEDGERAX_ACTIVITY_SIGNAL", "true")
    importlib.reload(prod)
    assert prod.LEDGERAX_STAGING_POWER_URL == ""
    assert prod.LEDGERAX_ACTIVITY_SIGNAL is False


def test_sleep_staging_button_in_platform_console(client, settings, db):
    from ledgerax.users.models import User

    admin = User.objects.create_superuser("info@forcelocker.com", "platform-pass-123")
    client.force_login(admin)
    settings.LEDGERAX_STAGING_POWER_URL = "https://abc.lambda-url.eu-central-1.on.aws"
    assert "Sleep staging" in client.get("/platform/").content.decode()


def test_proxy_ssl_header_configurable_for_staging_domain(monkeypatch):
    """Staging behind CloudFront trusts CloudFront's own HTTPS header."""
    import importlib

    import config.settings.deployed as deployed

    monkeypatch.setenv("DJANGO_SECURE_PROXY_SSL_HEADER", "HTTP_X_LEDGERAX_PROTO")
    importlib.reload(deployed)
    assert deployed.SECURE_PROXY_SSL_HEADER == ("HTTP_X_LEDGERAX_PROTO", "https")
    monkeypatch.delenv("DJANGO_SECURE_PROXY_SSL_HEADER")
    importlib.reload(deployed)
    assert deployed.SECURE_PROXY_SSL_HEADER == ("HTTP_X_FORWARDED_PROTO", "https")
