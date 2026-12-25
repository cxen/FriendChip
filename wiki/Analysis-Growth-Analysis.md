# Analysis: Growth Analysis

> Task-first guide: [[Guide Read the Headline Result]].

**Stage:** `growth_analysis` · **Env:** `bioio` · **Output:** `Growth_rates_analysis/whole_chamber/`

`growth_analysis` turns the lineage tables into the experiment's growth table, `growth_data.csv`, and
draws the basic dose–response figures. Every later statistic reads this table.

## What you do with it

You have lineage tables for every position. You want each strain's growth rate at each level of the
grouping factor (usually the drug dose), in each split.

1. Run `proximity`, then `growth_analysis` ([[Analysis Stage Commands]]). `growth_analysis` writes one
   `growth_data.csv` per scope, with one row per position × channel and split (*Key output* below), and the
   figures below into `<scope>/plots/[<split>/]`.
2. Open the signed-rate figure, `growth_rates_all_windows_<scope>[_<split>].png`, in each scope. The
   whole-chamber scope holds every cell. An interface scope holds only the cells with enough of the
   partner strain nearby (*Scopes* below). [[Guide Read the Headline Result]] reads them in turn.
3. Read each split and each scope on its own. They are never pooled.
4. Before quoting a number, check that `data_quality` calls the experiment trustworthy
   ([[Analysis Data Quality]]).

## Reading the figures

Each figure is drawn once per scope and once per split. Its name ends with the scope, then the split; an
unsplit experiment has no split folder and no split in the name.

The first four files are the summary figures. They read the split's `growth_data.csv` rows, one per position × channel.
Their SD and box spread are therefore **across positions**, the replicates, not across cells. A position that a gate or
your own declaration leaves out is not in them (*A chamber too sparse to be a replicate*, *A pair leaves together* and
*A position you exclude* below).

| Figure | What it shows | How to read it |
|---|---|---|
| `growth_rates_all_windows_<scope>[_<split>].png` | Mean ± SD of the signed rate (`growth_rate_all_windows`) per level and channel | The figure to read first: how each strain's growth changes across the levels |
| `growth_rates_positive_only_<scope>[_<split>].png` | The same for the positive-only `growth_rate` | Always at or above the signed figure. A large gap between the two marks a stalled or shrinking subpopulation ([[Analysis Growth Rate Metric]]) |
| `growth_rates_bw_all_windows_<scope>[_<split>].png`, `growth_rates_bw_positive_only_<scope>[_<split>].png` | Box-and-whisker plots of the same two rates | The spread of the positions at a level, and any outlying position |
| `PosNN_sliding_window_distribution_whole_chamber[_<split>].png` | One position's histogram of its sliding-window rates, whole chamber only | What lies behind the position's mean: a negative tail, or two peaks |
| `growth_rate_biomass_weighted_agreement_<scope>[_<split>].png` | Top: the reported rate (x) against its biomass-weighted twin (y), one point per position × channel, one column per rate, with the identity line and a band of ±`BIOMASS_WEIGHTED_GAP_PER_HOUR`. Bottom: the gap, weighted − reported | Each point outside the band is named: there, cell size steers the reported rate. A hollow point is a channel too sparse to be a replicate. A thin line joins a name to its point when neighbours pushed the name away |
| `growth_rate_cell_number_agreement_whole_chamber[_<split>].png` | Top: the whole-channel biomass-weighted rate (x) against the cell-number rate (y), whole chamber only. Bottom: the gap, −d ln(mean cell area)/dt, with each channel's median as a line (the title gives the medians) | Above the identity line the cells divided faster than they grew; below it they elongated. Hollow points are sparse channels ([[Guide Growth Elongation and Division]]) |
| `partner_effect_<Channel>_<R>um_whole_chamber.png` | The partner slope β_partner with its 95% CI, one panel per split. `growth_radius_analysis` draws it from this stage's tables | Compare the sign and the trend across panels, never the heights: each panel has its own axis |

The interface figures `interface_<R>um` set the auxotroph's cells near the partner beside the prototroph's
whole population.

## How to interpret

1. **Look at the shape of the dose response.** A strain whose growth falls with the dose is being
   inhibited. A flat line means the dose does not change its growth. Compare the two channels.
2. **Compare the positive-only and the signed rate.** A gap between them marks a large stalled or
   shrinking subpopulation ([[Analysis Growth Rate Metric]]).
3. **Treat the table as the input to statistics, not the final word.** [[Analysis Growth Significance]]
   tests whether the differences are real, and [[Analysis Growth Model]] gives the IC50 and MIC.
4. **A split that follows a medium switch may not have one growth rate to report.** Each row is a mean
   over a whole split. A split that begins with a re-adaptation averages the transient with the steady
   state after it. Check before quoting the mean, and prefer the trajectory:
   [[Analysis Growth Over Time]] → *Reading a split that follows a medium switch*.
5. **The rate is a mean per cell-hour, not per cell.** Every window counts once, so a cell seen for 40
   frames weighs about four times as much as a cell seen for 10. Cells near the chamber's opening wash
   out soonest, and the mean leans toward deep cells that stay long. Read the number as what the
   average cell-hour in the chamber did. That quantity suits productivity and dose response, but it is
   not the average cell's rate. For the single-cell view, see [[Analysis Single-Cell Physiology]].

## Next step

- Which level differences are statistically real: [[Analysis Growth Significance]].
- The dose-response fit, IC50 and MIC: [[Analysis Growth Model]].
- How the rate moves within a split, and whether a split has one rate to report:
  [[Analysis Growth Over Time]].
- What the two rates measure, and the jump gate: [[Analysis Growth Rate Metric]].
- The whole reading, from the table to the main figure: [[Guide Read the Headline Result]].

## Background

### What question it answers

*What is each strain's growth rate in each position and split, over the whole chamber and among the cells
that have the other strain close by?*

[[Analysis Growth Rate Metric]] defines the rate. This stage adds the interface scopes, which select the
cell-frames with much of the partner nearby from the densities that `proximity` measures. For every scope it
writes one row per position × channel × split.

`partner_effect` asks a related question: *within a chamber, how does a window's growth rate change with the
amount of partner nearby, at fixed own-strain density and depth?* `growth_radius_analysis` writes it. It is
described here because it fits this stage's tables.

### Where the method comes from

| Method | Origin |
|---|---|
| Sliding-window rates and their per-position means | [[Analysis Growth Rate Metric]]; inherited from the Image Analysis Applet, on which FriendChip builds |
| Partner and own density as the occupied share of a disk around the cell, the cell itself left out of its own density | inherited from the Image Analysis Applet's density-proximity filter |
| One intercept per chamber, fitted by subtracting each chamber's mean (the within transform) | the Frisch–Waugh–Lovell theorem: Frisch & Waugh (1933), *Econometrica*; Lovell (1963), *J. Am. Stat. Assoc.* |
| Standard errors robust to correlation within a cluster (the sandwich estimator) | Liang & Zeger (1986), *Biometrika*; its use with fixed effects and few clusters is reviewed by Cameron & Miller (2015), *J. Hum. Resour.* |

### Why it is used here

- **Two co-cultured strains share one chamber.** How much of the other strain surrounds a cell varies from
  cell to cell and from frame to frame. The occupied share of a disk around the cell measures it for each
  cell-frame, from the masks alone.
- **The disk counts only its part inside the chamber.** A cell near the image edge is judged on what can be
  seen. Where the crop runs past a wall, the background there would read as empty chamber. Each disk therefore
  leaves out the margin past the measured back and side walls ([[Analysis Chamber Depth]] → *Anchoring to the
  back wall*). The opening side is never clipped.
- **A chamber has a single opening onto the medium channel.** Depth is a cell's distance from that opening,
  and local density partly encodes it. So `partner_effect` fits partner density, own density and depth together.
- **The rows of `partner_effect` are overlapping windows, many to a track.** They are not independent, and the standard
  errors are clustered by track. Each chamber gets its own intercept, because chambers differ in loading and in their
  place on the chip.
- **There is one number per position × channel × split.** Positions are the replicates of every per-level
  statistic, and the splits are successive media periods.

### The mathematics

**Notation:**

- s = the pixel size (µm/px); R = a distance from `growth_radius_analysis.distances_microns`
  (default 5 / 10 / 15 µm); r = R / s, the disk radius in pixels.
- ĉ = the cell's centroid, rounded to the nearest pixel; D = the pixels p of the chamber window
  with |p − ĉ|² ≤ r². The window is the frame less the whole pixels past each measured wall. A cell whose centroid
  lies a pixel past a wall is still measured, on its clipped disk.
- The masks are the two channels' tracked label stacks (`tracking_strack.h5`) on the same frame.
- θ_R = the interface cut at R, `growth_radius_analysis.interface_threshold` (default 0.1 / 0.2 / 0.3 at
  5 / 10 / 15 µm).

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

- The window means are those of [[Analysis Growth Rate Metric]].
- In `partner_effect`, gᵥ is the window's stored rate. Partner and own are the fractions on the window's middle
  row. Depth is the distance in µm from the chamber opening to the cell's centroid ([[Analysis Chamber Depth]]).
- A row with any non-finite value is dropped. The segments that the jump gate cuts from one track share a
  cluster.
- The slopes are per 0.1 of density and per 10 µm of depth, steps that lie inside the observed range.
- The fixed numbers in these formulas and in the text are module constants (*Constants*, under Reference).

### What it cannot tell you

- **An interface scope is a partner-rich subset, not a distance result.** The disks are nested: the 15 µm disk
  holds the 5 µm one. A trend from 5 to 15 µm cannot tell many far partners from few close ones. Read how growth
  depends on the amount and the distance of the partner from [[Analysis Interaction Model]]'s ℓ_s, the annulus
  sweep of [[Analysis Radius Correlation]] and `partner_effect`.
- **A fixed cut keeps different shares of differently mixed chambers.** Read `interface_kept_share` beside the
  rate when you compare replicates or auxotrophs.
- **`partner_effect` is a within-chamber association.** `partner_significant` says only that the interval
  excludes zero. Positions in one experiment share a medium supply and are technical replicates.
- **The interval of `partner_effect` does not cover everything.** A window rate spans `min_image_number` frames,
  but its partner density is the middle frame's, which pulls the slope toward zero. Mother and daughter tracks
  count as separate clusters.

## Reference

### Scopes: whole chamber and the interface

A **scope** says which cells a table or figure describes. Each scope has its own folder,
`Growth_rates_analysis/<scope>/`.

| Scope | Cells it holds |
|---|---|
| `whole_chamber/` | Every cell and every window, with no proximity filter |
| `interface_<R>um/` (the default interface view) | The **auxotroph's** cell-frames within R µm of the prototroph, beside the **prototroph over the whole chamber** |
| `interface_both_<R>um/` | Both strains' cell-frames within R µm of the other strain |

**The distances.** There is one pair of interface scopes per entry of
`growth_radius_analysis.distances_microns` (default 5 / 10 / 15 µm). `<R>` is the distance as written, with the
point spelled `p`: 7.5 µm gives `interface_7p5um/` and the density column `partner_fraction_7p5um`.

| `distances_microns` | Result |
|---|---|
| an empty list `[]` | no interface scope; `whole_chamber/` alone. It is the only way to turn the interface scopes off |
| the key absent, or not a list | 5 / 10 / 15 µm (a value that is not a list is named in one log warning) |
| an entry that is not a number above 0 | the entry is dropped, with one log warning |

**The cut.** A cell-frame is at the interface when the partner covers at least
`growth_radius_analysis.interface_threshold` of its disk. The default is one cut per distance, 0.1 / 0.2 / 0.3 at
5 / 10 / 15 µm. A wider disk reaches more of the partner, and these cuts keep roughly the closest quarter of the
cells at every distance. One number in the config means the same cut everywhere. A configured distance with no cut
is an error. A window belongs to the interface when the cell-frame it is stored on does.

**When an interface scope is not written:**

- **Monoculture:** no interface scope.
- **No prototroph and auxotroph pair** (a sheet or a `general.experiment_type` that declares `AuxAux` or an
  unknown type): `interface_both_<R>um` only, with the reason in `growth_scopes.json`.
- **`proximity` has not run:** none, and the run says so.

**What differs in an interface table.** It has the whole chamber's columns, with two exceptions:

- It lacks the cell-number and whole-channel rates, which need every cell of the chamber.
- It adds `interface_kept_share`.

`cells_per_frame_median` and the presence window still describe the whole channel, because they say whether the
chamber is a replicate. The interface summary figures and the biomass-weighted agreement figure carry a caption
naming the cells, such as "interface scope: cells within 5 µm of the partner; Prototroph: whole chamber". Its second
part is the strain `interface_<R>um` keeps whole. An `interface_both_<R>um` caption has none.

**Which strain is kept whole.** `interface_<R>um` keeps the prototroph whole, position by position, as the sample
sheet binds it. A plate whose positions swap the fluorophores keeps the right strain at each. A position the sheet
does not bind takes the prototroph that every bound co-culture position agrees on, or none when they disagree. The
declared experiment type applies only when the sheet binds no position at all.

#### `growth_scopes.json`

`Growth_rates_analysis/growth_scopes.json` records what the run wrote:

| Key | What it holds |
|---|---|
| `scopes_written`, `scopes_wanted`, `distances_um`, `interface_threshold` | The scopes, the distances and the cuts |
| `interface_prototroph` | The channel `interface_<R>um` keeps whole, or null with `interface_prototroph_reason`. It is null on a plate that swaps the fluorophores |
| `interface_prototroph_by_position` | Each position's own prototroph, or null for a position without a pair, which has no `interface_<R>um` rows |
| `positions_narrowed_to` | Present after a run over `--positions`. The growth tables then hold those positions alone, and `friendchip verify growth_analysis` says so until a run without the flag |
| `lineage_tables` | Each lineage table the growth tables were pooled from, with its fingerprint. Once one is rebuilt, `growth_significance` and `growth_model` refuse the old tables, run and verify, with "re-run growth_analysis" |

The record covers every position the config selects. `growth_time_analysis` and `growth_depth_analysis` select the
interface cells by it. The verifier checks exactly these scopes, and it reports the run stale when the distances
or the prototroph changed.

**A scope directory the run no longer produces is removed**, with everything later stages wrote in it. That
happens when the experiment type or a distance changes. The verifier refuses one left behind.

### What it computes

For every tracked cell the stage takes the growth rate from the ln(area) trajectory
([[Analysis Growth Rate Metric]]). It then averages the windows of each position, channel and split.

#### Co-culture and monoculture

A two-strain co-culture gives one row per channel, position and split. A **monoculture** (one strain channel) is
fully supported: the stage reads whichever channels are present and fails a position only when it has none.

#### Which channels a growth analysis reads

Every growth stage reads `Tracking/PosNN/<channel>/`. The channels are resolved in this order:

1. `channels.selected`, narrowed by a stage's own `channels` setting where it has one. With nothing selected, the
   default pair `GFP` + `mCherry`.
2. The transmitted-light channels (`Phase`, `Brightfield`, …) are left out, because they hold no strain on a
   co-culture. When that would leave nothing, the selection stands: on a label-free experiment the strain channel
   is `Phase`.
3. The sample sheet removes a channel its species column declares absent at **every** selected position. The log
   says so in one line: *"mCherry: declared absent by the sample sheet on every selected position — skipping its
   outputs"*. A plate that mixes co-cultures and monocultures keeps both channels, as does a position for which
   the sheet names no channel. When the sheet would drop every channel, the config's channels stand.

Two settings change what a channel is:

- **One strain has no fluorescence** (`acquisition.nonfluorescent_strain`): the analyses read the labelled
  strain's channel and `NonFluor`, the other strain ([[Segmentation and Identity]] → *One strain with no
  fluorescence*).
- **Fluorescence is a measurement** (`acquisition.fluorescence_is_expression`): no fluorescence channel is a strain,
  and the strain channel is `Phase` ([[Analysis Reporter Expression]]).

`GFP`, then `mCherry`, come first whatever their order in the config, then any other channel in config order.
Figures list channels by cell type. Which channel is the prototroph comes from the sample sheet, never from a
channel's name or place in the list.

**Stages that need two channels.** `growth_radius_analysis` and `growth_radius_movies` end with exit code 0 and a
reason when the experiment declares one strain channel: in the sheet's species column where it names a channel at
every selected position, else in `channels.selected`. With no selection and a sheet that does not settle it, they
fail. `interaction_model` reads no declaration: it skips with exit code 0 when no position holds tracked cells in
two strain channels.

**Colours and names.** Each strain takes its cell type's colour from the sample sheet, or from the declared
experiment type. A channel that neither describes takes its fluorophore's colour. Two cases differ:

| Case | Colour |
|---|---|
| `Phase` is the only growth channel (a label-free or reporter experiment) | The Movies tab's colour for the first selected fluorescence channel (on a reporter experiment, the first reporter), or light blue (`#6FA8DC`) with no fluorescence channel. The per-position histogram and the summary figures name the channel `Phase` |
| A reporter's own lines, under `acquisition.fluorescence_is_expression` | The reporter's movie colour, not the sheet's |

Grey is `Phase` drawn as the chamber average beside two coloured strains. A co-culture's colours do not follow the
Movies tab.

`growth_movies` draws a monoculture too, from whichever channel it has.

### Key output: `whole_chamber/growth_data.csv`

One row per position × channel × split. Each interface scope has its own `growth_data.csv`.

| Column | Meaning |
|---|---|
| `position`, `position_label`, `channel` | The position's number, its name (`Pos02`, or `Pos02-02` for a chamber cut from an image) and the strain channel |
| `split_label`, `split_descriptor` | The split as the output files spell it; blank on an unsplit experiment |
| `growth_rate_all_windows` | The signed growth rate (h⁻¹), the one to read first ([[Analysis Growth Rate Metric]] → *Which one should I use?*) |
| `growth_rate` | The positive-only growth rate (h⁻¹). It reads a slow channel high |
| `growth_rate_biomass_weighted_positive_only`, `growth_rate_biomass_weighted_all_windows` | The same two means, each window weighted by the cell's area on its middle frame: a check on cell size ([[Analysis Growth Rate Metric]] → *The biomass-weighted check*). NaN when the lineage table has no `area` column |
| `growth_rate_cell_number_all_windows` | The cell-number growth rate, d ln N/dt, without counting divisions: `growth_rate_biomass_weighted_whole_channel` − `mean_cell_area_log_slope` ([[Analysis Growth Rate Metric]] → *The cell-number growth rate*). Whole chamber only |
| `growth_rate_biomass_weighted_whole_channel` | The biomass-weighted rate over every window of the channel, the one to compare the cell-number rate with. Whole chamber only |
| `mean_cell_area_log_slope`, `mean_cell_area_um2_start`, `mean_cell_area_um2_end` | The drift of the mean cell area over the split (h⁻¹, OLS on ln), and that area (µm²) at the two ends |
| `cells_per_frame_median` | The median number of tracked cells per frame, over the frames holding at least one. The sparse gate reads it |
| `declared_excluded`, `declared_exclusion_reason` | Your exclusion of the row's position and its reason; `False` and blank when there is none |
| `interface_kept_share` | Interface tables only: the share of the row's cell-frames the interface cut kept; 1.0 on the prototroph's row of `interface_<R>um`, which is not selected |
| `present_first_frame`, `present_last_frame`, `present_n_frames` | The presence window (below) |
| `shared_disturbance_window_share` | The share of the row's windows that hold a shared disturbance (*Windows that hold a shared disturbance* below). `0` does not rule out a jolt in this chamber alone. NaN when nobody could look |
| `growth_rate_without_shared_disturbance`, `growth_rate_all_windows_without_shared_disturbance` | The two rates without those windows, a check beside the reported rate. Equal to it when no window holds one; NaN when no window is left, or nobody could look |
| `per_track_positive`, `per_track_signed`, `weighted_per_track_positive`, `weighted_per_track_signed`, `n_tracks` | For comparison only: the mean over tracks of each track's median window rate, the same medians weighted by each track's window count, and the number of tracks with a finite window. A track that the jump gate cut counts once, over all its pieces |

**The presence window** says from which frame to which a strain was there, for example when an auxotroph washed
out. The tracked-cell count is smoothed by a centred rolling median over `PRESENCE_SMOOTHING_FRAMES` frames, a
frame without cells counting 0 and the window narrowing at the ends of the split. The first and last frames where
the smoothed count is at least `MIN_CORROBORATED_CELLS` are the window's ends. `present_n_frames` counts the frames
that qualify, and can be less than last − first + 1. One odd frame does not move the window.

The table has no dose or level column. Readers join the level by position from the sample sheet, as in
`factors.csv` / `factors.json` ([[Experiment Factors]]).

**With splits**, the stage writes one `growth_data_<split>.csv` per split and then builds the combined
`growth_data.csv`, on every run. The combined table holds exactly the splits this run produced. Other files that
match `growth_data_*.csv` (a renamed split, a split you no longer select) stay on disk, are not merged in, and are
named in the message and in `details.growth_data_files_not_current`.

#### `track_output_strack_updated.csv`

The per-cell table, written into each channel's `lineage/` folder. It holds every column of lineage's
`track_output_strack.csv`, for the rows the jump gate kept and whose centre lies inside the chamber, sorted by
`trackID`, then `frame`. It adds:

| Column | Meaning |
|---|---|
| `source_trackID`, `segment_index` | The original track, and which segment of it the jump gate cut ([[Analysis Growth Rate Metric]] → *`source_trackID` and `segment_index`*) |
| `growth_rate_sliding_window` | One window's rate (h⁻¹): the OLS slope of ln(area) on time over `min_image_number` consecutive rows of a track, rounded to `WINDOW_RATE_DECIMALS` decimals (0.01 h⁻¹). It stands on the window's **middle row**, the later of the two for an even window. Blank on every other row, and for a window below `rsquared_threshold` |
| `r_squared`, `rmse` | The same window's fit: R² (rounded to `R_SQUARED_DECIMALS` decimals; 0 when the area does not change) and the residual standard error in ln(area) (not rounded; NaN for a 2-frame window) |
| `growth_rate_perHour` | The median of the track's unrounded window rates (h⁻¹), rounded like them, on every row of a track whose median is ≥ 0. Blank on other tracks |
| `growth_rate_perHour_neg` | The same for a track whose median is negative. The column exists only when there is one |
| `shared_disturbance_frames` | The shared disturbances the window on this row holds (`40`, or `40;41`). Blank when it holds none or the row has no window; `not assessed` when nobody could look |

After a jump-gate cut, each kept segment has its own `trackID` and counts as a track in these columns. The rate and
fit columns are absent when no window of the table could be fitted. `growth_data.csv` is built from the rounded
`growth_rate_sliding_window` values.

#### Windows that hold a shared disturbance

When a syringe is swapped or the focus moves, the cells of every chamber can change size between one frame and the
next. Each window across that jump fits a slope through it. `growth_analysis` finds those frames and says which
windows hold one. **Nothing is dropped and no rate changes.**

**A shared disturbance** is a frame where at least `DISTURBANCE_SHARE` of the positions jump at once, and at least
`DISTURBANCE_MIN_POSITIONS` of them (all of them when there are fewer). With two to four positions the rule is
therefore stricter than half: three of four, three of three, two of two. With one position, its own jumps decide.
The search is [[Analysis Data Quality]]'s (*Medium switches and steady state*), and both stages name the
same frames. It asks every selected position, also under `--positions` and `--test`.

How to read the label:

- **No label means that no shared disturbance was found, not that the chamber was still.** A jolt in one or two
  chambers of many is not marked.
- **The label says that sizes jumped, not why.** A jolt of the focus is no growth. But the jump can also be the
  cells' answer to a new medium. When growth stops at once in every chamber, cells go on dividing and the median
  cell gets smaller with no cell having shrunk. The windows there hold a real change of growth, and the rate
  without them leaves it out. Look at the frames, or at the elongation in `data_quality`'s medium-switch figure,
  before you prefer one rate.
- **A window holds the disturbance at frame *f* when its track has a row on both *f* − 1 and *f* inside the
  window.** A window that starts at *f* or ends at *f* − 1 does not. Nor does any window of a cell that the jump
  gate cut at *f*.
- **`not assessed`** means that nobody could look. Either no lineage table is readable, or one position's table
  could not be read, or no position has enough consecutive frames to tell a jump from its usual changes. The three
  columns of `growth_data.csv` are then NaN, and the message and `details.shared_disturbances` give the reason.

`Growth_rates_analysis/shared_disturbances.json` records the search. `evaluated` is false, with
the `reason`, when the search could not be made. The file lists the `frames`, the `disturbances` with how many
positions jumped and in which signal, the positions and tables read, and the `rule`. It is reused while those
are unchanged, and made again otherwise or under `--force`. [[Analysis Growth Over Time]] shades its frames.
`data_quality` and `friendchip status` count the labelled windows per split and position. Every scope's `growth_data.csv` has the three columns, over its own windows.

#### A chamber too sparse to be a replicate

A position with a handful of cells of one strain still gives a growth rate, and the rate can move a level's mean on
its own. `n_tracks` does not show the problem, because one cell re-tracked over and over makes many tracks.

**`growth_analysis.min_cells_per_frame`** (Pipeline Settings → Growth analysis → *Min cells / frame*; default 20,
`0` = off) is the gate. A position × channel whose `cells_per_frame_median` is below it:

- **stays** in `growth_data.csv` and in every per-position output;
- **leaves** every per-level statistic, fit and summary figure, in this stage's `plots/` and in every stage that
  compares levels: `growth_significance`, `growth_model`, `growth-significance-multi`, `growth_time_analysis`,
  `growth_depth_analysis`, `growth_radius_analysis` (with `partner_effect`), `interaction_model`,
  `lineage_selection` and `single_cell_analysis`.

The three notebooks apply the gate too, and the warehouse flags the row `below_min_cells`.

Every stage names what it left out in its log and message. The report key is `details.excluded_sparse_channels` for
`growth_significance`, `details.sparse_channels_excluded` for `growth_model` and `details.sparse_excluded` for the
other later stages.

When the gate cannot run, the stage says so once per split, in its log and in `details.sparse_gate_notes` (keyed by
split, `root` when unsplit). The entry starts `sparse-channel gate:`.

#### A pair leaves together, and the gain is also read at a stricter count

**In a dose split, a prototroph + auxotroph position whose either strain is below `min_cells_per_frame` leaves every
level statistic for both strains.** Its rows and per-position outputs stay.

| Question | Answer |
|---|---|
| Which positions pair? | Exactly one prototroph and at least one auxotroph, by the sample sheet's `Culture`, never by the fluorophore. Two auxotrophs and a monoculture never couple |
| Which splits? | Only those in `analysis.factors.dose_splits`, whatever their names. An empty list means unknown, never "no dose": the coupling is **not applied**, and every stage that gates says so once per split |
| Where is that said? | In the log and in `details.sparse_gate_notes`, in an entry starting `coupled gate not applied:`. `growth-significance-multi` returns it in its result |
| An unsplit experiment? | Its table counts as a dose table when `dose_splits` lists any split, as do its rows in an aggregate (stamped `dose_split`) |
| What does each chamber read as? | Declared, if you excluded it. Sparse, if its own count is below the gate. **Coupled**, if only its partner is below. Two strains below the gate are both sparse |
| Where are the coupled ones named? | `details.coupled_excluded` in every stage that gates, `coupled_excluded` on `single_cell_analysis`' per-position rows, `partner_below_min_cells` in the warehouse |
| No row for the partner? | The position is kept: no count is not an empty chamber |
| `interaction_model`? | A coupled position leaves whole, donors included. A lone sparse strain where no pair is coupled stays a donor to its partner |
| The sheet changed? | `growth_analysis` rewrites `cell_identity.json` from the sheet at the start of a run and judges every figure, flag and count of that run by it |

**On the figures.** The foot line of a per-level figure names the chambers its own split left out, the declared ones
first, for example `Pos02, Pos06 left out of the level statistics: below 20 cells per frame`. The number is the
gate's own setting. A chamber that left with its partner reads `below 20 cells per frame, with its partner`.

- Consecutive positions read as a range, and entries are separated by `;`. A study figure names the acquisition
  too (`20250101/scope1/Pos02`).
- On a narrow figure the reasons go first, then the line ends `; and N more`. The stage's `details` hold the full
  list.
- The partner-effect figure names the split in the reason where the line has room (`... in starveddrug`).

**Stale results.** Stage records hold `partner_gate` and the splits it covers where a pair is bound and a dose split
declared. `growth_model` and `growth_significance` keep no such record. `friendchip status` finds their stale
results: it warns about a stage whose report lacks `coupled_excluded`, with its exit code unchanged. It judges from
`Growth_rates_analysis/cell_identity.json`, not from the live sheet. See *Stages to re-run* in `CHANGELOG.md`.

**The stricter count.** A baseline-relative result divides by the level-0 mean, which a chamber just above the gate
can move. The same rows are therefore also counted at **`SENSITIVITY_MIN_CELLS`** cells per frame, with the pairing,
as extra columns. No chamber leaves an estimate, fit, test or figure for it.

| Table | Extra columns |
|---|---|
| `norm_summary_*.csv` (`growth-significance-multi`) | `min_cells_gate`, `min_cells_gate_sensitivity`, and on its per-level `ALL` rows the level mean, n and per-dose ratio test at that count (`*_min_cells_40`) |
| the normalised `significance_summary_*.csv` (`growth_significance`) | the level-0 baseline and the level mean at that count |
| `greulich_model_results*.csv` | the dose-0 baseline at the gate and at `SENSITIVITY_MIN_CELLS` (`baseline_level0`, `baseline_level0_min_cells_40`) |

A normalised figure whose baseline moves at that count says so in one line. A categorical axis has no baseline and
gets no such columns, nor does a gate already set to `SENSITIVITY_MIN_CELLS` or more.

#### A position you exclude, with a reason

A chamber can hold enough cells and still not be a replicate: an aberrant technical replicate that you investigated
and set aside. Declare it in **`growth_analysis.excluded_positions`**, with the reason, which is **required**
(Pipeline Settings → Growth analysis → *Excluded positions*, one `Pos02: reason` per line):

```json
"growth_analysis": {
  "excluded_positions": [
    {"position": "Pos02", "reason": "aberrant technical replicate"}
  ]
}
```

**What stays.** Every stage still processes the position. Its tables, figures and movies are written as for any
other, and its `growth_data.csv` rows are flagged. `data_quality` checks it like every position.

**What it leaves.** Everything a sparse chamber leaves, for **both strains** and whatever its count: every per-level
or pooled statistic, fit, test and summary figure.

- `growth_model` leaves it out of the level-0 baseline too, and `interaction_model` drops it as receiver and as
  donor.
- `single_cell_analysis` flags its per-position rows `declared_excluded`, and `lineage_selection` counts it in
  `n_positions_excluded_declared`.
- Across experiments, `growth-significance-multi` and the study's Greulich fit leave it out.

**Where it is named, with its reason:**

| Place | How |
|---|---|
| Every stage's log, message and `details.declared_excluded` | `{"Pos02": "<reason>"}`, apart from the sparse list |
| The foot of every per-level figure (never a per-position one) | *Pos02 left out (declared exclusion): <reason>*. Positions sharing a reason share an entry (*Pos01, Pos03, Pos11-15 left out…*). The reason is dropped where the line is too short |
| The cross-experiment table and the warehouse | `declared_excluded` and `declared_exclusion_reason`, from each member's current declaration, and `experiments.excluded_positions` |
| The three notebooks | Left out when the table is read, and said on the page |
| `friendchip status` | Lists it, and names any stage that last ran under another declaration |

**What is refused.** Every stage refuses a blank reason, a position named twice, and a position that
`positions.selected` does not hold. When `positions.selected` is empty, a position with no `PosNN` folder under the
TIFF directory (`paths.tiff_directory`, default `Tiff/`) or `Tracking/` gives a log warning instead
([[CLI Common Flags]]).

**An image cut into chambers.** An entry naming the image excludes each of its selected chambers, also one you
select later. A chamber's own entry wins. With `positions.selected` empty, every chamber counts as selected. An image
none of whose chambers is selected is refused by the image's own name. The log says *Pos02 is cut into chambers, so
its entry excludes Pos02-01, Pos02-02*, with the reason, and names the chambers it skips as not selected. One line
per chamber with the same reasons means the same thing, and makes no record stale.
`acquisition.reporter_excluded_positions` reads an image the same way.

Re-run the analysis stages after changing the list. A stage that records its settings reads stale until you do.

#### Restricting to some splits

**`growth_analysis.selected_splits`** (Pipeline Settings → Growth analysis → *Restrict to splits*, comma-separated
split names) limits the growth tables to those splits. Blank or `null`, the default, means every split.

- **In the config file** the value is a JSON list (`["starvedDrug"]`). Any other value, a comma-separated string
  included, means every split, and the log names the key and the value once. The webapp's **Save Raw JSON** refuses
  such a value.
- **How a name is matched.** Write it as in the splits table (Pipeline Settings → *Timelapse splits*,
  `splits.split_ranges` in the config). Case and separators are ignored, a hyphen inside a name included:
  `starveddrug`, `starved_drug` and `starved-drug` all find `starvedDrug`. A sign must match: `-CA`, `+CA` and
  `CA` are three splits.
- **The token in an output file name is a valid entry.** A split `starved Drug` writes files ending
  `_starved-drug`, and `starved-drug` finds it.
- **A name that matches no folder** is named in the log (`Requested splits … not found for <channel> under …`), and
  that split gives no table.
- **`Root (no splits)`** names an unsplit run. It is refused once `splits.split_ranges` declares a split, because one
  rate over the whole movie would mix the media.

`proximity` and `growth_depth_analysis` read the same list. `growth_time_analysis` and `growth_radius_analysis` each
have their own (`growth_time_analysis.selected_splits`, `growth_radius_analysis.selected_splits`). Tracking and
lineage always cover every split. A restriction only drops tables; it never merges splits.

**With the list blank**, every declared split is fitted, and every split folder on disk when the config declares none.
Folders of splits the config no longer declares are named, not fitted, and put no row in `growth_data.csv`:
[[Analysis Stage Commands]] → *Which split folders a stage reads*.

#### Partner and own density come from the `proximity` stage

The densities are in `proximity_strack.csv` beside each channel's lineage outputs, as `partner_fraction_<R>um` and
`own_fraction_<R>um` ([[Analysis Stage Commands]] → `proximity`). `growth_analysis` copies no density column into
`track_output_strack_updated.csv`. To join the two tables yourself, use `source_trackID` and `frame`: the jump gate
renumbers `trackID`.

#### `split_provenance.json`: why each split starts where it does

`Growth_rates_analysis/split_provenance.json` has one entry per declared split: its `name`, its `range`,
`frames_skipped_before` and a `rationale`.

- `frames_skipped_before` is the number of frames between the previous split's end and this split's start, for
  example a settling cut after a medium switch. `0` means that the splits touch. `null` stands on the first split.
- `rationale` is your own text, from `splits.rationales`. The webapp has no field for it: edit the config file.
  `null` means that no reason was given.

```json
"splits": {
  "rationales": {"starved": "settling cut after the re-adaptation, measured with measure_split_settling.py"}
}
```

No stage reads the file back. It is deleted with the outputs it describes.

### Plots it produces

*Reading the figures* above lists the figures. All of them except `partner_effect_…` sit in
`Growth_rates_analysis/<scope>/plots/[<split>/]`, and no other stage writes there. The normalised figures are
`growth_model`'s, in `<scope>/growth_model/<split>/`.

Every figure, and the table below, is cleared before it is drawn again. One on disk is therefore this run's.

`sliding_window_distribution_whole_chamber[_<split>].csv` holds the data of the per-position histograms, whole
chamber only, one row per bin of each position × channel:

| Column | Meaning |
|---|---|
| `position`, `position_label` | The position's number and its name (`Pos04-02` for a chamber) |
| `bin_left`, `bin_right` | The bin's edges |
| `n_positive`, `n_negative` | The rates ≥ 0 and below 0 in the bin |
| `n_rates`, `mean`, `min`, `max` | The channel's values over the split, repeated on each row |

The notebook's *One position's sliding windows* view draws the histogram from it ([[Command explore]]).

**On a plate that mixes orientations** (the prototroph on one channel at some positions and on the other at others)
the figures over positions draw one series per channel **and cell type**: `Prototroph (GFP)`, `Auxotroph (GFP)`.
Each takes its cell type's colour, the second channel with the same cell type in a darker shade. A position the
sheet does not bind is drawn apart, as `GFP (role not declared)`. The file names are the same on every plate.

#### The biomass-weighted agreement figure

`growth_rate_biomass_weighted_agreement_<scope>[_<split>].png` is drawn in every scope, interface scopes included.
The verifier requires it wherever `growth_data.csv` has the biomass-weighted columns.

#### The cell-number agreement figure

`growth_rate_cell_number_agreement_whole_chamber[_<split>].png` is drawn in the whole chamber only, because a number
rate needs every cell. The verifier requires it wherever the columns exist. How to use the two agreement figures
together on cells that filament or divide oddly: [[Guide Growth Elongation and Division]].

### Related output: `whole_chamber/radius_analysis/partner_effect_<R>um_whole_chamber.csv`

**`growth_radius_analysis` writes this table**; running `growth_analysis` alone does not refresh it. It answers a
question `growth_data.csv` cannot: does the association with the partner survive adjusting for the cell's own strain
and for depth?

There is one table per distance, `Growth_rates_analysis/whole_chamber/radius_analysis/partner_effect_<R>um_whole_chamber.csv`,
with **one row per (split, channel, level)**. The split is a column, not a folder: you can compare one channel
across the splits. The `explore` notebook's **Partner Effect** tab draws it per split ([[Command explore]]). Its
record, `_partner_effect_job.json`, stands beside it, and the verifier checks the record against disk.

The model, fitted per row over **every** window of the whole chamber, is

```
growth = b0[chamber] + b_partner·partner_fraction_<R>um + b_own·own_fraction_<R>um + b_depth·depth_um
```

- **Units.** `b_partner` and `b_own` are per `_DENSITY_SCALE` of density, `b_depth` per `_DEPTH_SCALE` µm.
- **`b0[chamber]`** is one intercept per chamber, so `b_partner` is the association **within** a chamber. A chamber
  whose growth and partner density are both high for another reason cannot make it.
- **The interval** is clustered by track, the original track before any jump-gate cut.
- **All three slopes are results.** `b_partner` is the effect of the other strain nearby, `b_own` of the cell's own
  strain, `b_depth` of the distance from the opening.
- **Do not quote `intercept`.** It is the growth predicted at the mouth, at zero partner and own density. The mouth
  lies outside the imaged crop, and the value is an extrapolation.
- **Left out of every fit:** a chamber below `growth_analysis.min_cells_per_frame` in that split, a coupled pair and
  a declared position. A table without `proximity_strack.csv` is named in the log and not fitted.

| Column | Meaning |
|---|---|
| `split`, `channel`, `level`, `distance_um` | The group. `channel` is `<channel>-<CellType>` (`GFP-Prototroph`, `GFP-Auxotroph`) where one channel carries two cell types on the plate. `level` reads `Cm 12` on a `Cm` axis and the bare level on any other (`37`, a medium's name). Rows run in numeric order when the levels are numbers, text levels after them in alphabetical order |
| `axis_factor` | The factor `level` belongs to (`Cm`, `Medium`, `Antibiotic_uM`, …) |
| `level_applies` | `1`, `0` or **blank** (below) |
| `n_rows`, `n` | Rows in the group, and rows the fit used (non-finite ones dropped) |
| `b_partner`, `b_partner_se`, `ci95_lo`, `ci95_hi` | The adjusted partner effect, its SE and its interval, ± t(`n_tracks` − 1)·SE |
| `b_own`, `b_own_se`, `b_depth`, `b_depth_se` | The slopes on own density and on depth |
| `r_squared`, `intercept` | The share of the variance around each chamber's mean that the three terms explain, and the average chamber's baseline |
| `n_positions`, `n_tracks` | The chambers and the tracks in the fit |
| `se_method` | `chamber_fixed_effects_cr1_track`: clustered, as above. `chamber_fixed_effects_iid`: the rows come from a single track, the interval is ± 1.96·SE and too narrow, and `n_tracks` is 0. Blank: no SE could be computed |
| `vif`, `vif_unreliable` | The variance inflation on the partner term, within chambers; 1 at or above `_VIF_UNRELIABLE` |
| `partner_significant` | 1 when the 95% CI excludes zero (descriptive, not inference) |

**Read `vif` before you quote a `b_partner`.** In a packed chamber, more partner means less of the own strain, and the
two terms can be nearly redundant. Below about 5 the slope is trustworthy. Where `vif_unreliable` is 1, quote only the
**sign** and how it moves across splits.

**`level_applies`.** A level means nothing in a split that never received the treatment. There, the differences between
levels are differences between positions, a useful measure of the noise. Name the treated splits in
**`analysis.factors.dose_splits`** (webapp → Pipeline Settings → *Dose applied in splits*). The column is then `1` in
those splits and `0` in the others. Blank means **unknown**, because no split is declared; FriendChip never infers the
answer from a split's name.

**No grouping factor** (`group_by: "none"`, or a sheet in which nothing varies): one fit per (split, channel,
distance), with `level` = `all`, `axis_factor` = `Pooled`, *All positions* on the x axis and `level_applies` always
blank. A missing sample sheet or an unresolved `group_by: "auto"` leaves the table unfitted, and the log says which.

**A group that cannot be fitted** (too few rows, a predictor that does not vary, exact collinearity) is still a row.
Its estimates, SEs, interval, `r_squared`, `intercept` and `vif` are NaN. But `partner_significant` and `n_tracks` are
0, `se_method` is blank and `vif_unreliable` is 1. Keep the rows with a finite `b_partner` to read fitted groups only.

**When the table reads stale.** The record holds the sparse threshold, the declared dose splits (or that the axis is
pooled) and the grouping factor. A change to any of them makes the table stale until the stage runs again. A run with
no usable group removes the earlier `partner_effect*` tables and figures.

#### `partner_effect_<Channel>_<R>um_whole_chamber.png`

β_partner with its 95% CI, one panel per split, one figure per channel and distance. The levels are not joined by a
line, because the axis may be **categorical**. **The panels are autoscaled independently**, and a figure with more than
one panel says so. Compare **sign and trend** across panels, not heights.

### Refitting or reusing the window fits

**`growth_analysis.calculate_growth`** (webapp: *Recalculate growth rates*; default `true`) refits every table on
every run. Set it to `false` to save time. A run then reuses a table only when all of these hold, and refits it
otherwise:

- its record matches the current settings;
- the raw table has not changed since, for example by a re-run of `lineage`;
- the fitted table is the one the record describes.

`--force` refits everything. `window_fits` in the stage report says how many tables were reused, and why each of the
others was refitted.

Three files stand together in each channel's `lineage/` folder:

| File | What it holds |
|---|---|
| `track_output_strack_updated.csv` | The fitted table, which every later stage reads |
| `_growth_fit_job.json` | What it was fitted with: `min_image_number`, `rsquared_threshold`, `max_step_growth_rate_per_hour`, `truncate_at_jump`, the pixel size, `time_between_images_min`, the position's recorded acquisition times, the shared disturbances and, where the crop runs past a measured wall, the chamber's bounds. Also fingerprints of the raw and the fitted table |
| `track_output_strack_updated_jump_gate.json` | The jump gate's policy, value and cost ([[Analysis Growth Rate Metric]] → *The jump gate*), and what was left outside the chamber |

`calculate_growth` and `truncate_at_jump` take `true` or `false`, unquoted. A quoted `"false"`, a `0` or a `1` is
refused by the run (rc=1), by `verify` and by `plan`, each naming the key. A missing key or `null` takes the default.

`friendchip plan` counts the reuses before a run ([[Command validate plan verify]]). It leaves the count out, with a
note, when the answer would mean opening large files: while `Tiff/_frame_times.json` is missing, or while
`shared_disturbances.json` is absent or not current. `--count-all` counts anyway. One real run writes both files.

#### Rows outside the chamber

You may draw a crop with a margin past the chamber's walls, so the cells against a wall are not lost at the crop's edge
([[Guide Draw Crop and Stabilisation Rectangles]]). The margin holds no cells, but segmentation finds objects in it:
wall texture, the bright halo under the last row of cells, fragments in the dark band past the wall.

**The window fit leaves out every row whose centre lies past a measured wall.** The centre is the centroid, rounded to
its pixel. The walls are measured from the images ([[Analysis Chamber Depth]] → *Anchoring to the back wall*), and a
real run measures any position without a current record.

- **`track_output_strack_updated.csv` never has the row**. Every stage that reads it sees only cells of the chamber.
  The lineage stage's own table and the label stacks stay as they were. The searches for shared disturbances and medium
  switches leave the same rows out.
- **A track is broken where a row was left out**, as at a jump: no window spans the gap. The step across it is not
  counted as a step of the jump gate. Stages that read only the first segment of each track lose what follows the gap.
- **Links to a track with no row left are blanked.** A track whose mother was all outside becomes a founder. A division
  whose daughters were all outside is no division.
- **A cell across the wall line keeps its row** while its centre is inside.
- **With no margin past a wall, nothing changes.** Segmentation already removes every object within
  `BOUNDARY_THICKNESS_PX` px of the crop's edge ([[Segmentation and Identity]]).

![Two chambers whose crops run past a wall. Left: the whole crop, the measured wall dashed. Middle:
without the rule, objects centred past the wall (yellow) are counted as cells. Right: with it, the
same objects are left out (grey) and the margin is shaded.](images/wall-margin-rule.png)

`outside_chamber` in `track_output_strack_updated_jump_gate.json` is blank where no margin was measured. Otherwise it
holds:

| Key | Meaning |
|---|---|
| `bounds` | First row, row past the last, first column and column past the last, in the crop's pixels |
| `frame_shape` | The crop's size |
| `rows_left_out`, `tracks_left_out_whole`, `tracks_broken_at_wall` | What the rule took out or cut |
| `founders_made`, `divisions_undone` | The links it blanked |
| `applied`, `reason` | `applied` is false when centroids fall outside the crop itself (a crop drawn again after tracking). The table then keeps every row |

The stage report's `outside_chamber` gives the bounds and the rows left out per position. Its `walls_not_recorded` names
the positions whose walls could not be measured, which keep every row.

Results from crops with and without a margin stay comparable: the rule only removes what is not in the chamber.

#### Under `--test`

A `--test` run writes only under `Growth_rates_analysis/Verifications/`, which it empties first ([[CLI Common Flags]]).
It copies each lineage directory's `.csv` and `.json` files into
`Verifications/Tracking/PosNN/<Channel>/[<split>/]lineage/` and fits the copies; the real
`lineage/` tables are not touched. Each copy's folder holds `_production_lineage.txt`, the path of the real folder. The
large `tracking_strack.h5` is read in place.

### Side effects

- A real run installs the experiment's **Marimo notebook** ([[Command explore]]).
- The experiment's own tables go to the `Growth_rates_analysis/` root: `factors.csv` / `factors.json`,
  `cell_identity.json`, `split_provenance.json`, `shared_disturbances.json` and `growth_scopes.json`.
- A real run records the figures' own channel colours in `figure_colours.json` there, such as light blue for `Phase`
  on a label-free experiment (`{}` when every channel has its usual colour). [[Command aggregate]] and
  [[Command growth-database]] carry them to a study.
- The grouping axis comes from the sample sheet (`Metadata.txt`). When the sheet names a level for
  only some positions, this stage skips its per-level figures, with a warning that names the uncovered positions. The
  later stages that group by level stop ([[Experiment Factors]] → *Partial coverage*).
- `cm_concentrations.csv` is written only for a sheet in the legacy layout, and no stage reads it when there is a sample
  sheet.

### Constants

The fixed numbers in the formulas under *Background* and in the text are module constants, checked against the code:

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

## Edge cases

Output and configs from an older FriendChip version:

| What you have | What happens |
|---|---|
| A `growth_data.csv` directly under `Growth_rates_analysis/` | No stage reads it. Readers report *"growth_data.csv not found … run growth_analysis"*, `explore.py` asks you to re-analyse (`friendchip reanalyse`), and `unified_explore.py` and `friendchip study status` count the study member as *no longer analysed* |
| `growth_analysis.*_density_*`, `circle_radius`, `exclude_self` or `use_pixel_density` in the config | The keys do not exist since config schema 6. The next migration drops them |
| A `growth_data.csv` without `cells_per_frame_median` | The sparse gate cannot run, and every stage that gates says so |
| A `growth_scopes.json` without `lineage_tables` | No stage refuses the growth tables over it |
| Figures `growth_rates_chamber_<prototroph>_interface_<auxotroph>_*` | A re-run removes them |
| A fitted table without `_growth_fit_job.json`, or without the shared-disturbance labels | The table is refitted once, also with `calculate_growth: false`. The later stages then run again once |
| A `growth_data.csv` without the biomass-weighted or cell-number columns | The verifier expects no agreement figure |
| A `_partner_effect_job.json` without the sparse threshold | The verifier calls it a contradiction until `growth_radius_analysis` runs again |
| A `density_adjusted/` folder under `Growth_rates_analysis/` or `whole_chamber/` | The next `growth_radius_analysis` run removes it |
