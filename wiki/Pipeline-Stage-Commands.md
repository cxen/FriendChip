# Pipeline Stage Commands

These are the **image-processing** stages. They turn raw timelapses into tracked lineages. Two
optional optical-flow stages are here too. The analysis stages (`growth_*`, `single_cell_analysis` and the
rest) are on [[Analysis Stage Commands]].

Every stage takes the same flags ([[CLI Common Flags]]): `--config`, `--source-dir`, `--test`,
`--positions`, `--dry-run`, `--print-plan`, `--interactive`, `--force` and
`--progress {auto,on,off}`. `bio2tiff` alone refuses `--positions` (exit code 1, nothing exported). It
exports the positions selected on the webapp's Bio2TIFF tab
(`positions.mark_and_find_groups_selection`).

> **Run each stage in its environment.** A stage works only in the environment the table names.

| Stage | Env | Reads | Writes |
|---|---|---|---|
| `bio2tiff` | `bioio` | raw `.lif`/`.nd2`, or the `.tiffset` that `import-tiffs` writes | `Tiff/PosNN/<Channel>/` |
| `denoising` | `bioio` | `Tiff/` | `Denoised_images/<method>_<params>/PosNN/<Channel>/` |
| `segmentation` | `omnipose` | `Tiff/` | `Segmentation_masks/PosNN/<Channel>/` |
| `accessory_masks` | `omnipose` | `Segmentation_masks/` | `Segmentation_masks/` (in place) |
| `tracking` | `tracking` | `Segmentation_masks/` | `Tracking/PosNN/<Channel>/…/tracking_output/` |
| `lineage` | `tracking` | `Tracking/` + `Segmentation_masks/` + `Tiff/` | `Tracking/…/lineage/` |
| `optical_flow` | `bioio` | `Tiff/` + `Segmentation_masks/` | `Optical_flow_analysis/` |
| `growth_of` | `bioio` | `Optical_flow_analysis/` | `Optical_flow_GR/` |

## When to use it

- **To process a new experiment** from the raw timelapse to tracked lineages, one stage at a time,
  checking each before the next.
- **To re-run one stage** after changing its settings, or for the positions where it failed
  (`--positions`).
- **To look up what a stage reads and writes**, and which environment it needs: the table above.

[[Guide Process a New Experiment]] walks through the whole sequence, settings included.
[[Guide Start from TIFF Files]] is for an experiment without a raw file.

## Do this

1. Export the TIFFs with `bio2tiff`. Then draw each position's crop and stabilisation rectangles on
   the webapp's Crop/Stab page. The later stages apply the rectangles as they read the images:

```bash
pixi run -e bioio friendchip bio2tiff  --config <exp>/friendchip_config.json
pixi run -e bioio friendchip configure --config <exp>/friendchip_config.json
```

2. Run the other stages in the order of the table. Preview each one with `--test` first (it writes
   under `Verifications/` only), then run it in full:

```bash
pixi run -e omnipose  friendchip segmentation --config <exp>/friendchip_config.json --test
pixi run -e omnipose  friendchip segmentation --config <exp>/friendchip_config.json
pixi run -e tracking  friendchip tracking     --config <exp>/friendchip_config.json
pixi run -e tracking  friendchip lineage      --config <exp>/friendchip_config.json
```

3. Run the optional stages only when you need them:
   - `denoising`, before `segmentation`, when `segmentation.use_denoised` is on;
   - `optical_flow` and `growth_of`, a growth measurement from optical flow, when
     `optical_flow.enabled` is on;
   - `accessory_masks`, before `optical_flow`.
4. After each stage, check that it finished: `friendchip status` ([[Command status]]).

## Next step

- Lineage tables built: run the analyses, [[Analysis Stage Commands]] (or all at once,
  [[Command reanalyse]]).
- Each stage finished: [[Command status]]. What a re-run would redo: [[Command validate plan verify]].
- The flags every stage takes: [[CLI Common Flags]].

## Reference

### What every stage refuses

Each refusal below fails one position by name; the other positions run. `friendchip verify` lists a
position with refused rectangles under `refused`, with the reason, and fails.

| Refused | Where | Cure |
|---|---|---|
| Two files of one channel give the same frame number, or a file holds several images. The frame number is the last number in the file name. | Every stage that reads `Tiff/` | Keep one image per file and one file per frame. |
| The crop and stabilisation rectangles overlap or leave the frame, or a chamber's crop overlaps another chamber's. | `denoising`, `segmentation` (where it applies the rectangles; a denoised channel is already cut), `lineage`, `optical_flow` in `paired` mode, `movies`, `data_quality` | Redraw them on the Crop/Stab page. |
| The image is turned and has no crop rectangle. | The same stages | Draw a crop rectangle. |

### `bio2tiff`

```bash
pixi run -e bioio friendchip bio2tiff --config <exp>/friendchip_config.json
```

Exports the raw Leica `.lif` or Nikon `.nd2` timelapse to one TIFF per frame. A folder of TIFFs comes in
through `import-tiffs` ([[Command import tiffs]]), which writes a `.tiffset` file that this stage reads the
same way. Position group names come
from the file's own metadata (Leica Mark-and-Find names, ND2 scene headers).

**When to use:** the first stage of every experiment. Run it again after changing the exported
positions or the frame range. The webapp's Bio2TIFF tab runs it too.

**Outputs.**

- `Tiff/PosNN/<Channel>/<source stem>_<PosNN>_<start>-<end>_<Channel>_<frame>.tif`, for example
  `sample_Pos01_1-400_Phase_001.tif`. `<start>-<end>` is the configured frame range of the position's
  group. `<frame>` has at least three digits.
- `Tiff/_bio2tiff_export.json`: what was exported, with which settings.
- `Tiff/_frame_times.json`: when each frame was acquired.

[[Command validate plan verify]] describes the two records. A re-run exports only what is missing. That
includes a run that was killed: the record is written before each position starts and again when it is done.
`--test` exports the first frame of one position into `Tiff/Verifications/`.

> **A re-export with a different frame range deletes** that position and channel's TIFFs of the old
> range.

#### Export settings

These two keys decide the pixel values, for every channel. Changing either exports every frame of the
channels it affects again at the next run.

| Key | Default | What it does |
|---|---|---|
| `acquisition.digitizer_bits` | `"16"` | The camera's bit depth: `8`, `12` or `16`. Any other value fails the stage before it writes. 8-bit data are multiplied by 257 and 12-bit data by 16.004, up to 65535. 16-bit data are written as read. |
| `acquisition.contrast_adjustment` | `false` | `true` stretches **each frame on its own**. `configure --template` does not copy `true` into a new config. `acquisition.fluorescence_is_expression` turns the stretch off (below). |

The stretch maps a fluorescence frame's 0.1th to 99.9th percentile onto the full 16-bit range. A Phase
frame uses the percentiles of its centre third, then gamma 0.6. A stretched fluorescence frame no
longer holds the camera's intensities, and values of two frames cannot be compared.

**With the stretch off,** the TIFFs hold the camera's counts. Segmentation, stabilisation, denoising,
optical flow, the Crop/Stab page, movies, `single-track-movie` and the data-quality montage apply the
same stretch as they read each frame. An experiment therefore segments and looks the same with either setting. `lineage`
reads the TIFFs as they are, and nothing is stretched under `fluorescence_is_expression`.

Each stage learns from `Tiff/_bio2tiff_export.json` whether a channel was stretched, never from the
setting. A channel whose record holds both kinds stops the stage with its name: export it again.

#### What the export covers

- **Files.** Every `.lif`, `.nd2` and `.tiffset` at the top level of the source directory is exported with the same
  position selection. The scan builds the selection from the first file it can read. A selected
  position that a file does not have is skipped for that file.
- **Two files with one stem** (`sample.lif` and `sample.nd2`) would write the same TIFF names. The
  stage refuses before writing anything and names them (`source_conflicts`).
- **Frame range.** A range that ends past a file's last frame is cut there, and the file names keep the
  configured end. A range that starts past the last frame fails that position.
- **Channels.** With `channels.selected` empty, every channel that has a name is exported, including
  one the sample sheet declares absent. Otherwise a selected channel that the sheet declares absent at
  a position is not exported there.
- **`positions.selected` is overwritten.** A successful full run sets it to every position of the
  exported groups. Narrow it again after a re-export. A `--test` run or a failed run leaves it as it was.
- **A position that fails** is named in the result, and the other positions are exported.

#### Channel names

A filter label (FITC, TRITC, 488, Texas Red, a channel index) says nothing certain about the protein in
the bacterium. FriendChip never turns one into a fluorophore name. Each raw channel takes its name
from the first of these that gives one:

1. **Your declaration**, `acquisition.channel_names`
   (`[{"raw": "<file's name>", "name": "<fluorophore>"}]`, or the *Stored as* column of the Bio2TIFF
   page's *Channels* table).
2. **`Phase`**, for brightfield or phase contrast.
3. **The sample sheet.** The raw channel's colour is matched to the **one** fluorophore of that colour
   in the strain names. A strain named `StrainB-mTomato` names a TRITC channel `mTomato`. Green covers
   FITC, 488 and yellow labels; red covers TRITC, Texas Red, 561 and orange labels.
4. **An earlier export's folder** (*Edge cases* below).

The start of the run prints the mapping (`TRITC → mTomato (red, from the sample sheet)`).

| Case | What happens |
|---|---|
| Nothing names the channel (the sheet has no fluorophore of its colour, or two). | It is not exported. If a selected channel needs it, that raw file is refused, and the message says which channel to name. Other raw files are exported. |
| Two raw channels would take one name. | The second stays unnamed, with that reason. |
| The sample sheet declares that the channel holds no strain. | It needs no name. |
| The channel has a name and is not in `channels.selected`. | It is not exported, and the run says `channel FITC is named Green but Green is not in channels.selected, so it is NOT exported`. |

**Naming a channel after the scan selects it.** The scan records the raw channels it could not name in
`bio2tiff.unnamed_raw_channels`. When you later name one, its name joins `channels.selected`: in
memory at the next stage run, with a warning, and in the file at the next `friendchip migrate` or
webapp start. A channel that the scan did name and you deselected is never selected again.

A later sample-sheet edit can name such a channel too. `bio2tiff` then exports it and says
`channels.selected: added …`. A full run saves the new selection. A `--test` run does not, and says
so.

#### Frames the microscope did not acquire

Every fluorescence plane is checked before it is written. Phase is not checked.

**A repeated plane is left out.** A Nikon (NIS) timelapse that takes fluorescence only every Nth loop
saves the last fluorescence image again on the loops it skips. A plane identical to the previous frame
of its channel is such a copy. The export then writes Phase at every frame, and the fluorescence channel
only at the frames it acquired. Frame numbers never change: `Tiff/Pos01/Phase/` holds frames 1–7 and
`Tiff/Pos01/GFP/` frames 1, 3, 5, 7.

- The log and the stage report (`not_acquired_planes`) say so for each position and channel:
  `…:Pos01/GFP: acquired every 2nd frame (4 of 7 frames); frames 2, 4, 6 were not acquired …`,
  or that the repeats are irregular.
- The skipped frames are recorded in `Tiff/_bio2tiff_export.json` (`not_acquired`). Neither a re-run
  nor `friendchip verify bio2tiff` counts them as missing, and the webapp counts them as exported.

| Later stage | What it does on the skipped frames |
|---|---|
| `segmentation` | In a two-colour co-culture, carries each cell's strain along Phase, and both strain channels get a mask on every Phase frame ([[Segmentation and Identity]] → *Fluorescence on fewer loops than Phase*). |
| `lineage` | Leaves the intensity columns empty and says so. |
| `optical_flow`, `paired` | Compares only the frames the channel acquired. |
| `movies` | A composite shows only the frames that every enabled channel has, and the run says how many it dropped. |

**A blank plane stops its position.** A plane with one value everywhere is blank. Nothing is exported
for the position, **and any TIFFs it already had are removed, Phase included**. The stage fails and
names the channel, the frames and the reason
(`sample.lif:Pos03: refused, nothing exported for this position: mCherry frame 4 blank …`). The other
positions are exported. `Tiff/_bio2tiff_export.json` keeps the refusal under `refused_positions`, and
`friendchip verify bio2tiff` names the position until it exports cleanly. When only the last frames
are blank, the acquisition stopped early: the message gives the frame at which to end the range.

A re-run does not read a frame that is already exported, and does not check it. `--force` reads and
checks them all, and removes a TIFF written earlier for a skipped loop.

#### When fluorescence measures expression

By default a fluorescence channel labels a strain, and each cell is assigned to one channel. That is
wrong for one strain whose every cell carries the reporters, such as one promoter fused to GFP and
another to mCherry. Each cell would be given one of two false strains, and a cell that switches
promoter would leave its track.

For such an experiment, tick **Fluorescence is expression** beside *Contrast adjustment*
(`acquisition.fluorescence_is_expression`) and keep every channel selected, Phase included. After
changing the option, run again from `bio2tiff`. Leave *One strain is not fluorescent*
(`acquisition.nonfluorescent_strain`) off: segmentation refuses the two together.

| Stage | What changes |
|---|---|
| `bio2tiff` | Writes every channel without the contrast stretch, whatever `acquisition.contrast_adjustment` says. The bit-depth scaling still applies, and the TIFFs hold the camera's own counts only at `digitizer_bits` 16. |
| `segmentation`, `tracking`, `lineage` | Work on Phase only, whatever the `segmentation.derive_*` keys and `<stage>.channels` say. With only reporters in `channels.selected`, `segmentation`, `accessory_masks`, `optical_flow` and `growth_of` stop with rc=1 before writing and name them, and `verify` says the same (`plan` too, for all but `growth_of`): add Phase. |
| `lineage` | Adds the reporter columns below. It refuses TIFFs exported with the contrast stretch, and names the channel. |
| The growth analyses | Read Phase, as in a label-free experiment. Proximity, the interface scopes and the interaction model have no partner to read. |
| `single_cell_analysis`, `lineage_selection` | Read each reporter minus each of the four backgrounds, side by side, whatever `single_cell_analysis.intensity_analysis` and `lineage_selection.intensity_phenotype` say. See [[Analysis Reporter Expression]] and [[Analysis Lineage Selection]]. |

**The reporter columns.** `lineage` adds these five columns per reporter to `track_output_strack.csv`,
and `growth_analysis` carries them into `track_output_strack_updated.csv`. All hold raw counts, with
nothing subtracted. There is no bleed-through correction. A frame the microscope left all-zero is
NaN, never 0.

| Column | What it is | Where it misleads |
|---|---|---|
| `intensity_mean_<channel>` | The cell's mean. | Includes every background below. |
| `background_gap_<channel>` | One number per frame: the median over the pixels of the crop that no cell covers. | Neighbours' light lands in the gaps. This background rises with the signal and can hide a real difference between conditions. |
| `background_outside_<channel>` | One number per frame: the median of the uncropped frame beyond the crop rectangle plus 40 px. NaN with no crop rectangle. | It misses anything that fills the chamber. A cell dimmer than its surroundings can still read as positive. |
| `background_local_<channel>` | One number per cell: the mean of the cell-free pixels in a square of side `REPORTER_LOCAL_BOX_UM` around each of the cell's pixels. | It collects the neighbours' light locally. A bright cell among bright cells reads low. |
| `background_band_<channel>` | One number per cell: the median of the cell-free pixels in a band `REPORTER_BAND_UM` high across the whole chamber, centred on the cell's row. | A dim cell beside a bright one keeps its neighbour's spill and reads high. It does not follow light that varies across the chamber at one depth. |

- **Which backgrounds follow uneven light.** Light that brightens along the chamber reads as expression
  that rises with depth against the gap and outside backgrounds. The local and band backgrounds follow
  such light. Part of a steep gradient near the opening still stays.
- **Cell-free pixels** for the local and band backgrounds are only those inside the chamber: a pixel that
  some cell covered in at least `REPORTER_LOCAL_FOOTPRINT_SHARE` of the frames since a cell first
  covered it. Where a crop holds two chambers, a box that crosses the wall mixes them.
- **NaN.** The local background is NaN for a cell whose box holds fewer than
  `REPORTER_LOCAL_MIN_FREE_PIXELS` cell-free pixels on average, and the band background for one whose
  band holds fewer than `REPORTER_BAND_MIN_FREE_PIXELS`. The gap and outside backgrounds are NaN when too few
  pixels are free.

**How to read them.** No background is established as the right one. Read the four together, and keep a
condition where the reporter should be off as your control. A share of bright cells counted on the
local background is too small where bright cells cluster: check it against the band and gap backgrounds.

| Constant | Value |
|---|---|
| `friendchip.runners.lineage.REPORTER_LOCAL_BOX_UM` | 6.6 (µm, the side of the local background's square; an odd pixel count at the experiment's pixel size) |
| `friendchip.runners.lineage.REPORTER_LOCAL_FOOTPRINT_SHARE` | 0.5 (share of the frames since a cell first covered a pixel that makes it part of the chamber) |
| `friendchip.runners.lineage.REPORTER_LOCAL_MIN_FREE_PIXELS` | 10 (cell-free pixels a cell's box must hold on average, or it reads NaN) |
| `friendchip.runners.lineage.REPORTER_BAND_UM` | 4.0 (µm, the height of the band background's band of chamber depth; an odd pixel count at the experiment's pixel size) |
| `friendchip.runners.lineage.REPORTER_BAND_MIN_FREE_PIXELS` | 25 (cell-free pixels a cell's band must hold, or it reads NaN) |

##### A position whose reporter readout is wrong but whose growth is fine

A defect can reach the fluorescence and not Phase, such as a glow over one field in the reporter
channels. The position's segmentation, tracks and growth are still good. Declaring the position in
`growth_analysis.excluded_positions` would lose its growth too. Declare it in
**`acquisition.reporter_excluded_positions`** instead (default `[]`; Pipeline Settings → Growth analysis →
*Reporter-only exclusions*, one `Pos02: reason` per line):

```json
"acquisition": {
  "fluorescence_is_expression": true,
  "reporter_excluded_positions": [
    {"position": "Pos02", "reason": "glow over the field in both reporter channels"}
  ]
}
```

The setting is read only with `fluorescence_is_expression` on. After changing it, re-run the stages of
the first row below.

| Effect | Where |
|---|---|
| **Leaves the position out** | Every pooled reporter statistic: `single_cell_analysis`'s reporter views ([[Analysis Reporter Expression]]), `lineage_selection`'s expression phenotypes, the group medians and peak depths of `growth_depth_analysis`'s reporter and promoter-activity maps, and `data_quality`'s steady-state record for those panels. |
| **Keeps the position** | Its growth rate, tracks, growth maps and growth edges, and every statistic that reads no reporter. |
| **Flags it** | Its rows stay in the per-position tables with `reporter_excluded` (the depth × time map and the peak rows of the edge tables). |
| **Names it, with the reason** | The caption of every per-level reporter figure ("Pos02 reporter readout left out (declared): …"), each stage's message and `details.reporter_excluded`. `friendchip status` lists it, and any stage that ran under another set ([[Command status]]). |
| **Refuses the list** | An entry with no reason or no position, a position named twice, or one the experiment does not select. The webapp answers 400; a stage stops with rc=1 and writes nothing. |

A `movies` run with `paint: cell` still paints the position's cells, and shows the reason.

##### When `lineage` names a raised reporter background

`lineage` compares each position's background outside the chamber with the other positions'. A raised
background often means a glow over that field. The check is advisory: nothing is dropped and the return
code does not change.

| Quantity, per reporter | How it is computed |
|---|---|
| Outside background of a position | The median of `background_outside_<channel>` over its frames. |
| Cell signal of a position | The median over its cells and frames of `intensity_mean_<channel>` minus that background. |
| `floor` | The outside background of the position at the `REPORTER_GLOW_FLOOR_PERCENTILE` percentile of all positions (always one position's own value). |
| `typical_signal` | The median over positions of the cell signals. |
| Raised | A position whose outside background exceeds the floor by more than `REPORTER_GLOW_SIGNAL_MULTIPLE` times the typical signal. |

**What to do.** Look at the named position's reporter frames. If a glow covers the field, declare the
position in `acquisition.reporter_excluded_positions` (above).

**Where a raised position is named.** A WARNING in the stage log, the stage message
("Reporter background raised … Pos10 mCherry 792 vs 420 (+372 > 40)") and
`details.reporter_background_raised`. Each entry there has `position`, `reporter`, `outside_background`,
`floor`, `excess` and `typical_signal`.

**When the check can miss a position.** With about three quarters of the positions or more raised, the
floor itself is raised, and the check names too few. With four positions or fewer the floor is their
lowest outside background, and one low position sets it.

**What a partial run compares.** A run narrowed with `--positions` reads the lineage tables that the
other selected positions already have. It names every raised position, theirs included. A `--test` run
does the same over a short window: the first split, its first `lineage.TEST_RUN_FRAMES` frames, for
every position. An earlier table built under other settings (another crop or stabilisation rectangle,
`lineage` setting or reporter set) is left out.

`details.reporter_background_check` records the comparison for each reporter:

| Field | Meaning |
|---|---|
| `floor`, `typical_signal`, `threshold`, `positions` | The numbers used, and how many positions gave them. |
| `positions_from_earlier_runs` | Positions read from an earlier run's tables. |
| `not_assessed` | Why there was no check: fewer than `REPORTER_GLOW_MIN_POSITIONS` positions with an outside background, or no positive typical signal. |
| `earlier_tables_left_out` | Each earlier table left out, as `PosNN/<channel>/<split>: <reason>`. `friendchip status` names each as not re-checked. |
| `compared_window` | `GLOW_WINDOW_WHOLE_MOVIE` ("every split, whole movie"), or under `--test` `GLOW_WINDOW_TEST_RUN` ("first split, first … frames of each table (a --test run)"). |

| Constant | Value |
|---|---|
| `friendchip.runners.lineage.REPORTER_GLOW_SIGNAL_MULTIPLE` | 1.0 (typical cell signals the outside background may sit over the floor) |
| `friendchip.runners.lineage.REPORTER_GLOW_MIN_POSITIONS` | 3 (positions with an outside background the check needs) |
| `friendchip.runners.lineage.REPORTER_GLOW_FLOOR_PERCENTILE` | 25 (the percentile of the positions' outside backgrounds taken as the floor) |
| `friendchip.runners.lineage.TEST_RUN_FRAMES` | 5 (frames a `--test` run builds per table, and reads of each other position's first split) |

### `denoising`

```bash
pixi run -e bioio friendchip denoising --config <exp>/friendchip_config.json
```

Denoises the exported frames, on the CPU only.

**When to use:** when segmentation struggles on noisy raw frames.

**Three settings make a stage read the denoised images.** Without them every stage reads the raw
`Tiff/`.

- `segmentation.use_denoised = true`, for `segmentation`.
- `optical_flow.denoised_method`, for `optical_flow` ([[Analysis Optical Flow]]).
- The `crop_stab_denoised` source, for a movie ([[Command movies and single-track-movie]]).

> **Denoised fluorescence is not quantitative.** Every method first stretches each frame on its own
> (the 1st to 99th percentile of its non-zero pixels). Two frames' values cannot be compared. The
> wavelet method also equalises contrast locally (CLAHE), and a cell's brightness then depends on its
> neighbours. Use denoised images for segmentation only.

With `segmentation.use_denoised = true`, the strain calls and `assignment_confidence` come from the
denoised fluorescence, and are no longer fluorescence measurements. Reporter readouts
(`acquisition.fluorescence_is_expression`) always read the raw `Tiff/`. Both stages warn when a
fluorescence channel is denoised (`details.quantification_warning`), and the webapp shows the warning
beside both controls.

**Outputs.** `Denoised_images/<method>_<params>/PosNN/<Channel>/`, where the directory name holds the
method and all its parameters (by default `wavelet_strength_5_wavelet_mode_hard/`). Each frame is already
**cropped and stabilised**, and is smaller than its `Tiff/` frame. `--test` writes under
`<that directory>/Verifications/PosNN/<Channel>/`.

- Changing the method or a parameter writes a **new** set beside the old one, which stays on disk.
- **The stage deletes** any TIFF outside the position's exported frame range in a channel directory it
  writes.

**Methods and `denoising.params`.** `denoising.method` takes a name below. `denoising.params` defaults to
`null`, the method's own defaults. Set it to an object to change some of them: a parameter left out keeps
its default, and one the method does not use is ignored.

| Method (other names) | Parameter | Default | Accepted values |
|---|---|---|---|
| `wavelet` (`speckle`) | `strength` | 5 | A whole number, at least 0. At 0 only the contrast steps run. |
| | `wavelet_mode` | `hard` | `hard` or `soft`. Another value warns and runs `hard`. |
| `tv_chambolle` (`tv`, `tvchambolle`) | `weight` | 0.1 | Above 0 |
| | `eps` | 2e-4 | A number |
| `bilateral` | `sigma_color` | 0.05 | A number |
| | `sigma_spatial` | 3.0 | Above 0 |
| `nl_means` (`nlmeans`, `nl-means`) | `h` | 0.1 | A number |
| | `patch_size` | 5 | A whole number, at least 1 |
| | `patch_distance` | 6 | A whole number, at least 1 |
| | `fast_mode` | `true` | `true` or `false`, without quotes |

**`denoising.channels`**

| Setting | What the stage does |
|---|---|
| `"*"` (default) | Denoises every selected channel. |
| A partial list, such as `["GFP"]` | Denoises the listed channels. Copies the others to `Denoised_images/` with the crop and stabilisation applied, and segmentation still finds every channel. |
| `[]` (every box unticked) | **Skips the stage**: nothing read, nothing written, `rc=0`. |
| A bare name, such as `"GFP"` | Reads it as `["GFP"]`. |
| A blank string | Reads it as `"*"`. |
| Anything else | Reads it as `"*"`, with a warning. |

A channel you ask for that the stage cannot reach is named in the message (*Left out, not written:
GFP (…)*) and in `details.channels_left_out`. The channel is a reporter, or is not in
`channels.selected`. Draw its movie with `crop_stab`, because `crop_stab_denoised` has no frames for it.
When `channels.selected` holds only reporters, the stage denoises nothing and ends with `rc=0`
(`details.skipped`, reason `reporters_only`). An empty `channels.selected` reads every channel folder.

**What fails or is refused.**

| Case | What happens | Cure |
|---|---|---|
| A parameter outside the table: not a number, NaN, infinite, a fraction for a whole number, a quoted or numeric `fast_mode`. | rc=1 before a frame is read, naming `denoising.params.<name>` and the value. The webapp's save, `plan` and `verify` refuse it too. | Correct the value. A cleared box saves as the default. |
| The filter turns part of a frame into NaN. | The frame is not written and the run fails. | With `bilateral`, raise `sigma_spatial` or `sigma_color`: both small together cause it. |
| No frame at all in scope. | The run fails and names the scope it asked for. | Export the positions, or correct the scope. |
| A requested position with no TIFF directory or no frame. | Named by the run and by `verify` (`missing_positions`, `positions_without_data`). | Export it. |

**When `segmentation.use_denoised` is on,** segmentation reads the set that the current
`denoising.method` and `denoising.params` name, and its start line names the set.

| On disk | What segmentation does |
|---|---|
| The named set | Reads it. |
| Only another set | Refuses with rc=1 and names what it found. |
| No `Denoised_images/` at all | Reads the raw `Tiff/`, with a warning. |
| A position denoised under other rectangles or another turn | Refuses that position and says what moved: run `denoising` again. |

`friendchip verify denoising` also reports a channel as stale when its crop or stabilisation rectangle has
moved since the images were written.

### `segmentation`

```bash
pixi run -e omnipose friendchip segmentation --config <exp>/friendchip_config.json
```

Outlines the cells with Omnipose and decides which strain each cell is.
**[[Segmentation and Identity]]** explains the outlines, the identity rule and its settings, and the
records that show what the rule did. This section lists the command's settings, files and refusals.

> **Omnipose is for non-commercial use.** This stage calls Omnipose as a library, and Omnipose is
> under the Omnipose NonCommercial License (University of Washington). FriendChip's MIT licence
> does not change that: running this stage is use of Omnipose and carries its non-commercial
> limit. See [THIRD_PARTY_NOTICES](https://github.com/cxen/FriendChip/blob/main/THIRD_PARTY_NOTICES).

**When to use:** after `bio2tiff`, and after `denoising` if you use it.

**Outputs.** In `Segmentation_masks/PosNN/<Channel>/`, for segmented and derived channels alike:

| File | What it holds |
|---|---|
| `<stem>_cp_masks.tif` | One frame's cells: uint16 labels, 0 = background. |
| `_job.json` | The record of what Omnipose segmented. `off_settings_frames` lists the frames that ran off your configured settings. |
| `_derived_job.json` | The record of a derived channel. |
| `identity_frames.json`, `identity_confidence.json` | What the identity rule did, per frame and per cell ([[Segmentation and Identity]] → *Records you can check*). |

A `<stem>_cp_outlines.tif` beside a mask was written by a version before this one. No stage writes, reads
or asks for those files. `friendchip cleanup --config <config> --outlines` lists them and, with `--apply`, deletes
them ([[CLI Common Flags]] → *`friendchip cleanup`*).

The evidence masks go to `<Channel>_omnipose/`. They are never tracked.

#### Which channels are segmented and which are derived

| Key | Default | What it does |
|---|---|---|
| `segmentation.derive_gfp_from_phase` | `true` | On: Phase is segmented, and the green channel's masks are the Phase cells the identity rule calls green. Off: Omnipose segments every fluorescence channel directly, and nothing is derived. |
| `segmentation.derive_mcherry_from_phase` | `true` | On: the red channel's masks are the Phase cells called red, plus red objects that touch no Phase cell. Off: the red channel's masks are Omnipose's own, cleaned at the edge. No effect when `derive_gfp_from_phase` is off. |
| `segmentation.use_denoised` | `false` | On: reads the denoised images (`denoising` above). |

**GFP and mCherry are roles.** The derived "GFP" is the one **green-family** channel in
`channels.selected`. "mCherry" is the one **red-family** channel. A channel's own name gives its family
(`GFP`, `sfGFP`, `Green`; `mCherry`, `mTomato`, `Red`). Otherwise the raw name it was declared from in
`acquisition.channel_names` gives it (`Ch1` from `FITC` is green). Output folders keep your names.

| At a position | What is segmented |
|---|---|
| `acquisition.nonfluorescent_strain` is on ([[Segmentation and Identity]] → *One strain with no fluorescence*) | Both strains are derived from Phase, whatever the two `derive_…` keys say. The labelled strain's channel is the evidence, and the other strain's masks are the channel `NonFluor`. The rows below do not apply. |
| One green and one red channel | Both are derived from Phase. Omnipose's own colour masks are the evidence. |
| The sheet declares no red strain | Every Phase cell is green. |
| The sheet declares no green strain | Nothing is derived. The red channel is segmented directly, and an earlier `<red channel>_omnipose/` is removed. |
| No single green channel (a channel neither name places, or two of one family) | Every fluorescence channel is segmented directly. The run **warns** (`details.derivation_warning`) and names each channel and why. |
| A green channel and no single red one | The green channel **gets no masks**, with the same warning. The other channels are segmented directly. |

**A green channel without its red partner.** A position can have green TIFFs, no red TIFFs, and no
declaration in the sheet that the red strain is absent. The run then warns at the start:
`derive_gfp_from_phase is on but N position(s) with GFP images have no mCherry (Pos02, …), so GFP gets no masks there.`
Export the red channel if its strain is in the chamber. If not, declare those positions' strains in the
sheet, or set `segmentation.derive_gfp_from_phase=false`.

**A channel with no strain at a position.** When the sheet's `Species` column declares a strain absent
at a position, its channel is skipped there, and **masks already written for that channel are deleted**.
A position the sheet does not cover is segmented as usual. For positions that are already complete, use
`friendchip cleanup --config <config> --apply`.

#### Omnipose settings

Set these **per experiment**, under `segmentation.omnipose`. They apply only to the channels that
`channels` lists; Omnipose runs every other channel at the defaults.

| Key | Default | What it does |
|---|---|---|
| `mask_threshold` | `-2.0` | How readily a pixel joins a cell. A lower value fills more. |
| `tile` | `true` | Whether Omnipose works on the frame in tiles. |
| `presmooth_sigma` | `0.0` | A Gaussian blur, in pixels, on the image Omnipose sees. 0 is off. A value outside 0–3 is clamped. The identity rule reads the unblurred image. |
| `min_size` | `30` | The smallest object kept, as an area in pixels. 0 keeps every object. |
| `flow_threshold` | `0` | Above 0, drops a mask whose shape disagrees with the flow field it was drawn from by more than this. 0 is off. |
| `model_phase` | blank | The network for Phase. Blank is `bact_phase_omni`. |
| `model_fluorescence` | blank | The network for fluorescence. Blank is `bact_fluor_omni`. It does nothing until a fluorescence channel is in `channels`; the run says so (`details.unused_models`). |
| `channels` | `["Phase"]` | The channels these settings apply to. Blank means the default. |

**What to try when the masks fail:**

| Symptom in the Phase masks | Try |
|---|---|
| A patch of cells has no mask in one frame and is back in the next. | `mask_threshold: -4` with `tile: false`. |
| Whole frames collapse every few frames, or the patches survive `-4`. | `presmooth_sigma: 0.7`. |

A `mask_threshold` of `-5` masks the empty chamber, and a `presmooth_sigma` of 1.0 merged neighbouring
cells on one microscope. Keep `mask_threshold` and `tile` at the defaults on a fluorescence channel: on
an empty frame, `-4` without tiling drew one label over the whole field.

Leave `min_size`, `flow_threshold` and the models alone unless your images need another value. No other
value has been shown to give better masks here. On 12 crowded frames a `flow_threshold` of 0.4 was no
better for tracking and took 80% longer.

**Choosing a model.** Give one of these:

- **A built-in's name:** `bact_phase_omni`, `bact_fluor_omni`, `worm_omni`, `worm_bact_omni`,
  `worm_high_res_omni` or `cyto2_omni`. Omnipose downloads a built-in the first time it is used. A
  computer with no internet access needs the file in `~/.cellpose/models/` beforehand.
- **`bact_bf_omni`**, a brightfield model for bacteria by Lo et al. (2024, doi:10.1101/2024.11.25.625259),
  for the Phase model. It is not part of Omnipose: FriendChip downloads it from Zenodo
  (doi:10.5281/zenodo.14225611) into the same folder. Every segmentation run that uses it asks Zenodo for the
  latest version and, when there is a newer one, downloads it and segments the channel again. Without
  internet access the file on the computer is used. Its licence is CC BY-NC 4.0: non-commercial use only.
- **The path of a model file** that the webapp trained on your corrections
  ([[Configuration and the Webapp]]) or Omnipose's own training saved. The model must be a 2D
  network. `~` works, and a relative path starts at the folder holding `friendchip_config.json`. *Work locally*
  copies the models that the webapp trained and no other: for one of your own, use an absolute path or copy the
  file yourself.

Only the two default networks have been checked with this pipeline. `bact_bf_omni` was run on one frame, to see
that it loads and finds cells; it has not been judged on brightfield data.

**Refused values.** The run stops before it reads a frame and names the setting. `plan`,
`friendchip verify segmentation` and the webapp's save refuse the same values:

- a model that is neither a name above nor a readable file;
- a `min_size` or `flow_threshold` that is in quotes, is not a number or is below 0;
- a `min_size` with a fraction;
- a `mask_threshold` or `presmooth_sigma` that is not a number;
- a `tile` that is not `true` or `false`.

The webapp's save keeps a stored model it cannot read when you did not change it, because the path may
be right on the computer that runs the stage.

#### What fails, and what only warns

| Case | What happens |
|---|---|
| A selected channel has no frame: an empty folder, no frame in the frame range, or no folder where the sheet declares the strain. | The channel gets no masks and the run goes on. The message names it ("No frames to segment in Pos01/GFP: no masks were made there.") and `details.channels_without_frames` says which of the three it was. Export the channel or correct the frame range, then segment again. |
| That channel is the derived one (GFP). | Nothing is derived at the position, and by default the red strain has no tracked masks there either. |
| Phase has no frame, or the red channel has none where the sheet declares the red strain. | The position fails: "Pos01: Phase: no TIFF files in …/Tiff/Pos01/Phase, so GFP and mCherry cannot be derived". `friendchip verify` says the same. |
| A source frame cannot be read. | The frame is skipped and named (`details.unreadable_sources`). The next run tries the channel again. |
| A frame is too sparse or too small for your settings. | Omnipose tries it alone with tiling off, then resampling off, then clustering off. The other frames keep your settings. |
| Every one of those tries fails. | The frame gets a **blank mask** and an error in the log, and the stage still succeeds. Every track through the frame breaks. |
| Any other Omnipose error. | The channel fails. |

**GPU and CPU.** Positions run side by side, as many as the card's memory allows. The stage uses the CPU
when no GPU is usable, or when `compute.backend` is `thread` or `serial`. At most 4 positions then run
at once, and never more than half the allocated cores (`serial`: one). On a Mac, those positions share the
allocated cores evenly. The start line says which device it uses.

#### Resuming and verifying

- **What is skipped.** A channel already segmented or derived is skipped, and the log names every skip
  and re-run with its reason.
- **What runs again.** Deleting masks, or changing the source TIFFs, the settings or the rectangles,
  segments the channels they affect again. A model file is recognised by its content: moving or renaming
  it changes nothing.
- **Adding a setting at its default** re-runs nothing.
- **To force everything,** use `--force` or delete `Segmentation_masks/`.
- **`friendchip verify segmentation`** checks each derived channel against its `_derived_job.json`: the
  exact frames, the file sizes, and any mask the record does not claim.

### `accessory_masks`

```bash
pixi run -e omnipose friendchip accessory_masks --config <exp>/friendchip_config.json
```

Writes the binary masks that `optical_flow` reads, beside segmentation's masks. Segmentation's own files
stay as they are.

| File | Content |
|---|---|
| `<stem>_binary.tif` | 255 inside a cell, 0 outside. One beside every `<stem>_cp_masks.tif` of the selected positions and channels, within each position's frame range. |
| `<stem>_shadow.tif` | The binary minus each cell's outline pixels, which separates touching cells. One beside every binary. The outline is computed from the mask; a legacy `<stem>_outlines.jpeg` beside the mask is read instead (pixels brighter than 240). |
| `_accessory_masks_job.json` | The record: what the run wrote, and the masks and legacy outlines it read. |

**When to use:** before `optical_flow`, in either mode. `optical_flow.mask_types` (default `["binary"]`)
asks for these masks, and `optical_flow` fails a job by name when the type it asks for is missing.

- In **`unpaired`** mode the mask is the image the flow is computed from, and `binary` is the one to use.
  A label image gives false gradients where two touching cells have different labels.
- In **`paired`** mode (the default) the mask only sets a threshold. `cp_masks` gives the same result as
  `binary`. Set `mask_types` to `["cp_masks"]` to do without this stage.

**It runs only when optical flow reads its masks.** With `optical_flow.enabled` off, or with neither
`binary` nor `shadow` in `optical_flow.mask_types`, the stage returns at once (exit 0) and writes
nothing. A switch that is not `true` or `false` is refused by name.

**Re-run it after segmenting again.** Nothing does so automatically.
`friendchip verify accessory_masks` reports a directory as stale when its masks or legacy outlines have
changed since.

- **A shadow is optional.** A shadow that cannot be written does not fail the run. Its error is in
  `details.results[].errors`. Read that list when you use `shadow` masks.
- **A `<stem>_cp_outlines.tif` is never read.** A run before this version made the shadow from that file.
  Such a folder still verifies while those files are there. Once you delete them it reads as stale
  until the stage runs again, which writes the same shadows.
- **Nothing in scope.** A run that finds no mask at all fails. A channel or position without masks is
  named by the run and by `verify` (`missing_positions`, `positions_without_data`).
- **`--test`** writes its one frame in place and no record. The frame is identical to a full run's.

### `tracking`

```bash
pixi run -e tracking friendchip tracking --config <exp>/friendchip_config.json
```

Links each cell's masks from frame to frame into tracks, and calls divisions. There are two methods,
chosen with `tracking.method`: `packtrack` (default, *PackTrack* below) and `strack`.

`strack` builds on the ideas of
STrack (Todorov, Miguel Trabajo and van der Meer 2023, *mSphere* 8(2):e00658-22,
[doi:10.1128/msphere.00658-22](https://doi.org/10.1128/msphere.00658-22)) and the Image Analysis Applet
(A. Vaidyanathan); see
[THIRD_PARTY_NOTICES](https://github.com/cxen/FriendChip/blob/main/THIRD_PARTY_NOTICES).

**When to use:** after `segmentation`.

**Outputs.** One table per frame,
`Tracking/PosNN/<Channel>/tracking_output/tracking_table_time<N>.csv`, with `N` counting from 0. `--test`
writes under `Tracking/Verifications/PosNN/<Channel>/…`.

| Column | Meaning |
|---|---|
| `Timepoint` | The table's `N`. |
| `Mask_nb` | The cell's label in that frame's mask. |
| `Centroid_x`, `Centroid_y` | The cell's centroid. |
| `Mother_mask` | The label of the linked cell in the previous frame; 0 when unlinked. |
| `Pctg_matching` | The overlap percentage of an overlap link; 0 for a distance link. Under `packtrack`, the share of the cell lying on its mother once she is moved by the predicted step. |
| `Centroid_x_mother`, `Centroid_y_mother`, `Distance_to_mother` | The linked cell's centroid, and the distance to it. |
| `Step_x`, `Step_y` | Only under `packtrack`: the step, in pixels, the images predicted for the linked cell. Empty when unlinked. |

`tracking_manifest.json`, beside `tracking_output/`, lists the masks tracked and the settings used. It
reads `completed: false` while the channel is being tracked.

#### Settings

| Key | Default | What it does |
|---|---|---|
| `tracking.channels` | `[]` | The channels to track. Empty means the **strain channels**: Phase is left out unless it is the only channel. Add Phase for one track set of all cells in the Tracking Viewer. A name that is not selected is dropped with a warning. |
| `tracking.method` | `packtrack` | `packtrack` links by the motion in the Phase images and reads none of the settings below. `strack` links by overlap, then distance. |
| `tracking.max_distance` | `50` | The farthest a cell that overlaps nothing in the next frame may move, in pixels. Raise it when fast cells lose their tracks; lower it when distant cells are joined. 0 turns distance links off. |
| `tracking.max_angle` | `30` | The division cone, in degrees (below). 0 means no mother gets a second daughter. |
| `tracking.division_area_band` | `[0.7, 1.3]` | The allowed sum of the two daughters' areas, as a multiple of the mother's. Blank turns the check off. |
| `tracking.use_momentum` | `true` | Favours a daughter that lies ahead of a moving mother (below). |
| `tracking.momentum_weight` | `0.5` | How strongly it does so. |
| `tracking.use_gpu` | `true` | `false` tracks on the CPU even when a GPU is there. |
| `tracking.max_gpu_jobs` | `12` | The most jobs at once on one GPU ([[Configuration and the Webapp]] → *Per-stage GPU ceilings*). |

`max_distance` is not scaled by the pixel size ([[Configuration and the Webapp]] → *Settings that are in
pixels*). `max_distance` and `max_angle` are whole numbers: a fraction is cut down (50.7 → 50) with a
warning. Changing `max_distance`, `max_angle`,
`division_area_band` or a momentum setting tracks every channel again.

**How `strack` links cells.** Masks that overlap in consecutive frames are linked first. Cells left over are
then linked by distance.

**How a division is called.** A mother gets a second daughter when both conditions hold:

- **Angle.** The line from the first daughter to the second lies within `max_angle` of the mother's long
  axis, on either side.
- **Area.** The two daughters' areas sum to within `division_area_band` of the mother's. In a packed column
  the cell along the axis is usually a neighbour, and the angle alone would call a false division.

**Momentum.** For a mother that moved at least 1 px since the previous frame:

| A daughter ahead of the mother | Effect, at most | At the default 0.5 |
|---|---|---|
| Alignment above 0.6 | The distance is shortened by `momentum_weight` ÷ 10. | 5% |
| Alignment above 0.4 | The coverage is raised by 1.2 × `momentum_weight` ÷ 10. | 6% |

How fast the mother moved does not change the strength.

#### PackTrack: linking by image motion

With `tracking.method: packtrack`, FriendChip reads from the Phase images how the whole pack moved, and links each
cell to where the motion took it. Where cells near the opening move by a large part of their length
per frame, `strack` tends to link a cell to the neighbour that took its place.

1. The motion between two frames is measured with OpenCV's DIS optical flow. A cell's predicted step is the
   median motion under its mask.
2. Each possible link is scored on overlap after that step, distance from the predicted place, growth in
   area, length and orientation.
3. A division is scored as one event with two daughters: their joint area, how well they line up with the
   mother, and how evenly they share her area.
4. One solution is found for the whole frame, so a cell is not taken early by a neighbour.

What to know before using it:

- **It needs the Phase TIFFs** of every tracked frame. A position without them is refused by name.
- **It runs on the CPU**, one chamber per core. A chamber's channels are tracked one after the other, because
  they share the motion.
- **It replaces the tracks.** Both methods write the same folder. Copy `Tracking/` first if you want to
  compare them, and run every later stage again.
- **Divisions are checked differently.** `lineage` carries the steps to its table as `pack_step_x` and
  `pack_step_y`, and the division check then also looks for the daughters where the mother went
  ([[Analysis Single-Cell Physiology]], 2a). This linker already asks for almost the same thing, so passing
  that check says less than it does for `strack`. Do not compare the two methods by their share of valid
  divisions.
- It was tuned on one experiment and compared with `strack` on two whole ones, on two microscopes. Where a
  packed chamber rearranges within one frame interval, neither method follows every cell.

**GPU and CPU.** With `strack`, the two can differ in a rare link: one in 5.9 million in a full comparison, from a cell
whose orientation is an exact tie. Compare a re-run only with a run on the same device. The CPU was
about 5 times slower, and runs at most 4 position and channel pairs at once. It is used with
`use_gpu: false`, when no GPU is usable, or when `compute.backend` is `thread` or `serial`. The log
says `compute=CPU (tracking.use_gpu=false)` for the first.

If the GPU fails on a frame, that frame and the rest of that worker's jobs run on the CPU, and the log
says so. The stage report still names the GPU (`compute_device`). Re-run with `--force` when every table
must come from one device.

#### Splits

With splits declared (`splits.split_ranges`; [[Configuration and the Webapp]] → *Timelapse splits*), each
channel is tracked **once**, from the first split's start to the last split's end. This is the
**whole-movie layout**. `growth_analysis` later cuts each split out of it ([[Analysis Stage Commands]] →
*Splits on a whole-movie tree*).

- Frames between two splits are tracked, which links cells across a medium switch. They belong to no
  split, and no split's analysis reads them.
- **Frames before the first split or after the last are not tracked.** They have no tracks, lineage or
  growth rates. Tracking also keeps to each position's exported frame range.
- The manifest holds `layout: whole_movie` and the `span` tracked. Moving a split inside the span tracks
  nothing again. Changing the span tracks the movie again.
- Tracking always covers every split. To analyse only some, set `growth_analysis.selected_splits`.

**How a split's name is written on disk:**

| Where | Rule | `starvedDrug` | `starved Drug` | `+CA` |
|---|---|---|---|---|
| Tracking and lineage folders | As you typed it. Letters, digits, `.`, `_`, `+` and `-` are kept; any other run of characters becomes `_`. | `starvedDrug/` | `starved_Drug/` | `+CA/` |
| Analysis folders and file names | Lower case. Only ASCII letters, digits, `+` and `-` are kept; any other run becomes one `-`, dropped at either end. | `starveddrug/` | `starved-drug/` | `+ca/` |

- **A leading `+` or `-` is kept:** `+CA`, `-CA` and `CA` are three different splits. In a shell, put
  `--` before a directory that starts with `-` (`ls -- -ca`).
- **Two names may not share a folder.** `treatment A` and `treatment_A`, `starved_drug` and
  `starved-drug`, or `starvedDrug` and `starveddrug` are refused.
- **Refused names:** one with no ASCII letter or digit, and one whose folder would be `lineage`,
  `tracking_output`, `tracking_output_backup`, `masks`, `meta` or `Verifications`, in any letter case.

The webapp's Splits save and every stage that reads `splits.split_ranges` refuse such a name.

Tracking from an older version can be in one folder per split, or in a `CA/` folder for a split named
`+CA`. *Edge cases* below says what to do.

#### What is skipped, refused or deleted

| Case | What happens |
|---|---|
| A channel was never acquired at a position. | Skipped and named (`not_acquired`). |
| The sheet declares that a channel holds no strain at a position. | Skipped and named (`declared_absent`). |
| The sheet declares several strains at a position and a channel's images are missing. | **The whole stage stops** with rc=1 before tracking anything, and names each pair. |
| `method` is `packtrack` and a position has no Phase TIFFs, or its crop cannot be applied. | That position fails by name with rc=1; the others are tracked. |
| `max_distance` or `max_angle` is negative, text, `null` or `true`. | Refused before any job starts, naming the key and the value. |
| `division_area_band` is not two numbers with 0 < low < high. | Refused the same way. |
| An earlier, longer run left tables past the last frame. | The run deletes them. |

**Resuming.** A channel is tracked again when its masks, the method or the method's settings change, and
under `packtrack` also when the Phase images do. The device is not
part of that check. `outputs_changed` in the stage report says whether any table was rewritten.

### `lineage`

```bash
pixi run -e tracking friendchip lineage --config <exp>/friendchip_config.json
```

Builds each cell's family tree from the tracking tables, and measures every cell's size, shape and
intensity.

**When to use:** after `tracking`. Every growth, single-cell, interaction and selection analysis reads the
lineage tables, and none runs without them.

**Outputs**, in `Tracking/PosNN/<Channel>/lineage/`:

| File | What it holds |
|---|---|
| `track_output_strack.csv` | One row per cell per frame (columns below). |
| `track_output_strack_updated.csv` | The same table plus the growth fit's columns. `growth_analysis` writes it here later. |
| `tracking_strack.h5` | `images` (the cropped, stabilised raw frames divided by the job's brightest pixel), `labels` (the masks relabelled to `trackID`) and `frames` (each slice's absolute frame number). `images` is stored uncompressed, which makes the stack quick to write and read and larger on disk; `labels` is compressed, one frame per chunk. |
| `segmentations_strack.h5` | `segmentations`, the original masks. The division check of `single_cell_analysis` reads them. |
| `lineage_manifest.json` | The first frame, and the numbers of frames, rows and tracks. |
| `_job.json` | The resume record. |
| `splits/<split>/` | With splits declared: each split's two tables, cut out of the movie's by `growth_analysis` ([[Analysis Stage Commands]] → *Splits on a whole-movie tree*). |

`frames` and `lineage_manifest.json` are missing when the masks' frame numbers cannot all be read from
their file names. The log says so.

#### Columns

| Column | Meaning |
|---|---|
| `globalID` | Row number, from 1. |
| `frame` | The absolute frame number from the mask's file name. When the numbers cannot all be read, the position in the stack from 0. |
| `labelID` | The cell's label in that frame's segmentation mask. |
| `trackID`, `lineageID` | The cell's track, and its family tree (the `trackID` of the tree's first track). A track ends where the cell divides or is lost. |
| `split` | **The division flag:** 1 on the frame where the cell divides, else 0. It is not the name of a split. |
| `trackID_d1`, `trackID_d2`, `trackID_mother` | The daughters' tracks, on every row of a track that ends in a division, and the track it came from. Empty when none. |
| `first_frame`, `last_frame` | The track's first and last frame. |
| `area`, `edges_min_row`, `edges_min_col`, `edges_max_row`, `edges_max_col`, `y`, `x`, `minor_axis_length`, `major_axis_length` | Size, bounding box, centroid and axes, in pixels of the cropped frame. |
| `perimeter`, `solidity` | The outline's length in pixels, and the area over the area of the convex hull. Circularity is 4π · area / perimeter² ([[Analysis Single-Cell Physiology]], view 1d). |
| `intensity_mean`, `intensity_min`, `intensity_max` | Intensity on the channel's own frames, divided by the job's brightest pixel: 0–1 (below). |
| `pack_step_x`, `pack_step_y` | Only when tracking used `packtrack`: the step, in pixels, the images predicted for the cell this row continues. Empty on a track that starts here. |
| `assignment_confidence` | How strongly the cell shows the colour it was called (below). Only on the green and the red channel of the derivation. |

With `acquisition.fluorescence_is_expression` on, the reporter columns follow, in raw counts (*The reporter
columns* above). The table's layout is taken from MIDAP (MIT; its notice is in
[THIRD_PARTY_NOTICES](https://github.com/cxen/FriendChip/blob/main/THIRD_PARTY_NOTICES)), but `x` and
`y` are swapped and frames are numbered differently. MIDAP's own tools misread it.

**Intensities cannot be compared between jobs.** Each is divided by the brightest pixel of its own job: one
position and channel over the whole movie. On a raw export one job's frames are on one scale. On an export
with `acquisition.contrast_adjustment` on, each frame was stretched on its own, and even frames of one job
cannot be compared. A Phase channel's intensity is brightness, not a measurement.

**Joining two splits' tables.** The same `trackID` (and `source_trackID` in the fitted table) appears in
every split's cut. Add a column with the split's name and group by it too. Otherwise one track runs across
a medium switch.

**`assignment_confidence`** is the calibrated share of the called colour from `identity_confidence.json`
([[Segmentation and Identity]] → *What `identity_confidence.json` holds*). It is **not a probability** that
the call is right. Light from surrounding cells of the other strain lowers it. In one comparison, the
median fell from 0.99 to 0.49 (GFP) and from 0.95 to 0.55 (mCherry) between isolated and fully surrounded
cells, where the image showed single-colour cells. A flat cut at 0.9 therefore removes most cells at the
strain boundary. No FriendChip stage filters on it.

NaN means unmeasured, and `identity_confidence.json` gives the reason: the `mask_only` rule, a frame
without fluorescence or without a reference, or a red channel that is not derived.

#### Settings

| Key | Default | What it does |
|---|---|---|
| `lineage.channels` | `[]` | The channels to build, as for `tracking.channels`. Empty means the strain channels. |
| `lineage.skip_cell_props` | `false` | `true` leaves out the size, shape and intensity columns, the slowest part of the stage. Use it only to inspect tracks. |

**A table built with `skip_cell_props` on** is refused by every stage that reads a cell's area or position:
rc=1 before it writes, naming the table and the key. These stages are `proximity`, `growth_analysis`,
`data_quality`, `growth_time_analysis`, `growth_radius_analysis`, `growth_depth_analysis`,
`single_cell_analysis`, `interaction_model`, `lineage_selection`, `growth_movies`, `growth_radius_movies`
and `single-track-movie`. The Tracking Viewer still shows the tracks. Turn the setting off and run
`lineage` again to rebuild the tables.

#### What fails, is refused or is named

| Case | What happens | Cure |
|---|---|---|
| The crop was redrawn at another size after segmentation. | The position fails and both sizes are named ("the crop was redrawn after segmentation"). | Segment and track it again, or restore the crop. |
| The position's own crop, stabilisation rectangle or turn is refused. | The position fails, **and the `lineage/` folder that lineage built for it is deleted** (below). | Redraw the rectangles and run again. |
| A tracked mask is missing or unreadable. | The job fails and names the frame. | Segment and track again. |
| A raw TIFF is missing. | The frame is kept blank, its cells get NaN intensities, and the frame is named (`raw_invalid_frames`). | Export the frame again. |
| The whole-movie tracking covers another span than the splits now declare. | Not built, and named with "re-run tracking". | Run `tracking` again. |
| `tracking_manifest.json` is missing, and the tracked frames do not start at the first mask. | Fails with "re-run tracking". Pairing the tables with the first masks would give wrong growth rates. | Run `tracking` again. |
| A requested position or channel has no tracking output. | The stage ends with rc=0 and names it (`… requested position/channel(s) produced no job: Pos02: no tracking output.`), also in `details.requested_without_job`. `friendchip status` reads the run as partial. | Track it, then run again. |
| A split folder whose split is no longer declared, or an unsplit `tracking_output/` from before the splits were declared. | Named in `details.stale_split_folders` and not built. | Delete it, or run `tracking` again. |

A channel the sheet declares absent, or one never acquired at a position, is not counted as missing.

**What the deletion removes.** When the position's own rectangles or turn are refused, the folder's tables,
stacks, rates table, proximity table and split cuts all go, and the message names them. A folder without
lineage's own record (`_job.json`) is kept. The tracking tables, masks and TIFFs are untouched. The folder stays
when the refusal is for another chamber's crop or for the frame's size.

#### Resuming

A channel already built is skipped. It is built again when its tracking tables, masks or raw frames, the
`lineage` settings, or the crop or stabilisation rectangle change. To rebuild everything, run
`friendchip lineage --force`. Deleting a `lineage/` folder also deletes
`track_output_strack_updated.csv` and `proximity_strack.csv`, and `growth_analysis` and `proximity` must
then run again.

With splits declared, run `growth_analysis` again after lineage rebuilds a channel. No stage reads a split's
tables cut from an earlier build.

A stack whose `images` are compressed holds the same values and counts as built: lineage does not build the
channel again for it.

The start line says `Cell properties mode: GPU` or `CPU`. The two write some values with different digits.
Compare a re-run byte for byte only with a run on the same device.

#### Opening the label stacks in Fiji

`labels` and `segmentations` are int32, which Fiji's bundled HDF5 plugin (HDF5_Vibez) does not open. Use
the Paul Scherrer Institute's ImageJ HDF5 plugin:

1. Download `HDF5_Viewer-0.13.0.jar` from its
   [0.13.0 release](https://github.com/paulscherrerinstitute/ch.psi.imagej.hdf5/releases/tag/0.13.0).
2. Quit Fiji and remove the bundled reader: `Fiji.app/plugins/HDF5_Vibez*.jar` and
   `Fiji.app/jars/jhdf5-*.jar`. On macOS, right-click `Fiji.app` → *Show Package Contents*.
3. Copy the downloaded jar into `Fiji.app/plugins/` and restart Fiji. If a Fiji update puts HDF5_Vibez
   back, remove it again.
4. **File › Import › HDF5…**, pick `labels` (or `segmentations`), and leave the virtual-stack option
   **off**. MorphoLibJ cannot read a virtual stack, and stops with
   `java.lang.IndexOutOfBoundsException` at `ij.ImageStack.getVoxel`. For a stack already open as
   virtual (its title shows *(V)*), use **Image › Duplicate…** with *Duplicate stack* ticked.

A slice is a position in the stack, not a frame number: the `frames` dataset gives the frame numbers.

**Colouring each cell by its id.** In `labels` a pixel holds its cell's `trackID`, and each cell keeps one
colour from birth to division. In `segmentations` the labels start afresh on every frame, and a colour does
not follow a cell.

- **With [MorphoLibJ](https://github.com/ijpb/MorphoLibJ)** (recommended). Install it once: **Help ›
  Update…**, *Manage update sites*, activate *IJPB-plugins*, close the dialog, *Apply changes*, and restart
  Fiji. Then use **Plugins › MorphoLibJ › Label Images › Labels to RGB** with LUT *Glasbey*, background
  *Black* and *Shuffle* ticked. **Set Label Map** takes the same options and keeps the label values.
  Without *Shuffle*, sister cells get similar colours.
- **With Fiji alone**, for a small crop. Use **Image › Lookup Tables › glasbey_on_dark**, then **Image ›
  Adjust › Brightness/Contrast › Set** with minimum 0, maximum 255 and *Propagate to all other slices*
  ticked (never *Auto*). Every id above 255 shows the last colour. **Image › Type › RGB Color** fixes the
  colours for a saved copy.

Never convert the label stack itself to 8- or 16-bit: the conversion rescales the ids.

### `optical_flow` *(disabled by default)*

```bash
pixi run -e bioio friendchip optical_flow --config <exp>/friendchip_config.json
```

Computes dense Farneback optical-flow fields between consecutive frames, over the whole frame. The masks
set the low-speed cut and the biomass that the figures average over. They do not clip the stored field.
The output is HDF5, with a `_job.json` resume record beside it. Set `optical_flow.enabled = true` to use
it. See [[Analysis Optical Flow]].

**When to use:** to measure local biomass motion and growth without tracking. Most users do not need it.

### `growth_of` *(disabled by default)*

```bash
pixi run -e bioio friendchip growth_of --config <exp>/friendchip_config.json
```

Computes biomass-flux growth rates from the fields of `optical_flow` (single or multi ROI). See
[[Analysis Optical Flow]].

**When to use:** only after `optical_flow`, to turn its fields into growth rates.

## Edge cases

Outputs an older FriendChip version wrote, and what to do with them:

| What you have | What happens | What to do |
|---|---|---|
| A `Tiff/` tree without `_bio2tiff_export.json`, or a channel folder it does not name | Read as stretched. With `acquisition.contrast_adjustment` off, the next export deletes those TIFFs and writes them again. | Nothing, or export again. |
| Channel folders named automatically (`GFP`, `mCherry`) | The channel keeps that name, and the start line asks you to declare it. | Declare it in `acquisition.channel_names`. `friendchip migrate` does so only when the config still holds the old pixel-size-per-channel map. |
| Denoised frames, or their record, without the rectangles they were cut under | Read and verified as before, without the rectangle check. | Run `denoising` again if you have redrawn a rectangle. |
| An NL-means set written with `"fast_mode": "false"` in quotes | Fast mode was **on**, but the folder says `fast_mode_false`. The next real `nl_means` run deletes the files that record lists (below). | Nothing. |
| `gfp_assignment_confidence.json` | Read by no stage. The next derivation deletes it. | Nothing. |
| `assignment_confidence` beside a column `assignment_confidence_calibrated` | On GFP the first column is the raw share, 1.0 when unscored. The second is today's value. | Run `lineage` again. |
| A lineage table with empty `assignment_confidence` and no `identity_confidence.json` | Unmeasured. | Run `segmentation`, then `tracking` and `lineage`. |
| `ratio_threshold`, `overlap_threshold`, `intensity_verify`, `ratio_verify` or `mcherry_percentile_threshold` under `gfp_derivation` | Never read. | `friendchip migrate` removes them. |
| A derived channel whose record has no `input_schema`, or an uncleaned `mCherry/` folder with `derive_mcherry_from_phase` off | Derived, or segmented, again once. | Nothing. |
| A derived channel with no `_derived_job.json` | `verify` checks only that masks are there. | Run `segmentation` again for the full check. |
| An `accessory_masks` directory with no record, or a record without `inputs_scope` | Checked by presence, or against the masks alone. | Run `accessory_masks` again for the full check. |
| Tracking made under another division rule | Tracked again once. | Nothing. |
| `tracking.selected_splits`, `save_high_momentum_visuals`, `high_momentum_threshold` or `high_momentum_max_cells` | Not read. A run that finds `selected_splits` says so. | `friendchip migrate` removes all four. |
| A lineage table without `perimeter` and `solidity` | Measured again at the next `lineage` run. | Run `lineage`. |
| A reporter experiment's lineage table without the local or band background | Every reporter analysis refuses it (rc=1). | Run `lineage` again. |

**Tracking with one folder per split** (the per-split layout,
`Tracking/PosNN/<Channel>/<split>/tracking_output/`). Every later stage still reads it, with the lineage in
`Tracking/PosNN/<Channel>/<split>/lineage/`. `friendchip status`, `verify` and `plan` say
`tracked per split (the older layout): re-track to get the whole-movie layout`. To move to the new layout:

1. Run `tracking`, then `lineage`. Lineage names the old split folders as superseded
   (`details.superseded_split_folders`) and does not build them.
2. Run `friendchip cleanup --config <config> --apply` to remove them
   ([[CLI Common Flags]] → *`friendchip cleanup`*).

In that layout an intensity is divided by the brightest pixel of one position, channel **and split**.

**A `+` split tracked without its sign** (`CA/` for `+CA`). Lineage and the analyses name the folder as
stale and do not read it, and that split has no results. `friendchip status` lists each rename
(`Pos01/Phase: 'CA' -> '+CA'`). Rename the folder in each channel folder (`mv CA +CA`), or track again for
the whole-movie layout. Then run the analyses again: their old `ca/` outputs belong to no split. When
another declared split is really named `CA`, that split owns the folder. A `CA/` folder whose
`tracking_manifest.json` records `+CA` is not built for either.

**Cleaning up a quoted `fast_mode`.** A real `nl_means` run looks in the `..._fast_mode_false/` folder
before it writes. For each channel whose `_job.json` shows the quoted string, it deletes the TIFFs that
record lists, the record, and the folders left empty. A channel written with a genuine `false` stays. A
channel without a record, and a file the record does not list, are kept and named. A deletion that fails
stops the run (rc=1). The run reports all this as `details.mislabelled_folder` (`folder`, `switch`,
`removed`, `undetermined`, `files_left`, `folder_removed`, `error`). A `--test` run leaves the folder as it is.
