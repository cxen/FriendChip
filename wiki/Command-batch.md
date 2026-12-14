# Command: `batch`

Run one stage — or the whole automated pipeline — over a list of experiments, **one at a time**.

```bash
pixi run -e bioio friendchip batch bio2tiff --list campaign.tsv --log campaign_bio2tiff.log
pixi run -e bioio friendchip batch pipeline --list campaign.tsv --log campaign_pipeline.log
pixi run -e bioio friendchip batch movies   --list campaign.tsv --dry-run
```

`campaign.tsv` holds one experiment directory per line, optionally as `<label><TAB><path>`; blank
lines and `#` comments are ignored. Every directory must already hold a `friendchip_config.json`
(see [[Command configure]] — `--template` makes those in bulk). A typo in the list fails **before**
the first hour of work, not after it.

## When to use it

- A **campaign**: the same design on many dates.
- Any time you would otherwise write a `for` loop over `friendchip <stage>` — that loop has to
  reinvent "is it done?" and "is it already running?", and both are easy to get wrong.

## Do this

1. Make sure every experiment has its `friendchip_config.json` ([[Command configure]];
   `--template` makes them in bulk).
2. Write the list: one experiment directory per line, optionally `<label><TAB><path>`.
3. Run it with `--dry-run` first: it reads every config and report and prints what it would run
   (`WOULD`) and what it would skip as already `ok` (`SKIP`). Add `--manifest <pixi.toml>` to see
   the exact commands.
4. Run it for real with `--log <file>`, in its own terminal tab: it runs one experiment at a time
   and can take all night. Add `--skip-movies` to a `pipeline` batch to get every experiment's
   tables first, and `--study-sync <studies-root>` to refresh the studies it touched at the end.
5. If it stops, fix what the `STOP` line names and run the same command again: what already reads
   `ok` is skipped.

## How to judge

Read the summary table the log ends with: one row per experiment and stage.

- **Every row `ok`, `partial`, `skipped` or `waited-then-ok`, exit code 0**: done. A `partial` row
  is done for the batch, but [[Command status]] calls it partial: read its row there.
- **A `failed` row and a `STOP` line**: the batch stopped there (the default). The `FAIL` line
  names the process exit code and the report; fix the cause and re-run the same command.
- **A `NOTE` line**: not a failure, but worth reading: a report reading `ok`/`partial` while the
  process exited non-zero, a part run another machine left unfinished (check it there), or a
  `notify send` that failed (the movies stay queued).
- **`STUDY FAIL` / `STUDY SKIP`**: the study refresh did not run or rebuilt nothing; the line says
  why (see *`--study-sync`* below).

## Next step

Run [[Command status]] on each experiment, then do the data-quality montage review
([[Command montage-review]]) on every newly processed one before reading its results.

## Reference

### What "done" means

The batch never trusts a process exit code alone. After each stage's command returns it reads the
stage report and classifies it as [[Command status]] does: `ok` and `partial` proceed, anything
else is a failure. A report the attempt did not write (the command died before writing one, so the
previous run's record is still there) is a failure whatever it says. How it reads the report beside `status`:

- **The batch reads the row `status` folds** (the whole-run report and the `--positions` runs
  written after it), and skips or accepts it only when it speaks for every position: a later
  `--positions` run that failed or was killed makes the stage run again; a stage that has only ever
  run per position is skipped when it reads `ok` over `positions.selected`, and run again whole
  when no selection is set or it reads `partial`.
- **A part run left unfinished on another machine does not restart a stage whose whole run reads
  `ok`.** `status` calls such a stage `unknown`: the newer `--positions` run or array task never
  wrote a result, and whether it still runs cannot be checked from here. The batch trusts the whole
  run's `ok`, skips the stage and warns with the other machine's name:

  ```
  NOTE  20250107 segmentation — a newer run over part of the stage on node7 never wrote a result; trusting the whole-stage ok (2025-01-07T21:44:00). Check there whether it still runs or was killed
  SKIP  20250107 segmentation — already ok (2025-01-07T21:44:00)
  ```

  If it was killed, its positions may hold incomplete outputs: run the stage again with
  `--rerun-ok`, or that run's positions with `--positions`. An unfinished run of **this** machine
  still makes the stage run again.
- **`partial` counts as done**: the batch proceeds and can exit 0 on it, while `status` exits 1 on
  the same report.

**Not inside a SLURM array task.** With `SLURM_ARRAY_TASK_ID` set, a stage records itself as that
task's shard, not as the whole-run report, so a stage could read as a failure after
succeeding. The batch therefore refuses to start there (exit 1, before the list is read),
`--dry-run` included. Run it from a non-array job or a login shell; in an array task run
`friendchip <stage>` directly.

Only a stage whose report already reads `ok` is **skipped**, so an interrupted batch is resumed by
re-running the same command; a `partial` stage is run again. If a `friendchip` process is already
running against an experiment's config, the batch **waits** for it rather than starting a second
one — the match is literal, so paths with `+` or spaces are safe. When that run exits the batch
reads the report again: `ok` or `partial` counts as done (a `partial` from `--positions` runs alone does not), anything
else runs the stage.

Why this exists: in one measured case an ad-hoc shell loop read the report's *start* record
(`"Stage started."`, `return_code: null`) as completion and launched seven exports at once on a
network share; fixed, it then failed its own liveness check on a `StrainA+StrainB` directory (a
regex `+`) and did it again. Both facts are recorded by FriendChip; the batch is what reads them.

### Flags

| Flag | Default | What it does |
|---|---|---|
| `what` (positional) | — | A stage name (`bio2tiff`, `movies`, `segmentation`, …), a stage alias (`segment`, `track`, which run and report as their full stage) or `pipeline` = the `run_pipeline.sh` order (segmentation → tracking → lineage → the analyses → the movies), each stage in its own pixi environment. |
| `--list <file>` | required | The experiment list. |
| `--log <file>` | none | Append every batch line (see *The batch log* below) to this file as well as printing it. A stage's console output is not captured: it prints to the batch's own terminal. A pipeline stage also writes its log file to the experiment's `Logs/` (`<UTC time>_<stage>.log`); `movies` writes none. |
| `--retries N` | 1 | Re-run a stage that did not end `ok`/`partial` this many times. One retry is right for `bio2tiff`, which is resume-safe: a killed run's two missing frames refill in a minute. |
| `--continue-on-error` | off | Skip the failed experiment's remaining stages and go on to the next experiment. Default is to **stop** — a pipeline running all night past a failure is the case this command was written against. |
| `--dry-run` | off | Print the commands (`WOULD` lines); run nothing. It still reads every config and stage report, so a stage already `ok` is a `SKIP` as in a real run, and it does not wait on a live run. The printed commands carry `--manifest-path` only when `--manifest` is given — a real run adds this checkout's — so pass `--manifest` to see exactly what would run. With `--study-sync` it runs the registry sync without writing (the instrument roots are still listed) and prints every rebuild as `WOULD … (if not current)` without checking which outputs are current: an upper bound on what a real run rebuilds. |
| `--rerun-ok` | off | Re-run stages whose report already says `ok`. |
| `--manifest <pixi.toml>` | this checkout | Which `pixi.toml` the stages, `notify send` and the study rebuilds run through (`pixi run --manifest-path`). Default: the one pixi is running the batch from, else the nearest above the installed package; not looked up on a dry run. |
| `--study-sync <studies-root>` | off | After the last experiment, refresh the [[Command study]] outputs that read what the batch changed — see below. |
| `--study-instruments <glob…>` | the registries' own roots | Instrument roots for that sync. Needed only for a microscope no registry names yet. A repeated flag adds to the list. |
| `--skip-movies` | off | `pipeline` only: leave out `growth_movies` and `growth_radius_movies`, the slowest stages, so every experiment's tables land first. Render them afterwards with `batch growth_movies` and `batch growth_radius_movies` over the same list; skip-on-ok makes that a no-op for any experiment that already has them. |

Exit code 0 when no stage failed — every stage ended `ok`/`partial`, was skipped as already `ok`,
or read `ok`/`partial` after waiting on another run — and, with `--study-sync`, every study rebuild
landed; 1 otherwise. Every run ends with the summary table described below.

### The batch log

Every line starts with a UTC timestamp and goes to the terminal, and to `--log` when given.

| Tag | Meaning |
|---|---|
| `ARMED` | The first line: the stage plan and the number of experiments (`[DRY RUN]` on a dry run). |
| `SKIP` | The stage's report already reads `ok`. |
| `WOULD` | Dry run: the command that would run. Also for `notify send` and, with `--study-sync`, each study rebuild. |
| `WAIT`, `ENDED` | Another `friendchip` run holds the config; `ENDED` gives the report once it has exited. |
| `START`, `RETRY` | An attempt begins, with its full command. |
| `DONE`, `PART` | The attempt wrote a report reading `ok` / `partial`. |
| `FAIL` | The attempt ended without a report of its own reading `ok`/`partial`; the process exit code and the report are named. |
| `NOTE` | Worth reading, not a failure: a report reading `ok`/`partial` while the process exited non-zero, a whole run's `ok` trusted beside a newer part run another machine left unfinished (named), or a `notify send` that failed. |
| `STOP` | The batch stops after a failed stage (the default), or an experiment's config cannot be read (with `--continue-on-error` that experiment is left out and the batch goes on). |
| `NEXT` | `--continue-on-error`: going on to the next experiment after a failed stage. |
| `SEND` | A `notify send` pass for queued movies (see below). |
| `FINISHED` | Every experiment has been tried (`with failures` when any stage failed). Not written after a `STOP` for a failed stage, and not the last line: the study refresh and the summary follow it. |
| `SYNC` | `--study-sync`: the registry sync's counts and instrument roots, then an indented `member VANISHED` / `member now EXCLUDED` line per changed member. |
| `STUDY` | `--study-sync`: a study's decision (`current — nothing to rebuild`, `skipped — …`, `no member analysed yet`); `STUDY FAIL` when the sync could not run, `STUDY SKIP` when no study is rebuilt because a source could not be listed. |

A study rebuild reuses `START`, `DONE` and `FAIL`, with the study's name where an experiment's
label would be.

The log closes, on every path including a `STOP`, with a summary table: one row per experiment and
stage (and, with `--study-sync`, per study output rebuilt or found current, and per failed sync), giving the label, the stage, the result (`ok`,
`partial`, `skipped`, `waited-then-ok`, `failed`, `stopped`, `dry-run`), the minutes it took and
`×N` when it needed more than one attempt.

### `--study-sync`: refresh the studies the batch touched

```bash
pixi run -e bioio friendchip batch pipeline --list campaign.tsv --study-sync ~/share/Studies
```

The thing that changes the data refreshes what reads it — without it a stale study is found only
when someone runs `study status`. After the last experiment (and after a `STOP`, for the ones that
finished) the batch:

1. runs `study sync --apply` under the root, its instrument roots read from the registries already
   there (`SYNC` line, plus any `VANISHED` / `now EXCLUDED` member);
2. for every study holding an experiment whose planned stages **all** ended `ok`/`partial` — run
   or skipped — rebuilds `aggregate --study` and `growth-database --study`, **but only an output
   `study status` does not call current**. A re-run of a finished batch therefore rebuilds nothing,
   and an experiment that failed part-way refreshes nothing on its account.

The root's own registry (the *corpus study*: the study at the studies root itself) and any study whose members bind different grouping
factors get the database only, and the log says why. A rebuild counts only when the study
manifest's entry was rewritten by it. When an instrument root cannot be listed, **no** study is
rebuilt: membership comes from the include globs, so an output built then would silently lose every
member on that root.

### Movies queued for Telegram

After an experiment's stages all end `ok`/`partial`, if its notification outbox holds movies (a
`movies` run queues them; see [[Command notify]] → *`notify send`*), the batch runs one
`friendchip notify send` pass for it before starting the next experiment (`SEND` line). A send that
fails is a `NOTE`, never a batch failure: the movies stay queued for the next pass. A
`notify send --watch` tab holding the same config is not counted as a run, so the batch does not
wait on it.

### Sequential by design

Experiments never overlap. `bio2tiff` is bound by a network share's per-file latency and the GPU stages
by host RAM, so a second experiment in flight makes both slower, not faster — and two runs sized to
the same box have OOM-killed it. Within one experiment the stage still parallelises across
positions as it always does.
