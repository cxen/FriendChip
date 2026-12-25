# Analysis: Chamber Depth

> Task-first guide: [[Guide Draw Crop and Stabilisation Rectangles]].

**Stage:** `growth_depth_analysis` · **Env:** `bioio` · **Output:** `Growth_rates_analysis/<scope>/depth_analysis/`

This stage relates each cell's growth rate to its **chamber depth**: the distance, in µm, from the
chamber's one opening onto the medium channel.

## What you do with it

Use it to ask whether growth changes with distance from the opening, and how that changes through the
timelapse. The stage needs the crop and stabilisation rectangles, which say which edge is open, and the
tables `growth_analysis` writes.

```bash
pixi run -e bioio friendchip growth_depth_analysis --config <exp>/friendchip_config.json
```

Then open, under `Growth_rates_analysis/whole_chamber/depth_analysis/`:

1. each split's growth-against-depth profile
   (`[<split>/]depth_profile_<channel>_whole_chamber[_<split>].png`);
2. at the folder's root, each channel's depth × time growth map, which follows the whole movie across
   every medium switch.

## Reading the figures

Every file name ends `_<scope>[_<split>]` (*The outputs*, under Reference). Depth is in µm from the opening
and assumes the chamber depth you set (`chamber.chamber_depth_microns`). The depth axis says so.

![Mean growth rate against depth from the opening for one strain of the demo: about 0.5 per hour near the opening, falling below 0.1 per hour beyond about 47 µm](images/chamber-depth-profile.png)

*`depth_profile_<channel>` of the demo experiment in `examples/`, one strain. Growth is highest near the opening and
falls toward the closed end. The curve starts at about 13 µm because the crop leaves out the entrance. The demo has one
position, so there is no band and no spread between chambers to judge the curve by.*

| Figure | What it shows | How to read it |
|---|---|---|
| `depth_profile_<channel>` | Mean growth against depth, one line per level, per split. The band is the 95% CI across positions | The shape that a single correlation hides. A position's bin is drawn only on `MIN_CELLS_PER_BIN` cell-frames; the figure counts the bins it left out, and the table keeps them |
| `depth_pearson_correlation_vs_{axis}`, `depth_spearman_correlation_vs_{axis}` | Each channel's depth–growth correlation against the grouping level, mean ± 95% CI across positions | The sign says which way growth changes from the opening to the closed end, not why. Drawn only on a numeric grouping axis |
| `depth_time_map_<channel>_<value>` | Depth (opening at the top) against time over the whole movie. Colour is the median value per frame and depth bin. One panel per group, or a grid of positions when not grouped | Read edges that hold across many frames, not single bins. Grey is "no data", never a low value. A white line marks a medium switch. The bar above a panel shows `data_quality`'s intervals |
| `depth_time_edges_<channel>` | Where the maps change: the growth edge (black), each position's edge (thin grey), each reporter's peak depth, and each split's steady-state depth (wide translucent bar) | A triangle at the bottom is a frame whose growth never halves within the measured depth |
| `depth_exit_speed_<channel>` | How fast the cells at each depth move toward the opening, per split: each group's median bold, its positions thin | Positive is toward the opening. Read a profile over several bins and positions |

The per-level figures leave out sparse, coupled and declared-excluded chambers (*Chambers left out of the
level figures*, under Reference).

With `acquisition.fluorescence_is_expression` on, the maps also draw each reporter against each background,
and its promoter activity. The webapp and the `explore` notebooks do not draw the maps or their edges: open
them from disk.

## How to interpret

1. **Depth is a position, not a cause.** A growth–depth correlation says how growth changes along the
   chamber, not why. When levels are assigned by position block, a single experiment's result is only
   descriptive.
2. **Read the maps for edges, not single bins.** A bin is one frame of one depth band, and single bins are
   noisy. Read boundaries that hold across many frames: a zone that stops growing, an edge that moves deeper
   as the chamber fills, a band that forms after a switch.
3. **Compare groups on one figure.** Every panel of a figure shares one colour scale, across groups and
   splits. Figures of different values have their own scales.
4. **A reporter map shows protein the cells hold, not what they make now.** A growing cell dilutes its
   protein, and brightness there follows recent expression. Where cells stopped growing, brightness records
   the past. Check the growth map at the same depth before you read a bright band as current activity.
5. **No background is established as right, and no bleed-through correction is applied.** Each background
   has its own figure. A depth gradient that the gap and outside maps show and the local map lacks is the
   field, not the cells. The local map is not free of the field either. Near the opening, where the field is
   steep, it still reads the bright end low and the dim end high. Check a depth trend against a no-cell
   control before you call it the cells'.
6. **Read an edge against its map.** `growth_edge_um` is where growth falls to half the rate of the
   shallowest cells, and it also moves when that rate moves. A blank depth with `censored_beyond_chamber`
   means "deeper than measured", and `deepest_bin_um` gives the bound. Compare levels on their steady-state
   depths (`depth_time_edges_steady_state.csv`), within one split only.
7. **A reporter peak is where the protein is held, not where it is made.** A peak at or beyond the growth
   edge can be protein left from earlier expression. `at_deepest_bin` marks a peak in the deepest bin: the
   true peak may lie deeper.
8. **Promoter activity is what the cells make, and it is noisy and late.** Read it beside the reporter map.
   A bright band with activity near zero is protein made earlier and held. High activity where the reporter
   map is still dim is expression starting. Activity lags the promoter by the protein's maturation time,
   longer for the red protein than the green (*Maturation times*, under Reference). Never order two
   reporters' onsets by less than that gap.
9. **The bars above a panel point, they do not certify.** `data_quality` judges settling, transition and
   drift against fixed thresholds ([[Analysis Data Quality]] → *Medium switches and steady state*). A slow
   change can stay within tolerance and read steady. Confirm on the map.
10. **The speed says how far a cell has come, not how fast it grows.** Protein seen at one depth was made
    deeper, by about the speed times the time since. A cell that only elongates also moves its centroid, and a
    negative bin is cells moving deeper. A split's speed covers all its frames, settling after a switch
    included. Read it beside the growth map before comparing splits, and compare levels within one split.

## Next step

- For depth, partner density and own density fitted together, read `partner_effect` on
  [[Analysis Growth Analysis]].
- To check that depth starts in the right place, check the rectangles with
  [[Guide Draw Crop and Stabilisation Rectangles]].
- For the intervals behind the bars, see [[Analysis Data Quality]].

## Background

### What question it answers

*Does a cell's growth rate change with how far it sits from the chamber opening, and in which
direction?*

The stage answers with one correlation per (position, channel), a p-value that allows for overlapping
windows, and a binned profile of growth against depth.

### Where the method comes from

Dal Co, van Vliet & Ackermann (2019), *Philosophical Transactions of the Royal Society B* 374:20190080
(doi:10.1098/rstb.2019.0080), measured growth against distance from the opening, averaged across the
chamber's width. They used the same kind of one-sided chamber. Correlating each cell's growth with its
position along the chamber is inherited from the Image Analysis Applet, on which FriendChip builds.

| Piece | Origin |
|---|---|
| Growth profile against distance from the opening | Dal Co, van Vliet & Ackermann (2019), *Phil. Trans. R. Soc. B* |
| Pearson's product-moment correlation | Pearson (1896), *Phil. Trans. R. Soc. A* |
| Spearman's rank correlation | Spearman (1904), *Am. J. Psychol.* |
| Cluster-robust (sandwich) standard errors with the G/(G − 1)·(n − 1)/(n − k) factor, tested on t with G − 1 degrees of freedom | As described in Cameron & Miller (2015), *J. Hum. Resour.* |

### Why it is used here

- Every chamber has a depth, and the rectangles already say which edge is open.
- Depth in µm from the true opening puts every position on one scale. Profiles from different chambers can
  then be averaged bin by bin.
- The rows are overlapping sliding windows, many to a track. A p-value over the rows would treat them as
  independent and come out far too small. The p-value is therefore clustered by track.

### The mathematics

**Notation**, for one cell-frame of one position:

- y = its centroid row in the crop (pixels); H = the crop height (pixels); s = the pixel size
  (`growth_analysis.pixel_size_um`, µm/px).
- b = how far the crop's closed edge runs past the chamber's back wall (pixels), measured from the images
  (*Anchoring to the back wall*); 0 where it could not be measured.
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

Here xᵣ is the row's regressor vector (1, u) and eᵣ its residual. The offset is one constant per position. It
moves every depth and bin, but no correlation and no p.

### What it cannot tell you

- **Why growth changes with depth.** Depth goes together with local cell density and with where the partner
  sits, and r is adjusted for neither. The `depth_um` term of `partner_effect`, fitted beside partner and own
  density, is the adjusted reading ([[Analysis Growth Analysis]] → *Related output*).
- **A replicated result.** One experiment's positions share an acquisition, and the level is confounded with
  chamber position. The clustered p corrects for windows within a track, not for chambers.
- **True depths near the mouth.** Depth rests on the nominal chamber depth. Where the back wall could not be
  measured, it also assumes that the crop ends on the wall. Read depths near the opening with a tolerance of
  about 2 µm.
- **The profile's uncertainty within a chamber.** `sem_growth_rate` treats overlapping windows as
  independent, so it is narrower than the real uncertainty.

## Reference

### How depth is derived

The **crop** and **stabilisation** rectangles from the Crop/Stab tab set each position's orientation. The
stabilisation rectangle covers the etched label band at the closed end. The opening is the crop edge
**away from** it, by y-centre:

| Rectangles | Opening | Depth inside the crop |
|---|---|---|
| Stabilisation below the crop (higher y-centre) | Top | `y` |
| Stabilisation above the crop (lower y-centre) | Bottom | `crop_height − y` |
| Equal y-centres | Undecidable | The position is skipped with a warning |

`y` is the centroid row. Both lengths are multiplied by `growth_analysis.pixel_size_um`. If no position can be
oriented, the stage stops and points you at the Crop/Stab config.

#### Anchoring to the back wall

The crop leaves out the chamber mouth, and depth is **anchored to the chamber's back wall**. Each position's
depth is shifted by `chamber_depth_microns − (crop_height − back-wall buffer)`, which places the back wall at
the nominal chamber depth. For a 60 µm chamber and a 45 µm crop ending on the wall, depths run from 15 to
60 µm. The first 15 µm are the un-imaged mouth, drawn as empty space.

The **back-wall buffer** is how far the crop runs past the wall. It is measured from Phase frames spread over
the movie, along the chamber and a little past each end of the crop. Cells make texture and the substrate past
the wall is flat. The wall is the first row, walking in from the substrate, where the texture rises halfway to
the level of the chamber's back quarter.

A wall is left **unmeasured** when the chamber's texture does not stand out, or when the reading lies further
from the crop's edge than a wall can. The buffer is then 0, the crop's closed edge is taken as the wall, and
the run names the position.

| Constant | Value |
|---|---|
| `friendchip.runners._helpers.back_wall.BACK_WALL_FRAMES` | 12 (Phase frames read per chamber, spread over the movie) |
| `friendchip.runners._helpers.back_wall.BACK_WALL_MARGIN_PX` | 40 (pixels read past each end of the crop) |
| `friendchip.runners._helpers.back_wall.BACK_WALL_MIN_CONTRAST` | 2.0 (the chamber's texture over the substrate's below which no wall is read) |
| `friendchip.runners._helpers.back_wall.BACK_WALL_MAX_PX` | 20 (the largest buffer, past the wall or short of it, read as a wall) |

**Side walls.** The two side walls are read the same way and recorded beside the back wall. Depth does not use
them. The partner and own densities leave out the margin past each measured wall, and the growth fit leaves out
every object centred in that margin ([[Analysis Growth Analysis]] → *Rows outside the chamber*). Only a margin
past a wall is left out: a crop that stops inside the cells clips nothing.

**The record.** Every stage that uses the walls measures them at the start of its run and records them in
`Tiff/<PosNN>/meta/back_wall.json` (a chamber of a cut image: `back_wall_<PosNN-kk>.json`). A crop,
stabilisation rectangle or turn drawn again is measured again. A buffer that changes makes the output of the
stages that used it stale.

#### One depth, everywhere

**Zero is the true chamber opening in every analysis that reports a depth**: this stage, the `depth_um` term
of `partner_effect` ([[Analysis Growth Analysis]]), and `single_cell_analysis`.

- `single_cell_analysis` reports depth only as averages: the `mean_depth_um_<group>` and `depth_um_bias`
  columns of its cycle-completion, heritability-decay and growth-autocorrelation summaries
  ([[Analysis Single-Cell Physiology]]).
- Its *exited* test is the one exception. A track counts as exited when it vanishes within 3 µm of the
  **imaged** edge, where it leaves the picture.

The figures label the axis **"Depth from the opening (µm, 60 µm chamber assumed)"**, with your
`chamber_depth_microns`.

### Important caveat: the anchoring assumes the nominal chamber depth

Set `chamber_depth_microns` to the real chamber depth: every reported depth is an estimate that rests on it.

| Crop | Effect on depth |
|---|---|
| Runs past the back wall | Measured and corrected |
| Stops short of the wall, with the wall still inside the widened window | Read as a negative buffer and corrected |
| Wall unmeasured | Anchored on the crop's own edge: too deep by any shortfall |

In one check on 12 positions of one experiment, the nominal zero lay 1.2–3.2 µm past the outer edge of the
bright entrance band. The 2 µm tolerance near the mouth comes from that check. It did not settle whether the
cause is the phase halo or a chamber nearer 58 µm.

### The outputs

A file name ends with the scope token and then, on a split experiment, the split token. The whole chamber's
table is `depth_correlations_whole_chamber.csv` on an unsplit experiment, flat in `depth_analysis/`. On a split
experiment it is `depth_analysis/starved/depth_correlations_whole_chamber_starved.csv`. This table gives
each name without that ending:

| File | Where | What it holds |
|---|---|---|
| `depth_correlations.csv` | Each split, every scope | The depth–growth correlation per (position, channel, method) |
| `depth_profiles.csv` | Each split, every scope | The binned growth profile per (position, channel, bin) |
| `depth_pearson_correlation_vs_{axis}.png`, `depth_spearman_correlation_vs_{axis}.png` | Each split, every scope | Correlation against level. `{axis}` is the bound factor's slug (`cm`, `medium`, `species`, …) |
| `depth_profile_<channel>.png` | Each split, every scope | Growth against depth, one line per level |
| `depth_exit_speed.csv`, `depth_exit_speed_<channel>.png` | Each split, whole chamber only | *Speed toward the opening* |
| `depth_time_map.csv`, `depth_time_map_<channel>_<value>.png` | Root of `whole_chamber/depth_analysis/` | *Depth over time* |
| `depth_time_edges.csv`, `depth_time_edges_steady_state.csv`, `depth_time_edges_<channel>.png` | Root of `whole_chamber/depth_analysis/` | *The edges of the maps* |

The two correlation figures are drawn **only on a numeric grouping axis**. On a categorical axis or a pooled
run (`group_by: "none"`) they are skipped with a log line, and `verify` does not ask for them.

The webapp does not draw the maps and edges, and `friendchip status` has no line of its own for them
([[Configuration and the Webapp]], *What the webapp does not show*).

#### The table columns

The level column is named after the bound factor: `cm_concentration` on the `Cm` axis or with nothing bound,
the factor's slug otherwise (`medium`, …), and `pooled` on a pooled run. On a plate that mixes orientations,
`channel` carries the cell type (`GFP-Prototroph`) and `fluor_channel` keeps the fluorophore
([[Analysis Growth Analysis]]).

`depth_correlations.csv`, one row per (position, channel, method):

| Column | Meaning |
|---|---|
| `position`, `channel` | The chamber and the strain channel |
| `correlation_method` | `pearson` or `spearman` |
| `correlation` | r between depth and growth over every cell-frame. Blank with under two cell-frames, or a constant depth or growth |
| `correlation_p`, `correlation_p_method` | The p-value and how it was made (below) |
| level column | The position's grouping level |
| `chamber_opening_side` | `top` or `bottom` |
| `crop_height_um` | The crop's height (µm) |
| `depth_offset_um` | The shift added to every depth (µm), `chamber_depth_microns − (crop_height_um − back-wall buffer)` |
| `n_observations`, `n_tracks` | Cell-frames and distinct original tracks. A track split by the jump gate counts once |
| `min_chamber_depth_um`, `mean_chamber_depth_um`, `max_chamber_depth_um` | The depths those cell-frames span (µm from the opening) |
| `mean_growth_rate` | Their mean growth rate (h⁻¹) |

| `correlation_p_method` | The p-value |
|---|---|
| `ols_cr1_source_track_t_ntracks_minus_1` | Clustered by original track (`source_trackID`): the slope of growth on depth, ranked for Spearman, tested on t(`n_tracks` − 1) |
| `ols_cr1_track_t_ntracks_minus_1` | Clustered by `trackID`, where the lineage table has no `source_trackID` |
| `rows_iid_scipy` | SciPy's row-wise p, where the table has no track id. Far too small |
| `undefined_fewer_than_3_tracks` | Blank: under three tracks, or no correlation in a table that has track ids |

`depth_profiles.csv`, one row per (position, channel, bin):

| Column | Meaning |
|---|---|
| `position`, `channel`, level column | As above |
| `chamber_opening_side`, `crop_height_um`, `depth_offset_um` | As above |
| `depth_bin_microns` | The bin width used (µm) |
| `depth_bin_start_um`, `depth_bin_end_um`, `depth_bin_center_um` | The bin's edges and centre (µm from the opening). Bins are anchored at 0 in every position, so a centre names the same slice of every chamber. A crop taller than the nominal chamber gives negative bins |
| `n_observations`, `n_tracks` | Cell-frames and distinct original tracks in the bin |
| `mean_growth_rate`, `median_growth_rate` | Their mean and median growth rate (h⁻¹) |
| `std_growth_rate`, `sem_growth_rate` | Sample SD (n − 1) and SD/√n over the cell-frames; blank for one cell-frame. The SEM is narrower than the real uncertainty |

#### Depth over time: the depth × time maps

A profile averages over time. The maps show a gradient forming after a switch, an edge moving deeper, or a
zone that stops growing.

**The panels:**

- **Grouped:** one panel per level, the median of its positions. Each position counts once, whatever its cell
  count. The title says how many positions the median rests on.
- **Not grouped** (`group_by: "none"`, or nothing varies): a grid of every position, in number order.
- **Thin bins are grey.** A position's bin needs `MIN_CELLS_PER_BIN` measured cell-frames. A group's bin needs
  `MIN_POSITIONS_PER_GROUP_BIN` positions with a value, or all of the group's positions when it has fewer.
- **One colour scale per figure.** It spans the `COLOUR_PERCENTILES` of each split's values, at the widest.
- The figure's title names whose cells are drawn: "(cells tracked in GFP)", or "(Prototroph cells tracked in
  GFP)" on a plate that mixes orientations.

**The time axis** runs across every split. Each bin is one frame, and nothing is pooled across a split.

- A white line marks each switch: `movies.timelapse_labels` when set, otherwise each split's first frame.
- The ticks restart at 0 at each switch. The axis reads "hours since each condition began" when
  `movies.timelapse_labels` sets a condition after the first frame, otherwise "hours since each split began".
- Hours come from `Tiff/_frame_times.json`, so a pause in the acquisition keeps its length.

**A blank stretch is labelled.** Each panel is labelled from its own positions; a group's, from the ones its
median rests on.

| Label | Meaning |
|---|---|
| "not tracked" | No lineage table holds these frames. A stretch past a table's last frame reads so too: the table cannot tell an emptied chamber from a tracking that stopped |
| "in no split" | Frames between two splits, on a position tracked over the whole movie |
| "no cells" | Tracking ran on both sides and found no cell here: an emptied chamber, or cells not segmented |
| "read failed" | The position's table could not be read. The run fails and names the position and split |
| "gated out" | Only positions left out of the group's median hold these frames. The footnote names them and why. The gate is per split |

**The values**, one figure per channel and value:

- `growth`, the per-window rate `growth_rate_sliding_window`, for every experiment;
- with `acquisition.fluorescence_is_expression` on, each reporter minus each background, and its promoter
  activity against each background. The gap and outside backgrounds are one number per frame. The local and
  band ones follow the field ([[Pipeline Stage Commands]] → *When fluorescence measures expression*). A
  lineage table without the reporter columns gets no reporter maps, and `details.depth_time_map_notes` says
  why.

**The bar above a panel** shows the steady-state record of `data_quality`:

| Colour | Intervals |
|---|---|
| Near-black | steady (`S1`, `S2`, …) |
| Orange | settling, transition |
| Purple | drifting, disturbance |

A dashed line through the data marks where a steady stretch begins after settling or a transition, or ends
into a drift. The line under the panel's title names every interval with its hours since its segment began
(`before: S1 0.0-1.8 h, drifting 1.8-2.2 h | after: …`). With no record for the panel, the figure says
"steady state: not assessed".

**`depth_time_map.csv`** holds every position's bins: `position`, `channel`, `split`, `frame`,
`depth_bin_center_um`, and per value `<value>_median` and `<value>_n` (cell-frames measured).

- `left_out` marks rows the gate kept out of the group medians.
- `reporter_excluded` marks rows of a position whose reporter readout you declared out. They leave the
  reporter values' group medians, not the growth one.
- The values are `growth`, `<reporter>_minus_gap`, `<reporter>_minus_outside`, `<reporter>_minus_local`,
  `<reporter>_minus_band`, `activity_<reporter>_minus_gap`, `activity_<reporter>_minus_outside`,
  `activity_<reporter>_minus_local` and `activity_<reporter>_minus_band`.

| Constant | Value |
|---|---|
| `friendchip.runners._helpers.depth_time.MIN_CELLS_PER_BIN` | 3 |
| `friendchip.runners._helpers.depth_time.MIN_POSITIONS_PER_GROUP_BIN` | 2 |
| `friendchip.runners.growth_depth_analysis.COLOUR_PERCENTILES` | (2.0, 98.0) |

#### Promoter activity: what the cells make, not what they hold

Growth dilutes the protein a cell holds, so a reporter map lags the promoter. Where cells stopped growing it is
frozen at a past value. In expression mode the stage therefore also draws the promoter activity per unit cell
volume, one figure per reporter and background: `depth_time_map_<channel>_activity_<reporter>_minus_gap.png`,
`depth_time_map_<channel>_activity_<reporter>_minus_outside.png`,
`depth_time_map_<channel>_activity_<reporter>_minus_local.png` and
`depth_time_map_<channel>_activity_<reporter>_minus_band.png`.

For one cell-frame, with c its concentration and λ its growth rate:

```
c            = intensity_mean_<reporter> − background   (gap, outside, local or band; each its own figure)
dc/dt        = p − λ·c      so the production rate is     p = dc/dt + λ·c   (counts per hour)
λ            = growth_rate_sliding_window   (ln units, h⁻¹: the per-window rate the growth map draws)
dc/dt        = (c[i+1] − c[i−1]) / (t[i+1] − t[i−1])   centred, along the cell's own track
               forward at the run's first frame, backward at its last
t            = the position's own clock in hours (Tiff/_frame_times.json, the nominal interval
               where the record is incomplete; the same clock as the maps' time axis)
```

- **Along each track.** The difference never crosses a division, a gap in the track's frames or a jump-gate
  segment. A fragment the jump gate left unfitted (`segment_index` −1) gets no activity.
- **Blank, never zero, where undefined:** a run of one frame, a frame with no c, λ or time, or a frame whose
  neighbour in the difference has no c. The growth rate is blank near each end of a track, and activity is
  too.
- **The colour scale** is centred on zero, red above and blue below. Noise, bleaching or a drifting background
  can make activity negative.
- **Steady state is never assessed for activity.** `data_quality` judges growth and concentration. An
  activity map and its steady-state rows read "steady state: not assessed".

**Maturation times.** Maturation is not modelled. Published half-times in *E. coli* at 37 °C are about 37 min
for mCherry-L, 14 min for sfGFP and 4 min for GFPmut3 (Balleza et al. 2018, *Nat Methods* 15:47). Two
reporters induced at once therefore appear tens of minutes apart, red last. The matured share of each protein
falls as growth speeds up, so part of a change in activity after a switch that changes growth is maturation.

Every activity figure carries the formula, the note that there is no bleed-through correction, and
`MATURATION_NOTE`.

| Constant | Value |
|---|---|
| `friendchip.runners._helpers.depth_time.GROWTH_RATE_COLUMN` | growth_rate_sliding_window |
| `friendchip.runners.growth_depth_analysis._TEST_MAX_POSITIONS` | 2 (requested tracked positions a `--test` run reads) |
| `friendchip.runners._helpers.depth_time.MATURATION_NOTE` | no maturation delay modelled |

#### The edges of the maps

These files put a number on what a map shows, per frame, for every panel: each position, and each group's
median when grouped.

- **Growth edge:** the depth where growth falls to `EDGE_HALF_FRACTION` of its rate in the *mouth band*. The
  band starts at the frame's shallowest populated bin, because the crop leaves out the true mouth. It holds
  the populated bins whose centre lies less than `MOUTH_BAND_UM` deeper, and its rate is their median.
- **Which bin is the edge:** the first populated bin at or below half that rate whose next populated bin is
  too. One low bin alone is not an edge. The depth is interpolated from the populated bin before. A group's
  edge is read on its median map. It is not the median of its positions' edges.
- **Reporter peak depth** (expression mode): the centre of the bin with the reporter's largest value, against
  each background; the shallowest on a tie. Promoter activity's peaks are in the tables only.
- **Steady-state depth, per split:** the median of a panel's per-frame depths over the frames `data_quality`
  recorded as steady in that split. A position of a grouped experiment takes its group's steady frames
  (`steady_frames_from` says which). A frame whose growth never halves counts as deeper than any measured
  depth. With at least half the steady frames like that, the split's depth is censored too.

| Constant | Value |
|---|---|
| `friendchip.runners._helpers.depth_time.EDGE_HALF_FRACTION` | 0.5 |
| `friendchip.runners._helpers.depth_time.MOUTH_BAND_UM` | 8.0 µm: four 2 µm bins, and two at any bin width up to 7 µm |
| `friendchip.runners._helpers.depth_time.MOUTH_MIN_BINS` | 2 |

**`depth_time_edges.csv`**, one row per (channel, panel, frame):

| Column | Meaning |
|---|---|
| `row_kind` | `position` or `group_median` |
| `position`, level column | The chamber (blank on a group row) and its level |
| `panel` | `PosNN`, or the level: `Cm 12` on a `Cm` axis, the bare level on any other |
| `split`, `frame`, `hours` | When |
| `left_out` | The gate kept this position out of its group's median in that split |
| `reporter_excluded` | This position's reporter peaks are out of every group's; its growth edge is not |
| `growth_edge_um`, `growth_edge_status` | The edge, and its status (below) |
| `mouth_band_rate`, `mouth_band_start_um`, `mouth_band_end_um`, `n_mouth_bins` | The mouth band |
| `deepest_bin_um` | The deepest populated bin |
| `<value>_peak_um`, `<value>_peak`, `<value>_peak_status`, `<value>_peak_n_bins` | Per reporter value: the peak's depth, its size, its status, and the bins compared |

A reporter value is `<reporter>_minus_<bg>` or `activity_<reporter>_minus_<bg>`, with `<bg>` one of `gap`,
`outside`, `local` and `band`.

| Status | Meaning |
|---|---|
| `growth_edge_status` `edge` | Found |
| `growth_edge_status` `censored_beyond_chamber` | Growth never falls to half within the measured depth. The depth is blank, and `deepest_bin_um` bounds it |
| `growth_edge_status` `no_mouth_band` | Fewer than `MOUTH_MIN_BINS` populated bins in the band |
| `growth_edge_status` `no_growth_at_mouth` | The band's rate is zero or negative |
| `<value>_peak_status` `peak` | Found |
| `<value>_peak_status` `at_deepest_bin` | The maximum is in the deepest populated bin: the profile may still rise beyond it |
| `no_data`, in either | No populated bin in the frame |

**`depth_time_edges_steady_state.csv`**, one row per (channel, panel, split, measure). `measure` is
`growth_edge` or `<value>_peak`. Its columns are `steady_status`, `steady_depth_um`, `n_steady_frames`,
`n_steady_intervals`, `n_censored`, `steady_first_frame`, `steady_last_frame`, `steady_frames_from`, `left_out`
and `reporter_excluded` (true only on a peak row). Two steady stretches in one split are pooled, and
`n_steady_intervals` counts them.

| `steady_status` | Meaning |
|---|---|
| `steady` | A depth was found |
| `censored_beyond_chamber` | At least half the steady frames are censored |
| `no_steady_interval` | The record has no steady interval in the split |
| `no_value` | Steady frames, none with a depth |
| `not assessed` | No steady-state record for this panel and value: `data_quality` has not run, or the value is a promoter activity |

**`depth_time_edges_<channel>.png`** draws depth down from the opening against time, with each switch:

| Mark | Meaning |
|---|---|
| Black line | The panel's growth edge |
| Triangle at the bottom | A frame where the edge is censored |
| Thin grey lines | Each position's growth edge; dotted where the gate left the position out |
| Wide pale, dashed, dotted and dash-dot lines | A reporter's peak depth, minus the gap, outside, local and band background in that order |
| Wide translucent bar | A split's steady-state depth, over its steady frames |

#### Speed toward the opening

Cells move toward the opening, and a cell at a given depth carries protein it made deeper. The stage measures
that movement from the tracks, for every experiment, in each split's folder of the whole chamber
(`depth_exit_speed_whole_chamber_<split>.csv`, `depth_exit_speed_<channel>_whole_chamber_<split>.png`).

```
depth        = the cell-frame's depth from the opening (µm), through the same door as every depth here
speed        = − d(depth)/dt   (µm per hour)   positive = moving toward the opening, negative = moving deeper
d(depth)/dt  = (depth[i+1] − depth[i−1]) / (t[i+1] − t[i−1])   centred, along the cell's own track
               forward at the run's first frame, backward at its last
t            = the position's own clock in hours (the same clock as the promoter activity)
```

- **Along each track**, with the rules of the promoter activity. Every cell-frame with a centroid counts, with
  or without a growth rate. A track of one frame gets no speed.
- **Bins** are the profiles' bins, with the maps' minimum counts (`MIN_CELLS_PER_BIN`,
  `MIN_POSITIONS_PER_GROUP_BIN`).
- **The group median** leaves out sparse, coupled and declared-excluded positions. Their rows stay in the
  table, and their lines are dotted. A position whose reporter readout you declared out keeps its speed.
- **The figure** marks zero with a grey line.

`depth_exit_speed.csv`, one row per (channel, position or group, depth bin):

| Column | Meaning |
|---|---|
| `channel` | The strain channel, or `<channel>-<CellType>` on a plate mixing orientations |
| `row_kind` | `position` (one chamber's median) or `group_median` (the median over a group's positions) |
| `position` | The chamber; blank on a group row |
| level column | The grouping level |
| `panel` | `PosNN`, or the level's label on a group row |
| `depth_bin_center_um` | The bin's centre (µm from the opening) |
| `exit_speed_um_per_h` | The median speed (µm h⁻¹, positive toward the opening); blank on too few cell-frames or positions |
| `n_cell_frames` | A position row's cell-frames with a speed in the bin |
| `n_tracks` | A position row's distinct original tracks; blank on a group row. With `n_tracks` 1 the bin is one cell's path |
| `n_positions` | A group row's positions with a median in the bin |
| `left_out` | The gate kept this position out of its group's median |

#### Chambers left out of the level figures

The correlation and profile figures, the group medians of the maps and edges, and the group speeds leave out
some chambers. The tables keep every row.

| Left out | Rule | Named in |
|---|---|---|
| A sparse chamber | Its `cells_per_frame_median` for that split in the whole chamber's `growth_data.csv` is below `growth_analysis.min_cells_per_frame` (default 20, `0` = off) | `details.sparse_excluded`, the log and the stage message |
| Both strains of a pair with either strain sparse | In a declared dose split ([[Analysis Growth Analysis]] → *A pair leaves together*) | `details.coupled_excluded` |
| A position you declared excluded | `growth_analysis.excluded_positions`, with a reason; both strains ([[Analysis Growth Analysis]] → *A position you exclude*) | `details.declared_excluded`, and each per-level figure |
| A position whose **reporter readout** you declared out | `acquisition.reporter_excluded_positions`, with a reason ([[Pipeline Stage Commands]] → *A position whose reporter readout is wrong*). Leaves the reporter and activity medians and peaks only | `details.reporter_excluded`, the message, and each reporter map and edge figure |

With no `growth_data.csv` the sparse gate cannot run, and `details.sparse_gate_notes` says so.

A panel title counts its own positions, so a reporter panel can rest on fewer than the growth panel beside it.
Where the counts differ, an edge panel names each: "B  (growth edge: median of 2; peaks: median of 1)".

### Config

| Key | Section | Effect |
|---|---|---|
| `depth_bin_microns` | `growth_depth_analysis` | Width (µm) of the depth bins (default 2.0). The stage stops with rc=1 on 0 or a negative value; the webapp clamps what you type to 0.1–10000 µm |
| `expt_config` | `growth_depth_analysis` | Colour and label preset of the figures: which channel carries which cell type (`ProtAux`, `AuxProt`, `AuxAux`, `AuxAuxSwapped`). Default blank: `general.experiment_type`, then the sample sheet. A value that contradicts the sheet is used, with a warning. No table changes |
| `pixel_size_um` | `growth_analysis` | µm per pixel (default 0.13, also used when the value is unset, not a number or not positive). Scales every depth; a changed value makes each split's tables stale |
| `chamber_depth_microns` | `chamber` | Nominal chamber depth (µm, default 60). Sets the depth axis and places the back wall |
| `chamber_width_microns` | `chamber` | Nominal chamber width (µm, default 60). No analysis or figure reads it |

Both chamber sizes also set the crop box that a click on the Crop/Stab tab proposes, until one position has a
crop to copy. A changed `chamber_depth_microns` shifts every depth but no correlation.

If a depth falls outside 0 to the nominal depth, the axis widens to the data and the log warns. No datum is
clipped.

**Partial level metadata stops the stage.** Every position this run was asked for needs a level, or none does.
The level comes from the sample sheet (`Metadata.txt` / `samples.csv`), and the error names the factor and the
sheet. `cm_concentrations.csv` is an output: editing it changes nothing.

### What the run is scoped to

`verify` reads the same scope as the run.

- **Positions:** `positions.selected`; empty means every position under `Tracking/`. `--test` takes the first
  `growth_depth_analysis._TEST_MAX_POSITIONS` **requested** positions. It writes under
  `Growth_rates_analysis/Verifications/<scope>/depth_analysis/`, and `verify --test` checks that tree.
- **Channels:** the strain channels in `channels.selected`; an empty selection means `GFP` and `mCherry`.
  Phase is dropped on a co-culture. It is profiled where it is all that is left: a label-free experiment, or
  one whose fluorescence is a reporter. A channel the sample sheet declares absent at every selected position
  is dropped, with one log line.
- **Splits:** `growth_analysis.selected_splits`; empty means every split `splits.split_ranges` declares, or
  every split found when none is declared. A de-selected split's `depth_analysis/<split>/` folder is left
  untouched and is **not** reported missing by `verify`.

Each split is analysed separately, into its own `depth_analysis/<split>/` folder.

### Scopes

The stage writes one tree per scope `growth_analysis` recorded:

| Scope | Cell-frames |
|---|---|
| `whole_chamber` | Every one |
| `interface_<R>um` (the default interface scope) | The auxotroph within R µm of the prototroph, and the prototroph over the whole chamber |
| `interface_both_<R>um` | Both strains within R µm of the partner |

A cell-frame is within R when its `partner_fraction_<R>um` is at least
`growth_radius_analysis.interface_threshold`. The fraction comes from the `proximity` stage's table,
`proximity_strack.csv`. A changed threshold makes the interface trees stale.

**Never pool scopes.** Interface cells are nearer the partner by construction, and where the partner sits
itself varies with depth. Compare a scope's profile with the whole chamber's side by side. Do not read the
difference as a depth effect.

**An interface scope needs the proximity table `growth_analysis` read.** If the table was deleted, or
`proximity` ran again without that distance, the scope's selected channel is skipped at that position. A
warning, the stage message and `details.skipped_scopes` name the scope, position, channel and the missing
table or column.

- An `interface_both_<R>um` scope left with no rows writes no folder, and `verify` reports it missing (rc=0).
- An `interface_<R>um` scope keeps only the whole-chamber strain's rows there.
- To cure it, re-run `growth_analysis` after any `proximity` run, then this stage. `reanalyse` runs them in
  that order.

The stage's notification carries no figures ([[Command notify]]).

### Re-running: superseded files are removed

**A run replaces the folder's results; it does not add to them.** The stage always recomputes. In each folder
it writes, a run:

- rewrites `depth_correlations*.csv` and `depth_profiles*.csv` with only the positions and channels it
  analysed;
- removes every `depth_profile_<channel>*.png` and every `depth_*_correlation_vs_<axis>*.png`, and redraws
  them from those positions and channels;
- in the whole chamber's folders, does the same for `depth_exit_speed*.csv` and
  `depth_exit_speed_<channel>*.png`;
- at the whole chamber's root, does the same for `depth_time_map*` and `depth_time_edges*`.

Narrowing `positions.selected`, `--positions` or `channels.selected` therefore removes the earlier results of
what you left out. To get them back, widen the selection and run again.

Only this analysis's own file families are touched: a file you put in the directory yourself is left alone. A
run that finds no depth data in any split stops (rc=1) before clearing anything, so then a split that produces
nothing never deletes a previous good one. Left untouched: the folder of a split the run did not select (see
*What the run is scoped to* above), and, under `--test`, the real tree.

**An emptied split folder is cleared.** This happens when a run writes some split, reads every position of
another in full, and has nothing to write for that one. Examples are lineage tables gone, no growth rate left,
or no cell at the interface any more. Its earlier tables, figures and `_job.json` are removed, and the folder
too once empty. The stage message names the folder, and `details.cleared_split_outputs` lists the files per
`<scope>/<split>`. A `--test` run clears nothing of this kind.

### Which splits a re-run redoes

A split whose outputs are current in every scope keeps its files, and only the others are written again. The log says
which, and why:

- `Skipping depth analysis, split 'starved' — complete`
- `Running depth analysis, split 'starveddrug' — inputs changed`

The stage message counts the kept splits (`1 of 2 split(s) unchanged since the last run, outputs kept`), and
`details.splits_reused` names them. The message and the report cover a kept split as they did in the run that
wrote it.

**The maps, their edge tables and their figures are drawn from every split.** They are written again when any split is, and
also when a steady interval `data_quality` recorded, a medium change in `movies.timelapse_labels`, a declared split's
range or a reporter setting changed. A kept split's tables are then read once more for the maps, and its own folders stay
as they are. The log line is `Skipping depth x time maps — complete` or `Running depth x time maps — …`.

A split is redone when a file its record lists is gone, or when any of this differs:

| What | When it changes |
|---|---|
| The split's own tables | A position's `_updated.csv` or, for an interface scope, its `proximity_strack.csv` was rewritten (by name, size and modification time), appeared or went |
| The positions | Another `positions.selected`, or a position with new tracking output |
| The levels | A position moved to another level, or the groups follow another column of the sample sheet |
| What was left out | `growth_analysis.min_cells_per_frame`, `growth_analysis.excluded_positions` or its reasons, `analysis.factors.dose_splits`, or a chamber of **this** split that crossed the cell count |
| The depth | The chamber depth, a crop or stabilisation rectangle, or a measured back wall |
| The clock | The frame interval, or the acquisition times in `Tiff/_frame_times.json` |
| The other settings | The bin width, the pixel size, the channels, an interface scope's threshold or the channel it keeps whole |
| The figures' look | A strain's colour or name, or a chamber's shown name |

These splits are redone too:

- a split in which a position could not be read last time;
- a split with a scope that had nothing to write, because it leaves no record there;
- every split under `--test` and `--force`. Use `--force` after changing the code that writes these files.

A change to another split's rows in the sample-wide tables does not redo this one.

### What `verify` actually proves

Each split folder holds a record, `_job.json`, of what its tables were made from. The run-level record
`_depth_run.json` lists the splits written (and emptied, `splits_emptied`) and the maps (`maps_written`).

| `verify` reports | When |
|---|---|
| A split stale | A position's lineage was built again, a crop was drawn again, or the pixel size, bin width, chamber depth, a back-wall buffer or a gate changed |
| An interface scope's split stale | Also when `proximity` ran again |
| A whole-chamber split stale | Also when the clock changed: `growth_analysis.time_between_images_min`, or the content of `Tiff/_frame_times.json` for the selected positions. Exporting the same times again changes nothing |
| The maps stale | Any split's lineage tables, a setting, the clock or anything else the maps show changed (*Which splits a re-run redoes*) |
| A file missing | A file or map a record lists is gone, or the folder of a split the last run wrote |

**A position that fails to read is reported.** Its rows are missing from that split's tables. The log, the
stage message and `details.failed_positions_by_split` name it, and the stage returns rc=1. The split writes no
new `_job.json`. Re-run once the position reads.

## Edge cases

### Output and configs from an older FriendChip version

| What you have | What to do |
|---|---|
| A `correlation_p` made row by row | It is far too small, and the table reads stale. Re-run `growth_depth_analysis` |
| A `correlation_p_method` of `ols_cr1_track_t_ntracks_minus_1` in a table whose lineage has `source_trackID` | A track split by the jump gate was counted once per piece, and the p came out too small. The table reads stale; re-run the stage |
| No `_job.json` or `_depth_run.json`, or a record without `proximity_fingerprinted` or `view` | `verify` checks only what the old record holds. The next run writes every split again, once, with the full record |
| A steady-state record that names a non-`Cm` numeric panel `Cm <n>` | Nothing. It is still read, under the bare level |
| A per-channel `pixel_size_um` map | Its first value is used |
