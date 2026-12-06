"""Routes for attachments and the documents archive."""

from django.urls import path

from ledgerax.attachments import views

app_name = "attachments"

urlpatterns = [
    path("documents/", views.archive, name="archive"),
    path("documents/<int:pk>/", views.download, name="download"),
    path("documents/<int:pk>/remove/", views.remove, name="remove"),
    path("documents/attach/<str:label>/<int:pk>/", views.upload, name="upload"),
]
