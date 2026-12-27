"""The Invoice design screen: page design, logo, colour, closing text and default payment term."""

from __future__ import annotations

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_GET

from ledgerax.crm.models import Contact
from ledgerax.sales.forms import InvoiceSettingsForm
from ledgerax.sales.layout import sample_context, settings_for
from ledgerax.web.access import can_write, company_view, shell


def may_edit_design(request: HttpRequest) -> bool:
    """Whether the user may change the design: owners and customer admins, as for company details.

    Args:
        request: The current request.

    Returns:
        True when allowed.
    """
    return request.tenant.role in {"owner", "admin"} and can_write(request)  # type: ignore[attr-defined]


@company_view("invoice-settings")
def invoice_settings(request: HttpRequest) -> HttpResponse:
    """Show and change how the active company's invoices look.

    Args:
        request: GET to show the form, POST to save it.

    Returns:
        The page, or a redirect after saving.

    Raises:
        PermissionDenied: For a POST by someone who isn't an owner or customer admin.
    """
    may_edit = may_edit_design(request)
    if request.method == "POST" and not may_edit:
        raise PermissionDenied("Only owners and customer admins can change the invoice design.")
    design = settings_for(request.company)  # type: ignore[attr-defined]
    form = InvoiceSettingsForm(request.POST or None, request.FILES or None, instance=design)
    if not may_edit:
        for field in form.fields.values():
            field.disabled = True
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Invoice design saved.")
        return redirect("sales:settings")
    # A refused upload must not show as the current logo.
    saved = settings_for(request.company)  # type: ignore[attr-defined]
    return shell(
        request,
        "sales/settings.html",
        {
            "form": form,
            "saved": saved,
            "may_edit": may_edit,
            "languages": Contact.Language.choices,
        },
        "invoice-settings",
    )


@xframe_options_sameorigin
@company_view("invoice-settings")
@require_GET
def preview(request: HttpRequest) -> HttpResponse:
    """A sample invoice in the design being edited, shown in a frame on the settings screen.

    Args:
        request: GET with the form's current ``template``, ``accent``,
            ``footer_nl``, ``footer_en`` and ``default_payment_days``, and
            ``language``. Invalid values are ignored and nothing is saved.

    Returns:
        The printable page without its toolbar.
    """
    design = settings_for(request.company)  # type: ignore[attr-defined]
    form = InvoiceSettingsForm(request.GET, instance=settings_for(request.company))  # type: ignore[attr-defined]
    form.is_valid()
    for name in ("template", "accent", "footer_nl", "footer_en", "default_payment_days"):
        if name in request.GET and name in form.cleaned_data:
            setattr(design, name, form.cleaned_data[name])
    language = request.GET.get("language")
    if language not in Contact.Language.values:
        language = Contact.Language.DUTCH
    return render(
        request, "sales/print.html", {**sample_context(design, language), "is_preview": True}
    )
