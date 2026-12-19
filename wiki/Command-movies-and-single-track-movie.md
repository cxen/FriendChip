# Commands: `movies` and `single-track-movie`

Two side tools for producing video output. Neither is a pipeline stage — they're run on demand.

## When to use it

- **`movies`**: to produce presentation/QC videos of an experiment at any processing stage, one
  movie per position or one multipanel movie of several. Output goes to `Movies/`.
- **`single-track-movie`**: to illustrate a single cell's growth trajectory — e.g. a figure showing
  exponential elongation, or a specific division event. Output goes to `Movies/single_track/`.

## Do this

**A timelapse movie (`movies`):**

1. Open the webapp's Movies tab ([[Command configure]]) and set the movie up there: the source,
   the positions, and each channel's colour, opacity and, for a dim channel, its display range. The
   preview panel beside the rows draws one frame as the movie will, so adjust until it looks
   right.
2. Render a short test movie of the first position: add `--test` to the command below. It is
   written to `Movies/Verifications/`.
3. Render the movies, from the Movies tab or from the command line:

   ```bash
   pixi run -e bioio friendchip movies --config <exp>/friendchip_config.json
   ```

**One cell's growth (`single-track-movie`):**

1. Give `--track-id` when you have a particular cell in mind (find IDs in the webapp's Tracking
   Viewer), with `--pos` and `--split`; otherwise let it auto-pick a clean high-growth example.

   ```bash
   pixi run -e bioio friendchip single-track-movie --source-dir /path/to/experiment \
       --channel mCherry --pos Pos03 --split starvedDrug --track-id 1392 --max-frames 200
   ```

2. For a figure of three contrasting tracks (a slow, a middle and a fast grower) instead of a
   movie, add `--multi-track`.

## How to judge

- **A dim channel's display range.** In counts, read the counts the preview lists under the image
  (1st percentile, median and 99.9th percentile): put the min near the background and the max near
  the bright cells. In percentiles, the tab proposes 99 and 99.9; check them on the histogram the
  preview draws under the row: the min where the dark bulk ends, the max inside the bright tail, so
  a few of the brightest cells saturate and the rest keep their shading.
- **The run's message.** `wrote N video(s) … (M position(s) skipped)` with exit code 0: every
  skipped position is named. Exit code 1: no movie was written, or a position failed (its render,
  or its crop/stabilisation was refused), named in the message and in `details.errors`. A channel that could not be painted per cell says
  so on every frame ("cell paint refused (…)"), never in silence.

## Next step

For movies coloured by growth rate, run the `growth_movies` and `growth_radius_movies` stages ([[Analysis Stage Commands]]).

## Reference

### `movies`

```bash
pixi run -e bioio friendchip movies --source-dir /path/to/experiment
```

Renders timelapse movies from exported TIFF sequences (or directly from the source `.lif`/`.nd2`)
with the `movies` settings in the config, without prompting. Set those up in the webapp's Movies
tab, which can also start the render.

| Flag | Type | What it does |
|---|---|---|
| `--config <path>` | path | The experiment's `friendchip_config.json`. Without it the config is read from `<source-dir>/friendchip_config.json`, else from `friendchip_config.json` in the directory `friendchip` runs in (under `pixi run`, the FriendChip checkout: [[CLI Common Flags]]). |
| `--source-dir <path>` | path | Experiment directory. It also overrides `paths.source_directory` for this run only; the config file is not changed. |
| `--test` | flag | Reduced run for a quick check: the first position only and the first `movies._TEST_FRAMES` frames of its timeline, written to `Movies/Verifications/` instead of `Movies/`. No stage report is recorded, so a test run never replaces the record of a full one. |

The `--test` frame count is a module constant:

| Constant | Value |
|---|---|
| `friendchip.runners.movies._TEST_FRAMES` | 20 (frames of a `movies --test` run, from the start of its timeline) |

**Notifications.** A run's notification, when a service is on, carries its summary only; the
movies stay on disk ([[Command notify]]).

#### `tiff_source` modes

A movie reads one of two sources — the exported TIFFs (`Tiff/`) or the raw `.lif`/`.nd2` — and
either can have crop + stabilisation applied. Denoising is a TIFF-only option. The
`tiff_source` config value names the combination:

| Value | Source |
|---|---|
| `raw` | exported TIFFs, no transform |
| `crop_stab` | exported TIFFs with crop + stabilisation applied |
| `crop_stab_denoised` | crop/stab + the configured denoised set (TIFF only) |
| `lif_no_crop_stab` | straight from the `.lif`/`.nd2`, untransformed (not turned either) |
| `lif` | from the `.lif`/`.nd2` with crop + stabilisation applied |

**An image cut into chambers** ([[Configuration and the Webapp]], *Several chambers in one image*)
gives one movie per chamber under the sources that apply the crop. Under `raw` and
`lif_no_crop_stab` the frame is the whole image, so it gives one movie, `PosNN_…mp4`, whichever of
its chambers are selected. That movie draws every channel any of its chambers holds and names the
strains in its header only when all its chambers hold the same ones. Movies already in `Movies/`
under a chamber's name are left, and the run names them (`details.chamber_named_movies`): one an
earlier version drew from an uncropped source is a copy of the whole image and can be deleted.

An older config may still hold `lif_crop_stab_denoised`: `friendchip migrate` rewrites it to
`lif`, and an unmigrated config renders as `lif`.

- **Denoised frames** are read only by `crop_stab_denoised`: the set the *current*
  `denoising.method` + `denoising.params` write (`Denoised_images/<method>_<params>/`), never
  another method's. With no such set the run stops and says so (run denoising, or choose
  `crop_stab`) instead of drawing the raw frames under a denoising name. Denoising cuts the frames
  it writes and records the crop/stabilisation it cut them with: a position whose set was cut
  under other rectangles (or another turn) than the config holds now is refused by name ("run
  denoising again"), in the run, the preview and the range sampling alike, instead of drawing the
  old crop. A set from before denoising recorded its geometry is drawn as it is. `raw` and
  `crop_stab` always read `Tiff/`.
- **A LIF/ND2-direct movie** (`lif`, `lif_no_crop_stab`) is never denoised. `lif` is stabilised with the Tiff export's
  cached shifts when the position has been exported — the shifts the `crop_stab` movie and every
  analysis use — and on the fly from the file's Phase channel otherwise. Its pixels are the raw
  acquisition's, so it differs in intensity from a TIFF movie of an export written with contrast
  adjustment.
- **File names state the frames the movie holds:** `Pos01_1-10.mp4` per position, or
  `multipanel_1-10.mp4` for the one multipanel movie (its first and last frame), never the
  requested range (`--test` writes the first `movies._TEST_FRAMES` frames and is named for them).
- **A movie appears only when its render finished.** It is written to `<name>.tmp.mp4` and moved
  into place at the end, so a killed render leaves at most a `.tmp.mp4` beside an older complete
  movie, which the output check at the end of a `movies` run ignores (`movies` is not a stage, so
  there is no `friendchip verify movies`).

#### Channel colours come from `Metadata.txt`

The colour preset is **detected from the experiment's own sample sheet**, not typed in. A position
whose `Culture` column reads `Prototroph + Auxotroph` gets the `ProtAux` preset (GFP purple, mCherry
yellow) — or `AuxProt` (mCherry purple, GFP yellow) when the species cell puts the prototroph on
mCherry; `Auxotroph + Auxotroph` gets `AuxAux` or `AuxAuxSwapped`, so the first auxotroph by strain
name is yellow and the second indigo; a lone auxotroph is yellow on either channel; anything the
sheet does not describe keeps the neutral default (GFP green, mCherry red: *role not declared*).
Colour follows the cell type, never the fluorophore ([[Experiment Factors]]). `movies.py` resolves this **per position** and it takes priority over
`movies.colour_preset`, so a mixed plate is drawn correctly without a per-position setting.
Any fluorophores: a sheet declaring a YFP prototroph and an mScarlet auxotroph matches no preset,
and the tab then shows the sheet's own colours with no preset button lit. A channel is matched by
its **name**, never folded onto a colour family: YFP, CFP or any other "green" channel does not
take GFP's colour in the tab, nor RFP, tdTomato or any other "red" channel mCherry's.

**A reporter experiment keeps its fluorophore colours.** With
`acquisition.fluorescence_is_expression` on, the fluorescence measures one strain rather than
naming it, so the sheet's `Culture` role does not colour the movie: each channel takes
`movies.colour_preset` (by default GFP green, mCherry red), and the tab says so under the preset
buttons. A colour typed for a channel still applies.

**To override the sheet for one channel, type or pick its colour.** A preset button only sets
`movies.colour_preset`, which the sheet outranks wherever it describes the position; a colour set
in a channel's row is saved for that channel and outranks both.

Both the Movies tab and Growth Visualization's **Cell types** show the detected preset with a line
saying where it came from, so the control describes what the renderer draws. The detected value is
never written into `friendchip_config.json`: a derived value stored in the config would freeze, and
a later correction to `Metadata.txt` would then be silently ignored. Pick a preset explicitly to
override it wherever the sheet says nothing.

**No config key replaces the sheet per position.** `movies.treatment_by_position`, a hand-written
map of position to preset name that an older config may hold, is retired: the renderer no longer
reads it, a run that meets it says so in a log warning and colours each position from the sheet,
and `friendchip migrate` drops it. To colour a channel differently from the sheet, type its colour
in the channel's row.

**The header** at the top of each frame is the experiment name, then the position (`Pos01`),
then, in a one-position movie, the strains the position holds, exactly as the sample sheet's
`Species` column names them (`E. coli Strain A-GFP + E. coli Strain B-mCherry`). A multipanel
panel's header has no strain line, only the experiment name and the position. A sheet without
`Species` falls back to the cell types, by preset: `Prototroph + Auxotroph` for `ProtAux`,
`Prototroph-mCherry + Auxotroph-GFP` for `AuxProt`, `Auxotroph + Auxotroph` for both auxotroph
presets (any other preset adds no line). That line is drawn only for a position the sheet's
`Culture` column declares a co-culture or, where the sheet has no culture information, one with
two fluorescence channels selected; otherwise the header shows the position alone. The text is drawn in
DejaVu Sans, so Greek letters and other Unicode show as written. A line wider than the frame is
drawn smaller instead of being clipped.

**Phase is off by default**: a channel with no entry in `movies.channels` renders with the
preset's colour, fluorescence on, phase-contrast **off** — exactly what the Movies tab shows on
load. A white phase underlay, by additive compositing, clips large areas to pure white, so it is
not on unless you ask for it. Tick the Phase checkbox (a dim grey like `#808080` composites better
than white) to layer phase under the fluorescence; a phase-only channel selection renders phase.

**A channel colour is saved only when you set it.** A channel left at its preset's colour stores
none, so every position is drawn in its own preset — a plate mixing ProtAux and AuxProt positions
renders each correctly. (A colour saved for every channel would freeze one table over every
position, so a saved colour equal to the preset's, as an older config may hold, is dropped on the
next save.)
The tab and the config use the renderer's preset names (`ProtAux`, `AuxProt`, `AuxAux`,
`AuxAuxSwapped`, `default`);
`friendchip migrate` rewrites an older config's `P+A` / `A+A` / `custom`. A preset name in
`movies.colour_preset` is matched in any case (`protaux` is
`ProtAux`); one the renderer does not know is named in a log warning and drawn as `default`.

#### A monoculture position is rendered with its own channels only

In `movies` (every layout and source), each position's channel set is filtered by the sample
sheet: a fluorescence channel the sheet declares holds no strain at that position is not rendered,
even if its TIFFs are on disk (a tree exported by an older `bio2tiff`, before it applied the same
rule). Otherwise a monoculture chamber would carry a panel of bleed-through for the absent strain.
`friendchip cleanup --config <exp> --apply` removes those leftover TIFF directories.

#### Channel opacity, and any CSS colour

Each channel row carries a **colour** and an **opacity slider**, saved as
`movies.channels.<Channel>.{colour, opacity}`.

The colour takes **any CSS form**: `#RGB`, `#RGBA`, `#RRGGBB`, `#RRGGBBAA`, `rgb()`/`rgba()`,
`hsl()`/`hsla()`, `hwb()`, or a name like `white`. The swatch beside the text field sets the hue
only — `<input type="color">` has no alpha in the HTML spec — so the text field is the one that is
saved, and re-picking a hue keeps whatever alpha you had typed. `transparent` is accepted too. The
field is checked by the renderer's own parser, not the browser's, which reads more: a value the
movies cannot read, such as `oklch(...)` or `color(srgb ...)`, gets a warning border, and the
swatch's colour is saved instead, rather than the channel silently becoming white. The renderer's
parser also takes a bare 6- or 8-digit hex body without the `#`; in a hand-edited config, a
`movies.channels.<Channel>.colour` it cannot read is drawn **opaque white**, with one log warning
per value.

**`natural` draws the channel as it is** — no tint, and the global **Boost factor** left off for
that channel alone. It is what makes `Phase + GFP + mCherry` = *natural + green + red* possible.
It is **not** the same as picking white: white is still multiplied by the boost, and cancelling
that by hand with an opacity of 1/boost goes stale the moment the boost changes. Opacity still
applies, so a natural channel at 40% is an ordinary underlay. The colour controls are disabled
while it is on, because the colour is not used.

**Opacity (0–100%) multiplies whatever alpha the colour itself carries**, the way a layer opacity
composes with a semi-transparent fill anywhere else: `rgba(255,0,0,0.5)` at 50% renders at 25%. It
defaults to 100%, so a config that sets no opacity renders byte-identically to one without the
control.

**Why it exists:** `boost_factor` is the *global* intensity knob and moves every channel at once,
so without these controls a natural — unboosted, untinted — Phase-only movie is impossible: Phase
is already `#FFFFFF` in every preset, and the render still multiplies by the default 1.4 and clips
the highlights. Phase alone at 100% opacity with **Boost factor 1.0** is the input image untinted and unboosted:
only the per-frame contrast stretch every channel gets is left (each frame stretched between its
0.001 and 99.9 percentiles, measured for Phase on the central third of each axis, then gamma 0.6
for Phase), inside the padded frame with its header and overlay text. And turning a single faint
channel down does not move every other channel with it.

#### A dim channel: display range and blur

By default each fluorescence frame is stretched between its own darkest and brightest pixels.
That suits a bright strain label, but a dim reporter, only tens of counts above the background, comes
out hazy and speckled: the background lands at mid-grey and its pixel noise fills the
picture. Opacity and Boost factor cannot help, because they scale signal and background together.
A channel with no signal at all is also stretched to full brightness, so it looks as bright as one
that is expressing.

Each fluorescence row therefore has more controls, saved as
`movies.channels.<Channel>.{display_min, display_max, range_unit, smooth_px}`:

- **Range** (`display_min`–`display_max`): at or below the min is black, at or above the max is full
  colour, and the same mapping is applied to every frame and position. The background stays black, a
  dark channel stays dark, and brightness can be compared over time and between positions. Both
  blank (the default) is the per-frame stretch, unchanged. A half-set or inverted range cannot be
  drawn: the field is marked, and the movie falls back to the per-frame stretch with a log warning.
- **Unit** (`range_unit`, beside the range): what the two numbers are in. **counts** (the
  unit when the key is absent, so a config written before it reads as it always did): raw counts
  for an image, counts above the paint background for cells. **pct**: percentiles, 0 to 100, of the
  experiment's own readings, turned into counts once per run (see *A range in percentiles* below).
  The two fields say which, in their tooltip and placeholder.
- **Blur** (`smooth_px`, default 0): a Gaussian blur of that many pixels before the mapping. 1–2 px
  calms a dim channel's speckle and keeps the cells.

Phase keeps its own stretch, and none of these controls applies to it. To choose the numbers in
counts, read the counts the preview lists under the image for the frame it drew (1st percentile,
median and 99.9th percentile, after the blur): put the min near the background and the max near the
bright cells. A low percentile is not the background in general, because it moves with how much of
the frame the cells cover. That is why these numbers are shown for you to choose from and never
written into the config for you.

#### A range in percentiles

With the unit set to **pct**, `display_min` and `display_max` are percentiles (0 ≤ min < max ≤ 100)
of every reading for that channel across **the whole experiment**: every analysed position (the
pipeline's selection, chambers included) plus any other the movie's own selection names. Not just
the positions this movie renders, so movies rendered apart (the no-drug positions in one run, the
drug positions in another) map the same counts and compare side by side:

- a **cell** paint: every cell reading (the reporter mean minus the chosen paint background) in
  every lineage table of those positions, every split and every frame;
- an **image** paint: a sample of the pixels the movie draws. `IMAGE_RANGE_FRAMES` frames per
  position, evenly spaced over its frames, through the same crop/stabilisation and blur as the
  movie, keeping `IMAGE_RANGE_PIXELS_PER_FRAME` pixels of each by a regular stride. A position the
  movie refuses to draw (its crop/stabilisation refused, or the denoised set of any channel drawn
  there cut under other rectangles) is not sampled.

At most `RANGE_MAX_READINGS` readings are kept per channel (a regular stride over them). The
percentiles are turned into counts **once per run**, before any frame is drawn, so the movie still
maps one fixed range on every frame and position; a `--test` run resolves them over the same
positions as the full run, so its test movie looks like the full one. The run's log names the
counts each range came to ("GFP range = 189 to 2,627 counts above the gap background (the 99th and
99.9th percentiles of … readings …)"), and the stage report keeps them under
`details.display_ranges` (per channel: `unit`, `paint`, `background`, `percentiles`, `counts`,
`readings`, `sampled`, and a `reason` when unresolved). A cell-painted frame carries them too:
"GFP cells: mean - gap background, range 189-2,627 counts (99th-99.9th pct)".

A range that cannot be resolved (no reading at all, or two percentiles that come to the same
count) is drawn as an unset one and says why: an image is stretched per frame, with a log warning;
a cell paint is refused ("cell paint refused (percentile range unresolved)"). A **lif** source with
an **image** paint is sampled from the TIFF export; if that export was rescaled (digitizer bits or
contrast) its counts are not the raw file's, so the range is left unresolved and the log says so.

**How to choose.** Switching a row to **pct** with the fields empty proposes 99 and 99.9: the bright
tail drawn, the dim bulk left dark. A fixed percentile cannot know which cells are off, so check it
on the histogram the preview draws under the row: put the min where the dark bulk ends, and the max
inside the bright tail, so a few of the brightest cells saturate and the rest keep their shading.

| Constant | Value |
|---|---|
| `friendchip.runners.movies.IMAGE_RANGE_FRAMES` | 8 frames per position |
| `friendchip.runners.movies.IMAGE_RANGE_PIXELS_PER_FRAME` | 20000 pixels per sampled frame |
| `friendchip.runners.movies.RANGE_MAX_READINGS` | 2000000 readings per channel |
| `friendchip.runners.movies.RANGE_HISTOGRAM_BINS` | 48 bins in the preview's histogram |
| `friendchip.runners.movies.RANGE_QUANTILE_STEPS` | 1000 (the quantile table a dragged line reads its percentile off: every 0.1 %) |

#### A reporter painted per cell

On an experiment whose fluorescence is a measurement
(`acquisition.fluorescence_is_expression`), the quantity lineage measures for each tracked cell is
its mean intensity minus a background, not the image. A fluorescence row's **Paint** control
(`movies.channels.<Channel>.paint`) chooses what the movie draws for that channel:

- **image** (the default): the frame's pixels, through the range and blur above.
- **cells**: each tracked cell filled with its reporter mean minus a background, read from the
  lineage table that lineage wrote; no pixel is re-measured. The background is
  `movies.channels.<Channel>.paint_background`: **gap** (the default; the median of the pixels
  between the cells inside the crop), **outside** (the frame beyond the crop rectangle), **local**
  (per cell, the cell-free pixels around it, which follows a field that varies across the chamber)
  or **band** (per cell, the cell-free pixels at its depth across the chamber, which follows a field
  that varies along the chamber without taking in a bright cluster's own light).
  Which one is drawn is named on every frame ("GFP cells: mean - gap background"), because they
  differ and none is settled as the right one.

In cell mode the **Range** is in counts *above the background* (a few to a few tens of counts for a
dim reporter), not raw counts, or in percentiles of every cell reading (above), and it is required:
the same fixed mapping is used on every frame and position, never a per-frame stretch, so a chamber
with no expression stays dark. The blur does not apply. The preview then lists the frame's cell
readings (1st percentile, median, 99.9th percentile) instead of its raw counts, and draws the
experiment's cell readings under the row, to choose the range from.

Each mask label is a track id in the lineage label stack (`tracking_strack.h5`), and its reading is
the table row with that track id at that frame (after the jump gate, the row's original track id).
A cell the table has no reading for (a frame the reporter was not taken on, a cell with no row) is
drawn in a neutral grey, and so is the whole of a frame no lineage table holds (outside every
split), with "no lineage table" on the frame. The movie's log line counts both.

Cells needs, for that channel: the expression mode on and the channel one of its reporters; a range;
a source in the masks' geometry (**crop_stab**, **crop_stab_denoised** or **lif**, since segmentation
saw the cropped frame); a lineage run whose table holds the reporter's columns, with absolute frame
numbers; and masks the size of the movie's frame. Where any of these is missing the channel is drawn
as its **image**, each frame stretched on its own (the range, set in counts above the background,
would turn every raw pixel full colour), and the movie says so on every frame ("GFP: cell paint
refused (no display range)"), in the log and in the preview's notes with the full reason. It never
falls back in silence. The run's report names the channels it did paint per cell, over every movie
it wrote (`details.cell_painted_channels`, empty when none), which is what `friendchip status`
judges the movie's reads by.

#### The preview panel

The Movies tab draws **one composited frame** beside the channel rows: the selected channels
overlaid, crop/stabilisation applied when the source asks for it, at the real colour, opacity
and boost. Pick a position; any edit in the section redraws it.

There is no frame picker. The panel answers "what will the colours look like", and the frame is
not that question — it takes one from the middle of the range the selected channels share (frame
1 of a microfluidics acquisition is usually an empty chamber) and names it under the image. The
image itself is the raw or crop/stabilised TIFF according to the **Source** and **Processing**
dropdowns, the same way the Crop/Stab tab shows one frame per position. A position the movie
refuses to draw under its crop/stabilisation (rectangles that overlap or reach past the frame, a
turned image with no crop, a denoised set cut under other rectangles) is not previewed either: the
panel shows the movie's own refusal in place of a frame.

It previews the **live** settings, including edits the tab has not auto-saved yet, and it is
composited by the server through the renderer's own `_resolve_active_channels()` /
`_position_render_channels()` (each position's colours from the sheet, as in the movie) /
`_normalise_frame()` / `_compose_rgb()` — not a separate approximation, which is the only reason
it can be trusted as a proxy for the movie. It therefore also *reports what it drew*
under the image ("Frame 123 · Phase #FFFFFF66 · GFP #4D4DB3 · …", with `natural` in place of the
colour for a natural channel), which is how the phase-off default and a
colour preset detected from `Metadata.txt` become visible without rendering a movie first. For
each fluorescence channel it also lists that frame's counts, in the units a display range is set in.

Under each fluorescence row with a range, the preview draws the **experiment's readings** for that
channel, the ones the range is set against (*A range in percentiles*, above; also for a range in
counts): a small histogram on a log axis, `RANGE_HISTOGRAM_BINS` bins over the positive readings, bar
height the square root of the count so the bright tail shows beside the dim bulk, the min and max
drawn as lines labelled with their counts. The line under it says how many readings there are, how
many are at or below 0 (off a log axis), and the counts the range maps, or why a range in
percentiles could not be resolved. The readings are resolved exactly as the run resolves them and
kept between redraws, so typing a new percentile re-reads nothing; the first preview of an image
paint reads its sample of frames from every position, a few seconds over a network share.

**Set the range on the histogram.** Drag the min or max line (or click: the nearer line moves
there); the Range fields follow as you drag, and the range is saved and the preview redrawn when
you let go. Hovering shows the count under the pointer and the share of readings below it. In
percentiles the field takes the percentile of the experiment's readings at that count, read off a
table of `RANGE_QUANTILE_STEPS` + 1 quantiles the preview sends, so to 0.1 %; in counts, the count.
A line stays on its side of the other. Each line takes keyboard focus (Tab): ←/→ move it by 0.1 %
in percentiles or by 1 % of the axis in counts, ten times that with Shift.

Nothing to draw is a stated reason ("No channel is enabled", "no enabled channel has images
yet"), never a blank panel.

**Cost:** about a third of a second for the first frame of a position, then a few milliseconds
for any change to colour, opacity or boost — the frame read and its normalisation are cached, and
only the composite re-runs.

#### Frame identity — which frames go together

Frames are matched by the **absolute frame number** in their filenames, never by their place in a
listing:

- **Composite (one position, several channels):** a frame is drawn only where every selected channel
  has it; a frame missing from any channel is skipped and the count logged.
- **Multipanel (several positions):** the movie spans every frame any position has, each panel shows
  the same frame number, and a position with no image at that frame is a blank panel labelled
  *no image at this frame*.
- **`frame_range`** is an inclusive range of frame numbers, read only from a TIFF source and only
  with `use_split_ranges` **off** (default on). With it on, `frame_range` is ignored and
  the movie spans every frame. A bound that is not on disk is not reinterpreted as a file index; a
  range that misses the acquisition writes no movie and the run says so. `--test` renders the
  first `movies._TEST_FRAMES` frames of the selection.
- A listing whose filenames carry no numbers falls back to positional order.

#### Timelapse labels — the condition overlay

Every movie is **one continuous file per position** (or the one multipanel file), never cut at a
medium switch. With `movies.use_split_ranges` on (default on) each frame carries a
`Condition:` overlay naming the medium it is in; with it off no overlay is drawn, on either source.
`movies.timelapse_labels` (Movies tab → **Timelapse labels**) is where that timeline comes from:

| Field | Meaning |
|---|---|
| Condition | the label drawn on the frame (`baseline`, `starved`, …) |
| Starts at frame | the frame the medium **changed at the bench** |

Only a start frame is given: each condition runs until the next one begins, and the first is pulled
back to frame 1, so the timeline covers every acquired frame by construction and **cannot express a
gap**. That is deliberate — a frame with no label would read as a missing medium rather than an
undeclared one.

**This is not `splits.split_ranges`, and the difference matters.** The splits are the *analysis*
window: which frames are steady-state enough to pool, so they are often **inset** past the transient
that follows a medium switch (see
[[Analysis Growth Over Time]] → *Reading a split that follows a medium
switch*). Insetting is correct for statistics and wrong for a movie — the cells are still in the new
medium during those frames, they are merely not being counted.

Leave the table empty and the labels fall back to a contiguous reading of the analysis splits, which
is right whenever nothing is inset. **Once you inset a split, set this explicitly**, or the overlay
will name the switch at the analysis start rather than when it happened. With neither labels nor
splits there is no overlay, and a TIFF-source movie still spans every frame (a raw-file source
always reads `movies.lif_frame_range`).

#### Encoder (`gpu_encode`)

Movies encode on the **GPU** by default. The `movies.gpu_encode` config value (Movies tab →
**Encoder**) picks the video encoder:

| Value | Encoder |
|---|---|
| `auto` (default) | GPU (ffmpeg NVENC, `h264_nvenc`) when a real-encode probe succeeds; CPU otherwise |
| `gpu` | Force GPU NVENC; falls back to CPU if NVENC is unavailable (never errors) |
| `cpu` | Force the CPU software encoder (`libx264` through `ffmpeg`; OpenCV `mp4v` only when `ffmpeg` is missing) |

The GPU encode runs on the card's dedicated NVENC block via the `ffmpeg` binary — OpenCV's `mp4v` is
only the last CPU fallback (conda-forge opencv ships no CUDA backend). NVENC needs frames ≥ ~160 px per side; smaller
clips fall back to CPU automatically, and concurrent GPU encode sessions are capped for safety.

**It governs every MP4 FriendChip writes**, not just this command: `movies`, `optical_flow`,
`growth_movies`, `growth_radius_movies` and `single_track_movie` all encode through the same door.
The encoder degrades rather than fails, so an encoder that fell back to the CPU still writes the
movie; the only symptom is an idle GPU.

**Growth movies are fixed at 5 fps** regardless of `movies.fps`. That is deliberate — a
growth-rate movie is read frame by frame — but it means `movies.fps` and `movies.quality` govern
this command's movies and not the others. `growth_movies`, `growth_radius_movies` and
`single-track-movie` all encode at a fixed 5 fps and quality 100, and `optical_flow`'s flow movie
is fixed at 5 fps and quality 100 too; of the `movies` encoding settings, only `movies.gpu_encode`
reaches them.

**A failed encode leaves the previous movie in place, and does not count as a success.** The
encoder writes atomically, so a broken re-render cannot destroy a good file — which is right for
the artifact, but a stage that only saw a file on disk would report it as written:
`single_track_movie` would say *"Wrote single-track movie"* at rc=0 over an older MP4, and
`growth_radius_movies` would record the new resume fingerprint against the old one. Both
therefore ask the encoder whether **this attempt** produced the file. So a re-render that fails is an explicit failure (`rc=1`, the lost movie named in
`details.movies_lost`, no entry in the condition's manifest), and the movie you already had is still
there. An NVENC encode that dies part-way is retried once on the CPU encoder inside the encoder door,
for every runner that encodes PNG frames; a CPU encode that fails is not retried. A frame PNG the
encoder cannot read fails the encode the same way (named in the log, nothing written, no retry):
it is never skipped, so a movie is never published a frame short.

**`growth_movies` and a movie that lost a frame.** `growth_movies` reads the encoder's answer
too: a failed encode or a frame that failed to render is a named failure of that movie (`rc=1`, no
resume record, the older file untouched), never a warning followed by a shorter movie, and
`verify` does not count a movie the directory's `_movies_manifest.json` does not name. With
splits declared, `growth_movies` renders only the splits `splits.split_ranges` names: the tracking
folder of a split removed or renamed since (tracking leaves it on disk) is named in the stage
message (`Not rendered: … tracking folder(s) of splits splits.split_ranges does not declare`) and
in `stale_split_folders`, never rendered. A lineage table built with `lineage.skip_cell_props` on has
no growth rate (the rate is fitted from each cell's area), so `growth_movies` and
`growth_radius_movies` refuse it before writing anything: rc=1, naming the table and the setting,
and their `--verify` fails the same way; a `growth_radius_movies` run with `skip_movies` set reads no
table and is not refused. A split
whose two channels cannot be put on one timeline (no frame in common, different frame sizes) is
a named failure the same way: the record of that position's growth and unfiltered movies is
dropped, so the older files left beside it are not counted as current. A
`growth_radius_movies` condition that lost a frame is not encoded and fails its position, like the
rest; a condition whose span holds nothing to draw is a named skip (`rc=0`). The partner movies'
smoothing does not run across a split boundary (track ids repeat per split); a movie drawn by an
older FriendChip version keeps its old colours until re-rendered with `--force`. Smoothing also stops at a
jump-gate step (a track cut at a real area jump keeps its label), in the growth and the partner movies alike. Their brightness window is per
(position, split), shared by that split's conditions, as the `growth_movies` window is; a window over
the whole position would draw a slow split dark.

#### Quality, the raw-file frame range and the multipanel grid

All on the webapp's Movies page, or in the `movies` section of the config file:

| Key | Default | Effect |
|---|---|---|
| `movies.positions` | `[]` | The positions this tool renders, its own selection; blank = the pipeline's position selection. Both empty stops the run. An image cut into chambers renders as its chambers under a `tiff_source` that applies the crop (`crop_stab`, `crop_stab_denoised`, `lif`), and as one movie of the whole image, under the image's name, under one that does not (`raw`, `lif_no_crop_stab`); the Movies tab draws a box for each chamber after its image's, and every chamber ticked is saved as the image's name (see [[Configuration and the Webapp]], *Several chambers in one image*) |
| `movies.layout` | `single` | `single`: one movie per position. `multipanel`: every position tiled into one movie. Any other value renders as `single` |
| `movies.fps` | `30` | Playback frames per second of this command's movies; blank or 0 reads as 30 |
| `movies.boost_factor` | `1.4` | Brightness multiplier for every channel not set to `natural`; 1.0 = none. A hand-set 0 is honoured |
| `movies.use_split_ranges` | `true` | On: the `Condition:` overlay is drawn and a TIFF-source movie spans every frame. Off: no overlay, and `frame_range` chooses a TIFF-source movie's frames |
| `movies.frame_range` | `null` | `[start, end]`, inclusive frame numbers for a TIFF source, read only with `use_split_ranges` off; an `end` of `0` runs to the last frame (the webapp saves a blank end so, and a blank start as `1`); blank = every frame. The webapp refuses to save, or preview, a range that starts below 1, ends below its start or holds a value that is not a whole frame number, and says which |
| `movies.dark_background` | `true` | On: the band around the image, which carries the header and the frame number, is black with light text. Off: white with dark text, for print. The image is drawn the same either way, so the tab's preview does not change. An empty multipanel slot takes the band's colour; a panel with no image at a frame keeps a black image area. Movies tab: *Dark background around the image* |
| `movies.quality` | `100` | Encoding quality, 0–100. It maps linearly onto the encoder's constant-quality scale: 100 is 18 (visually near-lossless), 0 is 51 (the encoder's lowest). Higher means larger files |
| `movies.lif_frame_range` | `null` | `[start, end]`, the frames read from the raw `.lif`/`.nd2` in the two raw-file `tiff_source` modes; an `end` of `0` runs to the last frame (the webapp saves a blank end so, and a blank start as `1`); blank = every frame. The webapp refuses to save, or preview, a range that starts below 1, ends below its start or holds a value that is not a whole frame number, and says which. The TIFF modes use `frame_range` instead |
| `movies.multipanel_rows` | `null` | Rows of the grid when `movies.layout` is `multipanel`; blank = chosen from the number of panels (so is 0 in the config file; the webapp saves a typed 0 as 1 and says so) |
| `movies.multipanel_cols` | `null` | Columns of that grid; blank = chosen from the number of panels (0 as for rows) |
| `movies.multipanel_assignments` | `null` | Which position fills each grid slot, a list in row-major order (`["Pos01", "", "Pos03", …]`); an empty entry is a panel in the band's colour (`movies.dark_background`). Blank = the selected positions in order. A slot naming an image since cut into chambers keeps drawing that image whole, uncut, as before the cut, until you name its chambers in the slots; no panel is added for the chambers no slot names, and the run says which image it drew uncut. The Movies tab offers the chambers in the image's place, and the image's first Add chamber gives a slot naming it to chamber 1. Under `raw`, which applies no crop, a slot naming a chamber draws its whole image, and a second slot of the same image is left empty; the run says both. A run whose movie draws a slot blank (a position with no frames, none in the movie's range, or one outside the movie's positions) still writes the movie, and warns once naming the slot and the position in the log, the progress messages, the summary and `details.multipanel_blank_slots` (`slot`, `position`, `chambers`, `message`); with this key blank, a slot is a grid panel in order, and a selected position with no frames, left out of the grid, is named the same way with `slot` empty (`null`). A `--test` run draws a cut image only where it kept one of its chambers, and names none of the slots of the positions it leaves out |

The multipanel layout is a TIFF-mode feature: the two raw-file modes always write one movie per
position.

#### Result and exit code

A position with no TIFFs, no frame in the requested range, or (raw-file modes) no source file or
no matching channel is a **named skip**: the run still exits 0 as long as one movie was written,
and its message says `wrote N video(s) … (M position(s) skipped)` (`N LIF video(s)` for a raw-file
source). It exits 1 when no movie was written at all, or when a render failed (after the CPU retry
when the GPU encoder was in play) or, on a `crop_stab`, `crop_stab_denoised` or `lif` source, a
position's crop/stabilisation rectangles overlap or leave the frame, or its image is turned with no
crop rectangle (the empty corners would be drawn as a mirror of the picture), or, on
`crop_stab_denoised`, its denoised set was cut under other rectangles than now; the position is
named in `details.errors`. On a `lif` source the frame the rectangles must lie inside is the Tiff
export's, or, with no export, the raw file's frame size as its metadata states it. In the
multipanel layout such a position is left out of the grid and
the other panels are drawn; a slot naming it is drawn blank, saying why. The message then adds
`— K failed with errors (Pos02, …; see details.errors)`, naming each position that failed
(`multipanel` when the grid's own render failed), and the skip count includes those failures. From the command line a
full run records a stage report, which `friendchip batch movies` reads as its done signal;
`--test` records none.

A selected channel a written movie has no frames for is drawn without, and named: the run warns
once in the log and the progress messages, adds *GFP not drawn at Pos01: …* with why to the
summary, and lists it in `details.channels_not_drawn` (position → channels). The exit code stays
0. On `crop_stab_denoised` the usual cause is a reporter under
`acquisition.fluorescence_is_expression`, which denoising never reaches; `crop_stab` draws it from
the exported TIFFs. On a raw-file source it is a channel the file does not hold. A channel the
sample sheet declares absent at a position is left out on purpose and not named.

### `single-track-movie`

```bash
pixi run -e bioio friendchip single-track-movie --source-dir /path/to/experiment
pixi run -e bioio friendchip single-track-movie --source-dir /path/to/experiment \
    --channel mCherry --pos Pos03 --split starvedDrug --track-id 1392 --max-frames 200
```

Renders a two-panel MP4 for **one tracked cell**: a log₂(area)-vs-time plot beside the highlighted
cell in the frame. By default it auto-selects the highest-growth eligible track. Output goes to
`Movies/single_track/`.

**Inputs.** For each position it reads the channel's lineage directory,
`Tracking/PosNN/<Channel>/lineage/` (with splits declared, each split's `lineage/splits/<split>/`; on a
tree tracked once per split, `<Channel>/<split>/lineage/`): the table `track_output_strack_updated.csv`
(written by `growth_analysis`), else `track_output_strack.csv` (from `lineage` alone), and the label
stack `tracking_strack.h5` beside it. An `_updated` table fitted from an earlier lineage table (one
left from before a re-track) is ignored, and named in the log: its ids name other cells of the stack.
Nothing there is written. With no `Tracking/` directory the command stops with *Run tracking + lineage first*; a lineage directory missing the stack or both
tables is skipped with a warning. The `lineage`-only table has no growth-rate columns: when no
scanned table has them, tracks are ranked by the fitted slope; when another scanned table has them,
the tracks from the `lineage`-only table have no score and drop out (below).

| Flag | Type | Default | What it does |
|---|---|---|---|
| `--config <path>` | path | `<source-dir>/friendchip_config.json` | The experiment's config; with neither flag, `friendchip_config.json` in the directory `friendchip` runs in (under `pixi run`, the FriendChip checkout: [[CLI Common Flags]]). |
| `--source-dir <path>` | path | — | Experiment directory. It also overrides `paths.source_directory` for this run only; the config file is not changed. |
| `--channel <name>` | string | `mCherry` | The channel folder to pick the track from. The default is that fixed folder name, not a role read from the config. `gfp`, `mcherry`, `mch` and `phase` (any case) are read as `GFP`, `mCherry` and `Phase`; any other name is used as typed, so on an experiment whose channels are named otherwise pass it, or the default scans no dataset. |
| `--pos <name>` | string | auto | Restrict to a position (e.g. `Pos03`). |
| `--split <name>` | string | every split | Restrict to one split (e.g. `starvedDrug`). Leaving this unset scans them all, each on its own, and the winner carries its split into the message and the output filename (below). A pinned split is found even where the position also has a root `lineage/`, and is matched as a split token, so the token in an output filename works too. A name no split has is a refusal, not a fallback; so is a split on a channel tracked over the whole movie that is never cut per split (below). |
| `--track-id <int>` | int | auto | Render this trackID instead of auto-selecting. It must still pass `--min-frames` / `--max-frames` (10 to 20 finite-area frames unless you change them, so raise `--max-frames` for a longer track); otherwise the run stops with the same *No `<channel>` track with `<min>`-`<max>` finite-area frames found* as when the id does not exist. A track outside the growth bounds, or with no score on the chosen rung, stops it with *No `<channel>` track passed the growth-rate thresholds*. Where several scanned positions or splits hold the id, the best-scoring one is drawn, so give `--pos` and `--split`. |
| `--min-frames <int>` | int | `10` | Fewest finite-area frames a track may have. |
| `--max-frames <int>` | int | `20` | Most finite-area frames a track may have. |
| `--min-growth-rate <float>` | float | none | Keep only tracks whose growth score is at least this, in the score's own unit (see *How a track is ranked*). |
| `--max-growth-rate <float>` | float | none | Keep only tracks whose growth score is at most this, in the same unit. |
| `--time-between-images-min <float>` | float | config | Frame interval (minutes) for the time axis and the fitted-slope score; unset reads `growth_analysis.time_between_images_min` from the config. |
| `--multi-track` | flag | off | Draw the three-track figure instead of a movie (below). |
| `--min-shared-frames <int>` | int | `20` | `--multi-track`: frames all three tracks must have in common. |
| `--length-weight <float>` | float | `0.3` | `--multi-track`: the weight W of track length against growth contrast, 0 to 1. |
| `--test` | flag | — | Reduced run: one position (`--pos` when given, else the first), written to `Movies/single_track/Verifications/` instead of `Movies/single_track/`. |

`--min-frames` and `--max-frames` default to 10 and 20 for the movie; with `--multi-track` they default
to `--min-shared-frames` and no limit. `--track-id` cannot be combined with `--multi-track`.

#### How a track is ranked

Each eligible track gets one **growth score**, from the first rung of this ladder that **any**
scanned track has a value for. The rung is chosen once for the whole run, never per track, and a
track with no value on it drops out:

1. the median of the track's `growth_rate_perHour` (ln per hour);
2. else the median of its `growth_rate_sliding_window` (ln per hour);
3. else the least-squares slope of log₂(area) on time, `log2_area_slope_per_hour` (doublings per
   hour: the same growth reads 1/ln 2 ≈ 1.44 times larger than in ln per hour).

The first two come from `growth_analysis`'s table; a run that only has the `lineage` table lands on
the third. `--min-growth-rate` / `--max-growth-rate` compare against the score in the chosen rung's
unit: on the slope rung, multiply a bound written in ln per hour by 1.44. The rung's name
and the score are printed in the *Selected …* message and in each frame's title. The highest score
wins; ties go to the longer track, then the position, split and trackID.

#### On a split experiment, every split is searched

**Every** declared split is scanned, the winner's split is named in the run message and the
output filename carries it last: `Pos03_mCherry_track1392_log_area_movie_starveddrug.mp4` (the sanitised,
lower-case split token, the same one every split-aware output uses). An experiment with no split
declared keeps the bare name.

Splits are tracked as one movie and `growth_analysis` then cuts each one out of it, into
`lineage/splits/<split>/`; those cuts are what is scanned, so no track is scored or drawn across a
medium switch. A cell alive on both sides of a switch is in both cuts, with a score in each: name the
split when you name the track. A split with no current cut stops the command before anything is
written, `--track-id` and `--multi-track` included:

```
split cut(s) not readable: Pos03/mCherry/starvedDrug: not cut yet: run growth_analysis
```

A split moved in the config since it was cut, or cut from a lineage table rebuilt since, is refused
the same way, with the stage to re-run. One `growth_analysis.selected_splits` leaves out, so never
cut, is skipped and named in the log.

On such a tree, a channel `growth_analysis` does not read (Phase, when it is tracked beside the
strains) is never cut per split. There the whole movie is scanned, the output has the bare name, and the log says that a
track may run across a medium switch. `--split` on such a channel is refused, saying so.

An older tree, tracked once per split, has a `lineage/` in each split's folder, and there **a trackID
only identifies a cell together with its split**: every split is scanned. If such a position also has
a root `lineage/` directory, that is the whole run and the splits are not scanned as well (they would
offer the same cell twice), unless `--split` names one: a pinned split is read from its own
directory, root or not. An unreadable split directory is named in the log and skipped on its
own; it does not take the rest of the position with it.

#### A renumbered track is found by its stack label

The jump gate renumbers a post-jump segment in the table and leaves the original id in the label
stack. The movie highlights the stack's id (`source_trackID`), the same rule the growth movies use;
`--track-id` still names the table's id. A run whose mask is found on no frame at all ends `rc=1`
(the movie is still written) instead of reporting success.

#### Three-track figure (`--multi-track`)

```bash
pixi run -e bioio friendchip single-track-movie --source-dir /path/to/experiment \
    --multi-track --pos Pos03 --split starvedDrug --min-shared-frames 30
```

Three contrasting tracks (a slow, a middle and a fast grower) that coexist long enough to compare, for a
figure. No movie is made. The tracks come from **one position × channel × split** (a trackID is only unique
within one split, so datasets are searched one at a time and never pooled; with no `--pos`/`--split` the
dataset whose triple scores best is used).

1. Eligible tracks have at least `--min-shared-frames` finite-area frames (and any `--min-frames`,
   `--max-frames` and growth-rate bounds), and a growth score from the same ladder as the movie
   (*How a track is ranked*), its rung chosen per dataset rather than once for the run.
2. The eligible tracks are cut into growth terciles by rank, and the 20 longest of each are pooled (60).
3. Every triple of the pool that has at least `--min-shared-frames` frames in common is scored
   `(1 - W) * spread + W * length`, with W = `--length-weight`. `spread` = 2 × the smaller gap between the
   triple's sorted scores ÷ the growth range of all eligible tracks (1 = evenly spaced across the whole range);
   `length` = the triple's mean track length scaled 0-1 over the eligible tracks. Ties break on the trackIDs,
   so a rerun gives the same three. The message names the tracks, scores, shared frames and the score.

Written to `Movies/single_track/` (`Verifications/` with `--test`), the split last:

| File | Shows |
|---|---|
| `Pos03_mCherry_tracksA_B_C_log_area_starveddrug.png` | log₂(area) against time: each track a thin raw line under a thick centred rolling mean (5 rows). The axis is **log base 2** (one unit = one doubling); FriendChip's growth rates are ln. |
| `…_tracksA_B_C_initial_frameN_starveddrug.png` | the lineage stack slice at the latest of the three first frames, the cells filled blue / orange / green (slowest to fastest, as in the plot) |
| `…_tracksA_B_C_final_frameM_starveddrug.png` | the same at the earliest of the three last frames |

When no three tracks qualify the command exits with rc=1 and says why (too few long tracks, no three sharing
enough frames); it never writes an empty figure. A lineage table built with `lineage.skip_cell_props` on has no
area to score or draw a track by, so both modes refuse it before writing anything: rc=1, naming the table and
the setting. Each cell is found in the stack by its label id, so a track the
jump gate renumbered is still drawn.
