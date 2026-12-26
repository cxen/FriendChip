# Work locally (rclone staging)

**Where:** webapp → **Bio2TIFF** page → **Work locally** card (optional, below the Experiment card).

Run the pipeline on a **local disk** while the experiment stays on a network share. This is called
*staging*: the share holds the **origin**, and the local disk holds the **working directory**.

Stage an experiment when its share is slow at many small files. Exporting one large raw file runs at
the full speed of the network. Segmentation, tracking and lineage read or write thousands of small files,
and each file waits for the share.

The raw `.lif`/`.nd2` stays at the origin and is read once over the network. Everything FriendChip
writes goes to the working directory.

## Do this

1. On the **Work locally** card, give the **parent** directory on the local disk
   (*Choosing the working directory*, below).
2. Press **Check**. It prints the exact destination, and any warning or refusal.
3. Press **Use working directory**. It runs the same check, and asks you to confirm only when there are warnings.
4. Run the pipeline as usual, on the working directory's `friendchip_config.json`.
5. Press **Finish working locally** when you are done. Only Finish brings your settings home.

> **Keep the working directory until you have pressed Finish.** While an experiment is staged, every
> setting you change is written to `<working directory>/friendchip_config.json` and nowhere else.
> That includes the Bio2TIFF scan, the channel selection, the factors and your crop and stabilisation
> rectangles. The rectangles cannot be regenerated.

## Choosing the working directory

Give the parent. The experiment gets its own folder inside it, named after the experiment directory:
`/local/disk/scratch` becomes `/local/disk/scratch/20250101`. Staging the same experiment again gives
the same folder: a path that already ends in the experiment's name is left alone.

The pipeline writes about **1.8 times the size of the raw image**. The check warns when the free space
looks smaller than that. It does not refuse, because the figure is an estimate.

| Refused | Cure |
|---|---|
| a filesystem root (`/`) | choose a directory |
| the experiment directory itself, reached by entering its parent | choose a directory elsewhere |
| a directory inside the experiment directory, or one that contains it | choose a directory elsewhere |
| a directory you may not create there (**Use working directory** says so, not **Check**) | choose a parent you can write to |
| a folder that already holds the working config of another experiment, or a config that names no origin or cannot be read | choose another parent |

The last refusal protects two experiments with the **same folder name**, for example the same date on
two strain pairs. Under one parent they would share a folder, so the second one needs another parent.

## What comes back

Both copying buttons bring back the sets you tick. Press **Dry run** to see what would move, without
moving it.

| Set | Default | Why |
|---|---|---|
| Analysis results (`Growth_rates_analysis/`) | **on** | every table and figure |
| Tracking + lineage tables (`Tracking/`) | **on** | per-cell data the analyses read; can be tens of GB |
| Corrected masks (`Segmentation_training/`) | **on** | the frames you corrected by hand, which no run can make again, and the models trained on them |
| Stage logs (`Logs/`) | **on** | the log of each stage's run |
| Stage reports and notification state (`.friendchip/`) | **on** | the stage reports `friendchip status` reads, and the record of which notification thread belongs to the experiment |
| Segmentation masks | off | can be made again by running segmentation |
| Exported TIFFs (`paths.tiff_directory`, default `Tiff/`) | off | can be exported again from the raw image; can be about 100 GB |
| Denoised images (`Denoised_images/`) | off | can be made again by running denoising |
| Optical-flow fields (`Optical_flow_analysis/`) | off | can be made again by running `optical_flow` |
| Optical-flow growth rates (`Optical_flow_GR/`) | off | can be made again by running `growth_of`, which reads the fields |
| Movies (`Movies/`) | off | can be rendered again, slowly |

The sets cover every folder a stage writes, with the `--test` previews inside it. They do not cover a folder
you made yourself.

Corrected masks also go the other way: starting to work locally copies those the experiment has into the
working directory. To delete one, do it at the origin after you finish: the origin keeps one that you delete
only in the working directory.

A TIFF directory outside the working directory was never staged. It is skipped with a warning.

## Copy back, or finish

| | **Copy results back** | **Finish working locally** |
|---|---|---|
| Use it | during the work, to put results on the share | at the end |
| The ticked sets | copied; the working copy stays | moved |
| Your settings | stay in the working directory | written into the origin's `friendchip_config.json` |
| Afterwards | still staged | the webapp works on the origin again |

**Copy results back** leaves the experiment staged. It never deletes anything locally, because a
pipeline may still be reading those trees.

**Finish working locally** needs at least one ticked set. It works in this order:

1. It moves each ticked set. Each file is copied, checked at the origin, and only then removed from the
   working directory.
2. It writes the experiment's settings into the origin's config, with `source_directory` pointing at
   the origin again and both staging keys cleared.
3. It opens the origin in the webapp. If you opened another experiment while the files moved, the webapp
   stays on that one.

If a copy fails, that tree is not deleted and the experiment stays staged. Press Finish again to carry on: it
copies only what is missing at the origin.

Finish removes only what it moved. The closing message names **every folder that still holds a file** in the
working directory: the sets you did not tick, and any folder of your own. Finish
did not copy these. The working config, the small sample files and any other file at the top level stay there too.
Before you delete the directory by hand, copy whatever in it you want to keep.

> **A newer file at the origin wins.** Neither button replaces a file at the origin that is newer than the
> working copy. Finish still removes the working copy of that file.

### Reading the progress bar

The sets are copied one after another. `2 of 6 · Tracking` says which set is being copied, and the
percentage covers the whole operation.

Each set starts with a scan, which compares it with the origin. During the scan the bar reads
`scanning… 812 file(s) checked`. The scan of a large `Tiff/` can take minutes over a share. A Finish
after an earlier copy-back may be almost all scan, because the files are already at the origin.

## Opening the origin while it is staged

The origin's own config records where the work went. If you open the origin in the webapp, the
**Work locally** card says so and offers **Open the working directory**.

Without that record you would see what looks like an untouched experiment: no TIFFs, no rectangles and
no stage reports. Each empty list therefore names the working directory to open. This holds for Pipeline
Settings, Movies, Bio2TIFF, Crop / Stabilisation, the Tracking Viewer and the Lineage Cladogram.

## How it works

Two config keys record the staging. An experiment's config holds at most one of them.

| Key | In which config | Holds |
|---|---|---|
| `paths.origin_directory` | the working directory's | where the experiment came from, and where copy-back goes |
| `paths.working_directory` | the origin's | where the work went |

`paths.source_directory` becomes the working directory, and every stage writes there. These still read
the origin:

| What | Read from the origin |
|---|---|
| Raw images | `bio2tiff`; `movies` with `tiff_source` `lif` or `lif_no_crop_stab`; the webapp's **Inspect** page, raw-file count and pixel-size reading; the frame times `growth_analysis` rebuilds when an old export has none |
| The experiment's name | the `date`, `strain_condition` and `experiment_id` of `growth-database`; a study's member names (date, pair, microscope); the name on a movie; the name in a notification when neither the raw file nor `experiment.name` gives one |
| The path on the cluster | the SLURM script's experiment path |

**What is copied when you stage.** `Metadata.txt`, `samples.csv`, `strains.csv` and
`cm_concentrations.csv` are copied to the working directory. The origin's `friendchip_config.json` is
copied only when the working directory has none. If you stage the same experiment again, the working
config stays, because it holds the settings you made while staged.

**If staging is refused part-way**, for example because the working config's `.json.old` copy cannot be
written, the webapp stays on the origin. The origin then records no working directory, and you can try
again.

**rclone does the copying.** *Copy results back* runs `rclone copy`, which deletes nothing; *Finish
working locally* runs `rclone move`, which deletes only from the working copy, each file once it is at
the origin. FriendChip has no option for `rclone sync`, which would delete files at the origin.

**Getting rclone.** It is part of the `bioio` environment, so `pixi run -e bioio friendchip configure`
has it. If you start FriendChip another way, install rclone yourself (`apt install rclone`). Without
rclone, **Check** and **Use working directory** are disabled and the card says why.

**Finished work is not recomputed.** A stage that was complete in the working directory still counts as
complete at the origin after its outputs came back.
