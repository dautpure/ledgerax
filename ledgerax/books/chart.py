"""The default Dutch chart of accounts and helpers to find system accounts.

The numbering follows the common Dutch layout (0 fixed assets and equity,
1 current assets and liabilities, 4 costs, 7 cost of sales, 8 revenue), close
enough to the RGS reference scheme that an accountant recognises it. A
company gets this chart the first time its books are opened; accounts can be
added or switched off afterwards.
"""

from __future__ import annotations

from dataclasses import dataclass

from ledgerax.books.models import LedgerAccount
from ledgerax.books.vat import OSS_CODES, VatCode
from ledgerax.tenancy.impersonation import system_setup
from ledgerax.tenancy.models import Company

T = LedgerAccount.Type
LF = Company.LegalForm
#: Legal forms whose owners are taxed on the profit in their income tax.
OWNER_FORMS = frozenset({LF.EENMANSZAAK, LF.VOF})


@dataclass(frozen=True)
class AccountTemplate:
    """One row of the default chart.

    Attributes:
        code: Account number.
        name: Display name (English, with the Dutch term where it helps).
        type: Account type.
        system_key: Role the software relies on, if any.
        vat: Default VAT code.
        forms: Legal forms that get the account; empty for every form. The
            owner's capital and private accounts belong to a sole
            proprietorship or partnership only.
    """

    code: str
    name: str
    type: str
    system_key: str = ""
    vat: str = ""
    forms: frozenset[str] = frozenset()


DEFAULT_CHART: tuple[AccountTemplate, ...] = (
    AccountTemplate("0200", "Equipment and furniture (inventaris)", T.ASSET),
    AccountTemplate("0210", "Computers and software", T.ASSET),
    AccountTemplate("0300", "Participations (deelnemingen)", T.ASSET),
    AccountTemplate("0290", "Vehicles (vervoermiddelen)", T.ASSET),
    AccountTemplate("0500", "Share capital (geplaatst kapitaal)", T.EQUITY, "share_capital"),
    AccountTemplate("0510", "Share premium (agioreserve)", T.EQUITY, "share_premium"),
    AccountTemplate("0600", "Other reserves (overige reserves)", T.EQUITY, "retained_earnings"),
    AccountTemplate(
        "0700",
        "Owner's capital (ondernemingsvermogen)",
        T.EQUITY,
        "owner_capital",
        forms=OWNER_FORMS,
    ),
    AccountTemplate(
        "0710",
        "Private withdrawals (privé-opnamen)",
        T.EQUITY,
        "private_withdrawals",
        forms=OWNER_FORMS,
    ),
    AccountTemplate(
        "0720",
        "Private deposits (privé-stortingen)",
        T.EQUITY,
        "private_deposits",
        forms=OWNER_FORMS,
    ),
    AccountTemplate("1000", "Cash (kas)", T.ASSET, "cash"),
    AccountTemplate("1100", "Bank", T.ASSET, "bank"),
    AccountTemplate("1190", "Money in transit (kruisposten)", T.ASSET, "transit"),
    AccountTemplate("1300", "Accounts receivable (debiteuren)", T.ASSET, "receivables"),
    AccountTemplate("1400", "Input VAT (te vorderen btw)", T.ASSET, "vat_input"),
    AccountTemplate("1500", "VAT payable, high rate (btw hoog)", T.LIABILITY, "vat_high"),
    AccountTemplate("1505", "VAT payable, other rates (btw overig)", T.LIABILITY, "vat_other"),
    AccountTemplate("1510", "VAT payable, low rate (btw laag)", T.LIABILITY, "vat_low"),
    AccountTemplate(
        "1520", "VAT payable, reverse charge (btw verlegd)", T.LIABILITY, "vat_reverse"
    ),
    AccountTemplate("1525", "VAT payable, other EU countries (btw OSS)", T.LIABILITY, "vat_oss"),
    AccountTemplate("1530", "VAT settlement (af te dragen btw)", T.LIABILITY, "vat_settlement"),
    AccountTemplate("1600", "Accounts payable (crediteuren)", T.LIABILITY, "payables"),
    AccountTemplate(
        "1700", "Director's current account (rekening-courant DGA)", T.LIABILITY, "dga_current"
    ),
    AccountTemplate("1710", "Group companies current account", T.LIABILITY, "group_current"),
    AccountTemplate(
        "1750", "Dividend payable (te betalen dividend)", T.LIABILITY, "dividend_payable"
    ),
    AccountTemplate("1800", "Corporate income tax payable (Vpb)", T.LIABILITY, "vpb_payable"),
    AccountTemplate(
        "1810", "Dividend tax payable (dividendbelasting)", T.LIABILITY, "dividend_tax"
    ),
    AccountTemplate(
        "1820", "Wage tax and premiums payable (loonheffingen)", T.LIABILITY, "wage_tax"
    ),
    AccountTemplate("1830", "Net wages payable (netto lonen)", T.LIABILITY, "net_wages"),
    AccountTemplate(
        "1840", "Holiday allowance reserved (vakantiegeld)", T.LIABILITY, "holiday_reserve"
    ),
    AccountTemplate("1850", "Pension premiums payable", T.LIABILITY, "pension_payable"),
    AccountTemplate("1900", "Accrued liabilities", T.LIABILITY),
    AccountTemplate("4000", "Salaries and wages", T.EXPENSE, "salaries"),
    AccountTemplate("4010", "Employer premiums (sociale lasten)", T.EXPENSE, "social_charges"),
    AccountTemplate("4020", "Holiday allowance (vakantiegeld)", T.EXPENSE, "holiday_pay"),
    AccountTemplate("4030", "Pension costs (pensioenlasten)", T.EXPENSE, "pension_costs"),
    AccountTemplate(
        "4040", "Tax-free allowances and staff perks (WKR)", T.EXPENSE, "staff_allowances"
    ),
    AccountTemplate(
        "4050",
        "Management fees paid (managementvergoeding)",
        T.EXPENSE,
        "management_fee_expense",
        VatCode.PURCHASE_HIGH,
    ),
    AccountTemplate("4100", "Rent and housing", T.EXPENSE, vat=VatCode.PURCHASE_HIGH),
    AccountTemplate(
        "4110",
        "Property taxes (onroerendezaakbelasting)",
        T.EXPENSE,
        "property_tax",
        VatCode.PURCHASE_NONE,
    ),
    AccountTemplate("4200", "Car and travel costs", T.EXPENSE, "car_costs", VatCode.PURCHASE_HIGH),
    AccountTemplate(
        "4210", "Road tax (motorrijtuigenbelasting)", T.EXPENSE, "road_tax", VatCode.PURCHASE_NONE
    ),
    AccountTemplate(
        "4220",
        "Mileage allowance, private vehicles (kilometervergoeding)",
        T.EXPENSE,
        "km_allowance",
        VatCode.PURCHASE_NONE,
    ),
    AccountTemplate("4300", "Office costs", T.EXPENSE, vat=VatCode.PURCHASE_HIGH),
    AccountTemplate("4310", "Software and subscriptions", T.EXPENSE, vat=VatCode.PURCHASE_HIGH),
    AccountTemplate("4320", "Telephone and internet", T.EXPENSE, vat=VatCode.PURCHASE_HIGH),
    AccountTemplate("4400", "Marketing and sales costs", T.EXPENSE, vat=VatCode.PURCHASE_HIGH),
    AccountTemplate("4410", "Meals and representation", T.EXPENSE, vat=VatCode.PURCHASE_LOW),
    AccountTemplate("4500", "General costs", T.EXPENSE, "general_expense", VatCode.PURCHASE_HIGH),
    AccountTemplate("4510", "Accountancy and advice", T.EXPENSE, vat=VatCode.PURCHASE_HIGH),
    AccountTemplate("4520", "Insurance", T.EXPENSE, vat=VatCode.PURCHASE_NONE),
    AccountTemplate("4530", "Training and courses", T.EXPENSE, vat=VatCode.PURCHASE_HIGH),
    AccountTemplate(
        "4590",
        "Private use corrections (correctie privégebruik)",
        T.EXPENSE,
        "private_use",
        forms=OWNER_FORMS,
    ),
    AccountTemplate("4800", "Depreciation (afschrijvingen)", T.EXPENSE, "depreciation"),
    AccountTemplate("4900", "Bank charges", T.EXPENSE, vat=VatCode.PURCHASE_NONE),
    AccountTemplate("7000", "Cost of sales (inkoopwaarde)", T.EXPENSE, vat=VatCode.PURCHASE_HIGH),
    AccountTemplate("7100", "Subcontractors", T.EXPENSE, vat=VatCode.PURCHASE_HIGH),
    AccountTemplate("8000", "Revenue, 21%", T.REVENUE, "revenue", VatCode.SALES_HIGH),
    AccountTemplate("8010", "Revenue, 9%", T.REVENUE, vat=VatCode.SALES_LOW),
    AccountTemplate("8020", "Revenue, 0% and reverse charge", T.REVENUE, vat=VatCode.SALES_ZERO),
    AccountTemplate("8100", "Revenue, EU customers", T.REVENUE, vat=VatCode.SALES_EU),
    AccountTemplate("8110", "Revenue, EU consumers (OSS)", T.REVENUE, "revenue_oss"),
    AccountTemplate("8200", "Revenue, outside the EU", T.REVENUE, vat=VatCode.SALES_EXPORT),
    AccountTemplate(
        "8900",
        "Management fees (managementvergoeding)",
        T.REVENUE,
        "management_fee",
        VatCode.SALES_HIGH,
    ),
    AccountTemplate("8990", "Rounding differences (afrondingsverschillen)", T.REVENUE, "rounding"),
    AccountTemplate("9000", "Interest income and expense", T.REVENUE),
    AccountTemplate(
        "9100",
        "Income from participations (dividend)",
        T.REVENUE,
        "participation_income",
    ),
    AccountTemplate(
        "9500", "Corporate income tax (vennootschapsbelasting)", T.EXPENSE, "vpb_expense"
    ),
)

#: Revenue account code to use for each sales VAT code.
REVENUE_BY_VAT = {
    VatCode.SALES_HIGH: "8000",
    VatCode.SALES_LOW: "8010",
    VatCode.SALES_ZERO: "8020",
    VatCode.SALES_REVERSE_NL: "8020",
    VatCode.SALES_EXEMPT: "8020",
    VatCode.SALES_UNITY: "8020",
    VatCode.SALES_KOR: "8020",
    VatCode.SALES_EU: "8100",
    VatCode.SALES_EU_GOODS: "8100",
    VatCode.SALES_NON_EU_SERVICE: "8200",
    VatCode.SALES_EXPORT: "8200",
}


def ensure_chart(company: Company) -> int:
    """Give a company the default chart of accounts if it has none yet.

    Safe to call on every request to a ledger screen: it does nothing once
    the company has accounts. Missing system accounts are also added, so a
    company that started with an older chart picks up new required accounts.

    Args:
        company: The company whose books are opened.

    Returns:
        The number of accounts created.
    """
    with system_setup():
        return _ensure_chart(company)


def _ensure_chart(company: Company) -> int:
    """Do the work of :func:`ensure_chart`.

    Args:
        company: The company.

    Returns:
        The number of rows created.
    """
    existing = set(LedgerAccount.objects.filter(company=company).values_list("code", "system_key"))
    codes = {code for code, _ in existing}
    keys = {key for _, key in existing if key}
    wanted = [
        t
        for t in DEFAULT_CHART
        if (not t.forms or company.legal_form in t.forms)
        and ((not existing and t.code not in codes) or (t.system_key and t.system_key not in keys))
    ]
    new = [
        LedgerAccount(
            account_id=company.account_id,
            company=company,
            code=t.code if t.code not in codes else f"{t.code}9",
            name=t.name,
            type=t.type,
            system_key=t.system_key,
            default_vat_code=t.vat,
        )
        for t in wanted
    ]
    LedgerAccount.objects.bulk_create(new)
    return len(new)


def system_account(company: Company, key: str) -> LedgerAccount:
    """Return the account that plays a fixed role, creating the chart if needed.

    Args:
        company: The company.
        key: A ``system_key`` such as ``receivables`` or ``vat_high``.

    Returns:
        The ledger account.
    """
    try:
        return LedgerAccount.objects.get(company=company, system_key=key)
    except LedgerAccount.DoesNotExist:
        ensure_chart(company)
        return LedgerAccount.objects.get(company=company, system_key=key)


def revenue_account(company: Company, vat_code: str) -> LedgerAccount:
    """Pick the revenue account that matches a sales VAT code.

    Args:
        company: The company.
        vat_code: A sales VAT code.

    Returns:
        The account from :data:`REVENUE_BY_VAT`, or the system revenue account
        if the company removed that one.
    """
    if vat_code in OSS_CODES:
        return system_account(company, "revenue_oss")
    code = REVENUE_BY_VAT.get(VatCode(vat_code), "8000")
    found = LedgerAccount.objects.filter(company=company, code=code, is_active=True).first()
    return found or system_account(company, "revenue")
