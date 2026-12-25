# Command: `explore`

Install the interactive **marimo notebook** of one experiment, and print the command that opens it. The
notebook draws the tables of the batch analysis as figures you can filter: growth distributions, dose
response, single tracks, depth, partner effect and single-cell physiology.

```bash
pixi run -e bioio friendchip explore --config <exp>/friendchip_config.json
pixi run -e bioio friendchip explore --source-dir /path/to/experiment
```

Runs in **`bioio`** to install the notebook. The notebook itself opens with a marimo you install once
(*Installing marimo* below).

## When to use it

- You want to look through one experiment's results without opening each PNG.
- You updated FriendChip and want the new notebook in an existing experiment.
- To look across experiments, open `unified_explore.py`, installed by [[Command aggregate]], or
  `study_explore.py`, installed by [[Command growth-database]] (*The three explorers* below).

You often have `explore.py` already: every full `growth_analysis` run installs it.

## Do this

1. Install marimo once: run `bash install.sh --with-notebooks`, or the command under *Installing marimo*
   below. A marimo you already have also works (*Your own marimo* below).
2. Install or refresh the notebook in the experiment directory:

   ```bash
   pixi run -e bioio friendchip explore --config <exp>/friendchip_config.json
   ```

3. Run the command it prints, in the editor or in app view:

   ```bash
   marimo edit --sandbox '<exp>/explore.py'    # editor: cells, code, the app-view toggle
   marimo run  --sandbox '<exp>/explore.py'    # app view: controls and panels only
   ```

4. In the sidebar, pick the **Split** first, then the analysis scope, the positions, the cell types and the
   growth metric. Each tab draws that selection, and names what it left out and why.
5. **Keep your own edits in a copy under another name.** The next full `growth_analysis` run replaces
   `explore.py` without a backup.

If a notebook looks unchanged after an update, run all its cells, or open it with `marimo run`.

## Next step

Read what a tab draws on its analysis's page: [[Analysis Growth Analysis]] for the growth table,
[[Analysis Growth Model]] for the dose-response fit, [[Analysis Data Quality]] for the Data Quality tab. To
compare experiments, build a study ([[Command study]]) and open its explorer.

## Reference

### Installing marimo

marimo is **not** a FriendChip dependency, and there is no `marimo` Pixi environment. Install it as a tool of
your own user, with the libraries the notebooks import:

```bash
uv tool install 'marimo[recommended,lsp,mcp]' --python 3.14 \
  --with ty --with vegafusion --with vl-convert-python \
  --with numpy --with scipy --with pillow --with plotly --with tifffile --with wigglystuff
```

`bash install.sh --with-notebooks` runs the same command, and installs uv first if it is missing. For a piped
`curl | bash`, set `FRIENDCHIP_WITH_NOTEBOOKS=1`. Without the flag, the installer offers marimo on a terminal
when it finds none.

| Part | What it brings |
|---|---|
| `recommended` | polars, altair, nbformat, ruff, and what marimo's SQL cells (duckdb, sqlglot), `--sandbox` (uv) and AI features (pydantic-ai-slim) need |
| `lsp`, `mcp` | The editor's language server, and marimo's MCP server |
| `ty`, `vegafusion` | A type checker for the editor, and a rendering backend for the charts |
| the other `--with` libraries | What the notebooks import |

Then open a notebook with `marimo edit '<exp>/explore.py'`.

**To add a package later, repeat the whole command with the package added.** `uv tool install` replaces the
set of packages; it does not merge. Your present set is in
`~/.local/share/uv/tools/marimo/uv-receipt.toml`. `uv tool upgrade marimo` keeps the set.

#### Your own marimo

Any marimo opens the notebooks. Run all cells: if a package is missing, marimo opens a *Missing packages*
prompt. Press *Install*, and the cells run again afterwards. The packages go into that marimo's own
environment.

- **Choose `uv` in the list beside *Install* if marimo came from `uv tool install`.** The default `pip` fails
  there with `No module named pip`, and `pixi` fails too. marimo does not offer a package again after a
  failed try: restart marimo, then choose `uv`.
- If the notebook's sidebar covers the prompt, fold the sidebar with its arrow.
- `uv tool upgrade marimo` removes packages added through the prompt. Accept the prompt again, or install them
  with the command above.
- The app view (`marimo run`) cannot install anything. Open the notebook once in the editor first, or use
  `--sandbox`.
- With `--with-notebooks`, the installer does not change a marimo of your own. It prints the `--sandbox`
  command, and the one command that adds the missing libraries and keeps your set.

| Missing library | What you lose |
|---|---|
| `numpy`, `polars`, `altair`, `scipy` (and `duckdb` for `study_explore.py`) | Every tab |
| `tifffile`, `pillow`, `wigglystuff` | The Spatial tab of `explore.py` |
| `plotly` | The 3D view of `study_explore.py` |
| `vl-convert-python` | The PNG, SVG, PDF and HTML downloads |

#### Alternative: `--sandbox`, no extra install

`marimo edit --sandbox '<exp>/explore.py'` builds a throwaway environment from the list of libraries in the
notebook's own header, whatever your marimo holds. The first run downloads every library, and later runs use
uv's cache. `friendchip explore` prints this form.

### Flags

| Flag | Type | What it does |
|---|---|---|
| `--config <path>` | path | The experiment's config. The notebook goes into its `source_directory`. |
| `--source-dir <path>` | path | The experiment directory. Wins over `--config`. |

Pass one of the two. With neither, the command looks for `friendchip_config.json` in the FriendChip folder,
because `pixi run` runs there. It exits 1 with *source_directory not found* when no directory is named, and
with *Could not copy notebook template* when the directory does not exist.

### When a notebook is replaced

**Installing overwrites the notebook already there, without a backup.**

| Notebook | Replaced by |
|---|---|
| `explore.py` | `friendchip explore`, and every `growth_analysis` run without `--test` that analysed at least one position |
| `unified_explore.py` | `friendchip aggregate` |
| `study_explore.py` | `friendchip growth-database` |

### Opening a notebook

- **`marimo edit`** opens the editor and **`marimo run`** the app view, which shows no code. The command
  decides, not the file.
- **Over SSH** (`SSH_CONNECTION` or `SSH_CLIENT` set) the printed command adds `--host 0.0.0.0` and an
  `http://<server>:<port>` hint. Open that address in your laptop's browser; no port forwarding is needed. The
  access token in the address marimo prints still protects the notebook.
- **Another directory**: the path field starts at `"."`, the notebook's own directory. A relative path is
  read from there, not from the shell's directory. You can also pass one at launch, as in
  `-- --experiment ../another_experiment`.
- **An old figure after an update**: with `auto_instantiate = false` in `~/.config/marimo/marimo.toml`,
  `marimo edit` shows the outputs it saved last time (under `__marimo__/session/`). Run all cells.

### The three explorers

| Notebook | Installed by | Where | Reads | Covers |
|---|---|---|---|---|
| `explore.py` | `growth_analysis`, `friendchip explore` | The experiment directory | Every table under `Growth_rates_analysis/` | One experiment: positions, tracks, cells |
| `unified_explore.py` | `friendchip aggregate` with `--base-dir` or `--study` | That directory | `unified_growth_data.csv` and `unified_growth_time.parquet`: growth rates only | One study, one configuration at a time |
| `study_explore.py` | `friendchip growth-database` | Beside the database | `growth_database.duckdb`: every analysis | One study or more, across acquisitions |

All three share one layout: a **sidebar** of shared controls, beside **one tab per panel**.

- The sidebar says what the notebook reads, then gives the path field and a status line.
- **Who** picks the experiments, positions, replicates and cell types. **What** picks the split, the growth
  metric and the display options.
- A control that belongs to one panel stays with the panel. The open tab stays open when a control changes.

#### One split at a time

Splits are successive media, and the notebooks never pool them. The **Split** control opens on the first
declared dose split (`analysis.factors.dose_splits`), else on the first split. It lists the names the tables
carry, such as `starveddrug`.

In `explore.py` the list ends with `(unsplit)`. It shows the files an unsplit run left from before splits were
declared. Under a split, a panel with only such files, or with files for other splits, says so and names the
stage to re-run.

#### One analysis scope at a time

`explore.py` and `unified_explore.py` have an **Analysis scope** control: the whole chamber, or each interface
scope `growth_analysis` wrote. Scopes are never pooled.

| Label | Scope | Cells |
|---|---|---|
| interface R µm | `interface_<R>um` | The auxotroph within R µm of the prototroph, and the prototroph over the whole chamber |
| interface R µm, both strains | `interface_both_<R>um` | Both strains within R µm of the partner |

The cell-number rate and the biomass-weighted rate of the whole channel need every cell, so they exist for the whole
chamber only. At an interface, the study notebooks say so.

`study_explore.py` has **Cells within** for the distance. **Restrict which cell types** then offers *Both cell
types at the interface* or *Prototroph whole chamber + auxotroph at the interface*. The second is there only
where the sample sheet names the roles. It reads each position's own roles, so a plate that mixes orientations is
drawn with the others. A position whose roles are unknown stays out of it, and the page names it. A database with
no `cell_identity` table holds one role per channel, so it leaves a plate that mixes orientations out whole. The
note then names the acquisition, and says that it cannot tell such a plate from one whose sheet declares no
prototroph and auxotroph.

#### A chamber too sparse to be a replicate is left out, and named

The notebooks leave the same chambers out of their level statistics as the analyses do:

| Gate | What leaves |
|---|---|
| Sparse | A position and channel with a median below `growth_analysis.min_cells_per_frame` cells per frame (default 20; `0` turns the gate off). A chamber with no count stays. |
| Coupled | Both strains of a prototroph and auxotroph pair, in a dose split, when either is below that threshold ([[Analysis Growth Analysis]] → *A pair leaves together*). |
| Declared | A position in `growth_analysis.excluded_positions`, with its reason ([[Analysis Growth Analysis]] → *A position you exclude*). |
| Data quality | In the two study notebooks, an acquisition whose `dq_trustworthy` is false. One with no verdict stays. |

| Notebook | Which threshold | Where the gates apply | Where the left-out chambers are named |
|---|---|---|---|
| `explore.py` | The experiment's own | The Growth Rate Distributions and Dose–response tabs. *Growth over time*, *Rate agreement*, *Depth* and *Partner Effect* state their own rule. | Sidebar |
| `unified_explore.py` | 20, as an aggregate has no single config | Every view | Sidebar |
| `study_explore.py` | Each experiment's own (`below_min_cells` in the database) | Every panel with one row per chamber. The depth profile is stored per level, and its panel says that the gate does not apply. | Under each panel. *Which, and why* lists the reasons. |

In the list of `study_explore.py`, **Partner below the gate** holds chambers that left for their partner's
count. Their own counts are above the threshold.

A warning says when a gate could not run:

| Warning | Cause |
|---|---|
| *Sparse-channel gate not applied* | The table has no cell counts. |
| *Coupled gate not applied* | `explore.py`: the experiment has a pair, but `analysis.factors.dose_splits` is not declared. The study notebooks: the aggregate or database is too old (*Edge cases* below). |
| `growth_analysis.excluded_positions` is unreadable | `explore.py` then uses the flags in the growth table. |

#### The grouping axis

Each notebook groups by the factor the analysis used (`analysis.factors.group_by`, [[Experiment Factors]]).
The dose (`analysis.factors.dose`) can be another factor, such as an antibiotic beside a medium. The growth
panels then draw growth against the dose, with one curve per level of the grouping factor.

- `explore.py`'s Overview names the axis, says whether it is numeric, and repeats the factor warnings of
  `growth_analysis`. `unified_explore.py`'s Overview warns when members disagree about the factor.
- Level names are ordered as the factor declares them. `study_explore.py` orders them alphabetically.
- A numeric level is written as in the analyses' figures: a stored `12.0` reads `12`, in every tab. Only the SQL tab
  of `study_explore.py` shows the stored text.
- Two configurations that vary different factors can both have a level `5`. `study_explore.py` draws them as
  separate levels, with the factor's name.

A **categorical** axis (a medium, a strain pairing) has no zero and no slope:

| Still drawn | Not drawn, with the reason |
|---|---|
| Distributions, level means, tables and every per-level curve | The dose-response fit, normalising to dose 0, the IC50 and Dunnett's test |

Where a separate numeric dose is set, the dose-response fit and the normalising follow that dose, also beside a
categorical grouping factor. The Statistics tab's Dunnett plot follows the grouping factor.

#### Normalising to dose 0

Each normalise switch divides by the mean at dose 0, within one cell type and one level of any other factor.
With no separate dose, dose 0 is level 0 of the grouping factor. A switch divides only when that mean is finite and above zero: a signed rate can average below zero, and dividing by
a negative mean reverses the order of the doses. Where the mean is not usable, the page names the group and
the mean:

| Where | What happens to the group |
|---|---|
| Dose–response (`explore.py`), Growth (`unified_explore.py`, `study_explore.py`) | Left out of the normalised view |
| Ridgeline (`explore.py`), the canvas (`study_explore.py`) | Drawn with its raw values, and said so |
| Every fit made in a notebook | Not fitted |

#### Fits and verdicts

The notebooks show each analysis's verdict and do not replace it. The fits `explore.py` and
`unified_explore.py` make use `growth_model`'s own method, weights and refusals.

- **A dose fit marked `refused`, `skipped` or `fit failed` has no curve.** Its status stays in the fit table.
  `study_explore.py` counts the refused and skipped ones under the chart.
- **An `unconstrained` fit keeps its curve**, drawn like a `fit ok` one. Its status says what is unconstrained.
- **Read potency from the half-inhibition dose** (`half_inhibition_dose`), not from `IC50`. `IC50` is the
  model's concentration scale, and equals the half-inhibition dose only at ρ = 1 ([[Analysis Growth Model]] →
  *How to interpret*).
- `half_inhibition_dose_extrapolated` is true when the half dose lies past the highest dose tested. The half
  dose is blank when the curve never halves within 10× the top dose.
- **The ± on a fit is one standard error.** `growth_model`'s own figure and table give 95% intervals.
- **A refused interaction length ℓ_s** (`identifiable = 0`) is drawn **hollow and unconnected**, and counted
  in a note. The value is a bound the fit ran into, not a length.
- The fitted curve is scaled back to raw rates when the axis shows raw rates.

#### Growth over time in all three

Each notebook has a **Growth over time** tab, drawn from the output of `growth_time_analysis`
([[Analysis Growth Over Time]]). The controls are the same:

| Control | Choices |
|---|---|
| x axis | *Real time (h since imaging began)*, the default; *Real time (h since the split's first measured frame)*; *Frame number* |
| Stitch the splits on one axis | On by default: every split on one axis, in the order acquired, each in a shaded band. Off: the sidebar's split alone. |
| Bin | 0.25, 0.5, 1 (default) or 2 h; or 1, 2, 5 or 10 (default) frames |
| Levels | The levels drawn, one panel each |

| | `explore.py` | `unified_explore.py` and `study_explore.py` |
|---|---|---|
| Scope | The sidebar's | The whole chamber only |
| Faint lines | Positions | Acquisitions |
| Bold line | The mean across a level's positions | The mean across acquisitions, after averaging each one's positions |
| Spread | ± 1 SD across positions, a spread and not a confidence interval | 95% CI across acquisitions (t on n − 1) |

How to read the chart:

- **A split keeps its own line and mean**, also when stitched. Nothing is averaged across a change of medium.
- **A line breaks where nothing was measured**: between splits, before a split's first full growth window, or
  at a frame the export skipped.
- **A bin with one position or one acquisition** shows only the faint line, and the panel counts such bins.
- **Hours** come from `Tiff/_frame_times.json`, counted from the first frame of the imaging session. A position
  without recorded times uses frame × `growth_analysis.time_between_images_min`, and is named. If that setting
  is not a number above zero, the position is left off the hours axes and named. The frame axis still draws it.
- **Hours since the split's first measured frame** need stitching off.
- **Frame numbers** are each acquisition's own. With different frame intervals, one frame number is different
  times.
- **Only three growth metrics have a time course**: all windows, positive only and, for the whole chamber, cell
  number. For another metric the panel names those it has.
- **Past 5000 points** the faint lines are left out. If the bold lines alone are too many, the panel asks for a
  coarser bin or fewer levels.

In the two study notebooks, acquisitions can differ in when a split starts:

- A mean at one time then pools acquisitions at different times in that medium. The panel names the split and
  the spread of its starts. Two splits can also overlap on the stitched axis: hover for the split's name.
- An acquisition whose imaging began in a later medium than the others' is named. On the axis of hours since
  the split's first measured frame, it keeps its faint line and stays out of the means.

#### Colours and names

A colour follows the cell type, not the fluorophore. `explore.py` takes the binding from the first of:

1. the config's preset (`growth_significance.expt_config`, then `general.experiment_type`);
2. `Growth_rates_analysis/cell_identity.json`, which `growth_analysis` wrote from the sample sheet;
3. the fluorophore's own colour. A channel name that says nothing is grey.

The sidebar names the source. It also says when the config contradicts the sample sheet (the config wins), or
holds a preset it does not know.

- **Phase beside the strains** is the chamber average, in mid grey. Where the growth table holds only Phase, it
  is the cells: it takes the Movies colour of the first selected fluorescence channel, else a soft blue.
- **A plate that mixes orientations** holds two cell types on one channel. Each is drawn apart, in its cell
  type's colour, and named by it: `Auxotroph (GFP)` in `explore.py`, `<channel>-<cell type>` in
  `study_explore.py`. Two auxotrophs there (`Auxotroph 1`, `Auxotroph 2`) are yellow and indigo, as in the
  stages' figures.
- **Chamber *k* of image PosNN** is named `PosNN-kk`. The integer `position` column and a chart's tooltip show
  its number: `Pos04-02` is 10402.

#### Every figure: a font slider and downloads

Under every figure is a **Font size (%)** slider (50–200 %, step 5) for that figure's text, and its downloads:

| Button | What you get |
|---|---|
| PNG | The figure at twice its screen pixels |
| SVG, PDF | Vector copies for a paper or a poster |
| HTML | A stand-alone interactive page that works offline |
| Vega-Lite | The figure's specification with its data, for the Vega editor |
| Data | The tables behind the figure: one CSV, or a zip of several |

A figure as wide as the page is exported 900 px wide. The 3D view of `study_explore.py` offers HTML, the plotly
JSON and the data, and its camera button saves a PNG.

### The notebook tabs

#### `explore.py`: one experiment

| Tab | What it shows |
|---|---|
| **Overview** | Counts of positions, channels, levels and growth-table rows (one per position, channel and split, not cells). The grouping axis and its warnings, the level of each position, and the config and `factors.json` as read. |
| **Growth Rate Distributions** | The spread of growth rates per level (below). |
| **Growth over time** | *Growth over time in all three* above, with three curves and `data_quality`'s marks (below). |
| **Dose–response** | The level means, and the fitted curve (below). |
| **Rate agreement** | The reported rates against the biomass-weighted and cell-number rates (below). |
| **Spatial / Timepoint** | One frame's masks, coloured by mask or by growth (below). |
| **Individual Tracks** | One track's area over time (below). |
| **Statistics** | `growth_significance`'s tables (below). |
| **Depth** | Growth against distance from the opening (below). |
| **Radius Correlation** | Growth against partner density, by radius (below). |
| **Partner Effect** | The partner's effect adjusted for density and depth (below). |
| **Single-Cell Physiology** | Six views of [[Analysis Single-Cell Physiology]] (below). |
| **Interaction Model** | ℓ_s per level, and the joint donor-emission fit (below). |
| **Lineage Selection** | Selection strength `S_KL` or the selection differential Δ⟨s⟩, per phenotype (below). |
| **Data Quality** | `data_quality`'s verdict for every split, its tables and figures, and up to 8 montage strips ([[Analysis Data Quality]]). An unsplit run beside declared splits is named `root`. |

Not every tab reads every sidebar control:

| Tab | Analysis scope | Split | Positions | Cell types | Growth metric |
|---|---|---|---|---|---|
| Overview | yes | — | — | — | — |
| Growth Rate Distributions: ridgeline | yes | yes | yes | its own picker | yes |
| Growth Rate Distributions: box per level | yes | yes | yes | yes | yes |
| Growth Rate Distributions: one position | whole chamber | yes | its own picker | — | the sliding-window rate |
| Growth over time | yes | with stitching off | yes (*One position*: its own picker) | yes | yes |
| Dose–response | yes | yes | yes | yes | yes |
| Rate agreement | yes (cell number: whole chamber) | yes | yes | every cell type | both reported rates |
| Spatial / Timepoint | — | yes | its own picker | its own picker | yes |
| Individual Tracks | — | yes | its own picker | its own picker | — |
| Statistics | yes | yes | — | — | yes |
| Depth | yes | yes | yes | yes | the stage's per-window rate |
| Radius Correlation, Interaction Model, Lineage Selection | whole chamber | yes | — | — | — |
| Partner Effect | whole chamber | yes | — | yes | the stage's per-window rate |
| Single-Cell Physiology | whole chamber (*Growth spread*: its **Cells** picker) | yes | *Growth spread* only | yes | — |
| Data Quality | — | every split | — | — | — |

The Overview's *Positions* tile counts the config's selected positions. Its other tiles count the scope's whole
table.

An empty tab usually means that its file is missing. The tabs read these, under `Growth_rates_analysis/`:

| Tab | Files |
|---|---|
| Overview, Growth Rate Distributions, Dose–response, Rate agreement | `<scope>/growth_data.csv`, with `factors.json` and `factors.csv` |
| *One position's sliding windows* | `whole_chamber/plots/[<split>/]sliding_window_distribution_whole_chamber[_<split>].csv` |
| Growth over time | `<scope>/time_analysis/[<split>/]all_positions_*.csv` |
| Statistics | `<scope>/significance/` |
| Depth | `<scope>/depth_analysis/[<split>/]` |
| Radius Correlation | `whole_chamber/radius_analysis/[<split>/]`, and `distance/<condition>/<prefix>_partner_fraction_bins*.csv` there |
| Partner Effect | `whole_chamber/radius_analysis/partner_effect_<R>um_whole_chamber.csv` |
| Single-Cell Physiology | `whole_chamber/single_cell/`; *Growth spread*: `whole_chamber/significance/` |
| Interaction Model, Lineage Selection, Data Quality | `whole_chamber/interaction_model/`, `whole_chamber/lineage_selection/`, `whole_chamber/data_quality/` |

The Spatial and Individual Tracks tabs read `Segmentation_masks/` and `Tracking/` (below).

##### Growth Rate Distributions

**View** picks one of three:

- **Ridgeline per level**, for one cell type, with the rows behind it in a table. **Row table** narrows the
  table to one level. The **Growth rate display range** slider (default −0.5 to 3.0 h⁻¹, limits −1 to 5)
  **leaves rows outside the range out** of the ridgeline and the table.
- **Box per level**: one point per chamber. The box spans the quartiles with a line at the median, and the
  whiskers reach the furthest chamber within 1.5 × the interquartile range. If some positions have a level and
  others have none, the view is refused and names them.
- **One position's sliding windows**: how many cell-frames have each growth rate, a panel per channel.
  Rates of 0 or more are in the cell type's colour, and negative ones are grey. The mean is dashed, and the
  lowest and highest rate are dotted.

##### Growth over time: the three curves

**Curve** picks what is drawn:

- **Per level**: the mean across a level's positions. Chambers the gates leave out are named and not drawn.
- **All positions pooled**: the same over every level. Keeps every chamber.
- **One position**: that position frame by frame, with no binning. The band is ± 1 SD of the frame's windows
  (`std_growth_rate`), and the number of windows (`count`) is under the chart.

With the cell-number rate, a dashed line shows the biomass-weighted rate of the whole channel (`biomass_rate`),
and one position's curve has no band.

Once the config declares splits, only their folders are read, and any in
`growth_time_analysis.selected_splits`. Other folders are named under the chart. A folder is the
split's name in lower case, with a `-` for each run of spaces or other separators: `starved Drug` is
`starved-drug/`. The files of an unsplit run are drawn only under `(unsplit)` with stitching off.

**data_quality's marks.** The tab also marks what `data_quality` recorded for the whole movie: the
`medium_switch` and `steady_state` blocks of `whole_chamber/data_quality/data_quality_verdict.json`
([[Analysis Data Quality]] says how each is judged). The marks are advisory: they move no split, window or axis.

| Mark | What was recorded |
|---|---|
| Wide grey dashed line, *declared switch* | A frame of `declared_switches`, as declared when `data_quality` ran |
| Orange line, *candidate* | An entry of `candidates`, with its `kind` shown by the dash: `disturbance_and_growth_change` solid, `disturbance_only` dash-dot, `growth_change_only` dotted |
| Thin bar above the plot, in the cell type's colour | An interval of `kind` `steady` in that cell type's `growth` panel |

- The line under the chart says whether candidates and declared switches agree (`agrees_with_declared`). Which
  declared switch a candidate is at is only in the file (`declared_switch`).
- **A steady bar does not describe the curve under it.** It was judged on the depth profile of growth over the
  whole chamber, whatever the sidebar's scope. A flat curve can have no bar, and a moving curve can have one.
- Steady intervals are recorded per level, and show only on the curves per level. In an experiment with no
  grouping factor they are recorded per position, and show only under **One position**.
- Marks outside the time the curves cover are not drawn. The line under the chart names the switches left out
  and counts the intervals.
- With no verdict, or one without these blocks, the line says so. The folder of a `data_quality` run narrowed
  with `--positions` is not read.

##### Dose–response

- **Aggregation**: *mean ± SEM (across chambers)*, the default, or *mean ± SD (by position)*.
- **Normalise** and **Greulich 2015 fit** are off at first, and need a numeric dose with a zero.
- The x axis is the dose, or the grouping level when no dose is set. Where the dose is not the grouping factor,
  each cell type has one curve per grouping level: the colour is the cell type, and the point's shape the level.
- The tab names the problem and fits nothing when the dose is not a varying number, or when the sample sheet
  gives a position no dose or no level.
- A declared exclusion does not count as a missing level, and adds no curve of its own.

##### Rate agreement

Every chamber is drawn. One below `growth_analysis.min_cells_per_frame` is **hollow**, and its gap is not a
finding.

- **Reported against biomass-weighted**, once per reported rate, with the identity line and a band of
  ± `BIOMASS_WEIGHTED_GAP_PER_HOUR`. Below, the gap (weighted − reported). A chamber outside the band is named
  and listed, and the title counts those that are not sparse.
- **Biomass-weighted against cell number**, for the whole chamber. On the identity line the mean cell size held
  steady. Above it, cells divided faster than they grew. Below it, they grew without dividing. The gap below is
  −d ln(mean cell area)/dt, with each cell type's median over chambers that are not sparse.

##### Spatial / Timepoint and Individual Tracks

Both read the split's table of single cells,
`Tracking/PosNN/<channel>/[<split>/]lineage/track_output_strack_updated.csv`. On a channel tracked over the whole
movie, that is the part `growth_analysis` cut for the split, `lineage/splits/<split>/`.

**Spatial / Timepoint** colours one frame's masks, by `mask` at first or by `growth`. The frame slider covers
the split, and shows the frame number of the movie. Growth colours run from red to green over the frame's 5th
to 95th percentile, and a cell with no rate is grey.

- **All windows, signed** colours by each window's own rate (`growth_rate_sliding_window`).
- **Positive only** has no value per cell. The tab uses `growth_rate_perHour`, each track's median over all its
  windows. That median is not the sidebar's mean over positive windows. A track with a negative median is grey,
  unless no track has a median of 0 or more: then all are shown.
- The biomass-weighted and cell-number rates belong to a whole chamber, and are refused.

**Individual Tracks** draws one track's area, and log₂(area) with a dashed straight-line fit. The slope in the
title is in log₂ per frame, **not** the growth rate in h⁻¹. *Overlay all tracks* adds the 40 lowest track
numbers faintly.

When the table cannot be used, the tab says why:

| Message | What to do |
|---|---|
| `not cut yet: run growth_analysis`, or a reason ending `re-run growth_analysis` | Run `growth_analysis`. |
| A reason ending `re-run tracking and lineage` | The split lies outside the frames that were tracked. Re-run both. |
| `growth_analysis.selected_splits leaves it out, so no stage cuts it again` | Select the split there and run `growth_analysis`, or list and remove the old cut with `friendchip cleanup --config <config>` and `--apply`. |
| `growth table(s) of an earlier lineage run not readable:` | The channel was re-tracked since. Re-run `growth_analysis`. Until then growth colouring is refused, and the track is drawn from `track_output_strack.csv`. |
| `(unsplit)` is refused while splits are declared | Pick a split: that table runs through every change of medium. |

##### Statistics

The tab shows the ANOVA, Tukey, effect-size, Kruskal–Wallis and Dunn tables of `growth_significance` for the
sidebar's split and metric. Only the positive-only and all-windows metrics have tables. When both exist,
**Variant** picks `raw` (absolute rates) or `normalised` (to level 0).

On a numeric dose with a zero, a **Dunnett** box plot per cell type has one point per chamber. Each dose carries
the stage's adjusted p against level 0, red where rejected. The plot always shows the raw rates.

##### Depth

The tab reads `growth_depth_analysis`'s tables ([[Analysis Chamber Depth]]). Depth is the distance from the
chamber opening in µm, with zero at the opening, and `chamber.chamber_depth_microns` as the closed end.

- **Correlation per chamber**: one point per position and cell type, Pearson or Spearman. On a numeric axis a
  line joins the means over chambers, with a 95% CI (t on n − 1). The tooltip and table give
  `correlation_p`, which is clustered by track (`correlation_p_method` names the method).
- **Profile along the chamber**: the mean growth per depth bin with a 95% CI (none for a bin with one position), one colour per level. *Show each
  position* draws the positions faintly behind.

A chamber the gates leave out is drawn **hollow** (or its profile dashed), is named, and is in neither mean. The
table keeps it.

**Neither view is adjusted for local density or for the partner's place in the chamber.** The `depth_um` term of
the Partner Effect tab is.

##### Partner Effect

[[Analysis Growth Analysis]] → *Related output* has the model and every column of the table. Each
row is one fit, per split, cell type and level, over every window of the whole chamber:

```
growth = b0[chamber] + b_partner·partner_fraction_<R>um + b_own·own_fraction_<R>um + b_depth·depth_um
```

**Term** picks the coefficient, and **Partner and own fraction within** the distance. The chart has one point per
level and a panel per cell type.

| Term | Unit | Bar |
|---|---|---|
| `b_partner` | h⁻¹ per 0.1 partner fraction | The stage's 95% CI (`ci95_lo`, `ci95_hi`), clustered by track |
| `b_own` | h⁻¹ per 0.1 own-strain fraction | ± 1 SE |
| `b_depth` | h⁻¹ per 10 µm from the opening | ± 1 SE |

- **Each panel has its own y scale.** Compare sign and trend between panels, not height.
- **The distances are nested**: a partner within 5 µm is also within 15 µm. Do not read them as a distance axis.
- **A hollow point** (`vif_unreliable` is 1) supports only its sign.
- **`level_applies`**, above the chart, says whether the split is a declared dose split: `1` yes, `0` no, blank
  unknown. At `0`, the levels only name groups of positions.
- **`partner_significant` = 1** means only that the 95% CI excludes zero. Levels are assigned by position, and a
  comparison between levels within one experiment is descriptive.
- Named under the chart: groups with no fit or no row, the chambers the gates leave out, and fits whose interval
  is too narrow (`se_method` = `chamber_fixed_effects_iid`).

##### Radius Correlation

The tab plots the correlation between a cell's growth and its partner density against the radius of the
neighbourhood ([[Analysis Radius Correlation]]). **Profile** picks which:

- **Neighbourhood (≤ r)**: everything within radius r.
- **Ring at that radius (annulus)**: only the ring at r. The stage reads the **peak radius** from this profile, with
  Spearman. It does not choose the distances analysed, which are the configured ones.

**Interaction range per cell type and level** is the stage's own interaction-range table for the split, and the
tab's controls do not change it. It holds two different quantities ([[Analysis Radius Correlation]]):

- `interaction_range_microns` is the reported range, measured from the cell's outline.
- `peak_radius_microns` is the ring radius where the correlation is highest.

**Each is blank where the stage found none**, and `interaction_range_status` or `peak_status` says why. If the
table is missing, or an older FriendChip wrote it, the tab says so: run `friendchip growth_radius_analysis`.

The **Length cross-check** table compares the interaction model's length **ℓ_s** = √(D/k) with the peak radius.
The two are different quantities ([[Analysis Interaction Model]]), so their ratio is a description, not a test of
agreement. `peak_comparable` is 1 where the model is accepted and a peak exists.

**Growth vs partner fraction** draws growth in bins of 0.1 partner fraction, at one distance of
`growth_radius_analysis.distances_microns` (5, 10 and 15 µm by default). Each line is a level's mean over chambers
with a 95% CI (t on n − 1), and a bin with one chamber has no bar. **Min cells per bin** (default 20) drops sparse
bins. **Read the slope, not the height**: in a packed chamber, the partner fraction is nearly 1 − the own-strain
fraction, and density is mixed in.

The tables are found by `growth_radius_analysis.output_prefix` (`partner_fraction_radius` by default).

##### Single-Cell Physiology

**View** offers those of six views whose tables exist: *Filamentation / Shape*, *Division & Generation*,
*Elongation–division decoupling*, *Growth heritability*, *Distribution (CV / dormancy)* and *Growth spread: whole
chamber vs interface*. A view hidden because its files are of another split is named, with the reason.

- **Division & Generation** draws the split-based and interdivision rates on one axis; the note under the chart
  says what each is. A level with no generation time has no point, and the table gives the reason
  (`generation_time_reason`). On a categorical axis only the split-based rate is drawn.
- **Growth spread** draws the whole chamber's growth rates beside each interface distance's, one violin per
  level and selection. Each chamber counts once, and a line joins a chamber's medians. **Cells** picks the
  selections ([[Analysis Growth Significance]] → *The violins across scopes*).

##### Interaction Model and Lineage Selection

**Interaction Model** draws ℓ_s per level (*Fits and verdicts* above) and the joint donor-emission fit, `E` per
level against the reference level. Each row of that fit has a `verdict` in words. A fit is **dashed** when it is
refused, or flagged `emission_confounded_by_amplitude`: a change in the receiver's response then explains the data
equally well.

**Lineage Selection** names above its chart each channel and level whose divisions are in doubt, with the stage's
`division_status_reason`:

| `division_metrics_status` | Meaning | Drawn |
|---|---|---|
| `refused` | Too few of the recorded divisions were confirmed in the segmentation masks, there or at the reference level. | No |
| `unvalidated` | The divisions could not be checked. | Yes, with every recorded division |

#### `unified_explore.py`: a study's growth rates

The sidebar picks one experiment configuration. Positions are averaged within each acquisition first, and the
acquisitions are the replicates.

| Tab | What it shows |
|---|---|
| **Overview** | Whether the CSV still matches its members (below), the axis and the dose, and the table as read |
| **Growth** | The mean per level, and each acquisition's trace |
| **Growth over time** | *Growth over time in all three* above, from `unified_growth_time.parquet`. Needs the whole-chamber scope, and draws the chambers the Growth tab keeps. |
| **Dose–response fit** | The pooled dose fit per cell type (below) |
| **Canvas** | Traces you pin from any configuration: `AVG` is a configuration's mean, `DATE` one acquisition |
| **Dunnett** | `growth-significance-multi`'s test of each dose against level 0: one box per cell type, one point per acquisition |

- **Normalize to matched zero-dose condition** (off) divides each acquisition by its own dose-0 mean.
- **Show individual position points** is on at first.
- **Microscope** appears when the aggregate names one: *Not shown*, *Colour the per-date traces* (the thick line
  stays the study's mean), or *One panel per microscope* (each thick line is that microscope's mean).
- An **acquisition** is a date on a microscope. Two microscopes on one day are two traces.

##### What the CSV was built from

On opening, the notebook compares each recorded member's files and settings with those on disk
([[Command study]] → *`study status`* lists them). It gives a verdict in the sidebar, and a table per member on
the Overview:

| Verdict | Meaning |
|---|---|
| **UNREGISTERED** | Nothing records what the CSV was built from, such as a `--base-dir` aggregate. |
| **STALE** | A member reads `content changed`, `parameters changed`, `re-tracked, not re-analysed` or `no longer analysed`. Re-analyse a re-tracked member first, then rebuild with `friendchip aggregate --study <dir>`. |
| **Recorded members unchanged** | Every recorded member is as it was. |

The notebook does not check which experiments belong to the study now. **`friendchip study status <dir>`
does**, and can say `STALE` where the notebook sees no change.

##### Cell types across members

The tabs group by **cell type**, as `growth-significance-multi` and `growth-model` do. A member imaged with its
fluorophores swapped is pooled with the right strain, and the sidebar says which cell types sit on different
channels.

- Each cell type takes the colour its members used most often. `Phase` on a study of label-free experiments keeps
  the colour of their own figures. When those differ it is grey, and a note in the sidebar says so.
- A fluorescence channel with no declared role reads `<channel> (role not declared)` and is pooled with nothing
  else. A label-free channel (Phase, DIC) keeps its name.

##### The dose fit

The fit is per cell type, on the members' dose, with each acquisition normalised to its own dose-0 mean. Where the
members are grouped by another factor with more than one level, each level has its own curve, named such as
`Prototroph [Medium: M9]`.

- The table lists the strains each cell type pooled.
- **Show fit parameters in plot** adds a box per fit, with ± one standard error. The box of an unconstrained fit
  has a dashed edge, and gives the cause after `IC50* not constrained:`.
- Where `growth-model` would refuse the study, no fit is drawn and the panel gives the reason. The members set
  different dose factors, one sets none, a position has no dose or no level, or the dose is not a number with a
  zero.

#### `study_explore.py`: a study's database

[[Command growth-database]] → *The notebook that reads it* describes the sidebar, every tab and the correlation
canvas. This section adds what single tabs need. The sidebar's *Normalise to each replicate's own dose-0 mean* and
*Show individual position points* are off at first, and *Show individual replicate traces* is on.

##### The dose on the Growth tab and the canvas

- Where the selected acquisitions share one dose factor, the x axis is that dose, with the stored fits over it.
  An acquisition grouped by another factor too has one dashed line per level, named `<factor>: <level>`.
- Where they cannot share a dose axis, the panel says why and draws the grouping levels by name, with no
  normalising and no curve.
- A stored fit with no level, beside levelled ones, reads `not grouped`. It reads `level unknown (not in the
  Growth panel)` when that panel does not draw its acquisition.
- The **Canvas** can draw any acquisition in the database. One with neither a dose nor a level to draw is named
  above the trace picker. Pinned traces with different dose factors are drawn by level.

##### Interaction range

Each line is coloured by its organism's cell type, and each level has its own dash pattern. Click a legend entry
to pick out one organism.

##### A row no cell type names

The stages that pool a level (`growth_model`, `growth_depth_analysis`, `interaction_model`,
`single_cell_analysis`) write a mixed plate's group as the channel, `<channel>-<cell type>`. When the database's
`cell_identity` no longer names that group, or the database has none, no **Cell types** option can pick the row.
The Dose–response fits, Interaction model, Depth and Cell size tabs then name it under the chart (*Not drawn*).
Rebuild the database to draw it.

##### Dose–response fits

Each acquisition has one point, its stored half-inhibition dose. **Hollow means past the highest dose tested**, not
refused. Refused fits are left off the chart, counted, and kept in the table. A fit from before that flag existed
is counted as *not recorded*.

##### Replicates analysed with different parameters are named

A warning under each panel that averages replicates names, per strain pair, the acquisitions whose analysis
settings differ (`experiments.analysis_params_sha256`). Nothing is dropped. *Which acquisitions differ* lists them,
but not which setting: compare their `friendchip_config.json` files. Split frames, declared exclusions, the factors
and the pixel size do not count as a difference.

The Overview lists the files and rows of an undeclared split that the database left out, and the sidebar counts
them ([[Command growth-database]] → *Only the declared splits are read*).

##### Cell size

The tab draws `single_cell_analysis`'s cell sizes over time ([[Analysis Single-Cell Physiology]] → *1c. Cell size
over time*). Pick a measure (median or 95th-percentile length or area, median width, or the fraction of long cells),
a time bin (0.25, 0.5, 1 or 2 h; default 0.5) and the start of the clock.

- **Hours from the last medium switch** is the default when any member records its media in
  `movies.timelapse_labels`. It lines acquisitions up by time in the medium. An acquisition that records none is
  left out and counted.
- **Hours from the split start** is the other choice. A split can start hours after its medium arrived, and that
  delay differs between acquisitions.
- The first split has no switch before it, and always counts from its own start. The panel says so.
- A chamber the clock cannot place is named under the chart.
- The bold line is the mean across acquisitions with a 95% CI (t on n − 1). The faint lines are the acquisitions.
- The chambers left out are those `single_cell_analysis` flagged: `sparse_excluded`, `coupled_excluded` and
  `declared_excluded`.

##### Growth spread

The tab draws `growth_significance`'s violins across acquisitions ([[Analysis Growth Significance]] → *The violins
across scopes*). At each level the whole chamber is grey. Each interface follows in the cell type's colour, from the
farthest (palest) to the nearest.

- **Each chamber counts once**, however many cells it holds. An acquisition with more chambers weighs more. Set
  *Separate traces by* to `replicate` for one panel per acquisition.
- **A white dot** is one acquisition: the median of its chambers' medians. A line joins one acquisition across the
  selections.
- **Only chambers drawn in every choice** (on by default) compares the same chambers on both sides.
- **An interface is a partner-rich part of the chamber, not a distance.** The disks are nested, and a step between
  two radii cannot say how far a partner reaches.
- The sidebar's growth metric and *Cells within* do not apply: every window's rate counts, whatever its sign.
- Outside the split in which a dose is applied, a level only names what the chamber gets later.
- The axis is named as the stage's figure names it: `Antibiotic_uM` reads *Antibiotic (µM)*, and *later Antibiotic
  (µM)* in a split that comes before the dose is applied. The Growth tab and the canvas title their dose axis the
  same way, without *later*.
- Under the chart the page names the chambers with too few windows, none, or no recorded distribution, those not
  in every choice, and the acquisitions with no such table.

## Edge cases

| Made by an older FriendChip version | What you see | Cure |
|---|---|---|
| An analysis from before scopes (tables directly under `Growth_rates_analysis/`) | Empty tabs, and a note in the sidebar | `friendchip reanalyse --config <config>` |
| A growth table or aggregate with no `split_label` | **Every split is pooled**, with a warning in the sidebar | Re-run `growth_analysis`, or `friendchip aggregate` |
| An experiment with no `factors.json` | Levels come from `cm_concentrations.csv`, in µM | Re-run `growth_analysis` |
| An experiment with no `cell_identity.json` | Fluorophore colours | Re-run `growth_analysis` |
| No table of sliding-window distributions, partner-fraction bins, Dunnett tests or generation times with unfinished cycles counted | The panel asks for the stage | Re-run that stage |
| An aggregate with no identity columns | Channels, not cell types. Where members put different strains on one channel, **its means mix strains**, with a warning. | `friendchip aggregate` |
| An aggregate with no `dose` columns | The grouping axis is fitted as the dose, and the page says so | `friendchip aggregate` |
| An aggregate with no `dose_split`, or no `unified_growth_time.parquet` | The coupled gate does not run; the time course is missing | `friendchip aggregate` |
| A database with no `below_min_cells` | The sparse gate uses 20 for every experiment, and the coupled gate does not run | `friendchip growth-database` |
| A database with no `partner_below_min_cells` | The coupled gate does not run | `friendchip growth-database` |
| A database with no `growth_time` table | No time course | `friendchip growth-database` |
| A database with no cell-size or growth-spread tables | Those tabs say so | Run `single_cell_analysis` or `growth_significance` on the members, then rebuild |
| A database with no `channel_organisms`, `experiments.dose_factor`, `analysis_params_sha256` or `stale_split_outputs` | `<channel> (unknown strain)`; the grouping level drawn as the dose; no check of the settings; possibly rows of an undeclared split | `friendchip growth-database` |

## For maintainers

- **Keep one machine without the extra libraries.** Where they are installed, an entry missing from a notebook's
  PEP 723 header goes unnoticed, because the import succeeds anyway.
- **Import a package at the top of a cell, never inside a function.** marimo's prompt lists only those imports. A
  package one tab needs goes under a guard, with a row in the template's `OPTIONAL_PACKAGES`, which also gives the
  package's name where it differs (`vl_convert` is `vl-convert-python`). `EveryPackageIsAskedForTests` checks this.
- **Create a widget in one cell and read it in another.** marimo refuses a widget's `.value` in the cell that made
  it, and `mo.lazy` is no exception. `UIElementValueIsReadInAnotherCellTests` checks this.
- **The templates carry copies of FriendChip's rules**, because a notebook cannot import FriendChip.
  `GreulichParityTests`, `SparseGateParityTests`, `DataQualityGateParityTests` and `StudyManifestParityTests` run
  each copy against the original.
