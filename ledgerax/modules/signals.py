"""Adding data for a module switches that module on.

Someone who adds an employee, a property or a vehicle clearly needs the
module, so the company's switch turns on by itself (it never turns off by
itself: switching off is always a person's choice).
"""

from __future__ import annotations

from typing import Any

from django.db.models import Model
from django.db.models.signals import post_save
from django.dispatch import receiver

from ledgerax.tenancy.models import Company

#: ``app_label.ModelName`` -> the company switch that model's rows need.
SWITCH_FOR_MODEL = {
    "payroll.Employee": "has_employees",
    "assettax.Property": "has_property_vehicles",
    "assettax.Vehicle": "has_property_vehicles",
}


@receiver(post_save)
def switch_on_module(sender: type[Model], instance: Any, created: bool, **kwargs: Any) -> None:
    """Turn the company's switch on when the first row of a module is added.

    Args:
        sender: The model class saved.
        instance: The saved row.
        created: True for a new row.
        **kwargs: Signal extras (``raw`` is True while loading fixtures).
    """
    if not created or kwargs.get("raw"):
        return
    switch = SWITCH_FOR_MODEL.get(sender._meta.label)
    if switch is None:
        return
    cached = instance._state.fields_cache.get("company")
    if cached is not None:
        setattr(cached, switch, True)
    changed = Company.objects.filter(pk=instance.company_id, **{switch: False}).update(
        **{switch: True}
    )
    if changed and switch == "has_employees":
        from ledgerax.compliance.models import ComplianceProfile

        ComplianceProfile.objects.filter(company_id=instance.company_id).update(runs_payroll=True)
