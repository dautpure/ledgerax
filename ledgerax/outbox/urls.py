"""Routes for e-mailing documents to customers."""

from django.urls import path

from ledgerax.outbox import views

app_name = "outbox"

urlpatterns = [
    path("invoices/<int:pk>/email/", views.invoice, name="invoice"),
    path("invoices/<int:pk>/reminder/email/", views.reminder, name="reminder"),
    path("quotes/<int:pk>/email/", views.quote, name="quote"),
    path("emails/", views.sent, name="list"),
    path("emails/<int:pk>/handled/", views.handled, name="handled"),
]
