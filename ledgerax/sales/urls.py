"""Routes for invoices and credit notes."""

from django.urls import path

from ledgerax.sales import settings_views, views

app_name = "sales"

urlpatterns = [
    path("settings/invoices/", settings_views.invoice_settings, name="settings"),
    path("settings/invoices/preview/", settings_views.preview, name="settings_preview"),
    path("invoices/", views.invoices, name="invoices"),
    path("credit-notes/", views.credit_notes, name="credit_notes"),
    path("invoices/new/", views.create, name="create"),
    path("invoices/<int:pk>/", views.detail, name="detail"),
    path("invoices/<int:pk>/edit/", views.edit, name="edit"),
    path("invoices/<int:pk>/print/", views.print_view, name="print"),
    path("invoices/<int:pk>/finalise/", views.finalise, name="finalise"),
    path("invoices/<int:pk>/pay/", views.pay, name="pay"),
    path("invoices/<int:pk>/credit/", views.credit, name="credit"),
    path("invoices/<int:pk>/delete/", views.delete, name="delete"),
]
