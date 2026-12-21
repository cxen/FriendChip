# Analysis: Growth Significance

> Task-first guide: [[Guide Compare Doses and Replicates]].

**Stage:** `growth_significance` · **Env:** `bioio` · **Output:** `Growth_rates_analysis/<scope>/significance/`

The statistics of one experiment. The stage reads the growth rates in `growth_data.csv` and tests
whether the levels of the grouping factor (usually drug doses) differ, with effect sizes and several
views of the same data.

Both growth-rate metrics are tested by default (`metric = both`), and the metric is in each file name.
See [[Analysis Growth Rate Metric]].

## What you do with it

You have one experiment's growth table from `growth_analysis` and want to know whether the levels
differ in growth rate, which pairs differ, and by how much.

- Run the `growth_significance` stage once `growth_analysis` has written each scope's
  `growth_data.csv`.
- Read the CLD letters on the box plot first, then the effect sizes beside the p-values, then the
  per-cell distributions.
- On a numeric dose axis with a zero, read the Dunnett table for which doses differ from the drug-free
  level, and the mixed-effects slope for how growth changes per unit of dose.
- Read each scope and each split on its own: they are never pooled.

## Reading the figures

Each figure is written into `<scope>/significance/[<split>/]`, once per metric. The per-cell figures
(`percell_…`) are drawn once, on the signed rate.

| Figure | What it shows | How to read it |
|---|---|---|
| `vs_<axis>_<channel>_<metric>_<scope>[_<split>].png` | A box and strip plot per level, with compact letter display (CLD) letters and brackets | Levels that share a letter do not differ. A bracket with stars marks a pair the Tukey test separated |
| `effect_sizes_eta2_<metric>_<scope>[_<split>].png` | η² per cell type as bars, with dashed lines at the small / medium / large benchmarks (0.01 / 0.06 / 0.14) | The share of the variance the level explains. A significant test with a small η² is a real but small difference |
| `mean_ci95_vs_<axis>_<channel>_<metric>_<scope>[_<split>].png` | Level means ± 95% CI against the dose; numeric axis only | The shape of one channel's dose response |
| `strain_overlay_vs_<axis>_<metric>_<scope>[_<split>].png` | Every channel's mean ± 95% CI on one axis; numeric axis only | The two strains' responses side by side |
| `strain_paired_scatter_<metric>_<scope>[_<split>].png` | Each position's growth of the two strains, the prototroph on x and the auxotroph on y, with the y=x line, coloured by level. Drawn for exactly two strain channels | Points off the line show one strain consistently out-growing the other. On a categorical axis the colour is the level's rank |
| `percell_growth_distribution_<channel>_<scope>[_<split>].png` | Violins of the per-cell signed growth at each level; whole chamber only | Two humps are a growing and a stalled population that the mean hides |
| `percell_growth_violins_<channel>_<scope>.png` | Every split side by side: the spread of the growth rates at each level | *The violins across scopes*, below |
| `percell_dormant_fraction_vs_<axis>_<scope>[_<split>].png` | The share of sliding-window observations with \|growth\| below `dormant_threshold`, against dose; whole chamber only | The stalled population read directly |
| `percell_mixed_effects_fit_vs_<axis>_<scope>[_<split>].png` | The mixed-effects fit of growth against dose, with its 95% CI band; whole chamber only | The slope is the change in growth per unit of dose. Read `random_intercept_degenerate` before its CI (*How to interpret* 4) |

On an axis with a zero level, the same tables and figures, except the per-cell ones, are repeated in
`normalized/`. Each channel's values are there divided by its own level-0 mean, and the axes are a
ratio to the baseline, not h⁻¹.

### The violins across scopes

`percell_growth_violins_<channel>_<scope>.png` holds all the splits, and lies in each scope's
`significance/` folder itself, beside the split folders.

- **The outline** is the spread of the windows, with each chamber counted once. A dot is one chamber's
  median, and `n=` counts the chambers.
- **In `whole_chamber/`** each level has one violin for the whole chamber, in grey, and one per
  interface distance, from the farthest (palest) to the nearest. A line joins the medians of one
  chamber: it shows whether that chamber's cells grow differently near the partner.
- **In an interface scope's folder** only that scope's cells are drawn, and the line joins the median
  of the chambers from level to level. In the default interface scope the prototroph is kept over the
  whole chamber, and its figure is grey and says "whole chamber".
- **Each split has its own growth axis**, the same in every scope's folder. Compare a split across
  folders by eye, but read the axis before comparing two splits.
- **"later Cm"** under a split means the drug is not there yet. The levels are the doses those
  chambers get afterwards, and a difference between them is chamber-to-chamber variation.

## How to interpret

1. **CLD letters first**: they say which levels can be told apart.
2. **Check the effect size, not only p.** A significant ANOVA with a tiny η² means the difference is
   real but small. With a few positions per level, a large η² can also fall short of significance.
3. **Read the distributions, not only the means.** A falling mean can be every cell slowing down *or* a
   growing fraction of dormant cells. The violins and the dormant fraction tell the two apart.
4. **Read the mixed-effects slope beside the ANOVA for "does dose matter".** Both count positions, not
   windows, as replicates. Before using the slope's CI or p, read two columns:
   - `random_intercept_degenerate` = 1 means the variance between positions came out at 0 or was not
     estimated. Use the slope as a point estimate only, not its standard error, CI or p. `read_instead`
     says why in the row. **`converged` does not tell you this**: it can read `True` on a degenerate fit.
   - `position_icc` is the fraction of the total variance that lies between positions.
5. **Compare the metrics.** A difference in the signed rate but not in the positive-only rate, or the
   other way round, points to a stalled fraction.
6. **A normalised figure footed "Level-0 baseline also counted at …"** has a baseline that changes when
   only chambers with at least `SENSITIVITY_MIN_CELLS` cells per frame are kept. The figure itself uses
   the stage's own threshold. The `*_min_cells_40` columns of the normalised `significance_summary`
   give the values at the higher count.

## Next step

- To ask whether a difference holds across dated acquisitions, pool them with [[Command aggregate]]
  and run [[Command growth-significance-multi]] ([[Analysis Two-Way ANOVA]]).
- For a trend across doses, see the dose-response fit in [[Analysis Growth Model]].
- For what the two metrics measure, see [[Analysis Growth Rate Metric]].
- Before quoting the comparisons of a split that follows a medium switch, read
  [[Analysis Growth Over Time]] → *Reading a split that follows a medium switch*.

## Background

### What question it answers

*Within one experiment, do the levels of the grouping factor (usually drug doses) differ in growth
rate, which pairs differ, and by how much?* Each test answers one form of that question:

| Question | Read |
|---|---|
| Does any level differ? | ANOVA, Kruskal–Wallis |
| Which pairs differ? | Tukey, Dunn |
| Which doses differ from no drug? | Dunnett |
| How large is the difference? | The effect sizes |
| How fast does growth change per unit of dose? | The mixed model |

### Where the method comes from

All of them are standard, textbook statistics. Most are computed with SciPy and statsmodels. Dunn's
test and the compact letter display are FriendChip's own implementations of the published methods.

| Method | Origin |
|---|---|
| One-way ANOVA | Fisher (1925), *Statistical Methods for Research Workers* |
| Tukey HSD (Tukey–Kramer for unequal group sizes) | Tukey (1953), *The Problem of Multiple Comparisons*, an unpublished manuscript; Kramer (1956), *Biometrics* |
| Compact letter display (insert-and-absorb) | Piepho (2004), *J. Comput. Graph. Stat.* |
| η², ω², Cohen's f and the 0.01 / 0.06 / 0.14 benchmarks | Cohen (1988), *Statistical Power Analysis for the Behavioral Sciences*; ω² from Hays (1963), *Statistics for Psychologists* |
| Kruskal–Wallis | Kruskal & Wallis (1952), *J. Am. Stat. Assoc.* |
| Dunn's post-hoc test | Dunn (1964), *Technometrics* |
| Dunnett's many-to-one test | Dunnett (1955), *J. Am. Stat. Assoc.* |
| Linear mixed model with a random intercept | Laird & Ware (1982), *Biometrics* |

### Why it is used here

A plot of means shows a trend, but not whether a step between two doses is larger than the scatter
between chambers that share a dose. Two families of tests answer that under different assumptions:

- **The parametric family** (ANOVA, Tukey, Dunnett) assumes roughly normal scatter with equal variance
  at every level.
- **The rank-based family** (Kruskal–Wallis, Dunn) assumes neither. Growth rates are right-skewed with
  unequal variance, which strains the parametric assumptions.

Agreement between the two families means the answer does not depend on those assumptions. Where they
disagree, trust the rank-based one.

The per-position tests discard the thousands of single-cell windows behind each mean. Pooling those
windows as if they were independent would be **pseudoreplication** (Hurlbert 1984, *Ecol. Monogr.*).
The mixed model uses every window and still counts positions as the replicates.

### The mathematics

**Notation:**

- k = the number of levels.
- yᵢⱼ = the j-th observation at level i. An observation is a per-position mean rate, except in
  the mixed model.
- nᵢ = the number of observations at level i, and N = Σ nᵢ.
- ȳᵢ = the mean at level i, and ȳ = the grand mean.

```
Summary (per level)   mean ȳᵢ,  sd sᵢ (ddof 1),  SEM = sᵢ/√nᵢ
                      95% CI = ȳᵢ ± t₀.₉₇₅,ₙᵢ₋₁ · SEM        (0 width when nᵢ = 1)

One-way ANOVA         SS_between = Σᵢ nᵢ (ȳᵢ − ȳ)²          df_between = k − 1
                      SS_resid   = Σᵢ Σⱼ (yᵢⱼ − ȳᵢ)²        df_resid   = N − k
                      F = (SS_between/df_between) / (SS_resid/df_resid)

Effect sizes          η²  = SS_between / SS_total
                      ω²  = (SS_between − df_between·MS_resid) / (SS_total + MS_resid)
                      f   = √( η² / (1 − η²) )

Tukey HSD             q = |ȳₐ − ȳ_b| / √( MS_resid/2 · (1/nₐ + 1/n_b) )
                      compared with the studentised range distribution q(k, N − k)

Kruskal–Wallis        rank all N values jointly (ties take their average rank); R̄ᵢ = mean rank
                      H = 12/(N(N+1)) · Σᵢ nᵢ (R̄ᵢ − (N+1)/2)²  (SciPy also divides by the tie correction)
                      against χ² with k − 1 df

Dunn                  σ² = N(N+1)/12 − Σ(t³ − t) / (12(N − 1))     t = the size of each tie group
                      z  = (R̄ₐ − R̄_b) / √( σ² (1/nₐ + 1/n_b) )
                      p  = 2·(1 − Φ(|z|)), Bonferroni: × the number of pairs (capped at 1)

Dunnett               each dosed level against level 0, the family-wise error held over the
                      dosed levels (SciPy, quasi-Monte-Carlo p, fixed seed)

Mixed model           growthₘ = β₀ + β₁·doseₚ + uₚ + εₘ
                      uₚ ~ N(0, σ²_position)   εₘ ~ N(0, σ²_resid)
                      m = one sliding window, p = its position; reported: β₁ ± 95% CI, its p,
                      σ²_position, σ²_resid
```

- The **compact letter display** gives every level one or more letters, and two levels share a letter
  exactly when Tukey did not separate them. It starts from one set holding every level. For each
  significant pair, it splits any set containing both levels, then drops any set that has become a
  subset of another.
- The ANOVA behind the effect sizes is fitted by OLS with Type-II sums of squares. For a one-way design
  these are the ordinary sums of squares above.
- The mixed model's dose enters **linearly**: β₁ is the change in growth rate per unit of dose,
  averaged over the doses present. Each position has one dose, and only a random intercept per position
  can therefore be estimated, not a random slope.

### What it cannot tell you

- **The tests are descriptive, not a replication across experiments.** Within one experiment the
  positions share an acquisition and a medium supply, and are technical replicates. The inferential
  comparison across acquisitions is [[Command growth-significance-multi]].
- **No ordering is assumed.** ANOVA, Tukey and Kruskal–Wallis ignore the order of the doses, and a
  steady trend over many small steps can pass with no significant pair. The test of a trend is the mixed
  model's slope, or the fit in [[Analysis Growth Model]].
- **A linear slope summarises a curve that need not be linear.** A non-monotone response can give a
  slope near zero.
- **Significance is not size.** Read the p-values beside η²/ω² and the group means.

## Reference

### Output files

Names are `<descriptor>_<metric>_<scope>[_<split>].ext`:

| Token | Reads |
|---|---|
| `<metric>` | `positive_only` or `all_windows`; another column keeps its own name. Absent from the `percell_` files. Under `normalized/`: `growth_rate_normalised`, `growth_rate_all_windows_normalised` |
| `<scope>` | The analysis scope (*Scopes*, below) |
| `<split>` | Absent on an unsplit experiment, which has no split folder either |
| `<channel>` | The channel, or `<channel>-<CellType>` (*Groups are channels*, below) |
| `<axis>` | The bound grouping factor's short name (`cm` on a Cm axis) |

| File | What it holds |
|---|---|
| `significance_summary_<metric>_<scope>[_<split>].csv` | One row per (channel, level): n, mean, sd, sem and the 95% CI. The normalised copy adds the sensitivity columns (below) |
| `anova_results_<metric>_<scope>[_<split>].csv` | One-way ANOVA per channel: `F`, `p`, `df_between`, `df_resid`, `k_groups`, `n_total` |
| `kruskal_results_<metric>_<scope>[_<split>].csv` | Kruskal–Wallis per channel: `H`, `p`, `df`, `k_groups`, `n_total` |
| `tukey_<channel>_<metric>_<scope>[_<split>].csv` | Tukey HSD, one row per pair of levels (statsmodels' `group1` … `reject`) |
| `dunn_<channel>_<metric>_<scope>[_<split>].csv` | Dunn's pairwise test, Bonferroni-adjusted |
| `dunnett_<channel>_<metric>_<scope>[_<split>].csv` | Each dosed level against level 0; numeric dose axis with a zero only |
| `effect_sizes_eta2_<metric>_<scope>[_<split>].csv` | `eta2`, `omega2` and `cohens_f` per channel, with no interval |
| `percell_distribution_summary_<scope>[_<split>].csv` | Per (channel, level): n, mean, median, sd, CV and dormant fraction |
| `percell_mixed_effects_summary_<scope>[_<split>].csv` | The mixed model, one row per channel |
| `percell_growth_violins_chambers_whole_chamber.csv`, `percell_growth_violins_bins_whole_chamber.csv` | The numbers behind the violins across splits |

The figures are listed under *Reading the figures*. A channel with fewer than two levels gets its
summary, but no test and no box plot.

### What it computes

> **The observation is a position, not a cell.** Every between-level test, the summary's `n` and the
> effect sizes use one mean per position, channel and split. Within one experiment the positions are
> technical replicates: read the p-values as descriptive.

**Box plot.** The CLD letters sit just above each group. The brackets, one per pair Tukey rejected, are
stacked above the letters.

**Dunnett, each dose against the drug-free level.** Where the question is "which doses differ from no
drug?", this test is more powerful than Tukey, because Tukey pays for every pair. The test is two-sided.
Columns: `reference`, the level, `n_reference`, `n`, `mean_reference`, `mean`, `mean_diff`, `statistic`,
`p_adj` (already adjusted), `ci_low` / `ci_high` (the interval on `mean - mean_reference` at
`1 - alpha`), `reject`, `alternative` and `seed` (fixed: the table is the same on every run). The
notebooks draw the table as box plots ([[Command explore]]).

**The normalised variant.** The analysis is repeated into `significance/[<split>/]normalized/` with each
channel's values divided by its own level-0 mean, which puts the channels on one relative scale.
Dunnett's p-values equal the raw ones, because every value of a channel is divided by the same number.
Only the means and the interval are in ratio units.

- **A channel without a usable baseline is left out.** With no level-0 observation, or a level-0 mean
  that is zero or negative, the channel is missing from the normalised view only; its raw analysis is
  untouched. The stage message and `details.normalisation_refused_channels` name it.
- **With no level-0 group at all**, the normalised analysis is skipped, and the previous run's
  `normalized/` files for that metric are **removed**. `details.normalisation_inapplicable` names the
  skip as `<split>:<metric>` (`root:<metric>` for an unsplit run).

**The baseline at a higher cell count.** The normalised `significance_summary_*.csv` also says what the
baseline and the means would be if only chambers with at least `SENSITIVITY_MIN_CELLS` cells per frame
counted. No test, figure or row changes. The columns:

| Column | Meaning |
|---|---|
| `min_cells_gate` | The stage's own threshold |
| `min_cells_gate_sensitivity` | `SENSITIVITY_MIN_CELLS` |
| `baseline_level0` | The level-0 mean the ratio divides by |
| `baseline_level0_min_cells_40` | The same mean at the higher count, with the prototroph / auxotroph pairing applied too |
| `mean_min_cells_40`, `n_min_cells_40` | The level's normalised mean and row count at the higher count |

A channel with no baseline or no chamber left at that count has blank columns and `n_min_cells_40` 0. A
stage threshold of `SENSITIVITY_MIN_CELLS` or more adds no columns.

### The per-cell views

The per-cell views (`percell_…`) use the signed sliding-window rate, whatever `metric` is set to. They
read the lineage tables directly, for the whole chamber; only the violins across splits are drawn in
every scope.

> **The observation is a sliding WINDOW, not a cell.** One tracked cell normally supplies many windows.
> `percell_distribution_summary_*.csv` therefore gives `n_windows` (equal to `n`) beside `n_tracks`
> (distinct tracked cells; NaN when the lineage tables have no track identity), `n_positions`,
> `observation_unit` and `dormant_fraction_basis`.

**Violins across splits and scopes.**

- The interface cells are those whose partner fraction within R µm reaches the scope's cut-off
  (`growth_radius_analysis.interface_threshold`; [[Analysis Growth Analysis]]). A chamber without a
  `proximity_strack.csv` is named in the log and in `details.violin_notes`.
- Each chamber has the same weight in an outline, however many cells it holds. The outline is lightly
  smoothed and covers the middle share of the values (`VIOLIN_SPAN`). The medians use every value.
- A chamber with fewer than `VIOLIN_MIN_OBSERVATIONS` windows in a selection is left out of that violin
  and its `n=`, and named.
- Nothing is tested on these figures. A failure to draw them is reported (`details.violin_failures`)
  and does not fail the stage.
- `percell_growth_violins_chambers_whole_chamber.csv` has one row per chamber: `cells` (the scope whose
  cells it counts), `n_windows`, `median`, `mean` and `drawn` (false below the minimum).
  `percell_growth_violins_bins_whole_chamber.csv` has the count of windows (`n_windows`) at each
  `growth_rate`.

**Mixed-effects dose–response.** A linear model of `growth_rate_sliding_window` against the level, per
channel, with a **random intercept per position**, fitted on every sliding window.
`percell_mixed_effects_summary_*.csv` holds:

| Column | Meaning |
|---|---|
| `<axis>_slope`, `<axis>_slope_se`, `<axis>_slope_ci_low`, `<axis>_slope_ci_high`, `<axis>_slope_p` | The dose slope with its 95% CI and p (`cm_slope` … on a Cm axis) |
| `intercept`, `n_windows`, `n_tracks`, `n_positions`, `n_doses` | The intercept and the counts |
| `position_intercept_var`, `residual_var`, `position_icc` | The variance between positions, the variance left within them, and the first as a share of the total |
| `random_intercept_degenerate`, `read_instead` | 1 when the variance between positions was not estimated, and what to read then |
| `fit_optimiser` | Which optimiser gave the fit. Two values mark a degenerate fit. `boundary`: every optimiser tried gave a variance of 0, and the standard error, CI and p treat the windows as independent. `start`: none moved from its starting value, the variance was not estimated (`position_intercept_var` / `position_icc` are blank), and the standard error, CI and p are not maximum-likelihood estimates |
| `converged` | The optimiser's own report. It can read `True` on a degenerate fit |

A channel with fewer than 2 levels, 2 positions or 20 windows is skipped with a log line, as is a fit
that fails. Neither stops the stage.

> **`percell_` is not `singlecell_`.** The `singlecell_` files belong to
> [[Analysis Single-Cell Physiology]] and measure shape, division and heritability.

### What is left out of every test

| Left out | Named in |
|---|---|
| A position × channel below `growth_analysis.min_cells_per_frame` (median cells per frame; default 20, `0` = off). See [[Analysis Growth Analysis]] → *A chamber too sparse to be a replicate* | The message and `details.excluded_sparse_channels` |
| In a declared dose split, the partner of such a channel in a prototroph / auxotroph pair ([[Analysis Growth Analysis]] → *A pair leaves together*) | The message and `details.coupled_excluded` (always present, even empty) |
| A position you **declared excluded** (`growth_analysis.excluded_positions`, with its reason), both strains ([[Analysis Growth Analysis]] → *A position you exclude*) | The message, `details.declared_excluded` (the rows in `details.declared_excluded_rows`) and the foot caption of every figure |

The same chambers leave the per-cell views. When a gate cannot run, the log and
`details.sparse_gate_notes` say so once per split: a pair with no dose split declared is not coupled,
and a `growth_data.csv` without `cells_per_frame_median` cannot be judged at all.

### Scopes

The stage runs once per **analysis scope** `growth_analysis` wrote (`growth_scopes.json`), each from its
own `growth_data.csv`:

| Folder | Cells |
|---|---|
| `whole_chamber/significance/` | Every cell |
| `interface_<R>um/significance/` (the default interface view) | The auxotroph within R µm of the prototroph, and the prototroph over the whole chamber |
| `interface_both_<R>um/significance/` | Both strains within R µm of the partner |

- **Every figure of an interface scope says so** in a bottom-left caption: "interface scope: cells
  within 5 µm of the partner; partner: whole chamber". The second "partner" is replaced by the figure's
  own name for the channel kept whole, when every position keeps the same one. `interface_both_<R>um`
  figures leave out that second half.
- **The whole chamber decides the exit code.** An interface scope that cannot be analysed leaves the
  stage at exit 0. The message then adds "Interface scopes: k/n analysed. Not analysed: `<scope>`:
  `<reason>`", and `details.scopes[<scope>].return_code` is non-zero. Read the message, not only the exit
  code.
- **A growth table older than a re-track is refused** with exit code 1, before anything is written:
  "growth_data.csv is older than k lineage table(s) it was pooled from, rebuilt since (…): re-run
  growth_analysis". `verify` says the same.
- **A channel left out of a scope's normalised view** is named in
  `details.scopes[<scope>].normalisation_refused_channels`. The top-level
  `details.normalisation_refused_channels` is the whole chamber's. The log names the metric.
- The stage's notification carries no figures ([[Command notify]]).

### Splits

Splits are sequential **media switches** in one timelapse. Each split is analysed **separately**, into
`significance/<split>/`, with the split in every file name.

- **The stage reads only the scope's combined `growth_data.csv`**, whose `split_label` column names each
  row's split. Without that file the stage stops with exit code 1 ("growth_data.csv not found … Run
  growth_analysis first").
- **A position's level comes from the sample sheet.** Only an experiment with no sheet falls back to
  `Growth_rates_analysis/cm_concentrations.csv`, the older per-position `Cm` table.
- **Every cell in a split counts, the first hours after a switch included.** Where the cells re-adapt to
  the new medium, the test mixes two physiological states. The mixture widens the spread and can change
  the order of the levels. Check before quoting the comparisons of a switch split:
  [[Analysis Growth Over Time]] → *Reading a split that follows a medium switch*.

### Constants

| Constant | Value |
|---|---|
| `friendchip.runners._helpers.factors.SENSITIVITY_MIN_CELLS` | 40 (cells per frame) |
| `friendchip.runners._helpers.violins.VIOLIN_MIN_OBSERVATIONS` | 200 (the fewest windows a chamber joins a violin with) |
| `friendchip.runners._helpers.violins.VIOLIN_SPAN` | 0.99 (the middle share of the values an outline covers) |
| `friendchip.runners._helpers.violins.VIOLIN_SMOOTHING_BINS` | 1.5 (the outline's Gaussian smoothing, in bins) |
| `friendchip.runners.growth_significance.VIOLIN_RATE_BIN` | 0.01 (h⁻¹, the bin width: the step the rate is stored at) |

### Config

Keys of `growth_significance`, with one of `growth_analysis`:

| Key | Effect |
|---|---|
| `metric` | `both` (default: `growth_rate` and `growth_rate_all_windows`) or any one `growth_data.csv` column, e.g. `growth_rate_cell_number_all_windows`. A scope whose table lacks the column skips it with a log line (the cell-number rate is in the whole chamber's table only). `growth_model` fits the same metric |
| `dormant_threshold` | \|growth\| below this (h⁻¹) counts as dormant (default 0.02) |
| `alpha` | The significance level of the pairwise tests (default 0.05): the `reject` column of the Tukey, Dunn and Dunnett tables, and the CLD letters. The stars on the figures use fixed cut-offs (0.05 / 0.01 / 0.001). Any value strictly between 0 and 1; the webapp saves the default for anything else |
| `expt_config` | Which channel carries which cell type, for colours and labels (`ProtAux`, `AuxProt`, `AuxAux`, `AuxAuxSwapped`). Default blank: `general.experiment_type`, then the sample sheet. A value that contradicts the sheet is used, with a warning. `growth_model` and `aggregate` read the same chain |
| `growth_analysis.min_cells_per_frame` | The sparse gate (*What is left out of every test*, above) |

**`--test`** reads the full run's `growth_data.csv`, not the table `growth_analysis --test` writes, which
has too few positions to test. With no full table the stage stops and says so. The per-cell views are
skipped under `--test`, and also when the lineage tables are missing.

### Categorical grouping axes

The tests work on any axis. Binding `analysis.factors.group_by` to a categorical factor (`Medium`) is the
way to compare named levels, and the file names then read `…_vs_medium_…`. See [[Experiment Factors]].

| On a categorical axis | Drawn or written? |
|---|---|
| ANOVA, Kruskal–Wallis, Tukey, Dunn, CLD, box plots, paired scatter, per-cell violins | Yes |
| `dunnett_*.csv` and `normalized/` (they need a level 0) | No |
| `strain_overlay_vs_<axis>_*.png` | No |
| `mean_ci95_vs_<axis>_<channel>_*.png` | No. The means and CIs are in `significance_summary_*.csv` |
| `percell_dormant_fraction_vs_<axis>_*.png` | No. `percell_distribution_summary_*.csv` is still written |
| `percell_mixed_effects_summary_*.csv` and its figure | No |

Each skip has a log line.

### Groups are channels, unless a plate mixes orientations

The statistics compare the levels of each **channel**. A plate can image the pair both ways round: the
prototroph on GFP at some positions and on mCherry at others. Each channel is then split by the cell type
the sample sheet declares at each position: `tukey_GFP-Prototroph_*`, `tukey_GFP-Auxotroph_*`. A study across
experiments groups by cell type alone ([[Command growth-significance-multi]]).

### Narrowing to some positions (`--positions`)

`positions.selected` (which `--positions` sets for one run) limits every test and per-cell view to the
selected positions. The outputs are **replaced**: run the stage again without the flag to get back the
analysis of every position.

- The message says *Narrowed by positions.selected (--positions) to …*, and `details.positions_selected`
  lists the positions read.
- A split with no row of a selected position is not analysed.
- A selected position the table lacks is named in the message and in `details.positions_without_data`. A
  selection naming no position of the table stops the stage with exit code 1, and the previous results
  stay.
- `friendchip verify growth_significance` and `friendchip status` call a folder stale when it was written
  from other positions, or from rows that have changed since. `_significance_run.json` in each scope's
  `significance/` folder records both.

### Which splits a re-run redoes

A split whose outputs are current is kept, and only the others are tested again. The log says which and
why, for example `Skipping growth significance (whole_chamber), split 'starved' — complete`, and
`details.splits_reused` names the kept ones. Each split's folder holds a `_job.json` record of what its
files were made from. A split is redone when any of this differs, or when a listed file is gone:

| What | When it changes |
|---|---|
| The split's own rows of the scope's `growth_data.csv` | Any value in them |
| The lineage tables the per-cell views read (whole chamber) | A position's `_updated.csv` for this split was rewritten, appeared or went, or its split cut is out of date |
| The positions | Another `positions.selected` that leaves some of the split's rows out, or lets them in |
| The levels | A position moved to another level, or the tests group by another column of the sample sheet |
| What the gates left out | `growth_analysis.min_cells_per_frame`, `growth_analysis.excluded_positions` or its reasons, `analysis.factors.dose_splits`, or a chamber of **this** split that crossed the cell count |
| The other settings | `metric`, `alpha`, `dormant_threshold`, the channels |
| The figures' look | A strain's colour or name, a chamber's shown name |

- A split is also redone when one of its tests, fits or figures could not be made last time.
- `--test` and `--force` redo every split. Use `--force` after changing the code that writes these files.
- The violins across splits have one record per scope, `_violins_job.json`. They are redrawn when any
  split's lineage or proximity table, an interface distance or cut-off, a gate, a level or the look
  changes.
- `verify` calls stale exactly the splits whose record no longer matches.

### Re-running: superseded files are removed

Each run replaces its own previous files, including those under an older name (another grouping factor,
metric or split). Only this analysis's own files are cleared: a file you put in the directory yourself is
left alone.

The new files replace the previous ones only once every analysis of that scope has finished, so a run
that produces nothing never deletes a previous good one. A run with no rows, with no metric column, or
whose analysis fails part-way stops at an error, and the previous results stay.

**An emptied interface split is cleared.** When the gates leave an interface split with no row to test,
and the scope's other splits still have some, the run **removes** that split's earlier files. Your own
files stay, and so do those of a metric the run was not asked for.

- The stage message names each such split. `details.cleared_split_outputs` lists the files removed per
  `<scope>/<split>`, and `splits_emptied` in `_significance_run.json` names the splits.
- Nothing is cleared under `--test`, in a run narrowed to some positions, or when any analysis of the scope
  fails. The same holds when the table lacks a configured metric's column, and for a split the table no
  longer holds.
- An interface scope with no row left in **any** split is not analysed. The message says so, and its
  previous files stay.
- Once cleared, the split is counted as kept: a later run and `friendchip plan` call it unchanged
  while the gates still empty it. A run that still has earlier files of its own to remove there counts as
  a change.

## Edge cases

Files from an older FriendChip version:

| What you see | What to do |
|---|---|
| File names with the metric first | Nothing: the `explore` notebook and the warehouse read both spellings. |
| `significance/` at the root of `Growth_rates_analysis/`, or only `growth_data_<split>.csv` files | No stage reads them. Re-run `growth_analysis`, then this stage. |
| No `dunnett_*.csv` on a numeric dose axis with a zero | Re-run this stage. |
| A `growth_data.csv` without `cells_per_frame_median` | The sparse gate cannot run. Re-run `growth_analysis`. |
| No `coupled_excluded` in the stage report | The coupled gate did not exist yet, and `friendchip status` says so. Re-run this stage. |
| `singlecell_` files in `significance/` | Delete them by hand. The `explore` notebook still reads `singlecell_distribution_summary.csv`. |
| No `_job.json` in a split folder | Nothing: the next run redoes the split. |
