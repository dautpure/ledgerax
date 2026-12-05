"""Routes for the general ledger."""

from django.urls import path

from ledgerax.books import views

app_name = "books"

urlpatterns = [
    path("ledger/", views.journal, name="journal"),
    path("ledger/entries/new/", views.entry_create, name="entry_create"),
    path("ledger/entries/<int:pk>/", views.entry_detail, name="entry"),
    path("ledger/entries/<int:pk>/reverse/", views.entry_reverse, name="entry_reverse"),
    path("ledger/trial-balance/", views.trial_balance, name="trial_balance"),
    path("ledger/vat/<int:year>/q<int:quarter>/", views.vat_period, name="vat_period"),
    path("accounts/", views.accounts, name="accounts"),
    path("accounts/new/", views.account_create, name="account_create"),
    path("accounts/<int:pk>/", views.account_detail, name="account_detail"),
    path("accounts/<int:pk>/edit/", views.account_edit, name="account_edit"),
    path("settings/tax-rates/", views.tax_rates, name="tax_rates"),
    path("settings/tax-rates/new/", views.tax_rate_create, name="tax_rate_create"),
    path("settings/tax-rates/<int:pk>/edit/", views.tax_rate_edit, name="tax_rate_edit"),
    path("settings/tax-rates/<int:pk>/delete/", views.tax_rate_delete, name="tax_rate_delete"),
]
