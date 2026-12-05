"""Phase 4 is built: compliance calendar, year-end close and dividend/fiscal unity workflows."""

from django.db import migrations

CODES = ["compliance_calendar", "year_end_close", "dividend_fiscal_unity"]


def mark(apps, schema_editor, value: bool) -> None:
    """Set ``is_available`` on the phase 4 features.

    Args:
        apps: Historical app registry.
        schema_editor: Unused.
        value: New value.
    """
    Feature = apps.get_model("plans", "Feature")
    Feature.objects.filter(code__in=CODES).update(is_available=value)


def forward(apps, schema_editor) -> None:
    """Mark the features available."""
    mark(apps, schema_editor, True)


def backward(apps, schema_editor) -> None:
    """Mark them coming soon again."""
    mark(apps, schema_editor, False)


class Migration(migrations.Migration):
    dependencies = [("plans", "0003_seed_core_advanced_enterprise")]
    operations = [migrations.RunPython(forward, backward)]
