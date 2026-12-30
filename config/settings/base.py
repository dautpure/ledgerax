"""Settings shared by every environment.

Values that differ per environment come from environment variables (see
``.env.example``). Environment modules import ``*`` from here and override.
"""

from pathlib import Path
from typing import Any

import environ

BASE_DIR = Path(__file__).resolve().parent.parent.parent

env = environ.Env()
environ.Env.read_env(BASE_DIR / ".env", overwrite=False)

#: Name of the running environment: dev, test, staging or prod.
LEDGERAX_ENV = env("LEDGERAX_ENV", default="dev")
#: Git SHA of the deployed image, shown in the footer and /healthz.
LEDGERAX_VERSION = env("LEDGERAX_VERSION", default="local")

SECRET_KEY = env("DJANGO_SECRET_KEY", default="dev-insecure-change-me")
DEBUG = env.bool("DJANGO_DEBUG", default=False)
ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS", default=["localhost", "127.0.0.1"])
CSRF_TRUSTED_ORIGINS = env.list("DJANGO_CSRF_TRUSTED_ORIGINS", default=[])

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "whitenoise.runserver_nostatic",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "django.contrib.postgres",
    "django_htmx",
    "mozilla_django_oidc",
    "ledgerax.core",
    "ledgerax.users",
    "ledgerax.plans",
    "ledgerax.tenancy",
    "ledgerax.crm",
    "ledgerax.books",
    "ledgerax.catalog",
    "ledgerax.sales",
    "ledgerax.quotes",
    "ledgerax.recurring",
    "ledgerax.outbox",
    "ledgerax.timesheets",
    "ledgerax.purchases",
    "ledgerax.receipts",
    "ledgerax.bank",
    "ledgerax.corporate",
    "ledgerax.payroll",
    "ledgerax.compliance",
    "ledgerax.vatschemes",
    "ledgerax.processes",
    "ledgerax.assettax",
    "ledgerax.fixedassets",
    "ledgerax.mileage",
    "ledgerax.owner",
    "ledgerax.readiness",
    "ledgerax.reserves",
    "ledgerax.modules",
    "ledgerax.billing",
    "ledgerax.attachments",
    "ledgerax.demo",
    "ledgerax.signup",
    "ledgerax.web",
    "ledgerax.helpcenter",
]

MIDDLEWARE = [
    "ledgerax.core.middleware.HealthCheckMiddleware",
    "ledgerax.core.monitoring.RequestMonitorMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "ledgerax.core.middleware.ActivitySignalMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django_htmx.middleware.HtmxMiddleware",
    "ledgerax.tenancy.impersonation.ImpersonationMiddleware",
    "ledgerax.tenancy.middleware.TenantContextMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "ledgerax.core.context_processors.ledgerax",
                "ledgerax.helpcenter.context_processors.contextual_help",
            ],
        },
    },
]

if env("DB_HOST", default=""):
    # On AWS the host comes from CDK and the credentials from Secrets Manager
    # (injected by ECS as DB_USER / DB_PASSWORD).
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "HOST": env("DB_HOST"),
            "PORT": env("DB_PORT", default="5432"),
            "NAME": env("DB_NAME", default="ledgerax"),
            "USER": env("DB_USER"),
            "PASSWORD": env("DB_PASSWORD"),
            "OPTIONS": {"sslmode": env("DB_SSLMODE", default="require")},
        }
    }
else:
    DATABASES = {
        "default": env.db(
            "DATABASE_URL", default="postgres://ledgerax:ledgerax@localhost:5432/ledgerax"
        ),
    }
DATABASES["default"]["CONN_MAX_AGE"] = env.int("DB_CONN_MAX_AGE", default=60)
DATABASES["default"]["CONN_HEALTH_CHECKS"] = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

AUTH_USER_MODEL = "users.User"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 12},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# --- Authentication -------------------------------------------------------
#: "local" uses Django passwords (dev/test); "cognito" uses Amazon Cognito
#: (hosted UI, MFA enforced by the user pool) through OpenID Connect.
LEDGERAX_AUTH_MODE = env("LEDGERAX_AUTH_MODE", default="local")
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "web:dashboard"
LOGOUT_REDIRECT_URL = "login"

AUTHENTICATION_BACKENDS = ["django.contrib.auth.backends.ModelBackend"]
if LEDGERAX_AUTH_MODE == "cognito":
    AUTHENTICATION_BACKENDS.insert(0, "ledgerax.users.oidc.CognitoOIDCBackend")
    COGNITO_DOMAIN = env(
        "COGNITO_DOMAIN"
    )  # e.g. https://ledgerax-staging.auth.eu-central-1.amazoncognito.com
    COGNITO_ISSUER = env("COGNITO_ISSUER")  # https://cognito-idp.<region>.amazonaws.com/<pool id>
    OIDC_RP_CLIENT_ID = env("COGNITO_CLIENT_ID")
    OIDC_RP_CLIENT_SECRET = env("COGNITO_CLIENT_SECRET")
    OIDC_RP_SIGN_ALGO = "RS256"
    OIDC_RP_SCOPES = "openid email profile"
    OIDC_OP_AUTHORIZATION_ENDPOINT = f"{COGNITO_DOMAIN}/oauth2/authorize"
    OIDC_OP_TOKEN_ENDPOINT = f"{COGNITO_DOMAIN}/oauth2/token"
    OIDC_OP_USER_ENDPOINT = f"{COGNITO_DOMAIN}/oauth2/userInfo"
    OIDC_OP_JWKS_ENDPOINT = f"{COGNITO_ISSUER}/.well-known/jwks.json"
    OIDC_OP_LOGOUT_URL_METHOD = "ledgerax.users.oidc.cognito_logout_url"
    LOGIN_URL = "oidc_authentication_init"

# --- Platform administration ---------------------------------------------
#: URL prefix of the platform admin area (the Django admin console). Only
#: platform admins (``is_staff``) can sign in there; they never see customer
#: screens except during a read-only "log in as" session.
PLATFORM_URL = "platform/"
#: When True, platform admins may "log in as" any customer user, read-only,
#: for support. Switch off at go-live with LEDGERAX_PLATFORM_LOGIN_AS=false.
LEDGERAX_PLATFORM_LOGIN_AS = env.bool("LEDGERAX_PLATFORM_LOGIN_AS", default=True)

# --- E-mail ---------------------------------------------------------------
#: The backend that really sends mail. Console (log output) until Amazon SES
#: is set up; every message goes through the redirecting wrapper below.
LEDGERAX_EMAIL_BACKEND = env(
    "LEDGERAX_EMAIL_BACKEND", default="django.core.mail.backends.console.EmailBackend"
)
#: The backend for mail to our users' customers (invoices, quotes, reminders):
#: "ledgerax.core.ses.SesEmailBackend" on AWS. Empty means that sending is not
#: connected: the app then hides "Send by e-mail" and refuses to send.
LEDGERAX_CUSTOMER_EMAIL_BACKEND = env("LEDGERAX_CUSTOMER_EMAIL_BACKEND", default="")
MAILERS = {
    "default": {"BACKEND": "ledgerax.core.mail.RedirectingEmailBackend"},
    "customers": {"BACKEND": "ledgerax.core.mail.CustomerEmailBackend"},
}
#: The address customer mail comes from; the sender's company name is put in front.
LEDGERAX_CUSTOMER_EMAIL_FROM = env("LEDGERAX_CUSTOMER_EMAIL_FROM", default="mail@ledgerax.test")
#: Amazon SES region and configuration set (which reports deliveries and bounces).
LEDGERAX_SES_REGION = env("LEDGERAX_SES_REGION", default="eu-central-1")
LEDGERAX_SES_CONFIGURATION_SET = env("LEDGERAX_SES_CONFIGURATION_SET", default="")
#: Most customer mails one account can send in 24 hours, against misuse.
LEDGERAX_CUSTOMER_EMAILS_PER_DAY = env.int("LEDGERAX_CUSTOMER_EMAILS_PER_DAY", default=200)
#: When set, every outgoing message goes to this address instead of its real
#: recipients (staging). The original recipients are named in the subject.
LEDGERAX_EMAIL_REDIRECT_TO = env("LEDGERAX_EMAIL_REDIRECT_TO", default="")
#: Self sign-up at /signup/. Off in production until go-live (see prod.py).
LEDGERAX_SIGNUP_ENABLED = env.bool("LEDGERAX_SIGNUP_ENABLED", default=True)
#: Accountants (people with only an accountant role) don't count toward a
#: plan's user limit. Set to false to count them like everyone else.
LEDGERAX_ACCOUNTANTS_FREE = env.bool("LEDGERAX_ACCOUNTANTS_FREE", default=True)
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", default="Ledgerax <no-reply@ledgerax.test>")
#: Public address of the app, e.g. https://app.ledgerax.nl, for links in
#: e-mails sent by background jobs (no request to take the host from).
LEDGERAX_SITE_URL = env("LEDGERAX_SITE_URL", default="").rstrip("/")
#: Staging only: log a LEDGERAX_ACTIVITY line for signed-in requests so the
#: staging power function can tell when nobody is using staging (it then sleeps).
LEDGERAX_ACTIVITY_SIGNAL = env.bool("LEDGERAX_ACTIVITY_SIGNAL", default=False)
#: Staging only: the staging link (sleep/wake function URL). When set, the app
#: shows a "Sleep staging" button. Always empty in production (prod.py).
LEDGERAX_STAGING_POWER_URL = env("LEDGERAX_STAGING_POWER_URL", default="").rstrip("/")

# --- Demo data ------------------------------------------------------------
#: When False, demo-data generation and deletion are refused everywhere.
#: Always False in production (see prod.py).
LEDGERAX_DEMO_TOOLS_ENABLED = env.bool("LEDGERAX_DEMO_TOOLS_ENABLED", default=False)
#: Run the admin console's Generate / Delete buttons in a background thread,
#: because they take longer than a web request may (gunicorn: 30 seconds).
LEDGERAX_DEMO_IN_BACKGROUND = env.bool("LEDGERAX_DEMO_IN_BACKGROUND", default=True)

# --- Receipt inbox ---------------------------------------------------------
#: Who reads receipt photos and PDFs: "off" (people type the details in) or
#: "bedrock" (Claude on Amazon Bedrock, in the app's own AWS account, inside
#: the EU). E-invoices (UBL XML) are always read without AI. This is the main
#: switch; the platform admin switches it on per account and picks the model there.
LEDGERAX_RECEIPT_AI = env("LEDGERAX_RECEIPT_AI", default="off")
#: AWS region of the Bedrock endpoint.
LEDGERAX_RECEIPT_AI_REGION = env("LEDGERAX_RECEIPT_AI_REGION", default="eu-central-1")
#: What happens when an account used all AI scans of its plan this month:
#: "warn" (read anyway, show a warning) or "enforce" (keep the file, don't
#: read it). Plan limits only warn until the owner decides otherwise.
LEDGERAX_RECEIPT_SCAN_LIMIT_MODE = env("LEDGERAX_RECEIPT_SCAN_LIMIT_MODE", default="warn")
#: Read uploaded receipts in a background thread so the upload returns at once.
LEDGERAX_RECEIPTS_IN_BACKGROUND = env.bool("LEDGERAX_RECEIPTS_IN_BACKGROUND", default=True)
#: Domain of the one address customers mail receipts to, e.g. "in.ledgerax.com"
#: (receipts+<company label>@<domain>). Empty hides the address everywhere.
LEDGERAX_INBOUND_EMAIL_DOMAIN = env("LEDGERAX_INBOUND_EMAIL_DOMAIN", default="")
#: Shared secret the mail receiver signs its calls to /inbound/email/ with.
#: Empty means no mail receiver is connected: the endpoint answers 404.
LEDGERAX_INBOUND_EMAIL_SECRET = env("LEDGERAX_INBOUND_EMAIL_SECRET", default="")

# --- Mileage log -------------------------------------------------------------
#: Address search and distance estimates: "pdok" (free address service of the
#: Dutch government, no key) or "off" (people type addresses themselves).
LEDGERAX_ADDRESS_LOOKUP = env("LEDGERAX_ADDRESS_LOOKUP", default="pdok")

#: S3 bucket for documents (Object Lock, 7-year retention). Used from phase 2.
DOCUMENTS_BUCKET = env("DOCUMENTS_BUCKET", default="")

LANGUAGE_CODE = "en"
LANGUAGES = [("en", "English"), ("nl", "Nederlands")]
TIME_ZONE = "Europe/Amsterdam"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]
MEDIA_ROOT = env("MEDIA_ROOT", default=str(BASE_DIR / "media"))
STORAGES: dict[str, dict[str, Any]] = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
    # Attachments (proof: invoices, receipts, contracts). Local disk in
    # development; the S3 documents bucket (Object Lock, 7 years) when
    # DOCUMENTS_BUCKET is set. Files are always served through the app, which
    # checks tenant and company access, never by a public or signed S3 URL.
    "attachments": (
        {
            "BACKEND": "storages.backends.s3.S3Storage",
            "OPTIONS": {
                "bucket_name": DOCUMENTS_BUCKET,
                "region_name": env("AWS_REGION", default="eu-central-1"),
                "file_overwrite": False,
                "default_acl": None,
                "querystring_auth": True,
                "object_parameters": {"ServerSideEncryption": "AES256"},
            },
        }
        if DOCUMENTS_BUCKET
        else {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
            "OPTIONS": {"location": str(Path(MEDIA_ROOT) / "attachments-store")},
        }
    ),
}

SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
X_FRAME_OPTIONS = "DENY"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", default="INFO")},
}
