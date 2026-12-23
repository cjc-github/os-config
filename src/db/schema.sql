PRAGMA user_version = 1;

CREATE TABLE meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE tools (
  ord INTEGER NOT NULL,
  id TEXT PRIMARY KEY,
  type TEXT NOT NULL,
  backend TEXT NOT NULL DEFAULT '',
  packages TEXT NOT NULL DEFAULT '',
  version TEXT NOT NULL DEFAULT '',
  commands TEXT NOT NULL DEFAULT '',
  track TEXT NOT NULL DEFAULT 'latest',
  desc TEXT NOT NULL DEFAULT '',
  group_name TEXT NOT NULL DEFAULT 'misc',
  action TEXT NOT NULL DEFAULT '',
  sudo INTEGER NOT NULL DEFAULT 0 CHECK (sudo IN (0, 1)),
  platforms TEXT NOT NULL DEFAULT 'linux',
  win_backend TEXT NOT NULL DEFAULT '',
  win_packages TEXT NOT NULL DEFAULT '',
  win_commands TEXT NOT NULL DEFAULT '',
  win_version TEXT NOT NULL DEFAULT '',
  win_action TEXT NOT NULL DEFAULT ''
);

CREATE TABLE tool_deps (
  tool_id TEXT NOT NULL REFERENCES tools(id) ON DELETE CASCADE,
  kind TEXT NOT NULL CHECK (kind IN ('linux', 'win')),
  ord INTEGER NOT NULL,
  dep TEXT NOT NULL,
  PRIMARY KEY (tool_id, kind, ord)
);

CREATE TABLE tool_artifacts (
  tool_id TEXT NOT NULL REFERENCES tools(id) ON DELETE CASCADE,
  kind TEXT NOT NULL CHECK (kind IN ('linux', 'win')),
  ord INTEGER NOT NULL,
  path TEXT NOT NULL,
  PRIMARY KEY (tool_id, kind, ord)
);

CREATE TABLE deployments (
  ord INTEGER NOT NULL,
  name TEXT PRIMARY KEY,
  desc TEXT NOT NULL DEFAULT '',
  extends TEXT NOT NULL DEFAULT '',
  params TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE deployment_tools (
  deployment TEXT NOT NULL REFERENCES deployments(name) ON DELETE CASCADE,
  ord INTEGER NOT NULL,
  token TEXT NOT NULL,
  PRIMARY KEY (deployment, ord)
);

CREATE INDEX idx_tool_deps_dep ON tool_deps(dep);
CREATE INDEX idx_tool_artifacts_tool ON tool_artifacts(tool_id);
