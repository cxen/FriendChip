# Worked recipes

All commands run from a FriendChip checkout; on a shared install, see SKILL.md §1. `C=<exp>/friendchip_config.json`.

## "What state is this experiment in?"

```bash
pixi run -e bioio friendchip status --config "$C" --all
```

Report `partial`, `never finished` and every "last ran BEFORE" warning by name. Do not summarise
them as "mostly done".

## Process a new experiment end to end

```bash
pixi run -e bioio friendchip configure --source-dir <exp> --init-only   # no config yet: creates it, reading the raw file; exits
pixi run -e bioio friendchip configure --config "$C"        # USER, in the webapp: channel names, splits, factors
printf '%s\n' "<exp>" > one.tsv
pixi run -e bioio friendchip batch bio2tiff --list one.tsv --log pipeline.log
pixi run -e bioio friendchip configure --config "$C"        # USER, in the webapp: crop/stab ROIs need the exported TIFFs
pixi run -e bioio friendchip validate  --config "$C"
pixi run -e bioio friendchip plan      --config "$C"
pixi run -e bioio friendchip batch pipeline --list one.tsv --log pipeline.log
pixi run -e bioio friendchip status --config "$C"
pixi run -e bioio friendchip montage-review --config "$C"   # then look at every strip (SKILL.md §4)
```

With only TIFFs and no raw file, `friendchip import-tiffs` replaces the first command and the export
(`wiki/Guide-Start-from-TIFF-Files.md` in the checkout).

The two `configure --config` steps start the webapp and block until the user finishes in the
browser: hand them to the user rather than running them yourself.

`batch pipeline` runs segmentation through the last analysis, each stage in its own env,
sequentially, and stops at the first failure.
Resume an interrupted batch by re-running the same command: stages that already read `ok` are
skipped.

## Re-run the analyses after a code change

```bash
pixi run -e bioio friendchip reanalyse --config "$C" [--skip-movies]
```

Then `status`. A stage left out of a partial re-run shows up as "last ran BEFORE its input".

## Answer a growth question for one experiment

1. Read `Growth_rates_analysis/growth_scopes.json` to see which scopes exist.
2. Read `<scope>/growth_data.csv` for **one scope**. Filter to **one split**.
3. Group by channel and level (the grouping factor is named in `factors.csv`; it can be a
   numeric dose or categorical, such as a medium or a strain pair).
4. Before writing a sentence, check it against SKILL.md §6: the user's own description of their
   system (channel roles, what each split's medium is, the expected direction of any effect),
   and whether a split where the treatment is absent shows the same pattern (if it does, the
   treatment is not what produces it).
5. State that a single experiment is descriptive.

## Compare across dates (inference)

```bash
pixi run -e bioio friendchip study status <study_dir>              # is the aggregate current?
pixi run -e bioio friendchip aggregate --study <study_dir>          # rebuild if not
pixi run -e bioio friendchip growth-significance-multi --base-dir <study_dir>
```

Or query the warehouse (`growth-database --study <study_dir>`) read-only with DuckDB. Always
filter on `scope` and split, and never pool two experiments whose grouping factors differ.

## Explore interactively

```bash
pixi run -e bioio friendchip explore --config "$C"
```

This installs a marimo notebook into the experiment and prints the launch command. marimo is a
global `uv tool`, not part of FriendChip.

## Try something that writes, safely

1. Copy the experiment's config and outputs (never the raw `.lif` / `.nd2`) to a throwaway directory.
2. In the copy's config, by hand since this is a copy: set `paths.source_directory` and
   `experiment.source_directory` to `"."`, and `notifications.backend` to `"none"`.
3. Run there, then compare. `status` in the copy warns `multiple_hosts` if its reports came from
   another machine; that warning describes the copy, not the original.
