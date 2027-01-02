# CLI Common Flags

Every **stage** command takes the flags on this page, from `bio2tiff` to the last analysis. The separate tools
(`growth-model`, `aggregate` and others) have flags of their own, described on their pages. This page also covers
the environment variables, `friendchip --version` and `friendchip cleanup`.

## The shared stage flags

| Flag | What it does |
|---|---|
| `--config <path>` | The experiment's `friendchip_config.json`. |
| `--source-dir <path>` | The experiment directory, instead of `--config`. FriendChip reads `friendchip_config.json` inside it. |
| `--test` | **Reduced run**: a few positions and frames, written to a `Verifications/` folder. Use it to check a stage's settings before the full run. Safe — never touches real outputs, and leaves the experiment's config as it was. See [What `--test` reads](#what---test-reads). |
| `--positions Pos01,Pos02` | Process only these positions, **for this run only**. Use the folder names, with commas and no spaces. For an analysis, read [`--positions` on an analysis](#--positions-on-an-analysis-replaces-it-does-not-patch) first. `bio2tiff` refuses it. |
| `--force` | Compute everything again, whatever is already on disk ([`--force`](#--force) below). |
| `--print-plan`, `--dry-run` | Print the stage's plan and run nothing. Both do the same (below). |
| `--interactive` | Open the config webapp when the stage's config is incomplete (below). |
| `--progress {auto,on,off}` | The live progress display. `auto` (default) shows it only on a real terminal, `on` always, and `off` prints a plain log. |

Any other command has flags of its own, and a shared name can mean something else there: see its page.

### Which experiment a command works on

Give **one** of `--config` and `--source-dir`. With neither, the stage looks for `friendchip_config.json` in the
directory that `friendchip` runs in.

With **both**, the config must be `<--source-dir>/friendchip_config.json`. Otherwise the stage stops with exit code 1
(*Refusing to use experiment config outside the experiment directory*).

### Under `pixi run`, that directory is the FriendChip checkout

`pixi run … friendchip <command>` and the installer's `friendchip` command run in the FriendChip checkout, not in your
shell's directory. A **relative** path such as `--source-dir .` or `--config friendchip_config.json` is then looked up
inside the checkout.

- Give an absolute path, or write `--source-dir "$PWD"`.
- Inside `pixi shell -e <env>`, `friendchip` runs in your shell's directory, and a relative path works.
- This holds for every command that reads `friendchip_config.json` by default, not only for the stages.
- A relative `--config` that finds no file is tried once more with a leading `/`. For example,
  `--config mnt/data/<experiment>/friendchip_config.json` then reads
  `/mnt/data/<experiment>/friendchip_config.json`. `--source-dir` is not tried again.

### `--print-plan` and `--dry-run`

They print JSON with `stage`, `title`, `runner_module`, `checks` and `command`.

- `checks` holds the stage's validation messages: settings, rectangles and missing input. The sample sheet is not
  checked here.
- The exit code is 1 when `checks` is not empty.
- Only the JSON goes to standard output, so `| jq` works.
- The plan lists no positions, channels, splits or frames. To see what a re-run would redo, use `friendchip plan`
  ([[Command validate plan verify]]).

### `--interactive`

When the stage's config is incomplete, it opens the webapp. Fill in what is missing and close the webapp. The stage
then reads the config again and runs.

- The webapp opens on its usual page, not at the missing setting.
- With `--source-dir` and no config there, it first writes a default config into that directory.
- `--positions` and `--source-dir` still apply after the webapp closes.
- With a complete config, the flag has no effect.

### The progress display

It shows an overall bar, a row per position and the latest events. A running position also has its own bar where the
stage reports progress inside a job:

| Stage | The position's bar counts |
|---|---|
| `bio2tiff`, `denoising`, `tracking`, `lineage`, `growth_movies`, `growth_radius_movies` | frames |
| `optical_flow` | frame pairs |
| `segmentation` | channels |
| `data_quality` | checks |

`FRIENDCHIP_PROGRESS` sets it too. Use `off` when you save the output to a file.

## `--positions` on an analysis replaces; it does not patch

What the flag does depends on the stage:

| Stage | With `--positions` |
|---|---|
| `denoising`, `segmentation`, `accessory_masks`, `tracking`, `lineage`, `proximity`, `optical_flow`, `growth_of` | Redoes the folders of the positions you name. The other positions' results stay as they were. |
| `growth_movies`, `growth_radius_movies` | Redoes the movies of the positions you name, and keeps the others'. |
| `growth_analysis`, `growth_time_analysis`, `growth_radius_analysis`, `growth_depth_analysis`, `growth_significance`, `single_cell_analysis`, `interaction_model`, `lineage_selection`, `growth_model` | Analyses **only the positions you name, and replaces the pooled tables** with those alone. |
| `data_quality` | Checks only the positions you name, and writes to a folder of its own (below). |
| `bio2tiff` | Refused, exit code 1, before it exports anything. Choose the positions on the webapp's Bio2TIFF page (`positions.mark_and_find_groups_selection`). |

**After you repair one position, run the analyses without `--positions`.** `friendchip reanalyse` runs them all. Use
the flag on an analysis only for a quick look, then run that analysis again over every position.

For example, `growth_analysis --positions Pos03` leaves a `growth_data.csv` that holds Pos03 and nothing else.

- Every analysis that reads that table then sees one position. The analyses that read the tracks themselves (growth
  over time, depth, the interface movies) still cover every position, in every scope.
- `friendchip verify growth_analysis` reports it until you run the stage again without the flag.
- `growth_time_analysis` keeps the other positions' own `Pos*` figures, but makes its `all_positions_*` tables and
  pooled curves again from the named ones.
- `growth_significance`, `single_cell_analysis`, `interaction_model`, `lineage_selection` and `growth_model` say
  *Narrowed by positions.selected (--positions) to …*, and list the positions in `details.positions_selected`.
  `friendchip status` calls their output stale until they run again without the flag.
- `growth_significance` and `growth_model` read only the named positions' rows of each scope's `growth_data.csv`.
  Their sparse and coupled gates then judge those rows.
- `friendchip growth-model` over a study, or on a table by path, is never narrowed by an experiment's positions.

**`data_quality`** writes a narrowed run to `whole_chamber/data_quality_selected_positions/`. The verdict in
`data_quality/` stays the last full run's, and `aggregate`, `growth-database`, the study statistics and
`friendchip status` read that one. The narrowed verdict's `coverage` block has `positions_selected` and `sampled`
([[Analysis Data Quality]]).

### A position you excluded, under `--positions`

An exclusion (`growth_analysis.excluded_positions` or `acquisition.reporter_excluded_positions`) is checked against
the config file, not against `--positions`:

- `--positions Pos01,Pos03` runs on an experiment that excludes Pos02, and still reports the exclusion.
- An exclusion that names a position outside `positions.selected` stops the stage with exit code 1, with or without
  the flag.
- When the config selects no positions, the exclusion is checked against the `PosNN` folders under
  `paths.tiff_directory` (default `Tiff/`) and `Tracking/`. A position with no folder gives a warning in the log, and
  the stage runs.

## What `--test` reads

**A test run reads the real tree and writes only under `Verifications/`.** It previews one stage on the full output of
the stages before it. On a new experiment, work in this order for each stage: test it, then run it in full, then test
the next. `lineage --test`, for example, needs a full `tracking` run.

The growth analyses read the real lineage and `proximity` tables and the real `growth_scopes.json`. The check for
sparse chambers counts the real cells.

**Three stages read another stage's test output instead:**

| Stage under `--test` | Reads |
|---|---|
| `data_quality` | `Growth_rates_analysis/Verifications/whole_chamber/growth_data.csv`, from `growth_analysis --test`, for its biomass-weighted advice only |
| `interaction_model` | the range table that `growth_radius_analysis --test` wrote |
| `growth_of` | `Optical_flow_analysis/Verifications/`, the flows that `optical_flow --test` wrote |

`growth_significance --test` and `growth_model --test` read the **full** run's `growth_data.csv` of each scope, because
a test table holds too few positions for a statistic or a fit. Without a full table, each stops and says so.
`growth_model --test` writes under `Growth_rates_analysis/Verifications/<scope>/growth_model/`.

### Where the test output goes

Beneath `Verifications/` the layout is the real one:

| Stage | Test output |
|---|---|
| `tracking` | `Tracking/Verifications/PosNN/<Channel>/tracking_output/` |
| `lineage` | `Tracking/PosNN/<Channel>/Verifications/lineage/` |
| `proximity` | `Tracking/PosNN/<Channel>/lineage/Verifications/proximity_strack.csv`, with `_proximity_job.json` |
| `growth_analysis` | `Growth_rates_analysis/Verifications/<scope>/growth_data.csv` |
| `growth_time_analysis` | `Growth_rates_analysis/Verifications/<scope>/time_analysis/` |
| `growth_radius_analysis` | `Growth_rates_analysis/Verifications/whole_chamber/radius_analysis/` |
| `single-track-movie` | `Movies/single_track/Verifications/` |
| `accessory_masks` | **in place**, beside the segmentation masks |

- On an experiment that an older version tracked split by split, `lineage` and `proximity` write inside each
  `<Channel>/<split>/` folder instead.
- `growth_analysis --test` empties `Growth_rates_analysis/Verifications/` first.
- You can delete any `Verifications/` folder. Only the three test runs above read one, and no stage resumes from one.
- `accessory_masks --test` can write in place because each mask depends on one input mask and on no setting. The
  frame it writes is identical to the one a full run writes.

### What each stage reduces to

The names are the stage commands as typed, `friendchip <stage> --test`.

| Stage | Reduction under `--test` |
|---|---|
| `bio2tiff` | the first raw file, the first position of its first group, one frame |
| `denoising` | the highest-numbered position, the first `denoising._TEST_MAX_FRAMES` frames of each channel |
| `segmentation` | the highest-numbered position, the first frame of each channel |
| `accessory_masks` | the highest-numbered position, the first mask of each channel |
| `tracking` | the highest-numbered position, its **last `tracking.TEST_FRAME_COUNT` mask frames of the declared split span** (of every mask when no split is declared), so usually only the last split. Its record gives the frames it tracked. |
| `lineage` | the highest-numbered position, the **first** tracking output of each channel, its first `lineage.TEST_RUN_FRAMES` frames at most. A channel tracked over the whole movie has one output; on an older tree it is the first split by name. |
| `proximity` | the highest-numbered position, every split (on a whole-movie tree, the movie once) |
| `optical_flow` | the highest-numbered position, the first frame of its frame range (of its Phase images when no range is set) and the `optical_flow._TEST_FRAME_SPAN` frames after it, no visualisations |
| `growth_of` | the highest-numbered position, the first selected split |
| `growth_analysis` | the highest-numbered position at the lowest and at the highest level of the grouping factor (one position when ungrouped). On a whole-movie tree it cuts the splits into a scratch folder. |
| `growth_time_analysis` | the same positions as `growth_analysis`, each split cut to its first frame and the `growth_time_analysis.TEST_MAX_FRAMES` frames after it |
| `growth_radius_analysis` | the highest-numbered position, the first `growth_radius_analysis.TEST_MAX_RADII` radii of the sweep plus the configured distances |
| `interaction_model`, `data_quality`, `growth_depth_analysis`, `single_cell_analysis`, `lineage_selection` | the first `interaction_model._TEST_MAX_POSITIONS` / `data_quality._TEST_MAX_POSITIONS` / `growth_depth_analysis._TEST_MAX_POSITIONS` / `single_cell_analysis._TEST_MAX_POSITIONS` / `lineage_selection._TEST_MAX_POSITIONS` tracked positions of the selection, with smaller minimum group sizes where a stage has one |
| `growth_significance` | the first `growth_significance._TEST_MAX_CHANNELS` channels, the first `growth_significance._TEST_ROWS_PER_GROUP` rows per channel and level |
| `growth_model` | no reduction: the full run's table of each scope |
| `growth_movies` | the first position, each split's first `growth_movies._TEST_FRAMES` frames. Earlier test movies are removed first, and no resume record is written. |
| `growth_radius_movies` | the first position, `growth_radius_movies._TEST_FRAMES_PER_MOVIE` frames per movie inside its split, no resume record |
| `movies` | the first position, its first `movies._TEST_FRAMES` frames |
| `single-track-movie` | one position: `--pos` when given, else the first |

The counts are these constants:

| Constant | Value |
|---|---|
| `friendchip.runners.denoising._TEST_MAX_FRAMES` | 3 (frames of each channel, from the start) |
| `friendchip.runners.tracking.TEST_FRAME_COUNT` | 10 (the last mask frames, over every split together) |
| `friendchip.runners.lineage.TEST_RUN_FRAMES` | 5 (frames per table) |
| `friendchip.runners.optical_flow._TEST_FRAME_SPAN` | 10 (frames after the first, so 11 in all) |
| `friendchip.runners.growth_time_analysis.TEST_MAX_FRAMES` | 60 (frames after each split's first, so at most 61 in all) |
| `friendchip.runners.growth_radius_analysis.TEST_MAX_RADII` | 5 (radii, before the configured distances are added) |
| `friendchip.runners.interaction_model._TEST_MAX_POSITIONS` | 2 (tracked positions) |
| `friendchip.runners.data_quality._TEST_MAX_POSITIONS` | 2 (tracked positions) |
| `friendchip.runners.growth_depth_analysis._TEST_MAX_POSITIONS` | 2 (selected tracked positions) |
| `friendchip.runners.single_cell_analysis._TEST_MAX_POSITIONS` | 2 (selected tracked positions) |
| `friendchip.runners.lineage_selection._TEST_MAX_POSITIONS` | 2 (selected tracked positions) |
| `friendchip.runners.growth_significance._TEST_MAX_CHANNELS` | 2 (channels, in sorted order) |
| `friendchip.runners.growth_significance._TEST_ROWS_PER_GROUP` | 5 (rows per channel and level) |
| `friendchip.runners.growth_movies._TEST_FRAMES` | 10 (frames per split) |
| `friendchip.runners.growth_radius_movies._TEST_FRAMES_PER_MOVIE` | 10 (frames per movie, inside its split) |
| `friendchip.runners.movies._TEST_FRAMES` | 20 (frames, from the start) |

## `--force`

Computes everything again, and ignores output that a stage would otherwise reuse:

```bash
friendchip reanalyse --config <experiment>/friendchip_config.json --force
friendchip growth_radius_analysis --config <experiment>/friendchip_config.json --force
```

**You rarely need it.** A stage reuses a result only after it checks its record: the files are there, and the settings
and inputs are unchanged. A changed setting, a new sample sheet, a deleted file or an unfinished run makes the stage
compute again by itself. The log says why ([[Command validate plan verify]] → *When a job is skipped*).

**Use it when the code changed but your inputs and settings did not.** After an upgrade whose release notes say that a
stage's outputs changed, a plain re-run keeps the old files and still reports success.

- It works on `reanalyse` and on every stage command. It is never saved in the config.
- Every stage that resumes then redoes every job, and the log says `forced: recomputing regardless of any record`.
- `growth_analysis` fits its growth windows again, even with `growth_analysis.calculate_growth` off.
- These stages never skip work, so the flag changes nothing: `denoising`, `accessory_masks`, `proximity`,
  `growth_of` and `growth_model`.
- `friendchip plan --force` previews the forced run.

**`bio2tiff --force`** reads the whole raw file again and exports every frame, which is slow over a network share:

```bash
friendchip bio2tiff --config <experiment>/friendchip_config.json --force
```

A changed `acquisition.digitizer_bits` or `contrast_adjustment` is normally noticed without it. The exception is a
`Tiff/` folder whose export record holds no settings (*Edge cases* below).

## Environment variables

All are optional, and apply to the runs you start from that shell.

| Variable | Values | What it does |
|---|---|---|
| `FRIENDCHIP_PROGRESS` | `auto` / `on` / `off` / `plain` | As `--progress`, which wins over it. `plain` means `off`; the flag refuses that word. |
| `FRIENDCHIP_PARALLEL_BACKEND` | `native` / `process` / `thread` / `serial` | How a stage runs its jobs, over `compute.backend` in the config. For debugging: leave it unset for real runs (below). |
| `FRIENDCHIP_WORKER_CONSOLE_LEVEL` | `debug`, `info`, `warning`, `error`, `critical`, or `off` (also `none`, `silent`) | How much of the workers' log reaches the terminal (below). |
| `FRIENDCHIP_FIGURE_DPI_CAP` | a number | The highest resolution at which analysis figures are saved, normally 300 dpi. Leave it unset for real runs. Anything but a number is ignored. |
| `FRIENDCHIP_NO_UPDATE_CHECK` | `1` | Turns off the check for a newer release. Any value does, except empty, `0`, `false`, `no` and `off`. The check is always off inside a SLURM job ([[Configuration and the Webapp]] → *The update notice*). |
| `DO_NOT_TRACK` | `1` | The same, for the variable that many tools share. |

**`FRIENDCHIP_PARALLEL_BACKEND`**:

- **`thread` and `serial` run `segmentation` and `tracking` without the GPU**, and the stage's start line says so.
  Tracking can then link cells differently from a run on the GPU.
- Some loops always use threads: the positions of `bio2tiff`, the frames of `growth_movies` and
  `growth_radius_movies`, and `segmentation` without a GPU unless the value is `serial`.
- An unknown value runs `native` and logs a warning. `ray` reads as `native`.

**`FRIENDCHIP_WORKER_CONSOLE_LEVEL`**:

- By default the workers follow the level of the main process, or `warning` when it has no console.
- An unknown value logs a warning and keeps the default.
- While the progress display is on, the workers print nothing. Use `--progress off` to see them.
- The log under `Logs/` always keeps every line.

## Stage aliases

| Alias | Full stage |
|---|---|
| `segment` | `segmentation` |
| `track` | `tracking` |

An alias works as a command, after `verify`, after `validate --stage` and `plan --stage`, and in `friendchip batch`.
Reports carry the full stage's name.

**Stage names have underscores** (`growth_analysis`, `data_quality`).
With a hyphen, `friendchip growth-analysis`, the name is refused (`invalid choice`). The hyphenated commands are separate tools: `growth-model` (not the stage
`growth_model`), `growth-significance-multi`, `growth-database`, `single-track-movie`, `generate-slurm`,
`import-tiffs`, `montage-review` and `self-update`.

## `friendchip --version`

Prints the installed version, then one line about the latest release:

    friendchip 0.20.0
    FriendChip 0.21.0 is available (you have 0.20.0). Full changelog: https://github.com/cxen/FriendChip/blob/v0.21.0/CHANGELOG.md  How to update: run `friendchip self-update` (https://github.com/cxen/FriendChip/wiki/Getting-Started#updating)

| Second line | Meaning |
|---|---|
| `latest release: 0.20.0; this install is up to date` | No update is needed. |
| `latest release: unknown (…)` | GitHub could not be reached. |
| `update check off (…)` | `FRIENDCHIP_NO_UPDATE_CHECK` or `DO_NOT_TRACK` is set, or you are inside a SLURM job. |

On a shared install that another account owns, the line names that account instead of the command
([[Getting Started]]). It asks GitHub at most about once a day, and waits for `CHECK_TIMEOUT_S` at most
([[Configuration and the Webapp]] → *The update notice*).

## `friendchip cleanup`

Removes what a killed run left behind. **Without `--apply` it only lists.**

```bash
friendchip cleanup                                                        # list temporary folders
friendchip cleanup --config <experiment>/friendchip_config.json           # also list inside the experiment
friendchip cleanup --config <experiment>/friendchip_config.json --apply   # delete what it lists
friendchip cleanup --config <experiment>/friendchip_config.json --outlines  # also list old outline files
```

Read the list before you add `--apply`. Deleted files cannot be brought back.

| What it finds | Needs `--config` | Held back while a run uses this config |
|---|---|---|
| temporary frame folders of a killed run, in `/tmp` and `TMPDIR` | no | no: each folder names its own process |
| folders of a channel that holds no strain | yes | **no** |
| macOS junk files | yes | **no** |
| orphaned temporary files and staging folders | yes | yes |
| per-split tracking folders that a re-track replaced | yes | yes |
| stale cuts of a split that `growth_analysis` leaves out | yes | yes |
| outline files of an earlier version, beside the masks | with `--outlines` too | yes |

**Held back** means that they are listed and none is removed, even with `--apply`. A run counts when its `--config`
names this config. `batch`, `cleanup` and `notify` do not count. The check works on Linux only, and sees only runs on
this machine. **Before you use `--config … --apply`, let every run on the experiment finish.**

**Result and exit code.** `--apply` confirms each deletion on disk before it counts it:
`Removed: 3 of 4 frame temp dir(s), 812 MiB reclaimed; 1 could not be removed`. It names what it could not remove, with
the reason, and exits with 1. What it lists as `left` does not change the exit code. Without `--apply` the exit
code is 0. The command stops no process: a worker exits by
itself within seconds when its run is killed.

### Temporary frame folders

Safe to run beside a healthy job: the name of each folder holds the number of the process that made it. While that
process lives, the folder is kept. Once it is gone, the folder is listed at any age. A folder without a number is listed
after 15 minutes. Only folders that you own are listed.

### `--config` — the directories of a channel with no strain

When the sample sheet declares that a channel holds **no strain at a position**, that position should have no folder
for the channel. An older FriendChip could write one, and tracking would read it as a second strain. These are
listed, and deleted with `--apply`:

- the masks: `Segmentation_masks/PosNN/<channel>` and `<channel>_omnipose`;
- **the exported TIFFs**: `Tiff/PosNN/<channel>`;
- the denoised copies: `Denoised_images/<method>_<params>/PosNN/<channel>`.

The choice comes from the sheet's `Species` column, and it deletes nothing when the sheet cannot say. **Check the
sheet first**: a wrong `Species` entry makes a real channel look empty. The raw `.lif`/`.nd2` files are never touched,
so you can export and segment the channel again. Under `Tiff/`, the `meta/` folders and every channel with a strain stay.

A folder behind a symbolic link is printed as `left: <directory>/ (reached through a symbolic link …)` and is never
deleted, with or without `--apply`. Deleting it would delete from the real experiment, for example when a scratch copy
links to it. The check covers every folder below the experiment folder. With `paths.tiff_directory` set to `"."`, it
starts at each position folder for the TIFFs. The experiment folder itself may be a link.

### `--config` — macOS junk files

It lists `.DS_Store` and AppleDouble `._*` files anywhere in the experiment.

- A `._*` file counts only when its content is AppleDouble and it is no larger than 1 MiB. Any other is listed as
  *left, not verified as junk*.
- Symbolic links are not followed or removed.
- `.Trashes`, `.Trash`, `.Spotlight-V100`, `.fseventsd` and `.TemporaryItems` are never entered. A Trash can hold a
  deleted acquisition.
- A `__MACOSX` folder is removed only once the sweep has emptied it.

Resume records ignore these files. A record written while junk was in a channel folder still counts it, so that stage
runs there once more.

### `--config` — orphaned temp files

A killed run can leave the file it was writing, beside the output. No stage reads it. These names are listed:
`*.partial`, `tmp*.tmp` and `<stem>.tmp.mp4`.

- A name with a `lif` or `nd2` part is never swept, nor is any `.lif`, `.nd2`, `.tif` or `.tiff` file.
  `run.lif.<random>.partial` can be a raw file that is still being copied.
- A file changed in the last 15 minutes is kept and named, because a run may be writing it.
- Symbolic links are not followed or removed.
- The search covers the whole experiment, so it can take several minutes on a network share.

**Staging folders.** `growth_significance` writes each scope into `significance_fcpid<pid>_<random>.partial/` first, and
moves the files when the scope is finished. A killed run leaves that folder. It is removed whole only when its process
no longer exists on this machine **and** nothing inside it changed in the last 15 minutes. One that holds a name with a
`lif` or `nd2` part is listed and kept.

### `--config` — per-split tracking folders a re-track replaced

An older tree has one tracking folder per split, `Tracking/PosNN/<Channel>/<split>/`. After you track such an
experiment again, over the whole movie, the split folders stay on disk and nothing reads them. They can be large:

    superseded:  <experiment>/Tracking/Pos01/GFP/starved/  (190 MiB)
    Would remove: 120 per-split tracking folder(s) superseded by their channel's whole-movie tracking and lineage, 10.7 GiB

- A folder is listed only when the channel's whole-movie tracking **and** lineage are complete. Until then the analyses
  still read it, and it is shown as `left: … (the channel's whole-movie lineage is not built yet: run lineage)`.
- Only a folder with a `tracking_output/` or a `lineage/` counts. The channel's own `tracking_output/` and `lineage/`,
  `Verifications/`, `meta/` and your own folders are not listed.
- A folder reached through a symbolic link (the folder, its channel or position folder, or `Tracking/` itself, as in a
  scratch copy linked into the real one) is listed as left and never removed.
- A folder that holds any name with a `lif` or `nd2` part is listed as left and kept.
- Every position and channel under `Tracking/` is searched, whatever `positions.selected` says.

`friendchip status` names them too ([[Command status]] → *Per-split tracking folders a re-track replaced*).

### `--config` — stale cuts of a split `growth_analysis` leaves out

On a channel tracked over the whole movie, `growth_analysis` cuts each split's tables into
`Tracking/PosNN/<Channel>/lineage/splits/<split>/` ([[Analysis Stage Commands]] → *Splits on a whole-movie tree*). A
cut goes stale when you move the split, or when `lineage` rebuilds the movie's table. Every stage then refuses it until
`growth_analysis` makes it again. It never does so for a split that `growth_analysis.selected_splits` leaves out:

```text
stale cut:   <experiment>/Tracking/Pos01/GFP/lineage/splits/starved/  (cut to frames 10-20, but the split is declared over 12-20 now; growth_analysis.selected_splits leaves it out, so no stage cuts it again: `friendchip cleanup --config <config>` lists it and with --apply removes it, so the split is skipped, or select it in growth_analysis.selected_splits and re-run growth_analysis)
Would remove: 1 stale split cut(s) of split(s) growth_analysis.selected_splits leaves out, which every stage refuses and no stage cuts again
```

You can remove the cut, and the stages then skip the split with a warning. Or select the split and run
`growth_analysis` again.

- Not listed: a current cut, a cut of a selected split, and a cut of a split that the config no longer declares. A real
  `growth_analysis` run removes that last kind.
- Only the cut's own folder is removed. The movie's tables and stacks, the other cuts and your own files stay.
- A cut reached through a symbolic link (the cut, `splits/`, `lineage/`, its channel or position folder,
  or `Tracking/` itself) is listed as left and never removed.
- A cut that holds any name with a `lif` or `nd2` part is listed as left and kept.
- Every position and channel under `Tracking/` is searched, whatever `positions.selected` says.

`friendchip status` names them too ([[Command status]] → *Stale cuts of a split `growth_analysis` leaves out*).

### `--config --outlines` — outline files of an earlier version

Earlier versions wrote a `<stem>_cp_outlines.tif` beside every mask. No stage writes or reads these files now,
and they double every listing of a mask folder. They are pipeline outputs, so `cleanup` looks for them only when you
add `--outlines`:

```bash
friendchip cleanup --config <experiment>/friendchip_config.json --outlines           # list
friendchip cleanup --config <experiment>/friendchip_config.json --outlines --apply   # delete
```

It lists each mask folder with its number of outline files, then the total number and size. A file is removed only
when all of these hold:

- it is under the experiment's `Segmentation_masks/`;
- its name ends in `_cp_outlines.tif`;
- the mask `<stem>_cp_masks.tif` is in the same folder.

An outline file with no mask beside it is listed as `left` and kept. A `<stem>_outlines.jpeg` is never touched:
`accessory_masks` still reads it. A mask folder reached through a symbolic link is left whole. `--outlines` without
`--config` is refused, and the other `--config` sweeps run as usual.

**Shadow masks.** `accessory_masks` once made each shadow from the outline file, and its record remembers that. When
such a record exists, the command says so. After the removal, `friendchip verify accessory_masks` reports that
folder's inputs as changed. Run `accessory_masks` once: it writes the same shadow masks from the masks alone.

## Edge cases

| What you have | What to do |
|---|---|
| A `Tiff/` folder whose export record holds no settings, and you changed `acquisition.digitizer_bits` or `contrast_adjustment` | Run `bio2tiff` once with `--force`. Without it, every old frame is kept and the run still reports success. Only turning `contrast_adjustment` off is noticed without the flag. |
| `GrowthRate_verification/` or `GrowthTimeRate_verification/` folders | Old test output. You can delete them. |
