"""Sign-in, sign-out and accept-invitation routes."""

from django.contrib.auth.views import PasswordResetConfirmView
from django.urls import path, reverse_lazy

from ledgerax.users import views
from ledgerax.users.forms import StyledSetPasswordForm

urlpatterns = [
    path(
        "accept-invite/<uidb64>/<token>/",
        PasswordResetConfirmView.as_view(
            template_name="users/set_password.html",
            form_class=StyledSetPasswordForm,
            success_url=reverse_lazy("login"),
        ),
        name="accept_invite",
    ),
    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
]
