# Analysis: Cross-Experiment Aggregation

**Command:** `aggregate` · **Env:** `bioio` · **Output:** `unified_growth_data.csv`

Not an analysis in itself — it's the **bridge** from single-experiment results to replicate-aware
statistics. It pools the `growth_data.csv` tables from several dated experiments of the same study into
one `unified_growth_data.csv`, each row tagged with the acquisition it came from (`date` and
`microscope`). See [[Command aggregate]] for flags and the full column list.

## What you do with it

You have several dated experiments of one study, each analysed by `growth_analysis`, and want
replicate-aware statistics. `aggregate` pools their `growth_data.csv` tables into one
`unified_growth_data.csv`, every row still naming its acquisition and scope.

- Run it on the study (*Workflow*, under Reference; flags in [[Command aggregate]]).
- Check what the pooled table holds before testing it: how many acquisitions, and which splits each
  one has (*How to interpret* below).

## Reading the figures

`aggregate` draws no figure. The figures of the pooled table are drawn by the commands that read
it: [[Analysis Two-Way ANOVA]] → *Reading the figures*, and [[Analysis Growth Model]].

## How to interpret

- **Replicate is the unit.** When you read a cross-experiment result, the n that matters is the number
  of *acquisitions* (date + microscope: one pair imaged on two microscopes on the same day is two),
  not the number of cells. Effects that hold across acquisitions are the robust ones.
- **Between-replicate spread** in the pooled data is itself informative — large day-to-day variation
  means single-experiment conclusions are fragile.
- The signed vs positive-only distinction ([[Analysis Growth Rate Metric]]) carries through; both
  columns are aggregated so downstream tools can fit either.

## Next step

Run the replicate-aware statistics on the pooled table, with the study directory as `--base-dir`:

- **[[Analysis Two-Way ANOVA]]** (`growth-significance-multi`): does the level change each cell
  type's growth across acquisitions.
- **[[Analysis Growth Model]]** (`growth-model`): the pooled dose-response fit per cell type and
  scope.

## Background

### What question it answers

*Which rows, from which acquisitions, make up a study?* It answers no biological question itself.
It builds the one table that the replicate-aware statistics read, with every row still saying
which acquisition, position, channel, split and scope it came from.

### Where the method comes from

Stacking every replicate's growth rates into one table, each row tagged with its replicate, is
inherited from the Image Analysis Applet, on which FriendChip builds. Using the replicate rather
than the cell as the unit of a cross-experiment test follows Hurlbert (1984), *Ecol. Monogr.*,
on pseudoreplication.

### Why it is used here

A single acquisition (one date on one microscope) is **one biological replicate**. To claim a
finding generalises, and to run statistics that don't pseudoreplicate by treating every cell as
independent, you need multiple replicates pooled with their replicate identity preserved.
`aggregate` does exactly that, and nothing more: the decision of how to weigh positions and
acquisitions belongs to the analysis that reads the table, which can then be re-run on the same
rows without re-aggregating.

### The mathematics

There is none. The table is a union of rows:

```
unified = ∪ over members m, over scopes s of  growth_data(m, s)  +  stamps(m, s)
row     = one (position, channel, split) of one member, one scope: its rates as the member wrote them
stamps  = scope, date, microscope, strain_condition, experiment_group, expt_config,
          the grouping level + axis_factor, the dose + dose_factor,
          dq_trustworthy, cell identity,
          declared_excluded (+ reason), dose_split
```

What it **does**: copies every row of a declared split verbatim (rates, `cells_per_frame_median`,
the biomass-weighted and cell-number columns, blank where a member predates them) and stamps it as above. Each stamp
comes from the member itself: the declared exclusions, dose splits, experiment type and group
from its current config (and sample sheet); the level and the dose from its factor files; `dq_trustworthy` from its data_quality
verdict; the cell identity from its identity record (the sample sheet when it has none). What it **refuses or drops**: a set of members that bind different
grouping factors (an error); members that share no split at all (an error); and a member's
rows of a split its config no longer declares, named per member (an earlier run's). When split
schemes differ, every split is kept for the members that have it, and each split some members
lack is named with its member count.

What it does **not** do: it averages nothing, applies no sparse-chamber, declared-exclusion or
data_quality gate (it stamps the flags those gates read), normalises nothing and runs no test.
The collapse to one value per acquisition, the gates and the statistics all happen downstream.

### What it cannot tell you

- **A row is a chamber, not a replicate.** Counting rows overstates n; the downstream analyses
  collapse to acquisitions first (see *How to interpret*).
- **It does not check that members are comparable** beyond the grouping factor and the split
  names: a different medium recipe or imaging setup under the same split name is pooled as given.
- **A stale member stays stale.** Rows are what each member's last `growth_analysis` wrote; a member
  analysed with older settings or before a column existed carries that into the table.

## Reference

### What it produces

`unified_growth_data.csv` — every member experiment's `growth_data.csv` tables concatenated: the
whole chamber's and each interface scope's the member recorded, each row carrying its `date` and
`microscope` alongside position, channel, split, the grouping level, and the growth columns (both
metrics). The rows sit under a **`scope`** column (`whole_chamber`, `interface_<R>um`,
`interface_both_<R>um`). **Never pool scopes**: an interface scope's rows are a subset of cells
the whole chamber already holds, so filter or group by `scope` as you would by `split_label`.
[[Command aggregate]] lists every column. It is the required input for:

- **[[Analysis Two-Way ANOVA]]** (`growth-significance-multi --base-dir`) — replicate-aware level ×
  acquisition-block test, one fit per cell type and scope (no strain term, no interaction).
- **[[Analysis Growth Model]]** (`growth-model --base-dir`) — pooled Greulich fit per cell type and
  scope. With two or more acquisitions its confidence intervals rest on the spread across them; a
  single acquisition still fits, but its intervals are only the spread across that chip's positions.

Beside it, `unified_growth_time.parquet` stacks each member's whole-chamber growth time course (the
`growth_time_analysis` output: mean growth rate per position and frame, with `hours` on that
acquisition's own clock), its splits chosen by the same rule as the CSV's rows; it is absent when
no member has one.

### Workflow

```bash
# 1. Each dated experiment already has growth_data.csv (from growth_analysis / reanalyse)
# 2. Pool them — one tree of dated experiments:
pixi run -e bioio friendchip aggregate --base-dir /studies/<study>
#    or, across microscopes, a study directory holding friendchip_study.json:
#    pixi run -e bioio friendchip aggregate --study /studies/<study>
# 3. Run cross-experiment stats:
pixi run -e bioio friendchip growth-significance-multi --base-dir /studies/<study> --expt-config ProtAux
pixi run -e bioio friendchip growth-model               --base-dir /studies/<study>
```

When the same pair was imaged on more than one microscope, its dates sit in more than one tree and
`--base-dir` reaches only one. `--study` reads a study directory whose `friendchip_study.json`
include globs span every instrument ([[Command study]]); the output lands beside the registry, so
that directory is the `--base-dir` of the two commands after it.
