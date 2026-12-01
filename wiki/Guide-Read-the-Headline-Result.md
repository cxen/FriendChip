# Guide: Read the Headline Result

**Stage:** `growth_analysis` · **Env:** `bioio` · **Output:** `Growth_rates_analysis/<scope>/`

FriendChip writes many figures; two of them carry the headline. In a co-culture the first is the
**interface** result: the growth rate of the cells that have enough of the partner strain nearby, a
partner-rich subpopulation, at each level of what the experiment varies, in each split. The second
is the same figure over the **whole chamber**, every cell of each strain; it is the figure
`growth_analysis` sends with its notification. This guide says where each is, how to read it, which
table holds its numbers, and what it cannot tell you.

## Before you start

- The experiment is done: `status` is clean, the `data_quality` verdict is TRUSTWORTHY and the
  montage review is recorded ([[Guide Is My Experiment Done]]). A growth rate read before those
  checks may be a segmentation error.
- Every output below is written **once per split**, in a `<split>/` folder and with the split at
  the end of the file name. Read each split on its own: a split is a different medium, and a mean
  across splits describes none of them.
- Every output is also written **once per scope**, a folder under `Growth_rates_analysis/` whose
  name is in the file name too. A scope is a set of cells: `whole_chamber/` holds every cell, and an
  interface scope holds the partner-rich ones. Never pool two scopes.
- The interface scopes need two strains and the `proximity` stage's table. A monoculture has only
  `whole_chamber/`; read sections 3 and 4 and skip the rest.

## 1. Where is the interface figure?

```
Growth_rates_analysis/interface_<R>um/plots/<split>/growth_rates_all_windows_interface_<R>um_<split>.png
```

There is one interface scope per configured distance R (`growth_radius_analysis.distances_microns`,
by default 5, 10 and 15 µm), so one such figure per distance and split. A cell counts as at the
interface at a frame when the partner strain covers at least a set share of the disc of radius R
around it (`growth_radius_analysis.interface_threshold`, a share per distance, rising with R so
that each distance keeps roughly the closest quarter of cells).

In `interface_<R>um/`, the auxotroph's series holds only its interface cells, and the prototroph's
series is its whole chamber, so the figure sets the partner-rich auxotroph beside its partner's
whole population. Its sibling `interface_both_<R>um/` selects both strains' cells the same way,
each against the other; a co-culture whose sample sheet names no prototroph–auxotroph pair gets
only that one.

On an experiment without splits there is no `<split>/` folder and no `_<split>` ending.

## 2. How do I read it?

One series per channel (each strain, in its colour), on one set of axes. Along the x-axis, the
levels of the grouping factor (the dose, or the medium, or whatever the sample sheet varies); on
the y-axis, the growth rate in h⁻¹. Each point is the mean over the level's positions, with ± one
standard deviation **across positions**: the spread is between chambers, the replicates of one
experiment, not between cells.

The growth rate is the slope of ln(cell area) over a short sliding window along each cell's track,
averaged over every window ([[Analysis Growth Rate Metric]]); in an interface scope, only the
windows whose cell was at the interface. The average takes every window, shrinking ones included:
a population that stops growing reads as stopped.

Read the interface rate **beside the same strain's whole-chamber rate**, in the same split and at
the same level (section 3). The gap between the two is what being among the partner's cells goes
with. The table's `interface_kept_share` says what share of the strain's cells the cut kept: a gap
drawn from a small share rests on few cells.

A position the replicate gate leaves out is not among the points, and a note on the figure says
which and why (below).

## 3. Where is the whole-chamber figure?

```
Growth_rates_analysis/whole_chamber/plots/<split>/growth_rates_all_windows_whole_chamber_<split>.png
```

It is drawn and read like the interface figure, over every cell of each strain. It is the figure
the notification sends, the reference the interface rate is read against, and the only headline a
monoculture has.

## 4. Where are the numbers?

Each scope has its own table, `Growth_rates_analysis/<scope>/growth_data.csv` (for example
`interface_10um/growth_data.csv` and `whole_chamber/growth_data.csv`), one row per position ×
channel × split:

| Column | What it is |
|---|---|
| `growth_rate_all_windows` | the headline rate: every window averaged |
| `growth_rate` | the positive-only rate: only the windows in which the cell grew |
| `cells_per_frame_median` | how many cells of that channel the chamber held, the median over frames |
| `interface_kept_share` | interface tables only: the share of the strain's cell-frames the interface cut kept (1.0 on the unselected prototroph row of `interface_<R>um`) |

The positive-only figure, `growth_rates_positive_only_<scope>_<split>.png`, sits beside each
headline and is never below it. The two box-and-whisker figures (`growth_rates_bw_*`) show the same
rows as distributions.

## How to interpret

1. **Compare the interface with the whole chamber, strain by strain.** Within one split and one
   level, the auxotroph's interface rate against its whole-chamber rate says how the partner-rich
   cells differ from the population. Read the same gap in a split whose medium already supplies
   everything both strains need, as the reference for what a gap looks like there.
2. **An interface scope is a subset, not a distance result.** The discs at different R are nested,
   so a trend across them cannot separate many far neighbours from a few close ones. Cells near the
   partner also differ from the rest in where they sit in the chamber and how crowded they are, so a
   gap is an association, not the partner's effect alone. The partner-density analysis that holds
   those apart is in [[Analysis Radius Correlation]].
3. **Compare levels within one split and one channel.** A rate that falls with the level means the
   level slows that strain there; a flat line means it does not change its growth.
4. **Compare the headline with the positive-only rate.** When the positive-only rate stays up while
   the headline falls, part of the population has stopped or is shrinking; when both fall together,
   the cells grow more slowly. [[Analysis Growth Rate Metric]] → *Which one should I use?* takes
   this further.
5. **The mean leans towards cells observed longest.** Each window counts once, so a cell tracked
   for 40 frames weighs four times one tracked for 10. In a chamber with one exit, cells near the
   opening wash out soonest, so read the number as what the average cell-hour did.
6. **A split that starts with a medium switch may hold a transition.** Its mean averages the
   adjustment with the steady growth after it. Check the split's time course first
   ([[Analysis Growth Over Time]]); it draws the interface and the whole chamber over time too.
7. **A difference you see is not yet a difference you can claim.** How sure it is comes from the
   statistics, next.

What the figures cannot tell you: whether a difference between levels or scopes is larger than
chamber-to-chamber variation, whether it holds in another experiment, or why the strains grow as
they do.

## Next step

[[Guide Compare Doses and Replicates]]: test whether the levels differ, fit the dose response, and
pool experiments; each runs per scope.

## Reference

### Reference pages

- [[Analysis Growth Analysis]]: every column of `growth_data.csv`, every figure, the scopes and the
  interface cut.
- [[Analysis Growth Rate Metric]]: the rate, the sliding window and the two averages.
- [[Analysis Growth Over Time]]: the rate frame by frame through each split, per scope.

### The replicate gate

A position × channel whose chamber held too few cells is not a replicate: it is left out of every
per-level mean and statistic, and the figures note it. The threshold is
`growth_analysis.min_cells_per_frame` (default 20), compared with `cells_per_frame_median` in the
whole chamber's table. In a co-culture, in a split that carries the dose, a position whose
prototroph or auxotroph falls below it leaves with both.
A position you exclude yourself, in `growth_analysis.excluded_positions` with a reason, is left out
the same way. Every row stays in `growth_data.csv`, flagged.
