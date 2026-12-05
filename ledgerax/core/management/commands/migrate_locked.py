"""``manage.py migrate_locked``: run migrations safely from every new container.

ECS starts a short-lived ``migrate`` container before the web container in
each task. Several tasks can start at once, so this command takes a
PostgreSQL advisory lock first: one container migrates, the others wait and
then find nothing left to do. It runs with the RLS bypass so data migrations
see every tenant, and then (optionally) makes sure the restricted runtime
database role exists with the right grants.
"""

from __future__ import annotations

import os
from typing import Any

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import connection
from psycopg import sql

from ledgerax.core.rls import bypass_rls

#: Arbitrary constant identifying the Ledgerax migration lock.
MIGRATION_LOCK_ID = 7_201_026


class Command(BaseCommand):
    """Apply migrations under an advisory lock and set up the app database role."""

    help = "Run migrations under a PostgreSQL advisory lock, then ensure the app DB role."

    def add_arguments(self, parser: CommandParser) -> None:
        """Define ``--app-role``.

        Args:
            parser: The argument parser.
        """
        parser.add_argument(
            "--app-role",
            default=os.environ.get("APP_DB_USER", ""),
            help="Runtime role to create/grant (password from APP_DB_PASSWORD).",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Lock, migrate, grant, unlock.

        Args:
            *args: Unused.
            **options: Parsed options.
        """
        with connection.cursor() as cur:
            self.stdout.write("Waiting for migration lock...")
            cur.execute("SELECT pg_advisory_lock(%s)", [MIGRATION_LOCK_ID])
        try:
            with bypass_rls():
                call_command("migrate", interactive=False, verbosity=options.get("verbosity", 1))
            if options["app_role"]:
                ensure_app_role(options["app_role"], os.environ.get("APP_DB_PASSWORD", ""))
                self.stdout.write(f"App role {options['app_role']} is ready.")
        finally:
            with connection.cursor() as cur:
                cur.execute("SELECT pg_advisory_unlock(%s)", [MIGRATION_LOCK_ID])


def ensure_app_role(role: str, password: str) -> None:
    """Create or update the runtime role the web app connects as.

    The role can read and write data but cannot change the schema, is not a
    superuser and has no BYPASSRLS, so row-level security always applies.

    Args:
        role: Role name, e.g. ``ledgerax_app``.
        password: Password to set; required.

    Raises:
        CommandError: If no password is given.
    """
    if not password:
        raise CommandError("APP_DB_PASSWORD must be set to create the app role")
    ident = sql.Identifier(role)
    with connection.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [role])
        if cur.fetchone():
            # Only a superuser may touch SUPERUSER/BYPASSRLS on an existing
            # role, and RDS has none; the role was created without them.
            cur.execute(
                sql.SQL("ALTER ROLE {} WITH LOGIN PASSWORD {}").format(ident, sql.Literal(password))
            )
        else:
            cur.execute(
                sql.SQL(
                    "CREATE ROLE {} LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE"
                    " PASSWORD {}"
                ).format(ident, sql.Literal(password))
            )
        for stmt in (
            "GRANT CONNECT ON DATABASE {db} TO {r}",
            "GRANT USAGE ON SCHEMA public TO {r}",
            "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {r}",
            "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {r}",
            "GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO {r}",
            "ALTER DEFAULT PRIVILEGES IN SCHEMA public"
            " GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {r}",
            "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO {r}",
        ):
            cur.execute(
                sql.SQL(stmt).format(db=sql.Identifier(connection.settings_dict["NAME"]), r=ident)
            )
