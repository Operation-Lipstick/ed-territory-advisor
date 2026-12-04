-- ED Territory Advisor squadron sync: D1 schema.
CREATE TABLE IF NOT EXISTS campaigns (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  join_code TEXT NOT NULL UNIQUE,
  settings TEXT NOT NULL DEFAULT '{}',
  created TEXT NOT NULL,
  updated TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS members (
  id TEXT PRIMARY KEY,
  campaign_id TEXT NOT NULL,
  commander TEXT NOT NULL,
  role TEXT NOT NULL,               -- owner, officer, member
  token_hash TEXT NOT NULL UNIQUE,
  joined TEXT NOT NULL,
  last_seen TEXT NOT NULL,
  removed INTEGER NOT NULL DEFAULT 0,
  rows_day TEXT,                    -- daily sync allowance: which day, and rows sent that day
  rows_today INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS members_campaign ON members(campaign_id);
-- Names identify members, so two active members of a campaign cannot share one.
CREATE UNIQUE INDEX IF NOT EXISTS members_name ON members(campaign_id, lower(commander)) WHERE removed = 0;

CREATE TABLE IF NOT EXISTS work (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  campaign_id TEXT NOT NULL,
  member_id TEXT NOT NULL,
  client_id TEXT NOT NULL,
  time TEXT NOT NULL,
  system TEXT, faction TEXT, kind TEXT,
  data TEXT NOT NULL,
  UNIQUE (campaign_id, member_id, client_id)
);
CREATE INDEX IF NOT EXISTS work_campaign ON work(campaign_id, seq);

CREATE TABLE IF NOT EXISTS observations (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  campaign_id TEXT NOT NULL,
  member_id TEXT NOT NULL,
  system TEXT NOT NULL, faction TEXT NOT NULL, day TEXT NOT NULL,
  data TEXT NOT NULL,
  UNIQUE (campaign_id, system, faction, day)
);

CREATE TABLE IF NOT EXISTS outcomes (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  campaign_id TEXT NOT NULL,
  member_id TEXT NOT NULL,
  client_id TEXT NOT NULL,
  data TEXT NOT NULL,
  UNIQUE (campaign_id, member_id, client_id)
);

-- Map bookmarks a member shared with the campaign (2.8.0). The view is the map's
-- own view object (selection, camera, filters), checked and size-limited on the way in.
CREATE TABLE IF NOT EXISTS bookmarks (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  campaign_id TEXT NOT NULL,
  member_id TEXT NOT NULL,
  client_id TEXT NOT NULL,
  name TEXT NOT NULL,
  data TEXT NOT NULL,
  shared TEXT NOT NULL,
  UNIQUE (campaign_id, member_id, client_id)
);
CREATE INDEX IF NOT EXISTS bookmarks_campaign ON bookmarks(campaign_id, seq);
