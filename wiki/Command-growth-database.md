# Command: `growth-database`

Build one DuckDB database from the `Growth_rates_analysis/` outputs of many experiments. Questions
across dates then take a line of SQL: the dose response, the reproducibility of IC50 and MIC, the
interaction length ℓ_s, the depth gradient, and which experiments to trust. [[Command aggregate]]
pools the growth table and its time course only; the database holds every analysis.

## When to use it

Use it when several dated replicates of a study are analysed and you want to compare any of their
analysis outputs across dates.

## Do this

1. Run `growth_analysis` and the downstream analyses (`reanalyse`) on every replicate.
2. Build the database, from a study (`--study <study dir>`, [[Command study]]) or from a list of
   experiments:

   ```bash
   pixi run -e bioio friendchip growth-database \
     --roots '/studies/StrainA+StrainB/*' \
     --out /studies/StrainA+StrainB/growth_database.duckdb
   ```

3. With `--study`, check the database with `friendchip study status <study dir>`.
4. Open `study_explore.py`, which every build installs beside the database (*The notebook that reads
   it* below), or query the file in SQL (*Query the result* below).

The command spans many experiments. It is not a pipeline stage, and `reanalyse` does not run it.

## How to judge

- **Exit 0**: the database is written. The build skips a root, with a warning, when it has no
  `Growth_rates_analysis/`, holds no known output, or is the same physical directory as one already
  read.
- **Exit 1**: no root was found, no root gave any rows, two roots share one identity, the
  experiments share no directory for a default `--out`, or the build failed. The previous database
  stays as it was.
- **Two roots share one identity** when they agree on microscope, strain condition, date and
  analysis parameters. The error names both paths. Set `experiment.microscope` on one, or drop a
  copy from the roots (*What identifies an experiment* below).
- **`Views: N of M`** in the log says how many views were built. A skipped view does not apply to
  these experiments, such as a dose view where nothing has a dose. A failed view is a warning: it is
  missing from the database, and the exit code is still 0.

## Next step

Read the database in `study_explore.py` ([[Command explore]] → *The three explorers*), and keep it
current with `study status` ([[Command study]]).

## Reference

### Flags

Give one of `--roots`, `--registry` or `--study`.

| Flag | Type | What it does |
|---|---|---|
| `--roots <path…>` | paths / globs | Experiment directories or their `Growth_rates_analysis/` directories. Globs are allowed, and the flag can be repeated. The current directory is never searched by default. |
| `--registry <file>` | path | A file of roots: a JSON array, or one root per line with `#` comments. |
| `--study <dir>` | path | A study directory holding `friendchip_study.json` ([[Command study]]). Reads its include globs minus its exclusions, across every microscope. The database and `_study_manifest.json` are written there, so `study status` can say whether the database is current. |
| `--out <path.duckdb>` | path | The database file. A path with no suffix gets `.duckdb`. Default: `growth_database.duckdb` in the directory the experiments share, in a single experiment's parent directory, or in the study directory. Keep the default name for `study_explore.py`. |

`--study` also leaves out each directory that `study status` does not call a member, and names it in
the log. Such a directory starts with `_` or `.`, or holds a growth table but no
`friendchip_config.json`, `Metadata.txt` or raw `.lif`/`.nd2`. One given with `--roots` is kept.

### What a rebuild replaces

- **The whole database file.** A table or view you added is gone after the next build. Keep your own
  in a separate DuckDB file that `ATTACH`es this one read-only. The build writes `*.duckdb.tmp`
  beside `--out` and renames it when finished; a failed build removes it.
- **`study_explore.py`.** Your edits to it are lost: copy it under another name before editing. If
  it cannot be written, the build warns and still exits 0.

### What identifies an experiment

`experiment_id` is a hash of the microscope, the strain condition, the date and the analysis
parameters. The same pair imaged on one date on two microscopes is two experiments, and so is one
acquisition analysed with two sets of parameters. A query on `experiment_id` never pools either.

- An experiment staged with *Work locally* takes its identity from the origin, so both copies have
  one id.
- An experiment reached by two paths (a mount, a symlink) is read once, by its physical path.

### The `experiments` table

One row per experiment.

| Column | What it holds |
|---|---|
| `experiment_id`, `date`, `strain_condition`, `microscope` | The identity above. `microscope` is also on `v_growth_by_dose` and `v_growth_by_factor`. |
| `experiment_group` | The named group above the pair, such as `Prototroph + Auxotroph` ([[Experiment Factors]] → *Named experiment groups*). Blank when the member does not say. Also on both growth views. |
| `analysis_root`, `physical_analysis_root` | The path of the analysis as given, and with symlinks resolved. |
| `group_by_factor`, `dose_factor` | The factors the analysis grouped by and took as the dose (*Which factor is the grouping axis* below). |
| `dose_splits` | The splits declared to hold the drug, as JSON. |
| `params_sha256` | A digest of the analysis settings, part of `experiment_id`. Also covers `splits.split_ranges` and the config's `analysis.factors.group_by` and `.dose`. |
| `analysis_params_sha256` | The same digest without the settings that describe one acquisition (listed below). `study_explore.py` compares it across replicates. Not part of any id. |
| `friendchip_version`, `friendchip_commit`, `friendchip_commit_dirty` | The code that ran `growth_analysis`, from its stage reports. The commit is NULL when the reports name none or more than one; the version then comes from the config. |
| `pixel_size_um` | The experiment's pixel size. |
| `min_cells_per_frame` | The threshold behind `growth_data.below_min_cells`. |
| `excluded_positions` | The declared exclusions, as JSON: `{"Pos02": "<reason>"}`. |
| `stale_split_outputs` | What the build left out as an earlier run's split outputs, as a JSON list; `[]` when none (*Only the declared splits are read* below). |
| `figure_colours` | The colours the experiment's own figures draw its channels in, when they are not the usual ones, as JSON: `{"phase": "#6FA8DC"}`. `{}` means the usual colours. Changing one never makes a database stale. |
| `dq_trustworthy` | The `data_quality` verdict; NULL with no readable verdict. |
| `dq_verdict_json` | The whole text of `data_quality_verdict.json`, or NULL. |
| `n_positions` | The distinct positions in its `growth_data`. |
| `ingested_at` | When the database was built (UTC, ISO 8601). |
| `content_sha256` | A digest of every file the build read, with each file's path. |

`analysis_params_sha256` leaves out the split timeline, the declared exclusions, the factor binding,
`pixel_size_um`, `lineage_selection.analysis_end_frame` and `expt_config`.

### The identity and factor tables

- **`channel_organisms`**: one row per experiment and channel. It holds the strain the sample sheet
  declares (`organism`), its `role`, its `culture` word, its `cell_type` label and its `colour`. The
  source is `cell_identity.json`, or the sample sheet without one. There is no row for a channel
  whose identity differs between positions, nor for an experiment with no sheet.
- **`cell_identity`**: the same per position, for a plate that mixes orientations
  (`identity_strain`, `identity_culture`, `identity_role`, `identity_label`, `identity_colour`).
- **`factors`**: one row per `experiment_id`, `position`, `factor` and `level`, with `is_group_by`
  and `is_dose`. Use it across experiments whose factors have different names. Levels are text: cast
  with `TRY_CAST(level AS DOUBLE)`. A level written `NA`, `None` or `TRUE` stays that text, and only
  a blank cell is missing.

### The measure tables

There is one table per analysis output, with all the columns of its file. An output no experiment
has gives no rows. Every row also carries `experiment_id`, `date`, `strain_condition` and these:

| Column | What it holds | How to use it |
|---|---|---|
| `scope` | `whole_chamber`, `interface_<R>um` (the auxotroph within R µm of the prototroph, beside the prototroph over the whole chamber) or `interface_both_<R>um` (both strains within R µm of the partner). | Always filter or group by it. |
| `split` | The split, as the lower-case name the analyses write (`starveddrug`), or NULL on an unsplit experiment. In `growth_data` the column is `split_label`. | Always filter or group by it: splits are different media. |
| `level` | The level of the factor the experiment is grouped by, as text; NULL when ungrouped. | The one level column that means the same in every experiment. |
| `source_file` | The file the row came from. Not in `growth_data`. | Tells apart rows of files that differ only in their path. |

Interface rows also carry `interface_kept_share`, the share of cell-frames the cut kept.

#### Where each table is read from

Files are read under `Growth_rates_analysis/<scope>/`, for `whole_chamber` and each scope
`growth_scopes.json` records. `factors` is read from `Growth_rates_analysis/` itself.

| Table | File read | Column added from the path |
|---|---|---|
| `growth_data` | `growth_data.csv` | — |
| `factors` | `factors.csv` (not scoped) | — |
| `depth_correlations` | `depth_analysis/**/depth_correlations*.csv` | — |
| `depth_profiles` | `depth_analysis/**/depth_profiles*.csv` | — |
| `radius_interaction_index` | `radius_analysis/**/interaction_index*.parquet` | — |
| `radius_correlations` | `radius_analysis/**/*_correlations*.csv` | — |
| `partner_fraction_bins` | `radius_analysis/**/distance/*/*partner_fraction_bins*.csv` | `distance_condition`: the `distance/<condition>/` directory's name |
| `partner_effect` | `radius_analysis/**/partner_effect_*um*.csv` | — (`split` from the file's own column) |
| `interaction_model_fits` | `interaction_model/**/interaction_model_summary*.csv` | — |
| `interaction_model_emission` | `interaction_model/**/interaction_model_emission_scaling*.csv` | — |
| `significance_summary` | `significance/**/*significance_summary*.csv` | `metric` |
| `growth_distribution_chambers` | `significance/**/percell_growth_violins_chambers*.csv` | `cell_group` (`split` and `scope` from the file's own columns) |
| `growth_distribution_bins` | `significance/**/percell_growth_violins_bins*.csv` | `cell_group` (`split` and `scope` from the file's own columns) |
| `lineage_selection` | `lineage_selection/**/lineage_selection_summary*.csv` | — |
| `single_cell_summary` | `single_cell/**/singlecell_*_summary*.csv` | `view`: the `<view>` of `singlecell_<view>_summary` |
| `single_cell_size_time` | `single_cell/**/singlecell_size_over_time_positions*.csv` | — |
| `growth_time` | `time_analysis/**/all_positions_*.csv` | `cell_group`, `channel`, `metric` |
| `growth_model_fits` | `growth_model/**/*greulich_model_results*.csv` | `model_metric` |

`cell_group` is the channel, or `<channel>-<cell type>` on a plate that mixes orientations.

#### Notes on single tables

- **`interaction_model_fits`** has one independent fit per channel and level. The rows of
  **`interaction_model_emission`** share one joint fit's `ℓ_s`, `A` and `K_m`. Do not merge the two.
- **`lineage_selection`** carries `division_metrics_status` (`ok`, `refused`, `unassessed` or
  `unvalidated`) and `division_status_reason`. A `refused` level has blank selection statistics:
  filter on the status before comparing levels.
- **`single_cell_size_time`** is cell length, area and width per channel, position and frame. Pool
  acquisitions on `hours_since_split_start` or `hours_since_switch`.
- **`growth_time`** is the mean growth rate per position and frame, where `metric` is `growth_rate`,
  `growth_rate_all_windows` or `growth_rate_cell_number_all_windows`. `hours` counts from the first
  frame of the imaging session. `time_source` is `acquisition` (from `Tiff/_frame_times.json`), or
  `constant` (frame × `growth_analysis.time_between_images_min`) where not every frame is timed.
- **`partner_effect`** is the growth slope on partner amount, adjusted for density and depth, per
  split, channel, level and distance ([[Analysis Growth Analysis]]). `se_method` names how its
  interval was computed.
- **`growth_distribution_chambers`** and **`growth_distribution_bins`** are the tables behind
  `growth_significance`'s violins ([[Analysis Growth Significance]] → *The violins across scopes*).
  The first has one row per chamber: `n_windows`, `median`, `mean`, and `drawn`, false with too few
  windows for a violin. The second counts windows at each `growth_rate`. Average the chambers'
  shares, never their counts, or a full chamber outweighs a sparse one. Their interface rows are
  `interface_both_<R>um`, and a chamber left out of a selection has no row there.
- **`radius_interaction_index`** leaves out the metrics of retired radius analyses
  (`friendchip.runners.growth_database.RETIRED_INDEX_METRICS`, and any metric starting with one of
  `RETIRED_INDEX_METRIC_PREFIXES`).

### Views

| View | What it answers | Untrustworthy experiments |
|---|---|---|
| `v_growth_by_dose` | Growth by dose (`cm`). | Left out |
| `v_growth_by_factor` | Growth by any factor: one row per growth row and factor. | Left out |
| `v_unified_growth_data` | The growth rates, cells per frame, flags, split, scope and level of `aggregate`'s `unified_growth_data.csv` (what it lacks: *The growth views* below). | Left out |
| `v_ic50_across_dates` | Mean IC50, MIC and half-inhibition dose across dates. | Left out of every number, counted in `n_untrustworthy` |
| `v_screening_length_across_dates` | Mean fitted ℓ_s across dates. | Left out of every number, counted in `n_untrustworthy` |
| `v_emission_across_dates` | Mean donor emission per level across dates, from the joint fit. | Left out of every number, counted in `n_untrustworthy` |
| `v_depth_gradient` | The correlation of growth with depth, across positions and dates. | **Kept**: filter on its `dq_trustworthy` |

An experiment is untrustworthy when `experiments.dq_trustworthy` is FALSE. One with no verdict stays
in. The measure tables keep every row, so an untrustworthy experiment's numbers are still there:

```sql
SELECT g.strain_condition, g.date, g.split, g.scope, g.channel, g.model_metric, g.IC50
FROM growth_model_fits g JOIN experiments e USING (experiment_id)
WHERE e.dq_trustworthy IS FALSE
```

Every view carries the split and the scope, and the three `v_*_across_dates` views group by both.
Every view has `level`. All but `v_growth_by_dose` and `v_ic50_across_dates` add `level_numeric`, which
is NULL for a level that is not a number.

#### The views across dates

These three pool dates by **cell type**, not channel, so a date imaged with the fluorophores swapped
still counts for the same strain. `cell_type` comes from `channel_organisms`. A fluorescence channel
with no declared role reads `<channel> (role not declared)`, and a label-free one keeps its name.

**`n_dates` counts acquisitions**: one date on one microscope. Two microscopes on one day are two, as in
[[Command growth-significance-multi]] → *What counts as one replicate*. With no microscope recorded, the
date alone counts. The means and SDs are over the same acquisitions: one that is in the database under
two sets of analysis parameters is averaged to one value first, and counts once.

Their means leave out every result the analysis refused, and count it beside the mean. **Read the
counts before the mean**:

| View | The mean covers | Counts beside it |
|---|---|---|
| `v_ic50_across_dates` | Fits that are neither refused nor `unconstrained`. A refused fit means the dose model does not describe the points; it is not a failed run ([[Analysis Growth Model]]). | `n_dates`, `n_fits`, `n_usable`, `n_unconstrained`, `n_refused` |
| `v_screening_length_across_dates` | Rows marked `identifiable`, and rows from a file with no such mark. | `n_dates`, `n_rows`, `n_identifiable`, `n_refused`, `n_unknown` (no mark) |
| `v_emission_across_dates` | Rows with `joint_status = 'ok'` that are not flagged `emission_confounded_by_amplitude` (blank counts as flagged), not the reference level, and not `emission_scale_pinned`. | `n_rows`, `n_usable`, `n_dates` |

- **`v_ic50_across_dates`** also groups by `model_metric`, `axis_factor` and `level`, so fits of
  different growth rates or of different media are never averaged. `model_metric` is `positive_only`,
  `all_windows`, or either with `_biomass_weighted`. The other two are NULL for a fit over the whole
  experiment.
- `n_half_inhibition_dose_extrapolated` counts the averaged fits whose half-inhibition dose lies past
  the top dose. `n_half_inhibition_dose_unflagged` counts those from a table without that flag:
  compare them with the top dose yourself.
- **`v_emission_across_dates`**: `n_dates` and `delta_r_squared_mean` cover every row, not only the
  usable ones. The reference level is in `n_rows` but never usable, because its emission is fixed at
  1. When every row is refused, `n_usable` is 0 and `emission_scale_mean` is NULL.

#### The growth views

- **`v_growth_by_factor`**: `level` is the level of the row's `factor`. The level the experiment is
  grouped by is in `group_by_level`.
- **`v_unified_growth_data`** also carries `dq_trustworthy`, `split_label`, `split_descriptor`, the
  two `growth_rate_biomass_weighted_*` columns and the cell-number columns
  (`growth_rate_cell_number_all_windows`, `growth_rate_biomass_weighted_whole_channel`,
  `mean_cell_area_log_slope`).
- It carries the shared-disturbance columns too ([[Analysis Growth Analysis]] → *Windows that hold a
  shared disturbance*): `shared_disturbance_window_share`, `growth_rate_without_shared_disturbance`
  and `growth_rate_all_windows_without_shared_disturbance`.
- Its `chloramphenicol_concentration` is NULL in an experiment with no drug. <!-- wiki-term-exempt: real column name -->

`v_unified_growth_data` lacks these columns of `unified_growth_data.csv`. Join `experiments` on
`experiment_id`, and `cell_identity` on `experiment_id`, `position` and `channel`:

| Column the view lacks | Where the database holds it |
|---|---|
| `microscope`, `experiment_group`, `dose_factor`, `figure_colours` | `experiments` |
| `axis_factor` | `experiments.group_by_factor` |
| `dose_split` | `experiments.dose_splits`, the list of such splits |
| `identity_strain`, `identity_culture`, `identity_role`, `identity_label`, `identity_colour` | `cell_identity` |
| `dose` | `growth_data.cm` |
| `n_tracks`, `present_first_frame`, `present_last_frame`, `present_n_frames`, `interface_kept_share`, `mean_cell_area_um2_start`, `mean_cell_area_um2_end`, `per_track_positive`, `per_track_signed`, `weighted_per_track_positive`, `weighted_per_track_signed`, `position_label` | `growth_data` |
| `source_file`, `expt_config` | Not in the database |

The CSV also repeats `level` under the grouping factor's own name.

### Which factor is the grouping axis

`experiments.group_by_factor` and `dose_factor` hold the factors the analysis used, read from the
`factors.json` it wrote. A later edit of the config does not change them. The config is read only for
a role `factors.json` does not mention. A role the analysis deliberately left unbound stays empty.

The columns hold factor names, never the settings `auto` or `none`. `is_group_by` and `is_dose` in
`factors` compare with them.

### Only the declared splits are read

Once `splits.split_ranges` declares splits, the build reads the outputs of those splits, and of any
split named in the `selected_splits` of the analysis the output comes from:

| Output | Whose `selected_splits` |
|---|---|
| `time_analysis/` | `growth_time_analysis` |
| `depth_analysis/`, `significance/`, `growth_model/`, `growth_data.csv` | `growth_analysis` |
| `radius_analysis/`, `partner_effect` | `growth_radius_analysis` |

Everything else is an earlier run's and is left out: files from before splits were declared, the
folder of a renamed split, and the rows of such a split in `growth_data.csv` or `partner_effect`.

- The build names what it left out in a warning and in `experiments.stale_split_outputs`. Delete the
  files; for rows, re-run `growth_analysis` or `growth_radius_analysis`.
- A row with no split is kept. An experiment that declares no split keeps every file and row.
- A split entry with no valid `range` is not a split.
- A declared split not yet in the growth table still names the rows of its other outputs.

[[Command aggregate]] reads its table and time course by the same rule.

### Members re-tracked since their analysis

- An experiment re-tracked since its growth tables were written is left out whole. The warning names
  it and the cure: `<experiment> left out: growth_data.csv is older than k lineage table(s) it was
  pooled from, rebuilt since (…): re-run growth_analysis there.`
- If only `growth_time_analysis` is older, the experiment loses its `growth_time` rows alone, and
  each such folder is named as *not ingested*.
- A copy without its `Tracking/` tree cannot be checked and is read.

### What makes a database stale

`study status` compares the files and settings the build read with those there now:

- every table above, each `growth_data_<split>.csv`, `growth_scopes.json`, `factors.csv`,
  `factors.json` and `cell_identity.json`;
- the sample sheet, `Tiff/_frame_times.json`, `cm_concentrations.csv` (the older source of doses) and
  `whole_chamber/data_quality/data_quality_verdict.json`;
- the analysis settings (`params_sha256`), and `analysis.factors.dose_splits`, whose edit reads
  `STALE` with `ingest settings changed`.

Rebuild a stale database with `--study`. No stage needs re-running for that.

### One database for every study

The directory above your studies (`<studies-root>`) can itself be a study. Its registry is then the
union of every study's include globs, and one database holds every experiment:

```bash
pixi run -e bioio friendchip growth-database --study <studies-root>
pixi run -e bioio friendchip study status    <studies-root>
```

`study sync` writes `<studies-root>/<pair>/friendchip_study.json` and only adds include globs to the
root's own registry.

`friendchip aggregate` refuses such a root when its experiments vary different factors, because one
table cannot hold a dose and a medium on one axis. The database can: group by the factor and its
level.

```sql
SELECT factor, level, count(DISTINCT experiment_id) AS experiments
FROM factors GROUP BY 1, 2 ORDER BY 1, 2;
```

### The notebook that reads it

Run `study_explore.py` from the directory of the database:

```bash
marimo edit --sandbox study_explore.py     # editor
marimo run  --sandbox study_explore.py     # app view: controls and panels only
```

It opens `growth_database.duckdb` in its own directory. For another file, type its path, ending in
`.duckdb`, into the sidebar's *Study root (or a .duckdb path)* field. [[Command explore]] → *The three
explorers* describes the layout it shares with the other two notebooks.

**The sidebar** chooses what every tab draws:

- **Who**: experiment groups, then configurations (strain pairs), then replicates. Each list offers
  what the one above it holds.
- **Cells within**: the whole chamber or an interface scope. The Growth and Interface tabs follow it.
- **Separate traces by**: `configuration`, `group`, `replicate`, or `nothing` to pool them.

Traces are named by organism, from the sample sheet. A channel the sheet does not name reads
`<channel> (unknown strain)`. Each role has one hue and each organism a shade of it; a channel with no
declared role takes its fluorophore's colour. A categorical axis is drawn as points, and the dose
operations (a dose line, normalising to dose 0, the dose-response curve) say when they do not apply.

Every chart zooms with the scroll wheel and pans by dragging; a double-click resets it. Click a legend
entry to isolate it, and shift-click to add others.

A replicate is one **acquisition** (date and microscope): two microscopes on one day are two.

| Tab | Table | What it answers |
|---|---|---|
| Overview | `experiments` | Who is in this study, and is each one trustworthy? |
| Growth | `growth_data` | Every replicate's growth and their mean, on any axis. At the interface, **Restrict which cell types** takes both cell types there, or only the auxotroph. |
| Growth over time | `growth_time` | Mean growth frame by frame: a faint trace per acquisition, and their mean with a 95% CI. One split, or all in acquisition order. |
| Growth spread | `growth_distribution_chambers`, `growth_distribution_bins` | How growth is spread over a chamber's cells, beside each interface distance. |
| Dose–response fits | `growth_model_fits` | Is the half-inhibition dose reproducible, and which fits were refused? |
| Interface | `growth_data` (interface rows) | Does the difference at the interface hold across replicates, per radius? |
| Interaction model | `interaction_model_fits` | Is ℓ_s a length or a fit artefact? |
| Depth | `depth_correlations`, `depth_profiles` | Does the depth gradient keep its sign across chambers, and what shape does it have? |
| Cell size | `single_cell_size_time` | Cell length, area and width frame by frame, with a 95% CI across acquisitions. |
| Interaction range | `radius_correlations` | How far away does a neighbour's identity still predict growth? |
| Partner fraction | `partner_fraction_bins` | Growth against partner fraction at one radius, in bins of 0.1. *Min cells per bin* drops sparse bins. |
| Canvas | `growth_data` | Any traces on one figure, across strain pairs. |
| Correlation canvas | `radius_correlations`, `depth_correlations` | The same for the radius and depth correlations. |
| SQL | any | Everything else. |

A table the study does not have reads "not run here". A query that fails is listed at the top.

**The correlation canvas** reads the whole database, whatever **Who** says, in the sidebar's split. It
applies the Growth tab's filters: declared exclusions, sparse and coupled chambers, and the
data-quality verdict. A point is the mean over acquisitions of each acquisition's chamber mean, ± SEM.

- **Correlation against radius** always covers the whole chamber.
- **Growth-vs-depth correlation** covers the cells you choose. Look at one interface scope at a time:
  the scopes are nested, so going from 5 to 15 µm is not a distance axis.
- **3D view**: radius, depth correlation and radius correlation, one line per trace.

### Query the result

```bash
pixi run -e bioio python - <<'PY'
import duckdb
con = duckdb.connect("growth_database.duckdb", read_only=True)
# n_dates counts acquisitions (one date on one microscope); below 2 is descriptive only
print(con.execute("SELECT * FROM v_ic50_across_dates").fetchdf())
PY
```

#### Leaving out chambers and positions

The database keeps every `growth_data` row and flags those the analyses leave out of a level
statistic:

| Flag | TRUE when | NULL when |
|---|---|---|
| `below_min_cells` | The channel holds fewer cells per frame than the experiment's `growth_analysis.min_cells_per_frame`. A threshold of 0 turns the flag off. | The count is missing |
| `partner_below_min_cells` | Its own count is enough but its prototroph or auxotroph partner's is not, in a declared dose split ([[Analysis Growth Analysis]] → *A pair leaves together*). | The partner's count is unknown |
| `declared_excluded` | The config excludes the position (`growth_analysis.excluded_positions`), with the reason in `declared_exclusion_reason`. | — |

Filter all three for a mean per level:

```sql
SELECT cm, channel, avg(growth_rate_all_windows) FROM v_growth_by_dose
WHERE scope = 'whole_chamber' AND split_label = 'starveddrug'
  AND below_min_cells IS NOT TRUE
  AND partner_below_min_cells IS NOT TRUE
  AND declared_excluded IS NOT TRUE
GROUP BY cm, channel
```

- The exclusions come from each experiment's config as it is at build time, not as it was analysed. A
  declaration the build cannot read (a blank reason, an unselected position) stops the build and names
  the experiment.
- `partner_below_min_cells` is FALSE both where the pair was judged fine and where it was not judged:
  no dose split declared, another split, no pair, or a declared exclusion. `experiments.dose_splits`
  tells which splits were judged.

#### Grouping by what each experiment varied

`v_growth_by_dose` groups by `cm`, which is 0 throughout an experiment that varies a medium or a
strain. Use `v_growth_by_factor` there: `WHERE is_group_by` picks each experiment's own factor.

```sql
-- Growth by each experiment's own grouping axis
SELECT strain_condition, date, factor, level, avg(growth_rate_all_windows) AS mean_growth, count(*) AS n
FROM v_growth_by_factor
WHERE is_group_by
GROUP BY strain_condition, date, factor, level
ORDER BY strain_condition, date, level;

-- One factor by name, across every experiment that has it
SELECT level, avg(growth_rate_all_windows) FROM v_growth_by_factor
WHERE factor = 'Medium' GROUP BY level;

-- A numeric axis: level_numeric is NULL for a categorical level, never 0
SELECT level_numeric, avg(growth_rate_all_windows) FROM v_growth_by_factor
WHERE is_dose AND level_numeric IS NOT NULL GROUP BY level_numeric ORDER BY 1;
```

## Edge cases

**A database built by an older FriendChip version: rebuild it.** It may hold different
`experiment_id`s, a retired `radius_mark_correlation` table or too few rows on a split experiment. It
may also lack:

- the `scope` column, the strain names (organisms read `<channel> (unknown strain)`) or the
  `significance_summary` table;
- `below_min_cells` (`study_explore.py` then uses `cells_per_frame_median < 20` and says so),
  `partner_below_min_cells` or `analysis_params_sha256`;
- `n_untrustworthy`, in which case its views average untrustworthy experiments in;
- the count by acquisition: `n_dates` then counts two microscopes on one day as one.

A manifest from before `dose_splits` was watched reads `ingest settings changed` once, until the
rebuild.

**An experiment analysed by an older FriendChip version** is read as far as it can be:

| What it lacks | What you see | Cure |
|---|---|---|
| A factor table | No rows in `factors` | Re-analyse it |
| Scope directories | No measure rows; its `experiments` and `factors` rows if `factors.csv` is readable, else it is skipped | Re-analyse it |
| A `data_quality` verdict under `whole_chamber/` | `dq_trustworthy` is NULL, so the views keep it | Re-run `data_quality` |
| `se_method` in `partner_effect` | An interval that is too narrow | Re-run `growth_radius_analysis` |
| The division verdict in `lineage_selection` | NULL status columns | Re-run `lineage_selection` |
| The cell count, biomass, cell-number or disturbance columns | NULL in those columns | Re-run `growth_analysis` |
| The metric at the end of a `growth_model` file name | `model_metric` is NULL, unless the directory names it; `v_ic50_across_dates` shows `unknown` | Re-run `growth_model` |
| A record of when its tables were pooled | It is read without the re-tracking check | Re-run `growth_analysis` |
