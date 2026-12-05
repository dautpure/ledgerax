"""Sign-in and sign-out views.

With ``LEDGERAX_AUTH_MODE=cognito`` (staging and production) the sign-in page
sends the user to the Amazon Cognito hosted UI, where MFA is enforced. With
``local`` (development and tests) it shows an e-mail and password form.
"""

from __future__ import annotations

from django.conf import settings
from django.contrib.auth import logout
from django.contrib.auth.views import LoginView
from django.http import HttpRequest, HttpResponse, HttpResponseBase
from django.shortcuts import redirect
from django.views.decorators.http import require_POST

from ledgerax.tenancy import impersonation
from ledgerax.users.forms import EmailAuthenticationForm


def login_view(request: HttpRequest) -> HttpResponseBase:
    """Show the sign-in page, or hand over to Cognito.

    Args:
        request: The incoming request.

    Returns:
        The sign-in page, or a redirect to Cognito or the dashboard.
    """
    if request.user.is_authenticated:
        return redirect(settings.LOGIN_REDIRECT_URL)
    if settings.LEDGERAX_AUTH_MODE == "cognito":
        return redirect("oidc_authentication_init")
    return LoginView.as_view(
        template_name="users/login.html",
        authentication_form=EmailAuthenticationForm,
        redirect_authenticated_user=True,
    )(request)


@require_POST
def logout_view(request: HttpRequest) -> HttpResponse:
    """Sign the user out (and out of Cognito when it is used).

    A read-only "log in as" session is ended first, so the sign-out is
    recorded for the real person.

    Args:
        request: The incoming POST request.

    Returns:
        A redirect to the sign-in page or the Cognito logout URL.
    """
    impersonation.stop(request)
    if settings.LEDGERAX_AUTH_MODE == "cognito":
        from ledgerax.users.oidc import cognito_logout_url

        url = cognito_logout_url(request)
        logout(request)
        return redirect(url)
    logout(request)
    return redirect(settings.LOGOUT_REDIRECT_URL)
