from __future__ import annotations

import os
from pathlib import Path

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

MIGRATIONS = Path(__file__).with_name("migrations")
LOCK = 8321


def pool(url: str | None = None, size: int = 8) -> ConnectionPool:
    url = url or os.environ["DATABASE_URL"]
    made = ConnectionPool(url, min_size=1, max_size=size, kwargs={"row_factory": dict_row}, open=True)
    made.wait(30)
    return made


def migrate(pool: ConnectionPool) -> list[str]:
    """Runs the files that are missing, in order. The lock lets the server and the worker start together."""
    with pool.connection() as db:
        db.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK,))
        db.execute("CREATE TABLE IF NOT EXISTS migration (name text PRIMARY KEY, at timestamptz DEFAULT now())")
        done = {r["name"] for r in db.execute("SELECT name FROM migration")}
        new = [f for f in sorted(MIGRATIONS.glob("*.sql")) if f.name not in done]
        for file in new:
            db.execute(file.read_text("utf-8"))
            db.execute("INSERT INTO migration (name) VALUES (%s)", (file.name,))
        return [f.name for f in new]


def one(db: Connection, sql: str, *values) -> dict | None:
    return db.execute(sql, values).fetchone()


def rows(db: Connection, sql: str, *values) -> list[dict]:
    return db.execute(sql, values).fetchall()
