"""Routes for self sign-up and join requests."""

from django.urls import path

from ledgerax.signup import views

app_name = "signup"

urlpatterns = [
    path("signup/", views.signup, name="signup"),
    path("signup/sent/", views.sent, name="sent"),
    path("signup/confirm/<str:token>/", views.confirm, name="confirm"),
    path("users/requests/<int:pk>/", views.join_request, name="join_request"),
]
