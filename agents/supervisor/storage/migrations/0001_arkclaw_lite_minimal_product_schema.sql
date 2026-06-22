-- ArkClaw Lite Supervisor minimal product schema migration.
-- Version: 0001_arkclaw_lite_minimal_product_schema
--
-- This migration intentionally keeps product storage small and delegates
-- runtime session/event/state tables to Google ADK DatabaseSessionService.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_migrations (
  version INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE IF NOT EXISTS tenants (
  account_id TEXT PRIMARY KEY,
  name TEXT NOT NULL DEFAULT '',
  config_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE IF NOT EXISTS users (
  account_id TEXT NOT NULL,
  user_id TEXT NOT NULL,
  display_name TEXT NOT NULL DEFAULT '',
  role TEXT NOT NULL DEFAULT '',
  profile_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  PRIMARY KEY (account_id, user_id),
  FOREIGN KEY (account_id) REFERENCES tenants(account_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS capabilities (
  capability_name TEXT PRIMARY KEY,
  capability_type TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  endpoint TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL DEFAULT '',
  input_schema_json TEXT NOT NULL DEFAULT '{}',
  auth_config_json TEXT NOT NULL DEFAULT '{}',
  metadata_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_capabilities_type
  ON capabilities(capability_type);

CREATE TABLE IF NOT EXISTS tenant_capabilities (
  account_id TEXT NOT NULL,
  capability_name TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1,
  config_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  PRIMARY KEY (account_id, capability_name),
  FOREIGN KEY (account_id) REFERENCES tenants(account_id) ON DELETE CASCADE,
  FOREIGN KEY (capability_name) REFERENCES capabilities(capability_name) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS intent_events (
  intent_event_id TEXT PRIMARY KEY,
  account_id TEXT NOT NULL,
  user_id TEXT NOT NULL,
  adk_app_name TEXT NOT NULL DEFAULT '',
  adk_session_id TEXT NOT NULL DEFAULT '',
  adk_event_id TEXT NOT NULL DEFAULT '',
  query_text TEXT NOT NULL DEFAULT '',
  decision_json TEXT NOT NULL DEFAULT '{}',
  grounding_json TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL DEFAULT '',
  selected_capabilities_json TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  FOREIGN KEY (account_id, user_id) REFERENCES users(account_id, user_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_intent_events_account_created
  ON intent_events(account_id, created_at);

CREATE INDEX IF NOT EXISTS idx_intent_events_adk_session
  ON intent_events(adk_app_name, adk_session_id, adk_event_id);

INSERT OR IGNORE INTO schema_migrations(version, name)
VALUES (1, 'arkclaw_lite_minimal_product_schema');
