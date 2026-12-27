"""Invoice designs, logo upload, language of the print and the settings screen."""

import datetime as dt
import io
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from PIL import Image

from ledgerax.core.rls import tenant_context
from ledgerax.sales.forms import LOGO_BOX, InvoiceForm
from ledgerax.sales.layout import settings_for
from ledgerax.sales.models import Invoice, InvoiceLine, InvoiceSettings
from ledgerax.sales.services import create_credit_note, finalise
from ledgerax.sales.texts import country_name, format_amount, format_date, format_number, vat_note

URL = "sales:settings"


def _login(client, user, company):
    """Sign a user in with a company active."""
    client.force_login(user)
    session = client.session
    session["active_company_id"] = company.pk
    session.save()
    return client


@pytest.fixture
def owner(client, books):
    """Alice (owner) with Acme Ops active."""
    return _login(client, books["alice"], books["company"])


def _invoice(books, contact="customer", vat_code="S21", **extra):
    """A final invoice of 10 x EUR 125."""
    company = books["company"]
    inv = Invoice.objects.create(
        account=company.account,
        company=company,
        contact=books[contact],
        issue_date=dt.date(2026, 11, 2),
        **extra,
    )
    InvoiceLine.objects.create(
        invoice=inv, description="Advice", quantity=10, unit_price=Decimal("125"), vat_code=vat_code
    )
    return finalise(inv)


def _picture(fmt="PNG", size=(1600, 400)):
    """An uploaded picture."""
    out = io.BytesIO()
    Image.new("RGB", size, "red").save(out, fmt)
    return SimpleUploadedFile(f"logo.{fmt.lower()}", out.getvalue())


def _data(**extra):
    """Valid settings form data."""
    return {
        "template": "modern",
        "accent": "#047857",
        "footer_nl": "Bedankt!",
        "footer_en": "Thank you!",
        "default_payment_days": 14,
        **extra,
    }


def _print(client, inv):
    """The printed page."""
    return client.get(reverse("sales:print", args=[inv.pk])).content.decode()


def test_dutch_customer_gets_a_dutch_invoice(owner, books):
    inv = _invoice(books)
    page = _print(owner, inv)
    assert inv.language == "nl" and '<html lang="nl">' in page
    for part in ("Factuur aan", "Vervaldatum", "14 dagen", "16-11-2026", "€ 1.512,50"):
        assert part in page
    assert "Btw 21% over € 1.250,00" in page and "Subtotal" not in page


def test_foreign_customer_gets_an_english_invoice(owner, books):
    company = books["company"]
    company.address_line, company.city = "Dam 1", "Amsterdam"
    company.save()
    inv = _invoice(books, "eu_customer", "SEU")
    page = _print(owner, inv)
    assert inv.language == "en"
    for part in ("Bill to", "Germany", "The Netherlands", "2 December 2026", "€ 1,250.00"):
        assert part in page
    assert "VAT reverse-charged, intra-Community supply" in page and "Vervaldatum" not in page


def test_reverse_charge_remark_is_translated(owner, books):
    books["eu_customer"].invoice_language = "nl"
    books["eu_customer"].save()
    page = _print(owner, _invoice(books, "eu_customer", "SEU"))
    assert "Btw verlegd, intracommunautaire prestatie" in page and "Duitsland" in page
    assert vat_note("My own remark", "nl") == "My own remark"


def test_language_is_kept_and_credit_note_follows_the_invoice(owner, books):
    inv = _invoice(books)
    books["customer"].invoice_language = "en"
    books["customer"].save()
    note = create_credit_note(inv)
    assert Invoice.objects.get(pk=inv.pk).language == note.language == "nl"
    assert note.notes == f"Creditfactuur voor factuur {inv.number}."
    page = _print(owner, finalise(note))
    assert "Creditfactuur" in page and "€ -1.512,50" in page and "Wij verzoeken" not in page


def test_draft_follows_a_newly_picked_customer(books):
    company = books["company"]
    draft = Invoice.objects.create(
        account=company.account, company=company, contact=books["customer"]
    )
    data = {"contact": books["eu_customer"].pk, "issue_date": "2026-11-02", "language": "nl"}
    form = InvoiceForm(data, instance=draft, company=company)
    assert form.is_valid() and form.save().language == "en"
    data = {"contact": books["customer"].pk, "issue_date": "2026-11-02", "language": "nl"}
    form = InvoiceForm(data, instance=draft, company=company)
    assert form.is_valid() and form.save().language == "nl"  # picked by hand


def test_formats():
    assert format_amount(Decimal("-1234567.5"), "en") == "€ -1,234,567.50"
    assert format_number(Decimal("7.50"), "nl") == "7,5"
    assert format_number(Decimal("100.00"), "en") == "100"
    assert format_number(Decimal("0.00"), "en") == "0"
    assert format_date(dt.date(2026, 4, 3), "en") == "3 April 2026"
    assert country_name("BE", "nl") == "België" and country_name("ZZ", "en") == "ZZ"


@pytest.mark.parametrize("template", InvoiceSettings.Template.values)
def test_every_design_has_the_required_details_and_the_qr_code(owner, books, template):
    company = books["company"]
    company.iban, company.kvk_number = "NL91ABNA0417164300", "12345678"
    company.vat_number, company.address_line = "NL123456789B01", "Dam 1"
    company.save()
    InvoiceSettings.objects.create(account=company.account, company=company, template=template)
    inv = _invoice(books)
    page = _print(owner, inv)
    for part in (inv.number, company.name, "Dam 1", "12345678", "NL123456789B01", "Klant B.V."):
        assert part in page
    assert "Scan en betaal" in page and "<svg" in page


def test_owner_saves_design_and_logo(owner, books):
    r = owner.post(reverse(URL), _data(logo_file=_picture("JPEG")))
    assert r.status_code == 302
    design = settings_for(books["company"])
    assert design.pk and design.account_id == books["company"].account_id
    with Image.open(io.BytesIO(bytes(design.logo))) as logo:
        assert logo.format == "PNG" and logo.width <= LOGO_BOX[0] and logo.height <= LOGO_BOX[1]
    page = _print(owner, _invoice(books))
    assert "data:image/png;base64," in page and "#047857" in page and "Bedankt!" in page
    # Saving again without a file keeps the logo; the tick box removes it.
    owner.post(reverse(URL), _data())
    assert settings_for(books["company"]).logo
    owner.post(reverse(URL), _data(remove_logo="on"))
    assert not settings_for(books["company"]).logo


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        ({"logo_file": SimpleUploadedFile("x.svg", b"<svg/>")}, "Use a PNG, JPG or WebP"),
        ({"logo_file": SimpleUploadedFile("x.png", b"\x89PNG\r\n\x1a\nbroken")}, "Use a PNG"),
        ({"logo_file": SimpleUploadedFile("x.png", b"0" * 5_300_000)}, "larger than 5 MB"),
        ({"accent": "red;}"}, "Use a colour such as"),
    ],
)
def test_bad_input_is_refused(owner, books, extra, message):
    r = owner.post(reverse(URL), _data(**extra))
    assert r.status_code == 200 and message in r.content.decode()
    assert not InvoiceSettings.objects.exists()


def test_members_see_but_cannot_change_the_design(client, books):
    bob = _login(client, books["bob"], books["company"])
    page = bob.get(reverse(URL)).content.decode()
    assert "Only owners can change it" in page
    assert bob.post(reverse(URL), _data()).status_code == 403
    assert "Change design" not in _print(bob, _invoice(books))


def test_preview_shows_unsaved_changes_and_ignores_bad_ones(owner, books):
    url = reverse("sales:settings_preview")
    r = owner.get(url, {"template": "modern", "accent": "#b91c1c", "language": "en"})
    page = r.content.decode()
    assert r["X-Frame-Options"] == "SAMEORIGIN" and "#b91c1c" in page and "Bill to" in page
    page = owner.get(url, {"accent": "red;}</style>", "language": "xx"}).content.decode()
    assert "red;}" not in page and "Factuur aan" in page
    assert not InvoiceSettings.objects.exists() and not Invoice.objects.exists()


def test_light_colours_keep_text_readable():
    light, dark = InvoiceSettings(accent="#fde047"), InvoiceSettings(accent="#1e3a8a")
    assert light.text_on_accent == light.accent_text == "#111827"
    assert dark.text_on_accent == "#ffffff" and dark.accent_text == "#1e3a8a"


def test_design_is_isolated(books):
    company = books["company"]
    InvoiceSettings.objects.create(account=company.account, company=company)
    with tenant_context(books["beta"].pk):
        assert not InvoiceSettings.objects.exists()
    with tenant_context(company.account_id):
        assert InvoiceSettings.objects.count() == 1


def test_every_standard_vat_remark_has_dutch_wording():
    """A Dutch invoice never prints a standard remark in English."""
    from ledgerax.books.vat import RULES
    from ledgerax.sales.texts import vat_note

    for rule in RULES.values():
        if rule.invoice_note:
            assert vat_note(rule.invoice_note, "nl") != rule.invoice_note, rule.code
