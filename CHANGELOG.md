# Changelog

All notable changes to FriendChip are documented here.

---

## [Unreleased]

## [1.10.0] — 2027-01-02

### Highlights

- **A second speed release: results are the same.** Every table, mask, figure and movie was compared
  byte for byte with 1.9.0, on the demo and on a real experiment.
- **The analysis stages of an 8-chamber experiment took a third less time**, 759 s against 1,134 s.
- **`growth_time_analysis` is five times faster** (252 s → 50 s): it draws its figures in worker
  processes.
- **One file changes: `tracking_strack.h5` is larger and faster.** Lineage stores the Phase images
  uncompressed. The values are the same.
- **A segmentation worker needs about 1.5 GiB less memory on a long movie**, so more positions are
  segmented at once.
- **`friendchip cleanup --outlines` removes the outline files** that versions before 1.9.0 left beside
  the masks.

### Upgrading from 1.9.0

- **Nothing has to be run again.** Masks, tracking tables and lineage outputs made by 1.8.0 or 1.9.0
  read as current: on four experiments `friendchip plan` skipped every segmentation, tracking and
  lineage job.
- **Lineage stacks written by 1.9.0 stay valid** and are not rewritten. Only a stack that lineage
  builds from now on is stored the new way.
- **The `tracking` environment gains `numba`.** `friendchip self-update` installs it. Without `numba`
  the earlier code runs, as before.
- **A GPU run of `interaction_model` holds about 0.7 GB more GPU memory** at its peak.
- **The nine stages that keep an unchanged split** (`growth_time_analysis`, `growth_significance`,
  `single_cell_analysis`, `interaction_model`, `growth_movies`, `growth_radius_movies`,
  `growth_radius_analysis`, `growth_depth_analysis`, `lineage_selection`) write the same outputs.

### Changed

- **Lineage stores the Phase images in `tracking_strack.h5` uncompressed.** A 600-frame
  stack is written about 7 s sooner, read about 1.4 s sooner, and is about 150 MB larger. Labels
  stay compressed.
- **`growth_time_analysis` draws its figures in worker processes**, one dispatch per
  split: 252 s → 50 s on an 8-chamber experiment. Every figure is the same file; a split with few
  figures is drawn as before.
- **`growth_radius_analysis` counts its rings with compiled code**: 392 s → 276 s on the
  same experiment. Without `numba` the earlier code runs.
- **`interaction_model` is faster on the GPU**: 91 s → 66 s. A group's matrices go to
  the card once, where they went once per call.
- **`data_quality` (50 s → 38 s), `growth_analysis` (68 s → 59 s) and `single_cell_analysis`
  (88 s → 79 s) are faster.** The growth fit handles a table's windows in one pass.
- **Lineage builds a position faster**: 32 s → 22 s for one 865-frame position.
- **The contrast stretch and movie frames are three to four times faster per frame on 16-bit images.** The division check of `single_cell_analysis` is about 1.8 times faster.
- **A segmentation worker needs about 1.5 GiB less memory on a long movie**, so more
  workers fit. Omnipose is given 32 frames a call, and the arrays it returns beside each mask are
  dropped.
- **Segmentation reads its frames and writes its masks on a few threads.** On a local
  disk the stage took the same time (670 s, 663 s); on a network share it is not yet timed.
- **Segmentation derives its masks with lookup tables.** The masks and both identity
  records are the same.

### Added

- **`friendchip cleanup --config <config> --outlines` removes the outline files older versions left
  beside the masks.** It only lists without `--apply`, keeps an outline file that has no
  mask and any `_outlines.jpeg`, and refuses during a run.

### Fixed

- `friendchip verify accessory_masks` counts the binary masks it checked. Its pass message said
  "0 output file(s) present and non-empty" whatever was on disk.

## [1.9.0] — 2027-01-01

### Highlights

- **A speed release: no result changes.** Every table, mask and figure comes out as in 1.8.0.
- **Segmentation writes half as many files.** It no longer saves an outline image beside every mask;
  the one stage that used them computes the outline from the mask.
- **Partner and own densities are counted about five times faster** (`proximity`,
  `growth_radius_analysis`).
- **`data_quality` and `single_cell_analysis` read their tables several times faster.**
- **New lineage stacks open a few frames without reading the whole movie**, which matters most on a
  network share.

### Upgrading from 1.8.0

- **Nothing has to be run again.** Masks, tracks and analyses made by 1.8.0 stay current.
- **The `bioio` environment gains `numba`.** `friendchip self-update` installs it.
- **The nine stages that keep an unchanged split** (`growth_time_analysis`, `growth_significance`,
  `single_cell_analysis`, `interaction_model`, `growth_movies`, `growth_radius_movies`,
  `growth_radius_analysis`, `growth_depth_analysis`, `lineage_selection`) did not change.
- **Outline files are no longer used.** A `_cp_outlines.tif` on disk is never read or asked for and
  can be deleted. Existing shadow masks stay valid; run `accessory_masks` once after deleting outlines,
  and it writes identical ones.
- **`optical_flow.mask_types: outlines` is refused.** Use `cp_masks`, `binary` or `shadow`.
- **Every mask gets a shadow mask**, also one that had no outline file beside it.

### Changed

- **The counting step behind partner and own densities is about five times faster**, with the same
  numbers (`proximity`, `growth_radius_analysis`). The `bioio` environment gains `numba` for it; without
  `numba` the earlier code runs.
- **Segmentation writes no `_cp_outlines.tif`**, which halves the files it writes and every mask
  folder's listing. `accessory_masks` computes each outline from the mask and writes the same shadow
  masks.
- **A sample of frames reads faster from a lineage stack.** New `tracking_strack.h5`
  and `segmentations_strack.h5` files hold one frame per chunk: same values, about 2% larger.
  Stacks already written are read as before.
- **`data_quality` recomputes growth rates about ten times faster.** The check reads
  each column once per table where it built a table per track. Rates, counts and flags are unchanged.
- **`single_cell_analysis` reads its tables several times faster.** Each track's
  measures come from columns read as numbers once per table. Every output value is unchanged.


## [1.8.0] — 2026-12-31

### Highlights

- **A new default tracker, PackTrack.** It reads from the Phase images how the packed cells moved, and
  links each cell to where that motion took it. Fast cells near the chamber opening are followed far
  better than before.
- **Growth rates of fast-growing cells rise.** On two whole experiments the drug-free prototroph read
  about 7% higher; slow cells, and the auxotroph's results, did not move.
- **The earlier tracker stays available** as `tracking.method: strack`, with unchanged results.
- **`lineage` is up to three times faster**, with the same tables.
- **Tracking no longer needs a GPU** with PackTrack.

### Upgrading from 1.7.0

- **Tracking is done again with PackTrack** on any experiment whose config does not name
  `tracking.method`, and every later stage follows. To keep an experiment on the earlier tracker, set
  `tracking.method` to `strack` before running.
- **PackTrack needs the Phase TIFFs** of every tracked frame. A position without them is refused by
  name.
- **The nine stages that keep an unchanged split** (`growth_time_analysis`, `growth_significance`,
  `single_cell_analysis`, `interaction_model`, `growth_movies`, `growth_radius_movies`,
  `growth_radius_analysis`, `growth_depth_analysis`, `lineage_selection`) did not change. After an
  experiment is tracked again, run them with `--force`, so that no split is kept from the earlier tracks.
- **The demo's growth rates moved** with the tracker: Green 0.261 to 0.283 per hour, Red 0.098 to 0.100.

### Added

- **PackTrack, a second tracking method, now the default.** `tracking.method: packtrack` links cells by
  the motion in the Phase images and solves each frame as a whole. `strack` selects the earlier method.

### Changed

- **`lineage` is up to three times faster**, with the same tables. Perimeter and solidity are measured on the whole
  image at once, and the table is held in memory between steps.
- **The division check follows a moving mother** on PackTrack's tracks: daughters count at her place or
  where the images say she went.

## [1.7.0] — 2026-12-26

### Highlights

- **Train Omnipose on your own corrections.** Correct a few frames in the webapp, train from the
  built-in model, and compare both models on corrections kept out of the training. Nothing changes until
  you choose the new model.
- **A Segmentation Workbench.** The Omnipose settings, the one-frame preview, the corrections and the
  training are in one place under Utilities. The preview shows the border cells, which a run leaves out
  on purpose.
- **A brightfield model.** `bact_bf_omni` (Lo et al. 2024) can be chosen as the Phase model, and
  FriendChip downloads it. Its licence is CC BY-NC 4.0.
- **Reporter experiments in small, packed chambers.** The band background is now measured for every
  cell there; most had none.

### Upgrading from 1.6.0

- **What the nine stages that keep an unchanged split do after this upgrade** (`friendchip status`
  names their kept splits):

  | Stage | What changed | What to do |
  |---|---|---|
  | `growth_time_analysis` | nothing | nothing |
  | `growth_significance` | nothing | nothing |
  | `single_cell_analysis` | nothing | nothing |
  | `interaction_model` | nothing | nothing |
  | `growth_movies` | nothing | nothing |
  | `growth_radius_movies` | nothing | nothing |
  | `growth_radius_analysis` | nothing | nothing |
  | `growth_depth_analysis` | nothing | nothing |
  | `lineage_selection` | nothing | nothing |

- **No mask, growth rate, test or fit changed.** An experiment is not segmented again.
- **A reporter experiment is the exception**: the next `lineage` run measures its tables
  again, and the next run of each analysis that reads them redoes it, without `--force`.

### Added

- **Train Omnipose on your corrected masks** in the webapp, from the built-in model. A picture and a table
  compare both models on corrections held out of the training; nothing changes until you choose the new one.
- **A Segmentation Workbench** under Utilities holds the Omnipose settings, the preview, the corrections and
  the training. The preview shows in blue the border cells, which are not segmented on purpose.
- **A brightfield model, `bact_bf_omni`** (Lo et al. 2024), can be chosen as the Phase model. It is downloaded
  from Zenodo in its latest version; its licence is CC BY-NC 4.0.
- **Number boxes keep to their range**: a value typed past the largest allowed one snaps back to it.
- **`pixi run -e omnipose check-training`**: checks, after a change to that environment, that training keeps
  the cells.

### Changed

- **The picture comparing two models says why its piece was chosen** and marks in red the cells that match
  none of yours. **Applies to** is now **Use these settings on**.

### Fixed

- **Reporter experiments: the band background is measured in small, packed chambers** too, where most cells
  had none. Values measured before stay the same. The next `lineage` run measures these experiments' tables
  again.

## [1.6.0] — 2026-12-25

### Highlights

- **It works with NVIDIA drivers from 535.** Earlier releases refused to segment on drivers older than
  about 580, and to start at all on ones older than about 570.
- **Co-cultures where one strain has no fluorescence.** Turn on one setting and name that strain
  without a colour in the sample sheet: its cells are those the labelled strain's colour does not mark.
- **Try segmentation settings on one frame.** The webapp shows the result beside the saved mask, and
  you can correct a frame's cells by hand to collect training examples. Your masks do not change.
- **The interaction range is measured from each cell's outline**, as Dal Co et al. (2020) do. The
  earlier number stays beside it under its own name.
- **See what happened at each medium switch:** cell size, growth and tracking around it, as numbers
  and figures.
- **Shorter re-runs and a smaller install.** Three more analyses redo only the splits that changed,
  and the Linux segmentation environment is 6.4 GB smaller.
- **Growth histograms without false dips**, exports that resume after a crash, and webapp settings
  that are saved as you typed them.

### Upgrading from 1.5.1

- **What the nine stages that keep an unchanged split do after this upgrade** (`friendchip status`
  names their kept splits):

  | Stage | What changed | What to do |
  |---|---|---|
  | `growth_radius_analysis` | the interaction range from the cell's outline: columns, a profile table and a figure | nothing: the next run redoes every split once |
  | `growth_depth_analysis` | whole titles on one-position maps; it now keeps unchanged splits | nothing: the next run redoes every split once |
  | `lineage_selection` | it now keeps unchanged splits | nothing: the next run redoes every split once |
  | `interaction_model` | its length cross-check no longer has the column `agree_with_peak_within_2x` | nothing: it is redone once `growth_radius_analysis` has run |
  | `single_cell_analysis` | the total-fluorescence figure's time axis and legend | `--force`, for a reporter experiment only |
  | `growth_time_analysis` | nothing | nothing |
  | `growth_significance` | nothing | nothing |
  | `growth_movies` | nothing | nothing |
  | `growth_radius_movies` | a split with frames of another size fails by name; no movie | nothing |

  `friendchip reanalyse --config <experiment>/friendchip_config.json` does all but the `--force`. It
  also redraws the growth histograms and adds the figures at each medium switch.
- **No growth rate, test or fit changed.**
- **Rebuild a study's database**: one day on two microscopes now counts as two
  replicates.
- **A script that reads `agree_with_peak_within_2x` needs an update**: read
  `length_ratio_screening_over_peak`.
- **NVIDIA drivers from 525 to 534 are no longer listed as supported**: segmentation never
  started on them.

### Changed

- **The interaction range is now Dal Co et al.'s measurement**: growth against the partner's
  share of the biomass within a distance of the cell's **outline**, one point per cell.
- **`interaction_range_microns` carries it**, with its own profile table and figure. Re-run
  `growth_radius_analysis` for the column; see [[Analysis Radius Correlation]].
- **The ring peak stays beside it as a different quantity** (`peak_radius_microns`). On seven acquisitions
  the ring reads 0.57 of the new range. `explore.py` shows both.
- **The ℓ_s cross-check reports the ratio and calls nothing agreement**. A correlation peak
  lies beyond ℓ_s by a factor that itself moves with ℓ_s, so the retired `agree_with_peak_within_2x` passed by
  construction.
- **The `omnipose` environment on Linux is 6.4 GB smaller** (15.3 to 8.9 GB): it no longer
  installs NVIDIA's CUDA developer toolkit, which nothing used. No package version changed and the masks
  are identical.
- **The wiki's settings and analysis pages match the code**: the
  non-fluorescent strain, the email limit, interface captions, stage order, and the columns
  `v_unified_growth_data` lacks.
- **`friendchip plan`, `validate` and `describe` list the stages in the order a run takes them**. `plan` listed `lineage` after the analyses that read it.
- **The generated `run_pipeline.sh` marks denoising as optional** and names the settings
  that read its frames.
- **Three more analyses redo only the splits that changed**: `growth_depth_analysis`,
  `lineage_selection` and the figures of `growth_radius_analysis`. The first run after the upgrade redoes
  each split once. `--force` redoes all.
- **The published wiki is an exact mirror of each release**. A page or image removed from
  the repository leaves the site too, and the release check names any difference.
- **The API reference no longer names functions that are gone**. A docstring that writes a
  removed name as code fails the tests.
- **A study's interface figures name the cell type kept over the whole chamber**, as one experiment's
  do, instead of only "the partner".

### Added

- **Correct a frame's masks by hand** from the segmentation preview: brush, erase, split, merge,
  link, delete. A save makes an Omnipose training pair under `Segmentation_training/`; no saved mask changes.
- **Preview in Pipeline Settings → Segmentation**: one frame segmented at the page's settings,
  outlined beside its saved mask. It saves no mask and needs the `omnipose` environment.
- **`data_quality` shows what happened at each declared medium switch**: cell size, growth
  and tracking beside their usual values, with a figure and the frames around it. It gives no verdict.
- **`pixi run -e tracking check-tracks`** tracks 27 stored demo frames and compares links
  and divisions with a recorded result, one per device, so an update of that environment that moves
  tracks is seen.
- **Every public function in the API reference has a description**. 143 had none.
- **`growth_analysis` records its figures' channel colours in `figure_colours.json`**, and
  `aggregate` and `growth-database` carry them. Changing a colour never makes a study out of date.
- **A co-culture whose second strain has no fluorescence**. Turn on
  `acquisition.nonfluorescent_strain` and name that strain in the sample sheet without a fluorophore: its
  cells are those the labelled strain's colour does not mark, stored as the channel `NonFluor`.

### Fixed

- **`verify-env` no longer calls a working `tracking` environment broken on an old Linux**, such as
  Debian 10. `self-update` runs the same check.
- **On a Mac's processor, segmentation uses the allocated cores** instead of one: about 3 times
  faster on an Apple M6, with identical masks. It matters only without the Apple GPU.
- **FriendChip starts on NVIDIA drivers from 535 (CUDA 12.2)**. Earlier releases refused to start
  on drivers older than about 570, and to segment on ones older than about 580, though the docs said 525.
- **The sliding-window growth histograms no longer show false dips or spikes**. The bars
  now line up with the 0.01 h⁻¹ steps the rates are stored in. No rate or statistic changes; re-run
  the growth stage to redraw them.
- **`study_explore.py` draws a plate that images the pair both ways round** in *Prototroph
  whole chamber + auxotroph at the interface*, by each position's own roles. A position whose roles are
  unknown is named.
- **The webapp's settings text says what the code does**: which stages skip an unticked
  position, when a notification service sends, what *Max GPUs* does, and which two acquisition switches
  exclude each other. Messages name the box, not the code.
- **The depth × time map and its edges show their whole title on a one-position experiment**,
  such as the demo. Both ends were cut off.
- **A reporter's total-fluorescence figure numbers its time axis in every column**, and its
  legend no longer covers a curve or leaves the image.
- **Finish working locally names every folder it leaves behind**. Denoised images and
  optical-flow results were never offered, and the message said everything had left. They now have boxes,
  off by default.
- **A webapp menu keeps a stored value it does not offer**. A hand-set denoising strength of
  10 was saved as 5 at the next edit of any setting, with nothing said.
- **An interface distance typed without its threshold is refused with the reason**, not an
  HTTP 500. So is a working directory that cannot be created, or an optical-flow ROI that is not four numbers.
- **`growth-database` counts one day on two microscopes as two replicates** in `n_dates` of
  the `v_*_across_dates` views, as the study stages do, and weighs each acquisition once. Rebuild the database.
- **The study notebooks write a numeric level as the analyses' figures do** (`12`, not `12.0`) in every tab, and the Growth spread axis reads "later …" in a split that comes before
  the dose.
- **`unified_explore.py`'s Coverage table counts acquisitions** (a date on one microscope) instead of
  dates, and counts each acquisition's positions separately.
- **`explore.py`'s Radius Correlation tab shows the stage's peak radius per cell type and level**, blank where the stage found none. It replaces a "best radius" that could name one the
  stage had refused.
- **The notebooks' messages name the command that fills an empty panel**, say when a rate
  exists for the whole chamber only, and no longer mention build dates or a retired analysis.
- **The Claude Code plugin says what FriendChip does now**: the half-inhibition dose is
  the potency, three rules leave a chamber out, what `cleanup` deletes, and the command for a shared install.
- **`friendchip describe --json` lists the flags of the `study` and `notify` subcommands**, under `subcommands`.
- **Pipeline Settings saves any *Max GPU jobs* between 0 and 1 as 1**, and says so, as the stages read it. Under Compute it was saved as 6; in the stage boxes as 0.
- **Study figures and both study notebooks draw a label-free or reporter experiment's cells in the colour of
  its own figures**, not grey. Where members differ, the usual colour stays, and the log and
  sidebar say so.
- **`friendchip status` no longer flags stages that read only the images after an export that changed only
  the frame times**: `denoising`, `segmentation`, `lineage`, `optical_flow` and `movies`.
  The `bio2tiff` report dates the two apart.
- **A killed Bio2TIFF export resumes**. The export record is written as each position starts
  and finishes, so a first raw export no longer starts again. `verify` names unfinished positions.
- **`single-track-movie` shows Phase on a raw export as on a stretched one**. Frames come from
  the TIFFs. Without usable TIFFs the stored images are brightened, and the log says so.
- **`friendchip status` names a SLURM array task that wrote no report**, even when an older report has its
  place. A complete array run with `--positions` now replaces the older reports it covers.
- **A `max_gpu_jobs` between 0 and 1 runs one job per GPU** and logs a warning. It was cut
  to 0, which means the default.
- **An interface movie whose split has frames of another size fails by name**, with both
  sizes and the remedy. It was a skip in a run that reported success. The other splits are still drawn.
- **`friendchip plan` shows when `growth_of` would refuse the config**: no position or
  channel, no usable interval, an undefined split, or a switch that is not true or false.
- **Removing every split leaves no old split analysis behind**. Run again from `tracking`,
  and each stage replaces its split folders with the unsplit analysis. Both used to stay, and the
  database read both.
- **`segmentation` refuses a position whose sheet names a strain no selected channel shows**. Every cell of both strains was called the labelled one, or neither strain got masks,
  and the run reported success.
- **A multipanel movie runs over the positions its slots hold**. A selected position
  in no slot could lengthen the movie and its file name, leaving the panels blank at the end.
- **`growth_significance` no longer reports its outputs as changed on every run** of an experiment
  with no lineage tables.
- **The webapp keeps the experiment's title readable in a narrow window**: the
  path shortens before the title does.


## [1.5.1] — 2026-12-21

### Highlights

- **A split with a separator in its name gets all its figures.** With a split called `media_drug`,
  `growth_significance` left out the per-cell figures, tables and violins and said nothing.
- **`study status` checks a study's dose fits too**, and says when they were made from an older
  aggregate than the one on disk.
- **`verify` and `plan` no longer pass a selection the stage itself refuses**, in the optical flow
  and accessory mask stages.
- **Long group names no longer cover the boxes** of a growth-rate box plot: the legend hangs below.
- **`import-tiffs` refuses a pixel size or frame interval that is not a positive number**, instead
  of writing it into the config.

### Upgrading from 1.5.0

- **What the six stages that keep an unchanged split do after this upgrade** (`friendchip status`
  names their kept splits):

  | Stage | What changed | What to do |
  |---|---|---|
  | `growth_time_analysis` | nothing | nothing |
  | `growth_significance` | a split with a separator in its name gets its missing per-cell files | run it once: it redoes such a split by itself |
  | `single_cell_analysis` | nothing | nothing |
  | `interaction_model` | nothing | nothing |
  | `growth_movies` | nothing | nothing |
  | `growth_radius_movies` | nothing | nothing |

- **No growth rate, test or fit changed.**
- **Two splits whose names differ only by a hyphen inside** (`a-b` and `ab`) are now refused, as
  `a_b` and `ab` already were: rename one.
- **Run `friendchip growth-model --base-dir <study>` again for each study**: fits
  made before this version read `UNREGISTERED` in `friendchip study status`, which exits 1.

### Changed

- `friendchip study status` now says when a study's `growth-model` fits were made from another
  aggregate than the one on disk. Fits made before this read `UNREGISTERED`, and status exits 1,
  until `growth-model --base-dir <study>` is re-run.

### Fixed

- `growth_significance`: a split whose name has a separator (`media_drug`) gets its per-cell
  figures, tables and violins, which were silently missing; `explore.py` finds its lineage tables
  too. Re-run the stage on such an experiment.
- `optical_flow`: `verify` no longer reports the stage complete when no position or channel is
  selected, which `run` refuses. A selection of reporters only under `fluorescence_is_expression`
  is refused by name in run, plan and verify alike.
- `accessory_masks`: a selection of reporters only under `fluorescence_is_expression` is refused by
  name (rc=1) in run and verify, instead of writing binary and shadow masks into every mask folder.
- The chamber-depth correlation-vs-dose figures name each line by its cell type ("Prototroph
  (GFP)"), as the depth profiles do, not by the bare channel.
- `friendchip montage-review`: a strip flagged by a QC rule points at
  `data_quality_flags_whole_chamber[_<split>].csv`, which names the rule, instead of an always-empty
  note. Recorded reviews stay current.
- `friendchip import-tiffs`: `--pixel-size-um` or `--interval-min` of 0, a negative, nan or inf is
  refused by name. A 0 used to fall back to the last import's value, and nan was written into the
  config.
- TIFF import: the folder scan's and the import's own config settings merge key by key, so neither
  side can drop the other's.
- `friendchip cleanup --config` runs on a cluster login node whose processor is too old for numpy:
  its sweep of no-strain channel folders no longer loads the segmentation runner.
- The update check no longer asks GitHub on every check when installs of different versions, all
  newer than the latest release, share one home; each asks at most once a day.
- The webapp's Bio2TIFF dot turns red after a failed export even when the TIFFs are present, the
  Bio2TIFF page no longer scrolls sideways, and the Movies preview says when it could not list
  positions.
- `data_quality`'s message says the medium switch and steady state were "not judged" when no lineage
  table could be read, as `friendchip status` does, instead of "judged without".
- A box plot whose group names are long enough to wrap hangs its legend below the panel, so it no
  longer covers boxes; the figure grows taller, never wider.
- `growth_of`: `verify` no longer calls the stage complete when no channel or position is selected;
  it gives the run's refusal, which names the reporters under `fluorescence_is_expression`.
- `accessory_masks`: `friendchip plan` shows the refusal the stage makes when `channels.selected`
  holds only reporters under `fluorescence_is_expression`.
- `study_explore.py` names a dose axis and its levels as the stages' figures do: `Antibiotic_uM`
  reads *Antibiotic (µM)* and a stored `12.0` reads `12`.
- `study_explore.py`: Interaction range lines take their cell type's colour and a dash per level; a
  mixed plate's two auxotrophs keep their own hues; rows no Cell types option names are named.
- `friendchip movies`, multipanel: a position no slot names no longer fails the movie when its crop
  or stabilisation is refused. An image a slot draws uncut is checked for channels it has no frames
  for.
- `growth_significance`: a split the gates emptied counts as unchanged once its earlier files are
  gone, in `friendchip plan` and the run alike; `verify` finds a split whose label is not its folder
  name.
- Dose-response figure: a group only the second fit accepts has its curve in the legend, and the
  parameter boxes are opaque. Study interface figures carry the scope caption.

## [1.5.0] — 2026-12-20

### Highlights

- **Start from a folder of TIFFs.** The webapp's Bio2TIFF page imports them when the raw file is
  gone, and shows how it reads the file names first.
- **A study no longer pools an experiment's old tracking.** A member re-tracked but not re-analysed
  is left out and named, and `study status` says when results need rebuilding.
- **More at the interface:** cell length per chamber in every interface scope, and a Growth spread
  tab in the study notebook beside the whole chamber's.
- **Plates imaged both ways round** keep their two cell types apart throughout the study notebook.
- **A template no longer copies excluded positions.** A config made earlier with
  `configure --template` may leave out chambers it should not: check its excluded positions.
- **Shorter text everywhere:** the wiki, the command help, the webapp's help and the warnings. A
  script that matches old warnings needs an update.

### Upgrading from 1.4.0

- **What the six stages that keep an unchanged split do after this upgrade** (`friendchip status`
  names their kept splits):

  | Stage | What changed | What to do |
  |---|---|---|
  | `growth_time_analysis` | its record names the tracking it was drawn from; no figure or table | nothing; `--force` lets a study check that its time course is current |
  | `growth_significance` | an interface split with no row left to test is cleared | nothing: the next run clears it |
  | `single_cell_analysis` | the cell-length files per interface scope; the wording of some notes | nothing with interface scopes: the next run redoes every split. Without them, `--force` for the new wording |
  | `interaction_model` | nothing | nothing |
  | `growth_movies` | nothing | nothing |
  | `growth_radius_movies` | a label stack that cannot be read fails its split by name; no movie | nothing |

  `friendchip reanalyse --config <experiment>/friendchip_config.json --force` does all of them.
- **No growth rate, test or fit changed.** The figures that did are redrawn at the next `reanalyse`:
  the dose fits, the depth correlations, the medium-switch figure, and the box plots whose group
  names are long.
- **Check the excluded positions of a config made with `configure --template`**:
  `growth_analysis.excluded_positions`, `acquisition.reporter_excluded_positions` and
  `movies.multipanel_assignments` were copied from the old experiment. Remove what is not the new
  one's, then run `reanalyse`.
- **`growth_radius_analysis` may measure its partner-effect tables once more**, on an
  experiment with cropped positions left out of the analysis. Until then `verify` calls them stale.
- **Run `friendchip growth-significance-multi` again for each study**: results made
  before this version read `UNREGISTERED` in `friendchip study status`.
- **Rebuild a study's database** for the notebook's Growth spread and Growth over time tabs, after running `growth_significance` on any member without its violin
  tables.
- **A script that matches FriendChip's warnings or `friendchip status` lines needs an update**: their wording is shorter.

### Added

- **Import TIFFs on the webapp's Bio2TIFF page** starts an experiment from a folder of TIFFs when
  the raw file is gone. The page shows how `import-tiffs` reads the file names, then imports that
  mapping and runs the export.
- `friendchip status` names the lineage tables `data_quality` could not read, and the crops it left
  unchecked because of one.
- `study_explore.py` has a **Growth spread** tab: the whole chamber's growth distribution beside
  each interface's, across a study's acquisitions, each chamber counted once.
- The growth database holds the tables it is drawn from, `growth_significance`'s per-chamber
  distributions per scope: `growth_distribution_chambers` and `growth_distribution_bins`. Re-run
  `growth_significance` on a member that has none, then rebuild the database.
- `single_cell_analysis` writes the distribution of cell length per chamber in every interface
  scope, the whole chamber's dashed behind it (`singlecell_length_positions`,
  `singlecell_length_ridges`, `singlecell_length_ridges_over_time`). An experiment with interface
  scopes reads stale until the stage is re-run.
- `friendchip study status` says when a study's `growth_significance_multi` results were made from
  another aggregate than the one there, and exits 1. Results made before this was recorded read
  `UNREGISTERED` until the command is run again.
- `pixi run -e omnipose check-masks` segments three stored frames of the demo with the default
  settings and compares the masks with a recorded result, so an update of that environment that
  moves masks is seen.

### Changed

- `segmentation` refuses a `segmentation.omnipose.mask_threshold` or `presmooth_sigma` that is not a
  number (rc=1, naming it), as `plan`, `verify` and the webapp's save do. It used to segment at the
  default without saying so.
- `friendchip <command> --help` describes every option, in at most 25 words each. The options with
  no text, `--config`, `--test` and `--dry-run` among them, now have one.
- The API reference is shorter: a description has at most 150 words, and a parameter's at most 25.
- The notebooks' panel texts are shorter, at most 60 words each, with what to read first.
- Warnings, refusals and `friendchip status` lines are shorter: what happened, then what to do. A
  script that matches their old wording needs an update.
- The webapp's help popovers have at most 50 words, and the help under a control about 15.
- The wiki has a page of its own for reporter experiments, *Analysis: Reporter Expression*, taken
  out of the single-cell page.
- The Claude Code plugin's skill is shorter, and its limits and data-safety rules are as before.
- The webapp's empty position and channel lists name the TIFF import as well as the scan, and the
  Movies preview says why it has no positions.
- `friendchip status` says a stage's output *may* be built on missing input, and names the
  `friendchip verify` command that checks it. It also says that `--force` renders again only the
  movies of the positions the run covers.
- `growth_model`: the dose-fit figure's biomass-weighted panel draws the points of refused groups,
  without a curve or an IC50\*. When another group was fitted, they get a lower panel of their own.
- `growth_model`: groups fitted per level of a factor are named by cell type on every figure
  (`Prototroph [Medium: M9]`), not by fluorophore, and a study's interface figures name the cell
  type kept over the whole chamber. The tables keep their keys.
- `growth-model --growth-data` and `growth-significance-multi --growth-data` refuse an experiment's
  own growth table once a lineage table it was pooled from has been rebuilt, as the stages do.
- The depth correlation figures (`depth_<method>_correlation_vs_<axis>`) keep their legend beside
  the panel, so it no longer covers the points.
- `unified_explore.py`'s dose-fit box marks its ± as a standard error and names the runner's columns
  that hold the 95% intervals.
- `explore.py`'s Lineage Selection tab says in plain words why a group is blank or unchecked.
- `data_quality_medium_switch` counts frames along its top axis, the unit its foot names, beside the
  hours.
- `division_status_reason` and the filamented-fraction figure call the reference level "the axis's
  zero level" instead of "the untreated control", and the merge caveat in
  `singlecell_filamentation_summary` names no drug or role.
- **`pixi run -e bioio lint` also checks the layout of the source** (`ruff format --check`), which is
  now formatted throughout (the notebook templates excepted); `ruff format .` fixes a failure.

### Fixed

- **`configure --template` no longer copies the old experiment's excluded positions** or multipanel
  movie slots. The new experiment's chambers of the same number left its statistics. Check
  `growth_analysis.excluded_positions` in configs already made from a template.
- `aggregate --study`: a member that cannot be read no longer hides another of the same date from
  the study's record, which made the study read stale after every rebuild.
- `unified_explore.py` names a member re-tracked since its analysis, where it said *unchanged*.
- `growth_significance --force` no longer reads *partial* in `friendchip status`. The check after a
  forced run called its own new violins stale; the files were right.
- `growth_radius_analysis` lists its partner-growth correlation profiles among its main figures, and
  `verify` among what it found. Both looked for an old file name.
- **A study no longer pools an experiment's old tracking.** `aggregate` and `growth-database` leave
  out, and name, a member re-tracked but not re-analysed, or only its time course when
  `growth_time_analysis` alone is behind.
- `friendchip study status` calls a study's outputs stale while a member is re-tracked but not
  re-analysed. Experiments analysed before FriendChip recorded which tracking its tables came from
  are read as before.
- `growth_significance`: when the gates leave an interface split with no row to test, a real run
  removes that split's own earlier figures, tables and record instead of leaving them as if current.
  The stage message and `details.cleared_split_outputs` name them.
- `interaction_model` and `growth_radius_analysis` measure the back walls of the positions they
  analyse only, not of every cropped position. An experiment with cropped positions left out of the
  analysis reads its partner-effect tables stale once, until `growth_radius_analysis` is re-run.
- `growth_model`: the biomass-weighted panel's IC50\* note no longer covers points or curves when
  group names are long.
- A long group name no longer widens the growth-rate box plots or squeezes their panel: the legend
  wraps it.
- `segmentation` refuses a `channels.selected` that holds only reporters under
  `acquisition.fluorescence_is_expression` (rc=1, naming them). It used to segment every channel
  folder, the reporters as strains.
- `growth_radius_movies`, on a tree tracked per split: a split whose label stack cannot be read now
  fails by name (rc=1, not a warning), and the other splits' movies are still drawn. `verify` names
  the lost movies.
- `movies`: a multipanel grid no longer reports missing channels for a selected position that no
  slot holds, or for a panel drawn blank.
- `study_explore.py`'s Cell size panel counts and names the chambers its clock cannot place, instead
  of leaving them out silently.
- `friendchip status` still names the stages that read a failed or killed export after a later
  export is refused for want of a raw file. The refusal used to hide it.
- `friendchip status` judges a movie's denoised input on the source it was drawn from, not on the
  setting as it stands now.
- `study_explore.py`'s **Growth over time** tab draws each cell type on its own line on a plate
  mixing orientations, where it averaged the two sharing a channel. A database whose `growth_time`
  has no `cell_group` must be rebuilt first.
- `study_explore.py`: on a plate mixing orientations, the Growth, Interface (both cell types at the
  interface), Partner fraction, Interaction range and canvas tabs draw each channel's two cell types
  apart. Each is normalised by its own dose-0 mean.
- `study_explore.py`: the fitted curves, half-inhibition doses, Interaction model, Depth and Cell
  size tabs draw such a plate's rows, which they left out unsaid, and the correlation canvas gates
  them.
- `study_explore.py`: the *Prototroph whole chamber + auxotroph at the interface* view names the
  acquisitions it leaves out because a channel there holds two cell types. It says that *Both cell
  types at the interface* draws them.
- The update check keeps its recorded answer when asking again fails, so an older install sharing the
  same home directory still shows its update notice.
- The webapp's locked Crop and Movies buttons say they wait for the expected TIFFs, not for an
  export to finish.

## [1.4.0] — 2026-12-19

### Highlights

- **The generation time now counts cells that had not divided yet.** It used to keep only completed
  cycles, so a barely growing strain could read as several divisions per hour. Do not compare the
  new values with older ones.
- **Objects past a chamber's wall are no longer counted as cells.** A crop drawn with a margin used
  to bring in wall texture and debris; those experiments are refitted once.
- **New figures:** growth-rate violins that set the whole chamber beside each interface distance,
  and cell circularity per chamber and at the interface.
- **Figures say less, more clearly.** Notes are at most about 25 words, and one line names
  everything a figure leaves out.
- **A table that cannot be read now fails by name.** Analyses used to leave that position out and
  still report success; the quality check could call such an experiment trustworthy.
- **Chambers can be added before the stabilisation rectangle is drawn**, and one rectangle then
  serves them all. A movie of an uncropped image is drawn once, not once per chamber.
- **Notifications are off until you choose a service**, and movies are no longer sent to Telegram.

### Upgrading from 1.3.0

- **What the six stages that keep an unchanged split do after this upgrade** (`friendchip status`
  names their kept splits):

  | Stage | What changed | What to do |
  |---|---|---|
  | `growth_time_analysis` | the notes on its figures | re-run with `--force` for the new notes |
  | `growth_significance` | the notes on its figures; the new violins | the next run draws the violins; `--force` for the new notes |
  | `single_cell_analysis` | the generation time, the circularity files, the notes | nothing: the next run redoes every split |
  | `interaction_model` | figure labels and notes | re-run with `--force` for the new labels |
  | `growth_movies` | nothing | nothing |
  | `growth_radius_movies` | cells beyond the radius are drawn dark | nothing: the next run draws every movie again |

  `friendchip reanalyse --config <experiment>/friendchip_config.json --force` does all of them. On a
  plate that images the pair both ways round, use `--force` for `interaction_model` in any case:
  its colours and names change too.
- **The figure notes of the other analysis stages changed too**, and are redrawn at the
  next run. No table or number changed. One old note was wrong: "split rate ≈ ln2 × interdivision
  rate" holds only in balanced growth.
- **An experiment whose crops have a margin past a chamber wall is refitted once** by the next
  `reanalyse`, and the stages after `growth_analysis` follow. One cropped on its walls
  keeps its fit.
- **The next `lineage` run measures every experiment again**, for the circularity
  columns, and the analyses after it run again. `reanalyse` does not run `lineage`; without it only
  the circularity files are missing.
- **`data_quality` checks every experiment again at its next run**. One with a lineage
  table that cannot be read now reads REVIEW NEEDED, and the commands across experiments leave it
  out. Re-run `lineage` for the position it names.
- **`single_cell_analysis`, `interaction_model` and `lineage_selection` now exit 1 when a position
  cannot be loaded**: an unreadable lineage table, or a worker that crashed or ran out
  of memory. They left the position out with a warning and reported success.
- **`run_pipeline.sh` stops at such a failure**, naming the position and split. Re-run
  `lineage` for that position or leave it out of the selection, then run `friendchip reanalyse`.
  `reanalyse --keep-going` runs the remaining stages past a failed one.
- **The generation time is estimated another way** (under *Fixed*). Do not compare
  `rate_interdiv` or `median_generation_time_h` with values an earlier version wrote.

### Added

- **A Quick Start page in the wiki** lists every command of a full run in order, from the install to
  the notebooks and the commands across experiments, each linked to its page.
- **`friendchip status` names the kept split results that another FriendChip version wrote**, one line per stage (`--json`: `splits_from_other_code`). Six stages keep a split
  whose inputs and settings are unchanged, and a newer release's fix reaches it only under
  `--force`.
- **That line is a reminder, not an order to re-run**. It compares version numbers
  only, and after an upgrade it names every kept split. Use `--force` only when an *Upgrading*
  section says a stage's outputs changed.
- **Cell circularity per chamber**. `lineage` adds `perimeter` and `solidity` (area
  over the convex hull's area) to its table. `single_cell_analysis` computes circularity, 4π · area
  / perimeter²: 1 for a disc, lower for a longer cell.
- The circularity files, per split, are `singlecell_circularity_positions.csv`,
  `singlecell_circularity_ridges.png` (one distribution per chamber) and
  `singlecell_circularity_ridges_over_time.png` (the same per third of the split).
- The next `lineage` run measures every experiment again, and the stages after it run again too.
  Until then `single_cell_analysis` skips the circularity view and says to re-run `lineage`.
- **Cell circularity at the interface**. The same three files are written for each
  interface scope, into `Growth_rates_analysis/<scope>/single_cell/`, with the whole chamber dashed
  behind. A ridge from fewer than 100 cell-frames is not drawn; its count is written instead.

- **Growth-rate violins set the whole chamber beside each interface distance**:
  `whole_chamber/significance/percell_growth_violins_<channel>_whole_chamber.png`, drawn by the next
  `growth_significance` run. Each chamber counts once, however many cells it holds, and its medians
  are joined.
- Each interface scope's folder holds the violins of its own cells. The numbers are in two tables
  beside the whole chamber's figures, and the `explore` notebook's *Single-Cell Physiology* tab
  draws the same comparison.

### Removed

- **Movies are no longer sent to Telegram**. `friendchip notify send`, its queue in
  `.friendchip/notify_outbox/` (delete the folder if one is left) and full-size uploads are gone. A
  stage's notification still carries its text and `growth_analysis`'s headline figures.
- **Gone with the movie uploads**: the settings `notifications.telegram_api_id_env` and
  `telegram_api_hash_env` (`friendchip migrate` drops them), the Telethon and cryptg packages, and
  `notify_outbox_pending` in `friendchip status --json`, which is now `friendchip.status/2`.

### Changed

- **Notes drawn on figures hold at most about 25 words**: what was computed, what the
  marks mean and what was left out. The reasoning moved to each analysis page's *How to interpret*.
  Tables are unchanged.
- **An interface figure names the channel kept whole**: "interface scope: cells
  within 5 µm of the partner; Prototroph: whole chamber". The growth-over-time curves now say it
  too.
- The six stages that keep an unchanged split (`friendchip status` names them) keep that split's old
  captions until the stage is re-run with `--force`.
- **A figure names everything it leaves out on one line**: declared exclusions, gated
  chambers, reporter-only exclusions and refused levels. The line ends "and N more" past what fits,
  and every reason stays in the stage's `details`.
- **New wording on axes and fits**. The depth axis reads "Depth from
  the opening (µm, 60 µm chamber assumed)", the dose-fit figure's 1.0 line is the "Level-0
  baseline", and an unconstrained fit's box says why.
- **The interaction model's legends name every group by its cell type** ("Prototroph (GFP), not
  identifiable"), and its emission figure keys the line "E = 1 (reference level)". The notebooks
  name scopes "interface R µm" and "interface R µm, both strains".
- The medium-switch figure lists its candidate frames by kind and ends "and N more" past what fits.
  `friendchip status` still lists every candidate.
- **The depth-profile and speed figures hang their level legend beside the panel**,
  off the curves, and long labels wrap. The depth × time maps' time axis reads "hours since each
  condition began", or "each split began" with no timeline labels.
- **The division-rate figure no longer says the split rate is ln2 × the interdivision rate "by
  construction"**. The two agree only in balanced growth with every cycle completed.
  The note now says how each is computed.
- Single-cell figures name a level they leave out as the legend names its strain: "Prototroph (GFP)
  at 20 left out".
- **Objects centred past a chamber's wall are no longer counted as cells**. A crop with
  a margin past a wall held texture, halo and debris, which every analysis counted.
  `growth_analysis` now leaves such rows out and breaks their tracks.
- The stage report names the rows per position, and each table's jump-gate record counts them under
  `outside_chamber`. A position cropped on its walls keeps its fit; one with a margin is refitted
  once, and later stages run again.
- The searches for shared disturbances and medium switches leave the same rows out, and run once
  more on an experiment with a margin. See *Rows outside the chamber* in the wiki.
- **Notifications are off until you choose a service**: `notifications.backend`
  defaults to `none`, not `telegram`. A config that already names a service keeps sending through
  it; set `backend` to `none`, or untick every service in the webapp, to stop it.

### Fixed

- **Add chamber works before the stabilisation rectangle is drawn**. A rectangle drawn
  alone stays with the first chamber, and a stabilisation rectangle drawn on one chamber is saved
  for every chamber of the image that has none.
- **A movie of an uncropped image is drawn once, not once per chamber**, under
  `movies.tiff_source` `raw` (the default) and `lif_no_crop_stab`. It is named after the image and
  fills one panel of a multipanel grid.
- Movies an earlier run left under a chamber's name are kept, and the run names them
  (`details.chamber_named_movies`). Sources that apply the crop still draw each chamber.
- **`data_quality` no longer calls an experiment trustworthy when one of its lineage tables cannot
  be read**. The position and channel are named under `coverage.jobs_without_result`,
  with the reason, and the verdict reads REVIEW NEEDED.
- **The wiki says why the division check rejects some real auxotroph divisions**:
  segmentation joins the two daughters back into one mask within a few frames. The rule is
  unchanged, and the auxotroph's validated division counts stay probably too low.
- **The wiki says how the division rule was checked**. Its recall (43/43) and precision
  (0.77) are in-sample: an AI agent scored those events by eye, and the thresholds were tuned on the
  same events.
- **The page adds a held-out check**: 62 divisions from other experiments, scored blind
  by one person. Of 33 the rule kept, 26 are real. Of those it rejected, none of 14 prototroph and 5
  of 15 auxotroph divisions are.
- **The merge caveat in the filamentation table no longer says the auxotroph had no merged masks**: 2 of its 45 scored long masks under the drug were, against about 30% of the
  prototroph's. Only the `caveat` column's text changes.

- **The generation time no longer keeps only the short cell cycles**. A median over
  completed cycles could give a barely growing strain several divisions per hour. It is now the
  Kaplan-Meier median from validated birth to validated division.
- The interdivision rate is 1 ÷ the generation time. Each level has one estimate over the cells of
  its positions together, drawn with each position as a dot.
- Both are blank where the median is not reached, fewer than 3 validated cycles completed, or the
  level's divisions are refused or not validated. `generation_time_status` and
  `generation_time_reason` say why, and the figures name the level.
- An experiment with no mask stack beside its lineage table no longer gets the generation-time
  figure or the interdivision line. It keeps its split-based rate.
- **A position declared excluded is no longer drawn in the division-rate, generation-time and
  elongation–division decoupling figures**. The summary table already left it out.
- **Single-cell figures name a channel one way**: the `refused:` label over a level and
  the decoupling figure's legend give the cell type, as the other legends do, not the bare
  fluorophore.

- **A lineage table that cannot be read now fails `growth_depth_analysis` by name**,
  with exit code 1; it was skipped with a log line. `failed_positions_by_split` names position and
  split, and the depth × time map labels the span "read failed".
- **An unreadable lineage table also fails `single_cell_analysis`, `interaction_model` and
  `lineage_selection`**, which left the position out and said nothing. Each names the
  position per split in its message and in `details.failed_positions_by_split`, and exits 1.
- `data_quality` stays advisory and names such a position in its message, in
  `crop_walls.positions_not_read` and in the medium-switch and steady-state blocks'
  `tables_not_read`. `growth_analysis` then reads "not assessed" for shared disturbances in every
  window.
- **A refused group's legend no longer sits inside the dose-fit panel, and a long group name no
  longer makes a growth-model figure thousands of pixels wide**. One
  legend beside the panels names each refused group and why.
- Each refusal list names its fit: "Not fitted, reported rate (left):" or "Not fitted,
  biomass-weighted rate:". The dose-summary and replicate-overlay figures hang their legend beside
  the panel too.
- **A plate that images the pair both ways round names each group by cell type and channel on the
  dose-fit figure and the depth × time titles**: "Auxotroph (GFP)", where it said
  "GFP-Auxotroph fit".
- **`friendchip status` no longer calls every stage that read your TIFFs "built on missing input"
  after an export refused before it wrote anything**. The failed export is still
  named, and `status` still exits 1.
- **`friendchip status` no longer says segmentation, optical flow or the movies read `denoising`
  when they are set to read the raw frames**. `friendchip describe --json` lists the
  reads a stage makes only under a setting as `reads_when`.
- **`friendchip status` no longer calls a stage's readers built on missing input when `reanalyse`
  refused that stage before it started**. The refused stage is still a failed row,
  `status` still exits 1, and its outputs keep their date.
- **Denoising names each channel of `denoising.channels` it leaves out**
  (`details.channels_left_out`), and a movie names each selected channel it has no frames for, with
  the reason (`details.channels_not_drawn`). The movie is still written, with exit code 0.
- **Segmentation's "no frame is in the frame range" names the range**, and for the first and last
  file the frame number read from its name, or that the name holds none.
- **The derived record no longer lists a red channel that is never read as needing the crop/stab
  transform**; records written before stay valid and are not re-derived.
- **`friendchip cleanup` now sweeps the exported TIFFs of an absent channel in an experiment
  reached through a link whose `paths.tiff_directory` is `"."`**; before, it left them all as
  reached through a link. Read a dry run first.
- **`friendchip --version` no longer names an older release as the latest after you update within
  the day**. It asks GitHub again after an update, and says `unknown` when GitHub
  cannot be reached.
- **A shared install's package cache (`cache/`) is now the owning account's alone** (mode 700); an
  existing shared install gets this at its next `friendchip self-update`.
- **A shared install's `friendchip`, started from a folder the account cannot enter, now names that
  folder and stops**. It failed with pixi's bare "Permission denied (os error 13)".
  `friendchip self-update` on a shared install runs from any folder.
- **The installer asks whether to install marimo** when it runs on a terminal without
  `--with-notebooks` and finds none; Enter means no.
- **A marimo the installer installed is checked against what the notebooks import**.
  `--with-notebooks` adds the missing packages and keeps its own; without the flag the installer
  prints the one `uv tool install` command that does.
- **The explore notebook names a growth fit older than its tracks in the stages' own words**,
  with the advice to select a split in `growth_analysis.selected_splits` first when that selection
  leaves it out.
- **The explore notebook's Spatial tab keeps its pickers above a notice**, so the colouring mode
  or cell type the notice names can be changed.
- **data_quality's medium-switch and steady-state searches leave out every frame of a shared
  disturbance**, not only its first. Re-run `data_quality` to update the advisory
  `medium_switch` and `steady_state` blocks.
- **The depth x time maps say why a panel is blank**: "no
  cells", "read failed", "gated out" (by the replicate gate) or "not tracked" (no table holds the
  frames). Re-run `growth_depth_analysis` to redraw them.
- **Interface movies: a strain whose label stack cannot be read fails its position by name** (rc=1),
  where it counted as never tracked. A strain never tracked stays a skip.
- **Growth movies: a split whose two label stacks are both unreadable fails**, as
  one unreadable stack already did. It was a silent skip.
- **Interface movies draw the cells beyond the radius dark, at one lightness whatever the brightness
  scale** (`NONINTERFACE_LIGHTNESS`). They no longer outshine a bright strain's
  interface cells. Every interface movie is drawn again once after the upgrade.
- **Once splits are declared, the aggregate, the warehouse and the explore notebooks no longer read
  an unsplit run's files**, even when `selected_splits` names the root. A real run of
  `growth_time_analysis`, `lineage_selection` or `interaction_model` removes them.
- **On a plate whose positions swap the fluorophores, every figure names and colours each group by
  its cell type**. If it is already analysed, re-run `single_cell_analysis` and
  `interaction_model` with `--force`: their split records do not see the change.
- **`growth_model` and `growth_significance` refuse a `growth_data.csv` older than a re-track**, in run and verify, and say to re-run `growth_analysis`. Experiments analysed
  before this release are read as before until `growth_analysis` runs again.
- **`unified_explore.py`'s dose-fit panel no longer stacks the fit text over the chart**: each fit's parameters sit in a box under it. An unconstrained fit's box is dashed
  and carries the runner's `IC50* NOT CONSTRAINED` line.
- **Growth over time names the positions an hours axis leaves off for having no hours**, in
  `unified_explore.py` and `study_explore.py`: no recorded frame times
  and no usable interval. The frame axis still draws them.
- **The dose-fit figure's boxes and legend no longer cover its curves and points**.
  One legend outside the panels serves both fits, and past `PARAMETER_BOXES_IN_PANEL_MAX` groups the
  parameter boxes go in a grid under the panels.
- Every grey mark in that legend has its own line pattern, and a parameter box's lines
  wrap to its panel. Re-run `growth_model` to redraw the figures; the tables do not
  change.
- **growth-model no longer prints a matplotlib `tight_layout` warning** beside the biomass-weighted
  second fit; the figure is unchanged.
- **The run guard refuses a bare test launch after a command substitution standing as its own word**. It reads a launch word split by a backslash-newline whole.
- **The Bio2TIFF button no longer says "Complete" beside a failed export**. With every
  expected TIFF on disk it reads "TIFFs present", and the export page "Every expected TIFF is on
  disk.": both describe the files, not the last run.
- **Denoising no longer denoises a reporter when `channels.selected` holds only reporters**. It denoises nothing, names each reporter in `details.channels_left_out` and ends
  rc=0. A denoised folder an earlier run wrote is not deleted.
- **An ND2 whose recorded acquisition date is invalid or missing is timed from its own frame times**. An invalid date put every stage on the constant interval. The frame-times record
  lists the file under `undated`, with a warning.
- **In a grouped depth x time map, a split the replicate gate left a position out of reads "gated
  out", not blank**. The group medians do not change. Re-run `growth_depth_analysis` to
  redraw the maps.
- **`friendchip`, installed for one account, also names a folder the account cannot enter and
  stops**, and `friendchip self-update` runs from any folder. The command is rewritten
  at the next `friendchip self-update`.

## [1.3.0] — 2026-12-15

### Highlights

- **Crop with a margin of background around a chamber, if you like.** FriendChip now finds the
  chamber's back and side walls in the Phase images, so a margin no longer shifts any result.
- **Depth is measured from the back wall it finds, not from the crop's edge.** Depths move by the
  margin, typically under 2 µm; the depth correlations do not change. Re-run the depth analyses.
- **Partner and own density stop at the chamber's walls.** Cells near a wall now have their real
  partner share. A chamber cropped on its walls keeps its results; one cropped with a margin needs
  the analyses re-run from `proximity`.
- **The depth profile leaves out a chamber's bin of fewer than three cells**, so one or two cells
  at the mouth or the wall no longer stretch the axis. The table keeps them.
- **A run may use 75% of the free memory, up from 40%**, so more jobs run at once.
- **The crop page stays put** when you add a chamber or turn the image, and its hints are one line.

### Changed

- **A run may use 75% of the free RAM, up from 40%**: `compute.ram_headroom_frac`
  defaults to 0.75, still after the 8 GB `ram_reserve_gb`. No result changes. A config that holds a
  value keeps it; lower it on a shared machine.
- **Depth is anchored on the chamber's back wall, measured from the images, not on the crop's edge**. A crop may now run past that wall. The margin is recorded in
  `Tiff/<PosNN>/meta/back_wall.json` and subtracted from every depth.
- Depths move by the margin, typically under 2 µm. `growth_depth_analysis`, `single_cell_analysis`,
  `interaction_model`, `growth_radius_analysis`'s `partner_effect` and `optical_flow`'s depth axes
  read stale until run again. See *Anchoring to the back wall* in the chamber-depth page.
- **Partner and own density leave out a crop's margin past the chamber's walls**. It
  lowered the partner share near a wall. `proximity` and `growth_radius_analysis` now clip density
  disks to the measured walls, never at the opening.
- A chamber cropped on or inside its walls measures as before, and its tables stay current. One with
  a margin is measured again from `proximity`, and its interface cell-frames can change.

### Fixed

- **The crop page no longer jumps to the bottom** when a chamber is added or removed or the image is
  turned. The panel's hints are one line each; the detail stays in the help buttons.
- **The depth profile draws a chamber's bin only on `MIN_CELLS_PER_BIN` cell-frames**.
  A bin of one or two cells set the axis with a ±6 h⁻¹ error bar. The table keeps every bin, and the
  figure counts those left out.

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

- **One install for every account on a machine**: `install.sh --shared <dir>` puts
  FriendChip, its environments and its own Pixi in one directory that every account can run and only
  its owner can change. See *Getting Started*.
- `friendchip batch` and the generated `run_pipeline.sh` work from a shared install;
  `friendchip generate-slurm` does not yet. `friendchip self-update` refuses for anyone but the
  owner, whom it names.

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

- **The notebooks ask for every package they need**: marimo's install prompt lists
  everything in each notebook's header. Choose `uv` beside *Install* if marimo was installed with
  uv. An installed copy changes when `friendchip explore` refreshes it.
- Without `tifffile`, `pillow` or `wigglystuff` only the Spatial tab is missing, and without
  `plotly` only the study explorer's 3D view.

## [1.1.0] — 2026-12-14

### Highlights

- **Start from TIFF files.** `friendchip import-tiffs` sets an experiment up from a folder of TIFFs
  when there is no `.lif` or `.nd2`. It shows how it reads the file names before it writes anything.
  Command line only for now.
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

- **`friendchip import-tiffs`: start from TIFF files, with no `.lif` or `.nd2`**. It
  reads position, channel and frame from the file names, shows the mapping (`--dry-run`) and asks
  for the pixel size and frame interval.
- `import-tiffs` takes one file per frame, ImageJ stacks and OME-TIFF, and only reads your TIFFs.
  The wiki has a guide, *Start from TIFF Files*.
- **`growth_analysis` labels the growth windows that hold a shared disturbance**: a
  frame where cell size or background jumped at once in at least half of the positions. No existing
  rate changes.
- `growth_data.csv` gains the share of such windows and both growth rates without them, and
  `track_output_strack_updated.csv` names the frames (`shared_disturbance_frames`). `data_quality`
  and `friendchip status` count the windows, and the growth-over-time figures shade the frames.
- An experiment analysed before refits its windows once, and the stages that read them run again. A
  window without a label does not rule out a jolt in a single chamber.
- A disturbance in the `data_quality` verdict now carries its `last_frame`.
- **Each medium-switch candidate in the `data_quality` verdict names the declared switch it
  matches**: `declared_switch`, or null when it matches none.
- **`friendchip status`, in text and `--json`, prints the growth of the cells followed across each
  declared switch.**
- **`data_quality` sets the growth of the cells followed across each declared switch beside every
  cell's (`cohort_rates`)**, one hour before and after. A change in which cells are
  present can then be told from a change in their growth.
- **Omnipose's model, smallest object and flow check are settings**:
  `segmentation.omnipose.model_phase` and `model_fluorescence` (a built-in network's name or your
  own model file), `min_size` and `flow_threshold`. They are on the Pipeline Settings page too. The
  defaults re-segment nothing.
- These settings apply to the channels in `segmentation.omnipose.channels`, Phase alone by default.
  A stored model path the webapp's computer cannot read is kept by a save and named under the boxes.
- **`explore.py`'s Growth over time tab marks the medium switches and steady stretches
  `data_quality` recorded**. Advisory: they move no split, window or axis, and the
  tab says why when there is nothing to mark.
- **Turn a tilted chip straight on the Crop/Stab page.** **Rotation** turns an image up
  to 10 degrees, and every stage that crops turns its frames the same way
  (`crop_stabilisation.image_rotation_deg`, per image). 0 changes nothing.
- **The demo dataset runs end to end in CI**: `demo-e2e.yml` runs every stage weekly and
  on every published release, on GitHub-hosted CPU runners. Every stage must succeed, with each
  strain's growth rate within 2% of the recorded one.

### Changed

- **`Root (no splits)` is refused once the experiment declares splits**, in every
  stage that reads a `selected_splits` list. It fitted one growth rate across the movie's changes of
  medium. With no split declared it works as before.
- **`growth_significance` resumes split by split**: a re-run tests again only the
  splits whose rows, gate, levels or settings changed. `--force` redoes all. The first run after the
  update redoes every split once.
- **`growth_movies` renders again only the movies of the split that changed**, and
  every movie once after upgrading. A cell type changed in the sample sheet re-colours the movies.
  Turning on `unfiltered_movies` no longer renders the growth movies again.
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
- **`growth_time_analysis` redoes only the splits whose curves would come out different**, and says which in `details.splits_reused` and `friendchip plan`. The first run
  after upgrading redoes every split once. `--force` redoes everything.
- **Four more stages name a run without splits "the unsplit run", not "root", in their messages**: lineage selection, proximity, growth significance and data quality.
- **`friendchip verify` no longer repeats the notes on declared position exclusions that the run
  already printed**, for the growth analysis, growth-time,
  growth-radius, growth-depth, single-cell, interaction-model and lineage-selection stages.
- **`friendchip batch` no longer restarts a stage that reads `ok` because a newer `--positions` run
  on another machine never wrote a result**. It skips the stage and logs a `NOTE`
  naming that machine, where the run may still be going.
- **`segmentation` names a channel it had no frames for**, in its
  message, its log and `details.channels_without_frames`. It used to pass without a word. The return
  code is unchanged.
- **The coupled-gate log line names its split in `growth_time_analysis` and `single_cell_analysis`**. `single_cell_analysis` never names an unsplit run 'root'.
  `growth_depth_analysis` writes the stale record of its depth x time maps like its split records.
- **`growth_depth_analysis` names an unsplit run "the unsplit run" in its message and its
  verifier's stale records**, and a split `<scope>, split '<token>'`, instead of
  `<scope>/root` and `<scope>/<token>`; the report's details keep their keys.
- **Segmentation lists a mask folder it keeps because a symbolic link reaches it**,
  in `absent_channel_masks_kept` or `orphaned_evidence_dirs_kept`, not only in a log line. Nothing
  more is removed.
- **Lineage removes a folder built under geometry it now refuses**, such as an image
  turned with no crop: tables, stacks, rates, proximity and split cuts. It names the removed files
  and any it could not remove.
- The tracking tables, masks and TIFFs of such a position are kept. Fix the rectangles and re-run
  `lineage` to rebuild the removed folder.
- **`growth-model` fits one experiment per level of its grouping factor too**, when
  `analysis.factors.group_by` binds a factor other than the dose. Each (channel, level) gets its own
  dose-response, with `axis_factor` and `level` columns, in place of one pooled curve.
- A sample sheet missing that grouping factor for some position is refused by name. The warehouse's
  `v_ic50_across_dates` keeps each level apart once the database is rebuilt, and `study_explore`
  draws one curve per level.
- **`lineage_selection` refuses a level whose tree links fail division validation**, by
  `single_cell_analysis`'s rule. The level keeps its summary row with S_KL / Δ⟨s⟩ blank and no
  landscape, and is named in the message, `details.division_refused` and the figures' caption.
- New summary columns carry each level's division counts, keep fraction and status, and refused
  levels are counted in `n_positions_excluded_divisions`. Earlier `lineage_selection` outputs read
  stale until the stage is re-run.
- **`growth-model` fits a study per level of its grouping factor** when the members
  group by another factor than the dose: one dose-response per cell type and level in
  `greulich_model_results*.csv`. The explore notebook's Greulich panel does the same.
- **The installer and `friendchip self-update` ask to update pixi, and uv and marimo when the
  installer installed them**; Enter means yes. With no terminal nothing is asked or
  updated. An install from before this release is asked about pixi only.
- **Dependencies refreshed.** bioio 4.0 (reads of a `.nd2` and a `.lif` unchanged
  pixel for pixel), ty 1.1, xarray 2026.12, polars 2.2, pandas 3.1.2 and conda-forge rebuilds;
  no CUDA, PyTorch, CuPy, HDF5 or matplotlib change.
- **A fourth reporter background, the band**: with
  `acquisition.fluorescence_is_expression` on, `lineage` also writes `background_band_<channel>`. It
  is the median of the cell-free pixels at each cell's depth (a band `REPORTER_BAND_UM` high) across
  the chamber.
- Unlike the local background, the band does not take in a bright cluster's own spill. Every
  reporter view shows the four backgrounds side by side, and
  `movies.channels.<channel>.paint_background` accepts `band`.
- **Reporter experiments need `lineage` again**: until then their reporter analyses refuse the older
  tables, naming the missing column.
- **Segmentation reserves more memory per worker**: 3 to 13% more on movies of 40 to
  363 frames, and more on longer ones. It may run one worker fewer; the `effective cap=` line at its
  start says how many.

### Fixed

- **`growth_analysis --positions` no longer takes the other positions out of the interface results**. It recorded the roles of only those it ran. Later stages left the others out of
  `interface_<R>um`, and a run with no prototroph/auxotroph pair deleted those folders.
- The scope record now covers every position the config selects, and later stages name a position it
  lacks. `friendchip verify growth_analysis` says when the growth tables hold only the positions of
  a narrowed run.
- **`friendchip validate` no longer promises frame times from raw files that are not there**: with TIFFs placed by hand it says the constant interval is used.
- **`friendchip configure --init-only` names what it could not read without a raw file**: the positions, the channels, the pixel size and the frame interval.
- **A position whose files repeat a frame number is refused** by `denoising`,
  `segmentation`, `lineage`, `movies`, `data_quality` and the paired optical flow, which name two of
  the files and what to rename. `t001_c1.tif` and `t002_c1.tif` both read as frame 1.
- **A file that holds several images is refused**, with how many it holds. A
  timelapse stack placed under `Tiff/` gave empty masks and a run that reported success.
- **The analysis stages refuse growth rates fitted before `lineage` rebuilt the tracks**, on an unsplit experiment or one tracked once per split, and name
  `growth_analysis` as the stage to re-run. They read another tracking's rates without a word.
- **`growth_movies` fails a position one of whose two label stacks cannot be loaded**, naming the split, the channel and the file. It was drawn as a one-strain movie
  and reported as a success.
- **`data_quality` measures a medium switch with one frame interval throughout**. It
  refuses a `time_between_images_min` that is not a number above zero, and says when a switch is too
  close to the movie's start or end to measure.
- **`segmentation` fails a position whose Phase channel gave no frame when a channel is derived from
  Phase**, naming the folder and the channels lost. `friendchip verify` says the
  same, and also fails a declared red strain that gave no frame.
- **`explore.py`'s *Growth over time* names a frame interval that is not a number above zero**, where text was a traceback and 0 put every switch at 0 h.
- **A frame interval that is not a number above zero is refused in every stage that times growth on
  it**. Some read it as 0 or 5 min. A study gives such a member's untimed positions
  no hours.
- **`explore.py` no longer colours or plots the growth rates of an earlier tracking**: after a re-track the fitted table's ids name other cells. Both tabs say to re-run
  `growth_analysis`.
- **`segmentation` says which channel of a position failed and why**, where the
  message read `Pos01: unknown`.
- `friendchip plan` no longer repeats the run's notes on declared exclusions for `growth_analysis`
  and `growth_radius_analysis`.
- **On a plate that images a pair both ways round, `growth_analysis`'s own figures draw each cell
  type of a channel as its own series**. A swapped position's histogram names its own
  cells. Other plates' figures are unchanged.
- **`run_growth_model` called from Python refuses a table holding more than one split**, instead of fitting one dose curve over several media.
- **A negative wavelet strength is refused**: it denoised exactly as its positive
  value does. `friendchip verify denoising` and `plan` now refuse every denoising parameter the
  stage refuses.
- **`explore.py` refuses `(unsplit)` in the Individual Tracks and Spatial tabs while splits are
  declared**: the table behind it runs through every medium switch, so one slope
  spanned them. The message names the splits to pick from.
- **After tracking and `lineage` are re-run, the movies, the tracking viewer and
  `single-track-movie` no longer read the growth table fitted to the earlier tracks**. The log names the table, which stays on disk. Run `growth_analysis` for current
  rates.
- **`segmentation` derives GFP at a declared monoculture whose red channel was exported as an empty
  folder**; the position used to get no GFP masks at return code 0, and `plan` said
  redo every time.
- **`friendchip verify` no longer marks a successful stage as failed when a setting in the config is
  refused**. It exits 1, says why, keeps the reason in `Logs/`, and
  leaves the stage's report as it was.
- **`explore.py`'s Radius Correlation tab no longer draws the sweep table of another
  `output_prefix` whose name ends in this one**.
- **On a plate mixing orientations, `explore.py`'s *Box per level* draws a box per cell type**, where it pooled the two a channel carries. *One position's sliding windows*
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
- **A `growth_radius_analysis` rerun also removes another `output_prefix`'s raw and correlations
  tables spelt without the scope and split**, such as `<prefix>_raw.csv`, when the
  file's header is a sweep table's. The current prefix's tables are kept.
- **`growth_model`'s verification reads the sample sheet without printing its warnings again**. The fit is drawn under the one replicate gate the stage builds and its records
  name.
- **Depth x time maps: each panel labels "not tracked" from its own positions' frames**. A position or group tracked over fewer frames than the others was left blank
  there.
- **A group panel of those maps reads "in no split" only where a position its median rests on was
  tracked over the whole movie**, never for one the gate left out.
- **Wiki: every link to a page uses the one title the Home page gives it**, and a
  test catches a second spelling. The whole-movie splits section quotes the stale-cut advice in
  short pieces.
- **`friendchip plan` no longer says a derived GFP channel must be redone on every run when its
  exported folder holds no frames**: the run skips it, and segmentation's
  verification no longer expects derived masks there.
- **Segmentation no longer fails a declared monoculture over an invalid image angle when its red
  channel was never exported or is empty and no source is turned**.
  Such positions re-derive once, with the same masks.
- **`explore.py`: on a plate mixing orientations, the ridgeline draws one cell type**, chosen in its *Cell type* control. Normalising divides each by its own dose-0
  mean, not by one pooled over both.
- **`study_explore.py`: the half-inhibition-dose panel names an acquisition on one level of a
  grouping factor by that level**. A fit with no level beside levelled ones reads
  `not grouped`. A curve's level name no longer changes with the Normalise toggle.
- **`friendchip cleanup --config` lists, and with `--apply` removes, a stale split cut that
  `growth_analysis.selected_splits` leaves out**. Every stage refuses such a cut and
  none cuts it again. `friendchip status` names them (`--json`: `left_out_stale_cuts`).
- Neither tracking sweep of `cleanup` removes a folder reached through a symbolic link, at
  `Tracking/` or anywhere under it: the folder is listed as left. A scratch copy linked into a real
  experiment cannot delete in the real tree.
- **`friendchip cleanup --config` never removes a no-strain channel's masks, TIFFs or denoised
  copies reached through a symbolic link**: it lists them as left. Segmentation's
  own mask removal refuses a linked tree too.
- **A position number a float column wrote (`"2.0"`) reads as that position**,
  where it read as position 0; `"1.5"` names no position.
- **`data_quality`'s whole-movie switch job is admitted by the size of the tables it reads**, not a fixed 512 MiB. A long movie's jobs no longer run several at once on a
  budget none of them keeps.
- **The movies preview refuses what the render refuses**. Sampling for a percentile
  display range measures each position as the render does, and skips a crop past the
  frame or a stale denoised set.
- **A refusal line names its position once** in segmentation, denoising, movies and
  lineage, not `Pos01: Pos01: ...`.
- **study_explore: a stored dose curve of an acquisition on one level of its grouping factor is
  named by that level**, not "not grouped"; no plotted number changes.
- **explore: the ridgeline's Normalise divides by the zero-dose mean** of each
  channel within each grouping level when a dose is bound to another factor. It is refused where the
  Dose-response tab refuses.
- **explore: a split declared outside the tracked span says to re-run tracking and lineage**, and a cut made before its split was moved is no longer read as current.
- **Study explorers name the dose-0 mean a normalised view divides by**, not a
  "level-0 mean".
- **`growth_radius_analysis` removes the sweep's raw and correlations tables another
  `output_prefix` left** in the same split's folder, so the warehouse no longer reads
  them beside the current ones; the current prefix's tables are kept.
- **Depth x time maps label each panel's gaps from its own positions.** A position
  still tracked per split no longer reads "in no split" beside one tracked over the whole movie; it
  reads "not tracked".
- **An unsplit experiment's depth and interaction-model logs say "the unsplit run"**
  instead of split 'root', in the gate lines and in the interaction model's verify messages.

- **A `crop_stab_denoised` movie refuses a denoised set cut under other rectangles or another turn**, by name ("run denoising again"), in the run, the multipanel grid, the preview
  and the display-range sampling.
- **`friendchip batch` reads a stage as `friendchip status` does**, `--positions`
  runs included: a later one that failed or was killed makes the stage run again. Before a large
  batch, `friendchip status` shows which stages will run again.
- **data_quality: on a tree tracked over the whole movie, the medium-switch check reads the movie's
  own table** and checks a declared switch between two splits. The depth x time maps
  label that gap 'in no split'.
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
  change as stale.** The stage's records now hold the replicate gate and the factor
  bindings. Records written before this read as current.
- **Wiki: four analysis pages (Data Quality, Single-Cell Physiology, Lineage Selection, Growth
  Model) and three command pages open with what to do, how to read each figure, how to interpret it
  and the next step**. The full reference follows.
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
  selection left does not list its image**. Every stage and the next save would have
  refused that line.
- The Bio2TIFF run status line shows a refused Test or Start, not "Extraction has not started".

- **study_explore: the Custom comparison canvas draws each acquisition on the dose it binds**, each grouping level as its own trace. Traces that share no dose are drawn by
  level, with the reason. Normalise now works on an unsplit study.
- **`friendchip status` judges a movie's reads of lineage and growth_analysis by what the movie on
  disk painted per cell**, which `movies` now records
  (`details.cell_painted_channels`). A paint switched after the render no longer mis-flags it.
- **study_explore: the Growth panel draws, normalises and overlays the Greulich curve on the dose an
  acquisition binds, one line per grouping level**. It says why when the selection's
  doses cannot share one axis.
- **explore: the dose tab does not count a declared-excluded position among the grouping levels**, as `growth_model` does not. The Lineage Selection refusal note leaves the cause
  to the stage's own reason.
- **`friendchip status` no longer asks you to re-run a stage that skipped under an older version and
  was verified since**. It stops judging a whole-stage report once every selected
  position was re-run with `--positions`.
- `friendchip growth-database` records the commit of a stage run only as `--positions` shards, or
  none when the shards and the whole run came from different commits.
- **growth_depth_analysis and data_quality's steady-state check decide whether a depth x time value
  is a reporter's from one rule**. The exit speed can never take a reporter's
  exclusion footnote or tolerance.
- **Wiki: growth-significance-multi's exit-1 list says what the code refuses**:
  acquisitions that share no split; split schemes that merely differ are analysed split by split,
  exit 0.
- **`friendchip verify`: a stage that failed only on refused positions names them**
  (`N job(s) refused, first: …`), and a stage with nothing to do (a declared monoculture, no
  channel to denoise) reads `Verification passed — nothing to verify (<reason>)` instead of
  `0 output file(s) present`.
- **Lineage removes a refused position's `lineage/` folder whatever geometry an earlier run built it
  under**, if lineage's own record is in the folder. A rerun can delete these files;
  fixing the rectangles and re-running `lineage` rebuilds them.
- **Webapp: Remove chamber drops an image's exclusion line when the removed chamber was the last
  selected one it covered**, and says so with its reason. Every stage and the next
  Pipeline Settings save used to refuse that line.
- **Webapp: POST /api/generate-slurm with a `slurm` field that is not an object is refused with a
  400 saying so**, instead of a server error.
- **Webapp: a Bio2TIFF Test request refused before it starts shows the refusal's words on the page,
  not raw JSON.**
- **growth_model: each split directory's `_job.json` records the factors `group_by` and `dose`
  resolved to**, and `friendchip verify` calls a fit stale once the config binds
  others; records from earlier versions read as current.
- **lineage_selection names a refused or unvalidated level of an unsplit experiment by channel and
  level only**, no longer "root GFP 10".
- **growth-database types the `lineage_selection` table's `division_metrics_status` and
  `division_status_reason` as text on every build**. A warehouse whose every level
  passed can be queried on the reason.
- **Docs: the lineage_selection and data_quality `--test` reductions are named by their module
  constants**; `_TEST_MIN_TRACKS_PER_GROUP` (4) is new and tabled on the Lineage
  Selection page.
- **explore.py's dose–response tab fits the factor bound to `analysis.factors.dose`**, one curve per level of a different grouping factor, and names why when it
  cannot. It used to fit the grouping axis as if it were the dose.
- **explore.py's Lineage Selection tab names the levels whose division links were refused or could
  not be validated**, with the stage's reason; a refused level no longer vanishes
  from the chart unexplained.
- **Segmentation and denoising verification list a position whose crop/stabilisation rectangles the
  run refuses under `refused`, and fail**. Segmentation refuses such a position
  before segmenting any of its channels, and `plan` counts it as refused.
- The movie summary names each position that failed. A raw-file movie checks its rectangles against
  the raw file's frame size when there is no Tiff export.
- **With `segmentation.use_denoised`, a position whose denoised frames were cut under other
  rectangles or another turn is refused by name**: re-run denoising. `plan` and
  `verify` say the same.
- **`friendchip plan` no longer reports an unrelated error in segmentation's derivation step as a
  refused position.**
- **Webapp: a request body that is a list, string or number is refused with a 400 that says so** on every endpoint, instead of a 500; nothing is saved.
- **Webapp: the splits table and the Movies tab send frame numbers as typed**, so a
  fraction such as 12.5 is named by the save instead of being stored as 12.
- **growth_model: the second-fit (biomass-weighted) panel's legend no longer covers its IC50\*
  comparison box**; with many curves it moves to the right of the panel.
- **growth_model: a position in `growth_analysis.excluded_positions` no longer counts when one
  experiment's dose-response is split by its grouping factor**. A blank level on it
  is not a refusal, and a level only it carries adds no curve.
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
  on record for a stage**, `--positions` runs included. A stage run only with
  `--positions` was never judged.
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
- **A turned image with no crop is refused wherever the turn is applied**: lineage,
  data_quality and the multipanel and raw-file (`lif`) movies read or drew its mirrored corners.
  They also refuse rectangles that overlap or leave the frame.
- A bad hand-edited angle refuses the raw-file movie by name before the file is opened. `lif_no_crop_stab` movies are no longer turned, as the raw TIFF movie is not. A
  rerun changes these outputs for such a position.
- **movies: a multipanel panel with no frame in the movie's range is named once**,
  in the summary and `details.multipanel_blank_slots`, instead of a log line said twice on a retry.
- **movies: with no `multipanel_assignments`, a selected position with no frames is named as
  left out of the grid**, in `details.multipanel_blank_slots` with `slot` empty.
- **Remove chamber keeps the folded chamber's own exclusion reason** under the
  image's name. The image's own line goes, and the message names its reason.
- **A frame number must be whole in a Pipeline Settings save.** A timelapse label
  with another start frame (12.5, true, an infinity) is dropped; a splits row with such a start or
  End not saved, as the save says.
- A splits End that is not a number is named and its row not saved, where it became an open end. The
  Work-locally endpoints refuse a request body that is not a JSON object with a clear message.
- **A declared exclusion naming an image cut into chambers covers every selected chamber of it, now
  or later.** A save keeps the image's line as typed, and a chamber ticked later is
  excluded with the image's reason.
- An image's exclusion with no selected chamber, or no reason, is refused by the image's own name.
  An unselected chamber is never refused by a name you did not type. Chamber lines saved earlier are
  kept.
- **A cell type with no declared role is drawn in its fluorophore's colour**
  by `growth-model` on a study and the explore notebook, never in the colour the preset gives a role.
- **A turned image with no crop rectangle is refused by name** in denoising,
  segmentation, paired optical flow and movies: the turn fills the frame's empty corners with a
  mirrored picture. Draw a crop on the Crop / Stab page.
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
- **Webapp saves say what they changed silently.** The save's line names a Pipeline
  Settings number or a Movies display bound that is not a number, and a dropped timelapse label. A
  non-finite display bound is refused.
- **Webapp: the Config health banner says what reads a quoted notification switch.**
  The notification senders warn and read it as off (`smtp_starttls` as on); the stages never refuse
  it.
- **`growth_significance` results from a `--positions` run no longer pass a full verify.** Each scope's record, `_significance_run.json`, names the growth table and the
  positions. `friendchip verify` and `friendchip status` read a folder from other positions or a
  changed table as stale.
- **Figure fixes in the radius and interaction analyses.** The `partner_effect_<R>um`
  panels follow the declared split order, and the ℓ_s cross-check's level labels no longer print
  over one another.
- The partner-growth hexbin's title names a numeric level by the axis label ("Antibiotic (µM): 12"),
  and a bin behind its legend no longer reads as an unlabelled entry.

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
- **`friendchip self-update` rewrites the launcher after a move** when `~/.local/bin/friendchip`
  names the install it updated (`install.sh --launcher-only`, new). A launcher for another install
  is left alone, and a failed rewrite only warns. It takes effect from the next update on.

### Added

- **The README opens with a growth movie of the demo co-culture**: every cell
  outlined, the two strains in their colours, each cell brighter the faster it grows, rendered
  by `growth_movies` from the example dataset.

### Fixed

- **`friendchip status` no longer blames a stage's report on the coupled gate when the report only
  lost its run's details.** It names such stages in their own warning (`--json`:
  `details_lost`) and asks for the same re-run.
- **`growth_time_analysis` verification lists nothing missing when its outputs are only stale**; it used to report one phantom missing file beside the stale records.
- **Wording that lagged two earlier fixes:** the Movies grid labels a slot naming an
  image since cut into chambers "drawn uncut". The explore notebook names a split
  `growth_analysis.selected_splits` leaves out as skipped, not "not cut yet".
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

[Unreleased]: https://github.com/cxen/FriendChip/compare/v1.10.0...HEAD
[1.10.0]: https://github.com/cxen/FriendChip/compare/v1.9.0...v1.10.0
[1.9.0]: https://github.com/cxen/FriendChip/compare/v1.8.0...v1.9.0
[1.8.0]: https://github.com/cxen/FriendChip/compare/v1.7.0...v1.8.0
[1.7.0]: https://github.com/cxen/FriendChip/compare/v1.6.0...v1.7.0
[1.6.0]: https://github.com/cxen/FriendChip/compare/v1.5.1...v1.6.0
[1.5.1]: https://github.com/cxen/FriendChip/compare/v1.5.0...v1.5.1
[1.5.0]: https://github.com/cxen/FriendChip/compare/v1.4.0...v1.5.0
[1.4.0]: https://github.com/cxen/FriendChip/compare/v1.3.0...v1.4.0
[1.3.0]: https://github.com/cxen/FriendChip/compare/v1.2.0...v1.3.0
[1.2.0]: https://github.com/cxen/FriendChip/compare/v1.1.1...v1.2.0
[1.1.1]: https://github.com/cxen/FriendChip/compare/v1.1.0...v1.1.1
[1.1.0]: https://github.com/cxen/FriendChip/compare/v1.0.4...v1.1.0
[1.0.4]: https://github.com/cxen/FriendChip/compare/v1.0.3...v1.0.4
[1.0.3]: https://github.com/cxen/FriendChip/compare/v1.0.2...v1.0.3
[1.0.2]: https://github.com/cxen/FriendChip/compare/v1.0.1...v1.0.2
[1.0.1]: https://github.com/cxen/FriendChip/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/cxen/FriendChip/releases/tag/v1.0.0
