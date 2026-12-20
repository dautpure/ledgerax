"""Routes for the receipt inbox."""

from django.urls import path

from ledgerax.receipts import views

app_name = "receipts"

urlpatterns = [
    path("receipts/", views.inbox, name="inbox"),
    path("receipts/add/", views.upload, name="upload"),
    path("receipts/<int:pk>/", views.review, name="review"),
    path("receipts/<int:pk>/reject/", views.reject, name="reject"),
    path("receipts/<int:pk>/not-duplicate/", views.not_duplicate, name="not_duplicate"),
    path("receipts/<int:pk>/read-again/", views.read_again, name="read_again"),
]
