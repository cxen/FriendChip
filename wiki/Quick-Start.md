# Quick Start

Every command you need to take one experiment from its raw recording to growth rates, in the order
you run them. Each line links to the page that explains it; [[Guide Process a New Experiment]]
walks through the same steps with what to check at each one.

Set the config path once, so every command below can be pasted as it is:

```bash
EXP=/path/to/my_experiment                 # the folder holding the .lif or .nd2 file
CFG=$EXP/friendchip_config.json
```

The `friendchip` command the installer writes runs each stage in the environment it needs, on your
own install and on one shared by every account. Working in a clone of the repository instead, put
`pixi run -e <env>` in front of each command, with the environment [[Getting Started]] gives for it.

## 1. Install or update

```bash
curl -fsSL https://raw.githubusercontent.com/cxen/FriendChip/main/install.sh | bash   # once
friendchip self-update                                                                   # later
```

Details, and an install shared by every account on a machine: [[Getting Started]] →
*Install*, [[Command self-update]].

## 2. Set up the experiment

```bash
friendchip configure --source-dir $EXP
```

This writes `$CFG` and `$EXP/run_pipeline.sh` and prints a link to the webapp: open that exact
link. In it, name and select the channels, draw the crop and stabilisation rectangles on every
position ([[Guide Draw Crop and Stabilisation Rectangles]]), and set the splits, positions and
grouping on **Pipeline Settings** ([[Configuration and the Webapp]]).

Only TIFF files, no `.lif` or `.nd2`? Start with `import-tiffs` instead of the export below:
[[Guide Start from TIFF Files]].

## 3. Export the frames

```bash
friendchip validate --config $CFG --stage bio2tiff
friendchip bio2tiff --config $CFG
```

## 4. Preview, then process

Try a stage on one position first: `--test` writes its outputs under `Verifications/`
([[CLI Common Flags]]).

```bash
friendchip segmentation --config $CFG --test
```

Then run everything from segmentation on, each stage in its own environment:

```bash
bash $EXP/run_pipeline.sh
```

Or the same stages one by one:

```bash
friendchip denoising    --config $CFG   # optional
friendchip segmentation --config $CFG
friendchip tracking     --config $CFG
friendchip lineage      --config $CFG
friendchip reanalyse    --config $CFG   # every analysis, in order
```

`reanalyse` is also how you rerun the analyses after changing a setting. Each stage on its own:
[[Pipeline Stage Commands]], [[Analysis Stage Commands]], [[Command reanalyse]].

## 5. Check it is done

```bash
friendchip status --config $CFG
friendchip montage-review --config $CFG            # list the strips to look at
friendchip montage-review --config $CFG --sheet    # write the sheet, fill it in
friendchip montage-review --config $CFG --record   # record your look
```

`status` says whether every stage finished and what looks wrong; the montage is how you see that
the outlines match the cells. Read both with [[Guide Is My Experiment Done]].

## 6. Read the results

```bash
friendchip explore --config $CFG
```

This installs a notebook in the experiment folder for browsing the results ([[Command explore]]).
The figures and tables are under `$EXP/Growth_rates_analysis/`; start with
[[Guide Read the Headline Result]], then [[Guide Compare Doses and Replicates]].

## 7. Several experiments

```bash
friendchip batch pipeline --list campaign.tsv --log campaign.log
friendchip study sync --help                        # build the study registry
friendchip aggregate --study /studies/StrainA+StrainB
friendchip growth-significance-multi --base-dir /studies/StrainA+StrainB
friendchip growth-model --base-dir /studies/StrainA+StrainB
friendchip growth-database --study /studies
```

`batch` runs one stage or the whole pipeline over a list of experiments ([[Command batch]]); a
study groups the replicates that belong together ([[Command study]]) for pooled statistics
([[Command aggregate]], [[Command growth-significance-multi]], [[Command growth-model]],
[[Command growth-database]]).

## When something goes wrong

```bash
friendchip plan --config $CFG          # what a run would do, and why
friendchip verify segmentation --config $CFG
friendchip cleanup --config $CFG       # what a killed run left; --apply removes it
```

Every stage writes its log to `$EXP/Logs/`. [[Command validate plan verify]], [[Command status]].
