"""The help center and academy screens, search and the contextual Help button."""

import json

import pytest
from django.core.management import call_command
from django.urls import reverse

from ledgerax.users.models import User


@pytest.fixture
def owner(client, books):
    """Alice (owner of Acme Ops) signed in with Acme Ops active."""
    client.force_login(books["alice"])
    session = client.session
    session["active_company_id"] = books["company"].pk
    session.save()
    return client


def test_help_needs_sign_in(client, db):
    """Anonymous visitors are sent to the sign-in page."""
    response = client.get(reverse("help:index"))
    assert response.status_code == 302
    assert "/login" in response["Location"]


def test_help_home_lists_sections_and_links_the_academy(owner):
    """The home page shows every section and the academy card."""
    response = owner.get(reverse("help:index"))
    body = response.content.decode()
    assert response.status_code == 200
    assert "Bookkeeping" in body and "Accounting" in body and "Payroll and DGA" in body
    assert reverse("help:academy") in body
    assert reverse("help:page", args=["invoices"]) in body


def test_help_page_renders_process_steps_and_courses(owner):
    """A page shows its sections, the page index and the matching course."""
    response = owner.get(reverse("help:page", args=["invoices"]))
    body = response.content.decode()
    assert response.status_code == 200
    assert "What it is for" in body
    assert 'href="#how-to-do-it-in-ledgerax"' in body
    assert "Learn it in the Academy" in body
    assert reverse("help:course", args=["invoicing"]) in body
    assert 'href="/help/credit-notes/"' in body  # Markdown link rewritten


def test_unknown_pages_are_404(owner):
    """Typos in the URL give a normal 404."""
    assert owner.get(reverse("help:page", args=["nope"])).status_code == 404
    assert owner.get(reverse("help:course", args=["nope"])).status_code == 404
    assert owner.get(reverse("help:lesson", args=["vat", "nope"])).status_code == 404


def test_search_full_page_and_htmx_partial(owner):
    """Typing in the search box swaps only the results list."""
    url = reverse("help:index") + "?q=btw"
    full = owner.get(url).content.decode()
    assert "result" in full and "VAT returns" in full and "<aside" in full
    partial = owner.get(url, HTTP_HX_REQUEST="true", HTTP_HX_TARGET="help-results")
    body = partial.content.decode()
    assert "VAT returns" in body and "<aside" not in body


def test_academy_course_and_lesson_navigation(owner):
    """Courses list their lessons; lessons link to the previous and next one."""
    academy = owner.get(reverse("help:academy")).content.decode()
    assert "Ledgerax Academy" in academy and "DGA in a holding structure" in academy
    course = owner.get(reverse("help:course", args=["vat"])).content.decode()
    assert "Start course" in course and "How VAT works" in course
    first = owner.get(reverse("help:lesson", args=["vat", "01-how-vat-works"])).content.decode()
    assert "Lesson 1 of 6" in first and "Course overview" in first
    assert reverse("help:lesson", args=["vat", "02-rates-and-reverse-charge"]) in first
    last = owner.get(
        reverse("help:lesson", args=["vat", "06-correct-a-filed-return"])
    ).content.decode()
    assert "Finish" in last and "<details>" in last


def test_help_button_opens_the_page_for_the_screen(owner):
    """The top bar's Help button is contextual."""
    body = owner.get(reverse("sales:invoices")).content.decode()
    assert 'id="screen-help"' in body
    assert 'href="/help/invoices/" class="btn btn-ghost btn-sm" id="screen-help"' in body
    body = owner.get(reverse("bank:transactions")).content.decode()
    assert 'href="/help/bank/" class="btn btn-ghost btn-sm" id="screen-help"' in body


def test_sidebar_has_a_help_section(owner):
    """Help center and Academy are in the sidebar for every user."""
    body = owner.get(reverse("web:dashboard")).content.decode()
    assert "Help center" in body and reverse("help:academy") in body


def test_help_works_without_an_account(client, db):
    """Someone waiting for approval can still read the help."""
    user = User.objects.create_user(email="waiting@example.com", password="x" * 12)
    client.force_login(user)
    assert client.get(reverse("help:page", args=["sign-up"])).status_code == 200
    assert client.get(reverse("help:academy")).status_code == 200


def test_export_help_command(tmp_path, db):
    """The export writes one JSON object per document."""
    out = tmp_path / "help.jsonl"
    call_command("export_help", output=str(out))
    rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    kinds = {r["kind"] for r in rows}
    assert kinds == {"help", "course", "lesson"}
    assert all(r["text"] and r["title"] for r in rows)
