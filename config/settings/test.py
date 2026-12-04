"""Settings for the test suite (pytest)."""

from .base import *

LEDGERAX_ENV = "test"
DEBUG = False
LEDGERAX_DEMO_TOOLS_ENABLED = True
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
STORAGES["staticfiles"]["BACKEND"] = "django.contrib.staticfiles.storage.StaticFilesStorage"
DATABASES["default"]["CONN_MAX_AGE"] = 0
