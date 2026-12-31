# Command: `status`

> Task-first guide: [[Guide Is My Experiment Done]].

```bash
pixi run -e bioio friendchip status --config <experiment>/friendchip_config.json
```

`status` prints what each stage's own report says happened, and flags anything that looks wrong. It is
read-only. To ask *before* a run whether it will work, use [[Command validate plan verify]].

## When to use it

- **After any run**, before you open an output. A stage killed for lack of memory writes no line in its log.
  Its report is the only evidence, and `status` reads it.
- **Before you read an older table.** `status` names a stage whose input stage ran again since.
- **In a script or an agent.** `--json` gives the same answers as data, and the exit code says whether every
  stage is well.
- **On a newly processed experiment.** `status` says whether someone has looked at the `data_quality`
  montage. The experiment is not done until someone has.

## Do this

1. Ask for the status of every stage:

```bash
pixi run -e bioio friendchip status --config <experiment>/friendchip_config.json
```

2. To list the pipeline stages that have not run yet as well, add `--all`:

```bash
pixi run -e bioio friendchip status --all --config <experiment>/friendchip_config.json
```

3. From a script, read the JSON instead of the table:

```bash
pixi run -e bioio friendchip status --json --config <experiment>/friendchip_config.json
```

4. Act on each `!` line (*How to judge*, below), then run `status` again.

## How to judge

Each row is one stage: a mark, the stage, its status, when its report was written, and the start of its
message. No mark means `ok`, `·` means running, and `!` marks every other status:

```text
  segmentation      ok             2025-01-05 10:12:03  <its message>
  tracking          ok             2025-01-05 13:02:41  <its message>
· lineage           running        2025-01-05 13:05:17  Stage started.
! growth_model      never finished 2025-01-04 18:40:11  Stage started.
```

| Status | What it means | What to do |
|---|---|---|
| `ok` | finished and verified | use its output |
| `running` | no result yet, and the process that wrote the report is still alive | wait; it is not a problem |
| `partial` | the stage exited 0, but its own check found outputs missing | read `verification.missing` in its report before you use its numbers |
| `failed` | exited with an error | read the stage's log, fix the cause, re-run the stage |
| `never finished` | no result, and the process is gone: killed (often for lack of memory) or crashed | re-run the stage |
| `unknown` | no result, and this machine cannot check the process. The report was written on another machine, or the `psutil` package is missing. | check on the machine that ran it, for example the state of its SLURM job |
| `not run` | no report at all; shown only with `--all` | run it when you need it |

Under the table, a `!` line is a warning and says what to do. A `·` line is information. No line under the
table changes the exit code. Each is explained under *Reference*.

The exit code is 0 only when every stage with a report is `ok` or `running` (*Exit code*, under Reference).

## Next step

- Every stage `ok` on a newly processed experiment: look at the montage and record the look,
  [[Command montage-review]].
- The whole check, from the first stage to the montage: [[Guide Is My Experiment Done]].
- A stage to re-run: its command is on [[Pipeline Stage Commands]] or [[Analysis Stage Commands]]. For every
  analysis at once, [[Command reanalyse]].
- Before the next run, what it would redo: [[Command validate plan verify]].

## Reference

### Which stages get a row

| Stage | Has a row |
|---|---|
| the pipeline stages, `segmentation` to `growth_model`, in the order `run_pipeline.sh` runs them | always (`not run` without a report) |
| `accessory_masks`, `optical_flow`, `growth_of` | only while the config enables them |
| any other stage (`bio2tiff`, `denoising`, `movies`, …) | once it has written a report |

- `not run` rows are shown only with `--all`.
- Where nothing has run yet, `status` prints only
  `No stage has a report: nothing has run for this experiment yet.` and exits 1.
- The table cuts each message at 70 characters. `--json` holds it whole.
- A `--test` run writes no report, and `status` never shows it.

### How a running stage is told from a killed one

Both leave a report with `return_code: null` and the message `Stage started.` Each report also records the
process id, the host and the start time of the process that wrote it. `status` checks whether that same
process is still there.

A stage started **from the webapp** runs inside the webapp's process. Its row can read `running`
for as long as the webapp is open: there, `running` means only that no result has been written yet.

### An array stage is many processes, and the row is folded from all of them

A run over part of a stage (`--positions`, or one task of a SLURM array) writes a report of its own beside the
stage's, in `.friendchip/reports/`. `status` folds them into one row and counts per position:

```
! segmentation  partial   2025-01-08 03:56  18/20 position(s) OK; 1 not OK: Pos07; 1 produced NO report: Pos12
· segmentation ran as 19 separate task(s) — the row above is folded from their reports, counted per position.
```

| Report | Written by | Covers |
|---|---|---|
| `<stage>.json` | a run over the whole selection | every selected position |
| `<stage>.scope-<positions>.json` | a run with `--positions` | the positions its `scope` field names |
| `<stage>.scope-task<N>.json` | an array task with no `--positions` | every position in `positions.selected`; with none selected, the lists name it `task N` |

**How the row is folded:**

- **Positions.** Successes are counted per position, out of the positions in `positions.selected`. A position
  with no report is named.
- **Status.** The worst report decides the status.
- **A whole-stage run** replaces every older partial report. A newer partial report is a re-run of its
  positions: it counts for them, and the whole-stage report counts for the positions it did not touch.
- **A whole-stage report stops counting** once every selected position has a newer report of its own. With no
  `positions.selected`, it keeps counting.
- **A complete array** replaces the older `--positions` reports it covers. It is complete when its size was
  recorded and every one of its tasks reads `ok`. An array with no `--positions` covers `positions.selected`; an
  array with `--positions` covers the positions its tasks name.
- **These stay on record** beside a complete array: a report written after the array's earliest one, a report that
  names a position no complete array covers, and a `scope-task<N>` report. If one task failed and you ran it again
  on its own, the first array does not count as complete.

**A task that wrote no report** makes the row `partial`. Each array task records the array's size
(`array_task_count`, and `array_task_min`, `array_task_max`, `array_task_step` and `array_job_id` when SLURM sets
them). The message then names the lost tasks: `2 array task(s) produced NO report: task 3, task 4`. For an array
given as a list (`--array=1,3,7`), it gives only the count: `1 of 3 array task(s) produced NO report`. A task still
waiting in the queue has no report either.

**An older report does not stand for a lost task.** A report left by an earlier run can have the name the lost task
would have used. `status` compares when the runs started:

| Array | A lost task is named until |
|---|---|
| with no `--positions` | the same task number has a report from a later run |
| with `--positions` | every selected position has a report from this array or a later run |

Nothing records which positions a lost task had. The message therefore lists the selected positions that
still rest on an older report: `1 with only a report older than that array: Pos07`. A selected position with no
report at all is named as a position, not as a task.

To fill the gap, submit the lost task again on its own (`--array=3`). If the array covered only part of the
selection, the row can stay `partial` after that: run the listed positions again, or the whole stage. With no
`positions.selected`, only a run with no `--positions` clears it.

### Reports from another machine, or another checkout

`.friendchip/` travels with a copy of an experiment. Reports from two machines can then sit side by side.
`status` says where they came from.

| What `status` finds | What it prints |
|---|---|
| every report from one other machine | a note: normal when the run was on a cluster node |
| reports from more than one machine | a warning, with the stages and the newest report of each machine |
| every report from one FriendChip checkout that is on this machine | a note |
| a checkout that is not on this machine, or more than one checkout | a warning |

```
These reports were written on more than one machine, so they do not all describe the same run:
! node1 (this machine): 3 stage(s), newest 2025-01-07 21:44:10 — bio2tiff, denoising, segmentation
! workstation: 11 stage(s), newest 2025-01-02 19:30:55 — data_quality, growth_analysis, ...
  A report copied in with the experiment is not a verdict on this machine's run. Check the host before trusting a row.
```

```
These reports were written by more than one FriendChip checkout, so not all by the same code:
! /home/me/FriendChip/pixi.toml (0.19.0): 9 stage(s)
! /cluster/FriendChip/pixi.toml (0.18.0): 3 stage(s) — NOT on this machine
  A checkout absent here came with a copy of the experiment; it is not one this machine can run.
```

`status` does not guess which set is out of date. Each report names its checkout in `process.manifest`,
`pixi_env` and `friendchip_version`, and its commit in `process.commit`. `process.dirty` is true when `src/`,
`pixi.lock` or `pixi.toml` differ from that commit. Both are `null` outside a git checkout.

### A stage that read an incomplete input

`status` warns when a stage reports success but reads a stage that did not complete:

```
! growth_model reports success but READS growth_analysis, which did not complete — its output may be built on missing input
  Check what growth_analysis left on disk: friendchip verify growth_analysis --config <config>
```

A report cannot say which files the input left. Run the `friendchip verify` command the warning names, once
per input.

- **Any failed or killed run warns its readers.** So does a failed `verify`, and a run in which a single job
  failed.
- **A run refused before it wrote anything does not.** Examples are an export with no `.lif` or `.nd2`
  (`refused_before_writing` in its details), or a stage whose settings check refused it. Its own row still
  reads `failed`, and the exit code is 1.
- **A refusal that follows a failed or killed run does**, because the files may be what that run left
  half-written.

### What each stage reads

The warnings above and below judge each stage by this map of what it reads, not by the pipeline order.
`friendchip describe --json` gives the same map as each stage's `reads`.

| Stage | Reads |
|---|---|
| `denoising` | `bio2tiff` |
| `segmentation` | `bio2tiff` |
| `tracking` | `segmentation` |
| `lineage` | `tracking`, `segmentation`, `bio2tiff` |
| `proximity` | `lineage` |
| `growth_analysis` | `lineage`, `proximity`, `bio2tiff` |
| `growth_time_analysis` | `lineage`, `growth_analysis`, `proximity`, `bio2tiff` |
| `growth_radius_analysis` | `lineage`, `growth_analysis`, `proximity` |
| `growth_depth_analysis` | `lineage`, `growth_analysis`, `proximity`, `bio2tiff` |
| `single_cell_analysis` | `lineage`, `proximity`, `growth_analysis`, `bio2tiff` |
| `lineage_selection` | `lineage`, `growth_analysis`, `bio2tiff` |
| `interaction_model` | `lineage`, `growth_analysis`, `growth_radius_analysis` |
| `growth_significance` | `growth_analysis`, `proximity` |
| `growth_model` | `growth_analysis` |
| `growth_movies` | `lineage`, `growth_analysis` |
| `growth_radius_movies` | `lineage`, `growth_analysis`, `proximity`, `growth_radius_analysis` |
| `accessory_masks` | `segmentation` |
| `optical_flow` | `segmentation`, `bio2tiff` |
| `growth_of` | `optical_flow`, `segmentation`, `bio2tiff` |
| `data_quality` | `lineage`, `growth_analysis`, `segmentation`, `bio2tiff` |
| `movies` | `bio2tiff` |

What is read from each input:

| Input | What its readers read |
|---|---|
| `bio2tiff` | the frames in `Tiff/`, the frame times in `Tiff/_frame_times.json`, or both (table below) |
| `denoising` | the denoised frames, only under a setting (last table of this section) |
| `segmentation` | the masks in `Segmentation_masks/` |
| `growth_analysis` | the cleaned `track_output_strack_updated.csv` in `Tracking/`, and `growth_data.csv` for the significance and model stages |
| `proximity` | the partner-fraction table, which the interface scopes and the `partner_effect` fit read |
| `growth_radius_analysis` | the interaction-range table (`interaction_model`) and each condition's `manifest.json` (`growth_radius_movies`) |

A re-run of `bio2tiff` can change the frames, the frame times or both. It flags a stage only when a part that
the stage reads has changed:

| Reads of `bio2tiff` | Stages |
|---|---|
| only the frames | `denoising`, `segmentation`, `lineage`, `optical_flow`, `movies` |
| only the frame times | `growth_time_analysis`, `growth_of` |
| both | `growth_analysis`, `growth_depth_analysis`, `single_cell_analysis`, `lineage_selection`, `data_quality` |

Some stages read an input only under a setting:

| Stage | Also reads | Only when |
|---|---|---|
| `segmentation` | `denoising` | `segmentation.use_denoised` is on |
| `tracking` | `bio2tiff` | `tracking.method` is `packtrack`, which reads the Phase frames |
| `optical_flow` | `denoising` | `optical_flow.denoised_method` names a method |
| `movies` | `lineage`, `growth_analysis`, `denoising` | `lineage` and `growth_analysis`: a channel the movie draws paints its cells (`movies.channels.*.paint` is `cell`). `denoising`: `movies.tiff_source` is `crop_stab_denoised`. |

- `segmentation`, `tracking` and `optical_flow` are judged by the config as it is now.
- `movies` is judged by what the movie on disk was drawn with, which its report records in
  `details.cell_painted_channels` and `details.tiff_source`.
- A stage with no report flags nothing.
- No stage reads `data_quality`. `growth_aggregate` and `growth_database` write no report in the experiment;
  `friendchip study status` judges them ([[Command study]]).

### A stage can be `ok` and still describe a world that has been replaced

`status` names a stage whose **input stage ran again afterwards**. The stage itself succeeded, so its row still
reads `ok`, but its output comes from files that have since changed:

    ! growth_model last ran BEFORE growth_analysis, which it reads, ran again — its output
      describes the previous generation. Re-run it if you are about to read it.

`status` re-runs nothing: what to recompute is your decision.

- **"Ran again" means that the outputs changed.** A re-run of `bio2tiff`, `segmentation`, `tracking` or
  `lineage` that had nothing to redo flags no reader. A `bio2tiff` re-run that changes only
  `Tiff/_frame_times.json` flags only the stages that read the frame times.
- The report keeps the time of the last change in `outputs_changed_at`. A stage that does not record one is
  judged by when it ran, which can warn too often.
- The `bio2tiff` report also keeps `frames_changed_at` and `clock_changed_at`, the last change of each part. A
  report without them, from an older FriendChip or after an export that was killed, flags the readers of both
  parts.
- With no time on one side, `status` says nothing.

### What `friendchip verify` keeps of the run's record

`friendchip verify <stage>` checks outputs and builds none. Its report holds the verify's own result and time
(`updated_at`), and takes who ran the stage, and when, from the stage's last whole-stage report. What it keeps
depends on how that run ended:

| The run before the verify | Kept | Not kept, and what follows |
|---|---|---|
| succeeded | everything: `ran_at`, `outputs_changed_at` (for `bio2tiff`, the time of each part too), the machine, checkout and commit, and the run's details | `status` answers as it did before the verify |
| failed (a failed verify counts as one) | `ran_at`, `outputs_changed_at`, the machine and checkout | The details. The stage is then listed in the warnings on declarations and gates, below. |
| never finished | `ran_at`, the machine and checkout | The details. `outputs_changed_at` becomes the time of the verify, and every stage that reads this one is named as out of date. |
| no whole-stage report, an unreadable one, or a `--positions` run made after it | the machine and checkout, only when every report on record names the same machine, checkout and commit | The times and the details. The report is dated now. |

- A verified stage keeps its own warning about an input that changed after its run.
- A verify the config refuses (`Verification not done — the config is refused: <why>`, exit 1) writes no
  report ([[Command validate plan verify]] → *`verify`*).
- A verify under `--test` writes no report.
- To get a full record back, re-run the stage.

### A position you excluded, and the stages that have not caught up

**A position left out of every level statistic** (`growth_analysis.excluded_positions`) gets a line with its
reason. Each analysis stage that ran under another declaration, or none, gets a warning:

    · Pos02 is declared excluded — left out of every level statistic, its per-position outputs kept: aberrant technical replicate
    ! growth_model ran under another declaration (no exclusion) — its level statistics do not reflect the current one. Re-run it.

**A position left out of the reporter statistics only** (`acquisition.reporter_excluded_positions`, read with
`fluorescence_is_expression` on) gets the same two lines. The stages that read it are `data_quality`,
`growth_depth_analysis`, `single_cell_analysis` and `lineage_selection`
([[Pipeline Stage Commands]] → *A position whose reporter readout is wrong*):

```text
    · Pos02's reporter readout is declared excluded — left out of every reporter statistic, its growth kept: glow over the field
    ! single_cell_analysis ran under another reporter exclusion (no reporter exclusion) — its reporter statistics do not reflect the current one. Re-run it.
```

`status` also warns in these cases:

| Warning | When | `--json` field |
|---|---|---|
| The declaration cannot be read. | It has a blank reason, or names a position that is not selected. Every analysis stage refuses it. | `declaration_error` |
| Stages ran before the coupled replicate gate existed. Re-run them. | A prototroph and auxotroph pair is bound and a dose split is declared, and the report has no `details.coupled_excluded`. Its level statistics may hold a chamber whose partner is below the gate ([[Analysis Growth Analysis]] → *A pair leaves together*). | `coupled_gate_stale` |
| A report holds only a verification. Re-run the stage. | A verify failed after the run, and a later one passed. The exclusions and gates the run applied can no longer be read. | `details_lost` |

A stage that skipped because it does not apply records `details.skipped`, and none of these warnings names it.

### The tracking layout

With splits declared, `tracking` follows each position and channel once over the whole movie, and
`growth_analysis` cuts each split out of it. An experiment tracked by an older version has one tracking tree
per split instead. Every stage still reads such a tree ([[Pipeline Stage Commands]] → *`tracking`*). `status`
counts the channels of each kind under the selected positions:

    · Tracking layout: whole movie at 1 channel(s), each split cut out of it by growth_analysis; per split at 1 channel(s)
    ! 1 channel(s) still tracked per split (the older layout): re-track to get the whole-movie layout (the analyses read them as they are): Pos01/Phase

A channel with both kinds counts as whole movie. With no split declared, `status` prints no such line.
`--json`: `tracking_layout`.

### Per-split tracking folders a re-track replaced

Re-tracking over the whole movie keeps the old `Tracking/PosNN/<Channel>/<split>/` folders. Once the channel's
lineage is built over the whole movie, no stage reads them. `status` names them, with their total size:

    · 2 per-split tracking folder(s), 0.4 GiB, are replaced by the whole-movie tracking and are not read: Pos01/GFP/baseline, Pos01/GFP/starved. `friendchip cleanup --config <config>` lists them; --apply removes them.

The line names the first five, and how many more. The folders are exactly those `friendchip cleanup` would
remove, over every position on disk ([[CLI Common Flags]] → *`--config` — per-split tracking folders a re-track
replaced*). `--json`: `superseded_tracking_folders`.

### Stale cuts of a split `growth_analysis` leaves out

A split cut out of a whole-movie lineage (`lineage/splits/<split>/`) goes stale when the lineage is built again or
the split's frames change in the config. Every
stage refuses a stale cut until `growth_analysis` makes it again. `growth_analysis` never does so for a split
that `growth_analysis.selected_splits` leaves out. `status` names those cuts:

    ! 1 stale split cut(s) of split(s) that growth_analysis.selected_splits leaves out: Pos01/GFP/lineage/splits/starved. Every stage that reads them refuses. `friendchip cleanup --config <config>` lists them; --apply removes them.

The line names the first five, and how many more. The cuts are exactly those `friendchip cleanup` would remove,
over every position on disk ([[CLI Common Flags]] → *`--config` — stale cuts of a split `growth_analysis` leaves
out*). `--json`: `left_out_stale_cuts`.

### Splits kept from another FriendChip version

Six stages keep a split whose inputs and settings are unchanged: `growth_time_analysis`,
`growth_significance`, `single_cell_analysis`, `interaction_model`, `growth_movies` and
`growth_radius_movies`. A fix in a newer FriendChip reaches a kept split only under `--force`. `status` names
the kept results that another version wrote, or whose record has no version:

```text
    · growth_time_analysis keeps 4 split result(s) made by a FriendChip version other than 1.4.0 (2 by 1.3.0, 2 with no version recorded). `--force` re-runs them: needed only if the release notes' Upgrading section names this stage. Sample: interface_both_5um/time_analysis/baseline, whole_chamber/time_analysis/baseline, whole_chamber/time_analysis/starved and 1 more.
```

**The line is a reminder, not an order to re-run.** It compares version numbers only, and appears after every
upgrade. Re-run a stage only when the changelog's *Upgrading* section says its outputs changed.

- For the two movie stages, `--force` renders only the positions the run covers. After a run narrowed with
  `--positions`, the other positions' movies are still named.
- Results written by another commit of the same version are not named.
- `--json`: `splits_from_other_code`.

### An image cut into chambers that still holds its own outputs

Once you cut an image into chambers (*Add chamber* on the Crop / Stab page,
[[Configuration and the Webapp]]), only its chambers are analysed. Outputs made under the image's own name
before the cut stay on disk, and no stage reads them. `status` names each such image:

    ! Pos04 is cut into chambers (Pos04-01, Pos04-02) but still holds outputs from before the cut, which nothing reads: Segmentation_masks/Pos04; Tracking/Pos04; Growth_rates_analysis/whole_chamber/plots/Pos04_* (2 files). Delete them by hand.

`status` looks in `Segmentation_masks/`, `Tracking/`, `Denoised_images/<method>/`, `Optical_flow_analysis/`,
`Optical_flow_GR/` and `Growth_rates_analysis/`. Keep `Tiff/PosNN`: it is the image itself, and `status` never
names it. `--json`: `chambered_image_outputs`.

### Distances sharing a radius bundle

`growth_radius_analysis` names each distance's folder by its whole micron (`manual_<R>um`). Two entries of
`growth_radius_analysis.distances_microns` that round to the same micron share one name. The first listed is
measured, and the others are not. `status` reads this from the config, before or after the stage runs:

    ! growth_radius_analysis.distances_microns: 8 and 7.5 µm all round to manual_8um, so the bundle is measured at 8 µm and 7.5 µm gets none. The interface scopes and the partner_effect tables are unaffected. Give each distance its own whole micron, or drop the duplicate. Then re-run growth_radius_analysis.

`--json`: `distance_name_collisions`.

### A reporter position with a raised background

With `acquisition.fluorescence_is_expression` on, `lineage` compares each position's reporter background outside
the chamber with the experiment's floor. `status` warns of a position whose background is above the floor by
more than the typical cell signal. The warning gives the numbers and asks you to look at the position's
reporter frames. If you see a glow over the field, declare the position in
`acquisition.reporter_excluded_positions`. For a position already declared, the line is a note.

For each position and reporter, `status` takes the newest `lineage` report that compared it. A `lineage` run
narrowed with `--positions` leaves out of the comparison any table built under other settings. `status` names
each such table until a newer run compares its position:

    ! Pos10/Phase/starvedDrug: reporter background not re-checked: its table was built under other settings (stage parameters changed) (lineage). Re-run lineage on that position to compare it again.

`--json`: `reporter_background_raised` and `reporter_background_not_rechecked`.

### A generated SLURM script older than this FriendChip

`friendchip generate-slurm` writes `submit_slurm_array.sh` and `slurm_stage.sh` into the experiment folder. No
upgrade changes them. `status` names a script whose revision is older than the one this FriendChip generates, or
that has none (*unstamped (predates every fix)*):

    ! slurm_stage.sh is revision 7; this FriendChip generates revision 12
      Regenerate before the next cluster run: friendchip generate-slurm --config <exp>/friendchip_config.json

`--json`: `stale_slurm_scripts`.

### A newer FriendChip release

When a newer release is known, `status` ends with one line:

    · FriendChip 0.21.0 is available (you have 0.20.0). Full changelog: https://github.com/cxen/FriendChip/blob/v0.21.0/CHANGELOG.md  How to update: run `friendchip self-update` (https://github.com/cxen/FriendChip/wiki/Getting-Started#updating)

`status` itself does not use the network. It reads the answer that the webapp and `friendchip --version` keep,
at most a day old ([[Configuration and the Webapp]] → *The update notice*). How to update:
[[Getting Started]] → *Updating*. The line is not printed under
`--json`, inside a SLURM allocation, or with `FRIENDCHIP_NO_UPDATE_CHECK=1` or `DO_NOT_TRACK=1` set.

### Does data_quality's verdict need a look?

Once `data_quality` reads `ok` or `partial`, `status` reads its verdict (`data_quality_verdict.json`) and says when it is
REVIEW NEEDED. It names the jobs and splits that gave no result. A job is one position × channel in one split.

    ! data_quality's verdict is REVIEW NEEDED (no result in split(s) starved; 1 QC job(s) with no result: Pos02/GFP (starved)); study statistics leave this acquisition out until it is TRUSTWORTHY.

A TRUSTWORTHY verdict that covers every job prints no line. What each check means: [[Analysis Data Quality]],
*The verdict*.

### Where did the medium switch, and is each window steady?

`status` also prints `data_quality`'s advisory lines, whatever the verdict
([[Analysis Data Quality]], *Medium switches and steady state*). They cover the switch, the cells followed
across each declared switch, and each declared window:

```text
    · medium switch: candidates at frame 30 (disturbance + growth change); declared 30: agrees
    · switch at frame 30: growth (h⁻¹) 1 h before to 1 h after, of all cells and of the cells followed across it: GFP 0.60 to 0.21, followed 0.60 to 0.45 (310 of 420 cells)
    · steady state: treated window 200-600: steady throughout
```

Growth windows that hold a shared disturbance come next:

```text
    · shared disturbances (a frame where cell size or background jumped at once in at least 50% of the positions; a jolt in a single chamber is not marked): held by growth windows in late
    · shared disturbance in late, frame 20: 80 of 480 growth windows hold one (Pos01 20 of 120, Pos02 20 of 120, Pos03 20 of 120, Pos04 20 of 120)
```

Last come the lineage tables these checks could not read, and the crops left unchecked because of one. The first
line says "not judged" when no table could be read:

```text
    · medium switch and steady state judged without the lineage tables that could not be read: Pos02 GFP (split 'treated'), Pos02 (the whole movie)
    · crop not checked for a second chamber, a lineage table could not be read: Pos02, Pos05
```

`--json` holds them in `data_quality_verdict.timeline`. The webapp does not show them
([[Configuration and the Webapp]], *What the webapp does not show*).

### Has anyone looked at the montage?

`data_quality`'s verdict compares the tables with the segmentation, not with the cells
([[Analysis Data Quality]], *How to interpret*, item 4). Once the stage reads `ok` or `partial`, `status` says whether
someone has looked at its montage strips and recorded the look. It prints one of these:

    ! data_quality's montage has not been reviewed (24 strip(s)) — the experiment is not done until someone looks [INV-26].
      Record the look: friendchip montage-review --config <experiment>/friendchip_config.json
    · Montage reviewed by <reviewer> on 2025-01-05: 3 artefact, 20 real, 1 unsure.
    · Montage checked (drawn before the review record existed).

A review covers the exact strips it was recorded against. After a `data_quality` re-run that draws others,
`status` asks again and names the index files that changed:

    ! The montage review (<reviewer>, 2025-01-05) covers another draw: data_quality re-ran since (<index files>).

How to look and record, and the review states: [[Command montage-review]].

### Exit code

| Code | When |
|---|---|
| `0` | every stage with a report is `ok` or `running` |
| `1` | a stage is `partial`, `failed`, `never finished` or `unknown` |
| `1` | no stage has a report: nothing has run |
| `1` | the config cannot be read, or is not in its own `source_directory` |

A `not run` stage beside others does not count, and no warning under the table changes the code. A stage still
running on this machine does not make it `1`, so `status` is safe to call mid-run. Before you chain it in a
script (`status && next`), note two cases:

- **`partial` stops the chain.** [[Command batch]] goes on past `partial`, and past `unknown` when the stage's
  whole run reads `ok`. `status` exits 1 on both.
- **A stage running on another machine reads `unknown`**, which exits 1. From a cluster login node, `status`
  cannot tell a healthy stage on a compute node from a killed one.

### `--json`: the same verdicts, as data

```bash
pixi run -e bioio friendchip status --json --config <experiment>/friendchip_config.json
```

For a script or an agent. The JSON always agrees with the table and returns the same exit code. Do not parse the
table, because its wording changes. Stdout holds only the JSON, and warnings go to stderr. A list is empty when
there is nothing to report.

| Field | Content |
|---|---|
| `schema` | `friendchip.status/2`; it changes only when a field is renamed, removed or changes meaning |
| `config` | the path of the config that was read |
| `exit_code` | the command's exit code |
| `stages` | One entry per stage, `not run` included. Result: `stage`, `status`, `return_code`, `checkpoint`, `message`. Times: `updated_at` (report written), `ran_at` (stage last ran), `outputs_changed_at` (outputs last changed, `""` when not known). Who ran it: `pid`, `host`, `hosts`, `shards` (how many reports were folded), `manifest`, `pixi_env`, `friendchip_version` (`""` when not recorded). Coverage: `positions_ok`, `positions_not_ok`, `positions_silent` (no report), `tasks_silent` (the array tasks with no report), `tasks_silent_unnamed` (how many, when they cannot be named). |
| `running` | stages whose process is alive now |
| `never_finished` | stages killed or crashed before writing a result |
| `unknown` | `{stage, host}`: started, no result, and not checkable from here |
| `built_on_incomplete_input` | `{stage, reads}`: reports success but reads a stage that did not complete |
| `stale_generation` | `{stage, reads}`: last ran before the outputs of a stage it reads changed again |
| `hosts`, `multiple_hosts` | which machines wrote the reports; `true` when more than one did |
| `checkouts`, `multiple_checkouts` | `{manifest, exists_here, versions, pixi_envs, stages, newest}` per FriendChip checkout, newest first; `true` when more than one wrote the reports |
| `stale_slurm_scripts` | `{script, revision, generator_revision}` per generated script older than this FriendChip |
| `declared_exclusions` | `{position, reason}` per `growth_analysis.excluded_positions` entry |
| `declaration_error` | why a declaration cannot be read, or `null` |
| `declaration_stale` | `{stage, ran_under}`: reports success but ran under another declaration; `ran_under` is the `{position: reason}` it used |
| `coupled_gate_stale` | stages that ran before the coupled replicate gate, where that gate applies |
| `details_lost` | stages whose report holds only a verification |
| `reporter_exclusions` | `{position, reason}` per `acquisition.reporter_excluded_positions` entry, when the experiment has reporters |
| `reporter_exclusion_stale` | `{stage, ran_under}`: a reporter stage that ran under another reporter exclusion |
| `montage_review` | `{state, n_strips, reviewer, reviewed_at, counts, changed, record, sheet}` once `data_quality` is `ok` or `partial`, else `null`. `state` is `not_reviewed`, `stale`, `reviewed`, `checked` or `no_montage` ([[Command montage-review]] → *Review states*). |
| `tracking_folders_without_sign` | `{where, folder, rename_to}` per split folder written without its `+` (*Edge cases*) |
| `tracking_layout` | `{whole_movie, per_split}`: the `PosNN/<Channel>` of each kind; both empty when no split is declared |
| `superseded_tracking_folders` | `{folder, bytes}` per per-split tracking folder a re-track replaced, as `PosNN/<Channel>/<split>` under `Tracking/` |
| `left_out_stale_cuts` | `{folder, bytes, reason}` per stale cut of a split `growth_analysis.selected_splits` leaves out, as `PosNN/<Channel>/lineage/splits/<split>` under `Tracking/`; `reason` is why the stages refuse it |
| `splits_from_other_code` | `{stage, this_version, n, other_versions, unrecorded, sample}` per stage with kept results of another version. `other_versions` is `{version: count}`, and `unrecorded` counts results with no version. `sample` holds the first three paths under `Growth_rates_analysis/`. |
| `chambered_image_outputs` | `{image, chambers, outputs}` per image cut into chambers that still holds outputs; `chambers` by name (`PosNN-kk`), `outputs` the folders and the counted `PosNN_*` files |
| `distance_name_collisions` | `{bundle, measured_um, unmeasured_um}` per bundle name that configured distances share |
| `reporter_background_raised` | `{position, reporter, outside_background, floor, excess, typical_signal, declared}` per raised position; `declared` when its reporter readout is already excluded |
| `reporter_background_not_rechecked` | `{position, table, reason}` per `lineage` table (`PosNN/<channel>/<split>`) left out of the background check |
| `data_quality_verdict` | `{trustworthy, complete, splits_without_result, jobs_without_result, predates_gate, verdict, timeline}` once `data_quality` is `ok` or `partial` and its verdict is readable, else `null`. `verdict` is the file's path, and `timeline` the advisory lines. `jobs_without_result` is `{split: {"PosNN/Channel": reason}}`, with `root` for an unsplit experiment. `complete` is `null` without a `coverage` block. `predates_gate` is `true` for a trustworthy verdict beside such a gap: re-run `data_quality`. |

A config that cannot be read gives `{"schema", "error", "exit_code": 1}`.

No stage reads `.friendchip/reports/` to decide what to redo ([INV-21]). Each stage decides from a record beside
its own outputs.

## Edge cases

| Case | What you see, and what to do |
|---|---|
| A report from an older FriendChip with no process record | A stage without a result reads `never finished`. |
| A report that names no checkout | It is in none of the checkout lines. Re-run the stage to record one; a verify does not add it. |
| A report last written by an older version's `verify` | It names the machine and checkout that verified, not the ones that ran the stage, until the stage runs again. |
| Reports only in the older `.friendchip/checkpoints/` folder | `status` reads them for any stage with no report in `.friendchip/reports/`. The next run writes to the new folder. |
| An array report with no recorded array size | `status` cannot name a task that wrote no report, and the array replaces no older report. Older versions recorded no size with `--positions`. |
| A movie report that does not say what the movie was drawn with | `status` judges it by the config as it is now. |
| A skipped stage whose report holds no details | Its later verification records `details.run_recorded_no_details`, and no warning lists the stage as having lost its details. |
| A verdict that reads TRUSTWORTHY beside a job or split with no result | An older FriendChip wrote it. `status` names it. Re-run `data_quality`. |
| A montage whose index has no `review_rule` column | An older FriendChip drew it. It reads *checked*. |
| A split folder written without its `+` | An older tracking wrote the split `+CA` into `CA/`. No analysis reads it. Rename it as shown below, or delete it and re-track. |

The last case prints each folder with its new name ([[Pipeline Stage Commands]] → *`tracking`*):

    ! 1 tracking split folder(s) lost a '+' from the split name in an older version, and are not read. Rename each to its split, or delete it and re-track to get the whole-movie layout:
      Tracking/Pos01/Phase: 'CA' -> '+CA'

A folder that another declared split owns, such as a real `CA` split beside `+CA`, is not named. `--json`:
`tracking_folders_without_sign`.

## For maintainers

### Adding an edge to the consumer map

The map is `STAGE_CONSUMES` in `stages/reports.py`, with `CONDITIONAL_CONSUMES` for the reads a setting turns
on. Add an edge only where the consuming runner's code reads the other stage's output. A missing edge costs a
warning. A wrong one brings false alarms.

A stage that reads the frame times also goes in `CLOCK_ONLY_READERS` or `CLOCK_AND_FRAMES_READERS`. A stage with
a `bio2tiff` edge in neither set is judged by the frames alone. A test derives both sets from the runners' code
and fails when they differ.
