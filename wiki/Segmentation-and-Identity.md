# Segmentation and Identity

**Read this before trusting any per-strain number.** In a co-culture, the `segmentation` stage does
two jobs. It **outlines every cell**, and it **decides which strain each cell is**. Both jobs feed
every growth rate that follows:

- A cell missing from one frame breaks every track through it.
- A cell given the wrong strain carries its growth rate into the other strain's statistics.

This page gives each decision in order, with the setting that controls it. The command, the
Omnipose settings, the mask files and the resume rules are on [[Pipeline Stage Commands]] →
`segmentation`.

The two fluorescence channels are named here by their role. **GFP** is the one green-family channel
and **mCherry** the one red-family channel, whatever your channels are called. Your sample sheet
says which strain each colour labels.

## Why "compare the two colours inside each cell" is not enough

The obvious rule is to average the green and the red light inside each cell outline and call the
cell by the brighter colour. That rule works in the middle of a single-strain patch. It fails in four
ways, and each step below deals with one of them.

1. **The two colours are on different scales.** Exposure, filters and fluorophore brightness differ
   between channels and microscopes. On one co-culture frame the red glow between packed cells read
   about 3,600 counts, and the brightest green cells about 1,700.
2. **Rescaling each colour makes an empty colour look full.** When one strain has died out, its
   channel holds only camera noise. Scaled to its own range, the noise outshines dim cells of the
   other strain. On one frame with three real red cells, a rescaled rule called 810 of 1,088 cells
   red.
3. **Light spills onto neighbours.** Where the two strains meet, part of each strain's light lies on
   the other strain's cells. No rule that reads only a cell's mean colour can remove that light.
4. **The colour images must be read in the masks' geometry.** The masks come from a drift-corrected
   Phase image. A colour image read without the same correction is read one cell over.

The identity rule is therefore *calibrated on each frame*, and asks for *evidence* before it moves a
cell to the other strain.

The steps on one frame of the demo dataset (`examples/`), as the `segmentation` stage writes them:

![The demo frame's Phase, green and red images, then the Phase outlines (Step 1), the red and green evidence masks (Step 2) and each cell's strain (Step 3)](images/segmentation-steps.png)

## Step 1: Outline every cell, on Phase contrast

Omnipose segments the Phase image. Every cell shows in Phase whatever its colour, and is therefore
outlined exactly once. Both strains share one set of outlines.

**Drift is corrected first.** The chamber drifts over a long timelapse. FriendChip measures the drift
of each frame on a fixed region you draw (the stabilisation rectangle, on the webapp's Crop / Stab
page). The shift of each frame is stored in `Tiff/PosNN/meta/stabilisation_shifts.json`. Each Phase
frame is shifted and cropped before it is segmented, and every later stage reads images through the
same shift and crop.

**When to change the Omnipose settings.** Change `segmentation.omnipose.mask_threshold`, `.tile` or
`.presmooth_sigma` only when the masks show one of these failures:

- **Patch dropouts:** a whole patch of cells has no mask in a single frame and is back in the next.
- **Frame collapses:** a whole frame drops to a fraction of its cells every few frames.

The values to try are on [[Pipeline Stage Commands]] → `segmentation`. A constant change in mask area
cancels in the ln(area) growth slope. Experiments segmented with different settings can therefore be
compared.

**Filters applied to every Omnipose result:**

| Filter | What it does | What it costs or prevents |
|---|---|---|
| Small objects | Drops objects whose area is under `OMNIPOSE_MIN_SIZE_PX` px, or under `segmentation.omnipose.min_size` on the channels that setting covers. | Removes specks and slivers between cells. |
| Field-sized labels | Drops a label covering more than a quarter of the frame, in every channel, before the masks are saved. The red evidence is checked again when it is read. | Such a label appears when a model masks an empty frame. Left in, it would call every cell red. |
| Edge cells | Removes a tracked mask with any pixel within `BOUNDARY_THICKNESS_PX` px of the crop edge. This is Omnipose's own edge cleaning. | Loses the first few µm at the chamber opening and very long cells that reach the edge. |
| Near-empty frames | Omnipose's clustering needs at least five candidate points. A frame with fewer is retried alone with clustering off. | The other frames keep your settings. |

Keeping the cells at the opening was tested, and changed no growth, dose-response or significance
result. An object inside the crop but centred past a chamber wall is kept here. The growth fit leaves
it out later ([[Analysis Growth Analysis]] → *Rows outside the chamber*).

The first size below is the default of `segmentation.omnipose.min_size`; the second is fixed. No
stage scales either by the pixel size ([[Configuration and the Webapp]] → *Settings that are in
pixels*).

| Constant | Value |
|---|---|
| `friendchip.runners.segmentation.OMNIPOSE_MIN_SIZE_PX` | 30 |
| `friendchip.runners.segmentation.BOUNDARY_THICKNESS_PX` | 3 |

## Step 2: Collect evidence from the colour images

Omnipose's fluorescence model also segments the mCherry image, and under the default rule the GFP
image too. These masks are **evidence**, not the tracked cells. They are written to
`<mCherry>_omnipose/` and `<GFP>_omnipose/`. An outline found in the red image says that a red object
is there, however bright the green channel is.

- **Evidence is not cleaned at the edge.** A red cell's fluorescence reaches the frame edge before
  its Phase outline does. Cleaning would delete the evidence for real red cells there, and they would
  be called green.
- **Blobs are not evidence.** A red mask covering four or more Phase cells is one object over many
  cells. The rule ignores it and calls the cells under it by their own colour.
- **Colours are read through the drift correction.** Every fluorescence value is read through the
  same shift and crop as the Phase masks. The drift is typically 6–8 px, against rods about 6 px wide.
- **A small optical offset is left in.** On one microscope the colour images sit a constant 1–2.5 px
  from Phase. Correcting the offset changed 1 of 98 labelled calls, and it is not applied.

## Step 3: Decide each cell (the default `validated` rule)

"Covers" below means the share of a Phase cell's pixels that lie under an evidence mask.

**The calibrated red share** puts both colours on one scale in every frame. First, each colour is
read above the crop's dark floor. It is then divided by what a typical cell of that colour reads in
the **same frame**. The share is red ÷ (red + green) of those two numbers.

- The red reference comes from the confirmed red cells: those the red mask covers by more than 80%.
  A frame with **fewer than five** of them has no red reference and no calibrated share.
- The green reference is the median of the cells under no red mask that look green. A frame with
  fewer than five of those uses the position's last green reference.

Each cell is checked in this order:

| Step | The cell | Call |
|---|---|---|
| 1 | Red evidence covers half of it or more. | mCherry |
| 2 | Red covers under half, and the calibrated red share is above `gfp_derivation.calibrated_ratio_threshold`. | mCherry, unless a guard below refuses |
| 3 | Any other cell. | GFP |
| 4 | Called mCherry in step 1, and green evidence covers at least 95% of it. | GFP |
| 5 | Called GFP, at least half under a dropped blob, calibrated share above 0.5 (or no share in this frame), and at least 1.1 µm². Only where the sheet's prototroph is the red strain. | mCherry |
| 6 | No evidence: red and green each cover under half, and the cell is not under a dropped blob. Its area is under 1.1 µm² (debris), or its calibrated share is above 0.5 and up to 0.9. | Unassigned |

Two guards refuse the call in step 2, and the cell stays GFP:

- **Green evidence covers at least half of the cell.** The cell is a green cell that picks up red
  spill.
- **The red strain has washed out.** The cell is dark in both colours (calibrated red + green below
  0.04), in a frame where under 10% of the cells have red evidence over half of them. Step 6 does not
  apply its colour band to such a cell.

**What steps 2 and 6 do together.** A cell that no evidence covers is called mCherry only when its
calibrated share is above 0.9. Between the threshold and 0.9 the cell ends up unassigned. The
threshold decides alone in two cases: a cell under a dropped blob that step 5 does not move, and any
cell in a frame whose green evidence is missing.

**Frames with something missing:**

| In this frame | What the rule does |
|---|---|
| The green evidence is missing or unreadable | Steps 4 and 6 and the first guard do not run. A cell that step 2 would call mCherry is unassigned instead when its area is under 1.1 µm². |
| A fluorescence image is missing or unreadable | Red evidence over more than 80% of the cell is mCherry; any other cell is GFP. |
| Fewer than five confirmed red cells | Step 2 and the colour band of step 6 do not run. |

An **unassigned** cell is in neither channel and is not tracked. In hand-labelled sets, the
unassigned objects were mostly debris, dead cells and gaps between cells, with very few real cells.

**Red objects that touch no Phase cell** (less than 20% of the object lies on one) are added to the
mCherry channel. They are left out of a frame with too few called red cells
(`gfp_derivation.min_corroborated_cells`).

**The tracked masks.** With `segmentation.derive_mcherry_from_phase` on (the default), both channels'
tracked masks are cut from the Phase outlines. Every Phase cell is then in exactly one channel or
unassigned. A red cell that the fluorescence segmentation missed or broke into pieces is still
tracked as one whole cell.

### Settings of the identity rule

All four keys are under `segmentation.gfp_derivation`. The cell area is computed with
`growth_analysis.pixel_size_um`.

| Key | Default | What it does |
|---|---|---|
| `identity_rule` | `"validated"` | The rule: `validated`, `mask_only` or `plane` (*The other identity rules* below). An unknown name warns and runs `validated`. |
| `calibrated_ratio_threshold` | `0.75` | The calibrated red share above which step 2 calls a cell mCherry. |
| `min_corroborated_cells` | `3` | The fewest cells of a colour for that colour to count as present in a frame. Below it, no red object without a Phase cell is admitted. Under `plane`, the few cells called that colour also become unassigned. |
| `plane_floor` | `0.35` | Only under `plane`: the signal a cell needs to carry a colour, as a fraction of the position's bright cells. |

**How far to trust the thresholds.** Each threshold was chosen or scored on cells labelled by eye.
Most labelled cells sit at the strain boundary, where every rule struggles. The scores are therefore
not error rates for a whole chamber.

## Step 4: Records you can check

| File (beside the masks) | What it tells you |
|---|---|
| `identity_frames.json` | Beside the GFP masks. For each frame: which rule ran, how many cells each guard moved or kept, and where the green reference came from. |
| `identity_confidence.json` | Beside each derived channel. For each cell: the share of the colour it was called. |
| `_job.json`, `_derived_job.json` | What was segmented and derived, from which files and with which settings. `_job.json` also lists the frames that ran off your Omnipose settings. |

[[Analysis Data Quality]] draws a montage of the fastest- and slowest-growing tracks in every channel.
Look at the montage to find a kind of failure the records do not count.

### What each frame of `identity_frames.json` holds

| Field | Meaning |
|---|---|
| `frame`, `phase` | The frame number, and the number of Phase cells. |
| `gfp`, `mcherry`, `unassigned` | Cells called each way. |
| `gfp_present`, `mcherry_present` | Whether at least `min_corroborated_cells` cells were called that colour. |
| `orphans` | Red objects that touch no Phase cell and were added to the mCherry channel. Where colour was skipped on some loops, they are counted and not added. |
| `rule_applied`, `missing_signal` | Whether the configured rule had both colour images, and which was missing. |
| `gfp_reference` | Where the green reference came from: `frame`, `carried` (the position's last one) or `every_cell` (nothing yet to carry). |
| `evidence_blobs_dropped` | Red masks ignored as blobs. |
| `gfp_evidence` | Whether green evidence was read. This field and the green-evidence counts below are written only by `validated`. |
| `gfp_evidence_veto` | Step 2 calls refused by green evidence. |
| `a3_dark_kept` | Step 2 calls refused by the wash-out guard. |
| `both_masks_to_gfp` | Cells step 4 made GFP. |
| `blob_role_to_prototroph` | Cells step 5 made mCherry. |
| `no_evidence_small_unassigned`, `no_evidence_band_unassigned` | Cells step 6 left unassigned, by size and by colour. |
| `a3_debris_unassigned` | Small cells left unassigned in a frame without green evidence. |

The top of the file gives `identity_rule`, `min_corroborated_cells` and the settings of each guard
that ran (`gfp_evidence_guard`, with `no_evidence_band` and `frames_without_evidence`). It also gives
`rule_unavailable_frames`, the number of frames without both colour images. `presence` gives each
strain's window: the `first` and `last` frame in which it is present, and `n_frames`. A frame
or two with a few late cells does not extend the window. Where colour was
skipped on some loops, `carry` holds the link thresholds and the totals of the carried frames.

### What `identity_confidence.json` holds

For each frame and cell label, `share` is the raw share of the called colour. `calibrated` is the same
share in the calibrated signal. The file also keeps each frame's references. A frame without
fluorescence is listed as `unmeasured`, and a frame with too few confirmed red cells as
`uncalibrated`, each with the reason. Under `mask_only` the file says `measured: false` and why,
because that rule reads no fluorescence.

`lineage` copies `calibrated` into its tables as `assignment_confidence`
([[Pipeline Stage Commands]] → `lineage`).

## How often these failures happen, and how much they matter

| Failure | Seen on real data | Effect |
|---|---|---|
| Patch dropout | One position lost 16% of its mask area on one frame, and 6% on two others. | Every track through the patch broke at the same frames. |
| Frame collapse | On one position, 7 of 17 frames dropped to a fraction of their cells. | Cell counts and tracks break every few frames. |
| Dim red cells with no red outline | On one frame, about 120 of 1,015 cells, deep in the red patch. | A rule using red outlines alone calls them green. |
| Wash-out flips | Without the guard, 22–27 green cells a frame were called red on one position. | That position's red-strain growth rate read about four times too high. |
| Masks over gaps between cells | Found in a montage review. | At most 0.0006 per hour on any group mean. No filter was added. |

## One strain with no fluorescence

A co-culture may have one labelled strain and one with no fluorophore. Turn on
`acquisition.nonfluorescent_strain` (*One strain is not fluorescent* on the Bio2TIFF page) and write the
non-fluorescent strain in the sample sheet without a fluorophore:

```
Position;Species;Culture
01;E. coli StrainA-mCherry + E. coli StrainB;Prototroph + Auxotroph
```

The labelled strain's colour is the **marker**, and it may be either colour. Every Phase cell the
marker does not call is the other strain's. That strain is stored as the channel `NonFluor` in every
later folder, table and figure, with the cell type and colour the sheet gives it. It has no images of
its own, so where a stage shows or measures its image, that image is Phase.

**No second colour is needed.** One you acquired anyway, for the same light exposure as another run, is
not read after the export. The masks are the same with it selected, deselected or absent.

**The rule.** `identity_frames.json` records it as `identity_rule: single_marker`; it is not a value of
`gfp_derivation.identity_rule`. That key and the two `segmentation.derive_…` keys have no effect in this
mode. A Phase cell is the labelled strain's when either is true:

- the marker's Omnipose mask covers at least `MASK_MAJORITY_OVERLAP` of it;
- its marker signal is above `SINGLE_MARKER_SIGNAL` times that of a confirmed cell. Signal is the
  cell's mean above the frame's `SINGLE_MARKER_FLOOR_PCT` percentile. A confirmed cell is one the mask
  covers by more than `OVERLAP_CONFIRMED`, and the reference is their median.

A frame with fewer than `SINGLE_MARKER_MIN_CONFIRMED` confirmed cells is called by the masks alone. The
blob guard of Step 2 is off: it ignores a mask fused over several cells, and only a second colour could
then call them.

| Constant | Value |
|---|---|
| `friendchip.runners.segmentation.MASK_MAJORITY_OVERLAP` | 0.5 |
| `friendchip.runners.segmentation.OVERLAP_CONFIRMED` | 0.8 |
| `friendchip.runners.segmentation.SINGLE_MARKER_SIGNAL` | 0.6 |
| `friendchip.runners.segmentation.SINGLE_MARKER_FLOOR_PCT` | 1.0 |
| `friendchip.runners.segmentation.SINGLE_MARKER_MIN_CONFIRMED` | 5 |

In each frame's record, `mcherry` counts the labelled strain and `gfp` the non-fluorescent one, whatever the
marker's colour. `marker_confirmed` counts the confirmed cells, and `marker_by_signal` the cells that the
signal alone called. There is no second colour to take a share of, so `assignment_confidence` is empty.

**What to expect.** With one colour, two mistakes go unseen that a second colour would catch:

- **The marker's light on a neighbour.** A non-fluorescent cell packed among bright labelled ones can be
  as bright as a dim labelled cell, and is then called labelled. Whole chambers differ in this. When
  few non-fluorescent cells grow, losing some of them moves that strain's rate.
- **A gap or debris that Phase outlined.** It has no marker, so it is called the non-fluorescent strain. Two
  colours leave part of such objects unassigned.

A labelled cell the marker misses becomes a non-fluorescent one, and when the labelled strain grows much
faster, a few such cells raise the non-fluorescent strain's rate. Look at the `data_quality` montage of
`NonFluor`, and at the crowded chambers late in the movie, before trusting a small difference.

**What is refused.** Segmentation stops when `acquisition.fluorescence_is_expression` is on too:
fluorescence either labels a strain or measures one. It also stops, naming the reason, when the sheet's
strains name two colours or none, or no strain without one. A position with two non-fluorescent strains
is refused by name. With the switch off, so is a position whose sheet names a labelled strain and one
that spells no selected channel: every cell of both would be called the labelled one. `verify` and
`friendchip plan` give the same answer. With `segmentation.derive_gfp_from_phase` off, a partner whose name spells a
fluorophore you did not select is allowed, because the other strain is then segmented from its own
images.

## What the pipeline does not correct

- **Spill at the strain boundary.** The evidence masks and the calibration remove most of the damage,
  but the remaining errors sit in the cells at the boundary. Voting along a track does not help: a
  cell that reads the wrong colour usually reads it in every frame.
- **One Phase outline over two cells of different strains** gets a single call.
- **Very long cells touching the crop edge** are removed with the edge cells (Step 1).

## Fluorescence on fewer loops than Phase (carried identity)

A timelapse can take Phase on every loop and the colours only on every Nth, to put less light on the
cells. `bio2tiff` records the loops on which a colour was skipped ([[Pipeline Stage Commands]] →
`bio2tiff`). On those Phase frames each cell's strain is **carried** along the Phase outlines:

1. A frame with colour is called exactly as above. Carrying never changes its calls.
2. On a frame without colour, each cell is linked to a cell on the frame before. Two cells are linked
   one to one when their outlines overlap enough (IoU, the shared area over the joint area, at least
   0.2). Otherwise a cell is linked to the cell that covered at least 30% of it.
3. Both daughters of a division link to their mother and take its strain.
4. A cell carries the latest call along its links. A cell with no earlier call takes the next call
   after it.
5. If the call before and the call after disagree, the cells between are **unassigned**. A cell that
   no call reaches is unassigned too.
6. A red object that touches no Phase cell is not admitted on any frame, because only the colour
   frames could show it. It is still counted in `identity_frames.json`.

Both strain channels then have a mask on every Phase frame, and tracking and growth run at the Phase
interval. A Phase frame with no colour that `bio2tiff` did **not** record as skipped gets no strain
masks, and `segmentation` warns about it.

**How well carrying works.** In experiments imaged on every loop, the calls of 2 in every 3 frames
were hidden and then carried. The link thresholds were chosen on six windows of 61 frames and checked
on five windows of other experiments.

| Cells | Carried as the other strain | Unassigned |
|---|---|---|
| Away from the other strain | At most 0.09%; 99.1–99.7% matched the real call. | The rest |
| At the strain boundary | 0.03–1.3%, about as often as the real calls flip there between consecutive frames. | 0.5–5% |
| At the boundary, in one window with only 262 such cells | 6.9%, where the real calls flipped 9% of the time. | 10% |

Boundary data are therefore a little thinner than with colour on every frame. Growth from a position
with colour on one loop in three matched the full run within 0.001 per hour over the whole chamber,
and within 0.012 per hour in the interface scopes.

**What to check.** `identity_frames.json` marks each frame's `identity` as `called` or `carried`, with
`orphans_admitted: false`. A carried frame also has these fields:

| Field | Meaning |
|---|---|
| `carried` | Cells that took the latest earlier call. |
| `back_filled` | Cells that took the next later call. |
| `carry_conflict` | Cells unassigned because the two calls disagree. |
| `carry_unresolved` | Cells unassigned because no call reaches them. |
| `frames_since_called` | Frames since the last frame with colour. |

`identity_confidence.json` has no number for a carried frame, and `assignment_confidence` is empty
there.

## The other identity rules

Set `segmentation.gfp_derivation.identity_rule` to use one of them. Neither reads green evidence, and
neither scored better than `validated`.

**`mask_only`** calls a cell mCherry when the red mask covers more than 80% of it, and GFP otherwise.
It is kept for comparison.

**`plane`** reads both colours against a floor for each channel. The floor is `plane_floor` times the
signal of the position's bright cells.

| The cell clears | Call under `plane` |
|---|---|
| One floor | That colour |
| Neither floor | Unassigned |
| Both floors | mCherry when the calibrated red share is above `calibrated_ratio_threshold`, and GFP when it is below 1 − that threshold. In between, mCherry when the red mask covers at least half of the cell, else GFP. |

Under `plane`, a frame with a missing or unreadable fluorescence image is not classified: all its
cells are unassigned. `plane` scored behind `validated` on a set of dim cells.
