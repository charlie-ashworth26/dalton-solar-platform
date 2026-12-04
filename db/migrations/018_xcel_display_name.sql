-- 018_xcel_display_name.sql
--
-- The Xcel Energy Minnesota row is labelled "Xcel Energy", not
-- "Xcel Energy Minnesota".
--
-- Migration 017 seeded display_name as "Xcel Energy Minnesota", which puts the
-- state into a rep-facing label and contradicts the rule the label layer
-- already documents. display_name_for_slug() in services/perch/utilities.py
-- drops a trailing state token precisely so a label does not read like the raw
-- slug: xcel-energy-mn derives "Xcel Energy" on its own, and 017's explicit
-- display_name overrode that derivation to re-add the thing it exists to
-- remove. The state belongs on the screen - the Availability step already
-- shows it beside the ZIP - not stapled to the utility's name.
--
-- Two markets whose utilities differ ONLY by that token would then show the
-- same label twice, and label_for_options() handles exactly that: it appends
-- the state to a label ONLY when the same label appears for more than one
-- state. No New York utility is called Xcel Energy, so "Xcel Energy" stays
-- clean today and would disambiguate itself automatically if Xcel were ever
-- enabled in a second market.
--
-- WHY A MIGRATION AND NOT AN EDIT TO 017: 017 has already run on staging.
-- Editing it would relabel a fresh database and leave every existing one still
-- on the old name. This is the only change that reaches them.
--
-- Data-only and additive: one UPDATE to one column of one row. No table is
-- created, altered or dropped, and no enrollment, customer or sales record is
-- touched. Re-running it is harmless, and it is scoped by slug so no other
-- utility's label can move.
--
-- The SLUG IS UNCHANGED. xcel-energy-mn is what Perch matches on and is what
-- every request carries; display_name is only ever read by a human. Nothing
-- that talks to Perch reads this column.

UPDATE perch_utilities
   SET display_name = 'Xcel Energy'
 WHERE slug = 'xcel-energy-mn';
