# Analysis: Growth Model (Greulich dose–response)

> Task-first guide: [[Guide Compare Doses and Replicates]].

**Command:** `growth-model` (also the last step of `reanalyse`) · **Env:** `bioio` ·
**Output:** `<scope>/growth_model/[<split>/]`

Fits a mechanistic **dose–response model** to growth rate against drug concentration. The fit gives
the **half-inhibition dose** (the potency usually called IC50) and the **MIC** (the dose that stops
growth), both with confidence intervals. The model's own two parameters, Greulich's scale IC50\* and
ρ, are reported beside them. Flags and the study fit: [[Command growth-model]].

Each analysis scope is fitted on its own (`whole_chamber`, each `interface_<R>um` and
`interface_both_<R>um`), and scopes are never pooled. Both growth-rate metrics share one directory
and are told apart by the metric in the file name.

## What you do with it

You have growth rates at several doses of the drug, from one experiment or a study. You want each
strain's potency: the dose that halves its growth rate and the dose that stops it.

- On one experiment, [[Command reanalyse]] runs the `growth_model` stage last. The stage fits each
  scope's `growth_data.csv` into `Growth_rates_analysis/<scope>/growth_model/`, one folder per split.
- On a study, build the aggregate with [[Command aggregate]], then fit it with
  [[Command growth-model]] `--base-dir`.
- The fit needs a numeric dose with a zero (`analysis.factors.dose`). With none bound, the stage
  skips and says why ([[Experiment Factors]]).
- Declare the splits the drug was applied in (`analysis.factors.dose_splits`). Only those splits are
  fitted (*Which splits get fitted*, under Reference).
- Open `greulich_model_results_<trajectory>[_<scope>][_<split>].csv` in the drug split. Read
  `status` first, then `half_inhibition_dose` with its 95% CI and
  `half_inhibition_dose_extrapolated`.

## Reading the figures

Each name continues `[_<scope>][_<split>].png`, and `<trajectory>` is `positive_only` or
`all_windows`. The summary figures are drawn for every split, the fit only for a dose split.

| Figure | What it shows | How to read it |
|---|---|---|
| `greulich_model_fit_<trajectory>` | The normalised growth per dose with the fitted curve, its parameter box and MIC markers. A refused channel sits in a lower panel. The right-hand panel is the biomass-weighted second fit | The points should follow the curve. The box gives each estimate with its 95% CI and marks an extrapolated one. A channel with no curve was refused, and the legend says why |
| `normalized_growth_rates_<trajectory>` | The points the fit is fitted to, without the curve: each replicate divided by its own drug-free mean | Dose 0 sits at 1.0. The bars are across positions with one acquisition, and across acquisitions with two or more. The foot caption says which |
| `mic_per_channel_<trajectory>` | The model MIC and the data-driven MIC per channel | A hollow bar is a provisional (`unconstrained`) model MIC. The figure is not drawn when no channel has a MIC, as can happen when every dose is below the MIC |
| `greulich_growth_rates_<trajectory>`, `greulich_growth_rates_bw_<trajectory>` | Mean ± SD per dose, and the box plot of the rates behind the fit. Drawn only with more than one replicate | The rates before normalising: the drug-free level and the spread behind each point |
| `multi_growth_rates_<trajectory>`, `multi_growth_rates_bw_<trajectory>`, `multi_normalized_growth_rates_<trajectory>` | Each replicate's own curve, thin, under the bold mean; the box plot is over the replicate means. Drawn only with more than one replicate | Whether one acquisition carries the mean |

## How to interpret

1. **The potency is `half_inhibition_dose`, not the `IC50` column.** A lower half-inhibition dose
   means a more sensitive strain. Compare cell types on it, with its 95% CI. The `IC50` column is
   the model's scale IC50\*. Two strains with different ρ (`lambda0_star`) can rank in opposite
   orders on the two columns. Do not read resistance off the trophic role: a prototroph or an
   auxotroph can be either sensitive or resistant.
2. **Check `half_inhibition_dose_extrapolated`.** `true` puts the potency beyond the highest dose
   tested: an extrapolation, not a measured dose. `IC50_extrapolated` tests the scale, not the
   potency, and can read `false` while the half-inhibition dose lies past the top dose.
3. **When every dose is below the MIC, there is usually no MIC to report.**
   - The **model** MIC is then an extrapolation (`mic_model_extrapolated` is `true`) or absent. Read
     an extrapolated one as "above the highest dose tested". Use a model MIC only when `mic_model`
     has a value and its flag is `false`: with no value, the flag also reads `false`.
   - The **data-driven** MIC (`mic_data`) is the lowest tested dose that stopped growth, averaged
     over the dates on which growth stopped. Report it with its CI, and compare `n_dates_mic` with
     `n_dates`: a difference means the average leaves out dates that were never inhibited.
4. **The metric changes the answer.** On the positive-only rate a sensitive strain may never fall to
   half its drug-free rate, and `half_inhibition_dose` is then blank. The signed rate falls further
   and gives a half-inhibition dose. Both metrics are fitted by default
   ([[Analysis Growth Rate Metric]]).
5. **A flat response gives a wide interval.** Do not quote a half-inhibition dose from a barely
   declining curve without its CI. R² does not say whether the data pin the potency down; `status`
   does (`unconstrained`).
6. **A refused fit is a verdict on the data, not a failed run.** The model draws a steady fall in
   growth as the dose rises, and that channel's points do not follow one. The channel has no curve,
   no potency and no model MIC.
   - In a co-culture a strain's growth can depend on its partner as well as on the drug, and an
     interaction between strains can make a dose response non-monotone. A refusal is not evidence of
     any particular interaction.
   - A noisy but steadily falling channel can also be refused. Look at the per-dose means and their
     SEMs.
   - Report the refusal with the reason in `status`, and measure the dose dependence with
     [[Analysis Interaction Model]] and [[Analysis Radius Correlation]].
   - `refused: lack of fit (chi2/df, F test p)` in the legend means the curve misses the points by
     more than their SEMs allow.
7. **A split without the drug is a negative control.** With `dose_splits` empty, every split is
   fitted. A fit in a drug-free split describes no potency.
8. **"Level-0 baseline differs at …" under a figure** means the drug-free baseline changes when only
   chambers with at least `SENSITIVITY_MIN_CELLS` cells per frame are kept. The fit itself does not
   change. `baseline_level0_min_cells_40` gives the baseline at that threshold.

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
dose does growth essentially stop?* The stage fits one curve per channel (per cell type on a study)
and reads both doses off that curve. It answers only where growth falls steadily with the dose. For
any other response it reports no potency and says why.

### Where the method comes from

The model is from **Greulich, Scott, Evans & Allen (2015)**, *Mol. Syst. Biol.* They derived it for
**ribosome-targeting antibiotics** (translation inhibitors that bind reversibly or irreversibly). It
couples drug transport into the cell and ribosome binding with the bacterial growth laws of
**Scott et al. (2010)**, *Science*. The result is a cubic in the relative growth rate with two
parameter combinations:

- a rate λ₀\*, which measures how reversible transport and binding are;
- a concentration scale IC50\*.

A small λ₀\*/λ₀ gives a threshold-like, bistable drop, and a large one a smooth, gradual decline. For
those drugs the two parameters have a mechanistic meaning. FriendChip fits the cubic to whatever
numeric dose the experiment binds (`analysis.factors.dose`). For a drug with another target, or a
factor that is not a drug, the cubic is an empirical monotone curve and its parameters are fit
constants.

Two steps are inherited from the Image Analysis Applet, on which FriendChip builds: normalising to
the drug-free mean, and starting the fit where the data cross half of that mean.

### Why it is used here

A microfluidic dose series has a handful of doses and one mean rate per chamber. The Greulich cubic
suits such data:

- it has two free parameters, is monotone by construction and passes through 1 at dose 0;
- it gives the half-inhibition dose and the MIC from the same two numbers, and one fit therefore
  gives both their intervals. Reading the half dose off the points by linear interpolation gives no
  interval, and no MIC beyond the last point.

Dividing each acquisition by its **own** drug-free mean makes chips with different baseline growth
comparable, and lets a study pool acquisitions. The drug-free rate λ₀ is therefore divided out, not
fitted, and is reported beside the fit as `baseline_level0`.

In a co-culture a dose response can be non-monotone. The stage therefore tests the shape of the
response (the monotonicity guard and the lack-of-fit test) before it reports a potency.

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

- The *Model* line is the cubic as FriendChip solves it, in z = λ/λ₀. The paper states the model as
  its equation 7, in its own notation.
- The dose-0 point is 1 by construction with a residual of exactly zero, and never counts as a
  degree of freedom. In a weighted fit it takes the smallest dosed SEM, which has no effect.
- **Where the code departs from the paper:**
  - λ₀ is divided out, not fitted, and ρ is therefore estimated as a ratio. The paper separates λ₀\*
    as a rate by sharing it across media.
  - The fit is a bounded, SEM-weighted least-squares fit (SciPy's `curve_fit`) inside the box above,
    not the paper's Powell minimisation.
  - The curve is fitted to per-dose means of chamber rates, not to batch-culture growth curves.
- In the CI cut, g is the gradient of the quantity and V_model the fit's own covariance. V is a
  sandwich covariance: it adds the error a replicate's doses share through its baseline, and any day
  effect. *The confidence intervals* below gives the rules in words.
- The fit's fixed numbers are listed under *Constants*, in Reference.

### What it cannot tell you

- **It does not identify a mechanism.** Outside the drug class it was derived for, IC50\* and ρ are
  curve constants.
- **A refusal is not a measurement of an interaction** (*How to interpret* #6).
- **A MIC beyond the tested doses is an extrapolation** (*How to interpret* #3).
- **One experiment's intervals are within-day precision**, not reproducibility: the positions of one
  chip are technical replicates.
- **It says nothing about a split that was not fitted.** Only dose splits are fitted, and splits are
  never pooled.

## Reference

### File naming

Outputs are named `<descriptor>_<metric-token>[_<scope>]_<split>.ext`, for example
`greulich_model_results_positive_only_whole_chamber_starveddrug.csv`. The split is absent for an
unsplit run. The scope is absent for a table with no scope: a hand-given table, or an aggregate
without a `scope` column.

### What it reports

`greulich_model_results*.csv` has one row per channel, and every row has the same columns in the same
order. Two cases change the rows:

- a study fitted per cell type names its first column `cell_type` instead of `channel`;
- where `group_by` binds another factor than the dose (a medium beside an antibiotic) and the data
  hold more than one of its levels, there is one row per (channel or cell type, level)
  ([[Command growth-model]]).

**What the row fits**

| Column | Meaning |
|---|---|
| **channel** / **cell_type** | A channel of one experiment, or a cell type of a study (`Prototroph`, `Auxotroph 1` …). On a plate that mixes orientations (the prototroph on one channel at some positions and on the other at others) the channel reads `<channel>-<CellType>` (`GFP-Prototroph`, `GFP-Auxotroph`), and the figures name the group `Auxotroph (GFP)`. |
| **axis_factor**, **level** | Only on a fit per level of a grouping factor: the factor's name (`Medium`) and the row's level (`M9`). Each level has its own curve, normalised to its own dose-0 mean. No row pools the levels. |
| **n_points** / **n_dates** | The distinct doses the channel has, and the largest number of replicates (acquisitions) behind any dose's mean (`1` for one experiment). |
| **baseline_level0** | The dose-0 mean the rates were divided by, averaged over acquisitions on a study. Blank where there is none or it is not strictly positive. |
| **baseline_level0_min_cells_40** | The same mean at the `SENSITIVITY_MIN_CELLS` threshold. Blank when the stage's own threshold is off or already 40 or more. |
| **status** | `fit ok`, or why not: *Every `status`* below. |
| **monotonic** | `false` when growth rises again at a higher dose by more than the monotonicity guard allows. The channel is then not fitted, and its potency and MIC columns are blank. |

**The potency and the model's parameters**

| Column | Meaning |
|---|---|
| **half_inhibition_dose** | The dose at which the fitted curve falls to **half** the drug-free rate: the potency most readers mean by "IC50". It equals IC50\*·(1 + ρ²)/(2ρ) for every ρ, the bistable band included. NaN when the curve does not reach ½ within `_MIC_SEARCH_MULT` × the top dose. The figure's dashed half-baseline line marks this crossing. |
| **half_inhibition_dose_extrapolated** | `true` if the half-inhibition dose lies beyond the highest measured dose. Blank when there is no half-inhibition dose. |
| **IC50** | Greulich's concentration **scale** IC50\*, the fitted parameter. It is **not** the dose that halves growth: the two agree only at ρ = 1, and the half dose is otherwise larger. Greulich et al. (2015) report the half dose as IC50 = IC50\*·(λ₀/λ₀\* + λ₀\*/λ₀)/2. |
| **IC50_extrapolated** | `true` if the **scale** IC50\* lies beyond the highest measured dose. Blank on a channel that was never fitted. A half dose past the top dose can carry `false` here: ρ = 0.5 and IC50\* = 0.9 × the top dose put the half dose at 1.125 × the top dose. |
| **lambda0_star** | **ρ = λ₀\*/λ₀**, the second parameter. **Dimensionless, not a rate**: after normalising to the drug-free mean, only the ratio can be estimated. |
| **IC50_se** / **lambda0_star_se** | The standard errors of the two fitted parameters. The `unconstrained` rule reads `IC50_se`. For an interval, use the `_ci95_` columns. |

**The MIC**

| Column | Meaning |
|---|---|
| **mic_model** | The dose at which the fitted curve falls to the MIC threshold (`DEFAULT_MIC_THRESHOLD`, 99% inhibition; only the command's `--mic-threshold` changes it). NaN when the curve does not reach the threshold within `_MIC_SEARCH_MULT` × the top dose. A refused fit can still hold a number here: it is a diagnostic, never a MIC. |
| **mic_model_extrapolated** | `true` if the model MIC lies beyond the highest measured dose. **`false` also where there is no model MIC**, unlike `half_inhibition_dose_extrapolated`. |
| **mic_data**, `mic_data_ci95_low` / `_high` | The data-driven MIC: per date, the lowest tested dose whose normalised growth fell to the threshold; then the mean over those dates and its 95% CI. The three columns are blank on a non-monotone channel. |
| **n_dates_mic** | How many dates reached the threshold. The others are censored, not zero. Blank on a channel none of whose dates reached it. |

`mic_data`, its two CI ends and `n_dates_mic` are in the table only when at least one channel's date
reached the threshold. Otherwise the four columns are **absent**, not blank.

**The intervals and the fit's quality**

| Column | Meaning |
|---|---|
| **IC50_ci95_low** / **_high**, and the same for **lambda0_star**, **half_inhibition_dose** and **mic_model** | The 95% CI (*The confidence intervals*). An open end reads `0` below or `inf` above. |
| **IC50_ci_df** … **mic_model_ci_df** | The degrees of freedom behind each interval's cut. NaN where the interval is. |
| **ci_method** | `profile_sandwich_cut`: the cut carries the errors the doses of a replicate share. `profile_model_cut`: the design could not carry that adjustment, and the cut rests on the fit's own covariance. |
| **ci_df** | The smallest number of replicate units behind any SEM, minus 1. The lack-of-fit test uses it. |
| **ci_basis** | The spread behind the CIs. `replicates`: every dosed SEM is across dates. `positions`: across the positions of a single date, which is within-day precision and not comparable with a study's interval. `mixed`: at least one dose was imaged on a single acquisition (the log warns). `residuals`: an unweighted fit. A dose imaged on 2 of 3 acquisitions still reads `replicates`. |
| **lack_of_fit_F** / **_df** / **_p** | The lack-of-fit test (*Lack of fit*). NaN on an unweighted fit, which is not tested. |
| **R2** / **RMSE** | R² and the root-mean-square residual of the normalised growth, both unweighted and over every dose, dose 0 included. They describe how close the curve runs to the means. The check of a weighted fit is the lack-of-fit test. |

`ci_method`, `ci_df` and `ci_basis` are blank on a channel that was never fitted. A row with a fit but a
blank `ci_method` has no intervals: their computation failed (the log says
`no confidence intervals (…)`), or an unweighted fit passes through every dosed point exactly. Its estimates,
standard errors and `status` still hold.

### Every `status`

The first rule that applies gives the status:

| `status` | When | The fitted numbers in the row |
|---|---|---|
| `skipped: phase channel` | A Phase channel is never fitted, and has no data-driven MIC | Blank |
| `skipped: fewer than 4 concentrations` | Fewer than `GREULICH_MIN_DOSES` doses | Blank |
| `skipped: non-monotone dose-response (…)` | A mean rises above an earlier, lower one by more than `_MONO_REBOUND_FRAC` of the drug-free baseline | Blank, `mic_data` included |
| `fit failed: <the error>` | The optimiser failed | Blank |
| `refused: no dose-response (R² = … ≤ 0)` | The curve lies further from the means than their flat average | Kept as a diagnostic |
| `refused: lack of fit (chi2/df = …, F(a, b) p = …)` | The curve misses the points by more than their SEMs allow | Kept as a diagnostic |
| `unconstrained: …` | The data do not pin IC50\* down. **Provisional** | Kept |
| `fit ok` | None of the above | Kept |

A refused, skipped or failed channel has no curve and no parameter box, only its points. Its model
MIC is shown nowhere and averaged nowhere, even where a refused row still holds a number:

| `status` | Model MIC in the figures | In `v_ic50_across_dates` ([[Command growth-database]]) |
|---|---|---|
| `fit ok` | Solid bar, dotted marker | Averaged |
| `unconstrained: …` | Hollow bar, faint marker, named in the legend | Counted, not averaged |
| `refused:` / `skipped:` / `fit failed:` | No bar, no marker | Counted, not averaged |

The data-driven MIC reads the points, not the curve. A lack-of-fit or R² refusal leaves it in place.

### `unconstrained`: a fit that does not pin down an IC50

The status names its cause:

- **The standard error of IC50\* is at least as large as IC50\***, or could not be estimated
  (`unconstrained: IC50 standard error not estimable (inf)`).
- **A parameter sits on its fit bound**, for example
  `unconstrained: rho = lambda0*/lambda0 on its upper fit bound (3)`. The fit keeps ρ within `GREULICH_RHO_BOUNDS`, and IC50\* between
  `GREULICH_IC50_FLOOR` and `GREULICH_IC50_CEILING_MULT` × the top dose. "On" means within
  `GREULICH_BOUND_TOL` of the box's span.

When both apply, the status names both, joined by `; `. The model may still be right and the data only
too few, and the estimates therefore stay in the table. On a bound, the half-inhibition dose often
stays well determined while IC50\* is not.

The figure gives an unconstrained fit a dashed parameter box with one line for the cause, for example
`IC50* not constrained: SE 38 ≥ estimate` or `IC50* not constrained: on a fit bound`. The 95% CI can
look tight on such a fit: the status describes the curve at its estimate, the interval the values the
data reject. A high R² does not contradict the status either.

### The confidence intervals

Every 95% CI of `IC50`, `lambda0_star`, `half_inhibition_dose` and `mic_model` is a
**profile-likelihood interval with a sandwich-adjusted cut**:

- **The interval is the set of values the fit cannot reject.** For each candidate value, the best
  curve with that value is found and its weighted χ² compared with the fit's. The interval holds every
  value whose χ² rises by less than the cut. It always contains the estimate, can be asymmetric and
  **never runs below zero**.
- **The cut carries the errors the weights leave out.** Each replicate divides every dose by its own
  noisy drug-free mean, and a day effect moves its doses together. The cut F(1, df) is therefore
  scaled by how much wider the real covariance is (a sandwich covariance with Satterthwaite df). With
  two or more replicates, the wider of that and a cluster-robust cut over the replicates (df =
  replicates − 1) is used.
- **An end at the fit's box is open**: `0` below, `inf` above. Expect an open upper end for ρ with
  four doses. IC50\*'s upper end is open where the doses stop short of the curve's scale.
- **The MIC's interval** has an upper end of `inf` past `_MIC_SEARCH_MULT` × the top dose. When the
  lower end is past that ceiling too, the interval reads (that ceiling, `inf`): the MIC is above the
  search range.
- **With no SEM** (one position at a dose on one date), the fit runs unweighted and the residuals set
  the scale.
- **Two dates give df = 1** for the cluster-robust cut, and a very wide interval: two dates do not pin
  a potency down.

### Lack of fit

The statistic is the weighted χ² over the **dosed** points divided by its degrees of freedom,
n_dosed − 2. It is compared with **F(n_dosed − 2, `ci_df`)**, and p < `LACK_OF_FIT_ALPHA` refuses the
fit. The test catches shapes the monotonicity guard lets through, such as a small rebound above the
drug-free rate. At high noise a small rebound can pass both. Unweighted fits are not tested, because
their residuals are the only estimate of the spread.

### Reading the figure's error bars

A line of the foot caption (bottom-left) says which spread the bars show:

| Input | Bars are |
|---|---|
| One replicate | SEM **across positions**: how consistent the chambers were on that day, not how repeatable the experiment is |
| Two or more replicates (`--base-dir`) | SEM **across replicates** |

- **A replicate is one ACQUISITION: date plus microscope.** Two microscopes on one date are two
  replicates, also in `n_dates` and in deciding whether the `multi_*` figures are drawn. Positions are
  technical replicates, because they share the medium.
- The bold "(avg)" curve of an overlay is the mean of the replicate curves beside it, not of the
  positions. The `multi_growth_rates_bw_*` box plot is over the replicate means too.
- With one replicate, each bar also carries the baseline's own uncertainty, propagated as
  `|R|·hypot(err/x, err₀/x₀)`, and the dose-0 bar shows the baseline's relative spread. With more, every
  replicate is exactly 1.0 at dose 0, and that point has no spread.
- A dosed point with no usable SEM makes the whole fit unweighted, and the log says so.
- A channel whose baseline relative SEM exceeds `BASELINE_REL_ERR_WARN` logs a warning and is still
  normalised. Its ratios are then mostly noise from the baseline.
- A fit with ρ below about 0.385, 2/(3√3), logs a warning. The curve there drops abruptly at a
  threshold dose, which the warning prints, and a standard error taken next to that drop is not a
  real uncertainty.

### A drug-free baseline must be strictly positive

Every normalised value, fit and MIC is a ratio to the acquisition's dose-0 mean. An acquisition ×
channel whose dose-0 mean is zero or **negative** is left out and **named in the log**. The signed
metric `growth_rate_all_windows` can be negative in a shrinking population, and dividing by a negative
baseline would reverse the order of the doses.

### The second fit: the biomass-weighted rate

Each fit is repeated on the **biomass-weighted** rate: the same windows, weighted by the cell's area
([[Analysis Growth Rate Metric]] → *The biomass-weighted check*). The growth laws behind the model
describe the bulk **mass** growth rate (Scott 2010, Greulich 2015), and this second rate is the closer
match. The reported fit stays the main result. The second fit adds:

- **Its own table**, with the same columns:
  `greulich_model_results_<trajectory>_biomass_weighted[_<scope>][_<split>].csv`.
- **One panel** on the right of `greulich_model_fit_<trajectory>[_<scope>][_<split>].png`. It shows the
  biomass-weighted points and curve of each channel the second fit accepted, with the reported curve
  dash-dot-dot in the same colour. Where the two curves overlap, long cells are not moving the fit. A
  channel the second fit refused shows its points alone, and the panel's note names the reason.

The summary figures (`normalized_*`, `multi_*`, `greulich_growth_rates*`) are drawn on the reported
rate only. In the `growth_model_fits` table of [[Command growth-database]] the second fit has the `model_metric`
`positive_only_biomass_weighted` or `all_windows_biomass_weighted`.

### The fit figure's panels, legend and boxes

- **Panels.** A refused channel can rise many times above its drug-free rate. Refused, skipped and
  failed channels therefore get a **lower panel** with the same dose axis. An `unconstrained` channel
  stays in the upper one. With nothing to separate there is a single panel. The two fits are judged
  apart, and one side can have a lower panel without the other.
- **Legend.** The figure has one legend, to the right of every panel. The refusal reasons head it
  under *Not fitted:* (*Not fitted, reported rate (left):* beside a second fit, whose own note reads
  *Not fitted, biomass-weighted rate:*). A group only the second fit accepted has its curve keyed
  as *fit (second fit only)*.
- **Grey lines.** Solid: the level-0 baseline (1.0). Dashed: half the baseline. Dash-dot: the MIC
  threshold. Dotted: a model MIC (sparsely dotted and faint when provisional). A MIC beyond the
  plotted doses has no marker.
- **Parameter boxes** print each quantity with its 95% CI, for example
  `IC50* (scale) = 9.54 [5.28, 12.8]` or `λ0*/λ0 = 1.63 [0.88, no upper bound]`, and `(extrapolated)`
  beside a number whose own flag is true. Each box has its group's colour and is opaque, so no
  grey line runs through its numbers. With more fitted groups
  than `PARAMETER_BOXES_IN_PANEL_MAX`, the boxes sit in a grid under the panels.
- **The second fit's note** compares each group's IC50\* with the reported fit's. A note that would
  take more than `COMPARISON_NOTE_MAX_SHARE` of the panel's height hangs below the dose axis.

### Where each figure lands

| What was fitted | Directory | Scope in the file names |
|---|---|---|
| One experiment, by the stage | `Growth_rates_analysis/<scope>/growth_model/[<split>/]` | Yes |
| A study aggregate | `<study>/<scope>/growth_model/[<split>/]` | Yes |
| An aggregate without a `scope` column | `<study>/growth_model/[<split>/]` | No |
| One experiment's scope table by path | `Growth_rates_analysis/growth_model/[<split>/]` | Yes |

| Files | Drawn for |
|---|---|
| `greulich_model_fit_<trajectory>[_<scope>][_<split>].png`, `greulich_model_results_*.csv`, `mic_per_channel_<trajectory>[_<scope>][_<split>].png`; with more than one replicate also `greulich_growth_rates_<trajectory>[_<scope>][_<split>].png` and `greulich_growth_rates_bw_<trajectory>[_<scope>][_<split>].png` | Dose splits only |
| `normalized_growth_rates_<trajectory>[_<scope>][_<split>].png`; with more than one replicate also `multi_growth_rates_<trajectory>[_<scope>][_<split>].png`, `multi_growth_rates_bw_<trajectory>[_<scope>][_<split>].png` and `multi_normalized_growth_rates_<trajectory>[_<scope>][_<split>].png` | Every split |

In a split without the drug, the summary figures are a control: they show whether the chambers were
equivalent before the drug arrived. A split with no drug-free group gets no normalised figure, and the
log says so. On one experiment, the plots of the rates themselves are [[Analysis Growth Analysis]]'s
`growth_rates_*` figures.

#### One table by path: no scope directory, the scope in the name

`growth-model --growth-data` on one scope's table takes the scope from the table's directory and puts
it in every file name. Two scopes fitted this way sit side by side. Only the stage writes
`<scope>/growth_model/`. The tables and output directories the command refuses are listed in
[[Command growth-model]] → *What the command refuses*.

From Python, `run_growth_model()` takes one split's rows at a time and raises `ValueError` on a table
holding more than one split. `run_from_paths()` fits each split apart, and raises
`OutputDirNamedLikeScope`, `UnscopedTableInAnalysisRoot` or `ScopedTableInAnalysisRoot` where the
command refuses.

#### A study, per scope

An interface scope whose rows carry no value of the metric is skipped with the reason, and an earlier
fit of that metric there is removed. The cell-number rate, for example, exists for the whole chamber
only. The scope in the directory and the file name says which population each potency describes.

#### The stage's records, its exit code and its edge cases

The stage keeps three kinds of record. `friendchip growth-model` writes none.

| Record | Where | What it holds |
|---|---|---|
| `_job.json` | each split directory | The files drawn there |
| `_growth_model_run.json` | `<scope>/growth_model/` | The scope, the metrics, the split directories drawn and a fingerprint of `growth_data.csv`. Written when the run drew anything |
| `_growth_model_skipped.json` | `<scope>/growth_model/` | Why nothing was fitted, and the same fingerprint. Written when no metric could be fitted to the table: no drug-free level, say, or an interface table without the metric's column |

Each record also names the factors `group_by` and `dose` resolved to (`factor_bindings`), the
replicate gate (`replicate_gate`) and, for a narrowed run, `positions_selected`.
`friendchip verify growth_model` calls a fit stale when a record no longer matches: the table, the
selected positions, a bound factor, the `growth_analysis.min_cells_per_frame` threshold, or an
excluded position or its reason changed. A split directory without its `_job.json` is stale too.

- **The whole chamber decides the exit code.** An interface scope that cannot be fitted leaves the
  stage at exit 0. The message then adds "Interface scopes: k/n fitted or skipped with a reason. Not
  fitted: `<scope>`: `<reason>`", and `details.scopes[<scope>].return_code` is non-zero. Read the
  message, not only the exit code.
- **A sample sheet that leaves a position without a dose level stops the stage** with exit code 1 and
  `No <factor> for position(s): …` (also in `details.missing_level_positions`). Add the positions to
  the sheet and re-run.
- **A fit is replaced, never reused.** Each run removes a metric's earlier fit files before fitting.

### Which splits get fitted

Only the splits `analysis.factors.dose_splits` names are fitted. Splits are sequential media switches
and the drug exists only in the drug split (`starvedDrug` in `baseline → starved → starvedDrug`).
Outside it a position's dose label says what the position will get, not what it has
([[Experiment Factors]]). A skipped split's **previous fits are deleted**, and its summary figures are
still drawn.

An **empty or absent** `dose_splits` fits every split. The R² rule refuses the worst fits in a
drug-free split, but not all of them: treat any curve there as a negative control.

#### On a study, the declaration comes from the members

A study has no experiment config. The declaration is read from each contributing member, through the
`source_file` column `aggregate` writes on every row:

| For a split | Result |
|---|---|
| No contributing member declares `dose_splits` | Fitted |
| Every declaring member includes the split | Fitted |
| Every declaring member leaves it out | Skipped: the dose is not there |
| The declaring members disagree | Skipped, with the reason: a split with the drug in one experiment and not in another cannot be pooled |

### No dose bound → skipped

The fit needs a **numeric, varying** dose factor with a zero level. With a categorical factor (medium
names, strain pairings) or a constant one (the same dose everywhere), the stage **skips with exit code
0** and says why. With no dose role bound, the stage does not fall back to `group_by`.

A skip removes what an earlier run fitted there, as does a table that cannot be fitted: every
acquisition judged untrustworthy, every row sparse or declared excluded, or no zero dose.
[[Command growth-model]] → *What a run removes* lists the files.

#### …and it is the `dose` binding that is fitted

The stage fits the values of `analysis.factors.dose`, never those of `analysis.factors.group_by`. With
`group_by = Medium` and `dose = Antibiotic_uM`, the antibiotic is fitted, once per medium.

**A `cm_concentrations.csv` comes before the sample sheet.** When `Growth_rates_analysis/` holds one,
the stage takes the doses from that file, not from the `dose` binding. `growth_analysis` writes the
file only for a legacy-schema sheet, and removes its own copy otherwise, but a hand-made file stays.
The only sign is that the log line `Resolved the dose axis from the factor table` is missing. Delete a
hand-made copy you no longer want.

**A study fits its members' `dose` binding**, which `friendchip aggregate` writes on every row.
[[Command growth-model]] → *The dose axis* says what happens when members differ. The study notebook's
Greulich panel follows the same rules ([[Command explore]]).

### A sparse chamber is not a replicate

A position × channel holding fewer than `growth_analysis.min_cells_per_frame` cells per frame (median;
default 20, `0` = off) is left out before anything is normalised or fitted
([[Analysis Growth Analysis]] → *A chamber too sparse to be a replicate*). The gate matters most here:
one near-empty chamber at dose 0 can shift the baseline that every point is divided by, and draw a
false inhibition curve.

| What is left out | Where it is named |
|---|---|
| A sparse position × channel | The log, the stage message and `details.sparse_channels_excluded` |
| In a declared dose split, **both strains** of a prototroph + auxotroph position when either is sparse ([[Analysis Growth Analysis]] → *A pair leaves together*) | `details.coupled_excluded` |
| A position **declared excluded** (`growth_analysis.excluded_positions`, with its reason), both strains ([[Analysis Growth Analysis]] → *A position you exclude*) | `details.declared_excluded`, and the foot caption of every figure |

When a gate cannot run, `details.sparse_gate_notes` says so once per split: a pair with no dose split
declared, or a table without `cells_per_frame_median`. A study is gated at `MIN_CELLS_PER_FRAME`, and
each row's own `declared_excluded` applies.

### A growth table older than a re-track is refused

When tracking and lineage were re-run after `growth_analysis`, the stage fits nothing and exits 1 with
"growth_data.csv is older than k lineage table(s) it was pooled from, rebuilt since (…): re-run
growth_analysis". `verify` says the same, and so does `growth-model --growth-data` on that
experiment's own `<scope>/growth_data.csv`. A copy of the table away from its experiment, and a
study's aggregate, are not checked.

### Constants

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
| `friendchip.runners.growth_model.COMPARISON_NOTE_MAX_SHARE` | 0.5 (of the second fit's panel height) |
| `friendchip.runners.growth_model._MIC_SEARCH_MULT` | 10 (× the top dose) |
| `friendchip.runners._helpers.stats._MONO_REBOUND_FRAC` | 0.15 (of the lowest dose's mean, the drug-free baseline) |
| `friendchip.runners.growth_model.LACK_OF_FIT_ALPHA` | 0.05 |
| `friendchip.runners.growth_model.BASELINE_REL_ERR_WARN` | 0.30 (relative SEM) |
| `friendchip.runners._helpers.factors.MIN_CELLS_PER_FRAME` | 20 (cells per frame) |
| `friendchip.runners._helpers.factors.SENSITIVITY_MIN_CELLS` | 40 (cells per frame) |
| `friendchip.cli.main.EXPERIMENT_CONFIG_LEVELS_UP` | 3 (directories) |

## Edge cases

Files from an older FriendChip version:

| What you see | What to do |
|---|---|
| A file name with the metric first | Nothing: the readers accept both spellings. |
| `ci_method` reads `absolute_sigma_t` or `unweighted_anchor_free_t` | Re-run the fit. Those intervals (± t·SE, and a Monte-Carlo one) are too narrow. |
| No `ci_method` and `ci_df` columns at all | Re-run the fit. Its CIs are too narrow. |
| No `half_inhibition_dose_extrapolated` | Compare `half_inhibition_dose` with the top dose yourself, or re-run. |
| No `*_ci_df`, `ci_basis` or `baseline_level0` columns | The table still reads, also into the warehouse. Re-run to get the columns. |
| Growth tables without the sparse or coupled gate | Re-run from `growth_analysis`. `friendchip status` names a result written before the coupled gate. |
| Growth tables without the biomass-weighted columns | The second fit is skipped with a note. |
| Summary figures in `<scope>/plots/<split>/`, with `_growth_model_job.json` | The next stage run removes them. `plots/` belongs to [[Analysis Growth Analysis]]. |
| Files in `Growth_rates_analysis/growth_model/` with no scope in the name | They describe whichever scope was fitted last. Delete them by hand. |
| A study aggregate without `dose` and `dose_factor` columns | Re-run [[Command aggregate]]. Until then the grouping factor is fitted as the dose, and the run says so (`dose_axis_note`). |
| A record without `factor_bindings` or `replicate_gate` | It reads as current. Re-run if you changed a binding or the gate since. |
| A `growth_scopes.json` that does not name its lineage tables | The stage cannot tell whether the growth table is older than a re-track. |
