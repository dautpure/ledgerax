"""Give every account its own admin@<name>.com customer admin.

Platform admins (staff users, such as info@forcelocker.com) no longer belong
to customer accounts: they work in the platform area and see customer data
only through a read-only "log in as" session. For every account this
migration:

* creates ``admin@<account name>.com`` (no usable password yet) and makes it
  the account's customer admin;
* copies any company roles a platform admin had in the account to that user;
* removes the platform admin's account links and company roles.

Data only, so the previous release keeps running (expand/contract). The
reverse step does nothing: removed links are recreated by hand if ever needed.
"""

import re

from django.contrib.auth.hashers import make_password
from django.db import migrations
from django.utils.text import slugify


def _base(name):
    name = re.sub(r"\(demo\)\s*$", "", name, flags=re.IGNORECASE)
    return slugify(name).replace("-", "")[:60] or "account"


def forward(apps, schema_editor):
    Account = apps.get_model("tenancy", "Account")
    AccountUser = apps.get_model("tenancy", "AccountUser")
    Membership = apps.get_model("tenancy", "Membership")
    User = apps.get_model("users", "User")
    with schema_editor.connection.cursor() as cur:
        cur.execute("SELECT current_setting('app.rls_bypass', true)")
        previous = cur.fetchone()[0] or ""
        cur.execute("SELECT set_config('app.rls_bypass', 'on', false)")
    try:
        _move_admins(Account, AccountUser, Membership, User)
    finally:
        with schema_editor.connection.cursor() as cur:
            cur.execute("SELECT set_config('app.rls_bypass', %s, false)", [previous])


def _move_admins(Account, AccountUser, Membership, User):
    platform_ids = set(
        User.objects.filter(is_staff=True).values_list("pk", flat=True)
    ) | set(User.objects.filter(is_superuser=True).values_list("pk", flat=True))
    for account in Account.objects.order_by("pk"):
        base, n = _base(account.name), 1
        while True:
            email = f"admin@{base}{n if n > 1 else ''}.com"
            user = User.objects.filter(email__iexact=email).first()
            if user is None or AccountUser.objects.filter(account=account, user=user).exists():
                break
            n += 1
        if user is None:
            user = User.objects.create(
                email=email,
                username=email,
                password=make_password(None),
                first_name="Admin",
                last_name=account.name[:150],
                is_demo=account.is_demo,
            )
        link, _ = AccountUser.objects.get_or_create(
            account=account, user=user, defaults={"is_admin": True}
        )
        if not link.is_admin:
            link.is_admin = True
            link.save(update_fields=["is_admin"])
        for m in Membership.objects.filter(account=account, user_id__in=platform_ids):
            Membership.objects.get_or_create(
                company_id=m.company_id,
                user=user,
                defaults={"role": m.role, "account_id": m.account_id},
            )
    Membership.objects.filter(user_id__in=platform_ids).delete()
    AccountUser.objects.filter(user_id__in=platform_ids).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("tenancy", "0006_alter_account_options_account_plan"),
        ("users", "0001_initial"),
    ]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
