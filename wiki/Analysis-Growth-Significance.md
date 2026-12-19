# Analysis: Growth Significance

> Task-first guide: [[Guide Compare Doses and Replicates]].

**Stage:** `growth_significance` · **Env:** `bioio` · **Output:** `Growth_rates_analysis/<scope>/significance/`

The single-experiment statistics stage. It takes the dose-response means from `growth_data.csv` and
tells you which differences are **statistically real**, with effect sizes and several complementary
views. Read-only of the data directory.

It runs for **both** growth trajectories by default (`metric = both`), writing metric-tokened
files so the positive-only and signed results coexist. See [[Analysis Growth Rate Metric]].

## What you do with it

You have one experiment's growth table from `growth_analysis` and want to know whether the levels
of the grouping factor (usually drug doses) differ in growth rate, which pairs differ, and by how
much.

- Run the `growth_significance` stage once `growth_analysis` has written each scope's
  `growth_data.csv` (*Splits*, under Reference).
- Read the CLD letters on the box plot first, then the effect sizes beside the p-values, then the
  per-cell distributions for whether a falling mean is slowing or stalling.
- On a numeric dose axis with a zero, read the Dunnett table for which doses differ from the
  drug-free level, and the mixed-effects slope for how growth changes per unit of dose.
- Read each scope and each split on its own: they are never pooled.

## Reading the figures

Each figure is written into `<scope>/significance/[<split>/]`, once per metric (*Naming*, under
Reference). The per-cell figures are drawn for the whole chamber only, and four of the figures need
a numeric axis (*Categorical grouping axes*, under Reference).

| Figure | What it shows | How to read it |
|---|---|---|
| `vs_<axis>_<channel>_<metric>_<scope>[_<split>].png` | A box and strip plot per level with the CLD letters and the Tukey brackets; drawn on any axis | Levels that share a letter do not differ; a bracket with stars marks a pair Tukey rejected |
| `effect_sizes_eta2_<metric>_<scope>[_<split>].png` | η² per cell type as bars, with the small / medium / large benchmarks marked | How much of the variance the level explains: a significant test with a small η² is a real but small difference |
| `mean_ci95_vs_<axis>_<channel>_<metric>_<scope>[_<split>].png` | Level means ± 95% CI against the dose; numeric axis only | The shape of the dose response of one channel |
| `strain_overlay_vs_<axis>_<metric>_<scope>[_<split>].png` | Every channel's mean ± 95% CI on one axis; numeric axis only | The two strains' responses side by side |
| `strain_paired_scatter_<metric>_<scope>[_<split>].png` | Each position's growth of the two strains, the prototroph on x and the auxotroph on y, with the y=x line, coloured by level | Points off the line show one strain consistently out-growing the other. On a categorical axis the colour is the level's rank |
| `percell_growth_distribution_<channel>_<scope>[_<split>].png` | Violin plots of the per-cell signed growth across dose, per channel | A bimodal violin is a growing and a stalled population that the mean hides |
| `percell_growth_violins_<channel>_<scope>.png` | Every split side by side, not one per split folder: the spread of the growth rates at each level. The whole chamber's figure sets the whole chamber (grey) beside each interface distance; an interface scope's shows its own cells | The outline is the spread of the windows with each chamber counted once; a dot is one chamber's median and `n=` the chambers. See *The violins across scopes* |
| `percell_dormant_fraction_vs_<axis>_<scope>[_<split>].png` | The share of sliding-window observations with \|growth\| below `dormant_threshold`, against dose | The stalled subpopulation read directly: a rising share says a falling mean is more cells stalling |
| `percell_mixed_effects_fit_vs_<axis>_<scope>[_<split>].png` | The mixed-effects fit of growth against dose, with its CI band | The slope is the change in growth per unit of dose with position as the replicate; read `random_intercept_degenerate` before its CI (*How to interpret* 4) |

On an axis with a zero level, the same tables and figures, the per-cell family excepted, go to
`normalized/` with each channel's values divided by its own level-0 mean: their axes are a ratio to
the baseline, not h⁻¹.

### The violins across scopes

`percell_growth_violins_<channel>_<scope>.png` lies in each scope's `significance/` folder itself,
beside the split folders, because it holds all the splits.

- **In `whole_chamber/`** each level has one violin for the whole chamber, in grey, and one per
  interface distance, from the farthest (palest) to the nearest. A line joins the medians of one
  chamber, so it shows whether that chamber's cells grow differently near the partner.
- **In an interface scope's folder** only that scope's cells are drawn, and the line joins the
  median of the chambers from level to level. In the default interface scope the prototroph is kept
  over the whole chamber, so its figure is grey and says "whole chamber".
- **Each split has its own growth axis**, the same in every scope's folder: compare a split across
  folders by eye, but read the axis before comparing two splits.
- **"later Cm"** under a split means the drug is not there yet: the levels are the doses those
  chambers get afterwards, so a difference between them is chamber-to-chamber variation.

## How to interpret

1. **CLD letters first** — the quickest read: which doses are distinguishable.
2. **Check the effect size, not just p.** A significant ANOVA with a tiny eta² means the difference is
   real but small; with a few positions per level, a large eta² can also fall short of
   significance.
3. **Read the distributions, not only the means.** A dropping mean could be uniform slowing *or* a
   growing fraction of dormant cells — the violin + dormant-fraction plots tell you which.
4. **Read the mixed-effects slope beside the ANOVA for "does dose matter".** Neither
   pseudoreplicates: the ANOVA has one mean per position, and the mixed model uses every window
   while keeping position as the unit — but read
   `random_intercept_degenerate` beside it. When that is 1 the between-position variance came out at
   0 after retrying every optimiser, so the model has collapsed to plain OLS and its SE/CI/p pool
   windows as if independent; `read_instead` says so in the row, and the slope is still usable as a
   point estimate. **`converged` is not the gate** — it reads `True` on degenerate fits too.
   `position_icc` is the readable form of the variance (the fraction of total variance
   that is between positions); a bare variance without its residual scale cannot be interpreted.
   `fit_optimiser` records which optimiser answered, so a 0 tagged `boundary` is a statement about
   the data rather than about the solver, which a single pinned optimiser can rail to 0 on its own
   (*Why the optimiser is recorded*, under Reference). `fit_optimiser = start` is the other
   failure: on millions of window rows the gradient optimisers can hand back statsmodels'
   *starting* variance (ICC exactly 0.5) with `converged=True`. Such a row has `random_intercept_degenerate = 1`, a blank
   `position_intercept_var` / `position_icc`, and SE/CI/p that are not MLEs.
5. **Compare metrics.** If significance appears in signed but not positive-only (or vice versa), that's
   the stalled-fraction story again.
6. **A normalised figure footed "Level-0 baseline also counted at …"** has a level-0 baseline
   that moves when the sparse gate is raised to `SENSITIVITY_MIN_CELLS` cells per frame. The
   figure is drawn at the stage's own threshold; the normalised `significance_summary`'s
   `*_min_cells_40` columns give the baseline and each level's mean at that count (*What it
   computes*, under Reference).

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
rate, which pairs differ, and by how much?* Each test is a different form of that question. The
ANOVA asks whether any level differs, Tukey and Dunn ask which pairs differ, Dunnett asks which
doses differ from no drug, the effect sizes ask how large the difference is, and the mixed model
asks how fast growth changes per unit of dose.

### Where the method comes from

All of them are standard, textbook statistics; FriendChip invents none of them. Most are computed
with SciPy and statsmodels; Dunn's test and the compact letter display are FriendChip's own
implementations of the published methods.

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

A dose-response plot of means shows a trend but does not say whether a step between two doses is
larger than the scatter between chambers that share a dose. This stage gives that answer in a
form that can be reported. The two families of tests answer the same question under different
assumptions:

- **The parametric family** (ANOVA, Tukey, Dunnett) assumes roughly normal scatter with equal
  variance at every level.
- **The rank-based family** (Kruskal–Wallis, Dunn) assumes neither.

Agreement between the two families means the answer does not hinge on those assumptions. The mixed
model exists because the per-position tests discard the thousands of single-cell windows behind
each mean. Pooling those windows as if they were independent would be **pseudoreplication**
(Hurlbert 1984, *Ecol. Monogr.*), so the mixed model uses every window while counting positions,
not windows, as the replicates.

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

- The **compact letter display** gives every level one or more letters, and two levels share a
  letter exactly when Tukey did not separate them. It starts from one set holding every level.
  For each significant pair, it splits any set containing both levels, then drops any set that has
  become a subset of another.
- The ANOVA behind the effect sizes is fitted by OLS with Type-II sums of squares. For a one-way
  design these are the ordinary sums of squares above.
- The mixed model's dose enters **linearly**, so β₁ is the change in growth rate per unit of dose,
  averaged over the doses present. Each position carries one dose, so only a random intercept is
  identifiable; a random slope per position is not.

### What it cannot tell you

- **The tests are descriptive, not a replication across experiments.** Within one experiment the
  positions share an acquisition and a medium supply, so they are technical replicates. For the
  inferential comparison across acquisitions, see [[Command growth-significance-multi]] and
  [[Analysis Two-Way ANOVA]].
- **No ordering is assumed.** ANOVA, Tukey and Kruskal–Wallis ignore the order of the doses, so a
  steady trend spread over many small steps can pass with no significant pair. The mixed model's
  slope, or the dose-response fit in [[Analysis Growth Model]], is the test of a trend.
- **A linear slope summarises a curve that need not be linear.** A non-monotone response can give
  a slope near zero.
- **Significance is not size.** Read the p-values beside η²/ω² and the group means.

## Reference

### Naming

> **Naming.** Outputs are `<descriptor>_<metric-token>_<scope>[_<split>].ext` — the
> metric qualifier (`positive_only` / `all_windows`) follows the descriptor, then the scope, then
> the split (absent on an unsplit experiment). Under `normalized/` the qualifier is the normalised
> column's own name instead (`growth_rate_normalised`, `growth_rate_all_windows_normalised`; see
> *Output files*). Files written by an older FriendChip version may use a
> metric-first spelling; the `explore` notebook and the warehouse accept both.

### What it computes

#### 1. One-way ANOVA + Tukey HSD + CLD
For each channel, an ANOVA across doses asks "does dose affect growth at all?", Tukey HSD does the
pairwise dose-vs-dose comparisons, and a **compact letter display (CLD)** annotates each dose group
with letters — groups sharing a letter are *not* significantly different.

The box plot draws both readings of the Tukey table: the letters sit just above each group, and a
bracket with stars over every rejected pair is stacked **above the letters** (a bracket's legs
stand on the letter columns, so they never run through the taller group's letter). The tiers are at least a star's height apart, so a star never sits under the bracket above
it, even when the axis is widened to zero around a narrow band of rates. The same figure is drawn
by `growth-significance-multi`.

> **The observation is a position, not a cell.** Every between-level test here (ANOVA,
> Kruskal–Wallis, Tukey, Dunn, Dunnett), the summary's `n` and the effect sizes run on the rows of
> the scope's `growth_data.csv`: one per-position mean per channel and split. So `n` counts
> positions, and no test treats cells as replicates. Within one experiment the level is assigned by
> position, and the positions share one acquisition and one medium supply, so they are technical
> replicates: read these p-values as descriptive. The inferential comparison across acquisitions
> is [[Command growth-significance-multi]].

- **ANOVA CSV** carries the F statistic, p-value, and degrees of freedom (`df_between`, `df_resid`).
- **Summary CSV** carries group means with **95% confidence intervals**.
- **Effect sizes** (`effect_sizes_eta2_*.csv`: `eta2`, `omega2` and `cohens_f` per channel, point
  estimates with no interval) quantify *how much* of the variance the level explains, not just
  whether it is significant. The bar chart beside it draws η² per cell type, with dashed lines at
  the conventional small / medium / large benchmarks (0.01 / 0.06 / 0.14, Cohen 1988).

**Non-parametric cross-check (Kruskal–Wallis + Dunn).** Growth rates are right-skewed and
heteroscedastic, which strains the ANOVA's normality/equal-variance assumptions. Alongside — not
instead of — the ANOVA/Tukey path, each channel also gets a distribution-free **Kruskal–Wallis** test
(`kruskal_results_*.csv`: H, p, df) and its post-hoc **Dunn** pairwise comparisons
(`dunn_<channel>_*.csv`, Bonferroni-adjusted). If the parametric and rank-based tests agree, the
conclusion is robust to the distributional assumptions; if they disagree, trust the non-parametric one.

**Dunnett: each dose against the drug-free level.** On a numeric dose axis with a zero, each
channel also gets `dunnett_<channel>_*.csv`: every dosed level compared with level 0 by
Dunnett's many-to-one test (two-sided, the family-wise error held over the dosed levels). Where the
question is "which doses differ from no drug?", it is more powerful than Tukey HSD, which pays for
every pair. Columns: `reference`, the level, `n_reference`, `n`, `mean_reference`, `mean`,
`mean_diff`, `statistic`, `p_adj` (already adjusted), `ci_low` / `ci_high` (the interval on
`mean - mean_reference` at `1 - alpha`), `reject`, `alternative` and `seed`. SciPy computes the p-value
by quasi-Monte Carlo integration, so the seed is fixed and the table is the same on every run. A
categorical axis has no drug-free reference and gets no table (the log says so). In the normalised
variant every value is divided by the same level-0 mean, so the tests equal the raw view's; only the
means and the interval are in ratio units. The notebooks draw it as box plots (see
[[Command explore]]). An experiment analysed before this table existed shows none until
`growth_significance` is run again.

**Normalised-to-level-0 variant.** Where the axis has a zero level, the whole analysis is repeated
into `significance/[<split>/]normalized/` with each channel's values divided by its own level-0
mean, so the channels can be compared on one relative scale.

A normalised value is a **ratio**, so those figures carry no `h⁻¹`: their axes read "Growth rate,
normalised (relative to baseline)", so a baseline-normalised mean of 1 is never read as a measured
rate of 1 h⁻¹.

> **A channel without a usable baseline is left out, not passed through.** With no level-0
> observation of its own (a sparse channel filtered out, say) or a baseline that is not strictly positive (zero, or
> negative: dividing by a negative mean reverses the order of the doses, so a rise reads as a
> reduction), a channel is not copied into `normalized/` unchanged — that would put absolute
> growth beside relative growth in one directory with nothing saying which was which. It is
> excluded from the normalised view only; its raw analysis is untouched, and the refusal is named in the stage message and in
> `details.normalisation_refused_channels`.

> **The baseline is also read at `SENSITIVITY_MIN_CELLS` cells per frame**, as a sensitivity
> reported beside the threshold, never a second cut. `min_cells_per_frame` stays 20, and no chamber
> leaves any test, figure or row for the sensitivity. The normalised `significance_summary_*.csv` carries, as **columns on its existing rows** (a second set
> of rows would be counted twice by anything that averages a level, the warehouse and the notebooks included):
> `min_cells_gate` (the stage's threshold), `min_cells_gate_sensitivity` (`SENSITIVITY_MIN_CELLS`), `baseline_level0` (the level-0 mean
> the ratio divides by) and `baseline_level0_min_cells_40` (the same through the sensitivity gate, so the
> prototroph / auxotroph pairing comes with it), `mean_min_cells_40` and `n_min_cells_40` (the level's
> normalised mean and row count through the sensitivity gate). The row's own `mean`, `n` and every test stay the stage's. A channel that
> loses its baseline at that count, or has no chamber left at it, has blank `*_min_cells_40` columns and
> `n_min_cells_40` 0 (and the
> figure's line still fires: the baseline moved to nothing); a categorical axis, which has no zero to
> divide by, writes no normalised table and so none of this; a threshold you already set to
> `SENSITIVITY_MIN_CELLS` or more adds none. A normalised figure whose numbers move at that count
> carries one line saying so.

The sensitivity count is a module constant, checked against the code:

| Constant | Value |
|---|---|
| `friendchip.runners._helpers.factors.SENSITIVITY_MIN_CELLS` | 40 (cells per frame) |

> **A normalisation does not outlive its baseline either.** If a re-run no longer has a level-0
> group at all — a metadata edit, a sparse-channel exclusion — the normalised analysis is skipped,
> and the *previous* run's `normalized/` tables and plots for that metric are **removed** rather
> than left standing beside the current raw statistics with nothing saying they are inapplicable.
> Only that metric's files go; another metric's normalisation is not this one's to delete. The
> skip is named in the message, with its split, and in `details.normalisation_inapplicable` as
> `<split>:<metric>` (`root:<metric>` for an unsplit run).

#### 2. Strain views
- **Strain overlay** — both channels' growth-vs-dose (mean ± 95% CI) on one axis, for direct
  side-by-side comparison.
- **Per-position paired scatter** — the two strains' growth per position with a y=x parity line,
  the prototroph on x and the auxotroph on y whichever fluorophores carry them, coloured
  by the grouping level. Points off the line show one strain consistently out-growing the other. On a
  **categorical** axis the colour encodes level *rank* and the colourbar is labelled with the level
  names — a colour ramp is not a dose axis, and coercing one would make this view vanish.

#### 3. Per-cell distributions
- **Violin plots** of the per-cell signed growth across dose, per channel
  (`percell_growth_distribution_<channel>.png`) — reveals heterogeneity the means hide (e.g. a
  bimodal growing/stalled population).
- **Dormant fraction vs dose** (`percell_dormant_fraction_vs_<axis>.png`) — the share of
  sliding-window observations with |growth| below `dormant_threshold` (default 0.02 h⁻¹). A
  direct readout of the stalled subpopulation.
- A per-(channel, level) summary CSV, `percell_distribution_summary.csv`: n, mean, median, sd, CV,
  dormant fraction.

> **The observation is a sliding WINDOW, not a cell.** A tracked cell normally supplies many
> windows, so a row count is a window count. The estimator is deliberately window-weighted, and
> the table says so instead of leaving it to be read as a cell count: `n_windows`
> beside `n_tracks` (distinct tracked cells, **NaN** when the lineage CSVs carry no track
> identity — never 0), `n_positions`, `observation_unit` and `dormant_fraction_basis`. `n` is kept
> and equals `n_windows`. The mixed-effects summary counts `n_windows`, not cells, for the same
> reason.

- **Violins across splits and scopes** (`percell_growth_violins_<channel>_<scope>.png`) — drawn
  once per channel and scope, after every split's tests. The interface cells are those whose
  partner fraction within R µm reaches the scope's cut-off
  (`growth_radius_analysis.interface_threshold`; see [[Analysis Growth Analysis]]), in every
  chamber with a `proximity_strack.csv`; a chamber without one is named in the log and in
  `details.violin_notes`. Every window is counted into bins of the step the rate is stored at, the
  shares are averaged over the chambers, so a full chamber weighs no more than a sparse one, and
  the outline is lightly smoothed. It is drawn over the middle share of the values given under
  *Constants*; the median of every chamber uses them all. A chamber with too few windows in a
  selection is left out of that violin and of its `n`, and named. The gates leave out the same
  chambers as in the tests. Nothing is tested on these figures, and a failure to draw them is
  reported (`details.violin_failures`) without failing the stage.
- The numbers behind them, for every channel, split and selection of cells, are in two tables in
  `whole_chamber/significance/`: `percell_growth_violins_chambers_whole_chamber.csv`, one row per
  chamber (`cells` names the scope whose cells it counts, then `n_windows`, `median`, `mean`, and
  `drawn`, false below the minimum), and `percell_growth_violins_bins_whole_chamber.csv`, the
  count of windows (`n_windows`) at each `growth_rate`.

> **These views describe the same population as the tests above.** A position × channel excluded
> by `growth_analysis.min_cells_per_frame` is excluded here too, even though the per-cell read
> walks the lineage tree directly; otherwise the dormant fraction and the hierarchical fit would
> silently include a near-monoculture chamber that no level statistic saw. Positions the per-cell
> read skips are named in the stage log.

A position the user **declared excluded** (`growth_analysis.excluded_positions`, with its reason) leaves every test here too — both strains, whatever its count — and is named with its reason in the message and `details.declared_excluded` (the rows each test dropped in `details.declared_excluded_rows`), apart from the sparse list; every figure here carries a foot caption naming it ([[Analysis Growth Analysis]] → *A position you exclude*).

A strain that left only because its **prototroph / auxotroph partner** is below the gate in a declared dose split is named apart from the sparse list, in the message and in `details.coupled_excluded` ([[Analysis Growth Analysis]] → *A pair leaves together*). The key is always present, even empty, so `friendchip status` can tell a report an older FriendChip version wrote without the coupled gate. A pair with no dose split declared is not coupled, said once per split in the log and in `details.sparse_gate_notes`. A `growth_data.csv` without `cells_per_frame_median` (from an older FriendChip version) cannot be gated at all; that is said there too, once per split, not once per metric.

> **`percell_`, not `singlecell_`.** These five outputs are statistics of the *growth metric* at
> cell resolution, and they belong to this stage — it reads the lineage CSVs itself. The
> `singlecell_` prefix names a different runner, [[Analysis Single-Cell Physiology]], whose outputs
> live in `single_cell/` and measure per-cell *physiology* (shape, division, heritability). Files
> written by an older FriendChip version may carry the `singlecell_` prefix. The `explore` notebook
> still reads the old `singlecell_distribution_summary.csv`; a re-run neither reads nor removes an
> old `singlecell_` file, so delete one by hand.

#### 4. Mixed-effects (hierarchical) dose–response
A `growth_rate_sliding_window ~ level` model per channel (the level of the bound grouping factor)
with a **random intercept per position**, fitted on every
sliding window the lineage tables hold — windows nested in positions nested in dose. Unlike the
tests above it sees every window, but it still credits *position* (not the window) as the replication
unit, so the dose slope keeps a proper standard error instead of being falsely confident from
thousands of pseudo-replicated windows. It always fits the **signed** per-window rate, whatever
`metric` is set to, so it is written once, without a metric token.

Outputs the fixed dose slope with its 95% CI and p in `percell_mixed_effects_summary.csv`, one row
per channel, the slope columns named after the axis slug: `<axis>_slope`, `<axis>_slope_se`,
`<axis>_slope_ci_low`, `<axis>_slope_ci_high`, `<axis>_slope_p` (`cm_slope` … on a Cm axis), beside
`intercept`, `n_windows`, `n_tracks`, `n_positions`, `n_doses` and the random-intercept columns read
in *How to interpret* 4. A fit-vs-dose plot with a proper CI band is drawn beside it
(`percell_mixed_effects_fit_vs_<axis>.png`). A channel with fewer than 2 levels, fewer than 2
positions or fewer than 20 windows is skipped with a log line, and a fit that fails is skipped
the same way; neither stops the stage.

### Output files

Every name below is `<descriptor>_<metric>_<scope>[_<split>].ext`: `<metric>` is `positive_only` or
`all_windows` (or the column's own name, see *Config* → `metric`), `<scope>` the analysis scope (see *Scopes*), and the split token is dropped on an
unsplit experiment. `<channel>` is the channel (or `<channel>-<CellType>`, see the last section) and
`<axis>` the bound grouping factor's slug (`cm` on a Cm axis). The between-level files need at least
two levels in that channel; the per-cell family drops the metric token.

| File | What it holds |
|---|---|
| `significance_summary_<metric>_<scope>[_<split>].csv` | One row per (channel, level): n, mean, sd, sem and the 95% CI; the normalised copy adds the sensitivity columns above |
| `anova_results_<metric>_<scope>[_<split>].csv` | One-way ANOVA per channel: `F`, `p`, `df_between`, `df_resid`, `k_groups`, `n_total` |
| `kruskal_results_<metric>_<scope>[_<split>].csv` | Kruskal–Wallis per channel: `H`, `p`, `df`, `k_groups`, `n_total` |
| `tukey_<channel>_<metric>_<scope>[_<split>].csv` | Tukey HSD, one row per pair of levels (statsmodels' `group1` … `reject`) |
| `dunn_<channel>_<metric>_<scope>[_<split>].csv` | Dunn's pairwise test, Bonferroni-adjusted |
| `dunnett_<channel>_<metric>_<scope>[_<split>].csv` | Each dosed level against level 0 (columns above); numeric dose axis with a zero only |
| `effect_sizes_eta2_<metric>_<scope>[_<split>].csv` | η², ω² and Cohen's f per channel |
| `effect_sizes_eta2_<metric>_<scope>[_<split>].png` | η² per cell type as bars, with the small / medium / large benchmarks marked |
| `vs_<axis>_<channel>_<metric>_<scope>[_<split>].png` | Box + strip plot per level with the CLD letters and Tukey brackets; drawn on any axis |
| `mean_ci95_vs_<axis>_<channel>_<metric>_<scope>[_<split>].png` | Level means ± 95% CI against the dose; numeric axis only |
| `strain_overlay_vs_<axis>_<metric>_<scope>[_<split>].png` | Every channel's mean ± 95% CI on one axis (*Strain views*); numeric axis only |
| `strain_paired_scatter_<metric>_<scope>[_<split>].png` | Per-position scatter of the two strains with the y=x line (*Strain views*); exactly two strain (non-Phase) channels, any axis |
| `percell_growth_distribution_<channel>_<scope>[_<split>].png`, `percell_distribution_summary_<scope>[_<split>].csv`, `percell_dormant_fraction_vs_<axis>_<scope>[_<split>].png`, `percell_mixed_effects_summary_<scope>[_<split>].csv`, `percell_mixed_effects_fit_vs_<axis>_<scope>[_<split>].png` | The per-cell family (sections 3 and 4), whole chamber only |

| `percell_growth_violins_<channel>_<scope>.png` | The violins across splits and scopes (section 3), in the scope's `significance/` folder itself, for every scope |
| `percell_growth_violins_chambers_whole_chamber.csv`, `percell_growth_violins_bins_whole_chamber.csv` | What those violins are drawn from, whole-chamber folder only |

The same tables and figures (not the per-cell family), values divided by each channel's level-0 mean, go
to `normalized/` beside them, their
`<metric>` spelled as the normalised column (`growth_rate_normalised`,
`growth_rate_all_windows_normalised`).

### Scopes

The stage runs once per **analysis scope** `growth_analysis`
wrote (`growth_scopes.json`): `whole_chamber/significance/` over every cell, and
`<scope>/significance/` for each interface scope — `interface_<R>um` (the auxotroph within R µm of the prototroph, the prototroph over the whole chamber; the default interface view) and `interface_both_<R>um` (both strains within R µm of the partner). Each reads its own
scope's `growth_data.csv`, and every filename carries the scope after the metric
(`significance_summary_positive_only_interface_5um_starveddrug.csv`). Scopes are never pooled, like
splits. Every figure saved for an interface scope also says so on its face — a bottom-left caption,
"interface scope: cells within 5 µm of the partner; partner: whole chamber" (with the
figure's own label for the channel kept whole in place of the second "partner" when every
position keeps the same one; or "interface scope:
cells within 5 µm of the partner" for `interface_both_<R>um`) — so one copied
out of its folder cannot pass
for the whole chamber's (the same applies to the growth-model, summary-plot and depth figures).

The whole chamber alone decides whether the stage succeeds. An interface scope that cannot be
analysed does not fail the stage (it still exits 0): the message adds
"Interface scopes: k/n analysed. Not analysed: `<scope>`: `<reason>`", and
`details.scopes[<scope>].return_code` is non-zero for it. Read the message, not only the exit code.
A growth table older than a re-track is refused before anything is written: when a lineage table
`growth_scopes.json` says the tables were pooled from has been rebuilt since, the stage exits 1
with "growth_data.csv is older than k lineage table(s) it was pooled from, rebuilt since (…):
re-run growth_analysis", and `verify` says the same. The per-cell family (`percell_*`) reads the lineage tables directly and is drawn for the
whole chamber only, except the violins across splits (`percell_growth_violins_*`), drawn in every
scope. Its notification carries no figures (see [[Command notify]]). An experiment analysed
by an older FriendChip version, before scopes, has `significance/` at the `Growth_rates_analysis/`
root. The stages, the warehouse and the `explore` notebook never read it: re-run `growth_analysis`
and this stage.

A channel left out of a scope's normalised view (no strictly positive level-0 baseline) is named
per scope: `details.scopes[<scope>].normalisation_refused_channels`, and the stage message adds
`<scope>: <channel>` for each interface scope. The top-level `details.normalisation_refused_channels`
is the whole chamber's. The list holds channels refused for at least one metric; the log names the
metric.

### Splits

A multi-split timelapse is analysed **separately per split**, into
`significance/<split>/` subfolders, and each file carries the split token after its scope token
(`significance_summary_positive_only_whole_chamber_starved.csv`) — the one `<analysis>/<split>/<name>_<scope>_<split>.ext` layout every split-aware
analysis uses. The subdirectory keeps the analysis directory's name constant so a glob, a
verifier and the database can all name it without a wildcard; the suffix keeps a file
self-describing once it leaves that directory. An unsplit experiment drops only the split folder
and the split token; its names keep the scope token.

Splits are sequential **media switches** in one timelapse, so never pool them.

The stage reads only the scope's combined `growth_data.csv`, whose `split_label` column names
each row's split. A tree that holds only per-split `growth_data_<split>.csv` files, or a
`growth_data.csv` at the `Growth_rates_analysis/` root from before scopes, is not read: the stage
stops (rc=1, "growth_data.csv not found … Run growth_analysis first") and asks for
`growth_analysis` to be re-run.

Which level each position belongs to comes from the grouping axis the sample sheet binds. Only on
an experiment with no sample sheet does the stage fall back to
`Growth_rates_analysis/cm_concentrations.csv`, the older per-position `Cm` table, when one is
there (`growth_analysis` writes it only for a legacy-schema sheet). It is an input here, never an
output: this stage reads it and does not rewrite or remove it.

One consequence for these tests: every cell in a split contributes to that split's distribution,
transient included. Where a split begins with a re-adaptation, the test is being run on a mixture
of two physiological states, which inflates the spread (measured on one experiment: ×1.68 on the
affected split) and can move the level ordering. Both effects were confined to that one split; the
drug-only split — which carries the dose-response conclusions — was unaffected (spread ×1.02 /
×0.99, ordering unchanged). Check before quoting a switch split's comparisons:
[[Analysis Growth Over Time]] → *Reading a split that follows a medium switch*.


### Constants

| Constant | Value |
|---|---|
| `friendchip.runners._helpers.violins.VIOLIN_MIN_OBSERVATIONS` | 200 (the fewest windows a chamber joins a violin with) |
| `friendchip.runners._helpers.violins.VIOLIN_SPAN` | 0.99 (the middle share of the values an outline covers) |
| `friendchip.runners._helpers.violins.VIOLIN_SMOOTHING_BINS` | 1.5 (the outline's Gaussian smoothing, in bins) |
| `friendchip.runners.growth_significance.VIOLIN_RATE_BIN` | 0.01 (h⁻¹, the bin width: the step the rate is stored at) |

### Narrowing to some positions (`--positions`)

`positions.selected` (which `--positions` sets for one run) picks the rows of each scope's
`growth_data.csv` the tests read, before level coverage and the sparse and coupled gates, which
then judge the rows left; the per-cell distributions and the mixed-effects fit read the lineage
tables of the selected positions only. A split none of the selected positions has rows in is not
analysed, and `friendchip verify growth_significance` does not expect it. The outputs are
rewritten in place from the selected positions alone, so run the stage again without the flag
to get back the analysis of every position. When the selection leaves a position of the table
out, the message says *Narrowed by positions.selected (--positions) to …* and
`details.positions_selected` lists the positions read. Each scope's `significance/` folder
holds `_significance_run.json`, the record of the last run over it: the `growth_data.csv` it
read (fingerprinted) and, when narrowed, the positions; each split has its own beside its files
(*Which splits a re-run redoes*, below). `friendchip verify growth_significance`
and `friendchip status` read a folder written from other positions than the config's
`positions.selected`, or from rows that have changed since, as stale and say which. A folder
written before the record existed has none and is checked as before. A selected position the table does
not hold is named in the message and in `details.positions_without_data`, and a selection naming
no position of the table stops the stage with exit code 1, the previous results left as they
were.

### Which splits a re-run redoes

In each scope, a split whose outputs are current is kept as it stands, and only the others are
tested again. No file here holds two splits; the summary, ANOVA and effect-size tables, the strain
overlay and the paired scatter hold every channel of one split, so a change in one channel redoes
the split. The log says which, and why (`Skipping growth significance (whole_chamber), split
'starved' — complete`, `Running growth significance (whole_chamber), split 'starveddrug' — its rows
of growth_data.csv changed`), the stage's message counts them (`7 of 14 split(s) unchanged since the
last run over 7 scopes, outputs kept`), and `details.splits_reused` names the whole chamber's, each
scope's being under `details.scopes`. The gates and the normalisation baselines are judged again on
every run, so what they left out is reported for a kept split too.

Each split's directory (the `significance/` folder itself when the experiment has no splits) holds a
record, `_job.json`, of what its files, those in `normalized/` included, were made from. The split
is redone when any of this differs, or when a file the record lists is gone:

| What | When it changes |
|---|---|
| The split's own rows of the scope's `growth_data.csv` | any value in them, compared by content: the table holds every split, and `growth_analysis` writes it whole, so a rewrite that changed another split's rows does not redo this one |
| The lineage tables the per-cell views read (whole chamber) | a position's `_updated.csv` for this split was rewritten (by name, size and modification time), appeared or went, or its split cut is out of date |
| The positions | another `positions.selected` that leaves some of the split's rows out, or lets them in |
| The levels | a position moved to another level, or the tests group by another column of the sample sheet |
| What the gates left out | `growth_analysis.min_cells_per_frame`, `growth_analysis.excluded_positions` or its reasons, `analysis.factors.dose_splits`, or a chamber of **this** split that crossed the cell count |
| The other settings | `metric`, `alpha`, `dormant_threshold`, the channels |
| The figures' look | a strain's colour or name, a chamber's shown name |

A split is also redone when a test, a fit or a figure of it could not be made last time, and once
after an upgrade from a FriendChip version that kept no such record. `--test` and `--force` redo
every split. Use `--force` after changing the code that writes these files.

The violins across splits hold every split, so they have one record per scope, `_violins_job.json`
in its `significance/` folder, and are redrawn when any split's lineage or proximity table, the
interface distances or cut-offs, the gates, the levels or the look changes; the splits' own files
are left as they are.

`verify` asks the same question of each split's record, so it calls stale exactly the splits whose
record no longer matches. A split with no record is judged by `_significance_run.json` (above).

### Re-running: superseded files are removed

Each run removes its own previous output files from the directory it writes into and puts the
new set in their place. Without this, anything that changes an output *name* — the grouping
axis's slug (`…_vs_cm.png` → `…_vs_antibiotic.png`), a metric token, a split suffix — left
BOTH spellings on disk, the old one indistinguishable from the current result except by its
timestamp. `friendchip status` cannot see it: a verifier asks only whether the files it
expects are present, and has no opinion about extra ones.

Only this analysis's own file families are touched — a file you put in the directory yourself
is left alone. Each scope is analysed into a temporary folder beside `significance/`, and the
new files replace the previous ones only once every analysis of that scope has finished, so a
run that produces nothing never deletes a previous good one: a run with no rows, one with no
metric column, and one whose analysis fails part-way all stop at an error and leave the
previous results exactly as they were.

### Config

| Key | Effect |
|---|---|
| `metric` | `both` (default: `growth_rate` and `growth_rate_all_windows`) or any one `growth_data.csv` column, e.g. `growth_rate_cell_number_all_windows`. A column other than those two keeps its own name as the filename token. A scope whose table lacks the column skips it with a log line (the cell-number rate is in the whole chamber's table only) |
| `dormant_threshold` | \|growth\| below this (h⁻¹) counts as dormant (default 0.02) |
| `alpha` | the significance level of the pairwise tests (0.05 unless set): the `reject` column of the Tukey, Dunn and Dunnett tables, and so the compact letter display built from Tukey. The stars on the figures use fixed cut-offs (0.05 / 0.01 / 0.001) whatever it is set to. Any value strictly between 0 and 1; the webapp saves it as typed, and saves anything else as the default |
| `expt_config` | colour/label preset — which channel carries which cell type (`ProtAux`, `AuxProt`, `AuxAux`, `AuxAuxSwapped`). Default blank: `general.experiment_type`, then the sample sheet. A value that contradicts the sample sheet is used, with a warning in the log. `growth_model` and `aggregate` read the same chain |
| `growth_analysis.min_cells_per_frame` | a position × channel below this many cells per frame (median) is excluded from every test here, and named in the message + `details.excluded_sparse_channels` (default 20; `0` = off). See *Analysis-Growth-Analysis* → *A chamber too sparse to be a replicate* |

> `--test` reads the full run's `growth_data.csv`, never the table `growth_analysis --test`
> writes: that one holds a single position per level, which leaves ANOVA, Tukey and Dunnett no
> residual degrees of freedom.
> With no full table the test stops and says so.
>
> The single-cell distributions and mixed-effects views need the lineage CSVs (read over the network),
> so they're skipped in `--test` mode and best-effort (skipped with a log line if lineage isn't
> present, e.g. when significance is run from an exported `growth_data.csv` alone).

### Categorical grouping axes

ANOVA, Kruskal–Wallis, Tukey, Dunn, CLD and the box plots work on any axis (Dunnett, which needs a drug-free level, is skipped on a categorical one), so binding `analysis.factors.group_by` to a categorical factor (e.g. `Medium`) is fully supported — this is the right instrument for comparing named levels. Output filenames carry the factor slug (`…_vs_medium_…`); a `Cm` axis keeps `…_vs_cm_…`. See [[Experiment Factors]].

Four views need an ordered numeric dose, so on a categorical axis they are **skipped, each with a
log line** — their absence there is by design, not a failure:

- the strain overlay (`strain_overlay_vs_<axis>_*.png`);
- the per-channel means ± 95% CI figures (`mean_ci95_vs_<axis>_<channel>_*.png`); the mean and
  95% CI of every level are still in the `significance_summary_*.csv` columns;
- the dormant-fraction figure (`percell_dormant_fraction_vs_<axis>_*.png`);
  `percell_distribution_summary_*.csv` is still written;
- the mixed-effects dose-slope fit: both `percell_mixed_effects_summary_*.csv` and its figure.

The paired strain scatter and the per-cell violins are still drawn. Like Dunnett, the normalised
view needs a level 0 as well, so a categorical axis writes no `normalized/` tables either.

### Why the optimiser is recorded

The between-position variance is fitted through statsmodels' sequence of optimisers, and the one
that answered is `fit_optimiser`. Pinned to a single optimiser, the fit fails silently: on
simulated data with a true between-position variance of 0.25, a fit pinned to `lbfgs` railed 5 of
12 synthetic fits to a variance of 0 while reporting `converged=True`. Every degenerate fit seen so
far read `converged=True`, which is why `random_intercept_degenerate`, not `converged`, is the
gate.

### Groups are channels — unless a plate mixes orientations

The statistics compare the levels of each **channel**, because within one experiment a channel
normally carries one cell type. A plate that images the pair both ways round (the prototroph on
GFP at some positions and on mCherry at others) would pool a prototroph and an auxotroph into one
channel's statistics, so there each channel is split by the cell type its sample sheet declares
at each position: `tukey_GFP-Prototroph_*`, `tukey_GFP-Auxotroph_*`. Every other experiment keeps
its channel names. The same rule holds for every per-level statistic in the pipeline; a study
across experiments groups by cell type alone (see [[Command growth-significance-multi]]).
