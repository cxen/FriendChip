# Command: `configure`

> Task-first guides: [[Guide Process a New Experiment]] and [[Guide Draw Crop and Stabilisation Rectangles]].

Open the unified configuration webapp — the primary way to set up an experiment.

```bash
pixi run -e bioio friendchip configure
pixi run -e bioio friendchip configure --source-dir /path/to/experiment
```

## When to use it

- **First setup of any experiment** — drawing crop rectangles and choosing positions is far easier
  in the UI than by hand.
- **Running Bio2TIFF or Movies** — these two stages run directly from the webapp.
- **Inspecting results** — the Tracking Viewer and Lineage Cladogram viewers live
  here.
- **Editing one parameter** — open its stage's section in **Pipeline Settings**.
- **Setting up the next date of a campaign** — `--template` starts the new experiment's config from
  an earlier one's (see *Starting from a template* below).

All other stages are launched from the CLI (so each runs in its correct environment), but their
parameters are still set here in **Pipeline Settings**.

## Do this

1. Run `friendchip configure` (or with `--source-dir <experiment>` to skip the directory picker).
2. Open the exact link it prints,
   `Open the friendchip config webapp: http://<host>:<port>/?token=<token>`. The token is a fresh
   access key for this session: without it the page loads, but every request is refused, nothing
   is read or saved, and the webapp says to reopen the URL the CLI printed.
3. Pick your experiment source directory in the UI, then set the Bio2TIFF positions and frame
   range, draw the crop and stabilisation rectangles, and set the pipeline parameters. Every edit
   is saved to `<source_directory>/friendchip_config.json` as you go.

Over SSH you open the link from your laptop's browser as it is, with no port forwarding (see
*Where it listens* below).

## Next step

Export the raw file to TIFFs ([[Pipeline Stage Commands]] → `bio2tiff`, or its tab in the webapp),
then follow [[Guide Process a New Experiment]]. For a tour of the webapp's tabs, see
[[Configuration and the Webapp]].

## Reference

### Flags

| Flag | Type | Default | What it does |
|---|---|---|---|
| `--config <path>` | path | none | Open the webapp on this existing `friendchip_config.json`; the experiment is the directory its `source_directory` names. Refused (exit code 1) unless the file is `<source_directory>/friendchip_config.json`, and with `--source-dir` too it must be that directory's config. `--init-only` never reads it. |
| `--source-dir <path>` | path | none | Skip the directory picker and open the webapp pointed straight at this experiment. Use when you already know the path. |
| `--template <config.json>` | path | none | Initialise a **new** config from another experiment's `friendchip_config.json` (needs `--source-dir`). It always writes `<source-dir>/friendchip_config.json`, then opens the webapp on it unless `--init-only` is given. See below. |
| `--init-only` | flag | off | Write the config (from `--template`, or from the defaults) and exit without opening the webapp. Needs `--source-dir`. Like `--template`, it only creates a config: if `<source-dir>/friendchip_config.json` already exists it is refused with exit code 1 and the file is left as it was. |

### Where it listens

It starts a Flask server on a free port the operating system picks (a different one each run).
The webapp binds `0.0.0.0` automatically when it detects an SSH session (`SSH_CONNECTION` or
`SSH_CLIENT` set), and the printed link then names the server address your SSH session connected
to, so you can run `configure` on a remote workstation and open the link from your laptop's
browser with no port forwarding. On a local machine it binds `127.0.0.1` and the link names it.
A request without the session's token is refused with HTTP 403.

### Starting from a template

A campaign — the same design run on many dates — wants every config to carry the same analysis
settings and to differ only in what the raw file and the lab book say about that date. Typing the
shared part into the webapp per experiment is how configs drift; reading it from a template is how
they do not.

```bash
pixi run -e bioio friendchip configure --source-dir /path/to/StrainA+StrainB/20250102 \
    --template /path/to/StrainA+StrainB/20250101/friendchip_config.json --init-only
```

What transfers is everything **except** the sections that describe one acquisition: `experiment`,
`paths`, `positions`, `channels`, `bio2tiff`, `crop_stabilisation`, `splits`, the movie timeline
(`movies.timelapse_labels`), the movie scope and look (`movies.frame_range`,
`movies.lif_frame_range`, `movies.positions` and the per-channel render settings in
`movies.channels`), `growth_analysis.pixel_size_um`, `lineage_selection.analysis_end_frame`
(an absolute cut into one acquisition), `slurm.hpc_experiment_path` and the version stamps. The
export's contrast stretch (`acquisition.contrast_adjustment`) stays behind as well, so a new
experiment exports the camera's counts, the default, even from a template that holds `true`. The
per-stage `frame_range` keys a template written by an earlier version may still hold are dropped
too (frames come from the export window and the splits). Because the whole `experiment` section
stays behind, the new config's `experiment.name` is the experiment directory's name, and its
`experiment.microscope` is read from the path (a `Microscope <name>` folder), else from the raw
files' vendor when they all share one (`.lif` → Leica, `.nd2` → Nikon), else left blank.

A template that does not exist, or that contributes nothing (empty, or not JSON), is a **typo and
is refused** with exit code 1 — never an
empty patch that builds the new experiment from the built-in defaults while the report still names
the missing file and `--init-only` returns success. The acquisition's own values are
then read from the file itself: what the webapp's **Scan** and **Detect** buttons read, plus the
frame interval, which no button reads:

| Read from the file | Written to |
|---|---|
| positions, Mark-and-Find groups, frame count, channels (each named by your declaration, Phase, or the sample sheet's fluorophore of its colour — never the filter label; the mapping is printed, and an unnamed channel is listed as left to set) | `positions.*`, `channels.selected`, the scan's records of the file in `bio2tiff` (`reference_file`, `detected_scene_count`, `detected_frame_count`, `detected_channels`, `detected_raw_channels`, `detected_scene_names`, `detected_position_groups`; [[Configuration and the Webapp]] lists what each holds), `bio2tiff.selected_groups` (every group the scan found), `bio2tiff.unnamed_raw_channels` (the raw channels it could not name: declaring one later selects it) |
| physical pixel size (the first channel's; a channel that disagrees is named in the report) | `growth_analysis.pixel_size_um`, one µm/px for every channel, as Detect does |
| **frame interval** — the median frame-to-frame time the microscope recorded | `growth_analysis.time_between_images_min`, `lineage_selection.time_between_images_min` |

The interval is the nominal one: growth rates are timed by each frame's recorded acquisition time
(`Tiff/_frame_times.json`), and the configured value is the fallback, so a wrong one scales the
rates only of a table with an untimed frame. The report also names any
**acquisition gap** (a pause of more than twice the interval, e.g. a 28-hour pause in the
acquisition software before frame 160) and any **timelapse break** (e.g. the recorded period
stepping from 5.00 to 8.22 min at frame 232 after fluorescence was stopped and the loop re-armed). A break is
**not** a new interval — after it the file's timestamps no longer describe the acquisition — so the
template's (or default) `time_between_images_min` is kept and the break is named so that no
analysis window straddles it.

A position group whose first scene cannot be opened takes the file's frame count, and the reason is
reported (one frame would make the next export write one frame per position for it).

What it cannot know it lists as *still to set*: the analysis windows (`splits`), the condition
timeline (`movies.timelapse_labels`) and the rectangles (**Crop/Stab** — draw them, or
import them ([[Configuration and the Webapp]]) from an older tool's file). It **refuses to touch an
existing config**: a template only initialises a new one. Delete the file to start over.
