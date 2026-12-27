"""Routes for bank lines, uploads, linking, bank accounts and rules."""

from django.urls import path

from ledgerax.bank import views

app_name = "bank"

urlpatterns = [
    path("bank/", views.transactions, name="transactions"),
    path("bank/upload/", views.upload, name="upload"),
    path("bank/upload/template.csv", views.template_csv, name="template_csv"),
    path("bank/upload/samples.zip", views.sample_zip, name="sample_zip"),
    path("bank/upload/sample-<str:bank>.csv", views.sample_csv, name="sample_csv"),
    path("bank/upload/<int:pk>/delete/", views.upload_delete, name="upload_delete"),
    path("bank/upload/<int:pk>/balance/", views.upload_balance, name="upload_balance"),
    path("bank/confirm/", views.confirm_selected, name="confirm_selected"),
    path("bank/match-all/", views.match_all, name="match_all"),
    path("bank/lines/<int:pk>/", views.transaction_detail, name="transaction"),
    path("bank/lines/<int:pk>/link/", views.link, name="link"),
    path("bank/lines/<int:pk>/book/", views.link_ledger, name="link_ledger"),
    path("bank/links/<int:pk>/remove/", views.unlink, name="unlink"),
    path("bank/match/<str:kind>/<int:pk>/", views.match_document, name="match_document"),
    path("bank/accounts/", views.accounts, name="accounts"),
    path("bank/accounts/new/", views.account_create, name="account_create"),
    path("bank/accounts/<int:pk>/edit/", views.account_edit, name="account_edit"),
    path("bank/rules/", views.rules, name="rules"),
    path("bank/rules/new/", views.rule_create, name="rule_create"),
    path("bank/rules/<int:pk>/edit/", views.rule_edit, name="rule_edit"),
    path("bank/rules/<int:pk>/delete/", views.rule_delete, name="rule_delete"),
]
