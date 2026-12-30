-- 021_capacity_report.sql
--
-- Storage for the admin-only Capacity Report: refreshes, every Perch answer,
-- normalized capacity buckets for history, a sample ZIP per utility, and the
-- assumptions used to translate kW into kWh and enrollments.
--
-- STRICTLY ADDITIVE
--     Six new tables and their indexes. No existing table is altered, no row
--     outside these tables is read or written, nothing is dropped. Every
--     statement is IF NOT EXISTS / INSERT OR IGNORE, so a re-run (or a second
--     worker racing the first at boot) is a no-op rather than an error.
--     Rolling the code back leaves these tables unused and harmless.
--
-- INDEPENDENT OF THE ENROLLMENT FLOW
--     Nothing here references enrollments, capacity checks, contracts or
--     submissions. The only foreign key outside these tables is users(id), for
--     "who started this refresh" and "who changed this assumption".
--
-- NO INVENTED DATA
--     The only seeded values are (1) the representative and backup ZIP for
--     each utility - the exact pairs the read-only production sweep of
--     2026-12-29 confirmed - and (2) a global default household consumption
--     of 7,000 kWh/yr, which is a business assumption the user set, not a
--     Perch figure. No kWh-per-kW factor is seeded: until one is entered it is
--     NULL, and the report shows no kWh or enrollment estimate.

-- ── One row per refresh. The row with status 'running' IS the refresh lock. ──
CREATE TABLE IF NOT EXISTS capacity_report_sweeps (
  id                    INTEGER PRIMARY KEY AUTOINCREMENT,
  status                TEXT NOT NULL CHECK (status IN
                          ('running', 'complete', 'partial', 'failed',
                           'interrupted', 'unavailable')),
  triggered_by_user_id  INTEGER REFERENCES users(id),
  boot_id               TEXT NOT NULL,          -- process that ran it
  started_at            TEXT NOT NULL DEFAULT (datetime('now')),
  heartbeat_at          TEXT NOT NULL DEFAULT (datetime('now')),
  finished_at           TEXT,
  data_origin           TEXT,                        -- 'perch' (live) or the fixture it read
  requests_attempted    INTEGER NOT NULL DEFAULT 0,  -- counted against the request cap
  requests_sent         INTEGER NOT NULL DEFAULT 0,  -- actually left this machine
  requests_retried      INTEGER NOT NULL DEFAULT 0,
  utilities_total       INTEGER NOT NULL DEFAULT 0,
  utilities_ok          INTEGER NOT NULL DEFAULT 0,  -- 200 with buckets
  utilities_no_capacity INTEGER NOT NULL DEFAULT 0,  -- confirmed 503
  utilities_failed      INTEGER NOT NULL DEFAULT 0,  -- previous data kept
  error_code            TEXT,
  error_summary         TEXT
);
-- At most ONE running refresh, enforced by the database itself: a second
-- INSERT ... 'running' fails on this index even if two threads race.
CREATE UNIQUE INDEX IF NOT EXISTS uq_capacity_report_one_running
  ON capacity_report_sweeps(status) WHERE status = 'running';
CREATE INDEX IF NOT EXISTS idx_capacity_report_sweeps_finished
  ON capacity_report_sweeps(finished_at);

-- ── Every HTTP answer from Perch (and every request that failed in transport).
--    The raw body is kept so an outage can never pass for "no capacity". ──
CREATE TABLE IF NOT EXISTS capacity_report_results (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  sweep_id      INTEGER NOT NULL REFERENCES capacity_report_sweeps(id),
  endpoint      TEXT NOT NULL,          -- 'utilities' | 'capacity'
  state         TEXT NOT NULL,
  utility_slug  TEXT,                   -- NULL for the utilities list
  zip_code      TEXT,
  attempt       INTEGER NOT NULL DEFAULT 1,
  http_status   INTEGER,                -- NULL = transport failure
  outcome       TEXT NOT NULL,          -- see services/capacity_report/classify.py
  content_type  TEXT,
  body          TEXT,                   -- raw response body (no customer data)
  error         TEXT,
  duration_ms   INTEGER,
  created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_capacity_report_results_sweep
  ON capacity_report_results(sweep_id);

-- ── The decisive outcome for each utility in each refresh. ──
CREATE TABLE IF NOT EXISTS capacity_report_utility_snapshots (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  sweep_id      INTEGER NOT NULL REFERENCES capacity_report_sweeps(id),
  state         TEXT NOT NULL,
  utility_slug  TEXT NOT NULL,
  outcome       TEXT NOT NULL,          -- ok | no_capacity | <failure outcome>
  result_id     INTEGER REFERENCES capacity_report_results(id),
  zip_code      TEXT,
  created_at    TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE (sweep_id, utility_slug)
);
CREATE INDEX IF NOT EXISTS idx_capacity_report_snapshots_utility
  ON capacity_report_utility_snapshots(utility_slug, sweep_id);

-- ── One row per capacity bucket in a successful answer, for history.
--    Perch gives buckets no IDs; bucket_key = utility + Perch type + sorted
--    county list, which is how a bucket is followed across refreshes. ──
CREATE TABLE IF NOT EXISTS capacity_report_buckets (
  id                      INTEGER PRIMARY KEY AUTOINCREMENT,
  snapshot_id             INTEGER NOT NULL REFERENCES capacity_report_utility_snapshots(id),
  sweep_id                INTEGER NOT NULL REFERENCES capacity_report_sweeps(id),
  state                   TEXT NOT NULL,
  utility_slug            TEXT NOT NULL,
  position                INTEGER NOT NULL,     -- order in Perch's response
  bucket_key              TEXT NOT NULL,
  perch_customer_type     TEXT NOT NULL,        -- residential | mass_market | lmi | ...
  capacity_available      INTEGER NOT NULL,     -- 0/1, as Perch reported
  available_kw            REAL,                 -- as Perch reported
  savings_percents_json   TEXT NOT NULL,        -- JSON array
  county_restriction_json TEXT                  -- JSON array, NULL = whole utility
);
CREATE INDEX IF NOT EXISTS idx_capacity_report_buckets_history
  ON capacity_report_buckets(utility_slug, bucket_key, sweep_id);
CREATE INDEX IF NOT EXISTS idx_capacity_report_buckets_snapshot
  ON capacity_report_buckets(snapshot_id);

-- ── Representative and backup ZIP per utility. A ZIP is a lookup key, not
--    capacity data. Seeded with the pairs production confirmed on 2026-12-29
--    (capacity_geo_production_sweep_20261229_182320.json): every utility
--    answered at both ZIPs (200, or 503 no capacity). ──
CREATE TABLE IF NOT EXISTS capacity_report_sample_zips (
  utility_slug     TEXT PRIMARY KEY,
  state            TEXT NOT NULL,
  zip_code         TEXT NOT NULL,
  backup_zip_code  TEXT,
  source           TEXT NOT NULL,
  last_outcome     TEXT,
  last_checked_at  TEXT,
  updated_at       TEXT NOT NULL DEFAULT (datetime('now'))
);
INSERT OR IGNORE INTO capacity_report_sample_zips
  (utility_slug, state, zip_code, backup_zip_code, source) VALUES
  ('consolidated-edison-ny',      'NY', '10001', '11201', 'production sweep 2026-12-29'),
  ('orange-and-rockland',         'NY', '10901', '10940', 'production sweep 2026-12-29'),
  ('central-hudson-gas-electric', 'NY', '12601', '12401', 'production sweep 2026-12-29'),
  ('national-grid-ny',            'NY', '12207', '13202', 'production sweep 2026-12-29'),
  ('nyseg',                       'NY', '13901', '12901', 'production sweep 2026-12-29'),
  ('rochester-gas-electric',      'NY', '14604', '14424', 'production sweep 2026-12-29'),
  ('pse-g-ny',                    'NY', '11801', '11743', 'production sweep 2026-12-29'),
  ('dominion-energy-va',          'VA', '23219', '22401', 'production sweep 2026-12-29'),
  ('xcel-energy-mn',              'MN', '55401', '56301', 'production sweep 2026-12-29'),
  ('baltimore-gas-electric',      'MD', '21201', '21040', 'production sweep 2026-12-29'),
  ('pepco-md',                    'MD', '20850', '20774', 'production sweep 2026-12-29'),
  ('potomac-edison-md',           'MD', '21701', '21740', 'production sweep 2026-12-29'),
  ('delmarva-power-md',           'MD', '21801', '21601', 'production sweep 2026-12-29'),
  ('pse-g-nj',                    'NJ', '07102', '08608', 'production sweep 2026-12-29'),
  ('jersey-central-power-light',  'NJ', '07701', '07960', 'production sweep 2026-12-29'),
  ('atlantic-city-electric',      'NJ', '08401', '08210', 'production sweep 2026-12-29');

-- ── Assumptions for translating kW into kWh and enrollments.
--    Resolution order, most specific first: bucket > utility > state > global.
--    status says whether a figure is Perch-confirmed; anything 'unverified'
--    must be presented as an illustrative estimate, never as authoritative. ──
CREATE TABLE IF NOT EXISTS capacity_report_assumptions (
  id                  INTEGER PRIMARY KEY AUTOINCREMENT,
  scope               TEXT NOT NULL CHECK (scope IN ('global', 'state', 'utility', 'bucket')),
  scope_key           TEXT NOT NULL,     -- '*' | 'NY' | utility slug | bucket_key
  household_kwh       REAL CHECK (household_kwh IS NULL OR household_kwh > 0),
  kwh_per_kw          REAL CHECK (kwh_per_kw IS NULL OR kwh_per_kw > 0),
  status              TEXT NOT NULL CHECK (status IN ('unverified', 'perch_confirmed')),
  source_note         TEXT,
  updated_by_user_id  INTEGER REFERENCES users(id),
  updated_at          TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE (scope, scope_key)
);
INSERT OR IGNORE INTO capacity_report_assumptions
  (scope, scope_key, household_kwh, kwh_per_kw, status, source_note) VALUES
  ('global', '*', 7000, NULL, 'unverified',
   'Default household consumption set by Dalton. No kWh-per-kW factor until Perch confirms one.');
