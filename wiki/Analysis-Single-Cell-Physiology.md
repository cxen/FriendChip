# Analysis: Single-Cell Physiology

> Task-first guide: [[Guide Growth Elongation and Division]].

**Stage:** `single_cell_analysis` · **Env:** `bioio` · **Output:** `Growth_rates_analysis/whole_chamber/single_cell/` (circularity also under each interface scope's `single_cell/`)

Mines the per-cell lineage tables for physiology that population means throw away: cell shape, division
behaviour, heredity, size control, and fluorescence. Most views give one value per level of the
grouping axis; heritability (and its mixed-effects fit), its decay, the growth autocorrelation,
size homeostasis and track QC give one value per channel, pooled over the levels (view 2b →
*Pooled per channel*). Every view is **best-effort** — a missing column skips just that view, never
the whole stage, and a figure with nothing to draw is not written.

## What you do with it

You have each position's lineage table and growth fit, and want to know what the cells did beneath
the chamber's mean growth rate: whether they lengthened without dividing, how often they really
divided, whether a fast mother has fast daughters, how they control their size, how long a newborn
waits before it grows, and, with reporters, how bright they are.

- Run `growth_analysis` first, then the `single_cell_analysis` stage ([[Analysis Stage Commands]]).
  It writes its tables and figures into `Growth_rates_analysis/whole_chamber/single_cell/`, a
  folder per split (circularity also under each interface scope, view 1d).
- Read each split on its own, and each view per level of the grouping factor.
- Before any division-based number, read its status column: a refused level is blank, never zero
  (*How to interpret* 1).
- With reporters (`acquisition.fluorescence_is_expression`), start from each reporter's time course
  (view 7b).
- Whether filamentation or division is behind a growth difference:
  [[Guide Growth Elongation and Division]] walks through these files in turn.

## Reading the figures

Each name ends `_whole_chamber[_<split>].png`. The numbered views, each with its full file table,
are under Reference.

| Figure | What it shows | How to read it |
|---|---|---|
| `singlecell_length_vs_<axis>`, `singlecell_filament_fraction_vs_<axis>` | Median cell length and the filamented fraction per level (view 1) | A fraction rising with the dose is a division-inhibition signature. It is relative to each channel's own untreated control, so compare strains on the long-cell fraction |
| `singlecell_filamentation_long_cell_biomass_vs_<axis>`, `singlecell_filamentation_length_distribution`, `singlecell_filamentation_growth_by_length` | The share of biomass in long cells, the biomass-weighted length distribution, growth by length bin (view 1b) | Whether long cells hold enough biomass, growing differently, to move the reported rate |
| `singlecell_filamentation_division_coupling_vs_<axis>` | Top: growth per division against 1/ln 2. Bottom: divisions per cell-hour over the cell-number rate, against 1. Recorded grey, validated coloured, positions as dots, a refused level open (view 1b) | Above 1/ln 2 the cells lengthened without dividing as often; a validated ratio well above 1 at the bottom is divisions the cell number does not account for |
| `singlecell_size_over_time` | Length, area and width per level frame by frame, the pre-jump twin dashed (view 1c) | When the cells lengthen or widen after a switch; a solid line above its dashed twin is lifted by post-jump masks |
| `singlecell_circularity_ridges`, `singlecell_circularity_ridges_over_time` | Each chamber's distribution of cell circularity, one ridge per chamber coloured by level, a panel per channel; then the same per third of the split (view 1d). In an interface scope, the interface cell-frames, the whole chamber dashed | A ridge moving left is cells getting longer. A wide ridge can be cells changing through the split: check the over-time figure before reading width as variety |
| `singlecell_division_rate_vs_<axis>`, `singlecell_generation_time_vs_<axis>`, `singlecell_elongation_division_decoupling` | The two division rates, the generation time, and growth per division with positions as dots (views 2, 3) | The split-based rate reads about ln 2 × the interdivision one only in balanced growth. A level can lack a generation time: the foot line says why (view 2) |
| `singlecell_heritability_<channel>`, `singlecell_heritability_mixed_effects_<channel>`, `singlecell_heritability_decay`, `singlecell_growth_autocorrelation` | Mother against daughter growth, without and with a per-position intercept; r against the generation gap; the within-track autocorrelation against the lag (view 4, *Multi-generation extras*) | Read the mixed-effects slope, not the pooled r. A decay is memory loss only where the depth bias stays flat |
| `singlecell_size_homeostasis`, `singlecell_cycle_completion` | Added against birth size with each channel's fit; the share of cells completing a cycle per level (view 5) | The label is a bucket on the slope; a call where few cells completed a cycle rests on a narrow sample |
| `singlecell_lineage_trees` | The change in mean cell size in complete lineage trees against time, validated solid, recorded dashed (view 5b) | It reads above zero in steady state; a fall below the steady controls is the signal |
| `singlecell_lag_time_distribution`, `singlecell_lag_time_vs_<axis>` | The measured lags, and the median lag per level (view 6) | Read the censored counts beside it |
| `singlecell_expression_<channel>_over_time`, `_vs_<axis>`, `_vs_growth`, `_total_over_time` | Each reporter's reading minus each background over time, per level, against growth, and what each lineage holds (view 7b) | Read every background: a difference that holds under one alone is not established |
| `singlecell_growth_vs_length_<channel>`, `singlecell_intensity_vs_<axis>`, `singlecell_track_qc` | Growth against length per cell-frame; the intensity views when switched on; track length, fit R² and negative-window fraction (views 1, 7, 8) | Supporting views: the hexbin's title gives the growth–length r, and the track-QC panel says how much the positive-only rate hides |

## How to interpret

Each step is the short reading; *The reading in full*, under Reference, gives each with its
thresholds and caveats.

1. **Read the status before the number.** Every division-based value carries
   `division_metrics_status` / `division_status_reason` (per level) or `status` / `status_reason`
   (per channel). `refused` means validation removed most of the level's checkable divisions, or
   far more than at the reference level: the rates are blank and the figures leave the level out.
   `unassessed` and `unvalidated` keep the recorded split rate, but nothing judged it. A blank is
   never a zero; for the generation time, `generation_time_status` says why (views 2, 2a, 2b).
2. **A validated division rate is a lower bound on artefact removal, not a measured rate**, even
   where the status is `ok`: a mother that is two merged cells passes validation. Check a count
   with `k_div_validated_over_cell_number`, where 1 means the divisions agree with how fast the
   number of cells grew (views 1b, 2, 2a).
3. **Growth per division against 1/ln 2.** `elong_div_balance` on the dashed line is balanced
   growth; above it the cells lengthened without dividing as often. Read
   `elong_div_balance_validated`: tracker artefacts pull the recorded ratio below the line
   (views 1b, 3).
4. **The cycle views describe the cells that finished a cycle**, a subset leaning toward short
   cycles and cells that stayed. Read `validated_cycle_share_of_observable_tracks` beside the slope,
   and `depth_um_bias` in the completion, decay and autocorrelation tables: a large positive bias
   means the result describes the deep, long-resident cells, not the chamber (view 5,
   *Multi-generation extras*).
5. **A pooled r mixes levels.** Read the mixed-effects `heritability_slope` and `position_icc`.
   Where `random_intercept_degenerate = 1` its SE, CI and p treat every pair as independent, and
   `converged` does not say so (views 2b, 4).
6. **The adder / sizer / timer label is a bucket on a slope**, written only when the slope is
   precise, and its CI can still reach the next bucket. Whether mean cell size falls is answered
   by the lineage trees, against the level's steady controls (views 5, 5b).
7. **The lag leaves out what it could not see.** `n_left_censored` is not a lag of zero and
   `n_right_censored` never resumed, so read both beside `median_lag_h`; `fraction_with_lag` is a
   lower bound on the share of newborn cells seen dormant (view 6).
8. **Shape and size.** The filamented fraction is blank without an untreated control; compare
   strains on the absolute long-cell fraction. A long mask can be two merged cells or a narrow
   mask on a chamber wall (views 1, 1b, 1c).
9. **Circularity counts cell-frames**, so long-staying cells weigh more, and a ridge pooled over a
   split mixes early and late cells: read the over-time figure before calling a wide ridge varied.
   A low `solidity_p05` points at bent cells or merged masks. An interface ridge is a
   partner-rich subset at particular depths: read it against its dashed whole-chamber ridge
   (view 1d).
10. **The reporter time course is a concentration** that growth dilutes, so read it beside the
   growth rate. No bleed-through correction exists, the two fluorescent proteins mature at
   different speeds, and a difference that holds under one background alone is not established.
   A level's width is not its shape, and a difference between levels smaller than the spread
   between one level's positions is not established by one experiment (view 7b).
11. **The reporter total** follows what the cells hold. A step where `lineage_untracked_share`
    rises is a change of membership, not of expression, and where the backgrounds give totals of
    different slopes the background drives the slope (view 7b).
12. **What a pooled number leaves out.** A sparse position, its dose-split partner and a position
    you declared excluded leave every pooled number, flagged in the per-position tables and named
    in `details` and on the figures. k_div, the generation time, the lag and the lineage-tree
    times run on the nominal frame interval (*What every view shares*).

## Next step

- Whether filamentation or division is behind a growth difference:
  [[Guide Growth Elongation and Division]].
- The growth rate these views break down: [[Analysis Growth Analysis]] and
  [[Analysis Growth Rate Metric]].
- The same cells by chamber depth: [[Analysis Chamber Depth]].
- Selection on a lineage phenotype: [[Analysis Lineage Selection]].
- Opening long or post-jump masks in the montage: [[Analysis Data Quality]].

## Background

### What question it answers

*What do the individual cells do that a chamber's mean growth rate hides?* A growth rate says how
fast biomass grows, not how. The views ask whether cells lengthen without dividing, whether a
recorded division is real, how often cells divide, whether a fast mother has fast daughters, how a
cell decides when to divide, how long a newborn waits before it grows, and how bright a reporter
is. Each view answers its question per level of the grouping factor, from the per-cell lineage
table.

### Where the method comes from

| View | Origin |
|---|---|
| Filamentation, size over time, track QC | Descriptive statistics of each mask's length (major axis), width (minor axis) and area. The thresholds are FriendChip's. |
| Division validation | FriendChip's own rule, tuned against divisions scored by eye (view 2a). |
| Division rate, growth per division | The balanced-growth relation: in steady exponential growth, divisions per cell-hour equal the growth rate. |
| Generation time | The Kaplan-Meier estimator of a time to an event with censored observations: Kaplan & Meier (1958), *J. Am. Stat. Assoc.* |
| Heritability, its decay, growth autocorrelation | Pearson and Spearman correlation, and a linear mixed model with a random intercept per position (statsmodels; see [[Analysis Growth Significance]] → *Background*). |
| Size homeostasis (adder / sizer / timer) | The added-size-versus-birth-size test of the "adder" model of bacterial size control: Amir (2014), *Phys. Rev. Lett.*; Campos et al. (2014), *Cell*; Taheri-Araghi et al. (2015), *Curr. Biol.* The slope cut points and the precision gate are FriendChip's. |
| Mean size in complete lineage trees (5b) | Defined in FriendChip. |
| Growth-resumption lag, reporter expression | Descriptive, defined in FriendChip. |

### Why it is used here

- **The data are already there.** A timelapse of a chamber follows every cell, so the lineage
  table holds shape, division and ancestry for every cell. This stage reads that table and adds no
  new measurement.
- **A drug dose can act through shape and division, not only through biomass.** A cell that keeps
  elongating without dividing grows in area at an ordinary rate, so the growth rate alone cannot
  tell it from normal growth. The shape and division views show which happened.
- **Tracking invents divisions.** A fragment or a neighbour linked as a daughter reads as a
  division that never happened. Every view that rests on a division therefore reads validated
  divisions only, and is refused where validation removes far more divisions than at the control.
- **Chambers are the replicates.** The cells in one chamber share a medium supply and a dose, so a
  per-level number is a mean over positions, and the heritability mixed model counts positions,
  not mother–daughter pairs, as the replication unit.
- **A chamber has a single opening onto the medium channel.** Depth is the distance from it, and the
  cells that stay long enough to finish a cycle are not a random sample of the chamber. The depth
  and residence columns measure that selection.

### The mathematics

**Notation:**

- A = a mask's area (µm²), L = its major axis (µm).
- g = a cell-frame's signed per-window growth rate (natural log, h⁻¹), from `growth_analysis`.
- Δt = the nominal frame interval (h).
- A track is one cell, from its birth (or the first frame) to its division or loss.
- "Mean ± 95% CI over positions" means mean ± t₀.₉₇₅,ₙ₋₁ · SD/√n over the level's n positions.
- An upper-case name in the block below is a fixed module constant, and `filament_percentile`
  and `long_cell_threshold_um` are settings; the constants' values are in the table under
  *Constants*, under Reference.

```
1  Filamentation    L* = the filament_percentile-th percentile of L at level 0 of a numeric axis,
                    per channel
                    filamented fraction = share of cell-frames with L > L*
                    (summary: over the level's cell-frames; figure: per position, then
                    mean ± 95% CI over positions)
1b Long cells       long ⇔ L > long_cell_threshold_um
                    (sensitivity rows at _LONG_CELL_SENSITIVITY_MULTIPLES × _LONG_CELL_REFERENCE_MEDIAN_UM)
                    biomass fraction = Σ A(long cells) / Σ A
1c Size over time   per position and frame: median, quartiles, 95th percentile of L and A,
                    median width; per level: mean ± 95% CI over positions

2a Validation       valid ⇔ containment ≥ _DIV_CONTAINMENT_MIN
                            ∧  smaller daughter lasts ≥ _DIV_PERSISTENCE_MIN_FRAMES frames
                            ∧  no re-merge within _DIV_REMERGE_WINDOW_FRAMES frames
                    keep = n_validated / n_checked
                    refused ⇔ keep < _DIV_KEEP_FLOOR  ∨  keep < _DIV_KEEP_RELATIVE_MIN · keep_reference
                              (n_checked ≥ _DIV_MIN_CHECKED)

2  Division rate    k_div = n_divisions / (Σ frames tracked · Δt)
                        (each split's first _KDIV_SPLIT_START_FRAMES frames left out)
                    rate_split = k_div per position, mean over positions
                    at risk: every cell born from a validated division, from its first frame on
                        t = (division frame − first frame) · Δt       event, if that cycle is validated
                        t = (last frame − first frame) · Δt           censored, for any other end
                            (the division frame where it ends in a division that is not validated)
                    S(t) = Π over event times tᵢ ≤ t of (1 − divided at tᵢ / still followed at tᵢ)
                    T_gen = the first event time with S ≤ 0.5          (Kaplan-Meier median)
                    rate_interdiv = 1 / T_gen
                    one fit per level over the cells of its positions pooled; one per position beside it
                    blank where S stays above 0.5, or with fewer than _CYCLE_MIN_UNITS validated cycles
                    rate_split_validated = rate_split · keep
3  Per division     λ = Σ g / number of windows   (over the cell-frames k_div counts)
                    balance = λ / (ln 2 · k_div)                → 1/ln 2 ≈ 1.44 in balanced growth
                    pooled per level from summed terms: λ = Σg/Σwindows, k_div = Σdivisions/Σhours
                    blank where λ < _LAG_GROWTH_THRESHOLD

4  Heritability     ḡ = the mean of g over a track's windows
                    r = Pearson and Spearman of (ḡ_mother, ḡ_daughter), per channel, over the
                        validated pairs of every level kept   (≥ _CYCLE_MIN_UNITS pairs)
                    ḡ_daughter = β₀ + β₁ · ḡ_mother + u_position + ε    (REML; ≥ _MIXED_MIN_PAIRS pairs, ≥ _MIXED_MIN_POSITIONS positions)
                    ICC = σ²_position / (σ²_position + σ²_residual)
   Decay            r_k = Pearson of (ḡ of the ancestor k generations back, ḡ),   k = 1 … _HERITABILITY_MAX_GENERATIONS
   Autocorrelation  ρ(ℓ) = Σ (g(f) − ḡ)(g(f+ℓ) − ḡ) / Σ (g(f) − ḡ)²,  within one track, over window
                    pairs exactly ℓ frames apart, ℓ = 1 … _AUTOCORR_MAX_LAG; then the mean over the channel's tracks

5  Homeostasis      A_birth = A at the track's first frame,  A_div = A at its division frame
                    ΔA = A_div − A_birth
                    ΔA = a + b · A_birth, ordinary least squares, one fit per channel over every
                    validated cycle of the levels kept (each cycle one observation; cycles born
                    within _SWITCH_TRANSIENT_H after a medium switch left out)
                    b ≤ _HOMEOSTASIS_SIZER_MAX_SLOPE sizer   |b| < _HOMEOSTASIS_ADDER_MAX_ABS_SLOPE adder
                    b ≥ _HOMEOSTASIS_TIMER_MIN_SLOPE timer   otherwise intermediate
                    called only with n ≥ _HOMEOSTASIS_MIN_CYCLES cycles and
                    t₀.₉₇₅,ₙ₋₂ · SE(b) ≤ _HOMEOSTASIS_MAX_SLOPE_CI
5b Lineage trees    for each founder on the split's first frame whose tree is complete at T:
                    B = ln(Σ A_leaf / A_founder)    N = ln(n_leaves)
                    S = B − N = ln(mean A_leaf / A_founder)
                    T = each time in _TREE_TIMES_H (h); the mean over complete trees per position

6  Lag              lag = (first frame with g ≥ _LAG_GROWTH_THRESHOLD − first observed frame) · Δt
                    fraction_with_lag = (measured lags > 0 + never resumed)
                                        / (measured + left-censored + right-censored)

7b Reporter         E = the cell's mean reporter intensity − a background
                        (the gap, outside, local and band backgrounds, each separately)
                    per frame: the median E per position, then mean ± 95% CI over positions
7b Total            F = E · A (A the mask area, µm²), per background
                    lineage total at t = Σ F over a founder's cells at t, only while its tree is
                    complete at t; rate = dF/dt along each cell's own track segment
                    per frame: the median per position, then mean ± 95% CI over positions
```

- **Why 1/ln 2 and not 1.** Each division adds one cell, so cell number grows at k_div per hour.
  In balanced growth, number and biomass grow at the same rate λ, so k_div = λ. The ratio
  λ / (ln 2 · k_div) is then 1/ln 2. For the same reason `rate_split` reads about ln 2 ×
  `rate_interdiv` in balanced growth, when cells complete their cycles at a steady rate (view 2).
- **The homeostasis slope.** An adder adds a constant size whatever its birth size, so b ≈ 0. A
  sizer divides at a target size, so a larger newborn adds less and b ≈ −1. A timer grows for a
  fixed time, so b ≈ +1. FriendChip regresses mask **area**, not length or volume.

### What it cannot tell you

- **A mask is not always one cell.** A long or post-jump mask can be two cells merged, and a
  merged mother passes validation (view 1b → *Merge caveat*; view 2a → *What it cannot see*).
- **Validated division rates are not calibrated at treated levels.** Read them as a lower bound on
  artefact removal, not as a measured division rate (view 2a).
- **The cycle views describe the cells that completed a cycle.** That subset over-represents short
  cycles and cells that stayed in the chamber, so read the completion fraction and the depth bias
  beside each estimate (view 5, *Multi-generation extras*).
- **Heritability shows that growth state persists, not why it does.**
- **The adder / sizer / timer label is a bucket on a slope**, not a test of a molecular model. Its
  CI can reach into the neighbouring bucket (view 5).

## Reference

### What verify expects

`verify` expects, in every split directory: the shape summary and
`singlecell_length_vs_<axis>.png`; the three size-over-time files (view 1c); the three
circularity files where the split's record says its lineage tables carried a perimeter
(`circularity_view`, view 1d), and in each interface scope's folder the three it says it wrote
(`circularity_scopes`), with that folder's own `_job.json` current; the filamented-fraction figure where the shape summary
records a threshold (view 1); with `acquisition.fluorescence_is_expression`, each reporter's
`singlecell_expression_<channel>_over_time` and `singlecell_expression_<channel>_total_over_time`
figures and tables, and the `singlecell_expression_summary` and `singlecell_expression_positions`
tables (view 7b; none of them when every position read is a reporter-only exclusion); and a
current `_job.json`.
A missing file reads missing, a missing or outdated `_job.json` stale. The other views are additive.

### What every view shares

**A chamber too sparse to be a replicate is left out of every per-level number**: a
position × channel whose `cells_per_frame_median` in the whole chamber's `growth_data.csv` (that
split's row) is below `growth_analysis.min_cells_per_frame` (default 20, `0` = off). It leaves the
pooled division row (the means over positions, the pooled k_div and the keep fraction — and so the
refusal, whose reference is the level-0 keep fraction), the validated-cycle family (heritability, D1,
D2, completion, lag), the lineage-tree summary and the shape, filamentation, autocorrelation and
track-QC summaries. The three per-position tables, `singlecell_division_validation`,
`singlecell_lineage_trees` and `singlecell_size_over_time_positions`, keep its rows with
`sparse_excluded = True`. It is named in the log, the
stage message and `details.sparse_excluded`; a level whose only positions are sparse has no pooled
row. Why: a chamber holding a couple of cells per frame can supply a large share of a level's few
divisions and lineage trees, and so move the level's keep fraction and tree summaries on its own,
while saying little about the cells of a full chamber. With no
`growth_data.csv` the gate cannot run, and `details.sparse_gate_notes` says so.

A chamber whose prototroph / auxotroph **partner** is below the threshold in a declared dose split leaves the same pooled numbers for both strains; its per-position rows stay, flagged `coupled_excluded = True` beside `sparse_excluded` (never labelled sparse), and `details.coupled_excluded` names it ([[Analysis Growth Analysis]] → *A pair leaves together*).

A position you **declared excluded** (`growth_analysis.excluded_positions`, with its reason) leaves every pooled number the same way, both strains; the three per-position tables keep its rows flagged `declared_excluded` (never `sparse_excluded`). It is named with its reason in `details.declared_excluded`, on every figure's foot caption (with the reason where the line has room), and in each split's `_job.json` ([[Analysis Growth Analysis]] → *A position you exclude*).

Each split directory holds a `_job.json` naming the files the run wrote and everything they were
made from (the next section). `verify` checks the outputs against it. Output from an older
FriendChip version has none, or one that recorded less, and reads stale until the stage is re-run.

### Which splits a re-run redoes

A split whose outputs are current is kept as it stands, and only the others are measured and drawn
again. The log says which, and why (`Skipping single-cell analysis, split 'starved' — complete`,
`Running single-cell analysis, split 'starveddrug' — inputs changed`), the stage's message counts
them (`1 of 2 split(s) unchanged since the last run, outputs kept`), and `details.splits_reused`
names them. The rest of the report covers a kept split too: the positions with data, those the
gates left out, and the warnings its analysis gave (a refused division rate, a level left without
positions) are repeated as in the run that drew it.

The split is redone when any of this differs from its `_job.json`, or when a file the record lists
is gone:

| What | When it changes |
|---|---|
| The split's own files | a position's `_updated.csv`, or the mask or tracking stack beside it that the division validation reads, was rewritten (by name, size and modification time), appeared or went |
| The positions | another `positions.selected`, or a position with new tracking output |
| The levels | a position moved to another level, or the views are grouped by another column of the sample sheet |
| What the gates left out | `growth_analysis.min_cells_per_frame`, `growth_analysis.excluded_positions` or its reasons, `analysis.factors.dose_splits`, or a chamber of **this** split that crossed the cell count |
| The clock | the recorded frame times (`Tiff/_frame_times.json`; an identical re-export changes nothing), or `growth_analysis.time_between_images_min` |
| The medium switch | `movies.timelapse_labels` or the split's range, where they move the switch **this** split counts from |
| The chamber | the chamber depth, or a crop or stabilisation rectangle that moves the opening or the crop's height |
| The other settings | the filament percentile, the long-cell threshold, `intensity_analysis`, the pixel size, the channels |
| The reporters | `acquisition.fluorescence_is_expression`, the reporter channels, or a position whose reporter readout is declared out (or its reason) |
| The figures' look | a strain's colour or name, a chamber's shown name |

A change to another split's rows in the sample-wide tables does not redo this one. A split is also
redone when a position could not be read or a view could not be drawn in it last time, and once
after an upgrade from a FriendChip version that recorded less. `--test` and `--force` redo every
split. Use `--force` after changing the code that writes these files.

**A position whose lineage table cannot be read is reported, never dropped quietly.** It is
missing from that split's tables; the log and the stage message name it,
`details.failed_positions_by_split` lists it per split, the split writes no `_job.json`, and the
stage returns rc=1. It is not also listed in `details.positions_without_data`.

**Which rows each view reads.** The shape and filamentation views (1, 1b), the division views (2a,
2, 3), the validated-cycle views (2b, 4, 5, 6 and the decay), the growth autocorrelation, intensity
(7) and track QC (8) read each track's segment before its first area jump. Cell size over time
(1c), the cell-number growth rate, the lineage trees' areas (5b) and reporter expression (7b) read
every jump-gate segment of the lineage table.

**Which clock each time uses.** The per-window growth rate λ (from `growth_analysis`), the
cell-number growth rate, cell size over time (1c) and the reporter time course (7b) are on the
recorded frame times (`Tiff/_frame_times.json`, else the nominal interval). Every other time here
is a frame count × the nominal interval, `growth_analysis.time_between_images_min` (default 5 min),
which this stage reads and records in `_job.json`: the cell-hours behind k_div and the division
rates, the generation time, the growth-resumption lag, the lineage-tree times T and the
post-switch window (`_SWITCH_TRANSIENT_H`). On an export whose frames are irregularly spaced these drift from the true
times, and the two coupling ratios, growth per division λ ÷ (ln2 · k_div) and k_div ÷ the
cell-number rate, divide a recorded-time rate by a nominal-time one.

**When the stage stops (rc=1).** No `source_directory` in the config; a
`growth_analysis.excluded_positions` entry it cannot read (not a list, no position, no reason, a
position twice, or a position outside the selection); no tracking output (`Tracking/`); a
`positions.selected` naming no tracked position; a
grouping axis it cannot resolve; partial dose metadata (below); a lineage table missing a
reporter's columns (view 7b); no lineage table at all; or lineage tables with none of the columns
any view needs (`major_axis_length`, `split`, `trackID_mother`, `growth_rate_sliding_window`). One
warning to look for: when more than a `_DIV_UNMATCHED_WARN_SHARE` share of a lineage folder's
divisions cannot be matched to `segmentations_strack.h5`, the log says the divisions' labels do
not match the mask stack and to check that the stack belongs to that lineage table; the unmatched divisions are counted in
`n_divisions_unverifiable`, not judged (view 2a).

### The views

#### 1. Filamentation / shape
- Median cell **length** vs the grouping axis, and the **filamented fraction** vs the axis (cells longer than the 95th
  percentile of that channel's *untreated-control* length distribution — a data-driven threshold).
- Plus a growth-vs-length hexbin.
- **Interpretation:** many antibiotics block division but not elongation, producing long filaments.
  A rising filamented fraction with dose is a classic division-inhibition signature.
- **The filamented fraction needs an untreated control, and not every experiment has one.** The
  threshold is defined only against level `0` of a **numeric** grouping axis. A categorical axis (a
  medium name, a strain pairing) has no zero at all; nor does a numeric axis whose levels never
  reach 0; and a channel can simply have no rows there. In each case the threshold and the fraction
  are written as **blank**, with the reason in the `filament_basis` column of
  `singlecell_shape_summary.csv`, and the `singlecell_filament_fraction_vs_<axis>.png` figure is
  **not drawn** — a fraction of 0 would say "no cell was filamented" where the truth is "there was
  nothing to measure it against". The length views and the per-level length statistics do not need
  a baseline and are always written; verification expects the fraction figure only where the
  summary records a threshold.
- **A long mask is not always a long cell.** Narrow masks lying on a chamber wall, outlining no
  visible cell, can count as long. Hand-checked samples of long masks at dose 0 held 6 of 25 on one
  run and 2 of 25 on another, none at a dose above 0 (one rater), so a long-cell share at
  level 0, the baseline a filamentation fraction compares against, can read up to about a quarter
  high. Nothing filters them: read a level-0 share with that in mind.

| File | What it shows | Written when |
|---|---|---|
| `singlecell_shape_summary.csv` | per channel × level: cell count, median and mean length (µm), the filament threshold and fraction, `filament_basis` | whenever the cells carry a length |
| `singlecell_length_vs_<axis>.png` | median length vs the axis (mean ± 95% CI across positions) | whenever the cells carry a length; `verify` expects it |
| `singlecell_filament_fraction_vs_<axis>.png` | filamented fraction vs the axis | only where the shape summary records a threshold (a level 0 on a numeric axis) |
| `singlecell_growth_vs_length_<channel>.png` | hexbin of per-window growth against length, Pearson r in the title | per channel with at least 3 cell-frames carrying a growth value |

#### 1b. Filamentation section: is filamentation affecting my numbers?

For a task-first walk through these files, the agreement figures and the division views, see
[[Guide Growth Elongation and Division]].

This section explains the gap between the reported growth rate and
its biomass-weighted twin ([[Analysis Growth Rate Metric]] → *The biomass-weighted check*). It uses
an **absolute** threshold, `long_cell_threshold_um`, default **4.08 µm**, meant to sit near the
upper tail of untreated cells' length; set it for your own cells. The view-1 threshold
normalises each channel to its own untreated control, so it reads about 5% for every strain by
construction and cannot compare strains. The absolute threshold can, and it needs no level 0, so it
also works on a monoculture or a pair of two auxotrophs.

| File | What it shows |
|---|---|
| `singlecell_filamentation_summary.csv` | per channel × level × threshold: median, biomass-weighted median and 95th-percentile length; the long-cell fraction of **cells** and of **biomass** (pooled, and the mean over positions); and the merge caveat below |
| `singlecell_filamentation_long_cell_biomass_vs_<axis>.png` | long-cell biomass fraction vs the axis (mean ± 95% CI across positions), at the configured threshold |
| `singlecell_filamentation_length_distribution.png` | the biomass-weighted length distribution per channel, one line per level, with the threshold marked |
| `singlecell_filamentation_growth_by_length_summary.csv` | per channel × level × length bin: windows, positions, signed and positive-only per-window growth, negative-window fraction and biomass share |
| `singlecell_filamentation_growth_by_length.png` | signed per-window growth by length bin, one line per level; bins with fewer than `_FILAMENT_MIN_BIN_WINDOWS` windows are not drawn |

- **Sensitivity rows.** Every fraction in the summary is given three times: at the configured
  threshold, and at each multiple in `_LONG_CELL_SENSITIVITY_MULTIPLES` of the reference median
  `_LONG_CELL_REFERENCE_MEDIAN_UM`.
  The reference median is fixed, so the two sensitivity rows stay put when you change the
  configured threshold.
- **Merge caveat.** A long mask can be two cells merged. In masks scored by eye by an AI agent, about 30% of one
  prototroph's long masks under the drug were merges, so its long-cell fraction is overstated;
  another strain's in the same set were almost all single cells (2 of 45 merged). The caveat is in every summary
  row (`caveat`); the figures leave it to this page (*How to interpret* 8).
- **Rows.** The section reads the same pre-jump cell-frames as the shape view (view 1); views
  1c and 7b read every segment (*Which rows each view reads*, above).
- **Axes.** Every figure is a per-level statistic, so it is written on any grouping axis. Levels
  are coloured by rank, never by value.
- **Division coupling** (`singlecell_filamentation_division_coupling_vs_<axis>.png`). Growth per
  division, λ ÷ (ln2 · k_div), per level and channel, on **all recorded** divisions (grey) and on the
  **validated** ones only (the channel's colour), against the balanced-growth value **1/ln2 ≈ 1.44**
  (dashed). Cells that elongate without dividing push it *above* 1.44; the recorded divisions under
  the drug read far below it because most of the extra ones are tracker artefacts (view 2a).
  - **Pooled per level, positions as dots.** The big marker is the level's pooled ratio (view 3);
    each position's own ratio is a small dot just left of it. There is no error bar: with two or
    three positions per level a t-based CI of ratios is ~9× their SD and spans the axis.
  - **Refused levels: open markers.** Unlike the division figures, which leave a refused level
    out, this figure draws it, because it is the evidence for the refusal — as an **open** marker
    labelled *refused*, with no position dots and no line through it. Lines join only neighbouring
    levels that are not refused.
  - **No growth, no ratio.** A level whose pooled λ is below `_LAG_GROWTH_THRESHOLD` (this runner's "growing"
    threshold) is marked *not interpretable (no growth)* instead of plotted — a barely growing
    strain at dose 0 can read 5–16 there on 20–250 divisions.
  - The axis runs from 0 to the largest pooled value × `_RATIO_AXIS_HEADROOM`, kept between
    `_RATIO_AXIS_MIN_TOP` × and `_RATIO_AXIS_MAX_TOP` × 1/ln2; a pooled value beyond the top is a ▲
    at the edge, named on the panel.
  The pooled values are in `singlecell_decoupling_summary.csv` (blank where refused), the
  per-position ones in `singlecell_division_validation.csv`.
  - **Second row: division counts against the cell-number growth rate.** This row plots
    divisions per cell-hour ÷ the cell-number growth rate, recorded (grey) and validated (colour),
    against **1**.
    - The cell-number rate is d ln N/dt measured without any division call
      ([[Analysis Growth Rate Metric]] → *The cell-number growth rate*). It is computed here over
      each position's whole lineage table, every segment included.
    - A ratio of 1 means the division count agrees with how fast the number of cells actually grew.
    - A validated ratio still well above 1 at a level means divisions remain that the cell number
      does not account for: artefacts validation missed, or real divisions it cannot tell from
      them. Compare it with the same ratio at the untreated level.
    - Every level is drawn filled, refused ones included, because this row *is* the check.
    - A level whose cell-number rate is below `_LAG_GROWTH_THRESHOLD` has no ratio.
    - Its axis runs from 0 to the largest pooled ratio × `_RATIO_AXIS_HEADROOM`, kept between
      `_RATIO_AXIS_MIN_TOP` and `_RATIO_AXIS_MAX_TOP`.

#### 1c. Cell size over time

Views 1 and 1b give one number per split. This one follows
cell length, area and width frame by frame, one curve per level, so you can see when cells lengthen
or grow after a switch or a dose, and whether they level off. Width beside length says whether an
area change comes from cells getting longer or wider, which matters because every growth rate here
is an area rate.

| File | What it shows |
|---|---|
| `singlecell_size_over_time_positions.csv` | per channel × position × frame: cell count (`n_cells`, and `n_cells_pre_jump`), mean, median, quartiles and 95th percentile of length (µm) and of area (µm²) (`mean_length_um`, `q25_area_um2`, …), the median width (µm, the mask's minor axis), the long-cell fraction (cells longer than `long_cell_threshold_um`), the frame's time in hours since the split start (`hours_since_split_start`) and since the last medium switch in `movies.timelapse_labels` (`hours_since_switch`, blank without a timeline), and `time_source` (`acquisition` = the recorded frame times, `constant` = the nominal interval). Beside them, `post_jump_fraction` (the share of the frame's cell-frames after their track's first area jump) and pre-jump twins of the median and 95th-percentile length and area and of the long-cell fraction (`*_pre_jump`, from cell-frames before the first jump only). Each row also records the clock's origins (`split_start_frame`, `switch_frame`), `long_cell_threshold_um`, and `rows_read = every_segment`. Every position is kept, flagged `sparse_excluded` / `declared_excluded` / `coupled_excluded`. This is the table the warehouse ingests (`single_cell_size_time`) |
| `singlecell_size_over_time.csv` | per channel × level × frame: the mean and 95% CI across positions (`position_mean_<value>`, `position_ci95_<value>`, e.g. `position_mean_median_length_um`) of each position's median and 95th-percentile length, long-cell fraction, median and 95th-percentile area and median width, the same for the pre-jump twins and the post-jump fraction, with the gated positions left out; beside them `n_positions`, `n_cells` (summed over positions), `hours_since_split_start` / `hours_since_switch` (the mean over positions), `long_cell_threshold_um` and `rows_read` |
| `singlecell_size_over_time.png` | that table: two rows per channel (median length, 95th-percentile length, long-cell fraction; median area, 95th-percentile area, median width), a curve per level (dashed: its pre-jump twin) against hours since the last medium switch (since the split start where no timeline places one; the axis names which and its frame). A lineage table without the area or width column draws that panel as "not in this lineage table" |

#### 1d. Cell circularity

Length says how long a cell is; circularity says what shape it is, the way TrackMate reports it:
4π · area / perimeter² of the cell's mask outline. A disc reads 1, and the value falls as a cell
lengthens: about 0.69 for a rod three times as long as it is wide, 0.28 for one ten times. Lineage
measures the outline's `perimeter` and `solidity` (area over the area of the outline's convex
hull: 1 for a convex shape, lower for a bent cell or two merged masks) for every cell-frame. The
view reads every cell-frame of the split, every jump-gate segment, like view 1c, and needs no
pixel size: area and perimeter are both in pixels.

Each worker bins its frames' values at `CIRCULARITY_BIN_WIDTH`, so the quantiles in the table are
good to that width. Values above `CIRCULARITY_MAX` (small masks whose pixel outline reads short)
are counted, not binned. The over-time figure cuts the split's frames into
`CIRCULARITY_TIME_WINDOWS` equal windows, because a cell's shape can change through a split and a
ridge pooled over it mixes the early and the late cells. The ridges are smoothed with a Gaussian of
standard deviation `CIRCULARITY_RIDGE_BANDWIDTH`.

| File | What it shows |
|---|---|
| `singlecell_circularity_positions.csv` | per channel × position × `window` (`whole_split`, `first_third`, `middle_third`, `last_third`, with `first_frame` / `last_frame`): `subset` (`whole_chamber`, or `interface` in an interface scope), `n_cell_frames`, `mean_cells_per_frame` (the cell-frames over the frames the chamber has cells in; in an interface scope a frame with none at the interface counts as zero), `n_unmeasured` (cell-frames with no outline, a one-pixel mask), circularity's `circularity_median`, `circularity_q25`, `circularity_q75`, `circularity_p05` and `circularity_p95`, `share_above_1`, and `solidity_median` / `solidity_p05`; beside them `circularity_bin_width` and `rows_read = every_segment`. No row pools positions, so every position is kept, flagged `sparse_excluded` / `declared_excluded` / `coupled_excluded` |
| `singlecell_circularity_ridges.png` | one ridge per chamber, grouped by level and coloured by it, a panel per channel: the smoothed distribution of the chamber's cell-frames over the whole split, its median as a tick and its mean cells per frame at the right. A chamber with fewer than `CIRCULARITY_MIN_CELL_FRAMES` cell-frames has no ridge, its count on its baseline |
| `singlecell_circularity_ridges_over_time.png` | the same chambers, each ridge's baseline coloured by its level, with one outline per window, light to dark as the split goes on |

A lineage table built before the outline was measured has no `perimeter`: the view is skipped
with a line in the log saying to re-run lineage, the split's record says so
(`circularity_view: false`) and verify does not ask for the files.

**In each interface scope.** Circularity is a property of one cell-frame, so unlike the views
that follow a lineage it is also read in every interface scope `growth_analysis` wrote, into
`Growth_rates_analysis/<scope>/single_cell/[<split>/]`, the same three files named
`…_<scope>[_<split>]`. The cell-frames are the ones the scope selects, by the one interface rule
the growth analyses use: partner fraction within R at or above the scope's cut, from the
`proximity` table. In `interface_<R>um` the channel the scope keeps over the whole chamber (the
prototroph by default) keeps its whole-chamber rows, `subset = whole_chamber`, and its panel says
so; a chamber the scope does not cover has no rows. Every interface ridge has the chamber's whole
ridge dashed behind it, the distribution to read it against. Each scope folder has its own
`_job.json`; the whole chamber's split record says which scopes it wrote
(`circularity_scopes`, or why one has nothing: no interface cell-frames, or no perimeter), and
verify asks for the files of each scope it wrote. A split's record fingerprints the proximity
tables and records each scope's cut, so a re-run of `proximity` or another cut redoes the split.
A channel with no proximity table is named in the log.

- **Which cells.** Every cell-frame of the lineage table, **every jump-gate segment**. The shape
  summary (view 1) reads only the segment before a track's first area jump, which is right for a
  per-track identity but drops a growing share of each frame's cells as a split goes on. On one
  experiment's drug split it kept 42–96% of cell-frames per quarter of the split, and its median was
  0.1–0.16 µm shorter. So a level's length here need not match `singlecell_shape_summary`.
- **A post-jump mask can be two cells merged**, and whether those extra cell-frames are real cells
  has not been checked. So every length, area and long-cell value also has a pre-jump twin, drawn
  dashed: where the solid line sits above the dashed one, post-jump masks are what lift it. On the
  same split the every-cell 95th-percentile length read up to 0.8 µm higher. Before reading
  filamentation from these curves, compare the two lines and open a few long post-jump cells in the
  montage.
- **The clock.** Frame numbers and split starts differ between acquisitions, so compare across
  experiments on `hours_since_switch` or `hours_since_split_start`, never on `frame`. Prefer the
  switch: a split's analysis window can start hours after its medium arrived (in one set of
  experiments the drug split started 8.8–12.6 h after the drug, by a lag that differed between
  experiments), so time since the
  split start is not time in the medium. The switch is the last one in `movies.timelapse_labels` at
  or before the split's start; the first split (`baseline`) has none and uses the split start. Times come from
  the recorded frame times when they cover every frame of the position *and* the origin frame, else
  from the nominal interval for all of them.
- **Length and width are the major and minor axes of the mask**, and area its pixel count, so the
  merge caveat of view 1b applies to all three: a long mask can be two cells merged.

#### 2a. Division validation: is a recorded division real?

At a treated level the tracked division
rate can rise relative to growth while the cells get longer, which cannot be real. On the masks, most of
the extra divisions were **tracker artefacts**: a fragment or an unrelated neighbour linked as the
second daughter, two daughters that re-merge within a few frames, or a link error. Tracking and
lineage are left as they are; instead
this stage checks every recorded division against the mask stack lineage already writes
(`segmentations_strack.h5`, whose labels the lineage table's `labelID` column names) and reports raw
and validated counts side by side.

A recorded division is **valid** when all three hold:

| criterion | rule | the artefact it catches |
|---|---|---|
| containment | both daughters' birth masks lie ≥ `_DIV_CONTAINMENT_MIN` inside the mother's last-frame mask, dilated `_DIV_CONTAINMENT_DILATION_PX` px | a neighbour or a fragment linked as a daughter |
| persistence | the smaller daughter's track (by birth area) lasts ≥ `_DIV_PERSISTENCE_MIN_FRAMES` frames, counting every jump-gate segment | one-frame fragments |
| no re-merge | following both daughters by maximum overlap for `_DIV_REMERGE_WINDOW_FRAMES` frames, no single label covers ≥ `_DIV_REMERGE_COVERAGE` of the two followed objects while each has ≥ `_DIV_REMERGE_DAUGHTER_ON_LABEL` of its pixels on it | a cut that heals |

On 114 scored events the rule kept 43/43 real divisions and rejected 58/71 artefacts (0.82);
of the 56 divisions it kept, 43 are real (precision 0.77). **These numbers are in-sample**: the
thresholds were tuned on the same events, and an AI agent scored them by eye, in two blind passes,
not a person. Each criterion rejects artefacts no
other one does.

**On events it was not tuned on**, one person scored 63 recorded divisions from the drug split of
other experiments, half kept by the rule and half rejected, without seeing the verdict (62 could be decided):

| | kept divisions that are real | rejected divisions that are real | share of the real recorded divisions kept |
|---|---|---|---|
| prototroph | 15 of 17 | 0 of 14 | 1.00 (0.94–1.00) |
| auxotroph | 11 of 16 | 5 of 15 | 0.44 (0.28–0.62) |

The last column weights each group by how many divisions were recorded in it. Its 95% intervals treat
the events as independent, so they are somewhat too narrow. Read the numbers as follows:

- **A validated division is not a certain one.** About 1 in 5 kept ones is false (26 of 33 real, 95%
  interval 0.62–0.89). A result built on chains of divisions (heritability, its decay, lineage trees,
  [[Analysis Lineage Selection]]) compounds that error with every generation.
- **For the auxotroph, validated counts and rates are probably too low.** All five real divisions the
  rule rejected failed *no re-merge*, so do not compare validated division rates between the two strains.
- **Why those five fail, and why the test stays.** In each, segmentation joined the two daughters
  back into one mask 2 to 4 frames after birth, which on the masks looks the same as a false cut that
  heals. The test also prevents repeats: the joined-up cell is often split, and recorded as dividing,
  again. Of 86,531 joined-up pairs, real and false together, followed along their lineages in 224
  chambers, 33% lead to a later division the rule keeps, so dropping the test would count one
  event twice or more; 44% lead to no further recorded division.
- It is a small sample with one scorer, and says nothing about divisions the tracker never recorded.

 On a full experiment it reproduces the tuning sweep's verdict on every division
checked. It is **not** a symmetry filter: real filaments divide at the tips, so an asymmetric cut is not in itself an artefact. The thresholds are module
constants, not config keys — they are the measured output of the sweep; re-tune them with a new
sweep, not by hand.

**What it cannot see.** A *mother* that is two cells merged passes every criterion (8/8 in the scored
set). Segmentation deletes masks within a few pixels of the crop border ([[Configuration and the Webapp]] → *Settings that are in pixels*), so a division at the
crop edge can fail validation for that reason alone. A division whose re-merge window (`_DIV_REMERGE_WINDOW_FRAMES` frames) runs
past the analysis window is **censored** — neither kept nor rejected, and left out of the keep
fraction.

**Each split's first frames are not counted.** Divisions, cell-hours, the validation counts and the λ of
growth per division leave out the first `_KDIV_SPLIT_START_FRAMES` frames of every split's lineage table. Each split is
tracked separately, so every cell starts a new track there, and in those frames only short tracks
the jump gate never checks divide while the hours cover too few cells: k_div read ~1.6× high. So
`n_divisions`, the validation counts (`n_divisions_checked`, …), `cell_hours` and
`growth_rate_cell_frames` in the division tables are counted after those frames; the generation
time, the validated-cycle views and track QC use the whole track.

**Columns** (in `singlecell_division_summary.csv` per channel × level, and per position in
`singlecell_division_validation.csv`):

| column | meaning |
|---|---|
| `n_positions` (summary only), `n_tracks`, `n_tracks_division_observed` | positions pooled; pre-jump tracks; tracks whose lineage table could express a division (view 2) |
| `n_divisions` | recorded divisions (the raw count) |
| `n_divisions_checked` / `_validated` | divisions whose three criteria were evaluated / that passed them |
| `n_rejected_containment` / `_persistence` / `_remerge` | failures per criterion (one division can fail several) |
| `n_divisions_censored` / `_unverifiable` / `_unvalidated` | window-end divisions; divisions whose daughter or mask label could not be matched; divisions with no mask stack or label columns to check them against |
| `division_keep_fraction` | validated ÷ checked |
| `n_divisions_small_daughter` / `_validated`, `small_daughter_share` / `_share_validated` | recorded divisions whose smaller daughter is under `SMALL_DAUGHTER_MAX_SHARE` of the mother's area while the larger is `LARGE_DAUGHTER_MIN_SHARE` or more of it (daughters at their first frame, the mother at her last; one division = one mother), and those among them that passed all three criteria; the shares are of `n_divisions` and of `n_divisions_validated`. **A count only**: nothing is removed from any rate, verdict, keep fraction or refusal for it, and the division figures carry it in their footer. Blank on a table from an older FriendChip version, written before the column existed |
| `rate_split_validated` | `rate_split` × keep fraction |
| `rate_split` | the split-based division rate of view 2 (the summary: the mean over positions) |
| `median_generation_time_h`, `rate_interdiv` | the Kaplan-Meier median generation time of view 2 and 1 ÷ it, over the position's own cells (the summary: one estimate over the cells of the level's positions pooled, never a mean of the positions' medians) |
| `n_validated_births_followed`, `n_validated_cycles_completed` | what that estimate rests on: the cells born from a validated division, and how many of them completed a validated cycle |
| `generation_time_status`, `generation_time_reason` | `ok`, or why the two are blank: `median_not_reached`, `insufficient`, `unvalidated` or (summary only) `refused`, with the reason in words |
| `elongation_rate` | the mean over tracks of each track's mean signed per-window growth (h⁻¹; the summary: the mean over positions) |
| `growth_rate_cell_frames` | λ for growth per division: the mean per-window growth over the same cell-frames whose hours k_div counts (pooled over the level's positions in the summary) |
| `cell_hours`, `growth_window_sum`, `n_growth_windows` | per position only: the tracked cell-hours k_div divides by, and the sum and count of the per-window growth values λ is their ratio of |
| `k_div_pooled`, `k_div_validated_pooled` | the level's divisions (validated: each position's divisions × its keep fraction) ÷ its summed cell-hours — the k_div of the pooled ratio |
| `growth_rate_cell_number_all_windows` | the cell-number growth rate of the position's whole lineage table (mean over the level's positions in the summary) |
| `k_div_over_cell_number`, `k_div_validated_over_cell_number` | divisions per cell-hour ÷ the cell-number growth rate (per position; pooled: k_div pooled ÷ the positions' mean rate). 1 = the count agrees with d ln N/dt; blank below `_LAG_GROWTH_THRESHOLD`; never blanked by a refusal, so on a refused level's pooled row the ratio stays while its `k_div_pooled` / `k_div_validated_pooled` is blank |
| `division_metrics_status`, `division_status_reason` | `ok` / `refused` / `unassessed` / `unvalidated`, with the reason in words |
| `reference_level`, `reference_keep_fraction` | what the level was judged against |

**The refusal.** Per split, channel and level, the division metrics (`rate_split`, `rate_interdiv`,
`median_generation_time_h`, `rate_split_validated`, `elong_div_balance`,
`elong_div_balance_validated`, `k_div_pooled`, `k_div_validated_pooled`) are **refused** — blank in the summaries, left out of the division
figures, which name what they leave out — when either

- validation keeps **< `_DIV_KEEP_FLOOR`** of the level's checkable divisions (most are artefacts), or
- it keeps **< `_DIV_KEEP_RELATIVE_MIN` ×** the reference level's fraction (far more are artefacts than at the control).

The reference is **level 0** of a numeric axis, the untreated control. An axis without a level 0 —
categorical, or numeric without a zero — names no control, so the channel's **best-kept level**
stands in for it and the reason says so; a single level is judged on the `_DIV_KEEP_FLOOR` floor alone. If the
reference itself keeps < `_DIV_KEEP_FLOOR` there is no clean control and the other levels are refused too. Fewer
than `_DIV_MIN_CHECKED` checkable divisions at a level (or at its reference) leaves it `unassessed`, not refused.
The counts, the keep fraction and the per-position table stay as the evidence.
An `unassessed` level keeps its generation time and interdivision rate, which rest on validated
cycles only. An `unvalidated` one has neither, since no birth or division there could be validated;
its `rate_split` stays, marked by the status.

*Why these numbers.* `_DIV_KEEP_FLOOR` refuses a level where validation removes most of the
recorded divisions: there the recorded count is mostly artefacts, whatever the cause.
`_DIV_KEEP_RELATIVE_MIN` compares a level with its own experiment's control and refuses a level
that loses far more to validation than the control does. The cut is set so that the variation of
the control's keep fraction from one experiment to the next does not trip it. A reference level that itself keeps less than the floor (a strain that
barely grows there, for example) is no clean control, so its treated levels are refused with it.

> **Validated rates are not calibrated at treated levels.** Validation removes only the artefacts
> its three criteria catch. Where growth per validated division still falls short of the
> balanced-growth 1/ln2 (more divisions than the growth accounts for), the excess may be residual
> artefacts, merged mothers or real tip divisions, and the scored set cannot tell which. Read a validated rate as a lower bound on
> artefact removal, never as a measured division rate, even where the status is `ok`.

#### 2b. Validated cell cycles: the views built on division events

Heritability (and its mixed-effects fit), heritability decay, size homeostasis, cycle completion and
the growth-resumption lag rest on division *events*, so they follow one rule, **restrict + context +
refuse**:

- **Restrict.** A cell cycle counts only when its **birth and end divisions are both validated**
  (view 2a). A cell's end division is its own verdict; its birth verdict is its **mother's** end
  verdict, looked up in the same position, channel and split. A founder has no birth division. A
  mother whose pre-jump segment is missing from the table (too short after an area jump) is not a
  row there, so her daughters have no recorded birth either — view 2a never counts her division.
  - *Heritability:* a mother→daughter pair counts when the mother's cycle is validated and the
    daughter's birth is (the mother's division) — and the daughter's own division too **if she
    divides**. She need not complete a cycle: a daughter that never divides has no division to be
    an artefact, and requiring completion kept only daughters that outlived tracking loss, exit and
    the window end, which biases r and can leave a short split with almost no pairs. Founder mothers are not pairs.
  - *Decay (D1):* the ancestor and every track between are validated cycles; the last cell needs a
    validated birth (and division, if it divides), as a daughter above.
  - *Lag (D3):* only the **birth** must be validated (requiring the end would select cells that went
    on to divide). Founders — including the cells present at a media switch — are left out.
  - *Cycle completion:* `completion_fraction_validated` = of the cells born from a validated
    division, the share that end in one (in `singlecell_cycle_completion.csv`; the size-homeostasis
    summary's `validated_cycle_share_of_observable_tracks` is another number, view 5). The same share over recorded divisions is
    `completion_fraction_recorded`; there is no bare `completion_fraction` column, so a table from
    an older FriendChip version cannot be read as a current one.
- **Context.** Each estimate carries its keep fraction: validated ÷ **checkable** (every division
  of the unit had its three criteria evaluated), as view 2a's keep fraction is validated ÷ checked.
  A division censored by the window's end is a loss to the window, not to validation, so the
  recorded, checkable and validated counts are reported separately. The per-(channel, level)
  breakdown — cycles, births and pairs — is `singlecell_cycle_validation.csv`.
- **A cycle spans at least `_CYCLE_MIN_FRAMES` frames.** A track born and dividing on the same frame
  is no cycle: no cell completes a cycle in one frame (5 min). On the masks it is a
  filament shedding a pole fragment frame after frame, an under-segmented cluster resolving into
  its cells, or a long cell's second septum. Left in, it would enter size homeostasis at added
  size 0 (0.75% of validated cycles on one drug split). Such tracks are counted as `n_one_frame_cycles_excluded` in
  `singlecell_cycle_validation.csv` and are never a full cycle.
- **Refuse.** Where view 2a refuses a (channel, level), these views refuse it too, with the same
  reason. Per-level tables (cycle completion, lag) keep the row, with the estimate blank and
  `division_metrics_status` / `division_status_reason`. Per-channel estimates (heritability, the
  mixed-effects fit, decay, size homeostasis) pool only the levels kept and name the rest in
  `levels_refused`; if every level is refused the row reads `status = refused`. Figures mark a
  refused level and name it in a footnote.
- **No mask stack** (validation could not run): `status = unvalidated` and no number, never an
  estimate over unvalidated divisions.
- **Status values.** A per-channel row reads `status` = `ok`, `refused`, `unvalidated`,
  `insufficient` or `failed`, with `status_reason` in words. `insufficient` means fewer than `_CYCLE_MIN_UNITS` validated
  units: mother→daughter pairs (heritability), pairs at that generation gap (decay, one row per
  gap) or cycles (size homeostasis). The mixed-effects fit needs `_MIXED_MIN_PAIRS` validated pairs at **2** or
  more positions. An `insufficient` row keeps its counts and leaves the statistics blank. Size
  homeostasis's adder/sizer/timer label further needs `_HOMEOSTASIS_MIN_CYCLES` cycles (view 5). `failed` is the
  mixed-effects fit's alone: the fit raised an error, so the row keeps its counts, leaves the
  estimates blank, names the error in `status_reason` and draws no figure.

**Pooled per channel.** Heritability, its mixed-effects fit, the decay and size homeostasis give
one number per channel over every level kept and every position; the growth autocorrelation and
track QC give one per channel over every level, since they rest on no division event and nothing
refuses them. So the plain Pearson/Spearman r, the decay r and the homeostasis slope mix
differences *between* levels with those *within* a level: levels that differ in mean growth, or in
mean birth and added size, raise the pooled r or move the slope with no inheritance or size control
inside any level. The mixed-effects fit gives each position (and so each level) its own intercept,
so a between-chamber difference in mean growth goes largely to the intercept, not the slope: read
that slope (view 4), except where `random_intercept_degenerate = 1`, where it is the pooled slope
again. The autocorrelation centres each track on its own mean, so a level's mean growth does not
enter it.

| File | What it shows |
|---|---|
| `singlecell_cycle_validation.csv` | per channel × level: `n_full_cycles_recorded` / `n_cycles_checkable` / `n_cycles_validated`, the same for births (`n_births_*`) and mother→daughter pairs (`n_pairs_*`), the three keep fractions (`cycle_`, `birth_`, `pair_keep_fraction`), `n_full_cycles_in_switch_transient` (recorded full cycles born within `_SWITCH_TRANSIENT_H` after a switch, below), `n_one_frame_cycles_excluded`, the transient's `switch_frame`, `switch_transient_end_frame` and `switch_transient_basis`, and the level's `division_metrics_status` / `division_status_reason` |

For example, on one experiment (20 positions) the cycle keep fraction in one split was 0.85 at
one strain's untreated level and 0.25–0.44 at its treated levels, while the other strain kept
0.01–0.26 and every one of its levels was refused; in another split it was 0.70–0.76 for both
strains.

**The first hours after a media switch.** After a medium switch, notably a nutrient withdrawal
that opens a starvation split (`starved`), cells can keep dividing while growing less than a
doubling (reductive division), so birth size falls for a while and recovers only later. Size
homeostasis assumes a steady state, so **cycles born within `_SWITCH_TRANSIENT_H` after a medium
switch are left out of it** (`n_cycles_switch_transient_excluded`, with the basis in
`switch_transient_basis`); the window is fixed and meant to span that fall and its recovery. Growth per
division (view 3) is a split-level ratio and is **flagged**, not recomputed (`switch_transient_note`
and a figure footnote): recomputing it would move view 2a's keep fractions and refusal. The window
is anchored on the **medium switch in the condition timeline** (`movies.timelapse_labels`), not on
the split's analysis start: it covers `_SWITCH_TRANSIENT_H` from the switch on, so a split whose analysis starts
at its switch (`starved`) gets it and one whose analysis window starts hours after its switch
(a `starvedDrug` split analysed from well after the drug went in, for example) does not. Anchoring
it on the analysis start instead would drop that split's first cycles, which were born long after
the switch. Without a timeline, every split after the first is treated
as following a switch at its analysis start. An experiment whose first split is already the
withdrawal (no `baseline`) escapes it. On a starvation split only a few hours long almost no cycle
remains and the size-homeostasis row reads `insufficient`, which is the intended outcome.
Read such a split as a trajectory.

#### 2. Division rate & generation time
- Division rate vs the grouping axis, computed **two ways** and overlaid on one "Division rate (h⁻¹)"
  axis: split-based (`rate_split`, divisions ÷ tracked cell-hours) and interdivision-based
  (`rate_interdiv`, 1 ÷ median generation time); and generation time vs the axis. The split rate
  is a mean ± 95% CI over positions. The other two are one value per level over the cells of its
  positions pooled, each position's own value a dot, with no error bar. The
  interdivision line is drawn on a **numeric** axis only; on a categorical axis the figure shows
  the split-based rate alone and its footnote says the interdivision rate is not drawn.
- **The two lines are not expected to coincide.** In balanced growth divisions per cell-hour equal
  λ (view 3), and λ = ln2 ÷ the doubling time, so `rate_split` reads about **ln2 ≈ 0.69 ×**
  `rate_interdiv` even with no artefact (exactly so only when every cycle takes the same time).
  The split rate counts recorded divisions and the interdivision rate validated ones, which parts
  them further where validation removes many. The figure's footnote says what each line is wherever
  both are drawn.
- **The generation time counts the cells that had not divided yet.** It is the Kaplan-Meier median
  time from a validated birth to a validated division (view 2b says what validated means). A cell
  that was lost, left the chamber, was still there at the window's end, or ended in a division that
  failed validation or could not be checked is *censored*: it counts as undivided for as long as it
  was followed. A median over completed cycles alone would keep the short ones wherever the window
  is not much longer than a cycle. No cycle is cut for its length, size or growth rate.
- **Why a level has no generation time.** `generation_time_status` says, and the figures name the
  level in their left-out line:

  | `generation_time_status` | Why it is blank |
  |---|---|
  | `median_not_reached` | the estimated share of cells still undivided never falls to one half while they were followed: too few of them divided for a median |
  | `insufficient` | fewer than `_CYCLE_MIN_UNITS` validated cycles completed |
  | `unvalidated` | no division could be validated: no mask stack, no mask-label or bounding-box columns, or no `split` column. The recorded divisions are never used instead |
  | `refused` | view 2a refuses the level's division metrics (the summary; the per-position table keeps each position's value) |

- **What the median assumes, and where it stops.** Censoring is treated as unrelated to when the
  cell would have divided. Tracking loses short cells more often than long ones, so that does not
  hold exactly and the median keeps some bias. Two cells merged into one mask can pass validation
  as a very short cycle, which pulls the median down. A split shorter than the cell cycle has no median
  at all: nothing followed for less than a cycle can show one. Times run on the nominal frame
  interval, as k_div does.
- **Interpretation:** falling division rate / rising generation time = the drug slows the cell
  cycle. Compare to elongation (below) to see *what* the drug hits.
- **A division that could not be observed is blank, not zero.** The split-based estimate reads the
  lineage CSV's `split` column; an older CSV without it cannot express a division at all. Those
  tracks are excluded from the count rather than counted as non-dividing, so `n_divisions` and
  `rate_split` come out **blank** for a group where none could be observed, and
  `n_tracks_division_observed` says how many of the `n_tracks` the rate actually rests on.
  Availability travels per track, so an experiment holding old CSVs at some positions and current
  ones at others degrades only where it must.
- **A refused level is not drawn.** Where view 2a refuses the division metrics, the rates and the
  generation time are blank in the summary and the figures leave that level out, naming it in a
  footnote. The same applies to the cycle-completion fractions
  below, which need `split`, `trackID_mother` **and** `area`: without them
  `completion_fraction_recorded` is blank and `n_tracks_cycle_unobservable` counts the tracks it
  could not ask about.

| File | What it shows | Written when |
|---|---|---|
| `singlecell_division_summary.csv` | per channel × level: the columns of view 2a | whenever there are tracks |
| `singlecell_division_validation.csv` | per channel × level × position: the same, every position kept and flagged | whenever there are tracks |
| `singlecell_division_rate_vs_<axis>.png` | `rate_split` (mean ± 95% CI over positions) and, dashed, `rate_interdiv` (pooled per level, positions as dots) vs the axis | any axis; the interdivision line on a numeric axis only, at the levels with a generation time |
| `singlecell_generation_time_vs_<axis>.png` | Kaplan-Meier median generation time vs the axis, pooled per level with positions as dots; a level without one is named with the reason | where some level has a generation time |

#### 3. Elongation–division decoupling
- Growth per recorded division, `elong_div_balance` = λ ÷ (ln2 · k_div), vs the grouping axis, where λ is the
  natural-log per-window growth averaged over the same cell-frames (`growth_rate_cell_frames`) and
  k_div the recorded divisions per **tracked cell-hour**. Each division adds one cell, so in balanced
  growth — exponential, or held at steady state by outflow — divisions per cell-hour equal λ, and
  the ratio reads **1/ln2 ≈ 1.44** (dashed line on the figure), not 1. `elong_div_balance_validated` is the same on validated divisions (view 2a).
  **The ratio is pooled per level**: λ = the level's summed per-window growth ÷ its window count,
  k_div = its summed divisions ÷ its summed cell-hours (`k_div_pooled`), never a mean of
  per-position ratios. The figure shows the pooled value with each position as a dot, no error bar.
  A level whose λ is below `_LAG_GROWTH_THRESHOLD` has no ratio (`growth_per_division_note` says why).
  Tables from an older FriendChip version carry `elong_div_ratio` = λ ÷ k_div instead, on which
  balanced growth reads 1; divide it by ln2 to compare.
- **Interpretation:** a value above 1.44 means cells keep elongating but divide less
  (filamentation, again). Recorded divisions under the drug read far *below* it, because tracker
  artefacts inflate k_div; those levels are refused (view 2a). A drug-free prototroph, for example,
  might read about 1.2 on recorded divisions and 1.5 on validated ones. In a split that follows a media switch
  the ratio includes the post-switch transient and says so (`switch_transient_note`, view 2b).

| File | What it shows | Written when |
|---|---|---|
| `singlecell_decoupling_summary.csv` | per channel × level: `elongation_rate`, `growth_rate_cell_frames`, `rate_split` / `rate_split_validated`, `k_div_pooled` / `k_div_validated_pooled`, `elong_div_balance` / `elong_div_balance_validated`, `growth_per_division_note` (why a ratio is blank), the division status and `switch_transient_note` | whenever there are tracks |
| `singlecell_elongation_division_decoupling.png` | the pooled `elong_div_balance` per level, positions as dots, against 1/ln2 | where some level has a ratio |

#### 4. Growth heritability (mother → daughter)
- Per channel, the correlation between a mother's and her daughter's growth rate (Pearson & Spearman),
  with a scatter, **and** a **mixed-effects** version (`daughter ~ mother + (1|position)`) that credits
  *position* as the replication unit so the heritability slope keeps a proper SE. **Validated cycles
  only** (view 2b): `n_pairs`, `n_pairs_recorded`, `n_pairs_checkable`, `pair_keep_fraction`,
  `levels_refused`, `status`, `status_reason`.
- **Interpretation:** high heritability means growth state is passed on (a slow mother makes slow
  daughters) — evidence of persistent physiological states rather than random fluctuation. The
  mixed-effects slope is the statistically honest number.
- **Reading the mixed-effects summary.** Beside the slope, each row carries
  `position_intercept_var` (how much of the variation is *between chambers*), `residual_var`, and
  `position_icc` — the fraction of total variance that is between positions. A variance alone is
  unreadable; the ICC is the interpretable quantity, and it is what says whether crediting position
  changed anything.
- **`random_intercept_degenerate = 1` means read the slope but not the uncertainty.** When the
  between-position variance lands on zero the model has collapsed to ordinary least squares: the
  slope is still the right number (it is identified from *within*-chamber contrasts either way), but
  the SE, CI and p-value then treat every mother–daughter pair as independent — which is exactly
  what the model existed to avoid. The row says so in `read_instead` and the figure title says so
  too. **`converged` is not the quality gate** — it reads `True` on a degenerate fit.
- **`fit_optimiser`** names the fit the row reports. `default` is statsmodels' own fit; `powell` or
  `cg` is the retry that recovered a between-position variance after the default did not;
  `boundary` means every optimiser returned a variance of zero (the collapse above); `start` flags
  the other failure: every optimiser returned statsmodels' starting variance (ICC exactly 0.5), so
  the variance and ICC are left blank and the SE/CI/p are not MLEs. Both `boundary` and `start` set
  `random_intercept_degenerate = 1`.
- A note if you are comparing against output from an older FriendChip version: `position_intercept_var`
  can read `0.0` in every experiment there, because the fit pinned an optimiser that rails that variance
  to zero. The slopes are unaffected (they moved ≤0.006 on a real re-run) but the variance column
  and the intercept are not — re-run the stage to get real numbers.

| File | What it shows | Written when |
|---|---|---|
| `singlecell_heritability_summary.csv` | per channel: `n_pairs`, `pearson_r` / `pearson_p`, `spearman_r` / `spearman_p`, and the validation columns above | a row per channel with pairs |
| `singlecell_heritability_<channel>.png` | mother vs daughter per-track growth, Pearson r and the keep fraction in the title | per channel whose status is `ok` |
| `singlecell_heritability_mixed_effects_summary.csv` | per channel: `n_pairs`, `n_positions`, `intercept`, `heritability_slope` with `_se`, `_ci_low`, `_ci_high` and `_p`, `position_intercept_var`, `residual_var`, `position_icc`, `random_intercept_degenerate`, `fit_optimiser`, `read_instead`, `converged`, and the validation columns | a row per channel with pairs (a fit that raised an error reads `failed`, view 2b) |
| `singlecell_heritability_mixed_effects_<channel>.png` | the scatter with the fixed-effect line and its 95% CI band | per channel that was fitted |

#### 5. Size homeostasis (adder / sizer / timer)
- Regresses **added size** against **birth size** per division cycle; the slope classifies the control
  mode: slope ≈ 0 → **adder** (add a constant size); slope ≈ −1 → **sizer** (divide at a target size);
  slope ≈ +1 → **timer**. **Validated cycles only, refused levels and the post-switch transient left
  out** (view 2b): `n_cycles_recorded`, `n_cycles_checkable`, `cycle_keep_fraction`,
  `n_cycles_switch_transient_excluded`, `levels_refused`, `status`.
- **The sizes are not cohort sizes.** They are means over completed cycles, which over-represent
  short cycles, so the naive mother→daughter birth-size ratio can read a fall in size where a
  cohort's birth size is flat (`size_caveat`). The unbiased design follows
  every founder present at a time point through complete lineage trees: that is view 5b.
- **The label** (`homeostasis_class`) comes from fixed cut points on the slope: **sizer** at
  ≤ `_HOMEOSTASIS_SIZER_MAX_SLOPE`, **timer** at ≥ `_HOMEOSTASIS_TIMER_MIN_SLOPE`, **adder** at
  |slope| < `_HOMEOSTASIS_ADDER_MAX_ABS_SLOPE`, and **intermediate** in between.
- **Interpretation guard:** a label is only assigned when the slope is *precisely* estimated: ≥ `_HOMEOSTASIS_MIN_CYCLES`
  cycles and a 95% t-CI half-width (t × SE, n − 2 degrees of freedom) of **≤ `_HOMEOSTASIS_MAX_SLOPE_CI`**, the same cap for
  every label; otherwise **"undetermined"**. The cap does not hold the CI inside the bucket it
  names: an `adder` call's CI can reach into the sizer and timer buckets. Note: an adder has added-size
  *independent* of birth-size (r ≈ 0 **by definition**), so the gate is on slope precision, **not** on
  |r| — an |r| filter would wrongly reject real adders: with ~100k+ cycles an adder reads r ≈ 0
  but a tiny slope SE.
- **Survivor-bias context (cycle-completion fraction).** The slope is fit on *fully-observed* cycles
  only — a survivor-biased subset, worst at high doses where cells divide less within the finite timelapse.
  `singlecell_cycle_completion.csv` + `.png` report the **fraction of cells completing a full cycle per
  (channel, level)**, and the per-channel summary carries an overall
  `validated_cycle_share_of_observable_tracks`.
  **The two columns are different numbers under different names.** In the completion CSV
  `completion_fraction_validated` is validated
  cycles ÷ cells born from a validated division. In `singlecell_size_homeostasis_summary.csv`
  `validated_cycle_share_of_observable_tracks` is
  the cycles the slope was fit on (validated, the post-switch transient left out) ÷ `n_total_cells`,
  every track whose cycle could be observed at the levels kept, founders and cells never born from a
  validated division included, so it reads lower than the pooled per-level value. A summary written
  before the column had its own name calls it `completion_fraction_validated`; its `_job.json`
  lacks the new name, so `verify` reads that directory stale until the stage is re-run. Read them
  beside the slope: an adder/sizer/timer call from a dose where only a small fraction completed a cycle
  is drawn from a narrow, self-selected sample — don't over-read it.
- **Is the censoring *informative*? (depth / residence context).** The fraction tells you the subset is
  small; it doesn't tell you whether it is *unrepresentative*. A track that does not complete a cycle
  ends one of four ways, and the commonest is **not** emigration through the chamber's single exit:
  over 11 experiments' drug splits, 42–58% of tracks were **lost by tracking inside the chamber** and only
  4–9% vanished at the opening (the rest divided or were still tracked at the window's end). Loss hits
  short cells 2–4× more often per frame, so the completing subset over-represents long cells.
  The completion CSV therefore also carries, per (channel, level):

  | column | meaning |
  |---|---|
  | `mean_depth_um_validated_cycle` / `_censored` | mean chamber depth of the tracks that completed a validated cycle vs the rest |
  | `mean_residence_frames_validated_cycle` / `_censored` | mean number of frames each group was observed for |
  | `depth_um_bias`, `residence_frames_bias` | the difference (completing − censored) |
  | `n_validated_cycle` | how many tracks are in the completing group (the same as `n_cycle_validated`) |
  | `n_censored` | how many tracks are in the censored group |
  | `n_censored_lost` / `_exited` / `_window_end` / `_divided` / `_unknown` | how the censored tracks ended: lost inside the chamber, vanished within `_EXIT_DEPTH_UM` of the opening, still tracked at the window's last frame, divided but not as a validated cycle (the cell's own division failed validation or could not be checked, or the cycle lasted one frame), or not classifiable (orientation unresolved) |

  Both groups are drawn from the cells **born from a validated division**, the universe the
  validated completion fraction is a share of; founders are in neither. The CSV's `n_full_cycle`
  is not part of this context: it counts the recorded full cycles, so `n_full_cycle / n_total` is
  `completion_fraction_recorded`.

  A bias near zero means the completing subset is a fair sample and the slope generalises. A large
  positive `depth_um_bias` means the D2 result describes the chamber's **stayers** — the deep,
  long-resident cells — rather than its population. Depth uses the same convention as
  [[Analysis Chamber Depth]]: distance from the true opening, the cropped-out entrance added back
  from `chamber_depth_microns`. The *exited* test
  alone reads the depth inside the crop (within `_EXIT_DEPTH_UM` of the imaged edge). Blank when the chamber
  orientation can't be resolved for a position.

| File | What it shows | Written when |
|---|---|---|
| `singlecell_size_homeostasis_summary.csv` | per channel: `n_cycles` (the cycles fit), `slope`, `slope_se`, `intercept_um2`, `pearson_r`, `homeostasis_class`, `mean_birth_size_um2` / `mean_division_size_um2` / `mean_added_size_um2`, `n_total_cells` and `n_cells_cycle_unobservable` (the observable and unobservable tracks at the levels kept), `validated_cycle_share_of_observable_tracks` (above), `size_caveat` (the cohort-size caveat), and the validation columns with `n_cycles_switch_transient_excluded` / `switch_transient_basis` | a row per channel with a recorded full cycle |
| `singlecell_size_homeostasis.png` | added vs birth size with each channel's fit line | where some channel's status is `ok` |
| `singlecell_cycle_completion.csv` | the completion fractions and the depth/residence context above, per channel × level | whenever there are tracks |
| `singlecell_cycle_completion.png` | per channel, the completion fraction per level of the recorded cycles (grey) and of the validated ones (the channel's colour); a level whose division metrics are refused is labelled `refused:` over the channel as the legend names it | where some channel has a finite completion fraction |

#### 5b. Mean cell size in complete lineage trees (cohort view)


A per-lineage test: does the mean cell size fall after a switch, for example reductive division
after a nutrient is withdrawn? Every **founder** on the
split's first frame is followed to each time T in `_TREE_TIMES_H` (hours) after it, through its lineage
tree.

- **What counts.** A tree counts only when it is **complete**: every branch is still tracked at T on
  its pre-jump segment, and every division names two daughters in the same table. Its leaves are
  then the founder's whole progeny. B = ln(Σ leaf area ÷ founder area) is biomass growth,
  N = ln(number of leaves) is number growth, and **S = B − N = ln(mean leaf area ÷ founder area)**
  is the change in mean size.
- **Why this design.** It carries no cycle-completion selection. The naive mother → daughter
  birth-size ratio of view 5 reads −0.14 to −0.22 in a flat steady state.
- **Two trees.** `recorded` takes every recorded division. `validated` requires every division to
  pass view 2a. A validated tree of a level whose division metrics are refused or were never
  validated is left blank, with `division_metrics_status` / `division_status_reason`.
- **Read it as conservative.** Requiring complete trees favours lineages with fewer divisions,
  because each division is one more chance to lose a branch. That pushes S upward, which is why
  the steady-state controls (`baseline`, `starvedDrug` at level 0) read above zero. A fall below them is the
  signal. `complete_fraction` says how many founders this rests on.
- **Outputs.** `singlecell_lineage_trees.csv` (per position × channel × level × tree × T: founders,
  complete trees, `complete_fraction`, `biomass_log_growth`, `number_log_growth`,
  `mean_size_log_change`); `singlecell_lineage_trees_summary.csv` (positions as replicates: mean
  and 95% CI of S); `singlecell_lineage_trees.png` (S against T, one panel per channel, validated
  solid and recorded dashed).
- **What it does not answer:** the adder slope or heritability. It answers only whether mean size
  falls.

#### 6. Growth-resumption lag
- Distribution of lag time before cells resume growth. A cell **resumes** at its first sliding
  window with signed growth ≥ **`_LAG_GROWTH_THRESHOLD`**. That bar is fixed: it is the default of
  `growth_significance.dormant_threshold`, but changing that key does not move it, so with another
  dormant threshold the two stages call different cells growing. The same `_LAG_GROWTH_THRESHOLD` is the
  "no growth, no ratio" bar of views 1b and 3.
- **Interpretation:** longer lags under stress indicate a larger/slower-recovering dormant fraction.
- **The clock starts at the track's first observed frame, not at its first growth estimate.**
  `growth_analysis` reports a sliding-window rate only at the window's midpoint, so even a clean
  track has no rate on its leading frames. Measuring from the first *estimable* window would
  shorten every lag. Two censoring cases are reported rather than folded into the numbers:
  `n_left_censored` counts tracks already growing by the first window their growth could be
  estimated at — onset happened in an interval nobody observed, so the lag is blank and **not** a
  lag of zero — and `n_right_censored` counts tracks that never resume. Both counts are needed to read a small `n_tracks`.
- **`fraction_with_lag`** is over every validated birth whose lag status is known:
  (measured lags > 0 + never resumed) ÷ (measured + left-censored + right-censored).
  It is the share of newborn cells **seen dormant**. A cell that never resumes has the longest lag
  of all, so it counts as lagged. Only a cell already growing when first seen counts as showing no
  lag: left-censored when its first growth estimate comes after its birth frame (onset unobserved),
  or a measured lag of 0 in the rare case that the estimate sits on the birth frame itself. So read
  the fraction as a lower bound. Over the measured lags alone it would be about 1.0, since a lag is
  "measured" above 0 exactly when dormancy was seen.
- **Births from a validated division only** (view 2b): `n_tracks_birth_recorded`,
  `n_tracks_birth_checkable`, `birth_keep_fraction`; a refused level keeps its row with blank lags.

| File | What it shows | Written when |
|---|---|---|
| `singlecell_lag_time_summary.csv` | per channel × level: `n_tracks` (measured lags), `n_tracks_birth_recorded` / `_checkable` / `_validated`, `birth_keep_fraction`, `n_left_censored`, `n_right_censored`, `median_lag_h`, `mean_lag_h`, `fraction_with_lag`, and the division status | a row per channel × level with a recorded or validated birth |
| `singlecell_lag_time_distribution.png` | the measured lags, one histogram per channel | where some lag was measured |
| `singlecell_lag_time_vs_<axis>.png` | median lag vs the axis (mean ± 95% CI across positions), refused levels marked | any axis |

#### 7. Fluorescence intensity (optional, off by default)
- Drawn only with `intensity_analysis: true`: median `intensity_mean` vs the grouping axis
  (`singlecell_intensity_vs_<axis>.png`), a growth-vs-intensity hexbin per channel
  (`singlecell_intensity_vs_growth_<channel>.png`), and the symmetric Pearson/Spearman intensity↔growth
  correlation (`singlecell_intensity_summary*.csv`).
- **`intensity_mean` is relative to its lineage job:** each position × channel × split is divided
  by its own brightest pixel ([[Pipeline Stage Commands]] → *lineage*), so the medians drawn
  against the grouping axis come from positions on different scales.
- **Not with `acquisition.fluorescence_is_expression`:** there `intensity_mean` is Phase brightness,
  so this view is never drawn and `intensity_analysis` is overridden. The reporters are read by
  view 7b below.
- **When to turn it on:** only for an experiment that uses fluorescence as a readout. Where the
  fluorophore just labels a strain (a constitutive marker), its intensity follows cell size and
  activity, so these views add nothing to the growth rate and are left off.

#### 7b. Reporter expression (`acquisition.fluorescence_is_expression`)
In a co-culture a fluorophore is a strain label and its brightness is not a phenotype. Here it is the
opposite: one strain, every cell carrying the reporters, and the fluorescence IS the measurement.
For one strain whose every cell carries reporters (see
[[Pipeline Stage Commands]] → *When fluorescence measures expression*). The tracked channel is
Phase, so the readout is each reporter's `intensity_mean_<channel>` minus a background, drawn
whatever `intensity_analysis` says. Per reporter, per split:
- **Four backgrounds, side by side.** Every figure has a panel and every table a column per background:
  the cell **minus the gap background** (`background_gap_<channel>`, the unsegmented in-crop
  pixels), **minus the outside background** (`background_outside_<channel>`, the frame beyond the
  crop), **minus the local background** (`background_local_<channel>`, the cell-free pixels around
  that cell) and **minus the band background** (`background_band_<channel>`, the cell-free pixels at
  that cell's depth across the chamber). None is established as right: the gap one rises with the signal and can hide a real
  difference, the outside one misses whatever fills the chamber, and both are one number per frame,
  so a field that varies along the chamber reads as expression that varies with depth; the local one
  follows the field but, like the gap one, collects the neighbours' light (a bright cell among
  bright cells reads low on it, so a count of bright cells is too small where they cluster), and is
  NaN in a packed neighbourhood; the band one follows the field along the chamber without being
  carried by one bright cluster, but leaves a bright cell's spill in its dim neighbours' readings
  and does not follow a field that varies across the chamber at one depth
  ([[Pipeline Stage Commands]] → *When fluorescence measures expression*). Read them
  together and keep a condition where the reporter should be off as your control. No view picks one.
- `singlecell_expression_<channel>_over_time*.png` + `singlecell_expression_<channel>_over_time*.csv`: the headline time course. One curve
  per level (coloured by rank, so a medium or strain pairing works as well as a dose), x in hours
  (the recorded acquisition time where the export has it, else the nominal interval), y the mean over
  positions of each position's median cell-frame, shaded ± 95% CI across positions (positions as
  replicates; no band for a single position). The CSV gives, per (level, frame), the drawn values
  (`position_mean_minus_gap` / `position_ci95_minus_gap` and the same for `outside`, `local` and `band`),
  `hours` (the mean over positions), and the pooled medians: `n_cells`, `n_positions`, `median_raw`,
  `median_background_gap`, `median_background_outside`, `median_background_local`,
  `median_background_band`, `median_minus_gap`, `median_minus_outside`, `median_minus_local`,
  `median_minus_band`.
- `singlecell_expression_<channel>_vs_<axis>*.png`: the per-position median against the grouping axis
  (mean ± 95% CI), a panel per background. Drawn on a categorical axis too.
- `singlecell_expression_<channel>_vs_growth*.png`: a hexbin of expression against the cell-frame's
  signed growth, a panel per background, Pearson r in each title.
- `singlecell_expression_summary*.csv` (not the `_positions` table below): per (reporter, level) `n`, median and mean of the raw reading
  and each subtraction, each background's median, the Pearson and Spearman correlation with growth
  per subtraction, and `bleed_through_correction = "none"`. Beside each subtraction's centre, its
  **width**, per background (`<bg>` is `gap`, `outside`, `local`, `band`): `n_minus_<bg>` (the cell-frames
  with a reading; the local background is NaN in a packed neighbourhood, so it can be fewer than
  `n`), the quartiles `q25_minus_<bg>` and `q75_minus_<bg>`, the interquartile range
  `iqr_minus_<bg>`, the median absolute deviation from the median `mad_minus_<bg>` (unscaled, in
  counts) and `mad_over_median_minus_<bg>`, a coefficient of variation that a long tail does not
  inflate as it does the SD over the mean, NaN where the median is zero or below. And the range of
  the kept positions' medians, `position_median_min_minus_<bg>` and `position_median_max_minus_<bg>`,
  so a level whose positions differ more than the levels do shows it on its own row.
- `singlecell_expression_positions*.csv`: the same centre and width per (reporter, channel,
  level, position): `n`, `median_raw`, each background's median, and per background `n_minus_<bg>`,
  `median_minus_<bg>`, `q25_minus_<bg>`, `q75_minus_<bg>`, `iqr_minus_<bg>`, `mad_minus_<bg>`,
  `mad_over_median_minus_<bg>`. Every position has its row: one the pooled row leaves out is kept
  and flagged `sparse_excluded`, `declared_excluded`, `coupled_excluded` or `reporter_excluded`,
  with `bleed_through_correction = "none"`. When every position's reporter readout is declared
  out there is no readout, and no reporter file is written at all, this one included. Its name
  carries no `_summary`, so the warehouse (`friendchip growth-database`) does not read its rows as
  levels. `verify` expects it and the pooled summary beside the time courses, so a run from
  before this table reads incomplete until the stage runs again.
- `singlecell_expression_<channel>_total_over_time*.png` + `singlecell_expression_<channel>_total_over_time*.csv`: what the cells HOLD, which
  growth does not dilute and a division only splits. A cell-frame's **total** is its mean minus a
  background times its mask area (counts µm²). Top row, the **lineage total**: for each founder (a
  track on the split's first frame with no mother in the table), the sum of its descendants' totals
  at each frame, summed through every division, over the descendants **still tracked** there. A
  branch is tracked while it is present on its pre-jump segment, or divided before that frame into
  two daughters that are tracks of the table (the lineage-tree rule, view 5b). A branch that fails
  it (it left through the exit, was lost or was jump-gated) is **untracked** from that frame on and
  leaves the sum; it is never readmitted, so a track back after a gap, and what a jump-gated mother
  later divides into, stay out. A founder with no tracked descendant left has no sum, and an
  unmeasured tracked member blanks the founder at that frame. Middle row, the **rate**
  d(total)/dt of each cell along its own
  track segment, centred on the cell's recorded times (one-sided at a run's ends), never
  differenced across a division or a jump-gate segment; following the cell, it is not mixed up with
  the cells' movement toward the opening. Per frame, each position's median over its summed
  lineages (and over its cell-frames), then the mean ± 95% CI across positions, a panel per
  background in each row (gap, outside, local, band). Bottom row, what the totals rest on, pooled over the level's positions:
  **founders with a tracked descendant** (`lineages_tracked_share` = `n_lineages_tracked` ÷
  `n_lineages`) and the **untracked share** of those founders' lineages,
  `lineage_untracked_share` = `n_lineage_branches_untracked` ÷ (`n_lineage_cells_tracked` +
  `n_lineage_branches_untracked`): each untracked branch counts once, whatever it has divided into
  since it was lost, so the share is a lower bound on the share of the lineages' cells missing from
  the sum. The CSV gives per (level, frame) `hours`, `n_positions`, `n_lineages` (founders),
  `n_lineages_tracked`, `n_lineage_cells_tracked`, `n_lineage_branches_untracked`, the two shares,
  and per background `n_lineages_tracked_minus_<bg>` (founders summed: a tracked descendant, every
  one measured), `n_rate_minus_<bg>` (cell-frames with a
  rate), and for `lineage_total` and `rate` each `n_positions_<value>_minus_<bg>` (positions with a
  value that frame), `position_mean_<value>_minus_<bg>` and `position_ci95_<value>_minus_<bg>`,
  plus `n_positions_reporter_excluded`. Its foot caption says what the total is and that there is no
  bleed-through correction; that the two fluorescent proteins mature at different speeds, and why
  a lineage's sum drops, are *How to interpret* 10 and 11.
  `verify` expects the figure and the table, so a run from before this view reads incomplete
  until the stage runs again.
- **Counts every cell-frame.** The reporter rows are taken from the lineage table as read, every
  jump-gate segment, like the cell-number rate: expression is a per-cell-frame measurement, and
  the pre-jump restriction the division views use would drop real readings.
- **No bleed-through correction exists.** A reporter's reading in a cell also carries the other
  reporter's light and the chamber's, so each figure says so on its face. With two reporters every
  view is per reporter.
- **An older table is refused.** If any lineage table lacks one of a reporter's columns the stage
  stops with rc=1 before writing anything, naming the table and column; run `lineage` again. It
  never falls back to `intensity_mean`.
- A position × channel below `growth_analysis.min_cells_per_frame` (counted on Phase) leaves these
  pooled views like every other one.
- **A position whose reporter readout you declared out** (`acquisition.reporter_excluded_positions`,
  with its reason; [[Pipeline Stage Commands]] → *A position whose reporter readout is wrong*) leaves
  every one of these views that pools positions, and nothing else here (the per-position summary
  keeps its row, flagged `reporter_excluded`): its growth,
  divisions and size stay in every other view. The time course and the summary count it per level
  in `n_positions_reporter_excluded`; each reporter figure names it on its foot caption; the message
  and `details.reporter_excluded` name it with its reason, and each split's `_job.json` records it, so
  a changed list reads stale. A level whose every position is declared out has no row, and the log
  says so.

#### 8. Track-QC panel
- Distributions of track length, the ln(area) growth-fit **R²**, and the **negative-window fraction**
  (the share the positive-only metric discards).
- **Interpretation:** a quality/sanity panel — low R² tracks or a high negative-window fraction tell
  you how much the positive-only metric is hiding (see [[Analysis Growth Rate Metric]]).
- Files: `singlecell_track_qc.png` (the three distributions, one colour per channel) and
  `singlecell_track_qc_summary.csv` (per channel: `n_tracks`, `median_n_frames`,
  `median_r_squared`, `median_neg_window_frac`), pooled over every level. Track length is the
  pre-jump track's whole length in frames.

### Multi-generation extras

- **Heritability decay** over multiple generations + within-track growth autocorrelation — how long a
  growth state persists down a lineage.
  The decay reads validated divisions only (view 2b): every link on a chain is a validated division
  and the last cell need not complete (see 2b), with
  `n_pairs_recorded` / `n_pairs_checkable` / `pair_keep_fraction` per gap.
- **Files.** `singlecell_heritability_decay.png` (Pearson r against the generation gap, 1 to `_HERITABILITY_MAX_GENERATIONS`,
  per channel) and `singlecell_heritability_decay_summary.csv` (per channel × `generation_gap`:
  `n_pairs`, `pearson_r`, the validation columns and `status`, view 2b);
  `singlecell_growth_autocorrelation.png` (the mean within-track autocorrelation against the lag
  in frames, 1 to `_AUTOCORR_MAX_LAG`, ± 95% CI across tracks) and `singlecell_growth_autocorrelation_summary.csv`
  (per channel × `lag`: `n_tracks`, `mean_acf`, `std_acf`). Both are pooled per channel (view 2b →
  *Pooled per channel*); the autocorrelation reads every level, refused ones included.
- **Both carry the same depth/residence context as the completion table above**, because both are
  computed on subsets that get *more* selective the further out you look: a generation gap of k needs
  an unbroken chain of k ancestors in the same position, and lag L needs a track with at least one
  pair of growth windows exactly L frames apart (lags are absolute frame differences; a frame without
  an accepted window contributes no pair). In a one-exit chamber, the tracks that qualify are the ones that stayed.

  | table | columns | reported subset |
  |---|---|---|
  | `singlecell_heritability_decay_summary.csv` | `n_paired` / `n_unpaired`, `mean_depth_um_paired` / `_unpaired`, `depth_um_bias` (+ the same for `residence_frames`) | tracks that contributed a pair at gap k |
  | `singlecell_growth_autocorrelation_summary.csv` | `n_reported` / `n_absent`, `mean_depth_um_reported` / `_absent`, `depth_um_bias` (+ residence) | tracks that reached that lag |

  Both counts are given because a bias means nothing without the size of the groups it compares —
  on a real experiment the paired group shrinks by ~5× between gap 1 and gap 4.

  > **In the decay table, read `depth_um_bias` and ignore `residence_frames_bias`.** The unpaired
  > group is "every track that did not contribute at gap k", which is mostly **founders** — tracks
  > whose mother is not in the file, usually because they were present from the first frame. Those
  > are the longest-resident cells there are, so they pull the unpaired residence mean up and the
  > bias goes *negative* (−48 frames in one channel of one experiment's drug split) even while the paired subset is
  > still the one that stayed. That is genealogy, not censoring. A founder is not preferentially
  > deep, so `depth_um_bias` carries no such confound and stays positive. The autocorrelation table
  > has no founders in its comparison and both of its columns read normally.

  **Why it matters:** an r or ACF that decays has two possible causes — the growth state genuinely
  fading, or the sample drifting toward deeper, longer-resident cells as the gap grows. A bias that
  stays flat across k or lag means the decay is real memory loss; a bias that *grows* means part of
  what you are seeing is the subset changing under you. Residence bias is partly tautological (you
  cannot reach lag 10 in 5 frames); **depth bias is not**, and is the one to read. The bias is blank
  where one side is empty — every track reaches lag 1, so there is nothing to compare it against.

### The reading in full

1. **Read the status before the number.** Every division-based value carries
   `division_metrics_status` / `division_status_reason` (per level) or `status` / `status_reason`
   (per channel). `refused` means validation kept fewer than `_DIV_KEEP_FLOOR` of the level's
   checkable divisions, or fewer than `_DIV_KEEP_RELATIVE_MIN` × the reference level's share: most
   recorded divisions there are tracker artefacts, so the rates are blank and the figures leave the
   level out. `unassessed` (fewer than `_DIV_MIN_CHECKED` checkable divisions) and `unvalidated`
   (no mask stack to check against) keep the recorded rates, but nothing judged them. The
   generation time and the interdivision rate have a status of their own,
   `generation_time_status` / `generation_time_reason`: blank when `median_not_reached`,
   `insufficient`, `unvalidated` or `refused` (view 2), and kept when the level is `unassessed`. The
   validated-cycle views carry no estimate when `unvalidated`, nor when `insufficient` (fewer than
   `_CYCLE_MIN_UNITS` units, or `_MIXED_MIN_PAIRS` pairs for the mixed-effects fit). A blank is never a zero. `singlecell_division_validation.csv` keeps a
   refused level's per-position values as the evidence; do not read them as rates (views 2a, 2b).
2. **A validated division rate is a lower bound on artefact removal, not a measured rate**, even
   where the status is `ok`. A mother that is two merged cells passes validation. To check a count,
   read `k_div_validated_over_cell_number`: 1 means the divisions agree with how fast the number of
   cells grew, d ln N/dt, which needs no division call. `rate_split` reads below `rate_interdiv`
   even in balanced growth (about ln 2 ×), so compare their trends, not their values (view 2).
   Read `n_validated_births_followed` and `n_validated_cycles_completed` beside the interdivision
   rate: a median resting on few completed cycles moves with each of them. Where it is blank read
   the split rate alone. The small-daughter columns are a count only: nothing is removed for them. The first
   `_KDIV_SPLIT_START_FRAMES` frames of each split are not counted (views 1b, 2, 2a).
3. **Growth per division against 1/ln 2.** `elong_div_balance` on the dashed line is balanced growth;
   above it the cells lengthened without dividing as often. Read `elong_div_balance_validated`:
   where tracker artefacts inflate k_div, the recorded ratio falls below the line. A
   level whose growth is below `_LAG_GROWTH_THRESHOLD` has no ratio. In a split that follows a
   medium switch the ratio includes the post-switch transient, and `switch_transient_note` says so;
   the figures name its frames. Those frames need not be steady state (after a medium switch cells
   can divide while shrinking for hours), so read the ratio as a mixed value, or the split as a
   trajectory (views 1b, 3).
4. **The cycle views describe the cells that finished a cycle.** Heritability, its decay and size
   homeostasis rest on validated cycles, a subset that leans toward short cycles and toward cells
   that stayed (the lag needs only a validated birth). The chamber has a single opening, so a deep cell is also a
   long-resident one. Read
   `validated_cycle_share_of_observable_tracks` beside the slope, and `depth_um_bias` in the cycle-completion,
   decay and autocorrelation tables: a large positive bias means the result describes the deep,
   long-resident cells, not the chamber. How the censored tracks ended is counted, not assumed:
   read `n_censored_lost` (lost by tracking inside the chamber) against `n_censored_exited`
   (vanished within `_EXIT_DEPTH_UM` of the opening). In the decay table read `depth_um_bias`, not
   `residence_frames_bias` (view 5, *Multi-generation extras*).
5. **A pooled r mixes levels.** The per-channel Pearson and Spearman r, the decay and the
   homeostasis slope pool every level kept, so a difference in mean growth or size between levels
   moves them without any inheritance or size control inside a level. Read the mixed-effects
   `heritability_slope`, which gives each chamber its own intercept, and `position_icc` beside it.
   Where `random_intercept_degenerate = 1` the slope is still right but its SE, CI and p treat every
   pair as independent; `converged` does not say this (views 2b, 4).
6. **The adder / sizer / timer label is a bucket on a slope.** It is written only with at least
   `_HOMEOSTASIS_MIN_CYCLES` validated cycles and a 95% CI half-width at most
   `_HOMEOSTASIS_MAX_SLOPE_CI`, and that CI can still reach the next bucket. Cycles born within
   `_SWITCH_TRANSIENT_H` after a medium switch are left out, so a short split after a switch reads
   `insufficient`, which is the intended outcome. Whether mean cell size falls is answered by the
   lineage trees, not the slope: there S reads above zero in steady state, because complete trees
   favour lineages that divided less, so compare a level with its steady controls, and read
   `complete_fraction` for how many founders it rests on (views 5, 5b).
7. **The lag leaves out what it could not see.** A cell resumes at its first window at or above
   `_LAG_GROWTH_THRESHOLD`, a fixed bar that does not follow
   `growth_significance.dormant_threshold`. `n_left_censored` counts cells already growing when
   first measurable, whose onset nobody saw: not a lag of zero. `n_right_censored` counts cells
   that never resumed. `median_lag_h` covers the measured lags only, so read both counts beside it.
   `fraction_with_lag` counts a cell that never resumed as lagged and a left-censored one as not,
   so it is a lower bound: the share of newborn cells *seen* dormant (view 6).
8. **Shape and size.** The filamented fraction is relative to each channel's own untreated control
   (its `filament_percentile` length), so it reads the same share at level 0 for every strain by
   construction and is blank without a level 0; compare strains on the absolute long-cell fraction instead. A long mask can be two
   cells merged, or a narrow mask on a chamber wall, so a level-0 long-cell share can read high. In
   the size-over-time curves a solid line above its dashed pre-jump twin is lifted by post-jump
   masks: open a few in the montage before reading it as filamentation (views 1, 1b, 1c).
9. **Circularity counts cell-frames.** Every cell-frame of the split enters a chamber's ridge, so a
   cell counts once per frame it is in view and the cells that stay longest, such as filaments that
   stopped dividing, weigh most. A ridge pooled over the split also mixes the early cells with the
   late ones: a ridge that is wide because the cells changed through the split looks like one that
   is wide because they differ. `singlecell_circularity_ridges_over_time` and the table's window
   rows tell the two apart: read them before calling a wide ridge a varied population. The value is
   a property of the mask, so a long mask that is two cells end to end reads as one elongated cell,
   as in views 1 to 1c; a low `solidity_p05` points at bent cells and at merged masks, and the
   montage says which. A value above 1 (`share_above_1`) is a small mask whose pixel outline reads
   short, not a rounder-than-round cell. **An interface ridge** holds only the cell-frames whose
   partner fraction within R passes the scope's cut: a partner-rich subset, which also sits at
   particular depths of the chamber, where the medium differs. So a difference between it and its
   dashed whole-chamber ridge can be where those cells are, not who their neighbours are; compare
   it with a split or a level where partners should make no difference. The 5, 10 and 15 µm discs
   are nested and each has its own cut, so a trend across them is not a distance effect. A ridge
   from fewer than `CIRCULARITY_MIN_CELL_FRAMES` cell-frames is not drawn: its baseline says how
   many there were (view 1d).
10. **The reporter time course is a concentration.** Growth dilutes the cell's mean minus a
   background: it falls while the cells grow faster than they make the protein, and holds where
   growth stops even if they make none, so read it beside the growth rate. No bleed-through correction exists: each reading also holds the other
   reporter's light. The two fluorescent proteins mature at different speeds, so an onset in one is
   not comparable with an onset in the other. Read every background: a difference that holds under
   one alone is not established. A reading that rises or falls with depth under the gap and outside
   backgrounds but not under the local one is the field, not the cells; near the opening the local
   one still leaves part of a steep field gradient ([[Analysis Chamber Depth]]). Keep a condition where the reporter should be off as the control.
   The per-position median (view 7b) pools every depth of the chamber.
   **The width is not the shape.** The IQR, MAD and MAD over the median in
   `singlecell_expression_summary` say how wide a level's readings are, not whether they form one
   group or two: a uniform population and a mixture of a dim majority and a bright minority can
   share a median and a width, and nothing in these tables tells them apart. Each width pools every
   cell-frame of the split, so a reading that changes over time widens it as much as cell-to-cell
   variation does; read the time course beside it. MAD over the median is unstable where the median
   is near zero (a subtraction close to its background) and NaN at or below it; the IQR and MAD in
   counts stay comparable there. Before comparing two levels, read
   `singlecell_expression_positions` or the `position_median_min_minus_<bg>` /
   `position_median_max_minus_<bg>` range: a difference between levels smaller than the spread
   between one level's positions is not established by a single experiment.
11. **The reporter total.** `singlecell_expression_<channel>_total_over_time` follows what the cells
    hold, which growth does not dilute: a lineage total that stays flat while the lineage grows
    means no net new protein. Before reading its shape:
    - **The lineages behind it lose branches.** Each sum covers only the descendants still
      tracked, so a branch leaving through the exit, lost or jump-gated takes its share of the
      total with it: a step down in the curve where `lineage_untracked_share` rises, or where
      `lineages_tracked_share` or `n_positions_lineage_total_minus_<bg>` drops, is a change of
      membership, not of expression. The totals from different frames are comparable only where the
      untracked share is small. The branches that stay are those that divided less and stayed in
      the chamber, deep in it rather than near the opening.
    - **A background error grows with the lineage.** The total is (mean − background) × area, so a
      background read wrong by a fixed amount adds that amount times the lineage's whole area,
      which rises as the lineage grows, as synthesis would. Where the backgrounds give totals
      with different slopes, the background is driving the slope. Either total can be negative.
    - **The rate is a derivative of a noisy reading**, taken along each cell's own track segment and
      never across a division, so it follows the cell, not the cells' drift toward the opening. On
      a post-jump segment the mask may cover two cells, and the cell's total with it; the lineage
      total reads only pre-jump segments.
    - Bleed-through and maturation apply here as in step 9 (view 7b).
12. **What a pooled number leaves out.** A position × channel below
    `growth_analysis.min_cells_per_frame` leaves every pooled number for that channel; in a dose
    split its prototroph / auxotroph partner leaves with it, and a position you declared excluded
    leaves for both strains. The per-position tables keep them, flagged. A position in
    `acquisition.reporter_excluded_positions` leaves only the reporter views. Each is named in the
    stage's `details` and on the per-level figures' foot captions. k_div, the generation time, the lag and the
    lineage-tree times run on the nominal frame interval; the growth rate, the size and reporter
    time courses on the recorded times (*Which clock each time uses*).

### Constants

The fixed numbers this page names, in the views and in *The reading in full*, are module
constants, checked against the code:

| Constant | Value |
|---|---|
| `friendchip.runners._helpers.divisions._DIV_KEEP_FLOOR` | 0.5 (the keep fraction below which a level is refused) |
| `friendchip.runners._helpers.divisions._DIV_KEEP_RELATIVE_MIN` | 0.85 (× the reference level's keep fraction) |
| `friendchip.runners._helpers.divisions._DIV_MIN_CHECKED` | 20 (checkable divisions at a level and at its reference) |
| `friendchip.runners.single_cell_analysis._KDIV_SPLIT_START_FRAMES` | 4 (frames at each split's start left out of k_div) |
| `friendchip.runners.single_cell_analysis.CIRCULARITY_BIN_WIDTH` | 0.005 (the width circularity and solidity are binned at; the table's quantiles are good to it) |
| `friendchip.runners.single_cell_analysis.CIRCULARITY_MAX` | 1.2 (the top of the binned range; values above it are counted apart) |
| `friendchip.runners.single_cell_analysis.CIRCULARITY_RIDGE_BANDWIDTH` | 0.025 (the ridges' Gaussian smoothing, in circularity) |
| `friendchip.runners.single_cell_analysis.CIRCULARITY_TIME_WINDOWS` | 3 (equal windows of the split's frames in the over-time figure and the table) |
| `friendchip.runners.single_cell_analysis.CIRCULARITY_MIN_CELL_FRAMES` | 100 (the fewest cell-frames a ridge is drawn from) |
| `friendchip.runners.single_cell_analysis._TEST_MAX_POSITIONS` | 2 (selected tracked positions a `--test` run reads) |
| `friendchip.runners.single_cell_analysis._CYCLE_MIN_UNITS` | 3 (validated pairs or cycles behind a per-channel estimate, and validated cycles behind a generation time) |
| `friendchip.runners.single_cell_analysis._MIXED_MIN_PAIRS` | 20 (validated pairs behind the mixed-effects fit) |
| `friendchip.runners.single_cell_analysis._MIXED_MIN_POSITIONS` | 2 (positions behind the mixed-effects fit: one random intercept per position) |
| `friendchip.runners.single_cell_analysis._CYCLE_MIN_FRAMES` | 2 (frames a cycle spans at least, birth and division frames included) |
| `friendchip.runners.single_cell_analysis._HOMEOSTASIS_MIN_CYCLES` | 10 (validated cycles behind an adder / sizer / timer label) |
| `friendchip.runners.single_cell_analysis._HOMEOSTASIS_MAX_SLOPE_CI` | 0.5 (the slope's 95% CI half-width) |
| `friendchip.runners.single_cell_analysis._HOMEOSTASIS_SIZER_MAX_SLOPE` | -0.5 (the slope at or below which the label is sizer) |
| `friendchip.runners.single_cell_analysis._HOMEOSTASIS_TIMER_MIN_SLOPE` | 0.5 (the slope at or above which the label is timer) |
| `friendchip.runners.single_cell_analysis._HOMEOSTASIS_ADDER_MAX_ABS_SLOPE` | 0.25 (the \|slope\| below which the label is adder; between the cuts it is intermediate) |
| `friendchip.runners.single_cell_analysis._SWITCH_TRANSIENT_H` | 3.0 h (after a medium switch) |
| `friendchip.runners.single_cell_analysis._LAG_GROWTH_THRESHOLD` | 0.02 h⁻¹ (signed per-window growth) |
| `friendchip.runners.single_cell_analysis._EXIT_DEPTH_UM` | 3.0 µm (from the imaged opening) |
| `friendchip.runners.single_cell_analysis._FILAMENT_MIN_BIN_WINDOWS` | 20 (windows in a length bin, for it to be drawn) |
| `friendchip.runners.single_cell_analysis._LONG_CELL_REFERENCE_MEDIAN_UM` | 2.68 µm (the reference median cell length, for the two sensitivity thresholds) |
| `friendchip.runners.single_cell_analysis._LONG_CELL_SENSITIVITY_MULTIPLES` | (2.0, 3.0) (× the reference median: the two sensitivity thresholds) |
| `friendchip.runners.single_cell_analysis._HERITABILITY_MAX_GENERATIONS` | 4 (the deepest generation gap of the decay) |
| `friendchip.runners.single_cell_analysis._AUTOCORR_MAX_LAG` | 10 (frames, the longest autocorrelation lag) |
| `friendchip.runners.single_cell_analysis._RATIO_AXIS_HEADROOM` | 1.15 (× the largest pooled value: the coupling-ratio axis's top before it is kept in range) |
| `friendchip.runners.single_cell_analysis._RATIO_AXIS_MIN_TOP` | 2.0 (the lowest top of that axis; × 1/ln2 on the growth-per-division row) |
| `friendchip.runners.single_cell_analysis._RATIO_AXIS_MAX_TOP` | 4.0 (the highest top of that axis; × 1/ln2 on the growth-per-division row) |
| `friendchip.runners.single_cell_analysis._TREE_TIMES_H` | (0.5, 1.0, 1.5, 2.0, 2.5, 3.0) (h after the split's first frame, the lineage-tree times T) |
| `friendchip.runners._helpers.divisions._DIV_CONTAINMENT_MIN` | 0.3 (share of each daughter's birth mask inside the mother's) |
| `friendchip.runners._helpers.divisions._DIV_CONTAINMENT_DILATION_PX` | 1 px (the mother's mask is dilated by this first) |
| `friendchip.runners._helpers.divisions._DIV_PERSISTENCE_MIN_FRAMES` | 2 (frames the smaller daughter's track must last) |
| `friendchip.runners._helpers.divisions._DIV_REMERGE_WINDOW_FRAMES` | 6 (frames the daughters are followed for a re-merge) |
| `friendchip.runners._helpers.divisions._DIV_REMERGE_COVERAGE` | 0.7 (share of the two followed objects one label must cover) |
| `friendchip.runners._helpers.divisions._DIV_REMERGE_DAUGHTER_ON_LABEL` | 0.5 (share of each daughter's pixels on that label) |
| `friendchip.runners._helpers.divisions.SMALL_DAUGHTER_MAX_SHARE` | 0.2 (the smaller daughter's area, as a share of the mother's, below which a division is counted small-daughter) |
| `friendchip.runners._helpers.divisions.LARGE_DAUGHTER_MIN_SHARE` | 0.8 (the larger daughter's share at or above which it is) |
| `friendchip.runners._helpers.divisions._DIV_UNMATCHED_WARN_SHARE` | 0.05 (share of a lineage folder's divisions whose labels do not match the mask stack, above which the log warns) |

### Config

| Key | Effect |
|---|---|
| `filament_percentile` | percentile of the untreated (level 0) length distribution used as the filament threshold (default 95.0); no level 0, no threshold — see view 1 |
| `long_cell_threshold_um` | the filamentation section's absolute long-cell length in µm (default 4.08); webapp: Pipeline Settings → Single-cell analysis → *Long-cell threshold* — see view 1b |
| `intensity_analysis` | draw view 7 (default **false**); webapp: Pipeline Settings → Single-cell analysis → *Intensity analysis*. Overridden by `acquisition.fluorescence_is_expression`: view 7b is drawn instead |
| `expt_config` | optional override of the experiment type, which sets which channel is drawn as which cell type (figure colours and legend names; `ProtAux`, `AuxProt`, …). Default blank: `general.experiment_type`, then the sample sheet. A value that contradicts the sample sheet is used, with a warning in the log. Figures only: no number changes |
| `growth_analysis.time_between_images_min` | read from `growth_analysis`, not set here: the nominal frame interval behind every time not on the recorded clock (*Which clock each time uses*, above) |

> **`--positions` narrows this stage.** `positions.selected` (which `--positions` sets for one run) picks the tracked positions it reads, and every pooled table and figure in `whole_chamber/single_cell/` is rebuilt from those alone; a later run over every position replaces them. When the selection leaves a tracked position out, the stage message says *Narrowed by positions.selected (--positions) to …*, `details.positions_selected` lists the positions read, and each split's `_job.json` records them, so `verify` and `friendchip status` call the output of a narrowed run stale under a config selecting other positions, and a full run's output stale under the narrowed one. A selection naming every tracked position (as the one `bio2tiff` saves does) records nothing. A selected position with no lineage rows in any split is named in the message and in `details.positions_without_data`, whatever the outcome; a selection naming no tracked position stops the stage with exit code 1. `--test` then reads the first `single_cell_analysis._TEST_MAX_POSITIONS` of the selected positions.

> Dose grouping requires a sample sheet (`Metadata.txt`) and **fails fast on partial metadata**. The
> intensity and homeostasis views require the optional columns; they degrade gracefully if absent.

> **Split-aware:** a multi-split timelapse is analysed separately per split, into
> `single_cell/<split>/` subfolders (e.g. `single_cell/baseline/`, `single_cell/starved/`). Each file also carries the split token after its scope token (`singlecell_shape_summary_whole_chamber_starved.csv`), so it still says which split it describes once it leaves the folder — the one `<analysis>/<split>/<name>_<scope>_<split>.ext` layout every split-aware analysis uses.
> An unsplit experiment writes flat to `single_cell/` and drops only the split folder and the split token; its names keep `_whole_chamber`.
> Whole chamber only (lineages cross the interface): the tree is `whole_chamber/<analysis>/`, every name carries `_whole_chamber` before the split (`singlecell_shape_summary_whole_chamber_starved.csv`), and a copy an older version left at the `Growth_rates_analysis/` root is never read: re-run the stage.
