"""Sign-in and sign-out routes."""

from django.urls import path

from ledgerax.users import views

urlpatterns = [
    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
]
