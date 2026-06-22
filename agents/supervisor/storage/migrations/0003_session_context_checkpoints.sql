-- Console chat session context checkpoints.
--
-- Derived, optimization-only storage for the SessionContextManager. Every
-- row is a *summary of older history* belonging to one
-- (account_id, user_id, session_id, thread_id) scope:
--
--   * `up_to_message_id` — the newest chat_messages row covered by the
--     summary; anything strictly newer is still kept as raw turns and
--     joined onto the model context at request time.
--   * `summary_text` — natural-language compaction (kept short via the
--     `SUPERVISOR_CONTEXT_MAX_SUMMARY_TOKENS` policy).
--   * `retained_facts_json` / `citations_json` / `open_tasks_json` —
--     structured carve-outs so refs to citations, artifacts, task ids and
--     approval-pending items survive compaction without depending on the
--     summarizer's free text. `retained_facts_json` is the catch-all for
--     other structured policy outputs (goals, preferences, scope).
--   * `policy_version` — pinned at write time so we can re-compute later
--     under a different policy without losing audit history.
--
-- We do NOT delete chat_messages or ADK events when a checkpoint lands;
-- compaction is an additive optimization layer. Reads always go through
-- the application layer, which re-checks the full
-- (account_id, user_id, session_id, thread_id) scope on every lookup.

PRAGMA foreign_keys = ON;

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

-- Scoped lookup: latest checkpoint per thread within a tenant/user/session.
CREATE INDEX IF NOT EXISTS idx_session_context_checkpoints_scope_created
  ON session_context_checkpoints(
    account_id, user_id, session_id, thread_id, created_at
  );

INSERT OR IGNORE INTO schema_migrations(version, name)
VALUES (3, 'session_context_checkpoints');
