# Analysis: Lineage Selection (Nozoe–Kussell–Wakamoto)

**Stage:** `lineage_selection` · **Env:** `bioio` · **Output:** `Growth_rates_analysis/whole_chamber/lineage_selection/`

Quantifies **natural selection acting on phenotypic states within a growing colony** using the
Nozoe–Kussell–Wakamoto (NKW) framework. It asks: do faster-growing (or brighter) cells leave more
descendants — i.e. is there selection *within* the population for a phenotype?

> **Read *Critical geometry caveat*, under Reference, before using this on microfluidic data — on a
> FOV-filling chamber the method does not apply and the runner flags it as such.**

## What you do with it

You have an experiment's lineage tables and want to know whether, within one chamber, cells with a
given phenotype (faster growth, a brighter reporter) leave more descendants than the other cells,
and whether that changes with the grouping factor.

- Check the geometry first. The method needs a colony with empty borders; on a chamber filled to
  its edges every row comes back `applicable = False`, which says the method does not fit the
  experiment, not that there is no selection (*Critical geometry caveat*, under Reference).
- Run it after `growth_analysis`, whose `growth_data.csv` the sparse gate reads: the
  `lineage_selection` stage ([[Analysis Stage Commands]]) writes its tables and figures into
  `Growth_rates_analysis/whole_chamber/lineage_selection/`, a folder per split.
- Read each split on its own: splits are sequential medium switches, never pooled.
- Open `lineage_selection_summary_whole_chamber[_<split>].csv` first. Per (channel, level,
  phenotype) read `applicable`, then `division_metrics_status`, then `selection_strength_kl` and
  `selection_differential` with their 95% half-widths and `n_positions`.
- With reporters (`acquisition.fluorescence_is_expression`), each reporter is analysed against
  four backgrounds side by side; read them together (*How to interpret* 3).

## Reading the figures

Each name ends `_whole_chamber[_<split>].png`; *Output files*, under Reference, lists them with the
tables beside them. A figure's foot caption names the positions a gate or your declarations left
out, and the levels refused for their division links.

| Figure | What it shows | How to read it |
|---|---|---|
| `lineage_selection_strength_vs_<axis>` | `S_KL` ± its 95% half-width against the level, both channels, one panel per phenotype; numeric axis only | 0 is no selection. Each level's `S_KL` is measured on its own bins, so compare levels on the differential. A "Not applicable" or "Boundary not tested" placeholder in its place means every group of the split was refused |
| `lineage_selection_differential_vs_<axis>` | `Δ⟨s⟩` ± its 95% half-width against the level, with a zero line | Above zero, the ancestors of the cells present at the window's end had higher values than a cell followed forward; in the phenotype's own units (h⁻¹ for growth) |
| `lineage_fitness_landscape_<channel>_<phenotype>` | `h(s)` against the phenotype value, one line per level | Above 0, a value is over-represented among the survivors' ancestors. The shape says whether more is always better; a break in the line is a bin empty in either distribution |
| `lineage_selection_distributions_<channel>_<phenotype>` | The retrospective (solid) and chronological (dashed) distributions, one colour per level | How far the two have parted, which is what `S_KL` measures; the tails beyond the bins are not in them |

## How to interpret

1. **S_KL > 0 with positive Δ⟨s⟩ for growth** = faster cells leave more descendants — positive
   selection for growth rate (the expected default in an expanding colony).
2. **The fitness landscape h(s)** shows the *shape*: linear (more is always better) vs saturating vs
   non-monotonic.
3. **Intensity phenotype** (opt-in, `lineage_selection.intensity_phenotype`) asks the same of fluorescence — is a brighter/dimmer state favoured?
   Under `acquisition.fluorescence_is_expression` (one strain carrying reporters) `intensity_mean`
   is Phase brightness, so `intensity_phenotype` is overridden and never used: the phenotypes are
   growth plus, for each reporter, `expression_<channel>_minus_gap`,
   `expression_<channel>_minus_outside`, `expression_<channel>_minus_local` and
   `expression_<channel>_minus_band` (the per-track mean
   of the cell minus each background over the windowed frames, blanked after a jump like growth).
   All four subtractions are always analysed side by side because no background is established as
   right (see
   [[Pipeline Stage Commands]] → *When fluorescence measures expression*); the summary's
   `bleed_through_correction` column is `none` on those rows and each figure says so. A lineage
   table written before the reporter columns is refused (rc=1) rather than read as Phase
   brightness. The geometry caveat below still applies: on a FOV-filling chamber these rows are
   `applicable=False` like the rest.
4. **Compare across dose** — drug stress can change which phenotype is selected. `Δ⟨s⟩` compares
   directly; the `S_KL` of two levels are measured on different bin grids (*What the bins leave
   out*, under Reference), not at one common width.
5. **Read `division_metrics_status` before comparing levels.** A `refused` level has no numbers,
   because its tree's links are mostly tracker artefacts relative to the reference. An `ok` level
   still rests on unvalidated links: the refusal only removes the levels where the artefacts are
   far worse than at the reference, so a residual artefact share at an `ok` level biases its
   numbers the same way, more weakly. `division_keep_fraction` beside each row says how large that
   share is. A figure whose left-out line names levels "left out (division links refused)" leaves them off
   (validation rejected far more of their recorded divisions than at the reference); each one's
   `division_status_reason` says by how much.
6. **`applicable = False` is not "no selection".** It says the method could not be applied:
   the chamber was filled to its edges, where a cell absent at the end may have left the field
   rather than left no descendants, or its boundary could not be tested (`na_reason`). On a
   chamber filled to its edges expect every group to read so (*Critical geometry caveat*, under
   Reference).
7. **Few colonies give wide bars.** With two colonies the 95% half-width is 12.71 × the
   standard error; `n_positions` beside each row says how many contributed, and the
   `n_positions_excluded_*` columns say why the others did not.

## Next step

- The growth rate behind the growth phenotype: [[Analysis Growth Analysis]] and
  [[Analysis Growth Rate Metric]].
- The division check this stage shares, and division-based views of the same cells:
  [[Analysis Single-Cell Physiology]].
- Whether the lineage tables can be trusted at all: [[Analysis Data Quality]].
- The reporter backgrounds: [[Pipeline Stage Commands]] → *When fluorescence measures expression*.

## Background

### What question it answers

*Within one chamber, do cells with a given phenotype leave more descendants than the other cells?*
If faster-growing (or brighter) cells make up more of the population's ancestry at the end of a
window than a cell followed forward in time would, the population is selecting on that phenotype.
The stage measures how strongly the two views differ (`S_KL`), how far selection moves the
phenotype's mean (`Δ⟨s⟩`), and which phenotype values it favours (the landscape `h(s)`).

### Where the method comes from

Nozoe, Kussell & Wakamoto (2017), *PLoS Genetics*, "Inferring fitness landscapes and selection on
phenotypic states from single-cell genealogical data". The method compares two ways of sampling a
lineage from the same tree:

- **Chronological** (forward in time): follow one cell forward from a founder, picking one
  daughter at random at each division, with no regard to how many descendants it leaves. Each
  founder starts with weight `1/n_founders` and shares it equally among its daughters at every
  division, so a track's weight is `(1/n_founders) · Π (1/branch)` and every founder's lineage
  weighs the same. This is what a typical cell experiences moving forward.
- **Retrospective** (backward from survivors): weight each track by its number of surviving descendant
  leaves. This over-represents the ancestors of successful lineages.

If a phenotype is under positive selection, the retrospective distribution shifts toward it relative to
chronological.

**An adaptation of the paper, not its estimator.** The two samplings are Nozoe et al.'s; these are
FriendChip's choices:

- The paper's selection strength is the symmetric (Jeffreys) divergence per unit time (its Eq 9).
  The divergence in one direction, used here and not divided by the window length, is one of the
  measures the framework admits (S1 Text p. 5).
- The paper weights each end cell equally. Here a track's retrospective
  weight is its leaf count, and a lineage may die inside the window.
- "Selection differential" is FriendChip's name. The paper's S[x] is the difference between the
  fitness landscape's retrospective and chronological means (its Eq 7), not a phenotype difference.
- The paper's fitness landscape is a rate, h(x) = Λ + (1/τ)·ln(P_rs(x)/P_cl(x)) over a window of
  length τ (its Eq 5). Here `h(s)` is the bare log-ratio ln(p_retro/p_chrono), with no Λ and no
  1/τ: it is 0, not Λ, where the two distributions agree.
- The paper bins at α·IQR (α 0.3–0.4, chosen for stability). Here, a FriendChip choice, each
  (channel, level, phenotype) group gets `n_phenotype_bins` (default 20) equal-width bins spanning
  the 1st to 99th percentile of its colonies' per-track values (their full range when those two
  percentiles coincide; a phenotype with no spread at all gets no row). S_KL falls toward 0 as bins
  widen.

### Why it is used here

- **The genealogy is already there.** Every track in the lineage table names its mother, so the
  tree the method needs comes from tracking and lineage, with no new measurement.
- **It separates two kinds of change.** A level's growth can change because every cell responds,
  or because some cells leave more descendants than others. A chamber's mean growth rate cannot
  tell these apart. The gap between the retrospective and chronological distributions measures the
  second kind.
- **It takes any per-track phenotype.** The same contrast is computed for growth, for the optional
  intensity, and for reporter expression.
- **Its key assumption needs checking.** "Absent at the end" must mean "left no descendants", which
  holds only for an isolated colony with empty borders. That is why the stage cuts each colony's
  window at its first contact with the field's edge, and refuses a colony that never has an
  interior period (*Critical geometry caveat*, below).

### The mathematics

**Notation**, for one colony (one position × channel) and its window of frames up to T\*:

- i = a track, and sᵢ = its phenotype: the mean over its cell-frames up to T\*, with post-jump rows
  left out.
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

`S_KL` is zero when the two distributions match and grows as they part. `Δ⟨s⟩` is in the
phenotype's own units (h⁻¹ for growth), and is positive when survivors' ancestors had higher values
than a forward-followed cell. `h(s) > 0` marks phenotype values over-represented among the
ancestors of the cells present at T\*.

### What it cannot tell you

- **Nothing on a chamber filled to its edges.** There, a cell absent at T\* may have left the field
  rather than left no descendants, so the stage refuses the colony (*Critical geometry caveat*).
- **`S_KL` depends on the binning.** The tails are left out, and two levels are binned at different
  widths, so compare levels on `Δ⟨s⟩` (*What the bins leave out*).
- **Selection here is an association, not a cause.** It says which phenotype values the surviving
  ancestry over-represents, not why. A phenotype that follows a cell's place in the chamber can
  show selection that belongs to the place: a chamber has a single opening onto the medium channel,
  and a cell's depth is its distance from it.
- **The numbers are not the paper's.** The divergence is one-directional and not per unit time
  (*An adaptation of the paper*, above).
- **Few colonies give wide intervals.** With two colonies the 95% half-width is 12.71 × the
  standard error (*What it reports*).
- **Nothing where the tree's links are mostly tracker artefacts.** A lineage statistic needs every
  division from founder to leaf to be real, so an error per division compounds along a chain. A
  level whose recorded divisions fail validation far more than the reference level's is refused
  (*Division links*, below).

## Reference

### What it reports

Per (channel, level, phenotype). **Growth** (each track's mean sliding-window growth rate over the
window) is always analysed. The **intensity** phenotype (each track's mean `intensity_mean`) is
added only when `lineage_selection.intensity_phenotype` is on, and it is off by default. With
`acquisition.fluorescence_is_expression` on, `intensity` is never analysed and each reporter's
expression phenotypes are analysed instead (*How to interpret*, item 3, above).

| Quantity | Meaning |
|---|---|
| **Selection strength** `S_KL` | the Kullback–Leibler divergence D_KL(retro ‖ chrono) — how strongly the survivor distribution differs from the forward one. 0 = no selection. |
| **Selection differential** `Δ⟨s⟩` | the mean phenotype difference (retro − chrono) — how much higher the phenotype is among survivors. |
| **Fitness landscape** `h(s) = ln(p_retro/p_chrono)` | per phenotype value, the log-ratio — the shape of how fitness depends on the phenotype. |

`S_KL` and `Δ⟨s⟩` are reported as the mean over the contributing colonies ± a 95% half-width:
the Student-t quantile with n − 1 degrees of freedom × the standard error over those n colonies.
A row may rest on as few as `lineage_selection._MIN_POSITIONS` colonies
(`lineage_selection._TEST_MIN_POSITIONS` under `--test`, where a row resting on one colony has a
NaN half-width; both values are in the table at the end of these notes). At n = 2 the
half-width is 12.71 × the standard error; at n = 3 it is 4.30 ×, at n = 5 2.78 ×. A wide bar at few colonies is the honest width, not a fault.

**An empty bin in the landscape has no `h(s)`.** `fitness_h = ln(p_retro / p_chrono)` is written
only where both probabilities are above zero; a bin empty in either distribution reads NaN (an
empty cell in `lineage_selection_landscape*.csv`), and the landscape figure breaks its line there.
The selection strength `S_KL` still smooths both distributions with a floor of 10⁻⁹ before the
log, so an empty bin does not make it infinite.

**What the bins leave out.** The bins span the 1st to 99th percentile (*An adaptation of the paper*,
above), so a track outside those edges falls in no bin, and each histogram is
renormalised over the tracks inside, so the tails (about 1% of the group's tracks at each end)
count in neither `S_KL`, `h(s)`, `p_chrono` nor `p_retro`. `Δ⟨s⟩`, `mean_retro` and `mean_chrono`
are weighted means over every track and keep them. The edges are set per level, so the bins of
two levels differ in width, in phenotype units: each level's `S_KL` is measured on its own grid
across its own span, not on one grid shared by every level.

#### Output files

In `whole_chamber/lineage_selection/[<split>/]`, every name ending `_whole_chamber[_<split>]` (see
*Notes*). `<phenotype>` is `growth`, `intensity` (opt-in, `lineage_selection.intensity_phenotype`), or with
reporters on `expression_<channel>_minus_<background>`.

| File | What it holds |
|---|---|
| `lineage_selection_summary_whole_chamber[_<split>].csv` | One row per (channel, level, phenotype): `S_KL`, `Δ⟨s⟩` and their 95% half-widths (t × SEM), the colony and track counts, and whether the group is applicable |
| `lineage_selection_landscape_whole_chamber[_<split>].csv` | One row per (channel, level, phenotype, bin): `phenotype_bin` (the bin centre), `p_chrono` and `p_retro` (each the average over the contributing colonies of that colony's own normalised histogram, so every colony weighs the same), `fitness_h` (NaN where either probability is 0); only for an applicable group, and not written at all when no group of the split is applicable |
| `lineage_selection_strength_vs_<axis>_whole_chamber[_<split>].png` | `S_KL` ± its 95% half-width (t × SEM) against the level (no bar where the half-width is NaN), both channels, per phenotype; numeric axis only (a categorical axis gets neither vs-axis figure, said in the log). When every group of the split is not applicable or refused for its division links, a "Not applicable" placeholder takes its place |
| `lineage_selection_differential_vs_<axis>_whole_chamber[_<split>].png` | `Δ⟨s⟩` ± its 95% half-width (t × SEM) against the level, with a zero line; numeric axis only, and the same placeholder rule |
| `lineage_fitness_landscape_<channel>_<phenotype>_whole_chamber[_<split>].png` | `h(s)` against the phenotype, one line per level; only when the landscape CSV is written |
| `lineage_selection_distributions_<channel>_<phenotype>_whole_chamber[_<split>].png` | The chronological and retrospective distributions per level; only when the landscape CSV is written |

#### The summary's columns

Both CSVs name their level column after the grouping factor: `cm_concentration` on the default
axis (or with nothing bound), the factor's slug otherwise, `pooled` on a pooled run. The
`n_positions*` counts are in the table under *The gate is per COLONY* below. The other columns
are built in different ways, so they do not combine as per-colony quantities: `n_leaves /
n_founders`, for one, is not a per-colony ratio.

The colonies a row describes are those past the sparse, declared and geometry gates, including
ones whose weights turned out unusable; on a row with `applicable = False` they are every colony
read for that (channel, level) that the sparse and declared gates kept.

| Column | How it is built |
|---|---|
| `selection_strength_kl`, `selection_differential` | the per-colony `S_KL` and `Δ⟨s⟩`, averaged over the contributing colonies; NaN when not applicable |
| `selection_strength_kl_ci95`, `selection_differential_ci95` | the 95% half-width around that average: the Student-t quantile (n − 1 df) × the standard error over the n contributing colonies (see *What it reports*); NaN with one colony or when not applicable |
| `mean_retro`, `mean_chrono` | each colony's mean phenotype under the retrospective and the chronological weights, averaged over the contributing colonies; NaN when not applicable |
| `n_tracks` | **total** track rows over the row's colonies |
| `n_leaves` | **total** surviving leaves (tracks with no daughter whose last frame reaches the colony's T\*) over the row's colonies |
| `n_founders` | **median over track rows** of the founder count of each track's colony, truncated to a whole number, so a colony with more tracks counts for more |
| `population_growth_rate` | **median over track rows** of each colony's Λ |
| `analysis_end_frame` | **median over track rows** of each colony's T\* (the window end that ran, not the setting of the same name) |
| `n_frames_used` | **median over track rows** of each colony's observed frames up to T\* |
| `window_fraction` | **median over track rows** of each colony's window fraction |
| `window_mode` | the **most common** value over track rows: `full`, `boundary`, `full_fallback` or `unchecked` |
| `applicable`, `na_reason` | whether the row is a measurement; `na_reason` is `fov_filling_geometry` or `boundary_unchecked` when it is not, empty when it is |
| `n_divisions`, `n_divisions_checked`, `n_divisions_validated`, `division_keep_fraction` | the (channel, level)'s forest links over its colonies past the sparse, coupled and declared gates: the recorded divisions the forests link, those whose three criteria could be evaluated, those that passed, and validated ÷ checked (*Division links*, below) |
| `reference_level`, `reference_keep_fraction` | the level the keep fraction was judged against, and its keep fraction |
| `division_metrics_status`, `division_status_reason` | `ok` / `refused` / `unassessed` / `unvalidated`, with the reason in words; a `refused` row has its scalars NaN |
| `bleed_through_correction` | `none`, on an expression phenotype's rows only |

`n_tracks`, `n_leaves`, `n_founders` and the four track-row diagnostics describe the (channel,
level) group, so every phenotype's row of one group carries the same values.

### ⚠️ Critical geometry caveat

NKW selection **assumes an isolated, expanding microcolony with an interior period** (an agar pad with
empty borders), where "absent at the end" reliably means "died/out-competed". FriendChip's microfluidic
data is typically a **FOV-filling growth chamber** with continuous turnover at the edges — cells leave
the field of view by **emigration**, not death. In that geometry, counting an FOV-leaving cell as a
non-survivor conflates death with emigration, so any non-zero S_KL is a **censoring artefact, not
selection**.

**The window.** Each colony's window ends at T\*, the last *observed* frame before more than 1% of
a frame's cells have their centroid within `boundary_margin_um` of an edge of the cropped field, so
one stray edge cell does not end it. If fewer than 10 observed frames come before that first
breach, the colony has no interior period (`window_mode = "full_fallback"`, below).

The setting `lineage_selection.analysis_end_frame` (blank = automatic) is an absolute frame number
that **caps** T\*: the window ends at the earlier of the automatic T\* and that frame, snapped back
to the last observed frame at or before it when it falls in a gap. It can shorten a window, never
lengthen one past the automatic T\*, and it never makes a refused colony (`full_fallback` or
`unchecked`) applicable. The summary column of the same name is the T\* that ran (see *The
summary's columns*), not the setting.

`window_fraction` is the share of the table's own observed span the window keeps —
(T\* − first frame) / (last frame − first frame) — so a split that starts at frame 200 reads the same
as one starting at 0.

The runner detects this automatically: when boundary windowing collapses (no interior period exists,
i.e. `window_mode == "full_fallback"`), it refuses the colony; a group left with no usable colony
is reported **`applicable = False`** / `na_reason = "fov_filling_geometry"`, with **the S_KL / Δ⟨s⟩
scalars NaN** (and ⟨s⟩_retro / ⟨s⟩_chrono with them). This is the same
don't-report-a-non-measurement principle as the interaction-model identifiability flags.

The placeholder figure is per split, not per group. When **every** group of a split is
`applicable = False` and the grouping axis is numeric, each of the two vs-axis figures is replaced
by a placeholder reading "Not applicable for this experiment", with the FOV-filling explanation, or
"Boundary not tested" when every group's `na_reason` is `boundary_unchecked`. A split where only
some groups are not applicable gets the normal figures, with those levels missing from them; a
categorical axis gets no vs-axis figure either way.

A colony whose boundary **could not be tested** is refused the same way (`window_mode ==
"unchecked"`, `na_reason = "boundary_unchecked"`): no crop rectangle for the position,
no centroid columns, or `boundary_margin_um` ≤ 0. Nothing has shown an interior period there, and
counting it as applicable would report, on a FOV-filling chamber, the very censoring artefact the
gate exists to refuse. `validate` refuses an uncropped position anyway.

**The gate is per COLONY, not per group.** Geometry is a property of one chamber, so
each position is admitted or refused on its own, *before* it can contribute a scalar or a pooled
distribution. A (channel, level, phenotype) row is `applicable = True` when at least
`lineage_selection._MIN_POSITIONS` colonies with an interior period also have usable weights for
that phenotype (`lineage_selection._TEST_MIN_POSITIONS` under `--test`), and its numbers come from
those colonies alone. A level with interior colonies but fewer contributing ones
than that gets no row for that phenotype, only a log line; a level with no interior colony at all
still gets its `applicable = False` row. The counts reconcile in the summary (`n_positions_requested` is
the sum of the others), so you can always see what was left out:

| Column | Meaning |
|---|---|
| `n_positions` | colonies that actually contributed to the estimate |
| `n_positions_requested` | colonies read for this (channel, level) |
| `n_positions_excluded_geometry` | colonies refused for their geometry: FOV-filling (`full_fallback`) or boundary not tested (`unchecked`) |
| `n_positions_excluded_no_weights` | colonies with a degenerate phenotype/weight set |
| `n_positions_excluded_sparse` | colonies of a channel below `growth_analysis.min_cells_per_frame` tracked cells per frame |
| `n_positions_excluded_coupled` | colonies left out only because their partner strain at the same position is below that threshold (the coupled gate, below); their own count may be above it |
| `n_positions_excluded_declared` | positions you declared excluded (below) |
| `n_positions_excluded_reporter` | on an expression phenotype's rows only: usable colonies whose reporter readout you declared out (below); 0 on the growth rows, which keep them |
| `n_positions_excluded_divisions` | colonies with usable weights at a level refused for its division links (*Division links*, below); 0 elsewhere |

A position you **declared excluded** (`growth_analysis.excluded_positions`, with its reason) leaves the same statistics, both channels, counted apart in `n_positions_excluded_declared`, named with its reason in `details.declared_excluded`, and on every figure's foot caption ([[Analysis Growth Analysis]] → *A position you exclude*).

A position whose **reporter readout** you declared out (`acquisition.reporter_excluded_positions`,
with its reason; [[Pipeline Stage Commands]] → *A position whose reporter readout is wrong*) leaves
the expression phenotypes only, after the gate and the geometry, counted in
`n_positions_excluded_reporter`, so the counts still add up to `n_positions_requested`. Its growth
selection stays. It is named with its reason in `details.reporter_excluded`, on every figure's foot
caption, and in each split's `_job.json`.

Deciding per group instead — by the *most common* `window_mode` over the group's track rows — would
let whichever colony held the most tracks decide for its neighbours: a large FOV-filling colony would
discard a valid neighbour's measurement, and a large interior colony would pull a refused colony's
censoring artefacts into the mean.

**A chamber too sparse to be a replicate is left out**: a position × channel whose
`cells_per_frame_median` in the whole chamber's `growth_data.csv` (that split's row) is below
`growth_analysis.min_cells_per_frame` (default 20, `0` = off) contributes nothing to its level — not to
the per-colony means, the pooled landscape or the track-row medians — and is counted in
`n_positions_excluded_sparse`, named in the log, the stage message and `details.sparse_excluded`. On
a FOV-filling chamber every level scalar is already NaN, so the gate moves nothing there; on an
applicable geometry S_KL and Δ⟨s⟩ are means over colonies, where one 2-cell chamber weighs 1/n. With
no `growth_data.csv` the gate cannot run, and `details.sparse_gate_notes` says so.

Where the coupled gate is armed, a colony of the partner strain of a position below the threshold leaves its level too; named in `details.coupled_excluded` ([[Analysis Growth Analysis]] → *A pair leaves together*), and counted apart in `n_positions_excluded_coupled`, since its own count may be above the threshold (older summaries counted it in `n_positions_excluded_sparse`).

Each split directory holds a `_job.json` naming the files the run wrote and every setting it read
(phenotype bins, minimum tracks, boundary margin, analysis end frame, intensity phenotype, frame
interval, pixel size, sparse threshold, and `reporter_channels` when the expression mode is on),
plus `output_definition`, a version of what the summary and landscape columns mean, and a
fingerprint of each lineage table the split read and of the mask stack beside it (name, size and
modification time), so a position
whose lineage or growth fit was re-run reads stale, even when its table came out identical; a
record written before the tables joined it (it carries no `provenance` key) is held to its settings
only. `verify` checks the outputs against it. Output from an older FriendChip version has none and reads
stale until the stage is re-run; so does output written before the current `output_definition`
(an empty landscape bin written as a number, 1.96 × SEM half-widths, coupled colonies counted
as sparse, or no division refusal).

**A position whose lineage table cannot be read is reported, never dropped quietly.** It is
missing from that split's estimates; the log and the stage message name it,
`details.failed_positions_by_split` lists it per split, the split writes no `_job.json`, and the
stage returns rc=1. It is not also listed in `details.positions_without_data`.

**So:** the analysis stays valid and runs normally for **agar-pad geometry** (`window_mode` = `full`
or `boundary`), but on a family-machine / FOV-filling chamber treat an `applicable=False` result as
"the method doesn't fit this experiment", not as "no selection". On a FOV-filling chamber, expect
every group to come back `applicable=False`.

### Division links: the refusal

Every link of a lineage tree is a division the tracker recorded, and some recorded divisions are
artefacts: a fragment or a neighbour linked as the second daughter, two daughters that merge back
within a few frames. A lineage statistic needs the whole chain from founder to leaf to be real, so
an error per division compounds: a chain of n divisions each real with probability p is real with
probability pⁿ. Where that probability changes with the grouping factor, the selection numbers
carry a bias that moves with the dose, not noise.

So, per split, each colony's divisions are checked against the mask stack lineage writes beside the
table (`segmentations_strack.h5`), by the same three criteria and the same refusal rule
`single_cell_analysis` applies to its division rates ([[Analysis Single-Cell Physiology]] → *The
refusal*, where the thresholds `_DIV_KEEP_FLOOR`, `_DIV_KEEP_RELATIVE_MIN` and `_DIV_MIN_CHECKED`
are given and justified):

- **The divisions counted are the ones this forest links:** each mother with a daughter inside the
  colony's window up to T\*, every jump-gate segment included, as the tree is built. A division
  after T\* links nothing here and is not counted. They are pooled over the colonies the sparse,
  coupled and declared gates keep, whatever their geometry, so the counts are this stage's own and
  can differ from `single_cell_analysis`'s for the same level, which counts from each split's 5th
  frame over the pre-jump segments.
- A level is **`refused`** where validation keeps less than the floor of its checkable divisions,
  or less than the relative share of the reference level's keep fraction (level 0 of a numeric
  axis; the channel's best-kept level otherwise). Its row stays in the summary with every scalar
  NaN, no landscape and no point on the figures, and its colonies are counted in
  `n_positions_excluded_divisions`. A refused level's row is written even with fewer contributing
  colonies than a row needs, since it states the refusal.
- **`unassessed`** (too few checkable divisions, or no reference with enough) and
  **`unvalidated`** (no mask stack, or a table without the `labelID` and bounding-box columns) are
  reported, not refused: the scalars stay.

The refusal is said in the stage message, in `details.division_refused` (the levels refused, per
split; an unsplit run's under `root`, which the message leaves out, naming only the channel and
level) and `details.division_unvalidated` (the levels whose divisions could not be checked), with
every level's verdict, keep fraction and reason in `details.division_status`, and on the foot caption
of the split's figures, which names the refused levels the figures would otherwise show (a level
already not applicable for its geometry is missing from them for that reason). On a FOV-filling
chamber, where every group is not applicable, a refused level is still named in the message and the
details: its links are artefacts whatever the geometry. When every group of a split is refused or not applicable, the two vs-axis
figures are replaced by the placeholder, which says which.

### Which rows the forest is built from

This is the one analysis that builds its tree from **every** segment of the jump-gate split policy
(`data_quality` also reads every segment, but only to recompute each segment's rate and draw it), and
it is worth knowing why, because the two halves of the table are treated differently.

`growth_analysis` splits a track at an implausible area jump and renumbers `trackID` per segment,
dropping any segment shorter than `min_image_number`. Sibling runners
(`single_cell_analysis`) therefore take only the pre-jump segment: a post-jump segment's mask may be
a **merged doublet**, which is fine as a specific growth rate but is not one cell, so it must not
contribute to size homeostasis or generation times.

A whole-forest reconstruction cannot do that. If a track's own pre-jump segment was too short to
survive the gate, the track disappears from a pre-jump-only row set — and an unresolvable
`trackID_mother` is read as "this track is a founder". Every daughter of a deleted mother then
becomes a silent root and its subtree detaches from the tree. Measured on one experiment, that left
5.6–17.3% of mother links dangling and **inflated `n_founders` 1.4–3.9×**, which distorts both
weightings (a detached root is handed `1/n_founders` instead of the much smaller
`(1/n_founders)·Π(1/branch)` it earned).

So the runner takes **all** segments for the topology and blanks the phenotype columns on post-jump
rows: the row is kept for its links, and the per-track mean skips it. A track that is *entirely*
post-jump keeps its place in the tree and contributes no phenotype.

Practical consequence: `n_founders` from an older FriendChip version that read only pre-jump rows is
too high (and `n_leaves` / `n_tracks` too low). Re-running the stage is cheap — it reads only the
lineage CSVs and, for the division check, the mask stacks beside them.

### Config

Every key is in the `lineage_selection` section of the config file. The first five are set in
Pipeline Settings → *Growth Visualization & Statistics* → *Lineage selection*; `expt_config` by the
webapp's *Cell types* control, which sets every stage's copy at once; `time_between_images_min`
by Pipeline Settings → Growth analysis → *Frame interval*, which saves it with
`growth_analysis.time_between_images_min` (`friendchip configure` writes both from the raw file).

| Key | Default | Effect |
|---|---|---|
| `lineage_selection.n_phenotype_bins` | `20` | Histogram bins of the chronological and retrospective phenotype distributions and of the fitness landscape: equal-width over each (channel, level, phenotype) group's 1st to 99th percentile, so the tails are left out of `S_KL` and `h(s)` (*What the bins leave out*, above). A value below 3 runs as 3 |
| `lineage_selection.min_tracks_per_group` | `50` | A channel × level group with fewer in-window tracks than this is skipped, and has no row (a value below 1 runs as 1). `--test` uses `lineage_selection._TEST_MIN_TRACKS_PER_GROUP` instead (its value is in the table at the end of these notes) |
| `lineage_selection.boundary_margin_um` | `5.0` | The edge band, in µm, that ends a colony's window (*The window*, above). At or below 0 the boundary cannot be tested: every colony is `unchecked` and every group is reported not applicable |
| `lineage_selection.analysis_end_frame` | blank | An absolute frame number that caps each colony's T\*; blank = the boundary margin alone. It can shorten a window, never lengthen one, and never makes a refused colony applicable |
| `lineage_selection.intensity_phenotype` | `false` | Adds the `intensity` phenotype (each track's mean fluorescence) beside growth. Ignored under `acquisition.fluorescence_is_expression`, where each reporter is analysed instead |
| `lineage_selection.time_between_images_min` | `5.0` | Minutes per frame for Λ (`population_growth_rate`) when `Tiff/_frame_times.json` does not time both ends of the window. Read before `growth_analysis.time_between_images_min`, which is used only when this key is blank. The webapp's *Frame interval* shows the `growth_analysis` value and saves it to both keys, so a value typed into the file that differs from it is replaced at the next save of Pipeline Settings |
| `lineage_selection.expt_config` | blank | The preset of the figures' channel colours and legend names (`ProtAux`, `AuxProt`, …); blank uses `general.experiment_type`, then the sample sheet. Figures only: no number changes |

### Notes

- **`--positions` narrows this stage.** `positions.selected` (which `--positions` sets for one run) picks the tracked positions it reads, and every pooled table and figure in `whole_chamber/lineage_selection/` is rebuilt from those alone; a later run over every position replaces them. When the selection leaves a tracked position out, the stage message says *Narrowed by positions.selected (--positions) to …*, `details.positions_selected` lists the positions read, and each split's `_job.json` records them, so `verify` and `friendchip status` call the output of a narrowed run stale under a config selecting other positions, and a full run's output stale under the narrowed one. A selection naming every tracked position (as the one `bio2tiff` saves does) records nothing. A selected position with no lineage rows in any split is named in the message and in `details.positions_without_data`, whatever the outcome; a selection naming no tracked position stops the stage with exit code 1. `--test` then reads the first `lineage_selection._TEST_MAX_POSITIONS` of the selected positions (its value is in the table at the end of these notes).
- Reads the lineage CSV (trackID, mother, frames, x/y, growth, intensity, and the label, bounding
  box and area columns the division check needs) and the mask stack beside it directly;
  dose-grouped (fails fast on partial dose metadata).
- **`population_growth_rate`** (Λ = ln(N_T*/N_0) over the window) spans the recorded acquisition
  times of the window's two ends when `Tiff/_frame_times.json` has them, else
  `lineage_selection.time_between_images_min` per frame, or `growth_analysis.time_between_images_min`
  only when that key is blank (see *Config* and [[Analysis Growth Rate Metric]]).
- **When the stage fails (rc=1).** Besides no tracking output, a `positions.selected` naming no
  tracked position, a grouping axis it cannot resolve,
  partial level metadata and the older reporter table above, it fails when no lineage forest could
  be built from the lineage CSVs of any split, or when no (channel, level, phenotype) group of any
  split has a row, applicable or not (every group short of tracks or of contributing colonies, or
  left out by the gates). A split in which no group has a row writes no file.
- **Per-channel-safe:** a single-channel experiment still produces that one channel's numbers.
- **Split-aware:** a multi-split timelapse is analysed separately per split, into
  `lineage_selection/<split>/` subfolders (e.g. `lineage_selection/baseline/`, `lineage_selection/starved/`). Each file also carries the split token after its scope token (`lineage_selection_summary_whole_chamber_starved.csv`), so it still says which split it describes once it leaves the folder — the one `<analysis>/<split>/<name>_<scope>_<split>.ext` layout every split-aware analysis uses.
  An unsplit experiment writes flat to `lineage_selection/` and drops only the split folder and the split token; its names keep `_whole_chamber`. Whole chamber only (a genealogy is a whole-chamber object): the tree is `whole_chamber/<analysis>/`, every name carries `_whole_chamber` before the split (`lineage_selection_summary_whole_chamber_starved.csv`), and a copy an older version left at the `Growth_rates_analysis/` root is never read: re-run the stage.

The fixed counts these notes name are module constants, checked against the code:

| Constant | Value |
|---|---|
| `friendchip.runners.lineage_selection._TEST_MAX_POSITIONS` | 2 (selected tracked positions a `--test` run reads) |
| `friendchip.runners.lineage_selection._TEST_MIN_TRACKS_PER_GROUP` | 4 (in-window tracks a channel × level group needs under `--test`, in place of `min_tracks_per_group`) |
| `friendchip.runners.lineage_selection._MIN_POSITIONS` | 2 (contributing colonies a (channel, level, phenotype) row needs) |
| `friendchip.runners.lineage_selection._TEST_MIN_POSITIONS` | 1 (contributing colonies a row needs under `--test`, in place of `_MIN_POSITIONS`) |
