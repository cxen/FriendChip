# Pipeline Stage Commands

These are the **image-processing** stages — the core pipeline that turns raw timelapses into tracked
lineages, plus the optional optical-flow stages. They all share the same flags
([[CLI Common Flags]]): `--config`, `--source-dir`, `--test`, `--positions`, `--dry-run`,
`--print-plan`, `--interactive`, `--force` and `--progress {auto,on,off}`. `bio2tiff` refuses
`--positions` (exit code 1, nothing exported):
it exports the positions of the Mark-and-Find groups selected on the webapp's Bio2TIFF tab
(`positions.mark_and_find_groups_selection`).

The analysis stages (growth_*, single_cell, etc.) are on [[Analysis Stage Commands]].

> **Run each in its environment.** The env column below is mandatory — segmentation and
> accessory_masks only work in `omnipose`, tracking/lineage only in `tracking`, the rest in `bioio`.

| Stage | Env | Reads | Writes |
|---|---|---|---|
| `bio2tiff` | `bioio` | raw `.lif`/`.nd2` | `Tiff/PosNN/<Channel>/` |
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
- **To re-run one stage**: after changing its settings, or for the positions where it failed
  (`--positions`, on the stages that write a folder per position).
- **To know what a stage reads and writes, and which environment it runs in**: the table above.

The analysis stages that read the lineage tables are on [[Analysis Stage Commands]];
[[Guide Process a New Experiment]] walks the whole sequence, settings included, and
[[Guide Start from TIFF Files]] the one that starts without a raw file.

Every stage that reads `Tiff/` takes one image per file, the frame number being the last number in
its name. A position where two files of a channel give the same frame number, or a file holds several
images, is refused by name, and the others run.

## Do this

1. Export the TIFFs with `bio2tiff`, then draw each position's crop and stabilisation rectangles
   on the webapp's Crop/Stab page; the stages after it apply them as they read:

```bash
pixi run -e bioio friendchip bio2tiff  --config <exp>/friendchip_config.json
pixi run -e bioio friendchip configure --config <exp>/friendchip_config.json
```

2. Run the rest in the order of the table, each in its environment. Preview each one with
   `--test` first (it writes under `Verifications/` only), then run it in full:

```bash
pixi run -e omnipose  friendchip segmentation --config <exp>/friendchip_config.json --test
pixi run -e omnipose  friendchip segmentation --config <exp>/friendchip_config.json
pixi run -e tracking  friendchip tracking     --config <exp>/friendchip_config.json
pixi run -e tracking  friendchip lineage      --config <exp>/friendchip_config.json
```

3. `denoising` is optional: run it before `segmentation` only when `segmentation.use_denoised` is
   on. `optical_flow` and `growth_of` are an optional, flow-based growth measurement, off until
   `optical_flow.enabled` is set; `accessory_masks` matters only before `optical_flow` in its
   `unpaired` mode (their sections, under *Reference*).
4. After each stage, check it finished: `friendchip status` ([[Command status]]).

## Next step

- Lineage tables built: run the analyses, [[Analysis Stage Commands]] (or all at once,
  [[Command reanalyse]]).
- Each stage finished: [[Command status]]. What a re-run would redo: [[Command validate plan verify]].
- The flags every stage takes: [[CLI Common Flags]].

## Reference

### `bio2tiff`

```bash
pixi run -e bioio friendchip bio2tiff --config <exp>/friendchip_config.json
```

Exports the raw Leica `.lif` / Nikon `.nd2` timelapse to a standard TIFF tree
(`Tiff/PosNN/<Channel>/filename.tif`). Position group names come from real file metadata (Leica
Mark-and-Find names, ND2 scene headers).

**Outputs.** One TIFF per frame,
`Tiff/PosNN/<Channel>/<source stem>_<PosNN>_<start>-<end>_<Channel>_<frame>.tif`, where
`<start>-<end>` is the configured frame range of the position's group and `<frame>` has at least
three digits (`sample_Pos01_1-400_Phase_001.tif`). Two records sit at the `Tiff/` root:
`_bio2tiff_export.json` (what was exported, with which settings) and `_frame_times.json` (each
frame's acquisition time); [[Command validate plan verify]] → *verify bio2tiff* describes both. A
re-export with a **different frame range deletes** that position and channel's TIFFs of the old
range. `--test` exports the first frame of one position into `Tiff/Verifications/`.

**Export settings.** Two keys decide the pixel values, for every channel. Both are recorded with the
export, so changing either re-exports every frame of the channels it affects at the next run.

- `acquisition.digitizer_bits` (default `"16"`; `8`, `12` or `16`, anything else fails the
  stage before it writes): 8- and 12-bit data are multiplied up to the 16-bit range (×257 and
  ×16.004, saturating at 65535); 16-bit data are written as read. The webapp offers all three.
- `acquisition.contrast_adjustment` (default `false`; a config holding `true` keeps it, but
  `configure --template` does not copy it into a new config) stretches **each frame on its
  own**: a fluorescence frame from its 0.1th to its 99.9th percentile onto the full 16-bit range;
  a Phase frame the same way on the percentiles of its centre third, then gamma 0.6. A stretched
  fluorescence frame no longer holds the camera's intensities, and two frames' values cannot be
  compared. `acquisition.fluorescence_is_expression` turns it off (below).
- With `contrast_adjustment` off the TIFFs hold the camera's counts, and segmentation (Omnipose's
  input and the identity rule's fluorescence), stabilisation, denoising, optical flow and the
  Crop/Stab page's click and seeding apply the same stretch to each whole frame as they read it,
  as do movies from the TIFFs, their preview and the data-quality montage. They see exactly what
  a stretched export holds, so an experiment segments and looks the same either way.
  Which kind a channel's TIFFs are is read from the export record (`Tiff/_bio2tiff_export.json`),
  never from the setting; a tree without a record is read as stretched, and a channel whose record
  holds both kinds stops the stage with its name (re-export it). Nothing is stretched on read under
  `fluorescence_is_expression`. `lineage` reads the TIFFs as they are (its `intensity_mean`, and
  the stack `single-track-movie` draws). With the setting off, TIFFs the record does not stamp (exported before it existed) are
  exported again rather than reused, since they are read as stretched.

**What it refuses, clamps and assumes.**

- Every `.lif`/`.nd2` at the top level of the source directory is exported, each with the same
  Mark-and-Find selection; the scan builds that selection from the first file it can read. A
  selected position a file does not have is skipped for that file.
- Two source files with one stem (`sample.lif` and `sample.nd2`) would write the same TIFF names,
  so the stage refuses before writing anything and names them (`source_conflicts`).
- A frame range that ends past a file's last frame is cut there (the file names keep the
  configured end, so a re-run still finds them); one that starts past it fails that position.
- With `channels.selected` empty, every channel that has a name is exported, a channel the sample
  sheet declares absent included.
- A successful full run sets `positions.selected` to every position of the exported groups,
  replacing a narrower selection made in Pipeline Settings or by hand: narrow it again after a
  re-export. A `--test` run, or one that fails, leaves it as it was.

**Channel names are yours, never the microscope's.** Microscopes are set up with
eukaryotic fluorophore names, and the protein in the bacterium is often a different one with similar
ex/em, so a filter label (FITC, TRITC, 488, Texas Red, a channel index) is never turned into a
fluorophore name. Each raw channel is named, in order, by:

1. your declaration, `acquisition.channel_names` (`[{"raw": "<file's name>", "name": "<fluorophore>"}]`,
   or the *Stored as* column of the Bio2TIFF step's *Channels* table);
2. Phase, for brightfield/phase contrast;
3. the sample sheet: the raw channel's colour (green for FITC/488, red for TRITC/Texas Red/561, …)
   matched to the **one** fluorophore of that colour the strain names spell — a strain named `StrainB-mTomato` names a
   TRITC channel `mTomato`. The colours are coarse on purpose (yellow counts as green, orange as red);
4. for an experiment exported by an older FriendChip version, the folder it already wrote: a raw
   channel whose old automatic name (`GFP`, `mCherry`) is an existing channel folder keeps that
   name, and the start line asks you to declare it.

The mapping used is printed at the start (`TRITC → mTomato (red, from the sample sheet)`). A channel
none of these names (the sheet names no fluorophore of its colour, or two) is not exported; if a
selected channel needs it, the export stops before writing anything and says which raw channel to
name. Two raw channels cannot take one name: the second is left unnamed, with that reason. A
channel the sample sheet declares holds no strain needs no name. `friendchip migrate` writes an
older experiment's mapping into `acquisition.channel_names` only when its config still holds the
per-channel pixel-size map of older versions, the one place the raw names were kept; otherwise
declare them yourself.

**Naming a channel after the scan selects it.** The scan (`friendchip configure`, or
the webapp's Scan) selects only the channels it can name, and records the raw channels it could not
in `bio2tiff.unnamed_raw_channels`. Declare one of those in `acquisition.channel_names` afterwards and
its name is added to `channels.selected` — at the next stage run (in memory, said in a warning),
and in the file at the next `friendchip migrate` or webapp start. The same holds when a later
**sample-sheet** edit makes one nameable (the sheet now names the one fluorophore of its family):
Bio2TIFF selects and exports it, says `channels.selected: added …`, and a full run writes the
selection back. A `--test` run exports it too but leaves the config as it was, and says so instead
(`… is exported in this test run …; a full run adds it to channels.selected`).
A channel the scan *did* name and you
then deselected is never re-selected. Bio2TIFF also says, per file, any channel it can name but will
not export because it is not selected (`channel FITC is named Green but Green is not in
channels.selected, so it is NOT exported`). Without that word such a channel would be left out
silently, and every two-channel stage after it would skip.
Reads frames lazily and sizes reader concurrency to the storage type (few readers on a network share,
more on local SSD) — so it is fast and won't run a shared box out of RAM. A position that fails is
named in the result and the other positions still export; re-running exports only what is missing.

**A fluorescence frame the microscope did not acquire is not exported.** Every fluorescence
plane read is checked before it is written (Phase is exempt): a plane with one value everywhere
(all zero included) is *blank*, and one byte-identical to the previous frame of the same channel is
*repeated*. A camera frame is never either.

- **A repeated plane is a slot the microscope skipped, and is left out.** A Nikon (NIS) timelapse
  that takes fluorescence only every Nth loop stores every channel at every loop and, on the loops
  it skips, saves the last fluorescence image again, with the same timestamp as that loop's Phase
  image (seen on a real file; nothing in the file's metadata records the cadence). So the export
  writes Phase at every frame and the fluorescence channel only at the frames it really acquired:
  `Tiff/Pos01/Phase/` holds frames 1-7, `Tiff/Pos01/GFP/` frames 1, 3, 5, 7. Frame numbers are never
  renumbered. The log and the stage report (`not_acquired_planes`) say it per position and channel
  (`…:Pos01/GFP: acquired every 2nd frame (4 of 7 frames); frames 2, 4, 6 hold no image of
  their own …`), or that the repeats are irregular. The skipped frames are recorded in
  `Tiff/_bio2tiff_export.json` (`not_acquired` on the channel's entry), so a re-run neither reads
  them again nor counts them as missing, and `friendchip verify bio2tiff` expects only the acquired
  frames. A range that starts on a skipped loop is caught too: the frame before the range is read
  as its neighbour. Frame times stay one list per position: every channel of a loop carries that
  loop's time.
  **What the later stages do with it:** in a two-colour co-culture, `segmentation` calls each cell
  on the frames with colour and carries its strain along Phase onto the others, so both strain
  channels have a mask on every Phase frame and tracking and growth run on the Phase clock
  ([[Segmentation and Identity]] → *Carried identity*). Paired `optical_flow` compares a channel's
  acquired frames; `lineage` leaves the intensity columns empty on the skipped loops and says so.
  A `movies` composite draws only the frames every enabled channel has, and says how many it
  dropped. The webapp counts the skipped frames as exported.
- **A blank plane stops its position.** Nothing of the position is exported (any TIFFs it already
  had are removed, Phase included), the stage fails naming the channel, the frames and why
  (`sample.lif:Pos03: refused, nothing exported for this position: mCherry frame 4 blank …`), and
  the other positions export as usual. The refusal is kept in `Tiff/_bio2tiff_export.json` under
  `refused_positions`, so `friendchip verify bio2tiff` names the position and why until it exports
  cleanly. If only the last frames are blank, an acquisition stopped before its last loop left the
  slot unfilled; the message gives the frame to end the range at.

Frames reused from an earlier export are not re-read, so a tree exported before this check is
checked only for the frames a run reads again (`--force` reads them all, and removes a TIFF an older
export wrote for a skipped loop).

**When to use:** the very first stage of every experiment. Re-run if you change the exported
position set or frame range. Can also be run from the webapp's Bio2TIFF tab.

#### When fluorescence measures expression

By default a fluorescence channel labels a strain, and each cell is assigned to one channel. That
is wrong for one strain whose every cell carries the reporters (say a promoter fused to GFP and
another to mCherry): it makes two false strains, and a cell that switches promoter leaves its track.
Tick **Fluorescence is expression** beside *Contrast adjustment*
(`acquisition.fluorescence_is_expression`). Keep every channel selected; then:

- `bio2tiff` writes every channel, Phase included, without the contrast stretch, whatever
  `contrast_adjustment` says, because that setting stretches each frame on its own percentiles and
  erases the level you want to measure. The digitizer scaling still applies, so the TIFFs hold the
  camera's counts only at `digitizer_bits` 16 (8- and 12-bit counts are multiplied up, above).
  This is the only change the option makes to pixels on disk; movies scale their own frames.
- `segmentation`, `tracking` and `lineage` work on Phase only, whatever the `segmentation.derive_*`
  keys and `<stage>.channels` say, and every growth analysis reads Phase, like a label-free
  experiment. Proximity, interface scopes and the interaction model have no partner to read.
- `lineage` adds five columns per reporter to `track_output_strack.csv`, carried into
  `track_output_strack_updated.csv`: `intensity_mean_<channel>` (the cell's mean raw counts) and four
  backgrounds, nothing subtracted. A frame the microscope left all-zero reads NaN,
  never 0. There is no bleed-through correction.
  - `background_gap_<channel>`: the median over in-crop pixels no segmented cell covers. Neighbours'
    light lands in those gaps, so it rises with the signal and can hide a real difference between
    conditions.
  - `background_outside_<channel>`: the median of the uncropped frame beyond the crop rect plus 40 px
    (NaN with no crop rect). It misses anything filling the chamber, so a cell dimmer than its
    surroundings can still read as positive.
  - `background_local_<channel>`: per cell, the mean of the cell-free pixels in a square of side
    `REPORTER_LOCAL_BOX_UM` around each of the cell's pixels (the frame's edge adds nothing). The other
    two are one number per frame, so a field that brightens along the chamber (uneven illumination, a
    glow from outside the field) reads as expression that rises with depth; this one follows the
    field. Only cell-free pixels inside the chamber's footprint count: a pixel some cell covered in at
    least `REPORTER_LOCAL_FOOTPRINT_SHARE` of the frames since a cell first covered it, so a box at the
    opening does not take in the medium channel and one at a wall does not take in the PDMS. Part of
    a steep gradient near the opening still stays. Like the gap background it collects the
    neighbours' light, and more locally: a bright cell's spill raises the background of the cells
    around it. That cleans a dim cell's reading beside a bright one, but a bright cell among bright
    cells reads low, so a share of bright cells counted on this background is too small where they
    cluster. Read such a share against the gap background too. A cell whose box holds fewer than
    `REPORTER_LOCAL_MIN_FREE_PIXELS` cell-free pixels on average (a packed neighbourhood) reads NaN.
    A crop that holds two chambers still mixes them where a box crosses the wall between them.
  - `background_band_<channel>`: per cell, the median of the cell-free pixels inside the chamber's
    footprint (as for the local background) in a band `REPORTER_BAND_UM` high, centred on the
    cell's centroid row, across the whole chamber. The chamber's depth runs along the rows, so like
    the local background it follows a field that varies along the chamber; unlike it, it is taken
    over the whole width of the chamber and is a median, so one bright cluster's spill is a small
    share of it and a bright cell among bright cells is not read low. The other side of that: a dim
    cell beside a bright one keeps its neighbour's spill in its own reading (the band does not
    take it out, the local background does), so a dim neighbour of a bright cell reads above its
    true level. It does not follow a field that varies ACROSS the chamber at one depth. A band with too few cell-free pixels (as for the gap
    background) reads NaN.

  Read the four together, and keep a condition where the reporter should be off as your control.

  A lineage table measured before the local or the band background is measured again on the next
  `lineage` run (its record names the backgrounds, the box and the band), and until then every
  reporter analysis refuses it.
- `lineage` refuses to run on TIFFs exported with contrast scaling, naming the channel, so changing
  the option means re-running from `bio2tiff`.

| Constant | Value |
|---|---|
| `friendchip.runners.lineage.REPORTER_LOCAL_BOX_UM` | 6.6 (µm, the side of the local background's square; an odd pixel count at the experiment's pixel size) |
| `friendchip.runners.lineage.REPORTER_LOCAL_FOOTPRINT_SHARE` | 0.5 (share of the frames since a cell first covered a pixel that makes it part of the chamber) |
| `friendchip.runners.lineage.REPORTER_LOCAL_MIN_FREE_PIXELS` | 10 (cell-free pixels a cell's box must hold on average, or it reads NaN) |
| `friendchip.runners.lineage.REPORTER_BAND_UM` | 4.0 (µm, the height of the band background's band of chamber depth; an odd pixel count at the experiment's pixel size) |

`single_cell_analysis` and `lineage_selection` read the reporters, not `intensity_mean` (which is
Phase brightness here), whatever `single_cell_analysis.intensity_analysis` and
`lineage_selection.intensity_phenotype` say: each reporter's cell minus the gap, the outside, the
local and the band background, side by side everywhere, because none is established as right. There is no
bleed-through correction, and a lineage table written without all four backgrounds is refused
(rc=1, run `lineage` again). See [[Analysis Single-Cell Physiology]] view 7b and
[[Analysis Lineage Selection]].

##### A position whose reporter readout is wrong but whose growth is fine

A defect can reach the fluorescence and not Phase: a glow over one field in the reporter channels,
say, raises every background and varies across the crop by more than the cells' signal, while the
segmentation, the tracks and the growth stay as good as the other positions'. Declaring that
position in `growth_analysis.excluded_positions` would throw away its growth too. Declare it in
**`acquisition.reporter_excluded_positions`** instead (Pipeline Settings → Growth analysis →
*Reporter-only exclusions*, one `Pos02: reason` per line; default `[]`):

```json
"acquisition": {
  "fluorescence_is_expression": true,
  "reporter_excluded_positions": [
    {"position": "Pos02", "reason": "glow over the field in both reporter channels"}
  ]
}
```

- A reason is required. An entry with no reason, no position, a position named twice or one the
  experiment does not select is refused, by the webapp (400) and by every stage that reads it
  (rc=1, nothing written), as for `growth_analysis.excluded_positions`.
- The position's **reporter readout** (each reporter minus either background, and its promoter
  activity) leaves every pooled reporter statistic: `single_cell_analysis`'s view 7b,
  `lineage_selection`'s expression phenotypes, and the group medians of `growth_depth_analysis`'s
  reporter and promoter-activity maps and their peak depths (and `data_quality`'s steady-state
  record for those panels, so it describes the panel drawn). Every per-level reporter figure names it
  on its foot caption with the reason ("Pos02 reporter readout left out (declared): …").
- **Nothing else changes.** Its growth rate, tracks, growth maps, growth edges and every
  non-reporter statistic keep it. Its own rows stay in the per-position tables, flagged
  `reporter_excluded` (the depth x time map, and the edge tables' peak rows). The `movies` side tool
  still paints its cells (`paint: cell`): that movie is per position, and shows the reason.
- Each of those stages names the exclusion with its reason in its message and in
  `details.reporter_excluded`, and `friendchip status` lists it and any of them that ran under
  another set ([[Command status]]). Read only with `fluorescence_is_expression` on; re-run those
  stages after changing it.

**`lineage` names a position whose outside background is raised.** Per reporter, lineage takes each
position's outside background (the median of `background_outside_<channel>` over its frames) and its
cell signal (the median over its cell-frames of `intensity_mean_<channel>` minus that background).
The experiment's **floor** is the `REPORTER_GLOW_FLOOR_PERCENTILE` percentile (the lower quartile)
over positions of the outside backgrounds, taken as the position at or below it, never a value
between two, because a glow only adds to the camera's floor and the clean positions are the low
tail. The
**typical cell signal** is the median over positions of the cell signals. A position whose outside
background exceeds the floor by more than `REPORTER_GLOW_SIGNAL_MULTIPLE` times the typical cell
signal is named: a WARNING line in the stage log, the stage message ("Reporter background raised …
Pos10 mCherry 792 vs 420 (+372 > 40)"), and `details.reporter_background_raised`, one entry per
position and reporter with `position`, `reporter`, `outside_background`, `floor`, `excess` and
`typical_signal`. A run `--positions` narrows is judged against the experiment: its positions are
compared with the lineage tables the other positions the config file selects already have, and every
raised position is named, theirs as well as its own, so the stage report `friendchip status` reads
still names a position an earlier run named. A `--test` run is judged the same way: its one
position, built under `Verifications/`, is compared with the other positions' real tables, which it
reads and never writes. It compares like for like: it builds only the first split, its first
`lineage.TEST_RUN_FRAMES` frames, so each other position enters the floor and the typical cell signal only
through its first split's tables, each over its own first `TEST_RUN_FRAMES` frames (counted from the
split's first frame, whatever its number), never over the whole movie, and its later splits' tables are not
read. A full run and a narrowed one read every split whole. An earlier table whose record says it was built under other settings (another crop or
stabilisation rect, another `lineage` setting or reporter set) is left out of the comparison; one
with no record is read. `details.reporter_background_check` gives per reporter the `floor`,
`typical_signal`, `threshold` and number of `positions` it used, with
`positions_from_earlier_runs` naming those it read from an earlier run's tables (empty unless
narrowed or `--test`), or `not_assessed` with the reason:
fewer than `REPORTER_GLOW_MIN_POSITIONS` positions with an outside background (as under `--test`
before the other positions have tables, or without a crop rect), or no positive typical cell
signal. Either way it carries `earlier_tables_left_out`, each earlier table left out as
`PosNN/<channel>/<split>: <reason>` (empty when none was; `friendchip status` names each as not
re-checked, so a position an earlier run named raised stays in view), and `compared_window`, the window it
read: `GLOW_WINDOW_WHOLE_MOVIE` ("every split, whole movie") for a full or narrowed run,
`GLOW_WINDOW_TEST_RUN` ("first split, first … frames of each table (a --test run)") under `--test`,
which the stage message repeats beside a raised position, so a test verdict is not read as the
experiment's. It is advisory: nothing is
dropped and the return code does not change. Look at that position's reporter frames; if a glow
covers the field, declare it in `acquisition.reporter_excluded_positions` above. With about three
quarters of the positions or more raised, the floor itself is raised and the check names too few.
With four positions or fewer the floor is their lowest outside background, so one position reading
below the others sets it; with more it does not.

| Constant | Value |
|---|---|
| `friendchip.runners.lineage.REPORTER_GLOW_SIGNAL_MULTIPLE` | 1.0 (typical cell signals the outside background may sit over the floor) |
| `friendchip.runners.lineage.REPORTER_GLOW_MIN_POSITIONS` | 3 (positions with an outside background the check needs) |
| `friendchip.runners.lineage.REPORTER_GLOW_FLOOR_PERCENTILE` | 25 (the percentile of the positions' outside backgrounds taken as the floor) |
| `friendchip.runners.lineage.TEST_RUN_FRAMES` | 5 (frames a `--test` run builds per table, and reads of each other position's first split) |

---

### `denoising`

```bash
pixi run -e bioio friendchip denoising --config <exp>/friendchip_config.json
```

Denoises the exported frames (wavelet — the default — / TV / bilateral / NL-means; **CPU only**).
Writes to `Denoised_images/<method>_<params>/PosNN/<Channel>/`: the directory is named by the method
and every one of its parameters (the default is `wavelet_strength_5_wavelet_mode_hard/`), so
changing the method or a parameter writes a **new** sibling set and leaves the old one on disk
(with one exception, an NL-means `fast_mode` once quoted as `"false"`, below). A
`--test` run writes under `<that directory>/Verifications/PosNN/<Channel>/`.
This output is **only consumed if** `segmentation.use_denoised = true`;
otherwise every downstream stage reads the raw `Tiff/` and the denoised images are unused.
With it on, segmentation reads the set the **current** `denoising.method` + `params` name, and
refuses (rc=1, naming what it found) when that set is missing but another denoising is there —
it never reads a different method's frames. No `Denoised_images/` at all falls back to the raw
`Tiff/`, with a warning; the start line names the denoised set it read. A position whose denoised
frames were cut under other rectangles (or another turn) than the config holds now is refused by
name, saying what moved: run denoising again. The other positions run, and `plan` and `verify`
say the same; a set denoised by a version from before its record carried the geometry is read as
before.

Each frame written is already **cropped and stabilised** (smaller than its `Tiff/` frame). The
stage processes the position's exported frame range and **deletes** any other TIFF in a channel
directory it writes (frames an earlier, wider run left there). Of the other method directories it
deletes from one only, below.

**A `fast_mode` once given as the quoted string `"false"`.** Before the stage refused it, an NL-means
run given `"fast_mode": "false"` ran with fast mode **on** but wrote its frames to the
`..._fast_mode_false/` directory, the one a genuine `false` names too. Before it writes, a real run
with `denoising.method = nl_means` (fast mode on or off) looks in that directory and, for each
channel whose `_job.json` shows it was written with the quoted string, deletes the TIFFs that record
lists and the record, then the directories left empty, up to and including the method directory.
The name alone never decides: a channel written with a genuine `false` stays as it is; one with no
record, or a record that matches neither, is kept and named; a file the record does not list is
kept and named. A deletion that fails stops the run before it writes (rc=1), naming what it had
already deleted. The run names the directory in its log and message and reports it as
`details.mislabelled_folder` (`folder`, `switch`, `removed`, `undetermined`, `files_left`,
`folder_removed`, and `error` when a deletion failed). A `--test` run leaves the directory as it is.

**Methods and `denoising.params`.** `denoising.method` takes `wavelet` (also `speckle`),
`tv_chambolle` (also `tv`, `tvchambolle`), `bilateral` or `nl_means` (also `nlmeans`,
`nl-means`). `denoising.params` defaults to `null`, which runs the method's defaults; set it to
an object to override them. A key the method does not use is ignored, and a key left out keeps its
default. A value the stage cannot use is refused by both the webapp's save and the stage: a
NaN or infinite number, a value that does not read as a number, and the floors in the table. The
stage refuses it before reading a frame (rc=1, nothing written), naming `denoising.params.<name>`
and the value, so a hand-edited config is held to what the webapp saves. `plan` and `verify` refuse
it too: `plan` gives the refusal as the stage's `count_note`, and `verify` judges no output.

| Method | Parameters (default) |
|---|---|
| `wavelet` | `strength` (5; a whole number, at least 0: the filter squares it, so a negative one would denoise as its positive value does; at 0 the filter changes nothing and the contrast steps after it still run), `wavelet_mode` (`hard`; `hard` or `soft`, in any case; another value warns and runs `hard`, in the webapp's save and the stage alike) |
| `tv_chambolle` | `weight` (0.1; must be above 0, or every frame fails), `eps` (2e-4) |
| `bilateral` | `sigma_color` (0.05), `sigma_spatial` (3.0; must be above 0, or every frame gets NaN pixels) |
| `nl_means` | `h` (0.1), `patch_size` (5; at least 1), `patch_distance` (6; at least 1: at 0 the frames come out unchanged, below 0 as NaN), `fast_mode` (`true`; `true` or `false`, unquoted: a quoted `"false"`, a `0` or a `null` is refused by the stage and the webapp's save alike) |

`strength`, `patch_size` and `patch_distance` are whole numbers: one given with a fraction, such as
a strength of 5.7, is refused by the stage and the webapp's save alike, never rounded (`5.0` is 5).
A value that does not read as a number is refused by both too; a box cleared on the Pipeline
Settings page saves as the default.

A frame the filter turns NaN anywhere is refused, not written, and the run fails naming the
parameters it ran with. The bilateral filter does this on some frames when both `sigma_spatial`
and `sigma_color` are small, where a pixel has no neighbour close enough in both space and
brightness to average; whether it happens depends on the frame and on both sigmas, so no floor
on either one alone rules it out. Raise one of them.

**When to use:** when segmentation struggles on noisy raw frames. For clean data you can skip it
(leave `segmentation.use_denoised = false`).

**Denoised fluorescence is not quantitative.** Every method first stretches each frame on its own
(the 1st to 99th percentile of its non-zero pixels onto 0–1) and writes the result back over the
image type's full range (a float frame stays in 0–1), so one frame's values no longer compare with
another's. The wavelet method then adds CLAHE, a local contrast equalisation, so a cell's brightness
also depends on its neighbours. Use denoised images for segmentation only. With
`segmentation.use_denoised = true`, the identity derivation reads its red/green ratio from the
denoised fluorescence, so strain calls and `assignment_confidence` stop being fluorescence
measurements. Reporter readouts (`acquisition.fluorescence_is_expression`) always read the raw
`Tiff/`. The stage logs a warning (and `details.quantification_warning`) whenever it denoises a
fluorescence channel, segmentation does the same when `use_denoised` reads one, and the webapp shows
it beside both controls.

**`denoising.channels` — mind the difference between empty and partial:**

| Setting | Behaviour |
|---|---|
| `"*"` (default) | every selected channel is denoised; the webapp draws it as every box ticked and saves every box ticked as `"*"` |
| a partial list, e.g. `["GFP"]` | listed channels are denoised; the rest are still **mirrored** to `Denoised_images/` with crop/stab applied, so downstream gets a complete channel set |
| `[]` (untick everything in the webapp) | **the stage is skipped outright** — nothing read, nothing written, `rc=0` |
| a bare channel name, e.g. `"GFP"` | read as the one-item list `["GFP"]`; the webapp draws it as that one box ticked |
| a blank string | read as `"*"`, silently |
| anything else (a number, a mapping, `true`) | read as `"*"`, with a warning in the stage log naming the value |

Denoising nothing while still mirroring every frame would be a multi-hour write over a network
share that nothing consumed, hence the skip. A partial list is still not free: the untargeted channels are
mirrored by design.

**A channel the stage leaves out is named.** A channel `denoising.channels` asks for (by name, or
through `"*"`) that the stage never reaches is neither denoised nor mirrored, and the run says so in
the log, the message (*Left out, not written: GFP (…)*) and `details.channels_left_out` (channel →
why). Two reasons: a reporter under `acquisition.fluorescence_is_expression`, which is measured from
the exported TIFFs and never worked on as a channel, and a listed name that `channels.selected` does
not hold. A `crop_stab_denoised` movie then has no frames for that channel; draw it with `crop_stab`.
When `channels.selected` holds only reporters, the stage has no channel left: it denoises nothing,
names each reporter the same way, and ends `rc=0` (`details.skipped`, reason `reporters_only`);
`verify` owes nothing. A denoised folder an earlier run wrote is left where it is. An empty
`channels.selected` is different: it reads every channel folder.

**Verification covers the geometry, not only the method.** The stage APPLIES the crop ROI and the
stabilisation shifts to every frame it writes, so `Denoised_images/` is a product of
`crop_stabilisation` as much as of `denoising`. Each channel's `_job.json` therefore records both,
and `friendchip verify denoising` (and the run's own `details.verification`) reports a channel as
stale when the crop or stabilisation rectangle has moved since
the images were written — checking only the denoising method and its parameters would let images
left in the old coordinate system (the crop re-drawn, the stage not re-run) pass every check. `segmentation` consumes a denoised channel as ALREADY transformed, so nothing downstream can
repair that; it refuses such a position instead, read against this record. A record from an older FriendChip version carries no `params_scope` marker; it is read against the
narrower contract it was written under, so already-denoised experiments do not report as stale.

**An empty scope is reported, not certified.** A requested position with no TIFF directory, and one
whose channels hold no frame, are named in the run message and by `friendchip verify denoising`
(`missing_positions` / `positions_without_data`) instead of being skipped silently; a run that
finds no frame at all in scope fails with the scope it asked for rather than reporting "complete, 0 frames".

**Rectangles the stage refuses.** A position whose crop and stabilisation rectangles overlap or
leave the frame, or whose image is turned with no crop rectangle, fails by name before a frame is
written; the other positions run. `friendchip verify denoising` lists it under `refused`, with why,
and fails, rather than checking what an earlier run left there.

### `segmentation`

```bash
pixi run -e omnipose friendchip segmentation --config <exp>/friendchip_config.json
```

Omnipose cell segmentation (GPU with CPU fallback). Produces per-frame label masks in
`Segmentation_masks/`.

> **Omnipose is for non-commercial use.** This stage calls Omnipose as a library, and Omnipose is
> under the Omnipose NonCommercial License (University of Washington). FriendChip's MIT licence
> does not change that: running this stage is use of Omnipose and carries its non-commercial
> limit. See [THIRD_PARTY_NOTICES](https://github.com/cxen/FriendChip/blob/main/THIRD_PARTY_NOTICES).

Also decides which strain each cell is, from Omnipose's outlines on the colour images and a
calibrated colour ratio. **[[Segmentation and Identity]]** walks through every step, guard and
filter and why each is needed; this section is the reference for its settings and files.

**`segmentation.derive_gfp_from_phase` (default `true`).** On, Phase is segmented and the
green-family channel's masks are the Phase cells the identity rule calls green; off, every
fluorescence channel is segmented directly by Omnipose and nothing is derived
(`derive_mcherry_from_phase` then has no effect). While it is on, a run warns at the start when a
position has exported green-channel TIFFs but no red channel and the sample sheet does not declare
that position free of a red strain, since the green channel cannot be derived there and gets no
masks: `derive_gfp_from_phase is ON but N position(s) with GFP images have no mCherry (Pos02, …), so
GFP cannot be derived there and gets no masks.` It then suggests exporting the red channel there
if its strain is in the chamber, declaring those positions' strains in the sheet if it is not, or
setting `segmentation.derive_gfp_from_phase=false`. The default
two-colour run, with both channels exported, is not warned; neither is a declared monoculture,
which derives the green channel from Phase alone.

**Outputs.** Per frame, in `Segmentation_masks/PosNN/<Channel>/`: `<stem>_cp_masks.tif` (uint16
labels, 0 = background) and `<stem>_cp_outlines.tif` (each cell's boundary pixels, carrying its
label), for segmented and derived channels alike; the identity rule's Omnipose evidence goes to
`<Channel>_omnipose/` (below). Each directory holds the record of what wrote it: `_job.json` for
Omnipose, `_derived_job.json` for a derivation. Every tracked mask goes through Omnipose's
boundary cleaning, which deletes masks within a fixed few pixels of the frame edge (a pixel value, like the
smallest object: [[Configuration and the Webapp]] → *Settings that are in pixels*). When Omnipose fails at the
configured settings because a frame is too sparse or too small for them, it retries with tiling
off, then resampling off, then clustering off, and a frame too sparse for clustering is retried on
its own so its neighbours keep the configured settings; any other error fails the channel. A frame every step fails on gets a **blank mask**: it is logged as an error, the stage
still succeeds, and every track through that frame breaks. Each frame that ran off the configured
settings, blank or not, is listed under `off_settings_frames` in the channel's `_job.json`.

**Which channels the derivation uses.** "GFP" and "mCherry" below are the two
*roles*, not the words: the derived channel is the one **green-family** channel among
`channels.selected`, the input whose Omnipose masks decide identity is the one **red-family**
channel. A channel's family is what its own name spells (`GFP`, `sfGFP`, `Green` → green;
`mCherry`, `mTomato`, `Red` → red), else what the raw acquisition name it was declared from in
`acquisition.channel_names` spells (`Ch1` ← `FITC` → green). Output directories keep your names
(`Segmentation_masks/PosNN/Ch1/`, `Ch2_omnipose/`). When `derive_gfp_from_phase` is on and no
single green + red pair resolves — a channel neither name places, or two channels of one family —
the run **warns** at start and in its result (`details.derivation_warning`), naming each channel
and why. What happens then depends on what did resolve: with no single green-family channel,
nothing is derived and every fluorescence channel is segmented directly; with the green channel
resolved but no single red source, that green channel **gets no masks** (it is neither segmented
nor derived) and every other channel is segmented directly. A Phase-only experiment is not warned.
Beside **each** derived channel's masks (GFP, and mCherry when it is derived) it also writes
`identity_confidence.json`: per frame and label, the raw share of the called colour
(`share`) and the same share in the calibrated signal (`calibrated`), with the frame's references.
Under `plane` the score uses the same per-frame calibration as `validated`, not the plane's
position references. Under `mask_only` the file says `measured: false` and why — the rule reads no
fluorescence, so no number is written. A frame whose fluorescence is missing (`unmeasured`), or
with too few mask-confirmed mCherry cells to set a reference (`uncalibrated`), is recorded with the
reason. Each sidecar is named in the `_derived_job.json` beside it, so deleting one fails
verification. `lineage`
merges the calibrated share from `identity_confidence.json` (see below). The legacy
`gfp_assignment_confidence.json` is not written, and a derivation deletes one an older
version left beside its masks.

There is no separate intensity check: a rule thresholding on a whole-frame percentile is defeated
by the bleed halo around a mCherry colony, which clears the percentile and flips a band of
genuinely-GFP interface cells out of BOTH channels' tracking. Catching genuinely missed mCherry is
the ratio check's job, which is robust to the halo — but not to the mCherry channel's **field
glow**, nor to bleed of a very bright mCherry cell into GFP, because a raw ratio has no background
term and no channel scale. So a cell the mCherry mask covers by **less than half** (a partly
covered one included) is decided on a *calibrated* ratio: each channel as a fraction of what a mask-confirmed cell of that channel shows in the same
frame, above the crop's dark floor; it flips when that ratio exceeds `calibrated_ratio_threshold`
(default 0.75: on a dim-cell control set, 0.85 left 16 of 19 unmasked auxotrophs in GFP while 0.75
flips no dim prototroph).

The flip is refused for a cell dark in both channels (calibrated mCherry + GFP below 0.04) in a
frame where under 10% of the Phase cells carry a majority mCherry mask: once the auxotroph washes
out, the frame's dark floor lands inside the dimmest prototrophs, their calibrated GFP reads 0, and
a trace of mCherry alone gives a ratio near 1 (on one position, without the guard, 22-27
prototrophs a frame were called mCherry). `identity_frames.json` records the guard and the cells
it kept per frame (`a3_dark_kept`).

**GFP evidence.** Under `validated` the GFP channel is segmented by Omnipose too, as evidence
only, into `<GFP>_omnipose/` (uncleaned, never tracked; the GFP directory keeps the derived masks),
and the rule reads it three ways, each scored on held-out hand-labelled sets:

- a cell GFP evidence covers by at least half is **not** flipped red by the calibrated ratio
  (13 errors fixed, none broken; on another set, 12 of 12 human-labelled GFP);
- a cell under **both** evidence masks is GFP only when GFP evidence covers at least 95% of it,
  else red (8 of 10 green at ≥ 0.95 against 2 without the evidence; between 0.80 and 0.95
  the labels split, so those stay red);
- an object under 1.1 µm² that **no** evidence covers (no red, no GFP, not under a dropped blob) is
  **unassigned**, in neither channel (debris unassigned, no real cell lost).

An object of any size that no evidence covers is unassigned too when its calibrated red share lies
between 0.5 and 0.9, the colour band where neither channel shows decisively (on one held-out set,
both pairings, 0.75–0.90: 30 debris or dead objects, 3 real mCherry cells, no GFP; on another,
swapped pairing, 0.5–0.75: 15 debris and 2 merged outlines, 1 real mCherry cell, no GFP); the
wash-out guard's dark cells keep their call. The size is read in `growth_analysis.pixel_size_um`.
A frame whose GFP evidence is missing or unreadable runs the rule without it: there, only a cell
the flip would move and whose Phase area is under 1.1 µm² is unassigned. `identity_frames.json`
counts each per frame (`gfp_evidence`, `gfp_evidence_veto`, `both_masks_to_gfp`,
`no_evidence_small_unassigned`, `no_evidence_band_unassigned`, `a3_debris_unassigned`) and states
the numbers once (`gfp_evidence_guard`, with `no_evidence_band`, with `frames_without_evidence`);
`verify` and `plan` check the evidence directory's own record. `mask_only` and `plane` read no GFP
evidence, and a position whose sheet declares the red strain absent segments none.

The GFP side of the calibration is the median of unmasked low-ratio cells; a frame with fewer than
five of them takes the position's **last** such reference, not the median of every cell. That
median assumes GFP is the majority: with an mCherry prototroph and a GFP auxotroph, once the
auxotroph washes out it is the prototroph's GFP bleed, every cell reads GFP-bright and the
prototrophs the mCherry mask missed stay GFP. `identity_frames.json` says per frame where the
reference came from (`gfp_reference`: `frame`, `carried`, or `every_cell` when there is nothing yet
to carry).

The whole rule is one switch, `gfp_derivation.identity_rule`: `validated` (default), `mask_only`
(mCherry where the mCherry mask covers more than 80% of the cell, else GFP; kept for comparison), or
`plane` — identity assignment v2, selectable but scored behind `validated` on the dim-cell control
set: both channels in absolute terms against per-channel floors (`plane_floor`, default 0.35), an
**unassigned** class instead of a default channel, and a per-frame corroboration
(`min_corroborated_cells`, default 3). A cell clearing both floors is mCherry when its calibrated
mCherry share exceeds `calibrated_ratio_threshold`, GFP below 1 − that, and in between mCherry when
the mCherry mask covers at least half of it, else GFP. An unrecognised `identity_rule` warns and
runs `validated`. The corroboration applies under EVERY rule: a frame with fewer called cells of a
colour than that admits no Omnipose orphan into that channel (under `plane` the stragglers are
unassigned too; under `validated` they keep their call), and every rule writes the per-frame
identity record with each strain's presence window to `identity_frames.json`, beside the
green-family channel's derived masks only. Per frame it counts the Phase cells (`phase`), the cells
called each colour (`gfp`, `mcherry`), the `unassigned` ones and the Omnipose objects admitted on no
Phase evidence (`orphans`), with `gfp_present` / `mcherry_present`; the top level gives the rule,
`min_corroborated_cells`, each strain's `presence` window (`first`, `last`, `n_frames`) and the
settings of every guard that ran. That record also says whether the declared rule could be APPLIED
to each frame (`rule_applied`, `missing_signal`, and the run-level `rule_unavailable_frames`): under
`plane` a frame whose fluorescence is missing, unreadable or the wrong shape is refused rather than
quietly classified by mask overlap — its cells stay unassigned, in neither channel. The older keys
`ratio_threshold`, `overlap_threshold`, `intensity_verify`, `ratio_verify` and
`mcherry_percentile_threshold` are dropped by `friendchip migrate` and never read.

Under `validated`, any cell the mCherry mask covers by half or more is mCherry on the mask alone,
unless the GFP evidence takes it (above); on a frame whose fluorescence it cannot read, the rule
falls back to the `mask_only` call (more than 80%). The mCherry calibration reference is the cells
the mask covers by more than 80%, under every rule. The rule as first fixed (half coverage with a
calibrated bar of 0.85, before the GFP evidence) made no error on 231 hand-labelled cells from two
microscopes; the bar is 0.75 since, and the GFP evidence rules above were scored on later
hand-labelled sets. With fewer than five confirmed mCherry
cells in the frame nothing unmasked flips. A flip on an unmasked cell is a *deletion* — the
derivation never adds to the mCherry masks — and without the calibration 40–75% of a GFP-only
chamber's late frames vanished from both channels on one microscope, while a raw bar that fixed
that relabelled unsegmented auxotrophs as prototrophs on the other.

With `segmentation.derive_mcherry_from_phase` (default on) the **mCherry masks are derived from the
Phase geometry too** (at a position whose sheet declares the green strain absent, nothing is
derived there: the red channel is segmented directly into `PosNN/mCherry/` and boundary-cleaned,
and a `mCherry_omnipose/` an earlier run left there is removed): the Phase cells the assignment
calls mCherry, plus Omnipose objects touching no Phase cell; Omnipose's mCherry masks move to
`PosNN/mCherry_omnipose/` and remain the evidence. The evidence is saved without Omnipose's boundary
cleaning (the tracked masks keep it): the cleaning deletes every mask touching the frame edge, and a
red cell's fluorescence mask reaches the edge before its Phase cell does, so it would read as
unmasked and be called GFP. A red mask covering four or more Phase cells is a blob, not a cell, and
the derivation does not read it as evidence: the cells under it are called by their own colour
ratio (`identity_frames.json` counts them per frame as `evidence_blobs_dropped`). Under a dropped
blob, a cell the ratio leaves green but whose own colour leans red (calibrated ratio above 0.5)
goes to the sheet's prototroph channel when the prototroph is the red strain (a swapped pairing;
per frame `blob_role_to_prototroph`). With `derive_mcherry_from_phase` off the mCherry channel is
not derived, but the evidence is still kept uncleaned in `PosNN/mCherry_omnipose/` while
`PosNN/mCherry/` holds a boundary-cleaned copy of the same masks for tracking (two writes per
frame); a `mCherry/` written by an older version is re-segmented once, not moved. So every Phase
cell is in at most one channel (an unassigned object is in neither) and an interface auxotroph
the fluorescence segmentation missed or fragmented is tracked as a whole cell.

The ratio pass (and the `plane` rule) read the raw fluorescence **registered to the masks** — the
same stabilisation shift and crop the Phase masks were made with; skipping the shift, at a median
6–8 px, would sample every per-cell mean a cell over. A channel with **no strain at that position**
is skipped rather than segmented: Omnipose asked to find cells in background returns objects that
are not cells, and on one monoculture position it crashed outright and failed the whole experiment.
The question is asked per position, because an experiment can mix monoculture and co-culture, and it
is keyed on the sheet's `Species` column — never on what is on disk, so a position the sheet does
not cover is segmented as usual. The same declaration gates **`bio2tiff`**: a declared-absent
channel among `channels.selected` is not exported for that position at all, so the mask-side skip is
a backstop rather than the first line — and the declaration is read from the sheet whether or not
the channel has a TIFF directory, so a position whose partner was never exported still derives from
Phase and its stale masks are still swept. The converse fails loudly: a position whose partner the
sheet declares PRESENT but which was not segmented makes the stage `rc=1`. Masks already written for
a declared-absent channel are deleted; for positions that are already complete and will not be
re-segmented, use `friendchip cleanup --config <config> --apply`. Positions run multi-process with
VRAM admission; concurrency auto-sizes to the card. With no usable GPU (none found, or an allocation
that grants none), or with `compute.backend` set to `thread` or `serial`, the stage runs in-process
on the CPU even when a GPU is visible, at most min(half the allocated cores, 4) positions at once
(`serial`: one); the start line says which.

**When to use:** after bio2tiff (and denoising, if you use it). The `omnipose` environment is
mandatory; `accessory_masks` is the only other stage that runs there.

**Resuming.** A channel that is already segmented is skipped, so an interrupted run picks up where
it left off instead of recomputing the whole stage. The decision is read from a `_job.json` written
inside each channel's mask directory and checked against what is on disk, so deleting masks — or
the directory — forces a re-run, and changing the source TIFFs, the segmentation settings or the
crop/stabilisation rects re-segments the channels they affect. The run log names every skip and
every re-run with its reason. To force a full re-run, use `--force` (or delete `Segmentation_masks/`).
A position whose crop and stabilisation rectangles overlap or leave the frame, or whose image is
turned with no crop rectangle, is refused by name before any of its channels is segmented (where a
channel has the rectangles applied on the way in; a denoised channel is already cut); `plan` counts
it as a re-run that is refused, and `friendchip verify segmentation` lists it under `refused`, with
why, and fails.
A source frame that cannot be read is skipped, named in the run message, and leaves its channel
without a resume record, so the next run retries it.

The derived channels (GFP, and mCherry under `derive_mcherry_from_phase`) **resume too**, through
their own record: each derived mask directory gets a `_derived_job.json` naming the files that
derivation wrote (the masks, outlines and the identity sidecars written there), its parameters
including the crop/stabilisation it registered the fluorescence with, everything it read — the
Phase/mCherry masks and, under the `validated`/`plane` rules, the mCherry/GFP frames — and how many
frames in scope it could not derive (a prerequisite mask missing, unreadable or the wrong shape). A
re-run skips the derivation only when all of that is unchanged and no frame was skipped, so it does
not rewrite every derived mask, which would make tracking, and everything after it, re-run on an
unchanged tree. A record from an older FriendChip version (no `input_schema`) re-derives once. It is
a separate file from Omnipose's `_job.json`, because the two stages can share a directory. `verify
segmentation` checks the derived masks against it — the exact frame set, file size, and any mask the
current record does not claim — instead of only asking "does any mask exist here". A channel derived
by a version that wrote no such record has none, and keeps the presence check.

**Omnipose eval knobs — `segmentation.omnipose.mask_threshold` (default `-2.0`) and `.tile`
(default `true`).** A config without the block segments at these defaults. Set them **per experiment** when the
Phase masks show single-frame dropouts — a whole patch of cells with no mask in one frame and
back in the next, so every track through the region breaks at the same frame. Measured on
one position of a drug split: the defaults lost 16% of the masked area at one frame and 6% at two others;
`-4` alone left one such frame, tiling off alone left one, and **`-4` / `tile: false` left none**
at +3–5% mask area and +0.3–0.5% merged labels on four other positions (no cells invented in the
empty chamber). `-5` masks the empty chamber — too far. A constant mask-area scale cancels in the
log-area growth slope, so experiments segmented at different thresholds compare. Changing either
key re-segments: the pair is part of the resume record whenever it differs from the defaults (and
only then, so adding the block at its defaults does not re-run Omnipose anywhere).

**`segmentation.omnipose.presmooth_sigma` (default `0.0` = off; a value outside 0–3 is clamped to
that range)** is a Gaussian blur, in pixels, on the image Omnipose sees. It is applied before
Omnipose's own normalisation, and nothing else reads the blurred image: the GFP/mCherry derivation
uses raw intensities. Use it when whole **frames** collapse every few frames, or when the patch
dropout above survives `-4`. The measurements used the runner's own code, which reproduces the masks
on disk pixel for pixel:

- **One position on `scope1`, 17 frames.** The defaults collapsed 7 of 17 frames to 5k–72k
  masked pixels against ~138k, on frames that are dimmer and grainier than their neighbours.
  **σ 0.7** held every frame at 137k–141k with good frames unchanged (683 vs 677 labels,
  merged labels 60.8 vs 62.9, slivers 3.5 vs 7.2). `-4` / untiled only partly helped.
- **The patch-dropout position above, on `scope2`.** σ 0.7 closed the hole completely (169.9k vs
  170.1k in the neighbouring frames), where `-4` / untiled still leaves −2.5%. **σ 1.0 is too far**
  on `scope2`: merged labels +21%, labels −4%.

Set it per experiment. It is scoped by `omnipose.channels` like the pair, and it enters the
resume record only when non-zero, so an experiment tuned to `-4` / untiled without it
keeps its manifests. Changing it re-segments.

**`segmentation.omnipose.model_phase` and `.model_fluorescence` (default blank)** choose the network
Omnipose runs on each kind of image. Blank is its bacterial model for that kind, `bact_phase_omni` or
`bact_fluor_omni`. Otherwise give either:

- **a built-in's name:** `bact_phase_omni`, `bact_fluor_omni`, `worm_omni`, `worm_bact_omni`,
  `worm_high_res_omni` or `cyto2_omni`. These are Omnipose's two-channel 2D networks with a boundary
  output, the kind this stage is written for. Omnipose downloads a built-in the first time it is
  used, so a computer with no internet access needs it in `~/.cellpose/models/` beforehand;
- **the path of a model file** saved by Omnipose's own training. `~` works, and a relative path
  starts at the folder holding `friendchip_config.json`, so a model kept inside the experiment
  moves with it. (*Work locally* copies the raw files and the config but no model: use an absolute
  path, or copy the file over yourself.) It must be a 2D network; its numbers of input channels and
  output classes are read from the file.

Only the two default networks have been checked with this pipeline.

**`segmentation.omnipose.min_size` (default `30`)** is the smallest object kept, an area in pixels
that is not scaled by the pixel size; `0` keeps every object.
**`segmentation.omnipose.flow_threshold` (default `0` = off)** makes Omnipose drop a mask whose shape
disagrees with the flow field it was drawn from by more than the value. Measured on 12 frames of one
position, about 1,175 cells each: `0.4` left 12.9 merged pairs per frame against 13.4 and 5.5
one-frame blips against 4.4, for 80% more time.

These four are refused, with the setting named and before any frame is read, rather than run at
another value: a model that is neither of the names above nor a file that can be read, a number in
quotes, a number below 0, and a `min_size` with a fraction. `plan` and `friendchip verify
segmentation` refuse the same, and so does the webapp's save, with one exception: a stored model the
save leaves as it was is kept even when the computer running the webapp cannot read it, since the
path may be right where the stage runs. A line under the model boxes then names it.

The four enter the resume record only when they differ from the defaults, so adding them to a config
re-segments nothing. A changed one re-segments the channels it applies to. A model file is recorded by its content: retraining it in
place re-segments, moving or renaming it does not. A frame too sparse for the configured settings is
still retried with its own clustering and tiling, but with the same model and the same two numbers.

**`segmentation.omnipose.channels` (default `["Phase"]`)** names the
channels all the settings above apply to; every other channel Omnipose segments runs at the
defaults. A `model_fluorescence` therefore does nothing until its channel is listed here, and the
run warns when a model is set that no listed channel uses (`details.unused_models`). The
sweep above evaluated the Phase model only. Applied to the fluorescence model that produces
`mCherry_omnipose` (the mask evidence of the identity rule), `-4` / untiled emitted **one label
covering the whole field** on an empty mCherry frame, and the mask-majority rule then called
every Phase cell mCherry on that frame — 398 such frames on two positions of one experiment
whose auxotroph had died out, with every track in both channels broken twice per flip.
The record is per channel: a Phase-scoped pair never re-segments mCherry, and adding a channel
to the scope re-segments exactly that channel. Independently of the scope, **a label covering
more than a quarter of the field is dropped** in every channel before the masks are saved, and
again when the derivation reads a mCherry mask back — so masks written by an older version are
covered by a re-derivation alone, without re-running Omnipose. Blank = the default scope, never
"nowhere".

### `accessory_masks`

```bash
pixi run -e omnipose friendchip accessory_masks --config <exp>/friendchip_config.json
```

Writes a `<stem>_binary.tif` beside every `<stem>_cp_masks.tif` of the selected positions and
channels (every split subdirectory included, within each position's frame range), plus a
`<stem>_shadow.tif` where an outline file exists. Segmentation's own files stay as they are: it
writes or overwrites only its `_binary` / `_shadow` files, and removes a shadow whose outline is
gone (below) — despite the name, nothing is cleaned up or repaired. `binary` is
`(cp_masks > 0) x 255`; `shadow` is that minus the outline pixels, so touching cells are separated.
The outline is a legacy `<stem>_outlines.jpeg` when one exists (pixels brighter than 240), else
segmentation's `<stem>_cp_outlines.tif` (any non-zero pixel).

**When to use:** before `optical_flow` in **`unpaired`** mode, which is the one consumer these
masks have. There the mask IS the image handed to Farneback, and Farneback assumes brightness
constancy — a 0/255 mask satisfies that, while a label image does not (a cell's "intensity" is its
arbitrary label, and two touching cells labelled 7 and 203 make a large false gradient at a border
the real image does not have). Measured on one position, `binary` and `cp_masks` differ over 24.7%
of the field and 1.7x in median flow there.

**In `paired` mode** (the default) the flow comes from each selected channel's own images and the
mask only picks a threshold, so `binary` and `cp_masks` give byte-identical results (verified). But
`optical_flow.mask_types` (default `["binary"]`) asks for binary masks, so run this stage before
`optical_flow` in either mode, or set `mask_types` to `["cp_masks"]`, which needs nothing extra.
`optical_flow` fails a job by name when the mask type it asks for has not been generated.

**It runs only when optical flow reads its masks.** With `optical_flow.enabled` off, or
`optical_flow.mask_types` naming neither `binary` nor `shadow`, the stage returns at once (exit 0)
and writes nothing, so the pipeline can run it on every experiment. A switch that is not `true` or
`false` is refused by name.

**Verification.** A binary mask is fully determined by the mask it came from, so "the file is
there" cannot tell a current output from one built before the position was re-segmented. Each
directory therefore carries an `_accessory_masks_job.json` recording what the run wrote and a
fingerprint of the inputs it read; `friendchip verify accessory_masks` (and the run's own
`details.verification`) reports a directory whose inputs have moved since as
stale. It is a *separate* file from segmentation's `_job.json` in the same directory, and neither
stage's record affects the other. A directory written by an older version has no record and
is verified by presence alone. A `--test` run writes its one frame in place (it is byte-identical to a full
run's) but **no record**, so it leaves the full run's record — and its verdict — as it was.

**Only the binaries are required.** A shadow that fails to write (its outline unreadable, say)
does not fail the position or the run: its error is listed under `details.results[].errors`, the
run message's shadow count comes out lower than the binary count, and verification checks a
shadow only when the record lists it. Using `shadow` masks in `optical_flow`, check those details.

The **outline is one of those inputs**: the shadow is the binary minus the outline, so re-drawing
one, adding one to a frame that had none, or deleting one all change what this stage should
produce. A record from an older FriendChip version fingerprints the masks alone (it carries no
`inputs_scope` marker) and is still compared against that narrower set, so an already-processed
experiment does not report as stale. A `<stem>_shadow.tif` whose outline has since been deleted is
**removed** by the next run — a derived output may not outlive the input that defines it.

**An empty scope is reported, not certified.** Every split subdirectory is processed. A channel
directory holding no in-scope mask and a configured position with no segmentation directory are
each named in the run message and by `friendchip verify accessory_masks` (`missing_positions` /
`positions_without_data`). A run that finds no mask at all in scope fails with the scope it asked
for, instead of reporting "complete: 0 binary + 0 shadow".

**Re-run it after re-segmenting.** Nothing does so automatically, and the binaries left behind are
otherwise indistinguishable from current ones.

### `tracking`

```bash
pixi run -e tracking friendchip tracking --config <exp>/friendchip_config.json
```

STRACK cell tracking (CuPy GPU / CPU). Links masks across frames into tracks, handles splits, and
calls divisions. Builds on the ideas of STrack (Todorov, Miguel Trabajo and van der Meer 2023,
*mSphere* 8(2):e00658-22, [doi:10.1128/msphere.00658-22](https://doi.org/10.1128/msphere.00658-22))
and the Image Analysis Applet (A. Vaidyanathan); see
[THIRD_PARTY_NOTICES](https://github.com/cxen/FriendChip/blob/main/THIRD_PARTY_NOTICES). **The GPU
and CPU paths are not device-independent**: the GPU computes overlap and distances in float32
and orientation with cuCIM, the CPU in float64 with scikit-image. With momentum on (the default)
the CPU's distances and coverage are rounded to float32 whenever a mother moved at least 1 px, so
in practice both link on float32 values and differ in the geometry. Compare each device against
its own baseline. Measured over a whole parity workspace the difference is one
link in 5.9 million: it comes from a cell whose inertia tensor is an
exact tie (equal row and column spread), where cuCIM and scikit-image return the orientation with
opposite signs; the float width changed nothing measurable.

**Outputs.** Per position and channel, one table per frame in
`Tracking/PosNN/<Channel>/tracking_output/tracking_table_time<N>.csv`, `N` counting from 0.
With splits declared (`splits.split_ranges`) a position and channel is tracked **once**, from the
first split's start to the last split's end, the frames between splits included (so each medium
switch is tracked through), within the position's exported frame range: one tree per channel, the
**whole-movie layout**. `growth_analysis` cuts each split out of it later
([[Analysis Stage Commands]] → *Splits on a whole-movie tree*). Each table has nine columns: `Timepoint`, `Mask_nb` (the cell's label in that frame's mask),
`Centroid_x`, `Centroid_y`, `Mother_mask` (the linked cell's label in the previous frame, 0 when
unlinked), `Pctg_matching` (the overlap percentage of an overlap link, 0 for a distance link),
`Centroid_x_mother`, `Centroid_y_mother` and `Distance_to_mother`. Beside `tracking_output/`,
`tracking_manifest.json` reads `completed: false` while the channel is being tracked; when it is
done it lists the masks tracked, with fingerprints of them and of the tracking settings, and the
channel re-tracks when either changes or the mask count differs. In the whole-movie layout it also
holds `layout: whole_movie` and the `span` tracked (first and last frame): moving a split inside the
span re-tracks nothing, and changing the span (a split added before the first or after the last)
re-tracks the movie. A run deletes the tables an earlier, longer run left. `--test` writes under
`Tracking/Verifications/PosNN/<Channel>/…`.

**An experiment tracked per split.** Tracking from before this layout wrote one tree per split,
`Tracking/PosNN/<Channel>/<split>/tracking_output/` (the **per-split layout**). Every later stage
still reads such a tree as it is. The next tracking run re-tracks the channel into the whole-movie
layout and leaves the split folders where they are; lineage then names them superseded and builds
none. Once lineage has built the new tree, `friendchip cleanup --config <config> --apply` removes them,
and `friendchip status` names them with their size ([[CLI Common Flags]] → *`friendchip cleanup`*).
`friendchip status`, `friendchip verify` and
`friendchip plan` say of such a channel `tracked per split (the older layout): re-track to get the
whole-movie layout`. The stage
report gives the device (`compute_device`), the pairs it skipped (`not_acquired`, `declared_absent`)
and whether any table was rewritten (`outputs_changed`).

A position × channel pair the stage cannot apply to is **skipped, not failed**, and there
are two such cases. A channel whose images were never acquired there is the obvious one. The
other is a channel the sheet declares holds **no strain** at that position: the fluorescence
images *are* acquired, so the acquisition test cannot see it, and since segmentation writes no
masks for such a channel, tracking would otherwise read the pair as "images but no masks" — its
definition of a real failure. A position the metadata declares multi-strain whose images are
absent stays a loud failure: that is a dropped acquisition, not a monoculture.

**Forcing the CPU path.** `tracking.use_gpu` (Pipeline Settings → Tracking & Lineage → *Use GPU*,
default `true`) is a *request*, ANDed with the CuPy probe: `false` tracks on the CPU even on a box
with a card, and the log reads `compute=CPU (tracking.use_gpu=false)`. Use it as a reproducibility
check — the tables agree except where a cell's orientation is an exact tie (above) — not as a
quality setting; CPU tracking measured ~5× slower. It is not part of the resume fingerprint, so switching
device never invalidates finished splits. On the CPU path (this setting, no usable GPU, an
allocation that grants none, or `compute.backend` set to `thread` or `serial`) at most 4
position × channel jobs run at once, and the log's `cpu_jobs=` gives that CPU worker count; on the
GPU, the log reads `gpu_jobs=` and `tracking.max_gpu_jobs` caps the jobs per card
([[Configuration and the Webapp]] → *Per-stage GPU ceilings*). If the GPU path fails at a frame,
that frame is redone on the CPU and the worker stays on the CPU for the rest of its jobs (logged
`tp=N: GPU tracking failed (…); redoing this timepoint on the CPU`). The stage report still names
the planned device, and the split counts as complete; re-run with `--force` if every table must
come from one device.

**How far a cell may move.** Links are made in two passes: first between masks that overlap in
consecutive frames, then by distance for what is left. `tracking.max_distance` (Pipeline Settings →
Tracking & Lineage → *Max distance*; default 50 px) bounds that second pass: a cell overlapping
nothing in the next frame links only to a cell closer than this, in pixels: it is not scaled by the
pixel size ([[Configuration and the Webapp]] → *Settings that are in pixels*). Raise it if fast-moving
cells lose their tracks; lower it if distant cells are being joined. It is in the resume
fingerprint, so changing it re-tracks. `max_distance` and `max_angle` are whole numbers: a fraction
is cut down (50.7 → 50), with a warning in the log. A value that is not a number ≥ 0 (negative,
text, `null`, `true`) refuses the stage before any job starts, naming the key and the value.
`max_distance: 0` turns the distance pass off; `max_angle: 0` never gives a mother a second
daughter.

**The division rule, and the area band that tightens it.** STRACK gives a mother a second
daughter when a second cell lies along the mother's long axis (`tracking.max_angle`, default 30°).
In a packed column of parallel rods the cell along that axis is usually the *neighbour*, so the
angle rule alone calls a division on a mother that did not divide: measured on one
co-culture (8 positions × 401 frames, prototroph channel), **43% of the "daughters"
were more than 0.8× the mother's area**, every such call ended the mother's track, and the median
track was 3 frames. **`tracking.division_area_band`** (Pipeline Settings → Tracking & Lineage →
*Division area band*; blank = off) adds the check a division should pass anyway: the two
daughters' areas must sum to `[lo, hi]` × the mother's. At `0.7, 1.3` link recall against the
mask-derived truth went 87.7 → 91.6%, births per frame 19 → 10%, the median track 3 → 9 frames
and the share of cell-frames on a track long enough for a growth window 75 → 92%, at −1.7 points
of link precision; `max_angle` and the momentum settings moved none of these. Re-run through the
whole pipeline on that experiment, the per-level growth means moved under 1% and no ANOVA or
ordering changed, so **it is on by default (`[0.7, 1.3]`)**; blank turns it off
(the angle-only rule). It is part of the resume fingerprint, so an experiment tracked under the
angle-only rule re-tracks. A malformed band (not two numbers, or not 0 < lo < hi) refuses the
stage before any job starts, naming the key.

**The division cone is the same for every cell orientation.**
`max_angle` is the half-angle of a double cone around the mother's long axis: the line from the
first daughter to a candidate second daughter must lie within it. It limits nothing about ordinary
frame-to-frame links. Both angles are stored as axial values in [−90°, 90°] (a line and its
reverse are one value). Subtracting them directly would, for a mother within 30° of ±90° — in a
typical crop, a cell lying across the chamber — cut off the part of the cone across the seam
(+85° against −88° would read as 173° apart instead of 7°). FriendChip compares them modulo 180°.
Measured on 6 positions of two experiments against direct subtraction: divisions
139,755 → 141,882 (+1.5 %), unlinked daughters 30,339 → 29,363 (−3.2 %), links changed 0.06 %;
growth rates moved ≤ 0.00015 h⁻¹, no significance verdict and no Greulich status changed. The
divisions only direct subtraction records pass the pipeline's division validation at 0.06, the
ones only the modulo rule records at 0.40. The rule is in the resume fingerprint, so an experiment
tracked by an older version re-tracks once.

**Momentum strength.** With `tracking.use_momentum` on, a mother that moved at least 1 px since
the previous frame shortens the distance to a daughter ahead of it (alignment > 0.6) by up to
`momentum_weight` ÷ 10, and raises that daughter's coverage by up to 1.2 × `momentum_weight` ÷ 10
(alignment > 0.4): at the default 0.5 that is at most 5 % and 6 %, at 1.0 at most 10 % and 12 %.
The speed does not scale it: the strength is a fixed `momentum_weight` ÷ 10 for any mother that
moved ≥ 1 px (a speed-scaled rule, when tested, changed growth rates by ≤ 0.6 % and no
whole-chamber verdict). `momentum_weight: 0` still rounds the CPU tables to float32,
so it is not byte-identical to `use_momentum: false`.

**When to use:** after segmentation. The `tracking` environment is mandatory. Supports time
"splits" (e.g. analysing frames 200–600 separately) configured in the config. Tracking always
covers every split: `tracking.selected_splits` and the diagnostic `tracking.save_high_momentum_visuals`
/ `high_momentum_threshold` / `high_momentum_max_cells` are not read (a run that finds
`selected_splits` in a config says it is ignored, and `friendchip migrate` removes all four). Restrict
the analyses instead, with `growth_analysis.selected_splits`. With `splits.split_ranges` set, a
frame before the first split or after the last is **not tracked**, so it has no tracks, lineage or
growth rates. A frame between two splits is tracked, which links each cell across the switch, but
it belongs to no split, so no split's analysis reads it. Tracking also keeps to each position's
exported frame range. How a split is written: [[Configuration and the Webapp]] → *Timelapse splits*.
Split names must name distinct folders: `treatment A` and `treatment_A`, `starved_drug` and
`starved-drug`, or `starvedDrug` and `starveddrug` would share one output directory (the later
split would overwrite the earlier one's tables), so the webapp's Splits save and every stage
reading `splits.split_ranges` refuse them. A split's folder keeps the name as you typed it
(`Tracking/PosNN/<Channel>/lineage/splits/starvedDrug/`, or a per-split tree's
`Tracking/PosNN/<Channel>/starvedDrug/`; it keeps letters, digits, `.`, `_`, `+` and `-`, and any
other run of characters becomes `_`), and the analyses write a lower-cased token
(`starvedDrug` → `starveddrug/`, `…_starveddrug.csv`) in which every run of characters other than
ASCII letters, digits, `+` and `-` (spaces, `_`, `.`, accented or Greek letters) becomes one `-`,
dropped at either end: `starved Drug` → `starved-drug`, `Glucose µM` → `glucose-m`. A name with no ASCII
letter or digit is refused. In both
a `+` or `-` you typed is **kept**: `+CA` is tracked in `+CA/` and analysed as `+ca`, `-CA` in
`-CA/` as `-ca`, so `+CA`, `-CA` and `CA` are three different splits (were they one, two
experiments' opposite conditions would be the same split in every aggregate), and
`growth_analysis.selected_splits: ["+CA"]` finds it. A directory starting with `-` needs `--`
before it in a shell (`ls -- -ca`). A per-split tracking written by an older FriendChip dropped
the `+` (`+CA` was tracked into `CA/`). Lineage and the analyses name such a folder as stale and do
not read it (see `lineage` below), so that split has no results under either name, and
`friendchip status` names each one (`Pos01/Phase: 'CA' -> '+CA'`, see [[Command status]]):
rename it (`mv CA +CA` in each channel folder) to read it as that split, or re-track to get the
whole-movie layout, and then re-run the analyses, whose old `ca/` outputs belong to no split any
more. A split may not be stored in a folder whose name is reserved, in
any letter case:
`lineage`, `tracking_output`, `tracking_output_backup`, `masks`, `meta` or `Verifications` (where
a `--test` run writes). No stage reads such a folder as a split, so a split named `Verifications`,
`verifications` or `tracking output` is refused the same way.

**Which channels.** Tracking runs once per channel, and on a co-culture `channels.selected` is
`["Phase", "GFP", "mCherry"]` — so a third of the jobs are Phase, which no growth analysis reads
(measured on one 20-position experiment: 60 of 180 jobs, and again in `lineage`). Phase cannot
simply be deselected: it is the stabilisation reference and the segmentation source GFP is derived
from. So **`tracking.channels`** (Pipeline Settings → Tracking & Lineage → *Channels*) left empty —
the default — means the **strain channels**: Phase is left out, unless it is the only channel (a
label-free or reporter experiment, where Phase is the growth channel). List channels there to choose them
yourself: add Phase when you want a combined all-cells track set for the Tracking Viewer or hand
inspection. A name the experiment does not select is dropped with a warning; when none is left,
the default applies, with a warning too.

### `lineage`

```bash
pixi run -e tracking friendchip lineage --config <exp>/friendchip_config.json
```

Reconstructs each cell's genealogy by a depth-first (pre-order) walk over the tracking tables, computes per-cell region
properties (area, centroid, axis lengths, intensity) from the resident image/mask stacks, and exports
the MIDAP-style HDF5 (`tracking_strack.h5`) plus the per-track CSV (`track_output_strack.csv`);
`growth_analysis` later writes `track_output_strack_updated.csv` (every column of that table plus
the growth fit's columns) into the same `lineage/` directory. The layout is taken from MIDAP (MIT; its notice is in
[THIRD_PARTY_NOTICES](https://github.com/cxen/FriendChip/blob/main/THIRD_PARTY_NOTICES)), but `x` and `y` are
swapped and frames are numbered differently, so MIDAP's own tools misread the table. Merges the identity confidence from segmentation's
`identity_confidence.json` into both strains' tables as **`assignment_confidence`** — one
definition on both: the **calibrated** share of the called colour. Each channel is
taken above the frame's dark floor as a fraction of the frame's reference cell, exactly as the
`validated` rule does; for a cell the rule flipped to mCherry on dominance it is the very number
that crossed `calibrated_ratio_threshold`. **NaN** means *unmeasured* — the sidecar says why
(`mask_only` reads no fluorescence; a frame's fluorescence was missing; no frame reference;
mCherry not derived; or segmented by an older version that wrote no sidecar, which needs a re-run
of segmentation and lineage to fill). The column is written on the derivation's two channels — the
green- and red-family pair above, whatever they are called.

**Which tracking folders.** On a channel tracked over the whole movie, lineage builds the
channel's `tracking_output/` once, into the channel's `lineage/`, whose `lineage_manifest.json`
carries the same `layout` and `span`. Split folders an earlier per-split run left beside it are
superseded: named in the message and in `details.superseded_split_folders`, never built. A
whole-movie tracking over another span than the splits now declare is a named loss: re-run
tracking. The rest of this paragraph is about a per-split tree.
Without splits declared (`splits.split_ranges` empty), lineage builds
every tracking output it finds under a channel: the unsplit `tracking_output/` and each split
folder's. With splits declared, only the declared splits' folders are built, matched as the
analyses match a split name (case and separators ignored, `+` and `-` kept). A folder of a split
the config no longer declares (one since renamed) and the channel's own `tracking_output/` (an
unsplit run from before the splits were added) are an earlier run's, since tracking writes neither
while splits are declared: lineage names each, as `PosNN/<Channel>/<folder>` (the unsplit one as
`(root)`), in its message and in `details.stale_split_folders`, and builds none, without changing
the return code. Delete them, or re-run tracking. A channel whose only tracking output is such a
folder is named as a position/channel that produced no job. A folder an older tracking wrote a
`+` split into without its sign (`CA/` for `+CA`, see `tracking` above) is named and left unbuilt
in the same way, unless another declared split owns that name (a real `CA` split beside `+CA`):
rename it to the signed spelling and it is that split's folder (`friendchip status` lists
each rename, and lineage's log gives it per folder). A folder another split owns is still left
unbuilt when its `tracking_manifest.json` records the `+` split: an older tracking wrote `+CA`
there, whatever `CA` now means.

**Outputs**, in `Tracking/PosNN/<Channel>/[<split>/]lineage/`:

- `track_output_strack.csv`: one row per cell per frame (columns below).
- `tracking_strack.h5`: `images` (the cropped, stabilised raw frames divided by the job's brightest
  pixel), `labels` (the masks relabelled to `trackID`) and, when the masks' frame numbers resolve,
  `frames` (each slot's absolute frame number).
- `segmentations_strack.h5`: `segmentations`, the original mask stack, which the single-cell
  division validation reads.
- `lineage_manifest.json`: the first frame, the frame count and the row and track counts; written
  only when the masks' frame numbers resolve.
- `_job.json`: the resume record (below).
- On a whole-movie tree, `splits/<split>/`: each split's two tables, cut out of the movie's by
  `growth_analysis` ([[Analysis Stage Commands]] → *Splits on a whole-movie tree*). Lineage leaves
  them in place when it rebuilds the movie; no stage reads a cut from an earlier movie table.

| Column | Meaning |
|---|---|
| `globalID` | row number, from 1 |
| `frame` | the absolute frame number, from the mask file names; the 0-based stack position when they cannot all be mapped (logged, and no `lineage_manifest.json`) |
| `labelID` | the cell's label in that frame's segmentation mask |
| `trackID`, `lineageID` | the cell's track, and its tree (the `trackID` of the tree's first track); a track ends where the cell divides or is lost |
| `split` | 1 on the frame where the cell divides, else 0; not the name of a split (below) |
| `trackID_d1`, `trackID_d2`, `trackID_mother` | the daughters' tracks (on every row of a track that ends in a division) and the track it came from; empty when none |
| `first_frame`, `last_frame` | the track's first and last frame |
| `area`, `edges_min_row`, `edges_min_col`, `edges_max_row`, `edges_max_col`, `y`, `x`, `minor_axis_length`, `major_axis_length` | size, bounding box, centroid and axes, in pixels of the cropped frame |
| `perimeter`, `solidity` | the mask outline's length in pixels and the mask's area over its convex hull's, measured on the CPU whichever device measured the rest; single-cell analysis reads them as circularity, 4π · area / perimeter² ([[Analysis Single-Cell Physiology]], view 1d). A table built before these columns existed reads "params changed" at the next lineage run and is measured again |
| `intensity_mean`, `intensity_min`, `intensity_max` | of the channel's own frames, divided by the brightest pixel of the whole job (one position, channel and split): 0–1, and **not comparable between jobs**. On a raw export (`acquisition.contrast_adjustment` off) that is the camera's counts on one scale per job; on a stretched export each frame was stretched on its own first, so frames of one job are not on one scale either. A Phase channel's value is brightness, not a measurement, either way |

**The `split` column is the division flag, not the split's name**: which split a table belongs to is
said by its folder. On a whole-movie tree the same `trackID` (and the fitted table's
`source_trackID`) appears in every split's cut, because the cut keeps the ids lineage wrote, so
joining two splits' lineage tables and grouping by either column runs one track across a medium
switch: add a column naming the split first and group by it too.

`assignment_confidence` follows on the two derived channels, and with fluorescence as expression
the reporter columns, which are raw counts (above). `lineage.skip_cell_props` leaves out the size,
shape and intensity columns.

**Opening the label stacks in Fiji.** `labels` and `segmentations` are int32, which Fiji's bundled
HDF5 plugin (HDF5_Vibez) does not open. Use the Paul Scherrer Institute's ImageJ HDF5 plugin
instead:

1. Download `HDF5_Viewer-0.13.0.jar` from its
   [0.13.0 release](https://github.com/paulscherrerinstitute/ch.psi.imagej.hdf5/releases/tag/0.13.0)
   (its latest, from 2020; repository
   [ch.psi.imagej.hdf5](https://github.com/paulscherrerinstitute/ch.psi.imagej.hdf5)).
2. Quit Fiji and, as the plugin's README says, remove the bundled reader:
   `Fiji.app/plugins/HDF5_Vibez*.jar` and `Fiji.app/jars/jhdf5-*.jar` (on macOS, right-click
   `Fiji.app` → *Show Package Contents*). Copy the downloaded jar into `Fiji.app/plugins/` and
   restart Fiji. The Fiji updater may put HDF5_Vibez back; remove it again if it does.
3. **File › Import › HDF5…**, pick the `labels` dataset (or `segmentations`), and leave the
   virtual-stack option **off**. MorphoLibJ cannot read a virtual stack: it stops with
   `java.lang.IndexOutOfBoundsException` at `ij.ImageStack.getVoxel` (a virtual stack's window
   title shows *(V)*). **Image › Duplicate…** with *Duplicate stack* ticked makes an in-memory copy
   of a stack already open as virtual.

**Colouring each cell by its id.** In `labels` a pixel holds its cell's `trackID`, the same value
on every frame of the track. A division ends the mother's track and gives each daughter a new id,
so each cell keeps one colour from birth to division. `segmentations` holds each frame's own mask
labels, which are numbered afresh on every frame, so a colour there does not follow a cell. Two
ways to colour them:

- **[MorphoLibJ](https://github.com/ijpb/MorphoLibJ)**. To install it, start the updater with
  **Help › Update…**, click *Manage update sites*, activate *IJPB-plugins* and close the dialog,
  then click *Apply changes* and restart Fiji. Then **Plugins › MorphoLibJ › Label Images ›
  Labels to RGB** with LUT *Glasbey*, background
  *Black* and *Shuffle* ticked, or **Set Label Map** with the same options to keep the label
  values. Every id gets its own colour, however many there are. Tick *Shuffle*: ids are handed out
  in the order the lineage walk reaches each track, so sister daughters have consecutive ids and a
  mother's is usually close to theirs.
- **Fiji alone**: **Image › Lookup Tables › glasbey_on_dark**, then **Image › Adjust ›
  Brightness/Contrast › Set** with minimum 0 and maximum 255, *Propagate to all other slices*
  ticked (never *Auto*). Fiji spreads the display range over the table's 256 colours, so id *v*
  gets colour *v* only with that range: every id above 255 shows the last colour, and a wider
  range gives each colour a run of consecutive ids, so a mother and its daughters often look
  alike. Enough for a small crop; use MorphoLibJ otherwise. **Image › Type › RGB Color** fixes the
  colours for a saved copy; never convert the label stack itself to 8- or 16-bit, which rescales
  the ids.

A slice is a stack position, not a frame number: the `frames` dataset gives each slice's absolute
frame number.

**Cell properties on the GPU or the CPU.** They are measured with cuCIM on the GPU when a working
device is found, else with scikit-image on the CPU; the start line says `Cell properties mode: GPU`
or `CPU`. The two print some intensity, centroid and axis values with different float text, so
compare a re-run byte for byte only with a run on the same route.

**Which masks a split's tables index.** Segmentation masks sit flat under
`Segmentation_masks/PosNN/<Channel>/`, so lineage reads each split's `tracking_manifest.json`
(written by tracking beside `tracking_output/`) to pick the masks that split tracked. A group whose
manifest is missing runs only if it starts at the first mask on disk. A later split, a position
whose frame range starts later, and a split `splits.split_ranges` does not name (nothing then says
where it starts) each **fail** with "re-run tracking", because pairing its tables with the first
frames would finish without error and give wrong growth rates.

> **Meaning change.** In a lineage table written by an older FriendChip version, GFP's
> `assignment_confidence` is the *raw* share `1 − mc / (mc + gfp)` from
> `gfp_assignment_confidence.json`, **1.0** when unscored, and a second column
> `assignment_confidence_calibrated` carries the calibrated share. Such a table keeps the old pair
> until lineage re-runs.

Why calibrated: the raw share carries each channel's dark floor inside the mean, so its scale is
the microscope's, not the cell's. Measured on 20 frames of one position under the drug, where the
GFP floor is ~6,150 counts against ~560 for mCherry: the raw mCherry share tops
out near 0.82 (median 0.80 — every auxotroph under a 0.9 cut) while the calibrated one has a
median of 0.95 for mCherry and 0.98 for GFP.

The value is a **measurement of how strongly a label shows its colour**, not a probability of
the call, and it drifts with the share of the other strain around a cell (optical glow):
calibrated medians fall 0.99 → 0.49 (GFP) and 0.95 → 0.55 (mCherry) from pure to fully
surrounded within 5 µm, although the composite shows single-colour cells there — so a flat 0.9
cut keeps ~95% of bulk cells and ~5% of interface cells, for optical reasons, on both strains.
No FriendChip stage filters on it.

**When to use:** after tracking. **This is the gateway to all the analyses** — every `growth_*`,
single-cell, interaction, and selection analysis reads the lineage CSVs. Nothing downstream runs
without it.

**Which channels.** `lineage.channels` narrows this stage exactly as `tracking.channels` narrows
tracking (empty = the strain channels, Phase only when it is the only one) — lineage also runs once
per channel and reads tracking's output.

**A crop redrawn after segmentation.** Lineage measures each cell on the raw frame through the
position's crop rectangle as it is now, and the masks were cut from the rectangle as it was at
segmentation. When the two sizes differ, the position's job fails with both sizes named ("the crop
was redrawn after segmentation"); segment and track the position again, or restore its crop. The
other positions run.

**Rectangles the stages refuse.** Lineage applies the crop, the stabilisation shift and the
image's turn to every raw frame it measures, so it refuses, by name, a position whose rectangles
overlap or leave the frame, or whose image is turned with no crop rectangle (the turn fills the
empty corners with a mirror of the picture): the job fails before its resume check, so a table an
earlier run built that way is not reported as done, and `verify` lists the position under
`refused`. When the position's own geometry is refused (its own turn, crop and stabilisation
rectangle; a refusal for a sibling chamber's crop or for the frame's size does not count) and
lineage's own record (`_job.json`) shows it built that job's `lineage/` folder, the folder is
removed (its tables and stacks, and the rates table, proximity table and split cuts later stages
derived from them there), whatever geometry it was built under, since the record cannot say which:
the message names the files, so no later stage reads a table of a position lineage refuses, and a
file the removal could not take is named as still there. A folder with no record of lineage's is
kept. The tracking tables, masks and TIFFs are untouched. The other positions run.

**Skipping the cell properties.** `lineage.skip_cell_props` (Pipeline Settings → Tracking &
Lineage → *Skip cell properties*; default `false`) builds the lineage tables without the
per-cell size, shape and intensity columns, which is the slowest part of the stage. Only for
inspecting the tracks themselves: every stage that reads a cell's area or centroid off a lineage
table (`proximity`, `growth_analysis`, `data_quality`, `growth_time_analysis`,
`growth_radius_analysis`, `growth_depth_analysis`, `single_cell_analysis`, `interaction_model`,
`lineage_selection`) refuses such a table before it writes anything: rc=1, naming the table and
`lineage.skip_cell_props`, and its `--verify` fails the same way. It reads the tables on disk, not
the setting, so a growth-rate table an earlier run left beside a rebuilt one does not hide it.
`single-track-movie` refuses it the same way (it scores and draws each track by its area), and so
do `growth_movies` and `growth_radius_movies`, whose colours are the growth rates fitted from the
area. The
webapp's Tracking Viewer still shows the tracks and masks, from the table lineage wrote, and its
**Fill** menu says why there is no size, intensity or growth to colour by.
Turning the setting back off and running lineage again rebuilds the tables (the `lineage` section
is part of the resume record).

**Resuming.** Like segmentation, a position/channel/split that is already built is skipped, from a
`_job.json` written inside its own `lineage/` directory and validated against the files there.
Re-running tracking rebuilds it — the fingerprint reads the per-timepoint tracking tables
themselves, not just their directory, because tracking rewrites them under the same names. Changing
the crop or stabilisation rect rebuilds it too, since both reach the stored raw stack and every
intensity column derived from it. To force a full rebuild, run `friendchip lineage --force`.
Deleting a `lineage/` directory works too, but it also deletes what `growth_analysis` and
`proximity` keep there (`track_output_strack_updated.csv`, `proximity_strack.csv`), which then need
re-running.

**A requested position or channel with no tracking output gets no job.** The stage still finishes
with rc=0 when everything else built, but the stage message names each one with its reason
(`… requested position/channel(s) produced no job: Pos02: no tracking output.`), and so do
`details.requested_without_job` and `details.verification.missing`, so `friendchip status` reads
the run as partial. A channel the sample sheet declares absent at a position, or that was never
acquired there, is not a loss; nor is what `--test` leaves out.

**Which frames.** Lineage builds exactly the frames tracking processed, read from tracking's
manifest — for an unsplit experiment too, so the experiment's frame range is honoured. Every frame keeps
its own slot: a tracked mask that is missing or unreadable **fails** the job, naming the frame,
because the tracking links would otherwise land on the wrong cells; a missing raw TIFF is kept as a
blank frame whose cells get empty (NaN) intensity columns, and the frames are named in the stage
message and in `_job.json` (`raw_invalid_frames`).

### `optical_flow` *(disabled by default)*

```bash
pixi run -e bioio friendchip optical_flow --config <exp>/friendchip_config.json
```

Dense Farneback optical-flow fields between consecutive frames, over the whole frame: the
segmentation masks set the low-speed cut and the biomass the figures average over, and do not
clip the stored field. HDF5 output, with a `_job.json` resume record beside it. Set
`optical_flow.enabled = true` to use it. See [[Analysis Optical Flow]].

**When to use:** an alternative, flow-based way to measure local biomass motion/growth, independent
of the segmentation→track→lineage chain. Most users don't need it.

### `growth_of` *(disabled by default)*

```bash
pixi run -e bioio friendchip growth_of --config <exp>/friendchip_config.json
```

Computes biomass-flux growth rates from the optical-flow fields (single or multi ROI). Requires
`optical_flow` output. See [[Analysis Optical Flow]].

**When to use:** to turn optical-flow fields into growth-rate numbers. Only relevant if you ran
`optical_flow`.
