-- QuickShelf pipeline schema, contract v1 (docs/INTERFACES.md section 3).
-- Owner: coordinator. Workers request changes; they never edit this file.
-- Idempotent: every statement is safe to run on an existing database.

PRAGMA journal_mode=WAL;
PRAGMA user_version=1;

-- reference data (B writes from /v1/stores, /v1/keywords)
CREATE TABLE IF NOT EXISTS stores   (store_id TEXT PRIMARY KEY, name TEXT, city TEXT, lat REAL, lng REAL);
CREATE TABLE IF NOT EXISTS keywords (keyword TEXT PRIMARY KEY, monthly_searches INTEGER NOT NULL);

-- crawl bookkeeping (B)
CREATE TABLE IF NOT EXISTS crawl_runs (
  run_id INTEGER PRIMARY KEY, started_at TEXT NOT NULL, finished_at TEXT,
  status TEXT CHECK(status IN ('running','finished','interrupted')), base_url TEXT);

CREATE TABLE IF NOT EXISTS crawl_tasks (           -- one row per PAGE; the resume mechanism
  store_id TEXT, keyword TEXT, day TEXT, page INTEGER,
  state TEXT NOT NULL CHECK(state IN ('pending','in_flight','done','gave_up')),
  attempts INTEGER NOT NULL DEFAULT 0, last_outcome TEXT, updated_at TEXT,
  PRIMARY KEY (store_id, keyword, day, page));

CREATE TABLE IF NOT EXISTS fetch_log (             -- one row per HTTP ATTEMPT, never deleted
  fetch_id INTEGER PRIMARY KEY, run_id INTEGER, store_id TEXT, keyword TEXT, day TEXT, page INTEGER,
  attempt INTEGER, http_status INTEGER, outcome TEXT NOT NULL, detail TEXT,
  latency_ms INTEGER, fetched_at TEXT NOT NULL,
  CHECK (outcome IN ('ok','valid_empty','rate_limited','server_error','upstream_error','timeout','network_error',
                     'soft_empty','store_mismatch','malformed','bad_request')));

CREATE TABLE IF NOT EXISTS raw_responses (         -- raw evidence, written in the same txn as fetch_log
  fetch_id INTEGER PRIMARY KEY REFERENCES fetch_log(fetch_id), headers TEXT, body TEXT);

-- accepted data (B). Written ONLY for outcome IN ('ok','valid_empty')
CREATE TABLE IF NOT EXISTS serp_pages (
  store_id TEXT, keyword TEXT, day TEXT, page INTEGER,
  total INTEGER NOT NULL, has_next INTEGER NOT NULL, fetch_id INTEGER NOT NULL,
  PRIMARY KEY (store_id, keyword, day, page));

CREATE TABLE IF NOT EXISTS serp_rows (
  store_id TEXT, keyword TEXT, day TEXT, position INTEGER, page INTEGER,
  product_id TEXT, title TEXT, brand TEXT, price INTEGER, mrp INTEGER,
  in_stock INTEGER NOT NULL, sponsored INTEGER NOT NULL, fetch_id INTEGER NOT NULL,
  PRIMARY KEY (store_id, keyword, day, position));

-- quality outputs (B writes; C reads). THE trust interface
CREATE TABLE IF NOT EXISTS query_coverage (        -- one row per store x keyword x day
  store_id TEXT, keyword TEXT, day TEXT,
  status TEXT NOT NULL CHECK(status IN ('complete','partial','valid_empty','failed','suspicious','not_collected')),
  first_screen_ok INTEGER NOT NULL,   -- 1 if positions 1-8 are trustworthy
  deep_ok INTEGER NOT NULL,           -- 1 if ALL positions are trustworthy
  total INTEGER, pages_expected INTEGER, pages_ok INTEGER, reason TEXT,
  PRIMARY KEY (store_id, keyword, day));

CREATE TABLE IF NOT EXISTS store_aliases (         -- every store has a row; canonical = itself if no alias
  store_id TEXT PRIMARY KEY, canonical_store_id TEXT NOT NULL, evidence TEXT);

CREATE TABLE IF NOT EXISTS day_trust (
  day TEXT PRIMARY KEY, verdict TEXT CHECK(verdict IN ('trusted','degraded','untrusted')),
  first_screen_coverage REAL, deep_coverage REAL, notes TEXT);

CREATE TABLE IF NOT EXISTS check_results (
  run_at TEXT, check_name TEXT, severity TEXT CHECK(severity IN ('pass','warn','fail')), scope TEXT, detail TEXT);
