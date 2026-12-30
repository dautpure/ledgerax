"""Top-level URL routes."""

from django.conf import settings
from django.contrib import admin
from django.urls import include, path, re_path
from django.views.generic import RedirectView

from ledgerax.billing import views as billing_views
from ledgerax.core.views import healthz
from ledgerax.outbox.events import mail_events
from ledgerax.receipts.webhook import inbound_email
from ledgerax.tenancy import views as tenancy_views

P = settings.PLATFORM_URL

urlpatterns = [
    path("healthz", healthz, name="healthz"),
    path("inbound/email/", inbound_email, name="inbound_email"),
    path("outbound/events/", mail_events, name="mail_events"),
    path(f"{P}demo/", include("ledgerax.demo.urls")),
    path(f"{P}billing/run/", billing_views.run, name="billing_run"),
    path(f"{P}context/", tenancy_views.platform_context, name="platform_context"),
    path(f"{P}view-as/", tenancy_views.platform_view_as, name="platform_view_as"),
    path(f"{P}login-as/", tenancy_views.platform_login_as, name="platform_login_as"),
    path(
        f"{P}login-as/account/<int:pk>/",
        tenancy_views.platform_account,
        name="platform_account",
    ),
    path(
        f"{P}login-as/account/<int:pk>/admin/<int:user_pk>/",
        tenancy_views.platform_set_admin,
        name="platform_set_admin",
    ),
    path(
        f"{P}login-as/<int:pk>/",
        tenancy_views.platform_login_as_start,
        name="platform_login_as_start",
    ),
    path(P, admin.site.urls),
    re_path(r"^admin/", RedirectView.as_view(url=f"/{P}", permanent=False)),
    path("login-as/stop/", tenancy_views.login_as_stop, name="login_as_stop"),
    path("oidc/", include("mozilla_django_oidc.urls")),
    path("", include("ledgerax.users.urls")),
    path("", include("ledgerax.signup.urls")),
    path("", include("ledgerax.web.urls")),
    path("", include("ledgerax.helpcenter.urls")),
    path("", include("ledgerax.crm.urls")),
    path("", include("ledgerax.sales.urls")),
    path("", include("ledgerax.quotes.urls")),
    path("", include("ledgerax.recurring.urls")),
    path("", include("ledgerax.outbox.urls")),
    path("", include("ledgerax.timesheets.urls")),
    path("", include("ledgerax.purchases.urls")),
    path("", include("ledgerax.receipts.urls")),
    path("", include("ledgerax.bank.urls")),
    path("", include("ledgerax.books.urls")),
    path("", include("ledgerax.vatschemes.urls")),
    path("", include("ledgerax.catalog.urls")),
    path("", include("ledgerax.corporate.urls")),
    path("", include("ledgerax.compliance.urls")),
    path("", include("ledgerax.processes.urls")),
    path("", include("ledgerax.assettax.urls")),
    path("", include("ledgerax.fixedassets.urls")),
    path("", include("ledgerax.mileage.urls")),
    path("", include("ledgerax.owner.urls")),
    path("", include("ledgerax.readiness.urls")),
    path("", include("ledgerax.reserves.urls")),
    path("", include("ledgerax.payroll.urls")),
    path("", include("ledgerax.attachments.urls")),
    path("", include("ledgerax.modules.urls")),
]
