"""Admin-console routes for the demo-data tools."""

from django.urls import path

from ledgerax.demo import views

app_name = "demo"

urlpatterns = [
    path("", views.demo_tools, name="tools"),
    path("generate/", views.generate, name="generate"),
    path("delete/", views.delete, name="delete"),
]
