-- ArkClaw Lite Supervisor minimal product schema.
-- Version: 0001_arkclaw_lite_minimal_product_schema
--
-- This file deliberately does NOT create Google ADK runtime tables.
-- ADK DatabaseSessionService is the source of truth for:
-- - sessions
-- - events
-- - app_states
-- - user_states
--
-- Keep this product schema small. Add new tables only when the product has a
-- concrete feature that cannot be represented by ADK session/event data.

PRAGMA foreign_keys = ON;

-- Tracks applied product schema versions.
CREATE TABLE IF NOT EXISTS schema_migrations (
  version INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

-- Tenant root. account_id maps to ArkClaw account / organization.
CREATE TABLE IF NOT EXISTS tenants (
  account_id TEXT PRIMARY KEY,
  name TEXT NOT NULL DEFAULT '',
  config_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

-- User identity inside one tenant. user_id is only unique within account_id.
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

-- Global capability catalog. Tenant access is controlled by tenant_capabilities.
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

-- Per-tenant capability allowlist and adapter-specific config.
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

-- IntentAgent routing audit. This is a product audit table, not an ADK event copy.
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

-- Console chat persistence (threads / messages / projects / shares).
-- Lives here so test-console history survives a restart; see
-- migrations/0002_console_chat_threads.sql for the per-version source.
CREATE TABLE IF NOT EXISTS chat_projects (
  project_id TEXT PRIMARY KEY,
  account_id TEXT NOT NULL,
  name TEXT NOT NULL DEFAULT '',
  description TEXT NOT NULL DEFAULT '',
  capability_allowlist_json TEXT NOT NULL DEFAULT '[]',
  deleted INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_chat_projects_account
  ON chat_projects(account_id, deleted);

CREATE TABLE IF NOT EXISTS chat_threads (
  thread_id TEXT PRIMARY KEY,
  account_id TEXT NOT NULL,
  user_id TEXT NOT NULL,
  project_id TEXT NOT NULL DEFAULT '',
  title TEXT NOT NULL DEFAULT '新对话',
  session_id TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  last_message_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  deleted INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_chat_threads_owner_recent
  ON chat_threads(account_id, user_id, deleted, last_message_at);

CREATE INDEX IF NOT EXISTS idx_chat_threads_project
  ON chat_threads(account_id, project_id, deleted);

CREATE TABLE IF NOT EXISTS chat_messages (
  message_id TEXT PRIMARY KEY,
  thread_id TEXT NOT NULL,
  role TEXT NOT NULL,
  content TEXT NOT NULL DEFAULT '',
  citations_json TEXT NOT NULL DEFAULT '[]',
  metadata_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  FOREIGN KEY (thread_id) REFERENCES chat_threads(thread_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_chat_messages_thread_created
  ON chat_messages(thread_id, created_at);

CREATE TABLE IF NOT EXISTS chat_shares (
  share_token TEXT PRIMARY KEY,
  snapshot_json TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

-- Derived session-context compaction store. See migration 0003 for the
-- full design rationale. chat_messages and ADK events are never modified
-- by compaction; this table only holds the LLM-input optimization layer.
CREATE TABLE IF NOT EXISTS session_context_checkpoints (
  checkpoint_id TEXT PRIMARY KEY,
  account_id TEXT NOT NULL,
  user_id TEXT NOT NULL,
  session_id TEXT NOT NULL,
  thread_id TEXT NOT NULL DEFAULT '',
  up_to_message_id TEXT NOT NULL,
  summary_text TEXT NOT NULL DEFAULT '',
  retained_facts_json TEXT NOT NULL DEFAULT '[]',
  citations_json TEXT NOT NULL DEFAULT '[]',
  open_tasks_json TEXT NOT NULL DEFAULT '[]',
  approx_tokens INTEGER NOT NULL DEFAULT 0,
  policy_version TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  FOREIGN KEY (thread_id) REFERENCES chat_threads(thread_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_session_context_checkpoints_scope_created
  ON session_context_checkpoints(
    account_id, user_id, session_id, thread_id, created_at
  );

INSERT OR IGNORE INTO schema_migrations(version, name)
VALUES (1, 'arkclaw_lite_minimal_product_schema'),
       (2, 'console_chat_threads'),
       (3, 'session_context_checkpoints');
