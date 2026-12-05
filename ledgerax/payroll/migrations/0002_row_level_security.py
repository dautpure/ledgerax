"""Row-level security: payroll rows are visible only inside their own account."""

from django.db import migrations

from ledgerax.core.rls import enable_rls_sql

TABLES = [
    "payroll_payrollprofile",
    "payroll_employee",
    "payroll_payrun",
    "payroll_payslip",
    "payroll_salarycheck",
    "payroll_wkryear",
    "payroll_managementagreement",
    "payroll_managementfeecharge",
    "payroll_feereview",
]


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0001_rls_functions"),
        ("payroll", "0001_initial"),
    ]
    operations = [
        migrations.RunSQL(*enable_rls_sql(table, "account_id = ledgerax_current_account()"))
        for table in TABLES
    ]
