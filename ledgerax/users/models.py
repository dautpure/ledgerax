"""User model: a person who can sign in.

A user is global. Which accounts and companies they can see is decided by
:class:`ledgerax.tenancy.models.AccountUser` and
:class:`ledgerax.tenancy.models.Membership`, not by the user row itself.
"""

from __future__ import annotations

from typing import Any, ClassVar

from django.contrib.auth.models import AbstractUser, UserManager
from django.db import models


class LedgeraxUserManager(UserManager["User"]):
    """Manager that uses the e-mail address as the username."""

    def _create_user_by_email(self, email: str, password: str | None, **extra: Any) -> User:
        """Create and save a user whose username is their e-mail.

        Args:
            email: The user's e-mail address; normalised and used as username.
            password: Raw password, or None for an unusable password (SSO).
            **extra: Other model fields.

        Returns:
            The saved user.
        """
        email = self.normalize_email(email).lower()
        user = self.model(email=email, username=email, **extra)
        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()
        user.save(using=self._db)
        return user

    def get_by_natural_key(self, username: str | None) -> User:
        """Find a user by e-mail address, ignoring letter case.

        Args:
            username: The e-mail address typed at sign-in.

        Returns:
            The matching user.
        """
        return self.get(email__iexact=(username or "").strip())

    def create_user(  # type: ignore[override]
        self, email: str, password: str | None = None, **extra: Any
    ) -> User:
        """Create a normal user.

        Args:
            email: E-mail address used to sign in.
            password: Raw password, or None when the user signs in via Cognito.
            **extra: Other model fields.

        Returns:
            The saved user.
        """
        extra.setdefault("is_staff", False)
        extra.setdefault("is_superuser", False)
        return self._create_user_by_email(email, password, **extra)

    def create_superuser(  # type: ignore[override]
        self, email: str, password: str | None = None, **extra: Any
    ) -> User:
        """Create a platform administrator with access to the admin console.

        Args:
            email: E-mail address used to sign in.
            password: Raw password.
            **extra: Other model fields.

        Returns:
            The saved superuser.
        """
        extra["is_staff"] = True
        extra["is_superuser"] = True
        return self._create_user_by_email(email, password, **extra)


class User(AbstractUser):
    """A person who signs in to Ledgerax with their e-mail address.

    Attributes:
        email: Unique sign-in address.
        cognito_sub: The Amazon Cognito subject id once the user has signed in
            through Cognito; links the identity to this row.
        is_demo: True for users created by the demo-data generator. Only these
            users are removed by ``purge_demo``.
    """

    email = models.EmailField(unique=True)
    cognito_sub = models.CharField(max_length=64, unique=True, null=True, blank=True)
    is_demo = models.BooleanField(default=False, db_index=True)

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS: ClassVar[list[str]] = []

    objects: ClassVar[LedgeraxUserManager] = LedgeraxUserManager()  # type: ignore[assignment]

    class Meta:
        ordering = ["email"]

    def __str__(self) -> str:
        """Return the e-mail address."""
        return self.email

    @property
    def display_name(self) -> str:
        """Full name if set, otherwise the e-mail address."""
        return self.get_full_name() or self.email

    @property
    def initials(self) -> str:
        """One or two letters for the avatar in the top bar."""
        if self.first_name or self.last_name:
            return f"{self.first_name[:1]}{self.last_name[:1]}".upper()
        return self.email[:1].upper()
