"""Routes for quotes, and the client's own page."""

from django.urls import path

from ledgerax.quotes import public, views

app_name = "quotes"

urlpatterns = [
    path("quotes/", views.quotes, name="list"),
    path("quotes/new/", views.create, name="create"),
    path("quotes/<int:pk>/", views.detail, name="detail"),
    path("quotes/<int:pk>/edit/", views.edit, name="edit"),
    path("quotes/<int:pk>/print/", views.print_view, name="print"),
    path("quotes/<int:pk>/send/", views.send, name="send"),
    path("quotes/<int:pk>/revise/", views.revise, name="revise"),
    path("quotes/<int:pk>/decide/", views.decide, name="decide"),
    path("quotes/<int:pk>/invoice/", views.invoice, name="invoice"),
    path("quotes/<int:pk>/copy/", views.copy, name="copy"),
    path("quotes/<int:pk>/delete/", views.delete, name="delete"),
    path("offer/<str:key>/", public.quote_page, name="public"),
]
