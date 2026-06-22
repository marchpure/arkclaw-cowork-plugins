-- Google ADK DatabaseSessionService SQLite schema reference.
--
-- ADK creates these tables itself via SQLAlchemy metadata when
-- DatabaseSessionService starts. Keep this file as a local reference only;
-- do not treat it as an independently-owned product migration.
--
-- Source inspected from:
-- google.adk.sessions.database_session_service.DatabaseSessionService

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS app_states (
  app_name VARCHAR(128) NOT NULL,
  state TEXT NOT NULL,
  update_time DATETIME NOT NULL,
  PRIMARY KEY (app_name)
);

CREATE TABLE IF NOT EXISTS sessions (
  app_name VARCHAR(128) NOT NULL,
  user_id VARCHAR(128) NOT NULL,
  id VARCHAR(128) NOT NULL,
  state TEXT NOT NULL,
  create_time DATETIME NOT NULL,
  update_time DATETIME NOT NULL,
  PRIMARY KEY (app_name, user_id, id)
);

CREATE TABLE IF NOT EXISTS user_states (
  app_name VARCHAR(128) NOT NULL,
  user_id VARCHAR(128) NOT NULL,
  state TEXT NOT NULL,
  update_time DATETIME NOT NULL,
  PRIMARY KEY (app_name, user_id)
);

CREATE TABLE IF NOT EXISTS events (
  id VARCHAR(128) NOT NULL,
  app_name VARCHAR(128) NOT NULL,
  user_id VARCHAR(128) NOT NULL,
  session_id VARCHAR(128) NOT NULL,
  invocation_id VARCHAR(256) NOT NULL,
  author VARCHAR(256) NOT NULL,
  actions BLOB NOT NULL,
  long_running_tool_ids_json TEXT,
  branch VARCHAR(256),
  timestamp DATETIME NOT NULL,
  content TEXT,
  grounding_metadata TEXT,
  custom_metadata TEXT,
  usage_metadata TEXT,
  citation_metadata TEXT,
  partial BOOLEAN,
  turn_complete BOOLEAN,
  error_code VARCHAR(256),
  error_message VARCHAR(1024),
  interrupted BOOLEAN,
  input_transcription TEXT,
  output_transcription TEXT,
  PRIMARY KEY (id, app_name, user_id, session_id),
  FOREIGN KEY(app_name, user_id, session_id)
    REFERENCES sessions (app_name, user_id, id) ON DELETE CASCADE
);
