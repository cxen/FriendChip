# Guide: Process a New Experiment

**Commands:** `configure`, `bio2tiff`, `validate`, `run_pipeline.sh`, `status` · **Envs:** all three

This guide takes one experiment from its raw `.lif` or `.nd2` file to growth rates you can read.
Each step says what to do and how to tell that the step worked. The guide assumes that FriendChip is
installed ([[Getting Started]]). Its commands use the `pixi run -e <env>` form, which shows the
environment each step needs.

## Before you start

- **One folder per experiment.** Put the raw file in a folder of its own. Everything FriendChip
  writes goes beside it (the config, the TIFFs, the masks, the tables), and the raw file is never
  changed. Only TIFFs, no raw file? Follow [[Guide Start from TIFF Files]] instead.
- **A sample sheet.** `Metadata.txt` in that folder, one row per position, says what each position
  holds: the strain, its role in a co-culture, the dose, the medium. The sheet also says which channel
  carries which strain. Every analysis groups and compares positions by the sheet's columns
  ([[Experiment Factors]]).
- **Your timeline.** Note the frame at which each medium switch happened. Each switch starts a
  **split**, a stretch of the movie analysed on its own and never pooled with another.
- **Time and room.** Segmentation and tracking take hours on a full experiment and use the GPU
  when there is one. On a machine shared with others, start one pipeline at a time.

## 1. Create the config and open the webapp

```bash
pixi run -e bioio friendchip configure --source-dir <exp>
```

The command writes `<exp>/friendchip_config.json`, the experiment's one config, and
`<exp>/run_pipeline.sh`, and prints a link. Open that exact link. It carries an access token; without the
token the page loads but saves nothing.

The webapp's stepper shows the order of the work: **Export → Crop / Stab → Settings → Preview** (the
optional Movies page), then **Run**. Each step unlocks the next once its outputs exist.

## 2. Export the TIFFs

On the **Bio2TIFF** page, check the channel table: each channel is named (Phase, and the
fluorophore of each strain), and the channels you need are selected. If one strain has no
fluorescence, tick *One strain is not fluorescent* ([[Segmentation and Identity]] → *One strain with no
fluorescence*). Pick the positions and frame range, then run the export from the page or from a terminal:

```bash
pixi run -e bioio friendchip bio2tiff --config <exp>/friendchip_config.json
```

**It worked when** `Tiff/PosNN/<Channel>/` holds one TIFF per frame for every position and
channel, and the Crop / Stab step unlocks. A position whose fluorescence image is blank is refused
and named; the rest are exported.

## 3. Draw the crop and stabilisation rectangles

Draw two rectangles per position on the **Crop/Stab** page: a crop around the chamber, and a
stabilisation rectangle over the chip's label band. They decide which cells are measured and the depth
recorded for each one. Follow [[Guide Draw Crop and Stabilisation Rectangles]].

## 4. Settings: splits, positions, grouping

On **Pipeline Settings**:

- **Timelapse splits** (under *Data Selection*): one row per split, with its name and start frame.
  A blank end runs to the frame before the next split starts. Frames outside every split are left
  out of the analyses.
- **Positions**: the positions to analyse.
- **Grouping**: which sample-sheet column the analyses compare (the dose, a medium, a strain
  pairing). FriendChip finds it when exactly one treatment column varies. When it cannot decide,
  choose one here: an undecided grouping makes `reanalyse` refuse to run, naming the columns it
  found.

Everything else has a working default. Each setting's icon opens a note on what it does.

## 5. Preview one stage with `--test`

Almost every stage takes `--test`. In most stages a test run processes one position, the
highest-numbered, and some stages also read fewer frames. The outputs go to a `Verifications/` folder,
and the real outputs stay as they were. Each stage's counts: [[CLI Common Flags]] → *What `--test`
reads*. Try segmentation before committing hours to it:

```bash
pixi run -e omnipose friendchip segmentation --config <exp>/friendchip_config.json --test
```

The test segments the first frame of each channel of one position into
`Segmentation_masks/Verifications/`. Open those masks beside their TIFFs. You want one outline per cell,
with no cells merged and no gaps outlined. The segmentation settings are on Pipeline Settings.

## 6. Run the pipeline

Check the first stage's inputs, then run the generated script in a terminal:

```bash
pixi run -e bioio friendchip validate --config <exp>/friendchip_config.json --stage segmentation
bash <exp>/run_pipeline.sh
```

The script runs every stage from segmentation on, each in its own environment: segmentation,
tracking, lineage, then the analyses (growth rates, data quality, statistics, dose response) and
the growth movies. The export, denoising and the movie side tool are commented lines in it, run by
hand. Each stage writes a log to `Logs/`.

## 7. Check it finished

When the script ends, ask what happened:

```bash
pixi run -e bioio friendchip status --config <exp>/friendchip_config.json
```

[[Guide Is My Experiment Done]] reads its answer with you.

## How to interpret

A script that reached its last line does not prove that the experiment is done. Make three checks, in
this order:

1. `status` says whether every stage finished **and verified its outputs**. A stage can return
   success with gaps in what it wrote (`partial`), or be killed without a word in its log
   (`never finished`).
2. `data_quality`'s verdict says whether the growth tables agree with the segmentation.
3. The montage review says whether the segmentation agrees with the cells. Only a person who looks at
   the images can answer this.

Read the growth rates only after all three. A setting changed after the run needs only the
analyses again, not segmentation: [[Command reanalyse]] re-runs every analysis in order.

## Next step

[[Guide Is My Experiment Done]]: the three checks, one by one.

## Reference

### Reference pages

- [[Getting Started]]: install, the three environments and the experiment folder's layout.
- [[Command configure]]: the webapp's flags.
- [[Configuration and the Webapp]]: every webapp page, the splits table and the config file.
- [[Experiment Factors]]: the sample sheet and the grouping.
- [[Command validate plan verify]]: the pre-flight checks.
- [[Command reanalyse]]: re-running the analyses after a change.

### Which environment runs which step

| Step | Env |
|---|---|
| `configure`, `bio2tiff`, `denoising`, `validate`, `status`, every analysis | `bioio` |
| `segmentation`, `accessory_masks` | `omnipose` |
| `tracking`, `lineage` | `tracking` |

`run_pipeline.sh` switches environments for you; a stage run by hand needs the right one.
