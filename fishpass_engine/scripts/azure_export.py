#!/usr/bin/env python3
"""Export a model run's results to Azure Blob Storage (fishpass_engine/docs/model_exports.md).

Two control tables in the plan's output schema drive the export, so it only needs the database:

  * <output_schema>.azure_exports -- one row per dataset: file_name, sql, format (csv/spatial).
    The scripts that create each output add its row during the model run.
  * <output_schema>.run_metadata  -- one row of run details (run id, run date/time, GitHub
    user/branch/commit, runtime, and the plan + species parameter files used for the run).

Files go to the container `fishpass-<plan code>` under
`runs/<type>/<code>[_<version>]_<yyyymmddhhmmss>/`, named with the same prefix. Spatial datasets
are written as GeoPackage, KMZ or both (--export-format); the others as CSV.

An Azure export also saves the URL of every uploaded file to support.azure_export_files, as each
file is uploaded. The table is created by init/database/upgrades/2026-12-18.sql (not by this script).

Azure sign-in uses DefaultAzureCredential: on GitHub this is the azure/login (OIDC) session; locally
it is the user's `az login`. No Azure secret is stored. The storage account comes from the
AZURE_STORAGE_ACCOUNT_URL environment variable. GeoPackage and KMZ files are written with GDAL's
ogr2ogr, which must be on PATH (KMZ also needs GDAL's LIBKML driver).

Run on its own (the export-only GitHub action) with:
    python azure_export.py <plan_code> --export-to-azure --export-type versioned --export-version v1.2 --export-format both

For local runs only, the files can instead be written to a local directory (same folder layout and
file names as in Azure, under <directory>/<container>/). No Azure sign-in is needed:
    python azure_export.py <plan_code> --export-type unversioned --export-to-local --local-export-directory C:/temp/exports
Local export is refused when running in GitHub Actions.
"""

import argparse
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

from db import db_connect, quote_ident, require_env, table_exists
from utils import (
	MODELS_DIR,
	SAFE_NAME_RE,
	SPECIES_PARAMS_FILE,
	format_runtime,
	run_details,
	setup_logging,
	write_job_summary,
)

logger = logging.getLogger(__name__)

EXPORTS_TABLE = "azure_exports"
METADATA_TABLE = "run_metadata"

# The URL of every file uploaded to Azure is saved here. The table is created by the upgrade
# script, not by this script.
SUPPORT_SCHEMA = "support"
EXPORT_FILES_TABLE = "azure_export_files"

EXPORT_TYPES = ("versioned", "unversioned")
EXPORT_LOCATIONS = ("azure", "local")
# The file format(s) the spatial datasets are written in (--export-format).
EXPORT_FORMATS = ("geopackage", "kmz", "both")
VERSION_RE = re.compile(r"^[A-Za-z0-9_.]{1,16}$")

# The azure_exports.format values. A spatial dataset is written in the chosen export format(s).
FORMATS = ("csv", "spatial")

# Column names a spatial export must not return: GDAL's LIBKML driver writes them as the KML
# feature id, name and description and leaves them out of the KMZ attribute table.
KML_RESERVED_COLUMNS = ("id", "name", "description")

# file format -> (file extension, blob content type)
FILE_FORMATS = {
	"csv": ("csv", "text/csv"),
	"geopackage": ("gpkg", "application/geopackage+sqlite3"),
	"kmz": ("kmz", "application/vnd.google-earth.kmz"),
}
YAML_CONTENT_TYPE = "application/yaml"

CONTAINER_PREFIX = "fishpass-"
CONTAINER_MAX_LENGTH = 63

ACCOUNT_URL_ENV = "AZURE_STORAGE_ACCOUNT_URL"

# Separator for list (array) columns -- not a comma, which is the CSV column separator.
LIST_SEPARATOR = "|"


# =================================================================================
#  CONTROL TABLES (written during the model run)
# =================================================================================
def create_export_tables(cursor, output_schema):
	"""Create the empty azure_exports and run_metadata tables. Called right after the output
	schema is rebuilt, so both start empty on every model run."""
	schema = quote_ident(output_schema)
	cursor.execute(f"""
		CREATE TABLE {schema}.{EXPORTS_TABLE} (
			id serial PRIMARY KEY,
			file_name varchar NOT NULL UNIQUE,
			sql text NOT NULL,
			format varchar NOT NULL CHECK (format IN ('csv', 'spatial'))
		);
	""")
	cursor.execute(f"""
		CREATE TABLE {schema}.{METADATA_TABLE} (
			run_id uuid NOT NULL DEFAULT gen_random_uuid(),
			run_datetime timestamptz NOT NULL,
			github_user varchar,
			github_branch varchar,
			commit_sha varchar,
			plan_code varchar NOT NULL,
			total_runtime interval,
			model_plan_file text,
			species_parameter_file text
		);
	""")


def add_export(cursor, output_schema, file_name, sql, fmt):
	"""Add one file to <output_schema>.azure_exports."""
	if not SAFE_NAME_RE.match(file_name):
		sys.exit(f"Invalid export file name (letters, numbers and _ only): {file_name!r}")
	if fmt not in FORMATS:
		sys.exit(f"Invalid export format {fmt!r} (expected one of {', '.join(FORMATS)})")
	cursor.execute(
		f"INSERT INTO {quote_ident(output_schema)}.{EXPORTS_TABLE} (file_name, sql, format) VALUES (%s, %s, %s);",
		(file_name, sql, fmt),
	)


def check_spatial_columns(cursor, output_schema, exports):
	"""Exit if the SQL of any spatial export returns a column that KML reserves. Run at the start
	of an export, before any file is written. The column names are read from the database without
	fetching any rows."""
	problems = []
	for file_name, sql, fmt in exports:
		if fmt != "spatial":
			continue
		cursor.execute(f"SELECT * FROM ({_clean_sql(sql)}) AS export_columns LIMIT 0;")
		reserved = [d[0] for d in cursor.description or [] if d[0].lower() in KML_RESERVED_COLUMNS]
		if reserved:
			problems.append(f"{file_name} ({', '.join(reserved)})")
	if problems:
		sys.exit(
			f"Cannot export: spatial export(s) {'; '.join(problems)} return column(s) that cannot be exported. "
			f"KML reserves {', '.join(KML_RESERVED_COLUMNS)}, so GDAL leaves them out of the KMZ attribute "
			f"table. Rename them in the sql column of {output_schema}.{EXPORTS_TABLE} (e.g. id AS stream_id) "
			f"and run the export again."
		)


def write_run_metadata(cursor, output_schema, plan_code, run_started, total_runtime):
	"""Save the run details to <output_schema>.run_metadata (one row). `run_started` is a
	timezone-aware datetime and `total_runtime` a timedelta. The row's run_id is filled in by the
	database (the column default)."""
	model_plan_file = (MODELS_DIR / f"{plan_code}.yaml").read_text(encoding="utf-8")
	species_parameter_file = SPECIES_PARAMS_FILE.read_text(encoding="utf-8")
	user, branch, sha = run_details()
	schema = quote_ident(output_schema)
	cursor.execute(f"DELETE FROM {schema}.{METADATA_TABLE};")
	cursor.execute(
		f"""
		INSERT INTO {schema}.{METADATA_TABLE}
			(run_datetime, github_user, github_branch, commit_sha, plan_code, total_runtime,
			model_plan_file, species_parameter_file)
		VALUES (%s, %s, %s, %s, %s, %s, %s, %s);
		""",
		(run_started, user, branch, sha, plan_code, total_runtime, model_plan_file, species_parameter_file),
	)


# =================================================================================
#  SQL HELPERS (used by the scripts that add rows to azure_exports)
# =================================================================================
def pipe_list(column, alias=None):
	"""A list (array) column written as `|`-separated text."""
	return f"array_to_string({quote_ident(column)}, '{LIST_SEPARATOR}') AS {quote_ident(alias or column)}"


def as_text(column, alias=None):
	"""A uuid / enum column cast to text (GeoPackage has neither type)."""
	return f"{quote_ident(column)}::text AS {quote_ident(alias or column)}"


def column(name, alias=None):
	if alias and alias != name:
		return f"{quote_ident(name)} AS {quote_ident(alias)}"
	return quote_ident(name)


def select_sql(columns, relation):
	"""SELECT <columns> FROM <relation> -- `relation` must already be quoted."""
	return "SELECT " + ", ".join(columns) + f" FROM {relation}"


def catalog_column_expr(name, typname, typtype, typcategory, geometry_column):
	"""The export expression for one column read from the catalog (see db.table_column_types),
	or None to leave it out. The chosen geometry column is renamed `geometry`; any other
	geometry column is dropped (a GeoPackage layer has one geometry)."""
	if typname in ("geometry", "geography"):
		return column(name, "geometry") if name == geometry_column else None
	if typcategory == "A":
		return pipe_list(name)
	if typname in ("uuid", "json", "jsonb") or typtype == "e":
		return as_text(name)
	return column(name)


# =================================================================================
#  NAMING + VALIDATION
# =================================================================================
def validate_export_args(export_type, version):
	"""Check the export type/version and return the version to use (None when unversioned --
	any version given with `unversioned` is ignored). Exits on invalid input."""
	if export_type not in EXPORT_TYPES:
		sys.exit(f"Invalid export type {export_type!r} (expected versioned or unversioned)")
	if export_type == "unversioned":
		if version:
			logger.warning("Ignoring version %r: export type is unversioned.", version)
		return None
	if not version:
		sys.exit("A version is required when the export type is versioned.")
	if not VERSION_RE.match(version):
		sys.exit(f"Invalid version {version!r}: at most 16 characters, using only letters, numbers, _ and .")
	return version


def container_name(plan_code):
	"""The Azure container for a plan: the plan code lower-cased, spaces and _ turned into -,
	other characters removed, repeated - collapsed, and prefixed with fishpass-."""
	name = plan_code.lower()
	name = re.sub(r"[ _]", "-", name)
	name = re.sub(r"[^a-z0-9-]", "", name)
	name = re.sub(r"-+", "-", name).strip("-")
	if not name:
		sys.exit(f"Plan code {plan_code!r} gives an empty Azure container name.")
	name = CONTAINER_PREFIX + name
	if len(name) > CONTAINER_MAX_LENGTH:
		sys.exit(f"Azure container name {name!r} is {len(name)} characters; the maximum is {CONTAINER_MAX_LENGTH}.")
	return name


def utc_stamp(dt):
	return dt.astimezone(timezone.utc).strftime("%Y%m%d%H%M%S")


def utc_iso(dt):
	return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def run_folder(plan_code, version, run_datetime):
	"""<code>[_<version>]_<yyyymmddhhmmss> -- the folder name, also the prefix of every file."""
	parts = [plan_code] + ([version] if version else []) + [utc_stamp(run_datetime)]
	return "_".join(parts)


def blob_name(export_type, folder, file_name):
	"""runs/<type>/<folder>/<folder>_<file_name> (file_name includes the extension)."""
	return f"runs/{export_type}/{folder}/{folder}_{file_name}"


def _yaml_value(value):
	# JSON double-quoted strings are valid YAML double-quoted strings, so text is always read
	# back as text (e.g. a version of 1.2 or a runtime of 12:34:48).
	return "null" if value is None else json.dumps(str(value))


def metadata_yaml(meta, export_type, version, export_datetime, export_id):
	"""The metadata.yaml content, in the field order given in model_exports.md."""
	fields = [
		("plan_code", meta["plan_code"]),
		("run_id", meta["run_id"]),
		("export_id", export_id),
		("export_type", export_type),
		("version", version),
		("run_datetime", utc_iso(meta["run_datetime"])),
		("export_datetime", utc_iso(export_datetime)),
		("total_runtime", format_runtime(meta["total_runtime"])),
		("github_user", meta["github_user"]),
		("github_branch", meta["github_branch"]),
		("commit_sha", meta["commit_sha"]),
	]
	return "".join(f"{key}: {_yaml_value(value)}\n" for key, value in fields)


# =================================================================================
#  PRE-FLIGHT CHECKS
# =================================================================================
def check_ogr2ogr():
	if not shutil.which("ogr2ogr"):
		sys.exit(
			"ogr2ogr was not found on PATH. Install GDAL (on Windows: OSGeo4W or QGIS; on Ubuntu: "
			"apt-get install gdal-bin) -- it is needed to write the GeoPackage and KMZ exports."
		)


def check_kmz_driver():
	"""KMZ files are written by GDAL's LIBKML driver, which is not in every GDAL build."""
	result = subprocess.run(["ogr2ogr", "--formats"], capture_output=True, text=True)
	if "LIBKML" not in result.stdout:
		sys.exit(
			"This GDAL install has no LIBKML driver, which is needed to write the KMZ exports. "
			"Install a GDAL build that includes it, or use the geopackage export format."
		)


def check_export_environment(plan_code, export_location, local_export_directory=None, export_format="geopackage"):
	"""Checks that need no database or Azure sign-in, run before a model run starts so bad
	settings fail early: container name, ogr2ogr and (for KMZ) its LIBKML driver, then for Azure
	the packages and account URL, or for a local export that we are not on GitHub and the
	directory can be created."""
	if export_location not in EXPORT_LOCATIONS:
		sys.exit(f"Invalid export location {export_location!r} (expected azure or local)")
	if export_format not in EXPORT_FORMATS:
		sys.exit(f"Invalid export format {export_format!r} (expected one of {', '.join(EXPORT_FORMATS)})")
	if export_location == "local" and os.environ.get("GITHUB_ACTIONS") == "true":
		sys.exit("Local export is not available in GitHub Actions; use the Azure export.")
	container_name(plan_code)
	check_ogr2ogr()
	if export_format != "geopackage":
		check_kmz_driver()

	if export_location == "local":
		if not local_export_directory:
			sys.exit("A local export directory is required for a local export.")
		try:
			Path(local_export_directory).mkdir(parents=True, exist_ok=True)
		except OSError as e:
			sys.exit(f"Cannot create local export directory {local_export_directory!r}: {e}")
		return

	if not os.environ.get(ACCOUNT_URL_ENV):
		sys.exit(f"Missing required environment variable {ACCOUNT_URL_ENV} (https://<account>.blob.core.windows.net)")
	try:
		import azure.identity  # noqa: F401
		import azure.storage.blob  # noqa: F401
	except ImportError:
		sys.exit("The Azure packages are not installed: pip install -r fishpass_engine/scripts/requirements.txt")


# =================================================================================
#  AZURE
# =================================================================================
def get_blob_service_client():
	"""The only place that signs in to Azure. DefaultAzureCredential uses the azure/login (OIDC)
	session on GitHub, or the user's `az login` locally."""
	account_url = os.environ.get(ACCOUNT_URL_ENV)
	if not account_url:
		sys.exit(f"Missing required environment variable {ACCOUNT_URL_ENV} (https://<account>.blob.core.windows.net)")
	from azure.identity import DefaultAzureCredential
	from azure.storage.blob import BlobServiceClient

	return BlobServiceClient(
		account_url, credential=DefaultAzureCredential(exclude_interactive_browser_credential=True)
	)


def get_container(service, name):
	"""Return a client for the container, creating it with anonymous blob access if it doesn't
	exist. This is also the first call to Azure, so sign-in and permission problems are reported
	here, before any files are written."""
	from azure.core.exceptions import ClientAuthenticationError, HttpResponseError, ResourceNotFoundError

	client = service.get_container_client(name)
	try:
		try:
			client.get_container_properties()
		except ResourceNotFoundError:
			logger.info("Creating Azure container %s (anonymous blob access)", name)
			client = service.create_container(name, public_access="blob")
	except ClientAuthenticationError as e:
		sys.exit(
			f"Could not sign in to Azure ({e.message}). Locally, run `az login`; on GitHub, check the Azure login step."
		)
	except HttpResponseError as e:
		if e.status_code == 403:
			sys.exit(
				f"Azure denied access to container {name} ({e.message}). Check that the account has the "
				f"Storage Blob Data Contributor role on the storage account."
			)
		raise
	return client


def upload_file(container, path, blob, content_type):
	from azure.storage.blob import ContentSettings

	with open(path, "rb") as f:
		container.upload_blob(
			blob, f, overwrite=True, content_settings=ContentSettings(content_type=content_type), max_concurrency=4
		)


# =================================================================================
#  FILE WRITERS
# =================================================================================
def _clean_sql(sql):
	return sql.strip().rstrip(";").strip()


def write_csv(conn, sql, path):
	"""Stream the query result to a CSV file with a header row."""
	with conn.cursor() as cursor, open(path, "wb") as f:
		with cursor.copy(f"COPY ({_clean_sql(sql)}) TO STDOUT WITH (FORMAT csv, HEADER)") as copy:
			for data in copy:
				f.write(data)


def _pg_value(value):
	return "'" + str(value).replace("\\", "\\\\").replace("'", "\\'") + "'"


def ogr2ogr_command(path, sql, layer_name, file_format="geopackage"):
	"""The ogr2ogr command for one GeoPackage or KMZ file. The password is NOT in it -- it is
	passed in the PGPASSWORD environment variable, so it never shows in a process list or log."""
	pg = "PG:" + " ".join(
		f"{key}={_pg_value(os.environ[env])}"
		for key, env in (
			("host", "FISHPASS_HOST"),
			("port", "FISHPASS_PORT"),
			("dbname", "FISHPASS_DBNAME"),
			("user", "FISHPASS_USER"),
		)
	)
	if file_format == "kmz":
		# The LIBKML driver writes a KMZ when the file name ends in .kmz. KML is always WGS84 lon/lat.
		driver, format_options = "LIBKML", ["-t_srs", "EPSG:4326"]
	else:
		driver, format_options = "GPKG", ["-lco", "GEOMETRY_NAME=geometry"]
	return [
		"ogr2ogr",
		"-f",
		driver,
		str(path),
		pg,
		"-sql",
		_clean_sql(sql),
		"-nln",
		layer_name,
		*format_options,
	]


def _run_ogr2ogr(sql, path, layer_name, file_format):
	env = dict(os.environ, PGPASSWORD=os.environ["FISHPASS_PASSWORD"])
	command = ogr2ogr_command(path, sql, layer_name, file_format)
	result = subprocess.run(command, env=env, capture_output=True, text=True)
	if result.returncode != 0:
		raise RuntimeError(f"ogr2ogr failed for {layer_name}: {result.stderr.strip()}")


def write_geopackage(sql, path, layer_name):
	_run_ogr2ogr(sql, path, layer_name, "geopackage")


def write_kmz(sql, path, layer_name):
	_run_ogr2ogr(sql, path, layer_name, "kmz")


# =================================================================================
#  EXPORT
# =================================================================================
def read_run_metadata(cursor, output_schema):
	cursor.execute(
		f"""
		SELECT run_datetime, github_user, github_branch, commit_sha, plan_code, total_runtime,
			model_plan_file, species_parameter_file, run_id
		FROM {quote_ident(output_schema)}.{METADATA_TABLE};
		"""
	)
	rows = cursor.fetchall()
	if len(rows) != 1:
		sys.exit(f"{output_schema}.{METADATA_TABLE} should hold one row, found {len(rows)}. Re-run the model.")
	keys = (
		"run_datetime",
		"github_user",
		"github_branch",
		"commit_sha",
		"plan_code",
		"total_runtime",
		"model_plan_file",
		"species_parameter_file",
		"run_id",
	)
	return dict(zip(keys, rows[0]))


def read_exports(cursor, output_schema):
	cursor.execute(f"SELECT file_name, sql, format FROM {quote_ident(output_schema)}.{EXPORTS_TABLE} ORDER BY id;")
	return cursor.fetchall()


def _schema_hint(output_schema):
	return (
		f"The export looks in output schema {output_schema!r}, which comes from the current plan file. "
		f"If the plan's output_schema has changed since the model ran, run the export from a branch or "
		f"commit that still has the old value, or re-run the model."
	)


def record_export_file(cursor, file_name, url, meta, export_type, version, export_id, export_datetime):
	"""Save the URL of one uploaded file to support.azure_export_files. A file exported again to
	the same URL updates its existing row."""
	cursor.execute(
		f"""
		INSERT INTO {SUPPORT_SCHEMA}.{EXPORT_FILES_TABLE}
			(url, run_id, export_id, plan_code, export_type, version, file_name, run_datetime, export_datetime)
		VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
		ON CONFLICT (url) DO UPDATE
			SET export_id = EXCLUDED.export_id, export_datetime = EXCLUDED.export_datetime;
		""",
		(
			url,
			meta["run_id"],
			export_id,
			meta["plan_code"],
			export_type,
			version,
			file_name,
			meta["run_datetime"],
			export_datetime,
		),
	)


def run_export(
	conn,
	plan_code,
	output_schema,
	export_location,
	export_type,
	version,
	local_export_directory=None,
	export_format="geopackage",
):
	"""Write every dataset listed in azure_exports, plus the three metadata files, to Azure
	(export_location "azure") or to a local directory (export_location "local", local runs only).
	Spatial datasets are written in the chosen export_format (geopackage, kmz or both). Existing
	files with the same name are overwritten. An Azure export also saves each file's URL to
	support.azure_export_files as soon as the file is uploaded, so a failed export still lists the
	files it wrote. Returns the blob URLs or local file paths."""
	version = validate_export_args(export_type, version)
	check_export_environment(plan_code, export_location, local_export_directory, export_format)

	with conn.cursor() as cursor:
		missing = [t for t in (EXPORTS_TABLE, METADATA_TABLE) if not table_exists(cursor, output_schema, t)]
		if missing:
			sys.exit(
				f"Cannot export: {output_schema} has no {' or '.join(missing)} table. {_schema_hint(output_schema)}"
			)
		if export_location == "azure" and not table_exists(cursor, SUPPORT_SCHEMA, EXPORT_FILES_TABLE):
			sys.exit(
				f"Cannot export: {SUPPORT_SCHEMA}.{EXPORT_FILES_TABLE} does not exist. "
				f"The database needs to be upgraded to include support.azure_export_files."
			)
		meta = read_run_metadata(cursor, output_schema)
		if meta["plan_code"] != plan_code:
			sys.exit(
				f"Cannot export: {output_schema}.{METADATA_TABLE} is for plan {meta['plan_code']!r}, "
				f"not {plan_code!r}. {_schema_hint(output_schema)}"
			)
		exports = read_exports(cursor, output_schema)
		invalid = [f"{file_name} ({fmt})" for file_name, _sql, fmt in exports if fmt not in FORMATS]
		if invalid:
			sys.exit(
				f"Cannot export: {output_schema}.{EXPORTS_TABLE} has an invalid format for "
				f"{', '.join(invalid)} (expected one of {', '.join(FORMATS)})."
			)
		check_spatial_columns(cursor, output_schema, exports)
	conn.commit()

	folder = run_folder(plan_code, version, meta["run_datetime"])
	export_datetime = datetime.now(timezone.utc)
	export_id = uuid.uuid4()
	spatial_formats = ("geopackage", "kmz") if export_format == "both" else (export_format,)
	uploaded = []

	if export_location == "azure":
		label = "Azure export"
		container = get_container(get_blob_service_client(), container_name(plan_code))
		destination = container.container_name

		def upload(local_path, file_name, content_type):
			blob = blob_name(export_type, folder, file_name)
			upload_file(container, local_path, blob, content_type)
			url = f"{container.url}/{blob}"
			# Saved and committed straight away, so the file is listed even if a later file fails.
			with conn.cursor() as cursor:
				record_export_file(cursor, file_name, url, meta, export_type, version, export_id, export_datetime)
			conn.commit()
			local_path.unlink()
			uploaded.append(url)
			logger.info("  uploaded %s", blob)

	else:
		label = "Local export"
		root = Path(local_export_directory) / container_name(plan_code)
		destination = str(root)

		def upload(local_path, file_name, content_type):
			target = root / blob_name(export_type, folder, file_name)
			target.parent.mkdir(parents=True, exist_ok=True)
			shutil.move(local_path, target)
			uploaded.append(str(target))
			logger.info("  wrote %s", target)

	logger.info(
		"Exporting %d file(s) + metadata for plan %s to %s/runs/%s/%s (run id %s, export id %s)",
		len(exports),
		plan_code,
		destination,
		export_type,
		folder,
		meta["run_id"],
		export_id,
	)

	with tempfile.TemporaryDirectory() as tmp:
		tmp = Path(tmp)

		for file_name, sql, fmt in exports:
			# A spatial dataset is written once per chosen export format.
			for file_format in ("csv",) if fmt == "csv" else spatial_formats:
				ext, content_type = FILE_FORMATS[file_format]
				path = tmp / f"{file_name}.{ext}"
				logger.info("  writing %s.%s", file_name, ext)
				if file_format == "csv":
					write_csv(conn, sql, path)
					conn.commit()
				elif file_format == "kmz":
					write_kmz(sql, path, file_name)
				else:
					write_geopackage(sql, path, file_name)
				upload(path, f"{file_name}.{ext}", content_type)

		for file_name, text in (
			("model_plan.yaml", meta["model_plan_file"]),
			("fish_species_parameters.yaml", meta["species_parameter_file"]),
			("metadata.yaml", metadata_yaml(meta, export_type, version, export_datetime, export_id)),
		):
			path = tmp / file_name
			path.write_text(text or "", encoding="utf-8")
			upload(path, file_name, YAML_CONTENT_TYPE)

	ids = f"Run id `{meta['run_id']}`, export id `{export_id}`."
	if export_location == "azure":
		ids += f" The URLs were saved to `{SUPPORT_SCHEMA}.{EXPORT_FILES_TABLE}`."

	write_job_summary(
		f"### {label}\n:white_check_mark: Exported {len(uploaded)} file(s) to "
		f"`{destination}/runs/{export_type}/{folder}/`.\n\n{ids}\n\n" + "\n".join(f"- {url}" for url in uploaded)
	)
	logger.info("%s complete: %d file(s).", label, len(uploaded))
	return uploaded


# =================================================================================
#  CLI
# =================================================================================
def add_export_args(parser):
	"""The export location options, shared by this script and run_model.py."""
	parser.add_argument("--export-to-azure", action="store_true", help="Export the results to Azure")
	parser.add_argument(
		"--export-to-local",
		action="store_true",
		help="Write the export files to a local directory instead of Azure (local runs only, not GitHub Actions)",
	)
	parser.add_argument(
		"--local-export-directory", default=None, help="Directory to write to (required with --export-to-local)"
	)
	parser.add_argument(
		"--export-format",
		choices=EXPORT_FORMATS,
		default="geopackage",
		help="File format for the spatial datasets (the others are always CSV). Default: geopackage",
	)


def resolve_export_location(export_to_azure, export_to_local, local_export_directory, export_type):
	"""Turn the export flags into "azure", "local" or None (no export). Exits on conflicting or
	missing options."""
	if export_to_azure and export_to_local:
		sys.exit("Use only one of --export-to-azure and --export-to-local.")
	if local_export_directory and not export_to_local:
		sys.exit("--local-export-directory is only used with --export-to-local.")
	if export_to_local and not local_export_directory:
		sys.exit("--local-export-directory is required with --export-to-local.")
	location = "azure" if export_to_azure else "local" if export_to_local else None
	if location and not export_type:
		sys.exit(f"--export-type is required with --export-to-{location}.")
	return location


def parse_args():
	parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
	parser.add_argument("plan_code", help="Plan code -- loads config/models/<plan_code>.yaml")
	parser.add_argument("--export-type", required=True, choices=EXPORT_TYPES)
	parser.add_argument("--export-version", default=None, help="Version label (required when versioned)")
	add_export_args(parser)
	parser.add_argument(
		"--check-only",
		action="store_true",
		help="Only check the inputs and tools (no database or Azure); used before a model run starts",
	)
	return parser.parse_args()


def main():
	setup_logging()
	args = parse_args()
	export_location = resolve_export_location(
		args.export_to_azure, args.export_to_local, args.local_export_directory, args.export_type
	)
	if not export_location:
		sys.exit("Give one of --export-to-azure or --export-to-local.")
	version = validate_export_args(args.export_type, args.export_version)

	from model_plan import load_model_plan  # lazy: imports yaml

	plan = load_model_plan(args.plan_code)
	check_export_environment(plan["code"], export_location, args.local_export_directory, args.export_format)
	if args.check_only:
		logger.info("Export settings for plan %s are valid.", plan["code"])
		return

	require_env()
	conn = db_connect()
	try:
		run_export(
			conn,
			plan["code"],
			plan["output_schema"],
			export_location,
			args.export_type,
			version,
			args.local_export_directory,
			args.export_format,
		)
	finally:
		conn.close()


if __name__ == "__main__":
	main()
