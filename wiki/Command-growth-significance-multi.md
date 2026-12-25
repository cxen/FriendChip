# Command: `growth-significance-multi`

> Task-first guide: [[Guide Compare Doses and Replicates]].

Tests whether the **grouping level** (usually a drug dose) changes growth across **biological
replicates**. The command pools several dated acquisitions and fits a two-way ANOVA **once per cell
type**, with level and replicate as its two factors
(`response ~ C(level_label) + C(biological_replicate)`). Differences between acquisitions are charged to
the replicate term, not to the error.

No term compares the strains: read the two cell types' tables side by side. See
[[Analysis Two-Way ANOVA]].

## When to use it

- You have **several dated experiments** of the same study and want a test that counts replicates, not
  positions.
- For one experiment's own tests, use [[Analysis Growth Significance]].

## Do this

1. Pool the replicates into `unified_growth_data.csv` with [[Command aggregate]].
2. Run the command on the study directory:

   ```bash
   pixi run -e bioio friendchip growth-significance-multi \
       --base-dir /studies/StrainA+StrainB --expt-config ProtAux
   ```

   Runs in **`bioio`**.
3. Read the console before the tables. It names every acquisition, chamber and split the run left out,
   and why.
4. Open `<scope>/growth_significance_multi/[<split>/]` beside the aggregate: one tree per scope, one
   folder per split.

## How to judge

| Exit code | Meaning |
|---|---|
| 0 | The run finished. A scope or split that could not be analysed was skipped with its reason. When none could be, the console says *Growth significance (multi) analysed nothing, no output written: …* |
| 1 | A data error (acquisitions that share no split, mixed grouping factors, partly missing levels, no requested metric in the table), or a refused table or `--output-dir` (*What the command refuses*, below) |

- **Read what was left out before the numbers:** untrustworthy acquisitions
  (`dq_untrustworthy_excluded`), sparse chambers, pairs that left together (`coupled_excluded`),
  declared exclusions (`declared_excluded`), and every scope or split not analysed
  (`[<scope>] split '<split>' not analysed: …`).
- **A split held by fewer acquisitions rests on fewer replicates.** *Split schemes differ; each split
  analysed with the acquisitions that have it: …* gives each such split's count.

## Next step

- Read the tables and figures: [[Analysis Two-Way ANOVA]] → *How to interpret*.
- Fit the dose-response across the same acquisitions: [[Command growth-model]] with `--base-dir`.

## Reference

### Flags

Give **exactly one** of `--base-dir` or `--growth-data`.

| Flag | Type | Default | What it does |
|---|---|---|---|
| `--base-dir <path>` | path | — | Study root containing `unified_growth_data.csv`. |
| `--growth-data <path>` | path | — | Direct path to `unified_growth_data.csv`, or one experiment's `growth_data.csv`. A scope's table (`<analysis>/<scope>/growth_data.csv`) is analysed as that scope, into `<analysis>/<scope>/growth_significance_multi/`. |
| `--expt-config <ProtAux\|AuxProt\|AuxAux\|AuxAuxSwapped>` | choice | the aggregate's | A fallback colour only, for a cell type whose rows carry no `identity_colour` (*Colours and labels*, below). |
| `--metric <both\|growth_rate\|growth_rate_all_windows\|growth_rate_cell_number_all_windows>` | choice | `both` | Which growth rate to test. `both` tests the positive-only and the signed rate, each with its own file names. `growth_rate_cell_number_all_windows` is the opt-in cell-number rate (below). See [[Analysis Growth Rate Metric]]. |
| `--alpha <float>` | float | `0.05` | Significance level of the pairwise tests: the `reject` column of the Tukey and Dunnett tables, and the CLD letters. The ANOVA tables report p with no cut. Figure stars use fixed cut-offs (0.05 / 0.01 / 0.001). |
| `--output-dir <path>` | path | beside the data | Stands in for the study directory: each scope goes to `<path>/<scope>/growth_significance_multi/`. |

A requested metric whose column is absent from the table is skipped with a warning. The run fails only
when *no* requested metric can be analysed.

### What the command refuses

Each refusal exits 1, and nothing is written or removed:

| Given | Cure |
|---|---|
| An `--output-dir` named like a scope (`whole_chamber`, `interface_10um`, ...) | Name another directory |
| A table with **no scope** (no `scope` column, not in a scope directory) whose results would go into an experiment's analysis directory. They would replace the whole chamber's | Give the whole chamber's table (the message names it), or an `--output-dir` outside the analysis directory |
| A table **with a `scope` column** (an aggregate) whose results would go into an experiment's analysis directory | Run it into its study directory, or another directory outside |
| An experiment's own scope table older than the lineage tables it was pooled from ("growth_data.csv is older than k lineage table(s) …") | Re-run `growth_analysis` |

Which directories count as an analysis directory: [[Command growth-model]] → *What the command refuses*.
A study's aggregate is not checked for its age here, because [[Command aggregate]] leaves such a member
out when it builds the table.

### What counts as one replicate

One **acquisition**: the `date`, plus the `microscope` when the aggregate records one
(`date_microscope`). The same pair imaged on one day on two instruments is **two replicates**. The
chambers of one acquisition share a medium and are *technical* replicates: they are averaged to one value
per (cell type, replicate, level) before any test.

Each split is analysed with the acquisitions that have it. Where some lack a split, the run names it with
its count (`splits_partial` / `split_acquisitions` in the result). Acquisitions that share **no** split
are refused, naming each one's splits.

### Groups are cell types, not channels

Every statistic pools by the **cell type** of each row (`Prototroph`, `Auxotroph`, or `Auxotroph 1` /
`Auxotroph 2` by strain name), which [[Command aggregate]] reads from the member's sample sheet. A member
imaged with the pair swapped (the prototroph on mCherry) is therefore one more replicate of the
prototroph.

- Files name the cell type (`raw_tukey_Prototroph_positive_only_whole_chamber.csv`,
  `raw_vs_<axis>_Auxotroph_1_*.png`), and tables have a `cell_type` column.
- A row the sheet does not bind is grouped as `<channel> (role not declared)`, never with a declared
  type.

#### Colours and labels

Labels come from each row's `identity_label` and colours from its
`identity_colour`. `--expt-config` (default: the aggregate's `expt_config` column) only colours a cell
type whose rows carry no `identity_colour`. It changes no group, label or number. A type the sheet does
not bind has its fluorophore's colour. Where members disagree on the preset, such a cell type takes the
*role not declared* colours.

`Phase` on a study of label-free experiments keeps the colour of their own figures, when all of them use
the same one ([[Command aggregate]] → *The cells of a label-free member*).

### What is left out

First, whole acquisitions:

- **An acquisition `data_quality` distrusts** (`dq_trustworthy` false) leaves every test. True and blank
  (the stage never ran) stay. The acquisition is named once per scope (`dq_untrustworthy_excluded`).

Then, before chambers are averaged, single chambers:

- **A declared exclusion**: a position a member excluded, with its reason. Every figure's foot caption
  names it ([[Analysis Growth Analysis]] → *A position you exclude*).
- **A sparse chamber**: below 20 cells per frame (`cells_per_frame_median`). A study has no experiment's
  config, and always uses this default of `growth_analysis.min_cells_per_frame`. The chamber is named with
  its acquisition, for example `20250101/scope1/Pos02/mCherry/starveddrug (2 cells/frame)`.
- **Its prototroph / auxotroph partner**, in the member's own dose split (`coupled_excluded`;
  [[Analysis Growth Analysis]] → *A pair leaves together*).

A gate that cannot run says so once per split, in the log and under `sparse_gate_notes`.

### Output files

Written to `<scope>/growth_significance_multi/[<split>/]`. `<metric>` is `positive_only`,
`all_windows` or `cell_number`, and `<CellType>` the cell type. The `norm_` files are the same analysis on
values divided by each acquisition's own level-0 mean, and are written only on a numeric dose axis with a
zero.

Every figure of an interface scope says so in a caption at the bottom left, for example "interface
scope: cells within 5 µm of the partner; Prototroph: whole chamber". The second part names the cell
type kept over the whole chamber, and an `interface_both_<R>um` figure has none. It reads "partner:
whole chamber" when the aggregate cannot say which cell type that is: a strain has no declared role, or
the members name different cell types.

| Raw view | Normalised view | What it holds |
|---|---|---|
| `raw_summary_<metric>_<scope>[_<split>].csv` | `norm_summary_<metric>_<scope>[_<split>].csv` | Descriptive statistics per cell type × replicate × level, and one `ALL` row per level over the replicates |
| `raw_one_way_anova_<metric>_<scope>[_<split>].csv` | `norm_one_way_anova_<metric>_<scope>[_<split>].csv` | One-way ANOVA per cell type over the levels, on the per-acquisition values (needs two levels) |
| `raw_two_way_anova_<CellType>_<metric>_<scope>[_<split>].csv` | `norm_two_way_anova_<CellType>_<metric>_<scope>[_<split>].csv` | The two-way ANOVA per cell type (needs two acquisitions and two levels). One row per term, named in the `index` column (`C(level_label)`, `C(biological_replicate)`, `Residual`), with `sum_sq`, `df`, `F`, `PR(>F)` (type II) |
| `raw_tukey_<CellType>_<metric>_<scope>[_<split>].csv` | `norm_tukey_<CellType>_<metric>_<scope>[_<split>].csv` | Tukey HSD between levels per cell type |
| `raw_dunnett_<CellType>_<metric>_<scope>[_<split>].csv` | — | Each dose against level 0 (below) |
| `raw_effect_sizes_<metric>_<scope>[_<split>].csv` | `norm_effect_sizes_<metric>_<scope>[_<split>].csv` | η² and partial η² for every two-way term except `Residual` (`cell_type, metric, analysis, factor, sum_sq, df, F, p_value, eta_sq, partial_eta_sq`). Written when at least one cell type has a two-way ANOVA |
| `raw_effect_sizes_<metric>_<scope>[_<split>].png` | `norm_effect_sizes_<metric>_<scope>[_<split>].png` | Partial η² per cell type, one bar per term |
| `raw_vs_<axis>_<CellType>_<metric>_<scope>[_<split>].png` | `norm_vs_<axis>_<CellType>_<metric>_<scope>[_<split>].png` | Box and strip plot per level with the CLD letters |
| `growth_rate[_all_windows]_raw_cell_type_means_<scope>[_<split>].csv` | `growth_rate[_all_windows]_norm_cell_type_means_<scope>[_<split>].csv` | Mean and std per (cell type, level) |
| `growth_rate[_all_windows]_raw_replicate_means_<scope>[_<split>].csv` | `growth_rate[_all_windows]_norm_replicate_means_<scope>[_<split>].csv` | Mean per (cell type, replicate, level) |
| `growth_rate[_all_windows]_raw_growth_rates_<scope>[_<split>].png` | `growth_rate[_all_windows]_norm_growth_rates_<scope>[_<split>].png` | Each replicate as a dotted line under the per-level mean ± std; numeric dose with a zero only |

The last three start with the metric's column name (`growth_rate` is the positive-only rate,
`growth_rate_all_windows` the signed one), not its token.

On a study, the command also records in `_study_manifest.json` which table each metric was analysed from.
`friendchip study status` then says when the aggregate has changed since ([[Command study]] →
*`study status`*).

### Dunnett: each dose against level 0

`raw_dunnett_<CellType>_…csv` compares every dosed level with level 0 on the per-acquisition values. The
test is two-sided, `p_adj` is already adjusted for the dosed levels, and the interval is on
`mean - mean_reference`. The table is the same on every run. A categorical axis gets none. The normalised
view has the ratio tests below instead.

### The normalised tests: level 0 is the reference

After normalising, every level-0 value is exactly 1 and has no variance. Level 0 is therefore the
reference, not a sample: the `norm_*` one-way ANOVA, Tukey and two-way ANOVA compare the **dosed levels
only** (`reference_level_excluded` in the one-way and effect-size tables). With a single dosed level those
tests are skipped. Level 0 stays in the means, the summary and the figures. The `raw_*` tests keep level 0
as a group.

Whether a dose differs from level 0 is tested in `norm_summary_*.csv`, on the `ALL` row of each dosed
level: a one-sample t test of `ln(ratio)` against 0.

| Column | Meaning |
|---|---|
| `ratio_test` | Which test was made. If any dosed ratio of a cell type is zero or negative, that cell type is tested on the raw ratio against 1 instead. `not tested: fewer than 2 replicates` and `not tested: identical ratios` mark an untested dose |
| `ratio_test_n`, `ratio_test_df` | The acquisitions, and `n - 1` |
| `ratio_test_estimate` | The geometric mean ratio; the arithmetic mean where the raw ratio was tested |
| `ratio_test_t`, `ratio_test_p` | The test. Blank on an untested dose |
| `ratio_test_p_holm` | The p-value Holm-adjusted over the cell type's tested doses |

#### The same at a higher cell count

`norm_summary_*.csv` also says what the numbers would be if only
chambers with at least `SENSITIVITY_MIN_CELLS` cells per frame counted. No test, figure or other table
changes.

| Column | Where |
|---|---|
| `min_cells_gate` (20), `min_cells_gate_sensitivity` (`SENSITIVITY_MIN_CELLS`) | Every row |
| `mean_min_cells_40`, `n_min_cells_40` | Each level's `ALL` row |
| `ratio_test_t_min_cells_40`, `ratio_test_p_min_cells_40`, `ratio_test_p_holm_min_cells_40`, `ratio_test_n_min_cells_40` | Each dosed level's `ALL` row. Holm is computed apart from the 20-cell column |

Where no chamber reaches that count, the columns are blank and `n_min_cells_40` is 0. The file has no
baseline column, because each acquisition's own baseline is 1.

| Constant | Value |
|---|---|
| `friendchip.runners._helpers.factors.SENSITIVITY_MIN_CELLS` | 40 (cells per frame) |

**An acquisition without a usable baseline** leaves the normalised view of that cell type, and the raw
analysis keeps it. One whose level-0 mean is zero or negative is named in the log and in
`normalisation_refused_channels`. One with no level-0 row at all is only counted in a log warning.

### The cell-number rate (opt-in)

`--metric growth_rate_cell_number_all_windows` tests the cell-number growth rate (d ln N/dt, measured
without division calls; [[Analysis Growth Rate Metric]]) with the same tests. `both` never includes it. The
rate belongs to a whole channel, and is tested on the `whole_chamber` scope only: an interface scope is
skipped with the reason (`metrics_skipped`, and the console).

### The grouping axis

The factor compared is whatever each experiment binds to `analysis.factors.group_by`, not necessarily a
dose. [[Command aggregate]] records the factor on every row (`axis_factor`), and file names, axis labels
and titles name it (`raw_vs_medium_Prototroph_*.png`; `_vs_cm_` on the default `Cm` factor).

**On a categorical axis** the ANOVAs, Tukey, the CLD and the box plots all run. Three outputs need an
ordered numeric dose with a zero, and are skipped with the reason in the log: every `norm_*` file, the
Dunnett tables and the replicate overlay (`*_growth_rates.png`). The overlay's means tables are still
written.

**Experiments that bound different factors are refused**, here and by `aggregate`, naming the disagreeing
dates. Bind the same `group_by` in each experiment's config, or aggregate only the dates that agree. See
[[Experiment Factors]].

### Splits and scopes

Splits are sequential **media switches**, and scopes are different populations of cells. Each split of each
scope is analysed on its own, into `<scope>/growth_significance_multi/<split>/`, and never pooled. Every
file name ends in `_<scope>_<split>`, for example
`raw_summary_positive_only_whole_chamber_starveddrug.csv`. An unsplit aggregate has neither the split
folder nor the split in the names.

A scope or split with nothing left to analyse is skipped, its earlier files are **removed**, and the others
are analysed. The result carries `skipped` and `skipped_reason` per scope, and `splits_skipped` per split.
What a run removes, and what stays: [[Analysis Two-Way ANOVA]] → *Re-running*.

From Python, `run_significance_multi()` takes **one split's rows at a time** and raises on a table holding
more than one split. `run_from_paths()` analyses each split apart.

## Edge cases

Files from an older FriendChip version:

| What you see | What to do |
|---|---|
| Files named by channel (`raw_tukey_GFP_*`): the aggregate has no identity columns | Rebuild it with [[Command aggregate]]. With one pairing throughout, the numbers are the same. |
| An aggregate without `dose_split` | No pair is coupled. Rebuild the aggregate. |
| An aggregate without `cells_per_frame_median` | The sparse gate cannot run. Re-run `growth_analysis` on the members, then rebuild the aggregate. |
| An aggregate without `dq_trustworthy` | No acquisition is left out for its quality. Rebuild the aggregate. |
| An aggregate without `axis_factor` | Nothing: the command reads it as a study on the default `Cm` factor. |
| A pair imaged on two microscopes on one date, analysed when the replicate was the date alone | Re-run: the two instruments' baselines were pooled, and the normalised values are wrong. |
| A `norm_*` table without `reference_level_excluded` | Re-run: level 0 was pooled into those tests, which then pass too easily. |
