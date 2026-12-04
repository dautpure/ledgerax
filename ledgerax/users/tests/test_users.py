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
