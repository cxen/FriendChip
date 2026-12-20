# Guide: Read the Headline Result

**Stage:** `growth_analysis` · **Env:** `bioio` · **Output:** `Growth_rates_analysis/<scope>/`

FriendChip writes many figures. Read two of them first:

- The **interface** figure, in a co-culture: the growth rate of the cells with enough of the partner
  strain nearby. These cells are a partner-rich subpopulation. The figure shows them at each level of
  what the experiment varies, in each split.
- The **whole-chamber** figure: the same for every cell of each strain. `growth_analysis` sends this
  figure with its notification.

This guide says where each figure is, how to read it, which table holds its numbers, and what it cannot
tell you.

## Before you start

- The experiment is done: `status` is clean, the `data_quality` verdict is TRUSTWORTHY and the
  montage review is recorded ([[Guide Is My Experiment Done]]). A growth rate read before those
  checks may be a segmentation error.
- Every output below is written **once per split**, in a `<split>/` folder and with the split at
  the end of the file name. Read each split on its own. Each is a different medium, and a mean across
  splits describes none of them.
- Every output is also written **once per scope**, a folder under `Growth_rates_analysis/` whose
  name is in the file name too. A scope is a set of cells. `whole_chamber/` holds every cell, and an
  interface scope holds the partner-rich ones. Never pool two scopes.
- The interface scopes need two strains and the `proximity` stage's table. A monoculture has only
  `whole_chamber/`: skip section 1.

## 1. Where is the interface figure?

```
Growth_rates_analysis/interface_<R>um/plots/<split>/growth_rates_all_windows_interface_<R>um_<split>.png
```

There is one interface scope per configured distance R (`growth_radius_analysis.distances_microns`,
by default 5, 10 and 15 µm). Each distance and split has one such figure.

A cell counts as at the interface at a frame when the partner strain covers at least a set share of the
disc of radius R around it. The share is `growth_radius_analysis.interface_threshold`, one value per
distance. It rises with R, and each distance keeps roughly the closest quarter of cells.

Two folders differ in which cells they select:

| Folder | Auxotroph | Prototroph |
|---|---|---|
| `interface_<R>um/` | interface cells only | every cell of the chamber |
| `interface_both_<R>um/` | interface cells only | interface cells only |

A co-culture whose sample sheet names no prototroph–auxotroph pair gets only `interface_both_<R>um/`.

On an experiment without splits there is no `<split>/` folder and no `_<split>` ending.

## 2. How do I read it?

- **Series:** one per channel, each strain in its colour.
- **X-axis:** the levels of the grouping factor (the dose, the medium, or whatever the sample sheet
  varies).
- **Y-axis:** the growth rate, in h⁻¹.
- **Points and bars:** the mean over the level's positions, ± one standard deviation **across
  positions**. The spread is between chambers, the replicates of one experiment, not between cells.

The growth rate is the slope of ln(cell area) over a short sliding window along each cell's track,
averaged over every window ([[Analysis Growth Rate Metric]]). For a strain that the interface cut
selects, only the windows whose cell was at the interface count. Windows in which the cell shrinks count too: a population that
stops growing reads as stopped.

Read the interface rate **beside the same strain's whole-chamber rate**, in the same split and at
the same level (section 3). The gap between the two is the difference that goes with being among the
partner's cells. The table's `interface_kept_share` says what share of the strain's cells the cut kept.
A gap from a small share rests on few cells.

The replicate gate (under Reference) can leave a position out of the points. A note on the figure then says
which position and why.

## 3. Where is the whole-chamber figure?

```
Growth_rates_analysis/whole_chamber/plots/<split>/growth_rates_all_windows_whole_chamber_<split>.png
```

Read this figure like the interface figure. It covers every cell of each strain, and is the reference for
the interface rate. In a monoculture it is the only one of the two.

## 4. Where are the numbers?

Each scope has its own table, `Growth_rates_analysis/<scope>/growth_data.csv` (for example
`interface_10um/growth_data.csv` and `whole_chamber/growth_data.csv`), one row per position ×
channel × split:

| Column | What it is |
|---|---|
| `growth_rate_all_windows` | the main rate, drawn in both figures: every window averaged |
| `growth_rate` | the positive-only rate: only the windows in which the cell grew |
| `cells_per_frame_median` | how many cells of that channel the chamber held, the median over frames |
| `interface_kept_share` | interface tables only: the share of the strain's cell-frames the interface cut kept (1.0 on the unselected prototroph row of `interface_<R>um`) |

The positive-only figure, `growth_rates_positive_only_<scope>_<split>.png`, sits beside each main figure.
Its rate is never below the main rate. The two box-and-whisker figures (`growth_rates_bw_*`) show the same
rows as distributions.

## How to interpret

1. **Compare the interface with the whole chamber, strain by strain.** Within one split and one
   level, the auxotroph's interface rate against its whole-chamber rate says how the partner-rich
   cells differ from the population. Read the same gap in a split whose medium already supplies
   everything both strains need. That gap is the reference.
2. **An interface scope is a subset, not a distance result.** The discs at different R are nested.
   A trend across them cannot separate many far neighbours from a few close ones. Cells near the
   partner also differ in where they sit in the chamber and how crowded they are. A gap is therefore an
   association, not the partner's effect alone. [[Analysis Radius Correlation]] holds the partner-density
   analysis that separates them.
3. **Compare levels within one split and one channel.** A rate that falls with the level means the
   level slows that strain there; a flat line means it does not change its growth.
4. **Compare the main rate with the positive-only rate.** When the main rate falls and the positive-only
   rate stays up, part of the population has stopped or is shrinking. When both fall together, the cells
   grow more slowly. [[Analysis Growth Rate Metric]] → *Which one should I use?* takes
   this further.
5. **The mean leans towards cells observed longest.** Each window counts once, so a cell tracked
   for 40 frames weighs four times one tracked for 10. In a chamber with one exit, cells near the
   opening wash out soonest. Read the number as what the average cell-hour did.
6. **A split that starts with a medium switch may hold a transition.** Its mean averages the
   adjustment with the steady growth after it. Check the split's time course first
   ([[Analysis Growth Over Time]]), drawn for the interface and for the whole chamber.
7. **A difference you see is not yet a difference you can claim.** The statistics say how sure it is (next step).

What the figures cannot tell you: whether a difference between levels or scopes is larger than
chamber-to-chamber variation, whether it holds in another experiment, or why the strains grow as
they do.

## Next step

[[Guide Compare Doses and Replicates]]: test whether the levels differ, fit the dose response, and
pool experiments. Each of these runs per scope.

## Reference

### Reference pages

- [[Analysis Growth Analysis]]: every column of `growth_data.csv`, every figure, the scopes and the
  interface cut.
- [[Analysis Growth Rate Metric]]: the rate, the sliding window and the two averages.
- [[Analysis Growth Over Time]]: the rate frame by frame through each split, per scope.

### The replicate gate

Three rules leave data out of every per-level mean and statistic, and the figures note it:

- **Too few cells.** A channel of a position is not a replicate, and leaves, when its
  `cells_per_frame_median` in the whole chamber's table is below `growth_analysis.min_cells_per_frame`
  (default 20).
- **A partner with too few cells.** In a co-culture, in a split that carries the dose, a position leaves with
  both strains when its prototroph or its auxotroph is below that threshold.
- **Your own exclusion.** A position in `growth_analysis.excluded_positions`, with a reason, leaves with both
  strains.

Every row stays in `growth_data.csv`, flagged.
