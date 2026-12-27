"""Routes for the owner screens of an eenmanszaak or VOF."""

from django.urls import path

from ledgerax.owner import views

app_name = "owner"

urlpatterns = [
    path("income-tax/", views.income_tax, name="income_tax"),
    path("income-tax/<int:year>/", views.income_tax_year, name="income_tax_year"),
    path("hours/", views.hours, name="hours"),
    path("hours/<int:year>/", views.hours, name="hours_year"),
    path("hours/<int:year>/print/", views.hours_print, name="hours_print"),
    path("hours/entries/<int:pk>/delete/", views.hours_delete, name="hours_delete"),
    path("private/", views.private, name="private"),
    path("private/<int:year>/", views.private, name="private_year"),
    path("private/<int:year>/use/", views.private_use, name="private_use"),
    path("private/<int:year>/use/book/", views.private_use_book, name="private_use_book"),
    path("private/<int:year>/use/from-log/", views.private_use_log, name="private_use_log"),
    path("private/<int:year>/use/undo/", views.private_use_undo, name="private_use_undo"),
    path("move-to-bv/", views.conversion, name="conversion"),
    path("move-to-bv/carry-over/", views.conversion_carry, name="conversion_carry"),
    path("move-to-bv/undo/", views.conversion_undo, name="conversion_undo"),
]
