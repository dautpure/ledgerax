"""Routes for the tenant-facing app."""

from django.urls import path

from ledgerax.web import company_views, plan_views, search, team_views, views

app_name = "web"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("obligations/", views.obligations_timeline, name="obligations"),
    path("switch-company/", views.switch_company, name="switch_company"),
    path("search/", search.search_page, name="search"),
    path("activity/", views.activity, name="activity"),
    path("settings/company/", views.company_details, name="company"),
    path("group/", views.group_structure, name="group"),
    path("group/<int:pk>/link/", views.company_link, name="company_link"),
    path("companies/", company_views.companies, name="companies"),
    path("companies/new/", company_views.company_new, name="company_new"),
    path("companies/<int:pk>/", company_views.company_view, name="company_view"),
    path("companies/<int:pk>/edit/", company_views.company_edit, name="company_edit"),
    path("settings/plan/", plan_views.plan, name="plan"),
    path("users/", team_views.users, name="users"),
    path("users/invite/", team_views.user_invite, name="user_invite"),
    path("users/invite-accountant/", team_views.accountant_invite, name="accountant_invite"),
    path("users/<int:pk>/", team_views.user_edit, name="user_edit"),
    path("users/<int:pk>/remove/", team_views.user_remove, name="user_remove"),
    path("users/<int:pk>/login-as/", team_views.user_login_as, name="user_login_as"),
    path("coming-soon/<slug:module>/", views.coming_soon, name="coming_soon"),
]
