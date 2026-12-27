"""Routes for recurring invoices."""

from django.urls import path

from ledgerax.recurring import views

app_name = "recurring"

urlpatterns = [
    path("recurring-invoices/", views.index, name="list"),
    path("recurring-invoices/new/", views.create, name="create"),
    path("recurring-invoices/run/", views.run_due, name="run"),
    path("recurring-invoices/from-quote/<int:pk>/", views.from_quote, name="from_quote"),
    path("recurring-invoices/from-invoice/<int:pk>/", views.from_invoice, name="from_invoice"),
    path("recurring-invoices/<int:pk>/", views.detail, name="detail"),
    path("recurring-invoices/<int:pk>/edit/", views.edit, name="edit"),
    path("recurring-invoices/<int:pk>/start/", views.start, name="start"),
    path("recurring-invoices/<int:pk>/pause/", views.pause, name="pause"),
    path("recurring-invoices/<int:pk>/delete/", views.delete, name="delete"),
]
