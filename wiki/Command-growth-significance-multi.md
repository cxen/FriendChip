# Command: `growth-significance-multi`

> Task-first guide: [[Guide Compare Doses and Replicates]].

Two-way ANOVA with **biological replicates** — the cross-experiment statistics command. Where the
per-experiment `growth_significance` stage does a one-way ANOVA on one dated run,
`growth-significance-multi` pools multiple dated acquisitions and asks whether the **grouping
level** significantly affects growth once **between-acquisition** variation is charged to a block
term, crediting *replicate* as the unit of replication.

The two factors are **level and replicate**, the model is additive
(`response ~ C(level_label) + C(biological_replicate)`), and it is fitted **once per cell type**.
There is no strain term and no interaction term; comparing the strains means reading the two
cell types' tables side by side. See [[Analysis Two-Way ANOVA]].

## When to use it

- You have **several dated experiments** of the same study (replicates) and want a proper
  replicate-aware test rather than treating every position as independent.
- You need the two-way structure: main effect of the grouping level, with acquisition as a **block**
  so day-to-day differences do not inflate the error. (Not a dose × strain interaction — see above.)

## Do this

1. Pool the replicates into `unified_growth_data.csv` with [[Command aggregate]] (*Prerequisite*
   below).
2. Run it on the study directory:

   ```bash
   pixi run -e bioio friendchip growth-significance-multi \
       --base-dir /studies/StrainA+StrainB --expt-config ProtAux
   ```

   Runs in **`bioio`**. → interpretation: [[Analysis Two-Way ANOVA]].
3. Read the console before the tables: it names every acquisition, chamber and split the run left
   out, and why (*How to judge*).
4. Open `<scope>/growth_significance_multi/[<split>/]` beside the aggregate, one tree per scope and
   one folder per split (*Output files* below).

## How to judge

- **Exit 0** is a run: a scope or split it could not analyse is skipped with its reason, and when
  none could be, the console says *Growth significance (multi) analysed nothing, no output written:
  …* with each scope's and split's reason. **Exit 1** is a data error (acquisitions that
  share no split, mixed grouping factors, partly missing levels), which stops the run where it is found,
  or a refused table or `--output-dir` (*Flags* below).
- **Read what was left out before the numbers.** The run names the acquisitions data_quality
  distrusts (`dq_untrustworthy_excluded`), sparse chambers with their acquisition, pairs that left
  together (`coupled_excluded`), declared exclusions (`declared_excluded`), and every scope or
  split not analysed (`[<scope>] split '<split>' not analysed: …`).
- **A split held by fewer acquisitions rests on fewer replicates.** *Split schemes differ; each
  split analysed with the acquisitions that have it: …* gives each such split's count.

## Next step

- Read the tables and figures: [[Analysis Two-Way ANOVA]] → *How to interpret*.
- Fit the dose-response across the same acquisitions: [[Command growth-model]] with `--base-dir`.

## Reference

### Groups are cell types, not channels

Every statistic pools by the **cell type** each row holds (`Prototroph`, `Auxotroph`,
`Auxotroph 1` / `Auxotroph 2` by strain name), read from the identity `friendchip aggregate`
stamps on each row from the member's sample sheet — never by the fluorophore. So a member imaged
with the pair swapped (the prototroph on mCherry) is one more replicate of the prototroph, not a
replicate of the other members' mCherry auxotroph. Files name the cell type
(`raw_tukey_Prototroph_positive_only_whole_chamber.csv`, `raw_vs_<axis>_Auxotroph_1_*.png`,
`growth_rate_raw_cell_type_means*.csv`) and tables carry a `cell_type` column. A row the sheet
does not bind is grouped as `<channel> (role not declared)`, never pooled with a declared type.
An aggregate from an older FriendChip version, without the identity columns, groups by channel
(`raw_tukey_GFP_*`), labelled with the channel's own name (a preset only colours it), and says so
in the log: rebuild it with `friendchip aggregate`. On a study
where every member carries the same pairing, the numbers equal the per-channel grouping's.

### What counts as one replicate

One **acquisition** — the `date`, plus the `microscope` when the aggregate records one
(`date_microscope`). Chambers within it are media-coupled *technical* replicates and are
collapsed to one value per (cell type, replicate, level) before any test.

The same pair imaged on the same day on two instruments is **two replicates, not one** — they
are no different from replicates on separate days.

Keying the replicate on the bare date assumes a date is imaged on one instrument. Where a pair is
imaged on both, both instruments' drug-free rows would be pooled into one baseline, so **neither
instrument's own zero would normalise to 1.0** — on one such pair, baselines of 0.50 and 0.20
normalised to 1.43 and 0.57 — and the drug effect would be distorted with it. Output from an older
FriendChip version that keyed the replicate on the date should be regenerated.

The **split-scheme check** asks the same question: it is keyed on the acquisition. Each split is
analysed with the acquisitions that have it, and a split some acquisitions lack is named with its
count (`Split schemes differ; each split analysed with the acquisitions that have it: …`, and
`splits_partial` / `split_acquisitions` in the run's details): a study where one instrument ran
`baseline`+`starved` and the other ran `starved` alone is analysed with `baseline` resting on one
acquisition and `starved` on two, and says so. Grouped by the bare `date`, two instruments on one
day would merge into a single entry holding the *union* of their splits, and `baseline` would
read as held by both. Acquisitions that share **no** split (an unsplit one beside a split one, or
two with disjoint splits) are refused, naming each acquisition's splits.

#### An acquisition data_quality distrusts is left out first

`friendchip aggregate` stamps each member's `data_quality` verdict on its rows (`dq_trustworthy`:
true, false, or blank when the stage never ran). An acquisition whose verdict is **false** leaves
every test, before anything is collapsed, the rule the warehouse's views already apply; true and
blank stay, and an aggregate without the column (from an older FriendChip version) is read unfiltered.
The acquisition is named in the log, on the console and in the result (`dq_untrustworthy_excluded`,
once per scope). If every acquisition of a scope is distrusted, that scope is skipped with the reason and the
other scopes are analysed (see *Splits* below). `growth-model` on a
study applies the same rule.

#### A sparse chamber is left out second

Before chambers are collapsed, a row below 20 cells per frame (`cells_per_frame_median`, the
default of `growth_analysis.min_cells_per_frame`; an aggregate has no single experiment's config)
is excluded and named with its acquisition, e.g. `20250101/scope1/Pos02/mCherry/starveddrug (2
cells/frame)`. Otherwise a near-empty chamber carries a whole chamber's weight in its replicate's
mean and, at level 0, sets the baseline the normalised analysis divides by. An aggregate from an
older FriendChip version, without the column, makes the gate say it could not run, once per split,
in the log and under `sparse_gate_notes`.

**Partner below the gate.** The aggregate rows carry `identity_role` and `dose_split` (stamped per member by `friendchip aggregate` from its current config), so a chamber whose prototroph / auxotroph partner is below the threshold leaves both strains in the member's dose split; named in `coupled_excluded` ([[Analysis Growth Analysis]] → *A pair leaves together*). An aggregate without `dose_split` (from an older FriendChip version) applies no coupling and says so, once per split, in the log and under `sparse_gate_notes`: rebuild it.

**Sensitivity at `SENSITIVITY_MIN_CELLS` cells per frame.** `norm_summary_*.csv` keeps one row per level and gains **columns** (not rows: anything that averages a level would count a second set twice). Every row carries `min_cells_gate` (20) and `min_cells_gate_sensitivity` (`SENSITIVITY_MIN_CELLS`); each per-level `ALL` row also carries `mean_min_cells_40`, `n_min_cells_40` and the per-dose ratio test counted through the sensitivity gate, the same door, so the pairing comes with it: `ratio_test_t_min_cells_40`, `ratio_test_p_min_cells_40`, `ratio_test_p_holm_min_cells_40` (Holm over the cell type's doses tested through it, computed apart from the 20 column) and `ratio_test_n_min_cells_40`. They are blank on the reference level (level 0 is not tested) and on per-replicate rows; where nothing survives it they are blank with `n_min_cells_40` 0. This file has no baseline column (each acquisition's own is 1 by construction), so there is no `baseline_level0_min_cells_40` here. It is a sensitivity of the baseline-relative result: no chamber leaves any estimate, test, figure or other table for the sensitivity, and a normalised figure whose numbers move at that count carries one line saying so. A threshold of `SENSITIVITY_MIN_CELLS` or more, 0, or a table without the count adds none; a categorical axis has no baseline and writes no `norm_` file.

The sensitivity count is a module constant, checked against the code:

| Constant | Value |
|---|---|
| `friendchip.runners._helpers.factors.SENSITIVITY_MIN_CELLS` | 40 (cells per frame) |

A position a member **declared excluded** leaves every replicate the same way: the aggregate stamps each member's current declaration on its rows (`declared_excluded` + `declared_exclusion_reason`), the stage names it with its acquisition and reason (`declared_excluded`), and every figure carries a foot caption naming it ([[Analysis Growth Analysis]] → *A position you exclude*).

### Flags

You must give **exactly one** of `--base-dir` or `--growth-data`.

| Flag | Type | Default | What it does |
|---|---|---|---|
| `--base-dir <path>` | path | — | Study root containing `unified_growth_data.csv`. |
| `--growth-data <path>` | path | — | Direct path to `unified_growth_data.csv`, or one experiment's `growth_data.csv`. A table in a scope directory (`<analysis>/<scope>/growth_data.csv`, which has no `scope` column) is analysed as that scope, into `<analysis>/<scope>/growth_significance_multi/` with the scope in every name. A table with no scope is refused when it would be written into an experiment's analysis directory, by default one sitting there, and so is a table with a `scope` column whose `<scope>/growth_significance_multi/` would be an experiment's (below). |
| `--expt-config <ProtAux\|AuxProt\|AuxAux\|AuxAuxSwapped>` | choice | the aggregate's | A fallback colour only: the preset's colour for a cell type whose rows carry no `identity_colour`. It never changes which channel is which cell type, nor any label or number (below). Default: the aggregate's `expt_config` column. |
| `--metric <both\|growth_rate\|growth_rate_all_windows\|growth_rate_cell_number_all_windows>` | choice | `both` | Which growth trajectory to analyse. `both` runs the positive-only and signed metrics side-by-side into one directory, with `{metric}_`-tokened filenames so they coexist. `growth_rate_cell_number_all_windows` is the opt-in cell-number rate (see below). See [[Analysis Growth Rate Metric]]. |
| `--alpha <float>` | float | `0.05` | Significance level of the pairwise tests: the `reject` column of the Tukey and Dunnett tables, and so the letters built from Tukey. The ANOVA tables report p with no cut; figure stars use fixed cut-offs (0.05 / 0.01 / 0.001). |
| `--output-dir <path>` | path | beside the data | Stands in for the study directory: each scope goes to `<path>/<scope>/growth_significance_multi/`. A directory named like a scope (`whole_chamber`, `interface_10um`, ...) is refused: it would file one scope inside another. So is an experiment's analysis directory or any directory inside it, for a table with no scope or one with a `scope` column (below); a table sitting in an analysis directory is run into this directory instead. |

`--expt-config` is rarely needed, and it can only recolour. The groups, their labels and every
statistic come from each row's cell type, read from the identity `aggregate` stamps (`identity_label`;
see *Groups are cell types* above); the colour from the members' `identity_colour`. The preset is
read in one place: it colours a cell type whose rows carry no `identity_colour`, by that type's
channel; a type the identity does not bind (`GFP (role not declared)`) keeps its fluorophore's colour
under any preset, never the colour the preset gives a role, as `growth-model` draws it. Without the flag the preset is the aggregate's `expt_config` column, which `aggregate`
writes from each member's own declaration (`growth_significance.expt_config`, then
`general.experiment_type`, then the sample sheet; a member whose config contradicts its sheet keeps
the config's value, with a warning in the aggregate's log); an explicit `--expt-config` overrides it. A study
whose members disagree has no single preset, so such a cell type takes the *role not declared*
colours rather than one member's.

**A table with no scope is refused where it would be written into an experiment's analysis
directory.** A table that has no
`scope` column and does not sit in a scope directory (a `growth_data.csv` an older version left at
the root of `Growth_rates_analysis/`, a hand-assembled CSV saved there) is analysed as the whole
chamber, into `whole_chamber/growth_significance_multi/` under `_whole_chamber` names: the files
the whole chamber's own table writes there, which it would replace. The command refuses it with
exit code 1, writing and removing nothing, and names the whole chamber's table to give instead.
The same holds when `--output-dir` points such a table at an experiment's analysis directory. A
directory counts as one when it is named `Growth_rates_analysis`, holds `growth_scopes.json`, or
has a scope directory holding a growth table, the same test `growth-model` applies
([[Analysis Growth Model]] → *One table by path*). Only where the results go counts: to analyse a
scope-less table that sits in an analysis directory, give `--output-dir` a directory outside it,
and the experiment's tree is not touched. A study directory is not one, so a study's aggregate,
with or without a `scope` column, is analysed as before.

**A table with a `scope` column is never run into an experiment's scope tree.** Such a table (an
aggregate) is analysed per scope into `<dir>/<scope>/growth_significance_multi/`, and the results of
a scope it does not carry are removed there. With `--output-dir` (or `--base-dir`) an experiment's
analysis directory, or sitting in one, `<dir>/<scope>/growth_significance_multi/` holds the results
of that experiment's own scope tables, under the same names, so the command refuses it with exit
code 1, writing and removing nothing, as it refuses an `--output-dir` named like a scope. Run an
aggregate into its study directory or another directory outside the experiment's analysis
directory.

### Dunnett: each dose against level 0

On a numeric dose axis with a zero, the raw view also writes `raw_dunnett_<CellType>_<token>_<scope>[_<split>].csv`
per cell type: Dunnett's many-to-one test of every dosed level against level 0 on the same
collapsed values (one per acquisition and level) the Tukey table reads, two-sided, `p_adj` already
adjusted for the dosed levels, with the interval on `mean - mean_reference`. The seed of SciPy's
quasi-Monte Carlo p-value is fixed, so the table does not change between runs. The normalised view
writes none: its level 0 is exactly 1 in every acquisition, and the per-dose ratio tests below
already compare each dose with it. A categorical axis gets no table.

### The normalised tests: level 0 is the reference

The `norm_*` files divide each acquisition's values by its own level-0 mean, so after the
chambers are collapsed every level-0 ratio is exactly 1.0 with no variance. It is the reference,
not a sample, and is not pooled into the normalised tests: the one-way ANOVA, Tukey HSD and
the block ANOVA run on the **dosed levels only** (a single dosed level makes them impossible and
they are skipped, with the reason in the log). Level 0 stays in the means tables, the summary and
every figure (a point at 1 with no error bar; each `norm_vs_<axis>_*` figure says so in its foot
caption: "Level 0 is the reference: tests compare the dosed levels."). In their place `norm_summary_*.csv` gains, on the
`ALL` row of each dosed level, a one-sample test of the ratio against the reference: a t test of
`ln(ratio)` against 0, `df = n - 1`, Holm-adjusted across the cell type's doses (`ratio_test`,
`ratio_test_n`, `ratio_test_df`, `ratio_test_t`, `ratio_test_estimate` (the geometric mean ratio),
`ratio_test_p`, `ratio_test_p_holm`). If any dosed ratio of a cell type is not positive it cannot be
logged, so that cell type is tested on the raw ratio against 1 instead, `ratio_test` says so, and
`ratio_test_estimate` is then the arithmetic mean ratio. A dose is left untested, with blank
`ratio_test_t`, `ratio_test_p` and `ratio_test_p_holm`, when it has fewer than two acquisitions
(`ratio_test` reads `not tested: fewer than 2 replicates`) or when its ratios are all identical
(`not tested: identical ratios`); the Holm adjustment runs over the tested doses only. The
one-way and effect-size tables carry `reference_level_excluded`. The `raw_*` tests are unchanged and
keep level 0 as a group.

Pooling the zero-variance level 0 would put the pooled error below the dosed groups' own variance
and make the omnibus tests too easy to pass. A `norm_*` table from an older FriendChip version
without `reference_level_excluded` did pool it.

### The cell-number rate (opt-in)

`--metric growth_rate_cell_number_all_windows` tests the cell-number growth rate (d ln N/dt,
measured without division calls; [[Analysis Growth Rate Metric]]) with the same raw and normalised
tests, files tokened `cell_number`. `both` never includes it. It is a whole-channel quantity, so it
is tested on the `whole_chamber` scope only; on an interface scope it is skipped with a stated
reason (`metrics_skipped`, and the console), not run on empty rows. No config key. A
partner-fraction-matched interface rate is not in a stage.

### Output files

Written to `<scope>/growth_significance_multi/[<split>/]`. Names end `_<metric>_<scope>[_<split>]`,
where `<metric>` is `positive_only` or `all_windows` (see *Splits*), and `<CellType>` is the cell
type's file token (`cell_type_token`). The `norm_` copy is the same analysis on values divided by
each acquisition's own level-0 mean, written only on a numeric dose axis with a zero.

| Raw view | Normalised view | What it holds |
|---|---|---|
| `raw_summary_<metric>_<scope>[_<split>].csv` | `norm_summary_<metric>_<scope>[_<split>].csv` | Descriptive statistics per cell type × replicate × level, and the per-level `ALL` rows |
| `raw_one_way_anova_<metric>_<scope>[_<split>].csv` | `norm_one_way_anova_<metric>_<scope>[_<split>].csv` | One-way ANOVA per cell type over the levels, on the per-acquisition values (needs two levels) |
| `raw_two_way_anova_<CellType>_<metric>_<scope>[_<split>].csv` | `norm_two_way_anova_<CellType>_<metric>_<scope>[_<split>].csv` | The block ANOVA, level + acquisition, per cell type (needs two acquisitions and two levels): a type-II table with one row per term, its name in the `index` column (`C(level_label)`, `C(biological_replicate)`, `Residual`), and columns `sum_sq`, `df`, `F`, `PR(>F)` |
| `raw_tukey_<CellType>_<metric>_<scope>[_<split>].csv` | `norm_tukey_<CellType>_<metric>_<scope>[_<split>].csv` | Tukey HSD between levels per cell type |
| `raw_dunnett_<CellType>_<metric>_<scope>[_<split>].csv` | — | Each dose against level 0 (below) |
| `raw_effect_sizes_<metric>_<scope>[_<split>].csv` | `norm_effect_sizes_<metric>_<scope>[_<split>].csv` | η² and partial η² for every block-ANOVA term (not `Residual`) per cell type (`cell_type, metric, analysis, factor, sum_sq, df, F, p_value, eta_sq, partial_eta_sq`); written when at least one cell type's block ANOVA is |
| `raw_effect_sizes_<metric>_<scope>[_<split>].png` | `norm_effect_sizes_<metric>_<scope>[_<split>].png` | Partial η² per cell type, one bar per term |
| `raw_vs_<axis>_<CellType>_<metric>_<scope>[_<split>].png` | `norm_vs_<axis>_<CellType>_<metric>_<scope>[_<split>].png` | Box + strip plot per level with the CLD letters |
| `growth_rate[_all_windows]_raw_cell_type_means_<scope>[_<split>].csv` | `growth_rate[_all_windows]_norm_cell_type_means_<scope>[_<split>].csv` | Mean and std per (cell type, level) |
| `growth_rate[_all_windows]_raw_replicate_means_<scope>[_<split>].csv` | `growth_rate[_all_windows]_norm_replicate_means_<scope>[_<split>].csv` | Mean per (cell type, replicate, level) |
| `growth_rate[_all_windows]_raw_growth_rates_<scope>[_<split>].png` | `growth_rate[_all_windows]_norm_growth_rates_<scope>[_<split>].png` | Each replicate as a dotted line under the per-level mean ± std; numeric dose only |

The last three start with the metric's column name (`growth_rate` is the positive-only rate,
`growth_rate_all_windows` the signed one), not its token.

### The grouping axis

The factor compared across dates is whatever each experiment binds to `analysis.factors.group_by`
— it does **not** have to be a drug dose. `friendchip aggregate` records the bound
factor on every row it writes (`axis_factor`), and this command reads it back, so output filenames,
x-axis labels and titles all name the factor the inputs actually varied
(`raw_vs_medium_Prototroph_*.png`, x-axis "Medium"). A study on the default `Cm` factor is named `_vs_cm_`.

**A categorical axis is fully supported.** Grouping, the one- and two-way ANOVA, Tukey, CLD and the
box+strip plots are the right instruments for named levels and all run. Two views need an *ordered
numeric dose with a zero* and are skipped with a stated reason in the log rather than coerced:

- the **normalised** analysis (every `norm_*` file), which divides by each replicate's level-0 mean. A (cell type, replicate)
  whose level-0 mean is zero or negative is left out of it (a negative divisor reverses the order
  of the doses), named in the log and in `normalisation_refused_channels` of the result; the raw
  analysis keeps it. A (cell type, replicate) with no level-0 row at all has no baseline either and
  leaves the normalised view too, but only a log warning counts its rows: it is not named in
  `normalisation_refused_channels`;
- the **replicate-overlay line plot** (`*_growth_rates.png`), whose x is numeric. Its per-level
  `_cell_type_means.csv` / `_replicate_means.csv` are written either way.

**Experiments that bound different factors are refused, not pooled.** Two studies that varied
different things cannot share one axis — each contributes its own level column and every row is
blank in the other's, so a run would silently analyse half the data. Both `aggregate` (at write
time) and this command (at read time) stop and name the disagreeing dates. Bind the same
`group_by` in each experiment's config, or aggregate only the dates that agree.

An aggregate from an older FriendChip version carries no `axis_factor`; it is a study on the
default `Cm` factor by construction and is read as one. See [[Experiment Factors]].

### Splits

Splits are sequential **media switches**, so a cross-date comparison is only meaningful *within*
one split — `starvedDrug` on date A against `starvedDrug` on date B, never `starvedDrug` against `baseline`. A
`unified_growth_data.csv` carrying a `split_label` column is dispatched into one analysis per
split, written to `<scope>/growth_significance_multi/<split>/` — one tree per analysis scope of
the aggregate (`whole_chamber`, each `interface_<R>um` and `interface_both_<R>um`), never
pooled; an
explicit `--output-dir` stands in for the study directory, so the trees go to `<dir>/<scope>/growth_significance_multi/`. A split some acquisitions lack is
analysed with the ones that have it, and named (above).

Every file ends in `_<scope>_<split>` (`raw_summary_positive_only_whole_chamber_starveddrug.csv`,
`growth_rate_raw_cell_type_means_interface_5um_starveddrug.csv`), the layout every analysis uses, so a file
still says which cells and which medium it describes once it leaves its directory. The split
directory is the sanitised token (`starvedDrug` → `starveddrug/`). A re-run removes the bare-named
copies an older FriendChip version left. An unsplit aggregate gets
neither the split directory nor the split suffix, and still the scope token.

A re-run also removes the requested metrics' files from a split folder the aggregate no longer has
a split for (and the root's unsplit files once it is split, or the split folders' once it is not),
and from `<scope>/growth_significance_multi/` for a scope it no longer carries. When every
acquisition is judged untrustworthy by data_quality, or every row of a split is a sparse channel or
declared excluded, that scope or split is skipped: its files of the requested metrics are removed,
the reason is said on the console (`[<scope>] not analysed: …`, `[<scope>] split '<split>' not
analysed: …`), in the log and in the result (`skipped` + `skipped_reason` per scope,
`splits_skipped` per split), and the remaining splits and scopes are analysed. The command exits
0. When no scope or split could be analysed, that is a stated skip too, as `growth-model`'s *does
not apply* is: every scope removes those files, the console says *Growth significance (multi)
analysed nothing, no output written: nothing to compare in any scope or split: …* with each
scope's and split's reason, and the result carries `skipped` + `skipped_reason` at the top, still
exit 0. A data error (acquisitions that share no split, mixed grouping factors, partly missing levels)
still stops the run where it is found, exit 1. The other metric's files stay. See [[Analysis Two-Way ANOVA]] → *Re-running*.

The Python entry point `run_significance_multi(df, …)` takes **one split's rows at a time** and
raises on a multi-split frame. Pooling one silently would average split identity away in the
chamber collapse, so the same table analysed through the two supported entry points would give a
flat pooled result one way and per-split results the other. Use
`run_from_paths()`, which does the dispatch.

### Prerequisite

The replicates must first be pooled into `unified_growth_data.csv` with [[Command aggregate]]. A
requested metric whose column is absent from that file is skipped with a warning; the run only fails
if *no* requested metric produces output.
