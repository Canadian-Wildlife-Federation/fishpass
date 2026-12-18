# Model Plan Parameter File

These YAML files describe all the parameters for a model run.

**Source:** GitHub

Any number of files can exist. These are stored in GitHub at `config/models/<plan_code>.yaml`.

| Field Name | Description |
| :---- | :---- |
| code | Required. Unique identifier code for the plan. Used to run the model, and to determine which structure updates, new structures, and habitat updates apply. MUST match the `update_scope`/`scope` value in those tables. |
| name | Optional. User-friendly name. Not used by the system. |
| output_schema | Required. The name of the output schema where all outputs are written to. |
| aoi | Required. See [AOI Options](#aoi-options) below. |
| target_species | Required. List of species codes of interest (must match a code in the fish species parameter file). Example: `as` |
| reporting_values | Required. List of species/lifecycle combinations required in outputs, encoded as `<species>_<lifecycle>`. Valid lifecycles: `rear`, `spawn`, `spawnrear`. `all` can be used in either position to mean all target species, or all lifecycles. Examples: `as_rear`, `as_spawn`, `as_spawnrear`, `all_rear`, `all_spawn`, `all_spawnrear`, `all_all` |
| structure_types | Required. List of barrier types to include (`dams`, `waterfalls`, `stream_crossings`, `gradients`, `beaver_dams`, etc.). Pulled from the CABD API and the new_structures table. `gradients` must be in the list to include graident barriers in the analysis otherwise they will be excluded. |
| default_passability_status_value | Optional. Default: none (`0` for every structure type). Maps a `structure_types` entry to the passability status value (a number from 0 to 1) used for structures of that type that have no passability information: CABD features whose `passability_status_code` is missing or `4` (Unknown), and new structures with no value for a target species. Applied to every target species and lifestage; structure updates still override it. Keys must be in `structure_types`, and `gradients` is not allowed as a key (gradient barriers take their passability from the gradient barriers table, not from this setting). Example: `default_passability_status_value: {waterfalls: 1}`. |
| structure_snap_edge_distance_m | Optional. Maximum distance used to find the closest stream edge to a structure point (CABD or new structure). Default: 100m. CABD points are expected to already be snapped; this provides a buffer in case they aren't, and is also used for new structures, which may not be snapped. |
| structure_snap_vertex_distance_m | Optional. When snapping a structure point, if an existing vertex is within this distance of the closest point along the edge, that vertex is used; otherwise a new vertex is inserted into the network. Default: 50m. |
| habitat_point_snap_edge_distance_m | Optional. Maximum distance used to find the closest stream edge to a habitat update point. (If edge ids are provided, the edge must also be within this distance of the point provided.) Default: 100m. |
| habitat_point_snap_vertex_distance_m | Optional. When snapping a habitat point, if an existing vertex is within this distance of the closest point along the edge, that vertex is used; otherwise a new vertex is inserted into the network. Default: 50m. |
| structure_update_table | Optional. Defaults to `support.structure_updates`. |
| structure_new_table | Optional. Defaults to `support.new_structures`. |
| habitat_update_table | Optional. Defaults to `support.habitat_updates`. |
| gradient_barriers_table | Optional. Defaults to `support.gradient_barriers`. |
| update_scope | Optional. Defaults to the plan's `code` value. Used to filter structure and habitat updates. |
| impassable_threshold | Optional. Default: `1.0`. A structure/barrier is treated as impassable for a given species/lifestage if its `passability_status_value` is less than this threshold. Default means anything short of fully passable (`1.0`) -- including a fractional partial-passability value like `0.25` -- counts as impassable. |
| natural_feature_types_override | Optional. List of `feature_type` values to classify as `natural` for this plan only. When present, it entirely replaces (not merges with) `config/fishpass.yaml`'s `structure_classification.natural_feature_types` list for this run; when omitted, that config file's list is used. **Any `feature_type` not in the effective list -- whether from this override or from `config/fishpass.yaml` -- is classified as `anthropogenic`.** This is a deliberate fail-safe default: an empty list (`[]`) or a typo'd/unrecognized feature type both fall back to `anthropogenic`. See Classify Structures in fishpass_docs.md and [config/fishpass.yaml](../../../config/fishpass.yaml). |
| reporting_values | Required. Must be a **non-empty** list of `<species>_<lifecycle>` entries (`all` allowed in either position). An empty list is rejected when the plan is loaded. |
| label_in_wcrp_rank_threshold | Optional. Whole number >= 1. In `combined_output_table_vw`, `label_in_wcrp_<sp>_<lc>` is `yes` when the barrier's `rank_combined` is at or above (numerically <=) this rank. Defaults to `wcrp.label_in_wcrp_rank_threshold` in `config/fishpass.yaml` (30). |
| min_avg_gain_km | Optional. Number >= 0 (km). In barrier ranking, groups whose weighted average gain per barrier is below this are moved to the bottom of the immediate-gain rank (`rank_w_avg_gain_tiered`); `0` turns this off. Defaults to `wcrp.min_avg_gain_km` in `config/fishpass.yaml` (0.5). |

## AOI Options

The `aoi` field supports exactly one of the following (only one of `workunit`, `province`, or `upstream_of` per plan):

**workunit** — run on the specified work unit(s) and anything connected to them. Use `all` to run on all predefined 217 work units.

```yaml
aoi:
  workunit:
    - 03EBA001
    - 03EBA002
```

**province** — run on a specific province/territory.

```yaml
aoi:
  province:
    - ns
```

**upstream_of** — run on the network upstream of one or more CHyF stream edge ids. If a given edge id doesn't exist, the software will abort. If multiple edge ids are given, the network upstream of each is unioned together (so giving both a downstream edge and one of its own upstream edges is harmless -- the downstream edge's own upstream area already includes the other).

```yaml
aoi:
  upstream_of:
    - 12345678-1234-1234-1234-123456789012
```
