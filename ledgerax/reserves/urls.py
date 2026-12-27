"""Routes for the tax set-aside."""

from django.urls import path

from ledgerax.reserves import views

app_name = "reserves"

urlpatterns = [
    path("reserve/", views.overview, name="overview"),
    path("reserve/move/", views.move, name="move"),
]
