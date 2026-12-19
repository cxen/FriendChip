# Command: `growth-database`

Build a **cross-experiment DuckDB database** from many experiments' `Growth_rates_analysis/`
outputs, so the review's cross-date questions (dose-response with real inference, IC50/MIC
reproducibility, interaction-length ℓ_s consistency, chamber-depth gradient reproducibility,
trustworthiness filtering) can be answered in a line of SQL. It is the richer, queryable superset
of [[Command aggregate]] (which only concatenates `growth_data.csv`).

## When to use it

- After running `growth_analysis` (and the downstream analyses / `reanalyse`) on **several dated
  replicates** of the same study, when you want relational cross-date inference over *every* analysis
  output at once — not just the flat growth CSV that [[Command aggregate]] produces.

## Do this

1. Run `growth_analysis` and the downstream analyses (`reanalyse`) on every replicate.
2. Build the database, from a study (`--study <study dir>`, [[Command study]]) or from roots
   (the command below).
3. With `--study`, check it with `friendchip study status <study dir>`.
4. Open `study_explore.py`, which every build installs beside the database (*The notebook
   that reads it* below), or query the file in SQL (*Query the result* below).

`duckdb` is a plain **`bioio`** dependency, so the build runs in `bioio` like every other
FriendChip command (there is no `marimo` env — see
[[Command explore]] for how the notebook side is launched instead):

```bash
pixi run -e bioio friendchip growth-database \
  --roots '/studies/StrainA+StrainB/*' \
  --out /studies/StrainA+StrainB/growth_database.duckdb
```

It is **not** a pipeline stage and is **not** part of `reanalyse` — it spans many experiments,
above the single-experiment pipeline.

## How to judge

- **Exit 0** with a database written. A root skipped with a warning (no `Growth_rates_analysis/`,
  a physical path already ingested, or no known output under it) is left out and the build
  carries on.
- **Exit 1**: no root resolved, no root produced any rows, two roots share one identity, `--out`
  was not given and the experiments share no directory but the filesystem root, or another error
  during the build. A failed build leaves the previous database as it was.
- **Two roots that agree on microscope, strain condition, date and analysis parameters** are
  refused, naming both paths: state `experiment.microscope` on one, or drop a copy from the roots
  (*What identifies an experiment* below).

## Next step

Read the database in `study_explore.py` ([[Command explore]] → *The three explorers*), and keep it
current with `study status` ([[Command study]]).

## Reference

### Flags

| Flag | Type | Required | What it does |
|---|---|---|---|
| `--roots <path…>` | paths / globs | one of roots/registry | Experiment directories or their `Growth_rates_analysis/` dirs. Globs are allowed (e.g. `'/studies/*/…'`). Give several after one `--roots` or repeat the flag: a repeated `--roots` adds to the list. The cwd is **never** auto-globbed. |
| `--registry <file>` | path | one of roots/registry | A JSON array **or** newline-delimited file of roots (`#` comments allowed) — a reproducible, reviewable experiment set. |
| `--study <dir>` | path | one of roots/registry/study | A study directory (`friendchip_study.json`, [[Command study]]): roots from its include globs minus its exclusions and minus any directory `study status` does not call a member: a name starting with `_` or `.`, or a growth table with no `friendchip_config.json`, `Metadata.txt` or raw `.lif`/`.nd2` (each named in the run log; one given with `--roots` is kept), spanning every microscope the pair was imaged on. The DB lands beside the registry and `_study_manifest.json` records what it was built from, so `friendchip study status` can say whether it is still current. |
| `--out <path.duckdb>` | path | no | Output database path. A path with no suffix gets `.duckdb` appended; any other suffix is kept as typed. Default: `growth_database.duckdb` in the directory the ingested experiments share (with one experiment, that experiment's parent directory), or in the study directory with `--study`; never the repo root. Keep the default name if you will open it with `study_explore.py` (see *The notebook that reads it*). |

### What a rebuild replaces

- **The database file, whole.** The build writes a temporary `*.duckdb.tmp` beside `--out` and
  renames it over the old file once the build has finished. A table or view you added to the file
  yourself is gone after the next build, so keep your own in a separate DuckDB file
  (`ATTACH` the warehouse read-only from it). A build that fails before the rename removes its
  temporary file and leaves the previous database as it was.
- **`study_explore.py`.** Every successful build copies the template over the one beside the
  database, so edits you made to it are lost. Copy it under another name before editing. A copy
  that cannot be written is a warning; the build still exits 0.

**Roots it skips, with a warning:** a root with no `Growth_rates_analysis/`, a root whose physical
path (`realpath`) was already ingested, and a root under which no known output was found. The
build carries on with the rest.

**It exits 1** when no root resolves from `--roots` / `--registry` / `--study`, when no root
produced any rows, when two roots share one identity (see *What identifies an
experiment*), when `--out` is not given and the experiments share no directory but the filesystem
root, or on any other error during the build. A view that fails to build does not change the exit
code (see *Views* below).

### Freshness, and what it watches

`study status` calls the same file list the build ingests from, so the two cannot disagree
about a member. That list covers every file the build **consumes**, not only those that become
rows: each scope's `growth_data.csv` and measure outputs, the per-split
`growth_data_<split>.csv` files (their names decide which split every row is tagged with),
`growth_scopes.json` (which scopes there are), `factors.csv`, **`factors.json`** (which binds the
roles), **`cell_identity.json`** (the member's identity record, which the identity tables and the
roles behind `partner_below_min_cells` are read from when it is there), the legacy
**`cm_concentrations.csv`** dose fallback,
**`whole_chamber/data_quality/data_quality_verdict.json`**, the experiment's sample sheet (which
names the strain on each channel) and `Tiff/_frame_times.json` (the clock `growth_time.hours` is
read from). A `data_quality/` verdict at the root of `Growth_rates_analysis/`, where an older
FriendChip version wrote it, is not read: that experiment's `dq_trustworthy` is NULL, so the
views keep it, until `data_quality` is re-run.

The verdict matters most: it becomes `experiments.dq_trustworthy`, which every view but
`v_depth_gradient` filters on (`IS NOT FALSE`; see the table under *Views*). Without `factors.json`, the dose fallback and
the verdict in that list, a database would stay
`current` after an experiment was re-judged untrustworthy, and its views would keep including it.
The parameter digest does not cover these files, only config: of `analysis.factors` it takes
`group_by` and `dose`, not `dose_splits`. The file list above is what watches them.

`analysis.factors.dose_splits` is watched by a third per-member digest in the study manifest,
`ingest_params_sha256`, over the resolved split tokens (the value `experiments.dose_splits`
stores). It is kept apart from `params_sha256` because that digest is part of `experiment_id`:
declaring a dose split names no new experiment. After a `dose_splits` edit `study status` reports
the database `STALE` with `ingest settings changed`. A manifest written before this digest
existed carries none, so each of its warehouse members reads `ingest settings changed` once,
until the database is rebuilt with `--study`.

### Which factor is the grouping axis

`experiments.group_by_factor` / `dose_factor` hold the factor a role **resolved to**, read from
`factors.json` beside the outputs — what the analysis actually used — with the config as
fallback. `is_group_by` / `is_dose` on the long `factors` table compare against those.

A **selector** is never stored as a factor name. `auto` asks the resolver to choose, `none` is
deliberate pooling, blank is unset; none of them is a column in anyone's sample sheet.

**A role the profile NAMES is answered by the profile, bound or not.** `factors.json` records an
entry for every role the run considered, writing JSON `null` for one it deliberately pooled — so an
explicitly-unbound role and a role the profile never mentions are different facts. Only the second
falls back to the config. If both did, pooling an analysis and *later* editing the config to
`group_by = Medium` would file the old outputs as having used Medium, in
`experiments.group_by_factor` and in every `is_group_by` / `is_dose` flag. The dose *merge* reads
the same resolution, so the `cm` column and the stored `dose_factor` cannot name different factors.

Storing the config literal verbatim would break this: `auto` is the default, so
`is_group_by` would be `("Medium" == "auto") = False` on every row and `WHERE is_group_by`, the
query this whole long-factors design exists to enable, would return no rows. A config edited after
its outputs were produced does not override what the run used.

### What identifies an experiment

`experiment_id` is a hash of **(microscope, strain_condition, date, analysis params)**. All four
matter:

- **microscope** — the same pair imaged on the same date on both instruments is normal input
  (see [[Command study]]).
- **analysis params** — two different parameterisations of the same acquisition are different
  experiments, so a query never pools incompatible settings.

Under *Work locally* staging the identity is read from the **origin**, so a staged experiment and
its copied-back self hash the same.

**A build refuses two roots that agree on all four.** They are indistinguishable to every join,
and merging them silently is worse than stopping: the error names both paths and how to separate
them (state `experiment.microscope` on one, or drop a copy from the roots).

Without the instrument in the id, two roots for the same pair and date would enter `experiments`
under one `experiment_id` — there is no primary key — and every join would match both. Measured on
two roots with identical params: `v_growth_by_factor` went 24 rows → 288 (12×), and **every growth
value appeared under both microscopes**. **A database built by an older FriendChip version without
the microscope in the id must be rebuilt**: every `experiment_id` changes.

### What it builds

- **`experiments`** — one row per experiment, with provenance: a stable `experiment_id`, `date`,
  `strain_condition`, `microscope` (the instrument — a blocking factor a share's layout may
  encode only in the path; also on `v_growth_by_dose` / `v_growth_by_factor`), `experiment_group`
  (the NAMED group one level above the pair — `Prototroph + Auxotroph`, `Auxotroph + Auxotroph`;
  see [[Experiment Factors]] → *Named experiment groups*; also on both growth views; blank when
  the member could not say), logical + **physical** (`realpath`) analysis path, a `params_sha256` over the
  analysis-relevant config, an `analysis_params_sha256` beside it (the narrower digest `study_explore.py` compares across replicates: the same sections, minus the split timeline, the declared exclusions, the factor binding, `pixel_size_um`, `lineage_selection.analysis_end_frame` and `expt_config`, which describe one acquisition; **not** part of `experiment_id` or any study hash; a warehouse from an older FriendChip version has no such column and the notebook says to rebuild), `friendchip_version` + `friendchip_commit` / `friendchip_commit_dirty` (the code that ran `growth_analysis`, from the `process` blocks of that stage's reports on record (the whole-stage report and every `--positions` report written after it, or those alone), which a `friendchip verify` keeps; NULL commit on an experiment whose report predates it or whose reports on record name more than one commit, version then from the config stamp; never part of `params_sha256`, `experiment_id` or a study hash), `pixel_size_um`, `min_cells_per_frame` (the experiment's
  `growth_analysis.min_cells_per_frame`, which `growth_data.below_min_cells` was judged against),
  `excluded_positions` (the experiment's declared exclusions as JSON, `{"Pos02": "<reason>"}`,
  which `growth_data.declared_excluded` was stamped from), `stale_split_outputs` (a JSON list of
  the directories, relative to `Growth_rates_analysis/`, whose files the build left out as an
  earlier run's split outputs, and of each table whose rows of an undeclared split it left out, as
  `<table> (rows of split <label>)`; `[]` when none, see *Only the declared splits are read* below),
  `dq_trustworthy` (from `data_quality_verdict.json`), `dq_verdict_json` (that file's whole text;
  NULL when there is none or it cannot be read), `n_positions` (the distinct positions in its
  `growth_data`; 0 without one), `ingested_at` (the build's UTC time, ISO 8601),
  and a `content_sha256` for change detection.

  Both digests cover what the build **consumes**, not only what becomes rows. `content_sha256`
  hashes each file's bytes *and* its path relative to the analysis root, because the directory
  components carry the split, the metric and the distance condition — moving an unchanged summary
  between `baseline/` and `starved/` produces different rows and so must produce a different hash. It
  also covers the `growth_data_<split>.csv` files, whose *names* decide how every row is tagged.
  `params_sha256` covers the analysis sections plus the individual config values the ingest falls
  back to: `splits.split_ranges` and `analysis.factors.group_by`/`.dose`.
- **`channel_organisms`** — one row per (`experiment_id`, `channel`): the **strain the sample
  sheet declares** on that channel (`organism`), its trophic `role`, its Culture word (`culture`),
  and the `cell_type` label and `colour` its figures use, from the member's identity record
  (`cell_identity.json`; its sample sheet when the record is missing). A channel whose identity
  differs between positions is left out (unknown) rather than resolved to the majority.
  A dimension table, joined on `experiment_id` + `channel`.
- **`cell_identity`** — one row per (`experiment_id`, `position`, `channel`) with the same identity
  columns as the aggregate (`identity_strain`, `identity_culture`, `identity_role`,
  `identity_label`, `identity_colour`): the per-position answer, for a plate that mixes
  orientations.

  It exists for the standalone reader. `study_explore.py` cannot import FriendChip, and taking the
  organism from the pairing folder's `<GFP strain>+<mCherry strain>_…` name — the first component to
  GFP, the second to mCherry — assumes an order no folder promises. That is not cosmetic: GFP can
  carry one strain in one pair and a different strain in another, so the same
  channel's dose response can differ between pairings. A channel whose
  declaration is not the same at every position that declares it contributes **no row**, so the
  reader shows "unknown" rather than one position's strain standing in for another's; an experiment
  with no sheet contributes none either. A database from an older FriendChip version has no such
  table and renders every organism as `<channel> (unknown strain)` — rebuild it to get the names.
- **Measure tables** — one per analysis output that exists (`growth_data`, `depth_correlations`,
  `depth_profiles`, `radius_interaction_index`, `radius_correlations`,
  `partner_fraction_bins`, `partner_effect`,
  `interaction_model_fits`,
  `interaction_model_emission`, `significance_summary`, `lineage_selection`,
  `single_cell_summary`, `single_cell_size_time`, `growth_time`, `growth_model_fits`). Each is read with its **full
  native columns**; a missing output simply yields no rows. `interaction_model_emission` is kept
  separate from `interaction_model_fits` on purpose: that table is one row per (channel, level)
  from *independent* per-level fits, whereas every emission row shares one joint fit's `ℓ_s`, `A`
  and `K_m`, so merging them would put two different fits' parameters in one row under the same
  names. `lineage_selection` carries each (channel, level)'s division verdict as text,
  `division_metrics_status` (`ok` / `refused` / `unassessed` / `unvalidated`) and
  `division_status_reason`: a `refused` level's selection statistics are blank, so filter on the
  status before comparing levels; both are NULL for a summary written before the verdict existed
  (re-run `lineage_selection` to get it). `single_cell_size_time` is cell length, area and width per
  (channel, position, frame) and split, with `hours_since_split_start` / `hours_since_switch` to pool acquisitions on and
  the gate's flags; it is its own table because the wide `single_cell_summary` is one row per view and
  level. `growth_time` is `growth_time_analysis`'s mean growth rate per (position, frame), every
  scope and split, from `time_analysis/**/all_positions_<group>_<metric>_<scope>_<split>.csv`: the
  filename gives `cell_group` (the channel, or `<channel>-<cell type>` on a plate mixing
  orientations), `channel` and `metric` (the `growth_data` column: `growth_rate`,
  `growth_rate_all_windows`, `growth_rate_cell_number_all_windows`); the build adds the position's
  `level` and `hours` since the imaging session's first frame, from the member's `Tiff/_frame_times.json`
  (`time_source` `acquisition`), or frame × `growth_analysis.time_between_images_min` where the
  record does not time every frame of the position (`constant`). That record is part of the
  member's content hash. A rebuild is enough: nothing is re-run.
  `partner_effect` is the density/depth-adjusted partner slope per
  (split, channel, level, distance); its file holds every split, so the split comes from the
  table's own column, not a directory. It is fitted within chambers with a track-clustered interval
  and carries `se_method`; rows from a table written by an older FriendChip version have
  `se_method` empty and an iid interval, too narrow (see [[Analysis Growth Analysis]]),
  until `growth_radius_analysis` re-runs that experiment.
  `radius_interaction_index` holds no row of a radius analysis since retired: a member analysed
  before the retirement still has such rows in its index (`metric` in
  `friendchip.runners.growth_database.RETIRED_INDEX_METRICS`: the correlation length ξ's
  `correlation_length_um` and `fit_r_squared`, the strain-mixing `assortment_index`; and any
  metric starting with one of `RETIRED_INDEX_METRIC_PREFIXES`, the interaction matrix's
  `a3_spearman_neighbour_<channel>` and the time lag's `a5_spearman_lag<L>`), and the build
  leaves them out.
- **`scope`** — every measure row carries the analysis scope it describes: `whole_chamber`; `interface_<R>um` for the auxotroph within R µm of the
  prototroph beside the prototroph over the whole chamber; or
  `interface_both_<R>um` for both strains within R µm of the partner. Interface rows carry
  `interface_kept_share`, the share of cell-frames the cut kept.
  Each scope's tables are ingested (`growth_data`, `significance_summary`, `growth_model_fits`,
  `depth_*`, …; the whole-chamber-only analyses carry `whole_chamber`). **Always filter or group by
  it**, as by `split`: the views do — `v_ic50_across_dates`, `v_screening_length_across_dates`
  and `v_emission_across_dates` group by it, and the row-level views carry it. A database from an
  older FriendChip version has no column. A database built by an older FriendChip version also
  holds a `radius_mark_correlation` table: the radius stage's mark correlation g(r) is retired, its
  files are no longer read, and a rebuild drops the table.
- **`split`** — every measure row except `growth_data`'s carries the split it came from
  (`baseline` / `starved` / `starveddrug` / …, the lower-case token the analyses write), or `NULL`
  on an unsplit experiment. `growth_data` has no `split` column: its rows carry the same token as
  **`split_label`** (`NULL` when unsplit), beside `split_descriptor`, and so do
  `v_growth_by_dose`, `v_growth_by_factor` and `v_unified_growth_data`. Splits are sequential
  media switches, so **always filter or group by it**: a dose-response question usually means
  `WHERE split_label = 'starveddrug'` on `growth_data` and its views, and
  `WHERE split = 'starveddrug'` on every other measure table; pooling splits averages different
  media. (A database from an older FriendChip version whose ingest
  patterns were flat, while the runners wrote `<analysis>/<split>/`, read **zero rows** from five of
  the nine measure tables on a split experiment, which looked present-but-empty: rebuild it.)

  **Which filename spellings carry their metric.** Output names put the metric qualifier after
  the descriptor (`significance_summary_positive_only_starveddrug.csv`,
  `greulich_model_results_positive_only_starveddrug.csv`); an older FriendChip version put the
  metric first. A `significance_summary` file is read and tagged with its `metric` in either
  spelling. A `growth_model` file named metric-first is still ingested, but its `model_metric` is
  read only from a metric directory above it (`growth_model/<metric>/`) and is otherwise NULL,
  which `v_ic50_across_dates` groups as `unknown`; re-run `growth_model` on that experiment to tag
  its fits. If your database is missing the `significance_summary` table (an older version's
  pattern accepted only the metric-first spelling), rebuild it.

  **Scoped trees.** Every table except `factors` is read only under
  `Growth_rates_analysis/<scope>/`, for `whole_chamber` and each further scope `growth_scopes.json`
  records. A copy at the root of `Growth_rates_analysis/`, where an experiment analysed before
  scopes existed wrote its outputs, is never read: such an experiment contributes no measure rows
  until it is re-analysed. A readable `factors.csv` (a position column and at least one factor)
  still gives it its `experiments` and `factors` rows; without one it is skipped with a "No known
  outputs" warning. The scope token is stripped
  before a tag is read, so `metric` stays `growth_rate` / `growth_rate_all_windows`.
- **`factors`** - every experiment's factor table in **long** form: one row per
  `(experiment_id, position, factor, level)`, plus `is_group_by` / `is_dose` flags. The measure
  tables also carry each factor as its own *wide* column, but those names are per-experiment
  (`Medium` in one, `Species` in another, `Cm` in a third), so nothing cross-experiment can
  reference them. Long form is the queryable one. **Levels are text**: an axis may be categorical,
  and coercing it is a known bug class - cast at query time with `TRY_CAST(level AS DOUBLE)` (the
  view exposes that as `level_numeric`). A level the sheet spells `NA`, `None` or `TRUE` is stored
  as that text; only a blank cell is missing. Absent for an experiment from an older FriendChip version
  that wrote no factor table.
- **Views** (the query surface): `v_growth_by_dose` (trustworthy-only dose-response *by `cm`*),
  `v_growth_by_factor` (the same question on **any** axis - see below),
  `v_ic50_across_dates` (IC50/MIC mean + `n_dates`, and the half-inhibition dose mean with
  `n_half_inhibition_dose_extrapolated`: how many of the averaged fits put it past the top dose,
  `growth_model`'s own flag; `n_half_inhibition_dose_unflagged`: how many carry a half dose from a
  table written before the flag, so compare it with the top dose yourself), `v_screening_length_across_dates` (fitted ℓ_s across dates),
  `v_emission_across_dates` (donor emission per level from the joint fit — see below). Each of
  these three carries `n_untrustworthy`: the rows of an experiment the QC judged untrustworthy,
  which no other column counts (below). These
  three pool dates by **cell type**, not channel: each fit takes the type its experiment's sheet
  puts on that channel (`channel_organisms`; a fluorescence channel it does not bind is
  `<channel> (role not declared)`, a label-free one such as Phase keeps its name), so a date imaged with the pair swapped is another date of
  its prototroph. They carry `cell_type` in place of `channel` (identical numbers on a study with
  one pairing throughout). Then
  `v_depth_gradient` (depth↔growth correlation across positions/dates), and `v_unified_growth_data`
  (a column-compatible re-projection of `aggregate`'s `unified_growth_data.csv`, trustworthy-only
  and carrying `dq_trustworthy`, including the two
  `growth_rate_biomass_weighted_*` columns and the cell-number columns
  `growth_rate_cell_number_all_windows`, `growth_rate_biomass_weighted_whole_channel` and
  `mean_cell_area_log_slope`, and the shared-disturbance columns `shared_disturbance_window_share`,
  `growth_rate_without_shared_disturbance` and `growth_rate_all_windows_without_shared_disturbance`
  ([[Analysis Growth Analysis]] → *Windows that hold a shared disturbance*), all NULL for an
  experiment analysed by an older FriendChip version without them). Views are created
  **defensively** — one is skipped if the experiments in scope didn't produce its source columns.

  The build reports `Views: N of M`, lists each skip with its reason, and reports a **failure**
  separately, as a warning. The two are different events and the distinction matters: a skip is a
  correct answer (a dose view on an experiment with no dose factor does not apply), while a failure
  means the view is **absent from the database** you just built. A count of what was created cannot
  tell 5 of 7 from 7 of 7, so a database could ship with 1 view of 7 and exit cleanly. The exit code stays 0 either way: the database is written and usable, and the reporting
  is what makes the gap visible.
- **`level`** (every measure table): the grouping level under one factor-neutral name, normalised at
  ingest from whatever the experiment's bound `group_by` factor calls it on disk (`species`,
  `medium`, `cm_concentration`, …). This is the only level column a cross-experiment query may
  name — every other spelling is per-experiment. Text, like `factors.level`; the views expose
  `TRY_CAST(level AS DOUBLE)` as `level_numeric` beside it. All NULL for an ungrouped analysis,
  which is legitimate and keeps the view buildable.

> **Every view but one leaves out an experiment the QC judged untrustworthy.**
> `experiments.dq_trustworthy` is FALSE for an experiment whose `data_quality` verdict says it is
> not trustworthy, and NULL when there is no readable verdict. The views keep `IS NOT FALSE`, so
> an experiment with no verdict stays in, as `growth-model --base-dir` and the notebooks keep it:
>
> | View | Leaves out `dq_trustworthy = FALSE`? |
> |---|---|
> | `v_growth_by_dose`, `v_growth_by_factor`, `v_unified_growth_data` | Yes, and each carries `dq_trustworthy` |
> | `v_ic50_across_dates`, `v_screening_length_across_dates`, `v_emission_across_dates` | Yes: every column reads as if the experiment were not in the database (its fits are in no mean, no `n_dates`, no `n_fits` / `n_rows`, no `n_refused`), and `n_untrustworthy` counts its rows, as `n_refused` counts refused fits. A group only an untrustworthy experiment has stays, with every count 0 and a NULL mean |
> | `v_depth_gradient` | No; it carries `dq_trustworthy` as a column for you to filter on |
>
> The measure tables keep every row. To see an untrustworthy experiment's numbers, query the
> table itself, joined to `experiments`:
>
> ```sql
> SELECT g.strain_condition, g.date, g.split, g.scope, g.channel, g.model_metric, g.IC50
> FROM growth_model_fits g JOIN experiments e USING (experiment_id)
> WHERE e.dq_trustworthy IS FALSE
> ```
>
> The same join works on `interaction_model_fits`, `interaction_model_emission` and `growth_data`.
> A database built by an older FriendChip version has no `n_untrustworthy` and averages such an
> experiment in: rebuild it.

> **`v_emission_across_dates` averages only what is usable.** `interaction_model`'s joint
> across-level fit reports a donor-emission scale `E` per level, and it reports *why* that number
> is or is not a measurement — the fit may be refused outright, or flagged
> `emission_confounded_by_amplitude` when a rival model in which the *receiver's* ceiling varies
> explains the data equally well. The view therefore takes its mean (and SD) over usable rows
> only and exposes `n_rows` beside `n_usable`, because averaging a refused `E` into a
> cross-experiment number is exactly how a confounded quantity becomes a published one. A row is
> usable when `joint_status = 'ok'`, it is not flagged `emission_confounded_by_amplitude` (a
> blank value counts as flagged), it is not the reference level (`is_reference`: its `E = 1` is
> fixed, not measured, so the reference is counted in `n_rows` but never usable), and
> `emission_scale_pinned` is not set. Two columns cover every row of a trusted experiment, not
> only the usable ones: `n_dates` counts each date with any row (unlike `v_ic50_across_dates` and
> `v_screening_length_across_dates`, whose `n_dates` counts only the dates their mean covers), and
> `delta_r_squared_mean` averages every row's `delta_r_squared`. On an experiment where
> every row is refused, `n_usable` reads 0 and `emission_scale_mean` is `NULL` — that is the
> correct answer for that experiment, not an empty view. Always read `n_usable` before the mean.
> It also groups **by `split`**, as every `v_*_across_dates` view does, because splits are
> sequential media switches and pooling them averages one number across different media (and a
> dose label is meaningless outside the split the drug is in). `v_ic50_across_dates` and
> `v_screening_length_across_dates` each carry a `split` column and one row per split, so a saved
> query written against an older version's shape gains a column and returns more rows. For an
> **unsplit** experiment `split` is `NULL` and groups as a single bucket.

> **Every view carries the split.**
> `v_depth_gradient` selects `split`, and `v_unified_growth_data` carries `split_label` and
> `split_descriptor` — the same columns `aggregate`'s CSV has, which is what that view claims to be
> compatible with. `growth_analysis` writes ONE canonical `growth_data.csv` holding every split, so
> without them both views would expose repeated identical `(position, channel)` keys with no way to
> pick the relevant sequential medium. An unsplit experiment gets `NULL` there. A saved query from an
> older version gains columns; none change meaning.

> **A summary view never averages a result its producer refused, and never averages two different
> measurements.** Three rules, one principle — a status record is only as good as the verdict
> attached to it:
>
> - **`v_ic50_across_dates` groups by `model_metric`.** `growth_model` fits both trajectories
>   (`positive_only` and `all_windows`); pooling them reported IC50 4 and 12 as one `ic50_mean = 8`,
>   a number neither produced. A pre-tag file groups under the explicit label `unknown`. The
>   biomass-weighted second fit is two more tags, `positive_only_biomass_weighted` and
>   `all_windows_biomass_weighted`, so it too stays apart. It also groups by `axis_factor` and
>   `level`: an experiment grouped by another factor than the dose (a medium beside the drug) is
>   fitted once per level of it, and those fits are never averaged across levels (both NULL on a
>   fit across the whole experiment; `level` is text).
> - **…and honours the fit's `status`.** A refused fit keeps finite numbers as *diagnostics*
>   (see [[Analysis Growth Model]] → *Why a refused channel sits in its own panel*) and an
>   `unconstrained` one has an IC50 interval spanning zero. Neither is a potency, so neither enters
>   `ic50_mean` / `mic_model_mean` / `n_dates`. Both are **counted**: the view carries `n_fits`,
>   `n_usable`, `n_unconstrained` and `n_refused` beside the mean. Read them first — a refused fit is a
>   verdict that the monotone model does not describe the channel's points, not a failed run.
> - **`v_screening_length_across_dates` honours `identifiable`.** `interaction_model` deliberately
>   exports a finite `screening_length_um` beside `identifiable = 0` for a rejected fit, and its
>   grid fallback exports one with `converged = 0` as well. The mean covers identifiable rows
>   only, with `n_rows` / `n_identifiable` / `n_refused` / `n_unknown` beside it. A legacy file that
>   carries no flag at all counts as **unknown**, not refused — it made no verdict — so a pre-flag
>   database still reports its mean, and says how many rows were unjudged.
>
> Every raw row stays in its measure table. The rules decide only which of them a *summary* averages.

> **`v_growth_by_factor.level` is the FACTOR's level.** A projection exposing two `level` columns —
> the growth table's (the bound grouping axis) and the long table's — would keep only the first in
> DuckDB, so a row filtered `WHERE factor = 'Cm'` would report the *medium* as its level while
> `level_numeric` came from the dose, and the view's advertised `GROUP BY factor, level` would group
> every non-grouping factor by the wrong values. The grouping axis is under **`group_by_level`**;
> `WHERE is_group_by` is unaffected.

> **A configured split that has not been analysed yet is still attributable.** The ingest reads the
> split vocabulary from the per-split `growth_data_<split>.csv` markers *reconciled with* the
> config's `splits.split_ranges`, rather than consulting the config only when no marker exists at
> all. With `baseline` and `starved` configured but only `growth_data_baseline.csv` written, a valid
> `depth_analysis/starved/` output keeps its split rather than landing with `split = NULL` — the
> bucket a genuinely unsplit experiment uses. A mixed-vintage or partly-analysed tree keeps its
> medium identity.

> **Only the declared splits are read.** While the experiment's `splits.split_ranges` declares
> splits, a measure file is read only from a declared split's folder (or a folder that analysis'
> own `selected_splits` names: `growth_time_analysis`'s for `time_analysis/`, `growth_analysis`'s
> for `depth_analysis/`, `significance/` and `growth_model/` (which take their splits from the
> growth table), `growth_radius_analysis`'s for `radius_analysis/`). The flat files an
> unsplit run left at an analysis directory's root before splits were declared, and the folder of
> a split the config no longer declares (a renamed one), are an earlier run's: they are not rows,
> even when a `selected_splits` names `Root (no splits)`, since every stage refuses that
> selection once splits are declared.
> Read, they landed beside the declared splits, the flat ones with an empty `split`. The build
> names them in a warning and in `experiments.stale_split_outputs`;
> delete them. Each scope's `growth_data.csv` (its `split_label` column) and `partner_effect`
> (its `split` column, at the `radius_analysis/` root) hold every split in their body: they are
> read, less the rows of a split neither the config declares nor that analysis' `selected_splits`
> (`growth_analysis`'s, `growth_radius_analysis`'s) names, which are named the same way (re-run
> `growth_analysis` or `growth_radius_analysis` to rewrite the table, which holds the other splits too); a row
> with no split stays. A split entry with no valid `range` is no split, as no stage reads one.
> An experiment declaring no split keeps its flat files and every row. The aggregate's table
> and time course read by the same rule.

> **Mixed-vintage files inside one experiment are normalised individually.** The legacy-name
> rewrites (`lambda_microns` → `screening_length_um`, an axis column → `level`) ask "does the
> canonical column already exist?"; asked of the whole concatenated family, one current file would
> suppress the rewrite for every legacy sibling beside it, and a `lambda_microns = 12` plainly
> present on disk would arrive as `NULL`. So each source file is normalised before the union.

> **No view names a factor.** `v_screening_length_across_dates`, `v_emission_across_dates`,
> `v_depth_gradient` and `v_unified_growth_data` group on `level` (above), never on `cm` directly.
> On an experiment whose axis is not the default `Cm` dose, selecting `cm` is not a missing column —
> DuckDB raises a binder error and the view is **absent**: measured on a `Species`-axis experiment,
> a database selecting it built **1 view of 7**. On `level` they build and stratify on whatever the
> experiment actually varied. Two things deliberately stay: `cm` is still the reserved *numeric
> dose* and is still selected — and grouped on — wherever it exists; and
> `v_unified_growth_data.chloramphenicol_concentration` keeps its meaning, <!-- wiki-term-exempt: real column name -->
> reading NULL on an experiment with no drug rather than being repointed at a medium name. Filing a
> medium as a dose is the documented categorical-axis bug class, and the compatibility view's whole
> purpose is that its columns mean what the CSV's did.

#### Where each table is read from

Every table below except `factors` is read under each scope directory the experiment has,
`Growth_rates_analysis/<scope>/`, and only there. Besides its file's own columns, every row of
every table below except `factors` carries `experiment_id`, `date`, `strain_condition`, `scope`
and `level`, and every one except `growth_data` and `factors` also carries **`source_file`**, the
path of the file the row was read from. Where two files of one table differ only in their path,
the tag column is the only way to tell their rows apart.

| Table | File read (under `<scope>/`) | Tag column added from the path |
|---|---|---|
| `growth_data` | `growth_data.csv` | — |
| `factors` | `Growth_rates_analysis/factors.csv` (not scoped) | — |
| `depth_correlations` | `depth_analysis/**/depth_correlations*.csv` | — |
| `depth_profiles` | `depth_analysis/**/depth_profiles*.csv` | — |
| `radius_interaction_index` | `radius_analysis/**/interaction_index*.parquet` | — |
| `radius_correlations` | `radius_analysis/**/*_correlations*.csv` | — |
| `partner_fraction_bins` | `radius_analysis/**/distance/*/*partner_fraction_bins*.csv` | `distance_condition`: the `distance/<condition>/` directory's name |
| `partner_effect` | `radius_analysis/**/partner_effect_*um*.csv` | — (`split` from the file's own column) |
| `interaction_model_fits` | `interaction_model/**/interaction_model_summary*.csv` | — |
| `interaction_model_emission` | `interaction_model/**/interaction_model_emission_scaling*.csv` | — |
| `significance_summary` | `significance/**/*significance_summary*.csv` | `metric` |
| `lineage_selection` | `lineage_selection/**/lineage_selection_summary*.csv` | — |
| `single_cell_summary` | `single_cell/**/singlecell_*_summary*.csv` | `view`: the `<view>` of `singlecell_<view>_summary` |
| `single_cell_size_time` | `single_cell/**/singlecell_size_over_time_positions*.csv` | — |
| `growth_time` | `time_analysis/**/all_positions_*.csv` | `cell_group`, `channel`, `metric` (see above) |
| `growth_model_fits` | `growth_model/**/*greulich_model_results*.csv` | `model_metric` |

### Provenance & dedup

The same experiment reached by two logical paths (an SMB mount, a symlink) is **deduplicated on the
physical path**, so re-ingesting it does not double-count a replicate (which would inflate `n_dates`
and bias every cross-date statistic). Two roots with the same data but different analysis parameters
get **different `experiment_id`s** (`params_sha256`), so a query never pools incompatible
parameterisations.

### One database for the whole corpus

The **root** of your studies directory (`<studies-root>`, e.g. `<share>/Studies`) can itself be a
study whose registry is the union of every per-pair study's include globs — every experiment,
strain condition and microscope — so one database holds everything, and `study_explore.py` beside
it opens the whole corpus:

```bash
pixi run -e bioio friendchip growth-database --study <share>/Studies
pixi run -e bioio friendchip study status    <share>/Studies
```

A root-level registry does not interfere with `study sync`, which writes
`<root>/<pair>/friendchip_study.json` and only ever *adds* include globs to the root's own registry.

It is **database-only by design**. `friendchip aggregate` refuses a corpus-wide CSV, and that
refusal is correct: these experiments need not share one grouping factor (for example a dose on
some, a medium on others, a species on the rest), and putting three treatments on one axis is the silent-pooling defect
the refusal exists to stop. The database answers the same question properly — its long `factors`
table was built for a mixed corpus, so one `GROUP BY factor, level` spans all of it:

```sql
SELECT factor, level, count(DISTINCT experiment_id) AS experiments
FROM factors GROUP BY 1, 2 ORDER BY 1, 2;
```

### The notebook that reads it

Every build installs **`study_explore.py`** beside the database. It is the warehouse's reader:
`unified_explore.py` reads `unified_growth_data.csv`, which is growth rates only, so without it
most of the tables here would be reachable only by hand-written SQL.

It opens `growth_database.duckdb` in its own directory. For a database with another name, type its
path into the sidebar's *Study root (or a .duckdb path)* field; the path must end in `.duckdb`, as
anything else is taken as a directory to look for `growth_database.duckdb` in. Each build
overwrites this copy (see *What a rebuild replaces*), so edit a copy under another name.

```bash
marimo edit --sandbox study_explore.py     # from the study root — editor
marimo run  --sandbox study_explore.py     # app view: controls and panels only
```

It shares its layout with the other two explorers — see [[Command explore]] → *The three
explorers* for the table of who installs what, what each reads, and the sidebar contract.

The shared controls dock in a **sidebar** beside the panels and each panel is a **tab**, so a
dropdown change redraws the open tab in place with nothing to scroll to; the open tab survives
the redraw. The selection cascades top-down: **Experiment groups** (`Prototroph + Auxotroph`,
`Auxotroph + Auxotroph`, … — the `experiment_group` column above) → configurations (every pair
in the chosen groups, by default) → replicates; the split and cell-type controls offer only what
the chosen configurations actually hold, so a group whose experiments have no `starveddrug` split is
not drawn as nothing. *Separate traces by* takes `configuration`, `group`, `replicate` or
`nothing` (pool them into one trace). **Cells
within** (whole chamber, or a variant × interface scope, from `growth_data`'s scope rows) is a
sidebar control too: the Growth panel is drawn over it and the Interface panel follows its
variant, so the two cannot disagree. A
categorical axis (a Medium or Species level) is drawn as points per level; only the numeric
operations — the dose line, normalising to dose 0, the Greulich curve — need a numeric axis,
and each says so when it skips. Legends, means and boxplots are keyed on the **organism**
(`Strain A`, `Strain B`, …), read from the sample sheet through `channel_organisms`, not on the
channel — GFP can carry one prototroph in one pair and a different one in another, and the
channel mean would average them. Colours follow the sheet's cell type: one hue per role (the
prototroph, the auxotroph, and a pairing's second auxotroph apart) and one shade per organism within
it; a channel whose role the sheet does not declare takes its fluorophore's colour.
A channel the sheet does not name reads `<channel> (unknown strain)`. Every chart is live: scroll to zoom, drag to pan, double-click to
reset; click a legend entry to isolate it, shift-click to add others.

One tab per family, every one keyed on the **acquisition** (date + microscope) rather than the
date, because two instruments on one day are two replicates:

| tab | table | the question |
|---|---|---|
| Overview | `experiments` | who is in this study (grouped), and is each one trustworthy |
| Growth | `growth_data` (by `scope`) | the headline view — every replicate and the mean over them, on any axis; **Cells within** redraws it over an interface scope's cells (5 / 10 / 15 µm), and **Restrict which cell types** then says whether both cell types are taken at the interface or only the auxotroph is (prototroph over the whole chamber) |
| Growth over time | `growth_time` | the mean growth rate frame by frame: one faint trace per acquisition and the mean across acquisitions with a 95% CI, one split at a time or every split stitched on one axis in acquisition order |
| Dose–response fits | `growth_model_fits` | is the potency (the half-inhibition dose) reproducible; which channels the guard refused |
| Interface | `growth_data` (interface scope rows) | does the interface premium hold across replicates, per radius |
| Interaction model | `interaction_model_fits` | is ℓ_s a length or a fit artefact |
| Depth | `depth_correlations`, `depth_profiles` | does the depth gradient keep its sign across chambers; below it, the depth PROFILE, the shape behind that correlation — the Growth panel along depth: one trace per acquisition, the per-organism mean with SEM bars, a dash per level, with a level filter |
| Cell size | `single_cell_size_time` | cell length, area and width frame by frame: one faint trace per acquisition and the mean across acquisitions with a 95% CI |
| Interaction range | `radius_correlations` | how far a neighbour's identity still predicts growth, in any of the eight correlation flavours |
| Partner fraction | `partner_fraction_bins` | growth against partner fraction at one distance condition's radius, in fixed 0.1 bins, averaged per chamber then per acquisition; a *Min cells per bin* floor drops the sparse extreme bins |
| Canvas | `growth_data` | pin any traces onto one figure — across strain pairings, which no other view allows |
| Correlation canvas | `radius_correlations`, `depth_correlations` | the same for the correlation outputs: pin traces (configuration · organism · level) and compare their radius sweeps and depth correlations, a panel per configuration, then the two together in 3D |
| SQL | anything | everything else |

**The correlation canvas.** Like the Canvas it reads the whole database (the Who filters do not
apply) but only the sidebar's split, and it takes the Growth panel's gates (declared exclusions, the
sparse and coupled verdict, the data-quality verdict). Each point is the mean over acquisitions of
each acquisition's chamber mean, ± SEM; colour is the organism, line and marker the level.

- **Correlation against radius**: the radius sweep, in any of its correlation flavours. It is always
  the whole chamber's, because distance is defined over every cell.
- **Growth-vs-depth correlation** across levels, over the cells you choose: the interface scopes
  first (`interface_<R>um`, then `interface_both_<R>um`, then the whole chamber). Pick one at a
  time: the interface scopes are nested partner-rich subsets, so stepping from 5 to 15 µm is not a
  distance axis.
- **3D view**: x the radius, y the trace's depth correlation, z its radius-sweep correlation, one
  line per trace. Drag to rotate.

A table this study never produced renders as "not run here". A query that FAILS is listed
separately at the top — the two look identical otherwise, and conflating them is how a defect
reads as an absence.

### Query the result

```bash
pixi run -e bioio python - <<'PY'
import duckdb
con = duckdb.connect("growth_database.duckdb", read_only=True)
# IC50 reproducibility across dates (n_dates < 2 ⇒ descriptive-only)
print(con.execute("SELECT * FROM v_ic50_across_dates").fetchdf())
PY
```

#### Leaving out a chamber too sparse to be a replicate

**`partner_below_min_cells`** (BOOLEAN, beside `below_min_cells`): TRUE only where the coupled gate took the row out: the row's own count is fine but its prototroph / auxotroph partner at the same position and split is below the experiment's threshold, in a split the experiment declared a dose split (`experiments.dose_splits`, JSON). NULL where the pair was judged but the partner's count is unknown (or the table has no count). FALSE for a chamber the member DECLARED excluded (the declaration wins, as in the runners; `declared_excluded` is its flag), and FALSE otherwise, which includes *not judged* (no dose split declared, a split outside the declaration, no pair) as well as *judged and fine*; no statistic depends on the difference (the views read `IS NOT TRUE`), and `experiments.dose_splits` tells the two apart. The roles come from the member's identity rows. A level statistic filters `below_min_cells IS NOT TRUE AND partner_below_min_cells IS NOT TRUE`, as the runners do; the notebooks do, and name the partner rows apart ([[Analysis Growth Analysis]] → *A pair leaves together*). A warehouse from an older FriendChip version, without the column, is told so by `study_explore`; rebuild it. Changing `analysis.factors.dose_splits` after the build is not seen by the warehouse fingerprint (the parameter digest takes `analysis.factors.group_by` and `.dose` from that section, not `dose_splits`), so `study status` still reads the database current: rebuild. An edit to the sample sheet is seen, since the sheet is in the fingerprinted file list (*Freshness, and what it watches*).

Every `growth_data` row carries **`below_min_cells`**: `TRUE` where its
`cells_per_frame_median` is below that experiment's own `growth_analysis.min_cells_per_frame`
(`experiments.min_cells_per_frame`), `FALSE` where it is not or the experiment set `0` (gate off),
and `NULL` where the count is missing (a member analysed by an older FriendChip version). It is decided
by the same rule the runners use (`drop_sparse_channels()`), so the flag and the rows the runners
leave out cannot disagree. Rows are **kept**, never dropped: the views carry the flag
(`v_growth_by_dose`, `v_growth_by_factor` through `g.*`; `v_unified_growth_data` projects it beside
`cells_per_frame_median`), and a **level statistic** filters it:

```sql
SELECT cm, channel, avg(growth_rate_all_windows) FROM v_growth_by_dose
WHERE scope = 'whole_chamber' AND split_label = 'starveddrug' AND below_min_cells IS NOT TRUE
GROUP BY cm, channel
```

For example, on one acquisition a dose-0 channel mean was 0.135 h⁻¹ unfiltered and 0.053 filtered:
one position held 2 cells per frame. A database from an older FriendChip version lacks the column;
`study_explore.py` then gates on `cells_per_frame_median < 20` and says so.

#### Leaving out a position the experiment declared excluded

Beside it, every row carries **`declared_excluded`** and **`declared_exclusion_reason`**:
the user's own call (`growth_analysis.excluded_positions`), read from each
experiment's CURRENT config at build time — never the flag its table was analysed under — for the
whole position, both channels. The two columns are independent: a declared chamber that is also
below the count carries both flags (the runners' reports name it once, as declared). Rows are
kept; a level statistic filters both:

```sql
... WHERE below_min_cells IS NOT TRUE AND declared_excluded IS NOT TRUE
```

A declaration the build cannot read (a blank reason, an unselected position) refuses the build,
naming the experiment.

#### Grouping by whatever the experiment actually varied

`v_growth_by_dose` keys on `cm`. An experiment whose variable is a medium or a strain pairing has
`cm = 0` throughout and its real axis under a name that differs between experiments, so use
`v_growth_by_factor` instead. `WHERE is_group_by` selects each experiment's **own** bound axis
without you having to name it:

```sql
-- Growth by each experiment's own grouping axis, across a mixed database
SELECT strain_condition, date, factor, level, avg(growth_rate_all_windows) AS mean_growth, count(*) AS n
FROM v_growth_by_factor
WHERE is_group_by
GROUP BY strain_condition, date, factor, level
ORDER BY strain_condition, date, level;

-- Or pin one factor by name, across every experiment that carries it
SELECT level, avg(growth_rate_all_windows) FROM v_growth_by_factor
WHERE factor = 'Medium' GROUP BY level;

-- A numeric axis: level_numeric is NULL for categorical levels, never 0
SELECT level_numeric, avg(growth_rate_all_windows) FROM v_growth_by_factor
WHERE is_dose AND level_numeric IS NOT NULL GROUP BY level_numeric ORDER BY 1;
```
