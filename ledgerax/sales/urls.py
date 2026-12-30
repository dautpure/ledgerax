"""Routes for invoices and credit notes."""

from django.urls import path

from ledgerax.sales import reminder_views, settings_views, views

app_name = "sales"

urlpatterns = [
    path("settings/invoices/", settings_views.invoice_settings, name="settings"),
    path("settings/invoices/preview/", settings_views.preview, name="settings_preview"),
    path("invoices/", views.invoices, name="invoices"),
    path("credit-notes/", views.credit_notes, name="credit_notes"),
    path("invoices/new/", views.create, name="create"),
    path("invoices/reminders/", reminder_views.reminders, name="reminders"),
    path("invoices/reminders/mark/", reminder_views.mark_many, name="reminders_mark"),
    path("invoices/<int:pk>/reminder/", reminder_views.reminder, name="reminder"),
    path("invoices/<int:pk>/reminder/mark/", reminder_views.mark, name="reminder_mark"),
    path(
        "invoices/<int:pk>/reminder/<int:reminder_pk>/remove/",
        reminder_views.remove,
        name="reminder_remove",
    ),
    path("invoices/<int:pk>/", views.detail, name="detail"),
    path("invoices/<int:pk>/edit/", views.edit, name="edit"),
    path("invoices/<int:pk>/print/", views.print_view, name="print"),
    path("invoices/<int:pk>/pdf/", views.pdf, name="pdf"),
    path("invoices/<int:pk>/finalise/", views.finalise, name="finalise"),
    path("invoices/<int:pk>/pay/", views.pay, name="pay"),
    path("invoices/<int:pk>/credit/", views.credit, name="credit"),
    path("invoices/<int:pk>/delete/", views.delete, name="delete"),
]
