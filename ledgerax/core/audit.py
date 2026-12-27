"""Write audit events for tenancy changes and sign-ins.

The web middleware stores who is acting in :data:`current_actor`; model
signals then record creates, updates and deletes of the models listed in
:data:`AUDITED_MODELS` without each view having to remember to log.
"""

from __future__ import annotations

import contextvars
from dataclasses import dataclass
from typing import Any

from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
from django.core.exceptions import ObjectDoesNotExist
from django.db.models import Model
from django.db.models.signals import post_delete, post_save
from django.forms.models import model_to_dict
from django.http import HttpRequest

from ledgerax.core.rls import bypass_rls

#: Models whose changes are recorded automatically, as ``app_label.ModelName``.
AUDITED_MODELS = (
    "tenancy.Account",
    "tenancy.Company",
    "modules.ModuleGrant",
    "modules.ServiceRequest",
    "tenancy.AccountUser",
    "tenancy.Membership",
    "signup.JoinRequest",
    "crm.Contact",
    "recurring.RecurringInvoice",
    "sales.InvoiceSettings",
    "books.TaxRate",
    "catalog.Item",
    "books.LedgerAccount",
    "books.FiscalYear",
    "corporate.Shareholder",
    "corporate.Dividend",
    "corporate.VpbEstimate",
    "corporate.FiscalUnity",
    "compliance.ComplianceProfile",
    "vatschemes.VatScheme",
    "assettax.Property",
    "assettax.PropertyAssessment",
    "assettax.Vehicle",
    "fixedassets.FixedAsset",
    "mileage.Car",
    "mileage.Trip",
    "owner.IncomeTaxYear",
    "owner.PrivateUse",
    "owner.BvConversion",
    "payroll.PayrollProfile",
    "payroll.Employee",
    "payroll.SalaryCheck",
    "payroll.WkrBenefit",
    "payroll.ManagementAgreement",
    "payroll.FeeReview",
    "attachments.Folder",
    "receipts.InboundAddress",
    "reserves.ReserveSetting",
)

#: Personal fields that are never copied into the audit log, only marked as set.
MASKED_FIELDS = frozenset({"bsn", "iban"})


@dataclass(frozen=True)
class Actor:
    """Who is acting, for audit purposes.

    Attributes:
        user_id: The signed-in user, or None for system actions.
        ip_address: Client IP for web requests.
    """

    user_id: int | None = None
    ip_address: str | None = None


#: The actor of the current request or task. Set by the tenant middleware.
current_actor: contextvars.ContextVar[Actor] = contextvars.ContextVar(
    "ledgerax_current_actor",
    default=Actor(),  # noqa: B039 - Actor is frozen
)


def client_ip(request: HttpRequest) -> str | None:
    """Return the client IP, taking the AWS load balancer header into account.

    Args:
        request: The incoming request.

    Returns:
        The left-most ``X-Forwarded-For`` address, else ``REMOTE_ADDR``.
    """
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR")


def record(
    action: str,
    *,
    obj: Model | None = None,
    account_id: int | None = None,
    summary: str = "",
    changes: dict[str, Any] | None = None,
    actor: Actor | None = None,
) -> None:
    """Write one audit event.

    Args:
        action: Verb such as ``create``, ``login`` or ``demo.seed``.
        obj: The object acted on, if any. Its ``account_id`` is used when
            ``account_id`` is not given.
        account_id: Tenant of the event; None for platform events.
        summary: Human-readable description.
        changes: Field values to store with the event.
        actor: Who did it; defaults to :data:`current_actor`.
    """
    from ledgerax.core.models import AuditEvent

    actor = actor or current_actor.get()
    if account_id is None and obj is not None:
        if obj._meta.label == "tenancy.Account":
            account_id = obj.pk
        else:
            account_id = getattr(obj, "account_id", None)
    fields = {
        "account_id": account_id,
        "actor_id": actor.user_id,
        "action": action,
        "object_type": obj._meta.label_lower if obj is not None else "",
        "object_id": str(obj.pk) if obj is not None and obj.pk is not None else "",
        "summary": (summary or (_describe(obj) if obj is not None else ""))[:300],
        "changes": changes or {},
        "ip_address": actor.ip_address,
    }
    if account_id is None:
        # Platform events (sign-ins, account deletion) belong to no tenant, so
        # only the platform may write and read them.
        with bypass_rls():
            AuditEvent.objects.create(**fields)
    else:
        AuditEvent.objects.create(**fields)


def _describe(obj: Model) -> str:
    """Return ``str(obj)``, or "Model #pk" when that needs a row that is already gone.

    During a cascading delete a membership can be deleted after its company,
    so its ``__str__`` can no longer load the company.

    Args:
        obj: Any model instance.

    Returns:
        A short description.
    """
    try:
        return str(obj)
    except ObjectDoesNotExist:
        return f"{obj._meta.verbose_name} #{obj.pk}"


def _jsonable(obj: Model) -> dict[str, Any]:
    """Return the model's field values as JSON-safe primitives.

    Args:
        obj: Any model instance.

    Returns:
        Field name to value, with non-primitive values converted to strings.
        Personal numbers in :data:`MASKED_FIELDS` are replaced by "(set)".
    """
    out: dict[str, Any] = {}
    for key, value in model_to_dict(obj).items():
        if key in MASKED_FIELDS:
            out[key] = "(set)" if value else ""
            continue
        out[key] = value if isinstance(value, str | int | float | bool | type(None)) else str(value)
    return out


def _on_save(sender: type[Model], instance: Model, created: bool, **kwargs: Any) -> None:
    """Signal handler: record a create or update of an audited model.

    Args:
        sender: The model class.
        instance: The saved object.
        created: True for inserts.
        **kwargs: Other signal arguments (ignored).
    """
    if kwargs.get("raw"):
        return
    record("create" if created else "update", obj=instance, changes=_jsonable(instance))


def _on_delete(sender: type[Model], instance: Model, **kwargs: Any) -> None:
    """Signal handler: record a delete of an audited model.

    Args:
        sender: The model class.
        instance: The deleted object.
        **kwargs: Other signal arguments (ignored).
    """
    if instance._meta.label == "tenancy.Account":
        # The account row is gone, so this becomes a platform-level event.
        record(
            "delete",
            summary=f"Account {instance} (id {instance.pk}) deleted",
            changes=_jsonable(instance),
        )
        return
    record("delete", obj=instance, changes=_jsonable(instance))


def _on_login(sender: Any, request: HttpRequest, user: Any, **kwargs: Any) -> None:
    """Signal handler: record a successful sign-in.

    Args:
        sender: Signal sender.
        request: The login request.
        user: The user who signed in.
        **kwargs: Other signal arguments (ignored).
    """
    record("login", summary=f"{user} signed in", actor=Actor(user.pk, client_ip(request)))


def _on_logout(sender: Any, request: HttpRequest, user: Any, **kwargs: Any) -> None:
    """Signal handler: record a sign-out.

    Args:
        sender: Signal sender.
        request: The logout request.
        user: The user who signed out (may be None).
        **kwargs: Other signal arguments (ignored).
    """
    if user is not None:
        record("logout", summary=f"{user} signed out", actor=Actor(user.pk, client_ip(request)))


def _on_login_failed(
    sender: Any, credentials: dict[str, Any], request: Any = None, **kwargs: Any
) -> None:
    """Signal handler: record a failed sign-in (without the password).

    Args:
        sender: Signal sender.
        credentials: Submitted credentials; Django already masks secrets.
        request: The login request, if available.
        **kwargs: Other signal arguments (ignored).
    """
    username = str(credentials.get("username") or credentials.get("email") or "")[:200]
    ip = client_ip(request) if request is not None else None
    record("login_failed", summary=f"Failed sign-in for {username}", actor=Actor(None, ip))


def connect_signals() -> None:
    """Connect the audit handlers. Called once from ``CoreConfig.ready``."""
    from django.apps import apps

    for label in AUDITED_MODELS:
        model = apps.get_model(label)
        post_save.connect(_on_save, sender=model, dispatch_uid=f"audit-save-{label}")
        post_delete.connect(_on_delete, sender=model, dispatch_uid=f"audit-delete-{label}")
    user_logged_in.connect(_on_login, dispatch_uid="audit-login")
    user_logged_out.connect(_on_logout, dispatch_uid="audit-logout")
    user_login_failed.connect(_on_login_failed, dispatch_uid="audit-login-failed")
