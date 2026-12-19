# Command: `explore`

Install the per-experiment **Marimo notebook** into the experiment directory and print the command to
launch it. Marimo notebooks are FriendChip's interactive companion to the batch analysis figures —
reactive dashboards for ridgeline plots, dose–response, spatial exploration, and single-cell
physiology.

```bash
pixi run -e bioio friendchip explore --config <exp>/friendchip_config.json
pixi run -e bioio friendchip explore --source-dir /path/to/experiment
```

Runs in **`bioio`** to install. The notebook itself is launched with a **global** `marimo` —
FriendChip deliberately does not ship one (see *Installing marimo* below).

## When to use it

- To interactively slice the growth/dose-response/single-cell results instead of flipping through
  static PNGs.
- After updating FriendChip, to refresh the notebook template in an existing experiment.
- To look across experiments rather than at one, open the two study explorers instead:
  `unified_explore.py`, installed by [[Command aggregate]], and `study_explore.py`, installed by
  [[Command growth-database]] (see *The three explorers* below).

You often have `explore.py` already: every full `growth_analysis` run installs it.

## Do this

1. Install marimo once, as a user-level tool: `bash install.sh --with-notebooks` does it for you,
   or run the `uv tool install` command under *Installing marimo* below. A marimo you already have
   works too: launch with `--sandbox` (step 3), which builds the notebook a throwaway environment
   from the template's own header, or without it and accept marimo's prompt to install what is
   missing (*Your own marimo* below).
2. Install, or refresh, the notebook in the experiment directory:

   ```bash
   pixi run -e bioio friendchip explore --config <exp>/friendchip_config.json
   ```

   It copies `explore.py` there, over any copy already there, and prints the launch command.
3. Run the command it printed, in the editor or in app view:

   ```bash
   marimo edit --sandbox '<exp>/explore.py'    # editor: cells, code, the app-view toggle
   marimo run  --sandbox '<exp>/explore.py'    # app view: controls and panels only
   ```

   Over SSH the printed command adds an `http://<server>:<port>` link to open from your laptop's
   browser, with no port-forward; the access token in the URL marimo prints still gates it.
4. In the sidebar, pick the **Split** first: splits are sequential media switches and are never
   pooled. Then the analysis scope, the positions and cell types, and the growth metric. Each tab
   draws its panel for that selection, and names what it left out and why.
5. Keep any edits of your own in a copy under another name: the next full `growth_analysis` run
   replaces `explore.py` without a backup.

A notebook that looks unchanged after an update may be showing a cached render: run all cells, or
use `marimo run` (see *Starting in app view* below).

## Next step

What each tab draws is read on its analysis's page: [[Analysis Growth Analysis]] for the growth
table and its distributions, [[Analysis Growth Model]] for the dose-response fit,
[[Analysis Data Quality]] for the Data Quality tab. To compare experiments, build a study and open
its explorer: [[Command aggregate]], then [[Command growth-database]].

## Reference

### Installing marimo

marimo is **not** a FriendChip dependency; there is no `marimo` Pixi environment. Install it once
as a user-level tool, with marimo's optional-feature stack **and** the libraries the FriendChip
templates import:

```bash
uv tool install 'marimo[recommended,lsp,mcp]' --python 3.14 \
  --with ty --with vegafusion --with vl-convert-python \
  --with numpy --with scipy --with pillow --with plotly --with tifffile --with wigglystuff
```

The installer can do this for you: `bash install.sh --with-notebooks` (or
`FRIENDCHIP_WITH_NOTEBOOKS=1` for a piped `curl | bash`) installs uv if it is missing, then runs
this same `uv tool install`; without the flag, on a terminal, it offers to when it finds no
marimo. When `uv tool list` already shows a marimo of your own it skips that step and prints the
`--sandbox` launch command and, when that marimo lacks some of these libraries, the one
`uv tool install` that adds them and keeps its own set (read from uv's `uv-receipt.toml`), because
`uv tool install` replaces a tool's package set rather than adding to it (see *Adding to an
existing marimo* below). A marimo the installer installed gets the missing libraries added that
way under `--with-notebooks`. Such a marimo still needs the `--with` libraries, or `--sandbox`.

`marimo[recommended,lsp,mcp]` is **marimo's own** definition of its optional features, so it tracks
upstream rather than drifting — it is what turns the *Features* tab in marimo's settings green:

| extra | brings in |
|---|---|
| `recommended` | `marimo[sql]` + `marimo[sandbox]`, altair, nbformat, cryptography, pydantic-ai-slim\[openai], **ruff** |
| `sql` | duckdb, **polars**\[pyarrow], sqlglot |
| `sandbox` | pyzmq, uv (this is what makes `--sandbox` below work) |
| `lsp` | python-lsp-server, python-lsp-ruff |
| `mcp` | mcp, pydantic |

The `--with` flags are what those extras *don't* cover: **`ty`** (Astral's type checker, the ruff
companion — the second half of the editor integration), the two Altair rendering backends, and
FriendChip's own `numpy scipy pillow plotly tifffile wigglystuff` (`plotly` draws the study
explorer's 3D view). Note `polars` and `altair` arrive via
`[recommended]`, so they are not repeated.

> **`pillow` is for one tab.** `explore.py` imports `PIL` to composite the Spatial / Timepoint
> mask overlay; without it that tab says what it needs and the others work. `pandas` is not listed:
> the template does not import it (the ridgeline is drawn with Altair).

With that installed you can launch a notebook directly:

```bash
marimo edit '<exp>/explore.py'
```

No path argument: the notebook's path input defaults to the **relative** `"."`, resolved against
`mo.notebook_dir()` — and `friendchip explore` copies the template *into* the experiment
directory, so `"."` is that experiment.

Keeping the default relative is what makes one notebook file portable: a share mounted at
`~/share/…` on one machine and `/Volumes/share/…` on another resolves correctly from either, with
nothing to edit — and it survives the mount point itself moving. Relative paths also work for a **sibling** study
(`-- --experiment ../another_experiment`), and an absolute path is still honoured. Resolution is
against the notebook's own directory, never the shell's working directory — marimo does not
`chdir`, so cwd is wherever you launched from.

`uv tool install` is idempotent — re-run the whole command with any package added or removed and
uv rewrites the tool environment and its receipt to match.

> **Why FriendChip's libraries are listed separately.** marimo's own extras bring only `marimo`,
> `altair` and `polars` of what `explore.py` imports. Installing the rest up front saves the
> download at the first opening.

> **Adding to an existing marimo.** `uv tool install` **replaces** a tool's requirement set with
> exactly what you pass — it does not merge — and `uv tool upgrade` has no `--with` (it keeps the
> set the tool was installed with, which is how the installer's marimo is updated). So there is no
> "add one package" command: re-run `uv tool install` with your *full* desired set. Your current
> set is listed in `~/.local/share/uv/tools/marimo/uv-receipt.toml`. Or just use `--sandbox` below
> and change nothing.

#### Your own marimo

Any marimo opens the notebooks, with or without these libraries:

```bash
marimo edit '<exp>/explore.py'
```

Run all cells. If a package is missing, marimo opens a *Missing packages* prompt that lists every
one the notebook needs; press *Install*, and the cells run again once they are installed. The
packages go into the environment that marimo runs in, so a marimo you share with other projects
gains them.

- **Choose `uv` in the list beside *Install* if marimo came from `uv tool install`.** Such a marimo
  has no pip, so marimo's default `pip` fails with `No module named pip`, and `pixi` fails too. marimo
  does not offer a package again after a failed try: restart it, then choose `uv`.
- If the notebook's sidebar covers the prompt, fold the sidebar with its arrow.
- `uv tool upgrade marimo` removes packages added this way. Accept the prompt again afterwards, or
  install them with the tool (*Installing marimo* above), which an upgrade keeps.

What works without them:

- `numpy`, `polars`, `altair` and `scipy` (`duckdb` in the study explorer) are needed by every tab.
- Without `tifffile`, `pillow` or `wigglystuff` only the Spatial tab of `explore.py` is missing;
  without `plotly`, only the 3D view of `study_explore.py`; without `vl-convert-python`, only the
  PNG, SVG, PDF and HTML downloads. The tab or figure says so.
- The app view (`marimo run`) cannot install anything: it says what is missing. Open the notebook once in the editor first,
  or use `--sandbox`.

#### Alternative: `--sandbox`, no extra install

Each template also carries **PEP 723 inline metadata** listing its own imports, so uv can build the
notebook a throwaway environment instead:

```bash
marimo edit --sandbox '<exp>/explore.py'
```

This works regardless of what your global marimo contains — useful on a machine you don't control,
or to check a template against exactly its declared dependencies. It re-resolves per launch (fast
once uv's cache is warm, but the first run downloads every library the header lists: numpy,
scipy, polars, altair and the rest). `friendchip
explore` prints the `--sandbox` form because it is the option that always works.

(`duckdb` appears above for marimo's SQL cells; it is *also* a `bioio` dependency because
[[Command growth-database]] needs it. The two are unrelated.)

### Flags

| Flag | Type | What it does |
|---|---|---|
| `--config <path>` | path | Config for the experiment: the notebook goes into its `source_directory`. |
| `--source-dir <path>` | path | Experiment directory to put the notebook in. Given with `--config`, it wins over the config's `source_directory`. |

With neither flag the command reads `friendchip_config.json` in the directory it runs in, and
`pixi run` runs it from the FriendChip checkout, not from your shell's directory: pass one of the
two. When no directory resolves (no config there, or a config with no `source_directory`) it
exits 1 with *source_directory not found*; when the directory does not exist it exits 1 with
*Could not copy notebook template*.

### What it does

1. Copies the notebook template (`explore.py`) into the experiment directory, overwriting an
   `explore.py` already there.
2. Prints the `marimo edit …` / `marimo run …` launch command.

The notebook is also **auto-installed** after `growth_analysis` runs, so you often already have it —
`explore` is the way to (re)install it on demand or after pulling an updated template.
Every full (not `--test`) `growth_analysis` run that analysed at least one position copies it again,
over the old file and without a backup, and `friendchip aggregate` and `friendchip growth-database`
do the same with `unified_explore.py` and `study_explore.py`. **A notebook you edited is replaced
on the next run**: keep your edits in a copy under another name.

> **Remote (SSH) launch.** When `explore` detects an SSH session (`SSH_CONNECTION` or `SSH_CLIENT` set), the launch
> command it prints includes `--host 0.0.0.0` and an `http://<server>:<port>` hint — mirroring how the
> [[Command configure]] webapp binds, so you can open the notebook from your laptop's browser **without
> a `ssh -L` port-forward**. marimo's access token (in the URL it prints) still gates access. On a local
> machine the command omits `--host` and binds localhost.

### The three explorers

FriendChip installs three marimo notebooks. They read three different artifacts and share one
layout, so a reader who knows one knows all three.

| Notebook | Installed by | Where | Reads | Grain |
|---|---|---|---|---|
| `explore.py` | `growth_analysis`, `friendchip explore` | the experiment directory | every table under `Growth_rates_analysis/` | one experiment: positions, tracks, cells |
| `unified_explore.py` | `friendchip aggregate` with `--base-dir` or `--study` (none with `--roots` alone) | that directory (not the `--output` directory, when that is elsewhere) | `unified_growth_data.csv` — growth rates only | one study: experiments × dates × levels |
| `study_explore.py` | `friendchip growth-database` | beside `growth_database.duckdb` | every analysis the warehouse holds | one study, across replicates (acquisitions) |

The layout is the same in each: a **sidebar** of the shared controls beside **one tab per
panel**. The sidebar's first line names what the notebook reads (and, for the two study
notebooks, which sibling reads the rest); then the path field and a status line; then **Who**
(which experiments, positions, replicates, channels) and **What** (the split, the growth metric,
the display toggles). Each control's title sits above it, so nothing
is squeezed against an inline label. Panel-specific controls (one position, a view, a correlation
flavour) stay with their panel. The open tab is remembered in `mo.state` — a rebuilt tabs
element would otherwise reset to the first tab on every control change — and tabs render lazily.

**The Split is chosen once, in the sidebar, and every per-split table goes through it** (in
`explore.py`, the Overview counts and the Data Quality tab span every split: see *The notebook
tabs* below). Splits are
sequential media switches and are never pooled: read whole, a split experiment's distributions,
dose-response and Greulich fit would average `baseline`, `starved` and `starvedDrug` into one
number. The control lists the sanitised tokens the growth table carries (`starveddrug`, falling
back to the config's declared splits) and opens on the first declared dose split
(`analysis.factors.dose_splits`; in the study notebooks, a split their rows mark as one), else the
first split.
A growth table from an older FriendChip version, without `split_label`, cannot be narrowed to a
split. `explore.py` says so in its status line (when a split is selected): the Growth Rate
Distributions and Dose–response tabs then pool every split, and it asks for `growth_analysis` to
be re-run. `unified_explore.py` uses such an aggregate whole, so every panel pools every split;
its sidebar status says so in a warning and asks for the aggregate to be rebuilt with
`friendchip aggregate`.

In `explore.py` the control also offers `(unsplit)` after the splits. The flat copy an unsplit run
left at an analysis directory's root (from before the splits were declared) is shown only there (the
two tabs that read the per-cell lineage table refuse it instead, below):
under a split, a table that exists only as that copy is not drawn, and its panel says that no
per-split table exists for the split and to re-run the stage with the splits declared, or to pick
`(unsplit)`. The same holds for a growth table whose rows carry no split, which the sidebar names.
A panel also says when its table was written for other splits only, or, under `(unsplit)`, per
split only. The Radius tab's correlation sweep follows the same rule: each folder under
`radius_analysis/` is a split, and the flat sweep at its root (or a per-sweep directory from before
splits) is the unsplit run's. So does *Growth over time*, whose stitched view, being every split
in order, never draws the unsplit run's flat files (below).

#### `unified_explore.py`: what the CSV was built from, and on which microscope

**Provenance.** `friendchip aggregate --study` records, beside `unified_growth_data.csv`, a
`_study_manifest.json` holding each member's content hash and parameter hash ([[Command study]]).
The content hash covers every file the aggregate read for that member: its growth tables (every
scope), `factors.csv`, `factors.json`, `cm_concentrations.csv`, the scope record
`growth_scopes.json`, the data-quality verdict, the whole chamber's growth-over-time tables and
`Tiff/_frame_times.json`. On load the notebook re-hashes every recorded member and shows the
verdict in the sidebar (one line) and on the **Overview** tab (a per-member table: date,
microscope, state):

| Verdict | Means |
|---|---|
| **UNREGISTERED** | no manifest beside the CSV, no entry for it, or the entry was written for a file elsewhere — a hand-assembled or `--base-dir` aggregate. Nothing records what it was built from. |
| **STALE** | a recorded member's tables (`content changed`) or analysis parameters (`parameters changed`) differ from the build, or it is `no longer analysed`. Rebuild with `friendchip aggregate --study <dir>`. |
| **Recorded members unchanged** | every recorded member re-hashed equal. Built `<written>` from *N* members (per microscope). |

The notebook never says *current*. It does not re-expand the study registry, so a member that
joined the include globs (or was excluded) since the build is invisible to it; `friendchip study
status <dir>` is the full answer. The two hashes are copies of production's — a template cannot
import FriendChip — held to it by `StudyManifestParityTests`, which also runs the cell against
`study_status` after each way a member can move.

**Microscope.** When the aggregate carries a `microscope` column (every study aggregate) the
sidebar offers **Microscope**: *Not shown*, *Colour the per-date traces* (dash or
shape = channel; the thick line stays the study-wide average), or *One panel per microscope* (each
panel's thick line is that instrument's own replicate average). A legacy aggregate without the
column simply has no such control. Per-date traces — and the Canvas's `DATE` traces — are keyed on
the **replicate** (`<date>_<microscope>`), so a day imaged on both instruments is two traces, not
one zig-zag line through both; the Coverage table names the microscope beside the date. All of it
reads the sidebar's one split.

**Cell types, not channels.** When the aggregate carries the members' identity columns (every
aggregate `friendchip aggregate` writes now) the Growth, Dose–response, Canvas and Growth over
time tabs group by **cell type**, as `growth-significance-multi` and `growth-model` pool a study: a
member imaged the other way round (its prototroph on mCherry where the others' is on GFP) is pooled
with the others' prototrophs, not with their auxotrophs. The sidebar's *Cell types* offers those
cell types, each drawn in its members' identity colour as `growth-significance-multi` and
`growth-model` draw it: the colour the members drew it in most often, except that the neutral
colours a sheet numbers its other Culture words with are renumbered over the study when the members
disagree (a cell type no member colours takes its channel's colour under the members' preset,
except a `<channel> (role not declared)` type, which keeps its fluorophore's colour, never a
role's, as `growth-model` draws it), and says which cell types the
members image on different channels. An unbound fluorescence channel is `<channel> (role not
declared)` and a label-free one (Phase, DIC) keeps its name, so neither pools with a declared type.
An aggregate written before the identity columns is grouped by channel and coloured by the
members' `expt_config`; where members disagree about which channel carries which cell type, no
binding applies (as in the study runners' figures, never the most common member's) and the
channels keep their fluorophore colours, the sidebar warns that a channel's means mix strains, and
rebuilding the aggregate fixes it. A legend names every channel as the *Cell types* control does,
an unbound fluorescence channel included.

#### Starting in app view

Whether a notebook opens as an editor or as an app is decided by the **command**, not by the
`.py` file — marimo has no per-notebook setting for it, and the editor's own *app view* toggle is
not remembered:

```bash
marimo edit --sandbox explore.py    # editor — cells, code, the app-view toggle
marimo run  --sandbox explore.py    # app view — controls and panels only, no code
```

`friendchip explore` and `friendchip growth-database` print both.

> **A notebook that looks unchanged after an update is showing you a cached render.** With
> `[runtime] auto_instantiate = false` in `~/.config/marimo/marimo.toml`, `marimo edit` opens the
> notebook without running it and shows the outputs it saved last time under
> `__marimo__/session/<notebook>.py.json` — which predate the template you just reinstalled.
> Run all cells (or use `marimo run`, which always executes) before concluding a change did not
> land.

### The notebook tabs

The per-experiment notebook (`explore.py`) has fifteen tabs, each reading the corresponding
analysis outputs if present, with per-tab view selectors:

| Tab | What it shows |
|---|---|
| **Overview** | Tiles (positions, channels, levels, and *Growth-table rows*, which counts the scope's growth-table rows: one per position × channel × split, not cells), the grouping axis and any factor warnings, the position → level map from `factors.csv`, and an accordion holding the whole `friendchip_config.json` and `factors.json` as read. |
| **Growth Rate Distributions** | *View* picks one. *Ridgeline per level*: a ridgeline per level for one cell type (on a plate mixing orientations, one channel's cell type, the group the Dose-response tab draws), and below it a table of the growth table's rows (one per position × channel × split, not tracks), narrowed to one level by the *Row table* dropdown; the *Growth rate display range* slider (default −0.5 to 3.0 h⁻¹, from −1 to 5) does more than zoom: rows outside it are left out of both the ridgeline and the table. *Box per level* and *One position's sliding windows*: `growth_analysis`'s box plot and per-position histogram, see *`explore.py`: growth_analysis's per-split checks* below. |
| **Growth over time** | See *`explore.py`: growth rate over time* below. |
| **Rate agreement** | See *`explore.py`: growth_analysis's per-split checks* below. |
| **Dose–response** | The level means per channel. *Aggregation* picks *mean ± SEM (across chambers)*, the default, whose SEM is over the growth table's rows (one per position × channel × split, so across chambers, not cells), or *mean ± SD (by position)*, over the position means. The x is the dose, the factor bound to `analysis.factors.dose`: where that is the grouping axis, or no dose is bound, the tab draws the grouping level as before; where the dose is another factor (an antibiotic beside a medium or an inducer), it draws growth against the dose and fits it, one curve per channel and grouping level (per channel and cell type on a plate mixing orientations) when the grouping factor has more than one level, as `growth_model` fits the experiment (colour is the cell type, the point shape the level). A dose that is not a numeric factor that varies, or a position the sample sheet gives no dose or no level while others have one, is named above the chart and nothing is fitted. A position declared excluded (`growth_analysis.excluded_positions`) is not counted among the grouping levels, as `growth_model` does not count it: a blank level on it is no refusal, and a level only it carries adds no curve. The normalise and Greulich toggles need a numeric dose. Normalising (here and on the ridgeline) divides by the dose-0 mean: the channel's (the channel's cell type's on a plate mixing orientations), or, where the dose is another factor than the grouping axis, the channel's within each grouping level, as `growth_model` normalises its per-level fits (the ridgeline still draws one ridge per grouping level). It divides only when that mean is finite and positive, as the stages do (dividing by a negative mean would reverse the order of the doses); the Greulich fit applies the same rule and otherwise skips the channel. A channel with a zero, negative or missing dose-0 mean is named in a note with that mean: this tab leaves it out of the normalised view and the ridgeline draws it unnormalised. |
| **Spatial / Timepoint** | The mask overlay coloured by growth (see the note below this table). |
| **Individual Tracks** | One track's area over time, for one position and channel in the sidebar's split, read from `Tracking/PosNN/<channel>/[<split>/]lineage/track_output_strack_updated.csv` (else `track_output_strack.csv`; on a whole-movie tree from the split's cut, `lineage/splits/<split>/`). *Overlay all tracks* draws the 40 lowest track ids faintly behind it, not every track. The tab shows no growth-rate table for the track: the growth table has one row per position × channel × split and no track id, and the track's per-window rates are in the lineage CSV the curve is read from. |
| **Statistics** | See below. Only the positive-only and all-windows metrics have tables; for any other sidebar metric the tab says so instead of drawing. |
| **Depth** | See *`explore.py`: growth vs distance from the opening* below. |
| **Radius Correlation** | See *Reading the interaction length in the Radius Correlation tab* below. |
| **Partner Effect** | See *`explore.py`: the density- and depth-adjusted partner effect* below. |
| **Single-Cell Physiology** | Six views, each offered only when its tables exist: *Filamentation / Shape*, *Division & Generation*, *Elongation–division decoupling*, *Growth heritability*, *Distribution (CV / dormancy)*, *Growth spread: whole chamber vs interface*. The last sets the whole chamber's growth rates beside each interface distance's, one violin per selection and level for the sidebar's split and positions, with each chamber counted once and its medians joined; **Cells** picks the selections ([[Analysis Growth Significance]] → *The violins across scopes*). A view whose table the sidebar's split leaves out (an unsplit run's flat copy under a split, or a per-split table under `(unsplit)`) is not offered, and a note above the others names it and says why. *Division & Generation* draws the split-based and interdivision rates on one axis, as the single-cell stage's figure does: the interdivision line on a numeric axis only, a blank or non-finite value no point. Wherever the interdivision line is drawn, the note under the chart is the figure's note, saying what each line is (how the two relate: [[Analysis Single-Cell Physiology]], view 2); for a table from before the generation time counted unfinished cycles, the note says so and asks for a re-run. A level with no generation time has no point, and the table under the chart gives the reason (`generation_time_reason`). On a categorical axis the split rate is drawn alone, and the note says so. |
| **Interaction Model**, **Lineage Selection** | Those analyses' tables and verdicts. Above its chart, the Lineage Selection tab names each channel and level whose division links `lineage_selection` refused (`division_metrics_status` = `refused`: its numbers are blank, so it has no point) and each whose links could not be checked (`unvalidated`: drawn), with the stage's own `division_status_reason`; a group the chamber geometry already made not applicable is left to the summary table. |
| **Data Quality** | See below. |

> **The Spatial tab's growth colouring reads the per-cell lineage table**
> (`track_output_strack_updated.csv`), joined to each mask through that frame's label — a mask label
> is NOT a track id. It is scoped to the sidebar's split and growth metric, the frame slider spans
> that split's frames, and the label shows the absolute frame number. A position/channel/split with
> no lineage table is refused with the path it looked for. On a channel tracked over the whole movie
> the split's table is the one `growth_analysis` cut out of the movie's
> (`lineage/splits/<split>/`), never the movie's own, which holds every split; a split not cut yet,
> or whose cut is stale or was made before the split was moved in the config, is refused with the
> reason the stages give (`not cut yet: run growth_analysis`, or one ending `re-run
> growth_analysis`), and a split the config declares outside the frames the movie was tracked over
> with one ending `re-run tracking and lineage`, since `growth_analysis` refuses to cut it. A
> stale cut of a split `growth_analysis.selected_splits` leaves out is refused with the stages' reason
> ending `growth_analysis.selected_splits leaves it out, so no stage cuts it again` and then naming
> the two ways out: `friendchip cleanup --config <config>` lists it and with `--apply` removes it, so
> the split is skipped, or select it in `growth_analysis.selected_splits` and re-run
> `growth_analysis`. The Individual Tracks tab reads the same table and says the same.
> While the config declares splits, `(unsplit)` is refused in both with the declared splits named to
> pick from: the channel's own table (the whole movie's, or one an unsplit run left beside the split
> folders) runs through every medium switch, so a slope fitted to one track of it, or a track's
> median rate, would span them. On an experiment that declares no split, `(unsplit)` is its normal
> table and is drawn.
> After a re-track, the `track_output_strack_updated.csv` `growth_analysis` wrote before it holds the
> earlier tracking's rates under ids that now name other cells. The notebook passes it over as the
> stages do: the growth colouring is refused, the Individual Tracks tab draws the track from
> `track_output_strack.csv`, and both say so in the stages' words (`growth table(s) of an earlier
> lineage run not readable:`, the folder, why, then `re-run growth_analysis`; for a split folder
> `growth_analysis.selected_splits` leaves out, to select it there first, since `growth_analysis`
> does not fit it again).
> **All windows, signed** colours by each window's rate (`growth_rate_sliding_window`). **Positive
> only** has no per-cell column, so it colours by the closest one, `growth_rate_perHour`: each
> track's median over ALL its windows, filed by sign (a negative-median track is grey). That is not
> the sidebar's mean over positive windows, and the page says so under the frame. The biomass-weighted
> and cell-number rates belong to a whole position × channel × split and are refused.
> A refusal is drawn under the tab's position, cell type and colouring-mode pickers, so the one it
> names can be changed there; only with no position to pick (no masks found) is it drawn alone.

The sidebar's controls are chosen once (above), but not every tab reads every one. Where a tab
ignores one, it has its own picker or reads a whole-chamber analysis:

| Tab | Analysis scope | Split | Positions | Cell types | Growth metric |
|---|---|---|---|---|---|
| Overview | yes | — | — | — | — |
| Growth Rate Distributions | yes (*One position's sliding windows*: whole chamber) | yes | yes (*One position's sliding windows*: its own picker) | — (the ridgeline's own picker); *Box per level*: yes | yes (*One position's sliding windows*: the sliding-window rate) |
| Growth over time | yes | when stitching is off | yes (*One position*: its own picker) | yes | yes |
| Dose–response | yes | yes | yes | yes | yes |
| Rate agreement | yes (the cell-number check: whole chamber only) | yes | yes | — (every cell type) | — (both reported rates) |
| Spatial / Timepoint | — | yes | — (its own picker) | — (its own picker) | yes |
| Individual Tracks | — | yes | — (its own picker) | — (its own picker) | — |
| Statistics | yes | yes | — | — | yes |
| Depth | yes | yes | yes | yes | — (the stage's per-window rate) |
| Radius Correlation, Interaction Model, Lineage Selection | — | yes | — | — | — |
| Partner Effect | — | yes | — (each fit pools its level's chambers) | yes | — (the stage's per-window rate) |
| Single-Cell Physiology | — (*Growth spread*: its own *Cells* picker) | yes | — (*Growth spread*: yes) | yes | — |
| Data Quality | — | — (every split's verdict) | — | — | — |

A position is named as the stages name it: chamber *k* of an image PosNN (a second crop cut out
of one acquired image) is `PosNN-kk`, so the sidebar's *Positions*, every position picker, figure
title, download name and note say `Pos04-02` for chamber 2 of Pos04, while the tables' integer
`position` column holds its number, 10402, which is also what a chart's hover tooltip
shows. A chamber is listed after every image, in number order. A
chamber's growth over time is drawn on its image's acquisition clock.

The Overview's *Positions* tile counts the config's selected positions; its other tiles count the
scope's whole growth table, every split and position. Colours are not chosen: they follow the cell type, read
in this order: the config's override (`growth_significance.expt_config`, else
`general.experiment_type`), then `Growth_rates_analysis/cell_identity.json` (what
`growth_analysis` resolved from the sample sheet), then the fluorophore colours. That is the
runners' order, so each cell type keeps one colour throughout. The sidebar names where the binding
came from, notes an override that contradicts the sample sheet (the config wins), and names an
override value it does not know, which falls back to the fluorophore colours. An analysis from an
older FriendChip version, without that record, shows fluorophore colours and asks you to re-run
`growth_analysis`; the notebook does not parse the sample sheet itself. A channel nothing gives a colour takes
its fluorophore's, else its name's family's (`Green`, `mScarlet`), as in the runners' figures;
only a name neither places is grey. Phase beside the strains is the chamber average, drawn in the
runners' mid grey. On an experiment whose growth table holds only Phase it is the cells (when the
scope's table is empty, the config's channels decide, as in the runners), and the sidebar says so: it takes the Movies colour of the first selected fluorescence channel (a reporter
experiment), else the soft blue the runners draw a label-free experiment's cells in. A Movies
colour is read as the runners read it (hex, `rgb()`, `hsl()`, `hwb()` or a CSS colour name); one
they cannot read either is named in the sidebar, and the colour preset's colour drawn. On a plate mixing orientations a runner's table names each (channel, cell type) group
`<channel>-<CellType>`; *Growth over time*, *Depth*, *Partner Effect* and the Statistics,
single-cell and interaction-model charts draw such a group in its cell type's colour and name it
by its cell type (`Auxotroph (GFP)`), never by its fluorophore. The
**Statistics** tab shows the ANOVA, Tukey, effect-size, Kruskal–Wallis and Dunn tables for the
sidebar's split and metric — the runner writes one table set per split and per metric — and, on a
numeric dose with a zero, a **Dunnett** box plot per channel (on a plate mixing orientations, per
group, read from that group's table and named by its cell type): one point per chamber, each dose
labelled with the runner's adjusted p against level 0 (the notebook draws the verdict, it does not
recompute it). The cross-experiment explorer has a **Dunnett** tab drawing the same from
`growth-significance-multi`'s tables, one box per cell type and one point per acquisition (that
cell type's positions averaged, as the stage collapses them). A categorical axis has no
drug-free reference and says so; an analysis from before the Dunnett tables says to re-run the
stage. The **Data Quality** tab shows one callout per
verdict: the aggregate line with its per-split ticks, then each split's own sections (a root run
checked beside named splits is the split `root`, read from the base verdict's `root_verdict`). A separate
cross-experiment aggregator notebook is installed by [[Command aggregate]]'s workflow; it
has the same sidebar-plus-tabs layout as [[Command growth-database]]'s study
explorer.

#### Reading the interaction length in the Radius Correlation tab

The **Radius Correlation** tab plots the correlation between a cell's growth rate and its partner
density against neighbourhood radius. The **Profile** selector picks which profile:

- **Neighbourhood (≤ r)** — the cumulative correlation inside radius `r`.
- **Annulus (A1 profile)** — the correlation contributed by the shell *at* `r`. This is the
  profile [[Analysis Radius Correlation]] reads the **peak radius** off. The peak does not pick a
  radius: the distances analysed are the configured ones.

Below the plot, the **Length cross-check** table — `interaction_model`'s screening length **ℓ_s**
= √(D/k) against the peak radius, per group. These are different quantities (see
[[Analysis Interaction Model]]); agreement is scored only where the model passed its gate and the
group has a peak, and a row failing either is flagged rather than dropped. (The tab's former
*Interaction length ξ* table went with the radius analysis' correlation length ξ, which is retired.)

Below those, **Growth vs partner fraction**: the per-cell density panels binned in fixed 0.1-wide
partner-fraction bins at one distance condition's radius (one per `distances_microns` entry, 5, 10, 15 µm by default — a dropdown), one
line per level per channel, the mean over chambers with a 95 % CI (t on n − 1); a bin resting on
one chamber gets no bar. A *Min cells per bin* floor
(default 20) drops the sparse extreme bins, whose means are noise. It reads
`whole_chamber/radius_analysis/[<split>/]distance/<condition>/<prefix>_partner_fraction_bins*.csv`, written by
[[Analysis Radius Correlation]] (every table of this tab is found under the experiment's
`growth_radius_analysis.output_prefix`, `partner_fraction_radius` by default); an experiment analysed by an older FriendChip version shows a
note saying to re-run the stage. Partner fraction in a packed chamber is nearly `1 − own`, so this view carries the
density confound the partial correlations above remove — read the slope, not the level.

The **Interaction Model** tab carries the same discipline for the joint across-level
**donor-emission** fit (`E` per level against the reference level — the only view in which a
dose-dependent change in leakage is identifiable at all). Each row gets a plain-English `verdict`,
and a fit that is refused, or flagged `emission_confounded_by_amplitude` because a rival model
with a varying *receiver* ceiling explains the data equally well, is drawn **dashed** rather than
hidden. The verdict is the runner's own and is only put into words here — the notebook
never re-derives the gate.

#### A chamber too sparse to be a replicate is left out, and named

Every runner leaves a position × channel with fewer than `growth_analysis.min_cells_per_frame`
tracked cells per frame (median; default 20) out of its level statistics (`drop_sparse_channels()`).
The three explorers do the same at their one read door, and **name** what they left out.
Averaged in, one near-empty chamber moves a level's mean a long way: on one acquisition a chamber
holding 2 cells per frame at 0.463 h⁻¹ moved the dose-0 mean from 0.057 to 0.077 h⁻¹.

| Explorer | Where | Threshold | Named in |
|---|---|---|---|
| `explore.py` | the growth tabs (`growth_view`: distributions, dose–response, Greulich) | the experiment's own `growth_analysis.min_cells_per_frame` (`0` = off) | sidebar callout |
| `unified_explore.py` | every view (the scope door) | 20, the default: an aggregate has no single config (as `growth-significance-multi`) | sidebar callout |
| `study_explore.py` | the Growth and Interface panels, the canvas and the correlation canvas | the warehouse's `below_min_cells` flag (each experiment's own threshold); on a database built before the flag, `cells_per_frame_median` < 20, and a warning says it fell back and the coupled gate did not run | each gated panel's note, for the current selection |

In `study_explore.py` the gate also covers the other position-keyed tables, through the same
door: **Depth** (the per-chamber correlations), **Growth vs partner fraction**, **Interaction
range** (the radius sweep is stored per chamber) and the **Correlation canvas** join the chamber's
`growth_data` verdict (whole-chamber rows only, one row per experiment × position × channel ×
split, so nothing is multiplied) and name what they left out as the Growth panel does, so the
Interaction range tab and the canvas draw the same curve for the same trace. The **Interface** tab
draws the rows the Growth panel draws at a distance, after the same gates, so the two keep and
leave out the same chambers; its note names what the gates left out of the chosen variant at
every distance shown, each chamber once. The per-level depth profile has no position to judge, so
its panel says the gate does not apply to it. Every panel leaves out an acquisition whose
data-quality verdict is untrustworthy (`dq_trustworthy`), as Growth does. So does
`unified_explore.py`, at the same read door as the sparse gate and before it: a row
whose `dq_trustworthy` is false leaves, true and blank stay, an aggregate without the column passes,
and the sidebar callout names the acquisitions left out. It carries a copy of
`drop_untrustworthy_acquisitions()`, held to the runner by `DataQualityGateParityTests`.

A table without the count column makes the gate report that it could not run; a missing count is
kept (unmeasured is not empty). The track explorer and per-position views are unaffected. Each
template carries a copy of the rule; `SparseGateParityTests` executes every copy against the
runner's.

A position the user **declared excluded** (`growth_analysis.excluded_positions`, with its reason —
[[Analysis Growth Analysis]] → *A position you exclude*) leaves through the same door, whole, and is
named with its reason in an info callout, apart from the sparse list. In `study_explore.py` the
Growth panel says it in one line (*Left out of this panel: N position(s) declared excluded · M
chamber × cell type below the sparse-cell gate*) and folds the detail into *Which, and why*: the
declared exclusions as a table by acquisition and reason, positions as ranges (`Pos06–10`), and the
sparse chambers by acquisition with their cell type and cells/frame. `explore.py` reads the declaration from the experiment's config, as the runners do (a
copy of the resolver, held to it by `SparseGateParityTests`; an unreadable one is said, and the
table's own flags stand in); `unified_explore.py` reads each row's `declared_excluded`, which the
aggregate stamps from every member's config; `study_explore.py` reads the warehouse's
`declared_excluded`.

**A pair leaves together.** All three explorers also apply the runners' coupled gate
([[Analysis Growth Analysis]] → *A pair leaves together*): in a dose split, a prototroph +
auxotroph chamber whose either strain is below the threshold leaves for both, through the same
door. The roles and dose splits come from where each explorer reads everything else:
`explore.py` from `Growth_rates_analysis/cell_identity.json` (the sample sheet's roles) and the
config's `analysis.factors.dose_splits`; `unified_explore.py` from each row's `identity_role` and
`dose_split`, which the aggregate stamps; `study_explore.py` from the warehouse's
`partner_below_min_cells`, which its gate ORs with `below_min_cells`. The summary line counts
these chambers separately (*chamber × cell type whose prototroph / auxotroph partner is below the
sparse-cell gate*), and *Which, and why* lists them in their own **Partner below the gate**
table with each chamber's own cells per frame, which is not below the threshold. A warning, *Coupled gate
not applied*, says when it could not run: in `explore.py` when a pair exists but
`analysis.factors.dose_splits` is not declared; in `unified_explore.py` when the aggregate has
roles but no `dose_split` column; in `study_explore.py` when the database carries
`below_min_cells` but predates `partner_below_min_cells`, and on every gated panel of a database
that predates `below_min_cells` too (whose rows carry no roles), whatever the panel left out. Until
it is rebuilt each chamber is judged on its own count alone.

#### `study_explore.py`: cell size over time

The **Cell size** tab reads the warehouse's
`single_cell_size_time` table, `single_cell_analysis`'s per-position size time course
([[Analysis Single-Cell Physiology]] → *1c. Cell size over time*). Pick the measure (median or
95th-percentile length, the long-cell fraction, median or 95th-percentile area, or median width), the origin of the clock and the time bin (0.5 h
by default); the split comes from the sidebar and is never pooled.

- **The clock.** Frame numbers and split starts differ between acquisitions, so time is counted in
  hours from **the last medium switch** (the default where any member declares a condition timeline,
  `movies.timelapse_labels`) or from **the split start**. Prefer the switch: a drug split's analysis
  window can start hours after the drug arrived (8.8–12.6 h in one set of experiments), by a lag that
  differs between acquisitions, so the split start lines them up at different exposures. Counting from the switch leaves out an
  acquisition with no timeline, and the panel says how many; with none at all it counts from the
  split start and says so. The first split (`baseline`) has no switch before it, so on the switch clock
  it falls back to its own start, for that split alone, and the panel says so: one clock per chart,
  never mixed across acquisitions.
- **Pooling.** Within a time bin, each position's frames are averaged; each acquisition's positions are
  averaged next (positions are technical replicates); the bold line is the mean across
  acquisitions with a 95% CI (t on n − 1). The faint lines are the acquisitions, and the title says
  how many acquisitions the curve rests on. One panel per level, the organisms coloured by
  identity inside each (dashes for eight overlapping traces could not be told apart). A level is a level of its factor: two configurations
  binding different factors are drawn as separate traces, never averaged together.
- **What leaves.** The rows `single_cell_analysis` flagged: `sparse_excluded`, `coupled_excluded`
  (the partner is below the gate) and `declared_excluded`. That is the runner's own verdict, read,
  not recomputed. They are named under the chart as on the Depth panel, with the chamber's cells per
  frame and the declared reason joined from `growth_data`. An acquisition whose data-quality verdict
  is untrustworthy leaves too, and pooled replicates analysed with different parameters are named.
- A database built before the table existed says so and asks for `single_cell_analysis` on the
  members and a rebuild.

#### `study_explore.py`: growth rate over time

The **Growth over time** tab reads the warehouse's `growth_time` table, `growth_time_analysis`'s
per-position mean growth rate per frame ([[Analysis Growth Over Time]]), whole chamber. The metric is
the sidebar's; the table holds the all-windows, positive-only and cell-number rates, and for any
other metric the panel names the three instead of drawing nothing.

- **The x axis** is the experiment's own clock, **hours since imaging began**: the recorded frame
  times in `Tiff/_frame_times.json`, counted from the first frame of the whole imaging session, so
  an analysed acquisition restarted part-way through (a second timelapse in the same file, its first
  split already in the later medium) sits where it was imaged and not at 0 h beside another
  experiment's first split. Where a position has no recorded times the clock is frame ×
  `growth_analysis.time_between_images_min` from frame 0, and the panel names those. Where that
  setting is not a number of minutes above zero, such a position has no hours at all: both hours
  axes leave it off and name it under the chart by acquisition and position (after the gates, so a
  gated chamber is named by the gate instead), a level only those positions carry stays in the
  level picker so the page says why it is empty, and the **frame number** axis draws it. The other
  choices are **hours since the split's first measured
  frame** (lines acquisitions up by time in that medium when a split starts at different times in
  different acquisitions; unstitched only, since stitched every split would start at 0), or the
  **frame number**. Frame numbers are each acquisition's own, so where intervals differ the same
  frame is a different time; the panel says so. The bin is 1 h or 10 frames by default.
- **Stitching** (on by default) puts every split on that one axis, in the order the splits were
  acquired, each in a shaded band with its name. A split is still its own trace and its own mean at
  every step: nothing is averaged across a medium switch. Unticked, the panel shows the sidebar's
  split alone.
- **Gaps.** A line breaks wherever two bins of one trace are more than a bin apart: between splits,
  before a split's first full growth window, at a frame the export skipped. The axis keeps the gap
  at its real size.
- **Where acquisitions disagree.** When a split starts at different times in different
  acquisitions, a mean at one x pools them at different times in that medium; the panel names the
  split and the spread. The split names are each experiment's own (`splits.split_ranges`): an
  experiment whose analysed acquisition starts in its second medium has no first split, and its
  first band starts later, which is the clock telling the truth, not a mislabel.
- **An acquisition imaged from a later medium on.** When an acquisition's first imaged split is not
  its configuration's first (by each split's median start), that split began before its first
  frame, by a time no setting records. The panel names it on every clock. On the imaging clock it
  sits where it was imaged; on the split clock (time since the split's first measured frame) it is
  not aligned by time in the medium, so there it keeps only its faint trace and stays out of the
  means. `unified_explore.py` does the same. When that makes two splits share an x, both means are drawn (hover names the
  split) and the panel says so.
- **Pooling and what leaves**, as the Cell size tab: positions, then acquisitions, then the mean
  across acquisitions with a 95% CI, one panel per level. A bin resting on one acquisition gets no
  bold line (it is that acquisition, not a mean), only its faint trace, and the panel counts them.
  Every point is written into the page, so past 5000 the faint traces are left out (and the panel
  says so), and past that with the means alone it asks for a coarser bin or fewer levels. The table carries no gate flags, so the
  chamber's verdict is joined from `growth_data` per split, as on the Depth tab: sparse, coupled and
  declared chambers leave, and are named under the chart.
- A database built before the table existed says so and asks for a rebuild only: the members'
  existing `growth_time_analysis` output is read as it is.

#### `explore.py`: growth rate over time

The single-experiment notebook has the same **Growth over time** tab, read straight from the
experiment's `<scope>/time_analysis/` (the sidebar's scope and metric; `growth_time_analysis`
writes the all-windows, positive-only and, for the whole chamber, cell-number rates). The axis,
stitching, gaps and split bands are as in the study explorer above. It shows the stage's own
curves with the stage's own spread, read off its `all_positions_*.csv` tables (nothing is
recomputed from the lineage tables); **Curve** picks one:

- **Per level**: the **positions** are the replicates. Within a bin each position's frames are
  averaged; the bold line is the mean across a level's positions **± 1 SD across positions** (the
  spread of the per-position means, ddof 1, not a confidence interval: positions are technical
  replicates), the faint lines are the positions, and a bin resting on one position gets no mean.
- **All positions pooled**: the same over every position of every level, unfaceted.
- **One position**: the position picked, frame by frame as the table holds it (the bin does not
  apply), its frame mean **± 1 SD of that frame's windows** (`std_growth_rate`), with n, the windows
  counted over the curve's frames (`count`), under the chart.

On the **Frame** axis with a **1 frame** bin and stitching off, each curve is the stage's per-frame
curve. A curve is one cell group, as the stage pools them: the channel, or on a plate mixing
orientations each (channel, cell type) apart, named and coloured by its cell type
(`Auxotroph (GFP)`). With the cell-number rate as the sidebar's metric every view draws the whole channel's
biomass rate (`biomass_rate`) dashed beside it, and one position's curve has no band (its SD is
undefined). Hours come from `Tiff/_frame_times.json` since the imaging session began,
all or nothing per position, else
frame × `growth_analysis.time_between_images_min`, and the panel names the positions on the
constant clock. When that setting is not a number of minutes above zero, a position it alone could
time has no hours: the panel names it and the setting, draws the others, and the **Frame** axis
still shows every position. A position × channel × split the sidebar's gate leaves out of the Growth tabs
(sparse, coupled to a sparse partner, or declared excluded) leaves the per-level view, named under
the chart; the all-positions and one-position views keep it, as the stage's own curves did. The
sidebar's positions and cell types narrow the pooled views; its split applies only when stitching is
off. While `splits.split_ranges` declares splits, the tab reads a `time_analysis/` folder only when it
is the folder a declared split (or one `growth_time_analysis.selected_splits` names) writes to: the
name lower-cased, each run of spaces and other separators one `-` (`starved Drug` is
`starved-drug/`), as the study aggregate reads them; an earlier run's folder of an undeclared split
is not drawn and is named under the chart. The flat files of an unsplit run from before splits were
declared are drawn under `(unsplit)` with stitching off, read apart so they never change the
splits' clock; stitched they are left out, and the chart says so (with no split to draw, that
is the panel's one message).

**data_quality's marks.** Over these curves the tab marks what `data_quality` recorded about the
whole movie: the `medium_switch` and `steady_state` blocks of
`whole_chamber/data_quality/data_quality_verdict.json`
([[Analysis Data Quality]] says how each is judged). They are advisory, shown as recorded. The page
judges no frame and applies no threshold, and a mark never moves a split, a window or an axis.

| Mark | What was recorded |
|---|---|
| Wide grey dashed line, *declared switch* | a frame of `declared_switches`: the switches that were declared when `data_quality` ran |
| Orange line, *candidate* | an entry of `candidates`, its `kind` by the dash: `disturbance_and_growth_change` solid, `disturbance_only` dash-dot, `growth_change_only` dotted |
| Thin bar above the plot, in the cell type's colour | an interval of `kind` `steady` in that cell type's `growth` panel; the other kinds are not drawn |

- The line under the chart gives the verdict's one answer for all the switches together
  (`agrees_with_declared`), in the words `friendchip status` prints, and the chart draws candidates
  and declared switches side by side. Which declared switch a candidate is at is in the verdict file
  (`declared_switch` of each entry), not on the chart.
- A steady interval was judged on the **depth profile of growth over the whole chamber**, not on the
  curve under it, and on the whole chamber even when the sidebar's scope is an interface. A flat curve
  without a bar, or a bar over a moving curve, is therefore possible.
- The steady intervals are recorded per level, so only the curves drawn per level carry the bars; in
  an experiment that was not grouped they are recorded per position, and only **One position** does.
- Frames are recorded; hours come from the same clock as the curves. Only marks inside the stretch
  the curves span are drawn, an interval cut at its edge. The line under the chart names the switches
  left out and counts the intervals, and does the same for marks with no acquisition time.
- With no verdict, a verdict without these blocks (an older `data_quality` wrote it, or its run could
  not measure them), a block that was not evaluated, or nothing recorded, the chart is unchanged and
  the line says which. A run narrowed with
  `--positions` writes its own folder, which the tab does not read.

#### `explore.py`: growth_analysis's per-split checks

`growth_analysis` draws its figures into `<scope>/plots/`; the notebook shows the same checks from
the growth table (`<scope>/growth_data.csv`), with the stage's own statistic, for any selection.

- **Box per level** (the *Growth Rate Distributions* tab's *View*): per cell type, the box over the
  chambers of each level, each chamber a point: the quartiles and median of the chambers' rates
  (one per position, the sidebar's metric), whiskers at the furthest chamber within 1.5 × the
  interquartile range, a point past a whisker an outlier. It is the box `growth_analysis`'s
  `growth_rates_bw_<metric>` figure draws (seaborn's), over the chambers the sidebar's gate keeps,
  as the stage's. On a plate mixing orientations a channel carries two cell types: each gets its own
  box, as in the stage's figure and the *Dose-response* tab. A level known for some positions and not
  others is refused with the positions named, as the stage refuses it, never drawn over the covered
  ones.
- **One position's sliding windows** (the same tab's *View*, with its own *Position* picker): a
  panel per channel of every cell-frame's sliding-window rate, the cell-frames a growth movie
  colours, drawn on the stage's own bins from its table
  `whole_chamber/plots/[<split>/]sliding_window_distribution_whole_chamber[_<split>].csv` (never
  from a lineage table): a rate of 0 or more in the cell type's colour, a negative one grey, the
  mean dashed, the lowest and highest rate dotted, n the cell-frames counted. A tree analysed
  before the table existed has none; re-run `growth_analysis`.
- **Rate agreement** tab, reported vs biomass-weighted: per reported rate (positive-only windows,
  all windows), the biomass-weighted twin against the reported rate with the identity line and its
  ±`BIOMASS_WEIGHTED_GAP_PER_HOUR` band, and below it the gap (weighted − reported) against the reported rate, where the
  band is legible. A chamber outside the band is named on the gap panel and listed under the chart;
  the title counts those that are not sparse.
- **Rate agreement** tab, biomass-weighted vs cell-number (whole chamber only, since a number rate
  needs a closed population): the cell-number rate against the whole channel's biomass-weighted
  rate, and below it the gap, −d ln(mean cell area)/dt, with each cell type's median over its
  chambers that are not sparse drawn as a line and named in the title (one chamber's slope over a
  short split is noisy). On the identity line the mean cell size held steady; above it cells
  divided faster than they grew, below it they grew without dividing.

Both agreement checks draw every chamber of the sidebar's split and positions, as the stage did:
none is left out by the gate, and a chamber below `growth_analysis.min_cells_per_frame` is drawn
hollow (its mean is not a replicate, so its gap is shown but is not a finding).

#### `explore.py`: growth vs distance from the opening

The **Depth** tab reads `growth_depth_analysis`'s two tables for the sidebar's scope and split
(`<scope>/depth_analysis/[<split>/]`, [[Analysis Chamber Depth]]). Depth is the distance from the
chamber opening in µm, zero at the opening and the deep edge at the closed end, anchored on
`chamber.chamber_depth_microns` as in the stage's figures (the axis names that value).

- **Correlation per chamber**: the stage's `correlation` (Pearson or Spearman, the tab's own
  picker), one point per position × cell type against the level, with its track-clustered
  `correlation_p` and `correlation_p_method` in the tooltip and the table below, as written. On a
  numeric level a line joins the mean over chambers with a 95% CI (t on n − 1), as on the stage's
  `depth_*_correlation_vs_<axis>` figure; on a categorical level there is no line, only the points.
  Each cell type has its colour; on a plate mixing orientations each (channel, cell type) group is
  named and coloured by its cell type (`Auxotroph (GFP)`), as on *Growth over time*.
- **Profile along the chamber**: the mean growth per depth bin over a level's positions with a 95%
  CI (none on a bin resting on one position), a panel per cell type, a colour per level (the tab's
  *Levels* picker), and each position's own profile faintly behind it (*Show each position*).

A position × cell type the sidebar's gate leaves out (sparse, coupled to a sparse partner, or
declared excluded; the stage decides it from the whole chamber's `cells_per_frame_median`) leaves
both means, as it leaves the stage's per-level figures: its point is drawn hollow, its profile
dashed, and it is named under the charts. The table keeps every chamber, as the stage's CSV does.
Neither view is adjusted for local density or for where the partner sits; the `depth_um` term of
`partner_effect` is the adjusted reading.

#### `explore.py`: the density- and depth-adjusted partner effect

The **Partner Effect** tab reads `growth_radius_analysis`'s
`whole_chamber/radius_analysis/partner_effect_<R>um_whole_chamber.csv` (one table per configured
distance; [[Analysis Growth Analysis]] → *Related output* has the model and every column). Each row
is one fit, per split, cell type and level, of

```
growth = b0[chamber] + b_partner·partner_fraction_<R>um + b_own·own_fraction_<R>um + b_depth·depth_um
```

over every sliding window of the whole chamber, with an intercept per chamber and standard errors
clustered by track. The tab shows the sidebar's split (the table keeps the split as a column,
spelled as tracking spells it; the tab matches it to the sidebar's token) and the sidebar's cell
types; it is the whole chamber's whatever the sidebar's scope, and the sidebar's positions do not
narrow it, since each fit pools its level's chambers.

- **The chart**: one point per level for the term the tab's *Term* picker chooses, a panel per cell
  type, each panel on its own y-scale (compare sign and trend across panels, not height), coloured
  by its cell type, a mixed plate's (channel, cell type) group included. The
  *Partner and own fraction within* picker chooses the distance's table; the discs are nested (a
  partner within 5 µm is also within 15 µm), so the distances are never put on one axis. Levels
  are the `level` labels the stage wrote, in its order, under the table's `axis_factor` (*All
  positions* on an experiment with no grouping factor), and no line joins them: the axis may be
  categorical.
- **Bars as written**: `b_partner` carries the stage's 95% CI (`ci95_lo`, `ci95_hi`); `b_own` and
  `b_depth` carry ± 1 SE, labelled so, because the stage writes no interval for them. Units:
  h⁻¹ per 0.1 partner or own-strain fraction, h⁻¹ per 10 µm from the opening.
- **`level_applies`** is shown above the chart in its three states: `1` (a declared dose split),
  `0` (not one, so the levels name groups of positions here) or blank (unknown:
  `analysis.factors.dose_splits` was not declared when the stage ran). Nothing is shown on an
  experiment with no grouping factor.
- **Named under the chart**: a group the stage could not fit (NaN estimates, with its `n`), a group
  whose interval is iid (`se_method` = `chamber_fixed_effects_iid`, too narrow), a cell type × level
  with no row at all, and the chambers the sidebar's sparse / coupled / declared gate leaves out of
  these fits (the stage applies the same rule; its record keeps only a hash of the threshold, so a
  table written under another one differs). Each row's `n_positions` is the chambers in its fit. A
  point is drawn hollow where `vif_unreliable` is 1: quote only its sign.

The table below the chart is the selected split's rows at that distance, every column as written.
`partner_significant` = 1 means only that the 95% CI excludes zero; the level is assigned by
position, so one experiment's comparison between levels is descriptive.

#### `unified_explore.py`: growth rate over time

The growth-rate CSV reader has the same **Growth over time** tab, read from
`unified_growth_time.parquet`, which `friendchip aggregate` writes beside
`unified_growth_data.csv`: the whole chamber's per-position mean growth rate per frame of every
member, with the same clock. The configuration, cell types, split and metric are the sidebar's,
and the panel draws only under the whole-chamber scope. Axis, stitching, gaps, bands and pooling
are as in the study explorer; the acquisitions are the replicates. It keeps exactly the
acquisition × position × channel × split rows the Growth tab keeps (data quality, sparse, coupled,
declared), by joining on the gated growth rows, and the same splits: the aggregate drops a split
not every member has from both files. Where each acquisition's splits begin, for the late-start
check, comes from the rows data quality keeps, before the sparse, coupled and declared gates, as in
the study explorer: a first split those gates emptied does not make an acquisition a late starter.
A position with no recorded frame times, whose member's `growth_analysis.time_between_images_min`
is not a number of minutes above zero, has no hours: an hours axis leaves it off and names it
under the chart by acquisition and position, and the **Frame** axis draws it. An aggregate built before the file existed says so and asks
for `friendchip aggregate` again; nothing needs re-running.

#### Replicates analysed with different parameters are named

`study_explore.py` also says when the replicates a panel pools were **not analysed alike**. `experiments.analysis_params_sha256` is a digest of the analysis choices (the same
sections as `params_sha256`) that leaves out what describes one acquisition: the split timeline, the
declared exclusions, the factor binding (`group_by` / `dose`), the file's pixel calibration, the
last analysed frame of `lineage_selection` and the declared experiment type. Under the Growth,
Partner-fraction, Depth, Cell size, Growth-over-time, Interaction-range and Interface panels (every panel that averages replicates),
beside the left-out note where the panel has one, a warning callout names, per strain
pair, which acquisitions carry which digest (folded into *Which acquisitions differ*); replicates
are compared within a pair, over the acquisitions with rows in the chosen **Split**, never pooled
across splits. The headline says "Replicates" rather than "Pooled replicates" when the compare key is
`replicate`, because nothing is pooled then. A shared digest means the same analysis settings, not the same
frame windows (the split timeline is the scientist's call). It **shows** the disagreement and drops nothing, and it does not say which setting
differs: diff the members' `friendchip_config.json`. The dose-response fits (Growth model) do not
carry it: they draw one point per acquisition and average nothing. A warehouse built before the column is told, once
(Growth panel), that the check needs `friendchip growth-database` to be re-run.

#### An earlier run's split outputs the warehouse left out are named

While an experiment declares splits, `friendchip growth-database` reads a measure file only from a
declared split's folder, and leaves out the flat files an unsplit run left at an analysis
directory's root, the folder of a split the config no longer declares, and a table's rows of such a
split (see [[Command growth-database]] → *Only the declared splits are read*). It records them in
`experiments.stale_split_outputs`. `study_explore.py`'s **Overview** tab lists them, one row per
acquisition and left-out output (a body table's rows as `<table> (rows of split <label>)`), and a
warning in the sidebar, seen from every tab, says how many acquisitions have any. None of them is
in any panel: delete the folders, or re-run the analysis that wrote the table, then rebuild the
database. A warehouse built before the column is told, on the Overview tab, that it may have read
those outputs as rows and needs `friendchip growth-database` to be re-run.

#### What the explorers refuse to claim

A reader's job is to *show* the runner's verdict, never to re-derive it or quietly drop it. Seven
rules:

- **A refused fit is shown as refused, never as a measurement.** `interaction_model` keeps a
  finite ℓ_s beside `identifiable = 0` when a flat signal railed the length to a bound. The ℓ_s
  panels (`explore.py`'s Interaction Model tab, `study_explore.py`'s Interaction model tab) draw
  such a fit **hollow and unconnected** (the runner's own convention) and count it in a note,
  because "ℓ_s could not be measured here" is a finding; they never filter on "the value is not
  null". A Greulich fit that `growth_model` (or the notebook's own fit) marks `refused`,
  `skipped` or `fit failed` gets **no curve**: `explore.py` and `unified_explore.py` keep it in the
  fit table with its status, and `study_explore.py` counts the refused and skipped stored fits
  it left out in a note under the chart. An `unconstrained` fit keeps its curve, drawn like a
  `fit ok` one, as the runner's own figure does; its status says why it is unconstrained.
  `unified_explore.py`'s dose-fit panel draws each fit's parameters in a box of its own, in a
  grid under the chart, so none covers another or a point. An unconstrained fit's box has a
  dashed edge and ends in the line the runner's figure prints, `IC50* not constrained:` and the
  cause.

- **The Greulich guards are the runner's.** The templates cannot import FriendChip, so the model
  is copied into each of them — and it must behave identically, including refusing a **non-monotone**
  dose response. An interaction between strains can make a dose response rise again, so forcing a
  monotone inhibition model through it reports an IC50 for an effect running the other way. `GreulichParityTests` runs each copy against
  the runner on inputs that separate the behaviours.
  The weights are the runner's too: `explore.py` fits the same per-level points as
  `growth_model` on one experiment (the mean of each row's ratio to the dose-0 mean; with no dose
  bound apart from the grouping axis, its level 0), one curve per group as the runner groups
  (on a plate mixing orientations, per channel and cell type), weighted by
  their across-position SEM, with the baseline's own spread propagated, so its IC50 ± equals the
  runner's `greulich_model_results_*.csv` on the same rows. The covariance is the runner's as well: the SEMs are taken as known
  (`absolute_sigma`), and an unweighted fit leaves the dose-0 anchor out of the degrees of
  freedom, so the IC50 ± and the `unconstrained` verdict match. The notebooks show
  the standard error, not the runner's profile-likelihood 95% interval.

- **Potency is the half-inhibition dose, with its own flag.** `IC50` in every Greulich table is the
  model's concentration scale IC50\*, equal to the dose that halves growth only at ρ = 1, so the
  notebooks read potency from `half_inhibition_dose` (see [[Analysis Growth Model]] → *How to
  interpret*). `explore.py` lists it first in its fit table, and `unified_explore.py` first in its fit
  table and in each fit's on-chart label. Both compute
  `half_inhibition_dose_extrapolated` as `growth_model` writes it: **true** past the highest
  level tested, blank when the curve never halves within 10× the top dose (the half dose is then
  blank too). The fit status names which number is past the top dose — the half dose can be while
  IC50\* is not. `study_explore.py` plots each acquisition's stored half dose, **hollow** where
  `growth_model` flagged it past the top dose; a fit from before the flag existed is counted as *not
  recorded*, never as within. On that panel hollow means *past the top dose*, not *refused*: a
  refused fit's half dose is a diagnostic, so it is left off the chart, counted in a note and kept in
  the table. An experiment `growth_model` fitted once per level of a grouping factor apart from the
  dose (a medium beside the drug) has a stored fit per level: its half doses sit side by side
  within the acquisition, each level named `<factor>: <level>` once above its highest point, its curves take a dash
  per level, and the table and tooltips name the level the same way. An acquisition on one level of
  that factor is fitted once, with no level, and named by its one level, as its curve is; a fit with
  no level beside levelled ones reads `not grouped`, or `level unknown (not in the Growth panel)`
  when the Growth panel does not draw its acquisition (its rates are blank for the chosen metric, the
  gates leave out all its chambers, or it has no rows at the chosen radius): that panel is where the
  one level is read.

- **Units are never implied by a toggle.** The Greulich curve is fitted to growth ÷ that curve's
  own dose-0 mean (its channel's, or its channel's within one grouping level where the experiment
  varies a factor beside the dose), so on a raw-rate axis it is rescaled by that baseline rather than layered
  dimensionless; and a canvas trace with no usable baseline keeps its raw values *and* says so,
  on its own axis, instead of being labelled "normalised" with the rest.

- **Only a positive baseline divides.** Every normalise in the three explorers divides by a
  zero-level mean: the dose-0 mean where the view is drawn on the dose, the grouping level 0's
  where no dose is bound apart from the grouping axis (and on `explore.py`'s ridgeline, which is
  drawn by grouping level); and only when it is finite and strictly positive, the rule the stages apply: the signed
  all-windows rate can average below zero, and dividing by a negative mean reverses the order of
  the levels. In `unified_explore.py` the normalise toggle and the notebook's Greulich fit each
  divide by the dose-0 mean, and name every condition, acquisition and cell type they left out,
  with that mean, in a warning above the chart and leave it out of the normalised view or the fit. In
  `study_explore.py` the Growth panel's normalise names each replicate it left out the same way,
  and on the canvas such a trace keeps its raw values, as one with no dose-0 value does.

- **A level is a level OF something.** Two configurations varying different factors can both spell
  their levels `0` and `5`; they are not at the same coordinate. The study explorer carries the
  bound factor (`experiments.group_by_factor`) through every mean, names it on the axis, and draws
  a mixed selection per level rather than on a shared numeric axis.

- **The organism comes from the sample sheet.** `channel_organisms` in the warehouse says which
  strain is on which channel, per acquisition. It is not inferred from the pairing folder's name:
  GFP can carry one strain in one pair and a different strain in another, so the
  same channel's dose response can differ between pairings. A database from an older FriendChip version, or an experiment
  whose sheet does not say, shows `<channel> (unknown strain)` on a fluorescence channel (a
  label-free one, DIC or Brightfield, keeps its name) — rebuild it to get the names.

Two smaller ones in the same spirit: the **root scope** of an unsplit experiment is a selectable
option with a real `is null` predicate (not the display string `(unsplit)`, which matches no row),
and the level-0-**normalised** significance tables are tagged with their own split *plus* a
`raw`/`normalised` variant selector, so `significance/starved/normalized/` and
`significance/starveddrug/normalized/` do not collapse into one fictitious split called
`normalized`, pooling two sequential media switches.

**One analysis scope at a time**. `explore.py` and `unified_explore.py` carry an
*Analysis scope* selector beside *Split*: the whole chamber, or each interface scope the
experiment's (or the aggregate's) `growth_analysis` wrote — read off `growth_scopes.json` / the
aggregate's `scope` column. `interface_<R>um` is labelled "interface R µm" (the
auxotroph within R µm of the prototroph, the prototroph over the whole chamber; the default);
`interface_both_<R>um` "interface R µm, both strains". The growth, dose–response and significance views read that scope's
tables; scopes are never pooled, like splits. In `explore.py` the radius, partner-effect,
single-cell, interaction-model, lineage-selection and data-quality tabs are whole-chamber analyses
and ignore it (the sidebar says so).
Like every stage, no tab reads an analysis directory (`significance/`, `data_quality/`, …) that an
older FriendChip version left at the `Growth_rates_analysis/` root before scopes: such a tab
shows its empty state until the stage is re-run. Nor is a root `growth_data.csv` read: on a tree
analysed before scopes, the sidebar says so and asks for `friendchip reanalyse --config <config>`,
and the growth views stay empty until it is re-analysed.

**Interface rows come from the scopes**. The *Cells within*
control offers each distance a member's interface scopes cover, read from the warehouse's `growth_data` rows; *Restrict which cell types* offers *Both cell types
at the interface* (the `interface_both_<R>um` rows) and *Prototroph whole chamber + auxotroph at the
interface* (the default `interface_<R>um` rows: the prototroph's whole-chamber rows against the
auxotroph's interface rows, token `chamber_<prototroph channel>_interface_<auxotroph channel>`),
the latter only where the sample sheet names the roles. The labels name roles, so a
reversed pair (prototroph on mCherry) is the same option as the usual one. A database from an older FriendChip version, without
scopes, still shows its legacy interface table.

### The grouping axis

The explorers group by whatever factor is bound to `analysis.factors.group_by` — see
[[Experiment Factors]] — but each reads it from its own artifact. `explore.py` reads it from
`Growth_rates_analysis/factors.json` and joins the per-position levels from `factors.csv`, both
written by `growth_analysis`; an experiment that predates those files falls back to
`cm_concentrations.csv`, labelled in the default `Cm` factor's unit, **µM**, as every
runner figure drawn from the same data is. A unit the factor profile declares (`Cm_mM`) is honoured rather than overwritten.
`unified_explore.py` reads each member's `factors.json` (found from the aggregate's `source_file`)
for the axis and its declared level order, and takes each row's level from the aggregate's own
level column. When members are bound to different factors it draws against the first factor by name
alone and warns that the members bound to another drop out. `study_explore.py`
reads the bound factor from the warehouse (`experiments.group_by_factor`) and the level from each
row, and its Growth panel draws against the dose (below).

`explore.py`'s **Overview** tab names the resolved axis, whether it is numeric or categorical, and repeats
any factor warnings (an unbound role, an ambiguous `auto`, a constant axis) — those otherwise
appear only in the `growth_analysis` log. `unified_explore.py`'s Overview names the axis and
whether it is numeric too, but warns only about the members together (bound to different factors,
or an `axis_factor` column that disagrees with their `factors.json`); it does not repeat a
member's own factor warnings. `study_explore.py`'s Overview names no axis.

`unified_explore.py` also names the **dose**: the members' `analysis.factors.dose` binding, which
`friendchip aggregate` writes as `dose` / `dose_factor` beside the grouping axis and which need not
be the same factor. Its Greulich panel and its *Normalize to matched zero-dose condition* toggle
read the dose, as `growth-model` does on a study, so a study grouped by medium with a numeric
antibiotic dose is fitted against the antibiotic, and its x axis is titled with it. The fit is
per **cell type**, as `growth-model` fits a study: a member imaged the other way round (its
prototroph on mCherry where the others' is on GFP) pools its prototroph with the others'
prototrophs, each acquisition normalised to its own dose-0 mean, and the fit table lists the
strains each cell type pooled. Where the members group by another factor than the dose and the
scope holds more than one of its levels (a medium beside an antibiotic), the fit is per (cell
type, level), as `growth-model` fits that study: each curve named `Prototroph [Medium: M9]`, in its
cell type's colour, a line style and marker per level, and none across the levels; a row with no
level is the runner's refusal, said on the panel. An aggregate written before the identity columns is fitted per
channel, as the stage does. Where
`growth-model` would not fit the study (members binding different dose factors, a member binding
no dose, a position with no dose level, a dose that is not numeric with a zero), the Overview and
the panel give the same reason and no fit is drawn. An aggregate written before the two columns
is read the old way, its grouping axis fitted as the dose, and both say so: re-run
`friendchip aggregate`. The dose is decided on the selected scope's rows
past the data-quality and sparse-cell gates, as `growth-model` decides it, so an acquisition or
chamber those gates leave out does not count towards it.

`study_explore.py`'s **Growth** panel reads the dose too: the warehouse's
`experiments.dose_factor` and each position's level of it. Where the selected acquisitions bind
one dose, the x axis is that dose, titled with its factor, and the stored Greulich curves run over
it. An acquisition that also groups by another factor (a medium, an inducer) draws one line per
level, dashed and named `<factor>: <level>`, and normalising divides each line by its own dose-0
mean. `growth-model` fits one curve per level only where an experiment has more than one, so an
acquisition on one level (a single medium) stores its curve with no level; the curve is named by
that one level, the level its points are drawn within, and a stored curve with no level over an
acquisition showing several levels reads `not grouped`. Where no selected acquisition binds a dose,
the axis is the grouping level as before. Where the selection's doses cannot share one axis
(acquisitions binding different dose factors, one binding none, a position with no dose level, a
dose that is not numeric with a zero), the panel says why, draws the grouping levels by name, and neither normalises nor draws a curve. A database
built before `experiments.dose_factor` draws the grouping level as the dose and says so.

Its **Canvas** reaches past the selection, so it puts each acquisition on its own dose by the same
rule: a grouping level apart from the dose is a trace of its own, its name ending in
`<factor>: <level>`, normalised by its own dose-0 mean, and the x axis is titled with the dose's
factor. An acquisition whose dose cannot be drawn keeps its grouping level and its raw values;
one with no grouping level either (or that binds neither a dose nor a grouping level) has no x to
be drawn on, so it is offered no trace and is named, with the reason, above the trace picker.
Pinned traces that do not share one dose factor are drawn by level, each tick naming its factor,
and the canvas says why above the chart.

A **categorical** axis (a medium, a strain pairing) is a first-class case, not a degraded one:

| still works | skipped, with a stated reason |
|---|---|
| Ridgelines per level, per-level tables, the box/line views, per-level summaries, the radius sweep split by level, single-cell / interaction-model / lineage-selection per-level curves | The Greulich dose–response fit, "normalise to zero dose", and the IC50 |

The reason is the same one the runners apply: an IC50 fitted through level names is not a weaker
measurement, it is a meaningless one. In `unified_explore.py` the right-hand column follows the
members' dose rather than the grouping axis (above), so a categorical grouping axis with a numeric
dose keeps them. The affected toggles are disabled (per-experiment notebook)
or become a no-op with a note (cross-experiment notebook, whose axis is only known after the file
loads). In `explore.py` and `unified_explore.py` the level order on a categorical x-axis follows
the factor's declared level order, not alphabetical; `study_explore.py` has no declared order and
sorts level names alphabetically. In all three, long level names wrap on the `" + "` pack separator — a strain pairing runs to
~44 characters, and truncating it removes exactly the part that distinguishes the levels.

The notebooks also read the **split layout** (`<analysis>/<split>/<name>_<split>.csv`) for the
split-aware analyses — `single_cell`, `lineage_selection`, `interaction_model` — concatenating the
splits with a `split` column. A multi-split experiment writes no flat copy of those tables, so
without this they would be missing.

### Every figure: a font slider and downloads

Under every figure in all three explorers sits a row with its own **Font size (%)** slider
(50–200 %, step 5) and its downloads. The slider rescales that figure's axis, title, legend,
facet-header and text sizes and nothing else, so a figure can be made legible on a slide without
touching its data or the other figures. The downloads are drawn only when clicked:

| Button | What you get |
|---|---|
| PNG | the figure at twice its screen pixels |
| SVG, PDF | vector copies for a paper or a poster |
| HTML | a stand-alone interactive page (tooltips, zoom) that works offline |
| Vega-Lite | the figure's spec, data included, to open in the Vega editor or re-render |
| Data | the table(s) behind the figure: one CSV, or a zip when the figure draws several |

PNG, SVG, PDF and HTML are drawn by `vl-convert-python`, which each notebook's header lists, so
`--sandbox` installs it. A marimo without it still offers Vega-Lite and Data, and the row says what is
missing. A figure that fills the page width is exported 900 px wide. The menu at the figure's own
top-right corner (marimo's) offers PNG and SVG too, at screen size.

The 3D view in `study_explore.py` is drawn with plotly: its row offers HTML, the plotly JSON and the
data, and the camera button on the figure saves a PNG.

## For maintainers

**Keep at least one machine without the extras.** `--sandbox` is the only path that proves the PEP
723 headers are complete — on a machine where the libraries are already in the tool environment, a
missing header entry is invisible, because the import resolves anyway. A deliberately minimal
marimo install (marimo's own extras only, none of FriendChip's) is therefore the test bed that
catches a header that has drifted from the imports.

**Import a package at the top of a cell, never inside a function.** marimo's prompt lists only what
it sees a cell import, and names the package after the module. One that a single tab needs goes
under a guard, with a row in that template's `OPTIONAL_PACKAGES`, which also gives the real package
name where it differs (`vl_convert` is `vl-convert-python`). `EveryPackageIsAskedForTests` holds the
prompt to the header.

**A widget is created in one cell and read in another.** marimo forbids reading a UIElement's
`.value` in the cell that created it, and `mo.lazy` does not exempt it — a tab that built its frame player and read it one line later
would fail to open whenever masks were present, and the player would be inert regardless (nothing
downstream for marimo to re-run). A helper *exported* to other cells may read `.value`, which is how the shared sidebar
controls work. `UIElementValueIsReadInAnotherCellTests` holds the distinction.
