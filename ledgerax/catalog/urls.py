"""Routes for products and services."""

from django.urls import path

from ledgerax.catalog import views

app_name = "catalog"

urlpatterns = [
    path("items/", views.items, name="items"),
    path("items/new/", views.create, name="create"),
    path("items/suggested/", views.suggest, name="suggest"),
    path("items/<int:pk>/edit/", views.edit, name="edit"),
    path("items/<int:pk>/delete/", views.delete, name="delete"),
]
