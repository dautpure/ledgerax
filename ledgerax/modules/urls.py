"""Routes for service requests."""

from django.urls import path

from ledgerax.modules import views

app_name = "modules"

urlpatterns = [
    path("support/", views.requests, name="requests"),
    path("support/new/", views.request_new, name="request_new"),
]
