# Analysis: Cross-Experiment Aggregation

**Command:** `aggregate` · **Env:** `bioio` · **Output:** `unified_growth_data.csv`

Aggregation is the **bridge** from the results of single experiments to statistics across replicates. It
stacks the growth tables of several dated experiments of one study into one table. Each row is tagged with
the acquisition it came from: its `date` and `microscope`.

## What you do with it

You have several dated experiments of one study, each analysed by `growth_analysis`.

- Run `aggregate` on the study (*Workflow* below; every flag and column is in [[Command aggregate]]).
- Before you test the table, check how many acquisitions it holds and which splits each one has.

## Reading the figures

`aggregate` draws no figure. The commands that read its table draw them: [[Analysis Two-Way ANOVA]] →
*Reading the figures*, and [[Analysis Growth Model]].

## How to interpret

- **The replicate is the unit.** The n that matters is the number of *acquisitions* (a date on a
  microscope), not the number of cells. One pair imaged on two microscopes on one day is two acquisitions.
  Effects that hold across acquisitions are the robust ones.
- **The spread between replicates is informative.** Large variation from day to day means that conclusions
  from a single experiment are fragile.
- **Both growth rates are in the table**, signed and positive-only ([[Analysis Growth Rate Metric]]), and
  later commands can use either.

## Next step

Run the statistics across replicates, with the study directory as `--base-dir`:

- **[[Analysis Two-Way ANOVA]]** (`growth-significance-multi`): does the level change each cell type's
  growth across acquisitions?
- **[[Analysis Growth Model]]** (`growth-model`): the pooled dose-response fit per cell type and scope.

## Background

### What question it answers

*Which rows, from which acquisitions, make up a study?* Aggregation answers no biological question itself.

### Where the method comes from

Stacking every replicate's growth rates into one table, each row tagged with its replicate, is inherited from
the Image Analysis Applet, on which FriendChip builds. Using the replicate and not the cell as the unit of a
test follows Hurlbert (1984), *Ecol. Monogr.*, on pseudoreplication.

### Why it is used here

One acquisition is **one biological replicate**. To claim that a finding generalises, you need several
replicates pooled with their identity preserved. Statistics that treat every cell as independent
pseudoreplicate. `aggregate` leaves the weighing of positions and acquisitions to the analysis that reads the
table.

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

- **It copies** every row of a declared split as the member wrote it, and stamps the row from the member's
  own files.
- **It refuses** members that were grouped by different factors, and members that share no split.
- **It leaves out and names** rows of a split the config no longer declares.
- **It leaves out and names** every row of a member re-tracked since its growth tables were written
  ([[Command aggregate]] → *A member re-tracked since its growth analysis is left out*).
- **It names** each split that some members lack, with its member count, and keeps it for the others.

Aggregation averages nothing, normalises nothing and runs no test. It applies no gate for sparse chambers,
declared exclusions or data quality: it stamps the flags those gates read. Later commands apply them and
collapse the rows to one value per acquisition.

### What it cannot tell you

- **A row is a chamber, not a replicate.** Counting rows overstates n.
- **Members may still not be comparable.** Only the grouping factor and the split names are compared. A
  different medium recipe or imaging setup under the same split name is pooled as given.
- **A member analysed with older settings stays so.** Rows are what each member's last `growth_analysis`
  wrote. Only a member whose tracking was rebuilt since is left out.

## Reference

### What it produces

`unified_growth_data.csv` holds every member's growth tables: the whole chamber's, and each interface scope's
under the column **`scope`** (`whole_chamber`, `interface_<R>um`, `interface_both_<R>um`). **Never pool
scopes**: the rows of an interface scope are a subset of the cells the whole chamber already holds. Filter or
group by `scope`, as by `split_label`. [[Command aggregate]] lists every column. Two commands need the file:

- **[[Analysis Two-Way ANOVA]]** (`growth-significance-multi --base-dir`): tests the level with the
  acquisition as a block, one fit per cell type and scope. It has no strain term and no interaction.
- **[[Analysis Growth Model]]** (`growth-model --base-dir`): a pooled Greulich fit per cell type and scope.
  With two or more acquisitions its confidence intervals rest on the spread across them. With one, they are
  only the spread across that chip's positions.

Beside the table, `unified_growth_time.parquet` holds each member's whole-chamber growth rate per position and
frame, with `hours` on that acquisition's own clock. It is absent when no member has a time course.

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

`--study` reads the dates of every microscope ([[Command study]]). Its output lands beside the registry, and
that directory is then the `--base-dir` of the last two commands.
