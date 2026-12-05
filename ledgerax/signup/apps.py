"""App configuration for self sign-up."""

from django.apps import AppConfig


class SignupConfig(AppConfig):
    """Self sign-up and join requests."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "ledgerax.signup"
    verbose_name = "Sign-ups"
