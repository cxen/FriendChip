# Command: `aggregate`

> Task-first guide: [[Guide Compare Doses and Replicates]].

Stack the growth tables of several dated experiments (the biological replicates of one study) into one
`unified_growth_data.csv`. `growth-significance-multi` and `growth-model --base-dir` read that file.

## When to use it

- You have run `growth_analysis` on several dated replicates of one study.
- You want statistics that treat the **replicate** as the unit, the correct way to generalise beyond one
  day's experiment.

## Do this

1. Run `growth_analysis` on every replicate, with the same `analysis.factors.group_by` in each config.
2. Aggregate one directory tree with `--base-dir`, or every microscope's dates with `--study`
   ([[Command study]]):

   ```bash
   pixi run -e bioio friendchip aggregate --base-dir /studies/StrainA+StrainB   # one tree
   pixi run -e bioio friendchip aggregate --study "<share>/Studies/StrainA+StrainB"  # every microscope
   ```

3. With `--study`, check later with `friendchip study status <study dir>` whether the file is current.

Runs in **`bioio`**.

## How to judge

**Exit 0**: the file is written. Read the end of the output, because members may have been left out:

| Line | What to do |
|---|---|
| `N member experiment(s) not yet analysed` | Those members have no `whole_chamber/growth_data.csv`. Run `growth_analysis` on them and aggregate again. |
| `Skipped N replicate(s)` | A member's table could not be read, or the member was re-tracked since its growth analysis. The line says which. In the second case run `growth_analysis` there and aggregate again. |
| `Split schemes differ: …`, then `Split <name>: <k> of <n> members (absent from …)` | Nothing, but that split rests on fewer acquisitions (*Mismatched splits* below). |

**Exit 1**: nothing is written. The message says which case it is:

| Case | What to do |
|---|---|
| The members were grouped by different factors (the dates are named). | Set the same `group_by` in each config and re-analyse, or aggregate only the dates that agree. |
| The members share no split (each one's splits are named). | Aggregate only members with a split in common. |
| A member's declared exclusions cannot be read (the member is named). | Correct `growth_analysis.excluded_positions` in its config. |
| No experiment directory, no growth table, or none that can be read. | Check the path, or run `growth_analysis` first. |
| None of `--base-dir`, `--study` and `--roots` is given, or `--roots` without `--output`. | Add the flag. |

## Next step

Read what the table shows on [[Analysis Cross-Experiment Aggregation]]. Then run the statistics across
replicates ([[Command growth-significance-multi]]) and the pooled dose fit ([[Command growth-model]]):

```bash
pixi run -e bioio friendchip growth-significance-multi --base-dir /studies/...
pixi run -e bioio friendchip growth-model --base-dir /studies/...
```

## Reference

### Flags

Give at least one of `--base-dir`, `--study` and `--roots`.

| Flag | Type | What it does |
|---|---|---|
| `--base-dir <path>` | path | One tree of experiment directories, one per date. `strain_condition` is the directory's name. |
| `--study <dir>` | path | A study directory holding `friendchip_study.json`: its include globs minus its exclusions, across microscopes. `strain_condition` is the study's name. Writes `_study_manifest.json` beside the registry. |
| `--roots <glob…>` | paths / globs | Experiment directories you name. Needs `--output`. Repeat the flag to add to the list. `strain_condition` is each experiment's parent directory. The current directory is never searched by default. |
| `--output <path>` | path | The CSV to write. Default: `unified_growth_data.csv` in the `--base-dir` or study directory. |

### Expected directory layout

```
StrainA+StrainB/                   ← --base-dir
├── 20250101/
│   └── Growth_rates_analysis/whole_chamber/growth_data.csv   (+ each interface scope's)
├── 20250102/
│   └── Growth_rates_analysis/whole_chamber/growth_data.csv
├── unified_growth_data.csv        ← written here by default
└── unified_growth_time.parquet    ← the whole chamber's growth time course, beside it
```

`--base-dir` reads every subdirectory, including names that start with `_`. **Move an `_old` copy with a
growth table out of the tree, or use `--study`**, or it is aggregated as another date. `--study` reads only
what `study status` calls a member ([[Command study]] → *What counts as a member*). With `--base-dir` or
`--roots`, a directory that is no experiment and has no growth table is passed over without a message.

### What it reads

Per experiment, with `Growth_rates_analysis/` abbreviated to `A/`:

| File | Used for |
|---|---|
| `A/whole_chamber/growth_data.csv` | The experiment's rows. Required. |
| `A/growth_scopes.json` | Which interface scopes it has, and which lineage tables its growth tables were pooled from. |
| `A/<scope>/growth_data.csv` | Each interface scope's rows. A recorded scope with no table is skipped. |
| `A/factors.json` + `A/factors.csv` | The grouping factor and the dose. |
| `A/cm_concentrations.csv` | The older table of doses per position, when the two files above are missing or bind no factor. |
| `A/cell_identity.json` | The identity columns. |
| `A/figure_colours.json` | `figure_colours`. Without the file, the config as it is now gives them. |
| `A/whole_chamber/data_quality/data_quality_verdict.json` | `dq_trustworthy`. |
| `A/whole_chamber/time_analysis/` + `Tiff/_frame_times.json` | `unified_growth_time.parquet`. |
| `friendchip_config.json` | Microscope, colour preset, experiment group, declared splits, dose splits and declared exclusions. |
| `Metadata.txt` (the sample sheet) | The identity columns without `cell_identity.json`. The colour preset and experiment group when the config does not give them. |

### The columns it adds

Each row keeps its member's own columns and gains these:

| Column | What it holds |
|---|---|
| `scope` | `whole_chamber`, `interface_<R>um` or `interface_both_<R>um`. **Never pool scopes**: filter or group by it, as by `split_label`. |
| `date`, `microscope` | The acquisition. `microscope` is blank when nothing says which ([[Command study]] → *The `microscope` column*). |
| `strain_condition` | The study or directory name (*Flags* above). |
| `experiment_group` | The named group above the strain pair: the config's `general.experiment_group`, else derived from the folder name and the sample sheet ([[Experiment Factors]]). Blank means unknown. |
| `level`, `axis_factor` | The row's level of the grouping factor, and the factor's name, such as `Medium`. |
| `dose`, `dose_factor` | The row's level of the factor set as the dose, and its name. Both are blank when the member sets none. |
| `dose_split` | True when the row's split is one the config lists in `analysis.factors.dose_splits`. False throughout a member that lists none, where it means unknown and not "no dose". |
| `dq_trustworthy` | The `data_quality` verdict: `True` or `False`. Empty when there is no verdict, or none that can be read. |
| `declared_excluded`, `declared_exclusion_reason` | Whether `growth_analysis.excluded_positions` excludes the position, and why. |
| `expt_config` | The experiment's colour preset: `ProtAux`, `AuxProt`, `AuxAux` or `AuxAuxSwapped`. From `growth_significance.expt_config`, then `general.experiment_type`, then the sample sheet. |
| `figure_colours` | The colours the experiment's own figures draw its channels in, when they are not the usual ones, as JSON: `{"phase": "#6FA8DC"}` on a label-free experiment. `{}` means the usual colours, and blank that neither file nor config says. |
| `identity_strain`, `identity_culture` | The strain name and Culture word the sample sheet gives for that position and channel. |
| `identity_role` | `prototroph`, `auxotroph`, or blank for any other word. |
| `identity_label`, `identity_colour` | The cell type and the colour the member's figures use. |
| `source_file` | The path of the member's `growth_data.csv`. |

The dose split and the declared exclusions come from each member's **current** config. A member analysed
under other exclusions is named: re-run its analysis stages, or its own outputs will disagree.

#### Flags for you to filter on

The aggregate keeps every row that `dq_trustworthy` or `declared_excluded` marks. Downstream:

- `growth-significance-multi`, `growth-model` and `unified_explore.py` leave flagged positions and
  untrustworthy acquisitions out of every level statistic, and name them.
- In your own code, `dq_trustworthy != False` matches the views of `growth-database`. `dq_trustworthy ==
  True` keeps only data with a passing verdict. An empty value is not a pass.
- `growth-significance-multi` and `growth-model` read `dose_split` with `identity_role`. In a dose split, a
  chamber whose prototroph or auxotroph is below `min_cells_per_frame` leaves for both strains
  ([[Analysis Growth Analysis]] → *A pair leaves together*).

#### Columns some members lack

| Columns | When a member lacks them | When every member lacks them |
|---|---|---|
| `growth_rate_biomass_weighted_positive_only`, `growth_rate_biomass_weighted_all_windows` ([[Analysis Growth Rate Metric]] → *The biomass-weighted check*) | NaN | NaN, and a note |
| `growth_rate_cell_number_all_windows`, `growth_rate_biomass_weighted_whole_channel`, `mean_cell_area_log_slope`, `mean_cell_area_um2_start`, `mean_cell_area_um2_end` ([[Analysis Growth Rate Metric]] → *The cell-number growth rate*) | NaN | NaN, and a note |
| `cells_per_frame_median` | NaN | NaN, and a warning: no sparse chamber can be left out. Re-run `growth_analysis`. |
| `growth_rate_all_windows` | NaN | NaN, and a warning |
| `shared_disturbance_window_share`, `growth_rate_without_shared_disturbance`, `growth_rate_all_windows_without_shared_disturbance` ([[Analysis Growth Analysis]] → *Windows that hold a shared disturbance*) | NaN | No such columns |

### The grouping axis it records

Each member's table is joined to the factor its config sets in `analysis.factors.group_by`, as
`Growth_rates_analysis/factors.csv` records it. The factor also has a column of its own. Levels stay as
written: the text `NA`, `None` or `TRUE` stays text, and a numeric dose stays a number.

- **Members grouped by different factors are refused.** One table cannot hold two treatments on one axis.
- **A member whose factor files are missing, unusable or bind no factor** is read from the older
  `cm_concentrations.csv`. Its `Cm` column becomes `level`, its `axis_factor` is `Cm`, and its dose column is
  `chloramphenicol_concentration`. <!-- wiki-term-exempt: real column name -->
- **A member with neither** is named (`No cm_concentrations.csv for: <date> …`) and kept with blank axis
  cells. When no member has an axis, the file has no axis columns.

The dose comes from `analysis.factors.dose`, and need not be the grouping factor. Without a `factors.json`
the dose is the older table's `Cm`. `growth-model` fits `dose`, never `level`, and refuses a study whose
members set different dose factors ([[Command growth-model]] → *The dose axis*).

### Which splits are kept

Splits are different media, and experiments are compared within a split.

Once a member declares splits (`splits.split_ranges`, and `growth_analysis.selected_splits`), only rows of
those splits are kept. Rows of another split are an earlier run's:

- They are left out and named in a warning. Re-run `growth_analysis` there to rewrite the table.
- A member left with no row is not loaded, and is named (`… left out: every growth row is of a split …`).
- A member that declares no split keeps every row.

#### Mismatched splits: every split is kept for the members that have it

Suppose one member has `baseline`, `starved` and `starvedDrug`, and another only the last two. The aggregate
then holds all three, and its `baseline` rows come from the first member alone. Each such split is named with
its member count on the console and in the log.

- A row with no split label is left out. When all members have the same splits, such a row is kept.
- When the members share **no** split, the aggregate is refused. One unsplit member beside a split one is
  such a case.
- Two members imaged on one date on two microscopes are two members, and the messages name the microscope.

#### A member re-tracked since its growth analysis is left out

When tracking and lineage were re-run on a member and `growth_analysis` was not, its growth table describes
the old tracking. The aggregate leaves the member out of both outputs and says: `Note: left out:
<date>/<microscope>: growth_data.csv is older than k lineage table(s) it was pooled from, rebuilt since (…):
re-run growth_analysis there.`

- The other members are aggregated. When every member is out of date, the command stops and writes nothing.
- When only `growth_time_analysis` was not re-run, the member keeps its rates and loses its time course:
  `… left out of the time course: drawn from k lineage table(s) rebuilt since (…): re-run
  growth_time_analysis there`.
- A copy without its `Tracking/` tree cannot be checked and is read.
- `batch --study-sync` rebuilds such a study on every batch that touches it, until the member is re-analysed.

### The time course beside it

`unified_growth_time.parquet` stacks each member's whole-chamber time course from `growth_time_analysis`. It has
one row per position, channel, split, metric and frame. `unified_explore.py` draws it.

| Column | What it holds |
|---|---|
| `strain_condition`, `experiment_group`, `date`, `microscope`, `dq_trustworthy`, `position`, `channel`, `split_label`, `level`, `axis_factor` | As in the CSV. |
| `cell_group` | The channel, or `<channel>-<cell type>` on a plate that mixes orientations. |
| `metric` | Which growth rate. |
| `frame`, `hours` | The frame, and the hours since the first frame of the imaging session. |
| `time_source` | `acquisition` (from `Tiff/_frame_times.json`), or `constant` (frame × `growth_analysis.time_between_images_min`) where a position is not timed. |
| `mean_growth_rate`, `count` | The mean rate in that frame, and how many windows it averages. |

It keeps the splits the CSV keeps. A split's folder is read when the config declares the split or
`growth_time_analysis.selected_splits` names it. Other folders, and the files of an unsplit run from before
splits were declared, are left out and named. A member without the stage's output is named. When no member
has one, the file is not written and an older one is deleted.

### What `aggregate()` returns

The console names everything left out. Called from Python, `aggregate()` returns the same under these keys:

| Key | What it names |
|---|---|
| `replicates_unanalysed`, `replicates_skipped`, `study_skipped` | Members with no growth table, members that could not be read, and directories that are no member. |
| `replicates_stale`, `time_course_refused` | Members re-tracked since their analysis, and time courses drawn from an old tracking. |
| `growth_stale_splits`, `time_course_stale_splits`, `replicates_without_declared_rows` | Rows and folders of an undeclared split, and members left with no row. |
| `replicates_missing_cm` | Members with no axis. |
| `interface_removed` | An older interface file that was removed (*Edge cases* below). |

### The notebook that reads it

The command installs **`unified_explore.py`** in the `--base-dir` directory, else in the study directory,
wherever `--output` points. **An existing copy is replaced**: keep your edits under another name. A run with
`--roots` alone installs none.

```bash
marimo edit --sandbox unified_explore.py    # from that directory — editor
marimo run  --sandbox unified_explore.py    # app view
```

The notebook shows the growth rates of one experiment configuration at a time ([[Command explore]] →
*The notebook tabs*). `study_explore.py` covers every other analysis ([[Command growth-database]]).

## Edge cases

| What an older FriendChip version wrote | What happens now |
|---|---|
| `unified_interface_growth_data.csv` beside the aggregate | A successful aggregate deletes it. Interface rows are now in the CSV, under `scope`. |
| A member with no `cell_identity.json` | The identity columns come from its sample sheet as it is now, and the log names it. A position the sheet does not bind is blank. |
| A member with no record of when its tables were pooled | It is read without the re-tracking check. |
| An aggregate with no `scope` | Read as the whole chamber. |
| An aggregate with no `level` and `axis_factor` | Read as grouped by `Cm`. |
| An aggregate with no `dose` and `dose_factor`, or no `dose_split` | Rebuild it. Without `dose_split` no pair leaves together, and the stage log says so. |
| An aggregate with no identity columns | `growth-model` names the channels from `expt_config`, and `growth-significance-multi` uses the channel names. |

On an aggregate with identity columns, `expt_config` only fills in the colour of a cell type with no
`identity_colour`. When the members' presets differ, both commands use none.

### The cells of a label-free member

On a label-free or reporter experiment, `Phase` is the cells, and the experiment's figures draw it in their own
colour. The study's figures and notebooks follow the colour in `figure_colours`:

| What the members record for a cell type | Its colour in the study |
|---|---|
| The same colour | That colour |
| Different colours, or one member its own and another the usual one | The usual colour (grey for `Phase`). The log and the notebook's sidebar say so |
| Nothing, in some members | The other members' answer |

An aggregate or database built before the column existed draws `Phase` grey. Rebuild it to get the colours.
