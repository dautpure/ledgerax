"""Contacts: VAT defaults from country, cleaning, and isolation."""

import pytest
from django.core.exceptions import ValidationError

from ledgerax.core.rls import tenant_context
from ledgerax.crm.models import Contact, ContactPerson


def test_vat_defaults_follow_country(books):
    assert books["customer"].sales_vat_code == "S21"
    assert books["eu_customer"].sales_vat_code == "SEU" and books["eu_customer"].is_eu_business
    assert books["eu_supplier"].purchase_vat_code == "PEU"
    us = Contact(name="Acme Inc", country="US")
    assert us.sales_vat_code == "SEX" and us.purchase_vat_code == "PIM"
    consumer = Contact(name="Herr Muller", country="DE")
    assert consumer.sales_vat_code == "S21"


def test_clean_normalises_and_requires_a_role():
    c = Contact(name="x", country="de", vat_number="de 123.456.789", is_customer=False)
    with pytest.raises(ValidationError):
        c.clean()
    assert c.country == "DE" and c.vat_number == "DE123456789"


def test_address_lines(books):
    c = books["eu_customer"]
    c.address_line, c.postal_code, c.city = "Hauptstrasse 1", "10115", "Berlin"
    assert c.address_lines == ["Hauptstrasse 1", "10115 Berlin", "DE"]


def test_contacts_are_isolated(books):
    ContactPerson.objects.create(contact=books["customer"], name="Jan")
    with tenant_context(books["beta"].pk):
        assert not Contact.objects.exists() and not ContactPerson.objects.exists()
