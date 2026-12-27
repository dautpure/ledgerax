"""Keep settings in step with the switches, file service requests and grant modules."""

from __future__ import annotations

import logging

from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone

from ledgerax.core.rls import bypass_rls
from ledgerax.modules.models import ModuleGrant, ServiceRequest
from ledgerax.modules.rules import BY_CODE
from ledgerax.tenancy.models import Company
from ledgerax.users.models import User

logger = logging.getLogger(__name__)


def sync_compliance(company: Company) -> None:
    """Make the compliance settings follow the company's "Has employees" switch.

    The calendar's wage tax deadlines follow ``runs_payroll``; the switch is
    the one place people set it now, so both always agree.

    Args:
        company: The company, just saved.
    """
    from ledgerax.compliance.calendar import profile_for

    profile = profile_for(company)
    if profile.runs_payroll != company.has_employees:
        profile.runs_payroll = company.has_employees
        profile.save(update_fields=["runs_payroll"])


def file_request(
    company: Company,
    user: User,
    *,
    subject: str,
    message: str = "",
    module: str = "",
    topic: str = "",
) -> ServiceRequest:
    """File a service request for a company and tell the platform admins.

    Must run inside the company's tenant context.

    Args:
        company: The company it is about.
        user: Who files it.
        subject: Short summary.
        message: The customer's words.
        module: Module code asked for, or empty.
        topic: A :class:`~ledgerax.modules.models.ServiceRequest.Topic`, or empty.

    Returns:
        The saved request.
    """
    req = ServiceRequest.objects.create(
        account_id=company.account_id,
        company=company,
        module=module if module in BY_CODE else "",
        topic=topic,
        subject=subject,
        message=message,
        requested_by=user,
    )
    with bypass_rls():
        to = sorted(
            User.objects.filter(is_staff=True, is_active=True)
            .exclude(email="")
            .values_list("email", flat=True)
        )
    if to:
        try:
            _mail_staff(req, company, user, subject, message, to)
        except Exception:  # the request is saved; a mail outage must not lose it
            logger.exception("Could not e-mail service request %s", req.number)
    return req


def _mail_staff(
    req: ServiceRequest, company: Company, user: User, subject: str, message: str, to: list[str]
) -> None:
    """E-mail the platform admins about a new service request.

    Args:
        req: The saved request.
        company: The company it is for.
        user: The person who filed it.
        subject: Short subject line.
        message: The customer's message.
        to: Platform admin addresses.
    """
    send_mail(
        f"Service request {req.number} from {company.name} ({company.reference})",
        "\n".join(
            [
                f"Company: {company.name}, company ID {company.reference}",
                f"Legal form: {company.get_legal_form_display()}",
                f"From: {user.email}",
                f"Module: {req.get_module_display() or '-'}",
                "",
                subject,
                "",
                message,
                "",
                "Handle it under Platform > Service requests.",
            ]
        ),
        None,
        to,
    )


def grant_module(
    company: Company,
    module: str,
    by: User | None,
    *,
    request: ServiceRequest | None = None,
    note: str = "",
) -> ModuleGrant:
    """Switch a module on for one company (platform admins only).

    Granting a module the company already has by grant returns that grant.
    A request linked to the grant is marked done.

    Args:
        company: The company.
        module: Module code from :data:`ledgerax.modules.rules.MODULES`.
        by: The platform admin.
        request: The service request that asked for it, if any.
        note: Why.

    Returns:
        The active grant.

    Raises:
        ValueError: For an unknown module code.
    """
    if module not in BY_CODE:
        raise ValueError(f"Unknown module {module!r}")
    with transaction.atomic():
        grant = ModuleGrant.objects.filter(
            company=company, module=module, revoked_at__isnull=True
        ).first()
        if grant is None:
            grant = ModuleGrant.objects.create(
                account_id=company.account_id,
                company=company,
                module=module,
                request=request,
                note=note,
                granted_by=by,
            )
        if request is not None and request.status == ServiceRequest.Status.OPEN:
            request.status = ServiceRequest.Status.DONE
            request.answered_by = by
            request.answered_at = timezone.now()
            if not request.answer:
                request.answer = f"{BY_CODE[module].label} is now switched on for {company.name}."
            request.save()
    return grant


def revoke_grant(grant: ModuleGrant) -> None:
    """Take a granted module away again; the grant stays as history.

    Args:
        grant: The active grant.
    """
    if grant.revoked_at is None:
        grant.revoked_at = timezone.now()
        grant.save(update_fields=["revoked_at"])
