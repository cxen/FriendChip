# Commands: `validate`, `plan`, `verify`, `migrate`

Four commands around a run. None of them processes image data.

> Task-first guide: [[Guide Process a New Experiment]].

| Command | The question it answers |
|---|---|
| `validate` | Is the config complete, so that this stage can run? |
| `plan` | What would a run, or a re-run, do? |
| `verify` | Are all of a finished stage's outputs on disk? |
| `migrate` | Can you bring an older experiment's config up to date? |

To ask whether every stage of a past run finished, use [[Command status]].

## When to use it

- **`validate`**: before the first big run of a new experiment, and before each stage of it.
- **`plan`**: before a re-run, above all after you changed positions, frame ranges or splits.
- **`verify`**: before you build on a stage's outputs, or after a restart when the outputs are there but the stage
  reads as unfinished.
- **`migrate`**: before you re-run an experiment that an earlier version set up, and when `validate` prints a
  *Config health* block.

## Do this

### Validate

Validate the stage you are about to run. Fix every error it names, and run it again:

```bash
pixi run -e bioio friendchip validate --config <exp>/friendchip_config.json --stage bio2tiff
```

### Plan

Read what a re-run would skip and redo:

```bash
pixi run -e bioio friendchip plan --config <exp>/friendchip_config.json
```

Add `--no-count` for a fast answer without the counts, or `--count-all` to count every stage.

### Verify

Check a stage's outputs without running it:

```bash
pixi run -e bioio friendchip verify tracking --config <exp>/friendchip_config.json
```

### Migrate

Bring an older config up to date:

```bash
pixi run -e bioio friendchip migrate --config <exp>/friendchip_config.json
```

## How to judge

| Command | What you see | What to do |
|---|---|---|
| `validate` | `Missing required setting: <path>` | Fill it in. |
| | A position without a cropping or stabilisation rectangle | Draw it in the webapp's Crop / Stab page, or deselect the position. |
| | A sample-sheet position whose cells match no channel | Follow the fix in the message. |
| | `Required upstream output is missing: <dir>` | Run the earlier stage first. On a new experiment this is expected. |
| | A *Config health* block | Run `migrate`. The block is advice and does not change the exit code. |
| `plan` | Text in a stage's `checks` | Fix it: the stage would stop. `plan` itself exits with 0. |
| | `REDONE` jobs | `redo_because` names them and the reason. |
| `verify` | `Verification passed` | Continue. |
| | `N expected output file(s) missing or empty` | Run the stage again. |
| | `N output set(s) stale, first: <reason>` | The outputs do not match their record or the current settings. Run the stage again. |
| | `Verification not done — the config is refused` | Correct the setting it names. Nothing was judged. |
| `migrate` | Lists of added, dropped and rewritten keys | Read them. If it replaced your `run_pipeline.sh`, compare it with `run_pipeline.sh.old`. |

A stage labelled `partial` ended without an error, but some of its outputs are missing. Read `verification.missing`
in its report before you use its numbers.

## Next step

- After a run: [[Command status]].
- To run only the analyses again: [[Command reanalyse]].
- The flags that every stage takes: [[CLI Common Flags]].

## Reference

Each command takes `--config <path>`. Its default is `friendchip_config.json` in the directory `friendchip` runs in
([[CLI Common Flags]]). A `--stage` or stage name may be an alias (`segment`, `track`).

### `validate`

| Flag | What it does |
|---|---|
| `--config <path>` | The config to check. |
| `--stage <name>` | Check one stage. Without it, every stage is checked. |

**Exit code**: 1 when it names any error, or when the config is missing or not in its own experiment directory.
Otherwise 0.

For each stage it checks that:

- `source_directory` is set and exists;
- the required settings are filled in (next table). One counts as missing when it is absent, `null` or empty (`""`,
  `[]`, `{}`). Its value and type are not checked;
- `acquisition.fluorescence_is_expression` is a real `true` or `false`, not a quoted one;
- every selected position has a **cropping and a stabilisation rectangle**, for every stage after `bio2tiff`. An
  experiment on the older `Tiff_crop_stab/` tree, with no `Tiff/`, is exempt;
- the directory that the stage reads exists.

| Stage | Required settings |
|---|---|
| `bio2tiff` | `acquisition.digitizer_bits`, `acquisition.contrast_adjustment`, `positions.mark_and_find_groups_selection` |
| `denoising`, `segmentation`, `tracking`, `lineage` | `positions.selected`, `channels.selected` |
| every other stage | only `source_directory` |

**On a new experiment without `--stage`**, every enabled stage whose input does not exist yet reports
`Required upstream output is missing: <dir>`, and the exit code is 1. Validate one stage at a time instead.
For `optical_flow`, `accessory_masks` and `growth_of`, settings, rectangles and input are checked only when the stage
is turned on. `growth_of` then
needs the output of `optical_flow`.

#### The sample sheet

Every `validate` also checks that each position's `Species` and `Culture` can be matched to a channel:

```
sample sheet (cell identity):
  - Pos02: strain 'strain A' names no acquired channel (GFP, mCherry); add a Channel column to
    the sample sheet naming each strain's channel in the same order (e.g. 'GFP + mCherry')
```

It is an error when:

- a strain name contains no acquired channel, or more than one;
- two strains match the same channel;
- the counts disagree, such as two strains and three `Culture` words, or fewer channels than strains in `Channel`.

No analysis then knows which strain is which at that position, and figures name its channels by fluorophore. A blank
row is not an error. `growth_analysis` logs the same lines, and `Growth_rates_analysis/cell_identity.json` keeps them
under `unbound_reasons`.

#### Config health

`validate` prints this block when the config lacks keys, or when `run_pipeline.sh` is absent, old or edited:

```
Config health:
  written by     : 0.11.0  (installed 0.12.1)
  missing keys   : 9  (compute, chamber, data_quality, …)
  run_pipeline.sh: stale — FriendChip wrote it, but it predates current stages
                   — would not run: data_quality
  → fix: friendchip migrate --config <exp>/friendchip_config.json
```

- `written by` is the version that last saved the config, the webapp's automatic save included.
- A missing key is not an error: the stage uses its default.
- **Read the `run_pipeline.sh` line.** It names the stages that your script would skip.

#### Frame intervals

When `growth_analysis` is checked, `validate` reads the acquisition times in `Tiff/_frame_times.json`
([[Analysis Growth Rate Metric]]). It warns of:

- every split, or the whole movie without splits, that holds an interval more than 25% off `time_between_images_min`;
- a missing record. The next `growth_analysis` writes it from the raw files. With no raw files either, growth is
  timed on `growth_analysis.time_between_images_min`.

These warnings do not change the exit code. `validate` opens no raw file.

### `plan`

| Flag | What it does |
|---|---|
| `--config <path>` | The config to plan from. |
| `--stage <name>` | Plan one stage. |
| `--force` | Preview a run with `--force`: every job that can be skipped counts as redone. |
| `--no-count` | Leave out the counts. This is much faster on a network share. |
| `--count-all` | Also count the stages that are slow to count (*Stages that are slow to count* below). |

**Exit code**: 0, even when `checks` names an error. 1 only when the config is missing or not in its own experiment
directory.

The plan is JSON on standard output, so `friendchip plan … | jq` works. The summary and any warning go to standard
error. The summary is printed only for more than one stage.

The stages come in the order a run takes them. Every stage is listed, also one that is optional or switched off.

| Field | What it holds |
|---|---|
| `stage`, `title` | the stage's name and title |
| `source_directory` | the experiment directory |
| `runner_module` | the Python module that runs the stage |
| `checks` | the messages `validate` would give for the stage, without the sample-sheet check |
| `command` | the command that runs it, with `<config>` for your config path |
| `resume` | what a re-run would skip or redo (below) |

The plan does not list the positions, channels, splits or frames of a stage. `friendchip <stage> --print-plan` and
`--dry-run` print a smaller entry without `source_directory` and `resume`, and exit with 1 when `checks` is not empty
([[CLI Common Flags]]).

#### What a re-run will redo

The summary on standard error says which stages skip finished work:

```
Resume on a re-run: 16 of 21 stage(s) skip completed work.
  skips completed work : bio2tiff, segmentation, tracking, lineage, growth_analysis,
                         data_quality, growth_time_analysis, growth_radius_analysis,
                         growth_depth_analysis, growth_significance,
                         single_cell_analysis, interaction_model, lineage_selection,
                         growth_movies, growth_radius_movies, optical_flow
  recomputes everything: denoising, proximity, growth_model, ...
  Of the work already on disk:
    tracking: 180 job(s) would be SKIPPED, 0 REDONE
```

The five stages that always compute everything are `denoising`, `proximity`, `growth_model`, `accessory_masks` and
`growth_of`. `growth_analysis` reuses only its window fits, and
only with `growth_analysis.calculate_growth` off ([[Analysis Growth Analysis]] → *Refitting or reusing the window
fits*).

A stage's `resume` block holds the same answer:

```json
"resume": {
  "supported": true,
  "counted": true,
  "skip": 180, "redo": 0, "unknown": 0, "jobs": 180,
  "redo_because": ["Pos02/Phase/starved: tracking settings changed since these outputs"]
}
```

| Field | Meaning |
|---|---|
| `supported` | Whether the stage can skip finished work. |
| `counted` | `true`: the numbers are the stage's own decision. `false`: no count, and `count_note` says why. Absent: nothing was asked, because the stage does not resume or you gave `--no-count`. |
| `skip`, `redo`, `unknown`, `jobs` | How many jobs it would skip and redo, how many it cannot tell, and the total. |
| `redo_because` | The jobs it would redo, each with its reason. |
| `caveats` | What limits the answer, such as a record from an older FriendChip. |
| `note` | A remark about how the stage resumes. |

Common reasons for `"counted": false`:

- the stage's input is not on disk yet;
- the stage is switched off (`optical_flow.enabled: false`, or `skip_movies`);
- the run itself would stop. The note is then its error message;
- the stage is slow to count (below);
- under `--force`, a stage that then computes everything anyway;
- the count raised an error (`could not be counted: …`).

Run `plan` from the `bioio` environment. From another one, a stage that cannot be loaded there is listed under
*recomputes everything*.

#### When a job is skipped

A stage skips a job only when its record still matches the disk: the outputs are there, and the settings and inputs it
read are unchanged. If you delete an output, the job runs again. The inputs are everything the job reads:

| Stage | Runs a job again when one of these changed |
|---|---|
| `bio2tiff` | A frame is missing, or the digitizer bits, contrast setting or source file differ. One job is a position and channel. |
| `segmentation` | Its images or settings. A derived channel also follows when its Phase or red channel is segmented again. A channel that the sample sheet declares empty at a position counts as skipped. |
| `lineage` | The tracking tables, any file in the channel's mask folder, the channel's TIFFs, or a reporter's TIFFs when fluorescence is measured as expression. You need not run `tracking` first. |
| `data_quality`, `growth_radius_analysis`, `growth_movies` | Also `lineage_manifest.json`, which gives the frame number of each image. |
| `growth_radius_analysis` | Also the swept radii, which include every entry of `distances_microns` ([[Analysis Radius Correlation]] → *What a re-run measures again*). |
| `growth_movies` | One job is a position and split, with both its movies. It follows the split's own files, or what the movie shows: channels, colours, smoothing, brightness ([[Analysis Stage Commands]] → *`growth_movies`*). |
| `growth_radius_movies` | One job is a movie. It follows the split's own files, the caption, or the colours. One brightness scale covers all distances of a position and split, so a new distance renders them all again ([[Analysis Radius Correlation]] → *The interface movies drawn at that radius*). |

Six stages count splits: `growth_time_analysis`, `single_cell_analysis`, `interaction_model`,
`growth_significance`, `lineage_selection` and `growth_depth_analysis`. Their pages list what they compare ([[Analysis Growth Over Time]],
[[Analysis Single-Cell Physiology]], [[Analysis Interaction Model]], [[Analysis Growth Significance]],
[[Analysis Lineage Selection]] and [[Analysis Chamber Depth]] → *Which splits a re-run redoes*).

- `growth_significance` counts each split once per scope: two splits in seven scopes are fourteen jobs.
- A split with no tracking output, or no fitted lineage table, counts as `unknown`.
- `growth_depth_analysis` does not count its whole-movie maps, which are drawn again when any split is.
- A split in which `interaction_model` found nothing to fit, or `lineage_selection` no row, is redone every time.
- `growth_radius_analysis` counts only `growth_radius_analysis.selected_splits` and `positions.selected`. It does not
  count every split in the tree, which would count splits a selected-split run never touches.

#### Stages that are slow to count

Counting reads the folders a stage would read, which can take minutes on a network share. Two stages may need the
data itself. `plan` leaves them out and says why, until you pass `--count-all`:

| Stage | When | Why |
|---|---|---|
| `bio2tiff` | always | It opens the header of every raw file. |
| `growth_analysis` | with no `Tiff/_frame_times.json` | It reads every frame's time from the raw files. |
| `growth_analysis` | with no current `shared_disturbances.json` | It reads every position's lineage table. |

```json
"resume": { "supported": true, "counted": false,
            "count_note": "not counted — the frame-times record (_frame_times.json) is absent, so counting this stage reads every frame's acquisition time from the raw .lif/.nd2 files. Pass --count-all." }
```

Every export writes `Tiff/_frame_times.json`, and a `growth_analysis` run adds a missing one.

### `verify`

```bash
pixi run -e bioio friendchip verify tracking --config <exp>/friendchip_config.json
pixi run -e tracking friendchip verify lineage --config <exp>/friendchip_config.json --test
```

| Argument or flag | What it does |
|---|---|
| `stage` (positional, required) | The stage to check. |
| `--config <path>` | The experiment's config. |
| `--test` | Check what a `--test` run of the stage writes ([[CLI Common Flags]] → *What `--test` reads*). `bio2tiff` has no test scope, so its full export is checked. No report is written. |

**Exit code**: 0 when every expected output is there. 1 otherwise.

It checks the positions, splits and frames that a run would write under the current config. Then it writes the stage's
report again with the result, `verified` or `failed`. It works from the `bioio` environment for every stage, or from
the stage's own.

| Message | Meaning |
|---|---|
| `Verification failed — N expected output file(s) missing or empty` | Run the stage again. |
| `N output set(s) stale, first: <reason> — re-run the stage` | The outputs are there, but their record disagrees with the disk or with the current settings. |
| `N job(s) with figures not drawn, first: <reason> — re-run the stage` | The data are there, but a figure is missing. |
| `N job(s) refused, first: <why>` | The stage refuses these positions, for example for their rectangles. A re-run does not cure it. Fix what it names. |
| `error: <text>` | What else the check found, such as a distance without outputs or an unset source directory. |
| `Verification passed — nothing to verify (<reason>)` | The stage does not apply, for example a two-channel analysis of a declared monoculture. |
| `Verification not done — the config is refused: <why>` | A setting the stage would refuse, such as a switch holding the string `"false"`. No output was judged, and the report stays as it was. The line is in `Logs/<time>_verify_<stage>.log`. Correct the setting and verify again. |

**What the report keeps.** A verify does not change who made the outputs, or when. It keeps the run's time, machine and
checkout where they are known. How much more it keeps depends on how that run ended ([[Command status]] → *What
`friendchip verify` keeps of the run's record*).

#### What some stages also check

- **`tracking`** fails when the sample sheet declares two strains at a position and one fluorescence channel was never
  acquired. The images are lost, so the position is not just skipped. `plan --stage tracking` says the same.
- **`segmentation`** reads the same images as the run, the denoised ones under `use_denoised` included. It names a
  position with no images in `positions_without_data`, and fails when there is nothing to check. It also compares the
  Omnipose settings and the source images with the record.
- **`segmentation`, derived channels**: it compares the masks with `_derived_job.json`: the frames, the file sizes,
  and any mask that the record does not name.
- **`interaction_model`, `single_cell_analysis`, `lineage_selection`** and the per-level figures of
  `growth_radius_analysis` must have a record of their settings: `_job.json`, or `_level_views_job.json` in each split
  of the radius sweep. Without one, or with other settings, they read stale. A split's `_split_outputs_job.json` is
  checked where there is one ([[Analysis Radius Correlation]] → *What a re-run measures again*).
- **Declared exclusions** (`growth_analysis.excluded_positions`) are part of these records, so a changed declaration
  reads stale ([[Analysis Growth Analysis]] → *A position you exclude*).

**`verify bio2tiff`** reads the export's own record, `Tiff/_bio2tiff_export.json`. It lists the channels and frames of
each export, the digitizer bits and contrast setting, and the source file's name and size.

- It finds a missing channel, and a gap inside a frame range.
- A position that the export refused for a blank fluorescence frame (`refused_positions`) fails with that reason,
  until it exports cleanly.
- A frame that the microscope did not acquire (`not_acquired`) is not expected.
- After an export of another frame range, only the new range is expected. The old range's TIFFs are deleted.
- A new export reuses a frame only while the settings and the source file still match. Otherwise it exports the whole
  channel again, without `--force`.
- A position that a killed or failed export did not finish (`unfinished`) fails by name. Run `bio2tiff` again: it
  keeps the frames that are already there and exports the rest.
- When the settings or the source file changed, the old frames of a channel are deleted before the new ones are
  written, so a killed re-export never leaves a mix.

`Tiff/_frame_times.json` records when each frame was acquired. Growth fits read it, and `verify` does not.

#### Report labels

Each stage writes `<exp>/.friendchip/reports/<stage>.json`. The webapp's **Pipeline Status** shows its label as a
coloured dot.

| Label | Dot | Meaning |
|---|---|---|
| `started` | amber | The stage began and has written no result yet, or it was interrupted. |
| `verified` | green | The stage succeeded and every expected output is there. |
| `partial` | amber | The stage exited with 0, but outputs are missing, for example of a skipped position. **Its numbers are incomplete.** Read `verification.missing` in the report first. |
| `failed` | red | The stage returned an error, or a `verify` found outputs missing or stale. |

`partial` does not change the exit code, so `reanalyse` continues past it.

### `migrate`

Idempotent — safe to re-run. When nothing is old, it changes nothing.

| Flag | What it does |
|---|---|
| `--config <path>` | The config to bring up to date. |

**Exit code**: 0, also when nothing was old. 1 when the config is missing, not in its own experiment directory, or
cannot be migrated.

A config made with the installed version does not need it, and an untouched `run_pipeline.sh` is refreshed when you
open the experiment in the webapp.

**1. It updates the config file**, and prints up to three lists:

| List | What happens |
|---|---|
| **Added** | Keys that the config lacks are added with their defaults. A value you set is kept. |
| **Dropped** | Keys that were renamed or removed are **deleted**. A renamed key's value moves to the new name first, unless you have already set the new one. |
| **Spelled out** | An old value is rewritten as the value that the installed version already reads it as. Each line shows both. |

The values it spells out are:

- a blank `analysis.factors.group_by` or `dose`, which becomes `"auto"`;
- a retired word: `compute.backend: "ray"` becomes `"native"`, and old spellings of `movies.colour_preset` and
  `movies.tiff_source` become the current ones;
- the old interface threshold `0.1`, which becomes one threshold per distance;
- the old `0` of the peak-correlation floor, which becomes the current default;
- a pixel size per channel, which becomes one value (*Edge cases* below).

When a key or value changes, the previous file is kept as `friendchip_config.json.old`. When only the order of the keys
changes, no copy is made.

**2. It refreshes `run_pipeline.sh`.** A missing script is created. An old one you have not edited is written
again. A script you have edited, or one too old to tell, is replaced and kept as `run_pipeline.sh.old`.

> **After a replace, check your edits.** The new script has the default list of stages, so a line you had commented
> out, or added, is gone. `diff run_pipeline.sh.old run_pipeline.sh` shows the difference.

> **No backup, no migration.** If the `.old` copy of the config cannot be written, because an existing one is
> read-only or is a directory, `migrate` **refuses** and leaves the original untouched. Your hand-drawn rectangles are
> in that file. Remove or rename the old copy, then run it again.

## Edge cases

| What you have | What happens | What to do |
|---|---|---|
| Stage reports in `.friendchip/checkpoints/` | They are read too. | Nothing. |
| Outputs of `interaction_model`, `single_cell_analysis`, `lineage_selection` or the radius sweep without a settings record | `verify` calls them stale. `status` does not show it until then. | Run the stage once. |
| A lineage record from an older version | It is compared with the shorter list of inputs it was made from, and `plan` says so under `caveats`. | Run `lineage` once with `--force` to get the full check. |
| A red-channel mask folder from before derived masks | `segmentation` renames it to `<channel>_omnipose` and segments it again. `plan` counts it as redone. | Nothing. |
| A derived channel without `_derived_job.json` | `verify` checks only that some mask is there. | Run `segmentation` again. |
| A growth movie whose record covers every split at once | It is rendered again once, and `plan` gives that as the reason. | Nothing. |
| TIFFs without `Tiff/_bio2tiff_export.json` | `verify` looks only for TIFFs in each position folder. `expected_from` in the result says which check it made. | Export again for the full check. |
| An export record without settings | The next export reuses its frames once, whatever the settings are now. | If you changed `acquisition.digitizer_bits` or `contrast_adjustment`, run that export with `--force`. |
| Outputs made with the old interface threshold or peak-correlation floor | They used the old meaning. The migrated config has the new one. | Run the analyses again before you compare. |
| `growth_analysis.pixel_size_um` with one value per channel | `migrate` keeps the first value, which every run used. Its experiment's study then reads stale in `friendchip study status`. | Rebuild the study ([[Command study]]). No stage needs a re-run. |
