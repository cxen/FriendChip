# Analysis: Growth Analysis

> Task-first guide: [[Guide Read the Headline Result]].

**Stage:** `growth_analysis` · **Env:** `bioio` · **Output:** `Growth_rates_analysis/whole_chamber/`

The foundational analysis. It reads the lineage tables and produces the canonical per-experiment
growth dataset plus the basic dose–response views. Everything statistical downstream consumes its
output.

## What you do with it

You have lineage tables for every position and want each strain's growth rate at each level of
the grouping factor (usually the drug dose), in each split.

- Run `proximity`, then the `growth_analysis` stage ([[Analysis Stage Commands]]). It writes each
  scope's `growth_data.csv`, one row per position × channel (*Key output*, under Reference), and
  the figures below into `<scope>/plots/[<split>/]`.
- Open the signed-rate figure, `growth_rates_all_windows_<scope>[_<split>].png`, the headline, in
  each scope: an interface scope keeps only the cells with enough of the partner nearby, the whole
  chamber every cell (*Scopes*, under Reference). [[Guide Read the Headline Result]] reads them in
  turn.
- Read each split and each scope on its own: they are never pooled.
- Before quoting a number, check that `data_quality` has called the experiment trustworthy
  ([[Analysis Data Quality]]).

## Reading the figures

Each figure is drawn once per scope and once per split, the scope and then the split at the end of
its name (an unsplit experiment has no split folder or suffix). The four summary figures are read
from the split's `growth_data.csv` rows, one per position × channel, so their SD and box spread
are **across positions**, the replicates; a position the sparse gate, the pair rule or your
declaration leaves out is not among them.

| Figure | What it shows | How to read it |
|---|---|---|
| `growth_rates_all_windows_<scope>[_<split>].png` | Mean ± SD of the signed rate (`growth_rate_all_windows`) per level, per channel | The headline: how each strain's growth changes across the levels |
| `growth_rates_positive_only_<scope>[_<split>].png` | The same for the positive-only `growth_rate` | Always at or above the signed figure; a large gap between the two is a stalled or shrinking subpopulation ([[Analysis Growth Rate Metric]]) |
| `growth_rates_bw_all_windows_<scope>[_<split>].png`, `growth_rates_bw_positive_only_<scope>[_<split>].png` | Box and whisker plots of the same two rates | The spread of the positions at a level, and an outlying position |
| `PosNN_sliding_window_distribution_whole_chamber[_<split>].png` | One position's histogram of its sliding-window rates, whole chamber only | A chamber's own mixture: a negative tail, or two peaks, behind its one mean |
| `growth_rate_biomass_weighted_agreement_<scope>[_<split>].png` | Each position × channel's reported rate against its biomass-weighted twin, with a band of ±`BIOMASS_WEIGHTED_GAP_PER_HOUR` | A point outside the band is named: there the per-window mean and the biomass growth disagree. A hollow point is a channel too sparse to be a replicate |
| `growth_rate_cell_number_agreement_whole_chamber[_<split>].png` | The biomass-weighted rate against the cell-number rate, whole chamber only | Above the identity line the cells divided faster than they grew; below it they elongated ([[Guide Growth Elongation and Division]]) |
| `partner_effect_<Channel>_<R>um_whole_chamber.png` | β_partner with its 95% CI, one panel per split; drawn by `growth_radius_analysis` from this stage's tables | Compare the sign and the trend across panels, never the heights: each panel has its own axis |

## How to interpret

1. **Look at the dose–response shape.** A strain whose growth falls with the dose is being inhibited; a flat
   line means the dose does not change its growth. Compare the two channels.
2. **Compare positive-only vs signed.** A divergence between them flags a large stalled/shrinking
   subpopulation — see [[Analysis Growth Rate Metric]].
3. **Treat this as the input to statistics**, not the final word — significance testing
   ([[Analysis Growth Significance]]) and the model fit ([[Analysis Growth Model]]) quantify whether
   the differences you see are real and what the IC50/MIC are.
4. **A split that follows a medium switch may not have one growth rate to report.** Each row here
   is a mean over a whole split, and a split beginning with a re-adaptation averages the transient
   with the steady state that follows. Whether it does differs from split to split, so check before
   quoting a switch split's mean, and prefer its trajectory. Procedure, numbers and the tool:
   [[Analysis Growth Over Time]] → *Reading a split that follows a medium switch*.
5. **This is a per-cell-hour mean, not a per-cell mean.** Rates are aggregated over sliding windows,
   uniformly per cell-frame, so a cell observed for 40 frames contributes ~4× the weight of one
   observed for 10. In a chamber with a single exit, how long a cell is observed is not random —
   mouth-adjacent cells wash out soonest — so the pooled mean leans toward deep, long-resident cells.
   Read the number as *what the average cell-hour in this chamber did*, which is the right quantity
   for productivity and dose response. It is not the same as the average cell's rate. For the
   single-cell view (and explicit columns saying how skewed each censored subset is), see
   [[Analysis Single-Cell Physiology]].

## Next step

- Which level differences are statistically real: [[Analysis Growth Significance]].
- The dose-response fit, IC50 and MIC: [[Analysis Growth Model]].
- How the rate moves within a split, and whether a split has one rate to report:
  [[Analysis Growth Over Time]].
- What the two rates measure, and the jump gate: [[Analysis Growth Rate Metric]].
- The whole reading, from the table to the headline figure: [[Guide Read the Headline Result]].

## Background

### What question it answers

*What is each strain's growth rate in each position and split, over the whole chamber and among
the cells that have the other strain close by?* The rate itself is defined on
[[Analysis Growth Rate Metric]]. This stage adds three things: a measure of how much of the
partner strain and of the cell's own strain surrounds each cell (the `proximity` stage), a
selection of the partner-rich cell-frames (the interface scopes), and one row per position ×
channel × split for every scope. `partner_effect` (written by `growth_radius_analysis`, described
here because it fits this stage's tables) asks a related question: *within a chamber, how does a
window's growth rate change with the amount of partner nearby, at fixed own-strain density and
depth?*

### Where the method comes from

| Method | Origin |
|---|---|
| Sliding-window rates and their per-position means | [[Analysis Growth Rate Metric]]; inherited from the Image Analysis Applet, on which FriendChip builds |
| Partner and own density as the occupied share of a disk around the cell, the cell itself left out of its own density | inherited from the Image Analysis Applet's density-proximity filter |
| One intercept per chamber, fitted by subtracting each chamber's mean (the within transform) | the Frisch–Waugh–Lovell theorem: Frisch & Waugh (1933), *Econometrica*; Lovell (1963), *J. Am. Stat. Assoc.* |
| Standard errors robust to correlation within a cluster (the sandwich estimator) | Liang & Zeger (1986), *Biometrika*; its use with fixed effects and few clusters is reviewed by Cameron & Miller (2015), *J. Hum. Resour.* |

### Why it is used here

- **Two co-cultured strains share one chamber**, so how much of the other strain a cell has around
  it varies from cell to cell and frame to frame. A disk occupancy at the cell's centroid measures
  that per cell-frame, from the masks alone, before any growth rate exists.
- **The denominator is the part of the disk inside the chamber.** A cell near the image edge is
  judged on what can be seen, not on a full disk whose missing part would read as empty. A crop
  drawn with a margin past the back or side walls holds background there, which would read as empty
  chamber and lower the partner share of every cell against a wall: the walls are measured from the
  images (*Anchoring to the back wall* in [[Analysis Chamber Depth]]), and each disk
  leaves out the margin past them. A crop that stops on or inside a wall clips nothing; the opening
  side is never clipped.
- **The cell is left out of its own density**: own density counts the other cells of its strain,
  as the Applet's density did.
- **A chamber has a single opening onto the medium channel.** Depth is a cell's distance from
  that opening, and local density partly encodes it. So `partner_effect` fits
  partner, own density and depth together rather than partner alone.
- **The rows are overlapping windows, many to a track.** They are not independent, so the
  standard errors are clustered by track. Chambers differ in loading and place on the chip, so each
  chamber gets its own intercept and the slope is a within-chamber association.
- **One number per position × channel × split.** Positions are the replicate unit of every
  per-level statistic downstream, and an experiment's splits are successive media periods, never
  pooled.

### The mathematics

**Notation:**

- s = the pixel size (µm/px); R = a distance from `growth_radius_analysis.distances_microns`
  (default 5 / 10 / 15 µm); r = R / s, the disk radius in pixels.
- ĉ = the cell's centroid, rounded to the nearest pixel; D = the pixels p of the chamber window
  with |p − ĉ|² ≤ r², so |D| counts in-frame pixels inside the measured walls only. The window is
  the frame less the whole pixels past each measured wall; a cell whose centroid lies a pixel past a
  wall is still measured, on its clipped disk.
- The masks are the two channels' tracked label stacks (`tracking_strack.h5`) on the same frame.
- θ_R = the interface cut at R, `growth_radius_analysis.interface_threshold` (default 0.1 / 0.2 /
  0.3 at 5 / 10 / 15 µm).

```
Proximity (per cell-frame, per R)
  partner_fraction_<R>um = |D ∩ partner mask| / |D|
  own_fraction_<R>um     = ( |D ∩ own mask| − |D ∩ the cell itself| ) / |D|
  NaN when ĉ is outside the frame or either channel's stack lacks the frame

Interface selection (per R, at the cut θ_R)
  a cell-frame is at the interface  ⇔  partner_fraction_<R>um ≥ θ_R        (NaN: not)
  a window is selected when the cell-frame it is stored on (its middle row) is
  interface_kept_share = cell-frames at the interface / every cell-frame of the proximity table

Per position × channel × split row: the window means, over
  whole_chamber             every window of the channel
  interface_both_<R>um      the selected windows of both strains
  interface_<R>um           the auxotroph's selected windows; the prototroph's row is its
                            whole_chamber row (interface_kept_share = 1.0)

partner_effect (per split × cell group × level × R, over every window row v of every chamber p)
  gᵥ = b0[p] + b_partner·(partnerᵥ / 0.1) + b_own·(ownᵥ / 0.1) + b_depth·(depthᵥ / 10 µm) + εᵥ
  fitted by OLS after subtracting each chamber's mean from every column
  r_squared = 1 − SS_resid / Σ (gᵥ − ḡ_p)²                     within chambers
  intercept = ḡ − b · (the covariates' means)                   the average chamber's b0
  Cov(b)    = c · (XᵀX)⁻¹ [ Σ_T (X_Tᵀ e_T)(X_Tᵀ e_T)ᵀ ] (XᵀX)⁻¹     T = one track's rows
  c         = G/(G − 1) · (n − 1)/(n − k)      G = tracks, n = rows, k = chambers + 3
  95% CI    = b_partner ± t₀.₉₇₅, G−1 · SE(b_partner)
  vif       = 1 / (1 − R²) of partner regressed on own and depth, within chambers
```

- The window means are those of [[Analysis Growth Rate Metric]]. In `partner_effect`, gᵥ is the window's stored rate, partner and own are its middle row's
  fractions, and depth is the µm from the chamber opening at the cell's centroid
  ([[Analysis Chamber Depth]]). A row with any non-finite value is dropped. A track is keyed by the
  original track id, so jump-gate segments of one cell share a cluster.
- The scaling (slopes per a fixed step of density and per a fixed step of depth in µm) keeps each
  slope inside the observed range. A group that cannot be fitted is a row of NaNs.
- The fixed numbers in these formulas and in the text are module constants (*Constants*, under
  Reference).

### What it cannot tell you

- **An interface scope is a partner-rich subset, not a distance result.** The discs are nested, so
  a trend from 5 to 15 µm cannot tell many far partners from few close ones (*Scopes* below).
- **A fixed cut keeps different shares of differently mixed chambers.** Read
  `interface_kept_share` beside the rate.
- **`partner_effect` is a within-chamber association.** `partner_significant` says only that the
  interval excludes zero; positions in one experiment share a medium supply and are technical
  replicates. Where partner and own density are nearly redundant (`vif` at or above the
  redundancy threshold, *Constants* under Reference), quote only the sign (*Related output*
  below).
- **The interval does not cover everything.** A window rate spans `min_image_number` frames, but
  its partner density is the middle frame's, and mother and daughter tracks count as separate
  clusters (*Each chamber has its own intercept* below).

## Reference

### Scopes: whole chamber and the interface

The growth tables and figures describe a **scope** — which cells
they are about — and sit one level down, in `Growth_rates_analysis/<scope>/`:

- **`whole_chamber/`** — every cell, every window. `growth_data.csv` (and its per-split
  `growth_data_<split>.csv`) and `plots/<split>/…_whole_chamber_<split>.png` are here.
- **`interface_<R>um/`** — the default interface view: the
  **auxotroph's** cell-frames within R µm of the prototroph, beside the **prototroph over the whole
  chamber** (not selected by proximity; its rows are the whole chamber's own). One per
  `growth_radius_analysis.distances_microns` entry (default 5 / 10 / 15 µm).
  `<R>` is the distance as written, with a fractional one's point spelled `p` (7.5 µm is
  `interface_7p5um/`, and its density column `partner_fraction_7p5um`). An explicit empty list
  `[]` is the only way to turn the interface scopes off: the run then writes `whole_chamber/`
  alone. A key that is absent, or not a list, means 5 / 10 / 15; an entry that is not a number,
  or is not above 0, is dropped. A value that is not a list and a dropped entry each leave one
  warning in the stage log naming it ([[Analysis Radius Correlation]] → `distances_microns`).
- **`interface_both_<R>um/`** — both strains' cell-frames within R µm of the other, written
  beside it.
- **An interface scope is a partner-rich subset, not a distance result.** The
  5 / 10 / 15 µm discs are nested (the 15 µm disc holds the 5 µm one), so a trend across the
  interface scopes cannot tell many far partners from few close ones. How growth depends on
  partner amount × distance is read from [[Analysis Interaction Model]]'s ℓ_s and the annulus
  sweep of [[Analysis Radius Correlation]], plus `partner_effect_<R>um_whole_chamber.csv`. This
  stage's interface summary figures and its biomass-weighted agreement figure say so in a scope
  caption.
- The default `interface_<R>um` needs a prototroph and an auxotroph: a two-strain experiment whose
  type (sheet or `general.experiment_type`) declares no such pair (`AuxAux`, unknown) gets
  `interface_both_<R>um` only, with the reason in `growth_scopes.json`. A monoculture has no
  interface and no interface scope. A cell-frame is at
  the interface when the partner covers at least `growth_radius_analysis.interface_threshold`
  of its disk — one cut per distance, default **0.1 / 0.2 / 0.3 at 5 / 10 / 15 µm** — a wider circle reaches more of the partner, so each distance keeps roughly the closest quarter of cells. Measured, not guessed: over four experiments on two microscopes (82 split × strain × dose groups) the cut that keeps the closest 25 % has median 0.09 / 0.22 / 0.30, rounded here; the quarter is anchored on what a uniform 0.1 keeps at 5 µm. A uniform 0.1 kept ~38 % of cells at 10 µm and ~51 % at 15 µm, so the wider circles admitted cells deep in their own colony and the interface premium looked as if it shrank with distance; under the per-distance cuts it does not. One number still means the same cut everywhere; a configured distance with no cut is an error — read from the `proximity` stage's `proximity_strack.csv`; a window is
  selected by the cell-frame it is recorded on. Co-culture only — and only where `proximity` has
  run, else the run says so and writes no interface scope. Same columns as the whole chamber
  except the cell-number and whole-channel rates, which need a closed population and are
  **absent**; `cells_per_frame_median` and the presence window still describe the whole channel,
  because they say whether the chamber is a replicate at all. Interface tables add
  **`interface_kept_share`**: the share of the position × split × channel's cell-frames the cut
  kept (1.0 on the default scope's prototroph row). The cut is the same bar in every experiment,
  so it keeps different shares of differently mixed chambers — read the share beside the rate when
  comparing replicates or auxotrophs.
- **`growth_scopes.json`** (at the `Growth_rates_analysis/` root) records which scopes the run
  wrote, the distances, the threshold and `interface_prototroph` (the channel `interface_<R>um`
  keeps whole, or null with `interface_prototroph_reason`), plus
  `interface_prototroph_by_position`: each position's own prototroph, from its own sample-sheet
  row, or null where the position has no prototroph/auxotroph pair (a monoculture position on a
  co-culture plate) and so no `interface_<R>um` rows. A plate whose positions swap
  the fluorophores keeps the right strain whole at each; the shared `interface_prototroph` is then
  null. A position the sheet does not bind takes the prototroph every bound co-culture position
agrees on (none if they disagree); the declared experiment type applies only when the sheet binds
no position at all. The time and depth
  analyses select by it, per position, and the verifier checks exactly those scopes and reports the run stale when the configured
  distances or the prototroph have changed since. A scope directory the run no longer produces
  (the experiment type or a distance changed) is removed, with everything later stages wrote in it,
  and the verifier refuses one left behind. The record covers every position the config selects, also
  after a run over `--positions`, which adds `positions_narrowed_to`: the growth tables then hold
  those positions alone, and `friendchip verify growth_analysis` says so until the stage runs again
  without the flag. It also names, under `lineage_tables`, each lineage table the growth tables
  were pooled from, with its fingerprint: once one is rebuilt (tracking and lineage re-run, this
  stage not), `growth_significance` and `growth_model` refuse the old tables, run and verify,
  with "re-run growth_analysis". A record from before the key existed refuses nothing.

**The headline rate is the whole population.** No proximity filter is applied to it. A filter
that counts an auxotroph window only where its own-strain density is low selects cells near a
partner, and that can change a result a lot (on one experiment's drug split it roughly doubled the
dose effect on the auxotroph, 0.035 → 0.074 h⁻¹), so that subset is the explicit
`interface_<R>um` scope instead, never a silent filter. The `growth_analysis.*_density_*`,
`circle_radius`, `exclude_self` and `use_pixel_density` keys do not exist (config schema 6); an
older config loses them on its next migration.

Experiment-level tables (`factors.csv` / `factors.json`, `cm_concentrations.csv`,
`split_provenance.json`) describe the experiment, not a scope, and stay at the
`Growth_rates_analysis/` root. Every reader finds the table through one resolver, which reads the
scoped layout only: an experiment analysed by an older FriendChip version (a `growth_data.csv` at
the root) reports *"growth_data.csv not found … run growth_analysis"* until it is re-analysed. The
`explore` notebooks refuse such a tree too: `explore.py` reads nothing from it and says it must be
re-analysed (`friendchip reanalyse`), and `unified_explore.py` counts a study member left with
only a root table as *no longer analysed*, as `friendchip study status` does.

### What it computes

For every tracked cell it derives the growth rate from the ln(area) trajectory (see
[[Analysis Growth Rate Metric]]), then aggregates to per-position, per-channel, per-dose summaries.

#### Co-culture and monoculture

A two-strain co-culture (GFP + mCherry) yields one row per channel per position (per split). A **monoculture**
(a single strain channel — only a `GFP/` *or* only an `mCherry/` folder) is fully supported:
`growth_analysis` processes whichever channel(s) are present and only fails a position when *neither*
exists. The interface scopes need a partner, so a monoculture writes `whole_chamber/` only.

#### Which channels a growth analysis reads

Every growth stage reads `Tracking/PosNN/<channel>/`, and **which channels** comes from
`channels.selected` in the config, not from a fixed list of fluorophore names:

1. `channels.selected` (narrowed by a stage's own `channels` setting where it has one).
2. Minus the transmitted-light channels (`Phase`, `Brightfield`, …) — they hold no strain on a
   co-culture and have no growth table.
3. **Unless that leaves nothing** — then the selection stands. On a label-free experiment the
   strain channel *is* `Phase`, and that is the one it reads.
4. If nothing is selected at all, the default `GFP` + `mCherry` pair.
5. **Then the sample sheet narrows it**: a channel the sheet's species
   column declares absent at *every* selected position is dropped, and the stage log says so in
   **one** line — *"mCherry: declared absent by the sample sheet on every selected position —
   skipping its outputs"* — rather than a *"Channel folder missing"* warning per position (a
   config template that selects every channel on a monoculture of Strain A would otherwise draw
   hundreds of them in one run).
   The sheet only ever removes: a mixed experiment (co-culture and monoculture positions) keeps
   both channels, a position the sheet names no channel for leaves the config's answer standing
   (absence of a declaration is not a declaration of absence), and the narrowing never empties
   the set.

So a configured `GFP` + `mCherry` experiment resolves to exactly that pair, and an experiment
labelled any other way (for example `channels.selected = ["Phase"]`) is analysed just the same.

Two consequences worth knowing:

- **The order is fixed, not the config's.** `GFP` then `mCherry` come first when selected, whatever
  order `channels.selected` lists them in, then any other channel in config order; no setting is
  keyed by position in that list. Figures list channels by cell type (`channel_display_order()`).
- **Discovery is generic; the strain's ROLE is not.** Which channel is the prototroph comes from
  the sample sheet, never from a channel name or its position in that order.

The two-channel-only stages `growth_radius_analysis` and `growth_radius_movies` skip at `rc=0`
with a stated reason when the experiment declares one strain channel, whatever it is called: the
sample sheet's species column where it names a channel at every selected position, else the
config's selection. An **unset** channel selection that the sheet does not settle still fails,
because silence is not a declaration of monoculture. `interaction_model` reads no declaration: it
judges each position from the tracked cells it reads, and skips at `rc=0` when no position holds
two strain channels, whatever `channels.selected` says.

**`growth_movies` renders a monoculture too, from whichever channel that is.** Its
two renderer slots are filled from the same resolution above, in cell-type order, so a slot is only
a draw order: a lone strain channel, whatever its name (`Phase` on a label-free experiment, or
`mCherry`), takes the first, and the absent partner is a blank stack. Its colour is its cell
type's (from the sample sheet, or the experiment type the config declares), not the slot's; a
channel neither describes takes its fluorophore's colour. The per-position histogram and both experiment-level
figures, which `growth_analysis` draws, label the channel by its **name** (`Phase`) rather than by
a slot.

**`Phase` as the cells is drawn in the movie's colour, not grey.** When `Phase` is the only growth
channel (a label-free or reporter experiment), every growth figure and growth movie draws it in the
Movies tab's colour for the first selected fluorescence channel (on a reporter experiment, the
first reporter: GFP's green by default, or the colour set for it in the Movies tab), and in light
blue (`#6FA8DC`) when there is no fluorescence channel at all. Under
`acquisition.fluorescence_is_expression` a reporter's own lines take its movie colour too, not the
sheet's cell-type colour. Grey stays for `Phase` drawn as the chamber average beside two coloured
strains, and a co-culture's colours do not follow the Movies tab.

### Key output: `whole_chamber/growth_data.csv`

This is the **canonical Tier-0 table** the rest of the pipeline reads. One row per position ×
channel × split (the per-cell rows are lineage's `track_output_strack_updated.csv`), with:

| Column | Meaning |
|---|---|
| `position`, `channel` | which position and strain |
| `split_label`, `split_descriptor` | the split the row belongs to (the sanitised split token); blank on an unsplit experiment |
| `growth_rate_all_windows` | signed growth rate (h⁻¹), the headline ([[Analysis Growth Rate Metric]] → *Which one should I use?*) |
| `growth_rate` | positive-only growth rate (h⁻¹): reads a slow channel high at realistic noise |
| `growth_rate_biomass_weighted_positive_only`, `growth_rate_biomass_weighted_all_windows` | the same two means with each window weighted by the cell's area at its middle frame: a check on cell size, not a replacement ([[Analysis Growth Rate Metric]] → *The biomass-weighted check*). NaN when the table has no `area` column |
| `growth_rate_cell_number_all_windows` | the cell-number growth rate, d ln N/dt without any division call: `growth_rate_biomass_weighted_whole_channel` − `mean_cell_area_log_slope` ([[Analysis Growth Rate Metric]] → *The cell-number growth rate*). Whole channel only; an interface scope does not carry it |
| `growth_rate_biomass_weighted_whole_channel` | the biomass-weighted rate over **every** window of the channel — the rate to compare the cell-number rate with. In `whole_chamber` it covers the same windows as `growth_rate_biomass_weighted_all_windows`; an interface scope does not carry it |
| `mean_cell_area_log_slope`, `mean_cell_area_um2_start`, `mean_cell_area_um2_end` | the drift of the mean cell area over the split (h⁻¹, OLS on ln), and that area (µm²) at the two ends |
| `cells_per_frame_median` | median tracked cells per frame in this position × channel × split, over the frames holding at least one — what the level aggregations gate on |
| `declared_excluded`, `declared_exclusion_reason` | your declared exclusion of this row's position (`growth_analysis.excluded_positions`) and its reason; `False` / blank when none — see *A position you exclude* below |
| `interface_kept_share` | interface tables only (absent from `whole_chamber`): the share of this position × channel × split's cell-frames the interface cut kept; 1.0 on the default `interface_<R>um` scope's prototroph row, which is unselected |
| `present_first_frame`, `present_last_frame`, `present_n_frames` | the presence window: first and last frame where this channel's tracked-cell count, smoothed by a centred rolling median over `PRESENCE_SMOOTHING_FRAMES` frames (narrower at the ends of the split; a frame with none counting 0), is at least `MIN_CORROBORATED_CELLS`, and how many frames qualify (a stretch below it between them is not counted, so `present_n_frames` can be less than last − first + 1). The smoothing means a lone frame of that many cells in a sparse stretch, or a one-frame dip, does not move it — the direct reading of "the auxotroph lasted until frame N", which a median a late washout does not move cannot give |
| `shared_disturbance_window_share` | the share of the row's windows that hold a frame where at least half of the positions jumped at once (*Windows that hold a shared disturbance* below). `0` does not rule out a jolt in this chamber alone; NaN when nobody could look |
| `growth_rate_without_shared_disturbance`, `growth_rate_all_windows_without_shared_disturbance` | `growth_rate` and `growth_rate_all_windows` computed without those windows: a check beside the headline, never a replacement. The headline's own value when no window holds one; NaN when none is left, or nobody could look |
| `per_track_positive`, `per_track_signed`, `weighted_per_track_positive`, `weighted_per_track_signed`, `n_tracks` | alternative aggregations, for comparison only (no figure of this stage draws them): the mean over tracks of each track's median window rate, the same medians weighted by each track's window count, and the number of tracks with a finite window. A track is the original one: a track the jump gate cut at a growth jump is one cell, its median taken over the windows of all its pieces, and counts once |

The table holds no dose or level column and no per-cell geometry. The grouping level is joined by
position when the table is read, from the sample sheet through the same factor resolver that writes
`factors.csv` / `factors.json` (see [[Experiment Factors]]).

#### Windows that hold a shared disturbance

When a syringe is swapped or the focus moves, the cells of every chamber can change size between one
frame and the next, and each window that spans the jump fits a slope through it.
`growth_analysis` finds those frames and says which windows hold one. **Nothing is dropped and
no rate changes**: the label, the share and the two rates above stand beside the headline.

- **A shared disturbance** is a frame where at least `DISTURBANCE_SHARE` of the positions (and at
  least `DISTURBANCE_MIN_POSITIONS`, or all of them when there are fewer) jump at once. It is
  [[Analysis Data Quality]]'s own search (*Medium switches and steady state*, which also lists the
  constants), run over the tables lineage wrote, so the two stages name the same frames.
- **No label means that no shared disturbance was found there, not that the chamber was still.** A
  jolt in one or two chambers of many is not marked.
- **The label says that sizes jumped, not why.** It can be a jolt of the focus, which is no growth.
  It can also be the cells' answer to a new medium: when growth stops at once in every chamber, cells
  go on dividing, and the median cell gets smaller with no cell having shrunk. The windows there then
  hold a real change of growth, and the rate without them leaves it out. Look at the frames, or at
  the elongation in `data_quality`'s medium-switch figure, before you prefer one rate.
- **Which windows hold it.** A disturbance at frame *f* is the step from *f* − 1 to *f*, so a window
  holds it when its track has a row on both: a window that starts at *f*, or ends at *f* − 1, does
  not. A track with no row on *f* itself is not labelled. Nor is a cell whose own area steps past
  the jump gate at *f* ([[Analysis Growth Rate Metric]]): its track is cut there, so none of its
  windows spans the jump.
- **With two to four positions the rule is stricter than half**: `DISTURBANCE_MIN_POSITIONS` of them
  must jump, or all when there are fewer, so three of four, three of three and two of two.
- **Every selected position is asked**, also under `--positions` and `--test`: how many positions
  share a jump depends on how many are read. With one position its own jumps decide, so there the
  label is a single chamber's; with two, both must jump.
- **When nobody could look**, because no lineage table is readable, one position's table could not
  be read (a search without it would ask fewer positions; the reason names it), or no position has enough
  consecutive frames to tell a jump from its usual changes, every window reads `not assessed` and the
  three columns above are NaN. The run's message and `details.shared_disturbances` give the reason.

`Growth_rates_analysis/shared_disturbances.json` records the search: `evaluated` and the `reason`
when it could not be made, the `frames`, the `disturbances` with how many positions jumped and in
which signal, the positions and tables read, and the `rule`. It is reused while those are unchanged,
and made again otherwise or under `--force`. [[Analysis Growth Over Time]] shades its frames, and
`data_quality` and `friendchip status` count the labelled windows per split and position. Every scope
has the three columns, over its own windows.

#### A chamber too sparse to be a replicate

A position holding only a handful of cells of one strain still produces a perfectly ordinary growth
rate, and nothing downstream can tell it apart from a full chamber. Measured on one experiment's
drug split: one position held **2** mCherry cells per frame against 114–700 in the other nineteen,
and those cells — re-tracked over 400 frames — carried the dose-0 level mean to 0.126 h⁻¹, against
0.057 h⁻¹ with that position left out, while entering the ANOVA as an equal replicate. `n_tracks`
cannot catch this: one cell re-tracked over and over makes hundreds of tracks.

**`growth_analysis.min_cells_per_frame`** (Pipeline Settings → Growth analysis → *Min cells /
frame*, default **20**) is the gate. Every row keeps its place in `growth_data.csv` with its
`cells_per_frame_median`; what changes is that the **level statistics** — `growth_significance`'s
ANOVA, Tukey, CLD, the level plots in `plots/`, `growth_model`'s Greulich fit and summary
figures, and `growth-significance-multi` — exclude it, and **name** what they excluded, in the
log and the stage message (`details.excluded_sparse_channels` for `growth_significance`,
`details.sparse_channels_excluded` for `growth_model`). Set it to `0` to
turn the gate off. The decision lives in one place (`drop_sparse_channels()`), so a figure and the
table beside it cannot disagree about which positions are in; a `growth_data.csv` written by an
older FriendChip version, without the column, makes the gate report that it could not run rather
than pass silently: every stage that gates says so once per split, in its log and in
`details.sparse_gate_notes` (keyed by split, `root` when unsplit), the entry starting
`sparse-channel gate:`. The same gate also applies to the per-level views of `growth_time_analysis` and
`growth_depth_analysis` (which read the count from this table), the warehouse's `below_min_cells`
flag, the three notebooks, and the per-level statistics of `growth_radius_analysis` (and
`partner_effect`), `interaction_model`, `lineage_selection` and `single_cell_analysis`, each
measured on the same 2-cell chamber (their pages carry the numbers). Every stage that pools lineage
tables per level gates through it.

#### A pair leaves together, and the gain is also read at a stricter count

The gate above judges each strain alone. In a **dose split** that is not enough for a
prototroph + auxotroph pair, and a count over a set of experiments found both directions: 2
chambers kept an auxotroph beside a prototroph below the gate, and 15 chambers in 11 experiments
kept a prototroph beside an auxotroph below it. So the rule is: **in a dose split, a
prototroph + auxotroph position whose either strain is below `min_cells_per_frame` leaves every
level statistic for both strains.** Rows and per-position outputs stay as the proof, exactly as
with the gate and the declared exclusions.

- **Which positions pair.** The roles are the sample sheet's (`Culture`), never the fluorophore's:
  a swapped plate (the auxotroph is GFP) couples the same way. Exactly one prototroph and at least
  one auxotroph; two auxotrophs and a monoculture never couple.
- **Which splits.** Only the splits you declare in `analysis.factors.dose_splits`. `baseline` and
  `starved` stay out because you did not declare them, not because of their names. If you declare
  none, the coupling is **not applied**; an empty list means unknown, never "no dose". Every
  stage that gates says so once per split, in its log and in `details.sparse_gate_notes` (keyed
  by split, `root` when unsplit; `growth-significance-multi` in the result it returns), never once
  per metric or per figure: `growth_analysis` says it once per split for all its summary figures.
  The entry starts `coupled gate not applied:`, so it reads apart from the sparse gate's own
  `sparse-channel gate:` entry when a split holds both.
- **An unsplit table.** An experiment with no splits has one growth table with no split label, and
  `growth_model` fits the dose on that table whatever `dose_splits` lists. So when the experiment
  declares any dose split, the unsplit table is judged as a dose table too (the same holds for an
  aggregate row of such an experiment, which the aggregate stamps with `dose_split`). Declaring
  nothing leaves it **not applied**, with the same note.
- **One run, one verdict.** `growth_analysis` rewrites `cell_identity.json` from the sheet at the
  start of a run and then judges every figure, row flag and `details.coupled_excluded` by that
  record, so a sheet edit that moved a binding is seen consistently in one run.
- **Order of the reasons.** A declared position reads as declared; a strain below the gate reads
  as sparse; the strain that left only because its partner is below the gate reads as **coupled**
  (`details.coupled_excluded` in every stage that gates, `coupled_excluded` on
  `single_cell_analysis`' per-position rows, `partner_below_min_cells` in the warehouse). Both
  strains below the gate are both sparse and none is coupled. A position with no row for the
  partner is kept: no count is not an empty chamber.
- **The figure says it.** A per-level figure names the chambers its own split left out
  through the gate on its foot line, after the declared ones: `Pos02, Pos06 left out of the
  level statistics: below 20 cells per frame` (the number is the gate's own, not a literal). One
  entry per chamber, never per strain: a position whose strain is below the gate and whose partner
  left with it reads `below 20 cells per frame, with its partner`. Positions
  are sorted and consecutive ones read as a range, and a study figure names the acquisition
  (`20250101/scope1/Pos02`). Every chamber left out, declared or by the gate, is named on ONE line,
  entries separated by `;`. The chambers outlast the words about them: when the figure is too
  narrow for every reason, a kind with several reasons is named without them (`Pos02, Pos06 left
  out of the level statistics`), then every reason goes; only past that does the line end
  `; and N more`. The full list, with each reason, is in the stage's `details`. A split where
  nothing left carries no new text, so those figures are unchanged; the numbers never change. The
  partner-effect figure draws one panel per split, so where the line has room it names the split in
  the reason (`... in starveddrug`).
- **`interaction_model`** drops a coupled position whole, donors included; a lone sparse strain
  still stays a donor to its sound partner, which is the rule wherever no pair is coupled.
- **Records.** The stage records that fingerprint the gate gain `partner_gate` (and the splits it
  covers) only where the coupling is armed, i.e. a pair is bound and a dose split declared, so
  every other record is unchanged. `growth_model` and `growth_significance` keep no gate record, so
  `friendchip status` is how to find their stale results (it lists a stage whose report lacks
  `coupled_excluded` where the gate is armed, as a warning with the exit code unchanged, and judges "armed" from
  `Growth_rates_analysis/cell_identity.json`, never the live sheet): see *Stages to re-run* in `CHANGELOG.md`.

**`growth_analysis.min_cells_per_frame` stays at its default 20** (`MIN_CELLS_PER_FRAME`). Over a set of experiments, eleven auxotroph rows sat at 20–39 cells
per frame and 8 of them were at dose 0, so they set the baseline every gain is divided by; raising
the threshold would remove dose-0 chambers selectively. Instead the baseline-relative summary also carries
the same rows counted at **`SENSITIVITY_MIN_CELLS`** cells per frame, through the same door (so the pairing comes with
it), as a sensitivity, in the three places a baseline divides a result: `growth-significance-multi`'s
`norm_summary_*.csv` gains `min_cells_gate`, `min_cells_gate_sensitivity` and, on its per-level `ALL` rows, the
level mean, n and per-dose ratio test at that count as **columns** (`*_min_cells_40`); `growth_significance`'s normalised `significance_summary_*.csv` gains the level-0 baseline and the
level mean at that count as **columns** on its existing rows; and every `greulich_model_results*.csv` row gains the
dose-0 baseline at 20 and at `SENSITIVITY_MIN_CELLS` (`baseline_level0`,
`baseline_level0_min_cells_40`). A normalised figure
whose baseline moves at that count says so in one line. No chamber leaves any estimate, fit, test or
figure for the sensitivity, a categorical axis has no baseline and writes none, and a threshold you
already set to `SENSITIVITY_MIN_CELLS` or more adds none.

#### Restricting to some splits

**`growth_analysis.selected_splits`** (Pipeline Settings → Growth analysis → *Restrict to splits*,
comma-separated split names; blank or `null` = every split, the default) limits the growth tables to
those splits. In the config file it is a JSON list (`["starvedDrug"]`); any other value,
a comma-separated string included, also means every split, and the run's log names the key and
the value once (a warning). The webapp's **Save Raw JSON** refuses such a value and names the key.
Each name is matched against the split folders tracking wrote, `Tracking/PosNN/<Channel>/<split>/`
(copy it from there), ignoring case and every separator except `+` and `-`, which must match:
`starveddrug` and `starved_drug` both find `starvedDrug/`, `starved-drug` does not. So the token
an output file carries is not always a valid entry: a folder `starved Drug/` writes files ending
`_starved-drug`, and `starved-drug` does not find it (`starved drug` or `starveddrug` does). A name that matches no folder is
named in the log (`Requested splits … not found for <channel> under …`) and that split gives
no table. `Root (no splits)` names the unsplit run (an experiment's `lineage/` directly under the
channel) and is accepted only while `splits.split_ranges` declares no split. Once it does, the stage
refuses the entry and names the declared splits: one growth rate over the whole movie would mix the
media.
`proximity` and `growth_depth_analysis` read the same list, so those stages agree on
the scope. `growth_time_analysis` and `growth_radius_analysis` do not: each has its own
(`growth_time_analysis.selected_splits`, `growth_radius_analysis.selected_splits`), so narrowing
this list alone leaves the time series and the radius sweep running over every split.
Tracking and lineage always cover every split (there is no `tracking.selected_splits`);
the choice is made here, at analysis time. Splits are sequential media switches and are never pooled,
so a restriction only drops tables, it never merges any.

With the list blank, the splits are the lineage folders on disk. Once `splits.split_ranges` declares
splits, only the declared splits' folders are fitted: a folder of a split the config no longer
declares (one since renamed) and the channel's own `lineage/` (an unsplit run from before the splits
were added) are an earlier run's. `growth_analysis` names each folder (the unsplit one as `(root)`)
in its message and in `details.stale_split_folders`, writes no fit record or `_updated.csv` into it
and puts none of its rows in `growth_data.csv`, without changing the return code. Delete them to
silence the note. A folder an older tracking wrote a `+` split into without its sign (`CA/` for
`+CA`) is named with them and not fitted as a split `ca`: rename it, as `friendchip status`
lists. With no split declared, every folder is a split as before, and a list you set is
taken as it stands.

#### A position you exclude, with a reason

Sometimes a chamber is ordinary by count and still not a replicate — an aberrant technical replicate
you have investigated and decided to set aside. **`growth_analysis.excluded_positions`**
declares it, with the reason, which is **required** (Pipeline Settings → Growth analysis →
*Excluded positions*, one `Pos02: reason` per line):

```json
"growth_analysis": {
  "excluded_positions": [
    {"position": "Pos02", "reason": "aberrant technical replicate"}
  ]
}
```

The contract is that **the analysis stays**: an excluded position is the proof of its own reason.
Every upstream stage, its `growth_data.csv` rows (flagged `declared_excluded` with the reason), its
per-position tables, figures and movies are produced as for any position. It leaves exactly what a
sparse chamber leaves — every pooled or per-level statistic, fit, significance test and summary
figure — **both strains** (the whole position), whatever its count: the summary figures in `plots/`,
`growth_significance`, `growth_model` and its level-0 baseline, the per-level curves of
`growth_time_analysis` and `growth_depth_analysis`, the per-level views of `growth_radius_analysis`
and `partner_effect`, `interaction_model` (as a receiver of either channel and as a donor, since
every donor's growth enters the emission fit's standardisation), the pooled numbers of
`single_cell_analysis` (its per-position tables keep the rows, flagged `declared_excluded`),
`lineage_selection` (counted in `n_positions_excluded_declared`), and, across experiments,
`growth-significance-multi` and the study Greulich fit. `data_quality` QCs it like every position.

It is never silent. Each stage names it **with its reason** in its log, message and
`details.declared_excluded` (`{"Pos02": "<reason>"}`), kept apart from the sparse list (a count is
not a decision). Each per-level figure carries a foot caption *Pos02 left out (declared exclusion):
<reason>* (positions sharing a reason share an entry: *Pos01, Pos03, Pos11-15 left out…*; the reason is dropped from the line where it does not fit, never from `details`); a per-position figure does not. The cross-experiment table re-stamps each member's
current declaration on its rows, the warehouse carries `declared_excluded` +
`declared_exclusion_reason` beside `below_min_cells` (and `experiments.excluded_positions`), the
three notebooks leave it out at their read door and say so, and `friendchip status` lists it and
names any stage that last ran under another declaration. A blank reason, a position named twice, or
one the experiment does not select (`positions.selected`) is refused by every stage; when
`positions.selected` lists none, a position with no `PosNN` folder under the TIFF directory
(`paths.tiff_directory`, default `Tiff/`) or `Tracking/` is a log warning instead, since it
excludes nothing ([[CLI Common Flags]]). An entry naming an image cut into chambers
excludes each of its selected chambers that has no entry of its own (a chamber's own entry
wins), now or later: a chamber you tick after writing the line is excluded with the image's
reason at the next run, with nothing to save again. With `positions.selected` empty every
chamber is selected; an unselected chamber takes nothing, and an image none of whose chambers is
selected is refused by the image's own name. The log says *Pos02 is cut into chambers, so its
entry excludes Pos02-01, Pos02-02*, each with the image's reason, and names any chamber it skips
as not selected. A config holding a line per chamber instead (what an earlier Pipeline Settings
save wrote) excludes the same chambers with the same reasons, so a stage's record does not go
stale over the spelling. `acquisition.reporter_excluded_positions` reads an image the same way. Re-run the
analysis stages after changing it; a stage that records its settings reads stale until you do. The
door is the sparse gate's own (`replicate_gate(config)` → `drop_sparse_channels()` /
`sparse_channel_pairs()`), so no stage can honour one and not the other.

When the experiment uses time **splits**, `growth_analysis` writes per-split files
(`growth_data_<split>.csv`) and then materialises the combined `growth_data.csv` itself, so consumers
like `growth_significance` stay read-only of the data directory. The combined file carries a
`split_label` column and is **rebuilt on every run** — a consumer therefore never reads numbers older
than the split files beside it.

**The combined file holds exactly what the run just produced.** It is built from the tables this run
wrote — every split it ran, including an unsplit (root) one alongside named splits — and from nothing
else. Files an earlier run left behind (a renamed or de-selected split, a summary from a run with a
wider position set, anything else matching `growth_data_*.csv`) stay on disk and are **named** in the
run message and in `details.growth_data_files_not_current`; they are not merged in. Splits are
sequential **media switches**, so a stale split's rows sitting beside the current ones is a pooled
table, not a harmless extra.

#### Partner and own density come from the `proximity` stage

The per-cell-frame densities are the `proximity` stage's table, `proximity_strack.csv` beside each
channel's lineage outputs: `partner_fraction_<R>um` and `own_fraction_<R>um` at each distance (see
[[Analysis Stage Commands]] → `proximity`). `growth_analysis` writes no density columns onto
`track_output_strack_updated.csv`. The table is keyed
by the label stack's ids, so join a post-gate table through `source_trackID` where the jump gate
renumbered (the `label_stack_ids()` rule). Why density matters here at all: the chamber has one exit,
so local density partly encodes a cell's distance from it (see [[Analysis Interaction Model]]).

#### `split_provenance.json` — why each split's window starts where it does

Also written into `Growth_rates_analysis/`. One entry per configured split with its `range`,
`frames_skipped_before`, and an optional `rationale`.

`frames_skipped_before` is **derived**, not declared: it is the gap between the previous split's end
and this one's start, i.e. the settling cut itself. Insetting a split past a post-switch transient is
a real analytical choice, but the frames it excludes are never tracked — so without this, nothing on
disk distinguishes a cut measured with `scripts/measure_split_settling.py` from a guess, and no later
reader can check it. `0` means contiguous; `null` on the first split means there is nothing before it.

The `rationale` is free text you supply per split name under `splits.rationales`:

```json
"splits": {
  "rationales": {"starved": "settling cut after the re-adaptation, measured with measure_split_settling.py"}
}
```

It is a **hand-edited** key with no form field, because the webapp's splits panel rebuilds
`split_ranges` wholesale on every edit, so a per-entry key could not survive a range change. A `null`
rationale means the cut was never stated — not that it was zero. Nothing reads this file back; it is
reporting only, and it is deleted with the outputs it describes.

### Plots it produces

Written by `growth_analysis` itself into `Growth_rates_analysis/<scope>/plots/`, right after
that scope's `growth_data.csv` — one set per scope, the scope in each name before the split
(`growth_rates_positive_only_interface_5um_starveddrug.png`; the per-position histogram is whole
chamber only). The default `interface_<R>um` figures are the chamber-vs-interface
comparison — the prototroph's whole-chamber rows against the auxotroph's interface rows, so the
auxotroph cells near the partner are set beside the partner's whole population. A re-run removes any
`growth_rates_chamber_<prototroph>_interface_<auxotroph>_*` figures an older FriendChip version
left.

**On a plate that mixes orientations** (the prototroph on one channel at some positions and on the
other channel at others) the figures over positions draw one series per channel **and cell type**,
named `Prototroph (GFP)`, `Auxotroph (GFP)`, as every per-level statistic does
([[Analysis Growth Significance]]): the mean ± SD and box figures, and the two agreement figures
with their per-series medians. Each takes its cell type's colour, the second channel carrying the
same cell type a darker shade of it; a position the sample sheet does not bind is drawn apart, as
`GFP (role not declared)`. The per-position histogram names the cells of its own position. File
names are the same on every plate, and on any other plate the series are the channels.

Each name below sits in `<scope>/plots/[<split>/]`:

| File | What it shows |
|---|---|
| `growth_rates_all_windows_<scope>[_<split>].png` | mean ± SD of the signed `growth_rate_all_windows` (the headline) per grouping level, per channel |
| `growth_rates_positive_only_<scope>[_<split>].png` | the same for the positive-only `growth_rate` |
| `growth_rates_bw_all_windows_<scope>[_<split>].png` | box-and-whisker of the signed rate's distribution |
| `growth_rates_bw_positive_only_<scope>[_<split>].png` | the same for `growth_rate` |
| `PosNN_sliding_window_distribution_whole_chamber[_<split>].png` | per-position histogram of the sliding-window rates (whole chamber only) |
| `sliding_window_distribution_whole_chamber[_<split>].csv` | the per-position histograms' data, whole chamber only: one row per bin of each position × channel, the integer `position` with its name beside it in `position_label` (`Pos04-02` for a chamber), `bin_left`, `bin_right` ( `n_positive` counts the rates ≥ 0 in the bin, `n_negative` those below 0), with that channel's `n_rates`, `mean`, `min` and `max` over the split repeated on each row. The notebook's *One position's sliding windows* view draws the histogram from it ([[Command explore]]) |

**`plots/` has one writer, this stage**, so refreshing a figure never needs a movie stage. Each
figure, and the histogram table, is cleared before it is redrawn, so one on disk is this run's. `growth_model`'s
normalised family is written to `<scope>/growth_model/<split>/`, not here.

**One set per split**, in `plots/<split>/` and with the split in the filename. Splits are sequential
media switches, so averaging `baseline` (supplemented) with `starved` reports a number that
describes neither; there is no pooled file. The per-position histogram is split the same way — over
the full span it is a mixture of every medium the chamber saw. An unsplit experiment gets neither the
subdirectory nor the suffix.

The four summary figures are two pairs over two columns of the same file, read from the same rows,
so the positive-only figure is always ≥ the signed one at every level; if it is not, the data has
changed underneath one of them. Those rows are the split's `growth_data.csv` rows, one per
position × channel, so the SD and the box spread are **across positions** (the replicates) at a
level, not across cells or windows; a position the sparse gate, the pair rule or your declaration
leaves out is not among them.

#### The biomass-weighted agreement figure

`growth_analysis` itself adds one figure per split, in **every** scope it writes (interface scopes
included), to `<scope>/plots/[<split>/]`:
`growth_rate_biomass_weighted_agreement_<scope>[_<split>].png`. It plots the reported rate (x) against its
biomass-weighted twin (y), one point per position × channel, in one column per trajectory. The
top row shows the identity line and a ±`BIOMASS_WEIGHTED_GAP_PER_HOUR` band. The bottom row plots the gap
(biomass-weighted − reported), where the band is wide enough to read, and names each point outside
it; where neighbours crowd it, a name moves to the nearest free height, and one moved a line or more away has a thin line back to its point. A
channel below `min_cells_per_frame` is drawn hollow. The figure is deleted before it is redrawn, so
one on disk is always from the latest run. A `growth_data.csv` written by an older FriendChip
version, without the columns, expects none.

#### The cell-number agreement figure

A second figure per split, in the **whole chamber only** (a number rate needs a closed population,
so an interface scope has none): `whole_chamber/plots/[<split>/]growth_rate_cell_number_agreement_whole_chamber[_<split>].png`.
It plots the whole-channel biomass-weighted rate (x) against the cell-number rate (y). Above the identity line the cells divided
faster than they grew; below it they elongated. The bottom row is the gap, −d ln(mean cell area)/dt,
with each channel's median as a line; the title reads the medians out. Sparse channels are hollow.
It follows the same contract as the biomass-weighted figure: deleted before redrawing, required by
the verifier wherever the columns exist.

How to use the two agreement figures together on cells that filament or divide oddly:
[[Guide Growth Elongation and Division]].

### Related output: `whole_chamber/radius_analysis/partner_effect_<R>um_whole_chamber.csv`

**Written by `growth_radius_analysis`.** It fits the `_updated.csv` tables this stage writes, so it
is described here; running `growth_analysis` alone does not refresh it. The radius stage writes a
record `_partner_effect_job.json` beside it and its verifier checks the record against disk. The
`explore` notebook's **Partner Effect** tab draws it per split ([[Command explore]]).

**A chamber too sparse to be a replicate is left out of every fit**: a position ×
channel below `growth_analysis.min_cells_per_frame` tracked cells per frame in that split (the
count is this stage's `growth_data.csv`). The threshold is in `_partner_effect_job.json`, so a record
written by an older FriendChip version without it reads as a contradiction until re-run. Measured on
one experiment's drug split: one chamber's 2 mCherry cells per frame were 3,097 of 762,525 dose-0
rows (0.4%), yet without them `b_partner` falls from 0.0015 to 0.0006 at 5 µm and R² from 0.0015 to
0.0001 — that chamber's extreme rates (0.31 h⁻¹ against ~0.05) carried the dose-0 slope.

**An experiment with no grouping factor is fitted as one level**: `level` = `all`,
`axis_factor` = `Pooled`, the x-axis *All positions* — the pooled axis every other per-level analysis
uses (`group_by: "none"`, or a sample sheet in which nothing varies; see [[Experiment Factors]]). So
the public demo gets one fit per (split, channel, distance); the model needs no level.
No `dose_splits` reminder is logged there, and `level_applies` is always blank, whether or not
`analysis.factors.dose_splits` is declared: with one level for every position there is no
treatment to place in a split. `_partner_effect_job.json` records what `level_applies` was read
from (the declared dose splits on a grouped experiment, that the axis is pooled on one without a
grouping factor) and which factor the levels are levels of (the factor's slug, on a grouped
experiment not grouped by `Cm`), so a changed `dose_splits` list, a switch between grouped and
ungrouped, or a switch from one grouping factor to another reads the table stale until the stage
is re-run. Only a missing sample sheet or an unresolved `group_by: "auto"` still leaves it unfitted, and
the run log names which.

`Growth_rates_analysis/whole_chamber/radius_analysis/partner_effect_<R>um_whole_chamber.csv` — one
table per distance, beside the radius tree it shares its covariate with, and
**one row per (split, channel, level)** in it (the split stays a column on purpose: the finding is
how the effect moves across the media) — answers a question `growth_data.csv` cannot: does a partner-proximity effect survive
adjusting for the two things this chamber entangles with proximity?

It fits, per group,

```
growth = b0[chamber] + b_partner·partner_fraction_<R>um + b_own·own_fraction_<R>um + b_depth·depth_um
```

over **every** window of the whole chamber, at each `distances_microns` distance: distance is a
covariate here, not a selection. The densities come from the `proximity` table (a table without one
is named in the run log and not fitted). A `Growth_rates_analysis/density_adjusted/` or
`whole_chamber/density_adjusted/` copy left by an older FriendChip version is removed on the next
run.

It is a **joint** regression (residualising one side only is biased — Frisch–Waugh–Lovell).
`b_partner`/`b_own` are per **`_DENSITY_SCALE` density unit** and `b_depth` per **`_DEPTH_SCALE` µm**: the chamber is packed
from the start (~0.87 occupancy), so a per-unit slope quotes a number from outside the observed
range.

**Each chamber has its own intercept, and the interval is clustered by track.** The rows are
overlapping sliding windows, ~20 to a track and thousands of tracks to a chamber, so they are not
independent. On one experiment an iid standard error was 1.2–4.7× too small against clustering by
track and up to 20× against clustering by chamber. On planted windows (built the way
`growth_analysis` builds them, correlation tuned to that experiment) an iid 95% interval held the
planted `b_partner` only 5–62% of the time. So:

- `b0[chamber]` — chamber fixed effects, so `b_partner` is the **within-chamber** association: a
  chamber whose growth and partner density are both high for another reason (its place on the chip,
  its loading) cannot make it. Planted with exactly that confound, a pooled fit held 0.04–0.68;
  this one holds 0.945–0.965.
- The SEs are cluster-robust (CR1) by **track** (the original track: a jump-gate segment is still the
  same cell), the interval `b ± t(n_tracks − 1)·SE`. Planted coverage 0.93–0.97 in every scenario
  scored (chamber-wide frame shocks, AR drift, 1 to 8 chambers, short tracks like those of a
  supplemented split), about 2.5× the iid width. Clustering by chamber instead held 0.91–0.97 at
  3–10× the width.
- One chamber (the public demo) is the same model with one intercept.
- Not covered: a window's rate spans `min_image_number` frames while its partner density is the middle
  frame's (an errors-in-variables attenuation, ~5% planted where partner wanders within a window);
  mother and daughter tracks count as separate clusters.

`depth_um` is the distance from the **true chamber opening**, the same helper and number as
*Analysis-Chamber-Depth* (the crop's offset `chamber_depth_microns − crop_height_um` added back).
So `intercept` (the average chamber's b0: mean growth minus the slopes times the mean covariates)
is the growth predicted **at the mouth**, outside the imaged crop (typically by 11–13 µm), at zero
partner and own density: an extrapolation, not an observation. Read the slopes.

**All three terms are results, not only adjustments.** `partner` is the amount of the other strain
nearby, `own` the amount of the cell's own strain, `depth` its distance from the chamber opening. Read
each slope; do not describe this as merely "controlling for" density and depth, which invites
dropping terms whose values are results in their own right.

| Column | Meaning |
|---|---|
| `split`, `channel`, `level`, `distance_um` | the group. **`split` is part of the key** — see below. `level` is the display label: `Cm 12` on a `Cm` axis, the bare level on any other (`37` on a temperature, a medium's name), since `axis_factor` names the factor; rows run in numeric level order when the levels are numbers (4 before 20), text levels after them in lexical order, and the figure's ticks follow. `channel` is the channel, or `<channel>-<CellType>` (`GFP-Prototroph`, `GFP-Auxotroph`) where the sample sheet gives one channel two cell types on this plate, so the two are fitted apart; the figure's file name carries the same label |
| `axis_factor` | the factor `level` is a level **of** (`Cm`, `Medium`, `Antibiotic_uM`, …) — the same pair `friendchip aggregate` writes |
| `level_applies` | `1`/`0`/**blank**. Blank means *unknown* (or, on an experiment with no grouping factor, *no treatment to place*), not *no* — see below |
| `n_rows`, `n` | rows in the group; rows the fit actually used (non-finite dropped) |
| `b_partner`, `b_partner_se`, `ci95_lo`, `ci95_hi` | the adjusted partner effect, within chambers; SE clustered by track, CI `± t(n_tracks − 1)·SE` |
| `b_own`, `b_depth` (+ `_se`) | the slopes on own density and on depth |
| `r_squared`, `intercept` | the **within-chamber** R² (variance around each chamber's mean that partner, own and depth explain) and the average chamber's baseline |
| `n_positions`, `n_tracks`, `se_method` | chambers (fixed effects) and tracks (clusters) in the fit, and how the SE was taken: `chamber_fixed_effects_cr1_track` as above; `chamber_fixed_effects_iid` when the group's rows come from a single track (no clustering is possible, so the SEs are iid, the interval `± 1.96·SE` and too narrow, and `n_tracks` is 0); blank when no SE could be computed (an unfitted group, or a design whose cross-product cannot be inverted) |
| `vif`, `vif_unreliable` | variance inflation on the partner term, within chambers |
| `partner_significant` | the 95% CI excludes zero (descriptive, not inference) |

**Why this table is not split-partitioned.** Every other analysis writes
`<analysis>/<split>/<name>_<split>.ext`; this one does not, and that is deliberate. A reader
compares one channel's partner effect across the splits (a supplemented, a starved and a drug
split, say), so putting the numbers a reader must compare into one file per split defeats the
table. `split` is a column instead.

**`level_applies` and why blank ≠ 0.** Splits are sequential media switches, so a level label means
nothing in a split that never received the treatment; there it is position-to-position variation,
which makes it a useful *noise floor* rather than a dose. Set
**`analysis.factors.dose_splits`** (webapp → Pipeline Settings → *Dose applied in splits*) to the
split names that actually got the treatment. Leave it unset and the column is **blank — unknown**,
never `0`: a table claiming "does not apply" when it cannot tell is the same lie as one claiming it
does. It is **not inferred from the split name**, because a split name need not carry the factor's
name (for example, axis `Antibiotic_uM` with treated split `starvedDrug`: name-matching finds
nothing and would mark every row "does not apply"). On an experiment with no grouping factor
(`axis_factor` = `Pooled`) the column is blank even with `dose_splits` declared: the one level
`all` is not a treatment, so there is nothing for a split to apply.

**`vif` before you quote a `b_partner`.** In a packed chamber `partner ≈ total − own`, so the two
predictors can be nearly redundant. Below ~5 the split is trustworthy; at or above
`_VIF_UNRELIABLE` (`vif_unreliable` = 1) only the **sign**, and how it moves across splits, should be quoted. Measured on one experiment: ~4 in the drug split
against ~13 in the supplemented one.

A group that cannot be fitted — too few rows, a predictor that does not vary, exact collinearity —
is a row, not a missing row and not a stage failure. Its estimates, SEs, interval, `r_squared`,
`intercept` and `vif` are NaN, but not every column: `partner_significant` is 0, `n_tracks` is 0,
`se_method` is blank, `vif_unreliable` is 1 and `n` is the finite rows it had. So
`partner_significant == 0` counts it among the groups whose interval includes zero, and `vif_unreliable == 1` among
the collinear ones; keep the rows with a finite `b_partner` to read fitted groups only.

**The fit uses only this run's inputs.** The densities are the `proximity` table's, whose own
record names the distances, pixel size and density definition they were measured under; a run with
no usable group removes any earlier `partner_effect*` table and figure rather than leaving it
standing as this run's answer.

#### `partner_effect_<Channel>_<R>um_whole_chamber.png`

β_partner with its 95% CI, one panel per split, one figure per channel and distance. A point plot, not a line: the grouping axis may be
**categorical**, and joining levels would assert an order the data does not have.

**The panels are autoscaled independently, and a figure with more than one split panel says so**
(a one-panel figure has nothing to compare and carries no such line). Sharing one axis would collapse
a treated split's trend to a dot (on one experiment, the supplemented split spans −0.14 while the
drug split spans +0.007).
Compare **sign and trend** across panels; do not compare heights.

### Refitting or reusing the window fits

The window fits are written into each channel's `lineage/track_output_strack_updated.csv`, which
every later stage reads. Beside it, `lineage/_growth_fit_job.json` records what the table was
fitted with: the window (`min_image_number`), `rsquared_threshold`, the jump gate
(`max_step_growth_rate_per_hour`, `truncate_at_jump`), the pixel size, the nominal interval
(`time_between_images_min`), the position's recorded acquisition times (by content) and, where
the crop runs past a measured wall, the chamber's bounds (*Rows outside the chamber* below),
together with fingerprints of the raw `track_output_strack.csv` and of the fitted table itself. A
third file, `track_output_strack_updated_jump_gate.json`, records the jump gate's policy, value and
cost ([[Analysis Growth Rate Metric]] → *The jump gate*), and under `outside_chamber` what was left
outside the chamber.

`growth_analysis.calculate_growth` (webapp: *Recalculate growth rates*; default `true`) refits
every table on every run. Set to `false`, it only saves time: a run reuses a table **only when its
record matches** the current settings, the raw table has not changed since (a re-run of `lineage`)
and the fitted table is the one the record describes. Anything else is refitted, and so is a table
with no record at all, which includes every table written before the record existed: the first run
with the switch off after upgrading refits once. `--force` refits everything. The stage report's
`window_fits` says how many tables were reused and why each refitted one was.

Both switches, `calculate_growth` and `truncate_at_jump`, take `true` or `false`, unquoted. A
quoted `"false"`, a `0` or a `1` is refused by the run (rc=1), by `verify` and by `plan`, each
naming the key; a hand-edited `"false"` used to be read as on. A key left out, or `null`, takes
its default.

`friendchip plan` counts these reuses before a run ([[Command validate plan verify]]). On an
experiment with no `Tiff/_frame_times.json` (exported before the record existed), the acquisition
times it needs to compare come from opening every raw `.lif` / `.nd2`, so the count is left out,
with a note saying so, unless you pass `--count-all`. The same holds while
`shared_disturbances.json` is absent or not current: the frames it names are part of what a fit is
compared on, and finding them reads every position's lineage table. The run itself writes both
records, after which the count needs no flag.

An experiment analysed before the windows were labelled refits every table once, also with
`calculate_growth: false`, to write the labels. The rates come out the same, but the tables are new
files, so the stages that read them run again once too.

#### Rows outside the chamber

You may draw a crop with a margin past the chamber's walls, so the cells against a wall are not
lost at the crop's edge ([[Guide Draw Crop and Stabilisation Rectangles]]). That margin holds no
cells, but segmentation finds objects in it: strips of wall texture, the bright halo under the last
row of cells, fragments in the dark band past the wall. Without a rule, each would be tracked and
counted as a cell.

The window fit leaves out every row whose centre lies past a measured wall. The walls are the ones
the depth stages and the partner densities already use, measured from the images
([[Analysis Chamber Depth]] → *Anchoring to the back wall*); a real run measures any position
whose walls have no current record. The test is the one the density disks use: the centroid,
rounded to its pixel, lies outside the chamber's pixels. In practice:

- **The written table never has the row.** Every stage that reads
  `track_output_strack_updated.csv` (growth rates, cells per frame, densities, depth, division and
  lineage analyses, the movies' colours) sees only cells of the chamber. The lineage stage's own
  table and the label stacks are not changed. The searches that read the lineage stage's table
  themselves, for shared disturbances and medium switches ([[Analysis Data Quality]] → *Medium
  switches and steady state*), leave the same rows out.
- **A track is broken where a row was left out**, as at a jump: the frames before and after are
  separate segments (`segment_index`), so no window spans the gap. A step across it is not counted
  as a step of the jump gate. Stages that read only the first segment of each track (the jump gate
  section of [[Analysis Growth Rate Metric]]) lose what follows the gap.
- **Links to a track left with no row are blanked**: a track whose mother was all outside is a
  founder, and a division whose daughters were all outside is no division.
- **A cell straddling the wall line keeps its row** while its centre is inside. The thin slivers
  that straddle it with their centre just inside are kept too: moving the line inward would drop
  real cells pressed against the wall.
- **With no margin past a wall, nothing changes.** Segmentation already removes every object
  within `BOUNDARY_THICKNESS_PX` px of the crop's edge ([[Segmentation and Identity]]), so a margin
  that thin holds no object to leave out, and a position with no measured margin keeps every row
  and its existing fit.

![Two chambers whose crops run past a wall. Left: the whole crop, the measured wall dashed. Middle:
without the rule, objects centred past the wall (yellow) are counted as cells. Right: with it, the
same objects are left out (grey) and the margin is shaded.](images/wall-margin-rule.png)

The gate record's `outside_chamber` holds the chamber's `bounds` (first row, row past the last,
first column, column past the last, in the crop's pixels), the `frame_shape`, `rows_left_out`,
`tracks_left_out_whole`, `tracks_broken_at_wall`, `founders_made` and `divisions_undone`; it is
blank where no margin was measured. A table whose centroids fall outside the crop itself (a crop
drawn again after tracking) keeps every row, with `applied` false and the `reason`. The stage
report's `outside_chamber` names, per position, the bounds and the rows each table left out, and
under `walls_not_recorded` the positions whose walls could not be measured, which keep every row
for want of a measurement.

A margin past a wall is your choice, and results from crops with and without one stay comparable:
the rule only removes what is not in the chamber. Whether the cells against a wall matter enough to
crop again and rerun is a question about your biology, not about the numbers.

#### `track_output_strack_updated.csv`

Every column of lineage's `track_output_strack.csv`, with the rows the jump gate kept and none
centred outside the chamber (above), sorted by
`trackID` then `frame`, plus:

| Column | Meaning |
|---|---|
| `source_trackID`, `segment_index` | where the jump gate split a track: the original track and the segment's number ([[Analysis Growth Rate Metric]] → *`source_trackID` and `segment_index`*) |
| `growth_rate_sliding_window` | one window's rate (h⁻¹): the OLS slope of ln(area) on time over `min_image_number` consecutive rows of a track, written on the window's **middle row** (the later of the two middle rows for an even window) and **rounded to `WINDOW_RATE_DECIMALS` decimals (0.01 h⁻¹)**, as the reference implementation does. Blank on a row that is no window's middle, and for a window below `rsquared_threshold` |
| `rmse`, `r_squared` | that window's fit quality, on the same row: the residual root-mean-square in ln(area) (not rounded; NaN for a 2-frame window) and the R² (rounded to `R_SQUARED_DECIMALS` decimals; 0 when the area does not change) |
| `growth_rate_perHour` | on every row of a track whose median window rate is ≥ 0: that median (h⁻¹), taken over the track's unrounded window rates and then rounded like them; blank on other tracks |
| `growth_rate_perHour_neg` | the same for a track whose median is negative; the column exists only when some track's is |
| `shared_disturbance_frames` | the shared disturbances the window on this row holds, `40` or `40;41` (*Windows that hold a shared disturbance* above). Blank on a window that holds none and on a row with no window; `not assessed` on every window when nobody could look. A label only: no other column depends on it |

The fit columns (all but the first row above) are absent when no window could be fitted (no track of the table reaches
`min_image_number` rows, say). The growth rates in `growth_data.csv` are built from the stored
`growth_rate_sliding_window` values, so they carry its rounding.

#### Under `--test`

A `--test` run writes only under `Growth_rates_analysis/Verifications/`, which it empties first
([[CLI Common Flags]]). The window fit writes beside its input, so the run first copies each lineage
directory's `.csv` and `.json` files into a scratch tree,
`Verifications/Tracking/PosNN/<Channel>/[<split>/]lineage/`, and fits those copies; the real
`lineage/` tables are not touched. Each scratch directory holds `_production_lineage.txt`, the path
of the real lineage directory it came from, so the large `tracking_strack.h5` (an input this stage
reads, never writes) is read in place rather than copied.

### Side effects

- Auto-installs the per-experiment **Marimo notebook** (interactive exploration; see
  [[Command explore]]).
- The grouping axis comes from `Metadata.txt` via `factors.csv` / `factors.json`, written beside
  the output; dose-grouped analyses fail fast if the metadata is only partially present. (The
  legacy `cm_concentrations.csv` is written only for a legacy-schema sheet and is read by nothing
  that has a sample sheet — see [[Experiment Factors]].)

### Constants

The fixed numbers in the formulas under *Background* and in the text are module constants,
checked against the code; the text names them:

| Constant | Value |
|---|---|
| `friendchip.runners.segmentation.BOUNDARY_THICKNESS_PX` | 3 (px; *Rows outside the chamber*) |
| `friendchip.runners._helpers.stats._DENSITY_SCALE` | 0.1 (partner / own fraction) |
| `friendchip.runners._helpers.stats._DEPTH_SCALE` | 10.0 (µm) |
| `friendchip.runners._helpers.stats._VIF_UNRELIABLE` | 10.0 |
| `friendchip.runners._helpers.scope.PRESENCE_SMOOTHING_FRAMES` | 9 (frames) |
| `friendchip.runners._helpers.scope.MIN_CORROBORATED_CELLS` | 3 (cells) |
| `friendchip.runners._helpers.factors.MIN_CELLS_PER_FRAME` | 20 (cells per frame) |
| `friendchip.runners._helpers.factors.SENSITIVITY_MIN_CELLS` | 40 (cells per frame) |
| `friendchip.runners._helpers.scope.BIOMASS_WEIGHTED_GAP_PER_HOUR` | 0.01 h⁻¹ |
| `friendchip.runners.growth_analysis.WINDOW_RATE_DECIMALS` | 2 (decimals: 0.01 h⁻¹) |
| `friendchip.runners.growth_analysis.R_SQUARED_DECIMALS` | 4 (decimals) |
| `friendchip.runners._helpers.timeline.DISTURBANCE_SHARE` | 0.5 (share of the positions) |
| `friendchip.runners._helpers.timeline.DISTURBANCE_MIN_POSITIONS` | 3 (positions) |
