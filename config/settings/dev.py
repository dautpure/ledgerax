"""Local development settings."""

from .base import *

DEBUG = env.bool("DJANGO_DEBUG", default=True)
LEDGERAX_DEMO_TOOLS_ENABLED = env.bool("LEDGERAX_DEMO_TOOLS_ENABLED", default=True)
STORAGES["staticfiles"]["BACKEND"] = "django.contrib.staticfiles.storage.StaticFilesStorage"
