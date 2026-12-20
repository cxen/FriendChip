# Command: `configure`

> Task-first guides: [[Guide Process a New Experiment]] and [[Guide Draw Crop and Stabilisation Rectangles]].

Open the configuration webapp, where you set up an experiment.

```bash
pixi run -e bioio friendchip configure
pixi run -e bioio friendchip configure --source-dir /path/to/experiment
```

## When to use it

- **To set up an experiment**: choose the positions and channels, and draw the crop and stabilisation
  rectangles.
- **To run Bio2TIFF or Movies**, the two stages that run from the webapp.
- **To look at the tracks**, in the Tracking Viewer and the Lineage Cladogram.
- **To change a setting** of any stage, in **Pipeline Settings**.
- **To start the next date of a campaign** from an earlier experiment's settings, with `--template`
  (*Starting from a template*, below).

Every other stage runs from the command line, in its own environment. Its settings are still made here.

## Do this

1. Run `friendchip configure`. Add `--source-dir <experiment>` to skip choosing the directory.
2. Open the whole link it prints, including the part after `?`:
   `Open the friendchip config webapp: http://<host>:<port>/?token=<token>`. The token is a new access key
   for this session. Without it the page loads but nothing is read or saved, and the webapp asks you to
   reopen the printed link.
3. Choose the experiment directory. Set the Bio2TIFF positions and frame range, draw the rectangles and
   set the pipeline settings. Each edit is saved as you go, to
   `<source_directory>/friendchip_config.json`.

Over SSH, open the printed link in your own computer's browser. You need no port forwarding.

## Next step

Export the raw file to TIFFs, on the webapp's **Bio2TIFF** page or with `bio2tiff`
([[Pipeline Stage Commands]]). Then follow [[Guide Process a New Experiment]]. For the webapp's pages, see
[[Configuration and the Webapp]].

## Reference

### Flags

| Flag | Type | Default | What it does |
|---|---|---|---|
| `--config <path>` | path | none | Open the webapp on this `friendchip_config.json`. The file must be `<source_directory>/friendchip_config.json`, and with `--source-dir` it must be that directory's config; otherwise exit code 1. `--init-only` never reads it. |
| `--source-dir <path>` | path | none | Open the webapp on this experiment, without choosing the directory first. |
| `--template <config.json>` | path | none | Create a **new** config from another experiment's `friendchip_config.json`, then open the webapp on it (*Starting from a template*, below). Needs `--source-dir`. |
| `--init-only` | flag | off | Write the config, from `--template` or from the defaults, and exit without opening the webapp. Needs `--source-dir`. |

`--template` and `--init-only` only create a config. If `<source-dir>/friendchip_config.json` already
exists, the command is refused with exit code 1 and the file stays as it was. Delete the file to start
over.

### Where it listens

The operating system picks a free port, a different one each run.

| You run it | It listens on | The link names |
|---|---|---|
| in an SSH session (`SSH_CONNECTION` or `SSH_CLIENT` is set) | `0.0.0.0` | the server address your SSH session connected to |
| on your own computer | `127.0.0.1` | `127.0.0.1` |

A request without the session's token is refused with HTTP 403.

### Starting from a template

A campaign runs the same design on many dates. A template gives each new experiment the same analysis
settings, and reads the rest from the new raw file.

```bash
pixi run -e bioio friendchip configure --source-dir /path/to/StrainA+StrainB/20250102 \
    --template /path/to/StrainA+StrainB/20250101/friendchip_config.json --init-only
```

A template that does not exist, is empty or is not JSON is refused with exit code 1.

**What does not transfer.** Every setting transfers except those that describe one acquisition:

| Stays behind | What the new config holds |
|---|---|
| `experiment` | `experiment.name` is the experiment directory's name. `experiment.microscope` comes from a `Microscope <name>` folder in the path, else from the raw files' vendor when they all share one (`.lif` → Leica, `.nd2` → Nikon), else it is blank |
| `paths`, and the version stamps | the new experiment's own |
| `positions`, `channels`, `bio2tiff`, `growth_analysis.pixel_size_um` | read from the raw file (below) |
| `crop_stabilisation`, `splits`, `movies.timelapse_labels` | the default; listed as still to set |
| `movies.frame_range`, `movies.lif_frame_range`, `movies.positions`, `movies.channels` | the default |
| `growth_analysis.excluded_positions`, `acquisition.reporter_excluded_positions`, `movies.multipanel_assignments` | the default, empty: they name the old experiment's positions |
| `lineage_selection.analysis_end_frame`, `slurm.hpc_experiment_path` | the default |
| `acquisition.contrast_adjustment` | the default: the export keeps the camera's counts, even when the template holds `true` |

**What is read from the raw file.** The webapp's **Scan Source Files** and **Detect** buttons read the same
values, except the frame interval, which no button reads.

| Read from the file | Written to |
|---|---|
| positions and Mark-and-Find groups | `positions.*`, and `bio2tiff.selected_groups` (every group) |
| channels | `channels.selected`. Each channel is named by your declaration, as Phase, or by the sample sheet's fluorophore of its colour, never by the filter label. The mapping is printed |
| channels it could not name | `bio2tiff.unnamed_raw_channels`, and listed as still to set. Naming one later selects it |
| the scan's record of the file | `reference_file`, `detected_scene_count`, `detected_frame_count`, `detected_channels`, `detected_raw_channels`, `detected_scene_names` and `detected_position_groups`, all under `bio2tiff` ([[Configuration and the Webapp]]) |
| pixel size, from the first channel | `growth_analysis.pixel_size_um`, one value for every channel. The report names a channel that disagrees |
| frame interval, the median time between frames | `growth_analysis.time_between_images_min` and `lineage_selection.time_between_images_min` |

If a position group's first scene cannot be opened, the group takes the file's frame count. The report
gives the reason.

**The frame interval.** Growth rates use each frame's recorded time (`Tiff/_frame_times.json`). The
configured interval is used only for a table in which some frame has no recorded time. The report also
names two kinds of irregularity:

- An **acquisition gap** is a pause of more than twice the interval.
- A **timelapse break** is a lasting change of the recorded period, for example from 5.00 to 8.22 min.
  After a break the file's times no longer describe the acquisition. The config then keeps the template's
  interval, or the default. Choose splits that do not cross the break.

**Still to set.** The report lists what the file cannot say: the splits (`splits`), the labels on the movie
timeline (`movies.timelapse_labels`) and the rectangles. Draw the rectangles on the **Crop / Stabilisation**
page, or import them from an older tool's file ([[Configuration and the Webapp]]).
