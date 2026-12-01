# Guide: Draw Crop and Stabilisation Rectangles

**Where:** the webapp's **Crop/Stab** page (`friendchip configure`) · **Env:** `bioio` · **Writes:** `crop_stabilisation.positions` in the config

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
  chambers (section 4) instead of drawing one box round all of them.
- **from just inside the chamber's opening to its closed end wall.** The bright band at the
  entrance stays outside the crop. The deep edge must reach the end wall: every depth is anchored
  there, so a crop that stops short places its cells too deep by the gap.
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

## 3. Draw them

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
reviewed the same way.

## 4. Several chambers in one image

When one image holds two or more chambers side by side, press **Add chamber** under *Chambers*.
The first press makes two chambers: the first keeps the rectangles already drawn, the second shares
the stabilisation rectangle and needs its own crop. Each chamber is then a position of its own,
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

### Settings

| Key | Default | What it sets |
|---|---|---|
| `chamber.chamber_depth_microns` | 60 | the chamber's depth: the size of a seeded crop box and the closed-end anchor of every depth |
| `chamber.chamber_width_microns` | 60 | the chamber's width: the size of a seeded crop box only |

### Fixed numbers

| Constant | Value |
|---|---|
| `friendchip.roi_template.MIN_LABELLED_POSITIONS` | 3 (positions drawn by hand before Seed will propose the rest) |
