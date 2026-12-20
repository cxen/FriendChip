# Analysis: Two-Way ANOVA (biological replicates)

> Task-first guide: [[Guide Compare Doses and Replicates]].

**Command:** `growth-significance-multi` · **Env:** `bioio` · **Input:** `unified_growth_data.csv`

The statistics across experiments. [[Analysis Growth Significance]] tests one dated experiment. This
analysis pools **several dated replicates** and tests whether a finding holds beyond a single experiment
day. Flags and files: [[Command growth-significance-multi]].

## What you do with it

You have several dated acquisitions of one study, pooled by [[Command aggregate]], and want to know whether
the grouping level changes each cell type's growth in all of them.

- Pool the acquisitions, then run `growth-significance-multi` on the study.
- Read the level term of each cell type's two-way ANOVA first, then the compact letter display (CLD) and
  the 95% CIs for which levels differ.
- On a numeric dose with a zero, read `norm_summary`'s per-dose ratio test for whether a dose differs from
  the drug-free level.

## Reading the figures

Each figure is written for both metrics into `<scope>/growth_significance_multi/[<split>/]`. The `norm_`
copy is written only on a numeric dose axis with a zero.

| Figure | What it shows | How to read it |
|---|---|---|
| `raw_vs_<axis>_<CellType>_<metric>_<scope>[_<split>].png`, `norm_vs_<axis>_<CellType>_<metric>_<scope>[_<split>].png` | A box and strip plot per level for one cell type, with the CLD letters | Levels that share a letter do not differ. In the `norm_` figure level 0 is a point at 1 with no error bar: it is the reference, and the tests compare the dosed levels |
| `raw_effect_sizes_<metric>_<scope>[_<split>].png`, `norm_effect_sizes_<metric>_<scope>[_<split>].png` | Partial η² per cell type, one bar per term of the two-way ANOVA | The level bar is the result. A large replicate bar says the acquisitions differ in overall level, which the model already accounts for |
| `growth_rate[_all_windows]_raw_growth_rates_<scope>[_<split>].png`, `growth_rate[_all_windows]_norm_growth_rates_<scope>[_<split>].png` (numeric dose with a zero only) | Each acquisition as a faint dotted line under the per-level mean ± SD across acquisitions, for each cell type | An effect that holds across acquisitions shows as dotted lines following the mean. One line apart from the rest is the acquisition driving the spread |

## How to interpret

1. **The level term is the result.** A significant level effect means the bound factor changes growth for
   *that cell type*, with the variation between acquisitions already accounted for.
2. **The replicate term is bookkeeping.** A large one says the acquisitions differ in overall level. It is
   in the model to shrink the error, and is never the finding.
3. **Comparing the two strains is a comparison ACROSS tables**, not a term inside one. Read each cell type's
   rows of the summary CSV and its CLD. Where the two cell types cover different levels, say so.
4. **Look at the CLD and the CIs** to see *which* levels drive a significant term.
5. **Compare both metrics.** A result only in the signed metric points at a stalled subpopulation
   ([[Analysis Growth Rate Metric]]).
6. **In the `norm_*` tests, level 0 is the reference, not a group.** The ANOVAs and Tukey compare the dosed
   levels with each other. "Does this dose differ from the drug-free level?" is `norm_summary`'s per-dose
   `ratio_test_p_holm`. The `raw_*` tests include level 0 as a group. The foot of a normalised figure can
   carry two lines:
   - "Level 0 is the reference": as above.
   - "Also counted at …": the figure's numbers change when only chambers with more cells count.
     `norm_summary`'s `*_min_cells_40` columns give them.

## Next step

- To fit the dose-response across the same acquisitions, run `growth-model --base-dir` on the study
  ([[Analysis Growth Model]]).
- For the flags, the output files and what a run leaves out, see [[Command growth-significance-multi]].
- To compare with one experiment's own tests, see [[Analysis Growth Significance]].

## Background

### What question it answers

*Does the grouping level (usually a drug dose) change a cell type's growth rate in a way that holds across
independent acquisitions, and does each dose differ from no drug?* A single experiment cannot say whether
an effect is reproducible. This analysis treats each **acquisition** as a biological replicate, and
compares the effect with the scatter between acquisitions, not between chambers.

### Where the method comes from

All of them are standard statistics, computed with statsmodels and SciPy; FriendChip implements the compact
letter display itself. [[Analysis Growth Significance]] → *Background* gives the origins of the one-way
ANOVA, Tukey HSD, the compact letter display and η².

| Method | Origin |
|---|---|
| Two-way ANOVA of a randomized block design (level + block, additive) | Fisher (1935), *The Design of Experiments* |
| Dunnett's many-to-one test (raw view) | Dunnett (1955), *J. Am. Stat. Assoc.* |
| Holm's step-down correction (normalised view) | Holm (1979), *Scand. J. Stat.* |
| The replicate as the unit, not the cell or the chamber | Hurlbert (1984), *Ecol. Monogr.* (pseudoreplication) |
| The two-way ANOVA across level and replicate, the level-0 normalisation and the level-means overlay | inherited from the Image Analysis Applet, on which FriendChip builds |

### Why it is used here

The model is an additive randomized-block design, fitted **once per cell type**. It divides the variance
into two terms and an error:

- **Level**: does the bound factor (`analysis.factors.group_by`: a drug dose, a medium) change growth,
  averaged over replicates?
- **Replicate**, the **block** term: do the acquisitions differ, averaged over the levels? The term takes
  this variation out of the error.

**There is no strain term and no dose × strain interaction.** To compare the strains, read the two cell
types' tables side by side. To ask whether swapping one strain changes the dose response (two pairings whose
strains differ in drug sensitivity, say), compare the dose responses of the two studies with
[[Analysis Growth Model]] and [[Command growth-database]].

**The unit is the acquisition**: the date, plus the microscope where the aggregate records one. Thousands of
cells from one day are not thousands of independent observations. The chambers of one acquisition are
**technical replicates** too (same aliquot, same diffusible metabolites). The command therefore averages
them to one value per (replicate, level, cell type) before any test, each chamber weighted equally. The
error is then the level × replicate interaction, which cannot also be a fitted term.

On a numeric dose with a zero, a second, **normalised** view divides each value by its own acquisition's
level-0 value. Acquisitions with different baseline growth are then compared as ratios.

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

- In the normalised view the one-way ANOVA, Tukey and two-way (block) ANOVA run on the **dosed** levels only
  (marked `reference_level_excluded`). With fewer than two dosed levels they are skipped.
- A dose with fewer than 2 acquisitions, or with identical ratios, is not tested and says so in
  `ratio_test`.
- The significance level α for Tukey and Dunnett is 0.05 unless `--alpha` sets it.

### What it cannot tell you

- **It does not compare strains.** Each cell type has its own tables (*How to interpret* #3).
- **The one-way ANOVA and Tukey ignore the block.** Shifts between acquisitions stay in their error. They are
  therefore more conservative than the level term of the two-way ANOVA when acquisitions differ.
- **No ordering is assumed.** The level term treats doses as categories, and a steady trend over small steps
  can pass with no significant pair. [[Analysis Growth Model]] fits a trend.
- **Few acquisitions mean little power.** With R acquisitions the error has about (k − 1)(R − 1) degrees of
  freedom. Two or three acquisitions detect only large effects.
- **Splits and scopes are never pooled**: each is its own analysis.

## Reference

### What it reports

| Table | What it answers |
|---|---|
| Two-way ANOVA, per cell type | F, p and df for the grouping level and for the replicate |
| Effect sizes | η² and partial η² of each two-way term, per cell type |
| One-way ANOVA | The level alone, without the replicate term (`df_between` / `df_resid`) |
| Tukey HSD, with the CLD on the figures | Which levels differ |
| Dunnett (raw view, numeric dose with a zero) | Each dose against level 0 |
| Summary | Means and **95% CIs**, per acquisition and over all of them. In `norm_summary_*`, each dosed level also has its ratio test (`ratio_test_*`) |
| Means (`…_cell_type_means`, `…_replicate_means`) | The values the overlay figure draws |

File names and columns: [[Command growth-significance-multi]] → *Output files*.

### Re-running: superseded files are removed

Each run replaces its own previous files, including those under an older name (another grouping factor, say).
Each run reads the study table as it is now: only `--metric` narrows a run.

**What stays:**

- Only this analysis's own files are cleared: a file you put in the directory yourself is left alone.
- A request that cannot be run never deletes a previous good result: a metric column missing from the
  table or with no values in it, missing level metadata, or acquisitions that share no split.
- With `--metric`, a run on one metric leaves the other metric's files alone.

**What is removed with nothing in its place.** When the table no longer supports an earlier result, the
files of the requested metrics go, with the reason in the log:

| When | What is cleared |
|---|---|
| Every acquisition is judged untrustworthy by `data_quality` | The scope's folder and every split folder in it |
| Every row of a split (or of an unsplit table) is a sparse channel or declared excluded | That folder |
| A metric does not apply to the scope (the cell-number rate on an interface scope) | That metric's files in the scope |
| A split is gone from the table | The split's folder. The unsplit files go once the table is split, and the split folders once it is not |
| A scope is gone from the study aggregate | The scope's folder |

A folder left empty is removed. The other metric's files are never touched by these clears. The remaining
scopes and splits are analysed. When nothing could be analysed at all, the run is a stated skip, not an
error.

### Prerequisite

Pool your dated experiments first ([[Analysis Cross-Experiment Aggregation]]):

```bash
pixi run -e bioio friendchip aggregate --base-dir /studies/<study>
```

`reanalyse` works on one experiment and runs neither command: run them once you have replicates.
