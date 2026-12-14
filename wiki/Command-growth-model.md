# Command: `growth-model`

> Task-first guide: [[Guide Compare Doses and Replicates]].

Fit the **Greulich (2015) dose–response model** to growth-rate data and produce half-inhibition dose (IC50) / MIC estimates
plus annotated plots. Works on a single experiment or across pooled biological replicates.

```bash
# Single experiment (one scope's growth_data.csv)
pixi run -e bioio friendchip growth-model --growth-data <exp>/Growth_rates_analysis/whole_chamber/growth_data.csv

# Across replicates (study root with unified_growth_data.csv)
pixi run -e bioio friendchip growth-model --base-dir /studies/StrainA+StrainB
```

Runs in **`bioio`**. → interpretation: [[Analysis Growth Model]].

## When to use it

- To get the **half-inhibition dose** (`half_inhibition_dose`, where growth is half the drug-free
  rate), Greulich's concentration scale **IC50\*** (the fitted `IC50` column, which equals the half
  dose only when ρ = λ₀\*/λ₀ = 1) and the **MIC** (dose for ~complete inhibition) per channel, with
  confidence intervals.
- To overlay the fitted dose–response curve on your measured per-dose means.
- Use `--base-dir` once you have several dated replicates aggregated (see [[Command aggregate]]); use
  `--growth-data` for a quick single-experiment fit.

> `growth-model` is **also run automatically as the last step of [[Command reanalyse]]** for a single
> experiment, so you usually only invoke it directly for the cross-experiment (`--base-dir`) case or
> to override the metric / MIC threshold.

## Do this

1. On a study, build the aggregate first ([[Command aggregate]]), then give its root to
   `--base-dir`. The fits land in `<study>/<scope>/growth_model/[<split>/]`, one per analysis
   scope.
2. On one experiment you rarely need the command: [[Command reanalyse]] runs the `growth_model`
   stage, which fits every scope's table (*Two entry points*, under Reference). Use
   `--growth-data` on one scope's `growth_data.csv` to fit another metric or MIC threshold; it
   writes to `<exp>/Growth_rates_analysis/growth_model/[<split>/]`.
3. Open `greulich_model_results_<trajectory>[_<scope>][_<split>].csv` and
   `greulich_model_fit_<trajectory>[_<scope>][_<split>].png`, then judge each row as below.

## How to judge the fit

Read each row's `status` before any number:

- **`fit ok`**: the fit is usable. Quote the potency from `half_inhibition_dose` with its 95% CI,
  not from the `IC50` column.
- **`unconstrained: …`**: provisional. The data do not pin the scale IC50\* down; its estimate
  stays in the table, but its model MIC is drawn hollow or faint and no summary averages it.
- **`refused: …` and `skipped: non-monotone dose-response`**: no potency and no model MIC. This
  is a verdict on the data (the response is not the monotone fall the model draws), not a failed
  run.
- **Any other `skipped: …`** (a Phase channel, too few doses) **and `fit failed: …`** (an
  optimiser error): no fit was made, so there is no number to read.

Then check the flags. For example, a `fit ok` row whose `half_inhibition_dose_extrapolated` is
`true` has a potency beyond the highest dose tested: report it as "above the top dose", not as a
measured dose.

> **Watch the fit-quality flags.** The output reports `half_inhibition_dose_extrapolated`,
> `IC50_extrapolated` and `mic_model_extrapolated` (true when that value lies beyond the highest
> measured dose — i.e. not a measured dose). The potency is `half_inhibition_dose`; the `IC50`
> column is Greulich's scale IC50\*, which the half dose is never below, so read the potency's flag,
> not `IC50_extrapolated`. A resistant strain can show a high half dose that is really an
> extrapolation, and on a deliberately sub-MIC dose range the model MIC is *always* one, or absent:
> when the curve does not reach the threshold within the MIC search range (a fixed multiple of the
> top dose; *Fixed numbers* under Reference) `mic_model` is NaN and `mic_model_extrapolated` reads `false`, which there
> means "no model MIC", not "a MIC within the tested range". `monotonic=false` is a third: the fit was refused
> because the channel's response is not monotone-decreasing. That is a verdict on the data, not a
> failed run: an interaction between strains can make a dose response non-monotone. See [[Analysis Growth Model]] → *How to interpret* #3 and #6.

## Next step

- What every column, figure and refusal means: [[Analysis Growth Model]], with the walk-through in
  [[Guide Compare Doses and Replicates]].
- Which metric to fit: [[Analysis Growth Rate Metric]].
- Test the dose levels against each other across replicates:
  [[Command growth-significance-multi]].
- Compare potencies across dates in the warehouse (`v_ic50_across_dates`):
  [[Command growth-database]].

## Reference

### What it leaves out, and says so

On a study, an acquisition whose `data_quality` verdict is false (the aggregate's `dq_trustworthy`)
is left out of the fit, named once per scope on the console; a blank verdict (the stage never ran)
stays, as in the warehouse's views.

When a gate could not run, the command says so once per split (and per scope on a study), however
many metrics it fits: a table without `cells_per_frame_median` cannot be judged by the
sparse-channel gate, and a prototroph + auxotroph pair with no dose split declared (a study
aggregate without `dose_split`) is not coupled. Each line names its gate (`sparse-channel gate: …`
or `coupled gate not applied: …`).

### Two entry points

There are **two** spellings, and they answer different questions:

```bash
# The STAGE — one experiment, driven by its config. Also what `reanalyse` runs.
pixi run -e bioio friendchip growth_model --config <exp>/friendchip_config.json

# The standalone CLI — a whole study from a path (the rest of this page).
pixi run -e bioio friendchip growth-model --base-dir /studies/StrainA+StrainB
```

`friendchip growth_model` (underscore) is the registry stage. It reads the experiment's own
config, fits **only the splits `analysis.factors.dose_splits` names** (every split when none is declared) — a split where the drug is absent
has no dose-response to fit — and a skipped split's old fits are removed. It skips at **rc=0** with a stated reason when the bound
axis has no numeric dose (a medium or a strain pairing is not a dose).

The stage takes the shared stage flags ([[CLI Common Flags]]) and no flag or growth-model key of
its own. `--test` fits the full run's `growth_data.csv` of each scope, whole, as
`growth_significance --test` reads it (the table `growth_analysis --test` writes holds one
position per level, too few for a dose-response fit), and writes under
`Growth_rates_analysis/Verifications/<scope>/growth_model/`; with no full table it stops and says
so. `--force` changes nothing here: the stage never reuses an earlier fit, so it
refits on every run. **`--positions` narrows the stage's fit**: `positions.selected` (which
`--positions` sets for one run) picks the rows of each scope's `growth_data.csv` that are fitted,
before the sparse and coupled gates, and the fit is rewritten in place from those alone (see
[[CLI Common Flags]] → *`--positions` on an analysis replaces; it does not patch*). When the
selection leaves a position of the table out, the message says *Narrowed by positions.selected
(--positions) to …*, `details.positions_selected` lists the positions fitted, and the scope's
records (`_job.json`, `_growth_model_run.json`, `_growth_model_skipped.json`) keep them, so
`friendchip verify growth_model` and `friendchip status` read a fit from another selection as
stale. A selection naming every position of the table records nothing. A selected position the
table does not hold is named in the message and in `details.positions_without_data`; a selection
naming no position of the table stops the stage with exit code 1 before anything is removed.
To leave a position out of every run instead, declare it in `growth_analysis.excluded_positions`.
**The command below is never narrowed**: `friendchip growth-model` on a study, with `--base-dir`,
or on a table by path fits every row, whatever an experiment's `positions.selected` says.

It fits the metrics `growth_significance.metric` names (default `both`; the webapp's *Significance
metric*), reads the experiment type from `growth_significance.expt_config` (then
`general.experiment_type`, then the sample sheet), so the fit and the significance tests describe
the same data, and always uses the MIC threshold `0.01`. To fit another metric or threshold, change that key or run the command below
with `--metric` / `--mic-threshold`. A metric column an interface scope's table does not carry
(the cell-number rate is whole-chamber only) skips that scope with the reason in the stage report,
exit code 0; the same column missing from the whole chamber's table fails the stage.

Being a registry stage is what puts it in every generated pipeline script, so a batch rerun of
many experiments writes their `growth_model/` output.

`friendchip growth-model` (hyphen) is the path-driven form documented below — it takes
`--base-dir` or `--growth-data` rather than a config, and is how you fit a study. On a table inside
an experiment (a `friendchip_config.json` up to `EXPERIMENT_CONFIG_LEVELS_UP` directories above it) it reads that config the way
the stage does: the same no-dose skip, the same experiment type, the experiment's own replicate gate
and `dose_splits`.

The growth-rate summary figures (`normalized_growth_rates_*` and every `multi_*`) are written beside
the fits. The stage writes them to `<scope>/growth_model/<split>/`, one set per analysis scope and
split, and so does `--base-dir` on a study aggregate, whose rows carry their scope. `--growth-data`
on one experiment's scope table writes to `<exp>/Growth_rates_analysis/growth_model/[<split>/]`
instead, with no scope directory, and takes the scope from the table's directory into every file
name (`greulich_model_results_positive_only_interface_10um_starveddrug.csv`), so two scopes fitted
this way sit side by side. It never writes into the stage's `<scope>/growth_model/`: a table
with a `scope` column sent there with `--output-dir` (an experiment's analysis directory), or
sitting in an analysis directory, is refused with exit code 1 and nothing written or removed. A
table with no scope (no `scope` column, not in a scope directory) whose fit would be written into
an experiment's analysis directory (by default, one sitting there; or one sent there with
`--output-dir`) is refused the same way: its fit would share that `growth_model/` and remove the
scope tables' fits in a split without a dose. Give a scope's own table, or an `--output-dir`
outside the analysis directory; only where the fit goes counts, so a table sitting in an analysis
directory is fitted into another directory. See [[Analysis Growth Model]] → *Where each figure
lands*.

The `multi_*` figures need two or more replicates (acquisitions) and the normalised ones a drug-free
group; a rerun that cannot draw them removes the earlier run's copies of its own names.

A run that fits nothing for a metric removes that metric's earlier outputs instead of leaving
them beside the skip. This happens when every acquisition is judged untrustworthy by data_quality,
every row is a sparse channel or declared excluded, or the grouping axis is not a dose. With
`--base-dir` on a study, an interface scope whose rows carry no value of the metric is skipped this
way too, and the command prints it with the reason. The
`greulich_*`, `mic_per_channel_*`, `normalized_growth_rates_*` and `multi_*` files of that metric
and scope go from `growth_model/` and every split folder in it. So do the files of a split the table
no longer holds (the root's once the table is split, the split folders' once it is not), and, with
`--base-dir` on a study, those of a scope the aggregate no longer carries. On one experiment a split
its config still lists in `splits.split_ranges` is kept even when the table lacks it, since a run
narrowed by `growth_analysis.selected_splits` leaves it out of the table. The log says how many it
removed and why. The other metric's files and anything else in the folder are not touched.

### Flags

You must give **exactly one** of `--base-dir` or `--growth-data`.

| Flag | Type | Default | What it does |
|---|---|---|---|
| `--base-dir <path>` | path | — | Study root containing `unified_growth_data.csv` (multi-experiment). |
| `--growth-data <path>` | path | — | One table: an experiment's scope table (`<exp>/Growth_rates_analysis/<scope>/growth_data.csv`, its scope then in every file name) or a `unified_growth_data.csv`. A table whose fit would be written into an experiment's analysis directory is refused when it has no scope, and an aggregate whose `<scope>/growth_model/` would be an experiment's is refused too (above). |
| `--cm-csv <path>` | path | none | A dose table, only needed if the growth-data file lacks a dose column (format below). An explicitly named file always wins over a `cm_concentrations.csv` in `Growth_rates_analysis/` (for a scope table) or beside the table (for any other), and over an experiment whose config binds no numeric dose (the command then fits instead of skipping). |
| `--expt-config <ProtAux\|AuxProt\|AuxAux\|AuxAuxSwapped>` | choice | declared | Which channel carries which cell type: `ProtAux` prototroph on GFP, `AuxProt` on mCherry, `AuxAux`/`AuxAuxSwapped` two auxotrophs (the first by strain name on mCherry/GFP). Default: what the experiment or the aggregate declares (below); without either, green/red *role not declared*. On an aggregate with the identity columns the cell types and labels come from those instead (below), and the preset only supplies the colour of a type whose rows carry no `identity_colour` and the marker of a type that is neither prototroph nor auxotroph. |
| `--metric <both\|growth_rate\|growth_rate_all_windows>` | choice | `both` | Which growth trajectory to fit. `both` fits the positive-only (`growth_rate`) and signed (`growth_rate_all_windows`) metrics into ONE directory, separated by a `positive_only` / `all_windows` filename token. See [[Analysis Growth Rate Metric]]. |
| `--mic-threshold <float>` | float | `0.01` | MIC inhibition threshold as a fraction of the drug-free growth rate. `0.01` = 99% inhibition. |
| `--output-dir <path>` | path | the base directory, or the table's analysis directory | Stands in for the study or experiment directory: fits and their summary figures go to `<path>/[<scope>/]growth_model/`, the `<scope>/` level only for an aggregate whose rows carry a scope. Nothing is written outside it. A directory named like a scope (`whole_chamber`, `interface_10um`, …) is refused: in an experiment, its `growth_model/` is the stage's. So is an experiment's analysis directory, for a table with no scope or one with a `scope` column (above); a table with no scope sitting in an analysis directory is fitted into this directory instead. |

**The `--cm-csv` file** is the layout of the legacy `cm_concentrations.csv`: one row per position,
a `Pos` (or `position`) column and a numeric dose column called `Cm`, with a zero among the doses.
Also accepted: `cm_concentration`, `level`, and the study aggregate's column for the default factor,
`chloramphenicol_concentration`. <!-- wiki-term-exempt: real column name -->
Positions are matched on their number, so `Pos01` and `1` name the same position. A file with no
`Pos` or `position` column fails the fit (`Growth model failed for <metric>: 'position'`). A dose
column under any other name is merged and then not used, so the fit falls back to the experiment's
sample sheet, or stops with *The growth data carries no dose column*. The file is read only when the
growth table lacks that aggregate column. An experiment's `growth_data.csv` has no dose column, so
there it is always read; a study aggregate on the default factor has the column, and the file is
ignored.

`--expt-config` is rarely needed. On a table inside an experiment the type is read as the stage
reads it: `growth_significance.expt_config`, then `general.experiment_type`, then the sample sheet
(a config that contradicts the sheet is warned about, and the config wins). With `--base-dir`
pointing at a study, which has no config, it is read from the aggregate's `expt_config` column
(written by `aggregate` from each member's own declaration). An explicit `--expt-config` overrides
both. A study whose members disagree keeps the generic palette.

**A study is fitted per cell type, not per channel.** Rows carrying the identity
`friendchip aggregate` stamps (`identity_label`) are grouped by it, so a member imaged with the
pair swapped (the prototroph on mCherry) feeds the prototroph's fit instead of the other members'
mCherry auxotroph. The results table then has a `cell_type` column (`Prototroph`, `Auxotroph 1`
…) where an experiment's has `channel`, and the figures label, colour and mark each curve by its
cell type. An experiment's `growth_data.csv`, or an aggregate built before the identity columns,
is fitted per channel. On a study with one pairing throughout, the two groupings give the same
numbers. A cell type the record does not bind (`GFP (role not declared)`) is drawn in its
fluorophore's colour under any `--expt-config`, never in the colour the preset gives a role.

**An experiment or study grouped by another factor than the dose is fitted per level of it.** When
an experiment (or a study's members) binds `analysis.factors.group_by` to one factor (a medium) and
`analysis.factors.dose` to another (an antibiotic), and its positions (the study's rows) hold more
than one level of the first, each (channel or cell type, level) gets its own dose-response: one curve per medium, normalised to
that medium's own dose-0 mean, and no curve across the media. The results table keeps one row per
curve, with the cell type (or channel) in its first column and the grouping factor and level
beside it (`axis_factor`, `level`); the figures name each curve `Prototroph [Medium: M9]`, in its
cell type's colour, with a line and marker per level. The rule reads only the factors' names, so
any second factor splits the curve, a numeric one (an inducer) as much as a medium. An experiment
or study on one level, an ungrouped one, and one whose two roles bind the same factor are fitted
as before. A row with no level in a study that splits is refused, naming its member (exit 1); an
experiment whose sheet gives some positions no level of the factor is refused, naming them (exit
1). In one experiment a position declared excluded (`growth_analysis.excluded_positions`) is not
counted: it leaves every per-level fit anyway, so a blank level on it is no refusal, and a level
only it carries adds no curve. Phase, never fitted, is not split. The warehouse keeps the levels apart too
(`v_ic50_across_dates`, [[Command growth-database]]).

### The dose axis

The dose is whatever the experiment binds to `analysis.factors.dose` — it does **not** have to be
called Cm. On a study it is each member's binding too: `friendchip aggregate` records it on every
row (`dose`, and the factor's name in `dose_factor`, beside the grouping factor's `level` /
`axis_factor`), and this command fits that column, so an `Antibiotic_uM` study is fitted and its
figures are labelled after the dose the data actually varied, whatever the members group by. A
study on the default `Cm` factor works the same way. On a study:

- members that bind **different** dose factors are refused, naming each member's factor (exit 1):
  one curve through two treatments is not a dose-response;
- a member that binds **no** dose skips the fit at exit 0 with the single-experiment reason, *no
  numeric dose axis is bound*, naming that member;
- a member that binds a dose but has no level for a position is refused, naming the positions.

An aggregate written before 2026-11-22 has no `dose` / `dose_factor` columns. It is still read: its
grouping factor is fitted as the dose, which is right only where every member binds `group_by`
and `dose` to one factor, and the command says so. Re-run `friendchip aggregate` to fit the
members' dose.

**A Greulich fit needs an ordered numeric axis *with a zero*** — every curve is normalised to the
zero-dose mean, and the model is a monotone inhibition curve. Two axes therefore cannot be fitted,
and both are skipped **with a stated reason in the log** rather than silently:

- a **categorical** axis (a medium name, a strain pairing) — no order, no zero;
- a **numeric axis with no zero level** (e.g. 5/10/20 µM) — no baseline to normalise to.

In single-experiment mode the per-position **values** come from the `dose` binding too, never
from `analysis.factors.group_by`, so a config binding the two roles to *different* factors —
`group_by = Medium`, `dose = Antibiotic_uM` — fits the dose column; see [[Analysis Growth Model]] → *…and it is the `dose`
binding that is fitted*. A **study** of such members fits the dose column as well, through the
aggregate's `dose`.

On a **study root** (`--base-dir`) there is no experiment config beside the aggregate, so
`analysis.factors.dose_splits` is read from each contributing member through the `source_file`
column `aggregate` writes. Members that disagree about a split are refused for that split with a
stated reason, never averaged. See [[Analysis Growth Model]] → *On a study, the declaration comes
from the members*.

Any numeric bound factor with a zero — `Antibiotic_uM` as much as `Cm` — is a dose this command
fits. See [[Experiment Factors]].

### Fixed numbers

The MIC search range and how far up `--growth-data` looks for an experiment's config are module
constants, checked against the code:

| Constant | Value |
|---|---|
| `friendchip.runners.growth_model._MIC_SEARCH_MULT` | 10 (× the top dose) |
| `friendchip.cli.main.EXPERIMENT_CONFIG_LEVELS_UP` | 3 (directories) |
