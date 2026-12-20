# Command: `montage-review`

> Task-first guide: [[Guide Is My Experiment Done]].

## When to use it

Use it on every newly processed experiment, once `data_quality` has run. Use it again when a re-run of
`data_quality` draws other strips. `friendchip status` reminds you until it is done.

**What it is for.** `data_quality` checks that the growth tables match the cell outlines. It cannot tell
whether an outline is right. If the segmentation joined two cells, or a track jumped from one cell to
its neighbour, every automatic check still passes. The error shows up as an unusually high or low growth
rate. `data_quality` therefore draws the cells with the most extreme growth rates as filmstrips, for a
person to look at. This command walks you through that look and records it.

## Do this

```bash
CFG=<experiment>/friendchip_config.json
pixi run -e bioio friendchip montage-review --config $CFG            # 1. list the strips, with what to look for in each
pixi run -e bioio friendchip montage-review --config $CFG --sheet    # 2. write the sheet montage_review.csv
# 3. open each strip's PNG and write its verdict (artefact / real / unsure) in the sheet
pixi run -e bioio friendchip montage-review --config $CFG --record   # 4. record your look
```

The strips are PNGs under the experiment's `Growth_rates_analysis/whole_chamber/data_quality/`
(`<split>/data_quality_montage/<Channel>/`). Step 1 prints each one's path. Write a verdict only
for a strip you have opened. A review takes a few minutes: there are about eight strips per split.

## How to judge a strip

The command prints this, and the same text heads its `--help`:

    Each strip follows one tracked cell over a few frames: its outline in green,
    its area above each frame. The strips are the cells with the most extreme
    growth rates, where a segmentation or tracking error hides best.
    For each strip, ask: does the outlined object do what its growth rate says?

| Verdict | Write it when |
|---|---|
| `real` | one cell, outlined well in every frame, growing (or not) as its rate says |
| `artefact` | the outline is wrong: it jumps to a neighbour, covers two cells end to end, sits on a bright gap or the chamber edge, or covers only part of a cell |
| `unsure` | you cannot tell from these frames |

Each strip also comes with a **look for** line saying why it was drawn and what usually goes wrong
there (the sheet has it too, in `look_for`):

- **among the fastest**: check that one cell lengthens, not that the outline stretches onto a neighbour;
- **among the slowest**, or **shrinking or flat**: check for two cells merged, or an outline shrinking
  back onto one cell, or a fragment or a gap outlined;
- **after a sudden area jump** (a strip whose name ends `_seg<k>`): the tracker cut this track where
  its area jumped; check whether the outline now covers two cells end to end;
- **it divided**: check that the daughters are this cell's halves, not two cells that touched and
  separated.
- **flagged by a QC rule**: an automatic rule flagged this track. `data_quality_flags_whole_chamber[_<split>].csv`
  names the rule.

These three strips come from the demo experiment shipped in `examples/`. Each strip has a
fluorescence row (the channel the cell was called in) above a Phase row; judge the outline on both.

**A real strip.** One cell lengthens across the frames and the outline follows it, area 127 → 209;
the last frame shows the waist where it is about to divide:

![A real strip: one green cell lengthening to division, the outline following it](images/montage-review-real.png)

**An artefact: the outline hops between objects.** This strip reads as fast growth (1.19 h⁻¹, area
79 → 116 in 20 minutes). The outline turns from upright to tilted to diagonal and back from one frame
to the next, and in the fourth frame it sits on a dim object between two bright red cells. A cell in
a packed chamber does not turn like that every five minutes. The track jumps from object to object, and
the "growth" is the difference between them:

![An artefact: a red outline changing orientation every frame, hopping between objects](images/montage-review-artefact.png)

**An artefact: two cells end to end.** This strip reads as shrinkage (−0.54 h⁻¹, area 134 → 105). Up
to the third frame, the outline covers one long object that is two cells end to end. Then it turns
and settles on a single shorter cell. No cell shrank: the outline lost one of the two:

![An artefact: an outline over two cells end to end, then on one shorter cell](images/montage-review-artefact-two-cells.png)

When in doubt, write `unsure` and say what you saw in `note`.

## What the verdicts change

The verdicts change nothing in the tables: the review is a record that someone looked. It tells you how far
to trust the extremes. Several `artefact` verdicts in one channel mean that some of its fastest or slowest
growth is error. Trust that channel's median more than its spread and tails. Report a kind of artefact not
described above as an issue. After `--record`, `friendchip status` stops asking. It asks again if a re-run of
`data_quality` draws other strips.

Related: [[Analysis Data Quality]] → *The visual montage covers every channel* (how the
strips are chosen) and *How to interpret*, item 4.

## Next step

Check that `friendchip status` no longer asks for the review ([[Command status]]), then read the
experiment's results: [[Guide Is My Experiment Done]] says which to read first.

## Reference

### Flags

| Flag | Default | What it does |
|---|---|---|
| `--config` | `friendchip_config.json` in the directory `friendchip` runs in (under `pixi run`, the FriendChip checkout: [[CLI Common Flags]]) | The experiment's config; the montage is read from its `source_directory` |
| *(none)* | | Print how to judge a strip, then every strip (split, channel, position, track, growth, path, what to look for) and the review state; when a look is owed, print the next command |
| `--sheet` | | Write `montage_review.csv` beside the montage: one row per strip, `verdict` blank |
| `--overwrite` | off | With `--sheet`: replace a sheet that already holds verdicts. Without it `--sheet` refuses, so a half-done look is not lost. A sheet with no verdicts is replaced either way |
| `--record` | | Check the filled sheet against the current strips and write `_montage_review.json` |
| `--from <sheet>` | `montage_review.csv` beside the montage | With `--record`: read another sheet, for example one filled in on another machine |
| `--reviewer <name>` | your login name | With `--record`: who looked, stored in the record |
| `--json` | off | With the listing: print the state and the strips as JSON instead of the table |

`--sheet` and `--record` cannot be combined. `--overwrite`, `--from` and `--reviewer` do nothing
outside the mode they belong to, and `--json` changes only the listing.

All files live in the experiment's `Growth_rates_analysis/whole_chamber/data_quality/`.

### The sheet

One row per strip, in the montage indexes' order:

| Column | Content |
|---|---|
| `file` | the strip's PNG, relative to `data_quality/` (a split's strips sit under `<split>/`) |
| `split`, `channel`, `pos`, `trackID` | which cell track the strip shows. `trackID` is the lineage id, the label in `tracking_strack.h5`: for a track the jump gate split it is the original id, never the segment id the gate wrote into `track_output_strack_updated.csv` |
| `segment_index` | which part of that track the strip shows. 0 is the frames before the first area jump, or the whole track when it never jumped. k is the k-th segment after a jump (`_seg<k>` in the file name). Each segment has its own growth rate in every table. Blank in a montage drawn by an older FriendChip |
| `growth` | the number the draw ranked the segment by; see `growth_source` |
| `growth_source` | `sliding_window`: the segment's mean windowed growth rate from `growth_analysis`, in h⁻¹. `ln_area_proxy`: the slope of ln(area) per frame, used when `data_quality` ran before `growth_analysis` had written that rate. It ranks the tracks and is not a rate |
| `divided` | the track records a division |
| `look_for` | what to look for in this strip, from why it was drawn (see *How to judge a strip*) |
| `flagged` | the track has an L1 flag row (geometry, lineage links, growth-rate recompute; see [[Analysis Data Quality]]), the soft ellipse-area check included. Flag rows are kept for the first 500 offending cells or tracks per rule in each position × channel. A track past that cap reads unflagged. A geometry or lineage flag marks every segment's strip of the track. A growth-rate recompute flag marks one segment's strip only |
| `verdict` | **yours to fill**: `artefact`, `real` or `unsure` (case does not matter) |
| `note` | optional: what you saw |

### What `--record` refuses

It writes nothing and lists every problem when the sheet:

- has a blank verdict, or one that is not `artefact`, `real` or `unsure`;
- is missing a strip of the current montage;
- has a row for a strip the current montage did not draw (the sheet was filled in against another
  draw);
- does not exist (write one with `--sheet` first), or there are no strips to review.

A blank `--reviewer` falls back to your login name; a name of only spaces is refused.

### The record

`_montage_review.json` holds who looked (`reviewer`), when (`reviewed_at`, UTC), the verdict counts, and each
strip's verdict and note. It also holds the sha256 of every montage index it covered. Any change to an index
row turns the review **stale**, and `status` then asks for a new one:

| What happened | The review |
|---|---|
| `data_quality` drew other strips | stale |
| The same strips came back with another `growth` or `growth_source`. `growth_analysis` was re-run with other settings, or `data_quality` ran once before it (`ln_area_proxy`) and once after (`sliding_window`). | stale |
| The montage was drawn by an older FriendChip, and the first re-run added the `segment_index` column | stale, even when the same strips come back |
| A redraw only repainted the PNGs | stays as it was |

### Review states

| State | Meaning | `status` |
|---|---|---|
| `no_montage` | nothing drawn (`data_quality` not run, a test run, or no tracks to draw) | silent |
| `checked` | the montage was drawn by an older FriendChip version, before this record existed; it counts as looked at, and nothing is written into it | says *checked* |
| `not_reviewed` | strips exist and no record does (or an index cannot be read) | warns |
| `stale` | a record exists, but the strips changed since | warns, naming the changed indexes |
| `reviewed` | a record covers the current strips | says who and when, with the counts |

### `--json`

`--json` prints the listing as data, for a script or an agent. Stdout holds the JSON and nothing else.

| Field | Content |
|---|---|
| `state` | the review state, above |
| `n_strips` | how many strips the montage has |
| `reviewer`, `reviewed_at`, `counts` | who looked, when, and how many of each verdict |
| `changed` | the indexes that differ from the ones the review covered |
| `record`, `sheet` | the paths of the two files |
| `strips` | each strip, with the sheet's columns except `verdict` and `note`, and its absolute `path` |

### Exit code

`0`, also when nothing has been drawn or a look is still owed. `1` when the config or its
`source_directory` is missing, or `--sheet` / `--record` refused.
