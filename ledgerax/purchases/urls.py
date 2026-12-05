"""Routes for bills and expenses."""

from django.urls import path

from ledgerax.purchases import views

app_name = "purchases"

urlpatterns = [
    path("bills/", views.bills, name="bills"),
    path("bills/new/", views.bill_create, name="bill_create"),
    path("bills/<int:pk>/", views.bill_detail, name="bill_detail"),
    path("bills/<int:pk>/edit/", views.bill_edit, name="bill_edit"),
    path("bills/<int:pk>/approve/", views.bill_approve, name="bill_approve"),
    path("bills/<int:pk>/pay/", views.bill_pay, name="bill_pay"),
    path("bills/<int:pk>/delete/", views.bill_delete, name="bill_delete"),
    path("expenses/", views.expenses, name="expenses"),
    path("expenses/new/", views.expense_create, name="expense_create"),
    path("expenses/<int:pk>/", views.expense_detail, name="expense_detail"),
    path("expenses/<int:pk>/void/", views.expense_void, name="expense_void"),
]
