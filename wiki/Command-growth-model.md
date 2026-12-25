# Command: `growth-model`

> Task-first guide: [[Guide Compare Doses and Replicates]].

Fits the **Greulich (2015) dose–response model** to growth rates and writes the half-inhibition dose
(IC50), the MIC and annotated plots. The command takes one experiment's table or a study's pooled
replicates.

```bash
# Single experiment (one scope's growth_data.csv)
pixi run -e bioio friendchip growth-model --growth-data <exp>/Growth_rates_analysis/whole_chamber/growth_data.csv

# Across replicates (study root with unified_growth_data.csv)
pixi run -e bioio friendchip growth-model --base-dir /studies/StrainA+StrainB
```

Runs in **`bioio`**. What the results mean: [[Analysis Growth Model]].

## When to use it

- **On a study**, once several replicates are pooled ([[Command aggregate]]): `--base-dir`.
- **On one experiment**, to fit another metric or MIC threshold: `--growth-data`. You rarely need this,
  because [[Command reanalyse]] runs the fit as its last step.

Each channel (or cell type) gets its half-inhibition dose, Greulich's scale IC50\* and its MIC, with
confidence intervals, and a figure with the fitted curve over the measured means.

## Do this

1. On a study, build the aggregate first ([[Command aggregate]]), then give its root to `--base-dir`.
   The fits land in `<study>/<scope>/growth_model/[<split>/]`, one per analysis scope.
2. On one experiment, give one scope's `growth_data.csv` to `--growth-data`. The fits land in
   `<exp>/Growth_rates_analysis/growth_model/[<split>/]`, with the scope in every file name.
3. Open `greulich_model_results_<trajectory>[_<scope>][_<split>].csv` and
   `greulich_model_fit_<trajectory>[_<scope>][_<split>].png`, then judge each row as below.

## How to judge the fit

Read each row's `status` before any number:

- **`fit ok`**: the fit is usable. Quote the potency from `half_inhibition_dose` with its 95% CI, not
  from the `IC50` column, which is the model's scale IC50\*.
- **`unconstrained: …`**: provisional. The data do not pin the scale IC50\* down. Its estimate stays in
  the table, its model MIC is drawn hollow or faint, and no summary averages that MIC.
- **`refused: …` and `skipped: non-monotone dose-response`**: no potency and no model MIC. This is a
  verdict on the data, not a failed run: the response is not the steady fall the model draws.
- **Any other `skipped: …`** (a Phase channel, too few doses) **and `fit failed: …`** (an optimiser
  error): no fit was made, and there is no number to read.

Then check the flags `half_inhibition_dose_extrapolated` and `mic_model_extrapolated`. `true` means the
value lies beyond the highest measured dose: report it as "above the top dose", not as a measured dose.
When every dose is below the MIC, the model MIC is always extrapolated or absent. An absent one has
`mic_model_extrapolated` `false`, which then means "no model MIC". The full reading:
[[Analysis Growth Model]] → *How to interpret*.

## Next step

- What every column, figure and refusal means: [[Analysis Growth Model]], with the walk-through in
  [[Guide Compare Doses and Replicates]].
- Which metric to fit: [[Analysis Growth Rate Metric]].
- Test the dose levels against each other across replicates: [[Command growth-significance-multi]].
- Compare potencies across dates in the warehouse (`v_ic50_across_dates`):
  [[Command growth-database]].

## Reference

### Flags

Give **exactly one** of `--base-dir` or `--growth-data`.

| Flag | Type | Default | What it does |
|---|---|---|---|
| `--base-dir <path>` | path | — | Study root containing `unified_growth_data.csv`. |
| `--growth-data <path>` | path | — | One table: an experiment's scope table (`<exp>/Growth_rates_analysis/<scope>/growth_data.csv`) or a `unified_growth_data.csv`. |
| `--cm-csv <path>` | path | none | A dose table, for a growth table with no dose column (*The `--cm-csv` file*, below). |
| `--expt-config <ProtAux\|AuxProt\|AuxAux\|AuxAuxSwapped>` | choice | declared | Which channel carries which cell type: `ProtAux` prototroph on GFP, `AuxProt` on mCherry, `AuxAux`/`AuxAuxSwapped` two auxotrophs (the first by strain name on mCherry/GFP). Rarely needed (*The experiment type*, below). |
| `--metric <both\|growth_rate\|growth_rate_all_windows>` | choice | `both` | Which growth rate to fit: positive-only (`growth_rate`), signed (`growth_rate_all_windows`) or both. Files of the two carry `positive_only` / `all_windows` in their names. See [[Analysis Growth Rate Metric]]. |
| `--mic-threshold <float>` | float | `0.01` | The MIC threshold as a fraction of the drug-free growth rate. `0.01` = 99% inhibition. |
| `--output-dir <path>` | path | the base directory, or the table's analysis directory | Stands in for the study or experiment directory. Fits and summary figures go to `<path>/[<scope>/]growth_model/`, with `<scope>/` only for an aggregate whose rows carry a scope. Nothing is written outside it. |

### What it prints

For each metric the command lists every channel under `Greulich fit ok`,
`Greulich fit provisional (unconstrained)` or `Greulich fit skipped/failed`. The `MIC (@… growth)` line tags a provisional model
MIC `(provisional)` and prints a refused one as `nan`.

| Exit code | When |
|---|---|
| 0 | Something was fitted, or the fit does not apply: no numeric dose with a zero, every row left out by the gates, or every split outside `analysis.factors.dose_splits` (the summary figures are still drawn) |
| 1 | A refusal (below), a metric column missing for every metric, or nothing produced (`No growth-model outputs produced`) |

### What the command refuses

Each refusal exits 1. The first four write and remove nothing.

| Given | Cure |
|---|---|
| An `--output-dir` named like a scope (`whole_chamber`, `interface_10um`, …). In an experiment, `growth_model/` there belongs to the stage | Name another directory |
| A table with **no scope** (no `scope` column, not in a scope directory) whose fit would go into an experiment's analysis directory or anywhere inside it | Give a scope's own table (the message names the whole chamber's), or an `--output-dir` outside the analysis directory |
| A table **with a `scope` column** (an aggregate) whose fits would go into an experiment's analysis directory or anywhere inside it | Fit it into its study directory, or another directory outside |
| An experiment's scope table older than the lineage tables it was pooled from | Re-run `growth_analysis` |
| A study whose members bind **different** dose factors (each is named) | Pool only members with one dose factor |
| A member or position with no dose level, or no level of the grouping factor where the fit splits by it (named) | Add it to the sample sheet, and re-run `growth_analysis` and [[Command aggregate]] |

An analysis directory is one named `Growth_rates_analysis`, one holding `growth_scopes.json`, or one
with a scope directory holding a growth table. Only where the fit **goes** counts: a scopeless table
that sits in an analysis directory is fitted into an `--output-dir` outside it.

### The stage and the command

```bash
# The STAGE: one experiment, driven by its config. Also what `reanalyse` runs.
pixi run -e bioio friendchip growth_model --config <exp>/friendchip_config.json

# The command: a whole study, or one table, from a path (the rest of this page).
pixi run -e bioio friendchip growth-model --base-dir /studies/StrainA+StrainB
```

| | `friendchip growth_model` (stage) | `friendchip growth-model` (command) |
|---|---|---|
| Reads | Every scope's `growth_data.csv` of one experiment | One table, or a study aggregate |
| Writes | `<scope>/growth_model/[<split>/]` | `growth_model/[<split>/]`, or `<scope>/growth_model/[<split>/]` on a study |
| Metrics | `growth_significance.metric` (default `both`; the webapp's *Significance metric*). Changing the key also changes the significance tests | `--metric` |
| MIC threshold | `0.01` | `--mic-threshold` |
| `positions.selected` | Narrows the fit | Ignored: every row is fitted |

Inside an experiment (a `friendchip_config.json` up to `EXPERIMENT_CONFIG_LEVELS_UP` directories above
the table), the command follows that experiment's config: its `dose_splits`, its experiment type, its
`growth_analysis.min_cells_per_frame` and its `excluded_positions`. With no numeric dose bound it stops
at exit code 0, as the stage does, unless `--cm-csv` names a dose table.

On a study, the command also records in `_study_manifest.json` which table each metric was fitted from.
`friendchip study status` then says when the aggregate has changed since ([[Command study]] →
*`study status`*).

**The stage's flags** are the shared ones ([[CLI Common Flags]]):

- **`--test`** fits the full run's `growth_data.csv` and writes under
  `Growth_rates_analysis/Verifications/<scope>/growth_model/`. With no full table the stage stops and
  says so.
- **`--force`** changes nothing: the stage refits on every run.
- **`--positions`** (which sets `positions.selected` for one run) fits only those positions' rows and
  **replaces** the earlier fit ([[CLI Common Flags]] → *`--positions` on an analysis replaces; it does
  not patch*).
  - The message says *Narrowed by positions.selected (--positions) to …*, and
    `details.positions_selected` lists the positions. `friendchip verify growth_model` and
    `friendchip status` then call a fit from another selection stale.
  - A selected position the table lacks is named in `details.positions_without_data`. A selection
    naming no position of the table stops the stage with exit code 1, before anything is removed.
  - To leave a position out of every run, declare it in `growth_analysis.excluded_positions`.

A metric column an interface scope's table lacks (the cell-number rate is whole-chamber only) skips that
scope with the reason, at exit code 0. The same column missing from the whole chamber's table fails the
stage.

### What it leaves out, and says so

- **An untrustworthy acquisition.** On a study, an acquisition whose `data_quality` verdict is false
  (`dq_trustworthy` in the aggregate) is left out of the fit and named once per scope. A blank verdict
  (the stage never ran) stays in.
- **Sparse, coupled and declared-excluded chambers**: [[Analysis Growth Model]] → *A sparse chamber is
  not a replicate*. When a gate could not run, the command says so once per split and scope
  (`sparse-channel gate: …` or `coupled gate not applied: …`): the table lacks
  `cells_per_frame_median`, or a prototroph + auxotroph pair has no dose split declared.

### What a run removes

A re-run replaces the earlier files of its own metric and scope. Some runs also **remove** files and
put nothing in their place:

| When | What goes |
|---|---|
| Nothing can be fitted for a metric: every acquisition untrustworthy, every row sparse or declared excluded, or no dose axis with a zero | That metric's `greulich_*`, `mic_per_channel_*`, `normalized_growth_rates_*` and `multi_*` files, in `growth_model/` and every split folder in it |
| A study's interface scope has no value of the metric | The same, in that scope. The command prints the reason |
| A split is outside `dose_splits` | That split's earlier fits. Its summary figures are redrawn |
| A split is no longer in the table | That split's files. On one experiment, a split still listed in `splits.split_ranges` is kept, because `growth_analysis.selected_splits` can leave it out of the table |
| A study aggregate no longer carries a scope | That scope's files |
| The `multi_*` or normalised figures cannot be drawn (fewer than two replicates, or no drug-free group) | The earlier copies of those figures |

The log says how many files went and why. The other metric's files and anything else in the folder stay.

When the command finds an experiment's config with **no numeric dose** bound, it stops before touching
any file, and an earlier fit stays. In the same case the stage removes its own earlier fits.

### The `--cm-csv` file

The file has one row per position: a `Pos` (or `position`) column, and a numeric dose column called
`Cm`, with a zero among the doses.
The dose column may also be named `cm_concentration`, `level`, or `chloramphenicol_concentration`. <!-- wiki-term-exempt: real column name -->

- Positions are matched on their number: `Pos01` and `1` name the same position.
- A file without a `Pos` or `position` column fails the fit
  (`Growth model failed for <metric>: 'position'`).
- A dose column under any other name is not used. The fit then takes the experiment's sample sheet, or
  stops with *The growth data has no dose column*.
- The named file wins over a `cm_concentrations.csv` in `Growth_rates_analysis/` or beside the table,
  and over the sample sheet.
- The file is read only when the growth table has no dose column of its own. An experiment's
  `growth_data.csv` has none. A study aggregate has one, and the file is then ignored.

### The experiment type

The type decides the cell-type labels and colours. Without `--expt-config` the command reads it from:

1. inside an experiment, `growth_significance.expt_config`, then `general.experiment_type`, then the
   sample sheet (a config that contradicts the sheet wins, with a warning);
2. on a study, the aggregate's `expt_config` column. Members that disagree give the generic palette.

With no type, channels are drawn green and red, *role not declared*. On an aggregate with identity
columns, the cell types and labels come from those columns. The flag then only supplies a colour where
the rows carry no `identity_colour`, and a marker for a type that is neither prototroph nor auxotroph.
`Phase` on a study of label-free experiments keeps the colour of their own figures, when all of them use
the same one ([[Command aggregate]] → *The cells of a label-free member*).

### What gets its own curve

- **On one experiment, each channel.** On a plate that mixes orientations, a channel is split by cell
  type ([[Analysis Growth Model]] → *What it reports*).
- **On a study, each cell type** (`identity_label`, written by [[Command aggregate]]). A member imaged
  with the pair swapped (the prototroph on mCherry) still feeds the prototroph's fit. The first column
  is then `cell_type`. A cell type the record does not bind (`GFP (role not declared)`) has its
  fluorophore's colour.
- **Per level of a second factor.** When `analysis.factors.group_by` binds one factor (a medium) and
  `analysis.factors.dose` another (an antibiotic), each level present gets its own curve, normalised to
  its own dose-0 mean. No curve runs across the levels.
  - The table adds `axis_factor` and `level`, and the figures name a curve `Prototroph [Medium: M9]`.
  - Any second factor splits the curve, a numeric one (an inducer) as much as a medium.
  - A position declared excluded is not counted, and Phase is not split.

### The dose axis

The dose is whatever the experiment binds to `analysis.factors.dose` ([[Experiment Factors]]), never
the factor bound to `analysis.factors.group_by`. `Antibiotic_uM` is fitted as readily as `Cm`, and the
figures name the factor.

The fit needs an **ordered numeric axis with a zero**. Two axes are skipped with the reason in the log:

- a **categorical** axis (a medium name, a strain pairing): no order, no zero;
- a **numeric axis with no zero level** (5/10/20 µM, say): no baseline to normalise to.

On a study, [[Command aggregate]] writes each member's binding on every row (`dose`, with the factor's
name in `dose_factor`):

| Members | Result |
|---|---|
| All bind one dose factor | Fitted |
| Bind **different** dose factors | Refused, exit 1 |
| One binds **no** dose | Skipped at exit 0: *no numeric dose axis is bound*, naming that member |
| One has no dose level for a position | Refused, exit 1, naming the positions |

Which splits a study fits comes from its members too: [[Analysis Growth Model]] → *On a study, the
declaration comes from the members*.

For a table with no experiment config above it and no dose column, the command reads the sample sheet in
the directory above the table's analysis directory. With no dose bound there, it fits the `group_by`
factor as the dose and logs the substitution.

### Fixed numbers

| Constant | Value |
|---|---|
| `friendchip.runners.growth_model._MIC_SEARCH_MULT` | 10 (× the top dose) |
| `friendchip.cli.main.EXPERIMENT_CONFIG_LEVELS_UP` | 3 (directories) |

## Edge cases

| Input from an older FriendChip version | What happens |
|---|---|
| An aggregate written before 2026-11-22, without `dose` / `dose_factor` | Its grouping factor is fitted as the dose, and the command says so. That is right only where every member binds both roles to one factor. Re-run [[Command aggregate]]. |
| An aggregate without the identity columns | Fitted per channel. With one pairing throughout, the numbers are the same. |
| An aggregate without `dose_split` | The coupled gate does not run, and the command says so. |
| An aggregate without a `scope` column | One fit, in `<study>/growth_model/`, with no scope in the names. |
