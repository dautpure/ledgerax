"""Top-level URL routes."""

from django.contrib import admin
from django.urls import include, path

from ledgerax.core.views import healthz

urlpatterns = [
    path("healthz", healthz, name="healthz"),
    path("admin/demo/", include("ledgerax.demo.urls")),
    path("admin/", admin.site.urls),
    path("oidc/", include("mozilla_django_oidc.urls")),
    path("", include("ledgerax.users.urls")),
    path("", include("ledgerax.web.urls")),
    path("", include("ledgerax.crm.urls")),
    path("", include("ledgerax.sales.urls")),
    path("", include("ledgerax.timesheets.urls")),
    path("", include("ledgerax.purchases.urls")),
    path("", include("ledgerax.books.urls")),
    path("", include("ledgerax.catalog.urls")),
]
