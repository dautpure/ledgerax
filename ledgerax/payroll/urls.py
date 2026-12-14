"""Routes for payroll, the DGA salary check and the management fee."""

from django.urls import path

from ledgerax.payroll import fee_views, views

app_name = "payroll"

urlpatterns = [
    path("payroll/", views.index, name="index"),
    path("payroll/settings/", views.settings_view, name="settings"),
    path("payroll/documents/", views.documents, name="documents"),
    path("payroll/employees/", views.employees, name="employees"),
    path("payroll/employees/new/", views.employee_form, name="employee_create"),
    path("payroll/employees/<int:pk>/", views.employee_form, name="employee"),
    path("payroll/employees/<int:pk>/agreement/", views.employment_agreement, name="employment"),
    path(
        "payroll/employees/<int:pk>/documents/",
        views.employee_documents,
        name="employee_documents",
    ),
    path("payroll/employees/<int:pk>/payslips/", views.employee_payslips, name="employee_payslips"),
    path(
        "payroll/employees/<int:pk>/payslips/<int:year>/zip/",
        views.employee_payslips_zip,
        name="employee_payslips_zip",
    ),
    path(
        "payroll/employees/<int:pk>/jaaropgaven/",
        views.employee_jaaropgaven,
        name="employee_jaaropgaven",
    ),
    path(
        "payroll/employees/<int:pk>/jaaropgaven/<int:year>/file/",
        views.employee_jaaropgave_file,
        name="employee_jaaropgave_file",
    ),
    path("payroll/employees/<int:pk>/wkr/", views.employee_wkr, name="employee_wkr"),
    path(
        "payroll/employees/<int:pk>/wkr/<int:benefit>/remove/",
        views.employee_wkr_remove,
        name="employee_wkr_remove",
    ),
    path("payroll/payslips/", views.payslip_list, name="payslip_list"),
    path("payroll/jaaropgave/", views.jaaropgaven, name="jaaropgaven_current"),
    path("payroll/wkr/", views.wkr, name="wkr_current"),
    path("payroll/salary-check/", views.salary_checks, name="salary_checks_current"),
    path("payroll/<int:year>/<int:month>/", views.run_detail, name="run"),
    path("payroll/<int:year>/<int:month>/prepare/", views.run_prepare, name="run_prepare"),
    path("payroll/<int:year>/<int:month>/book/", views.run_book, name="run_book"),
    path("payroll/<int:year>/<int:month>/undo/", views.run_undo, name="run_undo"),
    path("payroll/<int:year>/<int:month>/delete/", views.run_delete, name="run_delete"),
    path("payroll/<int:year>/<int:month>/payslips/", views.payslips_print, name="payslips"),
    path("payroll/<int:year>/<int:month>/wage-tax/", views.wage_return, name="wage_return"),
    path("payroll/payslips/<int:pk>/", views.payslip_edit, name="payslip"),
    path("payroll/<int:year>/jaaropgave/", views.jaaropgaven, name="jaaropgaven"),
    path("payroll/<int:year>/jaaropgave/<int:pk>/", views.jaaropgave_print, name="jaaropgave"),
    path("payroll/<int:year>/jaaropgave/file/", views.jaaropgaven_file, name="jaaropgaven_file"),
    path("payroll/<int:year>/wkr/", views.wkr, name="wkr"),
    path("payroll/<int:year>/salary-check/", views.salary_checks, name="salary_checks"),
    path("payroll/<int:year>/salary-check/<int:pk>/", views.salary_check, name="salary_check"),
    path(
        "payroll/<int:year>/salary-check/<int:pk>/print/",
        views.salary_check_print,
        name="salary_check_print",
    ),
    path(
        "payroll/<int:year>/salary-check/<int:pk>/resolution/",
        views.salary_resolution,
        name="salary_resolution",
    ),
    path("payroll/management-fee/", fee_views.agreements, name="agreements"),
    path("payroll/management-fee/new/", fee_views.agreement_form, name="agreement_create"),
    path("payroll/management-fee/<int:pk>/", fee_views.agreement_detail, name="agreement"),
    path("payroll/management-fee/<int:pk>/edit/", fee_views.agreement_form, name="agreement_edit"),
    path(
        "payroll/management-fee/<int:pk>/use-suggested/",
        fee_views.agreement_use_suggested,
        name="agreement_use_suggested",
    ),
    path(
        "payroll/management-fee/<int:pk>/print/", fee_views.agreement_print, name="agreement_print"
    ),
    path(
        "payroll/management-fee/<int:pk>/<int:year>/calculation/",
        fee_views.calculation_print,
        name="calculation_print",
    ),
    path(
        "payroll/management-fee/<int:pk>/<int:year>/<int:month>/charge/",
        fee_views.charge_create,
        name="charge_create",
    ),
    path(
        "payroll/management-fee/charges/<int:pk>/remove/",
        fee_views.charge_remove,
        name="charge_remove",
    ),
    path("payroll/management-fee/<int:pk>/<int:year>/review/", fee_views.review, name="review"),
    path(
        "payroll/management-fee/<int:pk>/<int:year>/review/print/",
        fee_views.review_print,
        name="review_print",
    ),
]
