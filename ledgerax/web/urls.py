"""Routes for the tenant-facing app."""

from django.urls import path

from ledgerax.web import views

app_name = "web"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("switch-company/", views.switch_company, name="switch_company"),
    path("activity/", views.activity, name="activity"),
    path("settings/company/", views.company_details, name="company"),
    path("coming-soon/<slug:module>/", views.coming_soon, name="coming_soon"),
]
