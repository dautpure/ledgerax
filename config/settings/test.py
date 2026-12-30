"""Settings for the test suite (pytest)."""

from .base import *

LEDGERAX_ENV = "test"
DEBUG = False
LEDGERAX_DEMO_TOOLS_ENABLED = True
LEDGERAX_DEMO_IN_BACKGROUND = False
LEDGERAX_RECEIPTS_IN_BACKGROUND = False
LEDGERAX_RECEIPT_AI = "off"
LEDGERAX_INBOUND_EMAIL_DOMAIN = "in.ledgerax.test"
LEDGERAX_INBOUND_EMAIL_SECRET = "test-inbound-secret"  # noqa: S105 - tests only
LEDGERAX_ADDRESS_LOOKUP = "off"
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
STORAGES["staticfiles"]["BACKEND"] = "django.contrib.staticfiles.storage.StaticFilesStorage"
DATABASES["default"]["CONN_MAX_AGE"] = 0
LEDGERAX_PLATFORM_LOGIN_AS = True
LEDGERAX_EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
LEDGERAX_CUSTOMER_EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
LEDGERAX_EMAIL_REDIRECT_TO = ""
STORAGES["attachments"] = {"BACKEND": "django.core.files.storage.InMemoryStorage"}
