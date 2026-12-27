"""Staging settings: production-like, demo tools allowed."""

from .deployed import *

LEDGERAX_ENV = "staging"
LEDGERAX_DEMO_TOOLS_ENABLED = env.bool("LEDGERAX_DEMO_TOOLS_ENABLED", default=True)
#: Staging never mails customers: everything goes to the platform owner.
LEDGERAX_EMAIL_REDIRECT_TO = env("LEDGERAX_EMAIL_REDIRECT_TO", default="info@forcelocker.com")
#: A placeholder until a real domain is connected; mail to ".test" goes nowhere.
LEDGERAX_INBOUND_EMAIL_DOMAIN = env("LEDGERAX_INBOUND_EMAIL_DOMAIN", default="in.ledgerax.test")
