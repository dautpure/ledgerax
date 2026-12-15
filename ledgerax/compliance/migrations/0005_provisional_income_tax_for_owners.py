"""Switch the provisional income tax reminders on for existing eenmanszaken and VOFs.

Data only (expand/contract safe). Reverse does nothing.
"""

from django.db import migrations


def forward(apps, schema_editor):
    with schema_editor.connection.cursor() as cur:
        cur.execute("SELECT current_setting('app.rls_bypass', true)")
        previous = cur.fetchone()[0] or ""
        cur.execute("SELECT set_config('app.rls_bypass', 'on', false)")
    try:
        Profile = apps.get_model("compliance", "ComplianceProfile")
        Profile.objects.filter(company__legal_form__in=["eenmanszaak", "vof"]).update(
            provisional_income_tax=True
        )
    finally:
        with schema_editor.connection.cursor() as cur:
            cur.execute("SELECT set_config('app.rls_bypass', %s, false)", [previous])


class Migration(migrations.Migration):
    dependencies = [("compliance", "0004_complianceprofile_provisional_income_tax_and_more")]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
