# Analysis: Interaction Model (screened-diffusion cross-feeding)

**Stage:** `interaction_model` · **Env:** `bioio` · **Output:** `Growth_rates_analysis/whole_chamber/interaction_model/`

This stage fits a **mechanistic** model of cross-feeding. The model describes a compound that one strain
releases, that spreads by diffusion, and that cells take up on the way. Its main result is the
**screening length ℓ_s**: how far the compound reaches, in µm. [[Analysis Radius Correlation]] is its
model-free counterpart, and reads a **peak radius** off a correlation profile.

ℓ_s and the annulus sweep of [[Analysis Radius Correlation]] together describe growth by amount of partner
and by distance. In the model every partner cell counts, weighted by its distance. The interface scopes of
[[Analysis Growth Analysis]] are a partner-rich subset of cells, not a distance result.

**The annulus peak is not a validation of ℓ_s.** Agreement between the two does not confirm either one
(*The length cross-check*, under Reference).

## What you do with it

You have a co-culture. You want to know how far the partner's influence reaches, and how a cell's growth
depends on how much of the partner's compound arrives. Below, a **donor** is a cell of the other strain, a
**receiver** is the cell whose growth is fitted, and the **field** is the amount the model predicts at the
receiver.

1. Run `interaction_model` after `growth_radius_analysis`, as `reanalyse` does. The length cross-check
   reads the radius analysis' range table.
2. In `interaction_model_summary.csv`, read `identifiable` and `fit_status` first, then
   `saturation_status` and `ell_s_support`. Only then read ℓ_s, A and g₀.
3. To ask whether donor emission changes with dose, read `interaction_model_emission_scaling.csv` in this
   order: `joint_status`, `emission_confounded_by_amplitude`, `delta_r_squared`, then `emission_scale`.
4. Read ℓ_s as a length in µm, never as the growth rate λ (*ℓ_s is not λ*, under Reference).

## Reading the figures

The figures are in `whole_chamber/interaction_model/[<split>/]`. Each name ends
`_whole_chamber[_<split>]` before its extension. The `_vs_<axis>` figures are drawn only when the grouping
factor is numeric, such as a dose.

| Figure | What it shows | How to read it |
|---|---|---|
| `interaction_model_screening_length_vs_<axis>.png` | ℓ_s ± SE against the level, for both channels | Filled, joined points are measurements. Hollow, faded points are not: the legend says *not identifiable* or *flat profile: length weakly identified* (`ell_s_support = weak`). The bar is the precision of the fit, not the error between chambers |
| `interaction_model_params_vs_<axis>.png` | Three panels against the level: the baseline g₀, the amplitude A and the half-saturation K_m | A hollow point is a refused value. A panel with no usable value draws no points: it gives the number of refused fits and the cause |
| `interaction_model_monod_<channel>.png` | Binned growth against the field, with the fitted Monod curve of each level | A dashed, faded curve marked `(fit not identifiable)` is not a measurement. The binned points are data in every case |
| `interaction_model_emission_scaling_vs_<axis>.png` | `E_c`: donor emission at each level, relative to the reference level. Each line is labelled with the strain that receives | A solid line is evidence. A dashed, faded line is a refused or confounded fit, and the legend says which. The grey dashed line is E = 1, the reference level. It stands alone when every fit is refused |
| `interaction_model_length_cross_check.png` | ℓ_s against the peak radius of [[Analysis Radius Correlation]], with a 1:1 line | A description of the arrangement, not a check. A hollow point has nothing to compare |

The axes are scaled to the usable fits. A refused fit can fall outside them, and the figure then counts
what is off the axis (*N not-identifiable point(s) off scale*).

The cause on an empty panel is `not identifiable`, or `A, K_m not separable`. The second means that the
Monod curve is linear or degenerate, and amplitude and half-saturation trade off against each other.

The x-axis of the Monod figure, *Field Σ K₀(d/ℓ_s)*, is the field at each receiver, summed over its donors,
in arbitrary units.

## How to interpret

1. **Check `identifiable` and `fit_status` before anything else.** Only a row with `identifiable` 1 and
   `fit_status` `ok` is a measurement. When growth does not change with the field, the fit drives ℓ_s to the
   edge of its search window and R² is near 0. The table keeps the row and flags it.
2. **Then read `saturation_status`.** With `saturation_unconstrained`, A and K_m are not measurements: read
   their ratio A/K_m. ℓ_s still stands. With `saturation_degenerate` (a negative amplitude, or K_m far below
   the field) there is no uptake curve to read.
3. **Then read `ell_s_support`.** `weak` means the fit is almost as good with a field that is flat across the
   chamber. The length is weakly identified: do not report it as a screening length.
4. **Then read ℓ_s.** In the model, a small ℓ_s means the compound is used up close to its source. A large
   ℓ_s means it spreads far.
5. **Compare A with g₀.** g₀ is the growth without any field, and A is the most that the field can add. A
   large A beside g₀ means the field accounts for much of the growth. An A near 0 means no detectable benefit.
6. **Read one (channel, level) at a time.** The channel is the receiver. Compare levels within one split.
7. **Look at `delta_r2_field_beyond_depth`.** A value near 0 says the field explains nothing beyond the cell's
   depth in the chamber. It is a flag to follow up, not a verdict.
8. **Do not read the ℓ_s error bar as the error between chambers.** The spread between chambers is much larger
   (*What the standard error of ℓ_s covers*).

> **A common outcome.** Where the medium already supplies what the receiver needs, most fits can read
> `low_r2`: the single cells show no identifiable interaction length. That is a negative result, not a
> failure of the analysis.

## Next step

- For the model-free peak radius and the partner–growth correlation profiles, see
  [[Analysis Radius Correlation]].
- For growth against depth, which the model has no term for, see [[Analysis Chamber Depth]].
- To read the same tables with a verdict in words, open the Interaction Model tab of [[Command explore]].
- To compare across dates, see [[Command growth-database]].
- For why a claim rests on replication across experiments, see [[Analysis Growth Significance]].

## Background

### What question it answers

*How far does a compound released by one strain reach before cells take it up, and how does a cell's growth
depend on how much of it arrives?*

The stage answers with one screening length ℓ_s per (receiver channel, level), and a saturating growth
response to the predicted amount. The joint across-dose fit asks a second question of the same model: does
donor emission differ between levels of the grouping factor?

### Where the method comes from

The model is FriendChip's own, assembled from textbook pieces. No single paper fits it in this form.

| Piece | Origin |
|---|---|
| A diffusing compound with first-order uptake (screened diffusion, the modified Helmholtz equation ∇²c − c/ℓ_s² = −source). In two dimensions its steady state around a point source is the modified Bessel function K₀(d/ℓ_s) | The standard mathematics of the steady-state diffusion equation with a decay term |
| A saturating (hyperbolic) growth response g₀ + A·f/(K_m + f) | Monod-form saturation, after Monod (1949), *Annu. Rev. Microbiol.* |
| The idea that uptake against diffusion sets the reach of a cell's influence | Dal Co et al. (2020), *Nat. Ecol. Evol.*: their reaction-diffusion model ties the interaction range to the ratio of uptake to diffusion |

The Monod form is applied to a dimensionless sum, not to a measured concentration. ℓ_s stands for √(D/k),
where D is the diffusion constant and k the uptake rate. The fit separates neither D nor k.

### Why it is used here

A correlation profile describes how the strains are arranged, and carries no mechanism. Here every donor
counts, with a weight that falls with distance. A cell with many distant donors can receive the same field
as a cell with a few close ones, as it would under diffusion.

The fit assumes no direction between the strains: each channel's growth is fitted against the other
channel's field. The signal in a single cell is weak, and the status columns (`fit_status`,
`saturation_status`, `ell_s_support`) mark a fit that holds no measurement.

### The mathematics

For one receiver cell-frame *i* (one cell in one frame) of the fitted channel:

- j = a donor: a cell of the other channel in the same position and frame. Every centroid in the lineage table
  counts, whether or not that donor has a growth rate.
- dᵢⱼ = the distance between the two centroids, in µm (pixels × `growth_analysis.pixel_size_um`).
- gᵢ = the receiver's `growth_rate_sliding_window`, in h⁻¹. A receiver is fitted only with a finite rate and at
  least one donor within r_max.

```
Field           fᵢ(ℓ_s) = Σⱼ K₀( max(dᵢⱼ, _MIN_DISTANCE_UM) / ℓ_s )     over every donor with dᵢⱼ ≤ r_max
                r_max = _NEIGHBOUR_DISTANCE_FACTOR × screening_length_max_um

Growth          gᵢ ≈ g₀ + A · fᵢ / (K_m + fᵢ)             K_m ≥ _HALF_SATURATION_FLOOR, g₀ and A unbounded

Fit, per (channel, level)
  1. grid      ℓ_s on _SCREENING_GRID_POINTS log-spaced points from screening_length_min_um to _max_um;
               at each, least squares for (g₀, A, K_m); keep the ℓ_s with the largest R²
  2. refine    least squares for (ℓ_s, g₀, A, K_m) together, seeded from step 1,
               ℓ_s bounded to [lo, hi] = [_REFINE_LOWER_MULT·min, _REFINE_UPPER_MULT·max];
               SE from the fit's covariance
  R² = 1 − Σ(g − ĝ)² / Σ(g − ḡ)²

fit_status, first failing check: no finite ℓ_s or R² → no_fit;  R² < _MIN_FIT_R2 → low_r2;
  ℓ_s ≤ lo·(hi/lo)^tol → screening_length_pinned_low;   ℓ_s ≥ hi − tol·(hi − lo) → screening_length_pinned_high
  (tol = _LAMBDA_BOUND_TOL; with the default 1–50 µm window the box is 0.5–100 µm,
  pinned below 0.556 µm and above 98 µm);
  SE(ℓ_s) missing or ≥ ℓ_s → unidentified_se;  else ok

Diagnostics beside fit_status (they change no fitted value; p5 and p95 are percentiles of the field)
  saturation_degenerate     A < 0, or K_m ≤ _SATURATION_DEGENERATE_RATIO · p5(f)
  saturation_unconstrained  K_m > _SATURATION_UNCONSTRAINED_RATIO · p95(f)   (then only A/K_m is identified)
  delta_r2_field_beyond_depth   R²(g ~ 1 + depth + f) − R²(g ~ 1 + depth), ordinary least squares
  delta_r2_ell_s_vs_100um       R²(Monod at ℓ_s) − R²(Monod at _ELL_S_REFERENCE_UM);
                                below _ELL_S_WEAK_DELTA_R2 → ell_s_support = weak

Emission sensitivity (a second fit of ℓ_s, g₀, A, K_m and β together; the uniform fit is kept)
  fᵢ = Σⱼ wⱼ · K₀(dᵢⱼ / ℓ_s),   wⱼ = max(0, 1 + β·zⱼ)
  zⱼ = (mean − growthⱼ) / SD, mean and SD (ddof 0) over every donor of the level with a rate;
       0 for a donor without one (a slow donor scores positive)
  β ∈ [−B, B], B = _EMISSION_BETA_BOUND;  beta_unresolved when SE(β) ≥ |β|;
  beta_pinned when |β| ≥ B·(1 − _LAMBDA_BOUND_TOL)

Joint across-dose fit, levels c = 1 … n in order, c = 1 (the lowest fitted level) the reference
  gᵢ = g₀,c + A · E_c·fᵢ(ℓ_s) / (K_m + E_c·fᵢ(ℓ_s))      ℓ_s, A, K_m shared;  E₁ ≡ 1,
       E_c ∈ [_EMISSION_SCALE_MIN, _EMISSION_SCALE_MAX]
  null:   every E_c = 1                     → r_squared_uniform_emission
  rival:  every E_c = 1, A_c free per level  → r_squared_free_amplitude
  gain = R² − R²_null,  rival_gain = R²_rival − R²_null
  confounded when gain ≤ 0, or rival_gain ≥ _EMISSION_RIVAL_TOL · gain, or either comparison fit failed
  differs from reference when |E_c − 1| > _EMISSION_DIFFERS_SE·SE(E_c);
  pinned within _LAMBDA_BOUND_TOL of either bound (a share of the bound)
  joint_status: the fit_status checks on the shared ℓ_s and R², overridden by amplitude_negative when A < 0
```

The capitalised names are constants (*The fit in detail*, under Reference).

### What it cannot tell you

- **Whether the chamber matches the model.** The field is the steady state in free two-dimensional space. It
  has no walls and no opening that flushes the compound out, and it pairs donors and receivers in the same
  frame. The model has no depth term: [[Analysis Chamber Depth]] measures depth itself.
- **D, k or a concentration.** ℓ_s is one length, and the field is in arbitrary units.
- **Emission per donor.** The base field assumes that every donor emits the same amount (*The
  emission-sensitivity term*). The joint fit's `E_c` is usually confounded with the receiver's own ceiling (*Why
  `E_c` usually cannot be read as emission*).
- **Uncertainty between chambers.** Every SE and R² here treats cell-frames as independent (*What the standard
  error of ℓ_s covers*).
- **That one length validates another.** ℓ_s beside the peak radius is a description, not a check (*The length
  cross-check*).

## Reference

### ℓ_s is not λ

In FriendChip **λ is a growth rate**, in h⁻¹. The Greulich fit of [[Analysis Growth Model]] reports
ρ = λ₀\*/λ₀, a number without a unit. **ℓ_s** is the physical screening length √(D/k), in µm.

### What it reports

The files are in `whole_chamber/interaction_model/[<split>/]`. Every name except `_job.json` ends
`_whole_chamber[_<split>]` before its extension (*Splits*).

| File | Written when |
|---|---|
| `interaction_model_summary.csv` | At least one (channel, level) was fitted. One row per fit, with the columns below |
| `interaction_model_screening_length_vs_<axis>.png` | The grouping axis is numeric (`<axis>` is the bound factor's short name, such as `cm` or `antibiotic`) |
| `interaction_model_params_vs_<axis>.png` | The grouping axis is numeric |
| `interaction_model_monod_<channel>.png` | The channel has at least one fit |
| `interaction_model_emission_scaling.csv` | The joint across-dose fit ran (*The joint across-dose emission fit*) |
| `interaction_model_emission_scaling_vs_<axis>.png` | The joint fit gave an `E_c`, on a numeric grouping axis |
| `interaction_model_length_cross_check.csv` | The split has a radius range table (*The length cross-check*) |
| `interaction_model_length_cross_check.png` | The cross-check table has a group with both lengths |
| `_job.json` | Every position and range table of the split could be read. It records the files and settings that `verify` reads |

Every table names its level column after the bound factor: `cm_concentration` on the default `Cm` axis or with
nothing bound, and otherwise the factor's short name (`medium`, for example). A pooled run has `pooled`.

#### The columns of `interaction_model_summary.csv`

**The fit**

| Column | Meaning |
|---|---|
| `screening_length_um`, `screening_length_se` | ℓ_s and its standard error, µm |
| `baseline_growth` | g₀, the growth without any field, h⁻¹ |
| `amplitude` | A, the amplitude of the growth response to the field, h⁻¹ |
| `half_saturation` | K_m, the field at which half of A is reached |
| `r_squared` | R² of the fit |
| `converged` | 1 when the refine step converged. 0 when there is no fit, or when the refine failed and the row holds the grid's best ℓ_s. A grid row has no standard error and is never `identifiable` |
| `n_cells`, `n_positions` | The receiver cell-frames in the fit, and the chambers those cells came from |
| `n_positions_requested` | The receiver chambers the group started with |
| `n_positions_excluded_no_donors` | Chambers with no usable receiver: no donor within r_max, or no finite receiver growth |
| `n_positions_excluded_subsample` | Chambers with no cell left after the subsample to `_MAX_FIT_CELLS` |
| `field_share_beyond_256_donors` | The share of the field, at the fitted ℓ_s, that comes from beyond the `_MAX_DONORS_PER_CELL` nearest donors. The fit counts those donors too (*Output from an older FriendChip version*) |

**Is the length a measurement?**

| Column | Meaning |
|---|---|
| `identifiable` | 1 only when `fit_status` is `ok` |
| `fit_status` | The first check that fails names the row (table below) |
| `saturation_status` | Whether A and K_m can be read (table below). It does not change `fit_status` or `identifiable` |
| `half_saturation_over_field_p95`, `half_saturation_over_field_p5` | K_m divided by the 95th and by the 5th percentile of the field at the fitted receivers |
| `amplitude_over_half_saturation` | A/K_m, the quantity that stays identified in the linear regime |
| `ell_s_support` | `weak` when `delta_r2_ell_s_vs_100um` is below `_ELL_S_WEAK_DELTA_R2`, else `ok`. `no_fit` without a finite ℓ_s. It speaks about the length only, and changes no other column |
| `delta_r2_ell_s_vs_100um` | The R² that the fit loses when ℓ_s is set to `_ELL_S_REFERENCE_UM`, a field that is flat across the chamber. NaN without a finite ℓ_s. Advisory |
| `delta_r2_field_beyond_depth` | R² of growth on field and depth, minus R² of growth on depth alone. Linear fits on the same receivers, with depth from the true opening. NaN where the depth cannot be resolved. Advisory |

| `fit_status` | Meaning |
|---|---|
| `no_fit` | No finite ℓ_s or R² |
| `low_r2` | R² is below `_MIN_FIT_R2` |
| `screening_length_pinned_low` | ℓ_s lies within `_LAMBDA_BOUND_TOL` of the lower bound, on a log scale |
| `screening_length_pinned_high` | ℓ_s lies within `_LAMBDA_BOUND_TOL` of the upper bound, on a linear scale |
| `unidentified_se` | The standard error of ℓ_s is missing, or at least as large as ℓ_s |
| `ok` | None of these. Read `saturation_status` and `ell_s_support` next |

| `saturation_status` | Meaning | What to read |
|---|---|---|
| `saturation_degenerate` | A is negative, or K_m is at or below `_SATURATION_DEGENERATE_RATIO` × the field's 5th percentile. Every receiver is already saturated | Neither A nor K_m. The legend says "degenerate Monod" |
| `saturation_unconstrained` | K_m is above `_SATURATION_UNCONSTRAINED_RATIO` × the field's 95th percentile. The response is linear | A/K_m, not A or K_m alone. ℓ_s still stands. The legend says "linear regime" |
| `ok` | Neither | A and K_m |
| `no_fit` | There is no fit to judge | Nothing |

The refused A and K_m stay in the table. The figures do not present them as measurements.

**Do slower donors emit more?** (*The emission-sensitivity term*)

| Column | Meaning |
|---|---|
| `emission_beta`, `emission_beta_se` | The emission weight β and its standard error |
| `screening_length_weighted`, `r_squared_weighted` | ℓ_s and R² of the emission-weighted refit |
| `emission_status` | `ok`, `beta_unresolved`, `beta_pinned`, `no_variation` (the donors' growth does not vary), `refine_failed` or `not_fitted` |

### The fit in detail

The fits use SciPy: `curve_fit` for least squares and `k0` for the Bessel function. The table holds the model's
fixed numbers, which have no config key.

| Constant | Value |
|---|---|
| `friendchip.runners.interaction_model._MIN_DISTANCE_UM` | 1.0 µm (the donor distance floor, about one cell width) |
| `friendchip.runners.interaction_model._NEIGHBOUR_DISTANCE_FACTOR` | 3.0 (× `screening_length_max_um`: r_max) |
| `friendchip.runners.interaction_model._MAX_DONORS_PER_CELL` | 256 (donors; reported on, not a cap) |
| `friendchip.runners.interaction_model._HALF_SATURATION_FLOOR` | 0.000000001 (the lower bound on K_m) |
| `friendchip.runners.interaction_model._SCREENING_GRID_POINTS` | 24 (log-spaced ℓ_s grid points) |
| `friendchip.runners.interaction_model._REFINE_LOWER_MULT` | 0.5 (× the grid's lower end) |
| `friendchip.runners.interaction_model._REFINE_UPPER_MULT` | 2.0 (× the grid's upper end) |
| `friendchip.runners.interaction_model._MIN_FIT_R2` | 0.05 (R²) |
| `friendchip.runners.interaction_model._LAMBDA_BOUND_TOL` | 0.02 (share of the range: pinned) |
| `friendchip.runners.interaction_model._SATURATION_DEGENERATE_RATIO` | 0.01 (× the field's 5th percentile) |
| `friendchip.runners.interaction_model._SATURATION_UNCONSTRAINED_RATIO` | 100.0 (× the field's 95th percentile) |
| `friendchip.runners.interaction_model._ELL_S_REFERENCE_UM` | 100.0 µm (the flat-field ℓ_s) |
| `friendchip.runners.interaction_model._ELL_S_WEAK_DELTA_R2` | 0.005 (R²) |
| `friendchip.runners.interaction_model._EMISSION_BETA_BOUND` | 3.0 (± bound on β) |
| `friendchip.runners.interaction_model._EMISSION_SCALE_MIN` | 0.01 (the lower bound on E_c) |
| `friendchip.runners.interaction_model._EMISSION_SCALE_MAX` | 100.0 (the upper bound on E_c) |
| `friendchip.runners.interaction_model._EMISSION_DIFFERS_SE` | 2.0 (standard errors) |
| `friendchip.runners.interaction_model._EMISSION_RIVAL_TOL` | 0.5 (share of the emission model's gain) |
| `friendchip.runners.interaction_model._MIN_CELLS_FOR_FIT` | 60 (receiver cell-frames per group) |
| `friendchip.runners.interaction_model._TEST_MIN_CELLS_FOR_FIT` | 4 (the same, under `--test`) |
| `friendchip.runners.interaction_model._MAX_FIT_CELLS` | 20000 (receiver cell-frames per group) |
| `friendchip.runners.interaction_model._JOINT_MAX_CELLS_PER_LEVEL` | 4000 (receiver cell-frames per level) |
| `friendchip.runners.interaction_model._TEST_MAX_POSITIONS` | 2 (positions, under `--test`) |
| `friendchip.runners.interaction_model._SCREENING_LENGTH_FLOOR_UM` | 0.001 µm (the lowest ℓ_s window end read) |
| `friendchip.runners.interaction_model._SCREENING_LENGTH_MAX_FALLBACK_MULT` | 10.0 (× the lower end) |

#### Which cells are fitted

- A (channel, level) group is fitted only with at least `_MIN_CELLS_FOR_FIT` receiver cell-frames.
- A larger group than `_MAX_FIT_CELLS` is subsampled to that number. The joint fit subsamples again, to
  `_JOINT_MAX_CELLS_PER_LEVEL` per level.
- Each group draws its own cells, and a chamber removed from one group changes no other group's draw. The draw
  does not depend on track ids: the same masks tracked again give the same cells.
- Every donor within r_max counts, however many there are. Memory peaks at about 3 GB in a fit.

#### What the standard error of ℓ_s covers

The standard error comes from the fit and treats cell-frames as independent. It does not cover differences
between chambers. In a test on 8 experiments, leaving out one chamber at a time gave an error about 10 times
larger, about the size of the scatter across dates.

Read the standard error as the precision of the fit. The figures that draw it say so at their foot: "Error bars:
fit precision only, not chamber-to-chamber spread."

#### Chambers left out of the fits

| Which chamber | What leaves | Named in |
|---|---|---|
| **Sparse**: a position × channel with a `cells_per_frame_median` below `growth_analysis.min_cells_per_frame` (default 20, `0` = off) in the whole chamber's `growth_data.csv`, in that split | That channel's cells as receivers, from the per-level and the joint fit. They stay donors to the other channel | The log, the stage message and `details.sparse_excluded` |
| **Coupled**: a prototroph + auxotroph pair in a declared dose split, with either strain below that threshold ([[Analysis Growth Analysis]] → *A pair leaves together, and the gain is also read at a stricter count*) | The whole chamber, donors included | The stage message, the foot of each figure and `details.coupled_excluded` |
| **Declared**: a position in `growth_analysis.excluded_positions`, with its reason ([[Analysis Growth Analysis]] → *A position you exclude, with a reason*) | The whole chamber, donors included | Every figure, the split's `_job.json` and `details.declared_excluded` |

A coupled or declared chamber cannot stay as a donor, because each donor's growth enters the emission score of
every other donor. A level whose only receivers are sparse is skipped with a log line. Without a
`growth_data.csv` the sparse check cannot run, and `details.sparse_gate_notes` says so.

### The emission-sensitivity term

The base model assumes that **every donor emits the same amount**. A second fit tests this by weighting each
donor with `w = max(0, 1 + emission_beta × suppression)`. Suppression is the donor's growth rate, standardised
within the group and with its sign reversed: a slow donor scores positive.

| Result | Meaning |
|---|---|
| `emission_beta` above 0 | Slower donors emit more |
| `emission_beta` below 0 | Slower donors emit less |
| `emission_beta` near 0 | Emission is uniform, and the base model is adequate |
| `emission_status` = `beta_unresolved` | The standard error is at least as large as the estimate. Not a measurement |
| `emission_status` = `beta_pinned` | The estimate is at the ±`_EMISSION_BETA_BOUND` bound. Not a measurement |

Check `emission_status` first. The columns ℓ_s, g₀, A, K_m and R² are always those of the uniform fit, and you
can compare the two fits directly.

**This term cannot say whether the drug changes emission.** It compares donors within one level. One emission
factor shared by a whole level cannot be told from K_m in that level's own fit, because
`A·E·f/(K_m + E·f) ≡ A·f/(K_m/E + f)`. The joint across-dose fit asks that question.

### The joint across-dose emission fit

`interaction_model_emission_scaling.csv` asks: **does donor emission change with dose?** On a numeric axis,
`interaction_model_emission_scaling_vs_<axis>.png` draws the answer. Each `channel` row is the **receiver's**
fit. The figure is therefore titled *Partner emission*, and labels each line with the strain that receives
("Received by Auxotroph (mCherry)").

Every level with enough receivers for its own fit is fitted **at once**, with one saturation curve for all:

```
growth = g0_c + A · (E_c · field(ℓ_s)) / (K_m + E_c · field(ℓ_s))
```

ℓ_s, A and K_m are common to every level. Only the emission scale `E_c` and the baseline `g0_c` are free per
level. The **lowest fitted level is the reference**, with `E ≡ 1`, and every other `E_c` is the emission
relative to it. Above 1, donors at that level emit more than at the reference. Below 1, they emit less.

Read `reference_level`, and do not assume it. When the lowest dose has too few receivers, or only sparse
chambers, the next level is the reference. On a categorical axis the levels are taken in the sort order of
their labels. The table is written there too; only the figure needs a numeric axis.

| Column | Meaning |
|---|---|
| `emission_scale`, `emission_scale_se` | `E_c` and its standard error |
| `is_reference` | 1 for the reference level (`E = 1` by construction, no standard error) |
| `emission_differs_from_reference` | 1 when `E_c` lies more than `_EMISSION_DIFFERS_SE` standard errors from 1 |
| `emission_scale_pinned` | 1 when `E_c` is at its `_EMISSION_SCALE_MIN`–`_EMISSION_SCALE_MAX` bound. Not a measurement |
| `reference_level` | The level that `E` is measured against |
| `n_cells` | The level's receiver cell-frames in the joint fit (at most `_JOINT_MAX_CELLS_PER_LEVEL`) |
| `n_levels` | How many levels the joint fit held |
| `baseline_growth` | `g0_c`, free per level |
| `screening_length_um`, `screening_length_se`, `amplitude`, `half_saturation` | The **shared** parameters, and the standard error of ℓ_s |
| `r_squared` | R² of the joint fit |
| `r_squared_uniform_emission` | R² of the null fit, with every `E_c` = 1 |
| `delta_r_squared` | The difference between the two: how much variation in emission explains |
| `r_squared_free_amplitude` | R² of the rival fit: emission uniform, amplitude free per level |
| `emission_confounded_by_amplitude` | 1 when `E_c` is not evidence about emission (*Why `E_c` usually cannot be read as emission*) |
| `joint_status` | `ok`, `amplitude_negative`, `low_r2`, `screening_length_pinned_low`, `screening_length_pinned_high`, `unidentified_se`, `single_level`, `refine_failed` or `no_fit` |
| `joint_identifiable` | 1 only when `joint_status` is `ok` |

**How to read it**

1. **`joint_status` first.** `single_level` means that only one level had enough receivers, and there is nothing
   to compare. `amplitude_negative` means that more field went with *less* growth. That is not cross-feeding, and
   the fit is refused whatever its R².
2. **`emission_confounded_by_amplitude` second.** It is the flag most often set.
3. **`delta_r_squared` before any single `E_c`.** The null is the same model with every `E_c` fixed at 1. A
   value near 0 means that emission is flat across the levels, whatever each `E_c` looks like.
4. **Then `E_c`,** only where `emission_differs_from_reference` is 1 and `emission_scale_pinned` is 0. A
   difference from 1 does not make the size precise: read the standard error beside it.
5. **Do not use the standard errors for inference.** They and R² treat cell-frames as independent, and cells that
   share a chamber are not ([[Analysis Growth Significance]]).

**Where else to read it.** The Interaction Model tab of [[Command explore]] shows the table with a `verdict` column
in words, and draws refused fits dashed. [[Command growth-database]] holds it as `interaction_model_emission`.
Its view `v_emission_across_dates` averages only usable rows, and gives `n_usable` beside `n_rows`.

#### Why `E_c` usually cannot be read as emission

The fit **assumes** that A is the same at every level. If the drug also lowers the *receiver's* growth ceiling,
that change lands in `E_c`. Letting both vary would bring back the confound that the joint fit removes.
(`g0_c` is free per level for the same reason: a fall in the receiver's own baseline must not read as emission.)

The stage therefore also fits a rival, with uniform emission and an amplitude `A_c` free per level. Both fits add
the same number of parameters to the same null, and their gains compare directly.
`emission_confounded_by_amplitude` is 1 in any of these cases:

- the rival wins back at least `_EMISSION_RIVAL_TOL` of the emission model's gain over the null;
- the emission model gains nothing over the null;
- the null or the rival fit failed.

> **Do not report a dose-dependent emission from a confounded fit.** Two mechanisms then explain the same
> variation, and the data cannot choose between them. Separating them needs another design: a monoculture of the
> receiver at each dose, or a receiver strain whose own growth the dose does not change.

### The length cross-check

`interaction_model_length_cross_check.csv` and `interaction_model_length_cross_check.png` put ℓ_s beside the peak
radius of [[Analysis Radius Correlation]]. **The comparison describes the data. It does not validate ℓ_s.** The
two are different quantities: the peak radius rises more slowly than ℓ_s, and it shifts with the size of the
single-strain patches.

On simulated chambers with a known ℓ_s, the two agreed within a factor of two in 81–86% of cases at ℓ_s of
2–4 µm, and in 69% at 8 µm. Agreement is therefore common whatever the true ℓ_s.

| Column | Meaning |
|---|---|
| level column (`cm_concentration`, or the bound factor's short name) | The level, taken from whichever of the two stages supplied it |
| `screening_length_um`, `screening_length_se` | This stage's ℓ_s and its standard error |
| `peak_radius_microns` | The radius of the most positive annulus correlation. Blank when the group has no positive peak (`peak_status` on [[Analysis Radius Correlation]]) |
| `model_identifiable`, `model_fit_status`, `model_r_squared` | This stage's `identifiable`, `fit_status` and `r_squared` |
| `length_ratio_screening_over_peak` | ℓ_s divided by the peak radius |
| `peak_comparable` | 1 only when the model's fit is identifiable and the group has a peak |
| `agree_with_peak_within_2x` | 1 when the ratio lies between 0.5 and 2. Blank when `peak_comparable` is 0 |

1. **`peak_comparable` 0 means there is nothing to compare.** The row is kept, its agreement is blank, and its
   point is hollow.
2. **A group that only one stage produced is kept too**, with its level. For example, this stage skips a level
   with too few receivers, while the radius analysis still has a row for it.
3. **The factor of two is a coarse bar.** Both lengths are orders of magnitude from different models of the same
   cells.

The peak radius comes from the radius analysis' range table (`*_interaction_range*.csv`):

```
whole_chamber/radius_analysis/[<split>/]<prefix>_interaction_range_whole_chamber[_<split>].csv
```

This stage reads the table under any prefix. If a folder holds two, because the radius analysis has not run
since `growth_radius_analysis.output_prefix` changed, the stage reads the first in alphabetical order. Without a
range table the stage logs a skip and writes no cross-check. Run `growth_radius_analysis` first to get one.

The figure has a length on both axes, and is drawn on a categorical grouping axis too.

### Splits

Each split is fitted **separately**, into `interaction_model/<split>/`. Splits are sequential switches of medium:
never pool them. Every file carries the scope and the split in its name
(`interaction_model_summary_whole_chamber_starved.csv`). An experiment without splits has no split folder and no
split ending, and its names keep `_whole_chamber`.

The stage writes the whole chamber only, because every donor counts.

### Which splits a re-run redoes

A split whose outputs are current is kept, and only the others are fitted again. The log says which, and why:

- `Skipping interaction model, split 'starved' — complete`
- `Running interaction model, split 'starveddrug' — inputs changed`

The stage message counts the kept splits (`1 of 2 split(s) unchanged since the last run, outputs kept`), and
`details.splits_reused` names them. The message and the report cover a kept split as they did in the run that
fitted it.

Each split's `_job.json` records what its files were made from. The split is redone when a file it lists is gone,
or when any of this differs:

| What | When it changes |
|---|---|
| The split's own tables | A position's `_updated.csv` was rewritten (by name, size and modification time), appeared or went. The same holds for the split's range table from `growth_radius_analysis` |
| The positions | Another `positions.selected`, or a position with new tracking output |
| The levels | A position moved to another level, or the fits are grouped by another column of the sample sheet |
| What was left out | `growth_analysis.min_cells_per_frame`, `growth_analysis.excluded_positions` or its reasons, `analysis.factors.dose_splits`, or a chamber of **this** split that crossed the cell count |
| The chamber | The chamber depth, or a crop or stabilisation rectangle that moves the opening or the crop's height |
| The other settings | `frame_stride`, the ℓ_s search window, the pixel size, the channels |
| The figures' look | A strain's colour or name, or a chamber's shown name |

These splits are redone too:

- a split in which a position or the range table could not be read last time;
- a split with nothing to fit (one strain alone, or too few cells), because it leaves no record;
- every split under `--test` and `--force`. Use `--force` after changing the code that writes these files.

A change to another split's rows in the sample-wide tables does not redo this one. `verify` reads the same record,
and calls stale the splits that a re-run would redo.

### Re-running: superseded files are removed

Each run clears this stage's own earlier files from a split's folder, then writes the new set. Otherwise a
changed name (`…_vs_cm.png` to `…_vs_antibiotic.png`, after another factor was bound) would leave an old figure
beside the current one.

Only this stage's own files are cleared: a file you put in the directory yourself is left alone. The clear starts
only once the run has something to write, so a run that produces nothing never deletes a previous good one.

### Exit codes

| Case | Exit code | What the stage says |
|---|---|---|
| No position holds two co-cultured channels, in any split | 0 | A skip with no output. An experiment with one strain per position is a skip too, because donors are summed within one position |
| Co-cultured positions, but no level with enough receivers in any split | 1 | Which splits had too little data |
| A position's lineage table cannot be read | 1 | The position is missing from that split's fits. The log, the message and `details.failed_positions_by_split` name it, and the split writes no `_job.json` |
| `positions.selected` names no tracked position | 1 | The selection, and no output |
| Only some positions have a level in the sample sheet | 1 | Which positions lack one. Add it to the sample sheet and run again |

### Config

Set these in the webapp's interaction-model settings (*Frame stride*, *Screening length range*; the colour preset
is under *Cell types*), or in the `interaction_model` section of the config file:

| Key | Default | Effect |
|---|---|---|
| `interaction_model.screening_length_min_um` | `1.0` | Lower end of the ℓ_s scan, µm |
| `interaction_model.screening_length_max_um` | `50.0` | Upper end of the ℓ_s scan, µm. It also sets r_max, the reach of the donor sum: `_NEIGHBOUR_DISTANCE_FACTOR` × this value (150 µm by default) |
| `interaction_model.frame_stride` | `10` | Only frames whose number is a multiple of this value are used, for donors and receivers alike. `1` = every frame, and lower values are read as 1. A smaller stride gives each fit more cell-frames and takes longer |
| `interaction_model.expt_config` | blank | Colour and label preset of the figures: which channel carries which cell type (`ProtAux`, `AuxProt`, `AuxAux`, `AuxAuxSwapped`). Blank: `general.experiment_type`, then the sample sheet. A value that contradicts the sample sheet is used, with a warning in the log. No table changes |

The refine step may move ℓ_s from `_REFINE_LOWER_MULT` × the lower end to `_REFINE_UPPER_MULT` × the upper end. An
ℓ_s at either end of that box is *pinned*. If many groups are pinned high, raise the upper end. Each fit then sums
more donors and takes longer.

A lower end below `_SCREENING_LENGTH_FLOOR_UM`, zero and negative values included, is read as that floor. An upper end
that is not above the lower one is read as `_SCREENING_LENGTH_MAX_FALLBACK_MULT` × the lower end.

### Narrowing the stage to some positions

`positions.selected` picks the tracked positions the stage reads, and `--positions` sets it for one run. Every table
and figure in `whole_chamber/interaction_model/` is then rebuilt from those positions alone. A later run over every
position replaces them.

- When the selection leaves a tracked position out, the stage message says *Narrowed by positions.selected
  (--positions) to …* and `details.positions_selected` lists the positions read.
- Each split's `_job.json` records the selection. `verify` and `friendchip status` call the output stale under a
  config that selects other positions.
- A selection that names every tracked position records nothing.
- A selected position with no lineage rows in any split is named in the message and in
  `details.positions_without_data`.
- `--test` reads the first `_TEST_MAX_POSITIONS` of the selected positions.

## Edge cases

### Output from an older FriendChip version

| What you have | What to know |
|---|---|
| A column called `lambda_microns` | The old name of ℓ_s, in µm. It is not a growth rate |
| A summary without `saturation_status`, `delta_r2_field_beyond_depth` or `ell_s_support` | `verify` calls it stale until the stage is run again |
| An ℓ_s from a version that counted only the `_MAX_DONORS_PER_CELL` nearest donors | It was biased **upward** where donors are dense and ℓ_s is long. Run the stage again. `field_share_beyond_256_donors` says how much of the field that version left out |
| A cross-check table with columns for the correlation length ξ | ξ is retired. The columns go when the stage runs again |
| A copy of the stage's folder directly under `Growth_rates_analysis/` | No stage reads it, nor do the warehouse and the `explore` notebook. Run the stage again |
| Records from before an upgrade | Each split is redone once |
