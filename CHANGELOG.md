# Changelog

All notable changes to FriendChip are documented here.

---

## [Unreleased]

## [1.3.0] — 2026-12-15

### Highlights

- **Crop with a margin of background around a chamber, if you like.** FriendChip now finds the
  chamber's back and side walls in the Phase images, so a margin no longer shifts any result.
- **Depth is measured from the back wall it finds, not from the crop's edge.** Depths move by the
  margin, typically under 2 µm; the depth correlations do not change. Re-run the depth analyses.
- **Partner and own density stop at the chamber's walls.** Background past a wall no longer counts
  as empty chamber, so cells near a wall have their real partner share. A chamber cropped on its
  walls keeps its results; one cropped with a margin needs the analyses re-run from `proximity`.
- **The depth profile leaves out a chamber's bin of fewer than three cells**, so one or two cells
  at the mouth or the wall no longer stretch the axis. The table keeps them.
- **A run may use 75% of the free memory, up from 40%**, so more jobs run at once.
- **The crop page stays put** when you add a chamber or turn the image, and its hints are one line.

### Changed

- **A run may use 75% of the free RAM, up from 40%**. `compute.ram_headroom_frac` now
  defaults to 0.75, still after the 8 GB `ram_reserve_gb`, so RAM-sized stages seat more jobs at
  once: segmentation of an 841-frame movie with 55 GiB free seats four workers instead of two. No
  result changes. A config that already holds a value keeps it; lower it on a shared machine.
- **Depth is anchored on the chamber's back wall, measured from the images, not on the crop's
  edge**. A crop may now run past the back wall, to keep the cells against it: each
  stage that reports depth (`growth_depth_analysis`, `single_cell_analysis`, `interaction_model`,
  `growth_radius_analysis`'s `partner_effect`, `optical_flow`'s depth axes) measures how far, records
  it in `Tiff/<PosNN>/meta/back_wall.json`, and subtracts it. Depths move by that margin, typically
  under 2 µm, on crops drawn against the wall too, so those stages' outputs read stale until they are
  run again. See *Anchoring to the back wall* in the chamber-depth page.
- **Partner and own density leave out a crop's margin past the chamber's walls**. A
  crop drawn with background past the back or side walls counted that background as empty chamber,
  lowering the partner share of every cell near a wall. The side walls are now measured beside the
  back wall, and every density disk (`proximity`, `growth_radius_analysis`) is clipped to the
  measured walls; the opening side never is. A chamber cropped on or inside its walls measures
  exactly as before and its tables stay current; one with a measured margin is measured again from
  `proximity`, and its interface cell-frames can change.

### Fixed

- **The crop page no longer jumps to the bottom** when a chamber is added or removed or the image
  is turned: each outcome is written on its own line. The panel's hints are one line
  each; the detail stays in the help buttons.
- **The depth profile draws a chamber's bin only on `MIN_CELLS_PER_BIN` cell-frames**:
  a bin of one or two cells at the mouth or past the wall set the axis with a ±6 h⁻¹ error bar. The
  table keeps every bin, and the figure counts what it left out.

## [1.2.0] — 2026-12-14

### Highlights

- **One install can serve every account on a workstation.** `install.sh --shared <dir>` puts
  FriendChip in one directory that everyone can run by typing `friendchip`, instead of about 30 GB
  in each home. *Getting Started* has the steps.
- **Only the account that owns a shared install updates it.** For everyone else
  `friendchip self-update` and the update notice name that account.
- **`friendchip self-update` waits for other users too.** It refuses while any account is running
  FriendChip from the install, and says whose run it is.

### Upgrading from 1.1.1

- **Nothing needs re-running**, and no result changes.
- **Your own install works as before.** To switch to a shared one, remove
  `~/.local/bin/friendchip` and then the old install; a `run_pipeline.sh` that names the old one is
  rewritten by `friendchip migrate --config <experiment>/friendchip_config.json`.

### Added

- **One install for every account on a machine**. `install.sh --shared <dir>` puts
  FriendChip, its environments and its own Pixi in one directory that every account can run and only
  its owner can change, so a shared workstation holds one copy of about 30 GB instead of one per
  user. `friendchip batch` and the generated `run_pipeline.sh` work from it, stage reports still
  record the commit, and `friendchip self-update` refuses for anyone but the owner, whom it names.
  `friendchip generate-slurm` does not support a shared install yet. See *Getting Started*.

### Fixed

- **`friendchip self-update` sees another user's running FriendChip** started with
  `python -m friendchip`; it used to miss it.

## [1.1.1] — 2026-12-14

### Highlights

- **The notebooks open in any marimo.** Without `--sandbox`, marimo's install prompt now lists every
  package the notebook needs, `tifffile` for the Spatial tab included. Choose `uv` beside *Install*
  if you installed marimo with uv.
- **A missing package costs only its own tab.** Without the image packages only the Spatial tab of
  `explore.py` is missing, and without `plotly` only the 3D view of the study explorer.
- **The app view says what is missing.** `marimo run` without the needed packages showed a blank
  page; it now names them and how to get them.

### Upgrading from 1.1.0

- **Nothing needs re-running**, and no result changes.
- **Refresh the notebook in each experiment** with
  `friendchip explore --config <experiment>/friendchip_config.json`. It replaces the `explore.py`
  there, so keep a copy under another name if you edited it.

### Fixed

- **The notebooks ask for every package they need**. Opened with `marimo edit` in a
  marimo that has none of FriendChip's libraries, `explore.py` was offered only some of them, and its
  Spatial tab then failed on `tifffile` and said to start over with `--sandbox`. marimo's install
  prompt now lists everything in each notebook's header, `vl-convert-python` under its real name
  (choose `uv` beside *Install* if marimo was installed with uv).
  Without `tifffile`, `pillow` or `wigglystuff` only the Spatial tab is missing, and without `plotly`
  only the study explorer's 3D view. An installed copy changes when it is refreshed
  (`friendchip explore`).

## [1.1.0] — 2026-12-14

### Highlights

- **Start from TIFF files.** `friendchip import-tiffs` sets an experiment up from a folder of
  TIFFs when there is no `.lif` or `.nd2`: it reads position, channel and frame from the file
  names and shows the mapping before it writes anything. Command line only for now.
- **A re-run redoes only what changed.** Growth over time, significance, single-cell, interaction
  model and both movie stages now work split by split and keep the splits that are still current.
- **Disturbed growth windows are labelled.** Frames where most positions jumped at once (a change
  of medium, a knock) are named, and the growth table gives each rate with and without them.
- **Growth across a medium switch, for the same cells.** `friendchip status` sets the cells
  followed across each switch beside all cells.
- **Turn a tilted chip straight** on the Crop / Stab page, and **use your own Omnipose model** or
  size limits from the settings page.
- **One dose-response curve per medium.** `growth-model` fits each level of your grouping factor on
  its own instead of pooling them.
- **`--positions` no longer damages the interface results.** Narrowing `growth_analysis` to a few
  positions made later stages leave the others out of the interface results, or removed those.
- **Clearer refusals.** Repeated frame numbers, stacks in `Tiff/` and growth rates from an earlier
  tracking stop a stage with the reason; they used to give wrong results without a word.

### Upgrading from 1.0.4

- **Segmentation, tracking and lineage are kept.** Nothing needs re-segmenting or re-tracking.
- **The first `friendchip reanalyse` repeats the analyses and movies once in full**, because results
  from 1.0.4 do not say what each split was made from. Until then `friendchip verify` calls them
  stale. From the second run on, unchanged splits are kept.
- **Growth rates do not change.** The demo gives the same rates as 1.0.4.
- **Reporter experiments** (`acquisition.fluorescence_is_expression` on) **need `lineage` again**:
  it now measures a fourth background, and the reporter analyses refuse tables without it.
- **If you ran `growth_analysis --positions ...` with 1.0.4**, run it once without `--positions`,
  then the later stages: their interface results may lack the other positions.
- **With splits declared, `Root (no splits)` can no longer be selected.** It fitted one rate across
  every change of medium.
- **Rebuild a study database** (`friendchip growth-database`) to get one dose-response per level.

### Added

- **`friendchip import-tiffs`: start from TIFF files, with no `.lif` or `.nd2`**.
  It reads the position, channel and frame out of the file names, shows the mapping (`--dry-run`),
  asks for the pixel size and frame interval the files do not carry, then sets the experiment up and
  exports the images like a raw recording's. Your TIFFs are only read. One file per frame, ImageJ
  stacks and OME-TIFF all work, and the wiki has a guide, *Start from TIFF Files*.
- **`growth_analysis` labels the growth windows that hold a shared disturbance**: a
  frame where cell size or background jumped at once in at least half of the positions.
  `track_output_strack_updated.csv` names the frames (`shared_disturbance_frames`), and
  `growth_data.csv` gains the share of such windows and both growth rates without them. No existing
  rate changes. `data_quality` and `friendchip status` count the windows per split and position, and
  the growth-over-time figures shade the frames. A window without a label does not rule out a jolt
  in a single chamber. An experiment analysed before refits its windows once, and the stages that
  read them run again. A disturbance in the `data_quality` verdict now carries its `last_frame`.
- **Each medium-switch candidate in the `data_quality` verdict names the declared switch it
  matches**: `declared_switch`, or null when it matches none.
- **`friendchip status`, in text and `--json`, prints the growth of the cells followed across each
  declared switch.**
- **`data_quality` sets the growth of the cells followed across each declared switch beside every
  cell's (`cohort_rates`)**, one hour before and after, so a change in which cells are
  in the chamber can be told from a change in how they grow. Numbers and counts only, no verdict.
- **Omnipose's model, smallest object and flow check are settings**:
  `segmentation.omnipose.model_phase` and `model_fluorescence` take a built-in network's name or the
  path of a model file you trained, `min_size` and `flow_threshold` take Omnipose's own two numbers,
  in the config and on the Pipeline Settings page. At their defaults nothing re-segments. They apply
  to the channels `segmentation.omnipose.channels` lists, Phase alone by default. A stored model path
  the webapp's computer cannot read is kept by a save and named under the boxes.
- **`explore.py`'s Growth over time tab marks the medium switches and steady stretches
  `data_quality` recorded**. Advisory: they move no split, window or axis, and the
  tab says why when there is nothing to mark.
- **Turn a tilted chip straight on the Crop/Stab page.** **Rotation** turns an
  image up to 10 degrees, rectangles drawn on the turned image, and every stage that crops turns
  its frames the same way (`crop_stabilisation.image_rotation_deg`, per image). 0 changes nothing.
- **The demo dataset runs end to end in CI.** A new public workflow,
  `demo-e2e.yml`, runs every stage on the demo on GitHub-hosted runners (on the CPU, one job
  per environment, the experiment handed on between them) weekly and on every published
  release, then requires every stage's report to read success and each strain's growth rate
  to be within 2% of the recorded one.

### Changed

- **`Root (no splits)` is refused once the experiment declares splits**, in every
  stage that reads a `selected_splits` list, naming the declared splits. It fitted one growth rate
  over the whole movie, across its changes of medium. With no split declared it works as before.
- **`growth_significance` resumes split by split**: a re-run tests again only the
  splits whose rows, gate, levels or settings changed, and keeps the rest. `friendchip plan` counts
  them, and `--force` redoes all. The first run after the update redoes every split once. A lineage
  table the per-cell views cannot read is now named.
- **`growth_movies` renders again only the movies of the split that changed** and
  leaves the others' files untouched. The first run after upgrading renders every movie once, and
  `friendchip verify` calls older ones stale until then. A cell type changed in the sample sheet now
  re-colours the movies, and turning on `unfiltered_movies` no longer renders the growth movies again.
- **`growth_radius_movies` does the same per split**, also once in full after
  upgrading. A changed colour preset or sheet cell type re-colours its movies, and a `--positions`
  run keeps what is recorded of the other positions. `details.movies_resumed_on_a_legacy_record` is
  gone.
- **`friendchip plan` gives the reason either movie stage would refuse to run** instead of counting movies.
- **`interaction_model` refits only the splits whose fits would change**; a current
  split's files are kept untouched, and `friendchip plan` counts both. Output from an earlier
  version is redone once.
- **`single_cell_analysis` redoes only the splits whose outputs would come out different**; a current split's files are kept untouched, and `friendchip plan` counts both.
  Output from an earlier version is redone once.
- **`friendchip single-track-movie` without `--split` searches each declared split on its own on a
  movie tracked as a whole**, instead of scoring and drawing one track across the
  medium switches. A split not cut yet stops it, naming `growth_analysis`.
- **`growth_time_analysis` redoes only the splits whose curves would come out different** and leaves the others' files untouched; the message, `details.splits_reused` and
  `friendchip plan` say which. The first run after upgrading redoes every split once, and `verify`
  calls older outputs stale until then. `--force` redoes everything.
- **Four more stages name a run without splits "the unsplit run", not "root", in their messages**: lineage selection, proximity, growth significance and data quality.
- **`friendchip verify` no longer repeats the notes on declared position exclusions that the run
  already printed**, for the growth analysis, growth-time,
  growth-radius, growth-depth, single-cell, interaction-model and lineage-selection stages.
- **`friendchip batch` no longer restarts a stage whose whole run reads `ok` because a newer
  `--positions` run or array task on another machine never wrote a result**: it
  skips the stage and logs a `NOTE` naming that machine, where the run may still be going.
- **`segmentation` names a channel it had no frames for**, an empty exported folder,
  none in the frame range, or no exported folder at a position where the sheet declares the strain, in its message, its log and `details.channels_without_frames`; it used to pass
  without a word. The return code is unchanged.
- **The coupled-gate log line names its split in `growth_time_analysis` and `single_cell_analysis`**, and `single_cell_analysis` never names an unsplit run 'root';
  `growth_depth_analysis`' stale record for its depth x time maps is written like its split records.
- **`growth_depth_analysis` names an unsplit run "the unsplit run" in its message and its
  verifier's stale records**, and a split `<scope>, split '<token>'`, instead of
  `<scope>/root` and `<scope>/<token>`; the report's details keep their keys.
- **Segmentation names a mask folder it keeps because a symbolic link reaches it**:
  a declared-absent channel's masks, or a red-only position's old evidence folder, left in place
  for that reason are listed in the stage's details (`absent_channel_masks_kept`,
  `orphaned_evidence_dirs_kept`), not only in a log line. Nothing more is removed.
- **Lineage removes a folder built under geometry it now refuses.** When a position
  is refused for its own crop/stabilisation geometry (for example an image turned with no crop), the
  `lineage/` folder an earlier run built under exactly that geometry is removed: the tables, the
  stacks, and the rates, proximity and split-cut files later stages derived there. The removed files
  are named, and any the removal could not take are named as still there. A folder built under other
  settings, and the tracking tables, masks and TIFFs, are kept; fixing the rectangles and re-running
  lineage rebuilds it.
- **`growth-model` fits one experiment per level of its grouping factor too**, when
  `analysis.factors.group_by` binds a factor other than the dose (a medium, an inducer): one
  dose-response per (channel, level), its rows carrying `axis_factor` and `level`, in place of one
  pooled curve; a sample sheet missing that factor for some position is refused by name. The
  warehouse's `v_ic50_across_dates` keeps each level apart (rebuild a database to get it), and
  `study_explore` draws one curve per level. One level, or `group_by` bound to the dose, fits as
  before.
- **`lineage_selection` refuses a level whose tree links fail division validation.**
  Each colony's linked divisions are checked against `segmentations_strack.h5` and judged by
  `single_cell_analysis`'s refusal rule, now one shared helper (no single-cell output changes); a
  refused level keeps its summary row with S_KL / Δ⟨s⟩ blank and no landscape, counted in
  `n_positions_excluded_divisions`, named in the message, `details.division_refused` and the
  figures' caption. New summary columns carry each level's counts, keep fraction and status.
  Earlier lineage_selection outputs read stale until the stage is re-run.
- **`growth-model` fits a study per level of its grouping factor** when the
  members group by another factor than the dose (a medium beside the drug): one dose-response per
  cell type and level, in place of the one curve per cell type, with `axis_factor` / `level`
  columns in `greulich_model_results*.csv`. The
  explore notebook's Greulich panel does the same.
- **The installer and `friendchip self-update` ask to update pixi, uv and marimo.**
  "Update pixi? (recommended) [Y/n]", and the same for uv and marimo when the installer installed
  them (it now records that in `~/.config/friendchip/installed_tools.txt`); Enter means yes. With
  no terminal nothing is asked or updated. An install from before this release is asked about
  pixi only.
- **Dependencies refreshed.** bioio 4.0 (reads of a `.nd2` and a `.lif` unchanged
  pixel for pixel), ty 1.1, xarray 2026.12, polars 2.2, pandas 3.1.2 and conda-forge rebuilds;
  no CUDA, PyTorch, CuPy, HDF5 or matplotlib change.
- **A fourth reporter background, the band.** With
  `acquisition.fluorescence_is_expression` on, `lineage` also writes `background_band_<channel>`:
  per cell, the median of the cell-free pixels inside the chamber at that cell's depth (a band
  `REPORTER_BAND_UM` high), across the whole chamber. The local background takes in a bright
  cluster's own spill and reads a bright cell among bright cells low; the band follows the field
  along the chamber as the local one does, without that. Every reporter view now shows four
  backgrounds side by side, and `movies.channels.<channel>.paint_background` accepts `band`.
  **Reporter experiments need `lineage` again**: until then their reporter analyses refuse the
  older tables, naming the missing column.
- **Segmentation reserves more memory per worker.** A worker of an 811-frame movie
  used about 12% more memory than the per-frame estimate reserved, so the estimate is raised to
  cover it: by 3 to 13% on movies of 40 to 363 frames, and more on longer ones. `segmentation` may
  run one worker fewer at a time; the `effective cap=` line at its start says how many.

### Fixed

- **`growth_analysis --positions` no longer takes the other positions out of the interface results**: it recorded the roles of the positions it ran alone, so the next
  `growth_time_analysis`, `growth_depth_analysis` or `growth_radius_movies` left every other one out
  of `interface_<R>um` without a word; narrowed to a position with no prototroph/auxotroph pair, it
  deleted those folders. The record now covers every position the config selects. Those stages name a
  position a record lacks, and `friendchip verify growth_analysis` says when the growth tables hold
  only the positions of a narrowed run.
- **`friendchip validate` no longer promises frame times from raw files that are not there**: with TIFFs placed by hand it says the constant interval is used.
- **`friendchip configure --init-only` names what it could not read without a raw file**: the positions, the channels, the pixel size and the frame interval.
- **A position whose files repeat a frame number is refused.** Names ending in
  something else (`t001_c1.tif`, `t002_c1.tif`) all read as frame 1: the drift correction was
  switched off, or no strain mask was made, and every stage reported success. `denoising`,
  `segmentation`, `lineage`, `movies`, `data_quality` and the paired optical flow now name the
  position, two of the files and what to rename.
- **A file that holds several images is refused**, with how many it holds. A
  timelapse stack placed under `Tiff/` gave empty masks and a run that reported success.
- **The analysis stages refuse growth rates fitted before `lineage` rebuilt the tracks**, on an unsplit experiment or one tracked once per split, and name
  `growth_analysis` as the stage to re-run. They read another tracking's rates without a word.
- **`growth_movies` fails a position one of whose two label stacks cannot be loaded**, naming the split, the channel and the file. It was drawn as a one-strain movie
  and reported as a success.
- **`data_quality` measures a medium switch with one frame interval throughout**,
  refuses a `time_between_images_min` that is not a number above zero, and says when a switch is too
  close to the start or end of the movie to measure.
- **`segmentation` fails a position whose Phase channel gave no frame when a channel is derived from
  Phase**, naming the folder and the channels lost; it ended as a success.
  `friendchip verify` says the same, and also fails a declared red strain that gave no frame.
- **`explore.py`'s *Growth over time* names a frame interval that is not a number above zero**, where text was a traceback and 0 put every switch at 0 h.
- **A frame interval that is not a number above zero is refused by name in every stage that times its
  growth on it**: some read it as zero minutes or as the 5 min default.
  `friendchip verify` under such a setting leaves the run's report as it was.
  A study's time course gives such a member's untimed positions no hours, and says so.
- **`explore.py` no longer colours or plots the growth rates of an earlier tracking**: after a re-track the fitted table's ids name other cells. Both tabs say to re-run
  `growth_analysis`.
- **`segmentation` says which channel of a position failed and why**, where the
  message read `Pos01: unknown`.
- `friendchip plan` no longer repeats the run's notes on declared exclusions for `growth_analysis`
  and `growth_radius_analysis`.
- **On a plate that images a pair both ways round, `growth_analysis`'s own figures draw each cell
  type of a channel as its own series**, where they pooled the two under one name; a
  swapped position's histogram names its own cells. Other plates' figures are unchanged.
- **`run_growth_model` called from Python refuses a table holding more than one split**, instead of fitting one dose curve over several media.
- **A negative wavelet strength is refused**: it denoised exactly as its positive
  value does, in a folder named for the negative. `friendchip verify denoising` and `plan` now
  refuse every denoising parameter the stage refuses; `verify` used to pass the folder an earlier
  run had left under it.
- **`explore.py` refuses `(unsplit)` in the Individual Tracks and Spatial tabs while splits are
  declared**: the table behind it runs through every medium switch, so one slope
  spanned them. The message names the splits to pick from.
- **After tracking and `lineage` are re-run, the movies, the tracking viewer and
  `single-track-movie` no longer read the growth table fitted to the earlier tracks**: its ids named other cells. The table is named in the log and left on disk; run
  `growth_analysis` for current rates.
- **`segmentation` derives GFP at a declared monoculture whose red channel was exported as an empty
  folder**; the position used to get no GFP masks at return code 0, and `plan` said
  redo every time.
- **`friendchip verify` no longer marks a successful stage as failed when a setting in the config is
  refused**: a true/false key holding `"false"`, an exclusion with no reason, two
  splits that would share a folder, a bad tracking limit. It exits 1, says why, keeps the reason in `Logs/`, and leaves
  the stage's report as it was.
- **`explore.py`'s Radius Correlation tab no longer draws the sweep table of another
  `output_prefix` whose name ends in this one**.
- **On a plate mixing orientations, `explore.py`'s *Box per level* draws a box per cell type**, where it pooled the two a channel carries, and *One position's sliding windows*
  names and colours each chamber's own cell type.
- **`study_explore.py` says a stored fit's level is unknown when the Growth panel does not draw its
  acquisition**, instead of calling it "not grouped".
- **A stage that did not apply is still recorded as skipped after a failed and then a passing
  `friendchip verify`**; `status` no longer asks for it to be re-run because its
  run's details were lost.
- **`segmentation`'s verification no longer reports missing red masks at a co-culture position whose
  GFP folder is empty**, or was never exported where the sheet declares the strain: the run derives neither strain there.
- **The warning about an out-of-date split cut names `friendchip cleanup --config` as well as
  re-running `growth_analysis`**, which never cuts a split
  `growth_analysis.selected_splits` leaves out.
- **`friendchip verify` on `growth_model` no longer repeats the run's notes about
  `growth_analysis.excluded_positions`**, and a quiet read of the sample sheet no
  longer logs the strain registry's lines.
- **A refusal about a channel whose name holds a space names its position once.**
- **A run, plan or render line quoting a refused denoised set names its position once**: `Pos01: Phase: the denoised frames ...`, no longer
  `Pos01: Pos01/Phase: ...` (segmentation, movies, denoising, lineage).
- **`growth_radius_analysis`: a rerun also removes the raw and correlations tables another
  `output_prefix` left in its folder spelt without the scope and split**
  (`<prefix>_raw.csv`), when the file's header is a sweep table's; the current prefix's tables,
  and other files of that shape, are kept.
- **`growth_model`'s verification reads the sample sheet without printing its warnings again**: they were printed once when the stage ran. The fit is drawn under the one
  replicate gate the stage builds and its records name, never a second build per scope and metric.
- **Depth x time maps: each panel labels "not tracked" from its own positions' frames**, so a position or group tracked over fewer frames than the others is labelled
  there rather than left blank; **a group panel reads "in no split" only where a position its
  median rests on was tracked over the whole movie**, never for one the gate left
  out of it.
- **Wiki: every link to a page uses the one title the Home page gives it**, and a
  test catches a second spelling; the whole-movie splits section quotes the stale-cut advice in
  short pieces instead of one unreadable code span.
- **`friendchip plan` no longer says a derived GFP channel must be redone on every run when its
  exported folder holds no frames**: the run skips it, and segmentation's
  verification no longer expects derived masks there.
- **Segmentation no longer fails a declared monoculture over an invalid image angle when its red
  channel was never exported, or was exported as an empty folder, and no source is
  turned**, as with denoised sets;
  such positions re-derive once on the next run, with the same masks.
- **`explore.py`: on a plate mixing orientations, the ridgeline draws one cell type**: its *Cell type* control offers each channel's cell types, as the Dose-response
  tab groups them, and normalising divides each by its own dose-0 mean instead of one pooled over
  both.
- **`study_explore.py`: the half-inhibition-dose panel names an acquisition on one level of a
  grouping factor by that level**, as its curve is, instead of leaving it blank; a
  fit with no level beside levelled ones reads `not grouped`. A curve's level name no longer
  changes with the Normalise toggle.
- **`friendchip cleanup --config` lists, and with `--apply` removes, a stale split cut of a split
  `growth_analysis.selected_splits` leaves out**: every stage refuses such a cut
  and none cuts it again. `friendchip status` names them (`--json`: `left_out_stale_cuts`), and
  the refusal points at the cleanup, not at a hand delete. Neither tracking sweep removes a folder
  reached through a symbolic link anywhere under `Tracking/` (`Tracking/` itself, a position, a
  channel, `lineage/`): it is listed as left, so a scratch copy linked into a real experiment
  cannot delete in the real tree.
- **`friendchip cleanup --config` never removes a no-strain channel's masks, TIFFs or denoised
  copies reached through a symbolic link** (a linked `Segmentation_masks/`, Tiff
  folder, `Denoised_images/`, set, position or channel): it lists them as left. Segmentation's own
  mask removal refuses a linked tree too.
- **A position number a float column wrote (`"2.0"`) reads as that position**,
  where it read as position 0; `"1.5"` names no position.
- **`data_quality`'s whole-movie switch job is admitted by the size of the tables it reads**, not a fixed 512 MiB, so a long movie's jobs no longer run several at once on a
  budget none of them keeps.
- **The movies preview refuses what the render refuses**, and the range sampling of
  a percentile display range measures each position as the render does: a crop past
  the frame, or a stale denoised set, is no longer sampled.
- **A refusal line names its position once** in segmentation, denoising, movies and
  lineage, not `Pos01: Pos01: ...`.
- **study_explore: a stored dose curve of an acquisition on one level of its grouping factor is
  named by that level**, not "not grouped"; no plotted number changes.
- **explore: the ridgeline's Normalise divides by the zero-dose mean** of each
  channel within each grouping level when a dose is bound to another factor, as the Dose-response
  tab does, and is refused where that tab refuses.
- **explore: a split declared outside the tracked span says to re-run tracking and lineage**, and a cut made before its split was moved is no longer read as current.
- **Study explorers name the dose-0 mean a normalised view divides by**, not a
  "level-0 mean".
- **`growth_radius_analysis` removes the sweep's raw and correlations tables another
  `output_prefix` left** in the same split's folder, so the warehouse no longer reads
  them beside the current ones; the current prefix's tables are kept.
- **Depth x time maps label each panel's gaps from its own positions.** On a tree
  re-tracked over the whole movie at only some positions, a position still tracked per split no
  longer reads "in no split" beside one tracked over the whole movie; it reads "not tracked".
- **An unsplit experiment's depth and interaction-model logs say "the unsplit run"**
  instead of split 'root', in the gate lines and in the interaction model's verify messages.

- **A `crop_stab_denoised` movie refuses a denoised set cut under other rectangles.**
  A position whose denoised frames were cut under other crop/stabilisation rectangles (or another
  turn) than the config holds now is refused by name ("run denoising again") in the run, the
  multipanel grid, the preview and the display-range sampling, as segmentation refuses it; the
  movie output check names such a refusal and an [INV-06] one.
- **`friendchip batch` reads a stage as `friendchip status` does**, with its
  `--positions` runs: a later `--positions` run that failed or was killed makes the stage run again
  instead of being skipped, and a stage run only per position is skipped when it reads ok over the
  selected positions. Before a large batch, `friendchip status` shows which stages will run again.
- **data_quality: on a tree tracked over the whole movie, the medium-switch check reads the movie's
  own table**, so a declared switch between two splits is checked instead of reading
  'not tracked after the switch'; the depth x time maps label that gap 'in no split'.
- **A split declared outside the frames the movie was tracked over tells every reader to re-run
  tracking and lineage**, instead of 'not cut yet: run growth_analysis', which
  growth_analysis then refused.
- **A refused image angle names its position once in the crop/stab refusal**, a
  chamber beside its image; a malformed whole-movie layout record is named once per run.
- **The warehouse names the commit behind growth_analysis from the re-runs** when
  every selected position was re-run after the whole run.
- **`plan`: segmentation counts a channel the sample sheet declares absent at a refused position as
  a skip, not a redo.**
- **`friendchip verify growth_model` reads a fit drawn before an exclusion, threshold or grouping
  change as stale.** Each `_job.json`, `_growth_model_run.json` and
  `_growth_model_skipped.json` now records the replicate gate (threshold, declared exclusions, the
  coupled gate when armed) and the factor bindings; records written before this read as current.
- **Wiki: the Data Quality, Single-Cell Physiology, Lineage Selection and Growth Model pages, and
  the `growth-model`, `explore` and `movies` / `single-track-movie` command pages, open with what to do, how to read each
  figure, how to interpret it and the next step**; the method and full reference
  follow.
- **explore: the Greulich fit groups a plate mixing orientations by cell type, as growth_model does**, `factors.csv` joins on the position number (`1` meets `Pos01`), and
  study_explore names each grouping level on the half-inhibition-dose panel.
- **study_explore: a grouping factor spelt like the dose (case, the default dose's aliases) is read
  as the dose, not as a level within it.**
- **study_explore: the canvas names each acquisition it can offer no trace, with the reason.**
- **lineage_selection: an unsplit run's gate log lines and verify say "the unsplit run", not split
  'root'**; the refusal when no group can be estimated states the colony floor it
  applied.
- **growth_radius_analysis removes an interaction-range table left under another `output_prefix`**, so interaction_model reads the current one.
- **Webapp: Remove chamber drops a folded chamber's own exclusion line, naming its reason, when the
  selection left does not list its image**; every stage and the next save would have
  refused it. The Bio2TIFF run status line shows a refused Test or Start instead of "Extraction has
  not started".

- **study_explore: the Custom comparison canvas draws each acquisition on the dose it binds**, titled by that factor, a grouping level apart from the dose as its own trace
  normalised by its own dose-0 mean; traces that share no dose are drawn by level with the reason
  said; Normalise now divides canvas traces on an unsplit study.
- **`friendchip status` judges a movie's reads of lineage and growth_analysis by what the movie on
  disk painted per cell**, which `movies` now records in its report
  (`details.cell_painted_channels`); a paint switched after the render, or a cell paint the movie
  refused and drew as the image, no longer mis-flags it. A report from before this reads the config
  as before.
- **study_explore: the Growth panel draws, normalises and overlays the Greulich curve on the dose an
  acquisition binds (`analysis.factors.dose`), one line per grouping level**, and
  names why when the selection's doses cannot share one axis; a database built before
  `experiments.dose_factor` is drawn as before, with a note.
- **explore: the dose tab does not count a declared-excluded position among the grouping levels, as
  growth_model does not**; the Lineage Selection refusal note no longer names one
  cause, the stage's own reason says which.
- **`friendchip status` no longer asks you to re-run a stage that skipped under an older version and
  was verified since**; it stops judging a whole-stage report once every selected
  position has been re-run with `--positions`; and `friendchip growth-database` records the commit
  of a stage run only as `--positions` shards, or none when the shards and the whole run came from
  different commits.
- **growth_depth_analysis and data_quality's steady-state check decide whether a depth x time value
  is a reporter's from one rule**, so the exit speed can never take a reporter's
  exclusion footnote or tolerance; the stage pages name the inputs and the retired montage strip
  name that no output glob covers.
- **Wiki: growth-significance-multi's exit-1 list says what the code refuses**:
  acquisitions that share no split; split schemes that merely differ are analysed split by split,
  exit 0.
- **`friendchip verify`: a stage that failed only on refused positions names them**
  (`N job(s) refused, first: …`), and a stage with nothing to do (a declared monoculture, no
  channel to denoise) reads `Verification passed — nothing to verify (<reason>)` instead of
  `0 output file(s) present`.
- **Lineage: a position refused for its own crop/stabilisation geometry has its `lineage/` folder
  removed whatever geometry an earlier run built it under**, as long as lineage's
  own record is in the folder (a turn changed from 2 to 3 degrees, still with no crop, used to keep
  it); a folder built before the geometry went wrong goes too, and fixing the rectangles and
  re-running lineage rebuilds it, so a rerun can delete these files. Files are named as before.
- **Webapp: Remove chamber drops an image's exclusion line when the removed chamber was the last
  selected one it covered, and says so with its reason**; before, every stage and
  the next Pipeline Settings save refused that line.
- **Webapp: POST /api/generate-slurm with a `slurm` field that is not an object is refused with a
  400 saying so**, instead of a server error.
- **Webapp: a Bio2TIFF Test request refused before it starts shows the refusal's words on the page,
  not raw JSON.**
- **growth_model: each split directory's `_job.json` records the factors `group_by` and `dose`
  resolved to**, and `friendchip verify` calls a fit stale once the config binds
  others; records from earlier versions read as current.
- **lineage_selection names a refused or unvalidated level of an unsplit experiment by channel and
  level only, no longer "root GFP 10"; growth-database types the `lineage_selection`
  table's `division_metrics_status` / `division_status_reason` as text on every build** (NULL for a
  summary from before the verdict), so a warehouse whose every level passed can be queried on the
  reason.
- **Docs: the lineage_selection and data_quality `--test` reductions are named by their module
  constants**; `_TEST_MIN_TRACKS_PER_GROUP` (4) is new and tabled on the Lineage
  Selection page.
- **explore.py's dose–response tab fits the factor bound to `analysis.factors.dose`**,
  one curve per level of a different grouping factor, as `growth_model` does, and names why when it
  cannot; it used to fit the grouping axis as if it were the dose.
- **explore.py's Lineage Selection tab names the levels whose division links were refused or could
  not be validated**, with the stage's reason; a refused level no longer vanishes
  from the chart unexplained.
- **Segmentation and denoising verification list a position whose crop/stabilisation rectangles the
  run refuses under `refused`, and fail**; segmentation refuses such a position
  before segmenting any of its channels, and `plan` counts it as refused. The movie summary names
  each position that failed, and a raw-file movie checks its rectangles against the raw file's
  frame size when there is no Tiff export.
- **With `segmentation.use_denoised`, a position whose denoised frames were cut under other
  crop/stabilisation rectangles or another turn than the config now holds is refused by name**, re-run denoising, rather than segmented in the old coordinates; `plan` and
  `verify` say the same.
- **`friendchip plan` no longer reports an unrelated error in segmentation's derivation step as a
  refused position.**
- **Webapp: a request body that is a list, string or number is refused with a 400 that says so** on every endpoint, instead of a 500; nothing is saved.
- **Webapp: the splits table and the Movies tab send frame numbers as typed**, so a
  fraction such as 12.5 is named by the save instead of being stored as 12.
- **growth_model: the second-fit (biomass-weighted) panel's legend no longer covers its IC50\*
  comparison box**; with many curves it moves to the right of the panel.
- **growth_model: a position declared in `growth_analysis.excluded_positions` no longer counts when
  one experiment's dose-response is split by its grouping factor**: a blank level on
  it is no longer a refusal, and a level only it carries adds no curve.
- **`segmentation.use_denoised` refuses a denoised set an earlier run wrote with NL-means fast mode
  on from a quoted `"false"`**, proven by denoising's records, until denoising
  removes it.
- **The RAM reserve warning names the bound a value missed**, and the webapp's GPU
  memory headroom box takes the runner's range, 0 to under 1 (0.999), not 0 to 0.9.
- **growth_radius_analysis: a declared monoculture skips at rc=0 even with no `Tracking/` folder**, as its verification already said; the skip is decided from the declaration
  before any tracking output is read.
- **growth_radius_analysis verification and the study explorer's Dunnett tab read a split folder
  that is a symbolic link** instead of calling it missing.
- **`friendchip status` judges declared and reporter exclusions and the coupled gate on every report
  on record for a stage**, `--positions` runs included: a stage run over
  `--positions` only was never judged, and a later `--positions` run's declaration went unread.
- **`friendchip status` no longer names a stage whose report holds no details**, a
  does-not-apply skip from before skips recorded themselves, as having run under another
  declaration or before the coupled gate.
- **`friendchip status` flags a cell-painting movie against lineage and growth_analysis only when a
  channel the movie draws paints its cells**, not for a `paint: cell` left on an
  unselected channel's entry.
- **growth_model: with many curves the fit figure's legend moves off the panel**
  instead of covering the parameter boxes; `unified_explore`'s dose-response legend shows a
  per-level group's full name.
- **growth_significance_multi: a cell type whose role is not declared is drawn in its fluorophore's
  colour**, as growth_model and unified_explore draw it, not in a role's colour.
- **A turned image with no crop is refused wherever the turn is applied.**
  lineage, data_quality (L2b, montage Phase row) and the multipanel and raw-file (`lif`) movies
  refuse, by name, an image turned with no crop rectangle (and rectangles that overlap or leave the
  frame), where they read or drew its mirrored corners; lineage refuses it before deciding a job
  is done, and its verify lists it under `refused`. A bad hand-edited angle refuses the raw-file
  movie by name before the file is opened. `lif_no_crop_stab` movies are no longer
  turned, as the raw TIFF movie is not. A rerun changes these outputs for such a position.
- **movies: a multipanel panel with no frame in the movie's range is named once**,
  in the summary and `details.multipanel_blank_slots`, instead of a log line said twice on a retry.
- **movies: with no `multipanel_assignments`, a selected position with no frames is named as
  left out of the grid**, in `details.multipanel_blank_slots` with `slot` empty.
- **Remove chamber keeps the folded chamber's own exclusion reason.** When the
  chamber folded back into its image has its own exclusion line, its reason is kept under the
  image's name; the image's own line goes and the message names its reason (it used to drop the
  chamber's line instead).
- **A frame number must be whole in a Pipeline Settings save.** A movies
  timelapse label's start frame, or a splits row's start frame or End, that is not a whole number
  (12.5, true, an infinity) is no longer cut or turned into frame 1: the label is dropped or the
  row not saved, and the save says so; a splits End that is not a number is now named and its row
  not saved, where it became an open end. The Work-locally endpoints refuse a request body that is
  not a JSON object with a clear message instead of a server error.
- **A declared exclusion naming an image cut into chambers covers every selected chamber of it,
  now or later.** A Pipeline Settings save keeps the image's line as typed, Add
  chamber no longer copies it, and every stage hands it to the chambers `positions.selected`
  selects, so a chamber ticked later is excluded with the image's reason without saving again. An
  unselected chamber is never refused by a name you did not type; an image none of whose chambers
  is selected, or a line with no reason, is refused by the image's own name. Chamber lines an
  earlier save wrote are kept.
- **A cell type with no declared role is drawn in its fluorophore's colour**
  by `growth-model` on a study and the explore notebook, never in the colour the preset gives a role.
- **A turned image with no crop rectangle is refused by name** in denoising,
  segmentation, paired optical flow and movies: the turn fills the frame's empty corners with a
  mirror of the picture. Draw a crop on the Crop / Stab page.
- **A hand-edited crop/stab turn angle that is not a number within the limit refuses only its
  position**, by name, instead of stopping the stage before it starts.
- **`growth_radius_analysis` verification no longer fails a declared monoculture**;
  it mirrors the run's skip.
- **`growth_depth_analysis` says which exit-speed rows it does not write** for a
  split with no depth table.
- **`single_cell_analysis` verify no longer reports a split's reporter files missing when that
  split's rows are all declared out or below the sparse gate.** Each split's
  `_job.json` records the reporter files its rows owe (`reporter_views`), which verify asks for.
- **`friendchip status` no longer asks to re-run the partner-proximity analysis on a declared
  monoculture.** Its skip is recorded as a skip (`details.skipped`, reason
  `monoculture`), and a report with no details is not read as one holding only a verification.
- **`friendchip status` judges a movie against `lineage` and `growth_analysis` only when a movie
  channel paints its cells.** With `movies.channels.<ch>.paint: cell` a later run
  of either flags the movie stale; an image movie is judged against `bio2tiff` and `denoising` only.
- **Webapp: Copy results back and Finish working locally refuse a selection that is not a list of
  names**, naming the value, before anything is copied.
- **Webapp saves say what they changed silently.** A Pipeline Settings number that
  is not a number, a Movies display bound that is not a number, and a dropped timelapse label are
  named on the save's line; a non-finite display bound is refused; the multipanel grid boxes no
  longer state a ceiling of 10.
- **Webapp: the Config health banner says what reads a quoted notification switch.**
  The notification senders warn and read it as off (`smtp_starttls` as on); the stages never
  refuse it. An image exclusion with no reason is refused by the image's own name.
- **`growth_significance` results from a `--positions` run no longer pass a full verify.** Each scope's `significance/` folder now holds a run record,
  `_significance_run.json`: the growth table it read and, when narrowed, the positions.
  `friendchip verify` and `friendchip status` read a folder written from other positions, or
  from a table that has changed since, as stale. Before, a narrowed run's results passed the
  verify of the full config.
- **Figure fixes in the radius and interaction analyses.** The
  `partner_effect_<R>um` panels follow the declared split order (they were alphabetical); the
  ℓ_s cross-check's level labels no longer print over one another and its "not comparable" entry
  names the cell type; the partner-growth hexbin's title names a numeric level by the axis label
  ("Antibiotic (µM): 12", not the factor's column name), and its legend is opaque, so a bin behind
  it no longer reads as an unlabelled entry.

## [1.0.4] — 2026-12-01

### Highlights

- **`friendchip --help` is readable**: the commands in groups, one plain line each, the stages in
  pipeline order.
- **No pixi banner**: the installed `friendchip` command prints only FriendChip's own output.
- **`friendchip self-update` now also updates the `friendchip` command itself**, from this
  release on. Coming from 1.0.3 or earlier, run the installer once more after updating (or
  `bash <your install>/install.sh --launcher-only`).
- **No change to the pipeline.** Outputs, commands and settings are as in 1.0.3.

### Changed

- **`friendchip --help` lists the commands in groups, one plain line each**, in pipeline order
  for the stages, in place of every command name run together on one line; each command's own
  `--help` is unchanged.
- **The installed `friendchip` launcher no longer prints pixi's task banner** before the output
  (it runs `pixi run -q`).
- **`friendchip self-update` rewrites the launcher after a move** when
  `~/.local/bin/friendchip` names the install it updated, with the release's own
  `install.sh --launcher-only` (new); a launcher for another install, or none, is left alone, and
  a failed rewrite only warns. The update that brings this in runs the previous release's
  self-update, so the launcher it leaves is rewritten from the next update on.

### Added

- **The README opens with a growth movie of the demo co-culture**: every cell
  outlined, the two strains in their colours, each cell brighter the faster it grows, rendered
  by `growth_movies` from the example dataset.

### Fixed

- **`friendchip status` no longer blames a stage's report on the coupled gate when the report
  only lost its run's details.** A verification that failed after a run, then one
  that passed, leaves a report holding only that verification; `status` now names such stages
  as having lost their details, in their own warning (`--json`: `details_lost`), and asks for
  the same re-run, instead of saying they ran before the coupled replicate gate existed.
- **`growth_time_analysis` verification lists nothing missing when its outputs are only stale**; it used to report one phantom missing file beside the stale records.
- **Wording that lagged two earlier fixes:** the webapp's Movies grid labels a slot
  naming an image since cut into chambers "drawn uncut" (it is, not blank), and the explore
  notebook names a split `growth_analysis.selected_splits` leaves out as skipped, as the stages
  do, instead of "not cut yet".
- **The Movies page's grid rows and columns rows** say that a blank box chooses the grid from the
  number of panels, and that the webapp saves a typed 0 as 1.

### Upgrading from 1.0.3

- After `friendchip self-update`, run `bash <your install>/install.sh --launcher-only` once (the
  installer's default install is `~/.local/share/friendchip`), or the installer again.

## [1.0.3] — 2026-12-01

### Highlights

- **Two internal references are gone from the code's documentation**: an internal tracker
  reference and a folder name from the maintainers' storage, which an older check missed.
- **One documentation example** now uses the wiki's placeholder names.
- **No change to the pipeline.** Outputs, commands and settings are as in 1.0.2.

### Fixed

- **The release's leak check catches a tracker id glued to a word by an underscore**, which it
  missed before.

## [1.0.2] — 2026-12-01

### Highlights

- **The Image Analysis Applet's author is credited where you first look.** The README's opening
  and the wiki's home page name Abhishek Vaidyanathan, whose Applet FriendChip builds on.
- **The Zenodo record lists him as a contributor** from this release on.
- **No change to the pipeline.** Outputs, commands and settings are as in 1.0.1.

### Changed

- **`.zenodo.json` describes the Zenodo record of each release**: title, creator,
  licence, keywords, the example dataset as a supplement, and the Applet's author as a
  contributor, which `CITATION.cff` has no field for.

## [1.0.1] — 2026-12-01

### Highlights

- **FriendChip has a working DOI.** Every release is archived on Zenodo; cite
  https://doi.org/10.5281/zenodo.24727731, which always resolves to the latest version.
- **The example dataset is citable on its own**: https://doi.org/10.5281/zenodo.22143075.
- **No change to the pipeline.** Outputs, commands and settings are as in 1.0.0; updating
  only refreshes the citation.

### Fixed

- **The DOI in `CITATION.cff` and the README badge resolves.** 1.0.0 named a DOI
  that was reserved for the code and never published; it now names the release archive's
  concept DOI, and the reserved DOI is the example dataset's (`examples/README.md`).

## [1.0.0] — 2026-12-01

### Highlights

- **First public release.** FriendChip turns a microfluidic timelapse of bacteria (`.lif` or
  `.nd2`) into single-cell growth rates: it exports the frames, stabilises and crops each chamber,
  segments and tracks the cells, rebuilds their lineages and measures how fast each cell grew and
  where in the chamber.
- **One config per experiment.** The webapp (`friendchip configure`) writes it, a generated script
  runs every stage in order, and every output lands beside the raw data.
- **Sized to your machine.** Segmentation (Omnipose) and tracking run on an NVIDIA GPU when there
  is one and on the CPU when there is not; each stage measures the free memory and cores first.
- **Monocultures and co-cultures.** With two strains, each cell's growth is read against how much
  of the partner strain is around it, over the whole chamber and at the interface, each scope in
  its own folder and each medium period analysed on its own.
- **Grouped by your sample sheet.** Statistics, dose-response fits and figures group by whatever
  varies across positions (a dose, a medium, a strain pairing), and every experiment gets a
  data-quality verdict and a montage of its cells to look at.
- **Across experiments.** `friendchip study` names the experiments that belong together;
  `aggregate` and `growth-database` pool them, and `explore` installs marimo notebooks to read
  them.
- **Three pixi environments** (`bioio`, `omnipose`, `tracking`) on Linux and macOS (Apple Silicon);
  `pixi run -e bioio smoke` checks an install.

This is the first release published here. The wiki documents every stage, command and setting.

[Unreleased]: https://github.com/cxen/FriendChip/compare/v1.3.0...HEAD
[1.3.0]: https://github.com/cxen/FriendChip/compare/v1.2.0...v1.3.0
[1.2.0]: https://github.com/cxen/FriendChip/compare/v1.1.1...v1.2.0
[1.1.1]: https://github.com/cxen/FriendChip/compare/v1.1.0...v1.1.1
[1.1.0]: https://github.com/cxen/FriendChip/compare/v1.0.4...v1.1.0
[1.0.4]: https://github.com/cxen/FriendChip/compare/v1.0.3...v1.0.4
[1.0.3]: https://github.com/cxen/FriendChip/compare/v1.0.2...v1.0.3
[1.0.2]: https://github.com/cxen/FriendChip/compare/v1.0.1...v1.0.2
[1.0.1]: https://github.com/cxen/FriendChip/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/cxen/FriendChip/releases/tag/v1.0.0
