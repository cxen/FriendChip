# Command: `aggregate`

> Task-first guide: [[Guide Compare Doses and Replicates]].

Merge the growth data from **multiple dated experiments** (biological replicates of one study) into a
single `unified_growth_data.csv`. This is the prerequisite for any cross-experiment analysis
(`growth-significance-multi`, `growth-model --base-dir`).

## When to use it

- After running `growth_analysis` on each of several dated replicates of the same study.
- Whenever you want statistics that treat **replicate** as the unit (the scientifically correct way to
  generalise beyond a single experiment day).

## Do this

1. Run `growth_analysis` on every dated replicate, with the same `analysis.factors.group_by`
   bound in each experiment's config.
2. Aggregate one tree with `--base-dir`, or every microscope's dates with `--study`:

```bash
pixi run -e bioio friendchip aggregate --base-dir /studies/StrainA+StrainB   # one tree
pixi run -e bioio friendchip aggregate --study "<share>/Studies/StrainA+StrainB"  # every microscope
```

When the same pair was imaged on more than one microscope, its dates sit in **two trees** and
`--base-dir` reaches one of them. Pass `--study` instead — a directory holding
`friendchip_study.json`, whose include globs span every instrument ([[Command study]]). The
output lands beside the registry, and `_study_manifest.json` records what it was built from so
`friendchip study status` can say whether it is still current.

Runs in **`bioio`**. → interpretation: [[Analysis Cross-Experiment Aggregation]].

## How to judge

Read the end of the run's output:

- **`N member experiment(s) not yet analysed`**: those members have no
  `whole_chamber/growth_data.csv` yet; run `growth_analysis` on them and aggregate again.
- **`Skipped N replicate(s)`**: a member's table could not be read; it is left out and named.
- **`Split schemes differ: …`**, then `Split <name>: <k> of <n> members (absent from …)`: every
  split is kept for the members that have it, so a split some members lack rests on fewer
  acquisitions (*Mismatched splits* below).
- **A refusal**: the members bound different grouping factors (it names the disagreeing dates),
  share no split (it names every member's splits), or a member's declared exclusions cannot be
  read (it names the member). For the first, bind the same `group_by` in each config, or aggregate
  only the dates that agree (*The grouping axis it records* below).

## Next step

Read what the merged table shows on [[Analysis Cross-Experiment Aggregation]], then run the
replicate-aware statistics ([[Command growth-significance-multi]]) and the pooled dose
fit ([[Command growth-model]]):

```bash
# Replicate-aware two-way ANOVA
pixi run -e bioio friendchip growth-significance-multi --base-dir /studies/...

# Pooled Greulich dose–response fit
pixi run -e bioio friendchip growth-model --base-dir /studies/...
```

## Reference

### Flags

| Flag | Type | Required | What it does |
|---|---|---|---|
| `--base-dir <path>` | path | one of the three | One tree of per-date experiment subdirectories (e.g. `20250101/`, `20250102/`, …), each with its own `Growth_rates_analysis/<scope>/growth_data.csv` (`whole_chamber/` and every scope that experiment recorded). `strain_condition` = the directory's name. |
| `--study <dir>` | path | one of the three | A study directory (`friendchip_study.json`): roots from its include globs minus its exclusions, across microscopes. `strain_condition` = the study's name. Writes `_study_manifest.json` beside the output. |
| `--roots <glob…>` | paths / globs | one of the three | Explicit experiment directories; needs `--output`. A repeated `--roots` adds to the list. `strain_condition` = each experiment's own parent directory. The cwd is never auto-globbed. |
| `--output <path>` | path | with `--roots` | Output CSV path. Default: `<base-dir | study>/unified_growth_data.csv`. |

Every row carries **`microscope`** — from the experiment's config (`experiment.microscope`),
else the `Microscope <name>` path segment, else the raw file's vendor, else blank. A member
experiment that exists but has no `whole_chamber/growth_data.csv` yet is **named** in the output
(`N member experiment(s) not yet analysed`), never silently absent. A directory counts as a
member experiment when it holds a `friendchip_config.json`, a `Metadata.txt` or a raw
`.lif`/`.nd2`, as `study status` asks; under `--base-dir` or `--roots`, a matched directory with
none of these and no growth table is passed over without a word. `--base-dir` reads every subdirectory of the tree (`<dir>/*`), names starting
with `_` included, so an `_old` copy that holds a growth table is aggregated like any other date:
move it out, or use `--study`. Under `--study` only the directories `study status` calls members
are read ([[Command study]]): a name starting with `_` or `.` is skipped (`Skipped by name …`), and
so is a directory holding a growth table but no `friendchip_config.json`, `Metadata.txt` or raw
`.lif`/`.nd2` (`Skipped as no experiment …`), each named in the run log. A member whose table cannot be read is left out and named
(`Skipped N replicate(s)`).

The biomass-weighted columns `growth_rate_biomass_weighted_positive_only` and
`growth_rate_biomass_weighted_all_windows` pass through like every other column
([[Analysis Growth Rate Metric]] → *The biomass-weighted check*), as do the cell-number columns
(`growth_rate_cell_number_all_windows`, `growth_rate_biomass_weighted_whole_channel`,
`mean_cell_area_log_slope`, `mean_cell_area_um2_start` / `_end`; → *The cell-number growth rate*). A member analysed by an older
FriendChip version, without them, contributes NaN. If no member has them, the run says so rather than writing a blank check
that reads as a passed one. The shared-disturbance columns
(`shared_disturbance_window_share`, `growth_rate_without_shared_disturbance`,
`growth_rate_all_windows_without_shared_disturbance`; [[Analysis Growth Analysis]] → *Windows that
hold a shared disturbance*) pass through too, NaN for a member without them and absent when no
member has them. Two more columns are added as NaN when no member has them, with a
warning: `cells_per_frame_median` (the sparse-channel gate then cannot run on these replicates;
re-run `growth_analysis` on them) and `growth_rate_all_windows` (when the members carry only the
older `growth_rate`).

**Every scope is in the one file**: each member's
`whole_chamber/growth_data.csv` and every interface scope's (`interface_<R>um`,
`interface_both_<R>um`) `growth_data.csv` its
`growth_scopes.json` records, one row set each under a **`scope`** column, all with the same
enrichment (axis, `date` + `microscope`, `dq_trustworthy`, `expt_config`). **Never pool them** — filter or
group by `scope`, as by `split_label`; `growth-significance-multi` and `growth-model` analyse each
scope on its own, and the unified explorer reads one scope at a time, picked in its sidebar
(whole chamber first). The study fingerprint
covers every table read, so editing an interface table makes the aggregate stale.

A separate `unified_interface_growth_data.csv` (the rows `growth_radius_movies` left per
distance condition, from an older FriendChip version) is not written: a successful aggregate
removes one it finds beside it, reported as `interface_removed`. An aggregate from an older version
has no `scope` column; readers treat it as the whole chamber.

Every row also carries **`expt_config`** — the experiment's own colour preset (`ProtAux`,
`AuxProt`, `AuxAux`, `AuxAuxSwapped`), read as every figure reads it (`growth_significance.expt_config`,
then `general.experiment_type`, then the sample sheet). A
study directory holds no config and no sheet of its own, so this column is where
`growth-model` and `growth-significance-multi` find the preset. On an aggregate with the identity
columns (below) both commands group and label by the cell type those columns hold, and the preset
only fills in a cell type's colour where its rows carry no `identity_colour` (in `growth-model`,
also the marker of a type that is neither prototroph nor auxotroph). On an older aggregate without
them, `growth-model` also labels the channels by the preset, while `growth-significance-multi`
labels them by the channel's own name. When a study mixes types the column disagrees across rows,
and both commands then use no preset (the *role not declared* colours) rather than choosing one.

Each row also says **what the cells on its (position, channel) are**, from the member's own
`Growth_rates_analysis/cell_identity.json` (what its figures were coloured and labelled by):
`identity_strain` (the sheet's strain name, verbatim), `identity_culture` (its Culture word),
`identity_role` (`prototroph` / `auxotroph` / blank for any other word), `identity_label` and
`identity_colour` (the cell type and colour its figures use). A member analysed without that record
(an older FriendChip version) is read from its sample sheet as it is now, and named in the log; a position the sheet does
not bind is blank. `unified_explore.py` takes each row's strain from `identity_strain` (not from the pairing folder's
`A+B` order, which names the wrong strain for a swapped pair) and colours any vocabulary from the
identity columns.

Two more columns on every row say where it came from:

| Column | What it holds |
|---|---|
| `experiment_group` | the member's named group, the level above the strain pair: its config's `general.experiment_group`, else derived from the row's `strain_condition` folder name and the member's sample sheet ([[Experiment Factors]] gives the rule). Blank means unknown, not a group of its own. |
| `source_file` | the path of the member `growth_data.csv` the row was read from (one per scope). `growth-model` and the unified explorer follow it back to the member's config and `factors.json`. |

### What it reads

Per member experiment (`Growth_rates_analysis/` abbreviated to `A/`):

| File | Used for |
|---|---|
| `A/whole_chamber/growth_data.csv` | the member's rows; required, or the member is *not yet analysed* |
| `A/growth_scopes.json` | which interface scopes the member wrote |
| `A/<scope>/growth_data.csv` | each interface scope's rows (a recorded scope whose table is missing is skipped) |
| `A/factors.json` + `A/factors.csv` | the bound grouping factor (→ *The grouping axis it records*) |
| `A/cm_concentrations.csv` | the older per-position `Cm` table, read only when the two files above are missing or bind no factor |
| `A/cell_identity.json` | the identity columns (else the sample sheet) |
| `A/whole_chamber/data_quality/data_quality_verdict.json` | `dq_trustworthy` |
| `A/whole_chamber/time_analysis/` + `Tiff/_frame_times.json` | `unified_growth_time.parquet` |
| `friendchip_config.json` | microscope, colour preset, experiment group, dose splits, declared exclusions |
| `Metadata.txt` (the sample sheet) | the identity columns without `cell_identity.json`; the colour preset and experiment group when the config does not state them |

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

Each per-date `growth_data.csv` is tagged with its replicate identity (`date`, plus `microscope`) and its `scope`, and concatenated.

A growth table holds every split in its body, so its rows are kept by split name: those of a
split the member's config declares (`splits.split_ranges`, plus its
`growth_analysis.selected_splits`), and a row with no split unless members' split schemes
differ. Rows an earlier run wrote under a
split no longer declared are left out and named in a warning at the end of the run and in the
result's `growth_stale_splits`; re-running `growth_analysis` there rewrites the table without them. A
member with no row of a declared split is named in a warning (`… left out: every growth row is
of a split …`) and in `replicates_without_declared_rows`, and not loaded (nor its time course), so it cannot pass for an unsplit member in the split check. With no split declared every row is
kept. The warehouse ([[Command growth-database]]) reads the same tables by the same rule.

Beside it, `unified_growth_time.parquet` stacks each member's whole-chamber
`growth_time_analysis` time course (`whole_chamber/time_analysis/[<split>/]all_positions_*.csv`):
one row per position × channel × split × metric × frame, with the cell group, channel and metric
from the filename, the position's `level` and `axis_factor` from the member's own growth rows,
and `hours` since the imaging session's first frame from `Tiff/_frame_times.json` (`time_source`
`acquisition`), or frame × `growth_analysis.time_between_images_min` where a position is not timed
(`constant`). It reads only the splits the member's config
declares (`splits.split_ranges`, plus its `growth_time_analysis.selected_splits`), by folder name:
an earlier run's folder of a split no longer declared, and, once splits are declared, the flat
files of the unsplit run from before, are left out and named in the run's output and in the
result's `time_course_stale_splits`. With no split declared every folder is read. A member without
the stage's output is named and left out of it. Where members' split schemes differ it keeps only the splits the CSV keeps. `unified_explore.py` draws it in its **Growth over time** tab.

### The grouping axis it records

Each per-date table is merged with that experiment's **bound grouping factor** — whatever its config
binds to `analysis.factors.group_by`, read from `Growth_rates_analysis/factors.csv`. Alongside the
factor's own column the aggregate writes two columns that make the axis readable rather than
guessable:

| Column | What it holds |
|---|---|
| `level` | the grouping value for that row, whatever the factor is |
| `axis_factor` | the factor's **name** — `Antibiotic_uM`, `Medium`, `Cm` |

A level is kept as `factors.csv` writes it: a text level spelt `NA`, `None` or `TRUE` stays that
text, never a blank or a Boolean, and a numeric dose stays a number.

A member whose `factors.csv` / `factors.json` are missing or unusable, or bind no factor, falls back to the
older per-position `Growth_rates_analysis/cm_concentrations.csv`: its `Cm` column becomes `level`,
with `axis_factor` `Cm`, and the dose column `chloramphenicol_concentration`. <!-- wiki-term-exempt: real column name -->
A member with neither is named (`No cm_concentrations.csv for: <date> …`) but not refused: its
rows carry blank axis cells beside the other members' values (and the aggregate has no axis
columns at all when no member has an axis). A member read through the older table counts as a
`Cm` axis in the refusal below.

Beside them, each member's **dose** binding (`analysis.factors.dose`, as its `factors.json`
records it), which need not be the grouping factor:

| Column | What it holds |
|---|---|
| `dose` | the row's level of the factor bound to the dose role |
| `dose_factor` | that factor's **name**; both blank on a member that binds no dose |

A member with no `factors.json` at all, read through the older `cm_concentrations.csv`, has `Cm`
as its dose too; a member that has one takes its dose from it, whatever its grouping fell back to. `growth-model`
fits `dose`, never `level`, and refuses a study whose members bind different dose factors; see
[[Command growth-model]] → *The dose axis*. An aggregate written before 2026-11-22 has neither
column.

Downstream commands read `axis_factor` to label and name their outputs after the factor the data
actually varied. Without it the column *spelling* is the only clue, and that is not invertible —
`medium` could equally be a data column.

**Experiments that bound different factors are refused.** Aggregating them would put two different
treatments on one axis: each date contributes only its own level column, so every row is blank in
the other's and a downstream run would silently analyse half the data. `aggregate` stops and names
the disagreeing dates, as it does when the members share no split. Bind the same
`group_by` in each experiment's config, or aggregate only the dates that agree.

An aggregate from an older FriendChip version has neither column; it is a study on the default
`Cm` factor by construction, and every reader falls back to that. See [[Experiment Factors]].

### The data-quality verdict rides along

Each row carries **`dq_trustworthy`** — the `data_quality` stage's own verdict for that
experiment. It is **carried, not filtered**: this file is read by hand, by the unified explorer
and by `growth-significance-multi`, so dropping rows here would be a silent decision made on
their behalf.

Three-valued: `True`/`False` are the stage's answer, and **empty means the stage never ran** —
which is not the same as passing. To match what `growth-database`'s views do, filter on
`dq_trustworthy != False`; for only vouched-for data, filter on `== True`.

### Which splits are a member's dose splits

Each row also carries **`dose_split`** (True/False): whether the row's split is one of the splits its member
declares in `analysis.factors.dose_splits` (sanitised, so `starvedDrug` and `starveddrug` meet), re-stamped from the member's
CURRENT config. A member that declares none stamps False everywhere, which means unknown, not "no dose".
`growth-significance-multi` and `growth-model --growth-data <aggregate>` read it with `identity_role` to couple a
prototroph + auxotroph pair (a chamber whose partner is below `min_cells_per_frame` leaves both strains, in the
member's dose split only; [[Analysis Growth Analysis]] → *A pair leaves together*). An aggregate built
before the column applies no coupling and the stage log says so: rebuild it.

### Each member's declared exclusions ride along

Each row carries **`declared_excluded`** and **`declared_exclusion_reason`** — the member's own
`growth_analysis.excluded_positions` ([[Analysis Growth Analysis]] → *A position you exclude*),
re-stamped from its CURRENT config, so the rows a member's table was analysed under another
declaration with are corrected here (and the member is named: re-run its analysis stages so its
own outputs agree). Carried, not filtered, like `dq_trustworthy`: `growth-significance-multi`,
`growth-model --growth-data <aggregate>` and `unified_explore.py` leave a flagged position out of
every level statistic and name it with its acquisition and reason; the CLI lists them. A member
whose declaration cannot be read (a blank reason, an unselected position) refuses the aggregate,
naming the member.

### Mismatched splits: every split is kept for the members that have it

Splits are media switches, so experiments are compared within a split, never across one. When
the members' splits differ, the aggregate keeps **every** split, each for the members that carry
it, in both outputs (the CSV and `unified_growth_time.parquet`). A member with `baseline`,
`starved` and `starvedDrug` beside one with only `starved` and `starvedDrug` gives an aggregate
whose `baseline` rows are the first member's alone: that split rests on one acquisition fewer,
and nothing downstream pools it with another split. Each split some members lack is named with
its member count, on the console (`Split schemes differ: every split kept for the members that
have it; …`, then `Split <name>: <k> of <n> members (absent from …)`) and as a warning in the log.
A row with a blank split label in a split member's table is no split and is left out. The
aggregate stops only when the members share **no** split at all (an unsplit member beside a split
one included), naming every member's splits. A member's splits are read after its rows of an
undeclared split are left out (see above), so an earlier run's split takes no part in this check.

Each member is keyed on its **acquisition** (date + instrument). Keyed on the bare date, two
members imaged on the same date on two instruments would overwrite each other and a genuine
difference between them would go unseen. The messages name the instrument, when one is recorded, as well as the date.

### The notebook that reads it

A run with `--base-dir` installs **`unified_explore.py`** into that directory, and one with
`--study` (and no `--base-dir`) into the study directory (replacing an older copy), whatever `--output` says; a run with
`--roots` alone installs none. It is the
growth-rate view of a study — one experiment configuration at a time, per split, with the
Greulich fit and a comparison canvas; every other analysis is in [[Command growth-database]]'s
`study_explore.py`. The layout is shared with the other two explorers — see [[Command explore]]
→ *The three explorers*.

```bash
marimo edit --sandbox unified_explore.py    # from the study root — editor
marimo run  --sandbox unified_explore.py    # app view
```
