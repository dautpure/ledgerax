"""PostgreSQL row-level security (RLS) context for tenant isolation.

Every tenant table has an ``account_id`` column and an RLS policy that only
returns rows whose ``account_id`` matches the session setting
``app.account_id``. The web middleware sets it per request; background jobs and
platform tools use :func:`tenant_context` or :func:`bypass_rls` explicitly.

The database functions used by the policies are created in the
``core.0001_rls_functions`` migration:

* ``ledgerax_current_account()``: the active account id, or NULL.
* ``ledgerax_current_user()``: the signed-in user id, or NULL.
* ``ledgerax_rls_bypass()``: True for platform tasks (migrations, admin
  console, demo-data tools). Never set for a normal tenant request.

Note that PostgreSQL superusers and roles with BYPASSRLS ignore policies
altogether; the app must run as an ordinary role (see ``migrate_locked``).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from django.db import connection

_SETTINGS = ("app.account_id", "app.user_id", "app.rls_bypass")


@dataclass(frozen=True)
class RlsContext:
    """The values RLS policies read for the current database session.

    Attributes:
        account_id: Active tenant account, or None for no tenant.
        user_id: Signed-in user, or None when anonymous.
        bypass: True to see every tenant's rows (platform tasks only).
    """

    account_id: int | None = None
    user_id: int | None = None
    bypass: bool = False


def _as_setting(value: object) -> str:
    """Convert a Python value to the text stored in a PostgreSQL setting.

    Args:
        value: An id, a bool or None.

    Returns:
        The string form; empty for None, "on"/"off" for booleans.
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        return "on" if value else "off"
    return str(value)


def set_context(ctx: RlsContext) -> None:
    """Apply an RLS context to the current database connection.

    The values are session-level (not transaction-local), so callers must
    restore the previous context afterwards; prefer :func:`tenant_context`.

    Args:
        ctx: The context to apply.
    """
    values = (ctx.account_id, ctx.user_id, ctx.bypass)
    with connection.cursor() as cur:
        cur.execute(
            "SELECT set_config(%s, %s, false), set_config(%s, %s, false),"
            " set_config(%s, %s, false)",
            [
                part
                for name, val in zip(_SETTINGS, values, strict=True)
                for part in (name, _as_setting(val))
            ],
        )


def get_context() -> RlsContext:
    """Read the RLS context currently applied to the database connection.

    Returns:
        The active context; an empty one when nothing has been set.
    """
    with connection.cursor() as cur:
        cur.execute(
            "SELECT current_setting('app.account_id', true), current_setting('app.user_id', true),"
            " current_setting('app.rls_bypass', true)"
        )
        account, user, bypass = cur.fetchone()
    return RlsContext(
        account_id=int(account) if account else None,
        user_id=int(user) if user else None,
        bypass=bypass == "on",
    )


@contextmanager
def tenant_context(
    account_id: int | None, user_id: int | None = None, *, bypass: bool = False
) -> Iterator[RlsContext]:
    """Run a block with the given tenant context and restore the previous one.

    Args:
        account_id: Account whose rows become visible.
        user_id: Signed-in user, which also makes their own memberships visible.
        bypass: See every tenant (platform tasks only).

    Yields:
        The context in force inside the block.
    """
    previous = get_context()
    ctx = RlsContext(account_id=account_id, user_id=user_id, bypass=bypass)
    set_context(ctx)
    try:
        yield ctx
    finally:
        set_context(previous)


@contextmanager
def bypass_rls() -> Iterator[RlsContext]:
    """Run a platform task that must see every tenant's rows.

    Use only for platform-level work: migrations, the admin console and
    demo-data tools. Never for a request made on behalf of a tenant user.

    Yields:
        The bypass context.
    """
    with tenant_context(None, None, bypass=True) as ctx:
        yield ctx


def enable_rls_sql(table: str, using: str) -> tuple[str, str]:
    """Build SQL that turns on forced RLS for a table with one policy.

    Args:
        table: Table name.
        using: Boolean SQL expression rows must satisfy (read and write). The
            bypass check is added automatically.

    Returns:
        A ``(forward_sql, reverse_sql)`` pair for ``migrations.RunSQL``.
    """
    policy = f"{table}_tenant_isolation"
    expr = f"(ledgerax_rls_bypass() OR ({using}))"
    forward = (
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;"
        f" ALTER TABLE {table} FORCE ROW LEVEL SECURITY;"
        f" CREATE POLICY {policy} ON {table} USING {expr} WITH CHECK {expr};"
    )
    reverse = (
        f"DROP POLICY IF EXISTS {policy} ON {table};"
        f" ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY;"
        f" ALTER TABLE {table} DISABLE ROW LEVEL SECURITY;"
    )
    return forward, reverse
