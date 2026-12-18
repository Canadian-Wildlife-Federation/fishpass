"""Load and validate a model plan YAML file, as documented in
docs/inputs/model_plan_file.md.
"""

import sys
from pathlib import Path

import yaml
from utils import IDENTIFIER_RE, LIFESTAGES_ALL, MODELS_DIR, SAFE_NAME_RE, WCRP_SETTINGS

DEFAULTS = {
	"structure_snap_edge_distance_m": 100,
	"structure_snap_vertex_distance_m": 50,
	"habitat_point_snap_edge_distance_m": 100,
	"habitat_point_snap_vertex_distance_m": 50,
	"structure_update_table": "support.structure_updates",
	"structure_new_table": "support.new_structures",
	"habitat_update_table": "support.habitat_updates",
	"gradient_barriers_table": "support.gradient_barriers",
	"impassable_threshold": 1.0,
	"natural_feature_types_override": None,
	# Passability value, per structure type, for CABD features with no/Unknown (4)
	# passability_status_code and new_structures species with no value. Types not listed use 0.
	"default_passability_status_value": {},
	# WCRP per-plan overrides. None = use the default from config/fishpass.yaml's 'wcrp'
	# section (resolved at use time by utils.wcrp_setting).
	"label_in_wcrp_rank_threshold": None,
	"min_avg_gain_km": None,
}

REQUIRED_FIELDS = (
	"code",
	"output_schema",
	"aoi",
	"target_species",
	"reporting_values",
	"structure_types",
)


def _fail(plan_path, message):
	sys.exit(f"Invalid model plan {plan_path}: {message}")


def wcrp_value_error(key, value):
	"""Return an error message if `value` is not valid for WCRP setting `key`, else None.
	Shared by plan validation (below) and utils.wcrp_setting (fishpass.yaml defaults).
	  * label_in_wcrp_rank_threshold -- a rank, so a whole number >= 1
	  * min_avg_gain_km -- a distance in km, >= 0 (0 disables the minimum)
	"""
	if key == "label_in_wcrp_rank_threshold":
		if isinstance(value, bool) or not isinstance(value, int) or value < 1:
			return f"{key} must be a whole number >= 1, got {value!r}"
	elif key == "min_avg_gain_km":
		if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
			return f"{key} must be a number >= 0, got {value!r}"
	else:
		return f"unknown WCRP setting {key!r}"
	return None


def _validate_aoi(aoi, plan_path):
	"""Return (aoi_kind, aoi_value) -- aoi_kind is one of 'workunit', 'province',
	'upstream_of'. Exits if not exactly one is given."""

	if not isinstance(aoi, dict):
		_fail(plan_path, "'aoi' must be a mapping with exactly one of workunit/province/upstream_of")

	present = [k for k in ("workunit", "province", "upstream_of") if k in aoi]
	if len(present) != 1:
		_fail(
			plan_path,
			f"'aoi' must specify exactly one of workunit/province/upstream_of, got: {present or 'none'}",
		)

	kind = present[0]

	value = aoi[kind]
	if kind == "workunit" and value == "all":
		return kind, "all"
	if not isinstance(value, list) or not value:
		_fail(plan_path, f"aoi.{kind} must be a non-empty list" + (" or 'all'" if kind == "workunit" else ""))
	return kind, value


def expand_reporting_values(reporting_values, target_species, plan_path):
	"""Return a sorted list of (species_code, lifecycle) tuples, expanding 'all' in either
	position of each '<species>_<lifecycle>' entry.

	'spawnrear' is the union of 'rear' and 'spawn' everywhere it's computed (there is no
	species-parameter or habitat_updates support for a distinct 'spawnrear' value) -- see
	the Outputs section.
	"""

	result = set()
	for rv in reporting_values:
		sp_part, sep, lc_part = rv.partition("_")
		if not sep:
			_fail(plan_path, f"Invalid reporting_values entry (expected <species>_<lifecycle>): {rv!r}")

		species_list = target_species if sp_part == "all" else [sp_part]
		lifecycle_list = LIFESTAGES_ALL if lc_part == "all" else [lc_part]

		for lc in lifecycle_list:
			if lc not in LIFESTAGES_ALL:
				_fail(plan_path, f"Invalid lifecycle in reporting_values entry {rv!r}: {lc!r}")
		for sp in species_list:
			if sp not in target_species:
				_fail(
					plan_path,
					f"reporting_values entry {rv!r} references species {sp!r} not in target_species",
				)

		for sp in species_list:
			for lc in lifecycle_list:
				result.add((sp, lc))

	return sorted(result)


def load_model_plan(plan_code, models_dir=MODELS_DIR):
	"""Load, validate, and apply defaults to config/models/<plan_code>.yaml.

	Returns a dict with all fields from model_plan_file.md, plus:
	  * aoi_kind / aoi_value -- parsed form of the 'aoi' field
	  * reporting_species_lifecycles -- expanded (species, lifecycle) tuples
	"""

	if not SAFE_NAME_RE.match(plan_code):
		sys.exit(f"Invalid plan code: {plan_code!r}")

	plan_path = Path(models_dir) / f"{plan_code}.yaml"
	if not plan_path.is_file():
		sys.exit(f"Model plan file not found: {plan_path}")

	with open(plan_path) as f:
		data = yaml.safe_load(f) or {}

	missing = [f for f in REQUIRED_FIELDS if f not in data]
	if missing:
		_fail(plan_path, f"missing required field(s): {', '.join(missing)}")

	if data["code"] != plan_code:
		_fail(plan_path, f"'code' field ({data['code']!r}) must match the plan code ({plan_code!r})")

	if not IDENTIFIER_RE.match(data["output_schema"]):
		_fail(plan_path, f"invalid output_schema: {data['output_schema']!r}")

	aoi_kind, aoi_value = _validate_aoi(data["aoi"], plan_path)

	if not isinstance(data["target_species"], list) or not data["target_species"]:
		_fail(plan_path, "target_species must be a non-empty list")

	if not isinstance(data["structure_types"], list) or not data["structure_types"]:
		_fail(plan_path, "structure_types must be a non-empty list")
	for key in WCRP_SETTINGS:
		if data.get(key) is not None:
			error = wcrp_value_error(key, data[key])
			if error:
				_fail(plan_path, error)

	if not isinstance(data["reporting_values"], list) or not data["reporting_values"]:
		_fail(plan_path, "reporting_values must be a non-empty list")

	override = data.get("natural_feature_types_override")
	if override is not None and (not isinstance(override, list) or not all(isinstance(v, str) for v in override)):
		_fail(plan_path, "natural_feature_types_override must be a list of feature_type strings")

	defaults = data.get("default_passability_status_value")
	if defaults is None:
		data.pop("default_passability_status_value", None)
	elif isinstance(defaults, dict) and "gradients" in defaults:
		# gradient barriers take their passability from the gradient barriers table, never from this default
		_fail(plan_path, "default_passability_status_value cannot include 'gradients'")
	elif not isinstance(defaults, dict) or not all(
		ft in data["structure_types"] and not isinstance(v, bool) and isinstance(v, (int, float)) and 0 <= v <= 1
		for ft, v in defaults.items()
	):
		_fail(
			plan_path,
			"default_passability_status_value must map structure_types entries to numbers between 0 and 1, "
			f"got {defaults!r}",
		)

	reporting_species_lifecycles = expand_reporting_values(data["reporting_values"], data["target_species"], plan_path)

	plan = {**DEFAULTS, **data}
	plan["aoi_kind"] = aoi_kind
	plan["aoi_value"] = aoi_value
	plan["reporting_species_lifecycles"] = reporting_species_lifecycles
	plan.setdefault("update_scope", plan["code"])
	plan["include_gradient_barriers"] = "gradients" in plan["structure_types"]

	threshold = plan["impassable_threshold"]
	if isinstance(threshold, bool) or not isinstance(threshold, (int, float)) or not (0 <= threshold <= 1):
		_fail(plan_path, f"impassable_threshold must be a number between 0 and 1, got {threshold!r}")

	return plan
