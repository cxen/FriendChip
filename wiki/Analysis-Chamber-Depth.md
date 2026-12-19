# Analysis: Chamber Depth

> Task-first guide: [[Guide Draw Crop and Stabilisation Rectangles]].

**Stage:** `growth_depth_analysis` · **Env:** `bioio` · **Output:** `Growth_rates_analysis/<scope>/depth_analysis/`

Correlates each cell's per-window growth rate against its **chamber depth** — the distance from the
chamber opening along the trap. A spatial
dose–response analysis alongside [[Analysis Radius Correlation]], computed entirely in **microns**.

## What you do with it

Ask *does a cell's growth change with how far it sits from the chamber's one opening, and how does
that change through the timelapse?* The stage needs the crop and stabilisation rectangles (they say
which edge is open) and `growth_analysis`'s table. Run it:

```bash
pixi run -e bioio friendchip growth_depth_analysis --config <exp>/friendchip_config.json
```

Then open, under `Growth_rates_analysis/whole_chamber/depth_analysis/`, each split's growth-vs-depth
profile (`[<split>/]depth_profile_<channel>_whole_chamber[_<split>].png`), and at the folder's root
the depth × time growth map of each channel, which follows the whole movie across every medium
switch.

## Reading the figures

Every file name ends `_<scope>[_<split>]` (*The outputs* below). Depth is in µm from the opening,
assuming the chamber depth you set (`chamber.chamber_depth_microns`), and the figures say so on the
depth axis.

| Figure | What it shows | How to read it |
|---|---|---|
| `depth_profile_<channel>` | Mean growth against depth, one line per level, per split | The shape a single correlation hides; the band is t₀.₉₇₅·SD/√k over the k positions in the bin (*The mathematics* below). A position's bin is drawn only on `MIN_CELLS_PER_BIN` cell-frames (the table keeps it; the figure counts what it left out), so one or two cells just past the back wall or at the mouth never set the axis. A sparse, coupled or declared-excluded chamber is not drawn in its level |
| `depth_pearson_correlation_vs_{axis}`, `depth_spearman_correlation_vs_{axis}` | Each channel's depth↔growth correlation against the grouping level, mean ± 95% CI across positions | The sign of r says which way growth changes from the opening to the closed end, not why. Drawn only on a numeric grouping axis |
| `depth_time_map_<channel>_<value>` | Depth (opening at the top) against time over the whole movie, one panel per group (a grid of positions when not grouped), colour the median value per frame and depth bin | Read edges that hold across many frames, not single bins. Grey is "no data", never a low value. A white line marks each medium switch; the bar above a panel shows `data_quality`'s steady, settling and drifting intervals |
| `depth_time_edges_<channel>` | Where the maps change: the growth edge (black), each position's edge (thin grey), each reporter's peak depth, and each split's steady-state depth (a wide translucent bar) | A triangle at the bottom is a frame whose growth never halves within the measured depth |
| `depth_exit_speed_<channel>` | How fast the cells at each depth move toward the opening, per split: each group's median bold, its positions thin | Positive is toward the opening; read a profile over several bins and positions, not one bin |

With `acquisition.fluorescence_is_expression` on, the maps also draw each reporter against each
background, and its promoter activity (*Promoter activity* below). The webapp and the `explore`
notebooks do not draw the maps or their edges: open them from disk.

## How to interpret

1. **Depth is a position, not a cause.** It is the distance from the chamber's one exit, and a
   growth-depth correlation says how growth changes along it, not why. Like every
   single-experiment statistic here it is descriptive when the grouping is assigned by position block.
2. **Read the depth × time maps for edges, not single bins.** A bin is one frame of one depth band,
   so single bins are noisy (the per-window rate, the same one the profiles use); what carries
   information is a boundary that holds across many frames: a zone that stops growing, an edge that
   moves deeper as the chamber fills, a band that forms after a switch. Grey is "no data" (too few
   cells, or untracked frames), never a low value.
3. **Compare groups on one figure.** Every panel of a figure shares one colour scale, so the same
   colour means the same value across groups and across splits; figures of different values (growth,
   each reporter) have their own scales.
4. **A reporter map shows protein the cells hold, not what they make now.** A growing cell dilutes
   its protein, so there the brightness follows recent expression; where cells stopped growing it
   records the past. Check the growth map at the same depth before reading a bright band as current
   activity. The backgrounds are separate figures; none is established as right, and no
   bleed-through correction is applied. A depth gradient on the gap and outside maps that the local
   map lacks is the field, not the cells. The local map is not free of the field either: where the
   field is steep, near the opening, it still reads the bright end low and the dim end high by part
   of the gradient, so read a trend along depth on it against a no-cell control before calling it
   the cells'.
5. **An edge is a summary of the map, read it against the map.** `growth_edge_um` is where growth
   falls to half of what the shallowest cells do, so it moves when the mouth's rate moves too. A
   blank depth with `censored_beyond_chamber` means "deeper than measured", not "no edge":
   `deepest_bin_um` beside it bounds it. Compare levels on their steady-state depths
   (`depth_time_edges_steady_state.csv`), within one split only.
6. **Promoter activity is what is made, and it is noisy and late.** Read it beside the reporter
   map: a bright band with activity near zero is protein made earlier and held; activity high where
   the reporter map is still dim is expression starting. It is a derivative, so it is noisy; it lags
   the promoter by the protein's maturation time, more for the red protein than the green, so never
   order the two reporters' onsets by less than that gap. How much more depends on the green
   variant: the published maturation half-times in *E. coli* at 37 °C are about 37 min for
   mCherry-L, against 14 min for sfGFP (2.7 times faster) or 4 min for GFPmut3 (9 times faster)
   (Balleza et al. 2018, *Nat Methods* 15:47), so a red onset lags a green one by tens of minutes
   even when both are induced at once. The matured share of each protein also depends on the growth rate. The figure says
   only "no maturation delay modelled".
7. **A reporter peak is where the protein is held, not where it is made.** A peak at or beyond the
   growth edge, where cells have slowed or stopped, can be protein left from earlier expression;
   check the growth edge on the same figure. `at_deepest_bin` is a peak the chamber may hide.
   The figure's legend keys each background's line style; none of the backgrounds is established
   as right, and no bleed-through correction is applied.
8. **The bars are data_quality's, and they are pointers.** Settling, transition and drift are
   judged on the depth profile against fixed thresholds that point, not certify
   ([[Analysis Data Quality]], *Medium switches and steady state*, says where they
   come from). A slow change can
   stay within tolerance and read steady; confirm on the map itself.
9. **Read the speed as how far a cell has come, not as growth.** A reporter seen at one depth was
   made deeper, by about the depth travelled over the time taken; the speed at a depth is what
   turns one into the other. It is the depth component of the centroid's motion, so a cell that
   only elongates moves its centroid too, and it is a derivative of a position, so read a profile
   that holds over several bins and positions, not one bin. A negative bin is cells moving deeper.
   A split's speed is the median over all its frames, settling after a medium switch included: read
   it beside the depth × time growth map before comparing splits, and compare levels within one
   split.

## Next step

For how depth, partner density and own density act together, read `partner_effect` on
[[Analysis Growth Analysis]]; for whether the anchor is right, check the rectangles with
[[Guide Draw Crop and Stabilisation Rectangles]]; for the steady-state intervals behind the bars,
[[Analysis Data Quality]].

## Background

### What question it answers

*Does a cell's growth rate change with how far it sits from the chamber opening, and in which
direction?* Each chamber has a single opening onto the medium channel, and depth is the distance
from it. The stage answers
with one correlation per (position, channel), a p-value that respects how the rows were made, and
a binned profile of growth against depth that shows the shape a single number hides.

### Where the method comes from

Growth against distance from the opening, averaged across the chamber's width, is the measurement
of Dal Co, van Vliet & Ackermann (2019), *Philosophical Transactions of the Royal Society B*
374:20190080 (doi:10.1098/rstb.2019.0080), in the same kind of one-sided chamber. Correlating each
cell's growth with its position along the chamber is inherited from the Image Analysis Applet, on
which FriendChip builds.

| Piece | Origin |
|---|---|
| Growth profile against distance from the opening | Dal Co, van Vliet & Ackermann (2019), *Phil. Trans. R. Soc. B* |
| Pearson's product-moment correlation | Pearson (1896), *Phil. Trans. R. Soc. A* |
| Spearman's rank correlation | Spearman (1904), *Am. J. Psychol.* |
| Cluster-robust (sandwich) standard errors with the G/(G − 1)·(n − 1)/(n − k) factor, tested on t with G − 1 degrees of freedom | as described in Cameron & Miller (2015), *J. Hum. Resour.* |

### Why it is used here

Depth is the one spatial axis every chamber shares, and the crop and stabilisation rectangles
already say which edge is open, so depth costs nothing to measure. Measuring it in µm from the true
opening puts every position on one scale, so profiles from different chambers can be averaged bin
by bin. The p-value is clustered by track because the rows are overlapping sliding windows, many
to a track: a p over the rows would treat them as independent and come out far too small.

### The mathematics

**Notation**, for one cell-frame of one position:

- y = its centroid row in the crop (pixels); H = the crop height (pixels); s = the pixel size
  (`growth_analysis.pixel_size_um`, µm/px).
- b = how far the crop's closed edge runs past the chamber's back wall (pixels), measured from the
  images (*Anchoring to the back wall*); 0 where it could not be measured.
- L = `chamber.chamber_depth_microns` (default 60 µm).
- g = its `growth_rate_sliding_window` (h⁻¹); only cell-frames with both y and g enter.

```
Depth           d = s·y + (L − s·(H − b))          opening at the top of the crop
                d = s·(H − y) + (L − s·(H − b))    opening at the bottom
                depth_offset_um = L − s·(H − b)    (the same constant for every cell of the position)

Correlation     correlation = Pearson r(d, g) or Spearman ρ(d, g)  over every cell-frame (SciPy)
                blank with under 2 cell-frames, or when d or g is constant

Its p, clustered by track (the original track, source_trackID: a track cut by the jump gate = one track)
                fit  v = b₀ + b₁·u  by least squares
                     (u = d, v = g for Pearson;  u = rank d, v = rank g for Spearman)
                V = c · B · ( Σ_tracks sₜ sₜᵀ ) · B,   B = (XᵀX)⁻¹,  sₜ = Σ over the track's rows of xᵣ·eᵣ
                c = G/(G − 1) · (n − 1)/(n − 2)        G = tracks, n = cell-frames
                t = b₁ / √(V at b₁),  p = 2·P(T > |t|),  T ~ t with G − 1 degrees of freedom
                blank under 3 tracks; scipy's row-wise p only when the table has no track id

Profile bins    bin b = ⌊d / w⌋ covers [b·w, (b + 1)·w),  w = depth_bin_microns (default 2.0 µm)
                per bin: n, mean, median, SD (n − 1) and SD/√n of g
Figures         profile: mean over positions of the per-position bin means, ± t₀.₉₇₅,ₖ₋₁·SD/√k
                (k positions in that bin); correlation vs level: the same across positions
```

Here xᵣ is the row's regressor vector (1, u) and eᵣ its residual. Because depth_offset_um is a
constant per position, it moves every depth and bin but no correlation and no p. The rules behind
the orientation and the anchor are under *How depth is derived*; what the anchor assumes is under
*Important caveat — the anchoring assumes the nominal chamber depth*.

### What it cannot tell you

- **Why growth changes with depth.** Depth is entangled with local cell density and with where the
  partner sits, and r is adjusted for neither; `partner_effect`'s `depth_um` term, fitted beside
  partner and own density, is the adjusted reading (see *Interpretation* under *The table columns*).
- **A replicated result.** One experiment's positions share an acquisition, and the level is
  confounded with chamber position; the clustered p corrects for windows within a track, not for
  chambers.
- **True depths near the mouth.** The anchor assumes the nominal chamber depth is right, and
  where the back wall could not be measured, that the crop ends on it; read depths near the opening
  with a ~2 µm tolerance (*One depth, everywhere*).
- **The profile's uncertainty within a chamber.** `sem_growth_rate` treats overlapping windows as
  independent, so it is narrower than the real uncertainty.

## Reference

### How depth is derived

Depth is measured per position from the **crop** and **stabilisation** rectangles you set on the
Crop/Stab tab (they are guaranteed not to overlap). The chamber opening is the edge **away from**
the stabilisation rectangle (which covers the etched label band at the closed end), compared by
rectangle y-centre:

- stabilisation below the crop (higher y-centre) → opening **top** → `depth = y`
- stabilisation above the crop (lower y-centre) → opening **bottom** → `depth = crop_height − y`
- equal y-centres → orientation is **undecidable**, the position is **skipped** (never guessed)

`y` is the raw centroid-y and `crop_height` the crop rectangle height; both are multiplied by the
experiment's one pixel size, `growth_analysis.pixel_size_um`, to get the within-crop depth in µm
(0.13 µm/px when that key is unset, not a number or not positive; an older config's per-channel map
gives its first value). A position whose orientation can't be resolved
is skipped with a warning; if **no** position can be oriented the stage stops with a message pointing
you at the Crop/Stab config.

#### Anchoring to the back wall

The crop excludes the chamber **entrance** (the mouth, at depth 0), so the within-crop depth is then
**anchored to the chamber's back wall**: each position's depth is shifted up by
`chamber_depth_microns − (crop_height − back-wall buffer)` so the back wall lands at the nominal
chamber depth, and the cropped entrance shows as **empty space near 0** (the mouth).

A crop may run past the back wall, a background margin drawn so the cells against the wall are not
lost at the crop's edge. That margin is the **back-wall buffer**, measured from the images, not
assumed. On Phase frames spread over the movie, stabilised and turned as every stage reads them,
the crop is widened along the chamber and each row's texture is taken: the cells make texture, the
substrate past the wall is flat. Walking in from the substrate, the wall is the first row where the
texture rises halfway to the level of the chamber's back quarter (a chamber empties from the mouth, so its back stays packed), to a fraction of a pixel. A chamber whose texture does not
stand out from the substrate's, or whose reading lies further from the crop's edge than a wall can, is
left **unmeasured**: its buffer is 0 and its crop's closed edge is taken as the wall, as before, and
the run says so for that position.

| Constant | Value |
|---|---|
| `friendchip.runners._helpers.back_wall.BACK_WALL_FRAMES` | 12 (Phase frames read per chamber, spread over the movie) |
| `friendchip.runners._helpers.back_wall.BACK_WALL_MARGIN_PX` | 40 (pixels read past each end of the crop) |
| `friendchip.runners._helpers.back_wall.BACK_WALL_MIN_CONTRAST` | 2.0 (the chamber's texture over the substrate's below which no wall is read) |
| `friendchip.runners._helpers.back_wall.BACK_WALL_MAX_PX` | 20 (the largest buffer, past the wall or short of it, read as a wall) |

The two **side walls** are read the same way across the columns, over the back half of the crop's
rows, and recorded beside the back wall. Depth does not use them: the partner and own densities do,
leaving out the margin past each measured wall so the background is not counted as empty chamber,
and the growth fit leaves out every object centred in that margin, past the back wall or a side
wall (see [[Analysis Growth Analysis]] → *Rows outside the chamber*). Only a measured margin past a
wall is left out; a negative reading (a crop that stops inside the cells) clips nothing.

Each stage that reports depth, `proximity` and `growth_radius_analysis` for the densities, and
`growth_analysis` for the rows outside the chamber, measures the buffers at the start of its run and records each in
`Tiff/<PosNN>/meta/back_wall.json` (a chamber's as `back_wall_<PosNN-kk>.json`), keyed by the crop,
the stabilisation rectangle and the turn: a crop drawn again is measured again. Every other reader,
the verifier included, reads that record. Each stage's job record holds the buffer, so a buffer
that changes reads the stage's outputs as stale. For a 60 µm chamber imaged
over a 45 µm crop, depths land in `[15, 60]` and the `[0, 15]` band is the un-imaged mouth. Because the
shift is a per-position **constant**, the depth↔growth correlation is unchanged (shift-invariant), but
depths become **comparable across positions** — every position is on one back-wall reference (the
applied `depth_offset_um` is recorded in both CSVs).

#### One depth, everywhere

**Zero is the true chamber opening in every analysis that reports a depth**: this stage, the
`depth_um` term of `partner_effect` (see [[Analysis Growth Analysis]]) and `single_cell_analysis`'s
track depths. `single_cell_analysis` writes no per-track depth: its depths reach you as averages, the
`mean_depth_um_<group>` and `depth_um_bias` columns of its cycle-completion, heritability-decay and
growth-autocorrelation summaries ([[Analysis Single-Cell Physiology]]). They share one helper, so they
agree to the last bit.
`single_cell_analysis`'s *exited* test is the one exception, on purpose: a track counts as exited
when it vanishes within 3 µm of the **imaged** edge, because that is where it leaves the picture.

The figures label the axis **"Depth from the opening (µm, 60 µm chamber assumed)"**, with
your `chamber_depth_microns`, because the offset rests on that number. How good the assumption is was
checked on 12 positions of one experiment: the crop's closed edge sits on the end wall (6 chambers looked at), the
offsets are 10.9–12.9 µm, and the nominal zero lands 1.2–3.2 µm (≈ 2 µm on average) past the outer
edge of the bright entrance band. Whether that is the phase halo or a chamber nearer 58 µm is not
settled, so read depths near the mouth with a ~2 µm tolerance. A crop that stops short of the
end wall is placed too deep by the gap.

### Important caveat — the anchoring assumes the nominal chamber depth

Depth 0 is the chamber **opening**; the reported depth is an estimate of true distance from the mouth,
obtained by placing each position's measured back wall at `chamber_depth_microns`. That is what lets
depths be compared across positions. A crop that runs past the wall is measured and corrected
(*Anchoring to the back wall*); a crop that stops short of the wall reads as a negative buffer when
the wall is still inside the widened window, and an unmeasured one is anchored on the crop's own edge,
too deep by any shortfall. Set `chamber_depth_microns` to the real chamber depth.
The imaged region is the crop you drew, `Y µm` tall with `Y < chamber_depth_microns` (the crop
height, never assumed square); its width plays no part in any depth.

### The outputs

Every file name ends `_<scope>[_<split>]`: the scope token first (`_whole_chamber` included), then
the split token on a split experiment. So the whole chamber's table is
`depth_correlations_whole_chamber.csv` on an unsplit experiment and
`depth_correlations_whole_chamber_starved.csv` in `depth_analysis/starved/`. The list below gives
each family by the part of its name before that ending.

- `depth_correlations.csv` — per (position, channel, method): Pearson/Spearman depth↔growth
  correlation (`correlation`, over every cell-frame), its p (`correlation_p`) and how it was made
  (`correlation_p_method`), n_obs, n_tracks, depth min/mean/max (µm), mean growth, level (dose),
  opening side, crop height. **`correlation_p` is clustered by track** (`ols_cr1_source_track_t_ntracks_minus_1`): the
  rows are overlapping sliding windows, many to a track, so scipy's p over the rows treats them as
  independent and is far too small. The p is the slope of growth on depth (both ranked, for
  Spearman) with standard errors clustered by track, from t(n_tracks − 1) (the estimator `partner_effect`
  uses); `correlation` itself is unchanged. **A track here is the original track**: the cluster and
  `n_tracks` are the lineage table's `source_trackID`, so a track the jump gate split at a growth
  jump counts once, both as a cluster and in `n_tracks`, as in `partner_effect`. A segment is a
  piece of one cell's track, and counting each as a unit of its own made the p too small. A table
  with no `source_trackID` (an older lineage table) is clustered and counted on its `trackID` and
  says `ols_cr1_track_t_ntracks_minus_1`; that is also the value of every table written while the
  cluster was the `trackID`, whose record now reads stale. On planted chambers with no true depth
  effect, 600 repetitions, the row-wise p called 0.49–0.74 of tables significant at 0.05, this p
  0.055–0.105 (0.055–0.067 from 100 tracks). A table with no track id keeps scipy's p and says
  `rows_iid_scipy`; under three tracks the p is blank (`undefined_fewer_than_3_tracks`). **r can be
  blank too**: with fewer than two cell-frames, with a depth or growth rate that is the same in every
  cell-frame, or when scipy refuses the input, both `correlation` and `correlation_p` are blank. Such
  a row reads `undefined_fewer_than_3_tracks` when the table has track ids (however many tracks it
  has) and `rows_iid_scipy` when it has none, so in a table with track ids that label marks every
  blank p, not only a chamber with under three tracks. **A table
  written by an older FriendChip version holds the row-wise p and reads stale; re-run
  `growth_depth_analysis`.** Like
  every single-experiment statistic here it is descriptive: dose is confounded with chamber position.
- `depth_profiles.csv` — the binned depth→mean-growth profile (µm bins), per (position, channel, bin).
  Bins are anchored **globally at 0**: bin *b* spans `[b × depth_bin_microns, (b+1) × depth_bin_microns)`
  in every position, so `depth_bin_center_um` names the same physical slice of the chamber everywhere
  and the profile plots can pool per-position means by centre. A negative anchored depth (a crop taller
  than the nominal chamber) simply gets a negative bin.
- `depth_pearson_correlation_vs_{axis}.png` / `depth_spearman_correlation_vs_{axis}.png` —
  `{axis}` is the bound grouping factor's slug (`cm` for the default `Cm` dose factor;
  `medium`, `species`, … otherwise) — per-channel depth↔growth correlation vs the grouping
  level (mean ± 95% CI across positions). **Drawn only on a numeric grouping axis.** On a
  categorical one (a medium, a strain pairing) or a pooled run (`group_by: "none"`, for example) the levels have
  no order, so the two figures are skipped with one log line, not an error: the two tables and the
  profile figures are still written, and `verify` does not ask for them.
- `depth_profile_<channel>.png` — growth vs chamber depth (µm), one line per level (dose), the
  level legend beside the panel, its long names wrapped over several lines.
- `depth_exit_speed.csv` and `depth_exit_speed_<channel>.png` — how fast the cells at each depth
  move toward the opening, per split (*Speed toward the opening*, below). Whole chamber only, in each
  split's folder.
- `depth_time_map.csv` and `depth_time_map_<channel>_<value>.png` — depth over time, below. Whole
  chamber only, at the root of `whole_chamber/depth_analysis/` even on a split experiment.
- `depth_time_edges.csv`, `depth_time_edges_steady_state.csv` and `depth_time_edges_<channel>.png`
  — where those maps change, per frame, and each split's steady-state depth (*The edges of the
  maps*, below). Beside the maps.

The maps and their edges are seen only as these files, opened from disk: the webapp and the
`explore` notebooks do not draw them, and `friendchip status` has no line of its own for them
([[Configuration and the Webapp]], *What the webapp does not show*).

#### Depth over time: the depth × time maps

A depth profile averages over time, so it cannot show a gradient forming after a medium switch,
an edge moving deeper as a chamber fills, or a zone that stops growing. A depth × time map can: one
panel per group, depth from the opening on the y-axis (the opening at the top), time on the x-axis,
colour the median of the value in each (frame, depth bin).

- **One continuous time axis** across every split, so an edge can be followed across a medium
  switch. A white line marks each switch: `movies.timelapse_labels` when it is set, otherwise each
  split's first frame. Above the top panel each split's name sits over its frames, and the time ticks
  restart at 0 at each switch: the axis reads "hours since each condition began" when the timeline
  sets a condition after the first frame (a condition is any stretch `movies.timelapse_labels`
  names), "hours since each split began" when it restarts at the splits. Hours are the experiment's own
  clock from `Tiff/_frame_times.json`, so a pause in the acquisition keeps its length.
- **Nothing is pooled across a split**: every bin is one frame. A stretch no lineage table holds
  (the frames between a medium switch and a split that starts later, for example) is drawn blank and
  labelled "not tracked"; on a tree tracked over the whole movie, frames between two splits read
  "in no split". Each panel is labelled from its own positions (a group's: the ones its median rests
  on, which its title counts; a position the gate left out of it does not count). A position tracked
  over fewer frames than the others reads "not tracked" in its own panel where its table has none; on
  a tree re-tracked over the whole movie at only some positions, a position still tracked per split
  reads "not tracked" there, and a group's panel reads "in no split" where any of its positions was
  tracked over the whole movie.
  A stretch inside a position's table, between its first and last frame in one split, on which the
  table holds no cell reads "no cells": tracking ran on both sides of it and found none there (an
  emptied chamber, or one whose cells were not segmented on those frames). A stretch
  past a table's last frame still reads "not tracked", as the table cannot tell an emptied chamber
  from a tracking that stopped there. A split of a position whose table could not be read reads
  "read failed" (the run fails and names the position and split). In a group's panel, a stretch
  only a position the gate left out of its median holds (or, on a reporter map, a position whose
  reporter readout is declared out) reads "gated out": a lineage table holds
  those frames, but the median does not rest on it (the footnote names the position and why).
  The gate is per split, so a position it left out of one split only reads "gated out" over that
  split, while its other splits count in the median.
  "Not tracked" is left for frames no table holds at all.
  A split's settling can only be seen where its frames were tracked.
- **Grouped**: one column of panels, one per level of the grouping factor, each the median of its
  positions. Each position counts once, whatever its cell count, so one crowded chamber does not
  outvote the others. A group bin needs `MIN_POSITIONS_PER_GROUP_BIN` positions with a value (or all of the group's positions, when it has fewer),
  and a position's bin needs `MIN_CELLS_PER_BIN` measured cell-frames; anything thinner is drawn grey ("no data"),
  never as a low value. The group median is a level statistic, so it rides the same gate as the
  other per-level figures: a sparse, coupled or declared position is left out of it and named in
  the caption. The panel title says how many positions the median rests on.
- **Not grouped** (`group_by: "none"`, or nothing varies): a grid of every position, in number
  order (`Pos2` before `Pos10`).
- **Values**: the per-window growth rate (`growth_rate_sliding_window`, the rate the depth profiles
  use) for every experiment, one figure per tracked channel; with
  `acquisition.fluorescence_is_expression` on, also each reporter minus the gap, the outside, the
  local and the band background, one figure each, every reporter figure saying that no bleed-through
  correction is applied; and each reporter's **promoter activity** against each background (below),
  four more figures. The gap and outside backgrounds are one number per frame, so a field that
  brightens along the chamber shows on their maps as a depth gradient; the local and band ones
  follow the field ([[Pipeline Stage Commands]] → *When fluorescence measures expression*). A lineage table without the reporter columns gets no reporter maps, and the run
  says why (`details.depth_time_map_notes`).
- **One colour scale per figure**, spanning the `COLOUR_PERCENTILES` of each split's values (the
  widest of them), so one bright chamber cannot set it and a short split is not saturated by a long
  one.
- The constants the maps use:

  | Constant | Value |
  |---|---|
  | `friendchip.runners._helpers.depth_time.MIN_CELLS_PER_BIN` | 3 |
  | `friendchip.runners._helpers.depth_time.MIN_POSITIONS_PER_GROUP_BIN` | 2 |
  | `friendchip.runners.growth_depth_analysis.COLOUR_PERCENTILES` | (2.0, 98.0) |
- **Steady-state bars**: from `data_quality`'s steady-state record (its verdict's
  `steady_state`, see [[Analysis Data Quality]], *Medium switches and steady state*), a
  bar above each panel shows the intervals (near-black steady, `S1`, `S2`, …; orange settling or
  transition; purple drifting or a disturbance), its short name written in a box wide enough to hold
  it. Every interval, however narrow, is also named in words with its hours since its segment began
  on the line under the panel's title (`before: S1 0.0-1.8 h, drifting 1.8-2.2 h | after: …`), and
  the colours are explained in the figure's foot caption. A dashed line runs through the data where
  a steady stretch begins after settling or a transition, and where one ends into a drift. Without a record (data_quality not run since this
  version) the figure says "steady state: not assessed"; nothing here guesses it. A record from
  before a non-`Cm` numeric axis's panels were named by the bare level holds them as `Cm <n>`; it
  is still read, under the bare name.
- **Reporter maps show stored protein**: a cell's mean brightness is the protein it holds. A growing
  cell dilutes it, so there it follows recent expression; where cells stopped growing it records the
  past. Read a bright band against the growth map at the same depth. Every reporter map says so.
- `depth_time_map.csv` holds every position's bins: `position`, `channel`, `split`, `frame`,
  `depth_bin_center_um`, and per value `<value>_median` and `<value>_n` (the cell-frames measured),
  with `left_out` flagging the rows the gate kept out of the group medians and `reporter_excluded`
  the rows of a position whose reporter readout you declared out (below), kept out of every
  reporter value's group median but not the growth one. The rows stay. The
  values are `growth`, `<reporter>_minus_gap`, `<reporter>_minus_outside`, `<reporter>_minus_local`,
  `<reporter>_minus_band`, `activity_<reporter>_minus_gap`, `activity_<reporter>_minus_outside`,
  `activity_<reporter>_minus_local` and `activity_<reporter>_minus_band`.
- The run-level record (`_depth_run.json`) lists the maps it wrote (`maps_written`), and `verify`
  reports any of them that has gone. The edge tables and figures are listed there too. The whole
  chamber's record also fingerprints what the maps were drawn from, every split's lineage tables
  and the measurement settings with the clock among them, so `verify` reads them stale after a
  re-timed export or a re-lineaged position. A record from before that fingerprint is read as before.

#### Promoter activity: what the cells make, not what they hold

A reporter map shows the protein a cell holds, a concentration. Growth dilutes it, so it lags the
promoter, and where cells stopped growing it is frozen at a past value. With
`acquisition.fluorescence_is_expression` on, the stage also draws what the cells make: the promoter
activity per unit cell volume, one figure per reporter and background
(`depth_time_map_<channel>_activity_<reporter>_minus_gap.png`, `…_minus_outside.png`,
`…_minus_local.png`, `…_minus_band.png`).

For one cell-frame, with c its concentration and λ its growth rate:

```
c            = intensity_mean_<reporter> − background   (the gap, or the outside; each its own figure)
dc/dt        = p − λ·c      so the production rate is     p = dc/dt + λ·c   (counts per hour)
λ            = growth_rate_sliding_window   (ln units, h⁻¹: the per-window rate the growth map draws)
dc/dt        = (c[i+1] − c[i−1]) / (t[i+1] − t[i−1])   centred, along the cell's own track
               forward at the run's first frame, backward at its last
t            = the position's own clock in hours (Tiff/_frame_times.json, the nominal interval
               where the record is incomplete; the same clock as the maps' time axis)
```

- **Along each track**: the rows of one `trackID` in frame order, and of one `segment_index` when
  the table has one, so a jump-gate segment is never differenced into the next. A division starts a
  new `trackID`, so it is never differenced across, and neither is a gap in a track's frames. A
  fragment the jump gate left unfitted (`segment_index` −1) gets no activity.
- **Blank, never zero**, where it is undefined: a run of one frame; a frame whose c, λ or time is
  missing; a frame whose neighbour in the difference has no c. The sliding-window rate is blank near
  each end of a track, so activity is too, and the one-sided ends rarely show.
- The value is binned like every other value of the map (`promoter_activity`, then the same
  median, cell and position counts and gate), and drawn on a diverging scale centred on zero, red
  above and blue below: noise, bleaching or a drifting background can make it negative.
- **Its edges**: `depth_time_edges.csv` carries each activity value's peak depth beside the
  concentration's (it costs nothing), and the steady-state table its measure. The edge figure draws
  only the concentration peaks. `data_quality`'s steady-state record judges growth and
  concentration, not activity, so an activity map and its steady-state rows read
  "steady state: not assessed" even when the record exists.
- Every activity figure carries the formula and two short notes, no bleed-through correction and
  `MATURATION_NOTE` below; why maturation matters, with the proteins' published times, is item 6 of
  *How to interpret*.

**Caveats.** A derivative of a noisy reading is noisier than the reading: read a band that holds
over many frames and depths, not a bin. Maturation is not modelled: protein made now shows up
later, by the protein's maturation time, so activity lags the promoter, and the red protein lags
more than the green one; the matured share of each protein also falls as growth speeds up, so a
change in activity after a switch that changes growth is partly maturation. The backgrounds
can disagree, and none is established as right; no bleed-through correction is applied.

| Constant | Value |
|---|---|
| `friendchip.runners._helpers.depth_time.GROWTH_RATE_COLUMN` | growth_rate_sliding_window |
| `friendchip.runners.growth_depth_analysis._TEST_MAX_POSITIONS` | 2 (requested tracked positions a `--test` run reads) |
| `friendchip.runners._helpers.depth_time.MATURATION_NOTE` | no maturation delay modelled |

#### The edges of the maps

A map shows an edge; these files put a number on it, per frame, for every panel of the map (each
position, and each group's median when the experiment is grouped).

- **Growth edge**: the depth where the per-window growth rate falls to `EDGE_HALF_FRACTION` of its
  rate in the *mouth band*. The crop leaves the true mouth out, so the band starts at the frame's
  shallowest populated bin (a bin with a value on the map) and takes the populated bins whose centre
  lies less than `MOUTH_BAND_UM` deeper; its rate is their median. The edge is the first populated
  bin at or below half that rate whose next populated bin is too (a single low bin is not an edge),
  its depth interpolated linearly from the populated bin before it. A group's edge is read on its
  median map, not as the median of its positions' edges.
- **Reporter peak depth** (expression mode): the centre of the bin holding a reporter's largest
  value, against each background; on a tie the shallowest. Each promoter activity's peak is read
  the same way, in the tables only.
- **Steady-state depth, per split**: the median of a panel's per-frame depth over the frames
  `data_quality` recorded as steady for that panel (its steady-state record, as for the bars) in that
  split. Nothing here judges steadiness. A position of a grouped experiment takes its group's steady
  frames (`steady_frames_from` says which). A frame whose growth never halves counts as deeper than
  any measured depth, never as missing, so a split where at least half the steady frames are like
  that is itself censored.
- The constants:

  | Constant | Value |
  |---|---|
  | `friendchip.runners._helpers.depth_time.EDGE_HALF_FRACTION` | 0.5 |
  | `friendchip.runners._helpers.depth_time.MOUTH_BAND_UM` | 8.0 µm: four 2 µm bins, and two at any bin width up to 7 µm |
  | `friendchip.runners._helpers.depth_time.MOUTH_MIN_BINS` | 2 |

- `depth_time_edges.csv`, one row per (channel, panel, frame): `row_kind` (`position` or
  `group_median`), `position` (blank on a group row), the level column, `panel` (`PosNN` or the
  level: `Cm 12` on a `Cm` axis, the bare level on any other, `37` on a temperature), `split`, `frame`, `hours`, `left_out` (the gate kept this position out of its group's
  median in that split), `reporter_excluded` (this position's reporter peaks, kept here, are out
  of every group's reporter peaks; its growth edge is not); `growth_edge_um`, `growth_edge_status`, `mouth_band_rate`,
  `mouth_band_start_um`, `mouth_band_end_um`, `n_mouth_bins`, `deepest_bin_um`; and per reporter
  value (`<reporter>_minus_<bg>` and `activity_<reporter>_minus_<bg>` for each background `gap`,
  `outside`, `local`, `band`) `<value>_peak_um`, `<value>_peak`, `<value>_peak_status`
  and `<value>_peak_n_bins`.
- `growth_edge_status`: `edge` (found); `censored_beyond_chamber` (growth never falls to half within
  the measured depth: the depth is blank, never the chamber length, and `deepest_bin_um` says how
  deep it was measured); `no_mouth_band` (fewer than `MOUTH_MIN_BINS` populated bins in the band);
  `no_growth_at_mouth` (the band's rate is zero or negative, so half of it means nothing); `no_data`.
- `<value>_peak_status`: `peak`; `at_deepest_bin` (the maximum is in the deepest populated bin, so
  the profile may still rise beyond it); `no_data`.
- `depth_time_edges_steady_state.csv`, one row per (channel, panel, split, measure), `measure`
  being `growth_edge` or `<value>_peak`: `steady_status`, `steady_depth_um`, `n_steady_frames`,
  `n_steady_intervals`, `n_censored`, `steady_first_frame`, `steady_last_frame`,
  `steady_frames_from`, `left_out`, `reporter_excluded` (true only on a peak row of a position
  whose reporter readout you declared out). `steady_status`: `steady` (found); `censored_beyond_chamber`;
  `no_steady_interval` (the record has none in that split); `no_value` (steady frames, none with a
  depth); `not assessed` (no steady-state record for this panel and value: `data_quality` not run
  since this version, or a promoter activity, which the record never judges). Two steady stretches in one split are pooled; `n_steady_intervals` says when.
- `depth_time_edges_<channel>.png`: one panel per group (or a grid of positions when not grouped),
  depth down from the opening against time with each medium switch drawn. The black line is the
  panel's growth edge, a triangle at the bottom a frame where it is censored; thin grey lines are
  each position's growth edge (dotted where the gate left the position out); each reporter's peak
  depth is a wide pale line (minus the gap background), a dashed one (minus the outside), a
  dotted one (minus the local) and a dash-dot one (minus the band); a wide
  translucent bar marks a split's steady-state depth over its steady frames. A group-median figure
  names what the gate left out, like the maps.

#### Speed toward the opening

The opening is the chamber's one exit, depth 0 on every depth axis. Cells move toward it, so a cell at a given depth carries protein it made
deeper in the chamber. The stage measures that movement from the tracks, so a depth profile of a
stored quantity (a reporter map, *Reporter maps show stored protein* above) can be read against how
far its cells have travelled. Every experiment gets it, reporter or not, one table and one figure per
channel in each split's folder of the whole chamber (`depth_exit_speed_whole_chamber_<split>.csv`,
`depth_exit_speed_<channel>_whole_chamber_<split>.png`).

```
depth        = the cell-frame's depth from the opening (µm), through the same door as every depth here
speed        = − d(depth)/dt   (µm per hour)   positive = moving toward the opening, negative = moving deeper
d(depth)/dt  = (depth[i+1] − depth[i−1]) / (t[i+1] − t[i−1])   centred, along the cell's own track
               forward at the run's first frame, backward at its last
t            = the position's own clock in hours (the same clock as the promoter activity)
```

- **The sign does not depend on the image**: depth already says which edge is the opening, so a
  chamber whose opening is at the bottom of the image reads the same as one whose opening is at the
  top.
- **Along each track**, as for the promoter activity: never across a division, a gap in a track's
  frames or a jump-gate segment; a fragment the jump gate left unfitted gets no speed, nor does a
  track of one frame. Every cell-frame with a centroid counts, with or without a growth window.
- **Binned at the cell-frame's own depth**, in the profiles' bins (`depth_bin_microns`, anchored at
  0). A position's bin is the median of its cell-frames' speeds and needs `MIN_CELLS_PER_BIN` of
  them; a group's bin is the median over its positions, each counted once, and needs
  `MIN_POSITIONS_PER_GROUP_BIN` of them (or all of the group's positions, when it has fewer), the
  rules of the depth × time maps.
- **Per split, never pooled**: each split's folder holds that split's speeds only.
- **The group median is a level statistic**: a sparse, coupled or declared position is left out of
  it, flagged `left_out` in the table (its rows stay) and drawn dotted, and the figure's foot names
  it. A position whose reporter readout you declared out keeps its speed: speed is not a reporter
  value.
- **The figure**: speed against depth on the profiles' depth axis, each group's median bold and
  each of its positions thin in the same colour, a grey line at zero, and the sign convention on the
  speed axis ("Speed toward the opening"). The level legend hangs beside the panel, off the lines,
  its long level names wrapped, as on the profile figures. The foot caption keys the lines in two lines; what the speed means is item 9 of
  *How to interpret*.

`depth_exit_speed.csv`, one row per (channel, position or group, depth bin):

| Column | Meaning |
|---|---|
| `channel` | the strain channel (or `<channel>-<CellType>` on a plate mixing orientations) |
| `row_kind` | `position` (one chamber's median) or `group_median` (the median over a group's positions) |
| `position` | the chamber; blank on a group row |
| level column | the position's or the group's grouping level |
| `panel` | `PosNN`, or the level's label on a group row |
| `depth_bin_center_um` | the bin's centre (µm from the opening) |
| `exit_speed_um_per_h` | the median speed toward the opening (µm h⁻¹, positive toward the opening); blank where the bin rests on too few cell-frames or positions |
| `n_cell_frames` | a position row's cell-frames with a speed in the bin |
| `n_tracks` | a position row's distinct tracks among those speeds (the original track, as `depth_profiles.csv` counts it, so a track the jump gate split counts once); one track alone can pass the cell-frame count, so a bin with `n_tracks` 1 is one cell's path; blank on a group row |
| `n_positions` | a group row's positions with a median in the bin |
| `left_out` | the replicate gate kept this position out of its group's median |

#### The table columns

The level column is named after the bound factor, as in every table here: `cm_concentration` on
the default `Cm` axis (or with nothing bound), the factor's slug otherwise (`medium`, …), `pooled`
on a pooled run. On a plate that mixes orientations a channel's rows are split by cell type
(`channel` reads `GFP-Prototroph`, …) and the fluorophore is kept in `fluor_channel`
([[Analysis Growth Analysis]]). The depth x time maps and edge figures of such a group end their
title with its cell type and channel, "(Prototroph cells tracked in GFP)"; on every other plate,
"(cells tracked in GFP)".

`depth_correlations.csv`, one row per (position, channel, method):

| Column | Meaning |
|---|---|
| `position`, `channel` | the chamber and the strain channel |
| `correlation_method` | `pearson` or `spearman` |
| `correlation` | scipy's r between depth and growth over every cell-frame of the chamber; blank with under two cell-frames or a constant depth or growth (above) |
| `correlation_p`, `correlation_p_method` | the track-clustered p and how it was made; blank whenever `correlation` is, or under three tracks (above) |
| level column | the position's grouping level |
| `chamber_opening_side` | `top` or `bottom`, from the Crop/Stab rectangles |
| `crop_height_um` | the crop's height (µm) |
| `depth_offset_um` | the shift added to every depth (µm), `chamber_depth_microns − (crop_height_um − back-wall buffer)` |
| `n_observations`, `n_tracks` | cell-frames and distinct original tracks behind the row (a track split by the jump gate counts once) |
| `min_chamber_depth_um`, `mean_chamber_depth_um`, `max_chamber_depth_um` | the depths those cell-frames span (µm from the opening) |
| `mean_growth_rate` | their mean growth rate (h⁻¹) |

`depth_profiles.csv`, one row per (position, channel, bin):

| Column | Meaning |
|---|---|
| `position`, `channel`, level column | as above |
| `chamber_opening_side`, `crop_height_um`, `depth_offset_um` | as above |
| `depth_bin_microns` | the bin width used (µm) |
| `depth_bin_start_um`, `depth_bin_end_um`, `depth_bin_center_um` | the bin's edges and centre (µm from the opening) |
| `n_observations`, `n_tracks` | cell-frames and distinct original tracks in the bin (as above) |
| `mean_growth_rate`, `median_growth_rate` | their mean and median growth rate (h⁻¹) |
| `std_growth_rate`, `sem_growth_rate` | sample SD (n − 1) and SD/√n over the cell-frames; blank for a one-cell-frame bin. The SEM treats overlapping windows as independent, so it is narrower than the real uncertainty |

**A chamber too sparse to be a replicate is left out of the two per-level figure families**:
a position × channel whose `cells_per_frame_median` in the whole chamber's
`growth_data.csv` (that split's row) is below `growth_analysis.min_cells_per_frame` (default 20,
`0` = off). It is named in the log, the stage message and `details.sparse_excluded`; the two CSVs
are per-position and keep every row. Measured on one experiment's drug split: one chamber's 2
mCherry cells per frame (22 bins, 1,564 cell-frames) drew the dose-0 profile at about 0.12 h⁻¹ over
15–29 µm, where the other four chambers read about 0.002, and moved the dose-0 Pearson r from +0.001
to −0.16.
With no `growth_data.csv` the gate cannot run, and `details.sparse_gate_notes` says so.

A pair with either strain below the threshold in a declared dose split leaves the two per-level figure families for both strains (the tables keep every row); named in `details.coupled_excluded` ([[Analysis Growth Analysis]] → *A pair leaves together*).

A position you **declared excluded** (`growth_analysis.excluded_positions`, with its reason) leaves the same per-level figures, both strains; the tables keep it. It is named with its reason in `details.declared_excluded` and on each per-level figure, and the stage record carries the declaration, so a changed one reads stale ([[Analysis Growth Analysis]] → *A position you exclude*).

A position whose **reporter readout** you declared out (`acquisition.reporter_excluded_positions`,
with its reason; [[Pipeline Stage Commands]] → *A position whose reporter readout is wrong*) leaves
the group medians of every reporter and promoter-activity map and every group's reporter peaks; its
growth stays in the growth map, the growth edges and every table here. A group panel's title counts
its own positions, so a reporter panel can read "median of 1" beside a growth panel's "median of 2".
The edge figure draws both in one panel, so where the counts differ its title names each: "B  (growth
edge: median of 2; peaks: median of 1)".
Each reporter map and the edge figure name it on the foot caption; the message and
`details.reporter_excluded` name it with its reason. The maps are rewritten on every run, so a
changed list takes effect at the next one.

**Interpretation:** the sign of r says which way growth changes from the opening to the closed end,
and either sign is possible: a negative r means deeper cells grow slower, a positive r that they
grow faster. It does not say why. The profile plots
show the *shape* of the relation, and comparing levels shows whether it moves with the grouping factor.
Neither is adjusted for anything: depth is entangled with local cell density and with where the
partner sits, and this r does not separate them. The `depth_um` term of `partner_effect`, fitted
beside partner and own density, is the adjusted reading ([[Analysis Growth Analysis]] → *Related output*).

### Config

| Key | Section | Effect |
|---|---|---|
| `depth_bin_microns` | `growth_depth_analysis` | width (µm) of the growth-vs-depth profile bins (default 2.0). Must be positive: the stage stops with rc=1 on 0 or a negative value, and the webapp clamps what you type to 0.1–10000 µm |
| `expt_config` | `growth_depth_analysis` | colour/label preset of the figures: which channel carries which cell type (`ProtAux`, `AuxProt`, `AuxAux`, `AuxAuxSwapped`). Default blank: `general.experiment_type`, then the sample sheet. A value that contradicts the sample sheet is used, with a warning in the log. Figures only: no table changes |
| `pixel_size_um` | `growth_analysis` | the experiment's one µm per pixel (default 0.13, also used when the value is unset, not a number or not positive). Scales every depth, crop height and depth offset; a changed value makes each split's tables stale |
| `chamber_width_microns` | `chamber` | nominal chamber width (µm); moves no depth, statistic or figure, only the size of the crop box a Crop/Stab click seeds (default 60) |
| `chamber_depth_microns` | `chamber` | nominal chamber depth (µm) — sets the depth-axis extent **and** the closed-end anchor for the per-position depth offset (default 60) |

> `chamber_depth_microns` sets both the depth-axis extent (0 → nominal) **and** the closed-end anchor
> for the per-position depth offset (see above), so it shifts the depth *scale* — but never the
> *correlation* (a constant per-position shift is shift-invariant). `chamber_width_microns` is
> read by no analysis and no figure: with `chamber_depth_microns` it sizes the crop box a click on
> the Crop/Stab tab seeds (width × depth ÷ pixel size, until one position has a crop, whose size is
> then copied), and that box is only a proposal you save or redraw. If anchored depth falls outside `[0, nominal]` (a crop taller than the chamber),
> the axis auto-widens to the data and a warning is logged; no datum is ever clipped.

> Grouping **fails fast on partial level metadata** — judged against the positions this run was
> asked for, never against everything on disk. The level comes from the sample sheet
> (`Metadata.txt` / `samples.csv`), and the error names the bound factor and that sheet.
> `cm_concentrations.csv` is a file this pipeline *writes*; editing it changes nothing.

### What the run is scoped to

The stage reads one effective scope from config, and `verify` reads the same one:

- **positions** — `positions.selected` (empty = every position discovered under `Tracking/`).
  A narrowed selection narrows the aggregate, the metadata coverage check and `--test` alike;
  `--test` takes the first `growth_depth_analysis._TEST_MAX_POSITIONS` **requested** positions,
  not the first ones on disk, and writes
  under `Growth_rates_analysis/Verifications/<scope>/depth_analysis/` instead of the real tree;
  `verify --test` checks that tree.
- **channels** — the strain channels in `channels.selected`, under whatever names the experiment
  gives them: Phase is dropped on a co-culture, but where it is all that is left (a label-free
  experiment, or one whose fluorescence is a reporter, `acquisition.fluorescence_is_expression`)
  Phase is profiled. An empty selection falls back to `GFP` and `mCherry`. A channel the sample
  sheet declares absent at every selected position is dropped, with one log line. This is the one
  rule every growth analysis uses ([[Analysis Growth Analysis]]).
- **splits** — `growth_analysis.selected_splits`, the same selection the `_updated.csv` tables
  this analysis reads were produced under. Empty = every split discovered for the requested
  positions and channels. A de-selected split's `depth_analysis/<split>/` folder is left
  untouched and is **not** reported missing by `verify`.

### Scopes

One tree per analysis scope `growth_analysis` wrote:
`whole_chamber/depth_analysis/` over every cell-frame, and `<scope>/depth_analysis/` for
each interface scope — `interface_<R>um` (the auxotroph within R µm of the prototroph, the prototroph over the whole chamber; the default) and `interface_both_<R>um` (both strains within R µm of the partner); a cell-frame is within R when `partner_fraction_<R>um` ≥
`growth_radius_analysis.interface_threshold`, from the `proximity` table — the same selection the
growth table's interface scopes use). The scope sits before the split in every name
(`depth_correlations_interface_5um_starveddrug.csv`). Never pool them: the interface subset is by
construction nearer the partner, and the partner's position is itself entangled with depth (the
chamber has one exit), so compare a scope's profile with the whole chamber's side by side rather
than reading the difference as a depth effect. A changed interface threshold makes the interface
trees' records stale. Its notification carries no figures (see [[Command notify]]).

**An interface scope needs the proximity table growth_analysis read.** The scopes and their
distances come from what `growth_analysis` recorded, but the cell-frames at the interface are looked
up afresh in each position's `proximity_strack.csv`. If that table has since been deleted, or
`proximity` was re-run without that distance, the scope's selected channel is skipped at that
position, and the run says so: a warning naming the scope, each position and channel, and the
missing table or `partner_fraction_<R>um` column, the same items in `details.skipped_scopes`, and a
line in the stage's message (a position with only one channel's lineage has no partner and is
not named). When that leaves an `interface_both_<R>um` scope with no rows at any
position it writes no folder, and `verify` reports it missing (rc=0); `interface_<R>um` keeps only
the whole-chamber strain's rows there. Re-run
`growth_analysis` after any `proximity` run (`reanalyse` runs them in that order), then this stage.

### Re-running: superseded files are removed

Each run clears its own previous output files from the directory it is about to write into,
then writes the new set. Without this, anything that changes an output *name* — the grouping
axis's slug, a metric token, a split suffix, a correlation method — would leave BOTH spellings on
disk, the old one indistinguishable from the current result except by its timestamp.
`friendchip status` cannot see it: a verifier asks only whether the files it expects are
present, and has no opinion about extra ones.

Only this analysis's own file families are touched — a file you put in the directory yourself
is left alone. A run that finds no depth data in any split stops (rc=1) before clearing
anything, so then a split that produces nothing never deletes a previous good one. Otherwise a
folder is cleared when the run writes into it, or when the run empties it (below).

**An emptied split folder is cleared.** When a run writes some split, and for another reads
every position (none failed; in an interface scope, every proximity verdict found) but has
nothing to write into its folder (its lineage tables gone, no growth rate left, no cell at the
interface any more, or a narrowed position selection with no rows there), that folder's earlier
outputs go: the depth tables and figures, the
speed toward the opening, and the split's `_job.json`. They were written from other lineage tables
or another selection, so their record could only have read stale. The folder goes too once
empty; a file of yours in it stays, and the folder with it. The stage message names each such
folder, and `details.cleared_split_outputs` lists, per `<scope>/<split>`, the files removed. No
speed is written for such a split either, even where its cells moved: a split folder holds a
speed only beside its depth tables. A `--test` run clears nothing of this kind.

**A run replaces the folder's results; it does not add to them.** In each folder it writes (one
per scope, and per split where the experiment has splits), a run:

- rewrites `depth_correlations*.csv` and `depth_profiles*.csv` with only the positions and
  channels it analysed;
- removes every `depth_profile_<channel>*.png` and draws one only for the channels it analysed,
  so the profile figure of a channel it left out is deleted;
- removes the dose figures (`depth_*_correlation_vs_<axis>*.png`) and redraws them from this
  run's positions and channels only (only on a numeric grouping axis);
- at the whole chamber's root, removes and rewrites the depth × time maps and their edges
  (`depth_time_map*`, `depth_time_edges*`);
- in the whole chamber's folders, removes and rewrites `depth_exit_speed*.csv` and every
  `depth_exit_speed_<channel>*.png`, as for the profile figures.

So narrowing `positions.selected` (or `--positions`) or `channels.selected` and re-running
replaces the earlier results for the positions and channels you left out; it does not keep
them beside the new ones. To get them back, widen the selection and run again: the stage
always recomputes. Left untouched: the folder of a split the run did not select (see *What the
run is scoped to* above), and, under `--test`, the real tree (a test run writes only under
`Verifications/`).

### What `verify` actually proves

Each split's record (`_job.json`, written beside that split's tables) carries a fingerprint of
**the lineage tables the split read** and of **every parameter that moves a depth number** — the
pixel size, the bin width, the chamber depth (which is the closed-end anchor, not a plot setting)
and each position's derived chamber orientation and crop height. So `verify` reports a split as
stale when a position has been re-lineaged, a crop has been re-drawn, or the bin width or chamber
depth has changed since the tables were written. An interface scope's record also fingerprints
each channel's proximity table, which decides the cells at the interface, so a re-run `proximity`
makes the interface trees stale and leaves the whole chamber's current. An interface record
written before the proximity tables joined it carries no `proximity_fingerprinted` key and is held
to its lineage tables.

Each whole-chamber split's record also carries **the clock** the speed toward the opening, the maps'
time axis and the promoter activity are read on: the nominal `growth_analysis.time_between_images_min`
and the content of `Tiff/_frame_times.json` for the selected positions (each one's recorded
minutes and its offset on the session clock). A changed interval, or a frame-times record that has
appeared, gone or been re-timed, makes each whole-chamber split stale, and with it the whole
chamber's verification, maps included (the run-level record lists the maps but fingerprints
nothing itself). The file enters by what it says, not by when it was written: re-exporting with
`bio2tiff` rewrites it every time, and an identical rewrite leaves the tables current. The
interface scopes are not timed, so their records leave the clock out.

The record also lists the files the split wrote, the speed table and figures among them, and
`verify` reports any of them that has gone.

A run-level record (`_depth_run.json`) names which of the requested splits produced output. That
is what tells a **deleted** split directory from a split that legitimately had no lineage data:
both look like an absent folder, and without the record a surviving split would answer for a
deleted one. It also names the splits the run emptied (`splits_emptied`, see *Re-running*
above): `verify` expects nothing in those folders, so a file of yours left in one is not read
as a missing table.

An experiment analysed by an older FriendChip version, before either record existed, has neither, is compared against the narrower
contract it was written under, and verifies exactly as it did before.

**A position that fails to read is reported, never dropped quietly.** Its rows are missing from
that split's tables, the log and the stage message name it, `details.failed_positions_by_split`
lists it per split, and the stage returns rc=1. That split writes no new `_job.json`, because a
record would vouch for a partial result: the rc=1 and the report are the signal, so re-run once the
position reads.

> **Split-aware:** a multi-split timelapse is analysed separately per split, into
> `depth_analysis/<split>/` subfolders (e.g. `depth_analysis/baseline/`, `depth_analysis/starved/`). Each file also carries the split token after its scope token (`depth_correlations_whole_chamber_starved.csv`), so it still says which split it describes once it leaves the folder — the one `<analysis>/<split>/<name>_<scope>_<split>.ext` layout every split-aware analysis uses.
> An unsplit experiment writes flat to `depth_analysis/` and drops only the split folder and the split token: its files keep the scope token (`depth_correlations_whole_chamber.csv`).
