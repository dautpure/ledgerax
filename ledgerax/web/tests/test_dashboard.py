"""Dashboard greeting, getting-started checklist and admin console theme."""

import pytest

from ledgerax.web.onboarding import greeting, setup_steps


@pytest.mark.parametrize(
    ("hour", "expected"),
    [
        (5, "Good morning"),
        (11, "Good morning"),
        (12, "Good afternoon"),
        (18, "Good evening"),
        (2, "Good evening"),
    ],
)
def test_greeting(hour, expected):
    assert greeting(hour) == expected


def test_setup_steps_follow_real_data(two_tenants):
    company = two_tenants["acme_ops"]
    company.kvk_number, company.vat_number = "", ""
    steps = setup_steps(company, member_count=1)
    assert [s.done for s in steps] == [False, False, False, False, False]
    company.kvk_number, company.vat_number = "12345678", "NL123456789B01"
    steps = setup_steps(company, member_count=2)
    assert [s.done for s in steps[:2]] == [True, True]
    assert steps[3].url_name == "bank:upload" and not steps[3].done
    assert steps[4].url_name == "compliance:settings" and not steps[4].done
    assert steps[2].url_name == "sales:create" and not steps[2].done
    assert setup_steps(company, member_count=2, invoices=1)[2].done


def test_dashboard_shows_checklist(client, two_tenants):
    client.force_login(two_tenants["alice"])
    html = client.get("/").content.decode()
    assert "Set-up" in html
    assert "of 5 done" in html
    assert "Next:" in html


def test_admin_console_uses_theme(client):
    from ledgerax.users.models import User

    admin = User.objects.create_superuser("root@example.com", "x" * 14)
    client.force_login(admin)
    html = client.get("/platform/").content.decode()
    assert "css/admin-theme.css" in html
    assert "dark_mode.css" not in html
    assert "Platform administration" in html


def _as_alice_in_ops(client, two_tenants):
    """Sign Alice in with Acme Ops as the active company."""
    client.force_login(two_tenants["alice"])
    session = client.session
    session["active_company_id"] = two_tenants["acme_ops"].pk
    session.save()


def test_dashboard_lists_upcoming_obligations(client, two_tenants):
    """The card shows the compliance calendar's next deadlines, not a placeholder."""
    from ledgerax.compliance.models import ComplianceTask

    _as_alice_in_ops(client, two_tenants)
    html = client.get("/").content.decode()
    company = two_tenants["acme_ops"]
    tasks = ComplianceTask.objects.filter(company=company, status=ComplianceTask.Status.OPEN)
    assert tasks.exists()
    assert "No deadlines tracked yet" not in html
    assert tasks.order_by("due_date")[0].title in html
    assert "Open calendar" in html


def test_dashboard_obligations_empty_state(client, two_tenants):
    """With every deadline handled the card says so and points to the settings."""
    from ledgerax.compliance.models import ComplianceTask

    _as_alice_in_ops(client, two_tenants)
    client.get("/")
    ComplianceTask.objects.filter(company=two_tenants["acme_ops"]).update(
        status=ComplianceTask.Status.SKIPPED
    )
    html = client.get("/").content.decode()
    assert "Nothing due in the coming year" in html


def test_free_cash_and_actions():
    from decimal import Decimal

    from ledgerax.reserves.services import Part, Reserve
    from ledgerax.web.figures import actions_needed, free_cash

    figures = {
        "bank": Decimal("47893.56"),
        "payable": {"open": Decimal("12707.55"), "overdue": Decimal("11751.46")},
        "receivable": {"open": Decimal("100"), "overdue": Decimal("0")},
    }

    def reserve(vat, tax=Decimal("0"), moved=Decimal("0")):
        """A reserve with these amounts."""
        parts = [Part("vat", "VAT", "Q4 2026", vat, ""), Part("tax", "IB", "2026", tax, "")]
        return Reserve(tuple(parts), Decimal("0"), moved, None, "IB/Zvw")

    vat = Decimal("4227.84")
    assert free_cash(figures, reserve(vat)).net == Decimal("30958.17")
    assert free_cash(figures, reserve(vat, Decimal("5000"))).net == Decimal("25958.17")
    # Money that already left the bank for the savings account is not taken off twice...
    moved = free_cash(figures, reserve(vat, Decimal("5000"), Decimal("3000")))
    assert (moved.set_aside, moved.net) == (Decimal("3000"), Decimal("28958.17"))
    # ...and more savings than tax don't make free cash.
    assert free_cash(figures, reserve(vat, moved=Decimal("9000"))).net == Decimal("35186.01")
    actions = actions_needed(figures, overdue_obligations=2)
    assert [a.link_text for a in actions] == ["Open calendar", "Review bills"]
    assert actions[1].text == "€ 11.751,46 in supplier bills is overdue"
    assert actions_needed({**figures, "payable": {"open": 0, "overdue": 0}}, 0) == []


def test_dashboard_layout_blocks(client, two_tenants):
    _as_alice_in_ops(client, two_tenants)
    html = client.get("/").content.decode()
    assert "Free cash vs. reserved liabilities" in html
    assert "Net available cash" in html
    assert "Recent activity" in html


def test_dashboard_layout_is_the_same_whatever_the_setup(client, two_tenants):
    """No block appears or disappears with the set-up state (person, 2026-12-06)."""
    _as_alice_in_ops(client, two_tenants)
    before = client.get("/").content.decode()
    company = two_tenants["acme_ops"]
    company.kvk_number, company.vat_number = "12345678", "NL123456789B01"
    company.save()
    after = client.get("/").content.decode()
    for html in (before, after):
        assert html.count('class="card') == before.count('class="card')
        assert "Set up Acme" not in html
