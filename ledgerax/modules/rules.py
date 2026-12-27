"""The rules that decide which modules a company sees.

Every company gets the core: dashboard, obligations timeline, purchases,
bank, ledger, documents, compliance calendar and settings. The rest follows

1. the **legal form**: an eenmanszaak or VOF pays income tax, so it gets
   the owner's screens (income tax, hours criterion, private account, the
   move to a BV) but no Vpb and no dividends; a BV and a holding have Vpb and
   dividends; every form closes its year (only BVs, holdings and stichtingen
   file the accounts at the KvK);
2. the **group**: once a holding owns another company in the account, the
   group structure and the management fee appear by themselves;
3. the company's **switches**, asked when the company is added and
   changeable in the company's settings: has employees, sells to customers,
   VAT, timesheets, property and vehicles;
4. **grants**: modules the platform admin switched on for this one company
   after a service request (:class:`~ledgerax.modules.models.ModuleGrant`).

Hidden is never deleted: data stays, and the module comes back as soon as a
rule or grant allows it. The rules are plain data (:data:`MODULES`) so the
company form can preview them in the browser with the same logic.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ledgerax.tenancy.models import Company

LF = Company.LegalForm

#: Legal forms taxed in Vpb with shareholders. ``other`` gets everything, so
#: nothing is lost for a form the rules don't know.
CORPORATE = frozenset({LF.BV, LF.HOLDING_BV, LF.OTHER})
#: Legal forms that file annual accounts at the KvK.
FILES_ACCOUNTS = frozenset({LF.BV, LF.HOLDING_BV, LF.STICHTING, LF.OTHER})
#: Legal forms whose profit is taxed in the owners' income tax.
INCOME_TAX = frozenset({LF.EENMANSZAAK, LF.VOF})
#: Legal forms that often have no commercial activity or VAT rights; the Add
#: company screen asks about these instead of assuming.
OPTIONAL_TRADE = frozenset({LF.HOLDING_BV, LF.STICHTING})

#: Switches a company can turn on or off, with the value that turns a module on.
SWITCHES = (
    "has_employees",
    "sells_to_customers",
    "vat_status",
    "uses_timesheets",
    "has_property_vehicles",
)


@dataclass(frozen=True)
class Module:
    """A part of Ledgerax that a company may or may not see.

    Attributes:
        code: Stable identifier, used on navigation items and grants.
        label: Name shown to people.
        forms: Legal forms it applies to; empty for every form.
        needs: Switch values that must all hold, e.g. ``{"has_employees": True}``.
        group: Only for companies in a group (a holding plus a subsidiary).
        why: One line on when it appears, shown next to hidden modules.
    """

    code: str
    label: str
    forms: frozenset[str] = field(default_factory=frozenset)
    needs: dict[str, object] = field(default_factory=dict)
    group: bool = False
    why: str = ""


MODULES: tuple[Module, ...] = (
    Module(
        "sales",
        "Sales: customers, quotes, invoices, credit notes",
        needs={"sells_to_customers": True},
        why="Switch on Sells to customers.",
    ),
    Module(
        "vat",
        "VAT returns",
        needs={"vat_status": Company.VatStatus.CHARGES},
        why="Set VAT to Charges VAT. Off with the KOR exemption or without VAT rights.",
    ),
    Module(
        "kor",
        "Small business scheme (KOR)",
        needs={"vat_status": Company.VatStatus.KOR},
        why="Set VAT to KOR: no VAT on invoices, no VAT returns, a turnover limit to watch.",
    ),
    Module(
        "timesheets",
        "Timesheets",
        needs={"uses_timesheets": True, "sells_to_customers": True},
        why="Switch on Timesheets (needs Sells to customers).",
    ),
    Module(
        "year_end",
        "Year-end & annual accounts",
        why="Every company closes its year; only a BV, holding or stichting files at the KvK.",
    ),
    Module(
        "income_tax",
        "Owner's income tax: IB estimate, hours criterion, private account",
        forms=INCOME_TAX,
        why="For an eenmanszaak or VOF: the profit is taxed in the owner's income tax.",
    ),
    Module(
        "bv_conversion",
        "Move the business into a BV",
        forms=INCOME_TAX,
        why="For an eenmanszaak or VOF that moves its business into a BV.",
    ),
    Module(
        "vpb",
        "Corporate tax (Vpb)",
        forms=CORPORATE,
        why="For a BV or holding: profit is taxed in Vpb.",
    ),
    Module(
        "dividends",
        "Dividends",
        forms=CORPORATE,
        why="For a BV or holding: shareholders and dividend tax.",
    ),
    Module(
        "property",
        "Property & vehicles",
        needs={"has_property_vehicles": True},
        why="Switch on Property & vehicles.",
    ),
    Module(
        "payroll",
        "Payroll: employees, pay runs, wage tax",
        needs={"has_employees": True},
        why="Switch on Has employees.",
    ),
    Module(
        "customary_salary",
        "Customary salary (DGA)",
        forms=CORPORATE,
        needs={"has_employees": True},
        why="For a BV or holding with a director-shareholder on the payroll.",
    ),
    Module(
        "group",
        "Group structure",
        group=True,
        why="Appears by itself once a holding owns another company in this account.",
    ),
    Module(
        "management_fee",
        "Management fee",
        forms=CORPORATE,
        group=True,
        why="Appears by itself for a BV or holding in a group.",
    ),
)

BY_CODE = {m.code: m for m in MODULES}


def rule_allows(
    module: Module, company: Company, *, in_group: bool, vat_status: str | None = None
) -> bool:
    """Tell whether the rules give a company a module (grants not counted).

    Args:
        module: The module.
        company: The company.
        in_group: Whether the company is in a group (passed in to save queries).
        vat_status: The VAT status that applies today, when the KOR dates
            decide it; the company's own switch when left out.

    Returns:
        True when the legal form, group and switches all allow it.
    """
    if module.forms and company.legal_form not in module.forms:
        return False
    if module.group and not in_group:
        return False
    values = {"vat_status": vat_status} if vat_status is not None else {}
    return all(values.get(k, getattr(company, k)) == v for k, v in module.needs.items())


def granted_codes(company: Company) -> set[str]:
    """Modules the platform admin switched on for this company.

    Args:
        company: The company.

    Returns:
        The module codes.
    """
    from ledgerax.modules.models import ModuleGrant

    return set(
        ModuleGrant.objects.filter(company=company, revoked_at__isnull=True).values_list(
            "module", flat=True
        )
    )


@dataclass(frozen=True)
class CompanyModules:
    """What one company sees.

    Attributes:
        enabled: Codes of modules it sees.
        granted: Codes it sees only because of a grant.
        hidden: Modules it does not see, in :data:`MODULES` order.
    """

    enabled: frozenset[str]
    granted: frozenset[str]
    hidden: tuple[Module, ...]

    def has(self, code: str) -> bool:
        """Tell whether a module is on; an empty code (core screens) always is.

        Args:
            code: A module code, or ``""``.

        Returns:
            True when the company sees it.
        """
        return not code or code in self.enabled


def modules_for(company: Company | None) -> CompanyModules:
    """Work out every module a company sees.

    Args:
        company: The company; ``None`` (no company yet) sees only the core.

    Returns:
        The enabled, granted and hidden modules.
    """
    if company is None or company.pk is None:
        return CompanyModules(frozenset(), frozenset(), MODULES)
    from ledgerax.vatschemes.status import status_on

    in_group = company.in_group
    status = status_on(company)
    by_rule = {
        m.code for m in MODULES if rule_allows(m, company, in_group=in_group, vat_status=status)
    }
    grants = granted_codes(company) & set(BY_CODE)
    enabled = by_rule | grants
    return CompanyModules(
        enabled=frozenset(enabled),
        granted=frozenset(grants - by_rule),
        hidden=tuple(m for m in MODULES if m.code not in enabled),
    )


def is_switchable(module: Module, company: Company, *, in_group: bool) -> bool:
    """Tell whether the company could turn a hidden module on with its own switches.

    Args:
        module: A module the company does not see.
        company: The company.
        in_group: Whether the company is in a group.

    Returns:
        True when only switches stand in the way (not the legal form or the group).
    """
    if module.forms and company.legal_form not in module.forms:
        return False
    return not (module.group and not in_group)


def defaults_for(legal_form: str) -> dict[str, object]:
    """Starting switches for a new company of a legal form.

    A holding or stichting starts without sales and VAT; every other form
    starts with them and with timesheets. "Has employees" has no default:
    the Add company screen asks it, because a BV may or may not have staff.

    Args:
        legal_form: A :class:`~ledgerax.tenancy.models.Company.LegalForm` value.

    Returns:
        Field values for the switches, without ``has_employees``.
    """
    trades = legal_form not in OPTIONAL_TRADE
    return {
        "sells_to_customers": trades,
        "vat_status": Company.VatStatus.CHARGES if trades else Company.VatStatus.NONE,
        "uses_timesheets": trades,
        "has_property_vehicles": False,
    }


def rules_as_data() -> list[dict[str, object]]:
    """The rules as JSON-ready data, for the live preview on the company form.

    Returns:
        One dict per module with ``code``, ``label``, ``forms``, ``needs`` and ``group``.
    """
    return [
        {
            "code": m.code,
            "label": m.label,
            "forms": sorted(m.forms),
            "needs": {k: str(v) if not isinstance(v, bool) else v for k, v in m.needs.items()},
            "group": m.group,
        }
        for m in MODULES
    ]
