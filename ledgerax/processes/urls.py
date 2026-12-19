"""Routes for the Processes page, the user's own process lists and Documents → By process."""

from django.urls import path

from ledgerax.processes import list_views, views

app_name = "processes"

urlpatterns = [
    path("processes/", views.index, name="index"),
    path("processes/timeline/", views.timeline, name="timeline"),
    path("processes/folders/", views.explorer, name="explorer"),
    path("processes/section/<slug:slug>/", views.section, name="section"),
    path("processes/my/new/", list_views.folder_new, name="folder_new"),
    path("processes/my/<int:pk>/rename/", list_views.folder_rename, name="folder_rename"),
    path("processes/my/<int:pk>/delete/", list_views.folder_delete, name="folder_delete"),
    path("processes/my/<int:pk>/move/", list_views.folder_move, name="folder_move"),
    path("processes/my/<int:pk>/add/", list_views.folder_add, name="folder_add"),
    path("processes/my/item/<int:pk>/remove/", list_views.item_remove, name="item_remove"),
    path("processes/my/item/<int:pk>/move/", list_views.item_move, name="item_move"),
    path("processes/<slug:code>/pick/", list_views.pick, name="pick"),
    path("processes/<slug:code>/", views.detail, name="detail"),
    path("documents/by-process/", views.by_process, name="documents"),
]
