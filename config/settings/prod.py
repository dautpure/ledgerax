"""Production settings. Demo-data tools are hard-disabled here."""

from .deployed import *

LEDGERAX_ENV = "prod"
#: Never configurable in production.
LEDGERAX_DEMO_TOOLS_ENABLED = False
#: Never in production: production is always on and has no Sleep button.
LEDGERAX_STAGING_POWER_URL = ""
LEDGERAX_ACTIVITY_SIGNAL = False
#: Platform "log in as" is off in production unless explicitly switched on.
LEDGERAX_PLATFORM_LOGIN_AS = env.bool("LEDGERAX_PLATFORM_LOGIN_AS", default=False)
#: Self sign-up stays closed in production until go-live.
LEDGERAX_SIGNUP_ENABLED = env.bool("LEDGERAX_SIGNUP_ENABLED", default=False)
