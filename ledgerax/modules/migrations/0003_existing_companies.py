"""Fill in the company ID and switches for companies that existed before.

Nothing existing may disappear, so every company keeps every module it
showed before: sales, VAT and timesheets stay on (their database default),
"Has employees" is on when the company has employees or pays salary per its
compliance settings, and "Property & vehicles" is on when it has any. Data
only (expand/contract safe). Reverse does nothing.
"""

import secrets

from django.db import migrations

ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"


def forward(apps, schema_editor):
    with schema_editor.connection.cursor() as cur:
        cur.execute("SELECT current_setting('app.rls_bypass', true)")
        previous = cur.fetchone()[0] or ""
        cur.execute("SELECT set_config('app.rls_bypass', 'on', false)")
    try:
        _fill(apps)
    finally:
        with schema_editor.connection.cursor() as cur:
            cur.execute("SELECT set_config('app.rls_bypass', %s, false)", [previous])


def _fill(apps):
    Company = apps.get_model("tenancy", "Company")
    Employee = apps.get_model("payroll", "Employee")
    Profile = apps.get_model("compliance", "ComplianceProfile")
    Property = apps.get_model("assettax", "Property")
    Vehicle = apps.get_model("assettax", "Vehicle")
    used = set(Company.objects.exclude(reference=None).values_list("reference", flat=True))
    staff = set(Employee.objects.values_list("company_id", flat=True))
    staff |= set(Profile.objects.filter(runs_payroll=True).values_list("company_id", flat=True))
    assets = set(Property.objects.values_list("company_id", flat=True))
    assets |= set(Vehicle.objects.values_list("company_id", flat=True))
    for company in Company.objects.order_by("pk"):
        if not company.reference:
            ref = None
            while ref is None or ref in used:
                ref = "LX-" + "".join(secrets.choice(ALPHABET) for _ in range(6))
            used.add(ref)
            company.reference = ref
        company.has_employees = company.pk in staff
        company.has_property_vehicles = company.pk in assets
        company.save(update_fields=["reference", "has_employees", "has_property_vehicles"])


class Migration(migrations.Migration):
    dependencies = [
        ("modules", "0002_row_level_security"),
        ("payroll", "0003_wkr_benefits"),
        ("assettax", "0002_row_level_security"),
        ("compliance", "0003_alter_compliancetask_kind"),
    ]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
