# Analysis: Reporter Expression

> How to set the experiment up: [[Pipeline Stage Commands]] → *When fluorescence measures expression*.

**Stage:** `single_cell_analysis` · **Env:** `bioio` · **Output:** `singlecell_expression_*` in `Growth_rates_analysis/whole_chamber/single_cell/`

For one strain whose every cell carries reporters, the fluorescence is the measurement and not a strain
label. This page covers what `single_cell_analysis` draws from it. The stage's other views, and what they
share with these, are on [[Analysis Single-Cell Physiology]].

## What you do with it

You have an experiment with `acquisition.fluorescence_is_expression` on, and you want to know how bright each
reporter is, when that changes, and whether it differs between conditions.

- Run `lineage` and `growth_analysis` first, then the `single_cell_analysis` stage
  ([[Analysis Stage Commands]]). The stage writes a folder per split. `intensity_analysis` has no effect here.
- Start from each reporter's time course. Then open the total, which growth does not dilute.
- Read all four backgrounds in every figure before you conclude anything (*How to interpret* 1).
- If one position's reporter readout is wrong and its growth is fine, declare that readout out
  (*A position whose reporter readout you declared out*).

## Reading the figures

Each name ends `_whole_chamber[_<split>].png`. Every figure shows the four backgrounds side by side.

| Figure | What it shows | How to read it |
|---|---|---|
| `singlecell_expression_<channel>_over_time` | The reporter minus each background against hours, one curve per level: the mean over positions ± 95% CI | Shows when the reading changes. It is a concentration: growth lowers it |
| `singlecell_expression_<channel>_vs_<axis>` | Each position's median against the grouping axis, with the mean ± 95% CI | Compare the gap between levels with the spread of the positions within one |
| `singlecell_expression_<channel>_vs_growth` | Expression against the same cell-frame's growth rate, with Pearson r in each title | Shows whether bright cells grow slower or faster. With steady synthesis, dilution alone gives a negative r |
| `singlecell_expression_<channel>_total_over_time` | Top: what each lineage holds in total. Middle: how fast each cell's total changes. Bottom: the share of lineages still tracked, and the share of branches lost | Read the bottom row first. A step in the top row where the untracked share rises is cells leaving |

## How to interpret

1. **Read every background.** No background is established as the right one, and no view picks one. A
   difference that holds under one background alone is not established. *The four backgrounds*, under
   Reference, says where each one misleads.
2. **Keep a condition where the reporter should be off.** There is no bleed-through correction: a reading also
   holds the other reporter's light and the chamber's, and every figure says so. The off condition is your
   control.
3. **The time course is a concentration.** It falls while cells grow faster than they make the protein. Where
   growth stops it holds, even if the cells make none. Read it beside the growth rate.
4. **Two fluorescent proteins mature at different speeds.** An onset in one is not comparable with an onset in
   the other.
5. **Compare levels against the spread between positions.** A difference between levels smaller than the spread
   between one level's positions is not established by one experiment. The spread is in
   `singlecell_expression_positions`, and as `position_median_min_minus_<bg>` and
   `position_median_max_minus_<bg>` in the summary.
6. **Depth can look like expression.** A reading that changes with depth under `gap` and `outside` but not
   under `local` is the field, not the cells. Near the opening, `local` still leaves part of a steep gradient
   ([[Analysis Chamber Depth]]). The per-position median pools every depth.
7. **The width is not the shape.** The IQR and the MAD cannot tell one broad population from a dim majority
   with a bright minority. They also pool every frame: a reading that changes over time widens them as much as
   cell-to-cell variation does. Where the median is near zero, `mad_over_median_minus_<bg>` is unstable: use
   the IQR and the MAD in counts.
8. **A flat total in a growing lineage means no net new protein.** Growth does not dilute a total, and a
   division only splits it.
9. **Lost branches take their share of the total with them.** A step down where `lineage_untracked_share`
   rises, or where `lineages_tracked_share` or `n_positions_lineage_total_minus_<bg>` drops, is a change of
   membership, not of expression. Compare frames only where the untracked share is small. The branches that
   stay divided less and sit deep in the chamber.
10. **A background error grows with the lineage.** A background wrong by a fixed amount adds that amount × the
    lineage's whole area, and the sum rises as synthesis would. Where the backgrounds give different slopes,
    the background drives the slope. A total can be negative.
11. **The rate is the derivative of a noisy reading.** On a post-jump segment the mask, and its total, may
    cover two cells. The lineage total reads pre-jump segments only.

## Next step

- Where in the chamber a reporter is bright, and how fast the cells make it (promoter activity):
  [[Analysis Chamber Depth]].
- Whether bright lineages leave more descendants: [[Analysis Lineage Selection]].
- The growth rate to read beside the time course: [[Analysis Growth Over Time]].
- Shape, division and size in the same cells: [[Analysis Single-Cell Physiology]].

## Background

### What question it answers

*How much of each reporter do the cells hold, and when does that change?* The time course gives the
concentration per level. The comparison with growth shows how far it goes with dilution. The total over a
lineage asks whether the cells made new protein, whatever their growth.

### Where the method comes from

The views are FriendChip's own: descriptive statistics of each cell's mean intensity over its mask. The four
backgrounds are FriendChip's definitions too.

### Why it is used here

- **No part of a packed chamber is free of the cells' light.** A background taken between cells holds their
  spill, and one taken outside the chamber misses what fills it. A result seen under one background alone may
  be that background's error.
- **Positions are the replicates.** Cells in one chamber share a medium supply. Each position therefore gives
  one median per frame, and the interval is over positions.
- **Growth changes a concentration by itself.** Slower growth dilutes the protein less, and the reading can
  rise with no change in synthesis. Growth does not dilute the total over a lineage.
- **Cells leave through the opening.** A lineage's total falls when a branch leaves, and the figure shows the
  tracked share beside it.

### The mathematics

```
A    = a mask's area (µm²)
E    = the cell's mean reporter intensity − a background
       (the gap, outside, local and band backgrounds, each separately)
       per frame: the median E per position, then mean ± 95% CI over positions

F    = E · A, per background                                   (counts µm²)
lineage total at t = Σ F over the founder's descendants still tracked at t
rate = dF/dt along each cell's own track segment
       per frame: the median per position, then mean ± 95% CI over positions

untracked share = lost branches / (tracked cells + lost branches)
```

"Mean ± 95% CI over positions" is mean ± t₀.₉₇₅,ₙ₋₁ · SD/√n over the level's n positions.

### What it cannot tell you

- **How many molecules a cell holds.** The readings are camera counts.
- **Which background is right.** The data do not say.
- **When the promoter switched on.** The protein matures after it is made, and the reading lags behind.
- **What the lost branches held.** The untracked share counts them and does not estimate their total.

## Reference

### The four backgrounds

The readout is each reporter's `intensity_mean_<channel>` minus a background, per reporter and per split. Every
table has a column for each background. [[Pipeline Stage Commands]] → *When fluorescence measures expression*
says how `lineage` measures them.

| `<bg>` | Subtracts | Where it misleads |
|---|---|---|
| `gap` | `background_gap_<channel>`: the unsegmented pixels in the crop, one number per frame | rises with the signal and can hide a real difference; a field that varies along the chamber reads as expression that varies with depth |
| `outside` | `background_outside_<channel>`: the frame beyond the crop, one number per frame | misses whatever fills the chamber; the same depth problem as `gap` |
| `local` | `background_local_<channel>`: the cell-free pixels around that cell | follows the field, but collects the neighbours' light. A bright cell among bright cells reads low, and a count of bright cells is too small where they cluster. Blank in a packed neighbourhood |
| `band` | `background_band_<channel>`: the cell-free pixels at that cell's depth, across the chamber | follows the field along the chamber, not across it at one depth; leaves a bright cell's spill in its dim neighbours' readings |

### Files

| File | What it holds |
|---|---|
| `singlecell_expression_<channel>_over_time.png`, `singlecell_expression_<channel>_over_time.csv` | the time course: one curve per level against hours, the mean over positions of each position's median cell-frame, ± 95% CI across positions (no band for one position) |
| `singlecell_expression_<channel>_vs_<axis>.png` | each position's median against the grouping axis (mean ± 95% CI), on any axis |
| `singlecell_expression_<channel>_vs_growth.png` | hexbin of expression against the cell-frame's signed growth, Pearson r in each title |
| `singlecell_expression_summary.csv` | one row per reporter × level |
| `singlecell_expression_positions.csv` | one row per reporter × channel × level × position, every position kept and flagged |
| `singlecell_expression_<channel>_total_over_time.png`, `singlecell_expression_<channel>_total_over_time.csv` | what each lineage holds, and how fast each cell's total changes (*The total*) |

Cells are tracked on Phase. The views read every segment of a track, and time is the recorded frame time
([[Analysis Single-Cell Physiology]] → *What every view shares*).

### Columns

Columns of the time-course, summary and per-position tables:

| Column | In | What it holds |
|---|---|---|
| `hours`, `n_cells`, `n_positions` | time course | the mean time over positions, and the counts |
| `position_mean_minus_<bg>`, `position_ci95_minus_<bg>` | time course | the values drawn |
| `median_raw`, `median_background_<bg>`, `median_minus_<bg>` | all three | pooled medians of the raw reading, of each background, and of each difference |
| `n`, `n_minus_<bg>` | summary, positions | cell-frames, and those with a reading on that background (fewer where `local` is blank) |
| `q25_minus_<bg>`, `q75_minus_<bg>`, `iqr_minus_<bg>` | summary, positions | the quartiles and their difference |
| `mad_minus_<bg>`, `mad_over_median_minus_<bg>` | summary, positions | the median absolute deviation from the median, in counts; and that ÷ the median, a coefficient of variation that resists a long tail. Blank where the median is zero or below |
| `position_median_min_minus_<bg>`, `position_median_max_minus_<bg>` | summary | the range of the kept positions' medians |
| `mean_raw`, `mean_minus_<bg>`, `pearson_r_minus_<bg>`, `spearman_r_minus_<bg>` | summary | means, and the correlations with growth |
| `bleed_through_correction` | summary, positions | always `"none"` |
| `n_positions_reporter_excluded` | time course, summary | positions whose reporter readout you declared out |

### The total

A cell-frame's **total** is (its mean − a background) × its mask area, in counts µm². The figure has a panel per
background in its first two rows:

| Row | What it shows |
|---|---|
| **Lineage total** | per founder (a track on the split's first frame with no mother in the table), the sum of its descendants' totals through every division, over the descendants still tracked |
| **Rate** | d(total)/dt of each cell along its own track segment, centred on the recorded times (one-sided at a run's ends), never across a division or a jump |
| **What the totals rest on** | `lineages_tracked_share` = `n_lineages_tracked` ÷ `n_lineages`; and `lineage_untracked_share` = `n_lineage_branches_untracked` ÷ (`n_lineage_cells_tracked` + `n_lineage_branches_untracked`) |

- The first two rows draw each position's median, then the mean ± 95% CI across positions. The last pools the
  counts over the level's positions.
- **When a branch is tracked.** It is present on its pre-jump segment, or it divided earlier into two
  daughters that are tracks of the table. A branch that exits, is lost or jumps in area leaves the sum for
  good, even if a track comes back.
- A founder with no tracked descendant has no sum. An unmeasured tracked cell blanks its founder in that frame.
- The untracked share counts each lost branch once, whatever it divided into since: it is a lower bound on the
  cells missing.

The table gives, per level and frame, `hours`, `n_positions`, the counts and shares above,
`n_positions_reporter_excluded`, and per background:

| Column (`<value>` is `lineage_total` or `rate`) | What it holds |
|---|---|
| `n_lineages_tracked_minus_<bg>`, `n_rate_minus_<bg>` | founders summed; cell-frames with a rate |
| `n_positions_<value>_minus_<bg>` | positions with a value in that frame |
| `position_mean_<value>_minus_<bg>`, `position_ci95_<value>_minus_<bg>` | the values drawn |

### A position whose reporter readout you declared out

It leaves every pooled reporter view and nothing else: its growth, divisions and size stay. The setting is
`acquisition.reporter_excluded_positions`, with a reason ([[Pipeline Stage Commands]] → *A position whose
reporter readout is wrong*).

- The per-position table keeps its row, flagged `reporter_excluded`. The figures' foot captions, the stage
  message and `details.reporter_excluded` name it.
- A level whose every position is declared out has no row, and the log says so. When every position is out, no
  reporter file is written.

### Re-runs and verify

[[Analysis Single-Cell Physiology]] → *Which splits a re-run redoes* and *What verify expects* cover these files
with the stage's others.

## Edge cases

| What you find | What it means | What to do |
|---|---|---|
| The stage stops and names a table and a reporter's column | the lineage table was built before the reporter columns, or without the setting | run `lineage` and `growth_analysis` again |
| No `singlecell_expression_positions`, or no `total_over_time` files | the views are newer, and `verify` reads the run incomplete | re-run `single_cell_analysis` |
| No reporter file at all, with the setting on | every position read was left out of the pooled views | read the log, and check `acquisition.reporter_excluded_positions` |
