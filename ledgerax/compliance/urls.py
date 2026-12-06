"""Routes for the compliance calendar."""

from django.urls import path

from ledgerax.compliance import views

app_name = "compliance"

urlpatterns = [
    path("compliance/", views.calendar, name="calendar"),
    path("compliance/settings/", views.settings_view, name="settings"),
    path("compliance/tasks/new/", views.task_create, name="task_create"),
    path("compliance/tasks/<int:pk>/", views.task_detail, name="task"),
    path("compliance/tasks/<int:pk>/status/", views.task_status, name="task_status"),
    path("compliance/tasks/<int:pk>/delete/", views.task_delete, name="task_delete"),
]
