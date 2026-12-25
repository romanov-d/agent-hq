-- Agent HQ database. One SQLite file for every project on this machine.
-- Default location: ~/.agent-hq/agent-hq.db (override with AGENTHQ_DB).
-- Migrations are additive only: new columns via ALTER TABLE, never DROP.

-- core.connect configures journal mode outside the migration transaction.

CREATE TABLE IF NOT EXISTS projects (
  id          INTEGER PRIMARY KEY,
  slug        TEXT UNIQUE NOT NULL,
  name        TEXT NOT NULL,
  path        TEXT,                        -- absolute folder on disk
  status      TEXT DEFAULT 'active',       -- active | paused | done | archive
  section     TEXT DEFAULT 'other',        -- site | app | mobile | bot | game | lib | infra | content | other
  kind        TEXT DEFAULT 'own',          -- own | client
  client      TEXT DEFAULT '',
  priority    INTEGER DEFAULT 2,           -- 0 urgent .. 3 someday
  summary     TEXT DEFAULT '',             -- one line, shown in lists
  note        TEXT DEFAULT '',             -- "where we left off", updated by every result entry
  parent_id   INTEGER REFERENCES projects(id),
  created_at  TEXT,
  updated_at  TEXT
);

CREATE TABLE IF NOT EXISTS tasks (
  id          INTEGER PRIMARY KEY,
  project_id  INTEGER REFERENCES projects(id),
  parent_id   INTEGER REFERENCES tasks(id),
  title       TEXT NOT NULL,
  body        TEXT DEFAULT '',             -- context + acceptance criteria
  status      TEXT DEFAULT 'todo',         -- todo | doing | review | blocked | done | drop
  priority    INTEGER DEFAULT 2,
  assignee    TEXT DEFAULT '',             -- '' | me | any agent name
  due         TEXT,                        -- YYYY-MM-DD
  blocked_by  TEXT DEFAULT '',             -- what we are waiting for
  created_by  TEXT DEFAULT 'me',
  created_at  TEXT,
  started_at  TEXT,
  done_at     TEXT,
  position    REAL DEFAULT 0               -- manual order inside a status column
);

CREATE TABLE IF NOT EXISTS entries (
  id          INTEGER PRIMARY KEY,
  ts          TEXT NOT NULL,
  project_id  INTEGER REFERENCES projects(id),
  task_id     INTEGER REFERENCES tasks(id),
  kind        TEXT DEFAULT 'note',         -- note | result | decision | blocker
  text        TEXT NOT NULL,
  actor       TEXT DEFAULT 'me',
  session_id  TEXT DEFAULT '',
  turn_id     TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS sessions (
  id          INTEGER PRIMARY KEY,
  project_id  INTEGER REFERENCES projects(id),
  session_id  TEXT,
  cwd         TEXT,
  started_at  TEXT,
  ended_at    TEXT,
  provider    TEXT NOT NULL DEFAULT 'codex'
);

CREATE TABLE IF NOT EXISTS deals (
  id          INTEGER PRIMARY KEY,
  client      TEXT NOT NULL,
  title       TEXT DEFAULT '',
  project_id  INTEGER REFERENCES projects(id),
  amount      REAL DEFAULT 0,
  currency    TEXT DEFAULT 'USD',
  stage       TEXT DEFAULT 'lead',         -- lead | talk | proposal | won | invoiced | paid | lost
  next_action TEXT DEFAULT '',
  next_at     TEXT,
  created_at  TEXT,
  updated_at  TEXT
);

CREATE TABLE IF NOT EXISTS payments (
  id          INTEGER PRIMARY KEY,
  deal_id     INTEGER REFERENCES deals(id),
  amount      REAL NOT NULL,
  currency    TEXT DEFAULT 'USD',
  paid_at     TEXT,
  note        TEXT DEFAULT ''
);

-- Folders the user removed from Agent HQ, so auto-registration never re-adds them.
CREATE TABLE IF NOT EXISTS ignored (
  path        TEXT PRIMARY KEY,
  at          TEXT
);

CREATE TABLE IF NOT EXISTS meta (
  key         TEXT PRIMARY KEY,
  value       TEXT
);

CREATE INDEX IF NOT EXISTS idx_tasks_project ON tasks(project_id, status);
CREATE INDEX IF NOT EXISTS idx_tasks_parent  ON tasks(parent_id);
CREATE INDEX IF NOT EXISTS idx_entries_proj  ON entries(project_id, ts);
CREATE INDEX IF NOT EXISTS idx_sessions_sid  ON sessions(session_id);

-- Only event identifiers and tool categories; no prompts, commands, or transcripts.
CREATE TABLE IF NOT EXISTS codex_turn_events (
  session_id TEXT NOT NULL,
  turn_id TEXT NOT NULL,
  tool_use_id TEXT NOT NULL,
  project_id INTEGER REFERENCES projects(id) ON DELETE CASCADE,
  tool_kind TEXT NOT NULL,
  PRIMARY KEY(session_id, turn_id, tool_use_id)
);

-- Mission proof is independent from legacy board tasks and their "done" flag.
CREATE TABLE IF NOT EXISTS missions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  title TEXT NOT NULL,
  created_at REAL NOT NULL,
  base_sha TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS mission_tasks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  mission_id INTEGER NOT NULL REFERENCES missions(id) ON DELETE CASCADE,
  title TEXT NOT NULL,
  body TEXT NOT NULL DEFAULT '',
  priority INTEGER NOT NULL CHECK(priority BETWEEN 0 AND 3),
  checks_json TEXT NOT NULL,
  max_attempts INTEGER NOT NULL DEFAULT 3 CHECK(max_attempts BETWEEN 1 AND 10),
  status TEXT NOT NULL DEFAULT 'queued'
    CHECK(status IN ('queued','running','review','verified','interrupted','failed','blocked')),
  created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS mission_tasks_queue ON mission_tasks(mission_id,status,priority,id);
CREATE TABLE IF NOT EXISTS mission_dependencies (
  task_id INTEGER NOT NULL REFERENCES mission_tasks(id) ON DELETE CASCADE,
  requires_id INTEGER NOT NULL REFERENCES mission_tasks(id) ON DELETE CASCADE,
  PRIMARY KEY(task_id,requires_id),
  CHECK(task_id <> requires_id)
);
CREATE TABLE IF NOT EXISTS mission_attempts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id INTEGER NOT NULL REFERENCES mission_tasks(id) ON DELETE CASCADE,
  owner TEXT NOT NULL,
  status TEXT NOT NULL CHECK(status IN ('running','review','verified','interrupted','failed','blocked')),
  lease_digest TEXT,
  lease_expires_at REAL,
  created_at REAL NOT NULL,
  ended_at REAL,
  checkpoint_sha TEXT NOT NULL DEFAULT '',
  worktree TEXT NOT NULL DEFAULT '',
  summary TEXT NOT NULL DEFAULT '',
  session_id TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS mission_attempts_task ON mission_attempts(task_id,id);
CREATE UNIQUE INDEX IF NOT EXISTS mission_attempts_single_owner ON mission_attempts(task_id)
  WHERE status='running';
CREATE TABLE IF NOT EXISTS mission_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  mission_id INTEGER NOT NULL REFERENCES missions(id) ON DELETE CASCADE,
  task_id INTEGER REFERENCES mission_tasks(id) ON DELETE CASCADE,
  attempt_id INTEGER REFERENCES mission_attempts(id) ON DELETE CASCADE,
  kind TEXT NOT NULL,
  created_at REAL NOT NULL,
  metadata_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS mission_events_mission ON mission_events(mission_id,id);
CREATE TABLE IF NOT EXISTS mission_evidence (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  attempt_id INTEGER NOT NULL UNIQUE REFERENCES mission_attempts(id) ON DELETE CASCADE,
  sha TEXT NOT NULL,
  passed INTEGER NOT NULL CHECK(passed IN (0,1)),
  results_json TEXT NOT NULL,
  created_at REAL NOT NULL
);

-- A lease can also be held by a manual worker: these observations are optional.
CREATE TABLE IF NOT EXISTS mission_runtime (
  attempt_id INTEGER PRIMARY KEY REFERENCES mission_attempts(id) ON DELETE CASCADE,
  handle TEXT UNIQUE NOT NULL,
  started_at REAL NOT NULL,
  last_ping_at REAL NOT NULL,
  cancel_requested_at REAL,
  ended_at REAL,
  exit_code INTEGER
);
