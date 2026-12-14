"""Routes for attachments and the documents archive."""

from django.urls import path

from ledgerax.attachments import views

app_name = "attachments"

urlpatterns = [
    path("documents/", views.archive, name="archive"),
    path("documents/<int:pk>/", views.download, name="download"),
    path("documents/<int:pk>/remove/", views.remove, name="remove"),
    path("documents/attach/<str:label>/<int:pk>/", views.upload, name="upload"),
    path("documents/<int:pk>/edit/", views.attachment_edit, name="edit"),
    path("documents/<int:pk>/comments/", views.comment, name="comment"),
    path("documents/comments/<int:pk>/delete/", views.comment_delete, name="comment_delete"),
    path("documents/move/", views.move, name="move"),
    path("documents/folders/new/", views.folder_create, name="folder_create"),
    path("documents/folders/<int:pk>/", views.folder_edit, name="folder_edit"),
]
