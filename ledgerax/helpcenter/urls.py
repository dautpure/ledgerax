"""Routes for the help center and academy."""

from django.urls import path

from ledgerax.helpcenter import views

app_name = "help"

urlpatterns = [
    path("help/", views.help_index, name="index"),
    path("help/<slug:slug>/", views.help_page, name="page"),
    path("academy/", views.academy, name="academy"),
    path("academy/<slug:slug>/", views.course, name="course"),
    path("academy/<slug:slug>/<slug:lesson>/", views.lesson, name="lesson"),
]
