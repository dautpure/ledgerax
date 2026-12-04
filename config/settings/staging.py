"""Staging settings: production-like, demo tools allowed."""

from .deployed import *

LEDGERAX_ENV = "staging"
LEDGERAX_DEMO_TOOLS_ENABLED = env.bool("LEDGERAX_DEMO_TOOLS_ENABLED", default=True)
