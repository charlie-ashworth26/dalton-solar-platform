-- 020_self_attestation_selection.sql
--
-- Record WHICH qualification route a self-attestation was submitted under,
-- and which assistance programs went with it.
--
-- WHY THIS IS NEEDED NOW
--     Until New Jersey, the route was never a choice. Every market either
--     published one source type (NY, VA) or required all of them (MN), so the
--     route could be re-derived from the market at any time and would always
--     come back the same.
--
--     NJ and MD publish TWO source types with single_source_type true and an
--     empty required list: the rep chooses one, and that choice is not
--     recoverable from the market afterwards. The regenerate path
--     (POST .../self-attestation/document) replays a stored submission, and
--     with nothing stored it re-derived the route - which for NJ and MD meant
--     falling back to qualifying income and regenerating a document that
--     contradicted the attestation the customer actually made. For NJ it
--     would also have dropped the assistance programs, which that route
--     requires.
--
--     So the selection is stored with the submission that used it, and the
--     replay reads it back instead of guessing.
--
-- SHAPE
--     Both columns are nullable TEXT holding a JSON array, and NULL means
--     "nothing recorded" - which is every row written before this migration.
--     A NULL route is read as "re-derive from the market", which is exactly
--     the old behaviour and is correct for NY, VA and MN: those markets have
--     no choice to forget.
--
--     JSON rather than two more tables because these are a payload echo, not
--     an entity: they exist to be sent back to Perch verbatim. Nothing joins
--     on them and nothing aggregates them.
--
-- Additive and migration-safe: two nullable columns added to one table. No
-- data is rewritten, no row is touched, nothing is dropped, and every existing
-- submission keeps working unchanged.

ALTER TABLE perch_self_attestation_submissions
    ADD COLUMN lmi_source_selection_json TEXT;

ALTER TABLE perch_self_attestation_submissions
    ADD COLUMN lmi_programs_json TEXT;
