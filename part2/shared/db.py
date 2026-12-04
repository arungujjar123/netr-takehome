"""SQLite access shared by every component (docs/INTERFACES.md section 3).

Owner: coordinator.

    conn = connect()                      # read-write, schema applied (idempotent)
    with transaction(conn):               # BEGIN IMMEDIATE ... COMMIT / ROLLBACK
        conn.execute(...)
    ro = connect(readonly=True)           # dashboard / ask-box / analytics

Connections run in autocommit mode (isolation_level=None), so the only
transactions are the explicit ones. The crawler relies on this: one
transaction per fetch attempt makes a hard kill safe (D-02, D-03).
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path

SCHEMA_PATH = Path(__file__).with_name("schema.sql")
SCHEMA_VERSION = 1

TABLES = (
    "stores", "keywords", "crawl_runs", "crawl_tasks", "fetch_log", "raw_responses",
    "serp_pages", "serp_rows", "query_coverage", "store_aliases", "day_trust", "check_results",
)


def _resolve(path) -> str:
    if path is None:
        from part2.shared.config import get_settings
        path = get_settings().db_path
    if str(path) == ":memory:":
        return ":memory:"
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    return str(p)


def connect(path=None, *, readonly: bool = False, apply_schema: bool = True) -> sqlite3.Connection:
    """Open the database. Read-write connections apply schema.sql (idempotent)."""
    target = _resolve(path)
    if readonly:
        if target == ":memory:":
            raise ValueError("a read-only connection needs a database file")
        uri = Path(target).resolve().as_uri() + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=30, isolation_level=None, check_same_thread=False)
    else:
        conn = sqlite3.connect(target, timeout=30, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=30000")
    if not readonly:
        conn.execute("PRAGMA synchronous=NORMAL")   # with WAL: durable across process kills
        if apply_schema:
            conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version != SCHEMA_VERSION:
                raise RuntimeError(f"schema version {version}, expected {SCHEMA_VERSION}")
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection):
    """BEGIN IMMEDIATE (takes the write lock up front), COMMIT on success, ROLLBACK on error."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")
