"""Routes for the fixed asset register."""

from django.urls import path

from ledgerax.fixedassets import views

app_name = "fixedassets"

urlpatterns = [
    path("fixed-assets/", views.index, name="index"),
    path("fixed-assets/<int:year>/", views.index, name="year"),
    path("fixed-assets/<int:year>/book/", views.book, name="book"),
    path("fixed-assets/<int:year>/undo/", views.undo, name="undo"),
    path("fixed-assets/new/", views.asset_form, name="create"),
    path("fixed-assets/asset/<int:pk>/", views.asset_form, name="edit"),
]
