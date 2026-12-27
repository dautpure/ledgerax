"""Routes for the general ledger."""

from django.urls import path

from ledgerax.books import audit_file_views, vat_correction_views, vat_views, views, year_views

app_name = "books"

urlpatterns = [
    path("ledger/", views.journal, name="journal"),
    path("ledger/entries/new/", views.entry_create, name="entry_create"),
    path("ledger/entries/<int:pk>/", views.entry_detail, name="entry"),
    path("ledger/entries/<int:pk>/reverse/", views.entry_reverse, name="entry_reverse"),
    path("ledger/trial-balance/", views.trial_balance, name="trial_balance"),
    path("ledger/audit-file/", audit_file_views.audit_files, name="audit_files"),
    path(
        "ledger/audit-file/<int:year>/download/",
        audit_file_views.audit_file_download,
        name="audit_file_download",
    ),
    path("vat/", vat_views.vat_returns, name="vat_returns"),
    path("vat/<int:year>/q<int:quarter>/", vat_views.vat_period, name="vat_period"),
    path("vat/<int:year>/q<int:quarter>/finalise/", vat_views.vat_finalise, name="vat_finalise"),
    path("vat/<int:year>/q<int:quarter>/reopen/", vat_views.vat_reopen, name="vat_reopen"),
    path("vat/<int:year>/q<int:quarter>/filed/", vat_views.vat_file, name="vat_file"),
    path("vat/corrections/", vat_correction_views.vat_corrections, name="vat_corrections"),
    path(
        "vat/corrections/assign/",
        vat_correction_views.vat_correction_assign,
        name="vat_correction_assign",
    ),
    path(
        "vat/corrections/<int:year>/q<int:quarter>/",
        vat_correction_views.vat_correction_detail,
        name="vat_correction",
    ),
    path(
        "vat/corrections/<int:year>/q<int:quarter>/route/",
        vat_correction_views.vat_correction_route,
        name="vat_correction_route",
    ),
    path(
        "vat/corrections/<int:year>/q<int:quarter>/filed/",
        vat_correction_views.vat_correction_filed,
        name="vat_correction_filed",
    ),
    path(
        "vat/corrections/<int:year>/q<int:quarter>/undo/",
        vat_correction_views.vat_correction_undo,
        name="vat_correction_undo",
    ),
    path(
        "vat/corrections/<int:year>/q<int:quarter>/export.csv",
        vat_correction_views.vat_correction_export_file,
        {"extension": "csv"},
        name="vat_correction_csv",
    ),
    path(
        "vat/corrections/<int:year>/q<int:quarter>/export.pdf",
        vat_correction_views.vat_correction_export_file,
        {"extension": "pdf"},
        name="vat_correction_pdf",
    ),
    path("vat/unity/", vat_views.vat_unities, name="vat_unities"),
    path("vat/unity/new/", vat_views.vat_unity_create, name="vat_unity_create"),
    path("vat/unity/<int:pk>/edit/", vat_views.vat_unity_edit, name="vat_unity_edit"),
    path(
        "vat/unity/<int:pk>/<int:year>/q<int:quarter>/",
        vat_views.vat_unity_return,
        name="vat_unity_return",
    ),
    path(
        "vat/unity/<int:pk>/<int:year>/q<int:quarter>/finalise/",
        vat_views.vat_unity_finalise,
        name="vat_unity_finalise",
    ),
    path(
        "vat/unity/<int:pk>/<int:year>/q<int:quarter>/filed/",
        vat_views.vat_unity_file,
        name="vat_unity_file",
    ),
    path("year-end/", year_views.years, name="years"),
    path("year-end/<int:year>/", year_views.year_detail, name="year"),
    path("year-end/<int:year>/close/", year_views.year_close, name="year_close"),
    path("year-end/<int:year>/reopen/", year_views.year_reopen, name="year_reopen"),
    path("year-end/<int:year>/accounts/", year_views.accounts_draft, name="annual_accounts"),
    path("accounts/", views.accounts, name="accounts"),
    path("accounts/new/", views.account_create, name="account_create"),
    path("accounts/<int:pk>/", views.account_detail, name="account_detail"),
    path("accounts/<int:pk>/edit/", views.account_edit, name="account_edit"),
    path("settings/tax-rates/", views.tax_rates, name="tax_rates"),
    path("settings/tax-rates/new/", views.tax_rate_create, name="tax_rate_create"),
    path("settings/tax-rates/<int:pk>/edit/", views.tax_rate_edit, name="tax_rate_edit"),
    path("settings/tax-rates/<int:pk>/delete/", views.tax_rate_delete, name="tax_rate_delete"),
]
