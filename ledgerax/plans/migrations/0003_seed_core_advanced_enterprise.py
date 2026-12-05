"""Create the Core, Advanced and Enterprise plans and their features.

The person agreed three plans, each including everything in the one below.
Features that are not built yet are created with ``is_available=False`` so
plans can list them as "coming soon". Rows are matched by ``code`` and only
created when missing, so edits made later in platform admin are kept.
Customer accounts without a plan get the smallest plan that fits their
companies and users, so no existing account starts over its limits. Prices start at € 0 until
the platform admin sets them. Data only (expand/contract safe).
"""

from django.db import migrations

# (code, name, description, available now)
CORE = [
    ("customers", "Customers and contacts", "Keep customers, suppliers and their contacts.", True),
    ("items", "Products and services", "Reusable items with a default price, tax rate and account.", True),
    ("tax_rates", "Tax rates", "Per-company VAT rates, including custom rates.", True),
    ("invoices", "Invoices and credit notes", "Send invoices and credit notes, with PDF.", True),
    ("timesheets", "Timesheets to invoice", "Record hours and turn them into an invoice.", True),
    ("bills", "Bills and expenses", "Record supplier bills and expenses.", True),
    ("general_ledger", "General ledger", "Chart of accounts, journal and reports.", True),
    ("bank_import", "Bank statement upload and matching", "Upload bank CSV files and match lines.", True),
    ("vat_return", "Quarterly VAT return and ICP", "Prepare the btw return and ICP listing (no filing).", True),
    ("ai_assistant", "AI assistant", "Ask questions about your books in plain language.", False),
]
ADVANCED = [
    ("group_structure", "Group structure", "Holding and subsidiaries with ownership shares.", True),
    ("vat_unity", "VAT unity (btw-eenheid)", "One combined VAT return for a fiscal unity.", True),
    ("accountant_access", "Accountant access and company roles", "Invite your accountant; roles per company.", True),
    ("customer_login_as", "Log in as (read-only)", "Customer admins can view the app as one of their users.", True),
    ("receipt_capture", "Receipt capture", "Snap or upload receipts and turn them into expenses.", False),
    ("payment_links", "Payment links", "Let customers pay an invoice online.", False),
    ("sms", "SMS notifications", "Reminders and alerts by text message.", False),
    ("compliance_calendar", "Compliance calendar", "Deadlines for VAT, annual accounts, payroll and more.", False),
    ("live_bank_feed", "Live bank link", "Bank transactions arrive automatically.", False),
]
ENTERPRISE = [
    ("payroll", "Salary and DGA payroll", "Payroll including the director-shareholder salary.", False),
    ("peppol", "Peppol e-invoicing", "Send and receive e-invoices over Peppol.", False),
    ("year_end_close", "Year-end close", "Close the year and prepare annual accounts.", False),
    ("dividend_fiscal_unity", "Dividend and fiscal unity workflows", "Dividend decisions, tax and fiscal unity.", False),
    ("audit_log", "Full audit log", "See who changed what and when.", True),
    ("priority_support", "Priority support and onboarding", "Faster answers and help getting started.", True),
]
# (code, name, max companies, max users, features, sort order, default)
PLANS = [
    ("core", "Core", 1, 2, CORE, 10, True),
    ("advanced", "Advanced", 5, 10, CORE + ADVANCED, 20, False),
    ("enterprise", "Enterprise", None, None, CORE + ADVANCED + ENTERPRISE, 30, False),
]


def forward(apps, schema_editor):
    Feature = apps.get_model("plans", "Feature")
    Plan = apps.get_model("plans", "Plan")
    Account = apps.get_model("tenancy", "Account")
    Company = apps.get_model("tenancy", "Company")
    AccountUser = apps.get_model("tenancy", "AccountUser")

    order = 0
    for code, name, description, available in CORE + ADVANCED + ENTERPRISE:
        order += 10
        Feature.objects.get_or_create(
            code=code,
            defaults={
                "name": name,
                "description": description,
                "is_available": available,
                "sort_order": order,
            },
        )
    for code, name, companies, users, features, sort, default in PLANS:
        plan, created = Plan.objects.get_or_create(
            code=code,
            defaults={
                "name": name,
                "max_companies": companies,
                "max_users": users,
                "sort_order": sort,
            },
        )
        if created:
            plan.features.set(Feature.objects.filter(code__in=[f[0] for f in features]))
        if default and not Plan.objects.filter(is_default=True).exists():
            plan.is_default = True
            plan.save(update_fields=["is_default"])

    tiers = list(Plan.objects.filter(code__in=["core", "advanced", "enterprise"]).order_by("sort_order"))
    with schema_editor.connection.cursor() as cur:
        cur.execute("SELECT current_setting('app.rls_bypass', true)")
        previous = cur.fetchone()[0] or ""
        cur.execute("SELECT set_config('app.rls_bypass', 'on', false)")
    try:
        for account in Account.objects.filter(plan__isnull=True):
            companies = Company.objects.filter(account=account).count()
            users = AccountUser.objects.filter(account=account).count()
            account.plan = next(
                (
                    p
                    for p in tiers
                    if (p.max_companies is None or companies <= p.max_companies)
                    and (p.max_users is None or users <= p.max_users)
                ),
                tiers[-1],
            )
            account.save(update_fields=["plan"])
    finally:
        with schema_editor.connection.cursor() as cur:
            cur.execute("SELECT set_config('app.rls_bypass', %s, false)", [previous])


class Migration(migrations.Migration):
    """Seed the three plans and their features."""

    dependencies = [
        ("plans", "0002_plan_tiers"),
        ("tenancy", "0008_existing_user_as_customer_admin"),
    ]

    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
