"""Client for the CABD Barrier API (fishpass/docs/fishpass_docs.md's "CABD Barrier API"
section).
"""

import sys

import requests

CABD_BASE_URL = "https://cabd-web.azurewebsites.net/cabd-api/"
RESULT_CAP = 50_000  # confirmed API limit
DEFAULT_CHUNK_SIZE = 15  # work units per request, kept comfortably under the 50,000 cap
REQUEST_TIMEOUT_S = 120

# Load Structures step 2: passability_status_code -> passability value. Code 4 (Unknown) and a
# missing code use the plan's default_passability_status_value when one is set (see map_passability).
PASSABILITY_CODE_MAP = {
	1: 0,  # Barrier
	2: 0,  # Partial Barrier
	3: 1,  # Passable
	4: 0,  # Unknown -- fallback when the plan sets no default_passability_status_value for the feature type
	5: 1,  # Should not exist - these are excluded from analysis
	6: 1,  # NA - Decommissioned / Removed
}

# Extra CABD properties stored on cabd_<feature_type> (and surfaced in the barrier views), per feature type: each field's name is both the
# CABD GeoJSON property and the column name, and its type is the column's SQL type.
CUSTOM_FEATURE_TYPE_FIELDS = {
	"waterfalls": [
		{"name": "fall_name_en", "type": "varchar"},
		{"name": "fall_height_m", "type": "real"},
	],
}


def map_passability(status_code, feature_type, plan):
	"""Map a CABD passability_status_code to a passability value. A missing code or 4 (Unknown)
	uses the plan's default_passability_status_value for feature_type, falling back to the
	map's value for 4 (0). An unrecognized code is treated as 0 (impassable)."""
	if status_code is None or status_code == 4:  # missing or Unknown
		return plan["default_passability_status_value"].get(feature_type, PASSABILITY_CODE_MAP[4])
	return PASSABILITY_CODE_MAP.get(status_code, 0)


def _build_url(feature_type, short_names, base_url):
	filter_value = ";".join(short_names)
	return f"{base_url}features/{feature_type}?filter=passability_status_code:neq:5&filter=nhn_watershed_id:in:{filter_value}"


def fetch_feature_type(feature_type, short_names, base_url=CABD_BASE_URL, chunk_size=DEFAULT_CHUNK_SIZE, session=None):
	"""Fetch every CABD feature of `feature_type` within the given chyf_raw.aoi.short_name
	work units, chunking requests by work-unit subgroup to stay under the API's 50,000-feature
	cap. A chunk response that hits the cap is
	treated as a signal of truncation, not a complete result, and aborts the run rather than
	silently returning partial data.

	Yields GeoJSON feature dicts one at a time, chunked by work-unit subgroup so each chunk's
	response can be freed as soon as its features are consumed rather than holding every chunk's
	features in one combined list. Features with properties.use_analysis == False are skipped;
	features where it's True or missing/null are yielded.
	"""
	http = session or requests
	for i in range(0, len(short_names), chunk_size):
		chunk = short_names[i : i + chunk_size]
		url = _build_url(feature_type, chunk, base_url)
		try:
			resp = http.get(url, timeout=REQUEST_TIMEOUT_S)
			resp.raise_for_status()
		except requests.exceptions.HTTPError as e:
			if e.response.status_code == 404:
				sys.exit(f"404 response from CABD API at {url}")
			raise
		chunk_features = resp.json().get("features", [])
		if len(chunk_features) >= RESULT_CAP:
			sys.exit(
				f"CABD API returned {len(chunk_features)} feature(s) for feature_type="
				f"{feature_type!r}, work units {chunk} -- this may be truncated at the "
				f"{RESULT_CAP}-feature cap. Reduce chunk_size and retry."
			)
		for feature in chunk_features:
			if feature.get("properties", {}).get("use_analysis") is False:
				continue
			yield feature
