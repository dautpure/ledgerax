"""Screens for the products and services catalogue."""

from __future__ import annotations

from django.contrib import messages
from django.db.models import QuerySet, RestrictedError
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST

from ledgerax.books.chart import ensure_chart
from ledgerax.catalog.forms import ItemForm
from ledgerax.catalog.models import Item
from ledgerax.catalog.services import add_suggested_items
from ledgerax.web.access import company_view, shell


def _items(request: HttpRequest) -> QuerySet[Item]:
    """Items of the active company.

    Args:
        request: The current request.

    Returns:
        A queryset with rates and accounts loaded.
    """
    return Item.objects.filter(company=request.company).select_related(  # type: ignore[attr-defined]
        "sales_tax_rate", "purchase_tax_rate", "revenue_account", "expense_account"
    )


@company_view("items")
def items(request: HttpRequest) -> HttpResponse:
    """List products and services, optionally filtered.

    Args:
        request: GET with optional ``show`` (``sold``, ``bought`` or ``inactive``)
            and ``q`` (name search).

    Returns:
        The catalogue page.
    """
    qs = _items(request)
    show = request.GET.get("show", "")
    if show == "inactive":
        qs = qs.filter(is_active=False)
    else:
        qs = qs.filter(is_active=True)
        if show == "sold":
            qs = qs.filter(is_sold=True)
        elif show == "bought":
            qs = qs.filter(is_purchased=True)
    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(name__icontains=q)
    context = {"items": list(qs), "show": show, "q": q, "has_any": _items(request).exists()}
    return shell(request, "catalog/items.html", context, "items")


def _form(request: HttpRequest, item: Item | None) -> HttpResponse:
    """Shared create/edit screen for an item.

    Args:
        request: GET or POST.
        item: The item to edit, or None to add one.

    Returns:
        The form, or a redirect to the list.
    """
    company = request.company  # type: ignore[attr-defined]
    ensure_chart(company)
    form = ItemForm(request.POST or None, instance=item, company=company)
    if request.method == "POST" and form.is_valid():
        obj = form.save(commit=False)
        if item is None:
            obj.company = company
            obj.account_id = company.account_id
        obj.save()
        messages.success(request, f"{obj} saved.")
        return redirect("catalog:items")
    return shell(request, "catalog/item_form.html", {"form": form, "item": item}, "items")


@company_view("items")
def create(request: HttpRequest) -> HttpResponse:
    """Add a product or service.

    Args:
        request: GET or POST.

    Returns:
        The form, or a redirect to the list.
    """
    return _form(request, None)


@company_view("items")
def edit(request: HttpRequest, pk: int) -> HttpResponse:
    """Edit a product or service, including its default tax rates.

    Args:
        request: GET or POST.
        pk: Item id.

    Returns:
        The form, or a redirect to the list.
    """
    return _form(request, get_object_or_404(_items(request), pk=pk))


@company_view("items")
@require_POST
def delete(request: HttpRequest, pk: int) -> HttpResponse:
    """Delete an item, or switch it off if documents use it.

    Args:
        request: POST.
        pk: Item id.

    Returns:
        A redirect to the list.
    """
    item = get_object_or_404(_items(request), pk=pk)
    try:
        item.delete()
        messages.success(request, f"{item} deleted.")
    except RestrictedError:
        item.is_active = False
        item.save(update_fields=["is_active"])
        messages.info(request, f"{item} is used on documents, so it was switched off instead.")
    return redirect("catalog:items")


@company_view("items")
@require_POST
def suggest(request: HttpRequest) -> HttpResponse:
    """Add the suggested starting items.

    Args:
        request: POST.

    Returns:
        A redirect to the list.
    """
    added = add_suggested_items(request.company)  # type: ignore[attr-defined]
    if added:
        messages.success(request, f"Added {added} suggested items. Edit them to fit your business.")
    else:
        messages.info(request, "You already have all suggested items.")
    return redirect("catalog:items")
