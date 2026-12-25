# Analysis: The Growth Rate Metric

> Task-first guide: [[Guide Read the Headline Result]].

**Read this first.** Dose–response curves, ANOVA, IC50 and MIC and the spatial analyses are all built on the
per-cell growth rate. This page says how the rate is made, and how the *positive-only* and the *signed* rate differ.

## What you do with it

`growth_analysis` writes both rates into each scope's `growth_data.csv` ([[Analysis Growth Analysis]]).

- Read **`growth_rate_all_windows`** (the signed rate) first. It is the main rate, for any net effect of a
  treatment: dose–response, IC50 and MIC, "did the drug work".
- Read **`growth_rate`** (positive windows only) for how fast the growing cells grow. It leaves out stalled cells
  and reads high for a slow channel (*Which one should I use?* below).
- Check the **biomass-weighted** twin of each rate before trusting a difference, and on the whole chamber the
  **cell-number** rate. They say whether cell size is steering the reported rate.

## Reading the figures

`growth_analysis` draws these figures into each scope's `plots/[<split>/]` folder.

| Figure | What it shows | How to read it |
|---|---|---|
| `growth_rates_bw_all_windows_<scope>[_<split>].png`, `growth_rates_bw_positive_only_<scope>[_<split>].png` | A box-and-whisker figure of each rate; its name, title and y-label say which | Read the signed figure first. Flat positive-only boxes can hide an effect that only the signed rate shows |
| `growth_rate_biomass_weighted_agreement_<scope>[_<split>].png` | The biomass-weighted rate against the reported one, one point per position × channel, with the identity line and a band of ±`BIOMASS_WEIGHTED_GAP_PER_HOUR`; the gap below | A point outside the band is named: cell size or filamentation is steering that position's rate. A hollow point is a channel below `min_cells_per_frame`, not a replicate |
| `growth_rate_cell_number_agreement_whole_chamber[_<split>].png` (whole chamber only) | The whole-channel biomass rate (x) against the cell-number rate (y), one point per position × channel; below, the gap with each channel's median as a line | Read the median, not a single point. Over a short split one position's slope is noisy, and no per-point error is drawn |

## How to interpret

1. **Know which rate you are reading.** Every figure and file names its metric. `growth_rate_all_windows` averages
   every window, stalled and shrinking ones included. `growth_rate` averages only the windows at or above zero. A
   large gap between the two means that many windows are negative. The dormant fraction puts a number on the stalled
   ones ([[Analysis Growth Significance]]).
2. **`NaN` is no measurement; `0.0` is no positive growth.** A `NaN` rate means that the position × channel × split
   had no window at all. A `growth_rate` of `0.0` with cells present means that every window was negative: read
   `growth_rate_all_windows` for how negative (*Empty vs arrested* below).
3. **Check the biomass-weighted twin.** Where it lies within `BIOMASS_WEIGHTED_GAP_PER_HOUR` of the reported rate,
   cell size is not steering that rate. A position outside the band holds cells of very different sizes, often
   filaments, and its reported rate counts each of them once whatever its biomass (*The biomass-weighted check*).
4. **Read the cell-number rate against the whole-channel biomass rate.** On the identity line the mean cell size held
   steady. Above it the cells divided faster than they grew and got smaller. Below it they grew without dividing. Read
   each channel's median gap, and never compare the number rate with an interface scope's rate (*The cell-number
   growth rate*).
5. **Read the jump-gate record before comparing runs.** Its `policy` must be the same across everything you compare.
   `steps_over_gate` says how much the gate cut. Where `gate_to_noise` is under 2, a fast channel's rate reads low
   (*How much the gate costs* below). A high cut with a low `gate_to_noise` is noise meeting the gate, not by itself
   evidence of bad masks.
6. **Check which clock timed the fit.** `frame_times.source` in the same record is `acquisition` when the recorded
   frame times were used, and `constant` (with its `reason`) otherwise. A split named by the irregular-interval warning
   had an odd cycle in it. The fit already uses the real times there, but a split that starts on an odd cycle may be
   better started later (*Time between frames* below).
7. **A position mean is a mean per cell-hour.** Each window counts once, and a cell seen for longer weighs more
   ([[Analysis Growth Analysis]] → *How to interpret*).
8. **The unit is h⁻¹ in natural log.** Divide by ln 2 (≈ 0.693) for doublings per hour before comparing with a tool
   that reports log₂ rates.

## Next step

- **[[Analysis Growth Analysis]]**: the stage that writes these columns.
- **[[Guide Growth Elongation and Division]]**: stressed or filamenting cells, told apart by the biomass-weighted check
  and the cell-number rate.
- **[[Analysis Growth Significance]]** and **[[Analysis Two-Way ANOVA]]**: tests of these means across dose and strain.
  The first also gives the **dormant fraction**, the share of windows with |growth| below `dormant_threshold` (whole
  chamber only).
- **[[Analysis Growth Model]]**: the dose–response fit of these means.
- **[[Analysis Single-Cell Physiology]]**: `fraction_with_lag`, the share of validated births seen dormant.

## Background

### What question it answers

*How fast is each cell growing, at each moment, and what does that add up to for a chamber?*

A cell's **area** is measured in every frame from its segmentation mask, in µm² through the configured pixel size
(`growth_analysis.pixel_size_um`, default 0.13 µm/px). The slope of ln(area) against time over a short stretch of frames
is the cell's growth rate λ there, in h⁻¹. Such a stretch is a **window**. The mean over the windows gives one number per
position × strain × split, and every later statistic starts from it.

### Where the method comes from

| Idea | Origin |
|---|---|
| The exponential growth rate of a culture: the slope of the logarithm of biomass against time | Monod (1949), *Annu. Rev. Microbiol.* |
| Single-cell rates from timelapse, as a linear fit of the log of cell size over a sliding window of time points | Dal Co et al. (2020), *Nat. Ecol. Evol.*, doi:10.1038/s41559-019-1080-2 (they fit cell **length**; FriendChip fits **area**) |
| The sliding-window ln(area) fit per track, its rounding and its per-position averages | inherited from the Image Analysis Applet, on which FriendChip builds |

The jump gate, the positive-only and signed pair, the biomass weighting and the cell-number rate are FriendChip's own.

### Why it is used here

- **A track is one cell between divisions.** Lineage ends a track at division and gives the daughters new ids, so a
  track's area never halves. Within the track, exponential growth makes ln(area) a straight line.
- **The window is short on purpose.** A medium switch or a drug changes the rate within one cell cycle. A slope over a
  few frames follows that change, and one slope per track would average it away.
- **Area needs no model of the cell's shape.** The mask gives it directly in every frame.
- **The natural log makes the rate independent of size.** A small and a large cell with the same specific rate give the
  same λ.

### The mathematics

**Notation:**

- s = `pixel_size_um` (default 0.13 µm/px).
- Δt = `time_between_images_min` (default 5 min), the nominal interval.
- w = `min_image_number` (default 5, never below `MIN_IMAGE_NUMBER_FLOOR`), the window length in rows.
- g = `max_step_growth_rate_per_hour`, the jump gate (default 1.664 h⁻¹, or 0.2·ln 2 per 5-minute frame).
- For one track, row j has area Aⱼ (pixels) and time xⱼ in units of Δt. The time is the recorded acquisition time ÷ Δt when
  every frame of the table is timed, else the frame number (*Time between frames* below).

```
Size                yⱼ = ln(Aⱼ · s²)                                   (µm²)

Jump gate           stepⱼ = (yⱼ₊₁ − yⱼ) / (xⱼ₊₁ − xⱼ)                 per nominal frame
(per track,         cut between rows j and j+1 when |stepⱼ| > g · Δt / 60
 before fitting)    (xⱼ₊₁ ≤ xⱼ: always cut). Split policy: every piece of ≥ w rows is a
                    new track; truncate policy: only the piece before the first cut is kept

Window k            rows k … k+w−1 of a kept track (consecutive rows; a skipped frame is
                    spanned, its gap read from x)
                    b̂ = Σ (xᵢ − x̄)(yᵢ − ȳ) / Σ (xᵢ − x̄)²            OLS slope
                    λₖ = b̂ · 60 / Δt                                   h⁻¹
                    R²ₖ = 1 − SS_resid / SS_total   (0 if SS_total = 0)
                    rmseₖ = √( SS_resid / (w − 2) )  (blank when w = 2)
                    stored rounded to WINDOW_RATE_DECIMALS decimals (0.01 h⁻¹) on row
                    k + ⌊w/2⌋ (the window's middle row)
                    skipped when an area in the window is ≤ 0, when x does not vary, or,
                    with rsquared_threshold > 0, when the unrounded R²ₖ < rsquared_threshold

Per position × channel × split, over its stored (rounded) window rates λ:
  growth_rate_all_windows                    = mean of every λ                   (NaN: no window)
  growth_rate                                = mean of the λ ≥ 0                 (0.0 when all λ < 0)
  growth_rate_biomass_weighted_<trajectory>  = Σ wλ / Σ w over the same windows,
                                               w = the cell's area on the window's middle row

Per track (per-cell table only)
  growth_rate_perHour                        = median of the track's unrounded λ, rounded the same way

Cell-number rate (whole channel, one split)
  mₜ  = ln( total mask area on frame t / number of tracked cells on frame t )
  σ̂   = OLS slope of mₜ against hours                     mean_cell_area_log_slope
  ρ   = Σ wλ / Σ w over every window of the channel        growth_rate_biomass_weighted_whole_channel
  growth_rate_cell_number_all_windows = ρ − σ̂
                    (NaN with fewer than CELL_NUMBER_MIN_FRAMES frames holding cells)
```

- The cell-number rate rests on one identity. The number of cells is the total biomass divided by the mean cell size,
  N = B / ā, so d ln N/dt = d ln B/dt − d ln ā/dt. The biomass-weighted rate estimates d ln B/dt, and σ̂ estimates
  d ln ā/dt. No division is counted.
- The fixed numbers in these formulas are module constants (*Constants*, under Reference).

> **Units matter.** λ is in h⁻¹ of **ln(area)**. Doublings per hour use log₂: λ = doublings per hour × ln 2 (≈ 0.693).

### What it cannot tell you

- **Area growth is not division.** λ is how fast cells grow in size. The cell-number rate is how fast their number
  grows. The two agree only while the mean cell size holds steady.
- **The positive-only rate is biased upward** wherever noise or arrest gives negative windows.
- **A window rate is only as good as the masks.** A mask that merges or loses a neighbour moves the area. The jump gate
  catches the large steps. Where the gate sits below twice the noise, it also makes a fast channel read low (*How much
  the gate costs* below).
- **A position mean weights cell-frames, not cells**, and leans toward the cells observed longest. The `per_track_*`
  columns give the mean over tracks for comparison. No reported rate uses them.
- **A split mean averages whatever happened in the split.** After a medium switch it can mix a transient and a steady
  state ([[Analysis Growth Over Time]] → *Reading a split that follows a medium switch*).

## Reference

### The fit and its settings

A position's reported rate is the **mean over its windows**, not a summary per track. The fit's per-cell columns are
listed in [[Analysis Growth Analysis]] → *Key output*.

| Config key | Webapp | Default | What it does |
|---|---|---|---|
| `growth_analysis.min_image_number` | *Frames per window* | 5 | Rows of a track in every window; never below `MIN_IMAGE_NUMBER_FLOOR`. Also the shortest track, or jump-gate segment, that is fitted at all |
| `growth_analysis.rsquared_threshold` | *R² threshold* | 0.0 (keeps every window) | Drops a window whose ln(area) fit has a lower R² |
| `growth_analysis.max_step_growth_rate_per_hour` | *Max step rate* | 1.664 | The jump gate, h⁻¹ |
| `growth_analysis.truncate_at_jump` | *Truncate tracks at jumps* | `false` | What happens to a track at a jump |
| `growth_analysis.time_between_images_min` | *Frame interval* | 5 | The nominal interval, minutes |
| `growth_analysis.pixel_size_um` | *Pixel size* | 0.13 | µm per pixel |

- **Window length.** Changing it changes every rate, and the next run refits every table, with `calculate_growth` off
  too ([[Analysis Growth Analysis]] → *Refitting or reusing the window fits*). A track that misses a frame keeps its
  rows consecutive, and the fit spans the gap on the real times. `mean_cell_area_um2_start` and
  `mean_cell_area_um2_end` are medians over the same number of frames.
- **R² threshold.** Leave it at 0 unless you have a reason. Slow and arrested cells have flat ln(area) fits with a low
  R² however clean the masks are. A threshold removes them with the noisy windows and moves the mean away from zero. A
  track left with no window has no rate.

### Which frames are analysed

No stage has a frame range of its own. The frames analysed are those `bio2tiff` exported: the Mark-and-Find group's
range, else the experiment's top-level `frame_range`. `splits.split_ranges` cuts them into splits; an unsplit experiment
uses every frame. When you compare with another tool or an older run, match on the **absolute** TIFF frame number, not
on a 0-based index. Growth rates over different frames differ whatever the method.

### Time between frames: recorded, not assumed

`bio2tiff` reads when each frame of each position was acquired from the `.lif` / `.nd2` and writes
`Tiff/_frame_times.json`. The window fit and the jump gate use those times.
`growth_analysis.time_between_images_min` is the **nominal** interval: the unit of the times, and the fallback when none
are recorded. The recorded times matter where acquisition was irregular, for example after a pause. Under a constant
interval, windows over such frames can read up to **2×** too slow or too fast.

- **All or nothing.** A table with one untimed frame uses the constant for the whole table. No window mixes recorded
  and assumed time.
- **When a position is not timed:** two source files time it, its times are not strictly increasing, or it has fewer
  than two timestamps.
- **No record yet** (an experiment exported before the record existed): the next `growth_analysis` run builds it from
  the raw files. A `--test` run builds it in memory only. When a raw file cannot be reached, the constant is used and
  the run says so.
- **Which clock was used** is in `track_output_strack_updated_jump_gate.json`, under `frame_times`: `source`
  (`acquisition` or `constant`, with the `reason`), the median recorded interval, and how many intervals were off
  nominal by more than `IRREGULAR_INTERVAL_FRACTION`.
- **The warning.** `friendchip validate` and every `growth_analysis` run name each split that contains an interval off
  nominal by more than `IRREGULAR_INTERVAL_FRACTION` of it. An unsplit experiment is one window, the whole run. The
  warning never fails a run. An odd cycle right at a split's start is usually a reason to start the split later.

**What the record holds:**

| Key | Meaning |
|---|---|
| `positions` | Per `PosNN`: its `source` file, `scene`, `start` timestamp, absolute `frames`, and the `minutes` since that position's first recorded frame |
| `ambiguous` | Positions left out because two files time them, with the files. Each gives a warning |
| `rejected` | Positions left out because their times do not increase, with why. Each gives a warning |
| `errors` | Source files whose times could not be read |
| `undated` | Source files with valid times but no valid acquisition date. Their positions are timed and have no `start`; a warning names the file |
| `schema` | A record with an unknown value is ignored, with a warning |

A re-export of only some files keeps the earlier entries of the positions it does not time, unless it finds one
ambiguous. A position with fewer than two timestamps is skipped without a warning.

**Other rates use the same record**, by the same all-or-nothing rule, and never write it:

- the cell-number rate, also over time in `growth_time_analysis` and in `single_cell_analysis`;
- `growth_of`'s biomass-flux rate ([[Analysis Optical Flow]]) and `data_quality`'s recompute;
- the hours of the time course in `aggregate` and `growth-database`.

`lineage_selection`'s population growth rate Λ needs only
its window's two end frames timed. Its constant is `lineage_selection.time_between_images_min` first
([[Analysis Lineage Selection]] → *Config*). The x axis of a time series stays the frame number.

### The jump gate

An area change between two frames that is faster than `growth_analysis.max_step_growth_rate_per_hour` (default
**1.664 h⁻¹**, a 25-minute doubling) is treated as an artefact, not as biology. The gate catches segmentation and tracking
errors: a mask that absorbs or loses a neighbouring cell. It is **not** a division detector, because a track ends at
division.

The threshold is **per hour of elapsed time**, so it means the same at any acquisition interval. A step over a delayed
frame or a missed one is divided by the time it spans. Two rows with the same frame number have no elapsed time: they are
always cut, and counted as `steps_nonincreasing_frame`.

#### What happens when it fires

| `growth_analysis.truncate_at_jump` | Behaviour |
|---|---|
| `false` *(default)* | Split the track at the jump and keep **every** segment of at least `min_image_number` frames |
| `true` | Keep only the segment before the first jump. Discard the rest, and the whole track when that segment is too short |

Splitting keeps more tracks and windows and leaves the mother links intact. Truncating discards tracks, most of all in
short splits, and leaves some `trackID_mother` links pointing at tracks that are gone.

> **Never mix the two policies in one comparison.** They give different rows from the same data. The recommendation is
> `false` everywhere. After changing the key, run the whole comparison set again.

#### The jump-gate record

Beside every `track_output_strack_updated.csv` stands `track_output_strack_updated_jump_gate.json`:

| Key | Meaning |
|---|---|
| `policy` | The policy that produced the table |
| `max_step_growth_rate_per_hour` | The gate's value |
| `steps`, `steps_over_gate`, `steps_nonincreasing_frame` | Steps tested, steps over the gate, and steps with no elapsed time |
| `tracks_eligible`, `tracks_with_jump`, `tracks_discarded_whole` | Tracks long enough to fit, tracks cut at least once, and tracks with no segment long enough |
| `median_abs_dln_area` | The noise of the area series: the median \|Δ ln area\| between frames |
| `gate_to_noise` | The gate divided by that noise; `null` when it could not be computed, never `0.0` |
| `frame_times` | Which clock was used (above) |
| `outside_chamber` | Rows left out past a wall ([[Analysis Growth Analysis]] → *Rows outside the chamber*) |

#### How much the gate costs

The gate is a limit on biology. It says nothing about how noisy the area series is, and the noise sets most of the loss.
The lower `gate_to_noise` is, the more steps the gate cuts, whatever the masks' quality. The stage's log line carries the
same number as `gate/noise N.NN`.

- **Below 2, a fast channel reads low.** A fast track's upward noise crosses the gate more often. The surviving windows
  come from slower tracks, and the cut steps were the upward ones. A slow channel is not biased this way.
- **The gate is symmetric about zero, and a growing cell's steps are not.** That is where the bias comes from. A milder
  form remains just above a ratio of 2, so compare fast rates only at the same gate. Rates far below the gate hardly
  move when it changes.
- **Compare `steps_over_gate`, not `tracks_discarded_whole`.** A short split discards far more tracks at the same step
  quality.
- **To measure the gate without re-running the stage**, use
  `pixi run -e bioio python scripts/measure_jump_gate.py <experiment> --out <dir>`. It reads `track_output_strack.csv`,
  writes only to `<dir>`, and reports `median_abs_dln_area` and `gate_to_noise` beside the stage's own counts. It also
  works on an experiment without a jump-gate record.

#### `source_trackID` and `segment_index`

Splitting gives each kept segment a new `trackID`. Two columns say where it came from:

- **`source_trackID`** is the original lineage track id. `trackID_mother`, `trackID_d1` and `trackID_d2` name the original
  tracks, so **anything that walks the genealogy must use `source_trackID`**. On a whole-movie tree both ids repeat in
  every split's table: group by the split as well when you join two splits ([[Pipeline Stage Commands]] → `lineage`).
- **`segment_index`** is `0` for the segment before the first jump, `1` for the next, and so on. `-1` marks a segment too
  short to keep. A segment after a jump may describe a **merged mask**: its growth rate still holds, but it is not one
  cell.

Which segments a stage reads:

| Stage | Segments |
|---|---|
| `growth_analysis` and the stages built on `growth_data.csv` | Every kept segment |
| `single_cell_analysis` | Only `segment_index == 0` for shape, division, heritability and cell cycles, the same rows under either policy. Every segment for cell size over time, circularity, reporter expression and some others ([[Analysis Single-Cell Physiology]]) |
| `data_quality` | Only the first segment for its tracking checks (L3); every kept segment for the growth recompute and the montage ([[Analysis Data Quality]]) |
| `lineage_selection` | Every segment, because a missing mother would turn her descendants into founders. Growth rate and intensity are blanked after the first jump |

### The two trajectories: positive-only vs signed

A window's slope can be **positive** (the cell grows) or **negative** (its measured area shrinks, for example under drug
stress, lysis or photodamage). FriendChip carries **two** summaries side by side:

| Column | Definition | Captures |
|---|---|---|
| `growth_rate` | mean over the windows ≥ 0 | how fast cells grow *when they grow* |
| `growth_rate_all_windows` | mean over **all** windows, positive *and* negative | the **net** growth, including stalled and shrinking cells |

Each window's rate is stored rounded to `WINDOW_RATE_DECIMALS` decimals (0.01 h⁻¹), and the two means use the rounded
value. A window just below zero (above −0.005 h⁻¹) therefore rounds to 0 and counts as positive. This pulls the
positive-only mean of slow cells down slightly; the signed rate and the dose effects barely move.

Two decimals are enough because one window's rate is far less exact than that. Over five experiments its
error was 0.04 to 0.12 h⁻¹ for a typical window and 0.03 h⁻¹ for the most precise ones, to which rounding
adds at most 0.6%. A mean over many windows is not limited by the step, because the windows' own scatter
averages the rounding out: no signed mean moved by more than 0.0001 h⁻¹.

The two can tell different stories. Take a strain with about 40% of its windows **negative** under a drug:

- **positive-only** stays flat at ~0.08–0.12 h⁻¹ across the doses: the cells that grow, grow normally. It **never drops
  to 50%**, and no IC50 can be defined.
- **signed** falls to ~0.007 h⁻¹ under the drug, because most cells are stalled. It gives a half-inhibition dose inside
  the tested range.

#### Empty vs arrested: `NaN` and `0.0` mean different things

| Situation | `growth_rate` | `growth_rate_all_windows` |
|---|---|---|
| Cells present, **every** window negative after rounding (−0.01 h⁻¹ or below) | `0.0`: no positive growth was observed | the real negative value |
| **No window at all**: an empty or unreadable track table, or every track shorter than the window | `NaN` | `NaN` |

The statistics commands drop `NaN` rows with a warning. An empty position is therefore left out of group means and fits,
not counted as zero growth. The stage names a position whose every rate is `NaN` as having produced no data.

### Which one should I use?

**The signed `growth_rate_all_windows` is the main rate.**

- Use **`growth_rate_all_windows` (signed)** for the *net biological effect* of a treatment: dose–response, IC50 and MIC,
  "did the drug work".
- Use **`growth_rate` (positive-only)** for the physiology of the growing subpopulation, with two limits. It ignores the
  stalled fraction. And it reads a slow channel high, because noise pushes some windows below zero and dropping them keeps
  the upper tail. At the noise usual for a slow channel under a drug, it can read about twice the true rate.

The statistics default to both and run the signed rate first: `growth_significance` and `growth_model` through
`growth_significance.metric`, `growth-significance-multi` and `growth-model` through `--metric`. The notebooks open on the
signed rate. A figure labels the other one "Growth rate, positive windows only".

When a result surprises you, check first **which rate you are looking at**.

### The biomass-weighted check

Both rates count **every cell-frame once**. A filament with the biomass of three cells counts as one cell. Beside each rate
`growth_analysis` therefore writes its **biomass-weighted** twin: the same windows, each weighted by the cell's area at the
window's middle frame.

| Column | Twin of |
|---|---|
| `growth_rate_biomass_weighted_positive_only` | `growth_rate` |
| `growth_rate_biomass_weighted_all_windows` | `growth_rate_all_windows` |

Only the mean **within** a position changes; positions are still weighted equally. The biomass-weighted rate is what a bulk
measurement or [[Analysis Optical Flow]] sees. How the biomass is divided into cells does not move it.

**The twin is a check, not a replacement.** Where the two differ by more than **`BIOMASS_WEIGHTED_GAP_PER_HOUR`**, cell size
or filamentation is steering the reported rate of that position. The filamentation section of
[[Analysis Single-Cell Physiology]] explains why. The gap appears in three places:

- `growth_rate_biomass_weighted_agreement_<scope>[_<split>].png` plots one against the other in every scope (*Reading the
  figures* above). A position you excluded stays on it ([[Analysis Growth Analysis]] → *A position you exclude*).
- `data_quality` names every position × channel outside the band as an **advisory** that never changes the verdict. It lists
  a channel below `min_cells_per_frame` as `sparse: true` without naming it ([[Analysis Data Quality]]).
- `growth_model` makes a **second fit** on the biomass-weighted rate ([[Analysis Growth Model]]).

`growth_significance` tests the reported per-window rate only.

> **Two similar names mean something else.** `weighted_per_track_*` weights each track's median by its window count, and
> `bw` in a figure name is box-and-whisker.

### The cell-number growth rate

The rates above measure how fast cells **grow in size**. How fast their **number** grows is a different quantity. Counting
divisions cannot give it, because recorded divisions over-count, and validated ones still do. `growth_analysis` measures it
**without counting divisions**:

> **d ln N/dt = (biomass-weighted rate) − d ln(mean cell area)/dt**

| Column | Meaning |
|---|---|
| `growth_rate_cell_number_all_windows` | The cell-number growth rate (h⁻¹) |
| `growth_rate_biomass_weighted_whole_channel` | The biomass-weighted rate it is built on: every window of the channel, **not proximity-filtered** |
| `mean_cell_area_log_slope` | d ln(mean cell area)/dt over the split (h⁻¹): the OLS slope of ln(total area ÷ cells) per frame against hours, the recorded ones when every frame is timed |
| `mean_cell_area_um2_start`, `mean_cell_area_um2_end` | The mean cell area (µm²) at the two ends of the split: the median of the first and last `min_image_number` frames |

The number rate and the whole-channel biomass rate differ by exactly `mean_cell_area_log_slope`:

- **On the identity line**, the cells divide as fast as they grow, and the mean cell size holds steady.
- **Above it**, they divide faster than they grow, and the cells shrink from generation to generation, for example after a
  nutrient is withdrawn at the start of `starved`.
- **Below it**, they grow without dividing: they elongate.

**Compare it only with `growth_rate_biomass_weighted_whole_channel`.** The number rate covers every cell and every window of
the whole channel, because the mean cell area needs every cell. An interface scope selects cells and never carries the
number rate. Its `growth_rate_biomass_weighted_all_windows` can differ a lot from the whole-channel rate. There is no
positive-only number rate.

How to read the difference:

- **Between doses.** Where the cells change size with the dose, the dose effect on the number differs from the dose effect
  on the biomass by the difference in `mean_cell_area_log_slope`.
- **After a medium switch**, the number rate can exceed the biomass rate while the cells divide down to a smaller size. Check
  whether the excess sits in the first hours before you quote it for the whole split.
- **Over a short split**, one position's slope is noisy. Read each channel's median. A regression standard error would
  understate the noise many times over, because consecutive frames are strongly correlated. No per-point error is drawn.

Where it appears:

- `whole_chamber/plots/[<split>/]growth_rate_cell_number_agreement_whole_chamber[_<split>].png` plots it against the
  whole-channel biomass rate, whole chamber only.
- [[Analysis Growth Over Time]] draws it frame by frame (`…_cell_number_whole_chamber[_<split>].png`).
- [[Analysis Single-Cell Physiology]] divides the division counts by it, to check how well those counts are calibrated.

**Testing or fitting it.** `both`, the default metric, never includes it, and the webapp's *Metric* menu does not offer it.

| Command | How to run it on `growth_rate_cell_number_all_windows` | On an interface scope, which lacks the column |
|---|---|---|
| `growth_significance` | name the column in `growth_significance.metric` in the config file | skips the scope with a warning |
| `growth_model` | the same key | skips the scope with exit code 0 and the reason in its report |
| `growth-significance-multi` | `--metric growth_rate_cell_number_all_windows` | whole chamber only |

On the whole chamber, `growth_model` fails on a column the table lacks.

### Constants

The fixed numbers in these formulas are module constants, checked against the code:

| Constant | Value |
|---|---|
| `friendchip.runners.growth_analysis.MIN_IMAGE_NUMBER_FLOOR` | 2 (frames) |
| `friendchip.runners.growth_analysis.WINDOW_RATE_DECIMALS` | 2 (decimals: 0.01 h⁻¹) |
| `friendchip.runners.growth_analysis.R_SQUARED_DECIMALS` | 4 (decimals) |
| `friendchip.runners._helpers.scope.CELL_NUMBER_MIN_FRAMES` | 3 (frames) |
| `friendchip.runners._helpers.scope.BIOMASS_WEIGHTED_GAP_PER_HOUR` | 0.01 h⁻¹ |
| `friendchip.io.frame_times.IRREGULAR_INTERVAL_FRACTION` | 0.25 (a quarter of the nominal interval) |

## Edge cases

| What you have | What happens |
|---|---|
| A config that stores `truncate_at_jump: true` from an older FriendChip version | The stored value stays in use until you edit the config and re-run |
| A `track_output_strack_updated.csv` without a jump-gate record | It was written under the truncate policy |
| An un-tokened `growth_rates_bw.png` | It shows the positive-only rate, and nothing reads it. A `growth_analysis` run clears every `growth_rates_*.png` in each scope's `plots/` before drawing. A copy directly under `Growth_rates_analysis/plots/`, from before scopes, stays as it was |
