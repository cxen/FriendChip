# Command: `reanalyse`

Runs every analysis stage that follows lineage, in dependency order, on one experiment.

> Task-first guide: [[Guide Process a New Experiment]].

```bash
pixi run -e bioio friendchip reanalyse --config <exp>/friendchip_config.json
pixi run -e bioio friendchip reanalyse --config <exp>/friendchip_config.json --keep-going
```

Runs in the **`bioio`** environment.

## When to use it

- After you fix or complete `Metadata.txt` or the dose labels.
- After you change an analysis parameter in the config: a distance, a threshold, the growth metric.
- After you update FriendChip to a version whose release notes ask for it.
- To make all the analysis outputs of a newly tracked experiment.

If you changed the segmentation or the tracking, re-run those stages first. The commands that compare several
experiments are separate (*What it does not run* below).

## Do this

1. Run the first command above. Two flags are often useful:
   - `--keep-going` (`-k`) runs the remaining stages when one fails, then lists the failures.
   - `--skip-movies` refreshes the tables and figures without rendering movies. This is much faster.
2. If it stops with `Refusing to run`, it cannot tell what your experiment compares, or which factor is the dose.
   Set `analysis.factors.group_by` or `analysis.factors.dose` in the config or the webapp, and run it again
   (*Before the first stage* below).
3. Read the end of its output, then run [[Command status]].

## How to judge

| What you see | What it means | What to do |
|---|---|---|
| `All growth analysis stages completed.` and no line above it naming a stage (exit code 0) | Every stage succeeded, and no stage has read an input that changed since. | Go to *Next step*. |
| Lines that name a stage: never finished, finished only partly, failed, or `<stage> last ran before <upstream>, which it reads — stale` | The outputs do not all belong together. The exit code does not show this. | Run [[Command status]] and re-run the stages it names before you trust the outputs. |
| `Failed stages: …` (with `-k`, exit code 1) | These stages failed. The others ran. | Read each stage's error, fix it, and re-run that stage. |
| One stage's error, with a non-zero exit code and nothing after it (without `-k`) | The run stopped there. Later stages did not run. | Fix the error and run `reanalyse` again. |

## Next step

Check the run with [[Command status]]. On a newly processed experiment, look at the data-quality montage
([[Command montage-review]]) before you read results ([[Guide Process a New Experiment]]).

## Reference

### Before the first stage

`reanalyse` checks two settings, and exits with code 1 before any stage runs when one cannot be resolved:

| Setting | Unresolved when | The message says | Why it stops |
|---|---|---|---|
| `analysis.factors.group_by` | `"auto"` finds more than one varying treatment factor, or the value names a factor that the sample sheet does not have | `Refusing to run: this experiment's grouping axis is unresolved`, with the factors it found | Every level would be pooled into one group. |
| `analysis.factors.dose` | `"auto"` finds two or more varying numeric columns with a unit, or the value names a factor that the sheet does not have | `this experiment's dose is unresolved` | Every dose-response view would be skipped. |

Name the factor in the config or in the webapp's Pipeline Settings. Or set the value to `"none"`:

- `group_by: "none"` pools every level on purpose.
- `dose: "none"` turns the dose-response views off. The grouping stays as it is.

When both are unresolved, the message names both. See [Experiment Factors → The chain refuses rather than
pooling](Experiment-Factors#the-chain-refuses-rather-than-pooling).

### What it runs, in order

| | Stage | Note |
|---|---|---|
| 1 | `proximity` | Each cell's partner and own-strain fraction at each `distances_microns` distance. It needs masks and tracks, but no growth rate. |
| 2 | `growth_analysis` | Writes `track_output_strack_updated.csv`, which most later stages read. |
| 3 | `data_quality` | The quality verdict. It checks the tables that stage 2 has just written, before any statistic uses them. |
| 4 | `growth_time_analysis` | |
| 5 | `growth_radius_analysis` | |
| 6 | `growth_depth_analysis` | |
| 7 | `growth_significance` | |
| 8 | `single_cell_analysis` | |
| 9 | `interaction_model` | Skips with exit code 0 when no position holds two co-cultured channels. Fails when no split fits and a co-cultured split had too little data. |
| 10 | `lineage_selection` | Runs per channel, so a single strain is enough. |
| 11 | `growth_movies` | Skipped by `--skip-movies`. |
| 12 | `growth_radius_movies` | Skipped by `--skip-movies`. |
| 13 | `growth_model` | The Greulich IC50 and MIC fit. Skips with exit code 0 and a stated reason when the axis has no numeric dose. |

`growth_model` takes its metric and colours from `growth_significance.metric` and `expt_config`. Its MIC threshold
is 0.01, and only `friendchip growth-model --mic-threshold` can change it ([[Command growth-model]]).

### Flags

| Flag | Default | What it does |
|---|---|---|
| `--config <path>` | `friendchip_config.json` in the directory `friendchip` runs in ([[CLI Common Flags]]) | The experiment's config. |
| `--test` | off | A reduced run of every stage, written under `Verifications/`. Each stage reads the real tree, and `growth_model` fits the full run's growth table. See [CLI Common Flags → What `--test` reads](CLI-Common-Flags#what---test-reads). |
| `--force` | off | Recompute every job, whatever its resume record says. See [CLI Common Flags → `--force`](CLI-Common-Flags#--force). |
| `--skip-movies` | off | Render no MP4 in `growth_movies` and `growth_radius_movies`. Every figure is still drawn. It applies to this run only: `growth_movies.skip_movies` in your config stays as it was. |
| `--progress {auto,on,off}` | `auto` | The live progress display. `auto` draws it only on a real terminal. `FRIENDCHIP_PROGRESS` sets it too. |
| `--keep-going`, `-k` | off | Run the remaining stages when one fails, and list the failures at the end. |

### Exit code

| Outcome | What it prints | Exit code |
|---|---|---|
| Every stage succeeded. | the post-flight, if it finds anything, then `All growth analysis stages completed.` | 0 |
| A stage failed, without `--keep-going`. | that stage's error. No later stage runs, and there is no post-flight. | the failing stage's own code |
| A stage failed, with `--keep-going`. | the post-flight, then `Failed stages: <stage>, <stage>, …` | 1 |
| The grouping axis or the dose is unresolved, or the config is missing or not at `<source_directory>/friendchip_config.json`. | the reason. No stage runs. | 1 |

A stage that skips because it does not apply counts as a success.

### The post-flight

After the last stage, `reanalyse` reads the experiment's stage reports (`.friendchip/reports/`) and prints, under a line that starts with `Post-flight`:

- each stage that never finished, finished only partly, or failed. A stage that the system killed for lack of
  memory writes no error, so its report is the only sign;
- each stage that reported success while a stage it reads did not;
- each stage whose input changed after it ran: `<stage> last ran before <upstream>, which it reads — stale`.

The check never changes the exit code, and it re-runs nothing. See [Command status → A stage can be `ok` and
still describe a world that has been replaced](Command-status#a-stage-can-be-ok-and-still-describe-a-world-that-has-been-replaced).

### What it does *not* run

- **The stages up to lineage**, from `bio2tiff` to `lineage` ([[Pipeline Stage Commands]]).
- **The commands over several experiments**: `aggregate` ([[Command aggregate]]) and `growth-significance-multi`
  ([[Command growth-significance-multi]]).
