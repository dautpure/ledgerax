"""Service requests: customers ask support for a module or anything else."""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect

from ledgerax.modules.forms import ServiceRequestForm
from ledgerax.modules.models import ServiceRequest
from ledgerax.modules.rules import BY_CODE
from ledgerax.modules.services import file_request
from ledgerax.web.access import can_write, shell


@login_required
def requests(request: HttpRequest) -> HttpResponse:
    """List the service requests for the companies the user can open.

    Args:
        request: The current request.

    Returns:
        The Service requests page.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    rows = list(
        ServiceRequest.objects.filter(company__in=tenant.companies)
        .select_related("company", "requested_by")
        .order_by("-created_at")
    )
    context = {"rows": rows, "may_file": bool(tenant.companies) and can_write(request)}
    return shell(request, "modules/requests.html", context, "support")


@login_required
def request_new(request: HttpRequest) -> HttpResponse:
    """File a new service request.

    ``?company=<id>&module=<code>`` prefill the form, as the Request buttons
    on a company's hidden modules do.

    Args:
        request: GET for the form, POST to file it.

    Returns:
        The form, or a redirect to the list after filing.

    Raises:
        PermissionDenied: In a read-only session or for a read-only role.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    if not tenant.companies or not can_write(request):
        raise PermissionDenied("You can't file service requests in this session.")
    initial: dict[str, object] = {"company": tenant.company}
    company_id = request.GET.get("company", "")
    if company_id.isdigit():
        initial["company"] = next((c for c in tenant.companies if c.pk == int(company_id)), None)
    module = request.GET.get("module", "")
    if module in BY_CODE:
        initial["module"] = module
        initial["subject"] = f"Please switch on {BY_CODE[module].label}"
    form = ServiceRequestForm(request.POST or None, initial=initial, companies=tenant.companies)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        req = file_request(
            data["company"],
            request.user,  # type: ignore[arg-type]
            subject=data["subject"],
            message=data["message"],
            module=data["module"],
        )
        messages.success(
            request, f"Request {req.number} sent. Support will reply here and by e-mail."
        )
        return redirect("modules:requests")
    return shell(request, "modules/request_form.html", {"form": form}, "support")
