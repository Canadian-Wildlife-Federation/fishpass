"""Tests for fishpass_engine/scripts/azure_export.py and the export SQL added by
postprocess_views.py, rank_barriers.py and create_combined_view.py -- no database or Azure.

Run with: python -m unittest fishpass_engine.tests.test_azure_export
"""

import sys
import tempfile
import types
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

for _module_name in ("psycopg", "requests"):
	if _module_name not in sys.modules:
		try:
			__import__(_module_name)
		except ImportError:
			sys.modules[_module_name] = types.ModuleType(_module_name)

import azure_export as ae  # noqa: E402
import create_combined_view as ccv  # noqa: E402
import postprocess_views as pv  # noqa: E402
import utils  # noqa: E402

RUN_DT = datetime(2026, 10, 7, 14, 30, 0, tzinfo=timezone.utc)
RUN_ID = uuid.UUID("0b0f6e0c-5d1b-4c58-9d0a-3f6f2b1c7a11")
EXPORT_ID = uuid.UUID("7c9e6679-7425-40de-944b-e07fc1f90ae7")


class FakeCursor:
	def __init__(self, fetch=None, description=None):
		self.executed = []
		self.fetch = list(fetch or [])
		self.description = description

	def execute(self, sql, params=None):
		self.executed.append((" ".join(sql.split()), params))

	def fetchall(self):
		return self.fetch.pop(0) if self.fetch else []

	def __enter__(self):
		return self

	def __exit__(self, *exc):
		return False


class FakeConn:
	def __init__(self, cursor):
		self._cursor = cursor
		self.commits = 0

	def cursor(self):
		return self._cursor

	def commit(self):
		self.commits += 1


class ContainerNameTests(unittest.TestCase):
	def test_doc_examples(self):
		for code, expected in (
			("ns", "fishpass-ns"),
			("asf_phase1", "fishpass-asf-phase1"),
			("ASF_Phase_1", "fishpass-asf-phase-1"),
			("ns__2026_", "fishpass-ns-2026"),
		):
			self.assertEqual(ae.container_name(code), expected)

	def test_spaces_and_other_characters(self):
		self.assertEqual(ae.container_name("My Plan!#1"), "fishpass-my-plan1")

	def test_too_long(self):
		self.assertEqual(len(ae.container_name("a" * 54)), 63)
		with self.assertRaises(SystemExit):
			ae.container_name("a" * 55)

	def test_empty(self):
		with self.assertRaises(SystemExit):
			ae.container_name("___")


class ValidateExportArgsTests(unittest.TestCase):
	def test_versioned(self):
		self.assertEqual(ae.validate_export_args("versioned", "v1.2_A"), "v1.2_A")
		self.assertEqual(ae.validate_export_args("versioned", "a" * 16), "a" * 16)

	def test_versioned_needs_version(self):
		for bad in (None, ""):
			with self.assertRaises(SystemExit):
				ae.validate_export_args("versioned", bad)

	def test_bad_versions(self):
		for bad in ("a" * 17, "v1-2", "v 1", "v1/2"):
			with self.assertRaises(SystemExit):
				ae.validate_export_args("versioned", bad)

	def test_unversioned_ignores_version(self):
		self.assertIsNone(ae.validate_export_args("unversioned", "v1.2"))
		self.assertIsNone(ae.validate_export_args("unversioned", None))

	def test_bad_type(self):
		with self.assertRaises(SystemExit):
			ae.validate_export_args("release", "v1")


class BlobNameTests(unittest.TestCase):
	def test_doc_examples(self):
		versioned = ae.run_folder("ns", "v1.2", RUN_DT)
		self.assertEqual(
			ae.blob_name("versioned", versioned, "streams_as.gpkg"),
			"runs/versioned/ns_v1.2_20261007143000/ns_v1.2_20261007143000_streams_as.gpkg",
		)
		self.assertEqual(
			ae.blob_name("versioned", versioned, "metadata.yaml"),
			"runs/versioned/ns_v1.2_20261007143000/ns_v1.2_20261007143000_metadata.yaml",
		)
		self.assertEqual(
			ae.blob_name("unversioned", ae.run_folder("ns", None, RUN_DT), "streams_as.gpkg"),
			"runs/unversioned/ns_20261007143000/ns_20261007143000_streams_as.gpkg",
		)

	def test_run_time_written_in_utc(self):
		local = RUN_DT.astimezone(timezone(timedelta(hours=-3)))
		self.assertEqual(ae.run_folder("ns", None, local), "ns_20261007143000")


class MetadataYamlTests(unittest.TestCase):
	META = {
		"plan_code": "ns",
		"run_id": RUN_ID,
		"run_datetime": RUN_DT,
		"total_runtime": timedelta(hours=1, minutes=34, seconds=48),
		"github_user": "egouge",
		"github_branch": "main",
		"commit_sha": "633f011d5c0e4b7a9f2e8d1c3b6a5f4e7d8c9b0a",
	}

	def test_matches_doc_example(self):
		text = ae.metadata_yaml(
			self.META, "versioned", "v1.2", datetime(2026, 10, 7, 16, 5, 12, tzinfo=timezone.utc), EXPORT_ID
		)
		self.assertEqual(
			text,
			'plan_code: "ns"\n'
			'run_id: "0b0f6e0c-5d1b-4c58-9d0a-3f6f2b1c7a11"\n'
			'export_id: "7c9e6679-7425-40de-944b-e07fc1f90ae7"\n'
			'export_type: "versioned"\n'
			'version: "v1.2"\n'
			'run_datetime: "2026-10-07T14:30:00Z"\n'
			'export_datetime: "2026-10-07T16:05:12Z"\n'
			'total_runtime: "01:34:48"\n'
			'github_user: "egouge"\n'
			'github_branch: "main"\n'
			'commit_sha: "633f011d5c0e4b7a9f2e8d1c3b6a5f4e7d8c9b0a"\n',
		)

	def test_unversioned_version_is_null(self):
		text = ae.metadata_yaml(self.META, "unversioned", None, RUN_DT, EXPORT_ID)
		self.assertIn("version: null\n", text)

	def test_is_valid_yaml_with_text_values(self):
		import yaml

		data = yaml.safe_load(ae.metadata_yaml(self.META, "versioned", "1.2", RUN_DT, EXPORT_ID))
		self.assertEqual(data["version"], "1.2")
		self.assertEqual(data["total_runtime"], "01:34:48")

	def test_runtime_over_24_hours(self):
		self.assertEqual(utils.format_runtime(timedelta(hours=26, minutes=1, seconds=2)), "26:01:02")


class ControlTableTests(unittest.TestCase):
	def test_create_export_tables(self):
		cursor = FakeCursor()
		ae.create_export_tables(cursor, "model_test")
		sql = " ".join(s for s, _ in cursor.executed)
		self.assertIn('CREATE TABLE "model_test".azure_exports', sql)
		self.assertIn("CHECK (format IN ('csv', 'spatial'))", sql)
		self.assertIn('CREATE TABLE "model_test".run_metadata', sql)
		self.assertIn("run_id uuid NOT NULL DEFAULT gen_random_uuid()", sql)

	def test_add_export_uses_parameters(self):
		cursor = FakeCursor()
		ae.add_export(cursor, "model_test", "streams_as", "SELECT 1", "spatial")
		sql, params = cursor.executed[-1]
		self.assertIn('INSERT INTO "model_test".azure_exports', sql)
		self.assertEqual(params, ("streams_as", "SELECT 1", "spatial"))

	def test_add_export_does_not_query_the_export_sql(self):
		cursor = FakeCursor(description=[("id",), ("geometry",)])
		ae.add_export(cursor, "model_test", "streams_as", "SELECT 1", "spatial")
		self.assertEqual(len(cursor.executed), 1)
		self.assertIn("INSERT INTO", cursor.executed[0][0])

	def test_check_spatial_columns_reads_names_without_fetching_rows(self):
		cursor = FakeCursor(description=[("stream_id",), ("geometry",)])
		exports = [("streams_as", "SELECT 1;", "spatial"), ("connectivity_summary", "SELECT 2", "csv")]
		ae.check_spatial_columns(cursor, "model_test", exports)
		# Only the spatial export is queried, and a trailing ; is removed.
		self.assertEqual([sql for sql, _ in cursor.executed], ["SELECT * FROM (SELECT 1) AS export_columns LIMIT 0;"])

	def test_check_spatial_columns_rejects_kml_reserved_columns(self):
		for reserved in ("id", "name", "description", "ID", "Name"):
			with self.subTest(column=reserved):
				cursor = FakeCursor(description=[(reserved,), ("geometry",)])
				exports = [("streams_as", "SELECT 1", "spatial"), ("structures", "SELECT 2", "spatial")]
				with self.assertRaises(SystemExit) as raised:
					ae.check_spatial_columns(cursor, "model_test", exports)
				# Every spatial export is checked before exiting, so all problems are reported at once.
				self.assertEqual(len(cursor.executed), 2)
				self.assertIn(f"streams_as ({reserved}); structures ({reserved})", str(raised.exception))
				self.assertIn("model_test.azure_exports", str(raised.exception))

	def test_check_spatial_columns_ignores_csv_exports(self):
		cursor = FakeCursor(description=[("id",), ("name",)])
		ae.check_spatial_columns(cursor, "model_test", [("ranked_barriers_as_spawn", "SELECT 1", "csv")])
		self.assertEqual(cursor.executed, [])

	def test_add_export_rejects_bad_name_or_format(self):
		with self.assertRaises(SystemExit):
			ae.add_export(FakeCursor(), "model_test", "bad name", "SELECT 1", "csv")
		with self.assertRaises(SystemExit):
			ae.add_export(FakeCursor(), "model_test", "ok", "SELECT 1", "shp")
		with self.assertRaises(SystemExit):
			ae.add_export(FakeCursor(), "model_test", "ok", "SELECT 1", "geopackage")

	def test_write_run_metadata_reads_files(self):
		cursor = FakeCursor()
		with mock.patch.dict("os.environ", {"GITHUB_ACTOR": "u", "GITHUB_REF_NAME": "b", "GITHUB_SHA": "s"}):
			ae.write_run_metadata(cursor, "model_test", "example", RUN_DT, timedelta(seconds=5))
		_, params = cursor.executed[-1]
		self.assertEqual(params[:6], (RUN_DT, "u", "b", "s", "example", timedelta(seconds=5)))
		self.assertEqual(params[6], (utils.MODELS_DIR / "example.yaml").read_text(encoding="utf-8"))
		self.assertEqual(params[7], utils.SPECIES_PARAMS_FILE.read_text(encoding="utf-8"))


class CatalogColumnTests(unittest.TestCase):
	def test_conversions(self):
		geom = "snapped_geometry"
		self.assertEqual(
			ae.catalog_column_expr("feature_id", "uuid", "b", "U", geom), '"feature_id"::text AS "feature_id"'
		)
		self.assertEqual(
			ae.catalog_column_expr("priority", "tt_priority", "e", "E", geom), '"priority"::text AS "priority"'
		)
		self.assertEqual(
			ae.catalog_column_expr("ids", "_uuid", "b", "A", geom), 'array_to_string("ids", \'|\') AS "ids"'
		)
		self.assertEqual(ae.catalog_column_expr("n", "int4", "b", "N", geom), '"n"')
		self.assertEqual(ae.catalog_column_expr(geom, "geometry", "b", "U", geom), '"snapped_geometry" AS "geometry"')
		self.assertIsNone(ae.catalog_column_expr("geometry", "geometry", "b", "U", geom))


class ExportSqlTests(unittest.TestCase):
	def test_natural_barriers(self):
		sql = pv.natural_barriers_export_sql("model_test", "as", {"spawn", "rear"})
		self.assertIn('"feature_id"::text AS "feature_id"', sql)
		self.assertIn('"stream_name_en"', sql)
		self.assertIn("array_to_string(\"upstream_anthro_spawn_ids\", '|')", sql)
		self.assertIn('"spawn_functional_weighted_disconnected_upstream_length"', sql)
		self.assertIn('"rear_upstream_length"', sql)
		self.assertIn('"upstream_stream_length"', sql)
		self.assertIn('"spawn_upstream_below_gradient_threshold_length"', sql)
		self.assertIn('"rear_upstream_below_gradient_threshold_length"', sql)
		self.assertNotIn("spawnrear_upstream_length", sql)
		self.assertNotIn("downstream_natural_spawn_ids", sql)
		self.assertNotIn("edge_id", sql)
		self.assertIn('"snapped_geometry" AS "geometry"', sql)
		self.assertEqual(sql.count("geometry"), 2)
		self.assertTrue(sql.endswith('FROM "model_test"."natural_barriers_as"'))

	def test_streams(self):
		sql = pv.streams_export_sql("model_test", "as", {"spawn"})
		self.assertIn('"id"::text AS "stream_id"', sql)
		self.assertNotIn('AS "id"', sql)
		self.assertIn('"stream_name_en"', sql)
		self.assertIn('"spawn_weighted_connected_length"', sql)
		self.assertNotIn("rear_weighted_length", sql)
		self.assertIn("array_to_string(\"downstream_anthro_rear_ids\", '|')", sql)
		self.assertNotIn("edge_id", sql)
		self.assertTrue(sql.endswith('FROM "model_test"."streams_as"'))

	def test_connectivity_summary(self):
		sql = pv.connectivity_summary_export_sql("model_test")
		self.assertEqual(sql.count(","), 13)
		self.assertTrue(sql.endswith('FROM "model_test".watershed_summary_stats'))

	def test_ranked_barriers(self):
		import rank_barriers as rb

		plan = {"output_schema": "model_test", "code": "ns", "reporting_species_lifecycles": [("as", "spawn")]}
		with (
			mock.patch.object(rb, "wcrp_setting", return_value=0),
			mock.patch.object(rb, "get_db_roles", return_value={"owner": "o", "grant_all": (), "grant_select": ()}),
		):
			c = rb.RankingConfig(plan, "as", "spawn")
		sql = rb.ranked_barriers_export_sql(c)
		self.assertIn('"total_spawn_hab_gain_group_km"', sql)
		self.assertIn('array_to_string("downstr_group_ids", \'|\') AS "downstr_group_ids"', sql)
		self.assertIn('"rank_w_total_upstr_spawn_hab"', sql)
		self.assertIn('"as_rear_passability"', sql)
		self.assertTrue(sql.endswith('FROM "model_test_wcrp"."ranked_barriers_as_spawn_ns"'))

	def test_structures(self):
		columns = [
			("feature_id", "uuid", "b", "U"),
			("feature_type", "varchar", "b", "S"),
			("snapped_geometry", "geometry", "b", "U"),
			("downstr_group_ids_as_spawn", "_int4", "b", "A"),
			("priority", "tt_priority_type", "e", "E"),
			("estimated_cost_dollars", "numeric", "b", "N"),
		]
		sql = ccv.structures_export_sql("ns_wcrp", columns)
		self.assertIn('"feature_id"::text AS "feature_id"', sql)
		self.assertIn('"priority"::text AS "priority"', sql)
		self.assertIn("array_to_string(\"downstr_group_ids_as_spawn\", '|')", sql)
		self.assertIn('"snapped_geometry" AS "geometry"', sql)
		self.assertTrue(sql.endswith('FROM "ns_wcrp"."combined_output_table_vw"'))

	def test_dollar_columns_renamed(self):
		for raw, out in (
			("estimated_cost_$", "estimated_cost_dollars"),
			("estimated_rehabilitation_cost_$", "estimated_rehabilitation_cost_dollars"),
			("actual_project_cost_$", "actual_project_cost_dollars"),
		):
			self.assertEqual(ccv.TRACKING_ALIAS_OVERRIDES[raw], out)


class BarrierViewsAddExportsTests(unittest.TestCase):
	def test_rows_added_per_species(self):
		cursor = FakeCursor()
		conn = FakeConn(cursor)
		plan = {
			"output_schema": "model_test",
			"structure_types": ["dams"],
			"reporting_species_lifecycles": [("as", "rear"), ("ae", "spawn")],
		}
		pv.create_barrier_views(conn, cursor, plan)
		names = [params[0] for sql, params in cursor.executed if sql.startswith("INSERT INTO")]
		self.assertEqual(
			sorted(names),
			sorted(["natural_barriers_as", "natural_barriers_ae", "streams_as", "streams_ae", "connectivity_summary"]),
		)


class OgrCommandTests(unittest.TestCase):
	def test_password_not_in_command(self):
		env = {
			"FISHPASS_HOST": "h",
			"FISHPASS_PORT": "5432",
			"FISHPASS_DBNAME": "d b",
			"FISHPASS_USER": "u",
			"FISHPASS_PASSWORD": "secret",
		}
		with mock.patch.dict("os.environ", env):
			cmd = ae.ogr2ogr_command(Path("x.gpkg"), "SELECT 1;", "streams_as")
		self.assertNotIn("secret", " ".join(cmd))
		self.assertIn("PG:host='h' port='5432' dbname='d b' user='u'", cmd)
		self.assertEqual(cmd[cmd.index("-sql") + 1], "SELECT 1")
		self.assertEqual(cmd[cmd.index("-nln") + 1], "streams_as")
		self.assertEqual(cmd[cmd.index("-f") + 1], "GPKG")
		self.assertIn("GEOMETRY_NAME=geometry", cmd)
		self.assertNotIn("-t_srs", cmd)

	def test_kmz_command(self):
		env = {
			"FISHPASS_HOST": "h",
			"FISHPASS_PORT": "5432",
			"FISHPASS_DBNAME": "d",
			"FISHPASS_USER": "u",
			"FISHPASS_PASSWORD": "secret",
		}
		with mock.patch.dict("os.environ", env):
			cmd = ae.ogr2ogr_command(Path("x.kmz"), "SELECT 1;", "streams_as", "kmz")
		self.assertNotIn("secret", " ".join(cmd))
		self.assertEqual(cmd[cmd.index("-f") + 1], "LIBKML")
		self.assertEqual(cmd[cmd.index("-f") + 2], "x.kmz")
		self.assertEqual(cmd[cmd.index("-t_srs") + 1], "EPSG:4326")
		self.assertEqual(cmd[cmd.index("-sql") + 1], "SELECT 1")
		self.assertEqual(cmd[cmd.index("-nln") + 1], "streams_as")
		self.assertNotIn("GEOMETRY_NAME=geometry", cmd)


class RunExportTests(unittest.TestCase):
	META_ROW = (RUN_DT, "u", "main", "abc", "ns", timedelta(minutes=5), "plan: 1\n", "species: 1\n", RUN_ID)
	EXPORTS = [("streams_as", "SELECT 1", "spatial"), ("connectivity_summary", "SELECT 2", "csv")]

	def _conn(self, tables_exist=True, meta=None, exports=None):
		cursor = FakeCursor(fetch=[[meta or self.META_ROW], exports or []])
		return FakeConn(cursor)

	def test_missing_tables(self):
		conn = self._conn()
		with (
			mock.patch.object(ae, "check_export_environment"),
			mock.patch.object(ae, "table_exists", return_value=False),
			self.assertRaises(SystemExit) as ctx,
		):
			ae.run_export(conn, "ns", "ns_out", "azure", "unversioned", None)
		self.assertIn("current plan file", str(ctx.exception))

	def test_plan_code_mismatch(self):
		conn = self._conn(meta=(RUN_DT, "u", "main", "abc", "other", None, "", "", RUN_ID))
		with (
			mock.patch.object(ae, "check_export_environment"),
			mock.patch.object(ae, "table_exists", return_value=True),
			self.assertRaises(SystemExit),
		):
			ae.run_export(conn, "ns", "ns_out", "azure", "unversioned", None)

	def test_reserved_column_stops_export_before_any_file(self):
		conn = self._conn(exports=self.EXPORTS)
		conn._cursor.description = [("id",), ("geometry",)]
		with (
			mock.patch.object(ae, "check_export_environment"),
			mock.patch.object(ae, "table_exists", return_value=True),
			mock.patch.object(ae, "get_container") as get_container,
			mock.patch.object(ae, "write_geopackage") as write_geopackage,
			self.assertRaises(SystemExit) as ctx,
		):
			ae.run_export(conn, "ns", "ns_out", "azure", "versioned", "v1")
		self.assertIn("streams_as (id)", str(ctx.exception))
		get_container.assert_not_called()
		write_geopackage.assert_not_called()

	def test_uploads_every_file(self):
		conn = self._conn(exports=self.EXPORTS)
		container = mock.Mock(container_name="fishpass-ns", url="https://acct/fishpass-ns")
		uploads = []

		def fake_upload(_container, path, blob, content_type):
			uploads.append((blob, content_type))

		with (
			mock.patch.object(ae, "check_export_environment"),
			mock.patch.object(ae, "table_exists", return_value=True),
			mock.patch.object(ae, "get_blob_service_client"),
			mock.patch.object(ae, "get_container", return_value=container) as get_container,
			mock.patch.object(ae, "write_geopackage", side_effect=lambda sql, path, name: path.write_text("g")),
			mock.patch.object(ae, "write_csv", side_effect=lambda conn, sql, path: path.write_text("c")),
			mock.patch.object(ae, "upload_file", side_effect=fake_upload),
		):
			urls = ae.run_export(conn, "ns", "ns_out", "azure", "versioned", "v1")

		get_container.assert_called_once()
		self.assertEqual(get_container.call_args[0][1], "fishpass-ns")
		prefix = "runs/versioned/ns_v1_20261007143000/ns_v1_20261007143000_"
		self.assertEqual(
			uploads,
			[
				(prefix + "streams_as.gpkg", "application/geopackage+sqlite3"),
				(prefix + "connectivity_summary.csv", "text/csv"),
				(prefix + "model_plan.yaml", "application/yaml"),
				(prefix + "fish_species_parameters.yaml", "application/yaml"),
				(prefix + "metadata.yaml", "application/yaml"),
			],
		)
		self.assertEqual(len(urls), 5)

	def _azure_export(self, export_format):
		"""Run an Azure export of EXPORTS; returns (conn, urls, uploads, write_geopackage mock)."""
		conn = self._conn(exports=self.EXPORTS)
		container = mock.Mock(container_name="fishpass-ns", url="https://acct/fishpass-ns")
		uploads = []
		with (
			mock.patch.object(ae, "check_export_environment"),
			mock.patch.object(ae, "table_exists", return_value=True),
			mock.patch.object(ae, "get_blob_service_client"),
			mock.patch.object(ae, "get_container", return_value=container),
			mock.patch.object(
				ae, "write_geopackage", side_effect=lambda sql, path, name: path.write_text("g")
			) as write_geopackage,
			mock.patch.object(ae, "write_kmz", side_effect=lambda sql, path, name: path.write_text("k")),
			mock.patch.object(ae, "write_csv", side_effect=lambda conn, sql, path: path.write_text("c")),
			mock.patch.object(ae, "upload_file", side_effect=lambda c, path, blob, ct: uploads.append((blob, ct))),
		):
			urls = ae.run_export(conn, "ns", "ns_out", "azure", "versioned", "v1", export_format=export_format)
		return conn, urls, uploads, write_geopackage

	def test_kmz_format(self):
		_conn, _urls, uploads, write_geopackage = self._azure_export("kmz")
		prefix = "runs/versioned/ns_v1_20261007143000/ns_v1_20261007143000_"
		self.assertEqual(
			uploads[:2],
			[
				(prefix + "streams_as.kmz", "application/vnd.google-earth.kmz"),
				(prefix + "connectivity_summary.csv", "text/csv"),
			],
		)
		self.assertEqual(len(uploads), 5)
		write_geopackage.assert_not_called()

	def test_both_formats(self):
		_conn, _urls, uploads, _write_geopackage = self._azure_export("both")
		prefix = "runs/versioned/ns_v1_20261007143000/ns_v1_20261007143000_"
		self.assertEqual(
			uploads[:3],
			[
				(prefix + "streams_as.gpkg", "application/geopackage+sqlite3"),
				(prefix + "streams_as.kmz", "application/vnd.google-earth.kmz"),
				(prefix + "connectivity_summary.csv", "text/csv"),
			],
		)
		self.assertEqual(len(uploads), 6)

	def test_azure_export_saves_urls(self):
		conn, urls, _uploads, _write_geopackage = self._azure_export("both")
		inserts = [(sql, params) for sql, params in conn.cursor().executed if "azure_export_files" in sql]
		self.assertEqual(len(inserts), 6)
		for sql, _params in inserts:
			self.assertIn("INSERT INTO support.azure_export_files", sql)
			self.assertIn("ON CONFLICT (url) DO UPDATE", sql)
		self.assertEqual([params[0] for _sql, params in inserts], urls)
		self.assertEqual(
			[params[6] for _sql, params in inserts],
			[
				"streams_as.gpkg",
				"streams_as.kmz",
				"connectivity_summary.csv",
				"model_plan.yaml",
				"fish_species_parameters.yaml",
				"metadata.yaml",
			],
		)
		# url, run_id, export_id, plan_code, export_type, version, file_name, run_datetime, export_datetime
		export_ids = {params[2] for _sql, params in inserts}
		self.assertEqual(len(export_ids), 1)
		self.assertIsInstance(export_ids.pop(), uuid.UUID)
		for _sql, params in inserts:
			self.assertEqual(
				(params[1], params[3], params[4], params[5], params[7]), (RUN_ID, "ns", "versioned", "v1", RUN_DT)
			)
			self.assertEqual(
				params[0],
				"https://acct/fishpass-ns/runs/versioned/ns_v1_20261007143000/ns_v1_20261007143000_" + params[6],
			)
		self.assertEqual(len({params[8] for _sql, params in inserts}), 1)

	def test_failed_export_keeps_uploaded_file_rows(self):
		"""A file's URL is saved and committed as soon as it is uploaded, so the files uploaded
		before a failure are still listed."""
		conn = self._conn(exports=self.EXPORTS)
		container = mock.Mock(container_name="fishpass-ns", url="https://acct/fishpass-ns")
		commits_at_failure = []

		def fail_kmz(sql, path, name):
			commits_at_failure.append(conn.commits)
			raise RuntimeError("ogr2ogr failed for streams_as: boom")

		with (
			mock.patch.object(ae, "check_export_environment"),
			mock.patch.object(ae, "table_exists", return_value=True),
			mock.patch.object(ae, "get_blob_service_client"),
			mock.patch.object(ae, "get_container", return_value=container),
			mock.patch.object(ae, "write_geopackage", side_effect=lambda sql, path, name: path.write_text("g")),
			mock.patch.object(ae, "write_kmz", side_effect=fail_kmz),
			mock.patch.object(ae, "write_csv", side_effect=lambda conn, sql, path: path.write_text("c")),
			mock.patch.object(ae, "upload_file"),
			self.assertRaises(RuntimeError),
		):
			ae.run_export(conn, "ns", "ns_out", "azure", "versioned", "v1", export_format="both")

		inserts = [params for sql, params in conn.cursor().executed if "azure_export_files" in sql]
		self.assertEqual([params[6] for params in inserts], ["streams_as.gpkg"])
		# One commit after the setup reads, one for the GeoPackage row -- both before the failure.
		self.assertEqual(commits_at_failure, [2])

	def test_missing_export_files_table(self):
		conn = self._conn(exports=self.EXPORTS)
		with (
			mock.patch.object(ae, "check_export_environment"),
			mock.patch.object(
				ae, "table_exists", side_effect=lambda cursor, schema, table: table != "azure_export_files"
			),
			mock.patch.object(ae, "get_blob_service_client"),
			mock.patch.object(ae, "get_container") as get_container,
			mock.patch.object(ae, "upload_file") as upload_file,
			self.assertRaises(SystemExit) as ctx,
		):
			ae.run_export(conn, "ns", "ns_out", "azure", "unversioned", None)
		self.assertIn("support.azure_export_files does not exist", str(ctx.exception))
		self.assertIn("The database needs to be upgraded", str(ctx.exception))
		get_container.assert_not_called()
		upload_file.assert_not_called()

	def test_local_export_writes_every_file(self):
		conn = self._conn(exports=self.EXPORTS)
		with (
			tempfile.TemporaryDirectory() as out,
			mock.patch.dict("os.environ", {"GITHUB_ACTIONS": ""}),
			mock.patch.object(ae, "check_ogr2ogr"),
			mock.patch.object(ae, "table_exists", side_effect=lambda cursor, schema, table: schema != "support"),
			mock.patch.object(ae, "get_container") as get_container,
			mock.patch.object(ae, "write_geopackage", side_effect=lambda sql, path, name: path.write_text("g")),
			mock.patch.object(ae, "write_csv", side_effect=lambda conn, sql, path: path.write_text("c")),
		):
			paths = ae.run_export(conn, "ns", "ns_out", "local", "versioned", "v1", out)
			folder = Path(out) / "fishpass-ns" / "runs" / "versioned" / "ns_v1_20261007143000"
			written = sorted(p.name for p in folder.iterdir())

		get_container.assert_not_called()
		self.assertFalse(any("azure_export_files" in sql for sql, _params in conn.cursor().executed))
		prefix = "ns_v1_20261007143000_"
		self.assertEqual(
			written,
			sorted(
				prefix + name
				for name in (
					"streams_as.gpkg",
					"connectivity_summary.csv",
					"model_plan.yaml",
					"fish_species_parameters.yaml",
					"metadata.yaml",
				)
			),
		)
		self.assertEqual(len(paths), 5)


class ExportLocationTests(unittest.TestCase):
	def test_resolve(self):
		self.assertEqual(ae.resolve_export_location(True, False, None, "unversioned"), "azure")
		self.assertEqual(ae.resolve_export_location(False, True, "d", "unversioned"), "local")
		self.assertIsNone(ae.resolve_export_location(False, False, None, None))

	def test_resolve_errors(self):
		for args in (
			(True, True, "d", "unversioned"),  # both
			(False, True, None, "unversioned"),  # no directory
			(False, False, "d", "unversioned"),  # directory without --export-to-local
			(False, True, "d", None),  # no export type
		):
			with self.subTest(args=args), self.assertRaises(SystemExit):
				ae.resolve_export_location(*args)

	def test_local_refused_in_github_actions(self):
		with (
			mock.patch.dict("os.environ", {"GITHUB_ACTIONS": "true"}),
			mock.patch.object(ae, "check_ogr2ogr"),
			self.assertRaises(SystemExit) as ctx,
		):
			ae.check_export_environment("ns", "local", "somewhere")
		self.assertIn("GitHub Actions", str(ctx.exception))

	def test_local_creates_directory(self):
		with (
			tempfile.TemporaryDirectory() as tmp,
			mock.patch.dict("os.environ", {"GITHUB_ACTIONS": ""}),
			mock.patch.object(ae, "check_ogr2ogr"),
		):
			target = Path(tmp) / "a" / "b"
			ae.check_export_environment("ns", "local", str(target))
			self.assertTrue(target.is_dir())

	def test_kmz_needs_libkml_driver(self):
		formats = "  GPKG -raster,vector- (rw+vs): GeoPackage\n  KML -vector- (rw+v): Keyhole Markup Language (KML)\n"
		for export_format in ("kmz", "both"):
			with (
				self.subTest(export_format=export_format),
				tempfile.TemporaryDirectory() as tmp,
				mock.patch.dict("os.environ", {"GITHUB_ACTIONS": ""}),
				mock.patch.object(ae, "check_ogr2ogr"),
				mock.patch.object(ae.subprocess, "run", return_value=mock.Mock(stdout=formats)),
				self.assertRaises(SystemExit) as ctx,
			):
				ae.check_export_environment("ns", "local", tmp, export_format)
			self.assertIn("LIBKML", str(ctx.exception))

	def test_kmz_with_libkml_driver(self):
		formats = "  LIBKML -vector- (rw+uv): Keyhole Markup Language (LIBKML) (*.kml, *.kmz)\n"
		with (
			tempfile.TemporaryDirectory() as tmp,
			mock.patch.dict("os.environ", {"GITHUB_ACTIONS": ""}),
			mock.patch.object(ae, "check_ogr2ogr"),
			mock.patch.object(ae.subprocess, "run", return_value=mock.Mock(stdout=formats)) as run,
		):
			ae.check_export_environment("ns", "local", tmp, "kmz")
			run.assert_called_once()

	def test_geopackage_skips_libkml_check(self):
		with (
			tempfile.TemporaryDirectory() as tmp,
			mock.patch.dict("os.environ", {"GITHUB_ACTIONS": ""}),
			mock.patch.object(ae, "check_ogr2ogr"),
			mock.patch.object(ae.subprocess, "run") as run,
		):
			ae.check_export_environment("ns", "local", tmp, "geopackage")
			run.assert_not_called()

	def test_bad_export_format(self):
		with mock.patch.object(ae, "check_ogr2ogr"), self.assertRaises(SystemExit):
			ae.check_export_environment("ns", "local", "somewhere", "kml")


if __name__ == "__main__":
	unittest.main()
