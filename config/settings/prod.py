"""Production settings. Demo-data tools are hard-disabled here."""

from .deployed import *

LEDGERAX_ENV = "prod"
#: Never configurable in production.
LEDGERAX_DEMO_TOOLS_ENABLED = False
#: Platform "log in as" is off in production unless explicitly switched on.
LEDGERAX_PLATFORM_LOGIN_AS = env.bool("LEDGERAX_PLATFORM_LOGIN_AS", default=False)
#: Self sign-up stays closed in production until go-live.
LEDGERAX_SIGNUP_ENABLED = env.bool("LEDGERAX_SIGNUP_ENABLED", default=False)
