# Analysis: Data Quality

> Task-first guide: [[Guide Is My Experiment Done]].

**Stage:** `data_quality` · **Env:** `bioio` · **Output:** `Growth_rates_analysis/whole_chamber/data_quality/`

Ground-truth QC of the basic per-cell data **before** you trust any higher-order analysis built on it.
It re-derives the fundamental quantities independently and checks they match what's stored, then emits
a single verdict. In [[Command reanalyse]] it runs **third**, after `proximity` and `growth_analysis`
and before every statistic — so you see whether the data is trustworthy before the stats that rest on
it, while its own L3 layer grades the *current* cleaned track table rather than the one the
previous run left behind.

> This embodies a core project principle: **validate the ground-truth columns before layering analyses
> on them.** If `data_quality` says REVIEW NEEDED, fix that before reading any growth/interaction
> result.

## What you do with it

You have processed an experiment and want to know whether its per-cell tables can be trusted
before you read any growth result built on them.

- Run it: [[Command reanalyse]] runs `data_quality` third, or run the stage alone
  ([[Analysis Stage Commands]]). It writes `data_quality_verdict.json` under
  `Growth_rates_analysis/whole_chamber/data_quality/`, one per split and one at the base.
- Read the verdict first, in `data_quality_verdict.json`; `friendchip status` says when it reads
  REVIEW NEEDED ([[Command status]]). TRUSTWORTHY means the tables agree with the masks and images
  they were measured from; REVIEW NEEDED means fix that before reading any growth or interaction
  result (*How to interpret* 1).
- On a new experiment, open the montage strips and record a verdict for each with
  `friendchip montage-review` ([[Command montage-review]]); `friendchip status` asks for it until you
  do (*How to interpret* 4).
- Read the advisory names in the stage message (a collapsed chamber, a strain washing out, a
  cell-size gap, a crop holding two chambers) and the medium-switch and steady-state lines
  `friendchip status` prints. They never change the verdict; what to do about a named position is
  your decision.

## Reading the figures

Each figure is drawn per split, in the split's folder (an unsplit experiment has none); the parity
and tracking-QC figures also end in the split's name, and the switch figure is drawn once, at the
base.

| Figure | What it shows | How to read it |
|---|---|---|
| `data_quality_montage/<Channel>/Pos<NN>_track_<id>[_seg<k>]_whole_chamber.png` | One track segment's strip: a few evenly spaced frames in a fixed window, the mask outlined, one row of the channel's own image and one of the registered Phase image | Does the outline follow one cell on the Phase row in every frame? *How to interpret* 4 lists what an artefact looks like |
| `data_quality_parity_<channel>_whole_chamber[_<split>].png` | Each sampled cell's stored area and mean intensity against the value recomputed from the HDF5 stack, with a dashed identity line | Every point sits on the line; a point off it is a cell whose stored column disagrees with its mask (L2a) |
| `data_quality_tracking_qc_whole_chamber[_<split>].png` | Four panels: median track length and short-track fraction per position × channel, the daughters-over-mother area ratio of every division, and cells per frame | Diagnostics, never a pass or fail: this pipeline's healthy divisions sit near 1.5, not on the dashed line at 1 |
| `data_quality_medium_switch_whole_chamber.png` | Cell size and elongation rate per position and over positions, the backgrounds when the tables carry any, with a line at each declared switch (black, dashed), disturbance (orange) and growth change (purple) | Where a candidate sits against your declared switch; confirm on the depth × time map before declaring a split (*How to interpret* 5) |

## How to interpret

1. **Verdict first.** TRUSTWORTHY → proceed. REVIEW NEEDED → read `coverage.complete` and
   `splits_without_result` first (a job or split that produced no result: re-run once its cause is
   fixed), then the per-layer summaries to see *which* check failed and on which
   positions/channels. Check `coverage.sampled` to see how broad the claim is, and
   `parity_l2b.raw_complete` to see whether L2b's raw-image arm ran everywhere.
2. **L2b raw correlation is the sensitive one.** It catches a specific real bug class: raw images
   mis-stabilised relative to their masks (which corrupts intensity columns and the h5 montage while
   leaving area/growth — derived from masks — fine). On one validated, correctly registered run, L2b
   raw correlation was ≥ 0.99999999 with mask IoU 1.0.
3. **What's affected by an L2b failure?** Intensity-derived columns and the displayed images. Area,
   centroid, axis length, lineage links, and **growth rates** come from the masks/labels and are
   unaffected by raw mis-registration.
4. **Look at the montage on every new experiment.** The verdict certifies that the tables match
   the segmentation and tracking, not that they match the cells: two unrelated cells merged then
   split again form a valid, mass-conserving "division" that passes every check. Open the lowest-
   and highest-growth strips of each channel in each split. A strip's title gives its fixed
   window in pixels; each row has one contrast (*How a strip is drawn*, under Reference). What
   the reviews so far found, and what to look for (how many experiments, and how often: *What earlier reviews found*, under
   Reference):
   - **The negative tail.** Under-segmentation or an identity hop in a packed field reads as
     shrinkage. Sub-cell fragments show up at tiny area.
   - **The positive tail.** A track's mask hops from one cell onto a longer strip covering two or
     more cells end to end, which reads as fast growth. Look for a sudden jump in mask length
     rather than a cell visibly elongating. A `_seg<k>` strip shows a track after the jump gate
     split it at such a jump: those frames carry their own growth rate in every table, so judge
     them on their own. The positive extreme of a near-arrested channel was often outline wobble,
     not growth.
   - **Flagged strips** mostly showed real growth, so the flag errs on the safe side.
   - **A mask over a cell with little or no fluorescence in either channel.** The montage draws
     the right image there; the mask is usually a real Phase object that the identity rule put in
     that channel. Check the Phase row, though: a few sit on a Phase-bright gap between cells, or
     on the chamber edge, and the gap's change in size reads as growth.
   - **A cell sliding out across the image border** keeps its fluorescence right up to the edge
     while its outline is cut there, so a cell that is leaving reads as shrinkage: look for a mask
     that ends flat against the border as the cell moves out.
   - **One outline joining a live cell end to end with a Phase-pale object** that has no
     fluorescence in either channel, most likely a lysed cell. Its area stays flat for hours, so it
     reads as a rate near zero, not as the fast growth of the two-cell strips above.

   The last two are outline errors, the review's `artefact` verdict. A new kind of artefact is
   worth recording as an issue. Record the look with `friendchip montage-review` (one verdict per
   strip; [[Command montage-review]]); `friendchip status` asks for it until then — see
   [[Command status]].
5. **The medium switch and steady-state lines are pointers, not results.** Their thresholds are
   not calibrated (how they were set: *What earlier reviews found*, under Reference). A
   candidate switch says where to look in the movie; a steady interval says where the depth
   profile held within tolerance, which a slow change can do for hours (one chamber group whose
   growth rose gradually after its switch read steady throughout). Confirm on the map and the
   switch figure before declaring a split from them.
6. **"Cannot be checked" is not "agrees".** A declared switch inside untracked frames is listed in
   `declared_unchecked`, and the settling after it is invisible: only the window after the gap is
   judged. A tree tracked over the whole movie holds every frame from the first split's start to
   the last split's end, so a switch there is checked. To see a split's settling, the split must
   start at its switch: on such a tree, that takes re-running growth_analysis to cut it again; on a
   tree tracked per split, or for a switch outside that span, it means re-tracking.
7. **A window that spans two plateaus** (`plateaus_max` above 1) mixes two states; a window with
   frames not steady includes a transient. Either is a reason to look, and perhaps to move the
   window, not something the analysis corrects.
8. **A change at a switch that the followed cells do not share is a change in which cells are
   there.** Compare the pairs in `cohort_rates`: where the rate over all cells drops and the followed
   cells' does not, slow cells arrived, fast ones left or tracks broke; where both move, the cells
   changed pace. Check first that the followed cells are still much of the chamber
   (`cohort_cells_at_end` against `cells_at_end`): a few say little about the rest.

## Next step

- TRUSTWORTHY and the montage reviewed: read the growth result, [[Analysis Growth Analysis]] and
  [[Guide Read the Headline Result]].
- Record the montage look: [[Command montage-review]].
- Whether every stage of the experiment finished: [[Command status]] and
  [[Guide Is My Experiment Done]].
- A medium-switch candidate or a window that is not steady: the depth × time maps,
  [[Analysis Chamber Depth]].
- A crop that holds two chambers: cut it with **Add chamber** on the Crop / Stab page,
  [[Configuration and the Webapp]].

## Background

### What question it answers

*Do the per-cell numbers in the lineage tables agree with the masks and images they were measured
from, and with each other?* Every growth rate, density and lineage statistic downstream is built
from a few columns per cell-frame (area, centroid, axis lengths, intensity, the mother/daughter
links, the sliding-window rate). This stage re-derives those columns by an independent route and
checks that the two routes agree. It is a check on the pipeline, not a statistical test of the
biology.

### Where the method comes from

This is FriendChip's own ground-truth check; no published QC protocol is being reproduced. Its
pieces are standard measurements:

| Piece | What it is |
|---|---|
| L1 geometry rules | arithmetic facts any region measurement must satisfy (area above 0, min ≤ mean ≤ max, major ≥ minor, centroid inside its box) |
| L1 lineage rules | the structure of a binary lineage tree (each mother known, at most two daughters, no cycles, a daughter born the frame after its mother ends) |
| Growth-rate recompute | the sliding-window least-squares slope of ln(area), the method `growth_analysis` inherits from the Image Analysis Applet, on which FriendChip builds, re-implemented separately here |
| L2a | region properties recomputed with scikit-image `regionprops` on the stored HDF5 stacks |
| L2b | mask overlap as intersection over union (the Jaccard index), and image agreement as the Pearson correlation of pixel values |
| L3, L1c, biomass-weighted gap | heuristics specific to this pipeline, reported as advice and never as a verdict |

### Why it is used here

A timelapse of a microfluidic chamber passes through many stages before a growth rate exists:
export, crop and stabilisation, segmentation, tracking, lineage, the growth fit. A mistake in one
of them rarely crashes anything. It produces plausible numbers that are wrong. The checks are
chosen to catch that kind of fault:

- **Registration.** Raw frames shifted relative to their masks corrupt every intensity column and
  every displayed image, while area and growth (which come from the masks) stay correct. L2b's
  raw-image correlation catches it at the data level. It found one such bug: raw frames
  mis-registered on split-range exports that do not start at frame 1. That bug class is fixed in
  the code, and L2b remains the tripwire for it. Run `data_quality` on any split-range export, and
  on any experiment processed before that fix, before trusting its on-disk intensity columns.
- **Bookkeeping.** A CSV row joined to the wrong cell in the HDF5 stack, or a stored rate fitted on
  a different time axis, agrees with nothing else once recomputed (L2a, the recompute).
- **Chambers that stopped being measurable.** When every artifact agrees with every other, a
  chamber whose cells can no longer be resolved still passes. L1c reads the segmentation's own
  counts to name it.

Two co-cultured strains add a reason of their own. The two channels can behave very differently
in one split, and a channel that barely grows is exactly where a segmentation artefact is hardest
to tell from a real non-growing cell. So every check, and the montage, is run per position ×
channel.

### The mathematics

Below, w = `growth_analysis.min_image_number` (default 5, never below `MIN_IMAGE_NUMBER_FLOOR`,
as `growth_analysis` reads it), Δt =
`growth_analysis.time_between_images_min` (default 5.0 min) and p = the pixel size in µm. The
recompute reads these from `growth_analysis`, never from the `data_quality` section.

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

A name in capitals is a module constant, with its value in the table under *Fixed, not settable*
(below); a name in lower case is a config key, with its default under *Config*.

The verdict is TRUSTWORTHY when L1, L2a and L2b all pass and every job produced a result. L3, L1c
and the biomass-weighted gap never change it.

### What it cannot tell you

- **That the tables match the cells.** The checks compare the tables with the segmentation and
  tracking, not with the cells: two cells merged and split again form a valid division that passes
  every rule. That is what the montage is for (*How to interpret*, item 4).
- **That the growth settings are right.** The recompute checks that the stored rate is the rate its
  own settings give, not that the window length or time axis suits the experiment.
- **More than it looked at.** A sampled run, an L2b run on masks alone, or a missing job makes a
  smaller claim; see *What TRUSTWORTHY does not cover* and *How many positions it checks*.
- **Whether tracking is good.** The L3 numbers are tracker-dependent proxies. This pipeline's
  healthy divisions sit near a mass ratio of 1.5, outside the band the mass-conservation flag
  reads (*Fixed, not settable*, under Reference), so read them as diagnostics (*L3 — tracking QC
  (advisory)*).
- **What to do about a chamber.** A collapse, a strain washing out or a biomass-weighted gap is a
  fact about the data that the stage names. Whether to deselect or window the position is your
  decision.

## Reference

### The layers it checks

| Layer | What it verifies | Gates verdict? |
|---|---|---|
| **L1 — geometry & lineage links** | basic sanity of areas/centroids/axis lengths and mother→daughter links across millions of cells | **yes** |
| **growth-rate recompute parity** | an independent re-implementation of the sliding-window ln(area) slope, on the same window length and time axis as `growth_analysis` (see *What the recompute reads* below), checked against the stored column within `_GROWTH_RECOMPUTE_TOL_PER_H` (the stored rate is rounded to two decimals). Counted inside the L1 invariants block, not a block of its own | **yes** (as an L1 rule) |
| **L2a — regionprops vs h5 parity** | the CSV columns agree with the HDF5 stack they were computed from | **yes** |
| **L2b — source-TIFF re-registration parity** | re-derives the h5 stacks from `Tiff/` + `Segmentation_masks/`, then checks mask footprint **IoU** and raw-image **correlation** vs the stored h5. The raw-image arm is the deep check that catches stabilisation mis-registration; it can be absent while L2b still passes on IoU (see *What TRUSTWORTHY does not cover*) | **yes** |
| **L3 — tracking QC (advisory)** | heuristic tracker proxies — mass-conservation at divisions, ID-switch/area-ratio suspects — plus the visual montage | **no** (advisory) |
| **Biomass-weighted gap (advisory)** | whether a position's reported growth rate is being steered by cell size — see below | **no** (advisory) |

L1 and L2a run on the **raw** STRACK table, `track_output_strack.csv`: its `trackID`s match the h5
labels, so the CSV-vs-h5 parity compares like with like. The cleaned table stands in only when the raw
one is missing, and the run records which one answered. The growth-rate recompute, L3 and the
montage read the **cleaned** `track_output_strack_updated.csv` that downstream analysis actually
consumes — not the raw STRACK output, whose pre-lineage artifacts (boundary mis-assignments, spurious
split rows) lineage already discards, and which would over-report tracking faults. Where
`growth_analysis`'s jump gate split a track at an area jump and gave each kept segment a new id,
the table is read under the lineage `trackID` (`source_trackID`, the h5 label) and a
`segment_index` (0 up to the first jump, 1 after it, and so on), so a strip, its outline and its
`flagged` column name the cell the raw table and the h5 name. Which segments each part reads:

- **The growth-rate recompute** checks **every** kept segment, each on its own, exactly as
  `growth_analysis` fitted it. A post-jump segment reports its own rate in every downstream
  statistic, so its rate is checked like any other.
- **The montage** draws from every kept segment too: a post-jump segment is a candidate of its own,
  drawn on its own frames (see [The visual montage covers every channel](#the-visual-montage-covers-every-channel)).
- **L3 tracking QC** reads only the segment before the first jump. A post-jump mask may be two
  cells merged, and the L3 proxies (track length, mass conservation at a division, centroid jumps)
  are about single-cell tracks. So a track's length there is its length up to its first jump, a
  track whose piece before the jump was too short for the gate to keep is not read at all, and the
  cells-per-frame panel counts no cell after its jump.

**Every count of tracks is a count of lineage tracks**: a track the jump gate split counts once,
under its lineage `trackID`, however many segments it was cut into. The one count of segments is
the montage's (`montage_n_tracks` strips, each one segment).

L2b compares the source TIFFs with the h5 stacks and reads neither table.

### The L1 rules

Each rule is counted per position × channel in `data_quality_invariants_summary` (`n_<rule>`). A
**hard** rule counts toward the L1 pass (below); the one **soft** rule is counted and flagged and
gates nothing. The geometry rules are per cell-frame row of the raw table, the lineage rules per
track, and the recompute per window of the cleaned table. Beside the rule counts, `n_cells` is the
raw table's rows and `n_tracks` its lineage tracks (when the cleaned table stands in for a missing
raw one, the tracks L3 reads).

| Rule | A row or track violates it when | Kind |
|---|---|---|
| `area_positive` | `area` is not above 0 | hard |
| `intensity_ordering` | `intensity_min ≤ intensity_mean ≤ intensity_max` does not hold | hard |
| `major_ge_minor` | `major_axis_length` is below `minor_axis_length` | hard |
| `centroid_in_bbox` | the centroid (`x`, `y`) lies outside the cell's own bounding box | hard |
| `bbox_in_frame` | the bounding box reaches outside the frame (checked only when the frame size is known) | hard |
| `ellipse_area_identity` | \|area − π/4 · major · minor\| / area is above `_ELLIPSE_REL_TOL`. Filaments and irregular cells depart from an ellipse legitimately, so this is a diagnostic | **soft** |
| `mother_known` | the track names a mother that is not a track of the table | hard |
| `frames_contiguous` | the track's frames have a gap | hard |
| `daughter_birth_frame` | a daughter's first frame is not its mother's last frame + 1 | hard |
| `max_two_daughters` | a mother has more than two daughters | hard |
| `acyclic` | following the mothers back from the track returns to it | hard |
| `growth_rate_recompute` | the stored `growth_rate_sliding_window` differs from the recomputed one by more than `_GROWTH_RECOMPUTE_TOL_PER_H` | hard |

`data_quality_flags_whole_chamber[_<split>].csv` lists the offending rows (`pos`, `channel`,
`trackID`, `segment_index`, `frame`, `rule`, `observed`, `expected`; `frame` is −1 for a lineage
rule, which is per track, and `segment_index` is filled for `growth_rate_recompute` only, the
column absent when no recompute row is listed). It keeps the **first `_FLAG_ROWS_PER_RULE` per rule in each position × channel**, so its row count is not the
violation total: the invariants summary holds the true counts. `observed` and `expected` are filled
for `growth_rate_recompute` only (the stored and the recomputed rate); `ellipse_area_identity` rows
carry `expected` = `soft/diagnostic`, and every other rule leaves both blank.

**A rule that could not be evaluated reads 0.** Each rule needs its columns in the table: a table
missing them (the intensity columns, the axis lengths, the bounding box, `first_frame`/`last_frame`
for `daughter_birth_frame`, the mother column for the lineage rules) reports `n_<rule>` = 0 for
the rules that use them, the same as no violation, and `bbox_in_frame` also needs the frame size. For the recompute,
`n_growth_checked` in the invariants summary says how many windows were compared, and
`n_growth_checked_post_jump` how many of them lie on a segment after a jump: a table with no
stored `growth_rate_sliding_window` (a stand-alone run before `growth_analysis`) reads 0 checked and
0 violations.

#### What the recompute reads

The recompute takes its settings from `growth_analysis`, not from the `data_quality` section, so it
compares like with like: the window length `growth_analysis.min_image_number` (default 5, raised
to `MIN_IMAGE_NUMBER_FLOOR` as `growth_analysis` raises it), and the
time axis `growth_analysis` fitted on, which is the recorded acquisition times in
`Tiff/_frame_times.json` when they time every frame of the table, and the constant interval
`growth_analysis.time_between_images_min` (default 5.0 min) otherwise. Change either, or rebuild the
frame-time record, and re-run `growth_analysis` before `data_quality`: run alone, `data_quality`
recomputes with the new settings against rates fitted with the old ones, flags the windows that
moved, and can read REVIEW NEEDED for that reason. `growth_analysis.pixel_size_um` is read too, but a
slope of ln(area) does not depend on it.

### The verdict

Writes `data_quality_verdict.json` with an overall verdict:

- **TRUSTWORTHY** — the **ground-truth layers** (L1 invariants, L2a parity, L2b re-registration) all
  pass, and every job the stage was asked to check produced a result; the per-cell columns are sound
  there. Read *What TRUSTWORTHY does not cover* below before quoting one.
- **REVIEW NEEDED** — one or more of those ground-truth checks failed, or a job or a whole split
  produced no result (`coverage.complete` false, or a split named in `splits_without_result`);
  investigate before trusting downstream numbers.

A REVIEW NEEDED verdict has a consequence beyond this page: the study-level statistics
(`growth-significance-multi`, `growth-model --study`), the study notebook and every warehouse view
leave the acquisition out until its verdict is TRUSTWORTHY. So a QC job that crashed for an I/O
reason drops an otherwise good acquisition until `data_quality` is re-run. `friendchip status` says
when a verdict reads REVIEW NEEDED and names the jobs and splits with no result.

A run whose every job fails still returns an error (rc=1), and it writes a REVIEW NEEDED verdict
that names those jobs and splits and gives a `reason`, so no reader keeps admitting the acquisition
on the previous run's verdict. A split whose every job failed has its own
`<split>/data_quality_verdict_<split>.json` turned REVIEW NEEDED the same way. The previous run's
tables and figures are left beside the new verdict, which is the only file such a run rewrites. A
run that finds no lineage table at all (for example a mistyped `--positions`) writes nothing.
Because those tables are the previous run's, verification never counts them: `friendchip verify`
fails a split whose verdict says no job produced a result, so a run in which one split failed and
another passed still returns 0 but `friendchip status` shows the stage as partial.

What each block's `pass` means:

| Block | Passes when |
|---|---|
| `invariants` (L1, growth-rate recompute included) | the hard-rule violations, summed over every rule and job, divided by the cell-frame rows checked are below `_L1_MAX_VIOLATION_RATE` (`violation_rate` = `n_hard_violations` / `n_cells_checked`), so a handful of violations can still pass. The `ellipse_area_identity` rule is soft: it is counted and listed, never part of the rate |
| `parity` (L2a) | every job produced a CSV↔h5 comparison, no CSV row at a compared frame lacks its cell in the h5 (`complete`), and the largest relative difference (`max_rel_diff`) is at most `data_quality.parity_rel_tol` (default 0.001, recorded as `rel_tol`) |
| `parity_l2b` (L2b) | every job with an L2b row has minimum mask IoU ≥ `_L2B_MASK_IOU_TOL` and minimum raw correlation ≥ `_L2B_RAW_CORR_TOL` (recorded as `mask_iou_tol` and `raw_corr_tol`; fixed, no config key); a job that correlated no raw frame passes on IoU alone. The block records the lowest of each over every job as `min_mask_iou` and `min_raw_corr` |

The verdict rests **only** on those exact ground-truth layers, and on their having seen every job
(`coverage.complete`; below). A sampled or narrowed run (`coverage.sampled`) is a smaller claim,
not a failure, and does not gate. The **L3 tracking** block is reported as
**advisory** (`advisory: true`, `gates_verdict: false`, `mass_conservation_in_band`) and never flips the
verdict — its proxies are heuristic and tracker-dependent (this STRACK pipeline's normal divisions carry
a mass-conservation ratio ~1.5, not ~1, so the band flags healthy divisions). Use the L3 numbers as a
diagnostic, not a pass/fail. Plus per-layer summary CSVs and a visual montage.

#### A check that did not run is not a check that passed

Each ground-truth block carries an `evaluated` flag beside its `pass`. **Read `evaluated` first.**
L2b is best-effort by design — with no source TIFFs on disk it reports `evaluated: false` and does
not fail the verdict, because it genuinely does not apply. It says why: a warning in the log (`L2b ... did not run for N of M job(s): <reason>`), the verdict's `parity_l2b.skipped` (`{reason: jobs}`) and `details.l2b_skipped` per split in the stage report; no `data_quality_parity_l2b_summary*.csv` is written when no job has a row. A sampled frame whose source TIFF alone is
missing is skipped and counted in the `n_raw_missing` column of `data_quality_parity_l2b_summary*.csv`, never compared against a neighbouring frame. **L2a is different**: it always applies
when the lineage h5 exists, so `evaluated: false` there is a fault, not an exemption. It fails the
verdict and states why in a `reason` field. The one exception is a `--test` run, where L2a is
skipped deliberately and the reason says `skipped (test mode)`.

This matters because a check that reports `pass: true` on an empty comparison lets a verdict read
TRUSTWORTHY having never checked the CSV against the h5 at all. A verdict written by an older
FriendChip version, on an experiment whose lineage uses absolute frame numbering, can carry
`parity.evaluated: false` — its TRUSTWORTHY rests on two of the three ground-truth layers. Re-run the
stage to get a real L2a verdict.

#### …and a PARTLY evaluated check is not a complete one either

`evaluated: true` alone means only "*some* comparison survived". L2a joins the CSV and the
recomputed regionprops on `(frame, trackID)`, so a job whose h5 could not be read — or a track
present on one side and not the other — simply dropped out of the join, leaving the surviving
pairs exact. One healthy position could therefore certify a split whose other position was never
compared at all. The parity block therefore also carries:

| field | meaning |
|---|---|
| `n_jobs` / `n_jobs_evaluated` | position × channel jobs L2a was asked for, and how many produced a comparison |
| `jobs_unevaluated` | the ones that did not, named `PosNN/Channel` |
| `n_csv_rows_unmatched` | CSV cells at a compared frame with no cell in the h5 labels — **this gates** |
| `n_recomputed_rows_unmatched` | h5 cells with no CSV row — reported, never gated (see below) |
| `n_pairs_nonfinite`, `n_cells_compared` | how much of the sample was actually usable |
| `complete` | every job evaluated **and** no unmatched CSV row |

`pass` requires `complete`. `data_quality_parity_summary_whole_chamber[_<split>].csv` carries the same
counters per job under shorter names: `n_csv_unmatched` (the verdict's `n_csv_rows_unmatched`),
`n_recomputed_unmatched` (`n_recomputed_rows_unmatched`), `n_matched` (`n_cells_compared`) and
`n_pairs_nonfinite`, beside the sample sizes behind them (`n_frames_sampled`, `n_frames_recomputed`,
`n_frames_compared`, `n_csv_rows_sampled`, `n_csv_rows_comparable`, `n_recomputed_rows`). It also
has `evaluated`, a `reason` for an unevaluated job, `source`, and per compared column
`<column>_max_abs`, `<column>_max_rel` and `<column>_n`.

`source` is `authoritative` when L2a read `track_output_strack.csv` and `cleaned_fallback` when
only `track_output_strack_updated.csv` was on disk. The cleaned table is a deliberate **subset** —
lineage drops artifact frames on purpose — so under the fallback the h5 legitimately holds cells the
CSV does not. That is why only the CSV direction gates: requiring deliberately removed cells to
reappear would fail a healthy experiment.

#### What TRUSTWORTHY does not cover

Three gaps can leave a verdict resting on less than every layer of every job. The verdict, the
stage message and the log name each one. The first is reported only, so check it yourself before
quoting a verdict; the other two make the verdict REVIEW NEEDED. None of them changes the return
code.

- **L2b on masks alone.** L2b reads the stabilisation shifts from the cache only, so it never
  recomputes or rewrites them. When a stabilisation rectangle is configured and its cache is
  absent, malformed or does not match the rectangle, the raw-image correlation is skipped for
  that job and only the mask IoU is compared. The job then passes on IoU alone, and the arm that
  catches stabilisation mis-registration did not run. The same happens when every sampled source
  frame is missing. This gap is reported, never gated: the cause is usually an honest one (no
  cache) and the mask arm still ran. `parity_l2b` says so:

  | field | meaning |
  |---|---|
  | `n_jobs` / `n_jobs_raw_compared` | jobs with an L2b row, and how many of them correlated at least one raw frame |
  | `raw_evaluated` / `raw_complete` | at least one job / every job correlated a raw frame |
  | `jobs_raw_unevaluated` | the jobs that did not, `{"PosNN/Channel": reason}` |

  The L2b summary CSV carries the same per job: `stab_uncached`, `stab_unavailable_reason`,
  `n_raw_compared` and `n_raw_missing`. `stab_unavailable_reason` says which miss it was: the
  sidecar is absent, unreadable or malformed, the stabilisation rectangle changed since it was
  written, or the Phase TIFFs changed or could not be listed. The cache
  (`Tiff/PosNN/meta/stabilisation_shifts.json`) is written by the stages that apply the
  stabilisation, among them denoising, segmentation and lineage. A changed rectangle or changed
  Phase TIFFs means the masks may predate the current registration, which is worth checking in
  itself.

- **A job with no result.** A position × channel job that raised, whose lineage tables held no
  row, or one of whose two lineage tables is there but cannot be read, is in no summary table and no
  layer of the verdict. The split's `coverage` block names it
  (below), and so do the log and the stage message, and its split's verdict reads REVIEW NEEDED.
  An empty lineage table counts: a channel whose lineage table exists but holds no row fails the
  verdict just as a job that raised does.

- **A split with no result.** When every job of a split fails, the split writes no table, only
  its own verdict reading REVIEW NEEDED, and is absent from `per_split`. The base verdict names it in `splits_without_result` and reads REVIEW
  NEEDED, whatever the other splits say.

- **The root beside named splits.** With no split declared, a channel's root `lineage/` (an
  unsplit run) beside named split folders is checked as one more split, `root`. The base verdict
  is then the aggregate over every split, the root included, like any split experiment's: it
  reads REVIEW NEEDED when a named split does, whatever the root says. The root's own full
  verdict, with its layer blocks, is kept in the base file under `root_verdict`; its tables and
  figures sit at the base beside it. With splits declared the root is not checked at all (it is
  named as a stale folder).

### L3 — tracking QC (advisory)

L3 reads the cleaned table and asks whether the tracks look like a tracker that held on to its
cells. Every number is a proxy, so none of it gates the verdict.

`data_quality_tracking_summary_whole_chamber[_<split>].csv` has one row per position × channel:
`n_tracks` (the lineage tracks L3 read, see [The layers it checks](#the-layers-it-checks)),
`median_track_length` (frames), `fragmentation_rate` (the share of those tracks shorter than
`data_quality.min_track_frames`), `median_cell_radius_px`, `n_id_switch_jumps`, `n_area_switches`,
`n_divisions`, `n_divisions_mother_cut`, `n_divisions_unread`, `mass_conservation_median` and
`n_suspect_tracks`.

`data_quality_suspect_tracks_whole_chamber[_<split>].csv` lists each suspect (`pos`, `channel`,
`trackID`, `frame`, `reason`, `value`) for one of three reasons:

| `reason` | Raised when | `value` |
|---|---|---|
| `centroid_jump` | between two consecutive frames of a track, the centroid moves more than `id_switch_jump_factor` (default 3) × the median cell radius. The radius is half the median `major_axis_length` of the position × channel, in px, so 3× is about one and a half cell lengths | the jump, px |
| `area_ratio` | between two consecutive frames, the larger area over the smaller exceeds `area_ratio_max` (default 4) | the ratio |
| `division_mass` | a mother with exactly two daughters, read up to her division, has a mass ratio outside `_DIVISION_MASS_SUSPECT_BAND` (`frame` is −1) | the ratio |

The mass ratio is the two daughters' areas at their first frame over the mother's area at its last
frame. `n_divisions` and the median count only such two-daughter divisions whose mass was checked.
A division whose mother the jump gate cut is not checked: L3 reads her only up to her first jump,
which ends before the division her `last_frame` records, so the last area it holds is not her area
when she divided (a mother that kept growing after the jump would read as a mass gain). Her area at
division is in a post-jump segment, which may hold a merged mask and which L3 does not read. Such a
division is counted in `n_divisions_mother_cut` instead, never in the median and never as a
`division_mass` suspect.

A two-daughter division L3 has no row of the mother or of a daughter of is not read at all. That
happens when the jump gate dropped the whole first piece of the cell, too short to keep, so its
only rows are post-jump or gone. Such a division is counted in `n_divisions_unread`, never in
`n_divisions`, `n_divisions_mother_cut`, the median or the suspects. The divisions are found from
the mother and daughter links of the cleaned table with every segment kept (a daughter's
`trackID_mother`, the mother's `trackID_d1` and `trackID_d2`), so a division one of whose cells
survived is still counted. Under `growth_analysis.truncate_at_jump` the gate deletes the rows it
drops, so a division none of whose three cells kept a row is in no count. When a run has no
checked division, the mass-ratio panel names the divisions it could not check or read instead of
saying none were detected.

The verdict's `tracking` block holds the median of the `mass_conservation_median` values over the
position × channel rows, the number of distinct suspect tracks, and `mass_conservation_in_band`,
which is true when that median lies within `_MASS_CONSERVATION_BAND`, ends included (or there is
none). These are two different bands: a division whose ratio falls outside
`_DIVISION_MASS_SUSPECT_BAND` is a suspect, while `_MASS_CONSERVATION_BAND` reads the split's
median. This pipeline's normal divisions sit near 1.5, so they are not suspects, yet they put the
median outside `_MASS_CONSERVATION_BAND`: `mass_conservation_in_band: false` on healthy data is
why the flag is read as a diagnostic.

`data_quality_tracking_qc_whole_chamber[_<split>].png` draws four panels: track length, short-track
fraction, the mass ratio of every division, and cells per frame. The per-position roll-up
`data_quality_report_whole_chamber[_<split>].csv` joins the L1 hard-violation total
(`n_hard_violations`) with `fragmentation_rate`, `n_suspect_tracks` and `mass_conservation_median`.
Its `n_cells` and `n_tracks` are the invariants summary's, so on a table the jump gate cut
`n_tracks` can exceed the tracks `fragmentation_rate` is a share of (the tracking summary's
`n_tracks`).

### L1c — population (advisory): did the segmentation keep finding the cells?

Every other layer cross-checks artifacts against each other, so a chamber whose cells stop being
**resolvable** passes them all: the tables agree with the h5, the h5 with the source, and nothing
measured is a cell. On one experiment's drug block, for example, the Phase count fell from a peak
of 1700–1850 to under 100 between frames 275 and 438 while Omnipose kept returning blobs on the
diffuse mCherry image, and the orphan rule admitted ~300 of them per frame.

This layer reads segmentation's own per-frame record (`identity_frames.json`, written under every
identity rule) and writes `data_quality_population_summary_whole_chamber[_<split>].csv`: per position × channel
the peak count, the first frame of a **sustained** fall below `_POP_COLLAPSE_FRAC` of the peak
(`_POP_COLLAPSE_MIN_FRAMES` frames or more on a rolling median over `_POP_SMOOTH_FRAMES` frames — one
dark frame is not a collapse), how long that episode lasted
(`n_collapse_episode_frames`), the total frames spent below the line (`n_collapsed_frames`), and — when
the record carries `orphans` — the frames where admitted orphans outnumbered the called mCherry
cells. The verdict's `population` block **names the positions** and the stage message repeats them;
it is advisory like L3 and never flips `trustworthy`, because a collapsed chamber is a data fact and
the other positions of the experiment are still fine. What to do with a named position is a decision
(deselect it, or window it), not a rerun.

**Which channels the rows name.** The record lives beside the masks segmentation
*derived* — the one green-family channel, whatever you called it — and its three counts are labelled
with your channel names: Phase, the derived (green-family) channel, and the red-family source, which
also carries the orphan columns. Under `Ch1`/`Ch2` declared from FITC/mCherry the rows read `Ch1` and
`Ch2`. When that pair does not resolve (see *Which channels the derivation uses* on
[[Pipeline Stage Commands]]), `population.reason` says so and names the
channels.

**A strain washing out is not a collapse.** Each collapsed row carries `collapse_kind`,
decided by what Phase did over the same frames (`phase_frac_of_peak`, Phase's median over the episode
as a fraction of its own peak): `phase_collapse` when Phase itself collapsed or held under `_POP_CHAMBER_INTACT_FRAC` of its
peak — the chamber stopped being resolvable — and `strain_washout` when Phase held, i.e. one strain
left an intact chamber. `positions_collapsed` names only the first; the second is `positions_strain_washout`
(`"Pos04 mCherry"`), and the stage message says *"chamber intact"*. For example, one split can read
Pos11/13/15 collapsed (Phase at 22–39% of peak) and Pos04 mCherry washed out (Phase at 82%).

The block's third list, `positions_orphan_excess`, names each position with at least one frame where
the admitted orphans outnumbered the called red-family cells (more than `_POP_ORPHAN_EXCESS_RATIO`
times as many); the log and the stage message name
them beside the collapsed ones. The block also records its fixed thresholds:
`collapse_frac_of_peak` (`_POP_COLLAPSE_FRAC`), `collapse_min_frames` (`_POP_COLLAPSE_MIN_FRAMES`)
and `chamber_intact_frac` (`_POP_CHAMBER_INTACT_FRAC`). Like L3 and the biomass-weighted gap, it
carries `advisory` (true) and `gates_verdict` (false), and `evaluated` false with a `reason` when
nothing could be read.

The CSV's columns: `position` (a number; the other summaries call it `pos`), `channel`,
`n_frames`, `peak`, `peak_frame`, `min_after_peak`, `collapse_frame`, `n_collapsed_frames`,
`n_collapse_episode_frames`, `collapsed`, `collapse_kind` and `phase_frac_of_peak`, and on the
red-family row `n_frames_orphans_exceed_called`, `orphan_excess_first_frame` and `orphan_max`
(blank when the record has no orphan counts).

**"Sustained" means one contiguous episode**, on the cadence the record was actually written at.
Pooling every low frame in the split and testing the total would let two well-separated
six-frame transients sum to twelve and be reported as a sustained collapse beginning in the
*first* transient. A hole in the record breaks an episode too — two observed frames
further apart than the record's own step are not consecutive. `n_collapsed_frames` keeps the pooled
total as a separate diagnostic, so the transients are still visible; `collapse_frame` is the
onset of the qualifying episode.

An experiment derived by a FriendChip version that did not write the record reads `evaluated: false` with the reason, never a pass.

### Biomass-weighted gap (advisory): is cell size steering the reported rate?

`growth_analysis` writes each reported growth rate beside a **biomass-weighted** twin: the same
windows, each weighted by the cell's area ([[Analysis Growth Rate Metric]] → *The biomass-weighted
check*). The reported mean counts a filament holding three cells' biomass once. Where the two agree,
cell size is not steering the reported rate.

This layer reads `growth_data.csv`. It does not recompute anything, and it runs straight after
`growth_analysis` in `reanalyse`. Under `--test` it reads the test chain's table. Per split it
writes `data_quality_biomass_weighted_summary_whole_chamber[_<split>].csv`, one row per position × channel ×
trajectory, with columns `pos`, `channel`, `metric`, `reported`, `biomass_weighted`, `gap`
(biomass-weighted − reported), `over_threshold` and `sparse`. `metric` holds the `growth_data.csv`
column the row compares: `growth_rate` is the trajectory the verdict calls `positive_only`, and
`growth_rate_all_windows` is `all_windows`.

The verdict's `biomass_weighted` block names every position × channel whose gap exceeds
`BIOMASS_WEIGHTED_GAP_PER_HOUR` in `positions_over_gap` (for example
`"Pos17 mCherry positive_only +0.013"`). It also records `max_abs_gap` and the threshold it used,
`gap_threshold_per_hour`. The stage message repeats the names.

- The layer is **advisory**, like L3 and L1c. A gap is a fact about the cells, such as
  filamentation under drug, not a pipeline fault, so it never flips `trustworthy`.
- A channel below `growth_analysis.min_cells_per_frame` is tabulated with `sparse: true` but never
  named, because its mean is not a replicate.
- `BIOMASS_WEIGHTED_GAP_PER_HOUR` is a starting point, not a calibrated bound. On one set of experiments under the drug
  the largest gap was 0.007.
- A `growth_data.csv` written by an older FriendChip version, without these columns, reads
  `evaluated: false` with the reason.

A position you **declared excluded** (`growth_analysis.excluded_positions`) is QC'd here like every other position it checks — this QC is part of the proof of its reason — and named with its reason in `details.declared_excluded` ([[Analysis Growth Analysis]] → *A position you exclude*).

A position whose reporter readout you declared out (`acquisition.reporter_excluded_positions`)
is QC'd like every other; it leaves only the group panels of the reporter values in the
steady-state record, as it leaves the depth x time maps' reporter panels, and is named in
`details.reporter_excluded`. Its per-frame backgrounds (gap and outside; the per-cell local one is
not a frame-wide signal) still enter the medium-switch search, which looks
for a step shared across positions; a steady glow raises a position's level without adding a step ([[Pipeline Stage Commands]] → *A position whose reporter readout is wrong*).

### Medium switches and steady state (advisory)

Over the whole movie and every selected position (not the QC sample), `data_quality` also measures
where the medium switched and where each stretch of the movie is steady, and counts the growth
windows that hold a shared disturbance (below). They are written into the
base verdict as advisory blocks, `medium_switch`, `steady_state` and `shared_disturbance_windows` (`advisory` true,
`gates_verdict` false; `evaluated` false with a `reason` when there was nothing to read); they never
change `trustworthy`, and they never write the config. They are
there for an experiment whose switch frames are not known, or where the system drifts without
anyone having declared a split. Every threshold is a constant, listed in the table below and copied
into each block's `thresholds`. Every signal is read inside the chamber: a row centred past a
measured wall, which the growth fit leaves out ([[Analysis Growth Analysis]] → *Rows outside the
chamber*), is left out here too, so wall texture in a crop's margin neither moves a frame's median
cell area nor votes for a shared jump.

**A medium switch** leaves two traces:

- a **shared disturbance**: a frame where at least `DISTURBANCE_SHARE` of the positions (and at least
  `DISTURBANCE_MIN_POSITIONS`, or all of them when there are fewer) jump at once in a signal that
  should change smoothly, the median cell area or a background level: a pressure or focus jump when a
  syringe is swapped, or the new medium itself. A position jumps when the change from its previous
  frame is at least `DISTURBANCE_Z` robust standard deviations of its own frame-to-frame changes.
  Consecutive disturbed frames are one disturbance, from its `frame` to its `last_frame`;
- a **growth change**: a step in the chamber's elongation rate (the median over cells of the change
  in ln cell area between adjacent frames), found by cutting the series where two means differ by at
  least `ONSET_MIN_EFFECT_PER_H`, each side at least `ONSET_MIN_SEGMENT_H` long, with a t statistic
  of at least `ONSET_T`.

A disturbance followed within `SWITCH_RESPONSE_H` by a growth change is the strongest candidate
(`disturbance_and_growth_change`); each is also listed alone (`disturbance_only`,
`growth_change_only`). The block lists `disturbances`, `growth_changes` and `candidates`, the
switches you declared (`declared_switches`, from `declared_source`: `movies.timelapse_labels`, else
each split's first frame) and whether they agree within `SWITCH_AGREE_FRAMES` frames
(`agrees_with_declared`: true, false, or null when nothing declared can be checked). That is one
answer for all of them; each candidate has its own in `declared_switch`: the nearest declared switch
within that many frames of its `frame`, one that cannot be checked left aside, or null. Its
`growth_change_frame` is the growth change that answered a disturbance. A declared
switch with no tracked frame after it (inside the frames between a switch and a split that starts
later) cannot be checked and is listed in `declared_unchecked`; `n_positions` says how many
positions were read.

**The followed cells' growth at each declared switch** is in `cohort_rates`, beside every cell's. A
rate over all cells also moves when slow cells arrive or fast ones leave; the rate of the same cells
before and after does not. Each entry has the switch's `frame`, the `window` of frames read (one
`SWITCH_COHORT_H` on each side) and, under `channels`, per channel:

- `all_cells_before`, `all_cells_after`: the elongation rate over every cell (h⁻¹), the one the
  switch search reads: the frame's median over cells, averaged over the side's frames;
- `cohort_before`, `cohort_after`: the same, over the followed cells only. A cell present on the window's
  first frame is followed while it, or a descendant, is there on every frame of the window. It is
  followed through its divisions: a cell that kept its trackID for the whole window is one that did
  not divide, which would pick the slow ones;
- `cells_at_start` and `cells_followed`: the cells on the first frame, and how many of them were
  followed to the last; `cells_at_end` and `cohort_cells_at_end`: the cells on the last frame, and how
  many of them descend from a followed cell;
- `n_positions` and `positions`: each rate is the median over the positions that give all four, the
  counts are their sums, and every position's own numbers are listed.

The frame step that ends on the switch itself is on neither side, since a focus or pressure jump at
the swap lands there. No position is left out for being sparse or excluded: these are pointers
beside the switch, not a level statistic. A channel that cannot be measured has a `reason` instead: the
window runs past the tracked frames, or the tree is tracked per split, where the tracks restart at
each split. The numbers carry no verdict and no threshold.

**Steady state** is judged on the **depth profile** of each panel of the depth × time maps (a group
median, or a position when the experiment is not grouped; the same panels, through the same gate),
never on a chamber-wide mean: a deep zone can reorganise while the chamber mean holds still. Each
frame's profile is first smoothed over `STEADY_SMOOTH_H`. A stretch is steady when a share
`STEADY_FRAME_QUANTILE` of its frames lie within the tolerance of the stretch's own median profile
(root mean square over the depth bins) and it lasts at least `STEADY_MIN_H`. The tolerance is the
largest of a floor (`STEADY_ABS_TOL`, for growth or a reporter), `STEADY_REL_TOL` times the panel's
typical value (the 90th percentile of its absolute values), and `STEADY_NOISE_TOLS` times the panel's
own noise, so a panel resting on few cells does not read as a string of tiny plateaus. Two
back-to-back steady stretches whose median profiles differ by at most `STEADY_MERGE_TOLS` tolerances
are one. What lies between steady stretches is named: **settling** after a switch, **transition**
between two steady stretches, **drifting** up to the end, a **disturbance** when a break of at most
`DISTURBANCE_BREAK_H` holds one. Stretches are found within the `segments` between switches (the
declared ones, else the strongest detected ones; `segment_source`) and never cross one; an untracked
stretch gets no interval. The intervals are in `panels` (channel → value → panel, named as the depth maps name it: `PosNN`, or
the level, `Cm 12` on a `Cm` axis and the bare level on any other → list of
`start_frame`, `end_frame`, `kind`, `label`, and `level` for a steady one), on the `basis` the block
names.

Each declared analysis window (`splits.split_ranges`) is checked against the growth panels'
intervals (`windows`: `split`, `window`, `frames_not_steady_max`, `plateaus_max`, `per_panel`): how
many of its frames are not steady in the worst panel, and whether it spans more than one plateau.

**The growth windows that hold a shared disturbance** are counted in `shared_disturbance_windows`. A
growth rate is fitted over several frames, so a jump of the cells' size at one frame, a focus jolt
say, enters every window that spans it. `growth_analysis` labels those windows and leaves every
rate as it is ([[Analysis Growth Analysis]] → *Windows that hold a shared disturbance*); this block
counts its labels and never searches a second time for them. Under `splits`, each split has its
`windows` (those with a rate), how many are `disturbed`, the `frames` of the disturbances they hold,
and the same two counts for each of its `positions`; every channel's windows are counted together.
`not_labelled` lists the positions whose windows carry no label, because they were fitted before the
label existed or nobody could look. `agrees_with_disturbances` compares the frames the windows were
labelled by with the `disturbances` of this run: false when they differ, which asks for a new
`growth_analysis`, and null when there is nothing to compare (a run over other positions, no record,
or a search that could not be made). `meaning` repeats what is counted.

A window without a label holds no disturbance **shared by at least `DISTURBANCE_SHARE` of the
positions**. It does not say that its own chamber was still: a jolt in one chamber alone is not
marked.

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
| `friendchip.runners._helpers.timeline.SWITCH_COHORT_H` | 1.0 |
| `friendchip.runners._helpers.timeline.STEADY_SMOOTH_H` | 0.25 |
| `friendchip.runners._helpers.timeline.STEADY_MIN_H` | 1.0 |
| `friendchip.runners._helpers.timeline.STEADY_FRAME_QUANTILE` | 0.9 |
| `friendchip.runners._helpers.timeline.STEADY_REL_TOL` | 0.08 |
| `friendchip.runners._helpers.timeline.STEADY_ABS_TOL` | growth 0.03 h⁻¹, reporter 0.5 counts |
| `friendchip.runners._helpers.timeline.STEADY_NOISE_TOLS` | 4.0 |
| `friendchip.runners._helpers.timeline.STEADY_MERGE_TOLS` | 2.0 |
| `friendchip.runners._helpers.timeline.DISTURBANCE_BREAK_H` | 1.0 |

`growth_depth_analysis` draws the intervals as the bars above its depth × time maps, and
`friendchip status` prints one line for the switch, one for each declared switch with the followed
cells' growth beside every cell's, one per window, and then the shared disturbances: what is
counted, and a line for each split whose growth windows hold one:

    · medium switch: candidates at frame 30 (disturbance + growth change), 67 (growth change only); declared 30, 77: agrees (77 not tracked after the switch)
    · switch at frame 30: growth (h⁻¹) 1 h before to 1 h after, of all cells and of the cells followed across it: GFP 0.60 to 0.21, followed 0.60 to 0.45 (310 of 420 cells)
    · steady state: treated window 200-600: steady throughout
    · shared disturbances (a frame where cell size or background jumped at once in at least 50% of the positions; a jolt in a single chamber is not marked): held by growth windows in late
    · shared disturbance in late, frame 20: 80 of 480 growth windows hold one (Pos01 20 of 120, Pos02 20 of 120, Pos03 20 of 120, Pos04 20 of 120)

A declared switch whose followed cells could not be measured has no line; its `reason` is in the block.

A lineage table that cannot be read is left out of both searches, never read as a table with no
cells: the `medium_switch` and `steady_state` blocks list it in `tables_not_read` (`position`,
`channel`, `split`, null for the whole movie's table, and the `reason`), empty when every table
read, and the stage message names it ("medium switch and steady state judged without the lineage
tables that could not be read"). Both blocks stay advisory and are judged over the tables that read;
`shared_disturbance_windows` then has nothing to compare (`agrees_with_disturbances` null).

`data_quality_medium_switch_whole_chamber.png` draws what the switch detector read: cell size and
elongation rate per position and over positions, the backgrounds when the tables carry any, with a
line at each declared switch (black, dashed), disturbance (orange) and growth change (purple). Its
foot lists the candidate frames by kind ("disturbance + growth change", "disturbance", "growth
change" for `disturbance_and_growth_change`, `disturbance_only`, `growth_change_only`) and the
declared switches' verdict. A long list ends "and N more"; the status line and the block keep
every candidate.

These lines, the three blocks and the figure are read from the command line and the files, not the
webapp: its Pipeline Status row for `data_quality` says only whether the stage ran, and the row
under it whether the montage was reviewed ([[Configuration and the Webapp]], *What the webapp does not show*).

### A crop that holds two chambers (advisory)

Depth, the partner and own densities and every per-frame reporter background treat a crop as one
chamber. When the crop rectangle was drawn over two chambers and the PDMS wall between them, they
are mixed silently. `data_quality` looks for that wall over every selected position: the columns
any cell's bounding box covers, on any frame, in any channel and split, are occupied, and a band of
columns no cell ever crosses, at least `CROP_WALL_MIN_UM` wide, between two occupied stretches each
at least `CROP_CHAMBER_MIN_UM` wide, is a wall. Stretches split by a narrower band count as one. A
wall holds no cells all movie, so a chamber that is sparse for a while does not trip it.

The result is the base verdict's `crop_walls` block (`advisory` true, `gates_verdict` false):
`min_wall_um`, `min_chamber_um`, `positions_checked`, `positions`, each flagged position with
its bands as `from_um`, `to_um`, `width_um` from the crop's left edge, and `positions_not_read`. A flagged position is named
in the stage's message ("crop holds more than one chamber ... cut each into chambers with Add chamber") and its
`details.crop_walls`. A position with a lineage table that could not be read is not checked, since
the missing table's cells could fill a band the others leave empty: it is listed in
`positions_not_read`, left out of `positions_checked`, and named in the message ("crop not checked
for a second chamber, a lineage table could not be read"). Nothing is dropped: cut the image into chambers with **Add chamber** on the
Crop / Stab page ([[Configuration and the Webapp]]), each analysed as a position of its own, and
re-run from segmentation.

| Constant | Value |
|---|---|
| `friendchip.runners.data_quality.CROP_WALL_MIN_UM` | 5.0 (µm, the narrowest empty band read as a wall) |
| `friendchip.runners.data_quality.CROP_CHAMBER_MIN_UM` | 5.0 (µm, the narrowest occupied stretch either side of it) |

### How many positions it checks

**All of them, by default** (`data_quality.qc_positions: 0`). A verdict over the whole experiment is
the strong claim, and it is affordable: L3 indexes each track's frames in one pass, so its cost does
not grow quadratically with track count and the full sweep is not an overnight job.

Set `qc_positions` to a small number (3 is sensible) to **sample** instead, with
`data_quality.qc_position_seed` choosing which.

**`--positions` narrows this stage**, as it narrows the other analyses: `friendchip data_quality
--positions Pos01,Pos02` QCs only those two (and so does a `positions.selected` list in the
config). A `qc_positions` sample and a `--test` run are then taken from the selection, not from the
whole tree. The verdict says the run was narrowed (`positions_selected` and `sampled` in the
`coverage` block below), and the stage report names the same positions.

**A run narrowed by `--positions` is not the experiment's QC, so it writes beside it.** When the
flag selects other positions than the config file's `positions.selected` (fewer, or ones the file
leaves out), the run writes its whole tree, verdict, tables, montage and `_jobs/` resume records
alike, to `Growth_rates_analysis/whole_chamber/data_quality_selected_positions/` instead of
`data_quality/`, and says so in its message. The experiment-wide `data_quality/` tree is left as the
last full run wrote it, so its `data_quality_verdict.json`, the one `growth_database`, `aggregate`,
the study statistics and `friendchip status` read, keeps vouching for what it covered: a debug run
on one position can neither replace a full TRUSTWORTHY with a one-position one nor turn a REVIEW
NEEDED back into TRUSTWORTHY, and a debug run that fails does not flip it either. Each narrowed run
replaces the previous narrowed tree's results, as a full run replaces its own. `--positions` naming
exactly what the file selects is a full run and writes `data_quality/`. A `positions.selected` list
in the config file is the experiment's own choice, like the `qc_positions` sample, and writes
`data_quality/` too.

This stage asks a **technical** question: do the stored per-cell columns agree with the images they
were derived from? The faults it hunts — a stab mis-index, a regionprops mismatch, a broken lineage
link — are properties of the *pipeline*, not of a chamber, so they show up wherever you look. Three
positions detect them as well as twenty. That makes sampling a reasonable trade for a routine re-run
of data whose registration you have already validated once — but not for a first pass.

The sample is **seeded, not fresh-random**: `run()` and `verify_*` each resolve scope independently
and would disagree under a fresh draw ([INV-11]), and a verdict you cannot reproduce on a rerun is
not much of a verdict. To check different chambers, change the seed rather than the count.

Each split's verdict records what it actually covered, in a `coverage` block:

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

`positions_checked` is the positions that had a job in this split: a lineage table for at least
one channel. `n_positions_available` counts every position directory under `Tracking/`, whatever
the selection and whatever the split, and `sampled` is true whenever fewer positions were checked
than that: for a run narrowed by `--positions`, for a `qc_positions` sample, and also for a tracked
position with no lineage table in this split. Such a position has no job, so it is neither in
`jobs_without_result` nor counted against `complete`; only `sampled` and the gap between the two
counts show it. `positions_selected` names the selection as position
numbers: `[1, 2]` for `--positions Pos01,Pos02`, otherwise the config's `positions.selected`
(which usually lists every position), or `null` when that list is empty and the stage looked at the
whole tree. `jobs_without_result` names the jobs
among them that produced nothing (they raised, or their lineage tables held no row), and
`complete` is true only when there are none; a `complete` of false makes the verdict REVIEW NEEDED.

On a split experiment the base `data_quality_verdict.json`, the one `growth_database` and
`aggregate` read, carries the same block with the splits rolled up under the same field names
(`sampled` true if any split was sampled, the job counts summed, `complete` true only when every
split is). Each split's own block is in `coverage.per_split`. It also carries
`splits_without_result`, a list of split names, and `jobs_without_result` and
`l2b_raw_unevaluated`, each keyed by split (`{split: {"PosNN/Channel": reason}}`).

Read it before quoting a verdict: **TRUSTWORTHY over a sample is a weaker claim than TRUSTWORTHY over
everything**, and nothing else in the file tells you which one you have. With the default
`qc_positions: 0` and no `--positions`, `sampled` is normally `false` and the claim covers the whole
experiment, as long as `complete` is true; a `sampled: true` there means a tracked position had no
lineage table in that split. A verdict written by an older FriendChip version has no job counts, and its base
verdict on a split experiment has no `coverage` at all; re-run the stage to get them.

### The visual montage covers every channel

`montage_n_tracks` (default 8) frame strips are rendered under
`whole_chamber/data_quality/[<split>/]data_quality_montage/<Channel>/Pos<NN>_track_<id>[_seg<k>]_whole_chamber.png`, listed in
`data_quality_montage_index_whole_chamber[_<split>].csv`. The file name carries the **position** because a
trackID is local to one position's lineage file: without it, Pos01/GFP track 1 and Pos02/GFP track 1
would write the same PNG — one strip surviving while two index rows claim distinct evidence, and the
earlier row linking to the other position's cell. Before it draws, a run removes every strip in each
channel folder, including the old `track_<id>.png` strips that had no position in their name. That
spelling is no longer written; a strip left by an earlier run is not evidence about this run's draw.
The draw is stratified two ways: by **category** (highest growth, lowest growth, divided, flagged)
and by **channel** — the budget is split across the channels present and the category rule
applied within each, so every channel gets at least one strip.

**A candidate is one jump-gate segment.** A track the jump gate split gives one candidate per kept
segment, and a strip shows that segment's frames only: `segment_index` 0 the frames before the
first jump, `_seg<k>` in the file name (and `segment_index` k in the index) the k-th segment after
one. The cell is outlined by its lineage id, the label in the h5. Post-jump segments compete in
every category. A channel's draw also holds at least its per-category share of them (its budget
divided by `_MONTAGE_N_CATEGORIES`, at least one) whenever the channel has any: if the categories drew fewer, the fastest
post-jump segments are **added**, beyond the budget, as the channel floor is. A post-jump segment
reports its own growth rate downstream, and a track's mask hopping onto two cells end to end
shows up there as fast growth, so these are strips worth a look. A split with no post-jump segment
draws exactly as before.

The number is **per split**: each split draws its own `montage_n_tracks` strips into its own
directory. Because every channel gets at least one, a split with more channels than strips draws
one per channel, more than the setting; the added post-jump strips can take it past the setting
too. A pool with fewer tracks than the budget draws fewer.
`montage_n_tracks: 0` turns the montage off. That run draws no strip, removes the earlier strips
and index, and writes no index, so `friendchip montage-review` has nothing to review and
`friendchip status` stays silent about it (`no_montage`). The [INV-26] look then has nothing to
look at, so keep the montage on for a new experiment.

**How a strip is drawn.** Up to `_MONTAGE_FRAMES` evenly spaced frames of the track, every panel
the same fixed-size window centred on the mask in its frame (so lengths compare across frames),
each row at one contrast (so brightness compares across frames), the mask outlined. Two rows: the
channel's own image from the lineage h5, and the **registered Phase image** under the same crop
and stabilisation the masks were made on. Judge segmentation on the Phase row: the masks were
segmented on Phase, a cell dark in its own channel is still a clear Phase cell, and on some microscopes the
fluorescence row carries a constant optical offset of 1-3 px while the Phase row does not. The stabilisation shifts are read from the cache only; with stabilisation configured
and no readable cache, the strip has no Phase row and its title says why, rather than drawing an
unregistered one. So does a position whose rectangles the stages applying them refuse (overlapping,
outside the frame, or an image turned with no crop rectangle, whose empty corners would be drawn as
mirrored picture), naming the position; L2b skips that position's re-registration with the same
reason in `parity_l2b.skipped`. A Phase channel's own strip has one row. The part of a window outside the frame
is drawn flat blue-grey. A montage drawn by an older FriendChip version gives each panel its own
zoom and contrast and has no Phase row; redrawing it changes only the PNGs: the index, and
therefore a recorded `montage-review`, is unchanged.

The channel half matters most exactly where you would forget it. A category-only draw is
proportional to the candidate pool, and the two channels need not contribute equally: on one
experiment's split, 98.5% of candidate tracks were on one channel, so a category-only draw put all
eight strips on that channel and wrote no directory for the other at all. A channel with few
candidates can be one that barely grows — the regime where a segmentation artefact is hardest to
tell from a real non-growing cell.

If a channel still ends up with no strips (no track long enough to be a candidate, or every
render failed) the index CSV carries a row naming that channel and the reason, with an empty
`file`. That holds when no channel at all has a candidate: the index is then one such row per
channel. **An absent directory is not evidence you can read**; that row is.

The index's columns are `pos`, `channel`, `trackID`, `growth`, `growth_source`, `divided`,
`flagged`, `file`, `note` and `review_rule`.

**What ranked the growth categories is written down.** `growth_rate_sliding_window` belongs to
`growth_analysis`. `data_quality` runs *after* it in `reanalyse`, so
the real rate is normally there — but the stage is runnable on its own before
`growth_analysis` has ever run, and then there is no rate to rank by. The draw then ranks by the per-track slope of ln(area)
against frame, and the index's `growth_source` column says which happened: `sliding_window` (the
`growth` column is h⁻¹, after `growth_analysis`) or `ln_area_proxy` (`growth` is ln(px²) per
frame — a ranking key, not a rate). Without the proxy a first-pass index would have a blank
`growth` column and the eight strips would simply be the first trackIDs of Pos01, so the extreme
tracks (in one measured case a −1.06 h⁻¹ and a +1.29 h⁻¹ track) would never be shown to anyone.
The pipeline order gives the real rate on every pass; the proxy is for a stand-alone run.

### What earlier reviews found

The reading in *How to interpret* 4 and 5 rests on these reviews. They are provenance and counts,
not rules.

- **The montage.** On the first four experiments checked, the artefacts sat in the **negative
  tail**: under-segmentation or an identity hop in a packed field reads as shrinkage. Sub-cell
  fragments showed up at tiny area, and the positive extreme of a near-arrested channel was often
  outline wobble, not growth. Flagged strips mostly showed real growth. On three more experiments
  reviewed later, the **positive tail** held artefacts too: a track's mask hops from one cell onto
  a longer strip covering two or more cells end to end. Those reviews also showed masks over a cell
  with little or no fluorescence in either channel, a few of them on a Phase-bright gap between
  cells or on the chamber edge. On the two runs counted, at most 0.5% of masks and 0.12% of those
  with a rate sit on such a gap or edge, moving a level's mean by at most 0.0006 h⁻¹. A later review found
  the two further causes, the cell sliding out across the image border and the outline joining a
  live cell to a Phase-pale object.
- **The medium switch and steady state.** The thresholds were set by eye on two experiments
  against their depth × time maps.

### Re-running it is cheap

A finished job is not recomputed. Each (position, channel) records what it computed in
`whole_chamber/data_quality/[<split>/]_jobs/PosNN_<Channel>.json.gz`, and a re-run reuses that record when the
inputs and the settings behind it are unchanged — so a second pass over an experiment you have
already QC'd costs seconds rather than the full sweep.

This stage caches the *result*, not a file it wrote, and that is unavoidable rather than a design
preference: every table it produces is aggregated from all jobs at once, so there is no per-job
output to point at. The record therefore **is** the output, and it is validated the same way
([INV-21]) — never on presence:

- the lineage CSVs and h5 it read and the h5's frame-index sidecar (`lineage_manifest.json`),
  the split's `tracking_manifest.json` (one level above `lineage/`; it says which masks belong to
  the split), the frame-time record `Tiff/_frame_times.json` (the recompute fits on it), the
  stabilisation cache `Tiff/PosNN/meta/stabilisation_shifts.json`, **and** the raw + mask TIFFs L2b
  re-derives from. Re-segment a position and its QC answer is recomputed, even though nothing in
  `lineage/` moved — which is the whole point of L2b.
- the stage's own settings, the `growth_analysis` settings the recompute reads
  (`min_image_number`, `time_between_images_min`, `pixel_size_um`), **and the crop/stabilisation
  rectangles**. L2b re-applies those to the raw frame before correlating it against the h5, so
  changing one changes the measurement while every file on disk keeps its size and timestamp.

To force a full recompute, run `friendchip data_quality --force`, which recomputes every job
whatever its record says, or delete `_jobs/` (or the whole `data_quality/` folder). A `--test` run
never writes a record: it QCs only the first `_TEST_MAX_POSITIONS` tracked positions and runs neither L2a, L2b nor the
montage, so its answer must not stand in for a real one.

The run says what it did, once per split — `Resumed 33 of 33 job(s) from _jobs/ — 0 recomputed`.
If that line says more was recomputed than you expected, something upstream moved; the per-job
reason (`no item record`, `inputs changed`, `parameters changed`) is in the stage log.

**A damaged record recomputes; it never fails the job.** The records are gzipped, and one that
was copied, synced over a share or restored from a backup can arrive truncated. That is treated
as "no record" — the stage warns (`unreadable resume record Pos03_GFP.json.gz (EOFError: …) —
recomputing`) and computes the job. A warning with no accompanying recompute count would be the
signal to look at the directory: a cache that is never readable looks exactly like a stage that
simply never resumes.

### Re-running: superseded files are removed

Each run clears its own previous output files from the directory it is about to write into,
then writes the new set. Without this, anything that changes an output *name* — the grouping
axis's slug, a metric token, a split suffix, a correlation method — would leave BOTH spellings on
disk, the old one indistinguishable from the current result except by its timestamp.
`friendchip status` cannot see it: a verifier asks only whether the files it expects are
present, and has no opinion about extra ones.

Only this analysis's own file families are touched — a file you put in the directory yourself
is left alone — and the clear runs only once the run has something to write, so a run that
produces nothing never deletes a previous good one.

**A run replaces each split folder's results; it does not add to them.** It checks every split on
disk (`splits.selected` does not narrow it) and every tracked position unless something narrows
them: `--positions` or `positions.selected`, the `qc_positions` sample, and `channels.selected` (see
*How many positions it checks*). In each split folder, a run:

- rewrites the summary tables with only the positions and channels it checked;
- removes every `data_quality_parity_<channel>*.png` and draws one only for the channels it
  checked, so the parity figure of a channel you left out is deleted;
- removes the montage strips of every channel and draws new ones from this run's tracks.

So a sampled run, a run narrowed by `positions.selected` in the config file, or one with a
channel taken out of `channels.selected`, replaces the earlier
results for what it left out; widen the selection and run again to get them back. A run narrowed
by `--positions` writes to `data_quality_selected_positions/` instead and writes nothing in this tree
(see *How many positions it checks*). The `_jobs/`
resume records and the verdicts (`data_quality_verdict*.json`) are never cleared; each run
writes its verdicts anew.

### Outputs

Everything is under `Growth_rates_analysis/whole_chamber/data_quality/`, in a `<split>/`
subdirectory per split, each name ending `_whole_chamber[_<split>]` (the verdicts end only
`[_<split>]`); a run narrowed by `--positions` writes the same files under
`Growth_rates_analysis/whole_chamber/data_quality_selected_positions/` instead. A file the table marks *when* is absent when its condition does not hold, which is
not a failure.

| File | One row per | Written |
|---|---|---|
| `data_quality_verdict[_<split>].json` | (the verdict; a split experiment also gets one at the base) | always |
| `data_quality_invariants_summary` (csv) | position × channel: `n_cells`, `n_tracks`, `n_growth_checked`, `n_growth_checked_post_jump`, `n_<rule>` per L1 rule | always |
| `data_quality_report` (csv) | position × channel: L1 hard-violation total and the L3 headline numbers | always |
| `data_quality_flags` (csv) | L1 violation, the first 500 per rule per position × channel | when any rule fired |
| `data_quality_parity_summary` (csv) | position × channel L2a attempted on | not under `--test` |
| `data_quality_parity_<channel>` (png) | CSV-vs-recomputed area and intensity, one figure per channel | when L2a compared a cell |
| `data_quality_parity_l2b_summary` (csv) | position × channel with an L2b row: `n_frames`, `n_mask_compared`, `n_raw_compared`, `mask_iou_min`, `mask_iou_median`, `raw_corr_min`, `raw_corr_median`, `stab_uncached`, `stab_unavailable_reason`, `n_raw_missing`, `pass` | when L2b ran on a job |
| `data_quality_tracking_summary` (csv) | position × channel, L3 metrics | when L3 produced a row |
| `data_quality_suspect_tracks` (csv) | L3 suspect | when there is one |
| `data_quality_tracking_qc` (png) | the four-panel L3 figure | when L3 produced a row |
| `data_quality_population_summary` (csv) | position × channel, L1c counts | when `identity_frames.json` is there |
| `data_quality_biomass_weighted_summary` (csv) | position × channel × trajectory | when `growth_data.csv` has the biomass-weighted columns |
| `data_quality_montage_index` (csv) + `data_quality_montage/<Channel>/Pos<NN>_track_<id>[_seg<k>]_whole_chamber.png` | montage strip (one jump-gate segment), or a channel that drew none | not under `--test`, and `montage_n_tracks` above 0 |
| `_jobs/PosNN_<Channel>.json.gz` | the resume record of one job | not under `--test` |
| `data_quality_medium_switch` (png) | the switch detector's traces, at the base only | when any lineage table could be read |

### Config

The thresholds of the parity and tracking checks, set in Pipeline Settings → *Growth
Visualization & Statistics* → *Data-quality QC*, or in the `data_quality` section of the config
file. The sampling keys (`qc_positions`, `qc_position_seed`)
and the montage size (`montage_n_tracks`) are described above.

| Key | Default | Effect |
|---|---|---|
| `data_quality.parity_sample_frames` | `12` | L2a: how many evenly spaced frames per position × channel are re-measured from the HDF5 stack and compared with the table. L2b draws its own sample of at most `_L2B_MAX_SAMPLE_FRAMES` frames, because it reads the source TIFFs |
| `data_quality.parity_rel_tol` | `0.001` | L2a: the largest relative difference between a table value and its re-measured value that still counts as a match |
| `data_quality.min_track_frames` | `5` | L3: a track shorter than this many frames counts toward the fragmentation rate. The montage also draws only tracks at least this long |
| `data_quality.id_switch_jump_factor` | `3.0` | L3 ID-switch proxy: a centroid jump between consecutive frames larger than this multiple of the median cell radius is flagged |
| `data_quality.area_ratio_max` | `4.0` | L3 ID-switch proxy: an area ratio between consecutive frames outside `[1/x, x]` is flagged |
| `data_quality.expt_config` | blank | the colour preset of the figures' channels (`ProtAux`, `AuxProt`, …); blank uses the experiment's own. Colours only: no number changes |

The L3 thresholds change only the advisory numbers; the L2a tolerance changes what passes a gating
check, so loosen it only with a reason.

**Read from `growth_analysis`.** The growth-rate recompute uses `growth_analysis.min_image_number`
and `growth_analysis.time_between_images_min`, with `Tiff/_frame_times.json`, not a key of its own
(*What the recompute reads* above). After changing either, re-run `growth_analysis` before
`data_quality`.

**Fixed, not settable.** These bars are part of the stage, with no config key. Each is a module
constant, checked against the code, and the text above names it:

| Constant | Value | Where it acts |
|---|---|---|
| `friendchip.runners.data_quality._L1_MAX_VIOLATION_RATE` | 0.0001 (hard violations per cell-frame row, below) | `invariants.pass` |
| `friendchip.runners.data_quality._GROWTH_RECOMPUTE_TOL_PER_H` | 0.011 h⁻¹ (the stored rate is rounded to two decimals) | the `growth_rate_recompute` rule |
| `friendchip.runners.data_quality._ELLIPSE_REL_TOL` | 0.5 (relative difference, above) | the soft `ellipse_area_identity` rule |
| `friendchip.runners.data_quality._PARITY_EQUAL_ATOL` | 0.000000001 (absolute difference: two values this close are equal) | `parity` |
| `friendchip.runners.data_quality._L2B_MASK_IOU_TOL` | 0.95 (mask IoU, at least) | `parity_l2b.pass` |
| `friendchip.runners.data_quality._L2B_RAW_CORR_TOL` | 0.95 (raw correlation, at least) | `parity_l2b.pass` |
| `friendchip.runners.data_quality._L2B_MAX_SAMPLE_FRAMES` | 6 (sampled frames, at most) | `parity_l2b` |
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

Two bars are not numbers: L2a compares the columns `area`, `x`, `y`, `intensity_mean`,
`minor_axis_length` and `major_axis_length` (`parity`), and the L3 median cell radius behind the
`centroid_jump` suspect is half the median `major_axis_length`, in px.

### Notes

- Position × channel-parallel; dose-independent; verify mirrors run. Verification requires the
  verdict and a row per position × channel in the invariants summary and, outside `--test`, in
  the parity summary too (a job whose L2a was not evaluated still has its row).
- Parity checks are read-only. `--test` QCs the first `_TEST_MAX_POSITIONS` tracked positions, skips L2a, L2b and the montage (they are heavy I/O), writes under `Growth_rates_analysis/Verifications/whole_chamber/data_quality/` and keeps no resume record.
- **Split-aware:** a multi-split timelapse is QC'd separately per split, into `data_quality/<split>/`
  subfolders. Each file also carries a `_<split>` suffix in its name (`data_quality_verdict_starved.json`), so it still says which split it describes once it leaves the folder — the one `<analysis>/<split>/<name>_<split>.ext` layout every split-aware analysis uses. The **aggregate** verdict at the base is deliberately unsuffixed: it describes the experiment, not one split. An aggregate `data_quality_verdict.json` (trustworthy = every split passed and none lacks a result; a split with none is named in `splits_without_result`, and the rolled-up `coverage` says what was checked) is
  written at the base so `growth_database` still finds one canonical verdict — for **any** named
  split, not only when there is more than one (with a single split the per-split copy is one level
  down and suffixed, so the base would otherwise hold no verdict at all). An unsplit experiment
  writes flat to `data_quality/`.
- **Whole chamber only**: the QC validates every cell, so it lives under
  `whole_chamber/data_quality/`, and every table and figure carries `_whole_chamber` before the split
  (`data_quality_invariants_summary_whole_chamber_starved.csv`). The verdict JSONs keep their names
  (`data_quality_verdict[_<split>].json`). Every reader of the verdict — the warehouse's
  `dq_trustworthy`, `aggregate`, the experiment summary, the `explore` notebook — finds it through
  one door, which reads `whole_chamber/data_quality/` only (a root `data_quality/` written by an older
  FriendChip version is not read; re-run the QC).
