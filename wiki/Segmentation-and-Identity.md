# Segmentation and Identity

**Read this before trusting any per-strain number.** In a co-culture, the `segmentation` stage does
two jobs. It **outlines every cell**, and it **decides which strain each cell is**. Both jobs feed
every growth rate that follows:

- A cell missing from one frame breaks every track through it.
- A cell given the wrong strain carries its growth rate into the other strain's statistics.

This page walks through each decision in order: what it does, why it is needed, and the setting
that controls it. The settings, output files and resume rules are listed under
[[Pipeline Stage Commands]] → `segmentation`.

The two fluorescence channels are named here by their role: **GFP** is the one green-family
channel and **mCherry** the one red-family channel, whatever your channels are called. Which
strain each colour labels comes from your sample sheet, never from the colour.

## Why "compare the two colours inside each cell" is not enough

The obvious rule is to outline cells on Phase contrast, average the green and the red light inside
each outline, and call the cell by the brighter colour. It works in the middle of a single-strain
patch. It fails in four predictable ways, and each step below exists because of one of them.

1. **The two colours are on different scales.** Camera exposure, filter sets and fluorophore
   brightness differ between channels and between microscopes, so raw counts cannot be compared
   directly. Measured on one co-culture frame: the red glow between packed cells read about
   3,600 counts, more than the brightest green cells (about 1,700). Compared on raw counts, 314
   of 664 cells changed strain.
2. **Rescaling each colour makes an empty colour look full.** The usual fix is to scale each
   channel to its own range in the frame. When one strain has died out or washed out, that range
   is camera noise, and the noise is stretched until it outshines dim cells of the other strain.
   Measured on one frame whose red channel held three real cells: the rescaled rule called 810
   of 1,088 cells red.
3. **Light spills onto neighbours.** At the boundary between the two strains, part of each
   strain's light lies on the other strain's cells. That light is in the raw pixels, so no rule
   that reads only the mean colour of a cell can remove it.
4. **The colour images must be read in the masks' geometry.** The masks are made on a
   drift-corrected Phase image. A colour image read without the same correction is read one cell
   over (see Step 1).

No single scaling survives all of these, so the identity rule is *calibrated per frame* and asks
for *evidence* before it moves a cell.

The steps on one frame of the demo dataset (`examples/`), as the `segmentation` stage writes them:

![The demo frame's Phase, green and red images, then the Phase outlines (Step 1), the red and green evidence masks (Step 2) and each cell's strain (Step 3)](images/segmentation-steps.png)

## Step 1: Outline every cell, on Phase contrast

**What.** Omnipose (`bact_phase_omni`, unless you set another model) segments the Phase image. Every cell shows in Phase whatever
its colour, so each cell is outlined exactly once, and both strains share one set of outlines.

**Drift correction comes first.** The chamber drifts over a long timelapse. On every frame,
FriendChip measures the drift on a fixed region you choose (the stabilisation rectangle, set on the
webapp's Crop / Stab page). It stores the shift per frame number in
`Tiff/PosNN/meta/stabilisation_shifts.json`, and shifts and crops the Phase frame before segmenting
it. Everything after this reads images through the same shift and crop.

**Settings, set per experiment.** `segmentation.omnipose.mask_threshold`, `.tile` and
`.presmooth_sigma` tune Omnipose. Change them only when the masks show one of these two failures:

- **Patch dropouts:** a whole patch of cells has no mask for a single frame and is back in the
  next.
- **Frame collapses:** a whole frame drops to a fraction of its cells every few frames.

The measurements and the values that fixed them are on the stage page. A constant change in mask
area cancels in the ln(area) growth slope, so experiments segmented with different settings
compare.

**The model, the smallest object and the flow check** are settings too. Leave them as they are
unless you have a reason of your own: no value but the default has been shown to give better masks.

| Setting | What it does | When to change it |
|---|---|---|
| `segmentation.omnipose.model_phase` | The network that outlines cells in Phase. Blank is `bact_phase_omni`; give another built-in's name or the path of a model file. | You trained an Omnipose model on your own images. |
| `segmentation.omnipose.model_fluorescence` | The same for the fluorescence images of Step 2. Blank is `bact_fluor_omni`. | As above, for fluorescence. |
| `segmentation.omnipose.min_size` | The smallest object kept, an area in pixels. 0 keeps every object. | Your images are at another scale, so the default drops real cells or keeps specks. |
| `segmentation.omnipose.flow_threshold` | Above 0, Omnipose drops a mask whose shape disagrees with the flow field it was drawn from by more than this. 0 is off. | Omnipose draws badly formed masks on your images. On 12 crowded frames 0.4 gave no better masks for tracking and took 80% longer. |

All the Omnipose settings apply to the channels `segmentation.omnipose.channels` lists, Phase alone
by default, so **a fluorescence model changes nothing until you add its channel there**; the run
says so when one is set and unused. Adding the channel hands it the other Omnipose settings as
well. Changing any of them segments the channels it applies to again, and everything built on
those masks after it. The names the two model settings accept, and what is refused, are on the
stage page: [[Pipeline Stage Commands]] → `segmentation`.

**Filters applied to every Omnipose result.**

| Filter | What it does | Why |
|---|---|---|
| Small objects | Objects under `OMNIPOSE_MIN_SIZE_PX` px (an area) are dropped, or under `segmentation.omnipose.min_size` on the channels it covers. | Specks and junction slivers are not cells. |
| Field-sized labels | A label covering more than a quarter of the frame is dropped, in every channel, when masks are saved and again when they are read back. | A confluent chamber holds about 1,000 cells. One label at a quarter of the field is hundreds of merged cells, which only appears when a model masks an empty frame or an empty chamber. On an empty red frame such a label once called every cell red. |
| Edge cells | A tracked mask with any pixel within `BOUNDARY_THICKNESS_PX` px of the crop edge is removed. | This is Omnipose's own edge cleaning (its `clean_boundary` step), which removes masks touching the image edge because cells touching walls segment badly. The cost is the first few µm at the chamber opening and very long cells that reach the edge. Keeping cells at the opening was measured and changed no growth, dose-response or significance result. An object inside the crop but centred past a measured wall is kept here and left out later, by the growth fit ([[Analysis Growth Analysis]] → *Rows outside the chamber*). |
| Near-empty frames | Omnipose's clustering needs at least five candidate points. A frame with fewer is retried on its own with clustering off; its model, smallest object and flow check stay as set. | One near-empty frame must not move the whole position onto other settings. The frames that ran off your configured settings are listed in the channel's `_job.json` (`off_settings_frames`). |

The two sizes are module constants, checked against the code; the first is the default of
`segmentation.omnipose.min_size`, the second is fixed. Both are pixel values that no
stage scales by the pixel size: [[Configuration and the Webapp]] → *Settings that are in pixels*.

| Constant | Value |
|---|---|
| `friendchip.runners.segmentation.OMNIPOSE_MIN_SIZE_PX` | 30 |
| `friendchip.runners.segmentation.BOUNDARY_THICKNESS_PX` | 3 |

## Step 2: Collect evidence from the colour images

**What.** Omnipose's fluorescence model (`bact_fluor_omni`) also segments the mCherry image. Under
the default rule it segments the GFP image too. These masks are **evidence**, not the tracked
cells. They are written to `<mCherry>_omnipose/` and `<GFP>_omnipose/`, and the tracked masks are
built later from the Phase outlines.

**Why evidence and not just colour.** An outline found in the red image says "there is a red
object here" independently of how bright the other channel is. That does not depend on the
scaling problems above.

**How the evidence is protected.**

- **No edge cleaning on evidence.** A red cell's fluorescence reaches the frame edge before its
  Phase outline does. Cleaning the evidence at the edge would delete the evidence for real red
  cells there, and they would be called green.
- **Blobs are not evidence.** A red mask covering four or more Phase cells is one object over
  many cells. It is ignored as evidence, and the cells under it are called by their own colour.
- **Read in the same geometry.** Every fluorescence value is read through the frame's
  drift-correction shift and crop. The drift is typically 6–8 px and up to 13 px, against rods
  about 6 px wide. Read without the shift, every cell's colour would come from its neighbour.
- **A small optical offset is left in.** On one microscope the colour images sit a constant 1–2.5
  px from Phase, the same on every frame. Correcting it changed 1 of 98 labelled calls, so it is
  not applied.

## Step 3: Decide each cell (the default `validated` rule)

Each Phase cell is checked in this order.

1. **Red evidence covers at least half of the cell → mCherry.** The red outline alone decides it.
2. **Under both red and green evidence → GFP only if green evidence covers at least 95% of it**,
   otherwise mCherry. A cell lands under both masks when a red mask spreads over a green cell,
   or when one Phase outline covers two cells. Between 80% and 95% green cover the hand labels
   split, so those cells stay red.
3. **Red evidence covers less than half of the cell → the calibrated colour ratio.** Each colour
   is expressed as a fraction of what a confirmed cell of that colour reads in the **same
   frame**, above the crop's dark floor. The cell turns mCherry only when its calibrated red
   share exceeds `gfp_derivation.calibrated_ratio_threshold` (default 0.75). This puts both colours on one
   scale, frame by frame and microscope by microscope, which no fixed scaling can do. The flip
   is refused when:
   - the frame has **fewer than five confirmed mCherry cells**, so there is no red reference to
     calibrate against;
   - **green evidence covers at least half the cell**, a green cell picking up red spill;
   - the cell is **dark in both colours** (calibrated red + green below 0.04) in a frame where
     under 10% of cells carry a majority red mask. Once the red strain has washed out, the dark
     floor lands inside the dimmest green cells and a trace of red would otherwise call them
     red.
4. **Unassigned rather than forced.** A cell that no evidence covers is put in **neither**
   channel when:
   - it is smaller than 1.1 µm², which is debris rather than a cell; or
   - its calibrated red share lies between 0.5 and 0.9, where neither colour is decisive.

   On hand-labelled sets, the objects in that colour band were mostly debris, dead cells and
   space between cells, with very few real cells.
5. **Cells under an ignored blob** are called by their own colour ratio. When the red strain is
   the prototroph (a swapped pairing), a cell whose own colour leans red (calibrated ratio above
   0.5) goes to the prototroph channel.
6. **Red objects that touch no Phase cell** are added to the mCherry channel, unless that frame
   has too few called red cells to trust them (`gfp_derivation.min_corroborated_cells`).

With `segmentation.derive_mcherry_from_phase` on (the default), both channels' tracked masks are
then cut from the Phase outlines. Every Phase cell is in exactly one channel or unassigned, and an
auxotroph that the fluorescence segmentation missed or broke into pieces is still tracked as one
whole cell.

The green reference in the calibration is the median of the unmasked low-ratio cells. A frame
with fewer than five such cells carries the position's last reference forward, because in a
swapped pairing, once the green auxotroph washes out, "every cell" reads as green spill.

**Where the thresholds come from.** Each threshold above was chosen on cells labelled by eye, and
the later rules (the green-evidence readings and the unassigned band) were scored on sets labelled
after the rule was fixed. Most labelled cells sit at the strain boundary, where every rule
struggles, so the scores are not error rates for a whole chamber. On 231 such cells from two
microscopes, a rule that used the red evidence alone (a cell counts as red only if Omnipose
outlined it in red) called 47 wrong: dim red cells with no red outline, called green.

## Step 4: Records you can check

| File (beside the masks) | What it tells you |
|---|---|
| `identity_frames.json` | Per frame: which rule ran, each strain's presence window, where the green reference came from, and how many cells each guard moved or kept (wash-out guard, green-evidence veto, both-mask cells, unassigned debris and band cells, ignored blobs). |
| `identity_confidence.json` | Per cell: the raw and the calibrated share of the called colour. `lineage` carries it into the growth tables as `assignment_confidence`. |
| `_job.json`, `_derived_job.json` | What was segmented and derived, from what, with which settings, and which frames ran off your configured Omnipose settings. |

A channel with no frame to segment gets no masks, and the run goes on to the next channel. Its
exported folder is empty, no frame in it is in the frame range, or the folder is missing at a
position where the sample sheet declares the strain. That alone is not a failure, so read the
stage's message: it names the channel, as in "No frames to segment in Pos01/GFP: no masks were made
there." The log warns once per channel, and `details.channels_without_frames` in the stage report
gives the folder and which of the three it was. When frames are there and none is in the range,
it also names the range and the frame number read from the first and last file's name (the last
number in the name: `t001_Phase_ch00.tif` reads as frame 0), or says that a name holds no number,
as a stack's may. When that channel is the derived one (GFP), nothing
is derived at that position, so by default the red strain has no tracked masks there either. A
channel the sample sheet declares absent at the position is not listed. To get the masks, export the
channel again with `bio2tiff` or correct the frame range, then segment again.

It is a failure when the missing channel is one the derivation needs. Every derived mask is a Phase
cell, so a position whose selected Phase channel gave no frame fails, and the message names the
folder and the channels that were lost, as in "Pos01: Phase: no TIFF files in …/Tiff/Pos01/Phase, so
GFP and mCherry cannot be derived". A position whose red channel gave no frame fails where the
sample sheet declares the red strain is there. `friendchip verify` gives the same line for the same
position.

[[Analysis Data Quality]] draws a montage of the fastest- and slowest-growing tracks in every
channel. Looking at it is how a new failure mode is found.

## How often these failures happen, and how much they matter

Each failure below was measured on real data. Some are rare and small; others are rare across the
data but large wherever they happen.

| Failure | Measured | Effect |
|---|---|---|
| Patch dropout | One position lost 16% of its mask area on one frame, and 6% on two others. | Every track through the patch broke at the same frames. |
| Frame collapse | 7 of 17 frames on one position dropped to a fraction of their cells. | Cell counts and tracks break every few frames. |
| Dim red cells with no red outline | On one frame, about 120 of 1,015 cells. | Called green by a red-outline-only rule. Here they are dim red cells deep in the red patch, not at the boundary. |
| Wash-out flips | 22–27 green cells a frame called red on one position. | That position's red-strain growth rate read about four times too high. The guard changed 44,034 cell-frames across 95 positions in 30 experiments. |
| Masks over gaps between cells | Found in a montage review. | At most 0.0006 per hour on any group mean, so no filter was added. |

## What the pipeline does not correct

- **Spill at the strain boundary.** Part of each strain's light lies on its neighbours. The
  evidence masks and the calibration remove most of the damage, but cells right at the boundary
  are where the remaining errors sit. Voting along a track does not help: a cell that reads the
  wrong colour usually reads it in every frame.
- **One Phase outline over two cells of different strains** gets a single call.
- **Very long cells touching the crop edge** are removed with the edge cells (Step 1).

## Fluorescence on fewer loops than Phase (carried identity)

To image more often without more light on the cells, a timelapse can take Phase on every loop and
the colours only on every Nth. `bio2tiff` records the loops a colour was skipped on
([[Pipeline Stage Commands]] → `bio2tiff`). On those Phase frames there is nothing to call a cell
from, so each cell's strain is **carried** there along Phase:

1. A frame with colour is called exactly as above. Its calls are never changed.
2. On a frame without colour, each cell is linked to its cell on the frame before: one-to-one when
   their outlines overlap enough (IoU at least 0.2); otherwise to the cell that covered at least 30%
   of it. Both daughters of a division link to their mother, so they take its strain.
3. A cell carries the latest call along its links. A cell with no earlier call (it appeared, or its
   link was lost) takes the next call after it.
4. If the call before and the call after disagree, a link swapped strains somewhere between them,
   and nothing says where. The cells between are **unassigned**, in neither channel. No majority
   vote is taken. A cell that no call reaches is unassigned too.
5. A red object that Omnipose outlined but Phase did not is not admitted on any frame. Only a
   colour frame can find one, so it would appear on every Nth frame and disappear between. It is
   still counted in `identity_frames.json`.

Both strain channels then have a mask on every Phase frame, so tracking and growth run on the Phase
clock. Measured with the calls of fully-imaged experiments hidden on 2 of every 3 frames, in
windows of 61 frames. The link thresholds were chosen on six windows of two experiments (one per
microscope) and then checked on five windows of five other experiments: away from the other
strain, 99.1–99.7% of carried calls matched the real call and at most 0.09% were the other
strain. At the strain boundary 0.03–1.3% were the other strain, about as often as the real calls
themselves flip between consecutive frames there, and 0.5–5% were unassigned, so boundary data
are a little thinner than with colour on every frame. One window with only 262 boundary cells,
where the real calls flipped 9% of the time, had 6.9% of the other strain and 10% unassigned. Growth fitted from a
1:3 position matched the fully-imaged run within 0.001 per hour over the whole chamber, and within
0.012 per hour on the partner-rich subsets.

What to check: `identity_frames.json` marks each frame `called` or `carried`. A carried frame
counts how its cells got their strain (`carried`, `back_filled`, `carry_conflict`,
`carry_unresolved`) and how many frames have passed since the last call. `identity_confidence.json`
has no number for a carried frame, so `assignment_confidence` is empty there. A Phase frame with no
colour that `bio2tiff` did **not** record as skipped gets no strain masks, and `segmentation` warns
about it.

## The other identity rules

`gfp_derivation.identity_rule` also takes `mask_only`, which uses evidence-mask coverage alone and
is kept for comparison. It also takes `plane`, which classifies both colours against absolute
per-channel floors (`plane_floor`) with an unassigned class; it scored behind `validated` on the
dim-cell control set. Both are described on [[Pipeline Stage Commands]].
