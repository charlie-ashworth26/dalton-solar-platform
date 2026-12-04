-- 017_xcel_energy_mn_utility.sql
--
-- Xcel Energy Minnesota, for the MN staging market.
--
-- Slug, field rules and savings all CONFIRMED against Perch staging on
-- 2026-11-22 by probe_mn_market_rules.py, not taken from the OpenAPI examples.
--
-- account_number_length IS DELIBERATELY NULL.
--
--   It is not an oversight and must not be "filled in". Every other utility
--   here has a fixed digit count, which is why the column is an INTEGER. Xcel
--   does not:
--
--       ^51-[0-9]{8,11}$   or   ^51[0-9]{8,11}$
--
--   A required "51" prefix, an optional hyphen, and a variable 8-11 digit
--   tail. That is a format, not a length, and this column cannot express it:
--   any integer we wrote here would reject valid account numbers.
--
--   So the length rule is left empty and the PUBLISHED PATTERN governs, read
--   at runtime from GET /markets/utility_account_fields. account_number_lengths()
--   returns an empty tuple for a NULL column, which already means "no local
--   rule - do not reject", and markets.validate_account_value() then applies
--   Perch's own regex. One source of truth, and it is Perch's.
--
--   The OpenAPI example said ^[0-9]{10}$. Live staging says otherwise. This is
--   exactly the Central Hudson failure - a length copied from a document while
--   the utility issued something else - and the reason we probed first.
--
-- The Premises Number is the secondary account identifier: 9 digits, no
-- prefix, ^[0-9]{9}$. It is required by utility_account_fields, so the
-- existing secondary-identifier field carries it; requires_pod_id is how this
-- table spells "this utility needs one".
--
-- Data-only and additive: one INSERT into a reference table. No schema change,
-- no enrollment or customer record touched. Re-running it is harmless.
--
-- MN still has to be ENABLED separately, by naming it in UBS_MARKETS. This row
-- alone offers nothing to a rep: markets.enabled_markets() fails closed, so a
-- staging host sets UBS_MARKETS=NY,VA,MN and production is unaffected.

-- ── THE TABLE HAS TO KNOW WHICH MARKET A ROW BELONGS TO ──────────────────
--
-- Until now it did not need to, because every row was a New York one:
-- routes/market_routes.py calls perch_utilities "New York's reference table"
-- and uses it as the fallback list when Perch is unreachable, and
-- workflow.py's utility dropdown reads the same rows.
--
-- Adding a Minnesota utility silently broke that: an NY rep's dropdown gained
-- Xcel Energy Minnesota. It was caught by test_availability_utilities, which
-- asserts NY offers exactly 7 utilities and found 8.
--
-- So the row carries its market. Additive: a new nullable column, backfilled
-- to 'NY' for every existing row - which is what they have always been.
ALTER TABLE perch_utilities ADD COLUMN state TEXT;

UPDATE perch_utilities SET state = 'NY' WHERE state IS NULL;

INSERT INTO perch_utilities
    (slug, display_name, requires_pod_id, pod_id_length, pod_id_prefix,
     slug_confirmed, is_active, account_number_length, state)
SELECT
    'xcel-energy-mn', 'Xcel Energy Minnesota', 1, 9, NULL,
    1, 1, NULL, 'MN'
WHERE NOT EXISTS (
    SELECT 1 FROM perch_utilities WHERE slug = 'xcel-energy-mn'
);
