# Analysis: Growth Model (Greulich dose–response)

> Task-first guide: [[Guide Compare Doses and Replicates]].

**Command:** `growth-model` (also the last step of `reanalyse`) · **Env:** `bioio` ·
**Output:** `<scope>/growth_model/[<split>/]` — the model (the fitted curve, its table and the MIC
figures) and, beside it, the growth-rate summary figures it draws. One fit per
analysis scope (`whole_chamber`, each `interface_<R>um` and `interface_both_<R>um`; never
pooled), with the scope in every
filename after the metric (`greulich_model_results_positive_only_whole_chamber_starveddrug.csv`);
a study is fitted per scope the same way, one experiment's own scope table given to
`growth-model --growth-data` takes the scope from its directory (see *Where each figure lands*
below), and only a table with neither (a hand-given table, an aggregate from an older version)
gets no scope and no token. Both trajectories share one directory; the metric is a filename token, not
a subdirectory, as in every other analysis.

Fits a mechanistic **dose–response model** to growth rate vs drug concentration and extracts the
classic pharmacodynamic summaries: the **half-inhibition dose** (the potency usually called IC50)
and the **MIC**, beside the model's own parameters (Greulich's scale IC50\* and ρ), all with
confidence intervals. See
[[Command growth-model]] for flags.

## What you do with it

You have growth rates at several doses of the drug, from one experiment or a study, and want each
strain's potency: the dose that halves its growth rate and the dose that stops it, each with a
confidence interval.

- On one experiment, [[Command reanalyse]] runs the `growth_model` stage last. It fits each scope's
  `growth_data.csv` into `Growth_rates_analysis/<scope>/growth_model/`, a folder per split; each
  scope is fitted on its own, never pooled.
- On a study, build the aggregate with [[Command aggregate]], then fit it with
  [[Command growth-model]] `--base-dir`.
- The fit needs a numeric dose with a zero (`analysis.factors.dose`); with none bound the stage
  skips with its reason ([[Experiment Factors]]).
- Declare the splits the drug was applied in (`analysis.factors.dose_splits`): only those are
  fitted (*Which splits get fitted*, under Reference).
- Open `greulich_model_results_<trajectory>[_<scope>][_<split>].csv` in the drug split. Read
  `status` first, then `half_inhibition_dose` with its 95% CI and
  `half_inhibition_dose_extrapolated`.

## Reading the figures

Each name continues `[_<scope>][_<split>].png`, `<trajectory>` being `positive_only` or
`all_windows`, in `<scope>/growth_model/[<split>/]` (*Where each figure lands*, under Reference).
The summary figures are drawn for every split; the fit only for a dose split.

| Figure | What it shows | How to read it |
|---|---|---|
| `greulich_model_fit_<trajectory>` | The per-dose means of the normalised growth with the fitted curve, its parameter box and MIC markers; a refused channel in a lower panel, its reason in the legend; on the right, the biomass-weighted second fit | The points should follow the curve. The box gives each estimate with its 95% CI and marks one that is extrapolated; a channel with no curve was refused, and the panel says why |
| `normalized_growth_rates_<trajectory>` | Exactly the points the fit is fitted to, without the curve: each replicate divided by its own drug-free mean | Dose 0 sits at 1.0. The bars are across positions with one acquisition and across acquisitions with two or more; the foot caption says which |
| `mic_per_channel_<trajectory>` | The model and the data-driven MIC per channel | A hollow bar is a provisional (`unconstrained`) model MIC. Absent, not failed, when no channel has a MIC to draw, as can happen on a sub-MIC dose range |
| `greulich_growth_rates_<trajectory>`, `greulich_growth_rates_bw_<trajectory>` | Mean ± SD per dose, and the box plot of the distribution the fit is taken over; only when the input spans more than one replicate | The rates before normalising: the drug-free level and the spread behind each point |
| `multi_growth_rates_<trajectory>`, `multi_growth_rates_bw_<trajectory>`, `multi_normalized_growth_rates_<trajectory>` | Each replicate's own curve, thin, under the bold mean; the box over the replicate means; more than one replicate only | Whether one acquisition carries the mean |

## How to interpret

Steps 1-6 are the short reading; *The reading in full*, under Reference, gives each with its
thresholds and caveats.

1. **The potency is `half_inhibition_dose`, not the `IC50` column.** A lower half dose is a more
   sensitive strain; compare cell types on it, with its 95% CI. The `IC50` column is the model's
   scale IC50\*, comparable across strains only together with ρ (`lambda0_star`). Do not read
   resistance off the trophic role.
2. **Check `half_inhibition_dose_extrapolated`.** `true` puts the potency beyond the highest dose
   tested: an extrapolation, not a measured dose. `IC50_extrapolated` tests the scale, not the
   potency.
3. **On a sub-MIC dose range there is usually no MIC.** The model MIC is then an extrapolation
   (`mic_model_extrapolated` true: read it as "above the highest dose tested") or absent. Report
   the data-driven `mic_data` when it exists, with `n_dates_mic` against `n_dates`; blank means no
   date was inhibited within the doses tested.
4. **The metric changes the answer.** On the positive-only rate a sensitive strain may never halve,
   so `half_inhibition_dose` is blank; the signed rate gives a half dose. By default both are
   fitted, the metric a token in each file name ([[Analysis Growth Rate Metric]]).
5. **A flat response gives a wide interval.** Do not quote a half dose from a barely declining
   curve without its CI. R² does not say whether the fit pins the potency down; `status` does
   (`unconstrained`).
6. **A refused fit is a verdict, not a failed fit.** The monotone inhibition model does not
   describe that channel's points, so it has no curve, no potency and no model MIC. A refusal is not
   evidence of any particular interaction: look at the per-dose means and their SEMs, and measure
   the dose dependence with [[Analysis Interaction Model]] and [[Analysis Radius Correlation]].
   The figure prints a refusal with its numbers only: `refused: lack of fit (chi2/df, F test p)`
   means the curve misses the points by more than their SEMs allow (the `status` column keeps that
   sentence; *Lack of fit*, under Reference). The fit is the two-parameter model of Greulich et al.
   (2015) (*Where the method comes from*). A fit figure footed "Level-0 baseline differs at …"
   has a baseline that moves at the `SENSITIVITY_MIN_CELLS` gate; the fit does
   not, and `baseline_level0_min_cells_40` gives the baseline there.
7. **A split without the drug is a negative control.** Only the declared dose splits are fitted; a
   fit in a drug-free split (when `dose_splits` is empty) describes no potency (*Which splits get
   fitted*, under Reference).

## Next step

- Comparing doses and replicates from start to end: [[Guide Compare Doses and Replicates]].
- The command's flags, and fitting a study: [[Command growth-model]].
- A refused, non-monotone channel: [[Analysis Interaction Model]] and
  [[Analysis Radius Correlation]].
- Whether the levels differ at all, without a model: [[Analysis Growth Significance]], and across
  replicates [[Analysis Two-Way ANOVA]].
- Potencies across dates in the warehouse: [[Command growth-database]].

## Background

### What question it answers

*How potent is the drug against each strain: at what dose does its growth rate halve, and at what
dose does growth essentially stop?* The stage answers with one fitted curve per channel (per cell
type on a study) and reads both doses off it, with 95% confidence intervals. It answers only where
the response is a monotone fall; otherwise it says so and reports no potency.

### Where the method comes from

The model is from **Greulich, Scott, Evans & Allen (2015)**, *Mol. Syst. Biol.*, who derived it
for **ribosome-targeting antibiotics** (translation inhibitors, reversibly or irreversibly
binding). It couples drug transport into the cell and ribosome binding with the bacterial growth
laws of **Scott et al. (2010)**, *Science*, and reduces to a cubic in the relative growth rate with
two parameter combinations: a rate λ₀\* that measures how reversible transport and binding are, and
a concentration scale IC50\*. A small λ₀\*/λ₀ gives a threshold-like, bistable drop; a large one
gives a smooth, gradual decline. For those drugs the two parameters have a mechanistic meaning.
FriendChip fits the cubic to whatever numeric dose the experiment binds (`analysis.factors.dose`);
for a drug with another target, or a factor that is not a drug, it is an empirical monotone curve
and its parameters are fit constants, not the mechanism's. Normalising to the drug-free mean and
starting the fit where the data cross half of it are inherited from the Image Analysis Applet, on
which FriendChip builds.

### Why it is used here

A microfluidic dose series has a handful of doses (the fit needs at least `GREULICH_MIN_DOSES`) and one mean rate
per chamber. The Greulich cubic has two free parameters, is monotone by construction, passes
through 1 at dose 0, and gives the half-inhibition dose and the MIC as functions of the same two
numbers, so both carry intervals from one fit. Reading the half dose off the points by linear
interpolation, the simpler route, gives no interval and no MIC beyond the last point. Dividing each
acquisition by its **own** drug-free mean makes chips with different baseline growth comparable,
which is what lets a study pool acquisitions. The drug-free rate λ₀ is therefore not fitted: it is
divided out, and reported beside the fit as `baseline_level0`.

In a co-culture a strain's growth can depend on its partner as well as on the drug, and an
interaction between strains can make a dose response non-monotone. That is why the stage tests the
shape (the monotonicity guard and the lack-of-fit test) before it reports a potency, and refuses
rather than fits.

### The mathematics

**Notation:** c = dose; g = a position's mean growth rate (the chosen metric); z = growth relative
to the drug-free rate, λ/λ₀; ρ = λ₀\*/λ₀ (the `lambda0_star` column); IC50\* = the concentration
scale (the `IC50` column).

```
Normalise     y = g / ḡ₀              ḡ₀ = the acquisition's own dose-0 mean, strictly positive
Points        z̄(c) = mean over acquisitions of (mean over positions of y)
              SEM(c): ≥ 2 acquisitions → sd across acquisitions / √n
                      1 acquisition   → sd across positions / √n, widened by the baseline's own
                                        relative SEM r₀:  |z̄|·√((SEM/z̄)² + r₀²)

Model         z³ − z² + (ρ²/4 + ρ·c / (2·IC50*))·z − ρ²/4 = 0
              z(c) = the largest real root in [0, 1];   z(0) = 1 exactly
Inverse       c(z) = 2·IC50*·(1 − z)·(ρ²/4 + z²) / (ρ·z)
Half dose     c½ = c(½) = IC50*·(1 + ρ²) / (2ρ)          (= IC50* only at ρ = 1)
Model MIC     the c with z(c) = 0.01, searched on [0, 10 × top dose]; NaN if not reached
Data MIC      per acquisition: the lowest tested dose with z̄ ≤ 0.01;
              then mean ± t₀.₉₇₅,ₙ₋₁·SEM over the acquisitions that reached it

Fit           minimise χ² = Σ_c ((z̄(c) − z(c)) / SEM(c))²   (unweighted if a dosed point has no SEM)
              start IC50* = the dose where the points first cross ½ (none: the dose nearest ½), ρ = 1
              box ρ ∈ [0.2, 3], IC50* ∈ [0.01, 5 × top dose];  at least GREULICH_MIN_DOSES doses
Bistable band ρ < 2/(3√3) ≈ 0.385: the curve drops at the fold that ends its upper branch

Monotonicity  rebound = max over c of ( z̄(c) − min_{c' ≤ c} z̄(c') );
              refused if rebound > 0.15 × z̄(lowest dose)
R²            1 − SS_res/SS_tot, unweighted, every dose including 0;  refused if R² ≤ 0
Lack of fit   F = Σ_dosed ((z̄ − z)/SEM)² / (n_dosed − 2)  against F(n_dosed − 2, ci_df);
              refused if p < 0.05;   ci_df = the smallest count behind any SEM, − 1
Unconstrained SE(IC50*) ≥ IC50*, or a parameter within 10⁻⁴ of the box's span of a bound
95% CI        { t : min over the other parameter of χ²(t) − χ²_min ≤ cut }
              cut = F₀.₉₅(1, df) · gᵀVg / gᵀV_model·g
```

- The *Model* line is the cubic as FriendChip solves it, in z = λ/λ₀; the paper states the model
  as its equation 7, in its own notation.
- The dose-0 point is 1 by construction with a residual of exactly zero, so it never counts as a
  degree of freedom; in a weighted fit it takes the smallest dosed SEM, which has no effect.
- **Where the code departs from the paper:** λ₀ is divided out rather than fitted, so ρ is
  estimated as a ratio (the paper separates λ₀\* as a rate by sharing it across media); the fit is
  a bounded, SEM-weighted least-squares fit (SciPy's `curve_fit`) inside the box above, not the
  paper's Powell minimisation; and the curve is fitted to per-dose means of chamber
  rates, not to batch-culture growth curves.
- In the CI cut, g is the gradient of the quantity, V_model the fit's own covariance and V a
  sandwich covariance that adds the error each replicate's doses share through its baseline and
  any day effect. *The confidence intervals* below gives the rules in words.
- The fit's fixed numbers are module constants, checked against the code: their table is
  *Constants*, under Reference.

### What it cannot tell you

- **It does not identify a mechanism.** Outside the drug class it was derived for, IC50\* and ρ
  are curve constants. ρ is a ratio, not a rate (see `lambda0_star` in *What it reports*).
- **A refusal is not a measurement of an interaction.** It says only that the monotone model does
  not describe that channel's points (*How to interpret* #6).
- **A MIC beyond the tested doses is an extrapolation**, and on a sub-MIC design there may be none
  (*How to interpret* #3, and the `*_extrapolated` flags).
- **One experiment's intervals are within-day precision**, not reproducibility: the positions of
  one chip are technical replicates (*The confidence intervals*).
- **Only dose splits are fitted, and splits are never pooled**
  (*Which splits get fitted*).

## Reference

### File naming

> **Naming.** Outputs are `<descriptor>_<metric-token>[_<scope>]_<split>.ext` — the
> metric qualifier (`positive_only` / `all_windows`) follows the descriptor, then the scope (absent
> for a table with no scope), then the split (absent for an unsplit run). Files written by an older
> FriendChip version may use a metric-first spelling; readers accept both.

### What it reports

One row per channel, every row with the same columns in the same order. A study fitted per cell
type names its first column `cell_type` instead of `channel` (see [[Command growth-model]]). An
experiment, or a study whose members, bind `group_by` to another factor than the dose (a medium
beside an antibiotic) and hold more than one level of it has one row per (channel or cell type,
level) instead, with two more columns after the first.

| Quantity | Meaning |
|---|---|
| **channel** / **cell_type** | what the row fits: a channel of one experiment, or a cell type of a study (`Prototroph`, `Auxotroph 1` …). |
| **axis_factor**, **level** | only on a fit per level of its grouping factor (one experiment's or a study's): the factor's name (`Medium`) and the level this row's curve is fitted on (`M9`). Each level has its own curve, normalised to its own dose-0 mean; no row pools the levels. |
| **IC50** | Greulich's concentration **scale** IC50\* — the fitted parameter, **not** the dose that halves growth. Setting z = ½ in the model's cubic gives c = IC50\*·(1 + ρ²)/(2ρ), so the two agree only at ρ = 1 and the half dose is otherwise larger (Greulich et al. 2015 report the half-inhibition dose as IC50 = IC50\*·(λ₀/λ₀\* + λ₀\*/λ₀)/2). The column keeps its name so the warehouse and notebooks keep reading it. |
| **half_inhibition_dose** | the dose at which the fitted curve falls to **half** the drug-free rate — the potency most readers mean by "IC50". Read off the drawn curve by the MIC's root-finder. It equals IC50\*·(1 + ρ²)/(2ρ) for every ρ, the bistable band (ρ < 0.385) included: the curve's jump there always starts below ½ of the drug-free rate, so it never skips the ½ crossing; `_ci95_low`/`_high` by the same profile-likelihood rule as every interval (see *The confidence intervals*). NaN when the curve never reaches ½ within the search range (`_MIC_SEARCH_MULT` × the top dose). The figure's dashed half-baseline line marks this crossing. |
| **half_inhibition_dose_extrapolated** | **true** if the half-inhibition dose lies beyond the highest measured dose — the potency is then an extrapolation of the curve, not a measured dose. **Blank** when there is no half-inhibition dose (the curve never halves within the search range: beyond `_MIC_SEARCH_MULT` × the top dose, so past the data too) and on a channel that never reached the fit. Absent from tables written by an older version: compare `half_inhibition_dose` with the top dose yourself there. |
| **IC50_extrapolated** | **true** if the **scale** IC50\* lies beyond the highest measured dose. It tests IC50\*, not the half-inhibition dose: since the half dose is never below IC50\*, a half dose past the top dose can carry `IC50_extrapolated = false` (ρ = 0.5 and IC50\* = 0.9 × the top dose put the half dose at 1.125 × it), so read the potency's flag from `half_inhibition_dose_extrapolated`. Empty on a channel that never reached the fit (skipped or failed). The column is always present, just before `status`. |
| **IC50_se** / **lambda0_star_se** | the standard errors of the two fitted parameters, from the fit's covariance (the SEMs' own when the fit is weighted, the residuals' when it is not; see *The confidence intervals*). The `unconstrained` rule reads `IC50_se`. They are not the CIs: use the `_ci95_` columns for an interval. |
| **IC50_ci95_low** / **_high**, **lambda0_star_ci95_low** / **_high** | the 95% CIs of the two parameters, by the profile-likelihood rule of *The confidence intervals*. An end at the fit's box is open: `0` below, `inf` above. |
| **MIC** | dose for near-complete inhibition, at the `--mic-threshold` level (default `DEFAULT_MIC_THRESHOLD`, 0.01 = 99% inhibition). Reported two ways: model-based (`mic_model`, curve root-finding, with its profile-likelihood CI in `mic_model_ci95_low` / `_high`) and data-driven (`mic_data`, per-date → mean ± 95% CI in `mic_data_ci95_low` / `_high`). The `growth_model` stage always uses `DEFAULT_MIC_THRESHOLD`; only the command's `--mic-threshold` changes it. The four data-driven columns (`mic_data`, its two CI ends, `n_dates_mic`) sit after `status`, and a table has them only when at least one channel's date reached the threshold: when none did, the columns are **absent**, not blank, so the header differs between tables. A non-monotone channel keeps `n_dates_mic` but has its three `mic_data` columns blanked. |
| **mic_model_extrapolated** | **true** if the model MIC lies beyond the highest measured dose (the root-finder searches up to `_MIC_SEARCH_MULT` × it). The `IC50_extrapolated` flag for the MIC — and on a deliberately sub-MIC dose range it is *expected* to be true, or the model MIC absent. **false** also where there is **no** model MIC, unlike `half_inhibition_dose_extrapolated`, which is blank there: on a channel that never reached the fit (skipped or failed), and on a fit whose curve never falls to the threshold within `_MIC_SEARCH_MULT` × the top dose (`mic_model` NaN). So `false` means "the MIC lies within the tested range" only where `mic_model` is finite. See "How to interpret" #3. |
| **n_dates_mic** | how many dates contributed a data-driven MIC. Compare it to `n_dates`: any shortfall is dates whose growth never fell to the threshold within the tested range (censored, not zero). Blank on a channel none of whose dates reached it. |
| **lambda0_star** | **ρ = λ₀\*/λ₀**, the fit's second parameter: Greulich's λ₀\* divided by the drug-free growth rate λ₀. **Dimensionless, not a rate.** Growth is normalised to each replicate's own drug-free mean, so only the ratio is identified (Greulich et al. 2015 separate λ₀\* as a rate only by sharing it across media with different λ₀). The column keeps its name so the warehouse and notebooks keep reading it, as `IC50` does. |
| **lack_of_fit_F** / **_df** / **_p** | the lack-of-fit test of a weighted fit: χ² over the dosed points per residual degree of freedom, that df, and its p against F(df, `ci_df`). NaN on an unweighted fit, which is not tested (see *Lack of fit*). |
| **ci_method** / **ci_df** | how the row's 95% CIs were computed, and the replicate units behind the SEMs − 1 (the df the lack-of-fit test uses) — see *The confidence intervals* below. `profile_sandwich_cut`: profile-likelihood intervals whose cut carries the shared baseline and day errors; `profile_model_cut`: the same intervals, cut on the fit's own covariance because the design could not carry the adjustment. A table from an older FriendChip version may read `absolute_sigma_t` / `unweighted_anchor_free_t` (± t·SE and a Monte-Carlo interval, which under-cover); re-run to get profile intervals. Both blank on a channel that never reached the fit. `ci_method` alone is also blank, with every `_ci95_` end and every per-interval `*_ci_df` NaN, on a channel that **did** fit but whose intervals could not be computed: the interval computation raised (the log names the channel: `no confidence intervals (…)`), or an unweighted fit passes through every dosed point exactly, so the residuals give no scale. Such a row keeps its estimates, standard errors, `ci_df`, `ci_basis` and `status`; tell it from a channel that never fitted by `status` (`fit ok` / `unconstrained` against `skipped` / `fit failed`) or a finite `IC50`. A table without these columns at all comes from an older version whose CIs are too narrow. |
| **IC50_ci_df** … **mic_model_ci_df** | the df behind each interval's cut: the sandwich's Satterthwaite df, or replicates − 1 where the cluster-robust cut was the wider. NaN where its interval is (a channel that never fitted, or one whose intervals could not be computed; see `ci_method`). Absent from tables written by an older version. |
| **ci_basis** | which spread those CIs rest on: `replicates` (every dosed SEM across dates), `positions` (across the positions of a single date: within-day precision, not comparable with a study's interval), `mixed` (at least one dose was imaged on a single acquisition, so its SEM is across that acquisition's positions, while the others span several acquisitions; the log warns that some doses were imaged on one replicate only), `residuals` (an unweighted fit). A dose imaged on 2 of 3 acquisitions still reads `replicates`. In every weighted fit, whatever the basis, the smallest count behind any SEM the fit uses sets `ci_df`. Blank with no fit; absent from tables written by an older version. |
| **R2** / **RMSE** | fit quality: R² and the root-mean-square residual of the normalised growth. Both are **unweighted**, over every dose **including the dose-0 anchor** (1.0 by construction, residual zero), whatever the fit's weighting. A weighted fit minimises the SEM-weighted χ², not these, so its R² is a plain description of how close the curve runs to the means: an R² ≤ 0 (which refuses the fit, see `status`) says the curve is further from the means than their flat average, not that the weighted fit is worse than a flat line. The weighted check is the lack-of-fit test. |
| **n_points** / **n_dates** | the distinct doses the channel has, and the largest number of dates behind any dose's mean (`1` for one experiment's table). Compare `n_dates_mic` with `n_dates`. |
| **monotonic** | **false** when the channel's dose-response is *not* monotone-decreasing (an intermediate/high-dose growth rebound). The Greulich model is monotone-decreasing by construction, so a non-monotone channel is **refused, not fit** — its IC50/λ₀*/MIC come back NaN and `status` reads `skipped: non-monotone dose-response`. That refusal is a verdict on the model, not a failed fit — see "How to interpret" #6. |
| **status** | `fit ok`, `unconstrained: …` (a provisional fit, see *`unconstrained`* below), or the reason the fit was refused or never ran. A Phase channel is never fitted (`skipped: phase channel`; it has no data MIC either). A channel with fewer than `GREULICH_MIN_DOSES` concentrations is skipped next (`skipped: fewer than 4 concentrations`; readers count it as refused). An optimiser error is `fit failed: <the error>`, every number NaN. Three gates refuse the rest: the monotonicity one above; **R² ≤ 0** — a curve explaining *less* variance than a horizontal line means no dose-response was detected, so there is no potency to report (`refused: no dose-response (R² = … ≤ 0)`); and **lack of fit** — the curve misses the points by more than their SEMs allow (`refused: lack of fit (chi2/df = …, F(a, b) p = …)`, see *Lack of fit* below). The fitted numbers stay in the CSV as diagnostics; the plot shows the data points with **no curve and no parameter box**, and the MIC summary skips the channel. |

Plots (named like the tables, `<descriptor>_<trajectory>[_<scope>][_<split>].png`): the fitted
dose-response curve with the measured per-dose means overlaid, MIC markers on the fit
(`greulich_model_fit_<trajectory>[_<scope>][_<split>].png`), a
`mic_per_channel_<trajectory>[_<scope>][_<split>].png` bar chart (drawn only when at least one non-Phase channel has a
model MIC from a fit that was not refused, or a data-driven MIC: on a dose range that never reaches
the threshold it is absent, not failed, and a re-run removes an earlier copy), and — when the input spans more than one replicate (a
`growth-model --base-dir <study>` fit) — `greulich_growth_rates_<trajectory>[_<scope>][_<split>].png`,
mean ± SD per dose, and `greulich_growth_rates_bw_<trajectory>[_<scope>][_<split>].png`, the
box-and-whisker of the distribution the fit is taken over.
Over one experiment those two would repeat [[Analysis Growth Analysis]]'s `growth_rates_*`
figures from the same table, so the stage does not draw them, and a re-run removes a copy an older
version left. `greulich_growth_rates_bw_*` and [[Analysis Growth Analysis]]'s `growth_rates_bw_*`
in `plots/` are different figures (this one is over the **cross-date** frame under the chosen
`--metric`, the other over one experiment's `growth_data.csv` per split, one per metric), and their
names say so. The parameter box carries `(extrapolated)` beside each number whose own flag is
true — IC50\* from `IC50_extrapolated`, the half-inhibition dose from
`half_inhibition_dose_extrapolated` — so neither can be read as measured when it isn't.
It prints each quantity with the results table's **95% CI**, e.g. `IC50* (scale) = 9.54 [5.28, 12.8]`,
`λ0*/λ0 = 1.63 [0.88, no upper bound]` — the same profile interval as the CSV, so figure and table
tell one story, and asymmetric where the interval is.

**A split with no drug is not a dose-response.** Splits are sequential medium switches in one
timelapse; on a `baseline → starved → starvedDrug` experiment only `starvedDrug` has the drug in the
medium, and a position's dose label is a plan, not an exposure, outside it. The R² gate catches the
worst of this automatically (measured on one experiment: its `baseline` split fitted R² = −4.43 with
IC50 = 100 ± 96 pegged at the parameter bound), but a drug-free split whose fit happens to clear
R² > 0 will still produce a curve — read those two splits as negative controls, not potency
measurements.

### The reading in full

1. **The potency is `half_inhibition_dose`, not the `IC50` column.** Lower half-inhibition dose →
   the strain is more sensitive to the drug; compare cell types on it, with its 95% CI. The `IC50`
   column is Greulich's scale IC50\*, and the half dose is IC50\*·(1 + ρ²)/(2ρ), so two strains with
   different ρ (`lambda0_star`) can rank in opposite orders on the two: IC50\* is comparable across
   strains only together with ρ. Do not read resistance off the role either: resistance is
   independent of trophic status — a prototroph can be sensitive or resistant, and an auxotroph can
   carry a resistance cassette too.
2. **Always check `half_inhibition_dose_extrapolated`.** A resistant strain may report a high half
   dose that is really an extrapolation past your dose range — it is *not* a measured potency. The
   flag exists precisely so you don't over-read it. `IC50_extrapolated` is the same test on the
   scale IC50\*, which the half dose is never below, so it can read `false` while the potency lies
   past the top dose (see *What it reports*).
3. **MIC = "dose that essentially stops growth" — and on a sub-MIC dose range there isn't one.**
   Many co-culture designs choose every dose to be *sub*-MIC on purpose:
   the drug is there to change a strain's growth rate, not to kill it. On such a range:
   - the **model** MIC is a root of the fitted curve extrapolated past the data. When the curve
     reaches the threshold within `_MIC_SEARCH_MULT` × the top dose, `mic_model_extrapolated` is `true`, and that is
     the normal case, not an anomaly — read it as "≥ the highest dose tested", never as a measured
     potency. Markers beyond the plotted x-range are left off the fit plot for the same reason. When
     it does not, `mic_model` is NaN and the flag reads `false`: there, `false` means "no model
     MIC", not "a MIC within the tested range".
   - the **data-driven** MIC cannot extrapolate — it is the lowest *tested* dose whose normalised
     growth fell to the threshold — so it is either a real measured dose or **absent**. A date that
     never reached the threshold is dropped from the average rather than counted at the top dose, so
     `mic_data` is computed over the inhibited dates only (the ones that reached the threshold within
     the tested range). **Check `n_dates_mic` against `n_dates`**; if they differ, the mean is over a
     censored subset, and if `mic_data` and `n_dates_mic` are blank (or the table has no such
     columns), none of that channel's dates was inhibited in range. That is the honest answer for a sub-MIC design.

   Report the data-driven MIC (with its CI and `n_dates_mic`) when it exists; use the model MIC only as
   a fit-consistent interpolation, and only when `mic_model` is finite and its extrapolation flag
   is `false`.
4. **The metric you fit changes the answer dramatically.** With the **positive-only** metric a
   sensitive strain may *never reach 50%* of its drug-free rate → **no half-inhibition dose**:
   `half_inhibition_dose` is NaN (the curve does not halve within `_MIC_SEARCH_MULT` × the top dose) and its flag is
   blank. IC50\* is still a fitted number there, but it is not a potency. The **signed** metric
   collapses under drug and gives a sensible half-inhibition dose. This is the single biggest
   gotcha — see [[Analysis Growth Rate Metric]]. The command fits `both` by default, the metric a
   token in each filename, so you can compare. The `growth_model` stage (what `reanalyse` runs)
   has no metric key of its own: it fits the metrics `growth_significance.metric` names (default
   `both`), and reads the experiment type from `growth_significance.expt_config` (then
   `general.experiment_type`, then the sample sheet), so the fit and the significance tests use
   the same data. Changing that key changes both stages. A column an interface scope's table
   does not carry (the cell-number rate is written for the whole chamber only) skips that scope
   with the reason; the whole chamber's fit decides the stage.
5. **R² and CIs gate trust.** A barely-declining curve gives a wide-CI, poorly-identified fit; don't
   quote a half-inhibition dose from a flat dose-response without noting the uncertainty.
6. **A refused fit is a verdict, not a failed fit.** This is the single most misread output of
   the stage, so read it carefully.

   Greulich is an *inhibition* model: it assumes growth falls as the dose rises. In a co-culture a
   strain's growth can depend on its partner's as well as on the drug, and an interaction between
   strains can make a dose response non-monotone, which is why the monotonicity guard refuses
   rather than fits. A refused channel gets `monotonic=false`, NaN params and no fit curve (the
   data points are still plotted), and its data-driven MIC is suppressed with it: an IC50 forced
   onto a response the model cannot draw would be a potency the points do not support. A refusal
   is not evidence of any particular interaction either; it says only that the monotone model does
   not describe that channel's points.

   What to do instead: quantify that channel's dose dependence with [[Analysis Interaction Model]]
   (`growth ~ f(donor field)`, with the dose as the instrument) and [[Analysis Radius Correlation]]. Report
   the refusal itself alongside them — "the monotone inhibition model was refused for this channel"
   is a statement about the data, and the reason string in `status` is its evidence.

   Two caveats before you read anything into a refusal: the guard fires on *any* rebound above a prior trough
   larger than `_MONO_REBOUND_FRAC` of the drug-free baseline, so it cannot by itself distinguish a real non-monotone
   response from a noisy monotone channel — check the per-dose means and their SEMs — and it says nothing
   about *where* the peak is. It is a flag to go look, not a measurement.

### Single vs multi experiment

- `--growth-data <growth_data.csv>` — fit one experiment's table, for example
  `<exp>/Growth_rates_analysis/whole_chamber/growth_data.csv`. `reanalyse` runs the stage
  (`friendchip growth_model --config …`), which fits every scope's table into its own
  `<scope>/growth_model/`; this flag fits the one table it is given (see *Where each figure lands*).
  A table with no scope whose fit would be written into the experiment's analysis directory, or
  anywhere inside it, is refused (same section).
- `--base-dir <study root>` — fit pooled replicates from `unified_growth_data.csv` (run
  [[Command aggregate]] first). The data-driven MIC's per-date CI comes from having multiple dates.

When the fitted table holds more than one replicate (one acquisition, below), each summary family
in `growth_model/` also gets a `multi_` counterpart: every replicate's own curve, thin and
semi-transparent, under the bold mean with its error bars. The box-plot one
(`multi_growth_rates_bw_*`) is taken over the per-replicate **means**, not every position — a box
over positions answers "how variable were the chambers", which is not what a cross-experiment
figure is asked. The replicate count decides, not the kind of run: a study whose members are all
one acquisition gets no `multi_*` figure, and its progress line counts one replicate.

**The replicate is one ACQUISITION — date *plus* microscope — throughout.** Two instruments on the
same calendar date are two replicates. One contract: `n_dates`, the progress line, the figure
scheduling (whether the `multi_*` figures are drawn) and the fit all read the same key, so two
acquisitions on one date get their `multi_*` figures and `n_dates = 2`.

**And the bold "(avg)" curve on the raw overlay is the mean of the curves beside it**, not of every
*position* row. Averaging positions would weight the acquisitions by their position coverage — one
acquisition with a single chamber at rate 1 and another with three at rate 3 would draw replicate
curves at 1 and 3 under a bold **2.5**, with chamber spread as its error bar instead of replicate
spread. Positions are media-coupled technical replicates; the acquisition is the unit, as for the
normalised overlay and the multi box.

### Reading the figure's error bars

**What the bars are the spread of depends on how many dates you fed it, and the figure
says which** (a line of the foot caption, bottom-left).

| input | bars are | why |
|---|---|---|
| one experiment | SEM **across positions** | there is one date, so there is no across-date spread to take |
| ≥2 dates (`--base-dir`) | SEM **across dates** | the date is the replication unit — positions are media-coupled *technical* replicates |

`normalized_growth_rates_*` shows **exactly the points the fit was fitted to** — the same values,
the same bars, without the curve: each replicate is divided by its own drug-free mean, as the fit
does, so every replicate's own zero comes out at 1.0. (Pooling every replicate and dividing by the
pooled drug-free mean would make the figure disagree with the fit on a study.)

The single-date bars are the smaller of the two and are **not a substitute for replication**;
they say how consistent the chambers were on that day, not how repeatable the experiment is.

On two or more replicates, every dose-0 value is exactly 1.0 (each replicate divides by its own
drug-free mean), so that point's spread is zero. Its residual is exactly zero too, so its weight
has no effect: it gets the smallest SEM of the dosed points, and the real SEMs weight the fit. A
dosed point with no usable SEM makes the fit unweighted, and the log says so.

**Fits below ρ ≈ 0.385 get a warning.** Below 2/(3√3) the Greulich model is bistable: the
curve drops abruptly at a threshold dose, the fold that ends its growing branch (the warning prints its dose). The fit's box keeps
ρ ≥ 0.2, so the fold a warning can name lies between about 1.54 × IC50\* (ρ just below 0.385)
and about 2.6 × IC50\* (ρ = 0.2, the box's lower bound). A standard error taken next to that drop is not a
real uncertainty, so such a fit logs a warning.

**Normalisation carries the baseline's uncertainty.** Each channel is divided by its own
drug-free mean, and the error is propagated as `|R|·hypot(err/x, err₀/x₀)` rather than simply
divided — the denominator is not exact. The dose-0 point is the exception: it is 1.0 by
construction, so its bar shows the baseline's own relative spread instead.

A channel whose baseline relative error exceeds **`BASELINE_REL_ERR_WARN`** logs a warning and is still
normalised — a fold change against a soft baseline is mostly denominator noise, but the ratio
is still the quantity that travels across dates. On one set of experiments, for example, a
prototroph's baseline had a median relative SEM of 4.6% and an auxotroph's 15.6%, with six of 34
above 30%.

### The confidence intervals

Every 95% CI in the results table — `IC50`, `lambda0_star`,
`half_inhibition_dose` and `mic_model` — is a **profile-likelihood interval with a
sandwich-adjusted cut**:

- **The fit itself is a weighted least-squares fit.** Weighted by the per-dose SEM (the error
  bars above), its covariance the SEMs' own (`absolute_sigma`); the intervals do not change its
  estimates, standard errors or `status`. The `unconstrained` rule reads that standard error, on
  purpose: the status is the fit's **local curvature** at its estimate, the interval is
  **what the data reject**. The two can disagree — an `unconstrained` fit (SE ≥ IC50\*) can carry
  a closed interval that looks tight (planted: Wald −35 to 40, profile 1.65 to 8.70) — so the
  figure names the SE beside the status (*`unconstrained` below*). Re-deriving the status from
  the profile would move existing statuses, and the warehouse and every reader with them.
- **The interval is the set of values the fit cannot reject.** For each candidate value of the
  quantity, the best curve with that value is found and its weighted χ² compared with the
  fit's; the interval is every value whose χ² rises by less than the cut. So it always holds the
  reported estimate, follows the curve's own asymmetry and **never runs below zero**.
- **The cut carries the errors the weights leave out.** Each replicate divides every dose by
  its own noisy drug-free mean, an error its doses share, and a day effect moves a replicate's
  doses together; the fit weights the doses as if independent. The cut F(1, df) is scaled by how
  much wider the real covariance is along that quantity (a sandwich covariance with the shared
  baseline term, each dose's position spread and any day term, Satterthwaite df), and on two or
  more replicates by the wider of that and a cluster-robust one over the replicates (df =
  replicates − 1). Each interval's df is in `*_ci_df`.
- **An end at the fit's box is open.** The fit keeps ρ within `GREULICH_RHO_BOUNDS` and IC50\*
  between `GREULICH_IC50_FLOOR` and `GREULICH_IC50_CEILING_MULT` × the top dose; an interval end the data cannot close inside that box reads **0**
  below or **`inf`** above. Expect this for ρ on four-dose data (an upper end of `inf` in about
  three quarters of the fits on one set of experiments): four doses rarely pin ρ from above. IC50\*'s upper end is open in about one fit in seven, where the doses stop short of the curve's scale. The MIC keeps its
  search-range convention: an upper end past `_MIC_SEARCH_MULT` × the top dose is `inf`, and when
  even the lower end is past it the interval reads (that ceiling, `inf`), "the MIC is above the
  search range".
- **No SEM (one position at a dose on one date):** the fit runs unweighted, the residuals set
  the χ² scale (with the drug-free point out of the dof), and a mean on one position borrows the
  per-position CV pooled over the others for the cut. A date that skipped a dose leaves only that
  dose out of the adjustment.
- **A one-date interval is within-day precision, not biological variability:** the positions
  of one chip share the medium and the day (technical replicates). Report it as such: the row's
  **`ci_basis`** names it (`positions`), and the error-bar footnote on the figure does too.

**Why profile intervals.** Planted Greulich curves pushed through the real fit (a known-answer
validation) show the simpler intervals failing
somewhere. IC50\* ± t·SE ran below zero in 40% of the fits on a set of experiments (−0.82 to 19.9
on one real study), and a model-MIC Monte-Carlo held the planted MIC 80–83% of the time where the
doses bracket it, because the fit's diagonal covariance ignores the shared baseline error. Drawing
every interval from a multivariate t on the sandwich and dropping draws outside the model's
domain fails too: IC50\* and ρ are strongly anti-correlated, so the dropped ρ ≤ 0 draws are the
high-IC50\* ones and the upper bound comes down (IC50\* coverage 0.88 on one date at CV 0.20).
On identical planted data (30 fits per curve, fit ok + unconstrained)
the profile intervals hold every quantity at 0.966–1.00 on every design and noise level, against
0.80–0.99 for the simpler intervals (the model MIC 0.80–0.97, the half-inhibition dose 0.87–0.97);
the one cell under 0.966 is the wide design's MIC at CV 0.05, 0.93 on 29 scorable fits. A wider
stress set (2-date studies, 3-position chips, day effects, unbalanced designs, the bistable band;
49,310 fits) reads ≥ 0.92 in every pooled cell. On real fits the estimates, standard errors and
statuses are identical under either interval, the IC50\* interval is never below zero, and the
half-inhibition interval is a median 0.70× as wide.

**Two dates give df 1** for the cluster-robust cut (F(1, 1) = 161), so a two-date interval is
very wide: two dates do not pin a potency down, and the interval says so.

### Lack of fit

A weighted fit is refused as `refused: lack of fit` when its
curve misses the points by more than their own SEMs allow. The statistic is the weighted χ² over
the **dosed** points divided by its degrees of freedom, n_dosed − 2 (the drug-free point is 1.0 by
construction with a residual of exactly zero, so it is not one), and it is referred to
**F(n_dosed − 2, `ci_df`)**: the SEMs are themselves estimated from `ci_df` + 1 replicate units,
the same count the confidence intervals use. p < `LACK_OF_FIT_ALPHA` refuses. The test comes after the R²
refusal and before `unconstrained`; the fitted numbers stay in the row as diagnostics, with
`lack_of_fit_F` / `_df` / `_p`, and like every refusal the channel gets no curve, no usable MIC,
and its reason on the refused panel. The data-driven MIC is kept: it reads the points, not the
curve.

**Why.** Taking the SEMs as known (*The confidence intervals*) means the IC50 standard error does
not grow when the curve misses the points, so `unconstrained` cannot catch shapes the
monotone model cannot draw. In a co-culture the important one is a **small rebound above the
drug-free rate**, which an interaction between strains can produce and which is too small for the
monotonicity guard's tolerance (`_MONO_REBOUND_FRAC` of the lowest dose's mean). A refusal here, like a non-monotone one, is a reason to look at the points, not a
failed experiment.

**Measured** on planted curves (doses 0/12/16/20 on 5, 3 and 1 dates, and 0/4/8/12/16/20 on 3
dates; false refusals over the known-answer validation's grid, IC50\* 6/10/16 × ρ 0.5/0.8/1.5, 270
fits per cell; rebounds 100 fits per cell). In that validation's own guard rows a 5% rebound is
refused at every noise level and a 10% one 70-100%, where without the test 3-90% of them read
`fit ok`:

| planted | CV 0.05 | CV 0.10 | CV 0.20 |
|---|---|---|---|
| a Greulich curve (false refusal) | 0-2.2% | 0-1.5% | 0-1.1% |
| 5% rebound, 4 doses | 98-100% | 78-99% | 9-91% |
| 10% rebound, 4 doses | 99-100% | 76-92% | 9-68% |
| 5 / 10% rebound, 6 doses | 94 / 97% | 50 / 56% | 9 / 8% |

At high noise a rebound is often refused by the monotonicity guard or left `unconstrained`
instead; what changes is that it is rarely `fit ok`.

**On a set of real experiments** (the drug split, whole chamber, the positive-only rate and its
biomass-weighted twin; 11 studies, each fitted across its dates and per acquisition): none of the
38 reported-rate fits that reached a verdict was refused for lack of fit, and 3 of 37
biomass-weighted ones were (all prototroph, all `fit ok` without the test, p 0.030-0.045).

**Unweighted fits are not tested.** With no SEMs the residuals are the only estimate of the
spread (*The confidence intervals*), so there is nothing independent to test them against;
`lack_of_fit_*` is NaN there.

### The second fit: the biomass-weighted rate

Every fit of a reported trajectory is repeated on its
**biomass-weighted** twin, the same windows weighted by the cell's area
([[Analysis Growth Rate Metric]] → *The biomass-weighted check*). The growth laws the Greulich model
comes from are built on the bulk **mass** growth rate (Scott 2010, Greulich 2015). The reported
per-window mean is a per-cell-frame average, neither a mass rate nor a number rate. So this second
fit is the one whose estimand matches the model's. The reported fit stays the headline.

The second fit adds exactly two things:

- **Its own table:** `greulich_model_results_<trajectory>_biomass_weighted[_<scope>][_<split>].csv`
  (for example `greulich_model_results_positive_only_biomass_weighted_whole_chamber_starveddrug.csv`),
  with the same columns as the reported one. The weighting token follows the trajectory token, so
  the file sorts next to its reported twin; the scope token, as in every growth-model file, comes
  after them and before the split.
- **One panel** on the right of `greulich_model_fit_<trajectory>[_<scope>][_<split>].png`. It shows the
  biomass-weighted points and curve for each channel that the second fit accepted, with the
  reported fit's curve dash-dot-dot in the same colour. Where the two curves overlap, filamentation is
  not moving the fit. A channel the second fit refused is named with its reason rather than drawn,
  for the same reason refused channels get their own panel on the left.

There is **no** biomass-weighted twin of the summary figures (`normalized_*`, `multi_*`) or of
`greulich_growth_rates*`. Those stay on the reported rate alone. An input that predates the
columns, such as a `growth_data.csv` or unified CSV written by an older FriendChip version, skips
the second fit with a note. In `growth-database` the table lands in `growth_model_fits` with `model_metric`
`positive_only_biomass_weighted` or `all_windows_biomass_weighted`. `v_ic50_across_dates` therefore
keeps it apart from the reported fits.

### Why a refused channel sits in its own panel

Both channels are normalised, but a monotone-decreasing fit lives in 0–1 while a refused
channel can rebound to 11–18× its drug-free rate. On one shared axis that leaves the fitted
curve — the point of the figure — as a flat line in the bottom 5%, under the legend. Refused
channels therefore get a **lower panel sharing the dose axis**, with the refusal reason
named in the figure's legend so the missing curve reads as a declined fit rather than a failed
one.

The split keys on **fit status**, not on any strain role, so it works for any channel
pairing; when every channel fits (or none does) there is nothing to separate and the figure
stays a single panel. "Fits" includes an `unconstrained` fit: it is provisional, not refused, and
its curve, parameter box and faint MIC marker are drawn on the upper panel, so its points stay
there with them. Only a refusal (`refused:`, `skipped:`, `fit failed:`, or no fit at all) goes
below.

The figure has **one legend, outside every panel**, to the right of the rightmost one and level
with the top of the reported fit's panel. It names the second fit's curves too, which wear the
same colours, markers and line styles, and adds the one mark that panel alone draws: the
dash-dot-dot curve of the fit to the reported rate. It keys the lower panel's points too, and
the refusal reasons head it under *Not fitted:*; no panel keeps a legend of its own, so none
covers a point. Beside the second fit's panel the legend sits next to that panel, so each list of
refusals names its fit: the legend's reads *Not fitted, reported rate (left):*, the second fit's
own note *Not fitted, biomass-weighted rate:*. A label too long for the legend (a long group
name) is wrapped over several lines, so the legend grows taller, never the figure wider; the
summary and overlay figures wrap their legends the same way, and the MIC figure its bar labels. Every grey mark in the legend has a
line pattern of its own: the level-0 baseline (1.0, the level each group is divided by) solid, the
half baseline dashed, the MIC threshold dash-dot, a model MIC
dotted (a provisional one sparsely dotted and faint), the reported rate's curve dash-dot-dot.

The parameter boxes sit under the reported fit's top right while few groups are fitted
(`PARAMETER_BOXES_IN_PANEL_MAX`), the panel's range raised so no point lies under them. With more
(the dose crossed with another factor, a box per curve) they go in a grid under the panels, below
the dose axis label, where they cannot cover a curve or a point; the figure grows at the foot to
hold them. Either way each box keeps its group's colour, and a provisional fit's box its dashed
edge, and a box wider than its panel on its own (a long group name) has its lines wrapped to the
panel's width, so it never runs over the axis labels beside it.

#### A refused fit has no MIC, anywhere

A refusal on the R² gate still runs the fit, so `mic_model` comes back **finite** — a diagnostic,
kept in `greulich_model_results*.csv` for reading *why* it refused. It is never used as a
measurement: a refused channel's response is one the monotone model does not describe, and showing
its MIC as a solid bar, a marker or a number would report that response as a drug potency.

One contract, shared by all three consumers — `mic_per_channel_*.png`, the fit plot's vertical
markers and the CLI's `MIC (@…)` line — *and* by `growth-database`'s `v_ic50_across_dates`:

| `status` | model MIC | in the figures | in a summary |
|---|---|---|---|
| `fit ok` | reported | solid bar, dotted marker | averaged |
| `unconstrained: …` | reported as **provisional** | hollow bar, faint marker, named in the legend | counted, not averaged |
| `refused:` / `skipped:` / `fit failed:` | **NaN** | no bar, no marker | counted, not averaged |

On the command line, `growth-model` lists each channel under `Greulich fit ok`, `Greulich fit
provisional (unconstrained)` or `Greulich fit skipped/failed`, and the `MIC (@…)` line tags a
provisional model MIC `(provisional)` and prints a refused one as `nan`.

The data-driven MIC is independent of the model fit and is unaffected: it keeps its own
non-monotone suppression and nothing else. `stats["mic"][channel]` carries `status` and
`mic_model_usability` so a caller can tell "not a measurement" from "not attempted".

### Where each figure lands

Everything this stage draws lives in
`<scope>/growth_model/<split>/`:

| figures | what |
|---|---|
| `greulich_model_fit_*`, `greulich_model_results_*.csv` (including the `*_biomass_weighted_*` second fit), `mic_per_channel_*`, `greulich_growth_rates*` | the model: the fitted curve, its parameters, the doses it was fitted at (dose splits only) |
| `normalized_growth_rates_<trajectory>[_<scope>][_<split>].png` (growth normalised to the dose-0 mean, per dose), and with more than one replicate `multi_growth_rates_<trajectory>[_<scope>][_<split>].png` (each replicate's growth per dose with the average over them), `multi_growth_rates_bw_<trajectory>[_<scope>][_<split>].png` (box and whisker over the replicate means) and `multi_normalized_growth_rates_<trajectory>[_<scope>][_<split>].png` (the replicate overlay of the normalised growth) | the growth-rate summaries — the normalised figure is literally the fit's input (every split) |

One `_job.json` per directory names both. A split the dose does not reach (`baseline`, `starved`)
gets a directory holding the summary figures alone. An older FriendChip version wrote the summaries
to the shared `<scope>/plots/<split>/` with their own `_growth_model_job.json`; the next run removes
those copies, and `plots/` is [[Analysis Growth Analysis]]'s alone.

**The summary figures are drawn for EVERY split, not only the fitted ones.** Normalising a split
where the drug is absent to the chambers that will later carry dose 0 is a **control** view — it is
how you see the chambers were equivalent before the drug — so the fit's split gate (below) has no
business suppressing it. A split with no drug-free group says so in the log instead of writing
nothing.

#### The stage's records, its exit code and its edge cases

Besides the per-directory `_job.json`, the stage keeps two records in `<scope>/growth_model/`:

- `_growth_model_run.json`: the scope, the metrics, the split directories this run drew into and a
  fingerprint of the `growth_data.csv` it read. Written whenever the run drew anything.
- `_growth_model_skipped.json`: the reason and the same fingerprint. Written when every metric's
  fit refused the data itself (a table with no drug-free level, say), a skip at exit 0.

When `positions.selected` (which `--positions` sets for one run) leaves a position of the scope's
table out, the stage fits only the selected positions' rows, and all three records also carry
`positions_selected`, the positions fitted ([[Command growth-model]] has the messages).

Both are removed at the start of each run and written again only as above; the no-dose skip
(*No dose bound → skipped* below) removes them and writes neither. They are bookkeeping for
`friendchip verify growth_model`: a split directory the run record names whose `_job.json` is gone,
or a record whose fingerprint belongs to a different `growth_data.csv` or to another position
selection than the config's, reads as stale. All three records (each `_job.json`, the run record
and the skip record) also name the factors `group_by` and `dose` resolved to when the fit was
drawn (`factor_bindings`) and the replicate gate it ran with (`replicate_gate`: the
`growth_analysis.min_cells_per_frame` threshold, the `growth_analysis.excluded_positions`
declaration when there is one, and the coupled gate when it is armed). So a fit, or a skip, drawn
per level of one grouping factor reads as stale once the config binds another (or none), and one
drawn before a position was declared excluded (or its exclusion withdrawn, or the threshold
changed) reads as stale too: the exclusion takes the position out of the fit and its baseline
without changing `growth_data.csv`. Rewording an exclusion's reason reads as stale as well: the
figures' foot caption may show it (its left-out line names each declared position, with its
reason when the line has room; every reason stays in the stage's `details`), so a fit drawn under
the old wording can show the old text. A record written before FriendChip recorded these carries no
such key and reads as current. Each run
also removes the earlier `_job.json` of every directory it does not draw into, except a split it
was narrowed away from (below, *No dose bound*): that split's fit stays, and its record with it, so
verify still checks those files. Only the
stage writes them; `friendchip growth-model` never does, so a path-driven fit has neither.

- **The whole chamber decides the exit code.** The stage fits each interface scope after the
  whole chamber, but an interface scope that cannot be fitted does not fail the stage (it still
  exits 0): the message adds "Interface scopes: k/n fitted
  or skipped with a reason. Not fitted: `<scope>`: `<reason>`", and
  `details.scopes[<scope>].return_code` is non-zero for it. Read the message, not only the exit
  code.
- **A sample sheet that leaves a position without a dose level stops the stage** with exit
  code 1 and `No <factor> for position(s): …` naming each uncovered position (also in
  `details.missing_level_positions`), an error rather than a fit over the covered positions
  alone. Add the positions to the sheet and re-run.
- **Every row sparse or declared excluded**: that metric's fit is skipped with the reason, and its
  earlier outputs are removed (see *No dose bound → skipped*).
- **A plate that mixes orientations** (the prototroph on one channel at some positions and on the
  other channel at others) splits that channel by the cell type the sample sheet declares at each
  position, as every per-level statistic does: its rows, and `greulich_model_results*.csv`'s
  `channel` column, read `<channel>-<CellType>` (`GFP-Prototroph`, `GFP-Auxotroph`), so the table
  can hold more rows than the experiment has channels. The figures name each such group by its
  cell type and channel (`Auxotroph (GFP)`) and draw it in its cell type's marker and line style.
  Every other experiment keeps its channel names.

#### One table by path: no scope directory, the scope in the name

`growth-model --growth-data` on one experiment's scope table
(`<exp>/Growth_rates_analysis/<scope>/growth_data.csv`) writes to the analysis root,
`<exp>/Growth_rates_analysis/growth_model/[<split>/]` (or `<output-dir>/growth_model/`), with **no**
scope directory. An experiment's table carries no `scope` column (only the aggregate does), so the
command takes the scope from the table's directory and puts it in every file name, after the
metric, as the stage does: fitting `whole_chamber` and then `interface_10um` this way leaves both
sets side by side, and an interface figure names its scope. In a split the dose does not reach, a
fit removes only its own scope's earlier fits there, never another scope's. The per-scope tree,
`<scope>/growth_model/`, comes only from the stage (`friendchip growth_model --config …`, which
`reanalyse` runs) or from a study aggregate: the command never writes there, and an `--output-dir`
named like a scope (`whole_chamber`, `interface_10um`, …) is refused, wherever it is. Called from
Python, `run_from_paths` refuses the same: an `out_dir` inside a directory named like a scope
raises `OutputDirNamedLikeScope`, nothing written. Files an older version wrote here without the scope token
are not removed; they belong to whichever scope was fitted last, and can be deleted.

**A table with no scope is refused where its fit would be written into an experiment's analysis
directory, or anywhere inside it.** A table that has no
`scope` column and does not sit in a scope directory (a `growth_data.csv` an older version left at
the root of `Growth_rates_analysis/`, a hand-assembled CSV saved there) would be fitted under
names carrying no scope into the same `growth_model/`, and in a split the dose does not reach its
fit would remove every fit file there, the scope tables' included. The command refuses it with
exit code 1, before the no-dose skip, writing and removing nothing, and names the whole chamber's
table to give instead. The same holds when `--output-dir` points such a table at an experiment's
analysis directory or at any directory inside it (a scope directory, or a folder of your own
there): the analysis directory's whole subtree is the experiment's. A directory counts as an
analysis directory when it is named `Growth_rates_analysis`, holds `growth_scopes.json`, or has a
scope directory holding a growth table; the refusal names it. Only where the fit goes counts: to
fit a scope-less table that sits in an analysis directory, give `--output-dir` a directory outside
it, and the experiment's tree is not touched. A study directory is not one, so a table there is
fitted as before. `run_from_paths` refuses the same cases as the command
(`UnscopedTableInAnalysisRoot`).

**A table with a `scope` column is never fitted into an experiment's scope tree.** Such a table (an
aggregate) is fitted per scope into `<dir>/<scope>/growth_model/`, and the fits of a scope it does
not carry are removed there. With `--output-dir` an experiment's analysis directory or a directory
inside it, or with the table sitting in one, `<dir>/<scope>/growth_model/` is the stage's own tree
or lies in the experiment's, so the command refuses it with exit code 1, writing and removing
nothing, as it refuses an `--output-dir` named like a scope; `run_from_paths` raises
`ScopedTableInAnalysisRoot` alike. Fit an aggregate into its study directory or another directory
outside the experiment's analysis directory.

**From Python, `run_growth_model(df, …)` takes one split's rows at a time** and raises `ValueError`
on a frame whose `split_label` names more than one, as `run_significance_multi` does: splits are
sequential media switches, so one dose curve over two of them compares media. `run_from_paths` fits
each split apart.

#### A study, per scope

On a study, `growth-model --base-dir` reads `unified_growth_data.csv`, whose rows carry their
analysis `scope`, and fits each scope on its own into `<study>/<scope>/growth_model/`, the scope
token in every name — the same shape as one experiment's tree. An aggregate without the column
(written by an older FriendChip version) is one fit, written to `<study>/growth_model/` with no
scope directory and no scope token; look for it there,
not under `<study>/whole_chamber/`. The interface scopes get the
full family, fit included, under a directory and a filename token that say which population each
IC50 describes. An interface scope whose rows carry no value of the metric (the
aggregate leaves a column blank where a member's table lacks it, as the interface tables lack the
cell-number rate) is skipped with the reason, and an earlier fit of that metric there is removed.
On one experiment, the stage's whole-chamber fit alone decides its exit code (see *The stage's
records, its exit code and its edge cases* above).

### Which splits get fitted

Only the splits `analysis.factors.dose_splits` names. Splits are sequential media switches and
the drug exists only in the drug split (`starvedDrug` in the examples); outside it a position's
dose label is a position-block identifier, not a dose — see [[Experiment Factors]]. Fitting
there fits the noise floor: fitting every split of a set of experiments gave 103 successful fits,
and all 37 in the drug-free splits had an unusable IC50 while every usable one was in the drug
split. A skipped split's **previous fits are deleted**, so the tree cannot keep showing a
dose-response the runner has decided not to make. This gates the **fit only** — the
skipped split still gets its summary figures in `growth_model/<split>/`.

An **empty or absent** `dose_splits` fits every split — that is the single-window
design, not a licence to guess from split names.

#### On a study, the declaration comes from the members

A study root holds a registry and outputs — no experiment config — so `--base-dir <study>` has no
`dose_splits` of its own; fitting every split would undo the per-experiment skip exactly where the
pooling happens. The declaration is taken from each contributing member, through the `source_file`
provenance `aggregate` writes on every row.

The reconciliation policy, per split:

- **no contributing member declares** → fit (unchanged);
- **every declaring member includes it** → fit;
- **every declaring member excludes it** → skip; the dose is not there;
- **they disagree** → skip, and say so. A split where the drug is present for one experiment and
  absent for another cannot be pooled into one dose-response, and there is no defensible average
  across that.

A `config` passed in still wins, so the per-experiment run reads its own declaration. `stats`
carries `splits_skipped_reasons` — one stated reason per skipped split.

### `unconstrained` — a fit that does not pin down an IC50

A third `status` value, beside `fit ok` and the refusals. It means the IC50's **standard error
is at least as large as the IC50**, so the 1σ interval includes zero and the fit cannot tell the
potency from none at all. A standard error that could not be estimated at all (the optimiser's
covariance is infinite: the data do not determine the IC50) is the same verdict, worded
`unconstrained: IC50 standard error not estimable (inf)`, never `fit ok`.

**A parameter on its fit bound is the same verdict, tested first.** The fit keeps
ρ in `GREULICH_RHO_BOUNDS` and IC50\* between `GREULICH_IC50_FLOOR` and `GREULICH_IC50_CEILING_MULT` ×
the top dose; where the data push a parameter past that
box, the optimiser stops on the bound and reports a covariance taken there, which is not an
uncertainty. Planted at ρ = 4 or 6, fits come back as ρ = 3.0 exactly with IC50\* 30-90% high,
which would otherwise read `fit ok`. The status names the bound, e.g. `unconstrained: rho = lambda0*/lambda0
on its upper fit bound (3)`, and, when the standard-error test also applies, names both, joined
by `; `. "On" means within `GREULICH_BOUND_TOL` of the box's span: fits pinned by the optimiser land within
3 × 10⁻⁷ of the bound, unpinned ones at least 0.05 away. Every number and interval stays in the
row; only the status moves. The half-inhibition dose often stays determined (21.9 against a
planted 21.25 at ρ = 4), which is why this is provisional, not refused. The figure's box reads
`IC50* not constrained: on a fit bound`; the row's `status` names which parameter.

It is **not** a refusal. The monotonicity guard fires when the model is structurally wrong for
the shape; here the model may be right and the data merely thin, so the estimate and its error
stay in the CSV — a caller pooling across dates can still use them. What it does not do is claim
the status every consumer filters on.

**Do not use R² to judge this.** Among the unconstrained fits on one set of experiments, R²'s
median is **0.9124**: the
curve describes the points perfectly well while constraining nothing. The figure marks these
with a dashed annotation box and a line naming the cause and the number behind it, e.g.
`IC50* not constrained: SE 38 ≥ estimate` — the box prints the 95% CI, which can look tight on
such a fit, so the SE that earned the status is shown beside it; the derived
MIC is unconstrained with it.

On that set of experiments, 38 fits read `fit ok` (median SE/IC50 0.066) and 37 `unconstrained`
(median 20.0).

### No dose bound → skipped

The fit needs a **numeric, varying** `dose` factor (`analysis.factors.dose`). With a categorical grouping axis — five medium names, four strain pairings — or a dose column that is constant (`Cm = 0` everywhere), the stage **skips with `rc=0`** and says so, rather than fitting an IC50 that would be meaningless. See [[Experiment Factors]].

A skip removes what an earlier run fitted there, so the folder cannot go on showing a fit the
stage has just decided not to make. On the no-dose skip, every file of the configured metrics in
`<scope>/growth_model/` and its split folders goes (the `greulich_*`, `mic_per_channel_*`,
`normalized_growth_rates_*` and `multi_*` families), with the `_job.json` and run records. The same
happens to one metric's files when the table itself refuses the fit: every acquisition judged
untrustworthy, every row a sparse channel or declared excluded, or no zero dose. A split the table no
longer holds is cleared in the same way, unless the experiment still configures it
(`splits.split_ranges`): a run narrowed by `growth_analysis.selected_splits` leaves the other splits
out of the table without retiring them. The other metric's files and anything else in the folder
stay.

The `friendchip growth-model` **command** agrees with the stage on that: on a table inside an
experiment (a `friendchip_config.json` up to `EXPERIMENT_CONFIG_LEVELS_UP` directories above it) it applies the same test to that
experiment's factors first, and stops at rc=0 with the same reason, unless `--cm-csv` names the
dose table explicitly. Two results are not
failures and do not exit 1 with `No growth-model outputs produced`: an inapplicable axis, and a run
whose splits are all outside `analysis.factors.dose_splits` — that one writes every split's
growth-rate summary figures into `growth_model/<split>/` and no fit file. Both output families are
counted and reported with their destination; a genuine data error (a missing metric column in
every metric) is an exit 1.

#### …and it is the `dose` binding that is fitted

The stage gates on `analysis.factors.dose` and takes the per-position **values** from that same
`dose` binding — not from `analysis.factors.group_by`, which is what `build_group_map()` /
`group_axis` mean by definition. On the common design where one factor is bound to both roles the
two agree; where they differ, reading `group_by` would go wrong:

- `group_by = Medium`, `dose = Antibiotic_uM` — a supported design — would pass the dose gate and
  then put medium *names* in the dose column, to be skipped as "not a dose";
- a numeric `group_by` with a zero would be **fitted in the declared dose's place**, quietly
  producing a plausible-looking curve for the wrong factor, with every message still naming
  `analysis.factors.dose`.

With **no** dose role bound the stage does not fall back to `group_by`: it skips at rc=0 (*No
dose bound → skipped* above), and so does `growth-model --growth-data` on a table inside an
experiment. `group_by` is the fallback only for a table the command finds no experiment config
above, read with the sample sheet in the directory above the table's analysis directory — the single-axis design, where the two roles are one
factor — and the substitution is logged rather than assumed.

**A `cm_concentrations.csv` comes before the sheet.** The table carries no dose column, so the
stage first merges a `cm_concentrations.csv` from `Growth_rates_analysis/`, if one is there, and
reads the sheet's `dose` binding only when no dose column exists after that. `growth_analysis`
writes that file only for a legacy-schema sample sheet and removes a copy it generated itself; a
hand-authored one is left in place, and then supplies the doses instead of the `dose` binding.
Nothing says so: only the `Resolved the dose axis from the factor table` log line, written when the
sheet is read, is missing. Delete a hand-authored copy you no longer mean to use. (The
`growth-model` command reads the same file, unless `--cm-csv` names another; see
[[Command growth-model]].)

All of this is the single-experiment path. **A study fits the members' `dose` binding too**:
`friendchip aggregate` stamps each member's `analysis.factors.dose` into `dose` / `dose_factor`,
beside the grouping factor's `level` / `axis_factor`, and `growth-model --base-dir` (or
`--growth-data` on the aggregate) fits `dose`, never `level`. Where `level` is another factor
with more than one level in the study (a medium beside an antibiotic), the fit is made once per
(cell type, level) and never across the levels: a dose-response through two media describes
neither, and its IC50 and MIC would not be a medium's (see [[Command growth-model]]). Members that bind different dose
factors are refused (exit 1, each member's factor named); a member that binds no dose skips the
study fit at exit 0 with the same *no numeric dose axis is bound* reason, naming the member; a
member with no dose level for a position is refused, naming the positions. An aggregate written
before 2026-11-22 lacks the two columns and is read as before — its grouping factor fitted as the
dose, right only where each member binds one factor to both roles — and the run says so (the
result's `dose_axis_note`). The `unified_explore.py` notebook's Greulich panel reads the same
`dose` / `dose_factor` columns, and where this fit is refused or skipped it shows no fit and
gives the same reason; on an aggregate without the columns it fits the grouping factor and says
so ([[Command explore]]).

### A sparse chamber is not a replicate

Before anything is normalised or fitted, a position × channel holding fewer than
`growth_analysis.min_cells_per_frame` cells per frame (median; default 20, `0` = off) is left out
and named once per scope in the log and the stage message — the same gate, and the same
threshold, as `growth_significance` (see *Analysis-Growth-Analysis* → *A chamber too sparse to be a
replicate*). It matters most here, because the dose-0 mean is the **baseline every normalised
point is divided by**. For example, on one experiment's drug split a single 2-cell mCherry
chamber at dose 0 lifted the auxotroph's baseline 2.5× (0.053 → 0.135 h⁻¹), so every dosed point
read ≈ 0.43 and the fit drew a clean-looking inhibition curve (R² 0.95–0.9999, IC50 0.5–10 µM).
Gated, the auxotroph is flat at 1.09–1.13, like the prototroph, and the fit is refused as no
dose-response. Output from an older FriendChip version, without the gate, carries the ungated fit;
regenerate it to pick the gate up.

In a declared dose split a prototroph + auxotroph position with either strain below the threshold leaves the fit and the level-0 baseline **for both strains**; what left only for its partner is named in `details.coupled_excluded` (and the `growth-model` command prints it), and a pair with no dose split declared is said once per split under `details.sparse_gate_notes`, as is a table without `cells_per_frame_median` (from an older FriendChip version), which the gate cannot judge at all (the `growth-model` command prints each such note once per split and scope, whatever the number of metrics); see [[Analysis Growth Analysis]] → *A pair leaves together*. The fit does not move for the 40-cell sensitivity (`SENSITIVITY_MIN_CELLS`): every `greulich_model_results*.csv` row (the biomass-weighted second fit's too, on its own rate) gains two columns, `baseline_level0` (the dose-0 mean the fit's normaliser divided by: the per-acquisition baselines, averaged over acquisitions on a study; blank where there is none or it is not strictly positive) and `baseline_level0_min_cells_40` (the same through the 40-cell gate, blank when the stage's threshold is off or already 40 or more). Nothing is refitted; the normalised figures and the fit figure carry one line when the two differ. A table from an older FriendChip version, without these columns, still reads, and ingests into the warehouse beside one that has them. `growth_model` keeps no gate record, so `friendchip status` is what names a result an older version wrote without the coupled gate.

A position the user **declared excluded** (`growth_analysis.excluded_positions`, with its reason; on a study, each row's own `declared_excluded`) is left out the same way, before the level-0 baseline is taken — both strains — and named with its reason in `details.declared_excluded`; every fit and summary figure carries a foot caption naming it ([[Analysis Growth Analysis]] → *A position you exclude*).

A study fitted with `friendchip growth-model --base-dir` (or `--growth-data` on its aggregate) has
no single experiment's config, so it gates at `MIN_CELLS_PER_FRAME`. `--growth-data` on a table
inside an
experiment (a `friendchip_config.json` up to `EXPERIMENT_CONFIG_LEVELS_UP` directories above it) uses that experiment's config
instead: its `min_cells_per_frame`, `excluded_positions` and `dose_splits`, as the stage does. A rerun also removes this run's
`greulich_model_fit`, `mic_per_channel` and `greulich_model_results` files before fitting, so a
fit the gate now refuses does not leave the earlier figure behind.

### A drug-free baseline must be strictly positive

Every normalised value, and therefore every fit, MIC and figure, is a ratio to that acquisition's
dose-0 mean. A zero baseline is dropped, and so is a **negative** one: the signed metric
`growth_rate_all_windows` can legitimately be negative — a shrinking population — and dividing by
it reverses the order: a baseline of −1.0 with a dosed rate of −0.5 normalises to 1.0 and 0.5, so a
signed rate that **rose** would be reported as halved relative growth. That acquisition × channel
is excluded and **named in the log**. A soft-but-positive baseline keeps
its existing warning-only policy — a different question, see *Reading the figure's error bars*.

### A growth table older than a re-track is refused

`growth_analysis` records, in `growth_scopes.json`, each lineage table its growth tables were
pooled from. When one has been rebuilt since (tracking and lineage re-run, `growth_analysis` not),
the stage fits nothing and exits 1 with "growth_data.csv is older than k lineage table(s) it was
pooled from, rebuilt since (…): re-run growth_analysis"; `verify` says the same. A record from
before the key existed, a study's aggregate and a table fitted by path (`--growth-data`) are read
as before.

### Constants

The fit's fixed numbers are module constants, checked against the code; the text above
names them:

| Constant | Value |
|---|---|
| `friendchip.runners.growth_model.GREULICH_MIN_DOSES` | 4 (doses, the drug-free one included) |
| `friendchip.runners.growth_model.GREULICH_RHO_BOUNDS` | (0.2, 3.0) |
| `friendchip.runners.growth_model.GREULICH_IC50_FLOOR` | 0.01 (dose units) |
| `friendchip.runners.growth_model.GREULICH_IC50_CEILING_MULT` | 5 (× the top dose) |
| `friendchip.runners.growth_model.GREULICH_BOUND_TOL` | 0.0001 (share of the box's span) |
| `friendchip.runners.growth_model.HALF_INHIBITION_LEVEL` | 0.5 (of the drug-free rate) |
| `friendchip.runners.growth_model.DEFAULT_MIC_THRESHOLD` | 0.01 (of the drug-free rate) |
| `friendchip.runners.growth_model.PARAMETER_BOXES_IN_PANEL_MAX` | 2 (fitted groups) |
| `friendchip.runners.growth_model._MIC_SEARCH_MULT` | 10 (× the top dose) |
| `friendchip.runners._helpers.stats._MONO_REBOUND_FRAC` | 0.15 (of the lowest dose's mean, the drug-free baseline) |
| `friendchip.runners.growth_model.LACK_OF_FIT_ALPHA` | 0.05 |
| `friendchip.runners.growth_model.BASELINE_REL_ERR_WARN` | 0.30 (relative SEM) |
| `friendchip.runners._helpers.factors.MIN_CELLS_PER_FRAME` | 20 (cells per frame) |
| `friendchip.runners._helpers.factors.SENSITIVITY_MIN_CELLS` | 40 (cells per frame) |
| `friendchip.cli.main.EXPERIMENT_CONFIG_LEVELS_UP` | 3 (directories) |
