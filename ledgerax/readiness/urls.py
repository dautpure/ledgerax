"""Routes for the readiness score."""

from django.urls import path

from ledgerax.readiness import views

app_name = "readiness"

urlpatterns = [
    path("year-end/<int:year>/readiness/", views.mark, name="mark"),
    path("year-end/<int:year>/missing-proof/", views.missing_proof, name="missing_proof"),
    path("year-end/<int:year>/accountant-pack/", views.accountant_pack, name="accountant_pack"),
]
