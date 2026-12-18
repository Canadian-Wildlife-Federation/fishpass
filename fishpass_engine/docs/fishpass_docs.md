# FishPass Modelling Engine

This engine will be implemented in python.

## Running

This process will be initiated via a GitHub action. A plan file will control parameters for the run. This plan file will be selected by the user when launching the action. Each run will clear all existing data out of the output schema and generate new output data.

Every model run also produces the WCRP outputs: barrier rankings and the combined output view (see [WCRP Outputs](#wcrp-outputs)). These rely on a per-plan tracking table that holds hand-entered data. The tracking table and the WCRP outputs live in a separate `<output_schema>_wcrp` schema, which is not cleared between runs. The tracking table is created on a plan's first run and never modified by the scripts after that; the rankings and the combined view are rebuilt on every run.

### GitHub Limitation

Every job has a 6-hour max execution time on GitHub-hosted runners, regardless of tier. Standard `ubuntu-latest` runners provide 4 vCPU / 16 GB RAM, are free/unlimited on public repos, and billed per-minute on private repos. GitHub-hosted runners are available with Ubuntu Linux, Windows, or macOS; machine maintenance and upgrades are handled by GitHub.

If these limitations prevent us from using a GitHub job, we can containerize the process and run it in the Azure environment.

## FishPass Database

The database connection uses the `FISHPASS_HOST/PORT/DBNAME/USER/PASSWORD` environment variable / GitHub secrets.

The database must be configured before the first model run. See [Database Setup](../README.md#database-setup) in the README for the scripts to run.

## Input Datasets

| Dataset | Details |
| :---- | :---- |
| Model Plan File | [inputs/model_plan_file.md](./inputs/model_plan_file.md) |
| Fish Species Parameters | [fish_species_parameter_file.md](../../docs/fish_species_parameter_file.md) |
| Stream Network | [inputs/stream_network.md](./inputs/chyf_stream_network.md) |
| CABD Barriers | [inputs/cabd_barriers.md](./inputs/cabd_barriers.md) |
| Gradient Barriers | [inputs/gradient_barriers.md](./inputs/gradient_barriers.md) |
| Habitat Updates | [inputs/habitat_updates_dataset.md](./inputs/habitat_updates_dataset.md) |
| Structure Updates | [inputs/structure_updates_dataset.md](./inputs/structure_updates_dataset.md) |
| New Structures | [inputs/structure_new_dataset.md](./structure_new_dataset/cabd_barriers.md) |

## Output Datasets

Each model run will generate its own schema for the output. The schema name is defined in the model parameters (`output_schema`). **If the output schema already exists, the existing schema will be dropped and a new one created.**

| Dataset | Details |
| :---- | :---- |
| Streams | [outputs/streams.md](./outputs/streams.md) |
| Watershed Summary Stats | [outputs/watershed_summary.md](./outputs/watershed_summary.md) |
| Barriers | [outputs/barriers.md](./outputs/barriers.md) |
| CABD Features | [outputs/cabd_features.md](./outputs/cabd_features.md) |
| Gradient Barriers | [outputs/gradient_barriers.md](./outputs/gradient_barriers.md) |
| Habitat Updates | `<output_schema>.habitat_updates`  A copy of the habitat updates table that only includes the rows used for this model. |

### WCRP Outputs

WCRP outputs live in a separate, persistent per-plan schema, `<output_schema>_wcrp` which a model run **never drops**. Because the name follows `output_schema`, changing a plan's `output_schema` starts a new, empty tracking table; to keep the existing data, rename the old schema by hand or create the new schema and copy the table into it before the run. The tracking table in it holds hand-entered data and is created once and kept forever; the ranked tables and the combined view are rebuilt on every model run.

| Dataset | Details |
| :---- | :---- |
| WCRP Tracking Table | [outputs/tracking_table.md](./outputs/tracking_table.md) |
| Ranked Barriers | [outputs/ranked_barriers.md](./outputs/ranked_barriers.md) |
| Combined Output View | [outputs/combined_output_view.md](./outputs/combined_output_view.md) |

Settings used by these outputs live in [config/fishpass.yaml](../../config/fishpass.yaml): `database_roles` (owner and grant roles for every WCRP object) and `wcrp` (`label_in_wcrp_rank_threshold`, `min_avg_gain_km`). Both `wcrp` values can be overridden per plan with a field of the same name in the model plan file.

### Exporting Outputs

See [Exporting Model Results](model_exports.md) for details on exporting results to Azure (or local filesystem).

## Computations

### Accessibility

* IF (downstream natural impassable barrier for species/lifecycle count = 0) THEN
  * NATURALLY ACCESSIBLE
* ELSE
  * NATURALLY INACCESSIBLE

### Habitat

* TRUE when:
  * species accessibility = ‘NATURALLY ACCESSIBLE ’
  * AND
  * (segment_gradient >= min_\<lc>\_gradient and segment_gradient < max_\<lc>\_gradient)
  * AND
  * (strahler_order >=  min_\<lc>\_strahler_order and strahler_order <  max_\<lc>\_strahler_order)
* FALSE otherwise

### Stream Length Attributes

Each stream edge will have the following length fields added:

* Length - raw length in meters of the edge segments
* Effective Length - raw length except of skeleton edges that are not associated with the longest mainstem in the waterbody (connector skeleton edges don’t contribute to total length of calculations)
* \<species\> \<lifestage\> Weighted Length
  * If the edge is not habit for \<species\> \<lifestage\> then 0
  * If the edge is not naturally accessible for \<species\> \<lifestage\> then 0
  * Otherwise the effective length * (\<species\> \<lifestage\> strahler order weighting)
  * Note: Only need spawning and rearing as lifestage, NOT combined
* \<species\> \<lifestage\> Weighted Connected Length
  * If the edge is not habit for \<species\> \<lifestage\> then 0
  * If the edge is not naturally accessible for \<species\> \<lifestage\> then 0
  * Otherwise the effective length \* (\<species\> \<lifestage\> strahler order weighting) \* (\<species\> \<lifestage\> passability status of the first not-passable anthropogenic downstream barrier)
  * Note: Only need spawning and rearing as lifestage, NOT combined
* \<species\> \<lifestage\> Weighted Disconnected Length
  * If the edge is not habit for \<species\> \<lifestage\> then 0
  * If the edge is not naturally accessible for \<species\> \<lifestage\> then 0
  * Otherwise the effective length \* (\<species\> \<lifestage\> strahler order weighting) \* (1 - \<species\> \<lifestage\> passability status of the first not-passable anthropogenic downstream barrier)
  * Note: Only need spawning and rearing as lifestage, NOT combined

### 'Functional' Upstream Length

* A barrier ‘resets’ the upstream length calculation when the barrier is a non-passable anthropogenic barrier.

### Barrier Weighted Upstream Length

For each barrier and \<species\> \<lifestage\>, the base weighted lengths (see above, not the
connected/disconnected variants) of edges upstream of the barrier are summed, then split by that barrier's own passability status for \<species\> \<lifestage\>:

* \<species\> \<lifestage\> Weighted Connected Upstream Length = (sum of base weighted lengths in the total upstream area) * (passability of the barrier)
* \<species\> \<lifestage\> Weighted Disconnected Upstream Length = (sum of base weighted lengths in the total upstream area) * (1 - passability of the barrier)
* \<species\> \<lifestage\> Weighted Functional Connected Upstream Length = (sum of base weighted lengths in the upstream area, stopping at the first non-passable anthropogenic barrier) * (passability of the barrier)
* \<species\> \<lifestage\> Weighted Functional Disconnected Upstream Length = (sum of base weighted lengths in the upstream area, stopping at the first non-passable anthropogenic barrier) * (1 - passability of the barrier)

The definition of 'functional' (stopping at the first non-passable anthropogenic barrier) is
unchanged from above. For spawnrear, the passability of the barrier is the minimum of its spawn and
rear passability (matching the combined "impassable if either lifestage fails" rule used elsewhere).

## Processing

The model run is a single sequence of phases against one database connection/transaction scope, in this order. If any phase raises an error the whole run is rolled back.

### Sync WCRP Enums and Set Up Tracking Table

This is the first phase of a model run. It runs before the output schema is dropped, so if it
fails, the previous run's outputs are still in place.

The run first syncs the `support.tt_*` enum types from the `wcrp.tracking_table_enums` section of `config/fishpass.yaml`. A type that doesn't exist is created with the listed values plus a blank (`''`) value last. For a type that exists, any listed value it doesn't have is added just before the blank. Existing values and data are never changed, so if nothing has changed in the YAML, nothing changes in the database. Values removed or renamed in the YAML are not applied (see [tracking_table.md](./outputs/tracking_table.md)).

It then checks for the plan's `<output_schema>_wcrp.tracking_table_<code>`. If the table doesn't exist, it is created (along with the `<output_schema>_wcrp` schema, if needed). If it exists, creation is skipped and the table and its data are left unchanged. Either outcome is reported in the log and the job summary. The run stops here if `support.blank2null()` is missing (see
[Database Setup](../README.md#database-setup)).

Finally, it checks the prerequisites of the WCRP phases that run last (Rank Barriers, Create
Combined View), so a problem stops the run now and not after the whole model has been computed.  The tracking table must have every column the run reads, including the per-species columns for each reporting species. An existing tracking table is never altered, so a species added to the plan later needs its columns added by hand. The `cabd_fdw` foreign tables the combined view joins must also exist and have the attributes it surfaces (see `init/database/fishpass_cabd_raw_init.sql`).

### Initialize

Drop the existing output schema (if it exists) and create a new one using the output_schema name from the model parameters file.

### Load Stream Network

Create a working copy of the stream network, copying relevant records the flowpath and aoi tables into the output schema. This working copy is `<output_schema>.streams` — the same table named in Outputs above, created here directly rather than as a separate `<output_schema>.flowpath` table that gets copied again later. It accumulates the statistics columns from Compute Statistics in place, and is split into more rows in place during that phase's network-breaking step.

Inputs: `chyf_raw.flowpath`, `chyf_raw.aoi`

Outputs:  `<output_schema>.streams`, `<output_schema>.aoi`

`<output_schema>.aoi`

| Field | Type |
| :---- | :---- |
| id | uuid |
| short_name | varchar |
| province_territory_code | varchar[] |

`<output_schema>.streams`

| Field | Type |
| :---- | :---- |
| id | uuid |
| aoi_id | uuid |
| ef_type | smallint |
| ef_subtype | smallint |
| rank | int |
| length | double |
| from_nexus_id | uuid |
| to_nexus_id | uuid |
| ecatchment_id | uuid |
| mainstem_id | uuid |
| graph_id | int4 |
| is_isolated | boolean |
| strahler_order | int4 |
| effective_length | double precision |
| segment_gradient | double precision |
| downstream_route_measure | double precision |
| upstream_route_measure | double precision |
| is_sink_barrier_edge | boolean |
| species_stats | jsonb |
| geometry | LineStringZM (4617) |

`graph_id` and `is_isolated` are copied as-is from `chyf_raw.flowpath` (populated by chyf_loader's `030_compute_isolation.sql`). `graph_id` identifies the connected group of edges this edge belongs to; Compute Statistics partitions the network into independently-processable connected components by grouping on it, rather than deriving connectivity separately. Note `graph_id` is global across the whole chyf network (not scoped to a single AOI/workunit), consistent with how chyf_loader documents it.

Edges where `is_isolated = true` are excluded from Compute Statistics entirely -- no  statistics are computed for them.

`strahler_order` is copied as-is from `chyf_raw.flowpath` (via `chyf2.eflowpath_properties`,
same source as `graph_id`) -- it is required by Compute Statistics' habitat assignment (`strahler_order >= min_<lc>_strahler_order` test) and was missing from this field list.

`effective_length` and `segment_gradient` are populated by Compute Statistics, which also recomputes `length` for every edge (see Compute Statistics step 2).

`downstream_route_measure` and `upstream_route_measure` are populated by Compute Statistics'
per-component processing, alongside `species_stats`. They are a per-`mainstem_id` linear-referencing measure, in `length` units (not `effective_length`): 0 at the mouth of the edge's `mainstem_id` chain (the edge with no successor, i.e. a network outlet, or whose successor belongs to a *different* `mainstem_id`, i.e. it joins a larger mainstem), increasing upstream to the chain's headwater. `downstream_route_measure` is the distance from the chain's mouth to this edge's downstream end; `upstream_route_measure` is that plus this edge's own `length` (its distance to the edge's upstream end). Each mainstem's measure resets to 0 at its own mouth -- it is not a single measure running continuously from the network outlet. Edges with `mainstem_id IS NULL` are left NULL for both columns (there is no chain to measure them along).

`species_stats` holds Compute Statistics' per-species output values (see the Outputs section) as a JSON object keyed by species code, rather than one SQL column per species -- species codes are plan-defined (from `target_species`), not a fixed schema, so a dynamic column set isn't practical. Same pattern as `all_barriers.species_passability_value`/`species_stats`.

**Copy Filters**

Model Parameter File: aoi_filter

* aoi = 'workunit'
  * all - copy all data (not filter required)
  * individual units - create an aoi_id filter on the shortname, by joining to the chyf_raw.aoi table
* aoi = 'province'
  * create a filter using the province_territory_code attribute from the chyf_raw.aoi table
* aoi = 'upstream_of'
  * Resolve the given edge ids' `graph_id`(s) (failing the run if any edge id doesn't exist), then
    filter on every `chyf_raw.aoi` id that has any edge on those `graph_id`(s) -- the same
    aoi_id-based copy as above, so the full `graph_id` component(s) get copied in.
  * Immediately afterward, delete every copied edge that isn't upstream of (or one of) the given
    edges -- computed per `graph_id` as the union of each given edge's own upstream closure (edge +
    all ancestors), which also strips out any unrelated `graph_id` pulled in incidentally by
    sharing an aoi with a target `graph_id`.

### Load Structures

Builds `<output_schema>.all_barriers` (see Outputs) and its `cabd_<feature_type>` cache tables, in this order:

1. For each `structure_types` entry (excluding `gradients`), fetch that feature type from the CABD API for the plan's AOI and load it straight into its own `cabd_<feature_type>` cache table, one feature type at a time, committing before moving to the next -- so only one feature type's data is held in memory at once. Features with passability type code 5 (no structure) or `use_analysis = false` are excluded at this point.

2. `all_barriers` is populated by reading back from those cache tables (source `cabd`, or `gradient_barriers` for gradient rows).

3. New structures (`support.new_structures`, or the plan's override table) are added, filtered by `structure_types` and `update_scope`.

4. Structure updates (`support.structure_updates`, or the plan's override table) are applied on top, oldest-first within `update_type = authoritative`, then `update_type = local_override` -- each update only touches the species it has an entry for, leaving any other species' existing passability value as-is.

5. If `gradients` is in `structure_types`, gradient barriers (`support.gradient_barriers`, or the plan's override table) are added as further `all_barriers` rows.

6. Every row is classified `natural`/`anthropogenic` from `config/fishpass.yaml`'s (or the plan's `natural_feature_types_override`) natural-feature-types list -- anthropogenic is the fallback for anything not explicitly listed as natural.

### Snap Structures

Snaps every `all_barriers` point onto the stream network, writing `snapped_geometry` and `downstream_edge_id` (Compute Statistics' network-breaking step later moves it to the segment that starts at the structure). For each structure: find the nearest streams edge within `structure_snap_edge_distance_m` (default 100m), breaking ties by edge id so every run picks the same edge; if an existing vertex on that edge is within `structure_snap_vertex_distance_m` (default 50m), snap to it; otherwise insert a new vertex at the snapped point, interpolating its elevation.

### Process Habitat

Loads and snaps habitat update points the same way structures are snapped, so the resulting
`<output_schema>.habitat_updates` table (see Outputs) has its upstream/downstream point(s) tied to specific stream network vertices for use in Compute Statistics:

1. Load rows from `support.habitat_updates` (or the plan's override table) that fall within `habitat_point_snap_edge_distance_m` of the stream network.

2. Snap each row's point(s) (upstream, downstream, or both for `location_type = between`) onto the network: if a `chyf_upstream_edge_id` or `chyf_downstream_edge_id` is given, snap to that specific edge within `habitat_point_snap_edge_distance_m` or fail the run; otherwise snap to the nearest edge within that tolerance, or silently skip the point if none is in range. Once an edge is chosen, snap to an existing vertex within `habitat_point_snap_vertex_distance_m`, or insert a new one, interpolating elevation. Points on the same edge share a single working copy of that edge so their inserted vertices are visible to each other.

3. Settle which edge each *bottom point* belongs to (see below).

#### Top points and bottom points

A habitat point marks one end of a stretch of habitat:

* A **top point** marks the upstream end: the point of a `location_type = downstream` row ("everything downstream of here"), or the upstream point of a `between` row.
* A **bottom point** marks the downstream end: the point of a `location_type = upstream` row ("everything upstream of here"), or the downstream point of a `between` row.

Compute Statistics breaks the network at every habitat point, then attaches a top point to the segment that *starts* at it and a bottom point to the segment that *ends* at it, so the habitat covers exactly the stretch between the two and nothing beyond either point.

A bottom point therefore has to be recorded on the edge above it. In the middle of an edge it already is. When it snaps onto a nexus (the first or last vertex of an edge), several edges meet at the point, and the edge it is recorded on also decides which river (`mainstem_id`) the habitat follows. Step 3 resolves each such point with the table below and records it as the last vertex of the chosen edge. An *input edge* is an edge flowing into the nexus; the *outflow edge* is the edge leaving it. "Edge id given" means the row has a `chyf_upstream_edge_id` (for an `upstream` row's point) or `chyf_downstream_edge_id` (for a `between` row's downstream point).

| # | Edge id given? | Where the bottom point snaps | Result |
| --- | --- | --- | --- |
| 1 | Yes | Middle of the given edge | Stays on the given edge. The edge is broken at the point and the point is attached to the part above it. |
| 2 | No | Middle of the nearest edge | Same as 1. |
| 3 | Yes | Last vertex of the given edge | Stays on the given edge. |
| 4 | No | A nexus with one input edge | Moved to that input edge. |
| 5a | Yes | First vertex of the given edge | Moved to the input edge with the same `mainstem_id` as the given edge. |
| 5b | Yes | First vertex of the given edge, and no edge flows into it (a headwater) | Ignored: nothing is upstream of the point, so its snapped edge id is NULL and the row applies to no edges. |
| 5c | Yes | First vertex of the given edge, and none of the input edges has the given edge's `mainstem_id` | The run stops with an error. This should never happen: a mainstem with edges above it continues up one of them. |
| 6a-i | No | A confluence (two or more input edges), and one input edge is closer than any other edge to the point as entered | Moved to that input edge. |
| 6a-ii | No | A confluence, and the outflow edge is closer than any other edge to the point as entered | For a `between` row, moved to the input edge with the same `mainstem_id` as the upstream point, if there is one. Otherwise moved to the input edge with the outflow edge's `mainstem_id` (as in 5a; the run stops if there is none, as in 5c). |
| 6b | No | A confluence, and two or more edges are equally close to the point as entered | For a `between` row, moved to the input edge with the same `mainstem_id` as the upstream point, if there is one, with no warning. Otherwise moved to the input edge with the outflow edge's `mainstem_id`, and a warning is logged naming the row and the tied edges (the run stops if there is none, as in 5c). |
| 7 | No | First vertex of a headwater edge | Ignored, as in 5b. |
| 8 | No | A network outlet where two or more edges end, and two or more of them are equally close to the point as entered | For a `between` row, moved to the input edge with the same `mainstem_id` as the upstream point, if there is one. Otherwise **the run stops with an error** asking for an edge id, because there is no outflow edge to take a `mainstem_id` from. |

Two edges are "equally close" when their distances to the point as entered differ by no more than 0.000001 m (a fixed value). In practice this means the point was placed exactly on the confluence. **In case 6b the model guesses that the habitat is on the main river**, i.e. the river that continues below the confluence. If the habitat is on the tributary, set the row's edge id (`chyf_upstream_edge_id` or `chyf_downstream_edge_id`) to the tributary edge so that case 3 applies. Setting the edge id is also how to fix the case 8 error.

In cases 6a-ii, 6b and 8 the downstream point of a `between` row doesn't say by itself which input edge it is on, but the row's upstream point says which river the habitat is on. The upstream point's `mainstem_id` is the `mainstem_id` of the edge it snapped to. There is no matching input edge if none has that `mainstem_id`, or if that edge has no `mainstem_id`.

A NULL `mainstem_id` never matches when comparing edges, and stops the run as in 5c. In practice this can't happen: the only edges with a NULL `mainstem_id` are the sink edges added at outlets with a barrier, which are created after Process Habitat runs.

Top points need none of this: at a nexus a top point always belongs to the single edge leaving it.

A `between` row whose two points end up at the same place on the network has no stream between them. This happens when both points are within `habitat_point_snap_vertex_distance_m` of the same vertex. A warning is logged, both of the row's snapped edge ids are left NULL, and the row applies to no edges.

#### Snapped edge ids

Which snapped edge ids a `habitat_updates` row ends up with depends on its `location_type` (after Compute Statistics step 1 has broken the network):

| `location_type` | `upstream_snapped_edge_id` | `downstream_snapped_edge_id` |
| --- | --- | --- |
| `upstream` | NULL if the point didn't snap, or if it sits at the top of the network (cases 5b and 7) | always NULL (there's no downstream point) |
| `between` | NULL if the point didn't snap, or if both points snap to the same place | NULL if the point didn't snap, if it sits at the top of the network (cases 5b and 7), or if both points snap to the same place |
| `downstream` | always NULL (there's no upstream point) | NULL if the point didn't snap, or if it sits on a network outlet (the last vertex of an edge with nothing downstream) |

"Didn't snap" means no edge was within `habitat_point_snap_edge_distance_m` and no `chyf_*_edge_id` was given (step 2 skips the point). A top point's edge id names the segment starting at the point; a bottom point's names the segment ending at it. A row with a NULL edge id it needs applies to no edges.

Each edge id has a matching snapped point column (`upstream_snapped_point`, `downstream_snapped_point`). When a point is ignored during Process Habitat (it didn't snap, it is at the top of the network, or a `between` row's points snap to the same place), both columns are NULL. When a `downstream` row's point is cleared at a network outlet during Compute Statistics, only `downstream_snapped_edge_id` is set to NULL; `downstream_snapped_point` is kept, to show where the point was placed. Use the edge id, not the point, to tell whether a point was applied.

### Compute Statistics

The core numerical phase. It runs once at network scale (breaking, effective length, gradient), then partitions the rest of the work by `graph_id` (see Load Stream Network) so each connected group of edges is processed independently -- this bounds memory/compute to one river system at a time instead of the whole network. Components are packed largest-first into edge-count-bounded bundles for bulk fetch/write, and any `graph_id` group made up of `is_isolated = true` edges is skipped entirely.

1. **Break the network** at every vertex a structure or habitat point snapped onto (structure/habitat snapping already ensured a real vertex exists there): each affected edge is split into segments at those vertices, and the corresponding `all_barriers`/`habitat_updates` edge-id references are corrected to point at the resulting segments. A barrier's `downstream_edge_id` ends up as the segment that starts at the barrier; a barrier snapped to the last vertex of an edge is moved to the edge that starts there, so the result doesn't depend on which edge it was snapped to. A barrier on the last vertex of an outlet edge has no edge to move to, so a zero-length sink edge (`is_sink_barrier_edge = true`) is added below the outlet and the barrier is placed at its start; sink edges stay in `streams` but are left out of every view. Barriers at the same outlet point share one sink edge, which has a NULL `mainstem_id`, `stream_name_en` and `rivernameid1` (more than one river can end there); if those barriers were snapped via outlet edges with different `graph_id`s, the run stops. A habitat point is attached according to which end of the habitat it marks (see "Top points and bottom points" in Process Habitat). A top point follows the same rule as a barrier: it ends up on the segment that starts at it, and from the last vertex of an edge it is moved to the edge that starts there. A bottom point ends up on the segment that ends at it, and is never moved to another edge, so it keeps following the `mainstem_id` of the edge Process Habitat recorded it on. Habitat points are never moved to a sink edge: on the last vertex of an outlet edge, a `location_type = downstream` row's point has its `downstream_snapped_edge_id` set to NULL because nothing is downstream of an outlet, and a `between` row's upstream point stays on the last segment of the outlet edge. Edges with no snapped point are left untouched.

2. **Compute `length`, `effective_length` and `segment_gradient`** for every edge in one pass. `length` is first recomputed for every edge as `ST_Length(geometry::geography)` from its final geometry, replacing the CHyF length, so split and unsplit edges use the same measure; the other two use this length. Per `ecatchment_id`, only the longest mainstem's edges keep their geometric length as `effective_length` (others get 0); `segment_gradient` is the elevation drop between an edge's endpoints divided by its length, or NULL if the length is 0 or either endpoint's smoothed elevation is missing.

3. **Per connected component**, compute every species/lifecycle's statistics together in a handful of linear passes over the component's edges in topological order (rather than walking the graph separately from every edge, which wouldn't finish at network scale), in this order:

   * upstream/downstream impassable-barrier counts per species and lifecycle (natural vs anthropogenic; see Computations for the impassability rule);
   * accessibility, from the downstream natural-barrier counts;
   * habitat assignment, gating on accessibility plus each species/lifecycle's gradient and Strahler-order thresholds;
   * habitat-access overrides from `habitat_updates`, applied along the relevant `mainstem_id` chain only (not the full branching network), followed by deriving the combined `spawnrear` habitat/accessibility values from the spawn and rear results;
   * each edge's weighted length per species/lifecycle (see Computations), using the passability of the nearest qualifying downstream anthropogenic barrier as a multiplier, with functional upstream length resetting at non-passable anthropogenic barriers.

4. **Write the results back**: per-edge stats into `streams.species_stats`, per-barrier stats (including each barrier's upstream length figures) into `all_barriers.species_stats`. If the plan includes gradient barriers, `<output_schema>.gradient_barriers` (see Outputs) is populated at this point by copying the relevant, now-snapped rows back out of `all_barriers`.

### Create Barrier Views

Once statistics are populated, create the reporting views over `all_barriers`/`streams`:
`natural_barriers`, `anthropogenic_barriers`, and `unsnapped_barriers`, plus a per-species
`natural_barriers_<species>` / `anthropogenic_barriers_<species>` / `streams_<species>` view for each `target_species` in the plan, with that species' `species_stats` fields exploded to columns.

### Summary Statistics

A single `watershed_summary_stats` materialized view is created: one row per reporting
species with total/connected/disconnected habitat length (km) and percent-connected figures,
computed directly from `streams.species_stats` in one pass over the network (see
[outputs/watershed_summary.md](./outputs/watershed_summary.md)).

### Rank Barriers

`rank_barriers.py`. For each (species, lifecycle) pair in the plan's expanded `reporting_values`, build `<output_schema>_wcrp.ranked_barriers_<species>_<lifecycle>_<code>` (see
[outputs/ranked_barriers.md](./outputs/ranked_barriers.md)):

* First, check every tracking-table `feature_id` against the freshly built `all_barriers.feature_id` (this replaces a foreign key, which couldn't survive the output schema rebuild). Ids with no match are logged as a warning; those rows can't affect ranking until corrected.
* Select the barriers from `anthropogenic_barriers_<species>` that are not fully passable for the ranked lifestage (spawn, rear, or either for spawnrear), plus any marked `Rehabilitated barrier` in the tracking table, that have upstream habitat for the lifecycle.
* Convert every length column on the working table from metres to km (`_km` suffix).
* Group barriers by mainstem, then repeatedly split each group at the barrier that maximizes the running average weighted functional gain.
* Compute per-group habitat gains, downstream group ids, and three ranks: immediate gain (`rank_w_avg_gain_tiered`, with groups below `min_avg_gain_km` moved to the bottom), potential gain (`rank_w_total_upstr_<lifecycle>_hab`), and their combination (`rank_combined`).
* Write a slim output table containing only `feature_id` and the ranking fields.

### Create Combined View

`create_combined_view.py`. Rebuild `<output_schema>_wcrp.combined_output_table_vw` (see
[outputs/combined_output_view.md](./outputs/combined_output_view.md)): one row per actionable
barrier (all `all_barriers` rows except natural feature types), joining CABD attributes (via the `cabd_fdw` foreign tables), per-species passability and habitat lengths (in km), every ranked table, and the tracking table.

### Exporting Results

See [Model Exports](model_exports.md).

## Outstanding Decisions

Items identified during implementation that are real gaps in this spec, not yet resolved, and
currently implemented as a documented placeholder rather than blocking development.

### `supports_species` / "fish species model aoi"

The Outputs section's per-species/lifecycle `streams` fields include:

> `supports_species` - true/false if species is applicable for this stream segment (based on
> fish species model aoi)

No dataset, table, or join key for a "fish species model aoi" (a species range/presence
boundary, as distinct from habitat *suitability*, which the fish species parameter file already covers via gradient/discharge/channel-confinement/strahler thresholds) is defined anywhere in this repo's requirements docs. Without it, there's no way to compute which stream segments a given species actually ranges into versus which are merely physically accessible.

**Current implementation:** `supports_species` is not computed or written anywhere -- it remains an undefined/unimplemented output field pending a real species-range data source. (An earlier version of `graph_stats.compute_accessibility` accepted a `supports_species_fn(species, edge_id) -> bool` callback, always defaulting to `true`, as a placeholder hook for this; it was removed when accessibility was redefined to depend only on downstream natural spawn-barrier counts, since the hook was never wired to real data and the placeholder value never affected any accessibility result.)

### AOI-scoped runs and graph_id boundaries (Compute Statistics steps 5-9)

The implementation plan called for expanding beyond the plan's requested AOI(s), for the
statistics phase only, to include neighboring edges sharing a `graph_id` -- mirroring
`gradient_barriers`' AOI-scoped reprocessing, which reads across into neighboring AOIs to keep
its walk correct near a boundary while only writing barriers for the requested AOI(s).

**Current implementation does not do this.** Compute Statistics steps 5-9 are computed using
only the edges already present in `<output_schema>.streams` -- i.e. only the requested AOI(s).
For an `aoi: workunit: all` run (or any run whose requested AOI(s) happen to fully contain every `graph_id` they touch) this is fully correct. For a `aoi: workunit`/`aoi: province` run whose selection is cut by a `graph_id` that extends into a neighboring, non-requested AOI, upstream/downstream statistics near that boundary will undercount barriers and lengths from the excluded portion of the network -- edges beyond the boundary are simply absent, not accounted for as "unknown".

Recommendation until this is addressed: for accurate results near AOI boundaries, run with `aoi: workunit: all` (the full network) rather than a partial AOI selection, or treat statistics for edges near a partial run's AOI boundary as approximate.
