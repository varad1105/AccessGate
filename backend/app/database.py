from collections.abc import Iterator
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from app.config import get_database_url

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"


def open_app_connection() -> psycopg.Connection:
    connection = psycopg.connect(get_database_url(), row_factory=dict_row)
    try:
        # Drop owner/superuser privileges for runtime queries; commit keeps IDLE status for transactions.
        connection.execute("SET ROLE app_user")
        connection.commit()
    except Exception:
        connection.close()
        raise
    return connection


def get_db() -> Iterator[psycopg.Connection]:
    with open_app_connection() as connection:
        yield connection


def apply_migrations(connection: psycopg.Connection) -> None:
    connection.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations "
        "(version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
    )
    applied = {
        row[0]
        for row in connection.execute("SELECT version FROM schema_migrations").fetchall()
    }

    for migration_file in sorted(MIGRATIONS_DIR.glob("*.sql")):
        version = migration_file.name
        if version in applied:
            continue

        with connection.transaction():
            connection.execute(migration_file.read_text(encoding="utf-8"))
            connection.execute(
                "INSERT INTO schema_migrations (version) VALUES (%s)", (version,)
            )
