from __future__ import annotations

import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Any
from uuid import uuid4


def get_default_db_path() -> str:
    return (os.getenv("SUPERVISOR_LOCAL_DB_PATH") or "/tmp/arkclaw_lite_supervisor.db").strip()


def _schema_path() -> Path:
    return Path(__file__).resolve().parent / "schema.sql"


def _adk_session_schema_path() -> Path:
    return Path(__file__).resolve().parent / "adk_session_schema.sqlite.sql"


def migrations_dir() -> Path:
    return Path(__file__).resolve().parent / "migrations"


def _parse_migration(path: Path) -> tuple[int, str]:
    match = re.match(r"^(\d+)_([A-Za-z0-9_.-]+)\.sql$", path.name)
    if not match:
        raise ValueError(f"invalid migration filename: {path.name}")
    return int(match.group(1)), match.group(2)


def _json_dumps(value: Any) -> str:
    return json.dumps(value if value is not None else {}, ensure_ascii=False)


class LocalSQLiteStore:
    def __init__(self, db_path: str | None = None):
        self.db_path = db_path or get_default_db_path()

    def connect(self) -> sqlite3.Connection:
        path = Path(self.db_path)
        if path.parent:
            path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(_schema_path().read_text(encoding="utf-8"))

    def apply_migrations(self) -> list[dict[str, Any]]:
        """Apply product schema migrations in version order.

        schema.sql is a snapshot for review; runtime/database bootstrap must use
        migrations so CI can detect drift and future upgrades stay incremental.
        """
        applied: list[dict[str, Any]] = []
        with self.connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                  version INTEGER PRIMARY KEY,
                  name TEXT NOT NULL,
                  applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
                )
                """
            )
            existing_rows = conn.execute("SELECT version FROM schema_migrations").fetchall()
            existing = {int(row["version"]) for row in existing_rows}
            for raw_path in self.migration_paths():
                path = Path(raw_path)
                version, name = _parse_migration(path)
                if version in existing:
                    continue
                conn.executescript(path.read_text(encoding="utf-8"))
                conn.execute(
                    """
                    INSERT OR IGNORE INTO schema_migrations(version, name)
                    VALUES (?, ?)
                    """,
                    (version, name),
                )
                applied.append({"version": version, "name": name, "path": str(path)})
                existing.add(version)
        return applied

    def init_adk_session_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(_adk_session_schema_path().read_text(encoding="utf-8"))

    def schema_path(self) -> str:
        return str(_schema_path())

    def adk_session_schema_path(self) -> str:
        return str(_adk_session_schema_path())

    def migration_paths(self) -> list[str]:
        migration_root = migrations_dir()
        if not migration_root.exists():
            return []
        return [str(path) for path in sorted(migration_root.glob("*.sql"))]

    def applied_migrations(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            exists = conn.execute(
                """
                SELECT 1
                FROM sqlite_master
                WHERE type='table' AND name='schema_migrations'
                """
            ).fetchone()
            if exists is None:
                return []
            rows = conn.execute(
                """
                SELECT version, name, applied_at
                FROM schema_migrations
                ORDER BY version
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def table_names(self) -> list[str]:
        with self.connect() as conn:
            rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()
        return [str(row["name"]) for row in rows]

    def ensure_tenant_user(
        self,
        *,
        account_id: str,
        user_id: str,
        tenant_name: str = "",
        display_name: str = "",
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO tenants(account_id, name)
                VALUES (?, ?)
                ON CONFLICT(account_id) DO UPDATE SET
                  name=excluded.name,
                  updated_at=strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                """,
                (account_id, tenant_name),
            )
            conn.execute(
                """
                INSERT INTO users(account_id, user_id, display_name)
                VALUES (?, ?, ?)
                ON CONFLICT(account_id, user_id) DO UPDATE SET
                  display_name=excluded.display_name,
                  updated_at=strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                """,
                (account_id, user_id, display_name),
            )

    def upsert_capability(
        self,
        *,
        name: str,
        capability_type: str,
        description: str = "",
        endpoint: str = "",
        source: str = "",
        input_schema: dict[str, Any] | None = None,
        auth_config: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO capabilities(
                  capability_name, capability_type, description, endpoint,
                  source, input_schema_json, auth_config_json, metadata_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(capability_name) DO UPDATE SET
                  capability_type=excluded.capability_type,
                  description=excluded.description,
                  endpoint=excluded.endpoint,
                  source=excluded.source,
                  input_schema_json=excluded.input_schema_json,
                  auth_config_json=excluded.auth_config_json,
                  metadata_json=excluded.metadata_json,
                  updated_at=strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                """,
                (
                    name,
                    capability_type,
                    description,
                    endpoint,
                    source,
                    _json_dumps(input_schema),
                    _json_dumps(auth_config),
                    _json_dumps(metadata),
                ),
            )

    def enable_tenant_capability(
        self,
        *,
        account_id: str,
        capability_name: str,
        config: dict[str, Any] | None = None,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO tenant_capabilities(account_id, capability_name, enabled, config_json)
                VALUES (?, ?, 1, ?)
                ON CONFLICT(account_id, capability_name) DO UPDATE SET
                  enabled=1,
                  config_json=excluded.config_json,
                  updated_at=strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                """,
                (account_id, capability_name, _json_dumps(config)),
            )

    def record_intent_event(
        self,
        *,
        account_id: str,
        user_id: str,
        query_text: str,
        decision: dict[str, Any],
        grounding: dict[str, Any],
        adk_app_name: str = "",
        adk_session_id: str = "",
        adk_event_id: str = "",
        intent_event_id: str | None = None,
    ) -> str:
        intent_event_id = intent_event_id or uuid4().hex
        status = str(grounding.get("status") or "")
        selected = grounding.get("allowed_capabilities") or []
        self.ensure_tenant_user(account_id=account_id, user_id=user_id)
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO intent_events(
                  intent_event_id, account_id, user_id,
                  adk_app_name, adk_session_id, adk_event_id,
                  query_text, decision_json, grounding_json, status,
                  selected_capabilities_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    intent_event_id,
                    account_id,
                    user_id,
                    adk_app_name,
                    adk_session_id,
                    adk_event_id,
                    query_text,
                    _json_dumps(decision),
                    _json_dumps(grounding),
                    status,
                    _json_dumps(selected),
                ),
            )
        return intent_event_id
