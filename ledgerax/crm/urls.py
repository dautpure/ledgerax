"""Routes for customers and suppliers."""

from django.urls import path

from ledgerax.crm import views

app_name = "crm"

urlpatterns = [
    path("customers/", views.customers, name="customers"),
    path("suppliers/", views.suppliers, name="suppliers"),
    path("contacts/new/", views.create, name="create"),
    path("contacts/<int:pk>/", views.detail, name="detail"),
    path("contacts/<int:pk>/edit/", views.edit, name="edit"),
    path("contacts/<int:pk>/people/", views.person_create, name="person_create"),
    path("contacts/people/<int:pk>/delete/", views.person_delete, name="person_delete"),
]
