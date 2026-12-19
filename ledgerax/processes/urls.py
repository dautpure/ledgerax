"""Routes for the Processes page."""

from django.urls import path

from ledgerax.processes import views

app_name = "processes"

urlpatterns = [
    path("processes/", views.index, name="index"),
    path("processes/timeline/", views.timeline, name="timeline"),
    path("processes/section/<slug:slug>/", views.section, name="section"),
    path("processes/<slug:code>/", views.detail, name="detail"),
]
