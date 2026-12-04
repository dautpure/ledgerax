"""App config for user identities."""

from django.apps import AppConfig


class UsersConfig(AppConfig):
    """Login identities (one per person, shared across accounts)."""

    name = "ledgerax.users"
    label = "users"
