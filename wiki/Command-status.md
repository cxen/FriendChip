# Command: `status`

> Task-first guide: [[Guide Is My Experiment Done]].

```bash
pixi run -e bioio friendchip status --config <experiment>/friendchip_config.json
```

Prints what each stage's own report says happened, and flags anything that looks wrong.
Read-only.

Related: [[Command validate plan verify]] answers the *before* question ("will this run?");
`status` answers the *after* one.

## When to use it

- **After any run**, before you open a single output: a stage the OOM killer stopped writes no log
  line, and its report is the only evidence left. `status` reads every stage's report and says
  which ones finished, which never did, and which finished only partly.
- **Before reading a table that a stage wrote some time ago**: it names a stage whose input stage
  ran again since, so its output describes the previous generation.
- **In a script or an agent**: `--json` gives the same verdicts as data, and the exit code is 0 only
  when every stage with a report is `ok` or still running.
- **On a newly processed experiment**: it says whether the `data_quality` montage has been looked
  at, and the experiment is not done until it has.

## Do this

1. Ask for the verdicts:

```bash
pixi run -e bioio friendchip status --config <experiment>/friendchip_config.json
```

2. To see the pipeline stages that have not run yet as well, add `--all`:

```bash
pixi run -e bioio friendchip status --all --config <experiment>/friendchip_config.json
```

3. From a script, read the JSON instead of the table:

```bash
pixi run -e bioio friendchip status --json --config <experiment>/friendchip_config.json
```

4. Act on each `!` line (*How to judge*, below), then run `status` again.

## How to judge

Each row is one stage: a mark, the stage, its status, when its report was written and the start of
its message (a sketch; the messages are each stage's own). An unmarked row is `ok`, a row marked
`·` is running, and every other status is marked `!` (a `not run` row under `--all` too):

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
| `partial` | exited 0, but its own verification found outputs missing | read `verification.missing` in its report before using its numbers |
| `failed` | exited with an error | read the stage's log, fix the cause, re-run the stage |
| `never finished` | no result, and the process that wrote the report is gone: killed (often out of memory) or crashed | re-run the stage |
| `unknown` | no result, and the report was written on another machine, so liveness cannot be checked here | check on the machine that ran it (a SLURM job's own state); [[Command batch]] goes on past it when the stage's whole run reads `ok` |
| `not run` | no report at all; shown only with `--all` | run it when you need it |

Under the table come warnings, each a `!` line with its fix and none of them changing the exit
code: a stage built on a stage that did not complete, a stage whose input ran again since it last
ran, reports written on more than one machine, a declared position exclusion a stage has not caught
up with, a generated SLURM script older than this FriendChip, tracking folders to re-track or clean
up, and `data_quality`'s verdict and montage review. Each is explained, with its exact wording,
under *Reference*. A `·` line under the table is information, not a warning.

The exit code is 0 only when every stage with a report is `ok` or `running`. `partial`, `failed`,
`never finished` and `unknown` each make it 1, and so does an experiment where nothing has run.

## Next step

- Every stage `ok` and the experiment newly processed: look at the montage and record the look,
  [[Command montage-review]].
- The whole check, from the first stage to the montage, as one walk: [[Guide Is My Experiment Done]].
- A stage to re-run: its command is on [[Pipeline Stage Commands]] or [[Analysis Stage Commands]];
  for every analysis at once, [[Command reanalyse]].
- Before the next run, what it would redo: [[Command validate plan verify]].

## Reference

### Why it exists

A stage killed by the OOM killer writes **no log line** — the log simply stops mid-sentence — and
the runner script moves on. The only surviving evidence is its report, frozen at
`return_code: null` / `"Stage started."`. A stage can sit like that for an hour while later stages
run against output it never produced. The information is there; `status` is what asks for it.

### What it reports

| Status | Meaning |
|---|---|
| `ok` | finished, verified |
| `partial` | finished, but its own verification found gaps — **the stage's `rc` is still 0** (a best-effort partial run is deliberately not a failure), so this is the only place the difference shows. `status` itself exits 1 on it (see *Exit code*) |
| `failed` | non-zero exit |
| `running` | **`return_code` is null and the process that wrote the report is still alive** — this is what a healthy stage looks like while you watch it. Not a problem, and it does not affect the exit code |
| `never finished` | **`return_code` is null and that process is gone** — killed or crashed before writing a result |
| `unknown` | `return_code` is null and liveness could not be checked from here — the report was written on another host (SLURM), or psutil is missing. Neither reading is asserted; the message names both. It exits 1 |
| `not run` | no report at all (hidden unless `--all`). Not a problem: it does not change the exit code, unless every stage is `not run` (see *Exit code*) |

Which stages get a row: the pipeline stages, `segmentation` through `growth_model` in the order
`run_pipeline.sh` runs them, always have one (`not run` when they have no report); so do the
optical-flow stages that end the script (`accessory_masks`, `optical_flow`, `growth_of`) while
the config enables them. Switched off, they have no row, even after a run that did nothing; switched
on after such a run, they read `not run`. Any other stage (`bio2tiff`, `denoising`, `movies`, ...)
appears only once it has written a report. So on an experiment where nothing has run yet, `status` prints
no stage rows, only `No stage has a report: nothing has run for this experiment yet.`, and exits 1.
Add `--all` to see the pipeline stages listed as `not run`.

The table cuts each row's message at 70 characters, so a folded per-position message (below) can
lose its position list; `--json` holds it whole.

#### Telling a running stage from a killed one

`return_code: null` is true of a stage the OOM killer stopped **and** of one that has simply not
finished yet. A record that cannot tell them apart makes `status` assert the fatal reading on every
healthily-running stage in turn — which is how the alarm it exists to raise gets waved away.

Each report records the **pid, host and process start time** of whatever wrote it, and `status`
asks whether that process is still there. The start time is what makes it safe: pids are recycled,
so a pid on its own would eventually name an unrelated process and call a killed stage healthy. A
report written on another host is reported as `unknown` rather than guessed at — a pid from another
machine means nothing here.

Two limits worth knowing. Reports written by an older FriendChip version carry no process record
and read as `never finished`, which is right: the runs they describe are over. And a stage launched
**from the webapp** runs inside the webapp's own process, so its pid stays alive as long as the
webapp does — there, `running` means "the server has not written a result yet", which is the most
that record can honestly say.

This is still a **reporting** artifact: [INV-21] forbids any runner reading it to decide work, and
the process record changes nothing about that.

#### An array stage is many processes, and the row is folded from all of them

`.friendchip/reports/<stage>.json` is one file per stage, written by every process that runs it.
On a workstation that is one process, and the record is honest. Under a **SLURM array** it would
not be: twenty tasks each run the stage with `--positions PosNN`, and if each wrote
`segmentation.json`, nineteen outcomes would be discarded and the twentieth presented as the
stage's. Measured on one array run — a twenty-position segmentation reported *"1 position(s), 2523
mask(s)"* at `rc=0`.

The wrong count is not the damage. **A task the OOM killer stops writes no report, and a sibling
writes an `rc=0` one over the top** — so the one thing `status` exists to catch would be invisible
on a cluster.

A process that covers part of a stage therefore writes its own shard, `<stage>.scope-<positions>.json`,
carrying a `scope` field that says which positions it covered. Keyed on the positions rather than
`SLURM_ARRAY_TASK_ID` deliberately: two tasks never share a position, the key means something when
you read it, and a hand-scoped `--positions Pos03,Pos04` off the cluster shards the same way.
An array task that never learned its positions (no `--positions` given) is keyed by its task
number instead: its shard is `<stage>.scope-task<N>.json`. Such a task was not narrowed, so it
ran the stage over the whole selection, and its report counts for every position in
`positions.selected`: a run whose every task succeeded reads `ok`, and a task that failed or never
finished makes every position it stood for not OK. With no `positions.selected` there is no
selection for it to stand for, and the per-position lists name it `task N`.
Such a shard also records its array's size (`array_task_count`, with `array_task_min`,
`array_task_max`, `array_task_step` and `array_job_id` when SLURM sets them), so a task that never
wrote a report is named: the row is `partial`, and its message says
`2 array task(s) produced NO report: task 3, task 4`. A task counts as reported when any array
wrote its `scope-task<N>.json`, so a lost task re-submitted on its own (`--array=3`) fills the gap.
An array given as a list SLURM cannot describe by bounds and step (`--array=1,3,7`) is counted
instead: `1 of 3 array task(s) produced NO report`. A shard written before the size was recorded
reads as before: no sibling is expected of it.
`status` folds the shards into one row per stage and reports, per position:

```
! segmentation  partial   2025-01-08 03:56  18/20 position(s) OK; 1 not OK: Pos07; 1 produced NO report: Pos12
· segmentation ran as 19 separate task(s) — the row above is folded from their reports, counted per position.
```

The rules the fold obeys:

- **Successes are counted per position, never `total − len(failures)`.** A task that died before
  writing anything leaves no shard at all, so subtraction cannot see it — and that is the case
  worth catching. The denominator is the **requested** positions, from `positions.selected`.
- **The worst shard wins.** A stage is only as healthy as its unhealthiest task, and the
  pessimistic reading is the safe one for a check whose job is to surface a silent kill.
- **A whole-stage run supersedes every shard older than it.** The stage was run again over all of
  its positions, so an older `--positions` shard is the record of a run the newer one replaced.
  Otherwise one old `--positions Pos01` shard would define coverage forever: a
  `growth_radius_movies` run that had just written 210 movies at `rc=0` would read
  `partial … 1/20 position(s) OK; 19 produced NO report`, because once any shard existed the
  stage's own whole report would never be consulted. A shard **newer** than the whole
  report is a re-run of that position after the full pass and still counts, with the whole
  report as the baseline for the positions it did not touch.
- **So does an array keyed by task number, once every one of its tasks has succeeded.** Its
  tasks ran the stage over the whole selection, so an older `--positions` shard is replaced as a
  whole-stage run would replace it: a `--positions Pos02` run that failed on Monday no longer
  fails the row after Tuesday's `--array=1-3` run reported `ok` on all three tasks. Only an
  array whose size was recorded, with its `array_job_id`, can do this, and only when it has a
  report from each of its task ids (from each of its count, for an `--array=1,3,7` list) and
  every one reads `ok`; one task missing, failed, still running or `partial` leaves the old shard
  on record. The array counts from its **earliest** task report, since no task records when it
  started, so a shard written between two of its tasks' reports is kept. A shard naming a
  position outside `positions.selected` is kept too: the array never ran it. Earlier task
  shards are never replaced this way.
- **...and the baseline only counts for what it still covers.** When every requested position
  has a newer shard, the old whole-stage record is out of scope entirely and no longer decides
  the row. Were it still folded into the worst-wins comparison, a stage whose every position had
  since been repaired would read `2/2 position(s) OK` beside status `failed` and the old `rc=1`.
  With no `positions.selected` the coverage cannot be
  resolved, and the conservative reading is kept.
- **An experiment from an older FriendChip version is read, not ignored.** Reports written to
  the older `.friendchip/checkpoints/` location are picked up when `.friendchip/reports/` has
  nothing for that stage, so such an experiment does not read as never run while
  `friendchip batch` (which asks per stage) sees it correctly. Nothing is migrated — the next
  run writes to the current location.

`--test` writes **no** report at all — not the "started" line, not the result, not a shard. Its
outputs go to `Verifications/`, so a record vouching for a position from a ten-frame test render
would be exactly the kind of status record this command exists to distrust.

A stage run as a single process (and any experiment from an older version) has only the unsharded
file, and its row is that file.

#### Reports from another machine are not a verdict on this one

`.friendchip/` travels with a staged copy of an experiment. On one cluster copy, three stages had
run there and **eleven more reports sat beside them from a workstation run five days earlier**,
every one `rc=0` — so a reader that ignores the host would answer "every stage ok" for a pipeline
that had run three stages on that machine. The webapp's *Work locally* copy-back includes
`.friendchip/` on by default, so this arrives through the supported path too, not only through a
hand-made copy.

`process.host` is the only thing distinguishing them, so `status` reports where the reports came
from. One foreign host is stated plainly — on a cluster
every report is written on a compute node and read on the login node, so that is normal and not a
warning. **More than one machine** is the real signal, and it warns:

```
! These reports were written on more than one machine, so they do not all describe the same run:
! node1 (this machine): 3 stage(s), newest 2025-01-07 21:44 — bio2tiff, denoising, segmentation
! workstation: 11 stage(s), newest 2025-01-02 19:30 — data_quality, growth_analysis, ...
```

It does not guess which set is stale — it reports where each came from, which is a fact and is
enough for a reader to see that one experiment's reports come from two runs.

The same goes for **which FriendChip checkout** wrote them: each report records the
Pixi manifest it ran from, its env and the FriendChip version (`process.manifest`, `pixi_env`,
`friendchip_version`) and **which commit** (`process.commit`, the full sha of the checkout's HEAD, and `process.dirty`, true when `src/`, `pixi.lock` or `pixi.toml` differ from it; both `null` outside a git checkout). One checkout present on this machine is a note; a checkout **not on this
machine** (the reports came with a copy) or **more than one** checkout warns. Neither changes the
exit code, and a report from an older version names none and says nothing.

```
! These reports were written by more than one FriendChip checkout, so not all by the same code:
! /home/me/FriendChip/pixi.toml (0.19.0): 9 stage(s)
! /cluster/FriendChip/pixi.toml (0.18.0): 3 stage(s) — NOT on this machine
```

It also warns when a stage reports success but **reads** a stage that did not complete —
"its output is built on missing input". A run refused before it wrote anything, which its
details say (`refused_before_writing`), is not counted against its readers: an export refused
before it wrote a frame (no `.lif`/`.nd2` beside TIFFs already exported or placed there by hand,
say) is named as a failed row of its own and the exit code stays 1, but the stages that read
those TIFFs are not called built on missing input, nor, after a passing
`friendchip verify bio2tiff`, older than the export. So is any stage refused by its settings check
before it started (a missing setting, ROI or upstream folder), which `friendchip reanalyse`
records as a failed row, unless that row replaces a run that failed or never finished: those
readers stay named. Any other failed run names its readers, one
that resumed every job but a failed one included (tracking with one position's masks missing),
and so does a failed `verify`.

That check uses a hand-maintained consumer map (`STAGE_CONSUMES` in `stages/reports.py`), *not*
pipeline order. Order is not dependency: `growth_movies` reads `Tracking/`, including the
`track_output_strack_updated.csv` that `growth_analysis` writes there, never `radius_analysis/`, and no stage in that map reads `data_quality` (a `REVIEW NEEDED` verdict exits 0 and blocks nothing). An order-based
version flagged **eight** stages on real data when one was real, and a warning that is usually
wrong gets ignored — the same failure as saying nothing.

The map, as the code holds it (`friendchip describe --json` gives each registry stage's `reads`
from the same map, and a test holds this table to it):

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

What the edges stand for:

- **`growth_analysis`**: the cleaned `track_output_strack_updated.csv` it writes into `Tracking/`
  (and, for the significance and model stages, `growth_data.csv`), so a re-run of it makes its
  readers stale.
- **`proximity`**: the partner-fraction table the interface scopes select by, and the
  `partner_effect` fit reads.
- **`growth_radius_analysis`**: the interaction-range table (`interaction_model`'s cross-check) and
  each condition's `manifest.json` (`growth_radius_movies`'s radius).
- **`bio2tiff`**: the `Tiff/` frames a stage measures, or only the `Tiff/_frame_times.json` clock
  its fits run on. One edge covers both, so a re-run that changes only the clock also flags a
  stage that reads only the frames.
- **`denoising`**: the denoised frames. The edge is listed whatever `segmentation.use_denoised`
  (or `movies`' `tiff_source`) says, so it can over-warn on an experiment that segments the raw
  frames.
- **`segmentation`**: the masks, read directly from `Segmentation_masks/`.

`bio2tiff` and `denoising` are outside the pipeline order, so they have a row only once they have
a report; a stage whose report is absent (an experiment that never denoised, a tree copied without
its export's report) flags nothing. `growth_aggregate` and `growth_database` are not in the map:
they write no per-experiment report, and `friendchip study status` judges them.

Some reads happen only under a setting, so their edges stand only where the setting turned the
read on. The denoised set is one: with `segmentation.use_denoised` off, a failed or later
`denoising` is never named against segmentation. The setting is read from the config as it stands.
The movies' cell paint is judged on what the movie on disk was drawn with: its report names the
channels it painted per cell (`details.cell_painted_channels`, after any paint the movie refused
and drew as the image), and the config as it stands decides only for a report written before
movies recorded that:

| Stage | Also reads | Only when |
|---|---|---|
| `segmentation` | `denoising` | `segmentation.use_denoised` is on |
| `optical_flow` | `denoising` | `optical_flow.denoised_method` names a method |
| `movies` | `lineage`, `growth_analysis`, `denoising` | `lineage` and `growth_analysis`: a channel the movie draws paints its cells (`movies.channels.*.paint` is `cell`): each of `channels.selected` not switched off, or, when none of them is drawn, each `movies.channels` entry not switched off; `denoising`: `movies.tiff_source` is `crop_stab_denoised` |

A movie that paints cells fills them from lineage's label stack and the cleaned table
`growth_analysis` writes, so a later run of either makes it stale. An image movie draws only the
frames and is never flagged against them.

#### A stage can be `ok` and still describe a world that has been replaced

`status` also names a stage whose **input stage ran again afterwards**. Each stage's
`[INV-21]` manifest answers "did THIS stage finish?"; nothing answered "is this stage's output
still downstream of its inputs?" — and a partial re-run, which `reanalyse` invites, leaves exactly
that behind.

In one measured case `growth_analysis` re-ran and rewrote `growth_data.csv`, `growth_model` and
`interaction_model` did not, and their tables sat four days stale — derived from a file that no
longer existed. The IC50 a reader would have quoted moved by 5.4%. Every stage reported `ok`, and
every stage was right: each one did succeed when it ran.

    ! growth_model last ran BEFORE growth_analysis, which it reads, ran again — its output
      describes the previous generation. Re-run it if you are about to read it.

It uses the same checked consumer map as the "did not complete" warning, and it is **reporting
only**: nothing re-runs, because deciding what to recompute is yours and a cascade is how an
afternoon disappears. A stage with no timestamp on either side produces no verdict at all —
"cannot tell" must not read as stale, and must not read as fine.

"Ran again" means its **outputs changed**, not merely that it ran: a re-run of bio2tiff, segmentation,
tracking or lineage that resumed every job (nothing to redo) records that it changed nothing, and
its consumers are not flagged. A bio2tiff re-run that writes or re-times `Tiff/_frame_times.json` counts as
a change. The report keeps the time its outputs last changed
(`outputs_changed_at`), so a no-change segmentation re-run does not mark tracking "previous
generation" while tracking's own resume plan says nothing needs redoing. A stage that does not
say — and any report from an older version — is judged by when it ran, which can only over-warn.

**`friendchip verify <stage>` keeps the run's record** (not under `--test`, which writes no
report). It rebuilds no output, so it never changes who made the outputs or when: the report it
writes holds the verify's own verdict and the time it was written (`updated_at`), and takes who
ran the stage and when from the stage's whole-stage report. What it takes depends on how that run
ended:

| The run before the verify | Kept from its report | Not kept |
|---|---|---|
| succeeded | when the stage ran (`ran_at`, which the stage's own staleness is judged on), when its outputs last changed (`outputs_changed_at`), which machine and checkout ran it (`host`, `manifest`, `pixi_env`, `friendchip_version`, the commit), and the run's details, including the declaration and coupled-gate records | nothing: `status` answers as it did before the verify |
| failed (a failed verify reads the same) | `ran_at`, `outputs_changed_at`, the machine and checkout | the details: the stage is listed as having run under another declaration or before the coupled gate wherever those apply |
| never finished (a killed run, or a checkpoint a restart reset) | `ran_at` (when that run started), the machine and checkout | the details, and `outputs_changed_at`, which is the time of the verify: every stage that reads the verified one is named as built on a previous generation |
| no whole-stage report: none, an unreadable one, a run over `--positions` only (or one after the whole run) | the machine and checkout, only when every report on record (each `--positions` run's, and a whole-stage report older than them) names the same machine, checkout and commit; a whole-stage report every selected position has been re-run past is not on record | the times and the details: the record is dated now. When the reports name more than one machine, checkout or commit, or one cannot be read or names none, the record names no machine or checkout at all, never the one that ran the verify |

A verify the config refuses (`Verification not done — the config is refused: <why>`, exit 1) judged
no output and writes no report, so `status` answers as it did before; see
[[Command validate plan verify]] → *`verify`*.

The outputs on disk are no newer than the run's report, so the verified stage keeps its own
warning about any input that changed between the run and the verify, and `status` names the
machine that made the outputs, not the one that checked them. A stage that read a failed run's
outputs after that run is not named as built on a previous generation because of the verify. The
one time a verify does set is `outputs_changed_at` after a run that never finished: its report
holds the time from before that run, and when the killed run last wrote is recorded nowhere, so
the verify's time, the latest it can be, is used; it is not guessed from when the output files
were last modified. With no whole-stage report, the machine and checkout kept are the part every
report on record shares (not a process id, and whether the checkout had uncommitted changes only
when every run says the same); a record that names none reads as a report from an older version
does: `host` and `manifest` empty, and no commit for `friendchip growth-database`.
A report with no machine and checkout on it (written by an older FriendChip version) keeps none
after a verify. Re-running the stage writes a full record again.

A report whose last writer was a verify by an older FriendChip version already names the
verifying machine and checkout, and reads no differently from one that names the run: it keeps
doing so, through later verifies too, until the stage runs again.

#### A position you excluded, and the stages that have not caught up

An experiment that declares `growth_analysis.excluded_positions` gets one line per position with
its reason, and a warning for each analysis stage whose report names a DIFFERENT declaration (or
none) — after you declare an exclusion, which stages' level statistics still include the chamber:

    · Pos02 is declared excluded — left out of every level statistic, its per-position outputs kept: aberrant technical replicate
    ! growth_model ran under another declaration (no exclusion) — its level statistics do not reflect the current one. Re-run it.

Read from `details.declared_excluded` of every report on record for the stage (its whole-stage
report and each `--positions` report written after it, the whole-stage report left out once every
selected position has been re-run since, as the stage's row leaves it out); a stage that skipped
is not judged. A
declaration every stage would refuse (a blank reason, an unselected position) is named too. None of
it changes the exit code.

A reporter-only exclusion (`acquisition.reporter_excluded_positions`, read with
`fluorescence_is_expression` on; [[Pipeline Stage Commands]] → *A position whose reporter readout
is wrong*) gets its own line per position, and a warning for each reporter stage
(`data_quality`, `growth_depth_analysis`, `single_cell_analysis`, `lineage_selection`) whose
report's `details.reporter_excluded` names another set:

    · Pos02's reporter readout is declared excluded — left out of every reporter statistic, its growth kept: glow over the field
    ! single_cell_analysis ran under another reporter exclusion (no reporter exclusion) — its reporter statistics do not reflect the current one. Re-run it.

The same goes for the coupled replicate gate ([[Analysis Growth Analysis]] → *A pair leaves
together*). Where it is armed (a prototroph / auxotroph pair is bound and a dose split declared),
`status` names, in one warning, every analysis stage whose report has no `details.coupled_excluded`:
it ran before that gate existed, so its level statistics may still hold a chamber whose partner
is below the gate. Re-run them. `--json` lists them as `coupled_gate_stale`.

A report can lose its run's details: a verification that fails after the run, followed by one
that passes, leaves a report holding only that verification. Which exclusions and gates the run
applied can then no longer be read, so `status` names those stages in their own warning, never as
having run before a gate, and asks you to re-run them. `--json` lists them as `details_lost`.
A stage that does not apply (the partner-proximity analysis on a declared monoculture) records
its skip in `details.skipped`; it applied no gate, so none of these warnings names it, and the
record keeps the skip whatever later verifications find. A report
with no details at all (such a skip from before skips said so) reads the same, and so does such a
report after a passing verification: the verification records `details.run_recorded_no_details`
beside its own, so the report is never taken for one whose run's details were lost.

#### A generated SLURM script older than this FriendChip

The two scripts `friendchip generate-slurm` writes into the experiment directory
(`submit_slurm_array.sh`, `slurm_stage.sh`) carry a revision stamp, and nothing upgrades them. When
one is older than the revision this FriendChip generates, or carries no stamp at all (read as
*unstamped (predates every fix)*), `status` names it and how to regenerate it:

    ! slurm_stage.sh is revision 7; this FriendChip generates revision 11
      Regenerate before the next cluster run: friendchip generate-slurm --config <exp>/friendchip_config.json

`--json` lists them as `stale_slurm_scripts`. It does not change the exit code.

#### The tracking layout

With splits declared, today's `tracking` tracks each position and channel once over the declared
split span (the **whole-movie layout**), and `growth_analysis` cuts each split out of it; an
experiment tracked before that has one tree per split (the **per-split layout**), which every stage
still reads as it is ([[Pipeline Stage Commands]] → *`tracking`*). `status` names the layout of
every tracked channel under the selected positions (every position when none is selected), and
says how to move a per-split one:

    · Tracking layout: whole movie at 1 channel(s), each split cut out of it by growth_analysis; per split at 1 channel(s)
    ! 1 channel(s) still tracked per split (the older layout): re-track to get the whole-movie layout (the analyses read them as they are): Pos01/Phase

A channel whose split folders sit beside a whole-movie tree counts as whole movie: those folders
are superseded, to delete. Without declared splits it says nothing. `--json` lists the channels as
`tracking_layout` (`whole_movie`, `per_split`, each a list of `PosNN/<Channel>`). It does not
change the exit code.

#### Per-split tracking folders a re-track replaced

Re-tracking an experiment tracked per split writes the whole-movie tree at each channel root and
keeps the old `Tracking/PosNN/<Channel>/<split>/` folders beside it. Once the channel's lineage is
built over the whole movie, nothing reads them (lineage names them superseded). `status` names them
with their total size and the command that removes them:

    · 2 per-split tracking folder(s), 0.4 GiB, are superseded by their channel's whole-movie tracking and lineage, and nothing reads them: Pos01/GFP/baseline, Pos01/GFP/starved. `friendchip cleanup --config <config>` lists them; add --apply to remove them.

Past five folders the line names the first five and how many more.

It names exactly the folders `friendchip cleanup --config` would remove, from the same finder, over
every position on disk ([[CLI Common Flags]] → *`--config` — per-split tracking folders a re-track
replaced*); a folder beside a channel whose whole-movie lineage is not built yet is not named.
`--json` lists them as `superseded_tracking_folders` (`folder`, `bytes`). It does not change the
exit code.

#### Stale cuts of a split `growth_analysis` leaves out

A split cut out of a whole-movie lineage (`lineage/splits/<split>/`) that has gone stale is refused
by every stage that reads it until `growth_analysis` cuts it again, which it never does for a split
`growth_analysis.selected_splits` leaves out. `status` names such cuts and the command that removes
them:

    ! 1 stale split cut(s) of split(s) growth_analysis.selected_splits leaves out, which every stage that reads them refuses and no stage cuts again: Pos01/GFP/lineage/splits/starved. `friendchip cleanup --config <config>` lists them; add --apply to remove them, so the splits are skipped.

Past five cuts the line names the first five and how many more. It names exactly the cuts
`friendchip cleanup --config` would remove, from the same finder, over every position on disk
([[CLI Common Flags]] → *`--config` — stale cuts of a split `growth_analysis` leaves out*).
`--json` lists them as `left_out_stale_cuts` (`folder`, `bytes`, `reason`). It does not change the
exit code: the stage that refused the cut says so in its own row.

#### Splits kept from another FriendChip version

Six stages keep a split whose record says its inputs and settings are unchanged:
`growth_time_analysis`, `growth_significance`, `single_cell_analysis`, `interaction_model`,
`growth_movies` and `growth_radius_movies`. The code is not part of that comparison, so a fix in
a newer FriendChip reaches such a split only under `--force`. Each split's record (each movie's
entry, for the movie stages) names the FriendChip version, commit and dirty flag that wrote it,
and `status` names, one line per stage, the results on disk another version wrote, or whose
record has no version:

    · growth_time_analysis keeps 4 split result(s) made by a FriendChip version other than 1.4.0 (2 by 1.3.0, 2 with no version recorded); `--force` re-runs them, worth it only if the release notes' Upgrading section says this stage's outputs changed. Sample: interface_both_5um/time_analysis/baseline, whole_chamber/time_analysis/baseline, whole_chamber/time_analysis/starved and 1 more.

**The line is a reminder, not an order to re-run.** It compares version numbers only and cannot
tell whether a stage's code changed between them, so after an upgrade it names every kept split
of these stages, on every analysed experiment, until the stage is re-run with `--force`. Check
the release notes (the changelog's *Upgrading* section) before forcing anything: re-run a stage
only when they say its outputs changed.

Each line names the first three results by path under `Growth_rates_analysis/` and how many more.
Results written at the running version by another commit are not named, since a development
checkout moves far more often than an experiment is re-analysed (the commit is recorded for the
record's own sake). A test run's records (under `Verifications/`) are not read. Recording the
stamp changes no decision: a split kept before is kept after. `--json` lists them as
`splits_from_other_code`. It does not change the exit code.

#### A tracking folder written without its `+`

A per-split tracking from an older FriendChip dropped a `+` from a split's folder name (split
`+CA` was tracked into `CA/`). Lineage and the analyses name a leftover `CA/` and leave it unread
(it is not a split `ca`), so until it is renamed that tracking is analysed under no name. `status`
names each one, with the rename that makes it that split's output again:

    ! 1 tracking split folder(s) were written by an older tracking that dropped a '+' from the split name; lineage and the analyses leave them unread. Rename each to read it as that split, or delete it and re-track to get the whole-movie layout:
      Tracking/Pos01/Phase: 'CA' -> '+CA'

It looks under the selected positions and every channel folder there tracked per split (a folder
another configured split owns, such as a real `CA` split beside `+CA`, is not named). `--json` lists them as `tracking_folders_without_sign` (`where`, `folder`, `rename_to`;
empty when there are none). It does not change the exit code. See [[Pipeline Stage Commands]] →
*`tracking`* for the rename.

#### An image cut into chambers that still holds its own outputs

Once an image is cut into chambers (Crop/Stab → *Add chamber*, see
[[Configuration and the Webapp]]) it is no longer analysed: its chambers are. Masks, tracks and per-position analysis files
written under the image's own name before the cut are then read by nothing, and nothing deletes
them. `status` names each such image once, with its chambers as they are shown and what it still
holds: a folder of exactly the image's name under `Segmentation_masks/`, `Tracking/`, each
`Denoised_images/<method>/`, `Optical_flow_analysis/` and `Optical_flow_GR/`, and the files named
`PosNN_…` in each folder under `Growth_rates_analysis/`, counted. A chamber's folders are never
counted against its image (`Pos04` does not match `Pos04-01`), and `Tiff/PosNN` is the image itself,
never named:

    ! Pos04 is cut into chambers (Pos04-01, Pos04-02) but still holds its own outputs from before the cut, which nothing reads: Segmentation_masks/Pos04; Tracking/Pos04; Growth_rates_analysis/whole_chamber/plots/Pos04_* (2 files). Delete them by hand when you no longer need them.

`--json` lists them as `chambered_image_outputs`. It does not change the exit code.

#### Distances sharing a radius bundle

`growth_radius_analysis` names each distance's bundle by its whole micron (`manual_<R>um`), so two
entries of `growth_radius_analysis.distances_microns` that round to the same micron (8 and 7.5 µm)
share one name: the first listed gets the bundle and the others none. The stage warns as it runs,
the webapp says so under the *Interface distances* field when Pipeline Settings opens and on every save, and `status`
names it from the config, so a clash is named before the stage runs and stops being named once the
list is fixed:

    ! growth_radius_analysis.distances_microns: 8 and 7.5 µm all round to manual_8um, so the bundle is measured at 8 µm and 7.5 µm gets none. The interface scopes and the partner_effect tables are unaffected. Give each distance its own whole micron, or drop the duplicate. Then re-run growth_radius_analysis.

`--json` lists them as `distance_name_collisions` (`bundle`, `measured_um`, `unmeasured_um`; empty
when there are none). It does not change the exit code.

#### A reporter position the glow check did not re-check

With `acquisition.fluorescence_is_expression` on, lineage compares each position's
outside-chamber reporter background with the experiment's floor, and `status` names a position
found raised (`--json`: `reporter_background_raised`). It reads lineage's whole-stage report and
every report a run `--positions` narrowed wrote after it; a position's verdict, per reporter, is
the newest report's whose check compared it (a check `not_assessed`, with too few positions,
compared none). A narrowed run compares its positions with the other positions'
earlier lineage tables, and leaves out a table whose record says it was built under other
settings, so a position an earlier run named raised could go unchecked without a word; `status`
names each table left out, until a newer run compares its position:

    ! Pos10/Phase/starvedDrug: reporter background not re-checked: its table was built under other settings (stage parameters changed) (lineage). Re-run lineage on that position to compare it again.

`--json` lists them as `reporter_background_not_rechecked` (`position`, `table`, `reason`; empty
when none). It does not change the exit code.

#### A newer FriendChip release

When a newer FriendChip release than yours is known, `status` ends with one line naming it, with
links to the full changelog at that release and to [[Getting Started]] → *Updating*:

    · FriendChip 0.21.0 is available (you have 0.20.0). Full changelog: https://github.com/cxen/FriendChip/blob/v0.21.0/CHANGELOG.md  How to update: run `friendchip self-update` (https://github.com/cxen/FriendChip/wiki/Getting-Started#updating)

`status` asks nothing over the network: it reads the answer the webapp and `friendchip --version`
keep for you (at most a day old; [[Configuration and the Webapp]] → *The update notice*). Nothing
is printed under `--json`, when you are up to date, or when the check is off
(`FRIENDCHIP_NO_UPDATE_CHECK=1`, `DO_NOT_TRACK=1`, or inside a SLURM allocation). It does not
change the exit code.

#### Does data_quality's verdict need a look?

Once `data_quality` has run to success, `status` reads its verdict (`data_quality_verdict.json`,
the file the study readers read) and says when it is REVIEW NEEDED, naming the QC jobs and splits
that produced no result:

    ! data_quality's verdict is REVIEW NEEDED (no result in split(s) starved; 1 QC job(s) with no result: Pos02/GFP (starved)); study statistics leave this acquisition out until it is TRUSTWORTHY.

A verdict written by an older FriendChip version can read TRUSTWORTHY beside a job or split with
no result, which it did not yet count against itself; `status` names that too and asks for a
`data_quality` re-run. Nothing is said for a TRUSTWORTHY verdict that saw every job. It does not
change the exit code: the stage ran, and the verdict asks for a look. See
[[Analysis Data Quality]], *The verdict*.

#### Where did the medium switch, and is each window steady?

Once `data_quality` has run, `status` also prints its advisory lines on the medium switch, on what the
cells followed across each declared switch did there, and on the steady state (see
[[Analysis Data Quality]], *Medium switches and steady state*), whatever the verdict:

    · medium switch: candidates at frame 30 (disturbance + growth change); declared 30: agrees
    · switch at frame 30: growth (h⁻¹) 1 h before to 1 h after, of all cells and of the cells followed across it: GFP 0.60 to 0.21, followed 0.60 to 0.45 (310 of 420 cells)
    · steady state: treated window 200-600: steady throughout
    · shared disturbances (a frame where cell size or background jumped at once in at least 50% of the positions; a jolt in a single chamber is not marked): held by growth windows in late
    · shared disturbance in late, frame 20: 80 of 480 growth windows hold one (Pos01 20 of 120, Pos02 20 of 120, Pos03 20 of 120, Pos04 20 of 120)

They never change the exit code. In `--json` they are the list `data_quality_verdict.timeline`.
The webapp does not show them ([[Configuration and the Webapp]], *What the webapp does not show*).

#### Has anyone looked at the montage?

`data_quality`'s verdict certifies the tables against the segmentation, not against the cells (see
[[Analysis Data Quality]], *How to interpret*, item 4). So once `data_quality` has run to
success, `status` says whether its montage strips have been looked at and the look recorded:

    ! data_quality's montage has not been reviewed (24 strip(s)) — the experiment is not done until someone looks [INV-26].
      Record the look: friendchip montage-review --config <experiment>/friendchip_config.json
    · Montage reviewed by <reviewer> on 2025-01-05: 3 artefact, 20 real, 1 unsure.
    · Montage checked (drawn before the review record existed).

A review covers the exact strips it was recorded against (each montage index is hashed), so a
`data_quality` re-run that draws other strips turns it into a warning that names the index files
that changed, with the same *Record the look* hint:

    ! The montage review (<reviewer>, 2025-01-05) covers another draw: data_quality re-ran since (<index files>).

Montages drawn by an older FriendChip version have no `review_rule` column in their index and read
as **checked**. Nothing is written into those experiments. None of it changes the exit code: a
pending look must not fail a batch.

To record a look:

```bash
friendchip montage-review --config $CFG            # the strips, with their paths, and the state
friendchip montage-review --config $CFG --sheet    # writes montage_review.csv beside the montage
# fill `verdict` on every row: artefact / real / unsure (`note` optional)
friendchip montage-review --config $CFG --record --reviewer "<who looked>"
```

Every flag, the sheet's columns, what `--record` refuses and the review states are on
[[Command montage-review]].

### Exit code

`0` only when every stage with a report is `ok` or `running`; `partial`, `unknown`,
`never finished` and `failed` each make it `1`. A `not run` stage does not count, except that an
experiment where no stage has any report exits `1`: nothing has run, so there is no success to
report. None of the warnings under the table (stale generation, incomplete input, declarations, the coupled gate, SLURM
scripts, data_quality's verdict, the montage, queued movies, tracking folders) changes it.

A stage still running on this machine does not make it `1`, so `status` is safe to call mid-run.
Two cases to know before chaining it in a script (`status && next`):

- **`partial` stops the chain.** [[Command batch]] proceeds on `partial` (and on `ok`); `status`
  does not, because a partial stage is exactly what it exists to surface.
- **A stage running on another machine reads `unknown`**, which exits 1: from a cluster login
  node, a healthy stage still running on a compute node cannot be told from a killed one.

### `--json`: the same verdicts, as data

```bash
pixi run -e bioio friendchip status --json --config <experiment>/friendchip_config.json
```

For a script or an agent, which should not parse the table: its wording changes freely. The JSON
is a second rendering of the **same** verdicts, never a second classifier, so it always agrees
with the table and returns the same exit code. Stdout holds the JSON and nothing else: a warning
raised while the verdicts are read goes to stderr (as with `montage-review --json`).

| Field | Content |
|---|---|
| `schema` | `friendchip.status/2` — bumped only when a field is renamed, removed or changes meaning |
| `config` | the path of the config that was read |
| `exit_code` | the command's exit code (`1` with every stage `not run` when no stage has a report) |
| `stages` | the pipeline stages (`not run` included; the optical-flow stages only while enabled) and any other stage that has a report: `stage`, `status`, `return_code`, `checkpoint`, `updated_at` (when the report was written), `ran_at` (when the stage last ran over its outputs; a `verify` keeps the run's, whatever its outcome), `outputs_changed_at` (when its outputs last changed; `""` when not known: a run refused before it wrote, with nothing on record before it), `message`, `pid`, `host`, `hosts`, `shards`, `manifest` / `pixi_env` / `friendchip_version` (the checkout that ran the stage, which a `verify` keeps; `""` on an older report, or after a verify with no one producer on record), `positions_ok` / `positions_not_ok` / `positions_silent`, `tasks_silent` / `tasks_silent_unnamed` (a task-keyed array's tasks that wrote no report: their numbers, else how many) |
| `running` | stages whose writer is alive right now |
| `never_finished` | killed or crashed before writing a result |
| `unknown` | `{stage, host}`: started, never wrote a result, liveness not checkable from here |
| `built_on_incomplete_input` | `{stage, reads}`: reports success but reads a stage that did not complete |
| `stale_generation` | `{stage, reads}`: last ran before the outputs of a stage it reads changed again |
| `hosts`, `multiple_hosts` | which machines wrote the reports; `true` when more than one did |
| `checkouts`, `multiple_checkouts` | `{manifest, exists_here, versions, pixi_envs, stages, newest}` per FriendChip checkout that wrote the reports, newest first; `exists_here` is judged on this machine; `true` when more than one did |
| `stale_slurm_scripts` | `{script, revision, generator_revision}` for generated scripts older than this FriendChip |
| `declared_exclusions` | `{position, reason}` for each `growth_analysis.excluded_positions` entry |
| `declaration_error` | why the declaration cannot be read, or `null` |
| `declaration_stale` | `{stage, ran_under}`: reports success but ran under another declaration (`ran_under` is the `{position: reason}` it used) |
| `coupled_gate_stale` | stages that report success but ran before the coupled replicate gate, where the gate is armed for this experiment (re-run them) |
| `details_lost` | stages whose report holds only a verification, not their run's details, so the exclusions and gates they applied cannot be read (re-run them) |
| `reporter_exclusions` | `{position, reason}` for each `acquisition.reporter_excluded_positions` entry, when the experiment has reporters |
| `reporter_exclusion_stale` | `{stage, ran_under}`: a reporter stage that reports success but ran under another reporter-only set |
| `montage_review` | `{state, n_strips, reviewer, reviewed_at, counts, changed, record, sheet}` once `data_quality` has succeeded, else `null`; `state` is `not_reviewed`, `stale`, `reviewed`, `checked` (drawn before the record existed) or `no_montage` |
| `tracking_folders_without_sign` | `{where, folder, rename_to}` per split folder written without its `+`; empty when none |
| `tracking_layout` | `{whole_movie, per_split}`: the `PosNN/<Channel>` tracked over the whole movie and those still tracked per split; both empty when no split is declared |
| `superseded_tracking_folders` | `{folder, bytes}` per per-split tracking folder (`PosNN/<Channel>/<split>`, under `Tracking/`) beside a channel whose whole-movie tracking and lineage are built: what `friendchip cleanup --config` removes with `--apply`; empty when none; advisory, never the exit code |
| `left_out_stale_cuts` | `{folder, bytes, reason}` per stale split cut (`PosNN/<Channel>/lineage/splits/<split>`, under `Tracking/`) of a split `growth_analysis.selected_splits` leaves out, `reason` the stages' refusal of it: what `friendchip cleanup --config` removes with `--apply`; empty when none; advisory, never the exit code |
| `splits_from_other_code` | `{stage, this_version, n, other_versions, unrecorded, sample}` per stage that keeps a split by its record, for the kept results on disk that another FriendChip version wrote or whose record names none: `this_version` the running version, `other_versions` `{version: count}`, `unrecorded` the count whose record predates the stamp, `sample` the first three by path under `Growth_rates_analysis/` (a movie stage's result is one movie); a stage with none is left out; advisory, never the exit code |
| `chambered_image_outputs` | `{image, chambers, outputs}` per image cut into chambers that still holds outputs under its own name: `chambers` by name (`PosNN-kk`), `outputs` the folders (relative paths) and the `PosNN_*` analysis files counted per folder; empty when none; advisory, never the exit code |
| `distance_name_collisions` | `{bundle, measured_um, unmeasured_um}` per radius bundle name that the configured `growth_radius_analysis.distances_microns` share (the first listed is measured, the others get no bundle); read from the config, not a report; empty when none |
| `reporter_background_raised` | `{position, reporter, outside_background, floor, excess, typical_signal, declared}` per position named with an outside-chamber reporter background over the experiment's floor by more than the typical cell signal (`details.reporter_background_raised` of the newest lineage report, whole-stage or `--positions`, whose check for that reporter compared it); `declared` when `acquisition.reporter_excluded_positions` already leaves its reporter readout out; empty when none; advisory, never the exit code |
| `reporter_background_not_rechecked` | `{position, table, reason}` per earlier lineage table (`PosNN/<channel>/<split>`) a `--positions` lineage run left out of its reporter background check because its record names other settings (`details.reporter_background_check[*].earlier_tables_left_out`), until a newer lineage report compares its position, each once; empty when none; advisory, never the exit code |
| `data_quality_verdict` | `{trustworthy, complete, splits_without_result, jobs_without_result, predates_gate, verdict, timeline}` once `data_quality` has succeeded and its verdict is readable, else `null`; `verdict` is the verdict file's path, `timeline` the medium-switch, followed-cells, steady-state and shared-disturbance lines the table prints (empty for a verdict with none of those blocks); `jobs_without_result` is `{split: {"PosNN/Channel": reason}}` (`root` on an unsplit experiment), `complete` is `null` on a verdict with no `coverage` block, and `predates_gate` is `true` for a verdict that reads trustworthy beside such a gap (re-run `data_quality`) |

A config that cannot be read gives `{"schema", "error", "exit_code": 1}`.

### What it does NOT do

It never decides work. [INV-21] keeps `.friendchip/reports/` one-way — a record that can outlive
its outputs must not drive a resume decision, and a test asserts no runner imports the reader.
Resume decisions read manifests written *beside* the outputs they describe.

## For maintainers

### Adding an edge to the consumer map

Keep it small and only add an edge you have checked — the authority is the consuming
runner's code: add an edge only where it reads the other stage's output. A missing edge costs a warning you would not have had; a wrong one
brings back the false alarms.
