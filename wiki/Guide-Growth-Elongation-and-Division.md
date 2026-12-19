# Guide: Growth, Elongation and Division

**Stages:** `growth_analysis`, `single_cell_analysis` · **Env:** `bioio` · **Output:** `Growth_rates_analysis/whole_chamber/`

This guide is for anyone whose cells are stressed, filamenting or dividing oddly. In those
conditions growth, elongation and division come apart, and FriendChip's growth rate measures only
one of them. The guide takes four questions in turn. For each it says which output answers it, how
to read it, and what it cannot tell you.

## Before you start

Run `growth_analysis` and then `single_cell_analysis` on the experiment (after `proximity`, as for
every analysis stage), or run `reanalyse`, which runs them all:

```bash
pixi run -e bioio friendchip growth_analysis --config <exp>/friendchip_config.json
pixi run -e bioio friendchip single_cell_analysis --config <exp>/friendchip_config.json
```

Every output below is written once per split. Read each split on its own and never pool them: a
medium switch changes what the cells are doing. The files are in two places (*Reference* gives the
full paths):

- `growth_analysis`: the table `whole_chamber/growth_data.csv` and the figures in
  `whole_chamber/plots/[<split>/]`.
- `single_cell_analysis`: everything in `whole_chamber/single_cell/[<split>/]`. Each file name there
  ends in `_whole_chamber[_<split>]` before its extension; this guide leaves that ending out. The
  circularity view is also written for each interface scope, under `<scope>/single_cell/`.

## The four questions

| Question | Look at first | Section |
|---|---|---|
| Is my area growth rate inflated by long cells? | `singlecell_filamentation_growth_by_length.png`, then the biomass-weighted agreement figure | [1](#1-is-my-area-growth-rate-inflated-by-long-cells) |
| Are cells elongating instead of dividing? | the cell-number agreement figure | [2](#2-are-cells-elongating-instead-of-dividing) |
| What is the division rate, and when is it refused? | `singlecell_division_summary.csv` | [3](#3-what-is-the-division-rate-and-when-is-it-refused) |
| Is the added area biomass? | `singlecell_size_over_time.png` | [4](#4-is-the-added-area-biomass) |

## What the growth rate measures

FriendChip's growth rate is the slope of ln(cell area) against time over a short sliding window,
fitted along one cell's track: λ = d ln A/dt, in h⁻¹ ([[Analysis Growth Rate Metric]]). Three
things follow from that.

- **It is a specific rate.** λ is area added per hour per unit of area the cell already has. A long
  cell and a short cell that grow equally fast for their size read the same λ.
- **Elongation counts as growth.** Added area is added area, whether it ends up in one longer cell
  or in two daughters.
- **Blocking division alone does not change it.** A cell that stops dividing but keeps adding area
  at the same specific rate reads the same λ as before. The area rate goes up or down only if the
  specific rate itself changes.

What *can* move the reported rate is how cells are weighted. A position's rate
(`growth_rate_all_windows`) is the mean over its windows, one window per cell-frame. A long cell
holding the area of several short ones still counts once. So if long cells grow at a different
specific rate from short ones, the weighting steers the reported rate. Question 1 checks whether it
does.

## 1. Is my area growth rate inflated by long cells?

**Which output.**

- `singlecell_filamentation_growth_by_length_summary.csv` (`single_cell_analysis`) bins the
  cell-frames by cell length. It has one row per channel, level of the grouping axis (the column
  takes the axis's own name, for example `cm_concentration`) and length bin, with these columns:
  - `length_bin` (µm) and `n_windows`, `n_positions` behind it;
  - `growth_all_windows` and `growth_positive_only`: each position's mean per-window rate in the
    bin, then the mean over positions;
  - `negative_window_fraction`: the share of the bin's windows with a negative rate (each
    position's share, then the mean over positions);
  - `biomass_fraction`: the share of the level's total cell area that sits in the bin.
- `singlecell_filamentation_growth_by_length.png` draws `growth_all_windows` by length bin, one
  line per level. A bin with too few windows to draw is in the table but not drawn (the minimum is
  under [Fixed numbers](#fixed-numbers)).
- `growth_rate_biomass_weighted_agreement_whole_chamber[_<split>].png` (`growth_analysis`) plots
  each position's reported rate against its **biomass-weighted** twin. The twin uses the same
  windows, each weighted by the cell's area at the window's middle frame, so a long cell counts in
  proportion to its area. The twins are columns of `growth_data.csv`:
  `growth_rate_biomass_weighted_all_windows` beside `growth_rate_all_windows`, and
  `growth_rate_biomass_weighted_positive_only` beside `growth_rate`.

**How to read it.**

1. **Look at the growth-by-length figure first.** A flat line means cells of every length grow at
   the same specific rate. The weighting then cannot move the reported rate, and long cells are not
   inflating it. A line that rises or falls means the rate depends on length.
2. **Then see how much that matters.** The agreement figure's bottom row plots the gap
   (biomass-weighted minus reported) for each position and channel, inside a grey band of
   ±`BIOMASS_WEIGHTED_GAP_PER_HOUR`. A point inside the band: the weighting does not matter for that
   position. A point outside it is named: cell size is steering its reported rate. `data_quality`
   names the same positions as an advisory ([[Analysis Data Quality]]).
3. **The sign says which way.** A gap above zero means the large cells grow faster for their size
   than the average cell-frame, so the reported rate reads *low*. A gap below zero means they grow
   slower, so the reported rate reads *high* against the biomass: this is the case where long cells
   inflate it.
4. **Weigh the bins by their biomass.** `biomass_fraction` says how much area sits in each bin. A
   steep slope across bins that hold little of the area moves the rate very little.

A hollow point on the agreement figure is a channel below `growth_analysis.min_cells_per_frame`
cells per frame. It is drawn for completeness, but its mean is not a replicate.

**What it cannot tell you.**

- **A long mask may be two cells merged.** A "long cell" is then a pair, and its rate is the
  pair's. `singlecell_filamentation_summary.csv` carries this warning in its `caveat` column.
  Before you trust the long bins, look at a few long masks against the images yourself.
- **Neither rate is the right one.** The reported rate is the mean over cell-frames; the
  biomass-weighted rate is what a bulk measurement would see. The check says whether the difference
  matters for your data, not which number to quote. The reported rate stays the headline.
- **The bins read fewer rows than the position rate.** The growth-by-length rows are the
  cell-frames before each track's first area jump, so the bins need not average to the position's
  `growth_rate_all_windows`.
- **Length is the long axis of the mask** (an ellipse with the same second moments). A curved or
  bent filament reads shorter than it is along its contour.

## 2. Are cells elongating instead of dividing?

**Which output.**

- `growth_rate_cell_number_agreement_whole_chamber[_<split>].png` (`growth_analysis`, whole
  chamber only).
- These columns of `whole_chamber/growth_data.csv`, one row per position, channel and split:

| Column | Meaning |
|---|---|
| `growth_rate_cell_number_all_windows` | the cell-number growth rate, d ln N/dt (h⁻¹) |
| `growth_rate_biomass_weighted_whole_channel` | the biomass-weighted rate over every window of the channel, which the number rate is built on |
| `mean_cell_area_log_slope` | d ln(mean cell area)/dt over the split (h⁻¹) |
| `mean_cell_area_um2_start`, `mean_cell_area_um2_end` | the mean cell area (µm²) at the two ends of the split |

**How the cell-number rate is made.** The number of cells is the total area divided by the mean
cell area, so d ln N/dt = (biomass rate) − d ln(mean cell area)/dt. FriendChip takes the
biomass-weighted rate over every window of the channel, and subtracts the slope of
ln(total mask area ÷ number of tracked cells) against hours. **No division is counted.** With fewer
than `CELL_NUMBER_MIN_FRAMES` frames holding cells, the columns are blank.

**How to read it.** The figure plots the whole-channel biomass rate (x) against the cell-number
rate (y), one point per position and channel. The bottom row plots the gap, which is
−`mean_cell_area_log_slope`, with each channel's median as a line; the title reads the medians out.

- **On the identity line** (inside the ±`BIOMASS_WEIGHTED_GAP_PER_HOUR` band): the mean cell size
  held steady. The cells divided as fast as they grew.
- **Below the line** (a positive `mean_cell_area_log_slope`): the cells grew faster than they
  divided, so the mean cell got bigger through the split. This is ongoing elongation (or widening:
  see question 4).
- **Above the line** (a negative slope): the cells divided faster than they grew and got smaller.
- **Read each channel's median**, not a single position. Over a short split one position's slope
  is noisy.
- `mean_cell_area_um2_start` and `mean_cell_area_um2_end` show what the change was in µm².

**Ongoing elongation, or a new, longer size?** `mean_cell_area_log_slope` is a rate of change within
one split. A population that lengthened earlier (in an earlier split, or in the first hours) and now
divides at a steady but longer size has a slope near zero. It sits on the identity line, yet its
cells are long. Two outputs show that case:

- `singlecell_filamentation_summary.csv` gives, per channel, level and threshold, the cells'
  `median_length_um`, `biomass_weighted_median_length_um` and `p95_length_um`, and the long-cell
  share of cells (`long_cell_fraction_cells`) and of area (`long_cell_fraction_biomass`, and
  `long_cell_fraction_biomass_position_mean` with positions weighted equally). A level whose lengths
  sit above the others while its slope is near zero has settled at a new size. "Long" is an
  absolute length, `single_cell_analysis.long_cell_threshold_um` (default 4.08 µm); set it for your
  organism. Two more rows per level (`threshold_basis`) repeat every share at fixed multiples of a
  reference median cell length ([Fixed numbers](#fixed-numbers)), so you can see how much the
  answer depends on the threshold.
- `singlecell_size_over_time.png` follows median and 95th-percentile length, the long-cell share,
  median and 95th-percentile area and median width, one curve per level, against hours since the
  last medium switch (or since the split start, where no switch is recorded). A curve that rises and then flattens means the cells lengthened and then held
  that size. A curve still rising at the end means the elongation is ongoing.

[[Analysis Growth Over Time]] also draws the cell-number rate frame by frame, with the
whole-channel biomass rate beside it, so you can see when in a split the two part.

**What it cannot tell you.**

- **It is the mean cell *area*, not length.** A rising mean area can be cells getting wider. Check
  the width (question 4).
- **A merged mask counts as one cell.** It lowers the count and raises the mean area, so merges
  look like elongation. The size-over-time figure draws a dashed twin of each length and area curve
  from the cell-frames before each track's first area jump; where the solid curve sits above the
  dashed one, post-jump masks (which may be merges) are lifting it.
- **It is a population mean.** A few filaments among many normal cells can raise the mean area.
  Compare `long_cell_fraction_cells` with `long_cell_fraction_biomass` to see how few cells hold how
  much area.
- **Whole chamber only.** An interface scope selects cells, so it has no cell-number rate. Never
  compare the number rate with an interface scope's biomass-weighted rate
  ([[Analysis Growth Rate Metric]] → *The cell-number growth rate*).

## 3. What is the division rate, and when is it refused?

**Which output.**

- `singlecell_division_summary.csv`: one row per channel and level, pooled over positions.
- `singlecell_division_validation.csv`: the same per position, every position kept. It is the
  evidence for any refusal.
- `singlecell_decoupling_summary.csv` and `singlecell_filamentation_division_coupling_vs_<axis>.png`:
  growth per division. `<axis>` in a file name is the grouping factor's short name (`cm` for the
  default dose factor).

The tracker can record divisions that did not happen. So `single_cell_analysis` checks every
recorded division against the mask stack (the daughters must lie inside the mother, the smaller one
must persist, and the two must not merge again; [[Analysis Single-Cell Physiology]] → *Division
validation*). `division_keep_fraction` is the share of checked divisions that pass.

**How to read it.**

- **The division rate.** `k_div_pooled` is recorded divisions per tracked cell-hour, pooled over the
  level's positions. `k_div_validated_pooled` is the same with each position's divisions scaled by
  its keep fraction. Both leave out the first few frames of each split (how many is under
  [Fixed numbers](#fixed-numbers)), because every cell starts a new track there.
- **Growth per division.** `elong_div_balance` (recorded) and `elong_div_balance_validated` are
  λ ÷ (ln 2 · k_div), where λ is the mean per-window growth over the same cell-frames
  (`growth_rate_cell_frames`). Each division adds one cell, so in balanced growth the divisions per
  cell-hour equal λ, and the ratio is 1/ln 2, about 1.44 (the dashed line on the figure).
  - **Above 1/ln 2:** more growth per division than balanced growth. The cells lengthen between
    divisions.
  - **Below 1/ln 2:** more divisions than the growth supports. Either the counted divisions include
    artefacts, or the cells are dividing down to a smaller size (compare question 2).
  - **Blank, with a `growth_per_division_note`:** λ is below the growth rate under which a
    population counts as not growing ([Fixed numbers](#fixed-numbers)), so the ratio would be
    noise.
- **The count against the cell-number rate.** The figure's second row plots
  `k_div_over_cell_number` and `k_div_validated_over_cell_number`: divisions per cell-hour divided
  by the cell-number rate of question 2. A value of 1 means the division count agrees with how fast
  the number of cells actually grew. It is blank where the cell-number rate is below that same
  not-growing rate.

**When it is refused.** `division_metrics_status` says whether a level's division numbers can be
read, and `division_status_reason` says why in words.

| Status | When |
|---|---|
| `ok` | validation keeps enough of the level's divisions, compared with its reference level |
| `refused` | the keep fraction is below a fixed floor; or below a fixed share of the reference level's keep fraction; or the reference level itself keeps less than the floor |
| `unassessed` | too few checkable divisions at the level or at its reference, no reference to judge against, or no division could be observed |
| `unvalidated` | the divisions could not be checked: no mask stack beside the lineage table, or no mask-label or bounding-box columns in it |

The floor, the share and the fewest checkable divisions are under [Fixed numbers](#fixed-numbers).
The reference (`reference_level`, `reference_keep_fraction`) is level 0 of a numeric grouping axis,
the untreated control. On an axis without a level 0 it is the channel's best-kept level, and a
single level is judged on the floor alone. A refused level has `k_div_pooled`,
`k_div_validated_pooled`, both growth-per-division ratios, `rate_split`, `rate_split_validated`,
`rate_interdiv` and `median_generation_time_h` blank. The last two are also blank at an
`unvalidated` level, and wherever `generation_time_status` is not `ok`, with the reason in
`generation_time_reason` ([[Analysis Single-Cell Physiology]], view 2). A refused level's counts, its keep fraction and the two
`…_over_cell_number` ratios are still written, as the evidence.

**When divisions are refused, use the cell-number rate.** It uses no division calls, so question 2
still has an answer: whether the cells divided as fast as they grew.

**What it cannot tell you.**

- **`ok` does not make a validated rate a measured division rate.** Validation is a lower bound on
  artefact removal: a mother that is two merged cells passes it, and segmentation deletes masks
  close to the crop border. Every output with a validated rate says so. Read k_div as a trend
  across levels, and check it against the cell-number rate.
- **The ratios are pooled per level, with no error bar.** Each position's own ratio is in
  `singlecell_division_validation.csv` and is drawn as a small dot beside the pooled marker.
- **The first hours after a medium switch** can hold reductive divisions. Growth per division is
  flagged there (`switch_transient_note`), not recomputed.

## 4. Is the added area biomass?

**Which output.**

- `singlecell_size_over_time_positions.csv` (per position and frame) and
  `singlecell_size_over_time.csv` (per level and frame) carry the median cell width,
  `median_width_um` and `position_mean_median_width_um`, beside length and area.
  `singlecell_size_over_time.png` draws all three. Width is the short axis of the mask.
- `singlecell_shape_summary.csv` gives each level's `median_length_um` and `mean_length_um`. It has
  no width column.
- `singlecell_filamentation_length_distribution.png` shows how the area is spread over cell
  lengths, one line per level.

**How to read it.** Area that rises while width holds steady means the cells are getting longer.
Area that rises with width means they are getting wider too. As a matter of geometry, a rod that
only lengthens adds volume roughly in proportion to its area, while a rod that widens adds volume
faster than area. FriendChip computes neither volume nor mass.

**What it cannot tell you.**

- **The area is a projected, two-dimensional mask area.** It has no thickness, no volume and no
  mass. A cell that adds area while its dry-mass density falls looks the same as one that adds
  area at constant density.
- **Dry mass needs a method that measures it**, such as quantitative phase imaging. Whether added
  area is protein or dry weight cannot be read from mask areas.
- **Fluorescence is not mass either.** A reporter's brightness says how much fluorophore a cell
  holds, not how heavy it is ([[Analysis Single-Cell Physiology]] → *Fluorescence intensity*).

## How to interpret

A good order for one split:

1. **Start with the cell-number agreement figure** (question 2). On the identity line, the cells
   divided as fast as they grew. Below it, the mean cell got bigger. Above it, the cells got
   smaller.
2. **If below, check the width** (question 4) to know whether the cells got longer or wider, and
   the growth-by-length figure (question 1) to know whether long cells grow as fast for their size
   as short ones.
3. **If on the line but the cells look long**, compare the levels' lengths in
   `singlecell_filamentation_summary.csv` and the curves of `singlecell_size_over_time.png`. A flat
   curve at a higher length is a new steady size, not ongoing elongation.
4. **Before you trust a difference in the reported growth rate between levels**, check that its
   positions sit inside the band of the biomass-weighted agreement figure (question 1).
5. **Read division numbers last.** Check `division_metrics_status` first. Where it is `refused`, use
   the cell-number rate instead. Where it is `ok`, compare growth per division with 1/ln 2 and the
   count with the cell-number rate, as trends across levels rather than as exact values.
6. **Merged masks are a false signal for every question.** They make cells look long, mean areas
   rise and divisions look like artefacts. Look at some long masks against the images.

## Next step

- Review the `data_quality` montage of the experiment ([[Command montage-review]]). It shows a
  sample of tracks chosen by growth, by division and by flag, not the long cells in particular, so
  check long masks separately.
- To test whether levels differ, see [[Analysis Growth Significance]].

## Reference

### Reference pages

The full description of each output this guide reads:

- [[Analysis Growth Rate Metric]]: the rate, its biomass-weighted check and the cell-number rate.
- [[Analysis Growth Analysis]]: the agreement figures.
- [[Analysis Single-Cell Physiology]]: filamentation, size over time and division validation.

### Where the files are

| File | Path under `Growth_rates_analysis/` |
|---|---|
| `growth_data.csv` | `whole_chamber/growth_data.csv` |
| biomass-weighted agreement figure | `whole_chamber/plots/[<split>/]growth_rate_biomass_weighted_agreement_whole_chamber[_<split>].png` |
| cell-number agreement figure | `whole_chamber/plots/[<split>/]growth_rate_cell_number_agreement_whole_chamber[_<split>].png` |
| every `singlecell_*` file | `whole_chamber/single_cell/[<split>/]singlecell_<name>_whole_chamber[_<split>].<ext>` |

An interface scope (`interface_<R>um/`, `interface_both_<R>um/`) has its own biomass-weighted
agreement figure, over the cells it selects, and no cell-number rate.

### Settings

| Key | Default | What it sets |
|---|---|---|
| `single_cell_analysis.long_cell_threshold_um` | 4.08 µm | the absolute length above which a cell counts as long in the filamentation and size-over-time outputs |

`growth_analysis.min_cells_per_frame` sets which channels the figures draw hollow and the pooled
statistics leave out ([[Analysis Growth Analysis]] → *A chamber too sparse to be a replicate*).

### Fixed numbers

These are module constants, not settings; the values are checked against the code.

| Constant | Value |
|---|---|
| `friendchip.runners._helpers.scope.BIOMASS_WEIGHTED_GAP_PER_HOUR` | 0.01 h⁻¹ (the half-width of the agreement figures' band) |
| `friendchip.runners._helpers.scope.CELL_NUMBER_MIN_FRAMES` | 3 (frames holding cells, for the cell-number rate) |
| `friendchip.runners.single_cell_analysis._FILAMENT_MIN_BIN_WINDOWS` | 20 (windows in a length bin, for it to be drawn) |
| `friendchip.runners.single_cell_analysis._LONG_CELL_REFERENCE_MEDIAN_UM` | 2.68 µm (the reference median cell length, for the two sensitivity thresholds) |
| `friendchip.runners.single_cell_analysis._KDIV_SPLIT_START_FRAMES` | 4 (frames at each split's start left out of k_div) |
| `friendchip.runners.single_cell_analysis._LAG_GROWTH_THRESHOLD` | 0.02 h⁻¹ (the not-growing rate: below it a population is not growing) |
| `friendchip.runners._helpers.divisions._DIV_KEEP_FLOOR` | 0.50 (the floor: the keep fraction below which a level is refused) |
| `friendchip.runners._helpers.divisions._DIV_KEEP_RELATIVE_MIN` | 0.85 (the share: times the reference level's keep fraction) |
| `friendchip.runners._helpers.divisions._DIV_MIN_CHECKED` | 20 (the fewest checkable divisions at a level and at its reference) |

### Code

- `cell_number_rate()` computes the cell-number columns of `growth_data.csv`.
- `biomass_weighted_gaps()` and `cell_number_gaps()` compute the gaps the two agreement figures
  draw; `data_quality`'s advisory reads the first.
