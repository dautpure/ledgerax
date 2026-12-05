"""Phase 5 is built: payroll, including the director-shareholder salary."""

from django.db import migrations

CODES = ["payroll"]


def mark(apps, schema_editor, value: bool) -> None:
    """Set ``is_available`` on the phase 5 features.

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
    dependencies = [("plans", "0004_phase4_features_available")]
    operations = [migrations.RunPython(forward, backward)]
