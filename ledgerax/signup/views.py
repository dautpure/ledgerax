"""Sign-up pages for new people and the join-request screen for customer admins."""

from __future__ import annotations

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from ledgerax.core.context_processors import signup_open
from ledgerax.core.rls import tenant_context
from ledgerax.plans.usage import check_plan_alert
from ledgerax.signup import services
from ledgerax.signup.forms import JoinDecisionForm, SignupForm
from ledgerax.signup.models import JoinRequest
from ledgerax.tenancy.models import Company
from ledgerax.web.access import can_write, shell
from ledgerax.web.team_views import customer_admin_view

#: Session key with what the "check your e-mail" page shows.
SENT_SESSION_KEY = "ledgerax_signup_sent"


def _require_open() -> None:
    """Stop when self sign-up is switched off.

    Raises:
        Http404: When sign-up is closed.
    """
    if not signup_open():
        raise Http404("Sign-up is closed.")


def signup(request: HttpRequest) -> HttpResponse:
    """Show the sign-up form and send the confirmation e-mail.

    Args:
        request: GET for the form, POST to sign up.

    Returns:
        The form, or a redirect to the "check your e-mail" page.
    """
    _require_open()
    if request.user.is_authenticated:
        return redirect("web:dashboard")
    form = SignupForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        if data.get("website"):  # honeypot: pretend it worked
            return redirect("signup:sent")
        record = services.register(
            email=data["email"],
            password=data["password1"],
            first_name=data["first_name"],
            last_name=data["last_name"],
            kvk_number=data["kvk_number"],
            company_name=data["company_name"].strip(),
            legal_form=data["legal_form"],
        )
        link = request.build_absolute_uri(
            reverse("signup:confirm", args=[services.make_token(record)])
        )
        services.send_confirmation(record, link)
        request.session[SENT_SESSION_KEY] = {
            "email": record.user.email,
            "known": form.match is not None,
            "company": form.match.company_name if form.match else record.company_name,
            "link": link if settings.LEDGERAX_ENV != "prod" else "",
        }
        return redirect("signup:sent")
    return render(request, "signup/signup.html", {"form": form})


def sent(request: HttpRequest) -> HttpResponse:
    """Tell the person to confirm their e-mail, and what happens next.

    Args:
        request: The incoming request.

    Returns:
        The "check your e-mail" page.
    """
    _require_open()
    info = request.session.get(SENT_SESSION_KEY) or {}
    return render(
        request,
        "signup/sent.html",
        {"info": info, "redirect_to": settings.LEDGERAX_EMAIL_REDIRECT_TO},
    )


def confirm(request: HttpRequest, token: str) -> HttpResponse:
    """Confirm the e-mail address, then start the account or the join request.

    The link opens a page with a button (POST), so mail scanners that open
    links don't confirm on the person's behalf.

    Args:
        request: GET for the page, POST to confirm.
        token: The signed token from the e-mail.

    Returns:
        The confirmation page, or a redirect into the app.
    """
    _require_open()
    record = services.signup_from_token(token)
    if record is None:
        return render(request, "signup/confirm.html", {"record": None}, status=400)
    if request.method != "POST":
        return render(request, "signup/confirm.html", {"record": record})
    result = services.confirm(record)
    user = record.user
    if result.join_request is not None:
        review = request.build_absolute_uri(
            reverse("signup:join_request", args=[result.join_request.pk])
        )
        with tenant_context(result.join_request.account_id, None):
            services.notify_admins(result.join_request, review)
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    request.session.pop(SENT_SESSION_KEY, None)
    if result.account is not None:
        messages.success(
            request,
            f"Welcome to Ledgerax. Your account for {result.company_name} is ready, "
            "and you are its customer admin.",
        )
    else:
        messages.success(
            request,
            f"Your e-mail address is confirmed. The administrator of {result.company_name} "
            "has your request, and you'll get an e-mail when they decide.",
        )
    return redirect("web:dashboard")


@customer_admin_view
def join_request(request: HttpRequest, pk: int) -> HttpResponse:
    """Let a customer admin approve or reject a request to join.

    On approval the admin ticks the companies (in their own account) the
    person may see; the company whose KvK number they typed is ticked first.

    Args:
        request: GET for the page, POST with ``action`` approve or reject.
        pk: The join request id.

    Returns:
        The review page, or a redirect to Users & access.
    """
    account = request.tenant.account  # type: ignore[attr-defined]
    item = get_object_or_404(
        JoinRequest.objects.select_related("user", "company", "decided_by"),
        pk=pk,
        account=account,
    )
    companies = list(Company.objects.filter(account=account).order_by("name"))
    form = JoinDecisionForm(
        request.POST or None,
        companies=companies,
        initial={"companies": [str(item.company_id)]},
    )
    if request.method == "POST" and item.status == JoinRequest.Status.PENDING:
        if not can_write(request):
            raise PermissionDenied("Read-only session.")
        sign_in = request.build_absolute_uri(reverse("login"))
        if request.POST.get("action") == "reject":
            services.reject(item, request.user)  # type: ignore[arg-type]
            services.notify_decision(item, [], sign_in)
            messages.success(request, f"Request from {item.user.email} rejected.")
            return redirect("web:users")
        if form.is_valid():
            try:
                granted = services.approve(
                    item,
                    request.user,  # type: ignore[arg-type]
                    form.company_ids(),
                    form.cleaned_data["role"],
                )
            except services.DecisionError as error:
                form.add_error("companies", str(error))
            else:
                services.notify_decision(item, granted, sign_in)
                check_plan_alert(account)
                names = ", ".join(c.name for c in granted)
                messages.success(request, f"{item.user.email} now has access to {names}.")
                return redirect("web:users")
    context = {
        "item": item,
        "form": form,
        "limit_warning": services.user_limit_warning(account),
    }
    return shell(request, "signup/join_request.html", context, "users")
