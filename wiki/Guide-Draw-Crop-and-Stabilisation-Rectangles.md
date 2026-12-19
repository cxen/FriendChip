# Guide: Draw Crop and Stabilisation Rectangles

**Where:** the webapp's **Crop/Stab** page (`friendchip configure`) · **Env:** `bioio` · **Writes:** `crop_stabilisation.positions` and `crop_stabilisation.image_rotation_deg` in the config

Each position needs two rectangles: a **crop** around the chamber whose cells are analysed, and a
**stabilisation** rectangle over a fixed feature of the chip, which every frame is registered
against. Nothing can regenerate them from the images, and every stage after the export reads them,
so they are worth ten careful minutes. This guide says where each rectangle goes, how to draw them
for many positions at once, and how to tell they are right.

## Before you start

- Export the TIFFs first (the Bio2TIFF page, or `friendchip bio2tiff`): the Crop/Stab page stays
  locked until the export is there, and it draws each position's first Phase frame.
- Know your chamber's depth and width. A click on the page seeds a crop box of the nominal size
  (*Settings*, under *Reference*); once one position has a crop, later clicks copy its size. Set
  the real size on Pipeline Settings, which unlocks once every position has both rectangles: the
  chamber depth also anchors every depth the analyses report.
- Open the webapp and go to **Crop/Stab**:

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
  it, so the cells against the wall are not lost at the crop's edge: every depth is anchored on the
  wall, which each depth stage measures from the images (*Anchoring to the back wall* in
  [[Analysis Chamber Depth]]). A crop that stops short of the wall places its cells too deep by the
  gap. What segmentation finds in the margin past a wall (wall texture, debris) is left out of
  every analysis ([[Analysis Growth Analysis]] → *Rows outside the chamber*), so a margin past the
  end wall or a side wall costs no accuracy.
- **the same way on every position.** Keep the same margins from the side walls and the opening,
  so the positions measure the same part of the chamber.

## 2. Where the stabilisation rectangle goes

The stabilisation rectangle is the part of the frame that is registered from frame to frame to
take out the stage's drift. Draw it:

- **over the etched label band at the chamber's closed end**, across the full width of the frame.
  It is bright, sharp and does not move with the cells, which is what the registration needs.
- **on the closed-end side of the crop.** FriendChip finds each chamber's opening as the crop edge
  facing away from the stabilisation rectangle. A rectangle on the opening's side turns every depth
  upside down; one level with the crop leaves the orientation undecidable, and the depth analyses
  skip that position.
- **not overlapping the crop, and inside the frame.** The save refuses either, naming the rectangle
  and the frame size.

## 3. Straighten a tilted chip

A chip placed slightly off-axis shows its chambers tilted, and a rectangle cannot follow a tilted
chamber: it either cuts into the chamber or takes in the wall and the next chamber. Before drawing,
turn the image under **Rotation (degrees)**: press **Grid** for straight guide lines, then move the
slider (or type the angle) until the chamber walls run along them. A positive angle turns the
picture counter-clockwise; the turn is about the frame's centre and at most
`MAX_ROTATION_DEG` either way (*Fixed numbers* under *Reference*). **Apply to all images** sets
the same angle on every position, which is usually right: one chip, one tilt.

The page then shows the turned image and the rectangles are drawn on it. Every stage that crops
(denoising, segmentation, `lineage`'s intensities, optical flow, movies, `data_quality`) turns each
frame the same way first, in the same step as the stabilisation shift, so the cells and the masks
stay on the same pixels. Things to know:

- **The corners the turn leaves empty are black**, and a rectangle reaching into them is refused,
  at the save and by the stages.
- **The angle belongs to the image.** Chambers cut from one image (section 5) share it.
- **Turning interpolates between pixels**, as the stabilisation shift already does, so it smooths
  intensities slightly. At 0 nothing changes.
- **Changing the angle after the pipeline has run** re-runs every stage from denoising and
  segmentation on for that position (their records hold the angle). A full-width stabilisation
  strip (the one a click seeds) follows the turn, shortened to the imaged width, and returns to
  full width at 0. Any other rectangle the new angle pushes into a corner is named when you turn,
  so you can redraw it. The angle is saved when you let go of the slider.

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
draw at least one of each orientation first. A proposal is **not saved** until you look at it and
press **Save & Continue**: step through with **Next** and check each one, because a poor proposal
looks exactly like a good one. Positions it could not place are listed as skipped, with the reason.

**Rectangles that already exist elsewhere.** **Import** reads both rectangles for every position
from another FriendChip config or an earlier tool's crop file. They arrive as unsaved proposals,
reviewed the same way. A FriendChip config's rectangles were drawn on its own turned images, so a
position the file turns by another angle than this experiment is skipped, naming the angle to set.

## 5. Several chambers in one image

When one image holds two or more chambers side by side, press **Add chamber** under *Chambers*.
The first press makes two chambers: the first keeps the rectangles already drawn, the second shares
the stabilisation rectangle and needs its own crop. The order is free: you can add the chambers
first and draw one stabilisation rectangle afterwards, and it is saved for each chamber whose crop
is drawn. Each chamber is then a position of its own,
named `PosNN-kk` (Pos02's second chamber is `Pos02-02`) in every folder, file and figure. Two
chambers' crops may not overlap. Seed and Import do not propose for chambers: draw them by hand.

## How to interpret

How to tell the rectangles are right, from cheapest to most thorough:

- **The page.** A proposal you have not saved says *proposed, not saved* in the status line, and
  the next step in the sidebar stays locked while a position lacks rectangles (hover it to see
  which). A saved pair sits inside the frame and apart, or the save would have refused it.
- **A stabilised movie.** Render a movie of one or two positions from the stabilised crop source
  ([[Command movies and single-track-movie]]). The chamber walls should stay still while the cells
  move; walls that jump mean the stabilisation rectangle sits on something that changes.
- **The stage logs.** The depth analysis names any position whose orientation it could not decide,
  and `data_quality` names a crop that holds two chambers. Either means a rectangle to redraw.

A rectangle drawn wrongly does not stop the pipeline; it moves numbers. A crop too short reads
depths too deep, a stabilisation rectangle on the wrong side inverts them, and a crop over two
chambers mixes two populations. A rectangle redrawn after the pipeline has run changes what every
stage from segmentation on reads, so run them again for that position.

## Next step

Set the splits, positions and settings on **Pipeline Settings**, then run the pipeline:
[[Guide Process a New Experiment]], from step 4.

## Reference

### Reference pages

- [[Configuration and the Webapp]]: the Crop/Stab page in full (Seed, Import, chambers, what the
  save refuses).
- [[Command configure]]: starting the webapp.
- [[Analysis Chamber Depth]]: how the rectangles set each cell's depth from the opening.

### In the config

The rectangles are `crop_stabilisation.positions.<PosNN>.cropping_rect` and
`crop_stabilisation.positions.<PosNN>.stabilization_rect` (spelled with a `z`), each
`[x0, y0, x1, y1]` in raw-frame pixels, the right and bottom edges exclusive. A chamber is an
entry under its own name with `source` naming its image. Editing them by hand is possible; the
stages that read them refuse a position whose rectangles overlap or leave the frame, by name.

The turn is `crop_stabilisation.image_rotation_deg`, a map from each exported image's name
(`PosNN`, never a chamber's) to its angle in degrees; an image it does not name is not turned. On a
turned image the rectangles are in the turned frame's pixels. A turned image needs a crop: the turn
fills the frame's empty corners with a mirror of the picture, so a stage that applies the turn
refuses, by name, a turned position with no crop rectangle, and one whose angle is not a number
within the limit below; the other positions go on. `friendchip verify` of `denoising`,
`segmentation` and `lineage` lists such a position under `refused`, with why, and fails.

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
