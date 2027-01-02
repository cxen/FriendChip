# Analysis: Growth Over Time

> Task-first guide: [[Guide Read the Headline Result]].

**Stage:** `growth_time_analysis` · **Env:** `bioio` · **Output:** `Growth_rates_analysis/<scope>/time_analysis/`

[[Analysis Growth Analysis]] gives one growth rate per position, strain and split. This analysis shows how the
growth rate **changes over the timelapse**, frame by frame.

## What you do with it

Ask *how does each strain's growth rate change inside each split?* Run the stage after `growth_analysis`, whose scope
record and table it reads:

```bash
pixi run -e bioio friendchip growth_time_analysis --config <exp>/friendchip_config.json
```

Then open the pooled curves of the whole chamber, one split at a time, in
`Growth_rates_analysis/whole_chamber/time_analysis/<split>/`:

1. `pooled_all_windows_whole_chamber_<split>.png`, the signed rate;
2. `pooled_positive_only_whole_chamber_<split>.png`, the growing cells' rate;
3. the per-level curves, when the experiment is grouped by a factor.

## Reading the figures

Every figure has the frame number on its x axis and the growth rate (h⁻¹) on its y axis. A pooled figure draws one line
per channel. Each split has its own folder and its own figures. Never read two splits as one curve.

![Growth rate against frame for the two strains of the demo, two curves at about 0.25 and 0.10 per hour](images/growth-over-time-pooled.png)

*`pooled_all_windows_whole_chamber.png` of the demo experiment in `examples/`: 27 frames, no splits. Type A grows faster
throughout, and neither strain changes its rate for good. The demo has one position, so no band is drawn.*

| Figure | What it shows | How to read it |
|---|---|---|
| `pooled_<metric>_<scope>[_<split>].png` | On each frame, the mean of the per-position means, over all positions | The band is **± 1 SD across positions**. The curve mixes every level of the grouping factor |
| `pooled_<axis>_<level>_<metric>_<scope>[_<split>].png` | The same, for the positions of one level | Compare levels frame by frame for a dose effect. A level with one position has no band. Some chambers are left out (*What leaves the per-level curves* below) |
| `PosNN_<channel>_<metric>_<scope>[_<split>].png` | One position's curve | The band is **± 1 SD of that frame's windows**, the spread of single cells. The cell-number figure has no band |
| `…_cell_number_whole_chamber[_<split>].png` | The rate at which the number of cells grows, whole chamber only | The whole channel's biomass rate is **dashed** in the same colour. Solid above dashed: the cells divide faster than they grow. Solid below dashed: they elongate |

`<metric>` is `positive_only` (the growing cells' rate), `all_windows` (the signed rate, shrinking windows included, which
can fall below zero) or `cell_number`.

**The bands are spreads, not confidence intervals.** The legend names the band and gives the number of positions
(`± SD across positions (n = 5)`). Positions in one experiment are technical replicates that share a medium supply.

**An orange band across the plot**, *Shared disturbance* in the legend, marks a disturbed frame. There, at least half of
the positions jumped at once in cell size or background ([[Analysis Growth Analysis]] → *Windows that hold a shared
disturbance*). The note under the figure gives the share of positions that defines it. No band means that no such frame
was recorded for the split, not that every chamber was still.

## How to interpret

- **Lag.** A curve that rises early in the timelapse shows cells recovering after they were loaded into the chip.
- **Drug onset.** When a treatment starts partway, the rate of a sensitive strain bends downward at that time, while a
  resistant strain stays flat.
- **Interface against whole chamber.** A gap between the two curves that opens or closes during a split shows when being
  near the partner goes with a different growth rate. Read it beside the same gap in a split whose medium supplies
  everything both strains need. [[Analysis Radius Correlation]] is the view in space.
- **A bend at an orange band.** A point is the mean of windows centred on its frame, so points within about half a window
  of the band can hold the jump in cell size. A spike or dip there can be the jump alone, or growth that stopped at once in
  every chamber. The band does not say which. Look at the frames. Compare `growth_rate_all_windows` with
  `growth_rate_all_windows_without_shared_disturbance` in `growth_data.csv` for its weight in the split's mean.
- **Steady state.** A flat stretch means that growth has stabilised. The single-value summaries describe this state best.

Use this analysis when one mean rate may hide a transient effect, or an effect that appears only once the partner
population is established.

### Reading a split that follows a medium switch

Every split after the first begins with cells adapting to a new medium. Its **mean can average two physiological states**.
Splits of one experiment can differ in this. Read the shape of the curve first:

| Shape of the split's curve | Is the split mean a growth rate? |
|---|---|
| flat from the first frame (as in the first split, `baseline`, which follows no switch) | **yes**: there is no transient to average in |
| a fall, then re-adaptation, then a settled rate (for example after a nutrient is withdrawn, `starved`) | **no** |
| flat from the first frame after a switch | **yes**, once the curve shows it flat |

In the second case the mean averages all the phases, and no cell ever grew at that rate. **Report the split as a curve**
(`pooled_*_<split>.png`). If you need one value, take the steady state after the transient and state where you cut. Do not
compare its mean with a flat split's mean. One channel can re-adapt while the other does not.

Two checks:

- **A real transient outlasts the window ramp.** A growth window needs `min_image_number` rows of a track, so the number of
  windows rises at the start of every split whatever the cells do. A curve that keeps moving after that count has levelled
  off is a real transient.
- **Measure the transient in each experiment.** Its length belongs to that experiment and that split.

```bash
python scripts/measure_split_settling.py <experiment> --out <dir>
```

The script takes about 10 s and writes nothing into the experiment. Its `ramp_end_h` says when the ramp ends, and
`outlives_ramp` says whether the curve still moves after it.

There is **no config key** that drops the first frames of a split, because no single number suits every split. To leave a
transient out, start the split later in `splits.split_ranges`.

## Next step

- One number per split: [[Analysis Growth Analysis]]; tests between the levels: [[Analysis Growth Significance]].
- Where in the chamber the rate changes: [[Analysis Chamber Depth]] (*Depth over time*).

## Background

### What question it answers

*How does each strain's growth rate change through the timelapse?* [[Analysis Growth Analysis]] averages the sliding-window
rates into one number per split. This stage averages the same rates frame by frame. The result is one curve per position, one
over all positions, and one per level of the grouping factor, for every scope and metric.

### Where the method comes from

| Method | Origin |
|---|---|
| The per-frame mean of the sliding-window rates, drawn over time | inherited from the Image Analysis Applet, on which FriendChip builds |
| The window rates themselves | [[Analysis Growth Rate Metric]] |
| The cell-number rate frame by frame | FriendChip's own: the identity on [[Analysis Growth Rate Metric]] → *The cell-number growth rate*, applied over a short centred stretch of frames |

No statistical test is involved: the stage computes means and spreads.

### Why it is used here

- **A split mean hides what happens inside the split.** A curve shows lag, re-adaptation and slow decline.
- **Each position counts once on every frame.** The pooled curve is the mean of the per-position means, so a dense chamber
  does not outweigh one with fewer cells. The band is the spread between positions, the replicates of every later statistic.
- **Both rates are kept.** The signed curve shows a population whose net rate falls below zero. The positive-only curve
  leaves those windows out.

### The mathematics

**Notation:** λ = a window's stored rate (h⁻¹, [[Analysis Growth Rate Metric]]), placed on the window's middle frame f.
w = `growth_analysis.min_image_number`. W_f = the windows of one position × channel × scope on frame f: λ ≥ 0 for the
positive-only metric, every λ for the signed one.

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

The hours of σ̂_f are the recorded acquisition times when every frame has one, else frame × the nominal interval. The x axis
stays the frame number.

### What it cannot tell you

- **The start of every split ramps**, whatever the cells do (*Reading a split that follows a medium switch* above).
- **The number of positions and windows behind a frame varies.** Near a split's end, or after a strain washes out, a curve can
  rest on few cells. Check `count` in the frame table.
- **The all-positions curve mixes levels.** Read the per-level curves for a dose effect.
- **An interface curve follows a partner-rich subset**, not a distance effect ([[Analysis Growth Analysis]] → *Scopes: whole
  chamber and the interface*).

## Reference

### Scopes: whole chamber and interface

The curves are written once for every scope in `growth_analysis`'s `growth_scopes.json`, with the same cell selection:

| Folder | Cells |
|---|---|
| `whole_chamber/time_analysis/` | every cell |
| `interface_<R>um/time_analysis/` (the default interface view) | the auxotroph within R µm of the prototroph; the prototroph over the whole chamber |
| `interface_both_<R>um/time_analysis/` | both strains within R µm of the partner |

[[Analysis Growth Analysis]] → *Scopes: whole chamber and the interface* defines them. Every file name carries its scope
(`pooled_positive_only_interface_5um_starved.png`). An interface figure's title gives the distance, and the note under it
names the cells it shows.

| Situation | What you get |
|---|---|
| A monoculture, or a run without the `proximity` table | The whole chamber only, and the log says why |
| A position `growth_scopes.json` does not know (selected after the last `growth_analysis`) | It is left out of `interface_<R>um` and named in the stage message. Run `growth_analysis` again to bring it in |
| A scope whose distance no longer has an `interface_threshold` | The stage fails (rc=1) and names the cure |
| A channel folder whose track table holds **no tracked cells** (a lost or dead partner) | The position has no interface curves and a warning names it. Its whole-chamber curves are written |

### What it computes

**Two growth rates, side by side.** Each file name carries its metric: `positive_only` is the growing cells' rate over time,
`all_windows` the net rate, shrinking cells included. The signed curve shows a population dipping below zero
([[Analysis Growth Rate Metric]]).

**The cell-number rate over time** (`cell_number`) is a third curve, for the whole chamber only, because it needs every cell.
On each frame it is the whole channel's biomass-weighted rate minus the slope of ln(mean cell area) over the
2·⌊w/2⌋ + 1 frames centred on it (at least 3). The result is d ln N/dt, the rate at which the number of cells grows, measured
without counting divisions ([[Analysis Growth Rate Metric]] → *The cell-number growth rate*).

- Its table has one value per position and frame, and `std_growth_rate` is NaN. The band of its pooled figure is the spread
  across positions, as for the other metrics.
- A frame has no value when its centred stretch is incomplete (the split's ends, or a frame near one without cells), or when
  no window on it has a positive area.

**Per-level curves.** One pooled curve is drawn **per level of the grouping factor** (`..._{axis}_{level}...`). They show an
effect over time that the all-positions curve hides, for example a sensitive strain that lags more at the highest dose.

- When the sample sheet names a level for only some of the analysed positions, the stage stops with rc=1, names the positions
  without one and writes nothing ([[Experiment Factors]] → *Partial coverage*).
- When the sheet names none, only the all-positions curve is written.

#### What leaves the per-level curves

These chambers leave the per-level curves only. Their own `PosNN_…` curves, the `all_positions_…` tables and the all-positions
curve keep them.

| Left out | Named in |
|---|---|
| A position × channel whose `cells_per_frame_median`, in the split's row of the whole chamber's `growth_data.csv`, is below `growth_analysis.min_cells_per_frame` (default 20, `0` = off). See [[Analysis Growth Analysis]] → *A chamber too sparse to be a replicate* | The log, the message and `details.sparse_excluded` (`{split: [...]}`) |
| In a declared dose split, both strains of a pair with either strain below the threshold ([[Analysis Growth Analysis]] → *A pair leaves together*) | `details.coupled_excluded` |
| A position you **declared excluded** (`growth_analysis.excluded_positions`, with its reason), both strains ([[Analysis Growth Analysis]] → *A position you exclude*) | `details.declared_excluded` and the foot line of each per-level figure, with the reason where the line has room |

A level whose only positions are sparse has no line for that channel. Without a `growth_data.csv` the sparse gate cannot run,
and `details.sparse_gate_notes` says so. A `--test` run judges by the real table too.

### Configurable behaviour

| Config key | Default | Effect |
|---|---|---|
| `growth_time_analysis.min_frames` | 3 | Keep a track only if it holds a growth window on at least this many frames, consecutive or not. 1 or less keeps every track. The count is made for each metric and scope on its own, so two curves can rest on different tracks. The cell-number rate does not use it |
| `growth_time_analysis.selected_splits` | `null` | Restrict to some splits: a JSON list in the config file (`["starved", "starvedDrug"]`), or comma-separated in the webapp's *Restrict to splits* field. `null` or `[]` = every split |

- **`selected_splits` is this stage's own list**; `growth_analysis.selected_splits` does not narrow it. In the config file any
  value that is not a list, a comma-separated string included, means every split, and the log names the key and the value once.
  The webapp's **Save Raw JSON** refuses such a value.
- **Frames.** The stage has no frame range of its own. Each split uses its range in `splits.split_ranges`, and an unsplit
  experiment uses every frame. Under `--test` each split is cut to its first frame and at most the
  `growth_time_analysis.TEST_MAX_FRAMES` frames after it.
- **Distances.** The interface scopes read `growth_radius_analysis.distances_microns` and
  `growth_radius_analysis.interface_threshold`, as `growth_analysis` does.

| Constant | Value |
|---|---|
| `friendchip.runners.growth_time_analysis.TEST_MAX_FRAMES` | 60 (frames a `--test` run reads after each split's first, so at most 61 in all) |
| `friendchip.runners._helpers.figure_jobs.MIN_FIGURES_FOR_WORKERS` | 64 (figures in a split from which worker processes draw them) |

A split with many figures is drawn in worker processes, as many as the cores and the memory allow; a split with
fewer is drawn by the stage's own process. The files are the same either way.

### Monoculture experiments

A monoculture is supported. The stage reads whichever strain channels are present (`Phase` on a label-free experiment;
[[Analysis Growth Analysis]] → *Which channels a growth analysis reads*) and skips only a position with *none* of them.

### Where the output lives

The files are in `Growth_rates_analysis/<scope>/time_analysis/<split>/`, or directly in
`Growth_rates_analysis/<scope>/time_analysis/` on an unsplit experiment. A `--test` run writes to
`Growth_rates_analysis/Verifications/<scope>/time_analysis/[<split>/]`.

| File | What it holds |
|---|---|
| `all_positions_<channel>_<metric>_<scope>[_<split>].csv` | The frame table: one row per position and frame (columns below) |
| `pooled_<metric>_<scope>[_<split>].png` | Every channel's curve over all positions |
| `pooled_<axis>_<level>_<metric>_<scope>[_<split>].png` | The same, for the positions of one level |
| `PosNN_<channel>_<metric>_<scope>[_<split>].png` | One position's curve |
| `_job.json` | What the split's files were made from (below) |
| `_growth_time_run.json` | Which requested splits gave output. One per scope, directly in `time_analysis/` |

On a plate that mixes orientations, a channel carrying two cell types gets one frame table and one pooled line per cell type,
named `<channel>-<CellType>`.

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

A re-run keeps a split whose outputs are current, and measures and draws only the others. The log gives the reason
(`Skipping growth rate over time, split 'starved' — complete`,
`Running growth rate over time, split 'starveddrug' — inputs changed`). The message counts them
(`1 of 2 split(s) unchanged since the last run, outputs kept`), and `details.splits_reused` names them. The report still names
a kept split's positions with data and those the gates left out.

Each split's `_job.json` records what its files were made from. The split is redone when any of this differs, in any scope, or
when a file the record lists is gone:

| What | When it changes |
|---|---|
| The split's own tables | a position's `track_output_strack_updated.csv` was rewritten with other contents, or its tracking output appeared or went; for an interface scope also its proximity table and lineage's own table |
| The positions | another `positions.selected`, or a position with new tracking output |
| The levels | a position moved to another level, or the curves are grouped by another column of the sample sheet |
| What the gates left out | `growth_analysis.min_cells_per_frame`, `growth_analysis.excluded_positions` or its reasons, `analysis.factors.dose_splits`, or a chamber of **this** split that crossed the cell count |
| The scopes | a new interface distance, its `interface_threshold`, or the strain it keeps over the whole chamber |
| The clock | the recorded frame times, or `growth_analysis.time_between_images_min` |
| The other settings | `min_frames`, `growth_analysis.min_image_number`, the pixel size, the channels |
| The figures' look | a strain's colour or name, a chamber's shown name |

A change to another split's rows does not redo this one. A split is also redone when a scope has no curves in it, or when a
position failed in it last time. `--test` and `--force` redo every split. Use `--force` after changing the code that writes
these files.

### What `verify` actually proves

`verify` looks in every scope `growth_analysis` wrote and in **each selected split's own directory**. For a split that gave
output it requires:

- the frame table, with its `position` and `frame` columns, and the pooled curve;
- a `_job.json` that still matches: `verify` calls a split stale when its record no longer does;
- no row of a position the config does not select.

`_growth_time_run.json` names the splits that gave output, so `verify` tells a **deleted** split directory from a split without
data.

## Edge cases

Output from an older FriendChip version:

| What you have | What happens |
|---|---|
| A monoculture without any growth-over-time output (the old run reported only "No valid results") | Re-run the stage to get it |
| Files with the metric first in their name | Readers accept both spellings |
| A split whose record holds less than today's | `verify` calls it stale, and the next run redoes it once |
| A split with no record, or with one from before the records listed their inputs and settings | `verify` checks its files and does not call it stale |
