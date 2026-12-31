# Analysis: Single-Cell Physiology

> Task-first guide: [[Guide Growth Elongation and Division]].

**Stage:** `single_cell_analysis` · **Env:** `bioio` · **Output:** `Growth_rates_analysis/whole_chamber/single_cell/` (circularity and length also under each interface scope)

This stage reads the per-cell lineage tables for what a population mean hides: cell shape, division,
inheritance of growth rate, size control and fluorescence. Most views give one value per level of the
grouping axis. Heritability, its decay, the growth autocorrelation, size homeostasis and track QC give
one value per channel, pooled over the levels (view 2b → *Pooled per channel*).

A view whose column is missing is skipped and the rest of the stage runs. A figure with nothing to
draw is not written.

## What you do with it

You have each position's lineage table and growth fit, and you want to know what the cells did
beneath the chamber's mean growth rate. Did they lengthen without dividing? How often did they really
divide? Does a fast mother have fast daughters? How do they control their size, and how long does a
newborn wait before it grows?

- Run `growth_analysis` first, then the `single_cell_analysis` stage ([[Analysis Stage Commands]]).
  The stage writes a folder per split.
- Read each split on its own, and each view per level of the grouping factor.
- Before you read any number based on divisions, read its status column. A refused rate is blank,
  never zero (*How to interpret* 1).
- With reporters (`acquisition.fluorescence_is_expression`), read their figures with
  [[Analysis Reporter Expression]].
- To find whether filamentation or division is behind a growth difference, follow
  [[Guide Growth Elongation and Division]] through these files.

## Reading the figures

Each name ends `_whole_chamber[_<split>].png`. Reference describes each numbered view and its files.

| Figure | What it shows | How to read it |
|---|---|---|
| `singlecell_length_vs_<axis>`, `singlecell_filament_fraction_vs_<axis>` | Median cell length and filamented fraction per level (view 1) | A fraction rising with dose is a sign of blocked division. The fraction is relative to each channel's own level 0: compare strains on the long-cell fraction |
| `singlecell_filamentation_long_cell_biomass_vs_<axis>`, `singlecell_filamentation_length_distribution`, `singlecell_filamentation_growth_by_length` | Share of biomass in long cells, biomass-weighted length distribution, growth by length bin (view 1b) | Shows whether long cells hold enough biomass, growing differently, to move the reported rate |
| `singlecell_filamentation_division_coupling_vs_<axis>` | Top: growth per division against 1/ln 2. Bottom: divisions per cell-hour over the cell-number rate, against 1. Recorded grey, validated coloured (view 1b) | Top: above 1/ln 2, cells lengthened without dividing as often. Bottom: a validated ratio well above 1 means divisions the cell number does not account for |
| `singlecell_size_over_time` | Length, area and width per level, frame by frame, the pre-jump twin dashed (view 1c) | Shows when cells lengthen or widen after a switch. A solid line above its dashed twin is lifted by post-jump masks |
| `singlecell_circularity_ridges`, `singlecell_circularity_ridges_over_time` | Each chamber's distribution of cell circularity, coloured by level, then the same per third of the split (view 1d) | A ridge moving left means longer cells. Check the over-time figure before you call a wide ridge varied |
| `singlecell_length_ridges`, `singlecell_length_ridges_over_time` | The same for cell length, in interface scopes only (view 1e) | Solid right of dashed: cells are longer at the interface |
| `singlecell_division_rate_vs_<axis>`, `singlecell_generation_time_vs_<axis>`, `singlecell_elongation_division_decoupling` | The two division rates, the generation time, and growth per division, positions as dots (views 2, 3) | The split-based rate reads about ln 2 × the interdivision rate in balanced growth. The foot line names a level without a generation time |
| `singlecell_heritability_<channel>`, `singlecell_heritability_mixed_effects_<channel>`, `singlecell_heritability_decay`, `singlecell_growth_autocorrelation` | Mother against daughter growth, without and with an intercept per position; r against the generation gap; correlation within a track against the lag (view 4, *Multi-generation extras*) | Read the mixed-effects slope, not the pooled r. A decay is memory loss only where the depth bias stays flat |
| `singlecell_size_homeostasis`, `singlecell_cycle_completion` | Added size against birth size with each channel's fit; the share of cells completing a cycle per level (view 5) | The label is a bucket on the slope. Where few cells completed a cycle, the label rests on a narrow sample |
| `singlecell_lineage_trees` | Change in mean cell size in complete lineage trees against time, validated solid, recorded dashed (view 5b) | The change reads above zero in steady state. A fall below the steady controls is the signal |
| `singlecell_lag_time_distribution`, `singlecell_lag_time_vs_<axis>` | The measured lags, and the median lag per level (view 6) | Read the censored counts in the table beside it |
| `singlecell_expression_<channel>_over_time`, `_vs_<axis>`, `_vs_growth`, `_total_over_time` | Each reporter's reading and total (view 7b) | [[Analysis Reporter Expression]] → *Reading the figures* |
| `singlecell_growth_vs_length_<channel>`, `singlecell_intensity_vs_<axis>`, `singlecell_intensity_vs_growth_<channel>`, `singlecell_track_qc` | Growth against length per cell-frame; the optional intensity views; track length, fit R² and negative-window fraction (views 1, 7, 8) | The hexbin's title gives the growth–length r. Track QC shows how much the positive-only rate hides |

## How to interpret

1. **Read the status before the number.** A number based on divisions carries `division_metrics_status`
   (per level) or `status` (per channel), with the reason in words beside it. `refused` means the
   recorded divisions there cannot be trusted, and the rates are blank. `unassessed` and `unvalidated`
   keep the recorded split rate, but nothing judged that rate. A blank is never a zero. For the
   generation time, `generation_time_status` gives the reason (views 2, 2a, 2b).
2. **A validated division rate is not a measured rate**, even where the status is `ok`. Validation
   removes only the artefacts its criteria catch, and a mother that is two merged cells passes. Check a
   count with `k_div_validated_over_cell_number`: 1 means the divisions agree with how fast the number
   of cells grew (views 1b, 2a).
3. **Growth per division is read against 1/ln 2.** `elong_div_balance` on the dashed line is balanced
   growth. Above the line, cells lengthened without dividing as often. Read
   `elong_div_balance_validated`, because tracker artefacts pull the recorded ratio below the line
   (view 3).
4. **The cycle views describe the cells that finished a cycle.** That subset leans toward short cycles
   and toward cells that stayed. Read `validated_cycle_share_of_observable_tracks` beside the slope, and
   `depth_um_bias` in the completion, decay and autocorrelation tables. A large positive bias means the
   result describes the deep, long-resident cells, not the chamber (view 5, *Multi-generation extras*).
5. **A pooled r mixes levels.** Read the mixed-effects `heritability_slope` and `position_icc`. Where
   `random_intercept_degenerate = 1`, read the slope but not its SE, CI or p; `converged` does not warn
   you (views 2b, 4).
6. **The adder / sizer / timer label is a bucket on a slope.** The stage writes it only when the slope
   is precise, and the slope's CI can still reach the next bucket. The lineage trees, against the
   steady controls, answer whether mean cell size falls (views 5, 5b).
7. **The lag leaves out what it could not see.** `n_left_censored` is not a lag of zero, and
   `n_right_censored` cells never resumed. Read both beside `median_lag_h`. `fraction_with_lag` is a
   lower bound on the share of newborn cells seen dormant (view 6).
8. **A long mask is not always a long cell.** The mask can be two merged cells, or a narrow mask on a
   chamber wall. The filamented fraction is blank without a level 0 (views 1, 1b, 1c).
9. **Circularity and interface length count cell-frames**, and long-staying cells weigh more. A low
   `solidity_p05` points at bent cells or merged masks. An interface ridge is a partner-rich subset at
   particular depths: read it against its dashed one (views 1d, 1e).
10. **Some chambers are not in the pooled numbers.** A sparse position, its dose-split partner and a
    position you declared excluded leave every pooled number. The per-position tables flag them, and
    `details` and the figures name them (*What every view shares*).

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

*What do the individual cells do that a chamber's mean growth rate hides?* A growth rate says how fast
biomass grows, not how. The views ask whether cells lengthen without dividing, whether a recorded
division is real, and how often cells divide. They also ask whether growth rate is inherited, how a
cell decides when to divide, and how long a newborn waits before it grows.

### Where the method comes from

| View | Origin |
|---|---|
| Filamentation, size over time, track QC | Descriptive statistics of each mask's length (major axis), width (minor axis) and area. The thresholds are FriendChip's. |
| Circularity | 4π · area / perimeter², as TrackMate reports it. |
| Division validation | FriendChip's own rule, tuned against divisions scored by eye (view 2a). |
| Division rate, growth per division | The balanced-growth relation: in steady exponential growth, divisions per cell-hour equal the growth rate. |
| Generation time | The Kaplan-Meier estimator of a time to an event with censored observations: Kaplan & Meier (1958), *J. Am. Stat. Assoc.* |
| Heritability, its decay, growth autocorrelation | Pearson and Spearman correlation, and a linear mixed model with a random intercept per position (statsmodels; see [[Analysis Growth Significance]] → *Background*). |
| Size homeostasis (adder / sizer / timer) | The added-size-versus-birth-size test of the "adder" model of bacterial size control: Amir (2014), *Phys. Rev. Lett.*; Campos et al. (2014), *Cell*; Taheri-Araghi et al. (2015), *Curr. Biol.* The slope cut points and the precision gate are FriendChip's. |
| Mean size in complete lineage trees (5b) | Defined in FriendChip. |
| Growth-resumption lag | Descriptive, defined in FriendChip. |

### Why it is used here

- **The data are already there.** The lineage table holds shape, division and ancestry for every
  tracked cell. This stage adds no new measurement.
- **A drug dose can act through shape and division, not only through biomass.** A cell that elongates
  without dividing grows in area at an ordinary rate, and the growth rate alone cannot tell it from
  normal growth.
- **Tracking invents divisions.** A fragment or a neighbour linked as a daughter reads as a division
  that never happened. Views that rest on divisions therefore read validated divisions, or show them
  beside the recorded ones, and refuse a level where validation removes too many.
- **Chambers are the replicates.** Cells in one chamber share a medium supply and a dose. A per-level
  mean with an interval is therefore a mean over positions, and the mixed model counts positions, not
  mother–daughter pairs, as the replication unit.
- **A chamber has a single opening onto the medium channel.** Depth is the distance from it. Cells that
  stay long enough to finish a cycle are not a random sample of the chamber, and the depth and
  residence columns measure that selection.

### The mathematics

**Notation:**

- A = a mask's area (µm²), L = its major axis (µm).
- g = a cell-frame's signed per-window growth rate (natural log, h⁻¹), from `growth_analysis`.
- A cell-frame = one cell in one frame.
- Δt = the nominal frame interval (h).
- A track is one cell, from its birth (or the first frame) to its division or loss.
- "Mean ± 95% CI over positions" means mean ± t₀.₉₇₅,ₙ₋₁ · SD/√n over the level's n positions.
- An upper-case name in the block below is a fixed constant (*Constants*, under Reference).
  `filament_percentile` and `long_cell_threshold_um` are settings.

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
                    refused ⇔ keep < _DIV_KEEP_FLOOR  ∨  keep_reference < _DIV_KEEP_FLOOR
                              ∨  keep < _DIV_KEEP_RELATIVE_MIN · keep_reference
                              (n_checked ≥ _DIV_MIN_CHECKED at the level and at the reference)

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
```

- **Why 1/ln 2 and not 1.** Each division adds one cell, and cell number grows at k_div per hour. In
  balanced growth, number and biomass grow at the same rate λ, which makes k_div = λ and
  λ / (ln 2 · k_div) = 1/ln 2. For the same reason `rate_split` reads about ln 2 × `rate_interdiv` in
  balanced growth (view 2).
- **The homeostasis slope.** An adder adds a constant size whatever its birth size: b ≈ 0. A sizer
  divides at a target size, and a larger newborn adds less: b ≈ −1. A timer grows for a fixed time:
  b ≈ +1. FriendChip regresses mask **area**, not length or volume.

### What it cannot tell you

- **Whether a mask is one cell.** A long or post-jump mask can be two merged cells, and a merged mother
  passes validation (views 1b, 2a).
- **The true division rate at a treated level.** Validated rates are not calibrated there (view 2a).
- **What cells that never completed a cycle would have done.** Read the completion fraction and the
  depth bias beside each cycle estimate (view 5, *Multi-generation extras*).
- **Why growth state persists.** Heritability shows only that it does.
- **The molecular size-control mechanism.** The adder / sizer / timer label is a bucket on a slope
  (view 5).

## Reference

### What every view shares

**A folder per split.** A timelapse with splits is analysed separately per split, into
`single_cell/<split>/` (for example `single_cell/starved/`). The name of each file carries the scope
and the split: `singlecell_shape_summary_whole_chamber_starved.csv`. An experiment without splits writes
straight into `single_cell/`, and its names end `_whole_chamber`. Circularity and cell length are also
written per interface scope (views 1d, 1e).

**Chambers left out of every pooled number.** Three kinds of chamber leave every per-level and
per-channel number, the keep fraction and the refusal of view 2a included:

| Chamber | Set by | Flag in the per-position tables | Named in |
|---|---|---|---|
| Too sparse to be a replicate: its `cells_per_frame_median` in this split's rows of the whole chamber's `growth_data.csv` is below the threshold | `growth_analysis.min_cells_per_frame` (default 20, `0` = off) | `sparse_excluded` | `details.sparse_excluded` |
| The prototroph / auxotroph partner of a chamber below the threshold, in a declared dose split: both strains leave ([[Analysis Growth Analysis]] → *A pair leaves together*) | `analysis.factors.dose_splits` | `coupled_excluded` | `details.coupled_excluded` |
| Declared out by you, with a reason: both strains leave ([[Analysis Growth Analysis]] → *A position you exclude*) | `growth_analysis.excluded_positions` | `declared_excluded` | `details.declared_excluded`, with the reason |

- The per-position tables keep these rows, flagged. The tables are `singlecell_division_validation`,
  `singlecell_lineage_trees`, `singlecell_size_over_time_positions`, `singlecell_circularity_positions`,
  `singlecell_length_positions` and `singlecell_expression_positions`. The circularity and length ridges
  draw these chambers too.
- The log, the stage message and the figures' foot captions also name the chambers. A level whose only
  positions are left out has no pooled row.
- Without a `growth_data.csv` the sparse gate cannot run, and `details.sparse_gate_notes` says so.

**Which rows each view reads.** The growth fit cuts a track into segments where the cell's area jumps.

| Rows | Views |
|---|---|
| The segment before the track's first area jump | shape and filamentation (1, 1b), the division views (2, 2a, 3), the validated-cycle views (2b, 4, 5, 6, the decay), the growth autocorrelation, intensity (7), track QC (8) |
| Every segment | cell size over time (1c), circularity and interface length (1d, 1e), the cell-number growth rate, the lineage trees' areas (5b), reporter expression (7b) |

**Which clock each time uses.**

| Clock | Used for |
|---|---|
| The recorded frame times (`Tiff/_frame_times.json`, else the nominal interval) | the per-window growth rate λ, the cell-number growth rate, cell size over time (1c), the reporter time courses (7b) |
| A frame count × the nominal interval, `growth_analysis.time_between_images_min` (default 5 min) | the cell-hours behind k_div and the division rates, the generation time, the lag, the lineage-tree times T, the post-switch window |

On an export with irregularly spaced frames, the second kind drifts from the true times. The two coupling
ratios, growth per division and k_div over the cell-number rate, then divide a recorded-time rate by a
nominal-time one.

### The views

#### 1. Filamentation / shape

Median cell **length** and **filamented fraction** per level, and growth against length. Many
antibiotics block division but not elongation and produce long filaments: a filamented fraction that
rises with dose is the classic sign.

A cell is *filamented* when it is longer than the `filament_percentile` (default 95.0) percentile of its
own channel's lengths at level 0. The fraction at level 0 is therefore the same for every strain by
construction. Compare strains on the long-cell fraction of view 1b.

| File | What it holds | Written when |
|---|---|---|
| `singlecell_shape_summary.csv` | per channel × level: cell count, median and mean length (µm), the filament threshold and fraction, `filament_basis` | the cells carry a length |
| `singlecell_length_vs_<axis>.png` | median length against the axis (mean ± 95% CI across positions) | the cells carry a length |
| `singlecell_filament_fraction_vs_<axis>.png` | filamented fraction against the axis | the shape summary records a threshold |
| `singlecell_growth_vs_length_<channel>.png` | hexbin of per-window growth against length, Pearson r in the title | a channel has at least 3 cell-frames with a growth value |

- **No level 0, no filamented fraction.** A categorical axis has no zero, a numeric axis may never reach
  0, and a channel may have no rows there. The threshold and the fraction are then blank,
  `filament_basis` says why, and the fraction figure is not drawn. The length statistics need no
  baseline and are always written.
- **Some long masks are not cells.** Narrow masks along a chamber wall, outlining no visible cell, can
  count as long, and nothing filters them. In small hand-checked samples (one rater), a long-cell share at
  level 0 read up to about a quarter high.

#### 1b. Filamentation section: is filamentation affecting my numbers?

This section explains a gap between the reported growth rate and its biomass-weighted twin
([[Analysis Growth Rate Metric]] → *The biomass-weighted check*). A cell is *long* here when it is longer
than `long_cell_threshold_um` (default 4.08), a fixed length in µm. The default is meant to sit near the
upper tail of untreated cells' length: set it for your own cells. A fixed threshold compares strains and
needs no level 0.

| File | What it holds |
|---|---|
| `singlecell_filamentation_summary.csv` | per channel × level × threshold: median, biomass-weighted median and 95th-percentile length; the long-cell fraction of **cells** and of **biomass** (pooled, and the mean over positions); the merge caveat (`caveat`) |
| `singlecell_filamentation_long_cell_biomass_vs_<axis>.png` | long-cell biomass fraction against the axis (mean ± 95% CI across positions), at the configured threshold |
| `singlecell_filamentation_length_distribution.png` | the biomass-weighted length distribution per channel, one line per level, the threshold marked |
| `singlecell_filamentation_growth_by_length_summary.csv` | per channel × level × length bin: windows, positions, signed and positive-only per-window growth, negative-window fraction, biomass share |
| `singlecell_filamentation_growth_by_length.png` | signed per-window growth by length bin, one line per level; a bin with fewer than `_FILAMENT_MIN_BIN_WINDOWS` windows is not drawn |
| `singlecell_filamentation_division_coupling_vs_<axis>.png` | the two coupling ratios, below |

- **Sensitivity rows.** The summary gives every fraction at the configured threshold and at each multiple
  in `_LONG_CELL_SENSITIVITY_MULTIPLES` of the fixed length `_LONG_CELL_REFERENCE_MEDIAN_UM`. The last two
  stay put when you change the threshold.
- **Merge caveat.** A long mask can be two merged cells, which overstates the long-cell fraction. How
  often differs between strains: in one experiment scored by eye, by an AI agent, about 30% of one
  strain's long masks were merges and 2 of 45 of the other's.
- **Axes.** Every figure is written on any grouping axis. Levels are coloured by rank, never by value.

**The division-coupling figure** shows two ratios per level and channel, on all recorded divisions (grey)
and on the validated ones (the channel's colour):

| | Top row | Bottom row |
|---|---|---|
| Ratio | growth per division, λ ÷ (ln2 · k_div) (view 3) | divisions per cell-hour ÷ the cell-number growth rate |
| Dashed reference | 1/ln2 ≈ 1.44, balanced growth | 1: the division count agrees with how fast the number of cells grew |
| How to read | above 1.44, cells elongate without dividing; recorded divisions under the drug read far below it, because most of the extra ones are artefacts | a validated ratio well above 1 means divisions the cell number does not account for: missed artefacts, or real divisions the ratio cannot tell from them. Compare it with level 0 |
| Refused level (view 2a) | an **open** marker labelled *refused*, without dots, joined to nothing | drawn filled, because this row is the check on the count |
| Growth below `_LAG_GROWTH_THRESHOLD` | *not interpretable (no growth)* instead of a marker | no ratio |
| Axis top | the largest pooled value × `_RATIO_AXIS_HEADROOM`, kept between `_RATIO_AXIS_MIN_TOP` × and `_RATIO_AXIS_MAX_TOP` × 1/ln2 | the same, between `_RATIO_AXIS_MIN_TOP` and `_RATIO_AXIS_MAX_TOP` |

- The large marker is the level's pooled ratio, and each small dot beside it is a position. There is no
  error bar: with two or three positions, the interval of a ratio would span the axis.
- A pooled value beyond the top of the axis is a ▲ at the edge, named on the panel.
- The cell-number growth rate is d ln N/dt, measured without any division call
  ([[Analysis Growth Rate Metric]] → *The cell-number growth rate*).
- The pooled growth-per-division values are in `singlecell_decoupling_summary.csv` (blank where refused).
  The per-position ratios are in `singlecell_division_validation.csv`.

#### 1c. Cell size over time

Cell length, area and width frame by frame, one curve per level. The curves show when cells lengthen
after a switch or a dose, and whether they level off. Every growth rate in FriendChip is an area rate,
and width beside length says whether an area change comes from longer or from wider cells.

| File | What it holds |
|---|---|
| `singlecell_size_over_time_positions.csv` | one row per channel × position × frame, every position kept and flagged (columns below). The growth database reads this table (`single_cell_size_time`) |
| `singlecell_size_over_time.csv` | per channel × level × frame: the mean and 95% CI across positions of each per-position value (`position_mean_<value>`, `position_ci95_<value>`, for example `position_mean_median_length_um`), with `n_positions`, `n_cells` (summed) and the mean of each hours column |
| `singlecell_size_over_time.png` | that table, two rows per channel: median length, 95th-percentile length, long-cell fraction; median area, 95th-percentile area, median width. Solid: every cell-frame. Dashed: pre-jump cell-frames only. A panel whose column the lineage table lacks reads "not in this lineage table" |

The per-position table's columns:

| Column | What it holds |
|---|---|
| `n_cells`, `n_cells_pre_jump` | cells in the frame; those before their track's first area jump |
| `mean_length_um`, `q25_area_um2`, … | mean, median, quartiles and 95th percentile of length (µm) and of area (µm²) |
| `median_width_um` | median width (µm), the mask's minor axis |
| `long_cell_fraction` | share of cells longer than `long_cell_threshold_um`, which the row records |
| `*_pre_jump` | the median and 95th-percentile length and area and the long-cell fraction, from pre-jump cell-frames only |
| `post_jump_fraction` | share of the frame's cell-frames after their track's first area jump |
| `hours_since_split_start`, `hours_since_switch` | the frame's time since the split start, and since the last medium switch (blank without a timeline) |
| `split_start_frame`, `switch_frame` | the two origins |
| `time_source` | `acquisition` = the recorded frame times; `constant` = the nominal interval |
| `rows_read` | always `every_segment` |

- **Post-jump masks.** The solid curves read every segment, and a post-jump mask can be two merged cells.
  Where the solid line sits above the dashed one, post-jump masks lift it. Compare the two before you read
  filamentation, and open a few long post-jump cells in the montage.
- **A level's length here need not match `singlecell_shape_summary`**, which reads pre-jump segments only.
  Those hold a falling share of the cells as a split goes on.
- **Compare experiments on hours, never on `frame`**, because frame numbers and split starts differ
  between acquisitions. Prefer `hours_since_switch`: a split's analysis window can start hours after its
  medium arrived.
- **The switch** is the last one in `movies.timelapse_labels` at or before the split's start. A first split
  (`baseline`) has none. The figure's axis then runs from the split start, and its label says which origin
  it uses.
- **The hours** come from the recorded times only when those cover every frame of the position and the
  origin frames. Otherwise every frame of that position uses the nominal interval.

#### 1d. Cell circularity

Circularity is 4π · area / perimeter² of the cell's mask outline. A disc reads 1, a rod three times as
long as it is wide about 0.69, and a rod ten times as long 0.28. `solidity` is the area over the area of
the outline's convex hull: 1 for a convex shape, lower for a bent cell or two merged masks. Both come
from the lineage table and need no pixel size.

| File | What it holds |
|---|---|
| `singlecell_circularity_positions.csv` | one row per channel × position × window, every position kept and flagged (columns below) |
| `singlecell_circularity_ridges.png` | one ridge per chamber over the whole split, a panel per channel: the smoothed distribution of its cell-frames, coloured by level. The tick is the median; the number at the right is the mean cells per frame |
| `singlecell_circularity_ridges_over_time.png` | the same chambers, the baseline coloured by level, with one outline per window, light to dark as the split goes on |

| Column | What it holds |
|---|---|
| `window`, `first_frame`, `last_frame` | `whole_split`, `first_third`, `middle_third` or `last_third`, and its frames (`RIDGE_TIME_WINDOWS` equal windows) |
| `subset` | `whole_chamber`, or `interface` in an interface scope |
| `n_cell_frames`, `mean_cells_per_frame` | cell-frames, and their mean over the frames the chamber has cells in. In an interface scope, a frame with no cell at the interface counts as zero |
| `n_unmeasured` | cell-frames without an outline (a one-pixel mask) |
| `circularity_median`, `circularity_q25`, `circularity_q75`, `circularity_p05`, `circularity_p95` | the distribution, good to `circularity_bin_width` |
| `share_above_1` | share of values above 1: small masks whose pixel outline reads short, not rounder cells |
| `solidity_median`, `solidity_p05` | the same for solidity |
| `circularity_bin_width`, `rows_read` | the bin width; always `every_segment` |

- Values are binned at `CIRCULARITY_BIN_WIDTH` up to `CIRCULARITY_MAX`; values above are counted, not
  binned. The ridges are smoothed with a Gaussian of standard deviation `CIRCULARITY_RIDGE_BANDWIDTH`.
- A chamber with fewer than `RIDGE_MIN_CELL_FRAMES` cell-frames has no ridge: its baseline gives the
  count.
- **Cell-frames, not cells.** A cell counts once per frame it is in view. The cells that stay longest,
  such as filaments that stopped dividing, weigh most.
- **A wide ridge has two possible causes**: cells that differ from each other, or cells that all changed
  through the split. The over-time figure and the window rows tell the two apart.
- **A merged mask reads as one elongated cell.** A low `solidity_p05` points at bent cells and at merged
  masks, and the montage says which.

**In each interface scope.** Circularity belongs to one cell in one frame, and the stage also writes these
three files for every interface scope that `growth_analysis` wrote. They go to
`Growth_rates_analysis/<scope>/single_cell/[<split>/]`, named `…_<scope>[_<split>]`.

- The cell-frames are those whose partner fraction within R is at or above the scope's cut, from the
  `proximity` table. The log names a channel without a proximity table.
- In `interface_<R>um`, the channel that scope keeps whole (the prototroph by default) keeps its
  whole-chamber rows: `subset` reads `whole_chamber` and the panel says so. A chamber the scope does not
  cover has no rows.
- Every interface ridge has the chamber's whole ridge dashed behind it. Interface cells sit at particular
  depths, where the medium differs. A gap between the two ridges can therefore be where the cells are, not
  who their neighbours are. Compare the gap with a split or level where partners should make no difference.
- The discs at different R are nested and each has its own cut: a trend across them is not a distance
  effect.
- Each scope folder has its own `_job.json`. The whole chamber's record says which scopes were written, or
  why one has nothing (`circularity_scopes`).

#### 1e. Cell length at the interface

Cell length gets the same three files in every interface scope, beside the circularity ones. The choice of
cell-frames, the dashed whole-chamber ridge, the windows and the flags are those of view 1d. The whole
chamber has no such files: its length views are 1, 1b and 1c.

| File | What it holds |
|---|---|
| `singlecell_length_positions.csv` | per channel × position × `window`: `length_median_um`, `length_q25_um`, `length_q75_um`, `length_p05_um`, `length_p95_um` (the major axis, µm), `long_cell_fraction` (with its `long_cell_threshold_um`), `n_above_range`, `length_bin_width_um`, and the counts of view 1d. `whole_chamber_length_median_um` is the same chamber's median in the same window over every cell-frame |
| `singlecell_length_ridges.png` | one ridge per chamber over the whole split, the whole chamber's dashed behind. The axis ends at the longest drawn distribution's `LENGTH_AXIS_SHARE` quantile: read longer filaments from the table |
| `singlecell_length_ridges_over_time.png` | the same chambers, one outline per window |

- Compare `length_median_um` with `whole_chamber_length_median_um` in the same row. A post-jump mask can be
  two merged cells, as in view 1c.
- Lengths are binned at `LENGTH_BIN_WIDTH_UM` up to `LENGTH_MAX_UM`. Longer cell-frames are counted in
  `n_above_range` and still ranked: a quantile that falls among them is blank, never too short. The
  ridges' Gaussian has a standard deviation of `LENGTH_RIDGE_BANDWIDTH_UM`.
- The split's record says which scopes have the files, or why one has none (`length_scopes`).

**What has no interface version.** The division rates, generation time, heritability, size homeostasis,
cycle completion, lineage trees, lag and `elongation_rate` follow a track or a cell cycle, which crosses in
and out of the interface. They are whole chamber only. For the per-window growth rates of the cells at the
interface, see `percell_growth_violins_*` in [[Analysis Growth Significance]]. With
`acquisition.fluorescence_is_expression` there is one strain, no partner and no interface scope.

#### 2a. Division validation: is a recorded division real?

Tracking records divisions that never happened: a fragment or an unrelated neighbour linked as the second
daughter, or a false cut that heals within a few frames. The stage checks every recorded division against
lineage's mask stack (`segmentations_strack.h5`) and reports recorded and validated counts side by side.
Tracking and lineage stay as they are.

A recorded division is **valid** when all three hold:

| Criterion | Rule | The artefact it catches |
|---|---|---|
| containment | both daughters' birth masks lie ≥ `_DIV_CONTAINMENT_MIN` inside the mother's last-frame mask, dilated `_DIV_CONTAINMENT_DILATION_PX` px. On tracks made with `tracking.method: packtrack`, at her place or where the images say she moved, whichever holds them better | a neighbour or a fragment linked as a daughter |
| persistence | the track of the smaller daughter (by birth area) lasts ≥ `_DIV_PERSISTENCE_MIN_FRAMES` frames, every segment counted | one-frame fragments |
| no re-merge | both daughters are followed by maximum overlap for `_DIV_REMERGE_WINDOW_FRAMES` frames, and no single label covers ≥ `_DIV_REMERGE_COVERAGE` of the two while each has ≥ `_DIV_REMERGE_DAUGHTER_ON_LABEL` of its pixels on it | a cut that heals |

The rule does not test symmetry: real filaments divide at the tips. The thresholds are fixed, not config
keys.

**How far to trust it.** One person scored 63 recorded divisions by eye, without seeing the verdict, from
experiments the rule was not tuned on. Half had been kept and half rejected, and 62 could be decided:

| | Kept divisions that are real | Rejected divisions that are real | Share of the real recorded divisions kept (95% interval) |
|---|---|---|---|
| prototroph | 15 of 17 | 0 of 14 | 1.00 (0.94–1.00) |
| auxotroph | 11 of 16 | 5 of 15 | 0.44 (0.28–0.62) |

- **About 1 in 5 kept divisions is false** (26 of 33 real, 95% interval 0.62–0.89). A result built on
  chains of divisions compounds that error with every generation: heritability, its decay, the lineage
  trees and [[Analysis Lineage Selection]].
- **The auxotroph's validated counts and rates are probably too low.** All five real divisions that the
  rule rejected failed *no re-merge*, because segmentation joined the daughters back into one mask. Do not
  compare validated division rates between the two strains.
- The sample is small, has one scorer, and says nothing about divisions the tracker never recorded. The
  last column weights each group by how many divisions were recorded in it. Its intervals treat the
  events as independent and are a little too narrow.

**What it cannot see.**

- A *mother* that is two merged cells passes every criterion.
- Segmentation deletes masks within a few pixels of the crop border ([[Configuration and the Webapp]] →
  *Settings that are in pixels*). A real division at the crop edge can fail for that reason alone.
- A division whose re-merge window runs past the end of the analysis window is **censored**: neither kept
  nor rejected, and left out of the keep fraction.

**Each split's first frames are not counted.** Every cell starts a new track at a split's start, which
inflates k_div there. The division counts, the validation counts, `cell_hours` and
`growth_rate_cell_frames` leave out the first `_KDIV_SPLIT_START_FRAMES` frames. The generation time, the
validated-cycle views and track QC use the whole track.

##### The refusal

The stage judges every (split, channel, level) by its keep fraction, validated ÷ checked divisions.

| `division_metrics_status` | When | What stays |
|---|---|---|
| `ok` | none of the cases below | everything |
| `refused` | any of three: the level keeps less than `_DIV_KEEP_FLOOR`; it keeps less than `_DIV_KEEP_RELATIVE_MIN` × the reference level's fraction; the reference level itself keeps less than `_DIV_KEEP_FLOOR` | the counts, the keep fraction and the per-position table, as evidence. Do not read the per-position values as rates |
| `unassessed` | fewer than `_DIV_MIN_CHECKED` checkable divisions; or several levels and none fit to be the reference; or no division could be observed | everything. The generation time and interdivision rate rest on validated cycles only |
| `unvalidated` | no mask stack, or no `labelID` or bounding-box columns in the lineage table | the recorded metrics, such as `rate_split`. No generation time, no interdivision rate, no validated-cycle estimate |

- **The reference** is level 0 of a numeric axis. A categorical axis, or a numeric one without a zero,
  names no control: the channel's **best-kept level** stands in, and the reason says so. A single level is
  judged on `_DIV_KEEP_FLOOR` alone.
- **A refusal blanks** `rate_split`, `rate_interdiv`, `median_generation_time_h`, `rate_split_validated`,
  `elong_div_balance`, `elong_div_balance_validated`, `k_div_pooled` and `k_div_validated_pooled` in the
  summaries.

A refused level looks different from figure to figure:

| Figure | A refused level |
|---|---|
| division rate, generation time, growth per division (views 2, 3) | left out, and named at the foot |
| division coupling (view 1b) | an open marker in the top row; a filled one in the bottom row |
| cycle completion (view 5) | the recorded fraction stays, in grey; the validated one is blank; the level is labelled `refused:` |
| lag (view 6) | no value, and the level is marked |
| lineage trees (view 5b) | no validated curve; the recorded one stays |

> **Validated rates are not calibrated at treated levels.** Validation removes only the artefacts its three
> criteria catch. Where growth per validated division still falls short of 1/ln2, the excess divisions may
> be leftover artefacts, merged mothers or real tip divisions, and the scored divisions cannot tell which.
> Never read a validated rate as a measured division rate, even where the status is `ok`.

**Columns** of `singlecell_division_summary.csv` (per channel × level) and
`singlecell_division_validation.csv` (per position as well):

| Column | Meaning |
|---|---|
| `n_positions` (summary only), `n_tracks`, `n_tracks_division_observed` | positions pooled; pre-jump tracks; tracks whose lineage table could express a division (view 2) |
| `n_divisions` | recorded divisions |
| `n_divisions_checked`, `n_divisions_validated` | divisions whose three criteria were evaluated; those that passed |
| `n_rejected_containment`, `n_rejected_persistence`, `n_rejected_remerge` | failures per criterion (one division can fail several) |
| `n_divisions_censored`, `n_divisions_unverifiable`, `n_divisions_unvalidated` | divisions cut off by the window's end; those whose daughter or mask label could not be matched; those with no mask stack or label columns |
| `division_keep_fraction` | validated ÷ checked |
| `n_divisions_small_daughter`, `n_divisions_small_daughter_validated` | divisions whose smaller daughter is under `SMALL_DAUGHTER_MAX_SHARE` of the mother's area while the larger is `LARGE_DAUGHTER_MIN_SHARE` or more of it; those among them that passed. **A count only**: no rate, verdict or refusal uses it. The division figures give it at the foot |
| `small_daughter_share`, `small_daughter_share_validated` | the two counts as shares of `n_divisions` and `n_divisions_validated` |
| `rate_split`, `rate_split_validated` | the split-based division rate (view 2; the summary: the mean over positions); that rate × the keep fraction |
| `median_generation_time_h`, `rate_interdiv` | the Kaplan-Meier median generation time and 1 ÷ it (view 2). The summary pools the cells of the level's positions |
| `n_validated_births_followed`, `n_validated_cycles_completed` | what that estimate rests on: cells born from a validated division; those that completed a validated cycle |
| `generation_time_status`, `generation_time_reason` | `ok`, or why the two are blank (view 2) |
| `elongation_rate` | the mean over tracks of each track's mean signed per-window growth (h⁻¹; the summary: the mean over positions) |
| `growth_rate_cell_frames` | λ for growth per division: the mean per-window growth over the cell-frames whose hours k_div counts |
| `cell_hours`, `growth_window_sum`, `n_growth_windows` (per position only) | the tracked cell-hours k_div divides by; the sum and count of the per-window growth values behind λ |
| `k_div_pooled`, `k_div_validated_pooled` | the level's divisions ÷ its summed cell-hours; the same with each position's divisions × its keep fraction |
| `growth_rate_cell_number_all_windows` | the cell-number growth rate of the position's whole lineage table (the summary: the mean over positions) |
| `k_div_over_cell_number`, `k_div_validated_over_cell_number` | divisions per cell-hour ÷ the cell-number growth rate; 1 = they agree. Blank below `_LAG_GROWTH_THRESHOLD`. A refusal never blanks them |
| `division_metrics_status`, `division_status_reason` | the status above, and its reason in words |
| `reference_level`, `reference_keep_fraction` | what the level was judged against |

#### 2b. Validated cell cycles: the views built on division events

Heritability, its mixed-effects fit, its decay, size homeostasis, cycle completion and the lag rest on
division *events*. A **validated cycle** is one whose birth and end divisions both pass view 2a and which
spans at least `_CYCLE_MIN_FRAMES` frames. A founder has no birth division. A cell's birth verdict is its
mother's end verdict.

| View | What has to be validated |
|---|---|
| Heritability | the mother's whole cycle, the daughter's birth, and the daughter's own division if she divides. A daughter need not complete a cycle: requiring one would keep only daughters that outlived tracking loss and exit. Founder mothers make no pair |
| Decay | every ancestor in the chain, as a whole cycle; the last cell as a daughter above |
| Size homeostasis | the whole cycle |
| Cycle completion (`completion_fraction_validated`) | the share of cells born from a validated division that end in one |
| Lag | the birth only. Founders are left out, including the cells present at a medium switch |

- **The keep fractions here are validated ÷ *checkable***: a cycle, birth or pair is checkable when every
  division it rests on had its three criteria evaluated. Recorded, checkable and validated counts are
  separate columns, because the window's end makes some events uncheckable.
- **One-frame cycles.** A track born and dividing on the same frame is no cycle: the mask is a filament
  shedding a fragment, or a merged cluster coming apart. Such tracks are counted in
  `n_one_frame_cycles_excluded`.
- **Refusal.** These views refuse the levels that view 2a refuses, for the same reason. Per-level tables
  keep the row, with the validated estimate blank. Per-channel estimates pool the levels kept and name the
  rest in `levels_refused`. The figures mark or name a refused level.

**Status of a per-channel row** (`status`, with `status_reason` in words):

| `status` | Meaning |
|---|---|
| `ok` | estimated |
| `refused` | every level is refused |
| `unvalidated` | no mask stack to validate against: no number is given |
| `insufficient` | fewer than `_CYCLE_MIN_UNITS` validated pairs (heritability, each decay gap) or cycles (homeostasis). The mixed-effects fit needs `_MIXED_MIN_PAIRS` pairs at `_MIXED_MIN_POSITIONS` or more positions. The counts stay |
| `failed` | the mixed-effects fit raised an error, which `status_reason` names. The counts stay and no figure is drawn |

**Pooled per channel.** Heritability, its mixed-effects fit, the decay and size homeostasis give one number
per channel over every level kept. The growth autocorrelation and track QC pool every level, refused ones
included, because neither rests on divisions.

- The plain r, the decay r and the homeostasis slope therefore mix differences *between* levels with those
  *within* a level. Levels that differ in mean growth raise the pooled r with no inheritance inside any of
  them.
- The mixed-effects slope does not, because each position has its own intercept. The exception is a row with
  `random_intercept_degenerate = 1` (view 4).
- The autocorrelation centres each track on its own mean, and a level's mean growth does not enter it.

**The first hours after a medium switch.** After a switch, above all when a nutrient is withdrawn, cells can
keep dividing while they grow less than a doubling. Birth size then falls for hours and recovers later.

- **Size homeostasis leaves out** cycles born within `_SWITCH_TRANSIENT_H` after a switch
  (`n_cycles_switch_transient_excluded`, basis in `switch_transient_basis`), because it assumes a steady
  state. On a starvation split a few hours long almost no cycle remains, and the row reads `insufficient` as
  intended.
- **Growth per division** (view 3) keeps these frames and flags them, in `switch_transient_note` and at the
  figure's foot. Read such a split as a trajectory.
- **The window starts at the switch** in `movies.timelapse_labels`, not at the split's analysis start. A
  split that starts at its switch (`starved`) has the window. One analysed from hours after its switch (a
  late `starvedDrug`) does not.
- **Without a timeline**, every split after the first counts as following a switch at its analysis start,
  and the first split has no window, even where its medium is already the withdrawal.

| File | What it holds |
|---|---|
| `singlecell_cycle_validation.csv` | per channel × level: `n_full_cycles_recorded`, `n_cycles_checkable`, `n_cycles_validated`; the same for births (`n_births_*`) and mother→daughter pairs (`n_pairs_*`); `cycle_keep_fraction`, `birth_keep_fraction`, `pair_keep_fraction`; `n_full_cycles_in_switch_transient`, `n_one_frame_cycles_excluded`; `switch_frame`, `switch_transient_end_frame`, `switch_transient_basis`; and the level's division status |

#### 2. Division rate & generation time

A falling division rate, or a rising generation time, means the cell cycle is slower. View 3 says whether
growth slowed with it.

| | Split-based, `rate_split` | Interdivision-based, `rate_interdiv` |
|---|---|---|
| Definition | recorded divisions ÷ tracked cell-hours | 1 ÷ the median generation time, from validated cycles |
| Per level | mean ± 95% CI over positions | one value over the cells of the level's positions pooled, no error bar, each position a dot |
| On the rate figure | any axis | a numeric axis only, dashed |

- **The two lines are not expected to coincide.** In balanced growth `rate_split` reads about
  **ln2 ≈ 0.69 ×** `rate_interdiv` without any artefact, exactly so only when every cycle takes the same
  time. Validation parts them further. Compare their trends, not their values.
- **The generation time is the Kaplan-Meier median time from a validated birth to a validated division.** A
  cell that was lost, left, was still there at the end, or ended in a division that was not validated is
  *censored*: it counts as undivided for as long as it was followed. No cycle is cut for its length, size or
  growth rate.
- **What the median assumes.** Censoring must be unrelated to when the cell would have divided. Tracking
  loses short cells more often than long ones, and the median keeps some bias. A merged mask can pass as a
  very short cycle and pull the median down.
- **Few completed cycles make a fragile median.** Read `n_validated_births_followed` and
  `n_validated_cycles_completed` beside it. Where the interdivision rate is blank, read the split rate alone.
- **A division that could not be observed is blank, not zero.** A lineage table without the `split` column
  cannot express a division. Its tracks leave the count, and `n_tracks_division_observed` says how many of
  the `n_tracks` the rate rests on.

Why a level has no generation time (the figures name the level at the foot):

| `generation_time_status` | Why it is blank |
|---|---|
| `median_not_reached` | the estimated share of undivided cells never falls to one half while they were followed. A split shorter than the cell cycle has no median |
| `insufficient` | fewer than `_CYCLE_MIN_UNITS` validated cycles completed |
| `unvalidated` | no division could be validated: no mask stack, no mask-label or bounding-box columns, or no `split` column |
| `refused` | view 2a refuses the level (summary only: the per-position table keeps each position's value) |

| File | What it holds | Written when |
|---|---|---|
| `singlecell_division_summary.csv` | per channel × level: the columns of view 2a | there are tracks |
| `singlecell_division_validation.csv` | per channel × level × position: the same, every position kept and flagged | there are tracks |
| `singlecell_division_rate_vs_<axis>.png` | the two rates against the axis | there is a rate to draw; the interdivision line at the levels with a generation time |
| `singlecell_generation_time_vs_<axis>.png` | the median generation time against the axis, positions as dots | some level has a generation time |

#### 3. Elongation–division decoupling

Growth per recorded division, `elong_div_balance` = λ ÷ (ln2 · k_div). λ is the natural-log per-window
growth averaged over the cell-frames whose hours k_div counts (`growth_rate_cell_frames`). k_div is the
recorded divisions per tracked cell-hour. `elong_div_balance_validated` is the same on validated divisions.

- **Balanced growth reads 1/ln2 ≈ 1.44** (the dashed line), not 1: each division adds one cell, and
  divisions per cell-hour then equal λ.
- **Above 1.44**, cells elongate but divide less: filamentation again.
- **Far below 1.44 on recorded divisions**, tracker artefacts inflate k_div. Levels under the drug often read
  so, and view 2a refuses them.
- **The ratio is pooled per level**: the level's summed growth ÷ its window count, over its summed divisions
  ÷ its summed cell-hours. It is never a mean of per-position ratios.
- A level whose λ is below `_LAG_GROWTH_THRESHOLD` has no ratio, and `growth_per_division_note` says so.
- After a medium switch the ratio includes the transient of view 2b.

| File | What it holds | Written when |
|---|---|---|
| `singlecell_decoupling_summary.csv` | per channel × level: `elongation_rate`, `growth_rate_cell_frames`, `rate_split`, `rate_split_validated`, `k_div_pooled`, `k_div_validated_pooled`, `elong_div_balance`, `elong_div_balance_validated`, `growth_per_division_note` (why a ratio is blank), the division status and `switch_transient_note` | there are tracks |
| `singlecell_elongation_division_decoupling.png` | the pooled `elong_div_balance` per level, positions as dots, against 1/ln2 | some level has a ratio |

#### 4. Growth heritability (mother → daughter)

The correlation between a mother's and her daughter's mean growth rate, per channel, on validated cycles
(view 2b). High heritability means that growth state is passed on: a slow mother makes slow daughters. The
stage gives the plain r (Pearson and Spearman) and a **mixed-effects** slope,
`daughter ~ mother + (1|position)`, which counts positions as the replication unit. Quote the mixed-effects
slope.

| File | What it holds | Written when |
|---|---|---|
| `singlecell_heritability_summary.csv` | per channel: `n_pairs`, `pearson_r`, `pearson_p`, `spearman_r`, `spearman_p`, and `n_pairs_recorded`, `n_pairs_checkable`, `pair_keep_fraction`, `levels_refused`, `status`, `status_reason` | a row per channel with pairs |
| `singlecell_heritability_<channel>.png` | mother against daughter growth, Pearson r and the keep fraction in the title | the channel's status is `ok` |
| `singlecell_heritability_mixed_effects_summary.csv` | per channel: the columns below, and the same validation columns | a row per channel with pairs |
| `singlecell_heritability_mixed_effects_<channel>.png` | the scatter with the fixed-effect line and its 95% CI band | the channel was fitted |

| Column of the mixed-effects summary | What it holds |
|---|---|
| `n_pairs`, `n_positions`, `intercept` | what was fitted, and the fitted intercept |
| `heritability_slope`, with `_se`, `_ci_low`, `_ci_high`, `_p` | the slope and its uncertainty |
| `position_intercept_var`, `residual_var` | the variance between chambers, and the rest |
| `position_icc` | the share of the total variance that is between positions. Read this one: a variance alone has no scale |
| `random_intercept_degenerate` | `1` = the between-position variance could not be estimated. The slope still holds, but the SE, CI and p treat every pair as independent. `read_instead` and the figure title say so |
| `fit_optimiser` | `default`: the standard fit. `powell` or `cg`: a retry found a variance that the default fit missed. `boundary`: every fit gave a variance of zero. `start`: every fit stayed at its starting value, and the variance and ICC are blank. The last two set `random_intercept_degenerate = 1` |
| `converged` | the optimiser's own flag. **Not a quality gate**: it reads `True` on a degenerate fit |

#### 5. Size homeostasis (adder / sizer / timer)

The stage regresses **added size** on **birth size** over validated cycles, one fit per channel. Refused
levels and the post-switch transient are left out (view 2b).

| `homeostasis_class` | Slope | Meaning |
|---|---|---|
| `sizer` | ≤ `_HOMEOSTASIS_SIZER_MAX_SLOPE` (ideal −1) | divides at a target size |
| `adder` | \|slope\| < `_HOMEOSTASIS_ADDER_MAX_ABS_SLOPE` (ideal 0) | adds a constant size |
| `timer` | ≥ `_HOMEOSTASIS_TIMER_MIN_SLOPE` (ideal +1) | grows for a fixed time |
| `intermediate` | between the cuts | no clear mode |
| `undetermined` | any | the slope is not precise enough for a label |

- **The precision gate.** A label needs ≥ `_HOMEOSTASIS_MIN_CYCLES` cycles and a 95% CI half-width of at most
  `_HOMEOSTASIS_MAX_SLOPE_CI`. The CI of an `adder` can still reach into the sizer and timer buckets.
- **An r near 0 does not weaken an adder call.** An adder's added size is independent of its birth size by
  definition. Judge precision by the slope's SE, not by r.
- **The sizes are not cohort sizes** (`size_caveat`). They are means over completed cycles, which
  over-represent short cycles. The mother→daughter ratio of birth sizes can therefore fall where a cohort's
  birth size is flat. View 5b follows whole cohorts.

**How selective is the sample?** The slope describes only fully observed cycles, worst at high doses, where
cells divide less within the timelapse. Read two shares beside the slope. They are different numbers:

| Column | File | Share |
|---|---|---|
| `completion_fraction_validated` | `singlecell_cycle_completion.csv`, per level | validated cycles ÷ cells born from a validated division |
| `completion_fraction_recorded` | the same | recorded full cycles ÷ tracks whose cycle could be observed (`n_full_cycle / n_total`). Blank without the `split`, `trackID_mother` and `area` columns; `n_tracks_cycle_unobservable` counts the tracks left out |
| `validated_cycle_share_of_observable_tracks` | `singlecell_size_homeostasis_summary.csv`, per channel | the cycles behind the slope ÷ `n_total_cells`, every track whose cycle could be observed, founders included. Lower than the first |

**Is the sample unrepresentative?** A track that does not complete a cycle is *censored*. Most censored
tracks are lost by tracking inside the chamber, not through its exit, and short cells are lost more often.
The completion table compares the two groups, both taken from the cells born from a validated division:

| Column | Meaning |
|---|---|
| `n_validated_cycle`, `n_censored` | tracks that completed a validated cycle (the same as `n_cycle_validated`); the rest |
| `mean_depth_um_validated_cycle`, `mean_depth_um_censored` | mean chamber depth of each group |
| `mean_residence_frames_validated_cycle`, `mean_residence_frames_censored` | mean number of frames each group was observed for |
| `depth_um_bias`, `residence_frames_bias` | the difference (completing − censored) |
| `n_censored_lost`, `n_censored_exited`, `n_censored_window_end` | lost inside the chamber; vanished within `_EXIT_DEPTH_UM` of the opening; still tracked at the last frame |
| `n_censored_divided`, `n_censored_unknown` | divided, but not as a validated cycle; not classifiable (chamber orientation unresolved) |

- A bias near zero means that the completing cells are a fair sample. A large positive `depth_um_bias` means
  that the slope describes the deep, long-resident cells.
- Depth is the distance from the true opening (from `chamber_depth_microns`), as in
  [[Analysis Chamber Depth]]. Only the *exited* test
  measures from the imaged edge of the crop. Depth is blank where the chamber orientation cannot be resolved.

| File | What it holds | Written when |
|---|---|---|
| `singlecell_size_homeostasis_summary.csv` | per channel: `n_cycles` (the cycles fitted), `slope`, `slope_se`, `intercept_um2`, `pearson_r`, `homeostasis_class`, `mean_birth_size_um2`, `mean_division_size_um2`, `mean_added_size_um2`, `n_total_cells`, `n_cells_cycle_unobservable`, `validated_cycle_share_of_observable_tracks`, `size_caveat`; and `n_cycles_recorded`, `n_cycles_checkable`, `cycle_keep_fraction`, `n_cycles_switch_transient_excluded`, `switch_transient_basis`, `levels_refused`, `status`, `status_reason` | a row per channel with a recorded full cycle |
| `singlecell_size_homeostasis.png` | added against birth size with each channel's fit line | some channel's status is `ok` |
| `singlecell_cycle_completion.csv` | per channel × level: the completion fractions and the comparison above | there are tracks |
| `singlecell_cycle_completion.png` | the completion fraction per level, recorded cycles grey, validated ones in the channel's colour | some channel has a completion fraction |

#### 5b. Mean cell size in complete lineage trees (cohort view)

Does mean cell size fall after a switch, for example by reductive division once a nutrient is withdrawn?
Every **founder** on the split's first frame is followed through its lineage tree to each time T in
`_TREE_TIMES_H` (hours).

- **What counts.** A tree counts at T only when it is **complete**: every branch is still tracked on its
  pre-jump segment, and every division names two daughters in the same table. Its leaves are then the
  founder's whole progeny.
- **The numbers.** B = ln(Σ leaf area ÷ founder area) is biomass growth. N = ln(number of leaves) is number
  growth. **S = B − N = ln(mean leaf area ÷ founder area)** is the change in mean size.
- **Two trees.** `recorded` takes every recorded division. `validated` needs every division to pass view 2a,
  and is blank for a level that is `refused` or `unvalidated`.
- **How to read S.** Complete trees favour lineages that divided less, because each division is one more
  chance to lose a branch. S therefore reads above zero even in the steady controls (`baseline`, and
  `starvedDrug` at level 0). A fall below them is the signal. `complete_fraction` says how many founders
  the mean rests on.
- **What it does not answer**: the adder slope, or heritability. The design does avoid view 5's selection for
  completed cycles.

| File | What it holds |
|---|---|
| `singlecell_lineage_trees.csv` | per position × channel × level × tree (`mode`) × T (`T_h`): `n_founders`, `n_complete`, `complete_fraction`, `biomass_log_growth`, `number_log_growth`, `mean_size_log_change` |
| `singlecell_lineage_trees_summary.csv` | the mean and 95% CI of S across positions |
| `singlecell_lineage_trees.png` | S against T, a panel per channel, validated solid and recorded dashed |

#### 6. Growth-resumption lag

How long a newborn cell waits before it grows. A cell **resumes** at its first window with signed growth ≥
`_LAG_GROWTH_THRESHOLD`. Longer lags under stress mean a larger dormant fraction, or a slower recovery.

- **The bar is fixed.** It equals the default of `growth_significance.dormant_threshold` but does not follow
  that key. Views 1b and 3 use the same bar for "no growth, no ratio".
- **The clock starts at the track's first observed frame.** The fit gives no rate on a track's leading frames,
  and a clock started at the first rate would shorten every lag.
- **Left-censored** (`n_left_censored`): the cell was already growing at its first measurable window. Nobody
  saw the onset. The lag is blank, not zero.
- **Right-censored** (`n_right_censored`): the cell never resumed.
- **`median_lag_h` covers the measured lags only.** Read both censored counts beside it.
- **`fraction_with_lag`** = (measured lags > 0 + never resumed) ÷ (measured + left-censored +
  right-censored). It is the share of newborn cells *seen* dormant, a lower bound, because a left-censored
  cell counts as showing no lag.
- Only births from a validated division count (view 2b). A refused level keeps its row, with blank lags.

| File | What it holds | Written when |
|---|---|---|
| `singlecell_lag_time_summary.csv` | per channel × level: `n_tracks` (measured lags), `n_tracks_birth_recorded`, `n_tracks_birth_checkable`, `n_tracks_birth_validated`, `birth_keep_fraction`, `n_left_censored`, `n_right_censored`, `median_lag_h`, `mean_lag_h`, `fraction_with_lag`, the division status | a row per channel × level with a recorded or validated birth |
| `singlecell_lag_time_distribution.png` | the measured lags, one histogram per channel | some lag was measured |
| `singlecell_lag_time_vs_<axis>.png` | median lag against the axis (mean ± 95% CI across positions), refused levels marked | any axis |

#### 7. Fluorescence intensity (optional, off by default)

Turn this view on (`intensity_analysis: true`) only where fluorescence is a readout. Where the fluorophore
only labels a strain, its intensity follows cell size and activity and adds nothing to the growth rate.

| File | What it holds |
|---|---|
| `singlecell_intensity_vs_<axis>.png` | median `intensity_mean` against the axis |
| `singlecell_intensity_vs_growth_<channel>.png` | hexbin of growth against intensity |
| `singlecell_intensity_summary.csv` | the Pearson and Spearman correlations of intensity with growth |

- **`intensity_mean` is relative.** Lineage divides each position × channel × split by its own brightest
  pixel ([[Pipeline Stage Commands]] → *lineage*). Medians from different positions are therefore on
  different scales.
- **Never drawn with `acquisition.fluorescence_is_expression`**: `intensity_mean` is then Phase brightness.
  View 7b reads the reporters.

#### 7b. Reporter expression (`acquisition.fluorescence_is_expression`)

For one strain whose every cell carries reporters, the stage also writes the `singlecell_expression_*` figures and
tables. They show each reporter minus each of four backgrounds, and the total each lineage holds.
**[[Analysis Reporter Expression]]** describes them and how to read them.

#### 8. Track-QC panel

Distributions of track length, the ln(area) growth-fit **R²**, and the **negative-window fraction** (the share
of windows the positive-only rate discards). Many low-R² tracks, or a high negative-window fraction, mean that
the positive-only rate hides much ([[Analysis Growth Rate Metric]]).

| File | What it holds |
|---|---|
| `singlecell_track_qc.png` | the three distributions, one colour per channel |
| `singlecell_track_qc_summary.csv` | per channel, over every level: `n_tracks`, `median_n_frames` (the pre-jump track's whole length), `median_r_squared`, `median_neg_window_frac` |

### Multi-generation extras

How long does a growth state persist? The **heritability decay** follows it down a lineage, on validated
cycles (view 2b). The **growth autocorrelation** follows it within one track. Both are pooled per channel.

| File | What it holds |
|---|---|
| `singlecell_heritability_decay.png` | Pearson r against the generation gap, 1 to `_HERITABILITY_MAX_GENERATIONS`, per channel |
| `singlecell_heritability_decay_summary.csv` | per channel × `generation_gap`: `n_pairs`, `pearson_r`, `n_pairs_recorded`, `n_pairs_checkable`, `pair_keep_fraction`, `status`; and the comparison of `n_paired` with `n_unpaired` tracks: `mean_depth_um_paired`, `mean_depth_um_unpaired`, `depth_um_bias`, and the same for `residence_frames` |
| `singlecell_growth_autocorrelation.png` | the mean within-track autocorrelation against the lag in frames, 1 to `_AUTOCORR_MAX_LAG`, ± 95% CI across tracks |
| `singlecell_growth_autocorrelation_summary.csv` | per channel × `lag`: `n_tracks`, `mean_acf`, `std_acf`; and the comparison of `n_reported` with `n_absent` tracks: `mean_depth_um_reported`, `mean_depth_um_absent`, `depth_um_bias`, and the same for `residence_frames` |

**Is a decay real?** An r that falls has two possible causes: the growth state fades, or the sample drifts. A
gap of k needs an unbroken chain of k ancestors in one position. A lag of L needs a track with two growth
windows exactly L frames apart. The tracks that qualify are increasingly those that stayed.

- **Read `depth_um_bias` across the gaps or lags.** Flat means real memory loss. Growing means that part of the
  fall is the subset changing.
- **Ignore `residence_frames_bias` in the decay table.** The unpaired group is mostly founders, the
  longest-resident cells, and they can turn that bias negative. In the autocorrelation table the residence bias
  is partly built in: a short track cannot reach a long lag.
- A bias is blank where one group is empty. Read the two counts beside it: the paired group shrinks fast with
  the gap.

### When the stage stops

The stage returns exit code 1 in these cases. Except for the last, it stops before it writes any output:

- `source_directory` is missing, or a setting cannot be read (for example `intensity_analysis: "false"` in
  quotes).
- A `growth_analysis.excluded_positions` entry cannot be read: not a list, no position, no reason, a position
  twice, or a position outside the selection.
- There is no tracking output (`Tracking/`), or `positions.selected` names no tracked position.
- The grouping axis cannot be resolved, or only some positions have a level. Dose grouping needs a sample sheet
  (`Metadata.txt`).
- A split's rows are not cut from the whole-movie lineage yet, or the cut is out of date: run
  `growth_analysis` again.
- A lineage table was built with `lineage.skip_cell_props` on: turn the key off, then run `lineage` and
  `growth_analysis` again.
- A lineage table lacks a reporter's columns (the message names the table and the column): run `lineage` and
  `growth_analysis` again. The reporter views never fall back to
  `intensity_mean`.
- There is no lineage table, or none has a column that any view needs (`major_axis_length`, `split`,
  `trackID_mother`, `growth_rate_sliding_window`).
- **A position's lineage table cannot be read.** The other positions are written, and the split writes no
  `_job.json`. The message and `details.failed_positions_by_split` name the position.

**One warning to look for**: the divisions' labels do not match the mask stack. The log gives it when more than
a `_DIV_UNMATCHED_WARN_SHARE` share of a lineage folder's divisions cannot be matched to
`segmentations_strack.h5`. Check that the stack belongs to that lineage table. Those divisions are counted in
`n_divisions_unverifiable`, not judged.

### Which splits a re-run redoes

A split whose outputs are current is kept, and only the others are measured and drawn again. The log says
which and why (`Skipping single-cell analysis, split 'starved' — complete`,
`Running single-cell analysis, split 'starveddrug' — inputs changed`). The message counts them
(`1 of 2 split(s) unchanged since the last run, outputs kept`), and `details.splits_reused` names them. The
report repeats a kept split's left-out positions and warnings.

Each split's `_job.json` records the files written and what they were made from. The split is redone when a
listed file is gone, or when any of this differs:

| What | When it changes |
|---|---|
| The split's own files | a position's `_updated.csv`, its mask or tracking stack, or its proximity table was rewritten (by name, size and modification time), appeared or went |
| The positions | another `positions.selected`, or a position with new tracking output |
| The levels | a position moved to another level, or the views are grouped by another column of the sample sheet |
| What the gates left out | `growth_analysis.min_cells_per_frame`, `growth_analysis.excluded_positions` or its reasons, `analysis.factors.dose_splits`, or a chamber of **this** split that crossed the cell count |
| The interface scopes | the scopes `growth_analysis` wrote, or a scope's cut |
| The clock | the recorded frame times (an identical re-export changes nothing), or `growth_analysis.time_between_images_min` |
| The medium switch | `movies.timelapse_labels` or the split's range, where they move the switch **this** split counts from |
| The chamber | the chamber depth, or a crop or stabilisation rectangle that moves the opening or the crop's height |
| The other settings | the filament percentile, the long-cell threshold, `intensity_analysis`, the pixel size, the channels |
| The reporters | `acquisition.fluorescence_is_expression`, the reporter channels, or a position whose reporter readout is declared out (or its reason) |
| The figures' look | a strain's colour or name, a chamber's shown name |

- A split is also redone when a position could not be read, or a view could not be drawn, last time.
- A change to another split's rows does not redo this one.
- `--test` and `--force` redo every split. Use `--force` after changing the code that writes these files.

### What verify expects

`verify` expects these files in every split folder. A missing file reads missing; a missing or outdated
`_job.json` reads stale. The other views are extra.

| Files | When |
|---|---|
| the shape summary, `singlecell_length_vs_<axis>.png`, the three size-over-time files, a current `_job.json` | always |
| the filamented-fraction figure | the shape summary records a threshold (view 1) |
| the three circularity files | the split's record says its lineage tables carried a perimeter (`circularity_view`) |
| in each interface scope's folder, the circularity and length files and a current `_job.json` | the split's record says it wrote them (`circularity_scopes`, `length_scopes`) |
| each reporter's `over_time` and `total_over_time` figures and tables, `singlecell_expression_summary`, `singlecell_expression_positions` | `acquisition.fluorescence_is_expression` is on, unless every position read is a reporter-only exclusion |

### Constants

The fixed numbers named above, checked against the code:

| Constant | Value |
|---|---|
| `friendchip.runners._helpers.divisions._DIV_KEEP_FLOOR` | 0.5 (the keep fraction below which a level is refused) |
| `friendchip.runners._helpers.divisions._DIV_KEEP_RELATIVE_MIN` | 0.85 (× the reference level's keep fraction) |
| `friendchip.runners._helpers.divisions._DIV_MIN_CHECKED` | 20 (checkable divisions at a level and at its reference) |
| `friendchip.runners.single_cell_analysis._KDIV_SPLIT_START_FRAMES` | 4 (frames at each split's start left out of k_div) |
| `friendchip.runners.single_cell_analysis.CIRCULARITY_BIN_WIDTH` | 0.005 (the width circularity and solidity are binned at; the table's quantiles are good to it) |
| `friendchip.runners.single_cell_analysis.CIRCULARITY_MAX` | 1.2 (the top of the binned range; values above it are counted apart) |
| `friendchip.runners.single_cell_analysis.CIRCULARITY_RIDGE_BANDWIDTH` | 0.025 (the ridges' Gaussian smoothing, in circularity) |
| `friendchip.runners.single_cell_analysis.RIDGE_TIME_WINDOWS` | 3 (equal windows of the split's frames in the over-time figure and the table) |
| `friendchip.runners.single_cell_analysis.RIDGE_MIN_CELL_FRAMES` | 100 (the fewest cell-frames a ridge is drawn from) |
| `friendchip.runners.single_cell_analysis.LENGTH_BIN_WIDTH_UM` | 0.05 (µm, the width interface lengths are binned at) |
| `friendchip.runners.single_cell_analysis.LENGTH_MAX_UM` | 30.0 (µm, the top of the binned range; longer cell-frames are counted apart) |
| `friendchip.runners.single_cell_analysis.LENGTH_RIDGE_BANDWIDTH_UM` | 0.15 (µm, the length ridges' Gaussian smoothing) |
| `friendchip.runners.single_cell_analysis.LENGTH_AXIS_SHARE` | 0.98 (the share of the longest drawn distribution the length axis holds) |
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

| Key | Default | Effect |
|---|---|---|
| `filament_percentile` | 95.0 | percentile of the level-0 length distribution used as the filament threshold (view 1) |
| `long_cell_threshold_um` | 4.08 | the absolute long-cell length in µm (view 1b). Webapp: Pipeline Settings → Single-cell analysis → *Long-cell threshold* |
| `intensity_analysis` | `false` | draw view 7. Webapp: Pipeline Settings → Single-cell analysis → *Intensity analysis*. Overridden by `acquisition.fluorescence_is_expression`, which draws view 7b |
| `expt_config` | blank | which channel is drawn as which cell type (`ProtAux`, `AuxProt`, …), for figure colours and legend names only. Blank uses `general.experiment_type`, then the sample sheet. A value that contradicts the sheet is used, with a warning in the log |

The nominal frame interval is `growth_analysis.time_between_images_min`, read and not set here.

**`--positions` narrows this stage.** `positions.selected`, which `--positions` sets for one run, picks the
positions read.

- Every pooled table and figure is rebuilt from those positions alone. A later run over every position replaces
  them.
- The message says *Narrowed by positions.selected (--positions) to …*, and `details.positions_selected` lists
  the positions.
- `verify` and `friendchip status` call a narrowed run's output stale under a config that selects other
  positions, and a full run's output stale under the narrowed one.
- A selected position without lineage rows in any split is named in the message and in
  `details.positions_without_data`.
- `--test` reads the first `single_cell_analysis._TEST_MAX_POSITIONS` of the selected positions.

## Edge cases

**Output from an older FriendChip version.** A split with no `_job.json`, or one that recorded less, reads stale
and is redone once. In the table, "re-run" means the `single_cell_analysis` stage.

| What you find | What it means | What to do |
|---|---|---|
| Files at the `Growth_rates_analysis/` root | a layout no stage reads now | re-run |
| No circularity files, and the log says to re-run lineage (`circularity_view: false`) | the lineage table has no `perimeter` | re-run `lineage`, then `growth_analysis`, then this stage |
| No interface length files in an experiment with interface scopes | the record predates them, and the split reads stale | re-run |
| A lineage table without a `split` column | it cannot express a division: the division counts and rates are blank (view 2) | re-run `lineage`, then `growth_analysis`, then this stage |
| No small-daughter columns | the table predates the count | re-run |
| `elong_div_ratio` instead of `elong_div_balance` | it is λ ÷ k_div, and balanced growth reads 1 | divide it by ln2 to compare, or re-run |
| A bare `completion_fraction` column | recorded cycles, now `completion_fraction_recorded` | re-run |
| `completion_fraction_validated` in the size-homeostasis summary | the column now named `validated_cycle_share_of_observable_tracks` | re-run |
| `position_intercept_var` reads `0.0` in every experiment | the fit stopped at zero: the slopes hold, the variance and the intercept do not | re-run |
