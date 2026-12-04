-- 019_nj_md_utilities.sql
--
-- New Jersey and Maryland: the seven utilities Perch staging returns.
--
-- Read from live staging on 2026-11-23 by probe_market_rules.py:
--
--   NJ  atlantic-city-electric      Service Number        22 digits
--       jersey-central-power-light  Customer Number       20 digits
--       pse-g-nj                    POD ID                PE + 18 digits
--
--   MD  baltimore-gas-electric      Electric Choice ID    10 digits
--       delmarva-power-md           Service Number        22 digits  (+ meter)
--       pepco-md                    Service Number        22 digits
--       potomac-edison-md           Customer Number       20 digits
--
-- EVERY account_number_length IS NULL, DELIBERATELY, FOR ALL SEVEN.
--
-- The column holds ONE integer. Four of these utilities publish an account
-- format that is not a length at all - Jersey Central and Potomac Edison take
-- twelve digits OR a 3-3-3-3 grouping with spaces or hyphens; Delmarva and
-- Pepco take eleven digits OR 4-4-3 with separators - and no integer can
-- express a separator.
--
-- The other three COULD be transcribed (BGE ten digits; Atlantic City and
-- PSE&G ten or eleven, which the ACCOUNT_LENGTH_EXCEPTIONS map in
-- services/perch/utilities.py already has a shape for) and are deliberately
-- not. Perch publishes the pattern for every one of these fields, UBS reads it
-- per utility at runtime, and a hand-copied second rule can only ever agree or
-- silently diverge. Minnesota is the precedent and the reason: the OpenAPI
-- example said ten digits, staging said a 51 prefix with an optional hyphen
-- and a range, and the local integer would have rejected a correct account
-- number before Perch ever saw it.
--
-- So: NULL means "no local length rule", which account_number_lengths() returns
-- as the empty tuple and every caller reads as "do not validate locally" -
-- never as "reject". New York's seven transcribed lengths are untouched.
--
-- THE SECONDARY IDENTIFIER COLUMNS ARE SET, because they are a real fallback.
-- The adapter and the browser both defer to the market's published pattern
-- when there is one, so these answer only when the markets API cannot be
-- reached - and then a plain digit count is better than nothing. PSE&G's gets
-- the 'PE' prefix and a total length of 20, the same way NYSEG's carries 'N01'
-- and a total of 15.
--
-- Delmarva's METER NUMBER is not stored here at all. perch_utilities has no
-- meter column, the market publishes the field and its two patterns
-- (12 uppercase alphanumerics, or 3 uppercase letters + 9 digits), and the
-- enrollment path already validates meter_number generically against whatever
-- the market returns. Adding a column would be transcribing a rule UBS does
-- not need to hold.
--
-- Additive and migration-safe: seven guarded INSERTs, no schema change, no
-- UPDATE to an existing row, nothing dropped. Each INSERT is a no-op if its
-- slug is already present, so re-running changes nothing.
--
-- is_active = 1 makes the row USABLE, not enabled. Whether a market is served
-- is UBS_MARKETS' decision (markets.enabled_markets(), which fails closed), so
-- these seven are inert until NJ and MD are named there. Production is not
-- being changed.

INSERT INTO perch_utilities
    (slug, display_name, requires_pod_id, pod_id_length, pod_id_prefix,
     slug_confirmed, is_active, account_number_length, state)
SELECT 'atlantic-city-electric', 'Atlantic City Electric', 1, 22, NULL, 1, 1, NULL, 'NJ'
WHERE NOT EXISTS (SELECT 1 FROM perch_utilities WHERE slug = 'atlantic-city-electric');

INSERT INTO perch_utilities
    (slug, display_name, requires_pod_id, pod_id_length, pod_id_prefix,
     slug_confirmed, is_active, account_number_length, state)
SELECT 'jersey-central-power-light', 'Jersey Central Power & Light', 1, 20, NULL, 1, 1, NULL, 'NJ'
WHERE NOT EXISTS (SELECT 1 FROM perch_utilities WHERE slug = 'jersey-central-power-light');

-- PE + 18 digits = 20 characters in total, which is what validate_pod_id()
-- compares against for a prefixed identifier.
INSERT INTO perch_utilities
    (slug, display_name, requires_pod_id, pod_id_length, pod_id_prefix,
     slug_confirmed, is_active, account_number_length, state)
SELECT 'pse-g-nj', 'PSE&G', 1, 20, 'PE', 1, 1, NULL, 'NJ'
WHERE NOT EXISTS (SELECT 1 FROM perch_utilities WHERE slug = 'pse-g-nj');

INSERT INTO perch_utilities
    (slug, display_name, requires_pod_id, pod_id_length, pod_id_prefix,
     slug_confirmed, is_active, account_number_length, state)
SELECT 'baltimore-gas-electric', 'Baltimore Gas & Electric', 1, 10, NULL, 1, 1, NULL, 'MD'
WHERE NOT EXISTS (SELECT 1 FROM perch_utilities WHERE slug = 'baltimore-gas-electric');

INSERT INTO perch_utilities
    (slug, display_name, requires_pod_id, pod_id_length, pod_id_prefix,
     slug_confirmed, is_active, account_number_length, state)
SELECT 'delmarva-power-md', 'Delmarva Power', 1, 22, NULL, 1, 1, NULL, 'MD'
WHERE NOT EXISTS (SELECT 1 FROM perch_utilities WHERE slug = 'delmarva-power-md');

INSERT INTO perch_utilities
    (slug, display_name, requires_pod_id, pod_id_length, pod_id_prefix,
     slug_confirmed, is_active, account_number_length, state)
SELECT 'pepco-md', 'Pepco', 1, 22, NULL, 1, 1, NULL, 'MD'
WHERE NOT EXISTS (SELECT 1 FROM perch_utilities WHERE slug = 'pepco-md');

INSERT INTO perch_utilities
    (slug, display_name, requires_pod_id, pod_id_length, pod_id_prefix,
     slug_confirmed, is_active, account_number_length, state)
SELECT 'potomac-edison-md', 'Potomac Edison', 1, 20, NULL, 1, 1, NULL, 'MD'
WHERE NOT EXISTS (SELECT 1 FROM perch_utilities WHERE slug = 'potomac-edison-md');
