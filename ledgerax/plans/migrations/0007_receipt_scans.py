"""Receipt capture is built: Core gets 50 AI scans a month, the others no limit.

Data only (expand/contract safe). Only plans that have no scan limit yet are
changed, so a limit set later in platform admin is kept on a re-run.
"""

from django.db import migrations

CORE_SCANS = 50


def forward(apps, schema_editor) -> None:
    """Mark receipt capture available, add it to Core and set Core's scan limit.

    Args:
        apps: Historical app registry.
        schema_editor: Unused.
    """
    Feature = apps.get_model("plans", "Feature")
    Plan = apps.get_model("plans", "Plan")
    feature = Feature.objects.filter(code="receipt_capture").first()
    if feature is not None:
        feature.is_available = True
        feature.description = "Snap, upload or e-mail receipts; they are read and booked for you."
        feature.save(update_fields=["is_available", "description"])
        for plan in Plan.objects.all():
            plan.features.add(feature)
    Plan.objects.filter(code="core", max_receipt_scans__isnull=True).update(
        max_receipt_scans=CORE_SCANS
    )


def backward(apps, schema_editor) -> None:
    """Mark receipt capture as coming soon again and take it off Core.

    Args:
        apps: Historical app registry.
        schema_editor: Unused.
    """
    Feature = apps.get_model("plans", "Feature")
    Plan = apps.get_model("plans", "Plan")
    feature = Feature.objects.filter(code="receipt_capture").first()
    if feature is not None:
        feature.is_available = False
        feature.save(update_fields=["is_available"])
        for plan in Plan.objects.filter(code="core"):
            plan.features.remove(feature)


class Migration(migrations.Migration):
    dependencies = [("plans", "0006_plan_max_receipt_scans")]
    operations = [migrations.RunPython(forward, backward)]
