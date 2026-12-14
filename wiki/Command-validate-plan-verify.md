# Commands: `validate`, `plan`, `verify`, `migrate`

> Task-first guide: [[Guide Process a New Experiment]].

Four pre-flight / repair commands that don't process image data — they check config, preview scope,
repair checkpoints, and bring an older experiment's config up to date.

---

> **Looking at a run that already happened?** These commands answer *"will this run, and is the
> config sound?"*. For *"what happened when it did — did every stage actually finish?"*, use
> [[Command status]], which reads the per-stage reports.

## When to use it

- **`validate`**: before the first big run of a new experiment, and before each stage of it with
  `--stage`. It is cheap insurance against a config typo that would otherwise surface hours into a
  run.
- **`plan`**: before launching, to see each stage's validation messages and how much of a re-run
  would be redone, especially after changing positions, frame ranges or splits.
- **`verify`**: to confirm a stage produced every expected file before moving downstream, or after
  an accidental restart reset a checkpoint while the outputs are all present.
- **`migrate`**: before re-running an experiment whose config an earlier version wrote, and any
  time `validate` prints a config-health block.

## Do this

1. On a new experiment, validate the stage you are about to run, then the next once its input
   exists (`--stage bio2tiff` first, then `--stage segmentation` once the TIFFs are exported, and so
   on):

```bash
pixi run -e bioio friendchip validate --config <exp>/friendchip_config.json --stage bio2tiff
```

2. Fix every error it names and run it again.
3. Before launching a run or a re-run, read the plan. `--no-count` skips the slow resume counts;
   `--count-all` also counts the stages that are gated as expensive:

```bash
pixi run -e bioio friendchip plan --config <exp>/friendchip_config.json
```

4. After a stage has run, check its outputs on disk without re-running it:

```bash
pixi run -e bioio friendchip verify tracking --config <exp>/friendchip_config.json
```

5. If `validate` printed a config-health block, bring the config up to date:

```bash
pixi run -e bioio friendchip migrate --config <exp>/friendchip_config.json
```

## How to judge

- **`validate`** exits 1 on an error, and names each one: `Missing required setting: <path>`, a
  selected position without its cropping or stabilisation rectangle (draw them in the webapp's
  Crop/Stab tab, or deselect the position), or a sample-sheet position whose cells cannot be pinned
  to a channel, with the reason and the fix. Without `--stage`, on a new experiment, every stage
  after `bio2tiff` reports `Required upstream output is missing: <dir>`: that is expected before the
  earlier stages have run. The config-health block is advisory and never changes the exit code;
  its `run_pipeline.sh` line names stages your script would skip.
- **`plan`** exits 0 even when a stage's `checks` are not empty, so read them. In a stage's
  `resume` block, `"counted": true` means `skip` and `redo` are the stage's own resume decision,
  and `redo_because` names the jobs a re-run would redo; `"counted": false` comes with a
  `count_note` saying why there is no count; no `counted` key means nothing was asked.
- **`verify`** labels the stage `verified` when every expected output is there, and `failed`
  (exit 1) when they are not: `Verification failed — N expected output file(s) missing or empty`,
  or, when the outputs are there but their record disagrees, `N output set(s) stale, first:
  <reason> — re-run the stage`. A stage labelled `partial` exited 0 but its verifier found outputs
  missing: check `verification.missing` in the checkpoint JSON before using its numbers.
  `Verification not done — the config is refused` is about the config, not the outputs: the label
  has not changed.
- **`migrate`** lists what it added, dropped and spelled out, and keeps the previous file as
  `friendchip_config.json.old` when it changed anything. If it replaced your `run_pipeline.sh`,
  `diff run_pipeline.sh.old run_pipeline.sh` shows what moved.

## Next step

- After a run, [[Command status]] says whether every stage actually finished.
- If the upstream stages are done and only the analyses need re-running, use
  [[Command reanalyse]].
- For the flags every stage command takes (`--print-plan`, `--dry-run`, `--test`), see
  [[CLI Common Flags]].

## Reference

### `validate`

```bash
pixi run -e bioio friendchip validate --config <exp>/friendchip_config.json
pixi run -e bioio friendchip validate --config <exp>/friendchip_config.json --stage segmentation
```

Checks the config for problems before you commit to a long run. For each stage checked it asks
whether `source_directory` is set and exists, whether the stage's required settings are filled in,
and whether the upstream output directory the stage reads from exists. It checks that a setting is
there, never its value or type: a required setting is missing only when it is absent, `null` or empty
(`""`, `[]`, `{}`), and each one is named as `Missing required setting: <path>`. The required
settings are:

| Stage | Required settings |
|---|---|
| `bio2tiff` | `acquisition.digitizer_bits`, `acquisition.contrast_adjustment`, `positions.mark_and_find_groups_selection` |
| `denoising`, `segmentation`, `tracking`, `lineage` | `positions.selected`, `channels.selected` |
| every other stage | none beyond `source_directory` |

Every stage after `bio2tiff` also needs a **cropping and a stabilisation rectangle for each
selected position**. A position missing either (or holding a malformed one) is named, and the
stage refuses to run: without them it would be segmented on the full, unstabilised frame and
skipped by every depth reader, with nothing saying so. Draw the rectangles in the webapp's
Crop/Stab tab, or deselect the position. An experiment on the legacy pre-cropped `Tiff_crop_stab/`
tree (no `Tiff/`) is exempt.

It also checks the **sample sheet's cell identity** (whichever stages are checked). Every position
whose `Species` / `Culture` row declares cells that FriendChip cannot pin to a channel is an
error, named with the reason and the fix:

```
sample sheet (cell identity):
  - Pos02: strain 'strain A' names no acquired channel (GFP, mCherry); add a Channel column to
    the sample sheet naming each strain's channel in the same order (e.g. 'GFP + mCherry')
```

A position is unbindable when a strain name spells no acquired channel or more than one, two
strains land on one channel, or the counts disagree (two strains, three Culture words; a `Channel`
column naming fewer channels than strains). Such a position has no identity: its channels are
coloured and labelled by fluorophore, and no analysis knows which strain is which. A blank row
declares nothing and is not flagged. `growth_analysis` logs the same lines, and
`Growth_rates_analysis/cell_identity.json` records them under `unbound_reasons`.

| Flag | Type | What it does |
|---|---|---|
| `--config <path>` | path | Config to validate (defaults to `friendchip_config.json` in the directory `friendchip` runs in; under `pixi run` that is the FriendChip checkout, see [[CLI Common Flags]]). |
| `--stage <name>` | choice | Validate only one stage instead of the whole pipeline. A stage alias (`segment`, `track`) names its full stage. |

It also prints a **config health** block whenever the experiment is behind the installed
FriendChip — and stays silent when it isn't:

```
Config health:
  written by     : 0.11.0  (installed 0.12.1)
  missing keys   : 9  (compute, chamber, data_quality, …)
  run_pipeline.sh: stale — FriendChip wrote it, but it predates current stages
                   — would not run: data_quality
  → fix: friendchip migrate --config <exp>/friendchip_config.json
```

When `growth_analysis` is among the stages checked, `validate` also reads `Tiff/_frame_times.json`
(the recorded acquisition time of every frame; see [[Analysis Growth Rate Metric]]) and warns about
every analysis window holding an interval more than 25% off `time_between_images_min` (the whole run
when the experiment has no splits), or that no record exists yet. Also advisory: it never changes the exit code, and it never opens a raw file.

`written by` is the config's `friendchip_version` stamp, which every save rewrites: it names the
FriendChip that last saved the config (the webapp's auto-save included), not the one that created it.

Health is **advisory** — missing keys are not breakage (runners fall back to their own defaults), so
it never changes the exit code. The `run_pipeline.sh` line is the one worth reading: it names stages
your script would silently skip.

**When to use:** before the first big run of a new experiment. Cheap insurance against a
config typo that would otherwise surface hours into a run.

Without `--stage`, every stage is checked, including the upstream output each one reads. On a new
experiment those directories (`Tiff/`, `Segmentation_masks/`, `Tracking/`, …) do not exist yet, so
every stage after `bio2tiff` reports `Required upstream output is missing: <dir>` and `validate`
exits 1. That is expected before the earlier stages have run. On a new experiment, validate the
stage you are about to run instead (`--stage bio2tiff` first, then `--stage segmentation` once the
TIFFs are exported, and so on). The same error stays for a stage whose upstream stage you do not
run: `growth_of` reads `Optical_flow_analysis/`, which exists only after the optional
`optical_flow` stage.

---

### `plan`

```bash
pixi run -e bioio friendchip plan --config <exp>/friendchip_config.json
pixi run -e bioio friendchip plan --config <exp>/friendchip_config.json --stage tracking
```

Prints the **plan**: one JSON entry per stage, built from the config. Nothing runs. Each entry
holds:

| Field | What it holds |
|---|---|
| `stage`, `title` | the stage's name and title |
| `source_directory` | the experiment directory the stage would read and write |
| `runner_module` | the Python module that runs the stage |
| `checks` | the stage's validation messages: `source_directory`, required settings, crop/stab rectangles, upstream output. The sample-sheet identity check `validate` also makes is not among them, and `tracking`'s refusal of an unsigned split folder shows up in its `resume` note (below), not here |
| `command` | the command that runs it, with `<config>` standing for your config path |
| `resume` | what a re-run would skip or redo (below) |

The plan does not list the positions, channels, splits or frame ranges a stage will process; only
a counted `resume` block's `redo_because` names jobs. `plan` exits 0 even when a stage's `checks`
are not empty, so read them (or run `validate`, which exits 1).

The plan is JSON on stdout and nothing else; the resume summary and any warning go to stderr,
so `friendchip plan … | jq` reads it whole. The summary is printed only when more than one stage
is planned.

| Flag | Type | What it does |
|---|---|---|
| `--config <path>` | path | Config to plan from. |
| `--stage <name>` | choice | Plan only one stage. A stage alias (`segment`, `track`) names its full stage, and the plan entry carries the full name. |
| `--force` | flag | Preview the run `--force` would make: every resumable job counts as `REDO`. |
| `--count-all` | flag | Also count any stage whose preview costs a **data** read rather than a directory walk: `bio2tiff`, whose count opens each raw file's header, and `growth_analysis` on an experiment with no `Tiff/_frame_times.json`, whose count then reads the acquisition times from the raw files, or with no current `shared_disturbances.json`, whose count then reads every position's lineage table; without it such a stage reports why it was not counted. |
| `--no-count` | flag | Skip the resume SKIP/REDO counts — the slow half. Counting asks each stage's own resume decision about every job it would dispatch, which stats that stage's input tree; over SMB that is minutes. |

**When to use:** before launching, to see each stage's validation messages (`checks`) and how much of a
re-run would be redone (`resume`), especially after changing positions, frame ranges, or splits.
Individual stage commands also accept `--print-plan` and `--dry-run` (see [[CLI Common Flags]]),
which print a smaller entry for that one stage: `stage`, `title`, `runner_module`, `checks` and
`command`, with no `source_directory` and no `resume` block. They exit 1 when `checks` is not
empty.

#### What a RE-run will redo

Each stage's entry carries a `resume` block, and the command ends with a summary of which stages
skip completed work and which recompute everything:

```
Resume on a re-run: 14 of 21 stage(s) skip completed work.
  skips completed work : bio2tiff, segmentation, tracking, optical_flow, growth_analysis,
                         growth_time_analysis, growth_radius_analysis, lineage, growth_movies,
                         growth_radius_movies, data_quality, single_cell_analysis,
                         interaction_model, growth_significance
  recomputes everything: denoising, accessory_masks, proximity, ...
```

`growth_analysis` reuses only its window fits, and only with `growth_analysis.calculate_growth`
off (its count says so when the switch is on); its tables and figures are always rebuilt. Without
`Tiff/_frame_times.json` its count is gated like `bio2tiff`'s (see *Cost* below). See
[[Analysis Growth Analysis]] → *Refitting or reusing the window fits*.

**Resume is per-stage, not global**, and this summary tells you what an interrupted run would redo
without starting it and reading the log. A stage that skips work decides so from a record
checked against the outputs on disk and, where the stage records them, its parameters and an input
fingerprint — never from mere presence ([INV-21]), so deleting an output forces a genuine re-run.

Recomputing the analyses is usually **correct rather than wasteful**: they are cheap next to
tracking and must stay consistent with a config that may have changed. If the upstream stages are
already done and you only want the analyses re-run, that is what `friendchip reanalyse` is for — the
summary points at it.

The reported set is derived from the runners themselves, not a hand-maintained list, and a test
fails if a runner starts (or stops) resuming without saying so.

#### The numbers, where a runner can produce them

For a stage that can count, the summary also says **how many** jobs are on each side, which is what
turns *"do I need `reanalyse`, or can I just re-run?"* into a calculation:

```
  Of the work already on disk:
    tracking: 180 job(s) would be SKIPPED, 0 REDONE
```

A stage that could not count is listed with its note instead of being left out
(`bio2tiff: not counted — … Pass --count-all.`).

and the stage's JSON entry carries the same numbers:

```json
"resume": {
  "supported": true,
  "counted": true,
  "skip": 180, "redo": 0, "unknown": 0, "jobs": 180,
  "redo_because": ["Pos02/Phase/starved: tracking settings changed since these outputs"]
}
```

Three states, and they are deliberately different things:

| what you see | what it means |
|---|---|
| `"counted": true` | the runner answered. `skip`/`redo` are its **own** resume decision applied to the jobs it would dispatch |
| `"counted": false` + `count_note` | it gave no count, and the note says why: its inputs are not on disk yet, the stage is switched off (`optical_flow.enabled: false`, `skip_movies`), under `plan --force`, `growth_time_analysis`, `growth_radius_analysis`, `growth_significance`, `single_cell_analysis`, `interaction_model` and `growth_radius_movies` (they recompute by construction), the run itself would refuse (an invalid `tracking` setting or `denoising` parameter, say: the note is the refusal), the stage is gated as expensive (below), or the count raised an error (`could not be counted: …`) |
| no `counted` key | nothing was asked: the stage does not resume, or you passed `--no-count`. A runner that cannot be imported in the env you ran `plan` from also lands here, and reads as not resuming (`"supported": false`, listed under *recomputes everything*); from the `bioio` env every resuming runner imports |

The count is **never** a second derivation sitting beside the real decision. Each runner's preview
enumerates the jobs with the same resolver `run()` and `verify` share, and asks the same "is this
already done?" function `run()` consults before skipping — so a preview cannot disagree with the run
it predicts. Cover: a `predict → run → compare` test per runner, plus a rule that fails if a preview
is added without asking that function.

#### What "unchanged inputs" means

A stage skips a job when its record's fingerprint of that job's **inputs** still matches disk. The
input list has to be everything the job actually reads, not the obvious file:

- `lineage` fingerprints its tracking tables and `tracking_manifest.json` **and** every file in
  the channel's segmentation-mask directory (including the `identity_confidence.json` sidecar
  segmentation writes there), the channel's raw TIFFs, and, when fluorescence is measured as expression,
  each reporter channel's TIFFs. Re-exporting a TIFF or re-segmenting a position therefore
  rebuilds the lineage for it, without your having to re-run `tracking` first. A lineage record written
  by an older FriendChip version is compared against the narrower list it was actually written over — a
  fingerprint taken over a different input list is not evidence of staleness — so it still
  resumes, and `plan` says so under `caveats`. Re-run that stage with `--force` once to upgrade
  the record and get the full check.
- `data_quality`, `growth_radius_analysis` and `growth_movies` fingerprint `lineage_manifest.json`
  alongside `tracking_strack.h5`. That sidecar carries the absolute-frame mapping for outputs whose
  h5 has no `frames` dataset, so changing it changes which mask plane a row belongs to.
- `growth_movies` counts positions x splits, and fingerprints per movie its own split's files and
  what it shows: the channel and the colour in each slot, the smoothing and the brightness scale.
  Narrowing `growth_movies.channels` to one channel changes the movie without changing its
  filename, so it must re-render. A split is a skip only when its unfiltered movie is current too.
  See [[Analysis Stage Commands]] → *`growth_movies`*.
- `segmentation`'s preview asks the two questions `run()` asks before its resume check: a channel
  the sample sheet declares holds no strain at that position is a **skip** (the run never invokes
  Omnipose for it), and an mCherry directory written before the derived mode is counted against the
  manifest the run will carry over when it renames the directory to `<channel>_omnipose`. The
  preview inspects; it never performs the rename. That manifest is always a redo: the
  directory was boundary-cleaned as a tracked channel, and the evidence is kept uncleaned. A **derived** GFP channel is a skip or a redo by
  the decision the run makes against its `_derived_job.json` (and a redo whenever its Phase or
  mCherry is re-segmented first).
- `growth_time_analysis` counts splits. A split is a skip only when the record of every scope in it
  still matches; a split none of whose positions has tracking output is `unknown`. See
  [[Analysis Growth Over Time]] → *Which splits a re-run redoes*.
- `single_cell_analysis` and `interaction_model` count splits too, whole chamber only. A split none
  of whose positions has a fitted lineage table is `unknown`. Where the run itself would stop (a
  lineage table without its cell properties or a reporter's columns), the note is that refusal. A
  split `interaction_model` found nothing to fit in counts as a redo: it has no record, and is read
  again every time. See [[Analysis Single-Cell Physiology]] and [[Analysis Interaction Model]] →
  *Which splits a re-run redoes*.
- `growth_significance` counts splits once per analysis scope, since each scope's splits have their
  own records: two splits in seven scopes are fourteen jobs. Where the run itself would stop (no
  `growth_data.csv`, a position with no level), the note is that refusal. See
  [[Analysis Growth Significance]] → *Which splits a re-run redoes*.
- `growth_radius_analysis`'s preview enumerates the splits and positions the run enumerates —
  `growth_radius_analysis.selected_splits` and `positions.selected` — not every split in the
  tree, which would count splits a selected-split run never touches, and splits present only on
  unselected positions.
- `growth_radius_analysis` fingerprints the ladder it actually sweeps — the configured grid
  *plus* every `distances_microns` radius, which is measured exactly rather than snapped. Adding
  a distance re-measures instead of labelling a bundle over the nearest cached radius.
- `growth_radius_movies` fingerprints per movie its own split's files (growth tables, label stacks
  and `proximity_strack.csv`) and what it shows: the burned-in caption, the cut, the colours and the
  **shared brightness population**, every condition of that split with its radius and cut. One ramp
  spans the condition movies of one position and split, so adding a `distances_microns` entry
  changes the colours of movies whose own inputs never moved; they re-render together rather than
  one of them sitting on a private scale. See [[Analysis Radius Correlation]] → *Which movies a
  re-run renders again*.
- A movie of either stage recorded by an older FriendChip version, whose record covered every split
  of the position, re-renders once, and `plan` gives that as its reason.
- `growth_radius_movies` previews the mode the run will actually be in, from the same door the run
  reads (`growth_movies` answers `--test` the same way). `--test` renders into `Verifications/` and `--force` redoes everything, so both report
  *"recompute by construction"* rather than a skip count that a `--test` run would never
  honour. And with `growth_radius_movies.skip_movies` set the run renders no movie at all, which
  is a note, not a pile of redos.

`verify` asks the same freshness question with the same arguments, so a stage cannot report `ok`
over outputs its own resume path already calls stale.

Counting is **not free**: it stats the stage's input tree (for `tracking`, every mask frame; for
`lineage`, its masks and raw TIFFs too), which
over SMB is the slow part of that stage's own start-up. `plan` is a deliberate question, so paying it
once there is the right trade — but this is why the numbers are produced on request, not in `status`.

Available for **every stage that resumes** — all fourteen: `bio2tiff`, `tracking`, `segmentation`,
`lineage`, `optical_flow`, `growth_analysis`, `growth_time_analysis`, `data_quality`, `growth_radius_analysis`,
`growth_significance`, `single_cell_analysis`, `interaction_model`, `growth_movies` and `growth_radius_movies`. `bio2tiff` counts per position × channel: *skip* when every frame of the
range is already exported under the same digitizer bits, contrast setting and source file, *redo*
when any frame is missing or the record says another transform wrote them. The set is closed by a test, so a stage that gains resume support without
gaining a count fails the suite rather than quietly reporting a bare yes/no where its siblings
report a number.

#### Cost

Counting is the slow half — it asks each stage's own resume decision about every job it would
dispatch, which walks that stage's input tree.

A stage whose preview needs a **data** read rather than a directory walk declares itself
expensive and is skipped by default — reporting *why*, never a silent zero. That is
`bio2tiff`: its scenes, channels and frame counts are in each raw file's header, which over a
network share is a read of the acquisition rather than a listing (**78 s** measured on one
experiment of 20 positions × 3 channels). A gated stage reports:

```json
"resume": { "supported": true, "counted": false,
            "count_note": "not counted — counting this stage opens each raw file's header over the share (78 s on a 20-position experiment). Pass --count-all." }
```

`growth_analysis` is gated the same way, but only on an experiment with no
`Tiff/_frame_times.json` and raw files beside it: its window-fit key holds each position's
acquisition times, and without the record they come from opening every raw file. With the record
on disk (every export writes it, and a `growth_analysis` run backfills it) it counts by default.
Gated, it reports:

```json
"resume": { "supported": true, "counted": false,
            "count_note": "not counted — the frame-times record (_frame_times.json) is absent, so counting this stage reads every frame's acquisition time from the raw .lif/.nd2 files. Pass --count-all." }
```

```bash
# the plan, no counts at all — fastest
friendchip plan --config <exp>/friendchip_config.json --no-count

# include any gated stage too
friendchip plan --config <exp>/friendchip_config.json --count-all
```

---

### `verify`

```bash
pixi run -e bioio friendchip verify tracking --config <exp>/friendchip_config.json
pixi run -e tracking friendchip verify lineage --config <exp>/friendchip_config.json --test
```

Re-checks a stage's **output files on disk** and rewrites the stage's report with what it found —
*without re-running the stage*. Every stage's verifier checks exactly the scope its `run()` would
have produced (the same positions/splits/frame range, including any test-mode reduction).

The report is rewritten in both directions: a passing check labels the stage `verified`, and a
failing one labels it `failed` (exit 1), replacing an earlier `verified` that `friendchip status`
and `friendchip batch` read. A failure names what it found: `Verification failed — N expected
output file(s) missing or empty`, and, when the outputs are there but their record disagrees with
disk or with the current settings, `N output set(s) stale, first: <reason> — re-run the stage`.
A stage's verifier can also report a problem in words (a configured distance that produced no
bundle, a scope with nothing to check, an unset source directory); the message then ends with
`error: <what the verifier said>`. A position the stage refuses for its crop/stab geometry is
named, in that error or as `N job(s) refused, first: <why>`; re-running does not cure it, fixing
what it names does.

A setting the stage would refuse (a true/false key holding the string `"false"`, an exclusion with
no reason, two splits that would share a folder) stops the check before it judges any output, so it
says nothing about the run. The command exits 1 with `Verification not done — the config is
refused: <why>`, keeps that line in `Logs/<time>_verify_<stage>.log`, and leaves the stage's report
as it was: a run that succeeded stays a success. Correct the setting and verify again.

A stage that had nothing to do (a declared monoculture for a two-channel analysis, no channel to
denoise) passes with `Verification passed — nothing to verify (<reason>)`.
With `--test` no report is written at all.

| Argument / Flag | Type | What it does |
|---|---|---|
| `stage` (positional) | choice | Which stage to verify. Required. A stage alias (`segment`, `track`) verifies its full stage. |
| `--config <path>` | path | Config for the experiment. |
| `--test` | flag | Verify what a `--test` run of the stage writes instead of the full run, over the same reduced scope (each stage's own, see [[CLI Common Flags]] → *What `--test` reads*). `bio2tiff` has no test scope, so it verifies its full export. Writes no report. |

**When to use:**
- After an accidental restart reset a checkpoint but the outputs are actually all present — `verify`
  writes a passing report so you don't needlessly re-run.
- To confirm a stage genuinely produced every expected file (a good gate before moving downstream).

A verify never changes who made the outputs or when: the report it writes holds its own verdict
and time, and keeps from the stage's last whole-stage run when that run ran and which machine,
checkout and commit ran it, whether the run succeeded, failed or never finished (the reset
checkpoint above). After a successful run it also keeps when the outputs changed and the run's
declared-exclusion and coupled-gate record, so `friendchip status` answers as it did before the
verify. After a failed run it keeps when the outputs changed but not that record; after an
unfinished one neither, and the outputs are dated at the verify. After a run over `--positions`
only, or with no readable report, there is no one record to keep, and the verification is
written as a new record dated now. It names the machine, checkout and commit that every
`--positions` run's report agrees on, and none at all when they differ or none is on record:
never the verifying machine. See
[[Command status]] → *A stage can be `ok` and still describe a world that has been replaced*.
A failed verify of a successful run keeps that record too; the verify after it reads a failed
run, and keeps the times and the machine but not the declaration record.

> `verify` runs from the `bioio` environment for every stage, or from the stage's own environment
> (`lineage` → `tracking`, as in the second example): the verifier imports the stage's runner
> module, every runner imports in `bioio`, and a verifier only reads files, so it loads no GPU
> library and gives the same answer from either.

#### What a verifier is allowed to conclude

These limits are worth knowing, because each is a place a verifier could pass for the wrong reason:

- **A declared-but-absent acquisition is a loss, not a skip.** `tracking` treats a position/channel
  that was never acquired as "does not apply" — but if the sample sheet declares that position
  two-strain, its missing fluorescence channel is a **dropped acquisition**, and the run refuses on
  it. `verify tracking` and `plan --stage tracking` report the same loss rather than checking only
  the surviving channel.
- **A verifier reads the source the run reads, and says when there is none.**
  `verify segmentation` resolves its source through the same doors `run()` uses, so on the
  legacy `Tiff_crop_stab/` tree (and with `use_denoised`) it enumerates the frames the run
  actually segmented. Looking only in `Tiff/` would, on that tree, skip every position and report
  `ok` with `expected_files: 0` — an empty `Segmentation_masks/` verifying a run whose masks had
  all been deleted. A requested position with no source directory is named in
  `positions_without_data`, and an empty expected scope is a failure with a reason.
  It also checks the recorded stage parameters and source fingerprint, so an experiment whose
  `segmentation.omnipose` knobs moved after segmenting reports `stale_jobs` instead of `ok`.
- **Four analyses must show a record of the settings they ran with**:
  `interaction_model`, `single_cell_analysis`, `lineage_selection` and the radius sweep's per-level
  views. Each writes a record beside its outputs (`_job.json`; `_level_views_job.json` in each
  sweep split) holding every setting the analysis read. `verify` calls the outputs stale when the
  record is missing, has no fingerprint, or names other settings. Output from an older FriendChip
  version has no such record, so **these four read stale until they are re-run once**, rather than
  accepting old outputs unchecked. `friendchip status` reads the stored stage reports, so it
  does not show this until the next run or `verify`. The radius sweep also re-measures (instead of
  reusing its CSVs) when its per-level views were drawn under another
  `growth_analysis.min_cells_per_frame`, because two of them are drawn only when it measures.
- **Derived masks are checked against their own record.** The derivation writes
  `_derived_job.json` beside the derived GFP/mCherry masks — the frames it wrote, the derivation
  parameters, the masks it read, and how many frames in scope it could not derive. `verify
  segmentation` checks that exact frame set, file size, and any mask the current record does not
  claim (an earlier, wider derivation's leftovers). A presence check ("does any mask exist under
  the channel") would be satisfied by one stale or zero-byte file. A channel derived by an
  **older** FriendChip version has no record, and falls back to that presence test.
- **`verify bio2tiff` reads the export's own record.** The export writes
  `Tiff/_bio2tiff_export.json` beside the TIFFs, naming the channels and frames it was for; the
  verifier expands that (filtered to `positions.selected`) instead of asking whether each position
  directory holds *any* `.tif`. That is what lets it see a missing channel or a gap in the middle
  of a frame range. A tree exported by an **older** FriendChip version has none, and the verifier falls
  back to the older directory scan — the result's `expected_from` field says which question it
  answered. Re-export to get the stronger check. A position the export refused for a blank
  fluorescence frame (`refused_positions` in the record) fails verification with the
  export's own reason, not as a bare missing directory, until it exports cleanly. A fluorescence
  frame the microscope did not acquire (a loop it skipped; `not_acquired` on the channel's entry)
  is not expected. A re-export at a different frame range replaces
  that range's entry (the old range's TIFFs are deleted, so they are no longer expected). Each entry
  also records the transform (`acquisition.digitizer_bits`, `contrast_adjustment`) and the source
  file (name and size) it was written with: a re-export **reuses a frame only while both still
  match**, and re-exports the channel in full otherwise — no `--force` needed. A re-export that is
  interrupted leaves its entries marked invalidated, so they are re-exported whatever the settings
  are next time. A record from an older version carries no fingerprint: its frames are reused
  once and stamped, so after changing either setting on such a tree run
  that first re-export with `--force`. Beside it, `Tiff/_frame_times.json` records when
  each frame was acquired (written on every export, a fully resumed one included); growth fits
  read it, verification does not.

The same records carry the user's declared exclusions (`growth_analysis.excluded_positions`) when there are any, so a changed declaration reads stale the same way; a record from an older version, without the key, still matches an experiment that declares nothing ([[Analysis Growth Analysis]] → *A position you exclude*).

#### Checkpoint labels

Each stage writes `<exp>/.friendchip/reports/<stage>.json` (an experiment from an older version may still have them under `.friendchip/checkpoints/`, which is read too); the webapp's **Pipeline Status**
shows the label as a coloured dot.

| Label | Dot | Meaning |
|---|---|---|
| `started` | amber | The stage began and hasn't written a result yet (or was interrupted). |
| `verified` | green | The stage succeeded **and** its verifier found every expected output. |
| `partial` | amber | The stage exited 0, but its own verifier reported missing/empty outputs — e.g. a position was skipped rather than attempted. **The stage's numbers are incomplete: check `verification.missing` in the checkpoint JSON before using the results.** |
| `failed` | red | The stage returned a non-zero exit code, or a `verify` found outputs missing or stale. |

`partial` deliberately does **not** change the exit code, so `reanalyse` still runs to completion
rather than aborting on one skipped position — which is exactly why the label matters.

---

### `migrate`

```bash
pixi run -e bioio friendchip migrate --config <exp>/friendchip_config.json
```

Brings an experiment set up by an older FriendChip up to date. Idempotent — safe to re-run, and a
no-op when nothing is stale.

| Flag | Type | What it does |
|---|---|---|
| `--config <path>` | path | Config to migrate (defaults to `friendchip_config.json` in the directory `friendchip` runs in; under `pixi run` that is the FriendChip checkout, see [[CLI Common Flags]]). |

It does two things:

1. **Brings the config file up to date**, and prints up to three lists:
   - **Added** — keys introduced since. `load_config()` does no default merging, so an older config
     simply lacks newer keys and runners fall back to their own inline defaults. Defaults are
     merged *underneath* your config, so an added key never overrides a value you set.
   - **Dropped** — superseded keys (renamed, converted or removed) are **deleted** from the file.
     A renamed or converted key's value is first moved to its new key when that is absent
     (below).
   - **Spelled out** — legacy values are **rewritten** to the value the installed version
     already reads them as: a blank `analysis.factors.group_by` or `dose` (`""` → `"auto"`), a
     retired word (`compute.backend: "ray"` → `"native"`, the old `movies.colour_preset` and
     `movies.tiff_source` spellings), the old uncalibrated interface threshold (`0.1` →
     per-distance cuts), the peak-correlation floor's old `0` (→ the current default floor), and
     a per-channel pixel-size map (below). Each line shows the old and the new value. A run of
     the installed version does the same before and after; the file now says what it does. Two
     of these, the interface threshold and the peak-correlation floor, are not what an older
     version did with the old value: outputs that version wrote used the old meaning.

   When it adds, drops or rewrites anything, it keeps the previous file as
   `friendchip_config.json.old`, the way back to your file as it was. When nothing is added,
   dropped or rewritten but the file's keys are in an older order, it re-saves the file in the
   current order and keeps no `.old` copy, since no value changed.

   A key that was **renamed** carries its value to the new name, and only when you have not set the
   new name yourself. That conversion runs *before* the defaults are filled in: filling first would
   make every successor key present, and "carry it over only if the new key is absent" would then
   never fire — `interaction_model.lambda_min_microns: 7` would migrate to the default
   `screening_length_min_um: 1` and the 7 would be deleted with the old name. Opening the webapp
   runs the same conversion when it loads the file, for the same reason: it back-fills defaults and
   saves before you can click anything.

   A **per-channel pixel size** (`growth_analysis.pixel_size_um` as a map, schema < 12) becomes one
   µm/px: the map's first value, which is what every run read from it. An older detect wrote the
   file's calibration under the raw channel names beside the default's `DIA`/`FITC`/`TRITC`
   placeholders, and no stage asks for those names, so the file's own number was never used. The
   rewrite keeps the value the data were made with.
   Because the analysis settings changed shape, a study containing the experiment then reads stale
   in `friendchip study status` until it is rebuilt; no per-experiment stage recomputes.
2. **Refreshes `run_pipeline.sh`.** If FriendChip wrote it and you haven't edited it, it is
   regenerated in place. If you *have* edited it (or it predates provenance tracking), it is replaced
   and your version kept as `run_pipeline.sh.old` — so `./run_pipeline.sh` keeps working unchanged.

> **The `.old` copy is a promise, so it binds.** If it cannot be written — an existing `.old` that
> is read-only, or is a directory — `migrate` **refuses** and leaves the original untouched, rather
> than migrating without the backup it advertised. A migration is always
> re-runnable; an overwritten config holding hand-picked crop/stab rectangles is not.

> **After a replace, re-check your edits.** Replacing restores the stock stage list, so anything
> you had uncommented or commented out comes back to the default (the optical-flow stages are live
> lines, each a no-op unless enabled in the config). `diff run_pipeline.sh.old run_pipeline.sh`
> shows exactly what moved.

**When to use:** before re-running an experiment that was processed with an older FriendChip, and any
time `validate` prints a config-health block.

**When you don't need it:** new experiments configured with the current version — the webapp already
writes a current config, and an untouched `run_pipeline.sh` refreshes itself when you open the
experiment.
