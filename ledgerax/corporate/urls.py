"""Routes for the Vpb estimate, fiscal unity, shareholders and dividends."""

from django.urls import path

from ledgerax.corporate import views

app_name = "corporate"

urlpatterns = [
    path("vpb/", views.vpb_index, name="vpb"),
    path("vpb/fiscal-unity/", views.vpb_unity, name="vpb_unity"),
    path("vpb/<int:year>/", views.vpb_year, name="vpb_year"),
    path("vpb/<int:year>/book/", views.vpb_book, name="vpb_book"),
    path("vpb/<int:year>/undo/", views.vpb_undo, name="vpb_undo"),
    path("dividends/", views.dividends, name="dividends"),
    path("dividends/new/", views.dividend_form, name="dividend_create"),
    path("dividends/<int:pk>/", views.dividend_detail, name="dividend"),
    path("dividends/<int:pk>/edit/", views.dividend_form, name="dividend_edit"),
    path("dividends/<int:pk>/book/", views.dividend_book, name="dividend_book"),
    path("dividends/<int:pk>/undo/", views.dividend_undo, name="dividend_undo"),
    path("dividends/<int:pk>/resolution/", views.dividend_resolution, name="resolution"),
    path("shareholders/new/", views.shareholder_form, name="shareholder_create"),
    path("shareholders/<int:pk>/", views.shareholder_form, name="shareholder_edit"),
]
