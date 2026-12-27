"""Routes for the KOR, the ICP listing and the one-stop shop."""

from django.urls import path

from ledgerax.vatschemes import views

app_name = "vatschemes"

urlpatterns = [
    path("vat/kor/", views.kor_page, name="kor"),
    path("vat/icp/", views.icp_list, name="icp"),
    path("vat/icp/<int:year>/q<int:quarter>/", views.icp_quarter, name="icp_quarter"),
    path("vat/icp/<int:year>/<int:month>/filed/", views.icp_file, name="icp_file"),
    path("vat/oss/", views.oss_page, name="oss"),
    path("vat/oss/rates/new/", views.oss_rate_add, name="oss_rate_add"),
    path("vat/oss/<int:year>/q<int:quarter>/", views.oss_return, name="oss_return"),
    path("vat/oss/<int:year>/q<int:quarter>/filed/", views.oss_file, name="oss_file"),
]
