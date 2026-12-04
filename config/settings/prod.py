"""Production settings. Demo-data tools are hard-disabled here."""

from .deployed import *

LEDGERAX_ENV = "prod"
#: Never configurable in production.
LEDGERAX_DEMO_TOOLS_ENABLED = False
