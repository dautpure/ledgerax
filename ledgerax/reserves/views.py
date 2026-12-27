"""The tax set-aside screen: target, transfer details, and marking money as put aside."""

from __future__ import annotations

from django.contrib import messages
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.utils import timezone
from django.views.decorators.http import require_POST

from ledgerax.reserves import services
from ledgerax.reserves.forms import MoveForm, SettingForm
from ledgerax.reserves.models import ReserveMove, ReserveSetting
from ledgerax.web.access import company_view, shell
from ledgerax.web.templatetags.ui import eur


@company_view("dashboard")
def overview(request: HttpRequest) -> HttpResponse:
    """Show the target, what is put aside and the transfer to make.

    Args:
        request: GET, or POST with where the money is kept.

    Returns:
        The page, or a redirect after saving.
    """
    company = request.company  # type: ignore[attr-defined]
    setting = ReserveSetting.objects.filter(company=company).first()
    form = SettingForm(
        request.POST or None,
        instance=setting or services.suggested_setting(company),
    )
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Saved where the tax money is kept.")
        return redirect("reserves:overview")
    reserve = services.reserve_for(company, timezone.localdate())
    moves = ReserveMove.objects.filter(company=company).select_related("created_by")
    initial = {"seen": reserve.reserved}
    context = {
        "reserve": reserve,
        "details": [
            ("holder", "To", (setting and setting.holder) or company.name),
            ("iban", "Savings account", setting.iban if setting else ""),
            ("amount", "Amount", f"{reserve.to_transfer:.2f}".replace(".", ",")),
            ("text", "Description", reserve.description),
        ],
        "qr": services.transfer_code(reserve, reserve.to_transfer),
        "form": form,
        "put_form": MoveForm(initial={**initial, "amount": reserve.to_transfer or None}),
        "take_form": MoveForm(
            initial={**initial, "amount": reserve.surplus or None}, auto_id="id_take_%s"
        ),
        "moves": moves[:50],
        "gap": reserve.reserved - reserve.moved
        if setting and setting.kind == ReserveSetting.Kind.ACCOUNT
        else 0,
    }
    return shell(request, "reserves/overview.html", context, "dashboard")


@company_view("dashboard")
@require_POST
def move(request: HttpRequest) -> HttpResponse:
    """Mark an amount as put aside, or as taken back.

    Args:
        request: POST with ``amount``, ``seen`` and ``action`` (``put`` or ``take``).

    Returns:
        A redirect to the set-aside screen.
    """
    company = request.company  # type: ignore[attr-defined]
    form = MoveForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Enter an amount above zero.")
        return redirect("reserves:overview")
    take = request.POST.get("action") == "take"
    amount = form.cleaned_data["amount"]
    if not take and not ReserveSetting.objects.filter(company=company).exists():
        messages.error(request, "Choose first where you keep the tax money.")
        return redirect("reserves:overview")
    text = "Taken back" if take else services.reserve_for(company).description
    try:
        services.record_move(
            company,
            -amount if take else amount,
            text,
            request.user,  # type: ignore[arg-type]
            seen=form.cleaned_data["seen"],
            today=timezone.localdate(),
        )
    except services.ReserveError as exc:
        messages.error(request, str(exc))
    else:
        done = "taken back" if take else "marked as put aside"
        messages.success(request, f"{eur(amount)} {done}.")
    return redirect("reserves:overview")
