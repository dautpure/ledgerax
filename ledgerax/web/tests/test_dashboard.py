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
    assert "Set up Acme" in html
    assert "of 5 done" in html


def test_admin_console_uses_theme(client):
    from ledgerax.users.models import User

    admin = User.objects.create_superuser("root@example.com", "x" * 14)
    client.force_login(admin)
    html = client.get("/platform/").content.decode()
    assert "css/admin-theme.css" in html
    assert "dark_mode.css" not in html
    assert "Platform administration" in html
