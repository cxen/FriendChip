# Configuration and the Webapp

> Task-first guides: [[Guide Process a New Experiment]], [[Guide Start from TIFF Files]] and [[Guide Draw Crop and Stabilisation Rectangles]].

One JSON file holds every setting of an experiment: **`friendchip_config.json`**. This page explains the
file, the webapp that edits it, and the rules FriendChip applies when it reads a setting.

## The config file

- **Where it lives.** Always at **`<source_directory>/friendchip_config.json`**, beside your raw data.
  FriendChip refuses to write it anywhere else. If a message complains about the path, correct
  `source_directory`. Do not move the file.
- **Relative paths.** A relative `source_directory`, `paths.origin_directory` or
  `paths.working_directory` is relative to the config file, not to the directory you run a command from.
  `"."` means "the directory this file is in". A directory whose config says `"."` can be copied or moved
  and still runs. The demo's `examples/friendchip_config.json` is written like that. FriendChip writes an
  absolute path in a new config, and keeps a `"."` you wrote.
- **The TIFFs.** `paths.tiff_directory` (default `Tiff`) is where `bio2tiff` writes the TIFFs and every
  stage reads them. A relative value is relative to `source_directory`, and `~` is expanded. The
  cross-experiment commands and the notebooks follow each experiment's own value.
- **The sections** come in the order the pipeline runs: the experiment first, then the acquisition, then
  one section per stage, then `notifications`, `outputs`, `slurm` and `compute`. Nothing reads `outputs`.
  A key FriendChip does not know is kept, after the ones it knows.

You rarely edit the file by hand. The webapp does it for you.

### Keys FriendChip writes for you

These keys are filled by a page of the webapp or by the scan of the raw file. Change the ones you choose on
the page named. Do not edit the scan's records: the next scan rewrites them.

| Key | Written by | What it holds |
|---|---|---|
| `experiment.notes` | the **Experiment** card on the Bio2TIFF page | Your notes. Nothing reads them. The first edit of the card also stores the experiment's name, which is the directory's name when the box is blank |
| `experiment.source_directory` | `configure` and the webapp's directory picker | A second copy of `paths.source_directory`, which is the one read when both are set. While you work locally the two differ |
| `positions.mark_and_find_groups_detected` | the scan | The Mark-and-Find groups in the file, and the positions in each. They give the experiment its `Group` factor ([[Experiment Factors]]) |
| `positions.mark_and_find_groups_selection` | the position groups on the Bio2TIFF page | The positions and frames to export, per group |
| `bio2tiff.selected_groups` | the same; `configure --template` and `--init-only` | The groups taken for export. The two `configure` flags take every group |
| `bio2tiff.reference_file` | the scan; the position groups | The raw file's name. Notifications name the experiment after it |
| `bio2tiff.detected_scene_count`, `bio2tiff.detected_frame_count` | the scan; the position groups | How many positions and frames the file holds. The Bio2TIFF page refuses a range past them |
| `bio2tiff.detected_scene_names`, `bio2tiff.detected_position_groups` | the scan; the position groups | The file's position names, and each group's positions and frame count |
| `bio2tiff.detected_raw_channels` | the scan | The file's own channel names: the rows of the channel table |
| `bio2tiff.detected_channels` | the scan; naming a channel | The channel names FriendChip uses, in the file's order. Used when `channels.selected` is empty |
| `bio2tiff.unnamed_raw_channels` | the scan; naming a channel | The channels the scan could not name. You cannot select one until you name it; naming it selects it |
| `crop_stabilisation.image_rotation_deg` | **Rotation (degrees)** and **Apply to all images** | The angle each exported image is turned by (*Turning a tilted chip*, below) |
| `crop_stabilisation.positions.<name>.source` | **Add chamber** and **Remove chamber** | The image a chamber is cut from (*Several chambers in one image*, below) |

## The webapp

```bash
pixi run -e bioio friendchip configure
```

Open the whole link it prints, including the token: `http://<host>:<port>/?token=<token>`. Without the token
the page opens, but nothing loads or saves. For the flags and for use over SSH, see [[Command configure]].

### Layout

**The header** names the experiment and its path. It shows the latest message (click it for the whole log),
the theme switch, and **Close session**, which stops `configure`.

**The stepper** shows how far you are: **Export**, **Crop / Stab**, **Settings**, **Preview**, **Run**. A
step is done when its outputs exist, and the next step is locked until then. **Run** shows the command
`bash <experiment>/run_pipeline.sh`, with a copy button. The pipeline runs in a terminal, not in the webapp.

**The sidebar** has these groups. Hover over a locked page to see why it is locked.

- **Processing**: Bio2TIFF, Crop / Stabilisation and Pipeline Settings, then the optional Movies and Optical
  Flow.
- **Utilities**: Segmentation Workbench, Tracking Viewer, Lineage Cladogram.
- **System**: Notifications, Inspect, HPC / SLURM, Advanced JSON.
- **Pipeline Status**, at the bottom: the overall state and one dot per stage. Click it to see the stages.

| Dot | Meaning |
|---|---|
| grey | not configured yet |
| hollow green | configured, not run |
| green | done |
| amber | running, partly done, or *unknown*: a run started on another computer, whose end this one cannot see |
| **red** | a problem: a stage failed or never finished, or the config has an error. The reason is given |

The states are the ones [[Command status]] prints. Once `data_quality` has run, a **montage review** row says
whether someone has looked at its montage:

| Row | Meaning |
|---|---|
| amber *not reviewed* | nobody has recorded a look. The overall state reads *Montage not reviewed* until you record one with `friendchip montage-review` |
| amber *review covers another draw — data_quality re-ran* | the recorded look was at an earlier montage. The overall state also reads *Montage not reviewed* |
| green *reviewed* | a look is recorded |
| green *checked* | the montage is older than the review record |

### The update notice

When a newer FriendChip release exists, a notice above **Pipeline Status** says *FriendChip X is available
(you have Y)*. It lists the release's highlights under **What's new** (at most `MAX_HIGHLIGHTS`), and links to
the **Full changelog** and to **How to update** ([[Getting Started]], *Updating*). The cross hides the notice
until the next release, in every experiment you open. There is no notice when you are up to date or run a
newer development version.

- **When it asks.** The webapp asks GitHub when it starts, in the background. It gives up after
  `CHECK_TIMEOUT_S`, and says nothing when it fails.
- **What it sends.** Your FriendChip version, and nothing else.
- **What it keeps.** The answer is in `~/.cache/friendchip/update_check.json` and is used for `CACHE_TTL_S`.
- **On the command line.** `friendchip status` ends with the same news ([[Command status]]), and
  `friendchip --version` prints the installed and the latest version ([[CLI Common Flags]]).
- **To turn it off**, set `FRIENDCHIP_NO_UPDATE_CHECK=1` or `DO_NOT_TRACK=1` in the shell that starts the
  webapp. It is always off inside a SLURM job. No config key controls it ([[CLI Common Flags]],
  *Environment variables*).

| Constant | Value |
|---|---|
| `friendchip.update_check.CACHE_TTL_S` | 86400 (seconds: one day) |
| `friendchip.update_check.CHECK_TIMEOUT_S` | 2 (seconds) |
| `friendchip.update_check.MAX_HIGHLIGHTS` | 8 |

### What the webapp does not show

Two results that cover the whole movie have no page in the webapp. Pipeline Status says only whether their
stages ran. Read the results from the command line and from the files:

| Result | Where to read it |
|---|---|
| Medium switches and steady state, from `data_quality` | `friendchip status --config <experiment>/friendchip_config.json` ([[Command status]], *Where did the medium switch, and is each window steady?*). `status --json` has the same lines in `data_quality_verdict.timeline` |
| The same, in full | the `medium_switch` and `steady_state` blocks of `Growth_rates_analysis/whole_chamber/data_quality/data_quality_verdict.json`, and the figure `data_quality_medium_switch_whole_chamber.png` beside it ([[Analysis Data Quality]], *Medium switches and steady state*) |
| A switch check that could not run | the message and the log of `data_quality`: "not evaluated", with the reason. `status` leaves it out |
| Depth × time maps and their edges, from `growth_depth_analysis` | `depth_time_map*` and `depth_time_edges*` in `Growth_rates_analysis/whole_chamber/depth_analysis/`, also when the experiment has splits ([[Analysis Chamber Depth]], *Depth over time*). `_depth_run.json` lists the maps, and the stage's `verify` reports a missing one |

Of the notebooks, `explore.py` marks the recorded switches and steady stretches on its *Growth over time*
curves ([[Command explore]], *data_quality's marks*). No notebook draws the maps.

### What you configure where

The help icon beside a setting says what the setting does and why it exists. The published wiki's *Settings
Reference* page lists them all, with their config keys and defaults.

Only Bio2TIFF and Movies run from the webapp. You start every other stage from the command line.

| Page | What you do there |
|---|---|
| **Bio2TIFF** | Choose the positions, frames and channels to export, and run the export. A channel with no name is not exported; naming it ticks it. **Contrast adjustment**, [Fluorescence is expression](Pipeline-Stage-Commands#when-fluorescence-measures-expression) and *One strain is not fluorescent* ([[Segmentation and Identity]]) are here too |
| **Import TIFFs** (folded, on the same page) | Start an experiment from a folder of TIFFs when the raw file is gone ([[Command import tiffs]]) |
| **Crop / Stabilisation** | Draw each position's crop and stabilisation rectangles |
| **Pipeline Settings** | Set every stage's settings, in four groups: Preparation, Detection, Growth & Analysis, Compute |
| **Movies** | Set up and run timelapse movies ([[Command movies and single-track-movie]]) |
| **Optical Flow** | Switch on the two optional stages, both off by default: the flow field, and the growth rates computed from it. They run from the command line. Tick **Save flow visualizations** to keep the pictures of the flow |
| **Tracking Viewer** | Look at the tracked cells, frame by frame (below) |
| **Lineage Cladogram** | A 3-D family tree: depth is time, and colour is mean growth. Pick a position, channel and split. Drag to rotate, scroll to zoom, click a node to open its track. **Show** draws all lineages, or only the lineage of the **Track** you type |
| **Inspect** | Read a raw file's metadata without running anything (below) |
| **HPC / SLURM** | Set the twelve `slurm` settings, and write the scripts with **Generate SLURM scripts** ([[Command generate-slurm]]) |
| **Notifications** | Set up Telegram, Discord or email ([[Command notify]]) |
| **Advanced JSON** | Edit the config's text (*Saving*, below) |

**On Pipeline Settings**, three sections are easy to miss, and **Preview** (below) shows one segmented frame:

- **Excluded positions** (`growth_analysis.excluded_positions`) sets positions aside, one `Pos02: reason` per
  line. The reason is required. The position leaves every level statistic and keeps its own outputs
  ([[Analysis Growth Analysis]] → *A position you exclude*).
- **Reporter-only exclusions** (`acquisition.reporter_excluded_positions`) sets aside only a position's
  reporter readout, when **Fluorescence is expression** is on. Its growth is kept
  ([[Pipeline Stage Commands]] → *A position whose reporter readout is wrong*).
- **Proximity & interface** holds the interface distances and threshold, which define the `interface_<R>um`
  scopes, the radius sweep, and the limits of the interaction model's screening length ℓ<sub>s</sub>.

**The Segmentation Workbench** (under Utilities) holds the Omnipose settings and three things to do with them:
preview a frame, correct its masks, and train a model on the corrections. Its settings are saved as you type,
like those of Pipeline Settings.

**Preview** shows what the Omnipose settings on the page do to one frame:

1. Pick a **Position** and a **Channel**. Leave **Frame** blank for the middle frame.
2. Press **Preview**. The first one also starts Omnipose, so it takes longer than the next.
3. Compare the cell outlines with those of the saved mask of that frame, when there is one.

- The preview saves no mask. A setting you change for it is saved as any edit on the page is, and the next
  run then segments again: set it back if you do not keep it.
- The segmentation stage's own code makes it, so a run with the same settings on the same computer gives the
  same mask. The exception is a run that had to change its settings because Omnipose failed on a frame. The
  page says so when that run made the saved mask.
- Cells shown in blue are border cells: they touch the rim of the frame and are not segmented on purpose, by
  any run and any model. The editor shades the rim in the same blue.
- The **Frame** box takes only the frames that a run reads of that channel.
- A channel whose masks come only from Phase has no preview: preview Phase. Where Omnipose's masks of a
  channel only help to colour the cells, the page says so.
- It needs the `omnipose` environment on the computer that runs the webapp. If it is missing, the page gives
  the command that installs it.
- Omnipose stays loaded for the next preview. It stops when you close the webapp, or after some time
  without a preview (below, in seconds), and then its GPU memory is free again.

| Constant | Value |
|---|---|
| `friendchip.webapp.segmentation_sidecar.SIDECAR_IDLE_S` | 600 |
| `friendchip.runners.segmentation.BOUNDARY_THICKNESS_PX` | 3 |

**Correct a mask by hand** from the preview, to make examples that Omnipose can be trained on (below).

1. Press **Correct the preview…** or **Correct the saved mask…** under the picture you want to start from.
2. Correct the cells with the tools below. **Undo** and **Redo** go back and forward through every step.
3. Press **Save correction**. It is listed under **Saved corrections**, to edit again or delete.

| Tool | Key | What it does |
|---|---|---|
| Select | V | Click a cell to select it. **Delete cell** (Delete) removes the selected one. |
| Brush | B | Adds to the selected cell. With none selected, it adds to the cell you start in, or draws a new one on the background. It never paints over another cell. **New cell** (N) clears the selection. |
| Erase | E | Erases any cell under it. |
| Split | S | Drag a line across a cell, from outside it to outside it. The parts stay in contact, as two cells. |
| Merge | M | Click a cell, then each cell to join to it. |
| Link | L | Marks two touching parts as one cell, or unmarks them (below). |
| Pan | H | Moves the picture. So does dragging with Space held. The wheel zooms, and 0 fits the picture. |

Without a mouse, the arrow keys move a cross over the picture (10 pixels with Shift), and Enter puts the tool
down and lifts it. `[` and `]` change the brush, and O hides the outlines.

**Link** is for a cell that bends and touches itself. One label would hide that contact from the training.
Split the cell into parts, then link each part to the one that continues it, and leave the parts that only
touch unlinked.

Saving puts the labels in order, and the page says what it changed:

- Each connected piece is one cell. The largest piece of a cell stays, whatever its size.
- A loose piece becomes a cell of its own from the number of pixels below on, and is removed under that. Pieces
  that meet at a corner are connected.
- A link between parts that are not in contact is removed.

| Constant | Value |
|---|---|
| `friendchip.webapp.training_pairs.MIN_LOOSE_PIECE_PX` | 30 |

A saved correction is four files in `Segmentation_training/<Position>/<Channel>/`, in the names Omnipose's own
training looks for:

| File | What it holds |
|---|---|
| `<frame>.tif` | the image as the segmentation stage reads it for Omnipose: turned, stabilised and cropped, before Omnipose's own scaling and the pre-smoothing |
| `<frame>_masks.tif` | the corrected cells, one 16-bit number each |
| `<frame>_links.txt` | the links, one pair of numbers per line; empty when there are none |
| `<frame>_pair.json` | the frame it is from, what it started from, and the segmentation settings on the page |

- No stage reads the corrections. A correction changes no saved mask, no setting and no result.
- A frame has one correction. The page asks before it replaces one that you did not open.
- A correction keeps its own image. If you move the crop later, it still fits its labels.
- [[Work Locally]] copies corrections back by default, because no run can make them again.

**Train a model** on the corrections, when Omnipose keeps making the same mistake on your images and no setting
helps:

1. Correct ten or more frames in which Omnipose does badly, from several positions.
2. Under **Train**, pick **Phase** or **Fluorescence** and press **Train on the corrections**. The menu says how
   many corrections each has. The training starts from the built-in model and takes some minutes on a GPU, and
   much longer without one.
3. Look at the picture of the new model and read its table (below).
4. If the model is better, press **Use as the Phase model**, or pick it in the **Phase model** menu under
   **Set**, which lists every model trained in the experiment. The next segmentation run does every frame of the channel again and names the model file in its log. To
   go back, pick the built-in model in the menu.

- A training changes no setting, no mask and no result. Until you press **Use**, a model is only listed.
- Choosing a model also ticks, under **Use these settings on**, the channels it was trained on: a model is used only there.
- The corrections of both fluorescence channels train one model.
- Training always starts from the built-in model, never from one you trained before. After more corrections,
  train again on all of them.
- The corrections are trained at the pre-smoothing now on the page, as a run would segment them.
- A few made-up frames without cells are trained on too, so that the model does not learn that every frame is
  crowded.
- After the training, the edge of the cells is set on the frames the model learned from, so that the **Mask
  threshold** on the page gives cells as wide as your corrections. If you change that setting later, train again.
- **Stop**, closing the webapp or a failure saves nothing. The preview waits until a training ends.
- It has been tried on an NVIDIA GPU only. It needs several GB of free GPU memory, and uses fewer examples per step when less is free. With too little,
  the page says how much is missing.
- A model is three files of one name in `Segmentation_training/models/`: the network, a `.json` with the
  corrections it learned from, those held out, the settings and the table's numbers, and a `.png`, the
  picture. Delete them to remove a model.
- **To use a model in another experiment**, copy the three files into that experiment's
  `Segmentation_training/models/`. It is then listed there and in the menu. The setting holds the
  path from the experiment folder, so the experiment can move with its model.

**How to read the picture and the table.** Some corrections are held out: the model never learns from them.
Both models then segment those frames, as a run would. The picture shows one piece of a held-out frame
three times: as you corrected it, by the built-in model and by the trained one. It is the piece where the models
are most often wrong or disagree, because a whole frame of a thousand cells shows no single one. A cell in red
matches none of yours. The table counts the whole of every held-out frame.

| Row | What it says | Better is |
|---|---|---|
| Cells found, overlap over 50%, 75%, 90% | cells whose outline agrees with your correction by at least that much, out of all found, missed and extra cells | higher |
| Cells found in empty frames | how many cells the model finds in a few made-up frames of noise, which hold none | lower |
| Cells gone in the next frame | cells with no counterpart one frame later. Some do leave through the opening | lower |
| Cells that appear from nowhere | cells with no counterpart one frame earlier | lower |
| Cells that merge with another | two cells that become one in the next frame, which bacteria do not do | lower |
| Cells that change size by over a quarter | cells whose area jumps between two frames | lower |
| Cells with a ragged outline | cells that fill little of their convex hull | lower |

- The rows about the next frame come from a few frames in a row around a held-out one, and need no correction.
- Whole positions are held out, because two frames of one position show mostly the same cells. With corrections
  from one position only, its last frames are held out, and the page says that the numbers are then too good.
- Compare the two columns, not a column with 100%. A model that gains on the held-out cells but has more ragged
  outlines or merged cells can still track worse.
- With one or two held-out frames, a small difference means nothing. Look at the masks too: put the model in the
  box and press **Preview** on frames you did not correct.

| Constant | Value |
|---|---|
| `friendchip.webapp.model_training.MIN_CORRECTIONS` | 2 |
| `friendchip.webapp.model_training.HELD_OUT_SHARE` | 0.2 |
| `friendchip.webapp.model_training.TRAINING_STEPS` | 250 |
| `friendchip.webapp.model_training.FOLLOWED_FRAMES` | 9 |
| `friendchip.webapp.model_training.AREA_JUMP` | 0.25 |
| `friendchip.webapp.model_training.RAGGED_SOLIDITY` | 0.85 |

**In the Tracking Viewer**, press **Scan Datasets**, then pick a position, channel and split.

- Play at 5, 15 or 30 frames per second, step, or type a frame.
- Tick the image, outlines, centroids, daughters and lineage on or off, and set the overlay's opacity.
- **Fill** chooses the column that colours the cells; **?** explains the colours.
- Click a cell, or type its **Track** id, to see its values, its lineage and its history. **Division** jumps
  to the frame where its daughters appear.
- A position with two fluorescence channels also has an overlay. The prototroph is drawn on top.
- There is no growth column until `growth_analysis` has run on the current tracks. There is none for a
  channel that was tracked over the whole movie and has splits: its rates are in each split's own table.

**On Inspect**, pick a raw file from the experiment, or type a path under the source directory or the origin.
Before you choose an experiment, any `.lif`, `.nd2` or `.tiffset` is allowed.

- **Scan Summary** lists each position's frames, size, planes and channels. An `.nd2` also shows the
  diagnostics in its footer and the `nd2` library's metadata.
- **Deep Inspect** needs a **Position**; without one you get the summary. It adds the reader's attributes,
  the OME-XML (the first 2,000 characters unless **Full XML** is ticked) and the statistics of each channel
  in the first frame.
- **Engine** chooses the reader: `auto` (both, for an `.nd2`), `bioio`, or `nd2` (`.nd2` only, and no deep
  output).

### Saving

Most pages save themselves about 0.6 s after your last edit. A rectangle you draw is saved after about
0.8 s. The exceptions:

| Page or button | What it saves |
|---|---|
| **Start TIFF Extraction**, and **Import and export** | Waiting edits are saved first. The import form's own boxes are not settings and are not saved |
| **Test Extraction** | Nothing. The test uses the page as it stands, with edits that are not saved yet |
| **HPC / SLURM** | The twelve settings as you typed them, only when **Generate SLURM scripts** succeeds. A path worked out from the share roots goes into the scripts only. If the config cannot be saved, the page says the scripts were written and the settings were not. The `friendchip generate-slurm` command saves nothing |
| **Advanced JSON** | The text, only on **Save Raw JSON**. A key you delete comes back with its default. **Validate Raw JSON** checks the text without saving |

Save Raw JSON refuses a `selected_splits` (`growth_analysis`, `growth_time_analysis`, `growth_radius_analysis`)
that is neither a list nor `null`.

Pipeline Settings does not save while no position or no channel is selected. It also refuses a denoising
parameter that the stage cannot use, and names it.

**Other values that do not fit their box** are corrected when they are saved. A line under the page's heading
names the box and its key, what you typed and what was saved. A box you leave blank takes its default without a line.

| You type | What is saved |
|---|---|
| something that is not a number | the default |
| a number outside the box's range | the nearest end of the range |
| a fraction where a whole number is needed | the whole number below it (2.7 saves 2) |
| more decimal places than the setting keeps | the rounded value |
| a significance alpha of 0 or 1 | the default |
| a **Max GPU jobs** of 0 or below, under Compute | the default |
| a GPU job limit between 0 and 1, such as 0.5 | 1 |
| a radius sweep whose start is above its end | the two, swapped |
| an interface distance that is not above 0, or is beyond any chamber | the list without it |
| a movie grid with fewer than 1 row or column | 1 |
| a channel's display range that is not a number | no display range |
| a timelapse label whose start frame is not a whole number above 0 | the labels without it |
| a channel colour the movies cannot read, such as `oklch(...)` | the colour of the swatch; white if the request did not come from the page |

**A menu keeps a value it does not offer.** Say you set a denoising strength of 10 by hand in the config file.
The menu shows *10 (stored, not on this list)*, and every save keeps it until you choose another. A value
the stage does not know is kept too. Most stages then run their default, with a warning in the log.

Over SSH, the directory picker shows only your home directory.

If you write your own program against the webapp, send each request's body as a JSON object. JSON of
another type, such as a list, is refused with HTTP 400. A body that is not JSON is read as an empty object.

### Timelapse splits

A **split** is one condition of the timelapse, for example `baseline`, `starved` or `starvedDrug`. Each split
is analysed on its own, and splits are never pooled. Set them in Pipeline Settings → **Data Selection** →
**Timelapse splits**. Each row has a name, a start frame and an End.

- A **blank End** runs to the frame before the next split's start. The last split runs to the end of the
  export. A blank End stays blank, and moves when you move the next start.
- A **typed End** is kept, so it can leave a gap.
- Frames outside every split are not analysed.

A line beside **+ Add split** says what the save changed:

| The row | What happens |
|---|---|
| starts outside the frame range | not saved |
| has no name, no start frame, a start below 1, or a number that is not whole | not saved |
| ends below its start, or past the end of the range | the End is pulled back into the range. An End below the start makes a split of one frame |
| shares frames with another split | saved as typed, and the shared frames are named. Remove the overlap yourself |
| has a name that would share an output folder with another, has no letter or digit, or is reserved | the whole save is refused |

A row that was not saved stays on the page for you to correct. The frame range comes from the Bio2TIFF page's
frame ranges, else from the frame count the scan found, else it is 1–1000.

**In the file:**

| Key | Holds |
|---|---|
| `splits.split_ranges` | the splits in start order, each `{"name", "start_frame", "range": [start, end]}`. An entry whose `range` is not two whole numbers is skipped without a message |
| `splits.selected` | the names. Among the stages only `growth_of` reads it; the analyses take theirs from `growth_analysis.selected_splits` |
| `splits.auto_ends` (default `[]`) | the splits whose End you left blank. No stage reads it. If you edit the last split's `range` by hand, take its name out of this list, or the next save extends it again. If you edit another split's `range`, its End shows as a number and is kept |

### Turning a tilted chip

**Rotation (degrees)** on the Crop / Stabilisation page turns the image. A positive angle is
counter-clockwise, and the limit is `MAX_ROTATION_DEG` either way. **Grid** draws straight lines to compare
the chamber walls with, and **Apply to all images** sets the angle on every exported image.

You draw the rectangles on the turned image, and every stage that crops turns its frames in the same way.

- A rectangle that reaches into the empty corners is refused, at the save and by the stages. If turning pushes
  a saved rectangle into a corner, the page names it.
- A turned image needs a crop. A stage that crops refuses, by name, a turned position without one.
- Changing the angle makes every stage from denoising and segmentation on run again.

[[Guide Draw Crop and Stabilisation Rectangles]] shows each step.

| Constant | Value |
|---|---|
| `friendchip.image.rotation.MAX_ROTATION_DEG` | 10 |

### Drawing the crop and stabilisation rectangles

**Nothing can regenerate these rectangles.** Everything else in an experiment is made from the raw images. For
where each rectangle goes, see [[Guide Draw Crop and Stabilisation Rectangles]].

| Way to draw | What it does |
|---|---|
| **Drag** | draws the active rectangle |
| **Click** | places the active rectangle at the click: a chamber-sized box for **Crop**, a full-width strip over the bright label row for **Stabilisation** |
| **Seed Remaining Positions** | proposes both rectangles for every position you have not drawn, from the ones you have |
| **Import** | proposes both rectangles for every position named in a file |

**Seed and Import only propose.** A proposal reads *proposed, not saved*, and looking at it does not save it.
Step through with **Next**, look at each one, and press **Save & Continue**. Changing a proposal also accepts
it. Proposals you did not accept are gone when you reload the page.

> **Look at every proposal.** Seed cannot tell you which of its proposals are poor. If the chamber entrance is
> much brighter than the label band, Seed can take one for the other without a message.

**Seed** needs at least 3 positions drawn by hand. If your chip has positions both ways up, draw at least one
of each.

**Import** reads a FriendChip config, or an older tool's `crop_stab_config.json` or `config.json`. Type the
file's path; it can be anywhere the server can read. The file must describe the same export, because its
rectangles are read as raw-frame pixels.

Both list the positions they skipped, with the reason: not exported yet, not in the file, turned by another
angle, overlapping rectangles, or a rectangle outside the frame.

**Finish Cropping** does not save proposals. If every position already has saved rectangles, the first press
says how many proposals are not saved. Press it again to drop them and keep the saved rectangles. Any edit,
save, Seed or Import in between brings the message back.

**What is refused.** The save refuses a rectangle that overlaps its partner or leaves the frame, and gives the
frame's size. When no exported frame is there to measure, the save goes through and says so. The stages check
again, because a config edited by hand can hold anything. `denoising`, `segmentation`, `lineage`, paired
`optical_flow`, `movies` and `data_quality` refuse such a position by name, and the other positions go on.
`movies` checks when its source applies the rectangles: `crop_stab`, `crop_stab_denoised` or `lif`.

A rectangle that is empty or starts below 0 is refused too. Without an exported frame, the stages cannot check
the frame's size.

**In the file**, a position's rectangles are `crop_stabilisation.positions.<PosNN>.cropping_rect` and
`….stabilization_rect` (with a `z`). Each is `[x0, y0, x1, y1]` in raw-frame pixels, and the right and bottom
edges are not included. `cropping_rect_frame` records the frame you drew on. A stage warns when that frame is
no longer in the export.

### Several chambers in one image

One crop around two chambers mixes them: depths, neighbour densities and reporter backgrounds run across the
wall. `data_quality` names such a crop (`crop_walls`). Cut the image into chambers instead.

**To cut an image**, press **Add chamber** under *Chambers*.

1. The first press makes two chambers. Chamber 1 keeps the rectangles already drawn. Chamber 2 gets the same
   stabilisation rectangle and needs a crop.
2. Each later press adds one chamber, with the first chamber's stabilisation rectangle.
3. Draw each chamber's crop by hand. Seed and Import do not propose for chambers.

You can also add the chambers first and draw afterwards. A stabilisation rectangle drawn on one chamber is
given to every chamber of the image that has none. Click another chamber's dashed crop, or its button under
*Chambers*, to switch to it.

Add chamber is refused while the image holds an unsaved proposal, or while one of its two saved rectangles has
been cleared and not redrawn. Two chambers' crops may not overlap, because cells there would be counted in both.
The save refuses it, and so do the stages that check the rectangles.

**What a chamber is called.** Pos02's second chamber is **Pos02-02** on the page and in every message, figure,
folder and file name. Write it like that wherever you write a position. The form `Pos02.2` is refused.

In a table's `position` column and in the sample sheet, a chamber is a number: `CHAMBER_NUMBER_OFFSET` + the
image's number × `CHAMBER_NUMBER_BASE` + the chamber's number. Pos02-02 is 10202. `growth_data.csv` and
`data_quality_report*.csv` also hold the name, in `position_label`.

| Constant | Value |
|---|---|
| `friendchip.runners._helpers.scope.CHAMBER_NUMBER_BASE` | 100 |
| `friendchip.runners._helpers.scope.CHAMBER_NUMBER_OFFSET` | 10000 |
| `friendchip.runners._helpers.scope.MAX_CHAMBERS_PER_IMAGE` | 99 |

An image holds at most `MAX_CHAMBERS_PER_IMAGE` chambers, and only an image numbered below
`CHAMBER_NUMBER_BASE` can have them. `bio2tiff` refuses an acquisition with
`CHAMBER_NUMBER_OFFSET` positions or more.

**What a chamber shares with its image.** It uses the image's TIFFs, frame times and angle. It uses the image's
row of the sample sheet, unless the sheet has a row for the chamber's own number.

**Selecting chambers.** The image itself is no longer analysed. Selecting Pos02, on Pipeline Settings or with
`--positions Pos02`, selects all its chambers, including ones you add later. Each chamber also has a box of its
own. A new chamber is ticked when the whole image was selected, and the message says so. The Movies page works
in the same way. A movie shows a chamber only from a source that applies the crop; `raw` and
`lif_no_crop_stab` give one movie of the whole image. The first Add chamber gives a multipanel slot that named
the image to chamber 1.

**Excluding chambers.** In **Excluded positions** and **Reporter-only exclusions**, a line naming the image
covers all its selected chambers, now and later. A line naming a chamber wins over the image's line for that
chamber. The save refuses a line without a reason, and an image's line when none of its chambers is selected.

**To remove a chamber**, show it, press **Remove chamber** and confirm. The chamber's rectangles are removed from
the config.

- The other chambers keep their numbers, and the next Add takes the number after the highest.
- When one chamber is left, the image is one position again, with that chamber's rectangles.
- The removed chamber's name leaves the position selection, the exclusions and the Movies lists.
- That last chamber's selection and its own exclusion line, with the reason, pass to the image. The line
  replaces one the image had.
- If the image is then not selected, the exclusion line is removed.
- An image's exclusion line goes when the removal leaves nothing selected that it covers.
- The message says what changed, and gives the reason of any exclusion that was removed. Read it, and type the
  exclusion again if you still need it.
- A removal that would leave no position selected is refused. An emptied Movies selection is allowed: the movies
  then use the positions on Pipeline Settings.
- A multipanel movie slot that held the chamber becomes empty.

Nothing on disk is deleted by either button. Outputs written under the image's own folders, or a removed
chamber's, stay where they are, and `friendchip status` names the image's ([[Command status]]).

**In the file**, a chamber is an entry under its own name, with the image in `source`:
`"Pos02-02": {"cropping_rect": …, "stabilization_rect": …, "source": "Pos02"}`. An entry whose `source` does
not match its name is read as an ordinary position, with a warning.

### Watching a run

Bio2TIFF and Movies show a **progress bar** above their log, such as `45% · 9/20`. The count is of finished
positions. The percentage also includes the position being worked on. After a failure the bar turns amber
and adds `· N failed`.

Bio2TIFF has a second bar, at the top. It shows how much of the configured export exists **on disk**, and it
unlocks the next pages. It follows your selection: if you add positions or frames, it counts again.

## Working on a local disk

The **Work locally** card on the Bio2TIFF page runs the pipeline on a local disk while the experiment stays on
a network share. From then on your settings are written to the working directory, and only **Finish working
locally** brings them back. See [[Work Locally]], and its *How it works* for what still reads the origin.

### Editing the config file while the webapp is open

You can. Before each save the webapp checks whether the file has changed. If it has, the webapp keeps your
edits to the file and adds its own. A setting changed in both places takes the browser's value. The page may
still show the old value of a setting you changed in the file.

To replace the whole config, use **Advanced JSON** → **Save Raw JSON**.

## Config health (what opening the webapp does to your config)

**Opening an experiment in the webapp rewrites its config file.** The webapp:

- adds each missing key, with its default. A value you set is not changed;
- copies a renamed key's value to the new name, when the new name is absent;
- rewrites an old interface threshold, and an old `0` of the peak-correlation floor, as the values every run
  already uses;
- replaces a pixel size per channel by the one value every run uses. The other values are dropped;
- may complete the channel names and selection from what an older config recorded;
- writes `run_pipeline.sh` again, unless you have edited it.

When this changes a value or adds a key, the webapp first keeps the old file as `friendchip_config.json.old`.
Opening a config that is already current does not replace that copy.

**If that copy cannot be written**, the config file stays as it was, and the webapp opens with the completed
settings. The next save tries the copy again, and is refused with the reason until it succeeds. Your original
file is never overwritten without a copy. Make the experiment directory writable to cure it.

Until then, **Use working directory** and **Finish working locally** are refused for that file too. The results
of a Bio2TIFF run wait in the open webapp, and the next save that succeeds writes them.

**If the config file cannot be read**, for example because it is not valid JSON, the webapp does not open the
experiment and names the file. Commands stop in the same way, with exit code 1. Correct the file by hand and
try again.

**The banner.** A banner at the top lists the keys that were added:

> Config health (installed 0.12.2) — 7 key(s) added to your config on open (it was written by
> 0.11.0); previous version kept as friendchip_config.json.old.

It also says when the file was left as it was, and names each switch that is not `true` or `false` (rule 4,
below). You can dismiss it.

**An edited `run_pipeline.sh` is the exception.** Script generation deliberately leaves a script you have
edited alone. The banner then names the stages the script would not run. Press **Update config**, and confirm, to replace it.
The old script is kept as `run_pipeline.sh.old`.

**Update config** does the same as `friendchip migrate`. It also removes keys that nothing reads any more: an
old name beside its new one, such as `lambda_min_microns` or `lambda_max_microns`, and retired keys such as
`lambda_min_r2`. Editing one of those has no effect. The banner does not appear for these keys alone: run
`friendchip migrate`.

To use these from a program: `GET /api/config/health` reports the added keys (`missing_keys`) and the old names
(`superseded_keys`), and `POST /api/config/migrate` updates the config of the open experiment.

`schema_version` in the file is not a test of whether the config is current. FriendChip compares the keys.

## Four important config rules to know

**1. A `0` is a real value.** It does not mean "use the default". An `interface_threshold` of `0.0` is used as
0.0. The exceptions say so where they are described.

**2. Partly filled metadata stops an analysis.** If some positions have a dose and others do not, the stage stops
with an error. Complete the sheet. An analysis runs ungrouped only when no position has a level
([[Experiment Factors]]).

**3. A misspelled word runs the default, with a warning.** The warning names what you typed and the valid words.
Upper and lower case do not matter, and a blank setting takes the default without a warning. These settings
take one of a fixed set of words:

- `compute.backend`, `denoising.method`, `denoising.params.wavelet_mode`
- `segmentation.gfp_derivation.identity_rule`
- `optical_flow.pairing_mode`, `growth_of.analysis_type`
- `movies.layout`, `movies.tiff_source`, `movies.gpu_encode`, `movies.colour_preset`, and each channel's
  `paint`, `paint_background` and `range_unit`
- `growth_movies.movie_smoothing_method`, `growth_movies.brightness_scale.mode`,
  `growth_radius_movies.movie_smoothing_method`
- `notifications.backend`, `notifications.email_transport`
- the `FRIENDCHIP_PROGRESS` environment variable

A misspelled `denoising.method` also loses the parameters you set for the method you meant.

**4. A switch is `true` or `false`, without quotes.** Examples are `growth_analysis.calculate_growth`,
`tracking.use_gpu`, `optical_flow.enabled` and `movies.channels.<channel>.enabled`.

| The file holds | What happens |
|---|---|
| `"false"` in quotes, `0` or `1` | The stage that reads the switch stops, and so do its `verify` and `plan`. The message names the setting and the cure |
| nothing, or `null` | The default |
| a wrong value for a notification switch | No stage stops. The switch counts as off, with a warning; `smtp_starttls` stays on |
| a wrong value for `acquisition.fluorescence_is_expression` or `acquisition.nonfluorescent_strain` | Every stage stops before it starts. `friendchip status` reads it as off, with a warning |

The banner names such a switch. Saving its page writes what the box shows. **Update config** does not change it.

### Settings that are in pixels

These five sizes are in pixels, chosen on images at 0.13 µm per pixel. They do **not** follow
`growth_analysis.pixel_size_um`. If your pixel size differs, check that they still fit.

| Pixel value | What it bounds | Where it is set |
|---|---|---|
| `tracking.max_distance` | how far a cell that overlaps nothing in the next frame may move and still be linked (default 50 px) | Pipeline Settings → Tracking & Lineage → **Max distance (px)** |
| `growth_of.margin` | how far the region for optical-flow growth stays from every edge of the field (default 30 px) | Optical Flow → **Margin (px)** |
| Omnipose's smallest object | objects under `OMNIPOSE_MIN_SIZE_PX` px are dropped; an area, counted in pixels | Pipeline Settings → Segmentation → **Smallest object (px)** (`segmentation.omnipose.min_size`), for the channels in **Use these settings on**; other channels use the constant below |
| Omnipose's edge cleaning | a tracked mask within `BOUNDARY_THICKNESS_PX` px of the crop's edge is removed | fixed |
| the stabilisation's second search | when the fine alignment of a frame fails, the rectangle is looked for up to `_MAX_SHIFT` px to each side, and the shift cannot be larger | fixed |

| Constant | Value |
|---|---|
| `friendchip.runners.segmentation.OMNIPOSE_MIN_SIZE_PX` | 30 |
| `friendchip.runners.segmentation.BOUNDARY_THICKNESS_PX` | 3 |
| `friendchip.runners._helpers.imaging._MAX_SHIFT` | 50 |

## The Compute section (adaptive hardware)

FriendChip measures the free GPU memory, free RAM and processor cores when a stage starts, and chooses how many
jobs to run. The `compute` settings are **upper limits**, not fixed numbers. On a SLURM node it uses the job's
share, not the whole node.

| Key | Default | Meaning |
|---|---|---|
| `max_gpu_jobs` | 6 | The most positions that `segmentation`, `tracking` and `lineage` run at once **on one GPU**; several share the card. `0` means the default here. The webapp offers 1–64. See *Per-stage GPU ceilings* |
| `ram_headroom_frac` | 0.75 | The share of the free RAM a run may use, 0–1. Lower it on a shared computer. `0` runs one job at a time |
| `ram_reserve_gb` | 8 | RAM in GiB left for others. It is taken off before the share above. A config without this key leaves nothing for others; opening it in the webapp adds the default |
| `gpu_mem_per_job_mb` | 0 | GPU memory per position, in MiB. `0` works it out from the crop's size |
| `gpu_mem_headroom` | 0.15 | The share of free GPU memory left unused, 0 to under 1. Raise it if a stage runs out of GPU memory beside another program |
| `bio2tiff_max_positions` | 0 | How many positions `bio2tiff` reads at once. `0` decides from the storage: 4 on a network share, 8 on a local disk, 4 when it cannot tell (as on macOS) |
| `bio2tiff_read_batch` | 8 | Frames per channel that `bio2tiff` reads in one request. More is faster over a network and needs more memory |
| `max_cpus`, `max_ram_gb` | 0 | The cores and RAM (GiB) FriendChip may count on. `0` measures them. The reserve and the share above still apply |
| `max_gpus` | 0 | **Changes nothing today.** A stage uses the first GPU it can see. Choose another with `CUDA_VISIBLE_DEVICES` |
| `max_retries` | 1 | How often a job is run again after its worker process died. `0` means never |
| `retry_backoff_s` | 5 | Seconds to wait before running it again |
| `backend` | `native` | How jobs run: `native`, `process`, `thread` or `serial`. With `thread` and `serial`, `segmentation` and `tracking` run on the processor even when there is a GPU. `FRIENDCHIP_PARALLEL_BACKEND` overrides it for one run, and a few loops fix their own ([[CLI Common Flags]] → *Environment variables*) |

**How RAM limits the jobs.** A stage runs (free RAM − reserve) × `ram_headroom_frac` ÷ its estimate per job. It
always runs at least one job.

**A wrong number** (a word, a negative number, or one outside its range) is named in the log and read as the
default. A number in quotes (`"4"`) is read as that number.

**A stage that runs out of memory** is not cured by retries or by waiting. Lower `ram_headroom_frac` or raise
`ram_reserve_gb`. Only a worker process that dies is run again, on the `native` and `process` backends. A job
that stops with an error counts as failed. On `process`, `max_retries` counts crashes of the whole pool of
workers, not of one job.

**Under SLURM without a readable memory limit**, FriendChip counts the whole node's RAM and says
`[allocation] SLURM gives no readable memory grant`. Set `compute.max_ram_gb` to the job's `--mem`.

**How many jobs ran.** Each stage prints the number:

| Line | Read |
|---|---|
| `[parallel] RAM-adaptive: backend=… jobs=… avail=…GiB budget=…MiB headroom=… → effective cap=N` | `N` jobs at once |
| `bio2tiff`: `<file>: N concurrent position(s) (I/O cap …, RAM admits …; …)` | `N` positions at once, and what limited them |
| `segmentation` and `lineage`: `GPU×N` or `N worker(s)` | `N` on the GPU, or on the processor |
| `tracking`: `gpu_jobs=N` or `cpu_jobs=N` | `N` on the GPU, or on the processor |
| `[compute] allocation names 0 GPU(s) — using the CPU fallback (N worker(s)) …` | the job was given no GPU, so the stage runs on the processor |

After an interrupted run, `friendchip cleanup` lists what the run left behind, and `--apply` removes it. It is
safe to run beside a healthy run: anything it can attribute to a live session is left alone.

### Per-stage GPU ceilings

Tracking gains from more jobs at once than segmentation does. Two stages can therefore have their own limit:

| Key | Default | Meaning |
|---|---|---|
| `compute.max_gpu_jobs` | 6 | the limit for every GPU stage without its own; `lineage` always uses it |
| `tracking.max_gpu_jobs` | 12 | the limit for `tracking` |
| `segmentation.max_gpu_jobs` | 0 | the limit for `segmentation` |

**`0` means "use `compute.max_gpu_jobs`"** in the two stage keys. So does a missing key or a wrong number.
In all three keys, a value between 0 and 1 (`0.5`) means one job at a time, and the log says so.
On Pipeline Settings, such a value in any of the three boxes is saved as `1`, and the message after the
save says so.

A higher limit does not force more jobs. The stage still runs only as many as the GPU memory, the cores and the
RAM allow. All three are on Pipeline Settings.

On one 12 GB GPU with 24 cores, segmentation gained nothing above 6 jobs, and tracking still gained at 16. A
limit of 16 takes almost all of that GPU's memory, so set it only on a computer you do not share.

## Metadata (`Metadata.txt`)

Put a `Metadata.txt` beside the raw file, with one row per position. It says what each position holds: the
strains, the cell types, the medium and the dose. `growth_analysis` writes what it read to
`Growth_rates_analysis/factors.csv` and `factors.json`.

The cell types come from the sheet. To override them, set `general.experiment_type` (Pipeline Settings → Growth
Visualization & Statistics → **Cell types**) to `ProtAux`, `AuxProt`, `AuxAux` or `AuxAuxSwapped`.
[[Experiment Factors]] explains the sheet, the four types and the colours.

## `analysis.factors`: the grouping axis

| Key | Default | Meaning |
|---|---|---|
| `analysis.factors.group_by` | `"auto"` | The factor that every comparison groups by. `"auto"` takes the one treatment column that varies, and `"none"` pools every position |
| `analysis.factors.dose` | `"auto"` | The numeric factor for dose-response. `"none"` turns dose-response off |
| `analysis.factors.dose_splits` | `[]` | The splits in which the treatment was applied (**Dose applied in splits**). **Empty means unknown, not "no dose"** |

[[Experiment Factors]] says what each value does, and when FriendChip refuses to choose.

## Edge cases

| Case | What to know |
|---|---|
| Results from an earlier version whose config, edited by hand, held a misspelled word | That version used the word without a warning. A wrong `optical_flow.pairing_mode` ran **unpaired** flow, a wrong `growth_of.analysis_type` ran the **single** region, and a wrong `growth_movies.brightness_scale.mode` used another brightness window. A `movies.colour_preset` in another case, such as `protaux`, drew the default colours. Run those stages again |
| Results from an earlier version whose config held a quoted `"false"` | That version read it as **on**. Correct the switch and run the stage again |
| `backend: "ray"`, or the Movies presets `P+A`, `A+A` and `custom` | Read as their replacements, without a warning |
| A chamber drawn under the old naming (`"Pos202"`) | A warning gives its new name. Rename it in the config, and rename every folder and file named after it, except a raw `.lif` or `.nd2`. Then run the analyses again |
| A chamber exclusion written by an earlier version | It covers only the chambers it names. Type the image's line again to cover chambers added later |
| A config without `splits.auto_ends` | Every End shows as a number. Clear an End to make it follow the next start |
| TIFFs exported by an older version | The bar at the top of the Bio2TIFF page counts every file, which is slow on a network share |
