from __future__ import annotations

import argparse
import sys
from pathlib import Path

_supervisor_root = Path(__file__).resolve().parents[1]
if str(_supervisor_root) not in sys.path:
    sys.path.insert(0, str(_supervisor_root))

from storage.sqlite_store import LocalSQLiteStore, get_default_db_path  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Initialize ArkClaw lite supervisor SQLite database.")
    parser.add_argument(
        "--db",
        default=get_default_db_path(),
        help="SQLite database path. Defaults to SUPERVISOR_LOCAL_DB_PATH or /tmp/arkclaw_lite_supervisor.db.",
    )
    parser.add_argument(
        "--include-adk-session-schema",
        action="store_true",
        help=(
            "Also create Google ADK DatabaseSessionService tables in this SQLite DB. "
            "Normally ADK creates these lazily itself; this flag is for local inspection."
        ),
    )
    parser.add_argument(
        "--from-snapshot",
        action="store_true",
        help="Create product schema from storage/schema.sql snapshot instead of running migrations.",
    )
    args = parser.parse_args()

    store = LocalSQLiteStore(args.db)
    if args.from_snapshot:
        applied_now = []
        store.init_schema()
    else:
        applied_now = store.apply_migrations()
    if args.include_adk_session_schema:
        store.init_adk_session_schema()
    print(f"Initialized local supervisor database: {args.db}")
    print(f"Schema: {store.schema_path()}")
    print(f"Migration runner: {'snapshot' if args.from_snapshot else 'migrations'}")
    print(f"Migrations applied now: {len(applied_now)}")
    for migration in applied_now:
        print(f" + {migration['version']}: {migration['name']}")
    print(f"ADK session schema reference: {store.adk_session_schema_path()}")
    print(f"ADK session schema created: {args.include_adk_session_schema}")
    print("Migrations:")
    for migration in store.migration_paths():
        print(f" - {migration}")
    print("Applied:")
    for migration in store.applied_migrations():
        print(f" - {migration['version']}: {migration['name']} at {migration['applied_at']}")
    print("Tables:")
    for table in store.table_names():
        print(f" - {table}")


if __name__ == "__main__":
    main()
