# Analysis: The Growth Rate Metric

> Task-first guide: [[Guide Read the Headline Result]].

**Read this first.** Almost every downstream analysis — dose–response, ANOVA, IC50/MIC, spatial
interaction — is built on the per-cell growth rate. Understanding how it's defined, and the crucial
difference between the *positive-only* and *signed* trajectories, is the key to reading any FriendChip
result correctly.

## What you do with it

Every growth analysis rests on two per-cell rates that `growth_analysis` writes into each scope's
`growth_data.csv` ([[Analysis Growth Analysis]]); this page says how they are made and which to
read.

- Read **`growth_rate_all_windows`** (the signed rate) first: it is the headline, for any net
  effect of a treatment (dose–response, IC50/MIC, "did the drug work").
- Read **`growth_rate`** (positive windows only) for how fast the growing cells grow, knowing that
  it leaves out stalled cells and reads high for a slow channel (*Which one should I use?* below).
- Check the **biomass-weighted** twin of each rate, and on the whole chamber the **cell-number**
  rate, before trusting a difference: they say whether cell size is steering the reported rate.

## Reading the figures

`growth_analysis` draws them into each scope's `plots/[<split>/]` folder.

| Figure | What it shows | How to read it |
|---|---|---|
| `growth_rates_bw_all_windows_<scope>[_<split>].png`, `growth_rates_bw_positive_only_<scope>[_<split>].png` | A box-and-whisker figure of each rate; its name, title and y-label say which | Read the signed figure first: flat positive-only boxes are not the whole story while the signed rate carries the effect |
| `growth_rate_biomass_weighted_agreement_<scope>[_<split>].png` | The biomass-weighted rate against the reported one, one point per position × channel, with the identity line and a band of `BIOMASS_WEIGHTED_GAP_PER_HOUR` either side; the gap below | A point outside the band is named: cell size or filamentation is steering that position's rate. A hollow point is a channel below `min_cells_per_frame`, not a replicate |
| `growth_rate_cell_number_agreement_whole_chamber[_<split>].png` (whole chamber only) | The whole-channel biomass rate (x) against the cell-number rate (y), one point per position × channel; below, the gap with each channel's median as a line | Read the median, not a single point: over a short split one position's slope is noisy, and no per-point error is drawn |

## How to interpret

1. **Know which rate you are reading.** Every figure and file names its metric. Start from
   `growth_rate_all_windows`: it averages every window, so it is the net rate of the cells that
   were there, stalled and shrinking ones included. `growth_rate` averages the non-negative windows
   only: it says how fast cells grow while they grow, and it reads high wherever noise or arrest
   produces negative windows. A large gap between the two means a large share of the windows is
   negative; the dormant fraction ([[Analysis Growth Significance]]) puts a number on it
   (*Which one should I use?*).
2. **`NaN` is no measurement, `0.0` is no positive growth.** A `NaN` rate means the position ×
   channel × split had no window at all, and the statistics leave it out. A `growth_rate` of `0.0`
   with cells present means every window was negative; read `growth_rate_all_windows` for how
   negative (*Empty vs arrested*).
3. **Check the biomass-weighted twin before trusting a difference.** Where
   `growth_rate_biomass_weighted_all_windows` lies within `BIOMASS_WEIGHTED_GAP_PER_HOUR` of
   `growth_rate_all_windows`, cell size is not steering the reported rate. A position outside that
   band (named on the agreement figure, and by `data_quality` as an advisory) holds cells of very
   different sizes, often filaments, and its reported rate counts each of them once whatever its
   biomass (*The biomass-weighted check*).
4. **Read the cell-number rate against the whole-channel biomass rate.** On the identity line the
   mean cell size held steady; above it the cells divided faster than they grew and got smaller;
   below it they grew without dividing. The gap is `−mean_cell_area_log_slope`. Read each channel's
   median gap, not a single position, and never compare the number rate with an interface scope's
   rate (*The cell-number growth rate*).
5. **Read the jump-gate sidecar before comparing runs.** Its `policy` must be the same across
   everything you compare. `steps_over_gate` says how much the gate cut, and `gate_to_noise` how
   close the gate sits to the area noise: where it is low, a fast channel's rate reads low
   (*How much it costs depends on the noise*). A high cut with a low `gate_to_noise` is noise
   meeting the gate, not by itself evidence of bad masks.
6. **Check which clock timed the fit.** The sidecar's `frame_times.source` is `acquisition` when
   the recorded frame times were used and `constant` (with its `reason`) otherwise. A split the
   irregular-interval guard names had a catch-up or delayed cycle in it; the fit already uses the
   real times there, but a split that starts on one may be better started later
   (*Time between frames*).
7. **A position mean is a cell-hour mean.** Each window counts once, so a cell seen for longer
   weighs more. The per-track summaries (`per_track_*`) give the per-cell view for comparison
   ([[Analysis Growth Analysis]] → *How to interpret* 5).
8. **The unit is h⁻¹ in natural log.** Divide by ln 2 (≈ 0.693) for doublings per hour before
   comparing with a tool that reports log₂ rates.

## Next step

Read the rates where they are made and tested, starting from [[Analysis Growth Analysis]]:

- **[[Guide Growth Elongation and Division]]**: a task-first guide for stressed or filamenting
  cells, using the biomass-weighted check and the cell-number rate to tell growth, elongation and
  division apart.
- **[[Analysis Growth Analysis]]** — produces these columns in `growth_data.csv`.
- **[[Analysis Growth Significance]]** / **[[Analysis Two-Way ANOVA]]** — test differences in these
  means across dose/strain.
- **[[Analysis Growth Model]]** — fits the dose–response of these means (and is where the IC50 /
  positive-only "no IC50" issue is most visible).
- **[[Analysis Growth Significance]]** — the **dormant fraction** (the share of sliding-window
  observations with |growth| below `dormant_threshold`, whole chamber only) is a direct readout of
  the stalled windows the positive-only metric hides.
- **[[Analysis Single-Cell Physiology]]** — `fraction_with_lag`, the share of validated births
  seen dormant (a measured lag before the first growing window, or never growing again).

## Background

### What question it answers

*How fast is each cell growing, at each moment, and what does that add up to for a chamber?* A
cell's **area** is measured in every frame from its segmentation mask, in µm² through the
configured pixel size (`growth_analysis.pixel_size_um`, default 0.13 µm/px). The slope of ln(area)
against time over a short stretch of frames is that cell's growth rate λ there, in h⁻¹. Averaging
those local rates gives one number per position × strain × split, which every statistic downstream
starts from.

### Where the method comes from

| Idea | Origin |
|---|---|
| The exponential growth rate of a culture: the slope of the logarithm of biomass against time | Monod (1949), *Annu. Rev. Microbiol.* |
| Single-cell rates from timelapse, as a linear fit of the log of cell size over a sliding window of time points | Dal Co et al. (2020), *Nat. Ecol. Evol.*, doi:10.1038/s41559-019-1080-2 (they fit cell **length**; FriendChip fits **area**) |
| The sliding-window ln(area) fit per track, its rounding and its per-position averages | inherited from the Image Analysis Applet, on which FriendChip builds |

The jump gate, the positive-only / signed split, the biomass weighting and the cell-number rate are
FriendChip's own additions, each described below.

### Why it is used here

- **A track is one cell between divisions.** Lineage ends a track at division and gives the
  daughters new ids, so a track's area never halves. Within it, a cell growing exponentially has
  ln(area) rising in a straight line, and a straight-line fit is all the rate needs.
- **The window is short on purpose.** A medium switch, a drug, or a cell running out of a nutrient
  changes the rate within one cell cycle. A slope over a few frames follows that, where one slope
  per track would average it away.
- **Area, not length.** The segmentation mask gives each cell's area directly, frame by frame,
  so the rate needs no shape model of the cell.
- **ln, so the rate is per unit size.** A small and a large cell growing at the same specific rate
  give the same λ, so rates compare across cell sizes and strains.
- **Every window is one sample.** A position's rate is the mean over its windows, so it weights
  each cell-frame equally: a cell seen for longer counts for more (see *How to interpret* 5 in
  [[Analysis Growth Analysis]]).

### The mathematics

**Notation:**

- s = `pixel_size_um` (default 0.13 µm/px).
- Δt = `time_between_images_min` (default 5 min), the nominal interval.
- w = `min_image_number` (default 5, never below `MIN_IMAGE_NUMBER_FLOOR`), the window length in
  rows.
- g = `max_step_growth_rate_per_hour`, the jump gate (default 1.664 h⁻¹, which is 0.2·ln 2 per
  5-minute frame; *The jump gate* below).
- For one track, row j has area Aⱼ (pixels) and time xⱼ in units of Δt: the recorded acquisition
  time ÷ Δt when every frame of the table is timed, else the frame number (*Time between frames*
  below).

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

- The cell-number rate rests on one identity. The number of cells is the total biomass divided
  by the mean cell size, N = B / ā, so d ln N/dt = d ln B/dt − d ln ā/dt. The biomass-weighted
  rate estimates d ln B/dt, and σ̂ estimates d ln ā/dt. No division is counted.
- The gate's default equals the historic per-frame constant 0.2·ln 2 ≈ 0.139 at 5-minute frames
  (*The jump gate* below).
- The fixed numbers in these formulas are module constants (*Constants*, under
  Reference).

> **Units matter.** FriendChip uses **ln(area)**, so λ is in h⁻¹ (e-foldings per hour). If you ever
> see "doublings per hour" (log₂), that's a different base: λ = doublings per hour × ln 2
> (≈ 0.693), and doublings per hour = λ ÷ 0.693. The pipeline and reports are all in ln units.

### What it cannot tell you

- **Area growth is not division.** λ is how fast cells grow in size. How fast their number grows
  is the cell-number rate, and the two agree only while the mean cell size holds steady
  (*The cell-number growth rate* below).
- **The positive-only rate is biased upward** wherever noise or arrest gives negative windows; the
  signed rate is the headline (*Which one should I use?*).
- **A window rate is only as good as the masks.** A mask that merges or loses a neighbour moves the
  area; the jump gate catches the large steps, and below 2× its noise level it biases a fast
  channel low (*How much it costs depends on the noise*).
- **A position mean weights cell-frames, not cells**, so it leans toward the cells observed longest.
  The per-track medians (`per_track_*`) are written beside it for that comparison, and no reported
  rate uses them.
- **A split mean averages whatever happened in the split.** After a medium switch that can be a
  transient and a steady state together ([[Analysis Growth Over Time]] → *Reading a split that
  follows a medium switch*).

## Reference

### The fit and its settings

Each window is one sample: a position's reported rate is the **mean over its windows** (see *The
two trajectories* below), not a per-track summary. Summaries built from each track's median slope
are written too (`per_track_*`, `weighted_per_track_*` and `n_tracks`, described under *Key
output* in [[Analysis Growth Analysis]]), as data only; no reported rate uses them.

**Fit quality.** `growth_analysis.rsquared_threshold` (webapp: *R² threshold*; default 0.0, which
keeps every window) drops a window whose ln(area) fit has an R² below it before anything is averaged.
A track left with no window then has no rate, like a track too short for one. Raising it removes
the noisiest windows, and with them the slow and arrested cells, whose flat ln(area) fits have a
low R² however clean the masks are, so it moves the mean away from zero (upward, for a growing
population); leave it at 0 unless you have a reason.

**Window length.** `growth_analysis.min_image_number` (webapp: *Frames per window*; default 5,
never below `MIN_IMAGE_NUMBER_FLOOR`) is the number of consecutive rows of a track in every window, so changing it
changes every rate. A track that misses a frame keeps its rows consecutive, and the fit spans the
gap on the real times. It is also the shortest track, or jump-gate segment (below), that is fitted
at all: one with fewer rows gets no window and no rate. The start and end mean cell areas of the
cell-number rate (below) are medians over the same number of frames. A changed value refits every
table on the next run, with `calculate_growth` off too ([[Analysis Growth Analysis]] → *Refitting
or reusing the window fits*).

**What the per-cell table holds.** The fit adds these columns to each channel's
`lineage/track_output_strack_updated.csv`, beside every column lineage wrote. The rate and fit
columns are absent from a table where no window was fitted.

| Column | Meaning |
|---|---|
| `growth_rate_sliding_window` | the window's rate (h⁻¹), rounded to `WINDOW_RATE_DECIMALS` decimals (0.01 h⁻¹), on the row of the window's middle frame; blank on a row no kept window is centred on |
| `r_squared`, `rmse` | the same window's ln(area) fit: its R² (rounded to `R_SQUARED_DECIMALS` decimals) and its residual standard error (blank for a 2-frame window) |
| `growth_rate_perHour` | the median of the track's unrounded window rates, rounded like the window rates, on every row of a track whose median is ≥ 0; blank on the other tracks |
| `growth_rate_perHour_neg` | the same median for a track whose median is negative; the column exists only when such a track does |
| `shared_disturbance_frames` | the shared disturbances the window on this row holds; blank for none, `not assessed` when nobody could look ([[Analysis Growth Analysis]] → *Windows that hold a shared disturbance*). It changes no rate |
| `source_trackID`, `segment_index` | where a jump-gate segment came from (see *`source_trackID` and `segment_index`* below) |

After a jump-gate split, each kept segment has its own `trackID` and is a track for these columns.

### Which frames are analysed

No stage has a frame range of its own. The frames analysed are the frames `bio2tiff` exported
(the Mark-and-Find group's frame range, else the experiment's top-level `frame_range`), and
`splits.split_ranges` cuts them into windows (every frame on an unsplit experiment). FriendChip
never silently restricts the window; a sub-range is always something you set. That matters when
comparing against another tool or an older run — if the two cover different frames, growth rates
differ for reasons that have nothing to do with the method. Match on the **absolute** TIFF frame
number (see [[Analysis Stage Commands]]), not on each side's local 0-based index.

### Time between frames: recorded, not assumed

The slope is per **hour**, so every window needs the time between its frames. FriendChip takes it
from the acquisition itself: `bio2tiff` writes `Tiff/_frame_times.json` — when each frame of each
position was acquired, read from the `.lif` / `.nd2` — and the sliding-window fit and the jump gate
use those times. `growth_analysis.time_between_images_min` is the **nominal** interval: the unit
the times are expressed in, and the fallback when no times are recorded.

Why it matters: real acquisitions are not perfectly regular. After a pause in acquisition the
microscope can run catch-up cycles (three frames 2.6 min apart where 5 min was set), and a single
delayed cycle is caught up over the next few frames (10, 3, 3, 4.3 min). Under a constant interval the windows
over those frames read up to **2×** too slow or too fast; with the recorded times they read the
true rate. Everywhere else the recorded intervals are within a few seconds of nominal, and the
growth rates move by at most one 0.01 h⁻¹ rounding step.

- **Experiments exported before the record existed** get it on their next `growth_analysis` run,
  which backfills `Tiff/_frame_times.json` from the raw files (a test run builds it in memory and
  writes nothing). A raw file that is not reachable leaves the constant in use, and the run says so.
- **A table with any untimed frame uses the constant for the whole table**, so no window mixes
  recorded and assumed time. The record leaves a position out, so the constant times it, when two
  source files time it (the same frame number would get two times), when its recorded times are
  not strictly increasing, or when it has fewer than two timestamps.
- **What the record holds.** `positions` maps each `PosNN` to its `source` file, `scene`, `start`
  timestamp (absent for an undated file), absolute `frames` and the `minutes` since that position's first recorded frame. A
  position left out is listed under `ambiguous` (with the files that time it) or `rejected` (with
  why), each with a warning; one with fewer than two timestamps is skipped without one. `errors`
  lists the source files whose times could not be read. `undated` lists the source files whose
  times are valid but whose absolute acquisition date is not (an ND2 recording a bogus date): their
  positions are timed from the file's own relative times and carry no `start`, and a warning names
  the file. A re-export of only some files keeps the
  earlier record's entries for the positions it does not time itself, unless it finds one
  ambiguous. A record with an unknown `schema` is ignored, with a warning, as if there were none.
- **The same record times every other rate built on frame time**: the cell-number
  rate's size slope (below; also its time course in `growth_time_analysis` and the copy
  `single_cell_analysis` draws its coupling view with), `lineage_selection`'s population growth
  rate Λ, `growth_of`'s biomass-flux rate ([[Analysis Optical Flow]]) and `data_quality`'s recompute
  of the window rates; `aggregate` and `growth-database` take the hours of their time course from
  it too. Same rule, all or nothing, except that Λ needs only its window's two end frames timed
  (recorded times when both are, else the constant, which for Λ is
  `lineage_selection.time_between_images_min` first, [[Analysis Lineage Selection]] → *Config*); those stages read the record and never
  backfill it.
  The time-series x axis stays the frame number.
- **Which was used** is in each `*_jump_gate.json` sidecar under `frame_times`: `source`
  (`acquisition` or `constant`, with the `reason`), the median recorded interval, and how many
  intervals were off nominal by more than `IRREGULAR_INTERVAL_FRACTION` of it.
- **The guard.** `friendchip validate` and every `growth_analysis` run name each analysis window
  (split) that contains an interval off nominal by more than `IRREGULAR_INTERVAL_FRACTION` of it — positions that share the same odd
  frames are reported together. An experiment without splits is one window, the whole run. It is a warning, never a failure: the fit already uses the real
  times, but such a window is worth a look (a catch-up right at a split start is usually a reason
  to start the split later).

### The jump gate

A single frame-to-frame area change larger than `growth_analysis.max_step_growth_rate_per_hour`
(default **1.664 h⁻¹**, a 25-minute doubling) is treated as an artefact rather than biology.

It is **not** a division detector — lineage already ends a track at division and gives the
daughters new ids, so area never halves *within* a track. What the gate actually catches is
segmentation and tracking error: a mask absorbing or losing a neighbouring cell. Measured across
two co-cultures, over-gate steps split ~55/45 between area gains and losses — near-symmetric, which
is the signature of noise, not of growth.

The threshold is expressed **per hour, not per frame**. A flat per-frame threshold
(`0.2·ln2 ≈ 0.139` per *frame*) would silently tighten the biological ceiling as the acquisition
interval grew (25-minute doubling at 5-minute frames, but 100 minutes at 20 — inside the real
growth range). The default equals that per-frame constant exactly at 5-minute frames.

A step is measured **per frame of elapsed time**: the ln(area) change between two rows is divided by
their elapsed time in nominal frames — the recorded acquisition times when there are any (above), the
frame-number difference otherwise — so a delayed 10-minute cycle at a 5-minute nominal is not cut
for having twice the usual step, and a track that skips a frame (a missed segmentation) is not cut at
the gap unless its rate over the gap is itself over the ceiling. Two rows with the same frame number
have no elapsed time and are always cut, counted as `steps_nonincreasing_frame` in the
`*_jump_gate.json` sidecar.

#### Which figure shows which metric

Both rates get their own box-and-whisker figure, and each says so in its name, title and y-label:
`growth_rates_bw_positive_only_<scope>[_<split>].png` and `growth_rates_bw_all_windows_<scope>[_<split>].png`
(in `<scope>/plots/[<split>/]`), so
flat positive-only boxes are never read as the whole story while the signed rate carries the
effect. An experiment analysed by an older FriendChip version may hold a single un-tokened
`growth_rates_bw.png`, drawn from the positive-only rate. Nothing reads it: a `growth_analysis`
run deletes every `growth_rates_*.png` in each scope's `plots/` before drawing, so a re-run
replaces it there with the two tokened figures. A copy from before scopes, directly under
`Growth_rates_analysis/plots/`, is left in place.

#### What happens when it fires

| `truncate_at_jump` | Behaviour |
|---|---|
| `false` *(default)* | Split the track at the jump and keep **every** segment of at least `min_image_number` frames. |
| `true` | Keep only the segment before the first jump; discard the rest, and the whole track when that prefix is too short. |

> **`growth_analysis.truncate_at_jump` defaults to `false`.** Truncation has no biological reason behind it. Measured on one pair of
> acquisitions with `tracking.division_area_band` on: splitting keeps +27% to +39% of the
> prototroph's growth rows, moves the prototroph's mean by −2.3% and −0.7% on the two acquisitions
> against truncate, and changes no ANOVA or ordering; the auxotroph's post-jump segments read a
> few percent high on 3–5% of its rows. Truncate alone and the band alone are each a wash for
> coverage; together they roughly double the prototroph's windowed cell-frames.
>
> The trade-offs below hold either way — `false` recovers more tracks and keeps mother links
> intact — so choose per comparison set, and never mix the two policies within one.

The truncate policy is lossy: measured on two experiments, it discarded **4–56% of tracks
outright** (55–59% in a 25-frame split, where short tracks make the "first jump before frame 5"
rule bite hardest) and deleted rows that surviving rows still referenced, leaving **12–17% of
`trackID_mother` links pointing at tracks that no longer exist**. Splitting recovers **+24–35% of
tracks** and **+12–20% of windows** while moving no growth rate by more than 2.4% — the specific
growth rate of a merged mask is the same as a single cell's, which is why the numbers hold.

Existing configs store `truncate_at_jump` explicitly, so **an already-analysed experiment does not
change until you edit its config** and re-run. The recommendation is to set it to `false`
everywhere and re-run: the two policies give different row sets from identical data, so a
comparison that mixes them is the one genuinely wrong outcome. Prefer re-running a whole comparison
set over leaving half of it on the truncate policy.

Every `track_output_strack_updated.csv` is written with a
`track_output_strack_updated_jump_gate.json` sidecar recording the `policy` that produced it, the
gate value, and what the gate cost (`tracks_eligible` / `tracks_with_jump` /
`tracks_discarded_whole`). Check it when you are unsure which policy an existing output came from;
output from an older FriendChip version with no sidecar was written under the truncate policy.

#### How much it costs depends on the noise, not only on the threshold

The gate is a statement about **biology**: at its default it is faster than any cell in these
chambers grows. It says
nothing about how noisy the area series is, and that varies a great deal at a fixed gate. Measured
over **481 (position × channel × split) observations from 11 experiments**, the
frame-to-frame area noise (median |Δ ln area|) ranges **0.0099 to 0.1520 — a 15× swing** — against
a constant gate of 0.1386, and that ratio alone predicts the loss:

| gate ÷ noise | steps over gate (median) |
|---|---|
| < 2 | 26.2% |
| 2–3 | 16.0% |
| 3–4 | 10.3% |
| 4–5 | 7.6% |
| 5–7 | 1.3% |
| > 7 | 0.2% |

Spearman −0.973 pooled, and −0.86 … −0.98 *within every one of the 11 experiments*. So a high loss
rate is not by itself evidence of bad masks, and a low one is not evidence of good ones — read the
two together. **21% of observations sit below 2× their own noise median**, the worst at 0.91× —
the gate *below* the middle of the noise distribution. The sharpest case is a 29-frame `baseline`
split where the gate removed 25.6% and 26.8% of steps in its two independently segmented channels,
a match to a tenth of a percent that an artefact rate would not produce.

The sidecar records both numbers directly — `median_abs_dln_area` and
`gate_to_noise` — and the stage log line carries `gate/noise N.N`, so this is readable per output
without recomputing anything. Absence is `null`, never `0.0`.

Two practical consequences:

- **Compare `steps_over_gate`, not `tracks_discarded_whole`.** The discard fraction is not
  length-independent: a track is discarded only when no surviving segment fits a growth window, so
  a short split discards far more at identical step quality. A 29-frame split and a 401-frame one
  are not comparable on that number.
- **Measure before concluding.** `pixi run -e bioio python scripts/measure_jump_gate.py
  <experiment> --out <dir>` recomputes the gate from `track_output_strack.csv` (read-only, and
  asserted to agree with the runner exactly) and reports `median_abs_dln_area` and `gate_to_noise`
  beside the runner's own counters. It works on experiments processed **before** the sidecar
  existed, which is the only way to compare an old run against a current one without re-running the
  stage.
- **Below 2× its noise, the gate also biases a fast channel LOW.** On known synthetic truth (planted
  tracks, `growth_rate_all_windows` minus the planted rate): −0.003 / −0.021 / −0.161 /
  −0.224 h⁻¹ at `gate_to_noise` 8.1 / 3.8 / 1.7 / 0.9 — −32% at 1.7, a typical noise level for a
  fast-growing `baseline` split. Two parts: the windows that survive come from slower tracks (a fast
  track's upward noise crosses the gate more often), and inside a surviving segment the cut steps
  were the upward ones. A slow channel is not biased this way. The gate is kept as it is; read a
  fast channel's rate as low where its sidecar's `gate_to_noise` is under 2 — in the measured
  experiments a fast `baseline` split, not the slower `starvedDrug` one (~3.8).

#### `source_trackID` and `segment_index`

Splitting renumbers `trackID` per segment, so the per-cell tables carry two provenance columns:

- **`source_trackID`** — the original lineage track id. `trackID_mother` / `trackID_d1` /
  `trackID_d2` name *pre-split* tracks, so **anything walking the genealogy must key on this**;
  it resolves 100% of links, against 90–98% for the renumbered `trackID`. On a whole-movie tree
  both ids repeat in every split's table: group by the split as well when joining two splits'
  tables ([[Pipeline Stage Commands]] → `lineage`).
- **`segment_index`** — `0` is the segment before the first jump, `-1` a segment too short to
  keep. A later segment may describe a **merged mask**: its growth rate is still right, but it is
  not one cell.

`single_cell_analysis` and `data_quality` therefore restrict themselves to `segment_index == 0`
re-keyed to `source_trackID` — byte-for-byte the rows the truncate policy produces, so single-cell
identity, division timing and heritability are the same under either policy. `lineage_selection` is the
deliberate exception: it builds the whole lineage forest, so it reads **every** segment (a dropped
mother would turn her subtree into founders) and blanks the phenotype (growth rate, intensity) on
the rows after the first jump instead.

### The two trajectories: positive-only vs signed

For each cell at each window, the slope can be **positive** (growing) or **negative** (shrinking —
the cell's measured area is decreasing, e.g. under drug stress, lysis, or photodamage). FriendChip
carries **two** summaries side by side:

| Column | Definition | Captures |
|---|---|---|
| `growth_rate` | mean over **positive windows only** (rate ≥ 0 after rounding, see below) | how fast cells grow *when they grow* |
| `growth_rate_all_windows` | mean over **all windows** (positive *and* negative) | the **net** population growth, including stalled/shrinking cells |

Each window's rate is stored rounded to `WINDOW_RATE_DECIMALS` decimals (0.01 h⁻¹), as in the Image Analysis Applet, and the
positive-only mean keeps every window at or above zero after that rounding. A window whose true
rate is just below zero (above −0.005 h⁻¹) rounds to 0 and counts as a positive window with rate 0.
Measured: 4–6% of slow cells' windows round to exactly 0, which pulls the positive-only mean down
by 0.003–0.005 h⁻¹; the signed rate and the dose effects move by at most 0.001 h⁻¹.

These can tell very different stories. For example, under a drug a strain might have about 40% of
its growth windows **negative**:

- **positive-only** stays a flat ~0.08–0.12 h⁻¹ across doses — "the cells that grow, grow normally",
  and it **never drops to 50%**, so no IC50 is even definable.
- **signed (all-windows)** collapses to ~0.007 h⁻¹ under drug — the *net* effect, because most cells
  are stalled. This gives a half-inhibition dose inside the tested range.

**The positive-only filter biases growth upward, more so at high dose**, because it throws away
exactly the cells the drug is affecting. The signed metric is the honest measure of population-level
effect.

#### Empty vs arrested — `NaN` and `0.0` mean different things

Two cases look similar in the output and are deliberately distinguished:

| Situation | `growth_rate` | `growth_rate_all_windows` |
|---|---|---|
| Cells present, **every** window negative after rounding, −0.01 h⁻¹ or below (a fully-arrested colony) | `0.0` — the positive-only convention: no positive growth was observed | the real negative value |
| **No window at all** (an empty or unreadable track table, or every track shorter than the `min_image_number`-frame window) | `NaN` | `NaN` |

`NaN` means *absence of a measurement*, not zero growth. The statistics commands drop NaN rows with
a warning, so an empty position is excluded from group means and dose–response fits rather than
being counted as a genuine zero — which would exaggerate the apparent dose response. If a whole
position comes out NaN, the stage names it in its summary as having produced no data.

### Which one should I use?

**The signed `growth_rate_all_windows` is the headline.** Both are
still carried: the statistics default to both and run the signed metric first (the
`growth_significance` and `growth_model` stages through the `growth_significance.metric` config
key, the `growth-significance-multi` and `growth-model` commands through `--metric`), the
notebooks open on the signed metric, and a figure never labels the positive-only rate plain "Growth rate" — it reads "Growth rate,
positive windows only".

Why, measured on known truth (planted tracks through the real `growth_analysis`; slow channel,
planted rates U(−0.05, 0.10) h⁻¹, iid ln-area noise σ): the signed mean is off by −0.001 / +0.002 /
+0.003 / +0.021 h⁻¹ at σ 0.01 / 0.03 / 0.08 / 0.15, while the positive-only rate, against the planted
mean of the growing tracks, reads +0.005 / +0.057 / +0.177 / +0.307 h⁻¹ high. At σ 0.03 — a
typical noise level for a slow channel under the drug — that is **0.105 against a planted 0.048 h⁻¹, ×2.2**: dropping the windows that
noise pushes below zero keeps the upper tail, and it bites hardest where the true rate is small.

- Use **`growth_rate_all_windows` (signed)** when you care about the *net biological effect* of a
  treatment — dose–response, IC50/MIC, "did the drug work".
- Use **`growth_rate` (positive-only)** when you specifically want the growth physiology of the
  actively-growing subpopulation, *with two caveats*: it ignores the stalled fraction, and for a
  slow channel it is inflated by noise (above).

When a result surprises you, the first thing to check is **which trajectory you're looking at**.

### The biomass-weighted check

Both trajectories count **every cell-frame once**. A filament that holds the biomass of three
cells therefore counts as one cell, however much it grows. Beside each trajectory `growth_analysis`
writes its **biomass-weighted** twin: the same windows, each weighted by the cell's area at the
window's middle frame.

| Column | Twin of |
|---|---|
| `growth_rate_biomass_weighted_positive_only` | `growth_rate` |
| `growth_rate_biomass_weighted_all_windows` | `growth_rate_all_windows` |

Only the mean **within** a position changes. Positions are still weighted equally, then dates,
exactly as for the reported rate. The biomass-weighted rate is what a bulk measurement or
[[Analysis Optical Flow]] sees, and it cannot be moved by how the biomass is divided into cells.

**It is a check, not a replacement.** The reported rate stays the headline and keeps every name and
label it had. On a set of experiments measured under the drug, the two agreed to within
**0.007 h⁻¹** everywhere, dose effects included (for example +0.034 against +0.035 h⁻¹). So the
reported rate is safe, and the biomass-weighted rate is what shows it. Where they part by more than
**`BIOMASS_WEIGHTED_GAP_PER_HOUR`**, cell
size or filamentation is steering the reported rate for that position:

- `<scope>/plots/[<split>/]growth_rate_biomass_weighted_agreement_<scope>[_<split>].png`, in every
  scope `growth_analysis` writes, plots one against the other,
  one point per position × channel, with the identity line and a ±`BIOMASS_WEIGHTED_GAP_PER_HOUR` band, and plots the gap
  itself underneath. A point outside the band is named. A channel below `min_cells_per_frame` is drawn hollow, because its mean is not a
  replicate.
- `data_quality` names every position × channel outside the band as an **advisory**
  ([[Analysis Data Quality]]), except a channel below `min_cells_per_frame`, which it tabulates
  (`sparse: true`) and does not name. It never gates the verdict.
- `growth_model` makes a **second fit** on the biomass-weighted rate ([[Analysis Growth Model]]).
- Why the two differ is explained in the filamentation section of
  [[Analysis Single-Cell Physiology]].

The agreement figures are per position × channel, so a position the user declared excluded stays on them ([[Analysis Growth Analysis]] → *A position you exclude*).

`growth_significance` stays on the per-window rate. Its tests run on window samples, and a biomass
weight does not map onto them. The weighting applies at the position-summary level only.

The weighting is spelled out in full everywhere. Two shorter spellings are already taken:
`weighted_per_track_*` is the mean of the per-track medians weighted by each track's window count,
and `bw` is the box-and-whisker figure.

### The cell-number growth rate

Every rate above measures how fast cells **grow in size**. How fast their **number** grows is a
different quantity, and the two agree only while the mean cell size holds steady. Counting
divisions cannot give the number rate here. Recorded divisions over-count everywhere, and
validated ones still over-count (measured: by 1.1–1.6× under the drug and 1.1–1.8× in `starved`). So
`growth_analysis` measures it **without a single division call**. The number of cells is biomass ÷
mean cell size, so

> **d ln N/dt = (biomass-weighted rate) − d ln(mean cell area)/dt**

| Column | Meaning |
|---|---|
| `growth_rate_cell_number_all_windows` | the cell-number growth rate (h⁻¹) |
| `growth_rate_biomass_weighted_whole_channel` | the biomass-weighted rate it is built on: every window of the channel, **not proximity-filtered** |
| `mean_cell_area_log_slope` | d ln(mean cell area)/dt over the split (h⁻¹): the OLS slope of ln(total area ÷ cells) per frame against hours — the recorded acquisition hours when every frame is timed |
| `mean_cell_area_um2_start`, `mean_cell_area_um2_end` | the mean cell area (µm²) at the two ends of the split: the median of the first / last `min_image_number` frames |

The two new rates differ by exactly `mean_cell_area_log_slope`:

- **On the identity line**, the mean cell size held steady: the cells divide exactly as fast as they grow.
- **Above it**, they divide faster than they grow, and the cells shrink generation after generation.
  This is reductive division, for example after a nutrient is withdrawn at the start of `starved`.
- **Below it**, they grow without dividing: they are elongating.

It is computed over the **whole channel**, with every cell and every window. The mean cell area
needs every cell, so the biomass rate it pairs with must be unfiltered too. An interface scope
selects cells, so there `growth_rate_biomass_weighted_all_windows` averages only the selected
windows, and an interface scope never carries the cell-number rate. Compare the number rate with
`growth_rate_biomass_weighted_whole_channel`, never with an interface scope's
`growth_rate_biomass_weighted_all_windows`. The difference can be large: an interface scope
keeps only the cells near the partner, so where the cells elsewhere in the chamber grow slower its
rate can be more than twice the whole-channel rate. There is no positive-only version: a number
rate has no such counterpart.

How to read the difference:

- **Where the mean cell size barely moves** (`mean_cell_area_log_slope` near 0), the number rate
  and the biomass rate agree.
- **Where the cells change size with dose**, the dose effect in number terms differs from the
  biomass one by the difference in `mean_cell_area_log_slope` between the levels.
- **After a medium switch** (`starved`, say) the number rate can exceed the biomass rate while the
  cells divide down to a smaller size; check whether the excess sits in the first hours after the
  switch before quoting it for the whole split.

Where it appears:

- **`whole_chamber/plots/[<split>/]growth_rate_cell_number_agreement_whole_chamber[_<split>].png`**
  (whole chamber only) plots the whole-channel
  biomass rate (x) against the cell-number rate (y), one point per position × channel. The bottom
  row plots the gap (= −d ln(mean cell area)/dt) with each channel's **median** drawn as a line.
  - Read the median, not a single point. Over a short split one position's slope is noisy: on a
    `baseline` split of ~2 h, positions scatter ±0.03 h⁻¹.
  - Consecutive frames are strongly correlated, so a regression standard error would understate
    that noise 10–40×. No per-point error is drawn.
- **[[Analysis Growth Over Time]]** draws it frame by frame, with the whole-channel biomass rate
  dashed beside it (`…_cell_number_<split>`).
- **[[Analysis Single-Cell Physiology]]** divides the division counts by it, which checks how well
  those counts are calibrated.
- `growth_significance` and `growth_model` leave it out of `both`, their default, and the
  webapp's *Metric* menu does not offer it. `growth_significance.metric` (which both read) takes
  any `growth_data.csv` column, though, so naming `growth_rate_cell_number_all_windows` there in
  the config file runs both stages on it. Only the whole chamber's table carries the column,
  so on an interface scope both stages skip it with the reason: `growth_significance` with a
  warning, `growth_model` with exit code 0 and the reason in its report. On the
  whole chamber `growth_model` fails on a column the table lacks.
  `growth-significance-multi` tests it only when asked (`--metric
  growth_rate_cell_number_all_windows`, whole chamber only); `both` never includes it.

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
