# Analysis: Growth Over Time

> Task-first guide: [[Guide Read the Headline Result]].

**Stage:** `growth_time_analysis` · **Env:** `bioio` · **Output:** `Growth_rates_analysis/<scope>/time_analysis/`

Where [[Analysis Growth Analysis]] gives one growth number per cell/condition, this analysis shows how
growth rate **evolves over the course of the timelapse** — a time series rather than a single value.

## What you do with it

Ask *how does each strain's growth rate change through the timelapse, and inside each split?* Run
the stage after `growth_analysis`, whose scope record and table it reads:

```bash
pixi run -e bioio friendchip growth_time_analysis --config <exp>/friendchip_config.json
```

Then open the pooled curves of the whole chamber, one split at a time, under
`Growth_rates_analysis/whole_chamber/time_analysis/<split>/`:
`pooled_all_windows_whole_chamber_<split>.png` (the signed rate) beside
`pooled_positive_only_whole_chamber_<split>.png`, and the per-level curves when the experiment is
grouped by a factor.

## Reading the figures

Every figure has the frame number on its x axis and the growth rate (h⁻¹) on its y axis; a pooled
figure draws one line per channel. Each split is its own folder and its own figures; never read two
splits as one curve.

| Figure | What it shows | How to read it |
|---|---|---|
| `pooled_<metric>_<scope>[_<split>].png` | Every channel's trajectory, the mean of the per-position means on each frame | The band is **± 1 SD across positions**, and its legend gives the number of positions; it mixes every level of the grouping factor |
| `pooled_<axis>_<level>_<metric>_<scope>[_<split>].png` | The same, for the positions of one level | Compare levels frame by frame for a dose effect; a level with one position has no band, and a sparse, coupled or declared-excluded chamber is not in it (*What it computes* below) |
| `PosNN_<channel>_<metric>_<scope>[_<split>].png` | One position's trajectory | The band is **± 1 SD of that frame's windows**, the spread of single cells, not of positions |
| `…_cell_number_whole_chamber[_<split>].png` | The rate the number of cells grows at, frame by frame (whole chamber only) | The whole channel's biomass rate is drawn **dashed** in the same colour: solid above dashed, the cells divide faster than they grow; solid below dashed, they elongate |

`<metric>` is `positive_only` (growing cells' rate) or `all_windows` (the net rate, shrinking
windows included, which shows a population dipping below zero). Neither band is a confidence
interval: positions in one experiment are technical replicates sharing a medium supply.

An orange band across the plot, *Shared disturbance* in the legend, marks a frame where at least
half of the positions jumped at once in cell size or background ([[Analysis Growth Analysis]] →
*Windows that hold a shared disturbance*). The band sits on the disturbed frame of the frame axis,
and the note under the figure gives the share of positions that defines it. No band means
that no such frame was recorded for the split, not that each chamber was still.

## How to interpret

- **Acclimation / lag phase** — a rising trajectory early in the timelapse indicates cells ramping up
  after loading into the chip.
- **Drug onset** — if a treatment kicks in partway, you'll see the growth rate of the sensitive strain
  bend downward at that time, while a resistant strain stays flat.
- **Interface vs whole chamber** — compares cells near the partner with the whole population *over
  time*, the temporal companion to the spatial [[Analysis Radius Correlation]]. A gap between the
  two curves that opens or closes during a split shows when being near the partner goes with a
  different growth rate. Read it beside the same gap in a split whose medium already supplies
  everything both strains need.
- **A bend at a shaded frame** — a point is the mean of windows centred on it, so the points within
  about half a window of the band can hold the jump in cell size itself. A spike or dip there can be
  the jump and not growth, or growth that stopped at once in every chamber: the band does not say
  which. Look at the frames, and compare `growth_rate_all_windows` with
  `growth_rate_all_windows_without_shared_disturbance` in `growth_data.csv` for its weight in the
  split's mean.
- **Steady state** — a flat middle section means growth has stabilised; that's the regime the
  single-value summaries best represent.

> Use this when a single mean growth rate hides important dynamics — e.g. you suspect the effect is
> transient, or that it appears only once the partner population is established.

### Reading a split that follows a medium switch

Each split after the first begins with cells adapting to a new medium, so its **mean can average
two physiological states**. Whether that matters is measurable, not assumable, and it can differ
from split to split within one experiment. Read the trajectory's shape first:

| shape of the split's trajectory | is the split mean a growth rate? |
|---|---|
| flat from the first frame (always the first split, `baseline`, which no switch precedes) | **yes**: there is no transient to average in |
| a fall, then re-adaptation, then a settled rate (for example after a nutrient is withdrawn, `starved`) | **no**: see below |
| flat from the first frame after a switch | **yes**, once the trajectory shows it flat |

A split whose rate falls after the switch, recovers to a second peak and only then settles has a
mean that averages all three phases, i.e. a number no cell ever grew at, and a channel need not
re-adapt at all. **Report that split as a trajectory** (this stage's `pooled_*_<split>.png` shows
the whole shape) or, if you need one value, take the post-transient steady state and state the
cut. Do not compare it to a flat split's mean.

Two things stop this being guesswork:

- **It is not the window-count ramp.** A growth window needs `min_image_number` frames of track
  history, so the contributing-window count always ramps up at a split start. A trajectory that
  keeps moving after that count has plateaued is a real transient, not the ramp.
  `scripts/measure_split_settling.py` reports `ramp_end_h` and an `outlives_ramp` flag so the
  check is mechanical, not visual.
- **Re-measure per experiment.** Run
  `python scripts/measure_split_settling.py <experiment> --out <dir>` (read-only, ~10 s, writes
  nothing into the experiment). How long a transient lasts belongs to that experiment and that
  split, not to a constant.

There is deliberately **no config knob** to drop the first N frames of a split. The right N
differs between splits of one experiment (none for a flat split, hours for one that re-adapts,
possibly longer than a short split lasts), so one fixed value would be wrong for most splits, which
is worse than none. And a re-adaptation with a second peak is not a relaxation towards a steady
rate, so no fixed N describes it.

## Next step

For one number per split, read [[Analysis Growth Analysis]] and test the levels with
[[Analysis Growth Significance]]; for where in the chamber the rate changes, read
[[Analysis Chamber Depth]] (*Depth over time*).

## Background

### What question it answers

*How does each strain's growth rate change through the timelapse?* The same sliding-window rates
that [[Analysis Growth Analysis]] averages into one number per split are here averaged frame by
frame instead. The result is one curve per position, one pooled over all positions, and one per
level of the grouping factor, for every scope and metric.

### Where the method comes from

| Method | Origin |
|---|---|
| The per-frame mean of the sliding-window rates, drawn over time | inherited from the Image Analysis Applet, on which FriendChip builds |
| The window rates themselves | [[Analysis Growth Rate Metric]] |
| The cell-number rate frame by frame | FriendChip's own: the identity on [[Analysis Growth Rate Metric]] → *The cell-number growth rate*, applied over a short centred stretch of frames |

No statistical test is involved: the stage computes means and spreads.

### Why it is used here

- **A split mean hides what happens inside the split.** An experiment's splits are successive
  media periods, and the first hours after a switch can differ from the rest. A curve shows lag,
  re-adaptation and a slow decline that a single mean averages away.
- **Each split is drawn on its own** and never pooled with another, as everywhere in FriendChip.
- **Each position counts once on every frame.** The pooled curve is the mean of the per-position
  means, so a dense chamber does not outweigh a sparse one, and the band is the spread between
  positions, the replicate unit downstream.
- **Both trajectories are kept.** The signed curve shows a population whose net rate falls below
  zero, which the positive-only curve drops by construction.

### The mathematics

**Notation:** λ = a window's stored rate (h⁻¹, [[Analysis Growth Rate Metric]]), placed on the
window's middle frame f. w = `growth_analysis.min_image_number`. W_f = the windows of one position
× channel × scope on frame f: λ ≥ 0 for the positive-only metric, every λ for the signed one.

```
Track filter        a track is kept when it holds a window on ≥ min_frames frames of the
                    split (default 3; ≤ 1 keeps every track), counted per metric and after
                    the interface selection

One position        mean_growth_rate_f = mean of W_f
                    std_growth_rate_f  = SD of W_f (ddof 1; 0.0 when W_f holds one window)
                    se_growth_rate_f   = std_growth_rate_f / √count,   count = |W_f|

Pooled curve        P_f = the positions with a value on frame f
                    curve_f = mean over p ∈ P_f of mean_growth_rate_{p,f}
                    band_f  = curve_f ± SD over p ∈ P_f (ddof 1)

Cell-number rate    h = max(1, ⌊w/2⌋);  S_f = frames f − h … f + h, every one holding cells
(whole chamber)     ρ_f = Σ wλ / Σ w over the windows on frame f,  w = the cell's area
                    σ̂_f = OLS slope of ln(total area / cells) against hours over S_f
                    cell-number rate_f = ρ_f − σ̂_f
                    no value where S_f is incomplete or no window on f has a positive area
```

- The per-position figure draws mean_growth_rate_f ± std_growth_rate_f: a spread of single
  windows, not of positions.
- The hours of σ̂_f are the recorded acquisition times when the position's export has them for
  every frame, else frame × the nominal interval; the x axis stays the frame number.

### What it cannot tell you

- **The band is a spread, not a confidence interval.** Positions in one experiment are technical
  replicates sharing a medium supply.
- **The start of every split ramps.** A window needs `min_image_number` rows of a track, so the number of windows
  per frame rises over the first frames of a split whatever the cells do (*Reading a split that
  follows a medium switch* above).
- **The number of positions and windows behind a frame varies.** Near a split's end, or after a
  strain washes out, a curve can rest on few cells: check `count` in the frame table.
- **The all-positions curve mixes levels.** Read the per-level curves for a dose effect.
- **An interface curve follows a partner-rich subset**, not a distance effect
  ([[Analysis Growth Analysis]] → *Scopes: whole chamber and the interface*).

## Reference

### Scopes: whole chamber and interface

The curves are written once per scope `growth_analysis` wrote
(its `growth_scopes.json`): `whole_chamber/time_analysis/` over every cell, and
`<scope>/time_analysis/` for each interface scope — `interface_<R>um` (the auxotroph within R µm of the prototroph, the prototroph over the whole chamber; the default) and `interface_both_<R>um` (both strains within R µm of the partner) — the same selection, from the same `proximity` table and
the channel `growth_scopes.json` names as the prototroph, as `growth_analysis`'s interface scopes. Every file
carries its scope token (`pooled_positive_only_interface_5um_starved.png`). An interface figure's
title names the distance, and the note under it names the cells it shows: for `interface_<R>um`,
the cells within R µm of the partner and the channel kept over the whole chamber, by its legend
label; for `interface_both_<R>um`, the cells within R µm of the partner. The cell-number rate needs
a closed population, so only the whole chamber has it.

A monoculture, or a run without the `proximity` table, gets the whole chamber only, and the log says why.
A position `growth_scopes.json` does not know (selected after the last `growth_analysis`) is left out
of `interface_<R>um` and named in the stage message; run `growth_analysis` again to bring it in.

### What it computes

For each strain and each **scope** (see below), it bins the per-window
growth rates by frame/time and produces a growth-rate-vs-time trajectory, averaged across positions.

**What the shaded bands are.** On every pooled figure (all positions, and each level)
the band is **± 1 SD across positions**: the spread of the per-position means on that frame, one
definition for every metric. The legend names it and gives the number of positions
(`± SD across positions (n = 5)`). A level with one position has no band. On a per-position
figure the band is **± 1 SD of that frame's windows** (the spread of single cells), and its legend
says so. Neither is a confidence interval. Positions are media-coupled technical replicates, so one
experiment's statistics are descriptive.

**Both growth metrics, side by side.** Like the significance stages, it emits *two* trajectories,
metric-tokened so they coexist: the **positive-only** curve (`…_positive_only_…`, "growing cells'
rate over time") and the **signed** curve (`…_all_windows_…`, "net rate incl. death",
which keeps the shrinking/negative windows). The signed curve is the one that reveals lag and
dying dynamics — a population dipping below zero — that the positive-only curve drops by
construction. See [[Analysis Growth Rate Metric]].

**The cell-number rate over time** (`…_cell_number_whole_chamber[_<split>]`). This is a third
trajectory. On each frame it is the whole channel's biomass-weighted rate minus the slope of
ln(mean cell area) over the 2·⌊w/2⌋ + 1 frames centred on it (w = `min_image_number`, so the
window's own length when w is odd; at least 3). That is d ln N/dt, the rate the
number of cells grows at, measured without division calls ([[Analysis Growth Rate Metric]] →
*The cell-number growth rate*). The size slope runs on the recorded acquisition times where the
export has them; the x axis stays the frame number.

- The whole-channel biomass rate is drawn **dashed** in the same colour. Solid above dashed means
  the cells divide faster than they grow; solid below dashed means they elongate.
- It is a population value, so it is written for the **whole chamber** only.
- Its frame table has one value per position and frame. `std_growth_rate` is therefore NaN. The
  pooled band is the spread across positions, as for every metric. The table also carries `biomass_rate` and
  `mean_cell_area_um2`.
- A frame whose centred stretch is incomplete is left out: the split's ends, and any frame near one
  that holds no cells. So is a frame with no window of positive area on it.

**Per-level dose curves.** Alongside the dose-pooled combined trajectory, it emits one combined
curve **per level of the bound grouping factor** (`..._{axis}_{level}...`) when the factor
resolves, so a
dose-dependent temporal effect the pooled curve hides — e.g. the sensitive strain lagging more
at the highest dose — is visible. Per-level curves need *every* analysed position to have a
level. If the sample sheet names a level for only some of them, the stage stops with rc=1, names
the positions without one and writes nothing ([[Experiment Factors]] → *Partial coverage*). If it
names none, there is no factor to group by and only the pooled curve is written.

**A chamber too sparse to be a replicate is left out of the per-level curves.** A
position × channel whose `cells_per_frame_median` in the whole chamber's `growth_data.csv` (that
split's row) is below `growth_analysis.min_cells_per_frame` (default 20, `0` = off) is not drawn
into its level's curve, and is named in the log, the stage message and
`details.sparse_excluded` (`{split: [...]}`). Its own `Pos…` curve, the `all_positions_*.csv`
tables and the all-positions `pooled_*` curve (which mixes levels) keep it. The reason: a level's
curve averages its positions, so a chamber holding a handful of cells per frame weighs as much as a
full one, and its noisy few windows can move the level's curve on their own. With no `growth_data.csv` the
gate cannot run, and `details.sparse_gate_notes` says so; it never passes silently. A test run
reads the production table too: its inputs are the production lineage tables. A level whose only
positions are sparse has no line for that channel.

A pair with either strain below the threshold in a declared dose split is not drawn in the per-level curves for either strain; its own `Pos…` curves and the tables stay. Named in `details.coupled_excluded` ([[Analysis Growth Analysis]] → *A pair leaves together*).

A position you **declared excluded** (`growth_analysis.excluded_positions`, with its reason) leaves the same per-level curves, both strains; its own curves, the tables and the all-positions curve keep it. Named with its reason in `details.declared_excluded`, and on each per-level figure's foot caption (with the reason where the line has room) ([[Analysis Growth Analysis]] → *A position you exclude*).

### Configurable behaviour

| Config key | Effect |
|---|---|
| `min_frames` | keep a track only if it holds a growth window on at least this many frames (default 3; 1 or less keeps every track); the frames need not be consecutive. The count is made separately for each curve, positive-only counting only its non-negative windows and the signed curve all of them, and after the interface selection, so the two curves, and each scope, can keep different tracks. The cell-number rate does not use it |
| `selected_splits` | restrict to specific time splits. In the config file a JSON list (`["starved", "starvedDrug"]`); `null` or `[]` = every split. Any other value, a comma-separated string included, also means every split, and the run's log names the key and the value once (a warning). The webapp's **Save Raw JSON** refuses such a value and names the key. The comma-separated form is for the webapp's *Restrict to splits* field only. This stage's own list, `growth_time_analysis.selected_splits`: `growth_analysis.selected_splits` does not narrow it |

There is no per-stage frame range (`growth_time_analysis.frame_range` is not read): the window is
each split's own range from `splits.split_ranges` (every frame on an unsplit experiment), and under
`--test` at most each split's first frame and the `growth_time_analysis.TEST_MAX_FRAMES` frames
after it:

| Constant | Value |
|---|---|
| `friendchip.runners.growth_time_analysis.TEST_MAX_FRAMES` | 60 (frames a `--test` run reads after each split's first, so at most 61 in all) |

The interface scopes read `growth_radius_analysis.distances_microns` and
`growth_radius_analysis.interface_threshold` through the same resolvers `growth_analysis` uses.

### Monoculture experiments

A single-strain (monoculture) experiment is supported: the stage analyses the experiment's own
strain channels, whichever are present (`Phase` on a label-free experiment;
[[Analysis Growth Analysis]] → *Which channels a growth analysis reads*), and only a position with
*none* of them is skipped. An interface needs both strains, so a
monoculture has the whole chamber only.

> A monoculture analysed by an older FriendChip version may have no growth-over-time output at
> all (that version reported only "No valid results"); re-run this stage to get it.

If a channel folder exists but its track table holds **no tracked cells** (a lost or dead partner,
as opposed to an omitted channel), that position has no interface curves and a warning names it;
its whole-chamber curves are written as usual.

### Where the output lives

> **Naming.** Outputs are `<descriptor>_<metric-token>_<scope>[_<split>].ext` — the
> metric qualifier (`positive_only` / `all_windows` / `cell_number`) follows the descriptor, then
> the scope, then the split (absent on an unsplit experiment). Files written by an older
> FriendChip version may use the metric-first spelling; readers accept both.

`Growth_rates_analysis/<scope>/time_analysis/` on an unsplit experiment,
`Growth_rates_analysis/<scope>/time_analysis/<split>/` when the experiment has splits (a test run
writes `Growth_rates_analysis/Verifications/<scope>/time_analysis/[<split>/]`). The filenames
carry the split token and so does the directory, so one split's curves can be read, zipped or
shared as a unit.

Each name ends `_<metric>_<scope>[_<split>]`, with `<metric>` one of `positive_only`, `all_windows` and
(whole chamber only) `cell_number`:

| File | What it holds |
|---|---|
| `all_positions_<channel>_<metric>_<scope>[_<split>].csv` | The frame table: one row per (position, frame) with the mean, SD, count and SE of that frame's windows (cell number: also `biomass_rate` and `mean_cell_area_um2`) |
| `pooled_<metric>_<scope>[_<split>].png` | Every channel's trajectory averaged over all positions, ± 1 SD across positions |
| `pooled_<axis>_<level>_<metric>_<scope>[_<split>].png` | The same, for the positions of one level (*Per-level dose curves*) |
| `PosNN_<channel>_<metric>_<scope>[_<split>].png` | One position's trajectory, ± 1 SD of that frame's windows |

On a plate that mixes orientations, a channel carrying two cell types gets one frame table and one
pooled line per cell type, named `<channel>-<CellType>`.

The frame table's columns:

| Column | What it holds |
|---|---|
| `frame` | The frame number |
| `mean_growth_rate` | The mean of that frame's window rates, h⁻¹ (cell number: the cell-number rate on that frame) |
| `std_growth_rate` | The SD of those windows, 0.0 on a frame holding one window; NaN for cell number |
| `count` | Windows on that frame for `positive_only` and `all_windows`; **cells** on that frame for `cell_number` |
| `se_growth_rate` | `std_growth_rate` / √`count`; NaN for cell number |
| `position` | The position number (`2` for `Pos02`) |
| `split_descriptor` | The split token; absent on an unsplit experiment |
| `biomass_rate`, `mean_cell_area_um2` | Cell number only: the whole channel's biomass-weighted rate (the dashed line) and the mean cell area in µm² |

### Which splits a re-run redoes

A split whose outputs are current is kept as it stands, and only the others are measured and drawn
again. The log says which, and why (`Skipping growth rate over time, split 'starved' — complete`,
`Running growth rate over time, split 'starveddrug' — inputs changed`), the stage's message counts
them (`1 of 2 split(s) unchanged since the last run, outputs kept`), and `details.splits_reused`
names them. The rest of the report covers a kept split too: the positions with data and those the
gates left out are named as in the run that drew it.

Each split's directory holds a record, `_job.json`, of what its files were made from. The split is
redone when any of this differs, in any scope, or when a file the record lists is gone:

| What | When it changes |
|---|---|
| The split's own tables | a position's `_updated.csv` was rewritten with other contents, or its tracking output appeared or went; for an interface scope also its proximity table and lineage's own table |
| The positions | another `positions.selected`, or a position with new tracking output |
| The levels | a position moved to another level, or the curves are grouped by another column of the sample sheet |
| What the gates left out | `growth_analysis.min_cells_per_frame`, `growth_analysis.excluded_positions` or its reasons, `analysis.factors.dose_splits`, or a chamber of **this** split that crossed the cell count |
| The scopes | a new interface distance, its `interface_threshold`, or the strain it keeps over the whole chamber |
| The clock | the recorded frame times, or `growth_analysis.time_between_images_min` |
| The other settings | `min_frames`, `growth_analysis.min_image_number`, the pixel size, the channels |
| The figures' look | a strain's colour or name, a chamber's shown name |

A change to another split's rows in the sample-wide tables does not redo this one. A split is also
redone when a scope has no curves in it (there is no record to trust), when a position failed in it
last time, and once after an upgrade from a FriendChip version that recorded less. `--test` and
`--force` redo every split. Use `--force` after changing the code that writes these files.

### What `verify` actually proves

`verify` checks **each selected split's own directory**, not a glob over everything under
`time_analysis/`. For a split that produced a combined table it requires that table (carrying the
`position` and `frame` columns the scope check reads) **and** the pooled curve, and it compares
that split's record (`_job.json`) with the same question a re-run asks (*Which splits a re-run
redoes*, above), so it calls stale exactly the splits whose record no longer matches, those recorded by
an older FriendChip version included, until the stage has run once. It checks every scope `growth_analysis` wrote. A run-level `_growth_time_run.json` names which requested splits
produced output, so a **deleted** split directory is told apart from one that legitimately had no
data.

An experiment analysed by an older FriendChip version, before those records existed, has none, keeps the previous behaviour, and
does not start reporting stale.
