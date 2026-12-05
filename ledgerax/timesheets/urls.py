"""Routes for timesheets."""

from django.urls import path

from ledgerax.timesheets import views

app_name = "timesheets"

urlpatterns = [
    path("time/", views.entry_list, name="list"),
    path("time/new/", views.create, name="create"),
    path("time/<int:pk>/edit/", views.edit, name="edit"),
    path("time/<int:pk>/delete/", views.delete, name="delete"),
    path("time/invoice/", views.invoice, name="invoice"),
]
