"""User model and Cognito mapping."""

from ledgerax.users.models import User
from ledgerax.users.oidc import CognitoOIDCBackend


def test_create_user_normalises_email(db):
    u = User.objects.create_user("Jan@Example.COM", "x" * 14)
    assert u.email == "jan@example.com" and u.username == u.email
    assert u.initials == "J"
    u.first_name, u.last_name = "Jan", "de Vries"
    assert u.initials == "JD" and u.display_name == "Jan de Vries"


def test_cognito_matches_by_sub_then_verified_email(db):
    u = User.objects.create_user("jan@example.com")
    backend = CognitoOIDCBackend.__new__(CognitoOIDCBackend)
    assert list(
        backend.filter_users_by_claims(
            {"sub": "s1", "email": "jan@example.com", "email_verified": "true"}
        )
    ) == [u]
    assert not backend.filter_users_by_claims(
        {"sub": "s1", "email": "jan@example.com", "email_verified": "false"}
    ).exists()
    backend.update_user(u, {"sub": "s1", "given_name": "Jan"})
    assert list(backend.filter_users_by_claims({"sub": "s1"})) == [u]
    assert backend.create_user({"sub": "new"}) is None  # type: ignore[func-returns-value]


def test_login_ignores_email_case(client, db):
    User.objects.create_user("jan@example.com", "correct horse battery")
    assert client.login(username="Jan@Example.com", password="correct horse battery")


def test_ensure_admin_creates_then_resets(db, monkeypatch):
    import pytest
    from django.core.management import CommandError, call_command

    monkeypatch.setenv("ADMIN_PASSWORD", "first-password-123")
    call_command("ensure_admin", "--email", "Admin@Example.com")
    u = User.objects.get(email="admin@example.com")
    assert u.is_superuser and u.check_password("first-password-123")
    monkeypatch.setenv("ADMIN_PASSWORD", "second-password-456")
    call_command("ensure_admin", "--email", "admin@example.com")
    u.refresh_from_db()
    assert u.check_password("second-password-456")
    monkeypatch.setenv("ADMIN_PASSWORD", "short")
    with pytest.raises(CommandError):
        call_command("ensure_admin", "--email", "admin@example.com")


def test_login_page_only_claims_encryption_over_https(client, db):
    assert "Encrypted connection" not in client.get("/login/").content.decode()
    assert "Encrypted connection" in client.get("/login/", secure=True).content.decode()
