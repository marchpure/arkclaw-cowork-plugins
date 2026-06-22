-- Console chat persistence (threads / messages / projects / shares).
--
-- These tables back the test console's left-sidebar conversation history
-- so a console restart no longer wipes everything. They are deliberately
-- isolated from the ADK session schema — ADK's tables hold runtime
-- session/event state, while these hold the product-level "my chats"
-- view that the SPA needs to render.
--
-- Tenant isolation: (account_id, user_id) is enforced by the application
-- layer (SqliteThreadStore). We keep IDs as opaque text PKs so the SPA
-- and existing in-memory store can share the same dataclass shapes.

PRAGMA foreign_keys = ON;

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

-- chat_threads.session_id: each thread carries its own session_id so file
-- uploads / file_qa session_recent / orchestrator state stay scoped per
-- conversation. Defaults to thread_id at create time (SqliteThreadStore
-- fills it; the column default stays empty so legacy rows are detectable).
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

-- Share snapshots are frozen copies of a thread + its messages keyed by
-- an opaque token. Lookup is by-token only; identity is stripped at
-- snapshot creation time so a leaked link doesn't expose account/user.
CREATE TABLE IF NOT EXISTS chat_shares (
  share_token TEXT PRIMARY KEY,
  snapshot_json TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

INSERT OR IGNORE INTO schema_migrations(version, name)
VALUES (2, 'console_chat_threads');
