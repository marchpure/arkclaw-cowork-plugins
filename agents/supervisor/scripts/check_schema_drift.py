from __future__ import annotations

import re
import sqlite3
import sys
import tempfile
from pathlib import Path

SUPERVISOR_ROOT = Path(__file__).resolve().parents[1]
if str(SUPERVISOR_ROOT) not in sys.path:
    sys.path.insert(0, str(SUPERVISOR_ROOT))

from storage.sqlite_store import LocalSQLiteStore  # noqa: E402


def _objects(conn: sqlite3.Connection) -> dict[str, str]:
    rows = conn.execute(
        """
        SELECT type, name, tbl_name, sql
        FROM sqlite_master
        WHERE type IN ('table', 'index')
          AND name NOT LIKE 'sqlite_%'
        ORDER BY type, name
        """
    ).fetchall()
    out = {}
    for type_, name, tbl_name, sql in rows:
        normalized = re.sub(r"\s+", " ", (sql or "")).strip().lower()
        out[f"{type_}:{name}:{tbl_name}"] = normalized
    return out


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="supervisor-schema-") as tmp:
        snapshot_db = Path(tmp) / "snapshot.db"
        migration_db = Path(tmp) / "migration.db"

        snapshot_store = LocalSQLiteStore(str(snapshot_db))
        snapshot_store.init_schema()

        migration_store = LocalSQLiteStore(str(migration_db))
        migration_store.apply_migrations()

        with _connect(snapshot_db) as snapshot_conn, _connect(migration_db) as migration_conn:
            snapshot_objects = _objects(snapshot_conn)
            migration_objects = _objects(migration_conn)

    if snapshot_objects == migration_objects:
        print("schema drift check passed: schema.sql matches migrations/*.sql")
        return 0

    snapshot_keys = set(snapshot_objects)
    migration_keys = set(migration_objects)
    missing = sorted(snapshot_keys - migration_keys)
    extra = sorted(migration_keys - snapshot_keys)
    changed = sorted(key for key in snapshot_keys & migration_keys if snapshot_objects[key] != migration_objects[key])
    print("schema drift check failed", file=sys.stderr)
    if missing:
        print("missing from migrations:", file=sys.stderr)
        for key in missing:
            print(f" - {key}", file=sys.stderr)
    if extra:
        print("extra in migrations:", file=sys.stderr)
        for key in extra:
            print(f" - {key}", file=sys.stderr)
    if changed:
        print("changed objects:", file=sys.stderr)
        for key in changed:
            print(f" - {key}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
