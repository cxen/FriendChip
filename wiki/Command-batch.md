# Command: `batch`

Runs one stage, or the whole automated pipeline, over a list of experiments, **one at a time**.

```bash
pixi run -e bioio friendchip batch bio2tiff --list campaign.tsv --log campaign_bio2tiff.log
pixi run -e bioio friendchip batch pipeline --list campaign.tsv --log campaign_pipeline.log
pixi run -e bioio friendchip batch movies   --list campaign.tsv --dry-run
```

## When to use it

- You have a campaign: the same design on many dates.
- You would otherwise write a `for` loop over `friendchip <stage>`. The batch also checks whether a stage is
  already done, and whether one is already running.

## Do this

1. Give every experiment its `friendchip_config.json` ([[Command configure]]; `--template` makes many at once).
2. Write the list, `campaign.tsv`: one experiment directory per line, or `<label><TAB><path>`. Blank lines and
   `#` comments are ignored. A wrong path stops the batch before any work starts.
3. Run it with `--dry-run`. It prints what it would run (`WOULD`) and what is already `ok` (`SKIP`). Add
   `--manifest <pixi.toml>` to see the exact commands.
4. Run it with `--log <file>`, in its own terminal tab. It can take all night.
   - `--skip-movies` finishes every experiment's tables first (`pipeline` only).
   - `--study-sync <studies-root>` refreshes the studies that hold these experiments, at the end.
5. If it stops, fix what the `STOP` line names and run the same command again. A stage that already reads `ok`
   is skipped.

## How to judge

Read the summary table at the end of the log. It has one row per experiment and stage.

| What you see | What it means | What to do |
|---|---|---|
| Every row is `ok`, `partial`, `skipped` or `waited-then-ok`, exit code 0 | Done. | Check any `partial` row with [[Command status]], which says what is missing. |
| A `failed` row and a `STOP` line | The batch stopped there. | Read the `FAIL` line: it names the exit code and the report. Fix the cause and run the same command again. |
| A `NOTE` line | Not a failure, but read it. A stage reads `ok` while its process ended with an error, or another machine left a part run unfinished. | Check what the line names. |
| `STUDY FAIL` or `STUDY SKIP` | The studies were not refreshed. The line says why. | See *`--study-sync`* below. |

## Next step

Run [[Command status]] on each experiment. Then do the montage review ([[Command montage-review]]) of every newly
processed one before you read its results.

## Reference

### Flags

| Flag | Default | What it does |
|---|---|---|
| `what` (positional) | — | A stage name (`bio2tiff`, `movies`, `segmentation`, …), a stage alias (`segment`, `track`), or `pipeline` (below). |
| `--list <file>` | required | The experiment list. |
| `--log <file>` | none | Append every batch line to this file as well as printing it (*The batch log* below). |
| `--retries N` | 1 | Run a stage again, up to this many times, when it did not end `ok` or `partial`. |
| `--continue-on-error` | off | After a failure, skip the rest of that experiment and go on to the next. By default the batch stops. |
| `--dry-run` | off | Print the commands and run nothing (below). |
| `--rerun-ok` | off | Also run the stages that already read `ok`. |
| `--manifest <pixi.toml>` | this checkout | The `pixi.toml` that the stages and the study rebuilds run through. By default, the one pixi runs the batch from, or else the nearest one above the installed package. |
| `--study-sync <studies-root>` | off | After the last experiment, refresh the studies it changed ([[Command study]]). |
| `--study-instruments <glob…>` | the registries' own roots | Instrument roots for that refresh. You need it only for a microscope that no registry names yet. Repeat the flag to add more. |
| `--skip-movies` | off | `pipeline` only: leave out `growth_movies` and `growth_radius_movies`, the slowest stages. Render them later with `batch growth_movies` and `batch growth_radius_movies` over the same list. |

**`pipeline`** runs the order of `run_pipeline.sh`, each stage in its own Pixi environment: `segmentation`,
`tracking`, `lineage`, the 13 stages of [[Command reanalyse]], then `accessory_masks`, `optical_flow` and
`growth_of`. It does not include `bio2tiff` or `denoising`.

**`--dry-run`** still reads every config and report, and does not wait for a live run.

- Its commands show `--manifest-path` only when you give `--manifest`. A real run always adds it.
- With `--study-sync` it lists the instrument roots but writes nothing. It prints every rebuild as
  `WOULD … (if not current)`, so a real run may rebuild fewer.

### Exit code

0 when every stage ended `ok` or `partial`, was already `ok`, or read `ok` or `partial` after a wait, and every
study rebuild succeeded. 1 otherwise.

### What counts as done

After each stage, the batch reads the stage report as [[Command status]] does. The process exit code alone is
never enough.

- `ok` and `partial` are done. Anything else is a failure. `status` itself exits with 1 on a `partial` report.
- A report that this attempt did not write is a failure, whatever it says.
- On the next run of the same command, only `ok` is skipped. A `partial` stage runs again.

**Runs narrowed with `--positions`** count only when the report speaks for every position:

| The stage's reports | What the batch does |
|---|---|
| The whole run reads `ok`, and a later `--positions` run failed or was killed on this machine | runs the stage again |
| Only `--positions` runs, together `ok` over every position in `positions.selected` | skips the stage |
| Only `--positions` runs, and they read `partial` or no positions are selected | runs the whole stage |
| The whole run reads `ok`, and a newer part run on **another** machine never wrote a result | trusts the `ok`, skips the stage and warns (below) |

```
NOTE  20250107 segmentation: a newer run over part of the stage on node7 wrote no result. The whole-stage ok (2025-01-07T21:44:00) is used. Check there whether it still runs or was killed
SKIP  20250107 segmentation — already ok (2025-01-07T21:44:00)
```

If that other run was killed, its positions may hold incomplete outputs. Run the stage again with `--rerun-ok`, or
run those positions with `--positions`.

### When another run is live

If a `friendchip` process already works on an experiment's config, the batch **waits** until it exits, then reads
the report. `ok` or `partial` counts as done, except a `partial` that comes from `--positions` runs alone.
Anything else runs the stage. The batch sees only runs on this machine, and only on Linux.

The batch refuses to start inside a SLURM array task (`SLURM_ARRAY_TASK_ID` is set), with `--dry-run` too. It
exits with code 1. Run it from a login shell or a job that is not an array. Inside an array task, run
`friendchip <stage>` directly.

### Sequential by design

Experiments never overlap, because two runs sized to the same computer can exhaust its memory. Within one
experiment, a stage still works on many positions at once.

### The batch log

Every line starts with a UTC time. It goes to the terminal, and to `--log` when given. A stage's own output goes
to the terminal only. A pipeline stage also writes `Logs/<UTC time>_<stage>.log` in the experiment. `movies`
writes no log file.

| Tag | Meaning |
|---|---|
| `ARMED` | The first line: the stages and the number of experiments, with `[DRY RUN]` on a dry run. |
| `SKIP` | The stage's report already reads `ok`. |
| `WOULD` | Dry run: the command, or the study rebuild, that would run. |
| `WAIT`, `ENDED` | Another `friendchip` run holds the config. `ENDED` gives its report once it has exited. |
| `START`, `RETRY` | An attempt begins, with its full command. |
| `DONE`, `PART` | The attempt's report reads `ok` or `partial`. |
| `FAIL` | The attempt wrote no report that reads `ok` or `partial`. The line names the exit code and the report. |
| `NOTE` | Worth reading, but not a failure (*How to judge* above). |
| `STOP` | The batch stops after a failed stage, or an experiment's config cannot be read. With `--continue-on-error` that experiment is left out and the batch goes on. |
| `NEXT` | With `--continue-on-error`: on to the next experiment after a failure. |
| `FINISHED` | Every experiment has been tried, `with failures` when a stage failed. The study refresh and the summary follow. It is missing after a `STOP` for a failed stage. |
| `SYNC` | `--study-sync`: the counts and instrument roots, then one `member VANISHED` or `member now EXCLUDED` line per changed member. |
| `STUDY` | `--study-sync`: what it decided for a study: `current — nothing to rebuild`, `skipped — …` or `no member analysed yet`. |
| `STUDY FAIL`, `STUDY SKIP` | The study sync could not run, or no study is rebuilt because an instrument root could not be listed. |

A study rebuild also uses `START`, `DONE` and `FAIL`, with the study's name as the label.

The log always ends with the summary table, after a `STOP` too. It has a row per experiment and stage, per study
output rebuilt or found current, and per failed sync. The columns are the label, the stage, the result, the
minutes, and `×N` when it took more than one attempt. The result is `ok`, `partial`, `skipped`,
`waited-then-ok`, `failed`, `stopped` or `dry-run`.

### `--study-sync`: refresh the studies the batch changed

```bash
pixi run -e bioio friendchip batch pipeline --list campaign.tsv --study-sync ~/share/Studies
```

After the last experiment, or after a `STOP`, the batch does two things:

1. It runs `study sync --apply` under the root, with the instrument roots from the registries already there.
2. It finds every study that holds an experiment whose planned stages **all** ended `ok` or `partial`, or were
   skipped. For each, it rebuilds `aggregate --study` and `growth-database --study`, but only an output that
   `study status` does not call current.

- An experiment that failed part-way causes no rebuild.
- While a member is re-tracked but not re-analysed, the study's outputs are never current. Each batch that
  touches the study rebuilds them ([[Command aggregate]]).
- Two kinds of study get the database only, and the log says why: the study at the studies root itself, and one
  whose members are grouped by different factors.
- A rebuild counts only when it rewrote the study's manifest entry.
- When an instrument root cannot be listed, **no** study is rebuilt. Otherwise the outputs would silently lose
  every member on that root.
