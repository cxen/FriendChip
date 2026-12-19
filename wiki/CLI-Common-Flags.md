# CLI Common Flags

Every **stage** command (bio2tiff, denoising, segmentation, tracking, lineage, accessory_masks,
optical_flow, growth_of, and all the analysis stages) shares the same set of flags. Rather than
repeat them on each page, they are documented once here. The standalone tools (`growth-model`,
`aggregate`, etc.) have their own flags, documented on their own pages.

## The shared stage flags

| Flag | Type | What it does | When you'd use it |
|---|---|---|---|
| `--config <path>` | path | Path to `friendchip_config.json`. | The normal way to point a stage at an experiment. |
| `--source-dir <path>` | path | Experiment directory; FriendChip looks for `friendchip_config.json` inside it, and takes this directory as the experiment's source directory for this run (not saved). Usually given instead of `--config`; see below for both together. | When it's quicker to give the directory than the full config path. |
| `--test` | flag | **Reduced run**: one position in most stages, the highest-numbered (and a reduced frame range in stages that support it; each stage's counts are in the table below), read from the real tree and written to a `Verifications/` subdirectory instead of the real output tree. See [What `--test` reads](#what---test-reads). | Confirm a stage's settings before its full run. Safe — never touches real outputs, and leaves the experiment's config as it was. |
| `--positions Pos01,Pos02` | csv | Process only these positions, overriding the config **for this run only** (not saved). `bio2tiff` refuses it. | Re-run a few failed positions, or debug one, in a stage that writes a folder per position (`denoising` to `lineage`, `proximity`, `optical_flow`, `growth_of`). Not to patch an analysis's pooled tables: see [`--positions` on an analysis](#--positions-on-an-analysis-replaces-it-does-not-patch). |
| `--dry-run` | flag | Print the same JSON plan as `--print-plan` and exit, without doing the work. | Same as `--print-plan`. |
| `--print-plan` | flag | Print the stage's plan as JSON and exit: `stage`, `title`, `runner_module`, `checks` (the stage's validation messages: settings, crop/stab rectangles, upstream output; not the sample-sheet identity check) and `command`. It lists no positions, channels, splits or frame ranges. Exits 1 when `checks` is not empty. Stdout holds the JSON and nothing else; any warning goes to stderr, so `\| jq` works. | See a stage's validation messages without launching it. For what a re-run would redo, use `friendchip plan` ([[Command validate plan verify]]). |
| `--interactive` | flag | No prompts. If the config is incomplete for this stage, open the config webapp (on its usual page: it does not jump to this stage's settings), re-read the config once it closes, and run. With `--source-dir` and no config there yet, first write a default config into that directory. A complete config runs exactly as it does without the flag. | Filling in a missing setting at the moment a stage needs it. |
| `--progress {auto,on,off}` | choice | Live per-job progress **dashboard** (overall bar + per-position rows + event tail). Each running position also shows its own `━━━━━╌╌╌╌ 120/382` bar where the stage reports progress inside a job: per frame in `bio2tiff`, `denoising`, `tracking`, `lineage`, `optical_flow` (frame pairs) and the frame renders of `growth_movies` and `growth_radius_movies`; per channel in `segmentation`; per QC step in `data_quality`. `auto` (default) shows it only on a real terminal; `on` forces it; `off` keeps the plain scrolling log. Also settable via the `FRIENDCHIP_PROGRESS` env var. | Watching a multi-position bio2tiff/segmentation/tracking/analysis run; turn `off` if it clutters a captured log. |

You normally give **one** of `--config` and `--source-dir`. If you give neither, the stage looks for
`friendchip_config.json` in the directory the `friendchip` process runs in. Given **both**, the
config is read from `--config` and its source directory is set to `--source-dir` for this run; the
stage then refuses to run (exit code 1, *Refusing to use experiment config outside the experiment
directory*) unless the config is `<--source-dir>/friendchip_config.json`. So both together only
ever name the same experiment twice.

A **relative** `--config` that names no file from the directory the process runs in (see the next
section) is tried once more with a leading `/`:
`--config mnt/data/<experiment>/friendchip_config.json` reads
`/mnt/data/<experiment>/friendchip_config.json` when that file exists. `--source-dir` has no such
fallback.

### Under `pixi run`, that directory is the FriendChip checkout

`pixi run … friendchip <command>`, and the `friendchip` launcher `install.sh` writes (which calls
`pixi run --manifest-path <checkout>/pixi.toml`), run `friendchip` as a pixi task, and pixi runs
a task from the directory holding `pixi.toml`, not from your shell's directory. So with neither
flag the lookup lands in the checkout, and a **relative** `--config` or `--source-dir`
(`--source-dir .`, `--config friendchip_config.json`) resolves inside the checkout too. Give an
absolute path, or expand the shell's directory yourself: `--source-dir "$PWD"`. Inside
`pixi shell -e <env>` the `friendchip` command runs in your shell's directory, so there a relative
path means what it says. This holds for every command that defaults to `friendchip_config.json`,
not only the stages.

## Notes

- `--test` is the single most useful flag. Get into the habit of `--test`-ing a new config on every
  stage before that stage's full run. A test previews ONE stage on the full output of the stage
  before it, so on a new experiment the order is: full run of stage N−1, then `--test` of
  stage N, then its full run (see [What `--test` reads](#what---test-reads)).
- **Where test output goes.** Under a `Verifications/` directory alongside the stage's real one —
  e.g. `Growth_rates_analysis/Verifications/whole_chamber/radius_analysis/…`, `Movies/single_track/Verifications/`,
  `Tracking/PosNN/<Channel>/[<split>/]Verifications/lineage/`,
  `Tracking/Verifications/PosNN/<Channel>/[<split>/]tracking_output/`. `proximity` nests the other
  way round: its `Verifications/` sits **inside** the real lineage directory,
  `Tracking/PosNN/<Channel>/[<split>/]lineage/Verifications/proximity_strack.csv` (with its
  `_proximity_job.json`). Beneath `Verifications/` the layout mirrors the real one:
  `growth_analysis --test` writes `Growth_rates_analysis/Verifications/<scope>/growth_data.csv`,
  `growth_time_analysis --test` `Growth_rates_analysis/Verifications/<scope>/time_analysis/`.
  `growth_analysis --test` empties `Growth_rates_analysis/Verifications/` first, so a test tree
  never mixes two test runs. Delete any of these freely — no stage reads them outside another
  `--test` run (the three listed below), none takes a `Verifications/` folder for a split, and no
  stage resumes from them. (An older
  FriendChip version wrote `GrowthRate_verification/` and `GrowthTimeRate_verification/`; an
  old copy can be deleted.)
- **One stage is deliberately not redirected**: `accessory_masks` writes its binary/shadow masks *in
  place* beside the segmentation masks they derive from, because that is where every downstream
  stage reads them. It is still safe to `--test` on real data: each mask is derived from one input
  mask with no settings involved, so the single frame a test run writes is byte-identical to the one
  a full run writes. Test mode changes how many masks exist, never what any one of them contains.
- `--positions` accepts the position **names** as they appear on disk (`Pos01`, `Pos02`, …), comma
  separated, no spaces. `bio2tiff` refuses it (see below).
- **`--positions` and `--source-dir` survive an `--interactive` repair.** When validation fails and
  `--interactive` opens the config webapp, the config is re-read from disk once it closes — which on
  its own would restore exactly the values those two flags were overriding, so
  `--positions Pos01 --interactive`, used to fix an unrelated missing setting, would run *every*
  position and still record the result as a one-position shard: the run widened, the record
  narrowed. Both are therefore re-applied after the reload, and the shard scope is declared from the
  final effective selection.
- These flags do **not** apply to: `configure`, `validate`, `plan`, `reanalyse`, `verify`, `movies`,
  `single-track-movie`, `generate-slurm`, `growth-model`, `growth-significance-multi`, `aggregate`,
  `explore`, `notify` — those have their own flag sets (some overlap, e.g. several
  accept `--test` or `--config`). See each command's page.

## `--positions` on an analysis replaces; it does not patch

The processing stages from `denoising` to `lineage` (`accessory_masks` included), `proximity`,
`optical_flow` and `growth_of` write each position's output into that position's own folders; a
cluster array runs `denoising`, `segmentation`, `tracking` and `lineage` with `--positions` this
way. Re-running a failed position with `--positions` redoes that position's folders; the other
positions' results stay as they were. (`bio2tiff` **refuses** `--positions`, with exit code 1,
before it exports anything or writes a stage record: it exports the positions of the selected
Mark-and-Find groups, `positions.mark_and_find_groups_selection`, which you choose on the webapp's
Bio2TIFF tab. It used to ignore the flag and export every selected position while recording the
run as covering only the named ones.)

The analysis stages work on the whole experiment at once, so the flag means something else there:

- `growth_analysis`, `growth_time_analysis`, `growth_radius_analysis`,
  `growth_depth_analysis`, `single_cell_analysis`, `interaction_model`, `lineage_selection`,
  `growth_significance` and `growth_model` analyse **only the positions you name** and rewrite
  their pooled tables from those alone.
  `growth_analysis --positions Pos03` leaves a `growth_data.csv` that holds Pos03 and nothing
  else, and every analysis that reads it then sees one position; `friendchip verify growth_analysis`
  says so until it runs again without the flag. The analyses that read the tracks themselves
  (growth over time, depth, the interface movies) still cover every position, in the interface
  scopes too. (`growth_time_analysis` keeps
  the other positions' own `Pos*` figures, but rebuilds its `all_positions_*` tables and pooled
  curves.) The last five say *Narrowed by positions.selected (--positions) to …* in the stage
  message and list the positions read in `details.positions_selected`. `single_cell_analysis`,
  `interaction_model` and `lineage_selection` record them in each split's `_job.json`, and
  `growth_model` in its records, so `friendchip status` calls their output stale under the
  config's own selection until they are run again without the flag. `growth_significance`
  records them in each scope's `_significance_run.json`, read the same way. `growth_significance` and `growth_model` narrow the rows of each
  scope's `growth_data.csv` (the sparse and coupled gates then judge the rows left), and
  `growth_significance` narrows its per-cell lineage read too; `growth_model`'s
  cross-experiment fits (`friendchip growth-model` on a study, `--base-dir`, or a table by
  path) are never narrowed by an experiment's positions.
- `data_quality` checks **only the positions you name** and writes everything, verdict
  included, to `whole_chamber/data_quality_selected_positions/`, beside the experiment's
  `data_quality/` tree, which it leaves alone: the experiment-wide verdict that `aggregate`,
  `growth-database`, the study statistics and `friendchip status` read stays the last full run's.
  The side verdict's `coverage` block says the run was narrowed (`positions_selected`,
  `sampled`; see [[Analysis Data Quality]]).
- `growth_movies` and `growth_radius_movies` draw one movie per position, so these two redo the
  named positions' movies and keep the others'.

So after fixing a position upstream, re-run the analyses **without** `--positions`
(`friendchip reanalyse` runs them all). Use `--positions` on an analysis only to look at a
few positions, then run it again over all of them.

A declared position exclusion (`growth_analysis.excluded_positions`) must name one of the
positions the config file selects (`positions.selected`). `--positions` narrows one run, not the
experiment, so it is not part of that check: `--positions Pos01,Pos03` on an experiment that
excludes Pos02 runs, and still reports the exclusion. An entry naming a position the file does
not select stops the stage with exit code 1, with or without the flag. When the file selects no
positions, an entry is checked against the position folders on disk instead: the `PosNN` folders
under the TIFF directory (`paths.tiff_directory`, default `Tiff/`) and under `Tracking/`. One
naming a position that has no folder is a warning in the log, not a refusal, since the stage reads
every folder and the entry excludes nothing; the warning names the experiment's directory and the
folders it looked in.
The same holds for a reporter-only exclusion (`acquisition.reporter_excluded_positions`).

## What `--test` reads

**A test run reads the real tree and writes only under `Verifications/`.** It previews one stage
on the full output of the stages before it; it is not a chain of reduced runs. Two consequences:

- On a new experiment, `lineage --test` needs a full `tracking` run, not a `tracking --test` one;
  each stage's test reads its predecessor's real output, so test, then run, one stage at a time.
- Every lineage table a growth analysis reads under `--test` is the real one (the `proximity`
  table included), and so is the sparse-channel gate of each stage that reads lineage tables (it
  counts those tables' cells) and the scope record (`growth_scopes.json`) of every stage.

**Three stages read from a test tree instead**, because there the earlier stage's test output is
the whole input the stage needs:

| Stage under `--test` | Reads |
|---|---|
| `data_quality` | the table `growth_analysis --test` wrote, `Growth_rates_analysis/Verifications/whole_chamber/growth_data.csv`, for its biomass-weighted advisory only |
| `interaction_model` | the range table `growth_radius_analysis --test` wrote |
| `growth_of` | the flows `optical_flow --test` wrote, `Optical_flow_analysis/Verifications/` |

`growth_significance --test` and `growth_model --test` read the **full** run's `growth_data.csv`
of each scope (and its scope record), not the test one: the test table holds one position per
level, which leaves ANOVA, Tukey and Dunnett no residual degrees of freedom (only the rank tests
return a number, from one point per level) and is too few for a dose-response fit. With no full
table each stops and says so. `growth_model --test` fits that table whole (its sparse gate counts
it) and writes the fit under `Growth_rates_analysis/Verifications/<scope>/growth_model/`.

What each stage reduces to (each runner's `run()` docstring says the same, under `test`).
The names are the stage commands as typed, `friendchip <stage> --test` (see [Stage aliases](#stage-aliases)
for the spelling):

| Stage | Reduction under `--test` |
|---|---|
| `bio2tiff` | the first raw file, the first position of its first group, one frame |
| `denoising` | the highest-numbered position, the first `denoising._TEST_MAX_FRAMES` frames of each channel |
| `segmentation` | the highest-numbered position, the first frame of each channel |
| `accessory_masks` | the highest-numbered position, the first mask of each channel (written in place, see below) |
| `tracking` | the highest-numbered position, its **last `tracking.TEST_FRAME_COUNT` mask frames of the declared split span** (of every mask when no split is declared), so usually only the last split; its record gives the frames it tracked as its span |
| `lineage` | the highest-numbered position, the **first** tracking output of each channel (the channel's one tree when it is tracked over the whole movie or unsplit, else the first split by name), its first `lineage.TEST_RUN_FRAMES` frames at most |
| `proximity` | the highest-numbered position, every split (on a whole-movie tree, the movie once) |
| `optical_flow` | the highest-numbered position, the first frame of its frame range (of its Phase listing when no range is set) and the `optical_flow._TEST_FRAME_SPAN` frames after it, no visualisations |
| `growth_of` | the highest-numbered position, the first selected split |
| `growth_analysis`, `growth_time_analysis` | the highest-numbered position at the lowest and at the highest level of the grouping factor (one position when ungrouped); on a whole-movie tree `growth_analysis` cuts their splits into a scratch folder, never the real tree; `growth_time_analysis` also cuts each split to its first frame and the `growth_time_analysis.TEST_MAX_FRAMES` frames after it |
| `growth_radius_analysis` | the highest-numbered position, the first `growth_radius_analysis.TEST_MAX_RADII` radii of the sweep plus the configured distances |
| `interaction_model`, `data_quality`, `growth_depth_analysis`, `single_cell_analysis`, `lineage_selection` | the first `interaction_model._TEST_MAX_POSITIONS` / `data_quality._TEST_MAX_POSITIONS` / `growth_depth_analysis._TEST_MAX_POSITIONS` / `single_cell_analysis._TEST_MAX_POSITIONS` / `lineage_selection._TEST_MAX_POSITIONS` tracked positions of the selection (and smaller minimum group sizes where a stage has one) |
| `growth_significance` | the first `growth_significance._TEST_MAX_CHANNELS` channels, the first `growth_significance._TEST_ROWS_PER_GROUP` rows per channel and level |
| `growth_model` | no reduction: the full run's table of each scope |
| `growth_movies` | the first position, each split's first `growth_movies._TEST_FRAMES` frames, encoded into `Verifications/` (earlier test movies there removed first), no resume record |
| `growth_radius_movies` | the first position, `growth_radius_movies._TEST_FRAMES_PER_MOVIE` frames per movie inside its split, no resume record |
| `movies` | the first position, its first `movies._TEST_FRAMES` frames |
| `single-track-movie` | one position: `--pos` when given, else the first |

The tracking and lineage tests deliberately look at opposite ends of a split timelapse (the last
split, the first split; on a whole-movie tree the span's last frames and its first); each previews
its own stage, and neither reads the other's test output.

The counts in those reductions are module constants, named in the table by module and listed
here with their values, checked against the code:

| Constant | Value |
|---|---|
| `friendchip.runners.denoising._TEST_MAX_FRAMES` | 3 (frames of each channel a denoising test reads, from the start of its listing) |
| `friendchip.runners.tracking.TEST_FRAME_COUNT` | 10 (the last mask frames a tracking test tracks, over every split together) |
| `friendchip.runners.lineage.TEST_RUN_FRAMES` | 5 (frames per lineage test table) |
| `friendchip.runners.optical_flow._TEST_FRAME_SPAN` | 10 (frames read after the first, so 11 in all) |
| `friendchip.runners.growth_time_analysis.TEST_MAX_FRAMES` | 60 (frames read after each split's first, so at most 61 in all) |
| `friendchip.runners.growth_radius_analysis.TEST_MAX_RADII` | 5 (radii of the sweep, before the configured distances are added) |
| `friendchip.runners.interaction_model._TEST_MAX_POSITIONS` | 2 (tracked positions an `interaction_model` test reads) |
| `friendchip.runners.data_quality._TEST_MAX_POSITIONS` | 2 (tracked positions a `data_quality` test reads) |
| `friendchip.runners.growth_depth_analysis._TEST_MAX_POSITIONS` | 2 (selected tracked positions a `growth_depth_analysis` test reads) |
| `friendchip.runners.single_cell_analysis._TEST_MAX_POSITIONS` | 2 (selected tracked positions a `single_cell_analysis` test reads) |
| `friendchip.runners.lineage_selection._TEST_MAX_POSITIONS` | 2 (selected tracked positions a `lineage_selection` test reads) |
| `friendchip.runners.growth_significance._TEST_MAX_CHANNELS` | 2 (channels a `growth_significance` test keeps, in sorted order) |
| `friendchip.runners.growth_significance._TEST_ROWS_PER_GROUP` | 5 (rows a `growth_significance` test keeps per channel and level) |
| `friendchip.runners.growth_movies._TEST_FRAMES` | 10 (frames per split in a growth-movie test) |
| `friendchip.runners.growth_radius_movies._TEST_FRAMES_PER_MOVIE` | 10 (frames per partner-movie test, inside its split) |
| `friendchip.runners.movies._TEST_FRAMES` | 20 (frames of a `movies` test, from the start of its timeline) |

## Environment variables

A few behaviours are settable per-run without touching the config. All are optional.

| Variable | Values | What it does |
|---|---|---|
| `FRIENDCHIP_PROGRESS` | `auto` / `on` / `off` / `plain` | Same as `--progress` (the flag wins). `plain` is accepted here only (the flag refuses it) and means the same as `off`. |
| `FRIENDCHIP_PARALLEL_BACKEND` | `native` / `process` / `thread` / `serial` | Sets the execution backend of a stage's job loops, over `compute.backend` in the config. A loop whose stage fixes its own backend ignores both: `bio2tiff`'s per-position loop and the frame-render loops of `growth_movies` and `growth_radius_movies` always run on threads, and `segmentation` without a GPU runs its positions on threads unless the value is `serial`. **`thread` and `serial` put `segmentation` and `tracking` on the CPU even when a GPU is present** (only `native` and `process` start the GPU workers), and the stage's start line says so; on a GPU machine tracking can then assign cells differently. Leave it unset for real runs: `process`, `thread` and `serial` are for debugging. An unrecognised value runs `native` and **logs a warning** — it never fails the stage, but it never silently substitutes one either. (`ray`, a value from older versions, reads as `native`, without the warning.) |
| `FRIENDCHIP_WORKER_CONSOLE_LEVEL` | a level name (`debug`, `info`, `warning`, `error`, `critical`) or `off` (also `none`, `silent`) | How much of a **worker's** logging reaches the terminal. Default: whatever the driver's own console is showing, so worker and driver lines follow one rule; `warning` when the driver has no console handler. Any other value logs a warning and keeps the default. **While the progress dashboard is drawing, workers write nothing to the terminal whatever this says** (their lines would break the drawing); turn the dashboard `off` to see them. The stage log under `Logs/` keeps **every** record regardless, so turning this down costs nothing but noise. |
| `FRIENDCHIP_FIGURE_DPI_CAP` | a number (dpi) | A ceiling on the resolution every analysis figure is saved at (normally 300 dpi). The test suite sets `72` for speed; leave it unset for real runs. A non-number is ignored. |
| `FRIENDCHIP_NO_UPDATE_CHECK` | `1` to turn it off | Turns off the check for a newer FriendChip release (the webapp's update notice). Any value but empty, `0`, `false`, `no` or `off` turns it off. It is a setting of your install, not of an experiment, so it is an environment variable and never a key of `friendchip_config.json`. The check is also off inside a SLURM allocation. See [[Configuration and the Webapp]], *The update notice*. |
| `DO_NOT_TRACK` | `1` to turn it off | The cross-tool convention, read the same way as `FRIENDCHIP_NO_UPDATE_CHECK`. |

**Why `FRIENDCHIP_WORKER_CONSOLE_LEVEL` exists.** Positions run in separate processes, which
inherit no logging handler, so without a relay a worker's lines would reach a terminal only where
some dependency happened to have called `logging.basicConfig()` — segmentation would show its
per-channel timings and the `bioio` stages nothing. Worker lines are relayed for every stage, and
written to the stage log either way.

## Stage aliases

Two stages have short aliases (same behaviour, less typing):

| Alias | Full stage |
|---|---|
| `segment` | `segmentation` |
| `track` | `tracking` |

An alias is accepted as the command (`friendchip segment`), after
`verify` (`friendchip verify track`), after `validate --stage` or `plan --stage`, and as the
stage of `friendchip batch` (`friendchip batch segment --list …`).
It always stands for the full stage, so the stage report it reads and writes is the full stage's.

**Stage commands are spelled with underscores** (`growth_analysis`, `optical_flow`,
`data_quality`): `friendchip growth-analysis` is refused as an invalid choice, and so is a
hyphenated name after `verify`, `validate --stage`, `plan --stage` or `batch`. The hyphenated
commands that do exist are separate tools with their own flags: `growth-model` (a study's
Greulich fit, not the `growth_model` stage), `growth-significance-multi`, `single-track-movie`,
`generate-slurm`, `growth-database`, `montage-review`.


## `friendchip --version`

Prints the installed version, then the latest release:

    friendchip 0.20.0
    FriendChip 0.21.0 is available (you have 0.20.0). Full changelog: https://github.com/cxen/FriendChip/blob/v0.21.0/CHANGELOG.md  How to update: run `friendchip self-update` (https://github.com/cxen/FriendChip/wiki/Getting-Started#updating)

or `latest release: 0.20.0; this install is up to date`, or `latest release: unknown (…)` when
GitHub could not be reached. On a shared install ([[Getting Started]]) another account owns, the
line names that account instead of the command. It asks GitHub only when the answer it keeps for you is more than a
day old, or names a release older than this install that was kept before you updated (that number
is never printed: when GitHub cannot be reached, the line says `unknown`), and waits for it at most `CHECK_TIMEOUT_S` ([[Configuration and the Webapp]] → *The update
notice*). With `FRIENDCHIP_NO_UPDATE_CHECK=1`, `DO_NOT_TRACK=1` or inside a SLURM allocation it
prints the installed version and `update check off (…)`, and asks nothing. `friendchip status`
prints the same line from the kept answer ([[Command status]]).


## `friendchip cleanup`

Reaps the `/tmp` directories left behind when a run is **SIGKILLed** (including by
the OOM killer) — the one case the in-process signal handler cannot cover.

Without `--config` it reaps **directories only, and never processes** — that is deliberate. Each worker runs
a watchdog that exits it within a few seconds of its driver disappearing (measured at 4.5 s
with every worker mid-job), so there is no fleet to reap; and on a shared machine nothing can
tell a worker of yours from a co-tenant's, so a tool that killed by pattern would be a hazard
rather than a convenience.

```bash
friendchip cleanup            # report only (default)
friendchip cleanup --apply    # delete the temp dirs it reports
```

**What it reports, it verified.** `--apply` confirms each directory is gone before
counting it, and only counts bytes it demonstrably reclaimed, so the summary reads
`Removed: 3 of 4 frame temp dir(s), 812 MiB reclaimed; 1 could not be removed` rather
than claiming all four. Anything it could not remove is named with the reason, and the
command **exits 1** — the space was the point of running it. The same holds for everything
`--config` adds (below): the no-strain channel directories (`Removed: 1 of 2 dir(s) …`), the
macOS junk and the orphaned temp files. A dry run always exits 0.

### `--config` — the directories of a channel with no strain

With `--config <experiment>/friendchip_config.json` it also sweeps that experiment for the
directories of a channel the sheet declares holds **no strain at that position** — the masks
(`Segmentation_masks/PosNN/<channel>`, and `<channel>_omnipose`), the exported TIFFs
(`Tiff/PosNN/<channel>`) and every denoised copy (`Denoised_images/<method>_<params>/PosNN/<channel>`).
A monoculture position should not have the missing channel's directory at all.

`segmentation` refuses to write those, but an experiment segmented by an older FriendChip
version can carry them (27,656 such files over 44 positions in one set of experiments), and
tracking globs those directories, so they would reach the growth analyses as a phantom second
strain. Re-running segmentation would clear them, but those
positions are already complete — every batch skips them — so it would re-derive an entire
experiment to delete a directory. This is the door that clears them directly.

```bash
friendchip cleanup --config <experiment>/friendchip_config.json           # list them
friendchip cleanup --config <experiment>/friendchip_config.json --apply   # delete them
```

It reads the **same declaration** the stage does (the sheet's `Species` column, via
`declared_channels`), so the two cannot disagree, and it deletes nothing when the sheet
cannot say. The raw `.lif`/`.nd2` files are never touched, so what it deletes can be
re-exported and re-derived from them. It deletes the exported TIFFs and denoised copies of such
a channel too, and nothing else under `Tiff/`: the `meta/` sidecars and every channel that holds
a strain stay.

A channel directory reached through a symbolic link, anywhere from `Segmentation_masks/`, the Tiff
folder or `Denoised_images/` down (that folder itself, a denoised set, a position or the channel
folder, as in a scratch copy of an experiment linked into the real one), is printed as
`left: <directory>/ (reached through a symbolic link …)` and is never deleted, with or without
`--apply`: a removal would land in the real experiment. It is not a failure, so it does not make the
command exit 1. The experiment folder itself may be reached through a link (a share mounted under
your home); only the folders below it are asked, so with `paths.tiff_directory` set to `"."` (the
position folders in the experiment folder) the check of the exported TIFFs starts at each position
folder.

Safe to run beside a healthy job: every scratch directory FriendChip creates carries the PID of
the process that made it — so a **live** creator protects its directory at any
age and a **dead** one marks it stray at any age. A directory without that marker (written by
an older version) falls back to the 15-minute age guard.

It only ever reports directories **you own**, and it follows `TMPDIR` rather than
assuming `/tmp` (macOS always sets one). It cannot help with a temp directory
FriendChip did not create — SIGKILL leaves no record of who wrote what, so an
unattributable directory is yours to inspect by hand.


### `--config` — macOS junk files

The same `--config` also lists `.DS_Store` and AppleDouble `._*` files anywhere under the
experiment, and `--apply` deletes them, confirming each against disk. It is careful because the
same tree holds raw acquisitions:

- `.DS_Store` matches by exact name. A `._*` file counts only if it starts with the AppleDouble
  magic and is under 1 MiB; anything else with that name is listed as *left, not verified as junk*.
- Regular files only: symlinks are neither followed nor removed.
- `.Trashes`, `.Trash`, `.Spotlight-V100`, `.fseventsd` and `.TemporaryItems` are never entered. A
  Trash can hold someone's deleted acquisition.
- A `__MACOSX` folder is removed only once the sweep has emptied it.

Resume records ignore these files, so a Finder visit does not re-run lineage or data_quality. A
record written while junk sat in a channel directory still counts it, so that stage re-runs there
once on its next run, with or without `--apply`; the command says so whenever it lists junk.

### `--config` — orphaned temp files

A killed run leaves the temp file of the write it was making beside the output (a visible
`<name>.<random>.partial`, not a hidden dot file). Readers skip them, so no result changes, but they are
clutter. The same `--config` lists them, and `--apply` deletes them, confirming each against disk.

- Only names the sweep predicate accepts: `*.partial`, `tmp*.tmp` (the `mkstemp` default prefix every FriendChip
  writer uses; a `notes.tmp` or an instrument's scratch file is not ours) and the `<stem>.tmp.mp4` of a killed
  encode. It is a strict subset of what resume's output count treats as not-an-output, so the two cannot
  disagree.
- A name with a `lif` or `nd2` part is never swept (`run.lif.<random>.partial` is an interrupted `rclone`
  copy of a raw file), nor is any `.lif`, `.nd2`, `.tif` or `.tiff`.
- A file modified in the last 15 minutes is left and named: a running write looks the same.
- **While a `friendchip` process holds this config** (its `--config <p>` or `--config=<p>` value, read over
  `/proc`; a relative value is resolved against that process's own working directory, so a run started from
  inside the experiment is found from anywhere; `batch` itself is not counted), the orphans are listed and
  none is removed, whatever `--apply` says. The exit code is unchanged. `batch` uses the same check.
- Regular files only; symlinks are not followed or removed.
- **A killed run's staging folder.** `growth_significance` writes each scope into a temporary folder beside
  `significance/` (`significance_fcpid<pid>_<random>.partial/`) and moves the files in once the scope has
  finished; a killed run leaves that folder. Readers never look inside it. The sweep removes such a folder
  whole, shown with a trailing `/`, only when **both** hold: the process whose PID is in its name no longer
  exists on this machine, and nothing anywhere inside it was modified in the last 15 minutes (a dead PID alone
  is not enough: on a share another machine writes to, the PID may be that machine's run). A folder holding
  any name with a `lif` or `nd2` part is listed and kept. The file sweep never looks inside one, a
  symlink with such a name is not followed or removed, and the live-run rule above holds for it too.
- The sweep walks the whole experiment: expect several minutes on a network share (6-9 min measured on one experiment).

### `--config` — per-split tracking folders a re-track replaced

An experiment tracked per split has one tree per split, `Tracking/PosNN/<Channel>/<split>/`. Re-tracked,
each channel is tracked once over the whole movie into the channel root, and the split folders stay where
they were: lineage names them superseded and builds none of them, and no analysis reads them. On one
experiment they held about 11 GB. The same `--config` lists them with their size, and `--apply` removes them,
confirming each against disk:

    superseded:  <experiment>/Tracking/Pos01/GFP/starved/  (190 MiB)
    Would remove: 120 per-split tracking folder(s) superseded by their channel's whole-movie tracking and lineage, 10.7 GiB

- A folder is listed only beside a channel root whose tracking record marks the whole movie **and** whose
  lineage is built: the root `lineage/` record marks the whole movie over the same frames, and lineage's job
  record (written last) is there with every output it lists. Until lineage has run over the re-tracked movie
  the analyses still read the split folders, so they are listed as `left: … (the channel's whole-movie
  lineage is not built yet: run lineage)` and kept.
- A split folder is one that holds a `tracking_output/` or a `lineage/`: the root's own `tracking_output/`
  and `lineage/`, `Verifications/`, `meta/` and a folder of your own beside them are not split folders.
- A split folder reached through a symbolic link (the folder itself, its channel or position folder, or
  `Tracking/` itself, as in a scratch copy of an experiment linked into the real one) is listed as left and
  never removed: a removal would land in the link's target. A folder holding any name with a `lif` or `nd2`
  part is listed as left and kept.
- Every position and channel folder under `Tracking/` is looked at, whatever `positions.selected` says.
- While a `friendchip` process holds this config, they are listed and none is removed, as for the temp
  files above: that run may be the lineage that makes them superseded.
- Tracking itself keeps them; only `cleanup --apply` removes them. `friendchip status` names them with their
  total size ([[Command status]] → *Per-split tracking folders a re-track replaced*).

### `--config` — stale cuts of a split `growth_analysis` leaves out

On a channel tracked over the whole movie, `growth_analysis` cuts each split's tables into
`Tracking/PosNN/<Channel>/lineage/splits/<split>/` ([[Analysis Stage Commands]] → *Splits on a
whole-movie tree*). A cut goes stale when the split is moved in the
config or lineage rebuilds the movie's table, and every stage that reads it refuses it until
`growth_analysis` cuts it again. A split `growth_analysis.selected_splits` leaves out is never cut
again, so its stale cut would be refused for good. The same `--config` lists each such cut with the
reason the stages give, and `--apply` removes it, confirming each against disk; the split then has
no cut and the stages skip it with a warning, as they skip any split the selection leaves out:

    stale cut:   <experiment>/Tracking/Pos01/GFP/lineage/splits/starved/  (cut to frames 10-20, but the split is declared over 12-20 now; growth_analysis.selected_splits leaves it out, so no stage cuts it again: `friendchip cleanup --config <config>` lists it and with --apply removes it, so the split is skipped, or select it in growth_analysis.selected_splits and re-run growth_analysis)
    Would remove: 1 stale split cut(s) of split(s) growth_analysis.selected_splits leaves out, which every stage refuses and no stage cuts again

- The cuts listed are exactly those a stage refuses with that advice: the stages and the cleanup
  read one rule. A cut of a split the selection names, stale or not, is not listed (re-running
  `growth_analysis` cuts it again); nor is a current cut, nor a cut of a split the config no
  longer declares (a real `growth_analysis` run removes those).
- Only the cut's own folder goes: the `splits/` folder, the movie's tables and stacks, the other
  cuts and any file of your own beside them stay.
- A cut reached through a symbolic link (the cut itself, `splits/`, `lineage/`, its channel or position
  folder, or `Tracking/` itself) is listed as left and never removed: a removal would land in the
  link's target. A cut holding any name with a `lif` or `nd2` part is listed as left and kept.
- Every position and channel folder under `Tracking/` is looked at, whatever `positions.selected`
  says; a channel still tracked per split has no cuts.
- While a `friendchip` process holds this config, they are listed and none is removed: that run
  may be `growth_analysis` cutting them.
- `friendchip status` names them ([[Command status]] → *Stale cuts of a split `growth_analysis`
  leaves out*).

## `--force`

Recompute from scratch, ignoring output a stage would otherwise reuse.

Several stages skip expensive work when the result is already on disk — most
notably `growth_radius_analysis`, whose raw per-cell measurement CSV reaches
multiple GB and is reused rather than recomputed. That default is what makes a
re-run cheap, but it also means **a change to how those files are written does
not reach disk on its own**: the stage logs `Reusing existing CSVs for split …`,
returns `rc=0`, and the previous file stays.

That reuse is **validated**, not assumed. `growth_radius_analysis`
writes a `_job.json` beside the CSVs it reuses and checks it before trusting
them: the recorded files must still be present, the measurement settings must
match, and the lineage inputs must fingerprint the same. So re-running lineage,
deleting a CSV, changing a measurement parameter, moving a position to another level in the
sample sheet, changing `growth_analysis.min_cells_per_frame`, a declared position exclusion or
the coupled-gate pairing (recorded in `_level_views_job.json`), or a previous run that stopped before finishing the split forces a recompute on its own, and the log says which of those it was
(`Running … — inputs changed`, `… — the grouping map changed since the sweep was measured`).
`--force` remains the escape hatch for the case validation cannot see: a change
in the *code* that produces the file, where the inputs and settings are
unchanged but the output would now be written differently.

Use `--force` after changing how an output is produced, or when you suspect an
output is stale:

```bash
friendchip reanalyse --config <experiment>/friendchip_config.json --force
friendchip growth_radius_analysis --config <experiment>/friendchip_config.json --force
```

Available on `reanalyse` and on every per-stage command. It is a runtime flag
only — it is never written into `friendchip_config.json`.

**Every stage that resumes honours it**: `segmentation`, `tracking`,
`lineage`, `optical_flow`, `data_quality`, `growth_time_analysis`, `growth_radius_analysis`,
`growth_significance`, `single_cell_analysis`, `interaction_model`, `growth_movies`
and `growth_radius_movies` each re-run every job whatever its resume record says,
and the log names it — `Running Pos03/GFP — forced: recomputing regardless of any
record` — never `already segmented, skipping`. `growth_analysis` refits every
table's growth windows even with `growth_analysis.calculate_growth` off, the one
setting under which it reuses a fit. Stages that write
a resume record only for *verification* (`denoising`, `accessory_masks`, `growth_of`,
`growth_depth_analysis`) never skip work, so `--force` changes
nothing there.

**`bio2tiff` honours it too, and the reason is worth knowing.** Its resume reuses
any frame whose TIFF is already on disk and non-empty, frame by frame, while the
export record's fingerprint of the transform and the source still matches (see
[[Command validate plan verify]] → `verify bio2tiff`). A record from an older
FriendChip version carries **no fingerprint of the transform**, so changing
`acquisition.digitizer_bits` or `contrast_adjustment` and re-exporting such a tree
would resume every frame and report success over the old pixels (except that turning
`contrast_adjustment` off re-exports such a tree by itself, since its frames are read as
stretched). `--force` is the remedy: use it after changing either of those two settings on
such a tree:

```bash
friendchip bio2tiff --config <experiment>/friendchip_config.json --force
```

A forced export re-reads the raw acquisition in full — on a large `.lif` over a
share that is the expensive part, not the writing — and says so at stage start
(`bio2tiff: --force — re-exporting every frame, ignoring existing TIFFs`).

`friendchip plan --force` previews the forced run — every resumable job counts as
`REDO` — so the plan and the run cannot disagree.
