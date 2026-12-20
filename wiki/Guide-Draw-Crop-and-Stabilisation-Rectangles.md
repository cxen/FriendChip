# Guide: Draw Crop and Stabilisation Rectangles

**Where:** the webapp's **Crop / Stabilisation** page (`friendchip configure`) · **Env:** `bioio` · **Writes:** `crop_stabilisation.positions` and `crop_stabilisation.image_rotation_deg` in the config

Each position needs two rectangles: a **crop** around the chamber whose cells are analysed, and a
**stabilisation** rectangle over a fixed feature of the chip, which every frame is registered
against. Nothing can regenerate them from the images, and every stage after the export reads them.
This guide says where each rectangle goes, how to draw them for many positions at once, and how to
tell they are right.

## Before you start

- Export the TIFFs first (the Bio2TIFF page, or `friendchip bio2tiff`): the Crop / Stabilisation
  page stays locked until the export is there. It draws each position's first Phase frame.
- Know your chamber's depth and width. A click on the page seeds a crop box of the nominal size
  (*Settings*, under *Reference*). Once one position has a crop, later clicks copy its size.
- Set the real size on **Pipeline Settings**, which unlocks once every position has both rectangles.
  The chamber depth also anchors every depth the analyses report.
- Open the webapp and go to **Crop / Stabilisation**:

```bash
pixi run -e bioio friendchip configure --config <exp>/friendchip_config.json
```

## 1. Where the crop goes

The crop is the region whose cells are segmented, tracked and measured. Draw it:

- **around one chamber only.** A crop holding two chambers mixes them: neighbour densities and
  depths run across the wall between them. When one image holds several chambers, cut it into
  chambers (section 5) instead of drawing one box round all of them.
- **from just inside the chamber's opening to its closed end wall.** The bright band at the
  entrance stays outside the crop. The deep edge must reach the end wall and may run a little past
  it. Otherwise the cells against the wall are lost at the crop's edge.
- **the same way on every position.** Keep the same margins from the side walls and the opening.
  The positions then measure the same part of the chamber.

Every depth is anchored on the end wall, which each depth stage measures from the images
([[Analysis Chamber Depth]] → *Anchoring to the back wall*). A crop that stops short of the wall places
its cells too deep by the gap. A margin past the end wall or a side wall costs no accuracy: what
segmentation finds there (wall texture, debris) is left out of every analysis
([[Analysis Growth Analysis]] → *Rows outside the chamber*).

## 2. Where the stabilisation rectangle goes

The stabilisation rectangle is the part of the frame that is registered from frame to frame to
take out the stage's drift. Draw it:

- **over the etched label band at the chamber's closed end**, across the full width of the frame.
  The band is bright and sharp, and it does not move with the cells.
- **on the closed-end side of the crop.** FriendChip finds each chamber's opening as the crop edge
  facing away from the stabilisation rectangle. A rectangle on the opening's side turns every depth
  upside down. A rectangle level with the crop leaves the orientation undecidable, and the depth
  analyses skip that position.
- **not overlapping the crop, and inside the frame.** The save refuses either, naming the rectangle
  and the frame size.

## 3. Straighten a tilted chip

A chip placed slightly off-axis shows its chambers tilted. A rectangle cannot follow a tilted
chamber: it either cuts into the chamber or takes in the wall and the next chamber. Turn the image
before you draw:

1. Press **Grid** for straight guide lines.
2. Under **Rotation (degrees)**, move the slider or type the angle until the chamber walls run along
   the lines. A positive angle turns the picture counter-clockwise, about the frame's centre, by at most
   `MAX_ROTATION_DEG` either way (*Fixed numbers* under *Reference*).
3. Press **Apply to all images** to set the same angle on every position. One chip usually has one
   tilt.

The page then shows the turned image, and you draw the rectangles on it. Every stage that crops turns
each frame the same way first: denoising, segmentation, `lineage`'s intensities, optical flow, movies
and `data_quality`. The cells and the masks therefore stay on the same pixels. Things to know:

- **The corners the turn leaves empty are drawn black on the page.** A rectangle reaching into them
  is refused, at the save and by the stages.
- **The angle belongs to the image.** Chambers cut from one image (section 5) share it.
- **Turning smooths intensities slightly**, as the stabilisation shift already does. At 0 nothing
  changes.
- **Changing the angle after the pipeline has run** re-runs every stage from denoising and
  segmentation on for that position.
- **The angle is saved when you let go of the slider.** A full-width stabilisation strip (the one a
  click seeds) follows the turn, shortened to the imaged width, and returns to full width at 0. Any
  other rectangle that the new angle pushes into a corner is named, for you to redraw.

## 4. Draw them

For each position:

1. With **Crop** active, drag a box, or click inside the chamber to seed a chamber-sized box and
   then adjust it.
2. With **Stabilisation** active, click on the label band: the page seeds a full-width strip over
   the bright row; adjust it if needed.
3. Press **Save & Continue**, which saves both and moves to the next position.

**Many positions: seed the rest.** Draw a few positions by hand (at least
`MIN_LABELLED_POSITIONS`, *Fixed numbers* under *Reference*), then press **Seed Remaining
Positions**. The page finds the label band on every undrawn position and proposes both
rectangles at the offsets your drawn positions share. If your chip has positions both ways up,
draw at least one of each orientation first.

A proposal is **not saved** until you press **Save & Continue** on it. Step through with **Next** and
look at each one: FriendChip cannot tell you which proposals are poor. Positions it could not place are
listed as skipped, with the reason.

**Rectangles that already exist elsewhere.** **Import** reads both rectangles for every position
from another FriendChip config or an earlier tool's crop file. They arrive as unsaved proposals, for you
to review in the same way. A position that the file turns by another angle than this experiment is
skipped, and the message names the angle to set.

## 5. Several chambers in one image

When one image holds two or more chambers side by side, press **Add chamber** under *Chambers*.
The first press makes two chambers: the first keeps the rectangles already drawn, the second shares
the stabilisation rectangle and needs its own crop. You can also add the chambers first and draw one
stabilisation rectangle afterwards. It is saved for each chamber whose crop is drawn.

Each chamber is then a position of its own, named `PosNN-kk` in every folder, file and figure: Pos02's
second chamber is `Pos02-02`. Two chambers' crops may not overlap. Seed and Import do not propose for
chambers: draw them by hand.

## How to interpret

How to tell the rectangles are right, from cheapest to most thorough:

- **The page.** A proposal you have not saved says *proposed, not saved* in the status line, and
  the next step in the sidebar stays locked while a position lacks rectangles (hover it to see
  which). The save refuses a pair that overlaps or leaves the frame.
- **A stabilised movie.** Render a movie of one or two positions from the stabilised crop source
  ([[Command movies and single-track-movie]]). The chamber walls should stay still while the cells
  move; walls that jump mean the stabilisation rectangle sits on something that changes.
- **The stage logs.** The depth analysis names any position whose orientation it could not decide,
  and `data_quality` names a crop that holds two chambers. Redraw the rectangle in either case.

A wrongly drawn rectangle does not stop the pipeline. It changes the numbers:

| Mistake | Effect |
|---|---|
| The crop stops short of the end wall | depths read too deep |
| The stabilisation rectangle is on the opening's side | depths are inverted |
| The crop covers two chambers | two populations are mixed |

If you redraw a rectangle after the pipeline has run, run every stage from segmentation on again for
that position.

## Next step

Set the splits, positions and settings on **Pipeline Settings**, then run the pipeline:
[[Guide Process a New Experiment]], from step 4.

## Reference

### Reference pages

- [[Configuration and the Webapp]]: the Crop / Stabilisation page in full (Seed, Import, chambers, what the
  save refuses).
- [[Command configure]]: starting the webapp.
- [[Analysis Chamber Depth]]: how the rectangles set each cell's depth from the opening.

### In the config

The rectangles are `crop_stabilisation.positions.<PosNN>.cropping_rect` and
`crop_stabilisation.positions.<PosNN>.stabilization_rect` (spelled with a `z`), each
`[x0, y0, x1, y1]` in raw-frame pixels, the right and bottom edges exclusive. A chamber is an
entry under its own name with `source` naming its image. You can edit them by hand. The stages that
read them refuse, by name, a position whose rectangles overlap or leave the frame.

The turn is `crop_stabilisation.image_rotation_deg`, a map from each exported image's name
(`PosNN`, never a chamber's) to its angle in degrees. An image it does not name is not turned. On a
turned image the rectangles are in the turned frame's pixels.

A turned image needs a crop, because the stages fill the frame's empty corners with a mirror of the
picture. A stage that applies the turn refuses, by name, a turned position with no crop rectangle, and
one whose angle is not a number within the limit below. The other positions go on. `friendchip verify`
of `denoising`, `segmentation` and `lineage` lists such a position under `refused`, with the reason, and
fails.

### Settings

| Key | Default | What it sets |
|---|---|---|
| `chamber.chamber_depth_microns` | 60 | the chamber's depth: the size of a seeded crop box and the closed-end anchor of every depth |
| `chamber.chamber_width_microns` | 60 | the chamber's width: the size of a seeded crop box only |

### Fixed numbers

| Constant | Value |
|---|---|
| `friendchip.roi_template.MIN_LABELLED_POSITIONS` | 3 (positions drawn by hand before Seed will propose the rest) |
| `friendchip.image.rotation.MAX_ROTATION_DEG` | 10 (degrees either way an image may be turned) |
