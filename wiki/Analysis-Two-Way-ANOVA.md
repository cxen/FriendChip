# Analysis: Two-Way ANOVA (biological replicates)

> Task-first guide: [[Guide Compare Doses and Replicates]].

**Command:** `growth-significance-multi` · **Env:** `bioio` · **Input:** `unified_growth_data.csv`

The cross-experiment statistics. Where [[Analysis Growth Significance]] tests one dated experiment,
this pools **multiple dated replicates** and runs a two-way ANOVA — the scientifically correct way to
generalise a finding beyond a single experiment day. See [[Command growth-significance-multi]] for
flags.

## What you do with it

You have several dated acquisitions of one study, pooled by [[Command aggregate]], and want to know
whether the grouping level changes each cell type's growth in a way that holds across them.

- Pool the acquisitions, then run `growth-significance-multi` on the study (*Prerequisite*, under
  Reference; flags in [[Command growth-significance-multi]]).
- Read the level term of each cell type's block ANOVA first, then the CLD letters and the 95% CIs
  for which levels differ.
- On a numeric dose with a zero, read `norm_summary`'s per-dose ratio test for whether a dose
  differs from the drug-free level.

## Reading the figures

Each figure is written for both metrics (`{metric}_`-tokened) into
`<scope>/growth_significance_multi/[<split>/]`; the `norm_` copy only on a numeric dose axis with a
zero.

| Figure | What it shows | How to read it |
|---|---|---|
| `raw_vs_<axis>_<CellType>_<metric>_<scope>[_<split>].png`, `norm_vs_<axis>_<CellType>_<metric>_<scope>[_<split>].png` | A box and strip plot per level for one cell type, with the CLD letters | Levels that share a letter do not differ. In the `norm_` figure level 0 is a point at 1 with no error bar: it is the reference, and the tests compare the dosed levels |
| `raw_effect_sizes_<metric>_<scope>[_<split>].png`, `norm_effect_sizes_<metric>_<scope>[_<split>].png` | Partial η² per cell type, one bar per block-ANOVA term | The level bar is the result; a large replicate bar says the acquisitions differ in overall level, which the block already charges |
| `growth_rate[_all_windows]_raw_growth_rates_<scope>[_<split>].png`, `growth_rate[_all_windows]_norm_growth_rates_<scope>[_<split>].png` (numeric dose with a zero only) | Each acquisition as a faint dotted line under the per-level mean ± SD across acquisitions for each cell type | An effect that holds across acquisitions shows as dotted lines following the mean; one line departing from the rest is the acquisition driving the spread |

## How to interpret

1. **The level term is the result.** A significant level effect means the bound factor changes
   growth for *that cell type*, with between-acquisition variation already charged to the block.
2. **The replicate term is bookkeeping.** A large one says the acquisitions differ in overall
   level — usually worth knowing, never the finding. It is in the model to shrink the error.
3. **Comparing the two strains is a comparison ACROSS tables**, not a term inside one. Read each
   cell type's rows of the summary CSV and its CLD; where the levels a cell type covers differ, say so rather than
   reading the two rankings as if they were one test.
4. **Look at the CLD + CIs** to see *which* levels drive a significant term.
5. **Both metrics** — as everywhere, a result that appears only in the signed metric points at the
   stalled subpopulation (see [[Analysis Growth Rate Metric]]).
6. **Read the `norm_*` tests as dosed levels against each other, plus one test per dose against
   the baseline.** Level 0 is each acquisition's own reference (its ratio is 1 by construction), so
   it is not a group in the normalised ANOVA, Tukey or block ANOVA. "Does this dose differ from the
   drug-free level?" is `norm_summary`'s per-dose `ratio_test_p_holm`; the `raw_*` tests still
   include level 0 as a group. See [[Command growth-significance-multi]]. A normalised figure says
   so on its foot ("Level 0 is the reference"); a second line, "Also counted at …", means its
   numbers move when the sparse gate is raised to the sensitivity count, and `norm_summary`'s
   `*_min_cells_40` columns give the numbers at that count.

## Next step

- To fit the dose-response across the same acquisitions, run `growth-model --base-dir` on the study
  ([[Analysis Growth Model]]).
- For the flags, the output files and what a run leaves out, see
  [[Command growth-significance-multi]].
- To compare with one experiment's own tests, see [[Analysis Growth Significance]].

## Background

### What question it answers

*Does the grouping level (usually a drug dose) change a cell type's growth rate in a way that holds
across independent acquisitions, and does each dose differ from no drug?* A single experiment
cannot say whether an effect is reproducible; it might be a one-day fluke. This analysis treats
each **acquisition** as a biological replicate and asks the question against the scatter between
acquisitions, not between chambers.

### Where the method comes from

All of them are standard statistics, computed with statsmodels and SciPy except the compact letter
display, which FriendChip implements itself. The
one-way ANOVA, Tukey HSD, the compact letter display and η² are the same as in one experiment, and
[[Analysis Growth Significance]] → *Background* gives their origins.

| Method | Origin |
|---|---|
| Two-way ANOVA of a randomized block design (level + block, additive) | Fisher (1935), *The Design of Experiments* |
| Dunnett's many-to-one test (raw view) | Dunnett (1955), *J. Am. Stat. Assoc.* |
| Holm's step-down correction (normalised view) | Holm (1979), *Scand. J. Stat.* |
| The replicate as the unit, not the cell or the chamber | Hurlbert (1984), *Ecol. Monogr.* (pseudoreplication) |
| The two-way ANOVA across level and replicate, the level-0 normalisation and the level-means overlay | inherited from the Image Analysis Applet, on which FriendChip builds |

### Why it is used here

By treating each acquisition as a biological replicate, the two-way ANOVA partitions variance
into:

- **Main effect of the grouping level**: does the bound factor (a drug dose, a medium, whatever
  `analysis.factors.group_by` names) change growth, averaged over replicates?
- **Main effect of replicate**: do the acquisitions differ, averaged over level? This is the
  **block** term, and it is there to be removed from the error, not to be interpreted.

**The two factors are level and replicate, not dose and strain, and there is no interaction
term.** It is an *additive randomized-block* design, fitted **once per cell type** (the cell type
each row holds, not its channel: see [[Command growth-significance-multi]] → *Groups are cell types,
not channels*). So each strain gets its own table and no term compares them: there is no dose ×
strain interaction, so this command does not perform a between-strain test.

**To compare the strains, read the two cell types' tables side by side** (the per-level means and
95% CIs are in the summary CSV for each), or, to ask whether swapping one strain changes the dose
response (two pairings whose strains differ in drug sensitivity, say), compare *experiments*: the two are
different acquisitions, and the contrast between their dose responses is what
[[Analysis Growth Model]] and the cross-experiment warehouse are for.

Crediting *replicate* (not *cell* or *position*) as the unit avoids pseudoreplication: thousands of
cells from one day are not thousands of independent observations. The replicate is one
**acquisition**: the date, plus the microscope where the aggregate records one, because the same
pair imaged the same day on two instruments is two ordinary replicates. The chambers (positions)
within one (replicate, level, cell type) are **media-coupled technical replicates** (same aliquot,
same diffusible metabolites), so before any test the runner **collapses them to one value per
(replicate, level, cell type)**: the mean of the chamber means, each chamber weighted equally. The
residual is then the level × replicate interaction, which is exactly why that interaction is not
also a fitted term: it *is* the error term. Feeding per-chamber rows would build an
anticonservative error term from those pseudoreplicates. For a within-experiment descriptive
summary (which *does* keep per-position spread), use [[Analysis Growth Significance]] instead.

On a numeric dose with a zero, a second, **normalised** view divides each value by its own
acquisition's level-0 value, so acquisitions with different baseline growth are compared as
ratios. Level 0 is then 1 in every acquisition, a reference rather than a sample, so it is tested
against by a one-sample test per dose, not entered as a group.

### The mathematics

**Notation:** y_ra = the collapsed value of acquisition r at level a (one cell type, one split,
one scope); k = the number of levels in the test, R = the number of acquisitions.

```
Collapse      y_ra = mean over the chambers of (r, a) of the chamber's mean rate

Block ANOVA   y_ra = μ + α_a + β_r + ε_ra          (ordinary least squares, Type-II sums of squares)
              formula  response ~ C(level_label) + C(biological_replicate)
              rows of the two-way CSV: C(level_label), C(biological_replicate), Residual
              F_level = (SS_level/(k − 1)) / MS_resid,   F_block = (SS_block/(R − 1)) / MS_resid
              df_resid = N − k − R + 1   (N = values present; (k − 1)(R − 1) when every cell is present)
              needs R ≥ 2 and k ≥ 2
Effect sizes  η²_term = SS_term / (SS_level + SS_block + SS_resid)
              partial η²_term = SS_term / (SS_term + SS_resid)

One-way, Tukey  on the y_ra grouped by level only (the block is not in these)
Summary       per level: mean, sd (ddof 1), SEM = sd/√n,  95% CI = mean ± t₀.₉₇₅,ₙ₋₁·SEM

Dunnett (raw) each dosed level against level 0, two-sided, family-wise over the dosed levels
              (SciPy, quasi-Monte-Carlo p, fixed seed)

Normalised    q_ra = y_ra / y_r0          y_r0 = the level-0 value, strictly positive
Ratio test    per dose a ≠ 0:  t = mean(ln q_ra) / (sd(ln q_ra)/√n),   df = n − 1
              estimate = exp(mean ln q_ra)  (the geometric mean ratio)
              if any dosed ratio of the cell type is ≤ 0: t test of q_ra − 1 for the whole family
Holm          sort the cell type's m tested p-values p₍₁₎ ≤ … ≤ p₍ₘ₎;
              p_holm₍ᵢ₎ = max over j ≤ i of min(1, (m − j + 1)·p₍ⱼ₎)
```

- In the normalised view the one-way ANOVA, Tukey and block ANOVA run on the **dosed** levels
  only (marked `reference_level_excluded`); with fewer than two dosed levels they are skipped.
- A dose with fewer than 2 acquisitions, or with identical ratios, is not tested and says so in
  `ratio_test`.
- The significance level α for Tukey and Dunnett is 0.05 unless `--alpha` sets it.

### What it cannot tell you

- **It does not compare strains.** Each cell type has its own tables; see *How to interpret* #3.
- **The one-way ANOVA and Tukey ignore the block.** Acquisition-to-acquisition shifts stay in their
  error, so they are more conservative than the level term of the block ANOVA when acquisitions
  differ.
- **No ordering is assumed.** The level term treats doses as categories, so a steady trend over
  small steps can pass with no significant pair; [[Analysis Growth Model]] fits a trend.
- **Few acquisitions mean little power.** With R acquisitions the error has about (k − 1)(R − 1)
  degrees of freedom; two or three acquisitions detect only large effects.
- **Splits and scopes are never pooled**: each is its own analysis (see *Re-running*).

## Reference

### What it reports

- **Two-way ANOVA table**, per cell type — F, p and df for the grouping level and for the replicate
  block. No strain term, no interaction term.
- **Effect-size CSV**: η² and partial η² of each block-ANOVA term, per cell type.
- **One-way ANOVA CSV** (per the simpler decomposition) with `df_between` / `df_resid`.
- **Tukey HSD + CLD** post-hoc comparisons.
- **Dunnett table** (`raw_dunnett_<cell type>_*`, raw view, numeric dose with a zero only): each
  dose against level 0.
- **Summary CSV** with group means and **95% CIs**, per acquisition and over all of them; in the
  normalised view (`norm_summary_*`) each dosed level's row also carries its ratio test
  (`ratio_test_*`, Holm-adjusted in `ratio_test_p_holm`).
- **Per-level means CSVs** (`<metric>_raw_cell_type_means`, `<metric>_raw_replicate_means`, and the
  `norm` pair).
- **Figures**, for both metrics (`{metric}_`-tokened): a box + strip plot per cell type over the
  levels with the CLD letters, a partial η² bar chart of the block-ANOVA terms, and, on a numeric
  dose axis with a zero only, a **replicate overlay**: each acquisition as a faint dotted line on one
  axis, under the per-level mean ± SD across acquisitions for each cell type.

### Re-running: superseded files are removed

Each run clears its own previous output files from the directory it is about to write into,
then writes the new set. Without this, anything that changes an output *name* — the grouping
axis's slug, a metric token, a split suffix, a correlation method — would leave BOTH spellings on
disk, the old one indistinguishable from the current result except by its timestamp.
`friendchip status` cannot see it: a verifier asks only whether the files it expects are
present, and has no opinion about extra ones.

Only this analysis's own file families are touched — a file you put in the directory yourself
is left alone — and the clear runs only once the run has something to write, so a request that
cannot be run (a metric column missing from the table, no values in it, missing level metadata,
acquisitions that share no split) never deletes a previous good result.

The one way to narrow a run is `--metric`: a run on one metric leaves the other metric's files
alone. Nothing else narrows it. Acquisitions, positions, channels, splits and
scopes are whatever rows the study table holds, so each run rewrites its files from the table as
it is now, and a split or scope the table no longer holds is cleared (below).

A verdict on the **data** is different: the earlier result described data that no longer
qualifies, so it is removed. The files of the metrics the run was asked for go, with the reason
in the log, when:

- every acquisition is judged untrustworthy by data_quality: the scope's folder and every split
  folder in it are cleared, the scope is skipped and the other scopes are analysed;
- every row of a split (or of an unsplit table) is a sparse channel or declared excluded: that
  folder is cleared, the split is skipped and the other splits and scopes are analysed (when no
  scope or split could be analysed at all, the run is a stated skip, not an error);
- a metric does not apply to the scope (the cell-number rate on an interface scope): its files
  there are removed and the scope is skipped;
- a split is gone from the table (the root folder's files go once the table is split, the split
  folders' once it is not), or a scope is gone from the study aggregate: those folders are
  cleared, and one left empty is removed.

The other metric's files are never touched by these clears. None of these verdicts stops the
run: every scope and split is reached, so none keeps an earlier result its data no longer
supports.

### Prerequisite

Pool your dated experiments first:

```bash
pixi run -e bioio friendchip aggregate --base-dir /studies/<study>
```

(see [[Analysis Cross-Experiment Aggregation]]). This is **not** part of `reanalyse` (which is
single-experiment) — run it explicitly once you have replicates.
