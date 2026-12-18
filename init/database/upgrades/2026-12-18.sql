-- Upgrade script: Azure export file URLs, run ids and the 'spatial' export format.
-- Change of WCRP output schema from <plan_code>_wcrp to <plan_output_schema>_wcrp.
--
-- Issues: 
-- https://github.com/Canadian-Wildlife-Federation/fishpass/issues/48
-- https://github.com/Canadian-Wildlife-Federation/fishpass/issues/50
--
-- Adds support.azure_export_files, where the Azure export saves the URL of every file it
-- uploads. The export does not create this table: an Azure export stops with an error until
-- this script has been run.
--
-- See:
--   fishpass_engine/docs/model_exports.md
--
-- Run by hand against the target FishPass database, after all the init scripts in
-- init/database and any earlier upgrade scripts in this folder, e.g.:
--   psql "host=... dbname=... user=..." -f init/database/upgrades/2026-12-18.sql
--
-- Not run by any GitHub Action. Safe to re-run (all statements are idempotent).

CREATE SCHEMA IF NOT EXISTS support;

-- support.azure_export_files
--
-- One row per file uploaded to Azure by the export, for every plan. A file that is exported
-- again to the same URL (same plan, export type, version and model run) updates its row.
--   run_id          -- the model run the file came from (<output_schema>.run_metadata.run_id)
--   export_id       -- the export that last wrote the file (one id each time the export runs)
--   export_type     -- versioned or unversioned
--   version         -- the version label; NULL when unversioned
--   file_name       -- the file name with its extension, without the run prefix (streams_as.kmz)
--   run_datetime    -- when the model run started
--   export_datetime -- when the file was last uploaded

CREATE TABLE IF NOT EXISTS support.azure_export_files (
	url text PRIMARY KEY,
	run_id uuid NOT NULL,
	export_id uuid NOT NULL,
	plan_code varchar NOT NULL,
	export_type varchar NOT NULL,
	version varchar,
	file_name varchar NOT NULL,
	run_datetime timestamptz NOT NULL,
	export_datetime timestamptz NOT NULL
);

ALTER TABLE support.azure_export_files OWNER TO fishpass;
-- =================================================================================
--  OPTIONAL: upgrade an existing model run
-- =================================================================================
-- A model run made before this upgrade cannot be exported as it is: its run_metadata table has
-- no run_id, and its azure_exports table lists the spatial datasets as 'geopackage', not
-- 'spatial'. Either re-run the model (the run rebuilds both tables, so nothing below is needed),
-- or run the statements below to export the existing run without re-running the model.
--
-- Run them once for each output schema, replacing model_example with the plan's output_schema.
--
-- 1. Give the run a run_id (the one existing row gets a new id).
-- ALTER TABLE model_example.run_metadata ADD COLUMN run_id uuid NOT NULL DEFAULT gen_random_uuid();
--
-- 2. Spatial exports are now listed as 'spatial', not 'geopackage'.
-- ALTER TABLE model_example.azure_exports DROP CONSTRAINT azure_exports_format_check;
-- UPDATE model_example.azure_exports SET format = 'spatial' WHERE format = 'geopackage';
-- ALTER TABLE model_example.azure_exports
--     ADD CONSTRAINT azure_exports_format_check CHECK (format IN ('csv', 'spatial'));

-- =================================================================================
--  WARNING: the WCRP schema is now named <output_schema>_wcrp, not <code>_wcrp
-- =================================================================================
-- The WCRP scripts (tracking table, ranked barriers, combined output view) now read and write
-- the schema <output_schema>_wcrp. Before this upgrade the schema was named <code>_wcrp.
--
-- This affects only a plan whose output_schema is different from its code. For such a plan the
-- scripts do NOT find the old schema. The next run creates a new, EMPTY tracking table in
-- <output_schema>_wcrp and ranks the barriers without the hand-entered tracking data. The old
-- schema is left in place with its tracking data, ranked tables and combined view, which are
-- no longer updated.
--
-- To keep the existing tracking data, rename the old schema BEFORE the next model run. Run the
-- statement once for each affected plan. The tables and the view move with the schema; their
-- names do not change.
--
-- Example for a plan with code 'ns' and output_schema 'ns_test':
-- ALTER SCHEMA ns_wcrp RENAME TO ns_test_wcrp;
--
-- The rename fails if <output_schema>_wcrp already exists (a model run was made after this
-- upgrade). In that case compare the two schemas by hand before you drop or rename either one.
-- After the rename, update any QGIS project that reads the old schema name.
