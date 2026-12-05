"""Make one of each account's own users its customer admin.

Migration 0007 created an extra ``admin@<account name>.com`` login per
account. Customers pay per user, so the customer admin is now one of the
account's existing users instead. For every account with such a generated
login this migration:

* makes the best existing user customer admin (the one who owns the most
  companies, then has the most company roles, then joined first);
* deletes the generated login, unless it is the account's only user (then it
  stays, so the account keeps an admin until the platform admin picks one).

A generated login is recognised by exactly what 0007 created: e-mail
``admin@….com``, first name "Admin", last name equal to the account name, and
no other account. Data only (expand/contract safe). Reverse does nothing.
"""

from django.db import migrations
from django.db.models import Count, Q


def forward(apps, schema_editor):
    Account = apps.get_model("tenancy", "Account")
    AccountUser = apps.get_model("tenancy", "AccountUser")
    with schema_editor.connection.cursor() as cur:
        cur.execute("SELECT current_setting('app.rls_bypass', true)")
        previous = cur.fetchone()[0] or ""
        cur.execute("SELECT set_config('app.rls_bypass', 'on', false)")
    try:
        _replace_generated_admins(Account, AccountUser)
    finally:
        with schema_editor.connection.cursor() as cur:
            cur.execute("SELECT set_config('app.rls_bypass', %s, false)", [previous])


def _replace_generated_admins(Account, AccountUser):
    for account in Account.objects.order_by("pk"):
        generated = [
            link
            for link in AccountUser.objects.filter(
                account=account,
                user__email__istartswith="admin@",
                user__email__iendswith=".com",
                user__first_name="Admin",
                user__last_name=account.name[:150],
            ).select_related("user")
            if AccountUser.objects.filter(user=link.user).count() == 1
        ]
        if not generated:
            continue
        gen_ids = {link.user_id for link in generated}
        owner = Q(user__memberships__account=account, user__memberships__role="owner")
        candidate = (
            AccountUser.objects.filter(account=account, user__is_active=True)
            .exclude(user_id__in=gen_ids)
            .annotate(
                owns=Count("user__memberships", filter=owner),
                roles=Count("user__memberships", filter=Q(user__memberships__account=account)),
            )
            .order_by("-owns", "-roles", "joined_at", "pk")
            .first()
        )
        if candidate is None:
            continue
        has_admin = AccountUser.objects.filter(account=account, is_admin=True).exclude(
            user_id__in=gen_ids
        )
        if not has_admin.exists():
            candidate.is_admin = True
            candidate.save(update_fields=["is_admin"])
        for link in generated:
            link.user.delete()


class Migration(migrations.Migration):
    dependencies = [("tenancy", "0007_customer_admins")]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
