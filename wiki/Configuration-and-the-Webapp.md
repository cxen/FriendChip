# Configuration and the Webapp

> Task-first guides: [[Guide Process a New Experiment]], [[Guide Start from TIFF Files]] and [[Guide Draw Crop and Stabilisation Rectangles]].

Everything FriendChip does is driven by one JSON file: **`friendchip_config.json`**. This page
explains the config, the webapp that edits it, and the rules about where it lives.

## The config file

- It always lives at **`<source_directory>/friendchip_config.json`** — next to your raw data.
- `source_directory` may be **relative**, and then it is relative to the config file, never to the
  directory you run a command from: `"."` means "the directory this file is in". FriendChip writes
  an absolute path when it creates a config, and keeps a `"."` you wrote when it saves one, so a
  directory whose config says `"."` can be copied or moved and still runs. The demo's
  `examples/friendchip_config.json` is written this way. The same holds for
  `paths.origin_directory` / `paths.working_directory` (Work locally).
- `paths.tiff_directory` (default `Tiff`) is where `bio2tiff` writes the TIFFs and every stage
  reads them: a relative value is relative to `source_directory`, an absolute one is used as it
  is (`~` is expanded). The cross-experiment commands (`aggregate`, `growth-database`,
  `study status`) and the notebooks read each experiment's frame times from that experiment's own
  setting. Work locally's *Exported TIFFs* copy-back copies the TIFF directory only when it is
  inside the working directory; an absolute one elsewhere was never staged, so it is skipped
  with a warning and left where it is.
- FriendChip refuses to write it anywhere else (this prevents clobbering another experiment's config
  or accidentally committing one to the repo). If a guard complains about the path, fix the
  `source_directory` setting — don't move the file.
- It has one section per stage (`bio2tiff`, `denoising`, `segmentation`, `tracking`, …) plus shared
  sections: `paths`, `experiment`, `crop_stabilisation`, `compute`, `notifications`, `slurm`.
- **The sections are written in pipeline order, not alphabetically**: identity first
  (`schema_version`, `friendchip_version`, `experiment`, `paths`), then acquisition, then every stage
  in the order it actually runs, then the infrastructure blocks (`notifications`, `outputs`, `slurm`,
  `compute`; `outputs` is an empty, reserved section that nothing reads). So the handful of keys
  you actually read sit at the top instead of scattered among the
  ~30 runner sections. The order is fixed, so a `git diff` of two configs still shows only real
  changes; a key FriendChip does not know about (hand-added, or from a newer version) is kept and
  appended after the ones it does, sorted.

You rarely edit it by hand — the webapp owns the UI.

### Keys FriendChip writes for you

A few keys are filled from a webapp page or a scan of the raw file, not from Pipeline Settings.
Set the ones you choose on the page named; leave the scan's own records to FriendChip, since the
next scan rewrites them.

| Key | Written by | What it holds |
|---|---|---|
| `experiment.notes` | the **Experiment** card on the Bio2TIFF page | Free text about the experiment. Nothing reads it; it is for you. The card's Name box shows the directory's name when `experiment.name` is blank, so the first edit of either box stores that name too |
| `positions.mark_and_find_groups_detected` | the scan of the raw file | The Mark-and-Find groups the file defines and the positions in each. `bio2tiff` reads it, and it gives the experiment its `Group` factor ([[Experiment Factors]]) |
| `positions.mark_and_find_groups_selection` | the Bio2TIFF page's position groups | Per group, the positions and frames to export: what `bio2tiff` exports. Set it on that page |
| `bio2tiff.detected_raw_channels` | the scan of the raw file | The file's own channel names, in its order: the rows of the Bio2TIFF channel table |
| `bio2tiff.reference_file` | the scan of the raw file; saving the Bio2TIFF page's position groups | The name of the raw file the scan read. Notifications name the experiment after it |
| `bio2tiff.detected_scene_count`, `bio2tiff.detected_frame_count` | the scan of the raw file; saving the Bio2TIFF page's position groups | How many scenes (positions) and frames the file holds: the Bio2TIFF page refuses a position or frame range past them |
| `bio2tiff.detected_scene_names`, `bio2tiff.detected_position_groups` | the scan of the raw file; saving the Bio2TIFF page's position groups | The file's scene names, and each Mark-and-Find group's positions and frame count, which the Bio2TIFF page lists |
| `bio2tiff.detected_channels` | the scan of the raw file; naming a channel (the Bio2TIFF channel table, or a declared name) | The channel names FriendChip uses, in the file's order. The fallback when `channels.selected` is empty |
| `bio2tiff.unnamed_raw_channels` | the scan of the raw file; naming a channel (the Bio2TIFF channel table, or a declared name) | The raw channels the scan could not name. They are never offered for selection; declaring a name for one selects it and takes it off this list |
| `bio2tiff.selected_groups` | the Bio2TIFF page's position groups; `configure --template` / `--init-only` | The Mark-and-Find groups taken for export (`--template` / `--init-only` take every group the scan found) |
| `crop_stabilisation.image_rotation_deg` | **Rotation (degrees)** and **Apply to all images** on the Crop/Stab page | Per exported image (`"Pos02"`), the angle every stage turns its frames by before the crop; its chambers share it. See *Turning a tilted chip* below |
| `crop_stabilisation.positions.<name>.source` | **Add chamber** / **Remove chamber** on the Crop/Stab page | On a chamber's entry, the exported image it is cut from (`"Pos02"`). See *Several chambers in one image* below |
| `experiment.source_directory` | `configure` and the webapp's directory picker, together with `paths.source_directory` | A second copy of the experiment directory. When both are set `paths.source_directory` is the one read; under **Work locally** only `paths.source_directory` moves to the working directory, so the two then differ (see *Working on a local disk* below) |

## The webapp

```bash
pixi run -e bioio friendchip configure
```

It prints the link to open: a free port the operating system picks each run, plus an access token
(`http://<host>:<port>/?token=<token>`); open that exact link. Without the token the page opens,
but every request it makes is refused, so nothing loads or saves. It is a Flask app (dark mode by
default; binds `0.0.0.0` automatically when run over SSH, and the link then names the server's
address, so you can reach it from your laptop). See
[[Command configure]] for flags. If you script against its endpoints, send each request's body
as a JSON object: a body that is a list, a string or a number is refused with a 400 that says so,
and nothing is saved.

### Layout

The header names the **experiment** (its configured name, or the directory) with the path as a
copyable chip, a status pill showing the latest message from any action (click it for the full
log), the theme switch, and **Close session**, which stops the `configure` server.

Above the four Workflow steps a **stepper** shows where you are: **1 Export → 2 Crop / Stab →
3 Settings → 4 Preview**, then **Run**. A step is done when its outputs exist — the same test that
unlocks the next tab — and locked until the previous one is. The Run node shows the
`bash <experiment>/run_pipeline.sh` command with a copy button: the pipeline runs from that script
in a terminal, not from the webapp.

A locked sidebar button says why: hover it for the full reason (the export's "N of M expected TIFF image(s)" count, or which positions still lack rectangles); on a wide window a short form shows under its name.

Sidebar groups:

- **Processing** — the Workflow steps Bio2TIFF, Crop/Stab, Pipeline Settings, then the optional
  Movies and Optical Flow (the flow field and the growth rates computed from it, on one page)
- **Viewers** — Tracking Viewer, Lineage Cladogram
- **System** — Notifications, Inspect, HPC/SLURM, Advanced JSON
- **Pipeline Status** — pinned to the bottom of the sidebar: a strip with the run's overall state
  and one dot per stage; click to expand the rows (they open upward). The same overall word is
  echoed on the stepper's Run node. Grey = not configured yet, hollow green = configured but not run, green = done,
  amber = running, partial or *unknown* (a run started elsewhere that this machine cannot see
  finish), **red = a real problem** (a stage that failed or never finished, or a
  config error), always with the reason. It reads the same stage reports as
  [[Command status]], so the two never disagree. Once `data_quality` has run, a **montage review**
  row under it says whether its QC montage has been looked at: amber *not reviewed* (and the overall
  word *Montage not reviewed*) until a look is recorded with `friendchip montage-review`, amber
  *review covers another draw — data_quality re-ran* (same overall word) when the recorded look was
  of an earlier montage, green *reviewed* after, green *checked* for a montage drawn before the
  review record existed.

When a panel has nothing to show yet — no channels, no tracking data, no report — it says why and
offers a button to the step that produces it.

### The update notice

When a newer FriendChip release than yours exists, a notice sits at the bottom of the sidebar,
above **Pipeline Status**: *FriendChip X is available (you have Y)*, a folded **What's new** with
the release's highlights, and two links, **Full changelog** (the changelog at that release) and
**How to update** ([[Getting Started]], *Updating*). The cross hides it until the next release; the
choice is remembered for you, not for the experiment. Nothing is shown when you are up to date,
when you run a newer development checkout, or when the check could not be made.

How it is checked:

- When the webapp starts, it asks GitHub for the latest release in the background, so the page
  never waits for it; the notice appears once the answer is in. The request sends the FriendChip
  version as its `User-Agent` and nothing else.
- The answer is kept per user in `~/.cache/friendchip/update_check.json` and reused for
  `CACHE_TTL_S`, unless it names a release older than the installed version and was kept before
  that version was installed, which is asked again; a request that fails (no network, the
  repository not reachable, GitHub's rate limit) is silent and is not repeated within that time
  either. A request gives up after
  `CHECK_TIMEOUT_S`.
- The notice shows at most `MAX_HIGHLIGHTS` highlights.
- The command line says it too: `friendchip status` ends with one line from the kept answer
  ([[Command status]]), and `friendchip --version` prints the installed and the latest version,
  asking GitHub when the kept answer is over a day old ([[CLI Common Flags]]).
- It is off when `FRIENDCHIP_NO_UPDATE_CHECK=1` or `DO_NOT_TRACK=1` is set in the shell that
  started the webapp, and inside a SLURM allocation. These are settings of the install, not config
  keys: no `friendchip_config.json` turns the check on or off ([[CLI Common Flags]], *Environment
  variables*).

| Constant | Value |
|---|---|
| `friendchip.update_check.CACHE_TTL_S` | 86400 (seconds: one day) |
| `friendchip.update_check.CHECK_TIMEOUT_S` | 2 (seconds) |
| `friendchip.update_check.MAX_HIGHLIGHTS` | 8 |

### What the webapp does not show

Two whole-movie results have no place in the webapp: the depth × time maps with their edges, and
`data_quality`'s medium-switch and steady-state lines. No tab draws them, and the Pipeline Status
rows of `growth_depth_analysis` and `data_quality` say only whether the stage ran (a row shows a
stage's message only when it failed, never finished or is partial, and then cut short). Of the
notebooks, `explore.py` marks the recorded switches and steady stretches on its *Growth over time*
curves ([[Command explore]], *data_quality's marks*); none draws the maps. Read them from the command
line and from the files:

- **The medium-switch and steady-state lines.** `friendchip status --config
  <experiment>/friendchip_config.json` prints them once `data_quality` has run to success (or
  partly): one line for the switch, one per declared switch on the cells followed across it and one
  per declared analysis window ([[Command status]], *Where did the medium switch, and is each window
  steady?*); `status --json` carries the same lines as the
  list `data_quality_verdict.timeline`. A `data_quality` run also prints them at the end of its own
  message and writes them to its log, a switch check that could not run included ("not
  evaluated", with the reason), which `status` leaves out. The full blocks are `medium_switch` and
  `steady_state` in `Growth_rates_analysis/whole_chamber/data_quality/data_quality_verdict.json`, and
  `data_quality_medium_switch_whole_chamber.png` beside it draws what the switch detector read
  ([[Analysis Data Quality]], *Medium switches and steady state*).
- **The depth × time maps and their edges.** Files, opened from disk: `depth_time_map*` and
  `depth_time_edges*` at the root of `Growth_rates_analysis/whole_chamber/depth_analysis/`, even on
  a split experiment ([[Analysis Chamber Depth]], *Depth over time*). `friendchip status` has no
  line of its own for them; the stage's run record (`_depth_run.json`) lists the maps it wrote, and
  the stage's `verify` reports any of them that has gone.

### What you configure where

Every setting with a small help icon beside it opens a popover on hover or click: what the setting
does and, under *Why it is here*, why it exists. The published wiki's *Settings Reference* page lists
every one of them in the webapp's order, with the config keys each writes and their defaults; it is
generated from the same help text when the wiki is published, so the two say the same thing.

| Tab | Sets |
|---|---|
| **Bio2TIFF** | which positions and frame range to export; one row per channel of the file with its name and whether to export it (a channel with no name is not exported; naming one ticks it); runs the export directly; contrast adjustment and [Fluorescence is expression](Pipeline-Stage-Commands#when-fluorescence-measures-expression) |
| **Crop/Stab** | per-position crop and stabilisation rectangles (applied on the fly, no command) |
| **Pipeline Settings** | every stage's parameters, grouped into collapsible accordions (Preparation / Detection / Growth & Analysis / Compute). **Growth analysis → Excluded positions** declares the positions you set aside, one `Pos02: reason` per line (`growth_analysis.excluded_positions`; a reason is required): left out of every level statistic, kept in every per-position output ([[Analysis Growth Analysis]] → *A position you exclude*). **Reporter-only exclusions** beside it declares, the same way, positions whose reporter readout alone is set aside (`acquisition.reporter_excluded_positions`, with *Fluorescence is expression* on): left out of every reporter statistic, their growth kept ([[Pipeline Stage Commands]] → *A position whose reporter readout is wrong*). **Proximity & interface** holds everything about where the strains meet: the interface distances and threshold (which define the `interface_<R>um` scopes), the radius sweep and the interaction model's ℓ<sub>s</sub> window |
| **Movies** | timelapse movie settings; runs directly |
| **Optical Flow** | both optional stages, off by default: the flow field (enable, mask types, pairing mode, denoised method, save flow visualisations) and the growth rates computed from it (enable, analysis type, frame interval, ROI, horizontal and vertical slices, margin, flux-line depth). Settings only; both run from the CLI |
| **Tracking Viewer** | inspect tracked masks frame-by-frame, coloured by growth or any column. Two fluorescence channels of one position and split (any names) also get an overlay: the prototroph draws on top and is the default focus, and each position is tinted by its own sample-sheet row. **Scan Datasets** finds what tracking wrote; pick a position, channel and split; play (5, 15 or 30 frames per second), step or type a frame; zoom; **Fill** picks the column the cells are coloured by (**?** explains the colours; after a re-run of `lineage` there is no growth column until `growth_analysis` has run on the new tracks; with splits declared on a channel tracked over the whole movie there is none at all here, because the rates are in each split's own table); tick the image, outlines, centroids, daughters and lineage on or off and set the overlay opacity. Type a **Track** id (or click a cell) to select it: the side panel shows its values, a plot of it against time, its lineage and its history, and **Division** jumps to the frame its daughters appear |
| **Lineage Cladogram** | interactive 3-D family tree: depth is time, colour is mean growth; drag to rotate, scroll to zoom, click a node to open its track. Pick a position, channel and split; **Show** draws all lineages, or with *Selected track only* the lineage of the **Track** id you type |
| **Inspect** | reads a `.lif`/`.nd2` file's metadata without running anything. Pick a file from the experiment's raw-image directory or type a path. **Scan Summary** lists each position's frames, size, planes, channels and channel names (for an `.nd2`, also the file-footer diagnostics and the nd2 library's own metadata). **Deep Inspect** adds, for the **Position** you type, the reader's attributes, the OME-XML (the first 2,000 characters unless **Full XML** is ticked) and per-channel statistics of that position's first frame; with no Position it returns the summary. **Engine**: `auto` (both readers on an `.nd2`), `bioio`, or `nd2` (`.nd2` only, and no deep dump). A path must lie under the source directory or, when working locally, the origin; before a source directory is set any `.lif`/`.nd2` is allowed. The answer is shown as raw JSON |
| **HPC/SLURM** | the twelve `slurm` settings of [[Command generate-slurm]] (cluster paths, share roots, account, email, both partitions, GPU GRES, array concurrency, positions per task, CUDA module) and **Generate SLURM scripts** |
| **Notifications** | Notification setup — Telegram, Discord or email/SMTP (see [[Command notify]]) |
| **Advanced JSON** | raw config editing for anything not exposed as a control. **Validate Raw JSON** runs the checks of Pipeline Settings' **Validate Pipeline Config** on the text, without saving. **Save Raw JSON** writes the text laid over the current defaults: a key you delete from the text comes back with its default value. A `selected_splits` (`growth_analysis`, `growth_time_analysis`, `growth_radius_analysis`) that is neither a JSON list nor `null` is refused, the message naming the key and the value, and nothing is saved: a run would read it as every split |

Bio2TIFF and Movies are the only stages that run **from the webapp**; everything else is launched
from the CLI (so each can run in its own environment).

**Saving.** There is no Save button on most pages: the Experiment card, the Bio2TIFF selection,
acquisition options and channel table, Pipeline Settings (the splits table included), Movies, Optical Flow and
Notifications save themselves about 0.6 s after your last edit, and a crop or stabilisation
rectangle you draw or edit about 0.8 s after. Starting a full Bio2TIFF export saves the page's
waiting edits first. The Bio2TIFF **Test** button saves nothing: the test export reads the page as
it stands, an edit not yet saved included, and the config file is not written for it (an edit
still waiting is saved by the usual timer). An edit made to the file outside the webapp is merged in
as a save would merge it (see below): a field you changed on the page keeps the page's value, and
every other field takes the file's, even where the page still shows the old one. On Pipeline
Settings a number box left blank saves the key's default (one sent holding something that is not a
number saves it too, and is named on the line below); a number outside the range its box
states is saved at the nearest end of that range, a fraction in a whole-number box is saved cut
to the whole number below it (2.7 saves 2), and a value with more decimal places than its key
keeps is saved rounded; a line under the page's heading names each such key, what you typed and
what was saved (a significance alpha of 0 or 1 saves the default, and so does a Max GPU jobs
below 1, and a radius sweep whose start is above its end is saved with the two swapped; an
interface distance that is not a positive number, or is beyond any chamber, is left out of the
list, and one with more than 4 decimal places is saved rounded). A box
that states no highest value, such as Max retries, takes any number above its lowest. Movies
does the same with FPS, quality, boost factor and a channel's opacity and blur; the grid's rows
and columns are raised to 1 when typed below it and take any count above; a value there that is
not a number saves the key's default. A channel's display range that is not a number is left
unset, and a timelapse label whose start frame is not a whole number above 0 is left out; both
are named. A channel colour the movies cannot read (one only the browser knows, such as
`oklch(...)`) is marked on the page and the swatch's colour sent instead; one that reaches the save
anyway is saved white. Its line sits under the tab's heading.
Two pages are the exceptions:

- **HPC/SLURM** saves only when **Generate SLURM scripts** succeeds. It then stores the twelve
  settings in the config as you typed them: an experiment path left blank stays blank, and the
  path derived from the share roots goes only into the scripts (the status line says which route
  produced it), so a later change of the origin or the share roots re-derives it. If the config
  cannot be saved (for example, it no longer sits in the experiment directory), the page says the
  scripts were written but the settings were not saved, and why. Like the command, the page warns
  when the repo directory ends in `/FriendChip`. The `friendchip generate-slurm` command saves
  nothing.
- **Advanced JSON** saves only on **Save Raw JSON**.

Over SSH, the directory picker browses only under your home directory.

### Timelapse splits

Pipeline Settings → **Data Selection** → **Timelapse splits** names the segments of the timelapse
(for example `baseline`, `starved`, `starvedDrug`): sequential conditions, each analysed on its
own and never pooled. A row is a name, a start frame and an optional end frame. They are stored
as `splits.split_ranges`, one `{"name", "start_frame", "range": [start, end]}` per split in start
order, with the names in `splits.selected`. A blank End runs to the frame before the next split's
start (the last split to the end of the export); a typed End is kept, so it can leave a gap. Frames
outside every split are left out of the analyses. Editing the file by hand: an entry whose `range`
is not a list of two whole numbers is skipped by every stage without a word, and among the stages
only `growth_of` reads `splits.selected` (it refuses a selected name with no usable range); the
analyses take their splits from `growth_analysis.selected_splits`.

A save of the table says what it did to a row, in the line beside **+ Add split** (and in the
save's `message` and `notes`), and that line stays until the next save. The save still goes
through, and a row it left out stays on screen for you to correct:

- A split whose start lies outside the frame range is not saved. The range runs from the earliest
  start to the latest end of the Bio2TIFF page's frame ranges, else from 1 to the frame count the
  scan found, else 1–1000.
- An End below its start, or past the end of the range, is pulled back inside it, so an End below
  the start makes a one-frame split.
- Splits whose ranges share frames are named, with the frames they share, and saved as typed:
  the overlap is yours to remove.
- A row with no name, no start frame or a start below 1 is not saved (a row with nothing typed in
  it is passed over without a word), and neither is one whose start or End is not a whole number:
  a typed `12.5` is named, never saved as 12.

The one thing a save refuses, naming the problem, is a pair of names that would share an output
folder, or a name with no letter or digit or whose folder name is reserved.

A blank End stays blank. The save lists the splits whose End was left blank in `splits.auto_ends`
(default `[]`), and the table draws those Ends blank again, so moving a later split's start moves
the End before it at the next save. No stage reads `auto_ends`: a split's frames are its `range`.
A config with no such list (one saved before this, or written by hand) shows every End as a number,
which the next save keeps as typed: clear an End to make it follow the next start. If you edit a
`range` by hand for a split named in `auto_ends`, the table shows that End as a number, and keeps
it, whenever it is no longer the frame before the next split's start. The last split has no next
start to compare with: its End is drawn blank while it is listed, and the next save of the table
runs it to the end of the frame range again, so take its name out of `auto_ends` too.

### Turning a tilted chip

A chip imaged off-axis shows its chambers tilted. **Rotation (degrees)** on the Crop/Stab page
turns the current image (positive = counter-clockwise, at most `MAX_ROTATION_DEG` either way), saved
a moment after the last change; **Grid** draws straight guide lines to line the chamber walls up
with, and **Apply to all images** sets the angle on every exported image. The page then shows the
turned image, the rectangles are drawn on it, and every stage that crops turns each frame the same
way before the crop and the stabilisation shift. A rectangle reaching into the empty corners the
turn leaves is refused at the save and by the stages; turning an image whose rectangles are already
saved keeps them, and names any that now reach a corner. A turned image needs a crop rectangle: the
turn fills the empty corners with a mirror of the picture, so a stage that crops refuses, by name, a
turned position with no crop. The angle is in each stage's record, so
changing it re-runs every stage from denoising and segmentation on.
[[Guide Draw Crop and Stabilisation Rectangles]] walks through it.

| Constant | Value |
|---|---|
| `friendchip.image.rotation.MAX_ROTATION_DEG` | 10 |

### Drawing crop/stabilisation rectangles once instead of twenty times

These two rectangles per position are the only thing in an experiment that **nothing can
regenerate** — everything else is derived from the raw images. They are also all the *same chip*:
the etched label band, the chamber entrance and the chambers keep fixed offsets, and only the
chip's position in the frame moves.

The panel has three levels of help, in increasing order of how much they do:

| | What it does |
|---|---|
| **Drag** | draw the active rectangle by hand |
| **Click** | seed the active rectangle at the click — a chamber-sized box on *Crop*, a full-width strip over the bright label row on *Stabilisation* |
| **Seed Remaining Positions** | draw a few positions by hand, then propose **both** rectangles for every position you have not drawn |
| **Import** | read **both** rectangles for every position from a file another tool wrote — a FriendChip config, an old-pipeline `crop_stab_config.json`, or an old-pipeline `config.json` |

**Import** is for a chip whose rectangles already exist somewhere: type the file's path (it can
live anywhere the server can read, e.g. under `Old_analysis/`), press **Import**, and every
exported position the file names gets both rectangles as an *unsaved* proposal (not saved by viewing it; see Seed below). Positions the
file does not name, positions not yet exported, pairs that overlap ([INV-06]) and pairs that
reach past the exported frame are listed with the reason. Saving a rectangle by hand is refused,
naming the rectangle and the frame size, when it reaches past the frame; with no exported frame to
measure the save goes through and says it was not checked against the frame size. A save also
records the frame the page was showing as `cropping_rect_frame` beside the rect (absent on older
configs, and not an editable setting). In the config the rectangles are
`crop_stabilisation.positions.<PosNN>.cropping_rect` and `….stabilization_rect` (spelled with a
`z`), each `[x0, y0, x1, y1]` in raw-frame pixels with the right and bottom edges exclusive.
`denoising`, `segmentation`, `optical_flow` (paired mode) and `movies` (the `single` layout from
the `crop_stab` or `crop_stab_denoised` source only; the `multipanel` layout and the `lif` source
apply the rectangles unchecked)
fail a position whose crop and stabilisation rectangles overlap, or either of which is empty, has a negative
origin or reaches past the exported frame, by name and with the frame size, because a hand-edited config can
reach them unchecked (with no exported frame to measure, the size is not checked);
they also warn once per position when the recorded frame is not in the current export (a re-export
moved the first frame), and change nothing else. Three spellings are understood — FriendChip's `crop_stabilisation.positions`, the old
pipeline's `positions` map with the same keys, and a per-position `PosNN: {stabilization, cropping}`
map — all in raw-frame pixels of the same export, so nothing is converted (measured on one
experiment: imported rectangles and hand-drawn FriendChip ones agree within 5 px on every position). Same
rule as Seed: **it proposes; you review** — step through with **Next** and look at each one.

**Seed** builds a row-brightness *profile* template from the positions you have already drawn and
locates the label band on the rest. A profile rather than a threshold because the frame has **two**
bright features — the label band and the chamber entrance — so no single-feature rule can say which
is which (that ambiguity is exactly why plain click-seeding needs the click). Only one alignment
fits both peaks at the right spacing. Orientation is measured, not assumed: each position is
correlated against the template *and* its mirror, so upside-down chips are handled — and an
alignment that would put the chamber entrance below the bottom of the frame is discarded before
the two orientations are compared (the entrance sits about half a frame from the band, so without
that rule the mirrored reading could wrap it round to almost the right place and win on noise: the
right band, the wrong way up, and therefore a crop box on the wrong side of it).

Validated leave-one-**experiment**-out over 346 hand-labelled positions across 19 experiments
(two microscopes, two frame heights): orientation correct **342/346**, median error
**6 px**, 90th percentile 13.5 px; the four orientation errors are the known failure mode below.

**It seeds; you review.** Nothing is saved — proposals land as unsaved rectangles, and viewing one
(**Next**, **Prev**, a badge, **Finish Cropping**) does not save it: the status line says *proposed,
not saved*. You press **Save & Continue** on each after looking at it; adjusting a proposal
(dragging, nudging, typing a coordinate) also accepts it, and it then saves like any rectangle you
drew. Proposals you did not accept are gone on reload. Rectangles you draw or edit by hand still
save on their own. That is deliberate
rather than cautious boilerplate: the obvious per-position confidence score does **not** predict
which seeds are bad (Spearman ρ = +0.01 over 150 labelled positions), so the poor ones look exactly
like the good ones and there is no threshold at which seeding unattended would be safe. There is
also one known failure mode — if the entrance is far brighter than the label band, the alignment
can snap to the wrong feature and be off by their separation, silently.

Seed and Import report their outcome (the count proposed, the skipped positions with the reason, or the refusal) in a line of its own under the status line; it stays until the next Seed or Import, however many times the panel redraws.

**Finish Cropping** never saves a proposal. When every position already has saved rectangles (an Import over positions you had drawn), the first press stays on the page and says how many proposals are unsaved and that the saved rectangles stay; press Finish again to go on, which drops the proposals and leaves the view on the saved rectangles. Any edit, save, Seed or Import puts the warning back. An export finishing while the page is open keeps a proposal or an edit that is not yet saved in view.

It needs **at least 3** hand-drawn positions and says so otherwise. Do not try to bootstrap from
one: calibrating on a single labelled position was measured to be *worse* than not calibrating,
because a single label's own noise is comparable to the bias it is meant to remove.

**Draw both orientations if your chip has both.** The seed learns where the crop box sits relative
to the band from the positions you drew, and that offset is *mirrored* for a position that sits the
other way up — so the set you draw from should contain at least one of each. A position whose
proposed rectangles do not fit inside the frame is reported under **skipped**, with the reason,
rather than handed back squashed.

### Several chambers in one image

When one field of view holds two chambers side by side, one crop around both would mix them: the
depth from the opening, the neighbour densities and the per-frame reporter backgrounds would all run
across the wall between them (`data_quality`'s `crop_walls` advisory names such a crop). **Add
chamber**, under *Chambers* on the Crop/Stab page, cuts the image into chambers instead, each drawn
and analysed as a position of its own.

- The first press on an image makes two chambers. Chamber 1 keeps the rectangles already drawn on
  the image; chamber 2 gets the same stabilisation rectangle and a crop to draw. Each later press
  adds the next chamber, with the stabilisation rectangle of the image's first chamber. An image
  named in `growth_analysis.excluded_positions` or `acquisition.reporter_excluded_positions` keeps
  its line, and nothing is copied: the image's line excludes every selected chamber of it, now or
  later, with its reason, so a chamber you add or tick afterwards is excluded with nothing more to
  save. A Pipeline Settings save keeps an image's line as you typed it; it refuses, by the image's
  own name, a line with no reason and an image none of whose chambers that save selects. A line
  naming one chamber wins over its image's line for that chamber. An earlier version wrote a line
  per chamber in the image's place; a save keeps such lines as they are, and they exclude only the
  chambers they name, so type the image's line again if chambers ticked later should follow it.
  The stages read the lists the same way and say so in their log ([[Analysis Growth Analysis]] →
  *A position you exclude*).
- A new chamber is a position at once: Pipeline Settings shows its box as soon as it is opened
  again, and the box is ticked as the image was. An empty `positions.selected` (every position)
  and one naming the image select it with nothing written. One naming every earlier chamber of the
  image by its own name (the whole image was selected) gets the new chamber's name in the same
  save, and the message says so. An image not selected, or only some of its chambers picked, leaves
  the new chamber unticked. `movies.positions` follows the same rule (empty there is the pipeline's
  own selection, so it gains nothing).
- While a chamber is on screen, a row of buttons under *Chambers* lists the image's chambers, the one
  on screen highlighted: one click edits another. The other chambers' crops are drawn dashed and
  labelled on the image, and a click inside one also switches to it (a crop started there could only
  overlap it).
- Chamber *k* of image PosNN is the position **PosNN-*kk***: Pos02's second chamber is
  **Pos02-02**, on the page, in every figure and message, and in the folders and file names every
  stage writes, so a listing sorted by name (`ls`, a file browser) puts a chamber right after its
  image. Its position number, in a table's integer `position` column and the sample sheet, is
  `CHAMBER_NUMBER_OFFSET` + NN × `CHAMBER_NUMBER_BASE` + *k* (Pos02-02 is 10202), above any
  acquisition's, so the name and the number convert without the config; bio2tiff refuses an
  acquisition with that many positions. It reads its image's TIFFs, frame clock and export record, and
  its image's row of the sample sheet unless the sheet has a row of its own. The image itself is no
  longer analysed: selecting Pos02 (on Pipeline Settings, or `--positions Pos02`) selects its
  chambers. Pipeline Settings draws a box for each chamber after its image's: ticking or unticking
  the image ticks or unticks all its chambers, a chamber's own box picks that chamber alone, and the
  image's box is ticked exactly when every one of its chambers is, which the save stores as the
  image's name (so a chamber added later is selected too). The Movies tab's position boxes work the
  same way, except that an empty `movies.positions` (the pipeline's selection) draws nothing ticked,
  and a multipanel grid slot offers an image's chambers in place of the image. A movie shows a
  chamber only under a source that applies the crop; under `raw` or `lif_no_crop_stab` the image's
  chambers give one movie of the whole image (see [[Command movies and single-track-movie]]). The
  first Add chamber gives a slot naming the image to chamber 1. An image holds at most `MAX_CHAMBERS_PER_IMAGE` chambers, and only an image numbered
  below `CHAMBER_NUMBER_BASE` can have them; a press past that is refused.
- **Remove chamber** removes the chamber on screen. The other chambers keep their numbers (they name
  output folders), and the next Add takes the number after the highest. When one chamber is left,
  the image is one position again, with that chamber's rectangles, so Add then Remove gives back
  exactly what was drawn. A chamber written by its own name in `positions.selected` follows in the
  same save: a removed chamber's name leaves the list, and the chamber folded back into its image is
  named by the image in its place; the message says which. A Remove that would leave the list empty
  is refused (an empty selection is shown on Pipeline Settings as every position ticked).
  `growth_analysis.excluded_positions` and `acquisition.reporter_excluded_positions` follow the same
  way: a removed chamber's entry leaves the list (the message names its reason), and the chamber
  folded back into its image is excluded under the image's name with its own reason, unless the
  selection left does not list the image: that line would be refused by every stage and the next
  save, as the chamber's was, so it goes and the message names its reason. A chamber's
  own line wins over its image's, so when the image has a line too, that line goes and the message
  names its reason; an image line with no folded chamber's line beside it stays as typed, unless the
  removed chamber was the last selected one it covered: an image line with none of its chambers
  selected is refused by every stage and the next save, so it goes too and the message names its
  reason. The Movies tab's lists follow too: `movies.positions` as `positions.selected` does,
  except that a Remove emptying it goes ahead and says so (empty there renders the positions
  Pipeline Settings selects), and a `movies.multipanel_assignments` slot holding the removed
  chamber is left empty, so the other slots keep their places.
  Nothing on disk is deleted by either button: outputs already written under
  the image's own folders (before the first Add) or a removed chamber's stay where they are, and
  `friendchip status` names the image's (see [[Command status]]).
- **How a chamber reads in the outputs.** A chamber has one name, **PosNN-*kk***, everywhere:
  figure titles, panels, legends and captions, stage messages, log lines, `friendchip status`,
  folders and file names (`Tracking/Pos02-02/`, `Pos02-02_…png`), record and `details` keys. A
  table's integer `position` column holds its number (10202); `growth_data.csv` and
  `data_quality_report*.csv` also carry `position_label` beside it (`Pos02-02`, or `Pos01` for a
  plain position). Write a chamber by its name wherever you write a position
  (`growth_analysis.excluded_positions`, `acquisition.reporter_excluded_positions`,
  `positions.selected`, `--positions`, a sample-sheet row). The dotted `Pos02.2` is refused with the
  name to write, since it would otherwise be read as position 2. Pipeline Settings and the Movies tab
  list the exported images; a chamber written by its name in `positions.selected` or
  `movies.positions` has a box of its own after its image, ticked, so a save of the page keeps it
  (untick it to drop it).
- A chamber's crop may not overlap another chamber's crop on the same image: the save refuses it,
  naming the other chamber, since the cells there would be counted in both. The other chambers'
  crops are drawn dashed on the image. A config edited by hand is checked at use too: denoising,
  segmentation, paired optical flow and movies refuse each such chamber by name, and the other
  positions still run. Each chamber's crop and stabilisation rectangles are held to [INV-06] against the
  image's frame, as any position's are.
- **Seed** neither learns from chambers nor proposes for them (its template places one crop per
  image), and lists an undrawn chamber as skipped; **Import** does not propose a file's rectangles
  for an image that has chambers. Draw chambers by hand.
- **The order is free.** Add chamber works before anything is drawn, after the crop alone, after the
  stabilisation rectangle alone, or after both. A rectangle drawn on its own stays with the first
  chamber, on the page until its partner is drawn, since only a pair can be saved. A stabilisation
  rectangle drawn on one chamber is given to every chamber of the image that has none, and each
  chamber whose crop is already drawn is saved with it. A chamber that has one keeps its own.
- Add chamber is refused while the image or one of its chambers holds an unsaved Seed or Import
  proposal, or while one rectangle of an image's saved pair has been cleared and not redrawn.

In the config a chamber is an ordinary `crop_stabilisation.positions` entry under its own name,
with `source` naming the image (`"Pos02-02": {"cropping_rect": …, "stabilization_rect": …,
"source": "Pos02"}`). An entry whose `source` does not match its name is read as a plain position
and warned about. A chamber drawn before this naming (`"Pos202"`) is warned about with its new
name: rename it everywhere it appears (its config entry and selection, and every folder and file
named after it; never a raw `.lif`/`.nd2`), then re-run the analyses, whose tables hold the old
number.

| Constant | Value |
|---|---|
| `friendchip.runners._helpers.scope.CHAMBER_NUMBER_BASE` | 100 |
| `friendchip.runners._helpers.scope.CHAMBER_NUMBER_OFFSET` | 10000 |
| `friendchip.runners._helpers.scope.MAX_CHAMBERS_PER_IMAGE` | 99 |

### Watching a run

Both show a **live progress bar** above their log while they run — `45% · 9/20`, where the count is
positions finished and the percentage also includes the position currently being worked on (its own
frame counter), so the bar keeps moving inside a long position instead of jumping once per position.
It appears when a run starts and hides when it ends; the scrolling log below it is unchanged. A run
that had failures keeps the bar amber and appends `· N failed`.

Progress is pushed over the same live event stream as the log, so nothing needs refreshing by hand.

Bio2TIFF also keeps its separate top bar, which answers a different question: how much of the
configured export exists **on disk** (it survives restarts and counts actual TIFFs), not how far the
current run has got.

That bar is what unlocks Crop, Pipeline Settings and Movies, so it is answered for the scope
**selected now**. Counting every TIFF over a network share is slow, so a completed export takes a
fast path — but only when the export's own record, written beside the TIFFs, covers the positions,
channels and frame range currently configured. Widen the selection, extend the frames or repoint
`paths.tiff_directory` and the bar goes back to counting, because a verified stage report says
nothing about a scope that changed under it. A tree exported by an older FriendChip version has
no such record, so it is always counted — slower, and never wrong.

## Working on a local disk

The Bio2TIFF page has an **Experiment** card and, below it, an optional **Work locally** card: run the pipeline against local disk
while the experiment lives on a network share. It sets `paths.source_directory` to the working
directory and records where the experiment came from in `paths.origin_directory`. The origin is
read where the raw image or the experiment's identity is needed (`bio2tiff`, `movies` read straight
from the LIF/ND2, the warehouse's experiment name, among others); [[Work Locally]] → *How it works*
lists every reader. Every output path still derives from `source_directory`.

Two things follow from `source_directory` moving, and both are handled explicitly. Your config
edits — the Bio2TIFF scan, crop/stab rectangles, channel and factor bindings — are written to the
**working** directory from then on, so **Finish working locally** is what returns them; plain
*Copy results back* copies derived trees only, leaves the local copy in place, and leaves the
experiment staged for mid-run use. (Finish *moves* those trees — copy, check, then clear.) And
the origin's own config records `paths.working_directory`, so opening the origin says *"this
experiment is being worked on in …"* instead of showing what looks like an unstarted experiment.

See [[Work Locally]] for the measurements behind it and what gets copied back.

### Editing the config file while the webapp is open

Safe. The server reads `friendchip_config.json` once at startup and writes its whole
in-memory copy back on every save, so it could stamp a stale snapshot over any edit made in the
meantime — silently. It therefore checks the file's `last_updated` before writing and, if the file moved,
merges the on-disk version *underneath* what it is holding: your external edit survives, the field
you are typing in still wins, and a line is logged. A Bio2TIFF **Test** run makes the same merge
for the config it hands the test export, without writing the file or replacing the webapp's copy,
so a test run reads your external edit before the next save does.

The merge is one-way by design. If you edit the same key in the file and in the browser, the
browser wins — it is the more recent intent. For a wholesale replacement, use *Advanced → Save Raw
JSON*, which replaces the config with the text laid over the current defaults.

## Config health (what opening the webapp does to your config)

**Opening the webapp rewrites your config file.** On
startup the server merges the current defaults *underneath* whatever your config already has and
writes the result back, then regenerates `run_pipeline.sh`. Defaults only fill keys that are
absent, so an added key never overrides a value you set. Before that it carries old spellings
forward: a renamed key's value is copied to the new name when the new name is absent (the old key
stays in the file until you migrate), and three legacy values are written as the value every run
already reads them as: the old uncalibrated interface threshold, the peak-correlation floor's old
`0`, and a per-channel pixel-size map (rewritten to the one value runs read from it; the map's
other values are dropped). It can also complete the acquisition's channel names and channel selection from what an older
config recorded. Whenever that rewrite changes a value or adds a key, it first keeps the file as it
was as `friendchip_config.json.old`; reopening a config that is already current changes nothing and
does not replace an earlier copy. If the copy cannot be written, startup leaves your config file as it
is (the same rule as `friendchip migrate`, which refuses), says so in the banner and the log, and
opens anyway on the back-filled settings. `run_pipeline.sh` is still written then: it holds no
setting from your config. The first setting you then save tries the copy again: when it can be
written, the copy is kept and the save writes the back-filled settings with your change; when it
still cannot, the save is refused, the page shows the reason, and the file stays as it was. Your
original file is never overwritten without a copy. The same holds for picking that experiment's
folder again, for starting to work locally, and for a Bio2TIFF run handing its results to the
config (they wait in the session and are written by the first save that keeps the copy). A config
with no source directory is not written on open at all, so the banner reports its keys as still
missing, not as added.

Picking an experiment folder opens its config the same way, and so do *Work locally*'s moves to
the working directory and back to the origin: the config is rewritten with its
`friendchip_config.json.old` copy kept first whenever a value changes or a key is added, or left as
it is when the copy cannot be written, and the folder opens anyway on the back-filled settings. The
copy is then owed for that file alone, however many folders you open: a save, a run handing its
results to that file, or *Finish working locally* writing the origin's config tries the copy again
and is refused, with the reason, while it still cannot be written. Picking a folder whose copy is
owed after you have moved on tries again too, and opens it either way. A freshly seeded working
directory holds a copy as well: the origin's config as it was copied, before the move named the
working directory as its source. When *Use working directory* is refused for want of that copy,
the webapp stays on the origin as it was, and the origin's config does not name the working
directory.

A config file that cannot be read (not valid JSON, or not readable) is never opened or rewritten:
picking its folder is refused with the file named, nothing is written to it, and the webapp stays
on the folder it had open. Fix the file by hand, then pick the folder again. The CLI does the
same: `friendchip configure --config <file>`, like every command taking `--config`, stops in one
line naming the file (exit 1) and writes nothing to it.

Because that happens before the first page load, the config always *looks* current by the time you
see it. A banner at the top of the page therefore reports the keys startup **added** (not the
value conversions above), rather than warning about staleness that has already been fixed:

> Config health (installed 0.12.2) — 7 key(s) added to your config on open (it was written by
> 0.11.0); previous version kept as friendchip_config.json.old.

When startup left the file alone, the banner says that instead, with the reason the copy could not
be written and that a save is refused until it can. Once a save has kept the copy, the banner
reports the keys as added on your first save. After you pick another folder the banner speaks of
that folder's open.

The banner is advisory and dismissible — missing keys are defaults, not breakage. It also names a
switch the file holds as anything but `true` or `false` (see *A switch is `true` or `false`*
below).

**The one thing startup does not fix is a hand-edited `run_pipeline.sh`.** Script generation
deliberately leaves a script you have edited alone, so if it predates current stages it stays stale
and the banner says which stages it would not run. The **Update config** button in the banner is the
action for that: it runs the same migration as `friendchip migrate`, replacing the script and keeping
the previous one as `run_pipeline.sh.old`. It asks for confirmation first, because your config holds
hand-picked crop/stabilisation ROIs.

Endpoints, if you are scripting against them: `GET /api/config/health`, `POST /api/config/migrate`.
The migrate endpoint takes **no path** — it always writes the server's own experiment config path and
refuses anything else ([INV-02]/[INV-03]).

### Why the config "version" is not the staleness check

`schema_version` is **not** the staleness signal. Staleness is detected **structurally**, by diffing
your config against the current defaults, which is strictly more reliable: a version number is a
promise a human has to remember to bump, and a forgotten bump would report an old config as current.
The structural diff cannot be forgotten, and it also catches a config that lost a key by
hand-editing.

`schema_version` exists for the one change the diff *cannot* see — a key renamed, moved between
sections, or given a new meaning under the same name — which needs real migration code written
alongside the bump. The first such change (version **`2`**) was the λ split, which gave three quantities three names (λ stayed the growth rate, **ℓ_s** the
screening length, **ξ** the correlation length), and configs written before it keep the old
spellings *beside* the new ones.

That matters because it is silent. Runners read the new name first and fall back to the old, so a
leftover `lambda_min_microns` / `lambda_max_microns` is simply **ignored** — edit
it and nothing happens. (The third, `lambda_min_r2`, went with the correlation length ξ it gated:
both spellings are now removed keys, dropped the same way.) `GET /api/config/health` reports these as `superseded_keys` (separately
from `missing_keys`, which by construction can only see a key that is *absent*), and **Update config**
/ `friendchip migrate` drop them, reporting removals apart from additions. Dropping one never changes
a value: when both spellings are present the new one is already the one in effect, so only a config
that predates the new key has its value carried across.

## Four important config rules to know

These are foot-guns the pipeline guards against, worth understanding when you read values back:

1. **A `0` is a real value, not "unset".** Numeric thresholds where `0` is meaningful (e.g.
   `interface_threshold = 0.0`) are honoured exactly. Don't assume `0` falls back to a default.
2. **Partial metadata fails fast.** If treatment/dose metadata is present for *some* positions but
   missing for others, an analysis will **stop with an error** rather than silently drop those rows.
   Either complete the metadata or remove the half-labelled positions. An analysis only runs
   "ungrouped" when the dose dimension is *wholly* absent (a genuine non-dose experiment).
3. **A misspelled setting runs the default, and says so.** Every setting that takes one of a
   fixed set of words is checked when a stage reads it: `compute.backend`, `denoising.method`,
   `segmentation.gfp_derivation.identity_rule`, `optical_flow.pairing_mode`,
   `growth_of.analysis_type`, `movies.layout`, `movies.tiff_source`, `movies.gpu_encode`,
   `movies.colour_preset`, `growth_movies.movie_smoothing_method`,
   `growth_movies.brightness_scale.mode`, `growth_radius_movies.movie_smoothing_method` and the
   `FRIENDCHIP_PROGRESS` environment variable. The check is deliberately **permissive**: a typo
   never takes a stage down, it runs the default instead. What it will not do is stay quiet about
   it. An unrecognised value logs a warning naming what you typed and what the valid values are,
   once per distinct mistake.

   The check is the same whether the value came from a webapp save or was typed into
   `friendchip_config.json`. A webapp save also replaces an unrecognised value with the default
   and logs the same warning. (Until this release a hand-edited value was read as it stood, and
   an unrecognised `optical_flow.pairing_mode` ran **unpaired** flow, an unrecognised
   `growth_of.analysis_type` ran **single**-ROI mode and an unrecognised
   `growth_movies.brightness_scale.mode` drew with the unclamped percentile window, each the
   opposite of its default, without a warning. A hand-edited `movies.colour_preset` in another
   case, such as `protaux`, drew the default colours.)

   Two values are treated as *not* mistakes and stay silent: a **blank or absent** setting is
   simply unset, and a spelling FriendChip has deliberately **migrated** (`backend: "ray"`, the
   Movies tab's older `P+A` / `A+A` / `custom` colour presets) resolves to its replacement
   without comment. So a warning here always
   means something you typed is not being used.

   Worth knowing for `denoising.method` specifically: its `denoising.params` are per-method,
   so a method that falls back also discards any parameters you tuned for the method you
   meant — they do not match the fallback's parameter names. Check the log if a denoising run
   does not look like what you configured. A Pipeline Settings save that does not carry the
   method at all (a request from a script, say) keeps the stored method and its parameters; a
   blank one is the default method. Where a value is checked, matching is
   case-insensitive (`Thread` is `thread`, `protaux` is `ProtAux`).

4. **A switch is `true` or `false`, without quotes.** A setting that is on or off
   (`growth_analysis.calculate_growth`, `tracking.use_gpu`, `optical_flow.enabled`,
   `movies.channels.<channel>.enabled`, ...) is checked when a stage reads it. A quoted `"false"`,
   a `0` or a `1` stops the stage that reads it, and its `verify` and `plan`, with a message naming
   the setting, the value as stored and the fix: write `true` or `false` without quotes. Until this
   release a quoted `"false"` was read as **on**. A switch left out, or `null`, takes its default. A
   notification switch never stops a stage: the send logs a warning naming it, once, and reads it as
   off (the one exception, `smtp_starttls`, stays on). `acquisition.fluorescence_is_expression` is
   checked by every stage before it starts; `friendchip status` and the webapp's colour hint read a
   quoted value as off, with a warning. The webapp's saves hold every checkbox to the same rule: a save request
   carrying anything but `true` or `false` for one (only a request built by hand can, the page
   sends `true` or `false`) is refused with the setting and the value named, and nothing is saved;
   a box left out of the request, or sent as `null`, saves what it would with the box absent.
   A switch the file already holds as anything else is drawn as the page reads it: `"true"` (any
   case) ticked, anything else unticked. Until it is saved, the Config health banner names it with
   the value stored, and says what reads it: the stages refuse it, the notification senders read it
   as off (or on) as above; the next save on that box's own tab writes what the box shows and the line
   goes. **Update config** leaves such a value as it is.

### Settings that are in pixels

These five sizes are pixel values, tuned on images at 0.13 µm per pixel (they are not the only
settings in pixels: a rectangle or a blur radius says so where it is described). No stage multiplies them by
`growth_analysis.pixel_size_um`, so they do not follow a changed pixel size: the physical size each
stands for is its value times the size of one pixel in your images. On images at another scale,
check that they still fit before trusting them.

| Pixel value | What it bounds | Where it is set |
|---|---|---|
| `tracking.max_distance` | how far a cell that overlaps nothing in the next frame may move and still be linked, a length (default 50 px) | Pipeline Settings → Tracking & Lineage → *Max distance* |
| `growth_of.margin` | the inset of the optical-flow growth ROI from every edge of the field, a length (default 30 px) | Optical Flow → *Margin* |
| Omnipose's smallest object | objects under `OMNIPOSE_MIN_SIZE_PX` px are dropped; an area, counted in pixels | Pipeline Settings → Segmentation → *Smallest object* (`segmentation.omnipose.min_size`), on the channels *Applies to* covers; the default, below, everywhere else |
| Omnipose's edge cleaning | a tracked mask within `BOUNDARY_THICKNESS_PX` px of the crop edge is removed, a length | fixed, no setting (value below) |
| the stabilisation's fallback search | on a frame where the sub-pixel alignment fails, the stabilisation rectangle is looked for up to `_MAX_SHIFT` px on each side of its place, and the shift is capped there, a length | fixed, no setting (value below) |

| Constant | Value |
|---|---|
| `friendchip.runners.segmentation.OMNIPOSE_MIN_SIZE_PX` | 30 |
| `friendchip.runners.segmentation.BOUNDARY_THICKNESS_PX` | 3 |
| `friendchip.runners._helpers.imaging._MAX_SHIFT` | 50 |

## The Compute section (adaptive hardware)

FriendChip sizes its own parallelism to the hardware it finds at runtime — it probes free VRAM, host
RAM, GPU presence, and CPU cores, then sizes work to them. The `compute` section holds **ceilings**,
not fixed counts:

| Key | Meaning |
|---|---|
| `max_gpu_jobs` | global upper bound on positions run concurrently **per GPU** (the card may use fewer) by `segmentation`, `tracking` and `lineage`. Overridable per stage — see below. A `0`, a `null`, a negative, NaN or infinite value or a missing key here reads as the default (it does not mean one job, and there is nothing to inherit; a negative, NaN or infinite one is named in the log); the webapp offers 1–64, and saves a `0` or a negative value it is handed as the default |
| `ram_headroom_frac` | fraction of *currently-free* RAM a run may commit (default 0.75; lower it on a shared box). `0` commits none, so a RAM-sized stage runs one job at a time; only a missing or `null` value means 0.75. The webapp offers 0–1 (`1` = all of the free RAM above the reserve). A value outside 0–1 is named in the log and read as 0.75 |
| `ram_reserve_gb` | absolute host-RAM floor left for other users / the OS, in GiB (default 8). It comes off before the headroom share: a RAM-sized stage admits (available − reserve) × `ram_headroom_frac` ÷ its per-job estimate jobs, never fewer than one and never more than the cores or jobs allow. A negative one is named in the log and read as the default |
| `gpu_mem_per_job_mb` | per-position VRAM budget in MiB (0 = auto, data-derived from crop area; a negative, NaN or infinite value, or one too large to count in bytes, also reads as auto, and the log names it) |
| `gpu_mem_headroom` | share of the card's free VRAM held back when sizing (default 0.15): concurrency is sized against free × (1 − headroom), and each worker's VRAM cap is shrunk by the same share. Raise it if a GPU stage runs out of memory beside another program on the card. It takes 0 to under 1; a value outside that is named in the log and read as 0.15 |
| `bio2tiff_max_positions` | how many positions `bio2tiff` reads at once (default 0 = decided from the storage type: 4 over a network share, 8 when every path is on a local disk, and 4 when the type cannot be read (no `/proc/mounts`, as on macOS)). Set it when that guess is wrong for your storage |
| `bio2tiff_read_batch` | frames per channel `bio2tiff` reads from the raw file in one request (default 8). Larger batches save round trips over a network share and hold more in memory; `1` reads frame by frame |
| `max_cpus` / `max_ram_gb` / `max_gpus` | hard allocation overrides (0 = auto; mainly for SLURM/cgroup). `max_ram_gb` is in GiB and caps the *available* RAM figure (the smaller of it, the node's and the allocation's), so the reserve and headroom still apply inside it. `max_gpus` **changes nothing today**: `0` is auto, and a positive value is never read as a limit. Every GPU stage uses one card, the first the process can see; choose it with `CUDA_VISIBLE_DEVICES` |
| `retry_backoff_s` | seconds to wait before re-running the job of a worker that died (default 5). A wait does not change what fits in memory, so it cannot stop an **out-of-memory** death recurring — see `max_retries` below |
| `backend` | parallel backend: `native` (default), `process`, `thread`, `serial`; the `FRIENDCHIP_PARALLEL_BACKEND` environment variable overrides it for one run. `thread` and `serial` put `segmentation` and `tracking` on the CPU even when a GPU is present, and a few loops fix their own backend whatever this says ([[CLI Common Flags]] → *Environment variables*). A config still saying `ray` (an older FriendChip's backend) is read as `native`, silently. **Any other unrecognised value also runs `native`, but says so**: a typo like `sereal` logs a warning naming the value and the valid set, rather than quietly giving you a backend you did not ask for |

The same config scales itself: more positions on a 24 GB card than an 8 GB one, more concurrent jobs
on a 256 GB box than a 32 GB one — with no retuning. On a SLURM/cgroup node it reads the *allocation*
(your slice), not the physical node, so it won't oversubscribe a shared cluster.

A compute number that is not a number at all (a word such as `"abc"` typed into the file, or a
list) is named in the log, with its key and value, and read as unset, as a missing key is; a
number written as a string (`"4"`) is read as that number. The same holds for a per-stage
`max_gpu_jobs`. The one exception is `ram_reserve_gb`: one that is not a number reads as its
shipped default (in the table above), not as no reserve, so a typo never turns the shared-box reserve off.
A number outside its key's range is named the same way and read as that key's default.

**Under SLURM without a readable memory grant** (no cgroup memory limit and no
`SLURM_MEM_PER_NODE`/`_CPU`/`_GPU`), sizing falls back to the whole node's RAM and says so once
per run: `[allocation] under SLURM but no memory grant is readable … Set compute.max_ram_gb to
the job's --mem`. Set `max_ram_gb` to the job's `--mem` there.

**Reading the sizing lines.** Each stage prints the concurrency it chose, and the number to read is
the one it ran with:

- `[parallel] RAM-adaptive: backend=… jobs=… avail=…GiB budget=…MiB headroom=… → effective cap=N`:
  a RAM-sized dispatch; `N` jobs run at once.
- `bio2tiff`: `<file>: N concurrent position(s) (I/O cap … [network|local|unknown|config override], RAM admits …; …)`.
- `segmentation` (`… position(s), backend=…, GPU×N` or `N worker(s)`), `lineage`
  (`Lineage dispatch: backend=…, GPU×N` or `N worker(s)`) and `tracking` (`… backend=…, gpu_jobs=N` on the GPU, `cpu_jobs=N` on the CPU).
- `[compute] allocation names 0 GPU(s) — using the CPU fallback (N worker(s)) …`: a GPU is visible
  but the allocation (an empty `CUDA_VISIBLE_DEVICES`, or a SLURM job granted no GPU) gives this
  job none, so the stage runs on the CPU.

Two things these ceilings do **not** do, both worth knowing before you tune them:

- **`max_gpu_jobs` counts jobs per card, not cards.** Several jobs share one GPU by taking a
  fraction of it, so a single-GPU machine (or a `--gres=gpu:1` SLURM job) still runs several
  positions at once. A stage uses one card, the first visible one; to pick which, set
  `CUDA_VISIBLE_DEVICES` (not `max_gpus`, which changes nothing).
- **`max_retries` (default 1) is how many times a job whose worker died is put back.** It is
  a real, finite count, so `max_retries: 0` means no retry. Only a worker *process* dying is
  retried, so only on the `native` and `process` backends: on `native` per job; on `process` it
  counts breaks of the whole pool, and once the pool has broken more often than that the remaining
  jobs run one per pool, so the next death names its job. `thread` and `serial` never retry, and a
  job that raises an error is recorded as failed on every backend. Retrying does not make a job
  fit in memory: if a stage is thrashing, lower `ram_headroom_frac` or raise `ram_reserve_gb`,
  which change how much it takes on in the first place.

If a run is ever interrupted, `friendchip cleanup` reports what it left behind and `--apply`
removes it. It is safe to run beside a healthy run: anything it can attribute to a live session
is left alone.

### Per-stage GPU ceilings

`segmentation`, `tracking` and `lineage` (when it measures cells on the GPU) are sized this way.
The first two have **opposite scaling profiles**, measured on an RTX 3060 12 GB:

| Stage | Behaviour above 4 concurrent positions |
|---|---|
| **tracking** | keeps gaining — **1.36× faster at 12** than at the global default 6, and still 11% faster again at 16. Each worker is latency-bound (small sequential mask reads, per-frame numpy), so extra seats convert to throughput; what eventually binds is **VRAM**, not cores |
| **segmentation** | **gains up to 6, flat past it** — measured on a controlled 12-position sweep: 1 → 6 is **2.78×**, with ×4 beating ×3 by 15% and ×6 beating ×4 by a further 12%. Past 6 its workers consume their thread budget on Omnipose mask reconstruction, so more of them just queue |

`compute.max_gpu_jobs` **defaults to 6**. The same ordering holds on a
network share, by a *larger* margin — ×6 is 19% faster than ×4 over CIFS against 9% locally, with
peak load 8.4 of 24 cores. Slower storage does not make concurrency thrash: a worker stalled on a
network read is not using its cores, so the extra workers fill the stall.

One global ceiling still cannot serve both stages — tracking keeps gaining to 12 while segmentation
does not — so each of those two stages takes an optional override (`lineage` has none and uses
the global ceiling):

```json
{
  "compute":      { "max_gpu_jobs": 6 },
  "tracking":     { "max_gpu_jobs": 12 },
  "segmentation": { "max_gpu_jobs": 0 }
}
```

**`0` means "inherit `compute.max_gpu_jobs`"**: `segmentation.max_gpu_jobs` (default 0) inherits it.
`tracking.max_gpu_jobs` **defaults to 12**. A config that predates the keys, or sets them to `0`,
inherits the global ceiling for that stage. A negative, NaN or infinite per-stage value also inherits it, and the log names the key and the value. A per-stage value replaces the global
ceiling for that stage only; it does **not** bypass the adaptive sizing. Concurrency is still
`min(VRAM, cores, RAM)` probed at runtime and each worker is still hard-capped, so asking for 12 on a
card that cannot hold 12 gets you fewer — the override raises the *ceiling*, never the floor. Both
controls are in the webapp under Pipeline Settings.

> **Where tracking's 12 comes from** (60 jobs — 20 positions × 3 channels — on one
> experiment, native backend, RTX 3060 12 GB / 24 cores): x4 1173.6 s, x6 892.2 s, x8 753.2 s,
> **x12 654.4 s**, x16 580.4 s. The points ran in ascending order, warming the page cache in the
> direction of that result, so x4 was re-run last on the warm cache — 1158.1 s against 1173.6 s
> cold, 1.3%. A smaller (18-job) sweep is not enough: its wave quantisation flatters some points.
>
> **x16 is faster still and is deliberately not the default.** It leaves only 3.1 GB of VRAM
> headroom and pins one core per worker — on a shared machine that is the setting that starves your
> co-tenants. Raise it yourself if the box is yours. The ceiling never bypasses adaptive sizing, so
> a card that cannot hold 12 simply seats fewer.

## Metadata (`Metadata.txt`)

Place a `Metadata.txt` next to the raw file with the treatment/experiment-type info. It is
resolved into `Growth_rates_analysis/factors.csv` + `factors.json` — one column per factor plus
the resolved role bindings — and every grouped analysis reads the axis from there. The
experiment configs the analyses understand are:

- **`ProtAux`** — prototroph on GFP, auxotroph on mCherry (the usual pairing)
- **`AuxProt`** — prototroph on mCherry, auxotroph on GFP
- **`AuxAux`** / **`AuxAuxSwapped`** — two auxotrophs, the first by strain name on mCherry / on GFP

They are detected from the sample sheet. To override the detection, set `general.experiment_type`
(Pipeline Settings → Growth Visualization & Statistics → **Cell types**). Colour follows the cell type
(purple prototroph, yellow auxotroph, indigo second auxotroph) — [[Experiment Factors]].


## `analysis.factors` — the grouping axis

| Key | Default | Meaning |
|---|---|---|
| `analysis.factors.group_by` | `"auto"` | Factor every comparison groups across. `"auto"` binds the single varying declared treatment factor (with none, the Mark-and-Find `Group` if it varies) and refuses when ambiguous; a factor name binds that factor; `"none"` pools every position. See [[Experiment Factors]]. |
| `analysis.factors.dose` | `"auto"` | The numeric factor dose-response reads (`growth_model`, per-dose curves, correlation-vs-dose). `"auto"` binds the one varying numeric sample-sheet column that carries a unit (never a `strains.csv` property); a factor name binds that factor; `"none"` turns dose-response off. An empty value is read as `"auto"`, not as off. With no such factor, or a named factor that is non-numeric or constant, those views are skipped with a stated reason, not fitted. An `"auto"` that finds two candidates: [[Experiment Factors]]. |
| `analysis.factors.dose_splits` | `[]` | The splits the treatment was applied in (Pipeline Settings → Growth Analysis → *Dose applied in splits*; commas or spaces, any spelling, matched as the analyses spell a split). **Empty means unknown, not "no dose"**: `growth_model` then fits every split, and the rule that takes a prototroph + auxotroph pair out of level statistics together applies in none. See [[Analysis Growth Model]] → *Which splits get fitted*. |

Factors come from `Metadata.txt` (every column), `strains.csv`, and the
Mark-and-Find group names. Full reference: [[Experiment Factors]].
