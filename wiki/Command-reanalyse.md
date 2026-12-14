# Command: `reanalyse`

> Task-first guide: [[Guide Process a New Experiment]].

Re-run **every per-experiment analysis stage downstream of lineage**, in dependency order, with one
command. This is the fast path after you've changed an analysis parameter, fixed metadata, or pulled
an updated FriendChip — you don't have to remember and re-issue a dozen separate commands.

```bash
pixi run -e bioio friendchip reanalyse --config <exp>/friendchip_config.json
pixi run -e bioio friendchip reanalyse --config <exp>/friendchip_config.json --keep-going
```

Runs in the **`bioio`** environment.

## When to use it


- After fixing or completing `Metadata.txt` / dose labels.
- After changing any analysis parameter in the config (radius, thresholds, metric).
- After updating FriendChip to a version with analysis fixes — regenerate everything cleanly.
- As a single "produce all the analysis outputs" command on a freshly-tracked experiment.

It runs only the per-experiment analyses **downstream of lineage**: changed segmentation or
tracking needs those stages first, and the cross-experiment commands are separate (see *What it
does not run* below).

## Do this

1. Run it with `--config <exp>/friendchip_config.json` in the `bioio` environment (the command
   above). Add `--keep-going` (`-k`) to get every output a run can give even if one stage fails,
   and `--skip-movies` to refresh the tables and figures without rendering movies (much faster).
2. If it stops with `Refusing to run: …grouping axis is unresolved` or `…dose is unresolved`,
   bind `analysis.factors.group_by` / `analysis.factors.dose` in the config (or Pipeline
   Settings), or set them to `"none"`, and run it again (see *Before the first stage* below).
3. Read the end of its output (below), then run [[Command status]].

## How to judge

- **`All growth analysis stages completed.`** and no post-flight lines: every stage succeeded, and
  nothing reads an upstream that changed since. Exit code 0.
- **Post-flight lines** (a stage that never finished, finished only partly, failed, or
  `<stage> last ran before <upstream>, which it reads — stale`): the outputs are not all of one
  generation. Run [[Command status]] for the full picture before trusting them, and re-run what it
  names. The post-flight never changes the exit code.
- **`Failed stages: …`** (with `-k`, exit code 1): read each named stage's error, fix it, and re-run
  just that stage.
- **A non-zero exit with one stage's error and no post-flight**: it stopped at that stage (no
  `-k`); later stages did not run.

> Use `-k` when you want the maximal set of outputs from a run that might have one flaky stage — then
> read the end-of-run failure summary and re-run just the failed stage individually.

## Next step

Check the run with [[Command status]], then on a newly processed experiment look at the
data-quality montage ([[Command montage-review]]) before reading results
([[Guide Process a New Experiment]]).

## Reference

### Before the first stage


`reanalyse` checks that it can tell what this experiment's grouped analyses compare, and which
factor is the dose. When `analysis.factors.group_by` cannot be resolved (`"auto"` finds more than
one varying treatment factor to choose from, or the value names a factor the experiment's sheet
does not carry), it prints `Refusing to run: this experiment's grouping axis is unresolved`, names
the factors it found, and exits with **1** before any stage runs. Running on would pool every level
into one group and still report success. Bind the axis in the config (or in the webapp's Pipeline
Settings), or set it to `"none"` to pool deliberately.

`analysis.factors.dose` is checked the same way (`"auto"` finds two or more varying numeric
sample-sheet columns with a unit, or the value names a factor the sheet does not carry). Then the message reads
`this experiment's dose is unresolved`: nothing would pool, but every dose-response view would be
skipped. Name the drug column in `dose`, or set it to `"none"`, which turns dose-response off and
leaves the grouping as it is. When both roles are unresolved, the message names both. See
[Experiment Factors → The chain refuses rather than
pooling](Experiment-Factors#the-chain-refuses-rather-than-pooling).

### What it runs, in order


1. `proximity` — each cell-frame's partner and own-strain fraction at the
   `distances_microns` distances, from masks and tracks alone (so it needs no growth rate).
2. `growth_analysis`
3. `data_quality` — the QC verdict on the basic columns, so you see whether the data is
   trustworthy before the stats that rest on it. It runs **after** `growth_analysis`, not first,
   because its growth-rate recompute, its L3 tracking QC and its visual montage read
   `track_output_strack_updated.csv`, which
   `growth_analysis` writes — run first, the verdict would describe the PREVIOUS generation of that
   table, or on a first pass fall back to the raw STRACK table, which over-reports faults (every
   division flagged bad-mass). Measured on one experiment, a verdict drawn first disagreed with a
   re-run over the same tables in all 20 positions. It still precedes the ten statistics below.
4. `growth_time_analysis`
5. `growth_radius_analysis`
6. `growth_depth_analysis`
7. `growth_significance`
8. `single_cell_analysis`
9. `interaction_model` *(single-channel-safe — skips with rc=0 when no position holds two co-cultured channels; fails when no split fits and a co-cultured split had too little data)*
10. `lineage_selection` *(per-channel-safe)*
11. `growth_movies`
12. `growth_radius_movies`
13. `growth_model` — the Greulich IC50/MIC fit, run last. It honours the config's
    `growth_significance.metric` and `expt_config` so it stays coherent with the significance
    stage (it has no metric key of its own, and its MIC threshold is the fixed default 0.01;
    `growth-model --mic-threshold` is the only way to change it), and **skips at rc=0 with a stated reason** when the bound axis has no numeric dose
    (a categorical axis has no IC50).

    It is a registry stage, so it is in this list the same way every other stage is — through
    `GROWTH_ANALYSIS_STAGE_ORDER` — and therefore in every generated script: `run_pipeline.sh`,
    `friendchip batch pipeline` and the SLURM `final` case. The cross-experiment
    `friendchip growth-model` CLI is a separate entry point — see [[Command growth-model]].

### Flags


| Flag | Type | What it does |
|---|---|---|
| `--config <path>` | path | Config for the experiment. |
| `--test` | flag | Reduced run of every stage (one position in most stages, each stage's own reduction, `Verifications/` output), each reading the real tree; `growth_model` fits the full run's growth table, not the one this run's own growth step wrote. See [CLI Common Flags → What `--test` reads](CLI-Common-Flags#what---test-reads). |
| `--force` | flag | Recompute from scratch, ignoring any output a stage would otherwise reuse: every resumable stage re-runs each job whatever its resume record says, and logs it as forced. Use after changing how those files are produced. See [CLI Common Flags → `--force`](CLI-Common-Flags#--force). |
| `--skip-movies` | flag | Skip MP4 rendering in `growth_movies` and `growth_radius_movies`. Both render movies only, so both have nothing to do; every figure is still drawn by the stage that computes it (the summary figures by `growth_analysis`). They dominate reanalyse's wall-clock (on a 20-position experiment the movie stage alone was 37 min of a ~45 min run, since the fan-out is per frame and each position gets two MP4s), so this is the flag for "refresh the tables and figures". Runtime-only: it patches a copy, so the experiment's `growth_movies.skip_movies` stays as it is — nothing to remember to undo. |
| `--progress {auto,on,off}` | choice | Live per-job progress dashboard. Also settable with `FRIENDCHIP_PROGRESS`. `auto` draws only on a real terminal. |
| `--keep-going`, `-k` | flag | Continue running the remaining stages even if one fails (failures are collected and reported at the end). Without it, the run aborts on the first failure. |

### Exit status


| Outcome | What it prints | Exit code |
|---|---|---|
| Every stage succeeded | the post-flight (if it finds anything), then `All growth analysis stages completed.` | 0 |
| A stage failed, without `--keep-going` | that stage's error; no later stage runs and **the post-flight is skipped** | the failing stage's own non-zero return code |
| One or more stages failed, with `--keep-going` / `-k` | every stage runs; the post-flight, then `Failed stages: <stage>, <stage>, …` | 1 |
| The grouping axis or the dose is unresolved, or the config is not found or not at `<source_directory>/friendchip_config.json` | the reason; no stage runs | 1 |

A stage that skips because it does not apply (for example `growth_model` on an axis with no
numeric dose) returns 0 and counts as a success.

### The post-flight


After the last stage, `reanalyse` reads this experiment's own stage reports back
(`.friendchip/reports/`, the same ones [[Command status]] reads) and prints any stage that never
finished, finished only partly, or failed — plus any stage that reported success while a stage it
*reads* did not complete. It runs only when the chain reaches its end: a run that aborts on a
failure without `-k` stops before it.

It also prints a line of the form `<stage> last ran before <upstream>, which it reads — stale`.
That stage succeeded when it ran, but the outputs of a stage it reads have changed since, so its own
outputs describe the previous generation of its input. A partial re-run leaves this behind: re-run
one stage, and the stages that read it but were not re-run keep their older results. Like the
rest of the post-flight it only reports: nothing is re-run for you. See [Command status → A stage can be `ok` and
still describe a world that has been replaced](Command-status#a-stage-can-be-ok-and-still-describe-a-world-that-has-been-replaced).

It **prints and never blocks**: it does not change the exit code and it cannot fail the run. A stale
upstream is sometimes intentional, and a best-effort partial run keeps `rc=0` by an explicit
decision, so raising here would abort a chain on one dropped position.

Why it exists: a stage killed by the OOM killer writes no log line and no result, so its report is
simply never updated past "started" — and `set -e` cannot see that, because the stage never returns
at all. Measured on a real run, `growth_radius_analysis` was OOM-killed and sat unnoticed for an hour
while four later stages ran against output it never produced. The evidence was in its report the
whole time and nothing asked.

If it says anything, run [[Command status]] for the full picture before trusting the outputs.

### What it does *not* run


- **Pipeline stages** (bio2tiff → lineage) — `reanalyse` is strictly *downstream* of lineage. If you
  changed segmentation/tracking, re-run those first.
- **Cross-experiment stages** — `growth-significance-multi` and `aggregate` operate over *multiple*
  dated experiments aggregated into `unified_growth_data.csv`, so they are correctly excluded from a
  single-experiment reanalyse. Run them separately (see [[Command growth-significance-multi]] and
  [[Command aggregate]]).
