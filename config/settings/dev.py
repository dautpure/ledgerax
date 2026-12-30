"""Local development settings."""

from .base import *

DEBUG = env.bool("DJANGO_DEBUG", default=True)
LEDGERAX_DEMO_TOOLS_ENABLED = env.bool("LEDGERAX_DEMO_TOOLS_ENABLED", default=True)
STORAGES["staticfiles"]["BACKEND"] = "django.contrib.staticfiles.storage.StaticFilesStorage"
#: A placeholder until a real domain is connected; mail to ".test" goes nowhere.
LEDGERAX_INBOUND_EMAIL_DOMAIN = env("LEDGERAX_INBOUND_EMAIL_DOMAIN", default="in.ledgerax.test")
#: Customer mail is printed in the console; nothing leaves this computer.
LEDGERAX_CUSTOMER_EMAIL_BACKEND = env(
    "LEDGERAX_CUSTOMER_EMAIL_BACKEND", default="django.core.mail.backends.console.EmailBackend"
)
