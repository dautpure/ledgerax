"""Screens for customers, suppliers and their contact people."""

from __future__ import annotations

from django.contrib import messages
from django.db.models import Q, QuerySet
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST

from ledgerax.crm.forms import ContactForm, ContactPersonForm
from ledgerax.crm.models import Contact, ContactPerson
from ledgerax.web.access import company_view, shell


def _contacts(request: HttpRequest) -> QuerySet[Contact]:
    """Contacts of the active company.

    Args:
        request: The current request.

    Returns:
        A queryset limited to ``request.company``.
    """
    return Contact.objects.filter(company=request.company)  # type: ignore[attr-defined]


def _list(request: HttpRequest, role: str) -> HttpResponse:
    """List customers or suppliers with search and an archived filter.

    Args:
        request: GET with optional ``q`` and ``archived``.
        role: ``customers`` or ``suppliers``.

    Returns:
        The list page.
    """
    qs = _contacts(request).filter(
        **{"is_customer" if role == "customers" else "is_supplier": True}
    )
    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(
            Q(name__icontains=q)
            | Q(email__icontains=q)
            | Q(city__icontains=q)
            | Q(vat_number__icontains=q)
            | Q(kvk_number__icontains=q)
        )
    archived = request.GET.get("archived") == "1"
    contacts = list(qs.filter(is_active=not archived))
    if role == "customers":
        from ledgerax.sales.credit import credit_checks

        checks = credit_checks(contacts)
        for contact in contacts:
            contact.credit = checks[contact.pk]  # type: ignore[attr-defined]
    return shell(
        request,
        "crm/list.html",
        {
            "contacts": contacts,
            "role": role,
            "q": q,
            "archived": archived,
        },
        role,
    )


@company_view("customers")
def customers(request: HttpRequest) -> HttpResponse:
    """List the active company's customers.

    Args:
        request: The current request.

    Returns:
        The customer list.
    """
    return _list(request, "customers")


@company_view("suppliers")
def suppliers(request: HttpRequest) -> HttpResponse:
    """List the active company's suppliers.

    Args:
        request: The current request.

    Returns:
        The supplier list.
    """
    return _list(request, "suppliers")


@company_view("customers")
def create(request: HttpRequest) -> HttpResponse:
    """Add a customer or supplier.

    Args:
        request: GET (``?role=supplier`` pre-ticks supplier) or POST.

    Returns:
        The form, or a redirect to the new contact.
    """
    is_supplier = request.GET.get("role") == "supplier"
    initial = {"is_customer": not is_supplier, "is_supplier": is_supplier, "country": "NL"}
    if not is_supplier:
        from ledgerax.sales.layout import settings_for

        initial["payment_terms_days"] = settings_for(request.company).default_payment_days  # type: ignore[attr-defined]
    form = ContactForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        contact = form.save(commit=False)
        contact.company = request.company  # type: ignore[attr-defined]
        contact.account_id = contact.company.account_id
        contact.save()
        messages.success(request, f"{contact} added.")
        return redirect("crm:detail", pk=contact.pk)
    active = "suppliers" if is_supplier else "customers"
    return shell(request, "crm/form.html", {"form": form, "contact": None}, active)


@company_view("customers")
def detail(request: HttpRequest, pk: int) -> HttpResponse:
    """Show a contact with its people, documents and unbilled time.

    Args:
        request: The current request.
        pk: Contact id.

    Returns:
        The detail page.
    """
    contact = get_object_or_404(_contacts(request), pk=pk)
    from ledgerax.sales.credit import credit_check
    from ledgerax.timesheets.services import unbilled

    unbilled_time = list(unbilled(request.company, contact))  # type: ignore[attr-defined]
    context = {
        "contact": contact,
        "credit": credit_check(contact) if contact.is_customer else None,
        "people": contact.people.all(),
        "person_form": ContactPersonForm(),
        "invoices": contact.invoices.order_by("-issue_date", "-id")[:10],
        "bills": contact.bills.order_by("-bill_date", "-id")[:10],
        "unbilled_hours": sum(e.hours for e in unbilled_time),
        "unbilled_amount": sum(e.amount for e in unbilled_time),
    }
    active = "customers" if contact.is_customer else "suppliers"
    return shell(request, "crm/detail.html", context, active)


@company_view("customers")
def edit(request: HttpRequest, pk: int) -> HttpResponse:
    """Edit a customer or supplier.

    Args:
        request: GET or POST.
        pk: Contact id.

    Returns:
        The form, or a redirect to the contact.
    """
    contact = get_object_or_404(_contacts(request), pk=pk)
    form = ContactForm(request.POST or None, instance=contact)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"{contact} saved.")
        return redirect("crm:detail", pk=contact.pk)
    active = "customers" if contact.is_customer else "suppliers"
    return shell(request, "crm/form.html", {"form": form, "contact": contact}, active)


@company_view("customers")
@require_POST
def person_create(request: HttpRequest, pk: int) -> HttpResponse:
    """Add a contact person to a customer or supplier.

    Args:
        request: POST with the person form.
        pk: Contact id.

    Returns:
        A redirect back to the contact.
    """
    contact = get_object_or_404(_contacts(request), pk=pk)
    form = ContactPersonForm(request.POST)
    if form.is_valid():
        person = form.save(commit=False)
        person.contact = contact
        person.save()
        messages.success(request, f"{person} added.")
    else:
        messages.error(request, "Give the person at least a name and a valid e-mail address.")
    return redirect("crm:detail", pk=contact.pk)


@company_view("customers")
@require_POST
def person_delete(request: HttpRequest, pk: int) -> HttpResponse:
    """Remove a contact person.

    Args:
        request: POST.
        pk: Contact person id.

    Returns:
        A redirect back to the contact.
    """
    person = get_object_or_404(
        ContactPerson.objects.filter(contact__company=request.company),  # type: ignore[attr-defined]
        pk=pk,
    )
    contact_id = person.contact_id
    person.delete()
    messages.success(request, f"{person} removed.")
    return redirect("crm:detail", pk=contact_id)
