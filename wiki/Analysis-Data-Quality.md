# Analysis: Data Quality

> Task-first guide: [[Guide Is My Experiment Done]].

**Stage:** `data_quality` · **Env:** `bioio` · **Output:** `Growth_rates_analysis/whole_chamber/data_quality/`

`data_quality` checks the basic per-cell columns before you trust any analysis built on them. It
measures the columns again by a second route, compares them with the stored ones, and writes one
verdict. If the verdict is REVIEW NEEDED, fix that before you read any growth or interaction result.

## What you do with it

You have processed an experiment and want to know whether its per-cell tables can be trusted.

1. Run the stage. [[Command reanalyse]] runs `data_quality` third, after `proximity` and
   `growth_analysis` and before every statistic. You can also run the stage alone
   ([[Analysis Stage Commands]]).
2. Read the verdict in `data_quality_verdict.json`, or run `friendchip status`
   ([[Command status]]). TRUSTWORTHY means the tables agree with the masks and images they were
   measured from. REVIEW NEEDED means a check failed or a result is missing (*How to interpret* 1).
3. On a new experiment, open the montage strips and record a verdict for each with
   [[Command montage-review]] (*How to interpret* 4). `friendchip status` asks until you do.
4. Read the advisory names in the stage message: a collapsed chamber, a strain washing out, a
   cell-size gap, a crop holding two chambers, a medium switch. They never change the verdict. What
   to do about a named position is your decision.

## Reading the figures

Each figure is drawn per split, in the split's folder. An unsplit experiment has no split folder.
The switch figures are drawn once, at the base.

| Figure | What it shows | How to read it |
|---|---|---|
| `data_quality_montage/<Channel>/Pos<NN>_track_<id>[_seg<k>]_whole_chamber.png` | One track over a few evenly spaced frames, the mask outlined. One row is the channel's own image, the other the Phase image. | Does the outline follow one cell on the Phase row in every frame? *How to interpret* 4 lists what an artefact looks like. |
| `data_quality_parity_<channel>_whole_chamber[_<split>].png` | Each sampled cell's stored area and mean intensity against the recomputed value. The dashed line marks equal values. | Every point should sit on the line. A point off the line is a cell whose stored column disagrees with its mask. |
| `data_quality_tracking_qc_whole_chamber[_<split>].png` | Four panels: median track length, the share of short tracks, the daughters-over-mother area ratio of each division, and cells per frame. | These are diagnostics, never a pass or fail. Healthy divisions in this pipeline sit near 1.5, not on the dashed line at 1. |
| `data_quality_medium_switch_whole_chamber.png` | Cell size and elongation rate, per position (thin) and over positions (black), and the backgrounds when the tables carry any. Lines mark each declared switch (black, dashed), disturbance (orange) and growth change (purple). | Where a candidate switch sits against your declared one. Confirm it on the depth × time map before you declare a split (*How to interpret* 5). |
| `data_quality_switch_<frame>_whole_chamber.png` | One figure per declared switch, a few hours either side, a line per strain. The top panel is the elongation rate, with the followed cells' mean before and after as thick bars. Below are median cell area, each background when the tables carry one, and three tracking rates: new tracks with no mother, tracks lost or exited, and steps over the growth gate. | Does a line jump on one frame, or bend and stay bent? In one strain or both? Did the tracking rates jump on the same frame (*How to interpret* 9)? |
| `data_quality_switch_frames_<frame>_Pos<NN>_whole_chamber.png` | The whole chamber on each frame around a declared switch, a row per channel, every tracked cell outlined, one contrast per row. Three positions: the largest, the middle and the smallest step in cell size. | Did the image blur, brighten or shift, and did the outlines follow the cells through it? |

## How to interpret

1. **Read the verdict first.** TRUSTWORTHY: go on. REVIEW NEEDED: look in this order.
   - `coverage.complete` and `splits_without_result` say whether a job or a split gave no result. A
     job is one position × channel in one split. Fix the cause and re-run.
   - The per-layer summaries say which check failed, and on which positions and channels.
   - `coverage.sampled` says how many positions the claim covers.
   - `parity_l2b.raw_complete` says whether the raw images were compared everywhere.
2. **A low raw correlation means the images moved, not the masks.** The raw-image correlation of
   layer L2b falls when raw frames are stabilised differently from their masks.
3. **An L2b raw failure reaches the intensity columns and the displayed images only.** Area,
   centroid, axis length, lineage links and growth rates come from the masks, and stay correct.
4. **Look at the montage on every new experiment.** The verdict compares the tables with the
   segmentation and tracking, not with the cells. Two cells merged and split again form a valid
   "division" that passes every check. Open the lowest- and highest-growth strips of each channel in
   each split, and judge the outline on the Phase row:

   | What you see | What the table reads |
   |---|---|
   | The outline drops one of two merged cells, or hops to another cell in a packed field | Shrinkage. Fragments of a cell show up at tiny area. |
   | The outline hops from one cell onto two or more cells end to end: a sudden jump in length, with no cell visibly elongating | Fast growth |
   | A `_seg<k>` strip: the track after the jump gate cut it at such a jump | Its own growth rate in every table. Judge its frames on their own. |
   | The outline wobbles on a cell that barely grows | Slightly positive growth |
   | The outline sits on a Phase-bright gap between cells, or on the chamber edge | Growth, as the gap changes size |
   | A mask ends flat against the image border while its cell slides out | Shrinkage |
   | One outline joins a live cell to a Phase-pale object with no fluorescence in either channel, most likely a lysed cell | A rate near zero, because the area stays flat for hours |

   A mask over a cell with little or no fluorescence is usually real: the identity rule placed a
   Phase object in that channel. Strips drawn because a rule flagged them mostly show real growth.
   Record the look with `friendchip montage-review`, one verdict per strip
   ([[Command montage-review]]). Report a new kind of artefact as an issue.
5. **The medium-switch and steady-state lines are pointers, not results.** Their thresholds are not
   calibrated. A candidate switch says where to look in the movie. A steady interval says the depth
   profile held within tolerance, and a slow change can do that for hours. Confirm on the map and
   the switch figure before you declare a split.
6. **"Cannot be checked" does not mean "agrees".** A declared switch inside untracked frames is
   listed in `declared_unchecked`, and the settling after it is not seen. To see a split's settling,
   the split must start at its switch. On a tree tracked over the whole movie, re-run
   `growth_analysis` to cut the split again. On a tree tracked per split, or for a switch outside
   the tracked frames, re-track.
7. **A window can mix two states.** `plateaus_max` above 1 means the window spans two plateaus.
   Frames not steady mean the window includes a transient. Look, and perhaps move the window: the
   analysis corrects neither.
8. **Compare all cells with the followed cells at a switch** (`cohort_rates`). If the rate over all
   cells drops and the followed cells' rate does not, the cells in the chamber changed: slow cells
   arrived, fast ones left, or tracks broke. If both move, the cells changed pace. Check first that
   the followed cells are still much of the chamber (`cohort_cells_at_end` against `cells_at_end`).
9. **Read a jump at a switch from several lines together** (`switch_evidence`). It reports numbers and
   does not judge them.
   - A step in cell size on one frame, in most positions, is what a focus or pressure jump looks like.
     Open the frame strips. A change of slope that starts later (`delay_h`) and lasts is a change in growth.
   - Set each number at the switch against `maximum`, not only `median`: it is itself the largest of the
     few frames around the switch. A disturbance soon after the switch is part of that `maximum`:
     `disturbances` lists it.
   - Births, lost tracks or gate steps far above their usual rate mean the tracks broke there. Growth
     rates fitted across that frame then rest on fewer, or wrong, links.
   - Both strains falling together is not proof of an artefact: a new medium can slow both. One strain
     changing alone is harder to explain by focus or pressure, which reach every cell.

## Next step

- TRUSTWORTHY and the montage reviewed: read the growth result, [[Analysis Growth Analysis]] and
  [[Guide Read the Headline Result]].
- Record the montage look: [[Command montage-review]].
- Whether every stage of the experiment finished: [[Command status]] and
  [[Guide Is My Experiment Done]].
- A medium-switch candidate, or a window that is not steady: the depth × time maps,
  [[Analysis Chamber Depth]].
- A crop that holds two chambers: cut it with **Add chamber** on the Crop / Stab page,
  [[Configuration and the Webapp]].

## Background

### What question it answers

*Do the per-cell numbers in the lineage tables agree with the masks and images they were measured
from, and with each other?* Every growth rate, density and lineage statistic is built from a few
columns per cell and frame: area, centroid, axis lengths, intensity, the mother and daughter links,
and the sliding-window rate. The stage measures those columns a second time and compares. It checks
the pipeline. It is not a statistical test of the biology.

### Where the method comes from

This is FriendChip's own check; it follows no published protocol. Its pieces are standard:

| Piece | What it is |
|---|---|
| L1 geometry rules | Facts any region measurement must satisfy (area above 0, min ≤ mean ≤ max, major ≥ minor, centroid inside its box). |
| L1 lineage rules | The structure of a binary lineage tree: each mother known, at most two daughters, no cycles, a daughter born the frame after its mother ends. |
| Growth-rate recompute | The sliding-window least-squares slope of ln(area), written a second time. `growth_analysis` inherits the method from the Image Analysis Applet, on which FriendChip builds. |
| L2a | Region properties recomputed with scikit-image `regionprops` on the stored HDF5 stacks. |
| L2b | Mask overlap as intersection over union (IoU, the Jaccard index), and image agreement as the Pearson correlation of pixel values. |
| L3, L1c, biomass-weighted gap | Heuristics specific to this pipeline, reported as advice. |

### Why it is used here

A growth rate comes after export, cropping, stabilisation, segmentation, tracking, lineage and a
fit. A mistake in one of them rarely stops the run. It gives plausible numbers that are wrong. The
checks look for three such faults:

- **Registration.** Raw frames shifted against their masks corrupt every intensity column. Area and
  growth stay correct. L2b's raw-image correlation finds the shift.
- **Bookkeeping.** A table row joined to the wrong cell, or a rate fitted on another time axis, no
  longer matches once recomputed (L2a and the recompute).
- **Chambers that can no longer be measured.** When cells stop being resolved, every file can still
  agree with every other. L1c reads the segmentation's own counts and names the chamber.

Two strains in one chamber can behave very differently. A channel that barely grows is also where an
artefact is hardest to tell from a real cell. Every check therefore runs per position × channel.

### The mathematics

In the equations, w = `growth_analysis.min_image_number` (default 5), Δt =
`growth_analysis.time_between_images_min` (default 5.0 min) and p = the pixel size in µm. A name in
capitals is a constant, with its value under *Fixed, not settable*. A name in lower case is a config
key, with its default under *Config*.

```
L1 pass            rate = Σ hard-rule violations / Σ cell-frame rows checked
                   pass ⇔ rate < _L1_MAX_VIOLATION_RATE
                   (geometry rules count rows, lineage rules count tracks, the recompute
                   counts windows; all over the same row denominator)

Ellipse (soft)     |A − (π/4)·L_major·L_minor| / A > _ELLIPSE_REL_TOL   →  flagged, never counted in the rate

Growth recompute   per track, rows sorted by frame, every run of w consecutive rows:
                     yₖ = ln(Aₖ·p²)
                     tₖ = the frame number, or the recorded acquisition time / Δt when
                          Tiff/_frame_times.json times every frame of the table
                     b  = Σ (tₖ − t̄)(yₖ − ȳ) / Σ (tₖ − t̄)²
                     μ  = round(b · 60/Δt, 2)  h⁻¹,  assigned to the window's middle row
                   a window holding an area ≤ 0 is skipped
                   violation ⇔ |μ_stored − μ_recomputed| > _GROWTH_RECOMPUTE_TOL_PER_H

L2a                at up to parity_sample_frames evenly spaced frames, join CSV row a and
                   recomputed region b on (frame, trackID), per column:
                     rel = |a − b| / |a|        (|b| when a = 0;  rel = 0 when |a − b| ≤ _PARITY_EQUAL_ATOL)
                   pass ⇔ every job compared  ∧  no CSV row unmatched
                          ∧  max rel ≤ parity_rel_tol

L2b                at min(parity_sample_frames, _L2B_MAX_SAMPLE_FRAMES) evenly spaced frames:
                     IoU = |S ∩ H| / |S ∪ H|
                           S, H = pixels > 0 in the source mask and the h5 label plane
                     r   = Pearson correlation over pixels of the re-cropped, re-stabilised raw
                           frame and the h5 image
                   pass ⇔ min IoU ≥ _L2B_MASK_IOU_TOL  ∧  min r ≥ _L2B_RAW_CORR_TOL
                          (a job that correlated no raw frame passes on IoU alone)

L3 (advisory)      R = median(major_axis_length) / 2 over the position × channel, px
                   centroid jump between consecutive frames  > id_switch_jump_factor · R
                   area ratio max(A₁/A₀, A₀/A₁)              > area_ratio_max
                   division mass ratio  m = (A_d1,first + A_d2,first) / A_mother,last
                     suspect ⇔ m < lo or m > hi,       (lo, hi) = _DIVISION_MASS_SUSPECT_BAND
                     in band ⇔ median of medians in [lo, hi],  (lo, hi) = _MASS_CONSERVATION_BAND
                   fragmentation = #tracks with fewer than min_track_frames rows / #tracks

L1c (advisory)     c̃(f) = centred rolling median over _POP_SMOOTH_FRAMES frames of the
                          segmented count;  P = max c̃
                   low frame ⇔ after the peak frame and c̃ < _POP_COLLAPSE_FRAC·P
                   collapse  ⇔ ≥ _POP_COLLAPSE_MIN_FRAMES low records in one unbroken run (a gap wider than the
                               record's median frame step breaks it)
                   strain_washout ⇔ the channel is not Phase and Phase's median c̃ over the
                                    episode ≥ _POP_CHAMBER_INTACT_FRAC × Phase's own peak;  else phase_collapse

Biomass gap        μ_bw = Σ Aᵢ μᵢ / Σ Aᵢ    over the windows of the reported mean,
(advisory)                                  Aᵢ = the cell's area at the window's middle frame
                   gap  = μ_bw − μ_reported
                   named ⇔ |gap| > BIOMASS_WEIGHTED_GAP_PER_HOUR and the channel is not sparse
```

The verdict is TRUSTWORTHY when L1, L2a and L2b all pass and every job gave a result.

### What it cannot tell you

- **That the tables match the cells.** The checks stop at the segmentation and tracking. The montage
  is for the cells (*How to interpret* 4).
- **That the growth settings are right.** The recompute checks that the stored rate follows from its
  own settings, not that the window length suits the experiment.
- **More than it looked at.** A sampled run or an L2b run on masks alone makes a smaller claim (*What
  TRUSTWORTHY does not cover*, under Reference).
- **Whether tracking is good.** The L3 numbers depend on the tracker.
- **What to do about a chamber.** A collapse, a washout or a gap is a fact about the data. Whether to
  deselect the position or narrow its window is your decision.

## Reference

### The layers it checks

| Layer | What it checks | Decides the verdict? |
|---|---|---|
| **L1: geometry and lineage links** | Areas, centroids, axis lengths, and mother and daughter links, over every row. | **yes** |
| **Growth-rate recompute** | The stored `growth_rate_sliding_window` against a second fit on the same window length and time axis. Counted as one L1 rule, inside the `invariants` block. | **yes** |
| **L2a: table against HDF5** | The table's columns against the HDF5 stack (`tracking_strack.h5`) they were measured from. | **yes** |
| **L2b: source TIFFs against HDF5** | Rebuilds sampled frames from `Tiff/` and `Segmentation_masks/`, then compares the masks (IoU) and the raw images (correlation) with the HDF5. The raw part can be missing while L2b still passes on IoU. | **yes** |
| **L3: tracking QC** | Signs of lost or swapped tracks, and the visual montage. | no |
| **L1c: population** | Whether the segmentation kept finding the cells. | no |
| **Biomass-weighted gap** | Whether cell size moves a position's reported growth rate. | no |

On correctly registered data, one experiment gave an L2b raw correlation of at least 0.99999999 and a
mask IoU of 1.0.

#### Which table each layer reads

| Layer | Table | Which part of a track the jump gate cut |
|---|---|---|
| L1 rules, L2a | raw: `track_output_strack.csv` | the whole track |
| Growth-rate recompute | cleaned: `track_output_strack_updated.csv` | every kept segment, each on its own |
| Montage | cleaned | every kept segment, each a candidate |
| L3 | cleaned | only the segment before the first jump |
| L2b | neither: source TIFFs and HDF5 | — |

- The cleaned table stands in for the raw one only when the raw one is missing. The `source` column
  of the parity summary says which was read.
- `growth_analysis`'s jump gate cuts a track at a sudden area jump and gives each kept segment a new
  id. This stage reads the segments under the lineage `trackID` (`source_trackID`, the label in the
  HDF5) and a `segment_index`: 0 up to the first jump, 1 after it, and so on.
- **L3 stops at the first jump** because a mask after a jump may be two cells merged. Track length
  there is the length up to the first jump. A track whose first piece was too short to keep is not
  read, and the cells-per-frame panel counts no cell after its jump.
- **Every count of tracks is a count of lineage tracks**: a cut track counts once. Only
  `montage_n_tracks` counts segments.

### The L1 rules

`data_quality_invariants_summary` counts each rule per position × channel, as `n_<rule>`. A **hard**
rule counts toward the L1 pass. The one **soft** rule is counted and flagged only. Geometry rules are
per row of the raw table, lineage rules per track, and the recompute per window of the cleaned table.

| Rule | A row or track breaks it when | Kind |
|---|---|---|
| `area_positive` | `area` is not above 0 | hard |
| `intensity_ordering` | `intensity_min ≤ intensity_mean ≤ intensity_max` does not hold. A row with all three blank was not measured and is not counted. | hard |
| `major_ge_minor` | `major_axis_length` is below `minor_axis_length` | hard |
| `centroid_in_bbox` | the centroid (`x`, `y`) lies outside the cell's own bounding box | hard |
| `bbox_in_frame` | the bounding box reaches outside the frame | hard |
| `ellipse_area_identity` | \|area − π/4 · major · minor\| / area is above `_ELLIPSE_REL_TOL`. Filaments and irregular cells break it legitimately. | **soft** |
| `mother_known` | the track names a mother that is not in the table | hard |
| `frames_contiguous` | the track's frames have a gap | hard |
| `daughter_birth_frame` | a daughter's first frame is not its mother's last frame + 1 | hard |
| `max_two_daughters` | a mother has more than two daughters | hard |
| `acyclic` | following the mothers back from the track returns to it | hard |
| `growth_rate_recompute` | the stored rate differs from the recomputed one by more than `_GROWTH_RECOMPUTE_TOL_PER_H` | hard |

**A rule that could not be evaluated reads 0**, the same as no violation. This happens when the table
lacks the rule's columns: the intensities, the axis lengths, the bounding box, the mother column, or
`first_frame` and `last_frame` for `daughter_birth_frame`. `bbox_in_frame` also needs the frame size.
For the recompute, read two more columns:

- `n_growth_checked`: how many windows were compared. It is 0 when `growth_analysis` has not run yet.
- `n_growth_checked_post_jump`: how many of them lie on a segment after a jump.

`n_cells` is the raw table's rows and `n_tracks` its lineage tracks. When the cleaned table stands in
for a missing raw one, `n_tracks` counts the tracks L3 reads.

**The flags file**, `data_quality_flags_whole_chamber[_<split>].csv`, lists the offending rows. It
keeps the **first `_FLAG_ROWS_PER_RULE` per rule in each position × channel**. The true counts are in
the invariants summary.

| Column | Content |
|---|---|
| `pos`, `channel`, `trackID`, `rule` | which track broke which rule |
| `frame` | the frame; −1 for a lineage rule, which is per track |
| `segment_index` | filled for `growth_rate_recompute` only; the column is absent when no such row is listed |
| `observed`, `expected` | the stored and the recomputed rate, for `growth_rate_recompute`. `ellipse_area_identity` rows carry `soft/diagnostic` in `expected`. Blank for every other rule. |

#### What the recompute reads

The recompute takes its settings from `growth_analysis`, not from the `data_quality` section:

- the window length `growth_analysis.min_image_number` (default 5, never below
  `MIN_IMAGE_NUMBER_FLOOR`);
- the recorded acquisition times in `Tiff/_frame_times.json`, when they time every frame of the
  table, and otherwise the constant `growth_analysis.time_between_images_min` (default 5.0 min).

After you change either, or rebuild the frame-time record, re-run `growth_analysis` **before**
`data_quality`. Run alone, `data_quality` compares new settings with rates fitted under the old ones,
and can read REVIEW NEEDED for that reason only. `growth_analysis.pixel_size_um` is read too, but a
slope of ln(area) does not depend on it.

### The verdict

`data_quality_verdict.json` holds `trustworthy` and one block per layer.

- **TRUSTWORTHY** (`trustworthy` true): L1, L2a and L2b all pass, and every job gave a result.
- **REVIEW NEEDED** (`trustworthy` false): one of those checks failed, or a job or a whole split gave
  no result (`coverage.complete` false, or a split named in `splits_without_result`).

**REVIEW NEEDED takes the experiment out of the study statistics.** `growth-significance-multi`,
`growth-model --base-dir`, the study notebook and the warehouse views leave the acquisition out until
its verdict is TRUSTWORTHY. A job that crashed for a disk error does this too, until you re-run
`data_quality`. `v_depth_gradient` is the one warehouse view that keeps it
([[Command growth-database]]).

On a split experiment, each split has its own verdict, `<split>/data_quality_verdict_<split>.json`.
The base `data_quality_verdict.json` covers the experiment: it is TRUSTWORTHY when every split is and
none lacks a result. It holds each split's answer in `per_split`. The warehouse, `aggregate`,
`status` and the `explore` notebook read the base file.

| Block | `pass` is true when |
|---|---|
| `invariants` (L1 and the recompute) | `violation_rate` is below `_L1_MAX_VIOLATION_RATE`. It is `n_hard_violations` / `n_cells_checked`: all hard-rule violations over the cell-frame rows. A handful of violations can still pass. |
| `parity` (L2a) | the check is `complete`, and the largest relative difference (`max_rel_diff`) is at most `data_quality.parity_rel_tol` (default 0.001, recorded as `rel_tol`). |
| `parity_l2b` (L2b) | every job with an L2b row has a mask IoU of at least `_L2B_MASK_IOU_TOL` and a raw correlation of at least `_L2B_RAW_CORR_TOL` (recorded as `mask_iou_tol` and `raw_corr_tol`). `min_mask_iou` and `min_raw_corr` hold the lowest over every job. |

The advisory blocks (`tracking`, `population`, `biomass_weighted` and those of the whole movie) carry
`advisory` true and `gates_verdict` false.

#### A check that did not run is not a check that passed

`parity` and `parity_l2b` each carry `evaluated` beside `pass`. **Read `evaluated` first.**

- **L2a** applies to every experiment with a lineage HDF5. `evaluated` false is a fault: it fails the
  verdict and gives a `reason`. Only a `--test` run skips L2a on purpose, with the reason
  `skipped (test mode)`.
- **L2b** needs the source TIFFs. Without them it reads `evaluated` false and does not fail the
  verdict. `parity_l2b.skipped` says why, as `{reason: jobs}`. So do a log warning and
  `details.l2b_skipped` in the stage report. The summary file is not written when no job has a row.

The `parity` block also says how much was compared:

| Field | Meaning |
|---|---|
| `n_jobs`, `n_jobs_evaluated` | jobs L2a was asked for, and jobs that gave a comparison |
| `jobs_unevaluated` | the jobs that gave none, as `PosNN/Channel` |
| `n_csv_rows_unmatched` | table rows at a compared frame with no cell in the HDF5. **Any such row fails the check.** |
| `n_recomputed_rows_unmatched` | HDF5 cells with no table row. Reported only: lineage removes artefact frames from the cleaned table on purpose. |
| `n_pairs_nonfinite`, `n_cells_compared` | pairs with no usable number, and cells compared |
| `complete` | true when every job was evaluated and no table row is unmatched |

`data_quality_parity_summary_whole_chamber[_<split>].csv` holds the same per job:

| Columns | Content |
|---|---|
| `n_csv_unmatched`, `n_recomputed_unmatched`, `n_matched`, `n_pairs_nonfinite` | the block's `n_csv_rows_unmatched`, `n_recomputed_rows_unmatched`, `n_cells_compared` and `n_pairs_nonfinite` |
| `n_frames_sampled`, `n_frames_recomputed`, `n_frames_compared`, `n_csv_rows_sampled`, `n_csv_rows_comparable`, `n_recomputed_rows` | the sample sizes behind them |
| `evaluated`, `reason` | whether the job was compared, and why not |
| `source` | `authoritative` when the raw table was read, `cleaned_fallback` when only the cleaned one was there |
| `<column>_max_abs`, `<column>_max_rel`, `<column>_n` | per compared column: the largest absolute and relative difference, and the count |

#### What TRUSTWORTHY does not cover

The verdict, the stage message and the log name each gap below. None changes the return code.

| Gap | Where it is named | Effect on the verdict |
|---|---|---|
| **L2b compared masks only.** The raw images of a job were not correlated. | `parity_l2b`, the table below | None. Check it yourself before you quote a verdict. |
| **A job gave no result.** It raised an error, its lineage table holds no row, or a lineage table is there but cannot be read. | `jobs_without_result` in `coverage` | REVIEW NEEDED |
| **A split gave no result.** Every job of the split failed. The split is absent from `per_split`. | `splits_without_result` | REVIEW NEEDED, whatever the other splits say |

| Field of `parity_l2b` | Meaning |
|---|---|
| `n_jobs`, `n_jobs_raw_compared` | jobs with an L2b row, and how many correlated at least one raw frame |
| `raw_evaluated`, `raw_complete` | at least one job, or every job, correlated a raw frame |
| `jobs_raw_unevaluated` | the jobs that did not, as `{"PosNN/Channel": reason}` |

L2b compares masks only in three cases:

- every sampled source frame is missing or unreadable;
- no sampled frame gave a usable correlation, for example because its size differs from the HDF5 frame;
- the stabilisation shifts cannot be used.

L2b reads the shifts from the cache `Tiff/PosNN/meta/stabilisation_shifts.json`, and neither computes nor
writes them. Denoising, segmentation and lineage write the cache. Per job, the L2b summary says which case it
was:

- `stab_uncached` is true when the cache could not be used, and `stab_unavailable_reason` says why.
- The cache can be absent, unreadable or malformed. The stabilisation rectangle can have changed
  since, or the Phase TIFFs can have changed or be impossible to list.
- **A changed rectangle, or changed Phase TIFFs, means the masks may be older than the current
  registration.** Check that in itself.
- `n_raw_compared` and `n_raw_missing` count the sampled frames compared and those with no source
  TIFF. A frame without its TIFF is skipped, not compared with a neighbour.

#### When every job fails

The stage returns an error (rc=1) and writes a REVIEW NEEDED verdict with a `reason`, the jobs and the splits.
The tables and figures beside it are then the **previous** run's.

A split whose every job failed gets its own REVIEW NEEDED verdict the same way, and `friendchip verify` fails
it. When another split passed, the run itself returns 0, and `friendchip status` shows the stage as `partial`.

A run that finds no lineage table at all, for example after a mistyped `--positions`, writes nothing.

### L3: tracking QC (advisory)

L3 asks whether the tracks look as if the tracker held on to its cells.

`data_quality_suspect_tracks_whole_chamber[_<split>].csv` lists each suspect (`pos`, `channel`,
`trackID`, `frame`, `reason`, `value`):

| `reason` | Raised when | `value` |
|---|---|---|
| `centroid_jump` | between two consecutive frames, the centroid moves more than `id_switch_jump_factor` (default 3) × the median cell radius. The radius is half the median `major_axis_length` of the position × channel. Three radii are about one and a half cell lengths. | the jump, px |
| `area_ratio` | between two consecutive frames, the larger area over the smaller exceeds `area_ratio_max` (default 4) | the ratio |
| `division_mass` | a mother with exactly two daughters has a mass ratio outside `_DIVISION_MASS_SUSPECT_BAND` (`frame` is −1) | the ratio |

The mass ratio is the two daughters' areas at their first frame over the mother's area at its last
frame. The summary counts each two-daughter division once:

| Column | Division counted |
|---|---|
| `n_divisions` | its mass ratio was checked; the median covers only these |
| `n_divisions_mother_cut` | the jump gate cut the mother, whose area at division is therefore not known |
| `n_divisions_unread` | L3 has no row of the mother or of a daughter, because the gate dropped the cell's short first piece |

With `growth_analysis.truncate_at_jump` on, the gate deletes the rows it drops. A division whose three
cells all lost their rows is then in no count. When no division was checked, the figure's mass-ratio
panel says how many could not be checked or read.

`data_quality_tracking_summary_whole_chamber[_<split>].csv` has one row per position × channel. Beside
the three counts, it holds:

| Column | Content |
|---|---|
| `n_tracks` | the lineage tracks L3 read |
| `median_track_length` | in frames |
| `fragmentation_rate` | the share of those tracks shorter than `data_quality.min_track_frames` |
| `median_cell_radius_px` | the radius above |
| `n_id_switch_jumps`, `n_area_switches` | the `centroid_jump` and `area_ratio` events |
| `mass_conservation_median` | the median mass ratio |
| `n_suspect_tracks` | the distinct suspect tracks |

The verdict's `tracking` block holds the median of those medians, the number of suspect tracks, and
`mass_conservation_in_band`: true when the median lies within `_MASS_CONSERVATION_BAND`, or when there
is none. This pipeline's healthy divisions sit near 1.5. They are not suspects, but they put the median
outside that band, so `mass_conservation_in_band` is often false on healthy data.

`data_quality_report_whole_chamber[_<split>].csv` joins the L1 total (`n_hard_violations`) with
`fragmentation_rate`, `n_suspect_tracks` and `mass_conservation_median`, per position × channel. Its
`n_cells` and `n_tracks` come from the invariants summary, so `n_tracks` can exceed L3's own count.
`position_label` names the position as a reader sees it (`PosNN-kk` for a chamber).

### L1c: population (advisory)

*Did the segmentation keep finding the cells?* L1c reads segmentation's own per-frame record,
`identity_frames.json`, and names the positions whose cells stopped being resolved. A named position is
a decision, not a re-run: deselect it, or narrow its window.

A **collapse** is a fall of the smoothed count below `_POP_COLLAPSE_FRAC` of the split's peak. The fall
must last `_POP_COLLAPSE_MIN_FRAMES` or more records in one unbroken run. A gap in the record breaks the
run, and separate short dips are never added up. Phase over the same frames decides the kind:

| `collapse_kind` | Meaning | Named in |
|---|---|---|
| `phase_collapse` | Phase fell too, below `_POP_CHAMBER_INTACT_FRAC` of its own peak: the chamber can no longer be resolved | `positions_collapsed` |
| `strain_washout` | Phase held: one strain left an intact chamber | `positions_strain_washout` (`"Pos04 mCherry"`) |

A third list, `positions_orphan_excess`, names each position with a frame where admitted **orphans**
outnumber the called red-family cells. An orphan is an object found on the red-family
image where Phase shows no cell. The bar is more than `_POP_ORPHAN_EXCESS_RATIO` times as many. The stage message and the
log repeat the collapsed and orphan names.

The block records its thresholds as `collapse_frac_of_peak`, `collapse_min_frames` and
`chamber_intact_frac`. When nothing could be read, `evaluated` is false and `reason` says why.

`data_quality_population_summary_whole_chamber[_<split>].csv` has one row per position × channel:

| Column | Content |
|---|---|
| `position`, `channel`, `n_frames` | the position as a number (other summaries call it `pos`), the channel, and the frames read |
| `peak`, `peak_frame`, `min_after_peak` | the highest smoothed count, its frame, and the lowest after it |
| `collapsed`, `collapse_frame`, `n_collapse_episode_frames` | whether it collapsed, the first frame, and how long the episode lasted |
| `n_collapsed_frames` | every frame below the line, short dips included |
| `collapse_kind`, `phase_frac_of_peak` | the kind, and Phase's median over the episode as a fraction of its own peak |
| `n_frames_orphans_exceed_called`, `orphan_excess_first_frame`, `orphan_max` | on the red-family row; blank when the record has no orphan counts |

The rows carry your channel names: Phase, the derived green-family channel, and its red-family source.
When that pair does not resolve, `population.reason` says so (*Which channels are segmented and which are derived* on
[[Pipeline Stage Commands]]).

### Biomass-weighted gap (advisory)

*Is cell size moving the reported rate?* `growth_analysis` writes each reported rate beside a
**biomass-weighted** one: the same windows, each weighted by the cell's area
([[Analysis Growth Rate Metric]] → *The biomass-weighted check*). The reported mean counts a filament
holding three cells' biomass once. Where the two rates agree, cell size does not move the reported one.

This layer reads `growth_data.csv` and writes
`data_quality_biomass_weighted_summary_whole_chamber[_<split>].csv`, one row per position × channel ×
trajectory:

| Column | Content |
|---|---|
| `pos`, `channel` | the position and channel |
| `metric` | the `growth_data.csv` column compared: `growth_rate` (the verdict's `positive_only`) or `growth_rate_all_windows` (its `all_windows`) |
| `reported`, `biomass_weighted`, `gap` | the two rates, and biomass-weighted − reported |
| `over_threshold` | the gap is larger than `BIOMASS_WEIGHTED_GAP_PER_HOUR`, in either direction |
| `sparse` | the channel is below `growth_analysis.min_cells_per_frame`; such a row is never named |

The verdict's `biomass_weighted` block names each position × channel over the threshold in
`positions_over_gap` (for example `"Pos17 mCherry positive_only +0.013"`). It also records `max_abs_gap`
and `gap_threshold_per_hour`. The threshold is a starting point, not a calibrated bound. A gap is a fact
about the cells, such as filamentation, not a fault.

### Medium switches and steady state (advisory)

`data_quality` also measures where the medium switched, where the movie is steady, and which growth
windows hold a shared disturbance. Use this when the switch frames are not known, or when the system may
drift. It covers the whole movie and every selected position, not the QC sample.

The results are three blocks of the base verdict: `medium_switch`, `steady_state` and
`shared_disturbance_windows`. They never write the config. `evaluated` is false, with a `reason`, when
there was nothing to read. `thresholds` in the first two copies the constants in the table at the end of
this section. Cells centred past a measured chamber wall are left out, as the growth fit leaves them out
([[Analysis Growth Analysis]] → *Rows outside the chamber*).

#### The medium switch

A switch leaves two traces:

- **A shared disturbance**: a frame where many positions jump at once in their median cell area or a
  background level. The cause can be a pressure or focus jump as the medium is swapped, or the new medium
  itself. At least `DISTURBANCE_SHARE` of the positions must jump, and at least
  `DISTURBANCE_MIN_POSITIONS` (all of them when there are fewer). A position jumps when its change from
  the previous frame is at least `DISTURBANCE_Z` robust standard deviations of its own frame-to-frame
  changes. Consecutive disturbed frames are one disturbance, from `frame` to `last_frame`.
- **A growth change**: a step in the elongation rate, the median over cells of the change in ln(cell
  area) between adjacent frames. The means on the two sides must differ by at least
  `ONSET_MIN_EFFECT_PER_H`. Each side must last at least `ONSET_MIN_SEGMENT_H`, and the t statistic must
  be at least `ONSET_T`.

| `kind` of a candidate | Meaning |
|---|---|
| `disturbance_and_growth_change` | a disturbance followed by a growth change within `SWITCH_RESPONSE_H`: the strongest candidate |
| `disturbance_only` | a disturbance with no growth change after it |
| `growth_change_only` | a growth change with no disturbance before it |

| Field of `medium_switch` | Content |
|---|---|
| `disturbances`, `growth_changes`, `candidates` | what was found |
| `declared_switches`, `declared_source` | your switches, from `movies.timelapse_labels`, or else each split's first frame |
| `declared_unchecked` | declared switches with fewer than two tracked frames within `SWITCH_RESPONSE_H` after them, which cannot be checked |
| `agrees_with_declared` | true when each declared switch has a candidate within `SWITCH_AGREE_FRAMES` frames, and each strongest candidate has a declared switch that near. Null when nothing declared can be checked. |
| `declared_switch` (per candidate) | the nearest declared switch within that many frames, or null |
| `growth_change_frame` (per candidate) | the growth change that answered a disturbance |
| `n_positions` | how many positions were read |
| `cohort_rates` | the growth of the followed cells, below |
| `switch_evidence` | cell size, growth and tracking at each declared switch, below |
| `tables_not_read` | lineage tables that could not be read (`position`, `channel`, `split`, `reason`); `split` is null for the whole movie's table |

#### The followed cells at each switch

A rate over all cells also moves when slow cells arrive or fast ones leave. `cohort_rates` therefore
gives the rate of the same cells before and after each declared switch. Each entry holds the switch's
`frame`, the `window` of frames read (`SWITCH_COHORT_H` on each side), and under `channels`:

| Field | Content |
|---|---|
| `all_cells_before`, `all_cells_after` | the elongation rate over every cell (h⁻¹), averaged over that side's frames |
| `cohort_before`, `cohort_after` | the same, over the followed cells only |
| `cells_at_start`, `cells_followed` | cells on the first frame, and how many were followed to the last |
| `cells_at_end`, `cohort_cells_at_end` | cells on the last frame, and how many descend from a followed cell |
| `n_positions`, `positions` | how many positions gave all four rates, and each one's own numbers |

- A cell is followed when it, or a descendant, is present on every frame of the window. Following only
  undivided cells would pick the slow ones.
- Each rate is the median over those positions, and each count is their sum. No position is left out for
  being sparse or excluded.
- The frame step that ends on the switch is on neither side, because a focus or pressure jump lands there.
- A channel that cannot be measured has a `reason`. The window runs past the tracked frames, no cell could be
  followed, or the table has no mother column. On a tree tracked per split, the tracks restart at each split.

#### The evidence at each switch

`switch_evidence` has one entry per declared switch. It sets what happened there beside what is usual in
the same movie, and gives no judgement. The entry of `cohort_rates` with the same `frame` holds the
followed cells of that switch.

| Field of an entry | Content |
|---|---|
| `frame`, `window` | the declared switch, and the frames `SWITCH_COHORT_H` on each side of it |
| `disturbances` | the shared disturbances inside the window, each with its `offset` from the switch in frames, `last_frame`, the number of `positions` that jumped `of` those read, and the `signals` that did |
| `level_split` | the dose split the switch starts, or null |
| `channels` | the numbers below, per channel. A channel that carries two cell types has one entry for each. |
| `figures` | the figures drawn for this switch |

| Field of a channel | Content |
|---|---|
| `area_step` | the change in median ln(cell area) from one frame to the next, the median over positions. `positions_jumped` counts the positions that jump by `DISTURBANCE_Z`, `of` those read, and `positions` gives each one's change on that frame. |
| `growth_change_frame`, `delay_h` | the first growth change from the switch to the next one that at least one position's own rate shows, and its hours after the switch; null when there is none. A change found a few frames early has a negative delay. The delay has no upper limit: past `SWITCH_RESPONSE_H`, the candidate search does not pair a growth change with a disturbance. |
| `before_per_h`, `after_per_h` | the elongation rate on the two sides of that change (h⁻¹) |
| `positions_changed`, `of` | how many positions' own rates change the same way within `SWITCH_RESPONSE_H` of it, of those read |
| `tracking` | `births_without_mother`: new tracks that name no mother, as a share of the frame's cells. `ends_without_division`: tracks that stop without dividing, as a share of the frame before's cells. A cell that leaves by the chamber's opening is one of them. `steps_over_gate`: the share of tracked steps that change size faster than `growth_analysis.max_step_growth_rate_per_hour`. |
| `levels` | at a switch into a dose split only: `area_step` and the growth fields for each dose |
| `reason` | why there are no numbers |

`area_step` and each tracking rate have the same four parts:

| Part | Content |
|---|---|
| `at_switch`, `frame` | the largest value within `SWITCH_AGREE_FRAMES` frames of the switch, and its frame |
| `before`, `after` | the `median` and the `maximum` size on the stretch before the switch and on the one after. A stretch runs from one declared switch to the next, without the frames that near to either. |

- Every position is read, sparse and excluded ones too, except under `levels`. There, a position the
  replicate gate leaves out of that split's statistics is left out.
- A dose split is one named in `analysis.factors.dose_splits`. With none declared, no switch has `levels`.
- A switch whose previous frame is not in the same table has only a `reason`. On a tree tracked per split
  the tracks restart at each split, so every cell would look newly born. Re-track to measure it.

#### Steady state

Steady state is judged on the **depth profile** of each panel of the depth × time maps
([[Analysis Chamber Depth]]), because a deep zone can change while the chamber mean holds still. A panel
is a group median, or a position when the experiment is not grouped. Each frame's profile is smoothed
over `STEADY_SMOOTH_H`.

A stretch is **steady** when it lasts at least `STEADY_MIN_H` and a share `STEADY_FRAME_QUANTILE` of its
frames lie within a tolerance of its own median profile (root mean square over the depth bins). The
tolerance is the largest of three:

- the floor `STEADY_ABS_TOL`, for growth or a reporter;
- `STEADY_REL_TOL` × the panel's typical value (the 90th percentile of its absolute values);
- `STEADY_NOISE_TOLS` × the panel's own noise, which widens the tolerance of a panel with few cells.

Two adjacent steady stretches whose median profiles differ by at most `STEADY_MERGE_TOLS` tolerances are
one. The stretches between are named:

| `kind` | Where it lies |
|---|---|
| `steady` | a steady stretch, with its `level` |
| `settling` | after a switch, before the first steady stretch |
| `transition` | between two steady stretches |
| `disturbance` | between two steady stretches, at most `DISTURBANCE_BREAK_H` long and holding a shared disturbance |
| `drifting` | after the last steady stretch, or where nothing is steady (`label` then reads `not steady`) |

| Field of `steady_state` | Content |
|---|---|
| `segments`, `segment_source` | the stretches between switches, and where the switches came from: declared, or else the strongest detected. No interval crosses a switch. |
| `panels` | channel → value → panel → list of `start_frame`, `end_frame`, `kind`, `label`, and `level` for a steady one. An untracked stretch has no interval. |
| `basis` | what the profile is |
| `windows` | one entry per declared window (`splits.split_ranges`): `split`, `window`, `frames_not_steady_max` and `plateaus_max` (the worst growth panel), and `per_panel` |
| `tables_not_read` | as in `medium_switch` |

A panel is named as the depth maps name it: `PosNN`, or the level (`Cm 12` on a `Cm` axis, the bare
level on any other). `growth_depth_analysis` draws the intervals as the bars above its depth × time maps.

#### Growth windows that hold a shared disturbance

A growth rate is fitted over several frames. A jump at one frame enters every window that spans it.
`growth_analysis` labels those windows and keeps their rates ([[Analysis Growth Analysis]] → *Windows
that hold a shared disturbance*). `shared_disturbance_windows` counts its labels:

| Field | Content |
|---|---|
| `splits` | per split: its `windows` with a rate, how many are `disturbed`, the `frames` of the disturbances, and the two counts for each of its `positions`. Every channel's windows are counted together. |
| `not_labelled` | positions whose windows carry no label; re-run `growth_analysis` |
| `agrees_with_disturbances` | false when the labels used other frames than this run found: re-run `growth_analysis`. Null when there is nothing to compare. |
| `meaning` | what is counted, in words |

A window without a label can still hold a jolt of its own chamber. Only a disturbance shared by at least
`DISTURBANCE_SHARE` of the positions is labelled.

#### What you see of it

`friendchip status` prints one line for the switch, one for each declared switch with the followed cells,
and one for each declared window:

```text
    · medium switch: candidates at frame 30 (disturbance + growth change), 67 (growth change only); declared 30, 77: agrees (77 not tracked after the switch)
    · switch at frame 30: growth (h⁻¹) 1 h before to 1 h after, of all cells and of the cells followed across it: GFP 0.60 to 0.21, followed 0.60 to 0.45 (310 of 420 cells)
    · steady state: treated window 200-600: steady throughout
```

Then it prints what counts as a shared disturbance, and one line for each split whose growth windows hold
one:

```text
    · shared disturbances (a frame where cell size or background jumped at once in at least 50% of the positions; a jolt in a single chamber is not marked): held by growth windows in late
    · shared disturbance in late, frame 20: 80 of 480 growth windows hold one (Pos01 20 of 120, Pos02 20 of 120, Pos03 20 of 120, Pos04 20 of 120)
```

- A declared switch whose followed cells could not be measured has no line. Its `reason` is in the block.
- A lineage table that could not be read is left out of both searches and named in the message ("medium
  switch and steady state judged without the lineage tables that could not be read"). The blocks are
  judged on the rest. When no table could be read, the message says "not judged:" instead.
- `data_quality_medium_switch_whole_chamber.png` runs in hours, with frames counted along the top. Its
  foot lists the candidates as "disturbance + growth change", "disturbance" and "growth change"
  (`disturbance_and_growth_change`, `disturbance_only`, `growth_change_only`), then says whether the
  declared switches agree. A long list ends "and N more"; the block keeps every candidate.
- `switch_evidence` has no line of its own. It is in the block and the switch figures.
- The webapp shows none of this ([[Configuration and the Webapp]], *What the webapp does not show*).

| Constant | Value |
|---|---|
| `friendchip.runners._helpers.timeline.DISTURBANCE_Z` | 4.0 |
| `friendchip.runners._helpers.timeline.DISTURBANCE_SHARE` | 0.5 |
| `friendchip.runners._helpers.timeline.DISTURBANCE_MIN_POSITIONS` | 3 |
| `friendchip.runners._helpers.timeline.ONSET_MIN_EFFECT_PER_H` | 0.05 |
| `friendchip.runners._helpers.timeline.ONSET_MIN_SEGMENT_H` | 0.5 |
| `friendchip.runners._helpers.timeline.ONSET_T` | 8.0 |
| `friendchip.runners._helpers.timeline.SWITCH_RESPONSE_H` | 1.0 |
| `friendchip.runners._helpers.timeline.SWITCH_AGREE_FRAMES` | 3 |
| `friendchip.runners._helpers.timeline.SWITCH_VIEW_H` | 3.0 (hours the switch figure shows on each side) |
| `friendchip.runners._helpers.timeline.SWITCH_COHORT_H` | 1.0 |
| `friendchip.runners._helpers.timeline.STEADY_SMOOTH_H` | 0.25 |
| `friendchip.runners._helpers.timeline.STEADY_MIN_H` | 1.0 |
| `friendchip.runners._helpers.timeline.STEADY_FRAME_QUANTILE` | 0.9 |
| `friendchip.runners._helpers.timeline.STEADY_REL_TOL` | 0.08 |
| `friendchip.runners._helpers.timeline.STEADY_ABS_TOL` | growth 0.03 h⁻¹, reporter 0.5 counts |
| `friendchip.runners._helpers.timeline.STEADY_NOISE_TOLS` | 4.0 |
| `friendchip.runners._helpers.timeline.STEADY_MERGE_TOLS` | 2.0 |
| `friendchip.runners._helpers.timeline.DISTURBANCE_BREAK_H` | 1.0 |

### A crop that holds two chambers (advisory)

Depth, density and the reporter backgrounds treat a crop as one chamber. A crop drawn over two chambers
and the wall between them mixes the two. `data_quality` looks for that wall in every selected position: a
band of columns at least `CROP_WALL_MIN_UM` wide that no cell crosses, in any frame, channel or split. An
occupied stretch at least `CROP_CHAMBER_MIN_UM` wide must lie on each side.

The base verdict's `crop_walls` block holds:

| Field | Content |
|---|---|
| `positions` | each flagged position with its bands: `from_um`, `to_um` and `width_um`, from the crop's left edge |
| `positions_checked` | how many positions were checked |
| `positions_not_read` | positions with a lineage table that could not be read. They are not checked, because the missing cells could fill the band. |
| `min_wall_um`, `min_chamber_um` | the two constants |

The stage report lists the flagged positions in `details.crop_walls`, and the stage message names both kinds:

- "crop holds more than one chamber ... cut each into chambers with Add chamber";
- "crop not checked for a second chamber, a lineage table could not be read".

Nothing is dropped. Cut the image with **Add chamber** on the Crop / Stab page ([[Configuration and the Webapp]]) and
re-run from segmentation. Each chamber is then a position of its own.

| Constant | Value |
|---|---|
| `friendchip.runners.data_quality.CROP_WALL_MIN_UM` | 5.0 (µm, the narrowest empty band read as a wall) |
| `friendchip.runners.data_quality.CROP_CHAMBER_MIN_UM` | 5.0 (µm, the narrowest occupied stretch either side of it) |

### How many positions it checks

**All of them, by default** (`data_quality.qc_positions: 0`). Three things narrow the stage:

| Setting | What it does | Writes to |
|---|---|---|
| `positions.selected` in the config | checks only those positions | `data_quality/` |
| `data_quality.qc_positions` above 0 | draws a random sample of that many from the selection. `data_quality.qc_position_seed` (default 0) chooses which, and the same seed draws the same sample. | `data_quality/` |
| `--positions Pos01,Pos02` | checks only those positions, for this run | `data_quality_selected_positions/`, when they differ from the config file's selection |

Sampling is a fair trade for a routine re-run of data you have already validated: 3 positions is
sensible. The faults it looks for are faults of the pipeline, and they show up in any chamber. Check
every position on a first pass. To check other chambers, change the seed.

**A run narrowed by `--positions` never replaces the experiment's own verdict.** Its tables, montage,
verdict and resume records all go to
`Growth_rates_analysis/whole_chamber/data_quality_selected_positions/`, and the message says so. Each such
run replaces the one before it. When `--positions` names exactly what the config file selects, the run is
a full one and writes `data_quality/`.

Each split's verdict says what it covered:

```json
"coverage": {
  "positions_checked": [3, 11, 18],
  "n_positions_checked": 3,
  "n_positions_available": 20,
  "positions_selected": null,
  "sampled": true,
  "test_mode": false,
  "n_jobs": 6,
  "n_jobs_with_result": 5,
  "jobs_without_result": {"Pos11/GFP": "raised OSError: ..."},
  "complete": false
}
```

| Field | Meaning |
|---|---|
| `positions_checked`, `n_positions_checked` | the positions with a lineage table for at least one channel in this split |
| `n_positions_available` | every position directory under `Tracking/` |
| `positions_selected` | the selection, as position numbers; `null` when nothing is selected and the whole tree was read |
| `sampled` | true when fewer positions were checked than are available: a sample, a narrowed run, or a tracked position with no lineage table in this split |
| `test_mode` | true for a `--test` run |
| `n_jobs`, `n_jobs_with_result`, `jobs_without_result` | the jobs asked for, those that gave a result, and the others with the reason |
| `complete` | true when every job gave a result. False makes the verdict REVIEW NEEDED. |

A position with no lineage table has no job. Only `sampled` and the gap between the two counts show it.
**TRUSTWORTHY over a sample is a weaker claim than TRUSTWORTHY over everything**: read this block before
you quote a verdict.

On a split experiment the base verdict carries the same block for all splits together. `sampled` is true
if any split was sampled, job counts are summed, and `complete` needs every split complete. Each split's
own block is in `coverage.per_split`. Beside it, `jobs_without_result` and `l2b_raw_unevaluated` are keyed
by split, as `{split: {"PosNN/Channel": reason}}`.

**Declared exclusions are still checked.** This QC is part of the proof of the reason.

- A position in `growth_analysis.excluded_positions` is named with its reason in
  `details.declared_excluded` ([[Analysis Growth Analysis]] → *A position you exclude*).
- A position in `acquisition.reporter_excluded_positions` is named in `details.reporter_excluded`. It
  leaves only the reporter values' group panels of the steady-state block. Its per-frame backgrounds (gap and outside) still
  enter the switch search ([[Pipeline Stage Commands]] → *A position whose reporter readout is wrong*).

### The visual montage covers every channel

The stage draws `montage_n_tracks` (default 8) strips **per split**, and lists them in
`data_quality_montage_index_whole_chamber[_<split>].csv`.

**How strips are chosen.** The number is divided among the channels, at least one each. Within a channel,
the strips are shared among four categories: highest growth, lowest growth, divided, and flagged. Tracks
shorter than `data_quality.min_track_frames` are never drawn.

- **Each strip is one jump-gate segment.** A strip shows that segment's frames only. `_seg<k>` in the file
  name marks the k-th segment after a jump.
- A channel with post-jump segments gets at least its budget divided by `_MONTAGE_N_CATEGORIES` of them,
  and at least one. If the categories drew fewer, the fastest are added.
- The total can therefore exceed `montage_n_tracks`. A split with few tracks draws fewer.
- `montage_n_tracks: 0` turns the montage off and removes the earlier strips and index. `friendchip
  status` then never asks for a review. Keep the montage on for a new experiment.

**How a strip is drawn.** A strip has up to `_MONTAGE_FRAMES` evenly spaced frames. Every panel is the same
fixed-size window, centred on the mask, so lengths compare across frames. The title gives its size in
pixels. Each row has one contrast, so brightness compares across frames. Parts outside the image are flat
blue-grey.

- The first row is the channel's own image. The second is the **Phase image**, cropped and stabilised as
  the masks were. Judge the outline on the Phase row: the masks were segmented on Phase. On some
  microscopes the fluorescence sits 1-3 px off.
- A strip has no Phase row when the stabilisation cache cannot be read, or when the position's rectangles
  are refused: they overlap, leave the frame, or the image is turned and has no crop. The title says why.
  L2b skips a position with refused rectangles for the same reason.
- A Phase channel's own strip has one row.

**The index columns:**

| Column | Content |
|---|---|
| `pos`, `channel`, `trackID`, `segment_index` | which track and segment; `trackID` is the lineage id |
| `growth`, `growth_source` | the number that ranked the strip. `sliding_window`: the growth rate in h⁻¹. `ln_area_proxy`: the slope of ln(area) per frame, used when `growth_analysis` has not run yet. It ranks tracks and is not a rate. |
| `divided`, `flagged` | the track divided; an L1 rule flagged it |
| `file` | the strip's path |
| `note` | why a channel has no strip. Such a channel has one row with an empty `file`. |
| `review_rule` | marks an index that needs a recorded review |

### What earlier reviews found

*How to interpret* 4 and 5 rest on these reviews.

- **The montage.** On the first four experiments, the artefacts sat among the shrinking tracks. Three
  later ones also had them among the fastest. Two runs were counted: at most 0.5% of masks, and 0.12% of
  those with a rate, sat on a gap or the chamber edge. They moved a level's mean by at most 0.0006 h⁻¹.
- **The medium switch and steady state.** The thresholds were set by eye on two experiments, against their
  depth × time maps.
- **The biomass-weighted gap.** On one set of experiments under the drug, the largest gap was 0.007.

### Re-running it is cheap

Each job records its result in `[<split>/]_jobs/PosNN_<Channel>.json.gz`. A re-run reuses the record when
nothing behind it has changed ([INV-21]):

- **Files**: the lineage tables, the HDF5 stack and `lineage_manifest.json`; the split's
  `tracking_manifest.json`; `Tiff/_frame_times.json`; the stabilisation cache; and the raw and mask TIFFs
  L2b reads. Re-segmenting a position therefore recomputes its QC.
- **Settings**: this stage's own; `growth_analysis`'s `min_image_number`, `time_between_images_min` and
  `pixel_size_um`; and the crop and stabilisation rectangles with the image's turn.

When it reuses records, the run prints one line per split, such as
`Resumed 33 of 33 job(s) from _jobs/ — 0 recomputed`. The log
gives each job's reason: `no item record`, `inputs changed` or `parameters changed`. A damaged record is
recomputed with a warning (`unreadable resume record Pos03_GFP.json.gz`). If that warning comes back on
every run, look at the directory.

To recompute everything, run `friendchip data_quality --force`, or delete `_jobs/`.

### Re-running: superseded files are removed

**A run replaces each split folder's results; it does not add to them.** In each split folder it:

- rewrites the summary tables with only the positions and channels it checked;
- removes every `data_quality_parity_<channel>*.png`, and draws one only for the channels it checked;
- removes every channel's montage strips, and draws new ones. Strips an older FriendChip named
  `track_<id>.png` go too.

A sampled run, or one with a position or channel taken out of `positions.selected` or
`channels.selected`, therefore replaces the earlier results for what it left out. Widen the selection and
run again to get them back.

The run covers every declared split that `growth_analysis` has cut. A split that
`growth_analysis.selected_splits` has always left out has no cut and is skipped, with a warning
([[Analysis Stage Commands]] → *Splits on a whole-movie tree*). On an experiment tracked once per split,
every declared split is covered. A tracking folder of a split you no longer declare is named in the
message and not checked.

Only this analysis's own files are removed: a file you put in the directory yourself is left alone. The
removal comes after the checks, so a run that produces nothing never deletes a previous good one. The
resume records and the verdicts (`data_quality_verdict*.json`) are never cleared; each run writes its
verdicts anew.

### Outputs

Everything is under `Growth_rates_analysis/whole_chamber/data_quality/`, in one `<split>/` folder per
split. An unsplit experiment writes flat. A file whose condition does not hold is absent, which is not a
failure.

| File | One row per | Written |
|---|---|---|
| `data_quality_verdict[_<split>].json` | the verdict, per split and at the base | always, except when no lineage table is found |
| `data_quality_invariants_summary_whole_chamber[_<split>].csv` | position × channel: the L1 counts | always |
| `data_quality_report_whole_chamber[_<split>].csv` | position × channel: the L1 total and the main L3 numbers | always |
| `data_quality_flags_whole_chamber[_<split>].csv` | L1 violation | when a rule fired |
| `data_quality_parity_summary_whole_chamber[_<split>].csv` | position × channel L2a was asked for | not under `--test` |
| `data_quality_parity_<channel>_whole_chamber[_<split>].png` | — | when L2a compared a cell |
| `data_quality_parity_l2b_summary_whole_chamber[_<split>].csv` | position × channel: `n_frames`, `n_mask_compared`, `n_raw_compared`, `mask_iou_min`, `mask_iou_median`, `raw_corr_min`, `raw_corr_median`, `stab_uncached`, `stab_unavailable_reason`, `n_raw_missing`, `pass` | when L2b ran on a job |
| `data_quality_tracking_summary_whole_chamber[_<split>].csv` | position × channel: the L3 numbers | when L3 had a track to read |
| `data_quality_suspect_tracks_whole_chamber[_<split>].csv` | L3 suspect | when there is one |
| `data_quality_tracking_qc_whole_chamber[_<split>].png` | — | when L3 had a track to read |
| `data_quality_population_summary_whole_chamber[_<split>].csv` | position × channel: the L1c counts | when `identity_frames.json` is there |
| `data_quality_biomass_weighted_summary_whole_chamber[_<split>].csv` | position × channel × trajectory | when `growth_data.csv` has the biomass-weighted columns |
| `data_quality_montage_index_whole_chamber[_<split>].csv` and `data_quality_montage/<Channel>/Pos<NN>_track_<id>[_seg<k>]_whole_chamber.png` | montage strip, or a channel that drew none | not under `--test`, and with `montage_n_tracks` above 0 |
| `_jobs/PosNN_<Channel>.json.gz` | the resume record of one job | not under `--test` |
| `data_quality_medium_switch_whole_chamber.png` | — | at the base only, when a lineage table could be read |
| `data_quality_switch_<frame>_whole_chamber.png` | declared switch | at the base only, when a table holds the switch frame and the one before |
| `data_quality_switch_frames_<frame>_Pos<NN>_whole_chamber.png` | declared switch × one of `_SWITCH_FRAMES_POSITIONS` positions | as above, and with the lineage folder's `tracking_strack.h5`. They are not montage strips and need no recorded look. |

**`--test`** checks the first `_TEST_MAX_POSITIONS` tracked positions of the selection, and skips L2a, L2b and
the montage. Its biomass-weighted layer reads the table of `growth_analysis --test`. It writes under `Growth_rates_analysis/Verifications/whole_chamber/data_quality/`.

`friendchip verify data_quality` needs the verdicts, and a row per job in the invariants summary and,
outside `--test`, in the parity summary. It also needs the switch figures the base verdict names.

### Config

Set these in Pipeline Settings → *Growth Visualization & Statistics* → *Data-quality QC*, or in the
`data_quality` section of the config file.

| Key | Default | Effect |
|---|---|---|
| `data_quality.qc_positions` | `0` | how many positions to check; 0 is every one |
| `data_quality.qc_position_seed` | `0` | which positions a sample draws |
| `data_quality.montage_n_tracks` | `8` | montage strips per split; 0 turns the montage off |
| `data_quality.parity_sample_frames` | `12` | L2a: evenly spaced frames measured again per position × channel. L2b reads at most `_L2B_MAX_SAMPLE_FRAMES`. |
| `data_quality.parity_rel_tol` | `0.001` | L2a: the largest relative difference that counts as a match. It decides a pass: loosen it only with a reason. |
| `data_quality.min_track_frames` | `5` | L3: a shorter track counts toward `fragmentation_rate`, and the montage does not draw it |
| `data_quality.id_switch_jump_factor` | `3.0` | L3: the centroid jump that is flagged, in median cell radii |
| `data_quality.area_ratio_max` | `4.0` | L3: the area ratio between consecutive frames that is flagged, in either direction |
| `data_quality.expt_config` | blank | the colour preset of the figures (`ProtAux`, `AuxProt`, …); blank uses the experiment's own. No number changes. |

The recompute has no key of its own: it reads `growth_analysis` (*What the recompute reads*).

#### Fixed, not settable

| Constant | Value | Where it acts |
|---|---|---|
| `friendchip.runners.data_quality._L1_MAX_VIOLATION_RATE` | 0.0001 (hard violations per cell-frame row, below) | `invariants.pass` |
| `friendchip.runners.data_quality._GROWTH_RECOMPUTE_TOL_PER_H` | 0.011 h⁻¹ (the stored rate is rounded to two decimals) | the `growth_rate_recompute` rule |
| `friendchip.runners.data_quality._ELLIPSE_REL_TOL` | 0.5 (relative difference, above) | the soft `ellipse_area_identity` rule |
| `friendchip.runners.data_quality._PARITY_EQUAL_ATOL` | 0.000000001 (absolute difference: two values this close are equal) | `parity` |
| `friendchip.runners.data_quality._L2B_MASK_IOU_TOL` | 0.95 (mask IoU, at least) | `parity_l2b.pass` |
| `friendchip.runners.data_quality._L2B_RAW_CORR_TOL` | 0.95 (raw correlation, at least) | `parity_l2b.pass` |
| `friendchip.runners.data_quality._L2B_MAX_SAMPLE_FRAMES` | 6 (sampled frames, at most) | `parity_l2b` |
| `friendchip.runners.data_quality._SWITCH_FRAMES_POSITIONS` | 3 (positions, at most) | the frames drawn around a declared switch |
| `friendchip.runners.data_quality._DIVISION_MASS_SUSPECT_BAND` | (0.5, 1.6) (a mass ratio outside it) | the `division_mass` suspect |
| `friendchip.runners.data_quality._MASS_CONSERVATION_BAND` | (0.7, 1.3) (the median mass ratio within it, ends included) | `tracking.mass_conservation_in_band` |
| `friendchip.runners.data_quality._POP_SMOOTH_FRAMES` | 9 (frames in the rolling median) | `population` |
| `friendchip.runners.data_quality._POP_COLLAPSE_FRAC` | 0.25 (of the peak, below) | `population` |
| `friendchip.runners.data_quality._POP_COLLAPSE_MIN_FRAMES` | 10 (contiguous low frames, at least) | `population` |
| `friendchip.runners.data_quality._POP_CHAMBER_INTACT_FRAC` | 0.5 (of Phase's own peak, at least: `strain_washout`) | `population` |
| `friendchip.runners.data_quality._POP_ORPHAN_EXCESS_RATIO` | 1.0 (× the called red-family cells, above) | `population.positions_orphan_excess` |
| `friendchip.runners._helpers.scope.BIOMASS_WEIGHTED_GAP_PER_HOUR` | 0.01 h⁻¹ | `biomass_weighted.positions_over_gap` |
| `friendchip.runners.data_quality._FLAG_ROWS_PER_RULE` | 500 (rows per rule per position × channel) | `data_quality_flags` |
| `friendchip.runners.data_quality._MONTAGE_FRAMES` | 6 (frames per strip, at most) | the montage |
| `friendchip.runners.data_quality._MONTAGE_N_CATEGORIES` | 4 (ranking categories; each takes the budget over this, at least one) | the montage |
| `friendchip.runners.data_quality._TEST_MAX_POSITIONS` | 2 (positions, under `--test`) | `--test` |
| `friendchip.runners.growth_analysis.MIN_IMAGE_NUMBER_FLOOR` | 2 (frames, the shortest window) | the growth-rate recompute |

L2a compares `area`, `x`, `y`, `intensity_mean`, `minor_axis_length` and `major_axis_length`.

## Edge cases

| Case | What happens, and what to do |
|---|---|
| No split is declared, and a channel has both a root `lineage/` and split folders | The root is checked as one more split, `root`. The base verdict covers every split. The root's own full verdict is kept in the base file under `root_verdict`. |
| Splits are declared, and the root `lineage/` of an earlier unsplit run is still there | The root is named as a stale folder and not checked. |
| A lineage table exists but holds no row | The job counts as a job with no result: REVIEW NEEDED. |
| A verdict with `parity.evaluated` false that still reads TRUSTWORTHY | An older FriendChip wrote it, and L2a compared nothing. Re-run the stage. |
| A verdict with no job counts, or a base verdict with no `coverage` | An older FriendChip wrote it. Re-run the stage. |
| `population` or `biomass_weighted` reads `evaluated` false | An older FriendChip ran segmentation or `growth_analysis` and wrote no such record or columns. The `reason` says which. |
| An export of split ranges that does not start at frame 1, processed by an older FriendChip | Its raw frames may be shifted against the masks. Run `data_quality` before you trust its intensity columns. |
| A `data_quality/` folder directly under `Growth_rates_analysis/` | An older FriendChip wrote it, and nothing reads it. Re-run the stage. |
| A montage whose panels differ in zoom and contrast and have no Phase row | An older FriendChip drew it. A redraw changes the PNGs. The index, and a recorded review, stay as they are. |
