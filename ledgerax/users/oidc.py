"""Amazon Cognito sign-in through OpenID Connect.

MFA is enforced by the Cognito user pool (see ``infra``), so the app trusts a
successful Cognito login as a strong authentication.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

from django.conf import settings
from django.http import HttpRequest
from mozilla_django_oidc.auth import OIDCAuthenticationBackend

from ledgerax.users.models import User


class CognitoOIDCBackend(OIDCAuthenticationBackend):
    """Map Cognito identities to :class:`~ledgerax.users.models.User` rows.

    Users are matched by Cognito ``sub`` first, then by verified e-mail.
    New users are not auto-provisioned: someone must invite them (create the
    user and an account link) first, so a Cognito sign-up alone grants
    nothing.
    """

    def filter_users_by_claims(self, claims: dict[str, Any]) -> Any:
        """Find the user matching the Cognito claims.

        Args:
            claims: Claims from the Cognito userInfo endpoint.

        Returns:
            A queryset with zero or one user.
        """
        sub = claims.get("sub")
        users = User.objects.filter(cognito_sub=sub) if sub else User.objects.none()
        if users.exists():
            return users
        email = (claims.get("email") or "").lower()
        if not email or str(claims.get("email_verified")).lower() != "true":
            return User.objects.none()
        return User.objects.filter(email=email)

    def create_user(self, claims: dict[str, Any]) -> None:
        """Refuse to create users on first sign-in (invite-only).

        Args:
            claims: Claims from Cognito (unused).

        Returns:
            None, which makes the login fail.
        """
        return None

    def update_user(self, user: User, claims: dict[str, Any]) -> User:
        """Store the Cognito ``sub`` on first sign-in and refresh names.

        Args:
            user: The matched user.
            claims: Claims from Cognito.

        Returns:
            The updated user.
        """
        user.cognito_sub = claims.get("sub") or user.cognito_sub
        user.first_name = claims.get("given_name", user.first_name)
        user.last_name = claims.get("family_name", user.last_name)
        user.save(update_fields=["cognito_sub", "first_name", "last_name"])
        return user


def cognito_logout_url(request: HttpRequest) -> str:
    """Build the Cognito hosted-UI logout URL so the Cognito session ends too.

    Args:
        request: The current request, used to build the return URL.

    Returns:
        The absolute Cognito logout URL.
    """
    query = urlencode(
        {
            "client_id": settings.OIDC_RP_CLIENT_ID,
            "logout_uri": request.build_absolute_uri("/"),
        }
    )
    return f"{settings.COGNITO_DOMAIN}/logout?{query}"
