# Commands: `movies` and `single-track-movie`

Two commands that make videos. Neither is a pipeline stage: you run each one when you want a video.

## When to use it

- **`movies`** makes videos of an experiment for a talk or a visual check: one movie per position, or
  one multipanel movie of several positions. They go to `Movies/`.
- **`single-track-movie`** shows how one cell grows, for example its exponential elongation or one
  division. The video goes to `Movies/single_track/`.

## Do this

**A timelapse movie (`movies`):**

1. Open the webapp's Movies tab ([[Command configure]]). Choose the source, the positions, and each
   channel's colour and opacity. For a dim channel, also set a display range. The preview draws one
   frame as the movie will, so adjust until the frame looks right.
2. Render a short test movie of the first position: add `--test` to the command below. The test movie
   goes to `Movies/Verifications/`.
3. Render the movies, from the Movies tab or from the command line:

   ```bash
   pixi run -e bioio friendchip movies --config <exp>/friendchip_config.json
   ```

**One cell's growth (`single-track-movie`):**

1. If you have a particular cell in mind, find its id in the webapp's Tracking Viewer and give
   `--track-id`, `--pos` and `--split`. Without them the command picks the fastest-growing track that
   is long enough.

   ```bash
   pixi run -e bioio friendchip single-track-movie --source-dir /path/to/experiment \
       --channel mCherry --pos Pos03 --split starvedDrug --track-id 1392 --max-frames 200
   ```

2. For a figure of three contrasting tracks (a slow, a middle and a fast grower) instead of a movie,
   add `--multi-track`.

## How to judge

- **A display range in counts.** Read the counts the preview lists under the image (1st percentile,
  median and 99.9th percentile). Put the min near the background and the max near the bright cells.
- **A display range in percentiles.** The tab proposes 99 and 99.9. Check them on the histogram under
  the row: put the min where the dark bulk ends and the max inside the bright tail. A few of the
  brightest cells then saturate and the rest keep their shading.
- **The run's message, exit code 0.** `wrote N video(s) … (M position(s) skipped)` counts the skipped
  positions. Their names are in the log and in the stage report, under `details.errors`.
- **The run's message, exit code 1.** Either no movie was written or a position failed. Failed
  positions are named in the message and in `details.errors`.
- **A channel that could not be painted per cell** says so on every frame: "cell paint refused (…)".

## Next step

For movies coloured by growth rate, run the `growth_movies` and `growth_radius_movies` stages
([[Analysis Stage Commands]]).

## Reference

### `movies`

```bash
pixi run -e bioio friendchip movies --source-dir /path/to/experiment
```

The command renders timelapse movies from the exported TIFFs, or directly from the raw
file (`.lif`, `.nd2`, or the `.tiffset` that `import-tiffs` writes). It uses the `movies` settings in
the config and asks nothing. The webapp's Movies tab sets them up and can also start the render.

| Flag | Type | What it does |
|---|---|---|
| `--config <path>` | path | The experiment's `friendchip_config.json`. Without it the config is read from `<source-dir>/friendchip_config.json`, else from `friendchip_config.json` in the directory `friendchip` runs in (under `pixi run`, the FriendChip checkout: [[CLI Common Flags]]). |
| `--source-dir <path>` | path | Experiment directory. It also overrides `paths.source_directory` for this run only; the config file is not changed. |
| `--test` | flag | A short run for a quick check: the first position only, and the first `movies._TEST_FRAMES` frames of its timeline. It writes to `Movies/Verifications/` and records no stage report, so the record of a full run stays as it was. |

| Constant | Value |
|---|---|
| `friendchip.runners.movies._TEST_FRAMES` | 20 (frames of a `movies --test` run, from the start of its timeline) |

A run's notification, when a service is on, carries the run's summary only ([[Command notify]]).

#### `tiff_source` modes

`movies.tiff_source` (default `raw`) says which images the movie draws and what is applied to them:

| Value | Source |
|---|---|
| `raw` | exported TIFFs (`Tiff/`), no transform |
| `crop_stab` | exported TIFFs with crop and stabilisation applied |
| `crop_stab_denoised` | the configured denoised set, which is already cropped and stabilised |
| `lif_no_crop_stab` | straight from the raw file, untransformed (not turned either) |
| `lif` | from the raw file with crop and stabilisation applied |

**Denoised frames.**

- `crop_stab_denoised` reads only the set that the current `denoising.method` and `denoising.params`
  write, `Denoised_images/<method>_<params>/`. With no such set the run stops and says so: run
  denoising, or choose `crop_stab`.
- Denoising records the crop and stabilisation it used. When a position's denoised set was cut under
  other rectangles, or another turn, than the config holds now, the run and the preview refuse that
  position by name ("run denoising again").
- Raw-file movies are never denoised.

**Movies from the raw file.**

- `lif` uses the shifts saved at the TIFF export, the same shifts `crop_stab` and every analysis use.
  For a position that was never exported, it computes the shifts from the file's Phase channel.
- The pixels are the raw acquisition's. They differ in intensity from a TIFF movie when the TIFFs were
  exported with contrast adjustment.

**An image cut into chambers** ([[Configuration and the Webapp]], *Several chambers in one image*)
gives one movie per chamber under the sources that apply the crop. Under `raw` and `lif_no_crop_stab`
it gives one movie of the whole image, `PosNN_…mp4`, whichever chambers are selected. That movie draws
every channel any of its chambers holds. Its header names the strains only when all its chambers hold
the same ones.

#### File names

- A file name states the first and last frame the movie holds: `Pos01_1-10.mp4` for a position,
  `multipanel_1-10.mp4` for the multipanel movie.
- A movie is written to `<name>.tmp.mp4` and renamed when its render finishes. A killed render leaves
  at most a `.tmp.mp4`, and an older complete movie stays in place.

#### Channel colours come from `Metadata.txt`

FriendChip reads each position's colours from the experiment's sample sheet, so a plate with mixed
pairings is drawn correctly. Colour follows the cell type, never the fluorophore
([[Experiment Factors]]).

| `Culture` in the sheet | Preset | Colours |
|---|---|---|
| `Prototroph + Auxotroph`, prototroph on GFP | `ProtAux` | GFP purple, mCherry yellow |
| `Prototroph + Auxotroph`, prototroph on mCherry | `AuxProt` | mCherry purple, GFP yellow |
| `Auxotroph + Auxotroph` | `AuxAux` or `AuxAuxSwapped` | the first auxotroph by strain name yellow, the second indigo |
| a lone auxotroph | — | yellow on either channel |
| not described | `default` | GFP green, mCherry red (*role not declared*) |

Other fluorophores work too. A sheet with, say, a YFP prototroph and an mScarlet auxotroph matches no
preset, and the tab then shows the sheet's own colours. The button of the saved preset stays lit
(*Roles not declared* unless you chose another), although the sheet's colours win. Channels are matched
by name: YFP does not take GFP's colour, nor RFP mCherry's.

**What decides a channel's colour**, strongest first:

1. The colour typed or picked in the channel's row (`movies.channels.<Channel>.colour`). It applies
   to every position.
2. The sample sheet, wherever it describes the position.
3. `movies.colour_preset` (default `default`), set by the preset buttons. The names are `ProtAux`,
   `AuxProt`, `AuxAux`, `AuxAuxSwapped` and `default`. A preset name is matched in any case. An unknown
   name is drawn as `default`, with a log warning.

The Movies tab and Growth Visualization's **Cell types** show the detected preset and say where it
came from. The detected preset is not saved in the config, so a later correction to `Metadata.txt`
takes effect. A channel left at its preset's colour stores no colour either.

**A reporter experiment keeps its fluorophore colours.** With `acquisition.fluorescence_is_expression`
on, the fluorescence measures one strain and does not name it. Each channel then takes
`movies.colour_preset` (by default GFP green, mCherry red), and the tab says so. A colour typed for a
channel still applies.

#### Which channels are drawn

- **Phase is off by default.** A channel with no entry in `movies.channels` is drawn if it is
  fluorescence and not if it is Phase. To draw Phase under the fluorescence, tick its checkbox and
  give it a dim grey such as `#808080`: white Phase saturates large areas. If only Phase is selected,
  Phase is drawn.
- **A monoculture position is drawn with its own channels only.** A fluorescence channel that the
  sample sheet says holds no strain at a position is not drawn, even if its TIFFs exist. The absent
  strain's panel would show only bleed-through. `friendchip cleanup --config <exp> --apply` removes
  such leftover TIFF directories.
- **A strain with no fluorescence has no row.** `NonFluor` ([[Segmentation and Identity]] → *One strain
  with no fluorescence*) has no images of its own. Tick Phase to see its cells.
- **A selected channel with no frames is named.** The movie is drawn without the channel. The summary
  says *GFP not drawn at Pos01: …* with the reason, `details.channels_not_drawn` lists position →
  channels, and the exit code stays 0.
  - On `crop_stab_denoised` the usual cause is a reporter channel, which denoising does not process.
    `crop_stab` draws it from the exported TIFFs.
  - On a raw-file source the file does not hold the channel.
  - A channel the sample sheet declares absent at a position is left out on purpose and is not named.
  - In a multipanel movie with `movies.multipanel_assignments`, only the slots are checked: their
    positions, and a whole image a slot draws uncut.

#### The header on each frame

The header shows the experiment name, then the position. A one-position movie adds the strains exactly
as the sheet's `Species` column names them (`E. coli Strain A-GFP + E. coli Strain B-mCherry`). A
multipanel panel has no strain line.

When the sheet has no `Species`, a co-culture position shows its cell types instead (table below), and
any other position shows no strain line. The sheet's `Culture` column decides what is a co-culture. If
the sheet has no culture information, a position with two selected fluorescence channels counts as one.

| Preset | Cell-type line |
|---|---|
| `ProtAux` | `Prototroph + Auxotroph` |
| `AuxProt` | `Prototroph-mCherry + Auxotroph-GFP` |
| `AuxAux`, `AuxAuxSwapped` | `Auxotroph + Auxotroph` |
| any other | none |

Greek letters and other Unicode are drawn as written. A line wider than the frame is drawn smaller.

#### Channel opacity, and any CSS colour

Each channel row has a colour, an opacity slider and a `natural` option, saved as
`movies.channels.<Channel>.{colour, opacity, natural}`.

**Colour** takes `#RGB`, `#RGBA`, `#RRGGBB`, `#RRGGBBAA`, `rgb()`/`rgba()`, `hsl()`/`hsla()`, `hwb()`,
`transparent`, or a name such as `white`. The swatch sets the hue and keeps the alpha you typed. A form
the movies cannot read, such as `oklch(...)` or `color(srgb ...)`, gets a warning border, and the
swatch's colour is saved instead. In a hand-edited config a 6- or 8-digit hex value may omit the `#`,
and a colour that cannot be read is drawn opaque white with a log warning.

**Opacity** (0 to 100%, default 100%) multiplies the colour's own alpha: `rgba(255,0,0,0.5)` at 50% is
drawn at 25%.

**`natural`** draws the channel without a tint and without the **Boost factor**. Use it for a plain
Phase image under green and red channels. Opacity still applies, and the colour controls are disabled.
White is not the same as `natural`: the boost still brightens a white channel.

**The Boost factor** (`movies.boost_factor`) brightens every channel that is not `natural`. For an
unboosted Phase-only movie, use `natural`, or 100% opacity with a boost factor of 1.0.

**The contrast stretch** is the one change every channel gets. Without a display range, each frame is
stretched between its own 0.001 and 99.9 percentiles. For Phase the percentiles are measured on the
central third of each axis, and a gamma of 0.6 follows.

#### A dim channel: display range and blur

The per-frame stretch suits a bright strain label. It makes a dim reporter look hazy and speckled, and
a channel with no signal look as bright as one that has signal. For a dim channel, set the controls in
its row. Each is saved under `movies.channels.<Channel>`:

| Key | Control | What it does |
|---|---|---|
| `display_min`, `display_max` | **Range** | Values at or below the min are black, and values at or above the max are full colour. Every frame and position uses the same range, so brightness can be compared over time and between positions. Both blank (the default) gives the per-frame stretch. |
| `range_unit` | **Unit** | **counts** (used when the key is absent) reads the range as raw counts for an image, or as counts above the background for painted cells. **pct** (`percentile`) reads it as percentiles of the experiment's own readings. |
| `smooth_px` | **Blur** | A Gaussian blur of that many pixels, applied before the range (default 0). 1–2 px calms the speckle and keeps the cells. |

A range with one end missing, or with the min above the max, cannot be drawn. The field is marked, and
the movie uses the per-frame stretch with a log warning. Phase keeps its own stretch, and none of these
controls applies to Phase.

The preview lists its frame's counts after the blur. The 1st percentile is not always the background:
it depends on how much of the frame the cells cover. Choose the range yourself from the counts.

#### A range in percentiles

With the unit **pct**, `display_min` and `display_max` are percentiles (0 ≤ min < max ≤ 100) of that
channel's readings over the whole experiment. The positions read are every analysed position, plus any
other that the movie's own selection names. Movies rendered in separate runs therefore map the same
counts and can be compared side by side.

- **Painted cells**: the readings are every cell's reporter mean minus the chosen background, in every
  lineage table of those positions, over every split and frame.
- **Images**: the readings are a sample of the pixels the movie draws, after crop, stabilisation and
  blur. The sample takes `IMAGE_RANGE_FRAMES` evenly spaced frames per position and
  `IMAGE_RANGE_PIXELS_PER_FRAME` pixels of each. A position the movie refuses to draw is not sampled.

At most `RANGE_MAX_READINGS` readings are kept per channel. The percentiles become counts once per run,
and a `--test` run reads the same positions as the full run, so both use the same range.

The log names the counts ("GFP range = 189 to 2,627 counts above the gap background (the 99th and
99.9th percentiles of … readings …)"). The stage report keeps them in `details.display_ranges`, with
`unit`, `paint`, `background`, `percentiles`, `counts`, `readings`, `sampled`, and a `reason` when the
range could not be resolved. A cell-painted frame shows them too: "GFP cells: mean - gap background,
range 189-2,627 counts (99th-99.9th pct)".

| What happened | What the movie does |
|---|---|
| No readings, or both percentiles come to the same count (image) | Each frame is stretched on its own, with a log warning. |
| The same, for painted cells | Cell paint is refused: "cell paint refused (percentile range unresolved)". |
| A `lif` source with an image paint, when the TIFF export was rescaled (digitizer bits or contrast) | The sample comes from the TIFF export, whose counts then differ from the raw file's. The range stays unresolved and the log says so. |

| Constant | Value |
|---|---|
| `friendchip.runners.movies.IMAGE_RANGE_FRAMES` | 8 frames per position |
| `friendchip.runners.movies.IMAGE_RANGE_PIXELS_PER_FRAME` | 20000 pixels per sampled frame |
| `friendchip.runners.movies.RANGE_MAX_READINGS` | 2000000 readings per channel |
| `friendchip.runners.movies.RANGE_HISTOGRAM_BINS` | 48 bins in the preview's histogram |
| `friendchip.runners.movies.RANGE_QUANTILE_STEPS` | 1000 (the quantile table a dragged line reads its percentile off: every 0.1 %) |

#### A reporter painted per cell

In an experiment whose fluorescence is a measurement (`acquisition.fluorescence_is_expression`), a
channel row's **Paint** control (`movies.channels.<Channel>.paint`) chooses what the movie draws:

- **image** (the default): the frame's pixels, through the range and blur above.
- **cells**: each tracked cell filled with its reporter mean minus a background. The values come from
  the lineage table; no pixel is measured again.

`movies.channels.<Channel>.paint_background` chooses the background. None of the four is settled as
the right one, so every frame names the one drawn ("GFP cells: mean - gap background"):

| Value | Background |
|---|---|
| `gap` (the default) | the median of the pixels between the cells, inside the crop |
| `outside` | the frame beyond the crop rectangle |
| `local` | per cell, the cell-free pixels around it; follows a field that varies across the chamber |
| `band` | per cell, the cell-free pixels at its depth, across the chamber; follows a field that varies along the chamber without taking in a bright cluster's own light |

For **cells** the range is required, in counts above the background (a few to a few tens of counts for
a dim reporter) or in percentiles. The blur does not apply. The preview lists the frame's cell readings
instead of its raw counts.

A cell with no reading is drawn in a neutral grey. A frame that no lineage table holds (outside every
split) is grey throughout and says "no lineage table". The log counts both. After the jump gate a cell
is found by its original track id.

Cell paint needs all of these for the channel:

- the expression mode on, and the channel one of its reporters;
- a display range;
- a source that matches the masks: **crop_stab**, **crop_stab_denoised** or **lif**;
- a lineage run whose table holds the reporter's columns and absolute frame numbers;
- masks the size of the movie's frame.

If one is missing, the channel is drawn as its image with the per-frame stretch. Every frame says so
("GFP: cell paint refused (no display range)"), and the log and the preview give the full reason. The
report names the channels that were painted per cell in `details.cell_painted_channels` and the source
in `details.tiff_source`. `friendchip status` reads both.

#### The preview panel

The Movies tab draws **one composited frame** beside the channel rows, with the source, colours,
opacity and boost the movie will use. The renderer itself draws the frame, from the settings on the
page, including edits not yet saved. Pick a position; any edit redraws the frame.

- The frame is the middle one of those the selected channels share. The panel names the frame and lists
  each channel's colour ("Frame 123 · Phase #FFFFFF66 · GFP #4D4DB3 · …", or `natural`).
- Each fluorescence channel also lists the frame's counts.
- For a raw-file source the preview reads the exported TIFFs.
- A position the movie would refuse shows the movie's refusal in place of a frame.
- With nothing to draw, the panel gives the reason ("No channel is enabled", "no enabled channel has
  images yet").

**The histogram** under a fluorescence row with a range shows the experiment's readings for that
channel. The axis is logarithmic, with `RANGE_HISTOGRAM_BINS` bins over the positive readings. Bar
height is the square root of the count, so the bright tail is visible beside the dim bulk. Two lines
mark the min and max in counts. The text below says how many readings there are, how many are at or
below 0, and which counts the range maps. The first preview of an image paint reads frames from every
position and can take a few seconds over a network share.

**Set the range on the histogram.** Drag the min or max line, or click to move the nearer line. The
range is saved and the preview redrawn when you let go. Hovering shows the count under the pointer and
the share of readings below it. With the keyboard, Tab reaches each line and ←/→ move it by 0.1 %
(percentiles) or by 1 % of the axis (counts), ten times that with Shift.

#### Frame identity: which frames go together

Frames are matched by the **absolute frame number** in their file names. A listing whose names carry no
numbers falls back to the order of the files.

- **One position, several channels:** a frame is drawn only where every selected channel has it. The
  log counts the skipped frames.
- **Multipanel:** the movie spans every frame any position has, and each panel shows the same frame
  number. A position without that frame shows *no image at this frame*.
- **`movies.frame_range`** is read only for a TIFF source and only with `movies.use_split_ranges` off.
  If no frame falls in the range, no movie is written and the run says so.

#### Timelapse labels: the condition overlay

Every movie is one continuous file, never cut at a medium switch. With `movies.use_split_ranges` on,
each frame carries a `Condition:` overlay that names its medium. `movies.timelapse_labels` (Movies tab →
**Timelapse labels**) gives the timeline:

| Field | Meaning |
|---|---|
| Condition | the label drawn on the frame (`baseline`, `starved`, …) |
| Starts at frame | the frame the medium **changed at the bench** |

Each condition runs until the next one starts, and the first starts at frame 1, so every frame has a
label.

**These labels are not `splits.split_ranges`.** A split is the analysis window, and it often starts
after the transient that follows a switch ([[Analysis Growth Over Time]] → *Reading a split that
follows a medium switch*). The label should start when the medium changed. With the table empty, the
labels use the starts of the splits. **If any split starts later than its switch, fill the table in**:
otherwise the overlay changes at the analysis start. With neither labels nor splits there is no
overlay.

#### Encoder (`gpu_encode`)

`movies.gpu_encode` (Movies tab → **Encoder**) picks the video encoder:

| Value | Encoder |
|---|---|
| `auto` (default) | The GPU (ffmpeg NVENC, `h264_nvenc`) when a short test encode succeeds, else the CPU |
| `gpu` | The GPU; falls back to the CPU if NVENC is unavailable |
| `cpu` | The CPU (`libx264` through `ffmpeg`; OpenCV `mp4v` only when `ffmpeg` is missing) |

NVENC needs frames of about 160 px or more per side; smaller clips are encoded on the CPU. A GPU encode
that fails part-way is tried once more on the CPU. An encoder that falls back to the CPU still writes the
movie. A movie is never published with a frame missing: if a frame cannot be read, the encode fails.

`movies.gpu_encode` applies to every MP4 FriendChip writes: `movies`, `optical_flow`, `growth_movies`,
`growth_radius_movies` and `single-track-movie`. `movies.fps` and `movies.quality` apply to `movies`
only. The others always use 5 fps and quality 100.

#### Settings in the `movies` section

| Key | Default | Effect |
|---|---|---|
| `movies.positions` | `[]` | The positions to render. Blank = the pipeline's position selection; both empty stops the run. An image cut into chambers is named by its image when every chamber is ticked. |
| `movies.layout` | `single` | `single`: one movie per position. `multipanel`: every position tiled into one movie. Any other value renders as `single` |
| `movies.fps` | `30` | Playback frames per second; blank or 0 reads as 30 |
| `movies.boost_factor` | `1.4` | Brightness multiplier for every channel not set to `natural`; 1.0 = none. A hand-set 0 is honoured |
| `movies.use_split_ranges` | `true` | On: the `Condition:` overlay is drawn and a TIFF-source movie spans every frame. Off: no overlay, and `frame_range` chooses a TIFF-source movie's frames |
| `movies.frame_range` | `null` | `[start, end]`, inclusive frame numbers for a TIFF source, read only with `use_split_ranges` off. An `end` of `0` runs to the last frame; blank = every frame |
| `movies.lif_frame_range` | `null` | The same for the two raw-file sources, whatever `use_split_ranges` says |
| `movies.dark_background` | `true` | On: the band around the image is black with light text. Off: white with dark text, for print. The image itself does not change. An empty multipanel slot takes the band's colour; a panel with no image at a frame stays black |
| `movies.quality` | `100` | Encoding quality, 0–100. 100 is the encoder's constant-quality 18 (visually near-lossless), 0 is 51 (its lowest). Higher means larger files |
| `movies.multipanel_rows` | `null` | Rows of the multipanel grid; blank or 0 = chosen from the number of panels. The webapp saves a typed 0 as 1 and says so |
| `movies.multipanel_cols` | `null` | Columns of that grid, read the same way |
| `movies.multipanel_assignments` | `null` | The position in each grid slot, row by row (`["Pos01", "", "Pos03", …]`). An empty entry is an empty panel. Blank = the selected positions in order |

The webapp refuses to save or preview a frame range that starts below 1, ends below its start, or holds
a value that is not a whole frame number. It saves a blank start as `1` and a blank end as `0`.

#### The multipanel grid

The multipanel layout needs a TIFF source. The two raw-file sources always write one movie per
position.

A slot is drawn blank when its position has no frames, has none in the movie's range, or is outside the
movie's positions. The movie is still written. The log, the summary and `details.multipanel_blank_slots`
(`slot`, `position`, `chambers`, `message`) name the slot. With no assignments, a selected position that
has no frames is left out of the grid and named the same way, with `slot` `null`.

Slots and images cut into chambers:

- A slot that names the whole image draws it uncut until you name its chambers in the slots, and the
  run says so. No panel is added for a chamber that no slot names. The Movies tab offers the chambers in
  the image's place. The image's first Add chamber gives its slot to chamber 1.
- Under `raw`, a slot that names a chamber draws the whole image. A second slot of the same image stays
  empty. The run says both.
- A `--test` run draws a cut image only where it kept one of its chambers. It does not name the slots
  of the positions it leaves out.

#### Result and exit code

| What happened to a position | Result |
|---|---|
| No TIFFs, no frame in the range, no source file or no matching channel | **Skipped.** Exit code 0 as long as one movie was written. The message counts it: `wrote N video(s) … (M position(s) skipped)`, or `N LIF video(s)` for a raw-file source. |
| The render failed, also on the CPU | **Failed.** Exit code 1. |
| `crop_stab`, `crop_stab_denoised` or `lif`: its crop and stabilisation rectangles overlap or leave the frame, or its image is turned with no crop rectangle | **Failed.** Exit code 1. Redraw the rectangles. |
| `crop_stab_denoised`: its denoised set was cut under other rectangles than now | **Failed.** Exit code 1. Run denoising again. |

- The exit code is also 1 when no movie was written at all.
- The message names each failed position: `— K failed with errors (Pos02, …; see details.errors)`, or
  `multipanel` when the grid's own render failed. The skip count includes the failures.
- In a multipanel movie a failed position is left out, or its slot is drawn blank with the reason. The
  other panels are drawn.
- With `movies.multipanel_assignments`, a refused position that no slot names fails nothing: the grid
  never draws it. The run says the refusal once and draws the movie without it, and `verify` passes.
- On `lif` the rectangles must lie inside the TIFF export's frame, or inside the raw file's frame size
  when there is no export.

A full run from the command line records a stage report, and `friendchip batch movies` reads it to know
the run is done. There is no `friendchip verify movies`: the run checks its own output at the end.

#### When a growth movie fails

`growth_movies`, `growth_radius_movies` and `single-track-movie` replace a movie only when the new one
is complete. After a failed render the old movie is still on disk, and the run reports the failure:

| Command | A frame or an encode is lost |
|---|---|
| `growth_movies` | rc=1, the movie named in the message, no resume record, the older file untouched |
| `growth_radius_movies` | rc=1 for the position, the lost movie in `details.movies_lost`, no entry in the directory's `_movies_manifest.json`. A condition with nothing to draw is a named skip (rc=0) |
| `single-track-movie` | rc=1 |

`friendchip verify` does not count a growth movie that its directory's `_movies_manifest.json` does not
name. The two stages also refuse or skip some inputs:

- A lineage table built with `lineage.skip_cell_props` on has no cell areas and no growth rates. Both
  stages refuse it before writing anything (rc=1, naming the table and the setting), and `verify`
  fails the same way. With `skip_movies` set, `growth_radius_movies` reads no table and is not refused.
- `growth_movies` fails a split whose two channels share no frame or differ in frame size. The older
  movies of that split are no longer counted as current.
- `growth_movies` renders only the splits in `splits.split_ranges`. Tracking folders of other splits
  are named in the message (`Not rendered: …`) and in `stale_split_folders`.

Brightness, smoothing and resume of these movies: [[Analysis Stage Commands]].

### `single-track-movie`

```bash
pixi run -e bioio friendchip single-track-movie --source-dir /path/to/experiment
pixi run -e bioio friendchip single-track-movie --source-dir /path/to/experiment \
    --channel mCherry --pos Pos03 --split starvedDrug --track-id 1392 --max-frames 200
```

The command renders a two-panel MP4 of **one tracked cell**: log₂(area) against time, beside the
highlighted cell in the frame. Output goes to `Movies/single_track/`.

**Inputs.** For each position the command reads the channel's lineage directory,
`Tracking/PosNN/<Channel>/lineage/`, or each split's `lineage/splits/<split>/` when splits are declared.
It needs two files there:

- the table: `track_output_strack_updated.csv` (written by `growth_analysis`), else
  `track_output_strack.csv` (written by `lineage`);
- the label stack `tracking_strack.h5`.

An `_updated` table fitted before the position was tracked again is ignored and named in the log. With
no `Tracking/` directory the command stops with *Run tracking + lineage first*. A lineage directory
without the stack, or without both tables, is skipped with a warning. The command writes nothing in
`Tracking/`.

| Flag | Type | Default | What it does |
|---|---|---|---|
| `--config <path>` | path | `<source-dir>/friendchip_config.json` | The experiment's config. With neither flag, `friendchip_config.json` in the directory `friendchip` runs in (under `pixi run`, the FriendChip checkout: [[CLI Common Flags]]). |
| `--source-dir <path>` | path | — | Experiment directory. It also overrides `paths.source_directory` for this run only; the config file is not changed. |
| `--channel <name>` | string | `mCherry` | The channel folder to pick the track from. `gfp`, `mcherry`, `mch` and `phase` (any case) are read as `GFP`, `mCherry` and `Phase`; any other name is used as typed. The default does not depend on the config: if your channels have other names, pass this flag. |
| `--pos <name>` | string | auto | One position (e.g. `Pos03`). |
| `--split <name>` | string | every split | One split (e.g. `starvedDrug`, or its token in an output file name). A name no split has is refused, and so is a split of a channel that is never cut per split (below). |
| `--track-id <int>` | int | auto | Render the track with this `trackID` in the lineage table. The track must still pass the length and growth bounds, so raise `--max-frames` for a long track. Where several positions or splits hold the id, the best-scoring one is drawn: give `--pos` and `--split`. |
| `--min-frames <int>` | int | `10` | Fewest frames with a measured area a track may have. |
| `--max-frames <int>` | int | `20` | Most frames with a measured area a track may have. |
| `--min-growth-rate <float>` | float | none | Lowest growth score, in the score's own unit (see *How a track is ranked*). |
| `--max-growth-rate <float>` | float | none | Highest growth score, in the same unit. |
| `--time-between-images-min <float>` | float | config | Frame interval in minutes, for the time axis and the fitted slope. Unset reads `growth_analysis.time_between_images_min`. |
| `--multi-track` | flag | off | Draw the three-track figure instead of a movie (below). Cannot be combined with `--track-id`. |
| `--min-shared-frames <int>` | int | `20` | `--multi-track`: frames all three tracks must have in common. |
| `--length-weight <float>` | float | `0.3` | `--multi-track`: the weight W of track length against growth contrast, 0 to 1. |
| `--test` | flag | — | One position (`--pos` when given, else the first), written to `Movies/single_track/Verifications/`. |

With `--multi-track`, `--min-frames` defaults to `--min-shared-frames` and `--max-frames` to no limit.

| Message | What to change |
|---|---|
| *No `<channel>` track with `<min>`-`<max>` finite-area frames found* | No track is that long, or no track has the id. Change `--min-frames` / `--max-frames`, or check the id. |
| *No `<channel>` track passed the growth-rate thresholds* | The tracks are outside the growth bounds or have no score. Change `--min-growth-rate` / `--max-growth-rate`. |

The command ends with rc=1 when the cell's mask is found on no frame at all. The movie is still
written, without a highlighted cell.

**Phase on a raw export** (`acquisition.contrast_adjustment` off). The Phase frames are read again from
`Tiff/` and get the contrast stretch of a stretched export, so both kinds of experiment look the same.
The images stored in `tracking_strack.h5` are brightened instead when the TIFFs are gone, when the crop was
redrawn since `lineage` ran, or when the saved stabilisation shifts are out of date. The picture is then
still a little darker than a stretched export's. The log says which was used. The three-track figure does
the same. A fluorescence channel looks the same either way, and nothing changes in a reporter experiment
(`acquisition.fluorescence_is_expression`).

#### How a track is ranked

Each eligible track gets one **growth score**: the first measure in this list that any scanned track has
a value for. The choice is made once for the whole run, and a track with no value for that measure
drops out.

1. The median of the track's `growth_rate_perHour` (ln per hour).
2. The median of its `growth_rate_sliding_window` (ln per hour).
3. The fitted slope of log₂(area) on time, `log2_area_slope_per_hour` (doublings per hour).

The first two exist only after `growth_analysis`. The slope is larger than an ln rate by 1/ln 2 ≈ 1.44
for the same growth. When the run uses the slope, multiply growth bounds written in ln per hour by
1.44. The *Selected …* message and each frame's title give the measure's name and the score. The
highest score wins. Ties go to the longer track, then to the position, split and track id.

#### On a split experiment, every split is searched

The command scans every declared split. The message names the winner's split, and the file name ends
with its token: `Pos03_mCherry_track1392_log_area_movie_starveddrug.mp4`. Without splits the name has no
token.

The scan reads the per-split tables that `growth_analysis` cuts, so no track crosses a medium switch. A
cell alive on both sides of a switch is in both splits, with a score in each. When you name a track,
name its split too.

A split with no current cut stops the command before anything is written:

```
split cut(s) not readable: Pos03/mCherry/starvedDrug: not cut yet: run growth_analysis
```

A split moved in the config since it was cut, or cut from a lineage table that was rebuilt since, stops
the command the same way and names the stage to run again. A split that
`growth_analysis.selected_splits` leaves out is skipped and named in the log.

`growth_analysis` never cuts a channel it does not read, such as Phase tracked beside the strains. For
that channel the whole movie is scanned, the file name has no split, and the log says that a track may
cross a medium switch.

#### Three-track figure (`--multi-track`)

```bash
pixi run -e bioio friendchip single-track-movie --source-dir /path/to/experiment \
    --multi-track --pos Pos03 --split starvedDrug --min-shared-frames 30
```

The figure compares a slow, a middle and a fast grower that are alive at the same time. All three come
from one position, channel and split. Without `--pos` and `--split`, the command uses the one whose
three tracks score best.

1. Eligible tracks have at least `--min-shared-frames` frames with a measured area, satisfy the other
   bounds, and have a growth score. Here the measure is chosen per position, channel and split.
2. The eligible tracks are divided by score into thirds, and the 20 longest of each third are kept (60).
3. Every set of three with at least `--min-shared-frames` frames in common gets the score
   `(1 - W) * spread + W * length`:
   - W is `--length-weight`;
   - `spread` is 2 × the smaller gap between the three sorted growth scores ÷ the growth range of all
     eligible tracks (1 = evenly spaced across the whole range);
   - `length` is the mean length of the three tracks, scaled 0 to 1 over the eligible tracks.

Ties go to the lower track ids, so a second run picks the same three. The message gives the tracks,
their growth scores, the shared frames and the score.

Files in `Movies/single_track/` (`Movies/single_track/Verifications/` with `--test`):

| File | Shows |
|---|---|
| `Pos03_mCherry_tracksA_B_C_log_area_starveddrug.png` | log₂(area) against time. Each track is a thin raw line under a thick centred rolling mean (5 rows). One unit on the axis is one doubling; FriendChip's growth rates are in ln. |
| `…_tracksA_B_C_initial_frameN_starveddrug.png` | the cell masks at the latest of the three first frames, with the three cells blue, orange and green from slowest to fastest, as in the plot |
| `…_tracksA_B_C_final_frameM_starveddrug.png` | the same at the earliest of the three last frames |

When no three tracks qualify, the command ends with rc=1, gives the reason (too few long tracks, or no
three that share enough frames) and writes no figure.

Both modes refuse a lineage table built with `lineage.skip_cell_props` on, because it has no cell areas:
rc=1, naming the table and the setting.

## Edge cases

| What you have | What happens, and what to do |
|---|---|
| A movie under a chamber's name that an earlier version drew from an uncropped source | It is a copy of the whole image. The run names it (`details.chamber_named_movies`), and you can delete it. |
| A config with `tiff_source: lif_crop_stab_denoised` | It renders as `lif`. `friendchip migrate` rewrites it. |
| A config with the colour presets `P+A`, `A+A` or `custom` | `friendchip migrate` rewrites them. |
| A config with `movies.treatment_by_position` | The key is no longer read; each position takes its colours from the sheet, and the log says so. `friendchip migrate` drops the key. To change a colour, type it in the channel's row. |
| A denoised set from before denoising recorded its crop | It is drawn as it is. |
| Growth or interface movies from an older FriendChip version | They keep their old colours. Render them again with `--force`. |
| A tree tracked once per split (`Tracking/PosNN/<Channel>/<split>/lineage/`) | `single-track-movie` scans every split's folder. A track id names a cell only together with its split, so give `--split`. If the position also has a root `lineage/`, only that one is scanned unless you give `--split`. An unreadable split folder is named in the log and skipped. |
| Only some positions have a `track_output_strack_updated.csv` | `single-track-movie` ranks by a growth rate, and the tracks from tables without one drop out. Run `growth_analysis` on every position. |
