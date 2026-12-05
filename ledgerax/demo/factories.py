"""factory_boy factories for demo and test data (Dutch locale)."""

from __future__ import annotations

import factory
from faker import Faker

from ledgerax.tenancy.models import Account, AccountUser, Company, Membership
from ledgerax.users.models import User

fake = Faker("nl_NL")


def kvk_number() -> str:
    """Return a random 8-digit KvK (Chamber of Commerce) number.

    Returns:
        Eight digits as text.
    """
    return fake.numerify("########")


def vat_number() -> str:
    """Return a random Dutch VAT number in the NL999999999B01 format.

    Returns:
        A syntactically valid (not checksum-valid) Dutch VAT id.
    """
    return f"NL{fake.numerify('#########')}B01"


class UserFactory(factory.django.DjangoModelFactory):
    """A demo user with a Dutch name and a non-routable e-mail address."""

    class Meta:
        model = User

    first_name = factory.LazyFunction(fake.first_name)
    last_name = factory.LazyFunction(fake.last_name)
    email = factory.Sequence(lambda n: f"demo.user{n}.{fake.lexify('????')}@demo.ledgerax.test")
    username = factory.SelfAttribute("email")
    is_demo = True
    password = factory.django.Password("ledgerax-demo")


class AccountFactory(factory.django.DjangoModelFactory):
    """A demo account named after a Dutch surname."""

    class Meta:
        model = Account

    name = factory.LazyFunction(lambda: f"{fake.last_name()} Group")
    is_demo = True


class CompanyFactory(factory.django.DjangoModelFactory):
    """A Dutch B.V. with KvK and VAT numbers."""

    class Meta:
        model = Company

    account = factory.SubFactory(AccountFactory)
    name = factory.LazyFunction(lambda: f"{fake.last_name()} {fake.word().capitalize()} B.V.")
    legal_form = Company.LegalForm.BV
    kvk_number = factory.LazyFunction(kvk_number)
    vat_number = factory.LazyFunction(vat_number)
    address_line = factory.LazyFunction(fake.street_address)
    postal_code = factory.LazyFunction(fake.postcode)
    city = factory.LazyFunction(fake.city)
    iban = factory.LazyFunction(fake.iban)


class AccountUserFactory(factory.django.DjangoModelFactory):
    """Links a user to an account."""

    class Meta:
        model = AccountUser

    account = factory.SubFactory(AccountFactory)
    user = factory.SubFactory(UserFactory)
    is_admin = False


class MembershipFactory(factory.django.DjangoModelFactory):
    """Gives a user a role in a company."""

    class Meta:
        model = Membership

    company = factory.SubFactory(CompanyFactory)
    user = factory.SubFactory(UserFactory)
    role = Membership.Role.MEMBER
