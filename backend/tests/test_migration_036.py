from __future__ import annotations

from pathlib import Path

from app.core import database
from app.services import service_events


def _migrate_to_035(env: Path) -> None:
    conn = database.connect(database.db_path(env))
    try:
        database._ensure_meta_table(conn)
        old = [(name, fn) for name, fn in database.MIGRATIONS if name < "036"]
        database._apply_pending(conn, old, [])
        conn.execute("INSERT INTO settings (key, value) VALUES ('keep_me', 'yes')")
    finally:
        conn.close()


def test_migration_adds_the_table_and_keeps_existing_rows(env: Path) -> None:
    _migrate_to_035(env)
    conn = database.connect(database.db_path(env))
    try:
        assert "service_events" not in {
            r["name"] for r in conn.execute("SELECT name FROM sqlite_master")
        }
        before = [tuple(r) for r in conn.execute("SELECT key, value FROM settings ORDER BY key")]
    finally:
        conn.close()

    assert database.run_migrations(env) == ["036_service_events"]

    conn = database.connect(database.db_path(env))
    try:
        after = [tuple(r) for r in conn.execute("SELECT key, value FROM settings ORDER BY key")]
        assert after == before
        assert conn.execute("SELECT COUNT(*) FROM service_events").fetchone()[0] == 0
    finally:
        conn.close()


def test_record_upserts_one_row_per_kind(env: Path) -> None:
    database.run_migrations(env)
    service_events.record(env, "llm", success=True, provider="p", model="m")
    service_events.record(env, "llm", success=False, provider="p", model="m", error=ValueError("x"))
    conn = database.connect(database.db_path(env))
    try:
        assert conn.execute("SELECT COUNT(*) FROM service_events").fetchone()[0] == 1
        last = service_events.last(conn, "llm")
    finally:
        conn.close()
    assert last["outcome"] == "failure"
    assert last["error_class"] == "ValueError"
