# Analysis: Lineage Selection (Nozoe–Kussell–Wakamoto)

**Stage:** `lineage_selection` · **Env:** `bioio` · **Output:** `Growth_rates_analysis/whole_chamber/lineage_selection/`

Measures **selection acting on phenotypic states within a growing colony**, with the
Nozoe–Kussell–Wakamoto (NKW) framework. Do faster-growing (or brighter) cells leave more descendants than
the other cells of the same colony?

> **Read *Critical geometry caveat*, under Reference, before you use this on microfluidic data.** On a
> chamber that fills the field of view (FOV) the method does not apply, and the stage says so.

## What you do with it

You have an experiment's lineage tables. You want to know whether, within one chamber, cells with a given
phenotype leave more descendants, and whether that changes with the grouping factor.

- Check the geometry first. The method needs a colony with empty borders. On a chamber filled to its edges
  every row reads `applicable = False`: the method does not fit the experiment.
- Run `growth_analysis` first, then the `lineage_selection` stage ([[Analysis Stage Commands]]). The stage
  writes a folder per split.
- Read each split on its own. Splits are sequential medium switches, never pooled.
- Open `lineage_selection_summary_whole_chamber[_<split>].csv` first. For each channel, level and phenotype,
  read `applicable`, then `division_metrics_status`, then `selection_strength_kl` and
  `selection_differential` with their 95% half-widths and `n_positions`.
- With reporters (`acquisition.fluorescence_is_expression`), each reporter is analysed against four
  backgrounds. Read them together (*How to interpret* 3).

## Reading the figures

Each name ends `_whole_chamber[_<split>].png`. A figure's foot caption names the positions left out and the
levels refused for their division links.

| Figure | What it shows | How to read it |
|---|---|---|
| `lineage_selection_strength_vs_<axis>` | Selection strength `S_KL` ± its 95% half-width against the level, both channels, one panel per phenotype | 0 is no selection. Each level has its own bins: compare levels on the differential. A "Not applicable" placeholder means that every group of the split was refused |
| `lineage_selection_differential_vs_<axis>` | Selection differential `Δ⟨s⟩` ± its 95% half-width against the level, with a zero line | Above zero, the ancestors of the cells present at the window's end had higher values than a cell followed forward. Units are the phenotype's own (h⁻¹ for growth) |
| `lineage_fitness_landscape_<channel>_<phenotype>` | Fitness landscape `h(s)` against the phenotype value, one line per level | Above 0, a value is over-represented among the survivors' ancestors. A break in the line is a bin that is empty in either distribution |
| `lineage_selection_distributions_<channel>_<phenotype>` | The retrospective (solid) and chronological (dashed) distributions, one colour per level | How far the two have parted. The tails beyond the bins are not drawn |

The two `_vs_<axis>` figures need a numeric axis. With a categorical one they are not drawn, and the log
says so.

## How to interpret

1. **`applicable = False` is not "no selection".** The method could not be applied: the chamber was filled
   to its edges, or its boundary could not be tested (`na_reason`).
2. **`S_KL` > 0 with a positive `Δ⟨s⟩` for growth** means that faster cells leave more descendants. That is
   the usual result in an expanding colony. The landscape gives the shape: linear (more is always better),
   saturating, or with a peak.
3. **For a fluorescence phenotype, ask the same**: is a brighter or a dimmer state favoured? No reporter
   background is established as right, and a result that holds under one alone is not established. There is
   no bleed-through correction.
4. **Compare levels on `Δ⟨s⟩`.** The `S_KL` values of two levels are measured on different bins
   (*What the bins leave out*, under Reference).
5. **Read `division_metrics_status` before you compare levels.** A `refused` level has no numbers, because
   too many of its tree's links are tracker artefacts. An `ok` level can still hold some, and they bias
   its numbers the same way, more weakly. `division_keep_fraction` says how large that share is.
6. **Few colonies give wide bars.** With two colonies the 95% half-width is 12.71 × the standard error.
   `n_positions` says how many contributed, and the `n_positions_excluded_*` columns say why the others did
   not.

## Next step

- The growth rate behind the growth phenotype: [[Analysis Growth Analysis]] and
  [[Analysis Growth Rate Metric]].
- The division check this stage shares, and division-based views of the same cells:
  [[Analysis Single-Cell Physiology]].
- Whether the lineage tables can be trusted at all: [[Analysis Data Quality]].
- The reporter backgrounds: [[Pipeline Stage Commands]] → *When fluorescence measures expression*.

## Background

### What question it answers

*Within one chamber, do cells with a given phenotype leave more descendants than the other cells?* Suppose
that faster cells make up more of the population's ancestry at the end of a window than a cell followed
forward in time would. The population is then selecting on growth rate. The stage measures how far the two
views differ (`S_KL`), how far selection moves the phenotype's mean (`Δ⟨s⟩`), and which values it favours
(`h(s)`).

### Where the method comes from

Nozoe, Kussell & Wakamoto (2017), *PLoS Genetics*, "Inferring fitness landscapes and selection on
phenotypic states from single-cell genealogical data". The method compares two ways of sampling a lineage
from the same tree:

- **Chronological** (forward in time): follow one cell from a founder and pick one daughter at random at each
  division, whatever descendants it leaves. Every founder's lineage weighs the same. This is what a typical
  cell experiences.
- **Retrospective** (backward from survivors): weight each track by its number of surviving descendants. This
  over-represents the ancestors of successful lineages.

Under positive selection for a phenotype, the retrospective distribution shifts toward it.

**An adaptation of the paper, not its estimator.** The two samplings are Nozoe et al.'s. The rest are
FriendChip's choices:

| | The paper | FriendChip |
|---|---|---|
| Selection strength | the symmetric (Jeffreys) divergence per unit time (Eq 9) | the divergence in one direction, not divided by the window length; one of the measures the framework admits (S1 Text p. 5) |
| Retrospective weight | each end cell equally | a track's leaf count; a lineage may die inside the window |
| Difference measure | S[x], the difference between the fitness landscape's retrospective and chronological means (Eq 7) | the "selection differential", a difference in the phenotype itself |
| Fitness landscape | a rate, h(x) = Λ + (1/τ)·ln(P_rs(x)/P_cl(x)) over a window of length τ (Eq 5) | the bare log-ratio ln(p_retro/p_chrono): 0, not Λ, where the two distributions agree |
| Bins | α·IQR wide (α 0.3–0.4, chosen for stability) | `n_phenotype_bins` equal-width bins per group. `S_KL` falls toward 0 as bins widen |

### Why it is used here

- **The genealogy is already there.** Every track in the lineage table names its mother.
- **It separates two kinds of change.** A level's growth can change because every cell responds, or because
  some cells leave more descendants than others. A chamber's mean growth rate cannot tell these apart.
- **It takes any per-track phenotype**: growth, the optional intensity, and reporter expression.
- **Its key assumption needs checking.** "Absent at the end" must mean "left no descendants", and that holds
  only for an isolated colony with empty borders. The stage therefore ends each colony's window at its first
  contact with the field's edge, and refuses a colony without an interior period.

### The mathematics

**Notation**, for one colony (one position × channel) and its window of frames up to T\*:

- i = a track, and sᵢ = its phenotype: the mean over its cell-frames up to T\*, with post-jump rows left out.
- F = the number of founders, the tracks whose mother is not in the window.
- bⱼ = the number of daughters of track j inside the window.

```
Window end      T* = the last observed frame before more than 1% of a frame's cells have their
                     centroid within boundary_margin_um (5 µm) of a crop edge
                     (fewer than 10 observed frames before it: no interior period, colony refused)

Weights         w_chrono(i) = (1/F) · Π over the ancestors j of i of (1/bⱼ)
                w_retro(i)  = the number of leaves in i's subtree still present at T*
                              (a track with no daughter that ends before T* counts 0)
                both normalised to sum to 1 over the colony's tracks

Distributions   p_chrono, p_retro = histograms of sᵢ weighted by w_chrono and w_retro,
                each renormalised over the tracks that fall inside the bins
Bins            n_phenotype_bins (20) equal-width bins from the 1st to the 99th percentile
                of the level's per-track values

S_KL            Σ over bins of p_retro · ln(p_retro / p_chrono)
                (10⁻⁹ added to every bin of both distributions, which are then renormalised)
Δ⟨s⟩            Σᵢ w_retro(i) · sᵢ  −  Σᵢ w_chrono(i) · sᵢ          (every track, no bins)

Per level       S_KL and Δ⟨s⟩: the mean over the n contributing colonies
                ± t₀.₉₇₅,ₙ₋₁ · SD/√n         (NaN when n = 1)
Landscape       p̄ = the mean over colonies of each colony's histogram
                h(s) = ln(p̄_retro / p̄_chrono)  per bin, blank where either is 0

Λ               ln(N(T*) / N(first frame)) / (hours between those two frames)
```

### What it cannot tell you

- **Anything on a chamber filled to its edges.** There, a cell absent at T\* may have left the field.
- **Why a phenotype is selected.** Selection here is an association, not a cause. A phenotype that follows a
  cell's place in the chamber can show selection that belongs to the place. The chamber has a single opening
  onto the medium channel, and a cell's depth is its distance from it.
- **The paper's own numbers.** The divergence is one-directional and not per unit time.
- **Anything where the tree's links are mostly tracker artefacts.** Every division from founder to leaf must be
  real, and errors compound along a chain (*Division links*, under Reference).

## Reference

### What it reports

Per channel, level and phenotype:

| Quantity | Meaning |
|---|---|
| **Selection strength** `S_KL` | the Kullback–Leibler divergence D_KL(retro ‖ chrono): how far the survivors' distribution differs from the forward one. 0 = no selection |
| **Selection differential** `Δ⟨s⟩` | the mean phenotype of the retrospective distribution minus that of the chronological one, in the phenotype's own units |
| **Fitness landscape** `h(s) = ln(p_retro/p_chrono)` | the log-ratio at each phenotype value |

| `phenotype` | What it is | When it is analysed |
|---|---|---|
| `growth` | each track's mean sliding-window growth rate (h⁻¹) over the window | always |
| `intensity` | each track's mean `intensity_mean` | `lineage_selection.intensity_phenotype` is on (off by default). Never with `acquisition.fluorescence_is_expression`, where `intensity_mean` is Phase brightness |
| `expression_<channel>_minus_gap`, `expression_<channel>_minus_outside`, `expression_<channel>_minus_local`, `expression_<channel>_minus_band` | each track's mean reporter reading minus that background | `acquisition.fluorescence_is_expression` is on; all four, for each reporter |

**The interval.** `S_KL` and `Δ⟨s⟩` are means over the contributing colonies ± the Student-t quantile (n − 1
degrees of freedom) × the standard error. The multiplier is 12.71 at n = 2, 4.30 at n = 3 and 2.78 at n = 5.
A row needs `lineage_selection._MIN_POSITIONS` contributing colonies.

**What the bins leave out.** The bins span the 1st to 99th percentile of the group's per-track values, or their
full range when those two percentiles coincide.

- A track outside them counts in neither `S_KL`, `h(s)`, `p_chrono` nor `p_retro`. `Δ⟨s⟩`, `mean_retro` and
  `mean_chrono` use every track.
- The edges are set per level. Two levels' bins differ in width, and each `S_KL` is measured on its own grid.
- A bin that is empty in either distribution has no `h(s)`: the table cell is empty and the figure's line
  breaks. `S_KL` adds a floor of 10⁻⁹ to every bin, and an empty bin does not make it infinite.
- A phenotype with no spread at all gets no row.

#### Output files

In `whole_chamber/lineage_selection/[<split>/]`. An experiment without splits has no split folder and no split
in its names.

| File | What it holds |
|---|---|
| `lineage_selection_summary_whole_chamber[_<split>].csv` | one row per channel × level × phenotype (columns below) |
| `lineage_selection_landscape_whole_chamber[_<split>].csv` | one row per channel × level × phenotype × bin: `phenotype_bin` (the bin centre), `p_chrono` and `p_retro` (the average of the colonies' own normalised histograms, each colony weighing the same), `fitness_h`. Only groups with numbers; no file when the split has none |
| `lineage_selection_strength_vs_<axis>_whole_chamber[_<split>].png` | `S_KL` against the level, numeric axis only |
| `lineage_selection_differential_vs_<axis>_whole_chamber[_<split>].png` | `Δ⟨s⟩` against the level, numeric axis only |
| `lineage_fitness_landscape_<channel>_<phenotype>_whole_chamber[_<split>].png` | `h(s)` against the phenotype, one line per level; written with the landscape table |
| `lineage_selection_distributions_<channel>_<phenotype>_whole_chamber[_<split>].png` | the two distributions per level; written with the landscape table |

**The placeholder.** When every group of a split is refused, for its geometry or for its division links, each of
the two vs-axis figures reads "Not applicable for this experiment" with the reason. When only some groups are
refused, the figures are drawn without those levels.

#### The summary's columns

The level column is named after the grouping factor: `cm_concentration` on the default axis or with nothing
bound, the factor's own name otherwise, `pooled` on a pooled run.

| Column | How it is built |
|---|---|
| `selection_strength_kl`, `selection_differential` | the mean over the contributing colonies |
| `selection_strength_kl_ci95`, `selection_differential_ci95` | the 95% half-width of that mean; blank with one colony |
| `mean_retro`, `mean_chrono` | the mean phenotype under the retrospective and the chronological weights, averaged over the contributing colonies |
| `n_tracks`, `n_leaves` | **totals** over the row's colonies: tracks; tracks with no daughter that are still present at T\* |
| `n_founders` | **median over track rows** of each colony's founder count, cut to a whole number |
| `population_growth_rate` | **median over track rows** of each colony's Λ |
| `analysis_end_frame` | **median over track rows** of each colony's T\*: the window end that ran, not the setting of the same name |
| `n_frames_used`, `window_fraction` | **medians over track rows**: observed frames up to T\*; (T\* − first frame) / (last frame − first frame) |
| `window_mode` | the **most common** value over track rows (*Critical geometry caveat*) |
| `applicable`, `na_reason` | whether the geometry allows a measurement, and why not |
| `n_divisions`, `n_divisions_checked`, `n_divisions_validated`, `division_keep_fraction` | the trees' recorded divisions; those checked; those that passed; validated ÷ checked (*Division links*) |
| `reference_level`, `reference_keep_fraction` | the level the keep fraction was judged against, and its keep fraction |
| `division_metrics_status`, `division_status_reason` | `ok`, `refused`, `unassessed` or `unvalidated`, with the reason in words |
| `bleed_through_correction` | `none`, on the rows of an expression phenotype only |

- The first six columns are blank on a row that is not applicable or refused.
- Do not combine columns as if they were per colony. `n_leaves / n_founders`, for one, is not a per-colony
  ratio.
- `n_tracks`, `n_leaves`, `n_founders` and the window columns describe the (channel, level) group. They cover
  its colonies past the sparse, coupled, declared and geometry gates. Where `applicable = False`, they also cover
  the colonies refused for their geometry.

**Which colonies a row rests on.** `n_positions_requested` is the sum of the other counts:

| Column | Colonies |
|---|---|
| `n_positions` | that contributed to the estimate |
| `n_positions_requested` | read for this channel and level |
| `n_positions_excluded_geometry` | refused for their geometry (`full_fallback` or `unchecked`) |
| `n_positions_excluded_no_weights` | without a usable phenotype or weights |
| `n_positions_excluded_sparse` | below `growth_analysis.min_cells_per_frame` (default 20, `0` = off) tracked cells per frame (`cells_per_frame_median` in the whole chamber's `growth_data.csv`) |
| `n_positions_excluded_coupled` | left out only because the partner strain at that position is below the threshold, in a declared dose split ([[Analysis Growth Analysis]] → *A pair leaves together*) |
| `n_positions_excluded_declared` | at a position in `growth_analysis.excluded_positions`, both channels ([[Analysis Growth Analysis]] → *A position you exclude*) |
| `n_positions_excluded_reporter` | at a position in `acquisition.reporter_excluded_positions`: out of the expression phenotypes only, 0 on the growth rows ([[Pipeline Stage Commands]] → *A position whose reporter readout is wrong*) |
| `n_positions_excluded_divisions` | with usable weights, at a level refused for its division links |

The log, the stage message and `details` name them: `details.sparse_excluded`, `details.coupled_excluded`,
`details.declared_excluded` and `details.reporter_excluded`, the last two with your reasons. Without a
`growth_data.csv` the sparse gate cannot run, and `details.sparse_gate_notes` says so.

### ⚠️ Critical geometry caveat

NKW selection **assumes an isolated, expanding microcolony with an interior period**, such as an agar pad with
empty borders. There, "absent at the end" means "left no descendants". A microfluidic growth chamber usually
**fills the field of view**, and cells leave it by **emigration**. Counting an emigrant as a non-survivor makes
any non-zero `S_KL` a **censoring artefact, not selection**.

**The window.** Each colony's window ends at T\*, the last *observed* frame before more than 1% of a frame's
cells have their centroid within `boundary_margin_um` of an edge of the cropped field. What happens next is the
colony's `window_mode`:

| `window_mode` | Meaning | Colony |
|---|---|---|
| `full` | the colony never reached the edge band | used |
| `boundary` | the window was cut, by the edge band or by `analysis_end_frame` | used |
| `full_fallback` | fewer than 10 observed frames came before the first contact: no interior period | refused, `na_reason = "fov_filling_geometry"` |
| `unchecked` | the boundary could not be tested: no crop rectangle, no centroid columns, or `boundary_margin_um` ≤ 0. `validate` also refuses a position with no crop | refused, `na_reason = "boundary_unchecked"` |

- **The gate is per colony.** Each position is admitted or refused on its own, before it contributes anything.
- **A group with no usable colony keeps its row**, with `applicable = False` and blank numbers. A group with
  usable colonies, but fewer than a row needs, gets no row for that phenotype, only a log line.
- **On a chamber that fills the field of view, expect every group to read `applicable = False`.** On agar-pad
  geometry the analysis runs normally.

### Division links: the refusal

Every link of a lineage tree is a recorded division, and some are tracker artefacts. A chain of n divisions,
each real with probability p, is real with probability pⁿ. Where p changes with the grouping factor, the
selection numbers carry a bias that moves with the dose.

Per split, the stage checks each colony's divisions against lineage's mask stack
(`segmentations_strack.h5`). The three criteria are those of
[[Analysis Single-Cell Physiology]] → *Division validation*. The thresholds, the reference level and the four
statuses are those of *The refusal* on the same page. What
is this stage's own:

- **Which divisions count.** Those the tree links: each mother with a daughter inside the window up to T\*, every
  segment included. They are pooled over the colonies past the sparse, coupled and declared gates, whatever their
  geometry. `single_cell_analysis` counts pre-jump rows only and leaves out each split's first frames, and its counts for
  the same level can differ.
- **`refused`**: the row stays, with every number blank, no landscape and no point on the figures. The row is
  written even with fewer colonies than a row needs.
- **`unassessed` and `unvalidated`**: the numbers stay, and nothing judged their links.

| Where it is said | What it holds |
|---|---|
| the stage message, `details.division_refused` | the levels refused, per split (an unsplit run's under `root`) |
| `details.division_unvalidated` | the levels whose divisions could not be checked |
| `details.division_status` | every level's status, keep fraction and reason |
| the figures' foot caption | the refused levels that the figures would otherwise show. One already refused for its geometry is named only in the message and `details` |

### Which rows the forest is built from

`growth_analysis` cuts a track into segments where its area jumps. This stage builds its tree from **every**
segment, because a mother left out of the table would turn each of her daughters into a founder. The phenotype is
read only before the first jump, because a post-jump mask can be two merged cells. A track that is entirely
post-jump keeps its place in the tree and contributes no phenotype.

### Config

Every key is in the `lineage_selection` section. The webapp sets the first five in Pipeline Settings → *Growth
Visualization & Statistics* → *Lineage selection*.

| Key | Default | Effect |
|---|---|---|
| `lineage_selection.n_phenotype_bins` | `20` | Equal-width bins of the distributions and of the landscape. A value below 3 runs as 3 |
| `lineage_selection.min_tracks_per_group` | `50` | A channel × level group with fewer in-window tracks is skipped and has no row. A value below 1 runs as 1. `--test` uses `lineage_selection._TEST_MIN_TRACKS_PER_GROUP` |
| `lineage_selection.boundary_margin_um` | `5.0` | The edge band, in µm, that ends a colony's window. At or below 0 every colony is `unchecked` and every group is not applicable |
| `lineage_selection.analysis_end_frame` | blank | An absolute frame number that caps each colony's T\*, moved back to the last observed frame. It can shorten a window, never lengthen one, and never makes a refused colony applicable |
| `lineage_selection.intensity_phenotype` | `false` | Adds the `intensity` phenotype. Ignored under `acquisition.fluorescence_is_expression` |
| `lineage_selection.time_between_images_min` | `5.0` | Minutes per frame for Λ, used when `Tiff/_frame_times.json` does not time both ends of the window. `growth_analysis.time_between_images_min` is used only when this key is blank. The webapp's *Frame interval* (Pipeline Settings → Growth analysis) saves its value to both keys and replaces a different one typed here. `friendchip configure` fills both from the raw file |
| `lineage_selection.expt_config` | blank | The preset of the figures' channel colours and legend names (`ProtAux`, `AuxProt`, …), set with the webapp's *Cell types* control. Blank uses `general.experiment_type`, then the sample sheet. No number changes |

### Notes

**When the stage fails (exit code 1)**

- No `source_directory`, a setting or exclusion it cannot read, or two declared splits that would share a
  folder.
- No tracking output, or a `positions.selected` that names no tracked position.
- A grouping axis it cannot resolve, or a level for only some positions.
- A lineage table built with `lineage.skip_cell_props` on: turn the key off, then run `lineage` and
  `growth_analysis` again.
- A lineage table without a reporter's columns: run `lineage` and `growth_analysis` again.
- A split not yet cut from the whole-movie lineage, or an outdated cut: run `growth_analysis` again.
- No lineage forest in any split, or no row in any split (too few tracks or colonies, or all left out by the
  gates). A single split without a row writes no file.
- **A position whose lineage table cannot be read.** The others are still analysed, and the split writes no
  `_job.json`. The message and `details.failed_positions_by_split` name the position.

**The record.** Each split's `_job.json` lists the files written and holds a fingerprint of what they were made from
(*Which splits a re-run redoes*, below). `verify` expects the summary, the strength figure on a numeric axis, and a
record that still matches. A re-run of the lineage or of the growth fit makes the output stale. A record without
the key `view`, from an older FriendChip version, is checked against what it holds, and the next run analyses its
split once more.

**`--positions` narrows this stage.** `positions.selected`, which `--positions` sets for one run, picks the
positions read, and every table and figure is rebuilt from those alone.

- The message says *Narrowed by positions.selected (--positions) to …*, and `details.positions_selected` lists the
  positions. `verify` and `friendchip status` call the output stale under a config that selects others.
- A selected position without lineage rows is named in `details.positions_without_data`.
- `--test` reads the first `lineage_selection._TEST_MAX_POSITIONS` of the selected positions, and keeps a row from
  `lineage_selection._TEST_MIN_POSITIONS` contributing colonies.

**One channel is enough.** A single-channel experiment gets that channel's numbers.

### Which splits a re-run redoes

A split whose outputs are current is kept, and only the others are analysed again. The log says which, and why:

- `Skipping lineage selection, split 'starved' — complete`
- `Running lineage selection, split 'starveddrug' — inputs changed`

The stage message counts the kept splits (`1 of 2 split(s) unchanged since the last run, outputs kept`), and
`details.splits_reused` names them. The message and the report cover a kept split as they did in the run that
analysed it, its refused levels included.

A split is redone when a file its record lists is gone, or when any of this differs:

| What | When it changes |
|---|---|
| The split's own files | A position's `_updated.csv`, mask stack or track stack was rewritten (by name, size and modification time), appeared or went |
| The positions | Another `positions.selected`, or a position with new tracking output |
| The levels | A position moved to another level, or the groups follow another column of the sample sheet |
| What was left out | `growth_analysis.min_cells_per_frame`, `growth_analysis.excluded_positions` or its reasons, `analysis.factors.dose_splits`, or a chamber of **this** split that crossed the cell count |
| The clock | The frame interval, or the acquisition times in `Tiff/_frame_times.json` |
| The chamber | A crop's size, the measured back wall, or a crop or stabilisation rectangle that moves the opening |
| The other settings | Every `lineage_selection` key in the table above, the pixel size, the channels, the reporter exclusions |
| The figures' look | A channel's colour or name, or a chamber's shown name |

These splits are redone too:

- a split in which a position could not be read last time;
- a split without a row, because it leaves no record;
- every split under `--test` and `--force`. Use `--force` after changing the code that writes these files.

A change to another split's rows in the sample-wide tables does not redo this one.

### Constants

The fixed counts named above, checked against the code:

| Constant | Value |
|---|---|
| `friendchip.runners.lineage_selection._TEST_MAX_POSITIONS` | 2 (selected tracked positions a `--test` run reads) |
| `friendchip.runners.lineage_selection._TEST_MIN_TRACKS_PER_GROUP` | 4 (in-window tracks a channel × level group needs under `--test`, in place of `min_tracks_per_group`) |
| `friendchip.runners.lineage_selection._MIN_POSITIONS` | 2 (contributing colonies a (channel, level, phenotype) row needs) |
| `friendchip.runners.lineage_selection._TEST_MIN_POSITIONS` | 1 (contributing colonies a row needs under `--test`, in place of `_MIN_POSITIONS`) |

## Edge cases

**Output from an older FriendChip version.** Re-run the stage to cure each of these.

| What you find | What it means |
|---|---|
| No `_job.json`, or an older `output_definition` | reads stale. An empty landscape bin may be written as a number, the half-widths may be 1.96 × SEM, and coupled colonies may be counted in `n_positions_excluded_sparse` |
| No `division_metrics_status` column | the division links were never judged |
| A `_job.json` without a `provenance` key | only its settings are checked, not its lineage tables |
| High `n_founders`, with low `n_leaves` and `n_tracks` | the tree was built from pre-jump rows only, and detached daughters counted as founders |
| Files at the `Growth_rates_analysis/` root | a layout no stage reads now |
