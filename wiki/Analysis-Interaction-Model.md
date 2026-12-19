# Analysis: Interaction Model (screened-diffusion cross-feeding)

**Stage:** `interaction_model` · **Env:** `bioio` · **Output:** `Growth_rates_analysis/whole_chamber/interaction_model/`

A **mechanistic** model of cross-feeding. Where [[Analysis Radius Correlation]] reads a **peak
radius** off an empirical correlation profile, this analysis fits a **screening length ℓ_s** from a
*physical diffusion model* — the model-based counterpart to that stage's model-free length.

**ℓ_s is half of the headline amount × distance readout**, with the annulus sweep
of [[Analysis Radius Correlation]]: every partner is counted, weighted by its distance. The
interface scopes of [[Analysis Growth Analysis]] are a partner-rich subset of cells, not a distance
result.

## What you do with it

You have a co-culture and want a mechanistic reach for the partner's influence: how far a compound
released by the cells of one strain would spread before it is used up (the screening length ℓ_s,
in µm), and how a cell's growth depends on how much of it arrives.

- Run the `interaction_model` stage after `growth_radius_analysis`, as `reanalyse` does, so the
  length cross-check has the radius analysis' range table to read (*The length cross-check*, under
  Reference).
- In `interaction_model_summary.csv`, read `identifiable` and `fit_status` first, then
  `saturation_status` and `ell_s_support`, and only then ℓ_s, A and g0.
- To ask whether donor emission changes with dose, read `interaction_model_emission_scaling.csv`:
  `joint_status`, then `emission_confounded_by_amplitude`, then `delta_r_squared`, and only then
  `emission_scale`.
- Read ℓ_s as a length in µm, never as the growth rate λ (*ℓ_s is not λ*, under Reference).

## Reading the figures

The figures are written into `whole_chamber/interaction_model/[<split>/]`, each name ending
`_whole_chamber[_<split>]` before its extension. The `_vs_<axis>` figures need a numeric grouping
axis.

| Figure | What it shows | How to read it |
|---|---|---|
| `interaction_model_screening_length_vs_<axis>.png` | ℓ_s ± SE against the level, both channels | Faded markers are fits that are not identifiable; a hollow, unconnected point is a weakly identified length (`ell_s_support = weak`). The bar is the precision of the fit only, not the error between chambers |
| `interaction_model_params_vs_<axis>.png` | The fitted parameters against the level, scaled to the identifiable fits only | A panel with no usable fit draws nothing and says so, with the count of refused points |
| `interaction_model_monod_<channel>.png` | The binned growth against the field, with the fitted Monod curves | A curve drawn dashed and faded, `(fit not identifiable)` in the legend, is not a measurement; the binned data points stay readable |
| `interaction_model_emission_scaling_vs_<axis>.png` | `E_c`, donor emission at each level relative to the reference level, each line labelled with the strain that receives it | A channel is drawn as evidence only when `joint_identifiable` is 1 and the row is not confounded. The dashed line is E = 1, the reference level; with every fit refused it is all the panel draws |
| `interaction_model_length_cross_check.png` | ℓ_s against the peak radius of [[Analysis Radius Correlation]] on a 1:1 plot | A description of the arrangement, not a check: agreement does not validate ℓ_s. A hollow point has nothing to compare |

What a refused fit leaves off a figure's axis is counted on the figure, never dropped silently.

## How to interpret

1. **Check `identifiable` / `fit_status` before anything else.** A flat field (growth that does not change with it) gives no
   identifiable ℓ_s — the optimiser rails ℓ_s to a grid bound and R² ≈ 0. Such fits are reported for
   transparency but are **not measurements**. Only treat `identifiable=1`, `fit_status=ok` fits as real.
   Both figures carry the flag: the ℓ_s-vs-dose plot
   (`interaction_model_screening_length_vs_<axis>.png`, both channels, ± SE) fades their markers, the
   `interaction_model_params_vs_<axis>.png` panels are SCALED to the identifiable fits only (so an
   unidentifiable A of, say, 11 021 h⁻¹ cannot own the axis and flatten the real dose response onto
   zero). A panel in which **no** fit is usable (amplitude and K_m: not identifiable, or A and K_m
   not separable in the linear regime) draws nothing and says so, with the count of refused points,
   rather than drawing them hollow at their own scale. The emission-scaling
   figure does the same when no series is evidence. The stored values stay in the table. The
   `interaction_model_monod_<channel>.png` curves are drawn **dashed and faded** with
   `(fit not identifiable)` in the legend, so an `identifiable=0` fit is never shown as a confident
   Monod curve. The binned data points are unaffected and stay fully readable.
   The ℓ_s-vs-dose plot, the emission-scaling plot and the Monod plots are scaled the same way, and
   what a refused fit leaves off the axis is counted on the figure (*N not-identifiable point(s) off
   scale*), never dropped silently; a figure with no identifiable fit still draws and says so.
   Then read **`saturation_status`**: `saturation_unconstrained` means A and K_m are not
   measurements (read A/K_m), though ℓ_s stands; `saturation_degenerate` (a negative amplitude, or K_m
   far below the field) means there is no uptake curve to read. `delta_r2_field_beyond_depth` is a flag to look at,
   not a verdict. `ell_s_support = weak` says the profile of the fit over ℓ_s is nearly flat, so the fit cannot
   tell that length from a field that is flat across the chamber: read it as weakly identified, not as a
   screening length.
   A panel's "no usable value" names each cause its points have: `not identifiable`, or
   `A, K_m not separable` (the Monod fit is linear or degenerate, so amplitude and half-saturation
   trade off). The ℓ_s error bar is the fit's precision with cell-frames taken as independent; the
   spread between chambers is much larger (*What the standard error of ℓ_s covers*).
   The emission-scaling figure is one joint fit across the levels, sharing ℓ_s, A and K_m, with
   each level's emission `E_c` its own.
2. **ℓ_s = mechanistic interaction range.** A small ℓ_s means the metabolite is consumed quickly
   (short range); a large ℓ_s means it spreads far. The comparison against the model-free lengths
   from [[Analysis Radius Correlation]] is **done for you** — see *The length cross-check* below.
3. **A vs g0.** A large A relative to g0 means cross-feeding is a big contributor to growth; A ≈ 0 means
   no detectable benefit. A is the most growth the field can add: the Monod curve rises from g0
   towards g0 + A (the *Amplitude A* panel of `interaction_model_params_vs_<axis>.png`). The
   Monod figure's x-axis, *Field Σ K₀(d/ℓ_s)*, is the field the model predicts at each receiver,
   summed over its donors, in arbitrary units.
4. **Per (channel, dose).** You're asking which strain is the *receiver* and how the interaction changes
   with drug dose.

> **Realistic outcome.** Where the medium already supplies what the receiver needs, most fits can
> flag `low_r2` — i.e. **no identifiable interaction length exists at single-cell resolution**. That is an honest
> negative result, not a failure of the analysis. The identifiability flags exist precisely so a
> non-result isn't misread as a measured ℓ_s.

## Next step

- For the model-free peak radius and the partner↔growth correlation profiles, see
  [[Analysis Radius Correlation]].
- The model has no depth term: for growth against depth itself, see [[Analysis Chamber Depth]].
- To read the same tables with a plain-English verdict, open the Interaction Model tab of
  [[Command explore]]; to compare across dates, see [[Command growth-database]].
- For why replication across experiments is what carries inference, see
  [[Analysis Growth Significance]].

## Background

### What question it answers

*If a compound released by the cells of one strain spreads by diffusion and is taken up on the
way, how far does it reach before it is used up, and how does a cell's growth depend on how much
of it arrives?* The stage answers with one fitted **screening length ℓ_s** per (receiver channel,
level), the reach of that compound, plus a saturating growth response to the predicted amount.
The joint across-dose fit asks a second question of the same model: does donor emission differ
between levels of the grouping factor?

### Where the method comes from

The model is FriendChip's own, assembled from textbook pieces; no single paper fits it in this
form.

| Piece | Origin |
|---|---|
| A diffusing compound with first-order uptake (screened diffusion, the modified Helmholtz equation ∇²c − c/ℓ_s² = −source); in two dimensions its steady state around a point source is the modified Bessel function K₀(d/ℓ_s) | standard mathematics of the steady-state diffusion equation with a decay term |
| A saturating (hyperbolic) growth response g₀ + A·f/(K_m + f) | Monod-form saturation, after Monod (1949), *Annu. Rev. Microbiol.* |
| The idea that the reach of a cell's influence is set by uptake against diffusion | Dal Co et al. (2020), *Nat. Ecol. Evol.*, whose reaction-diffusion model ties the interaction range to the ratio of uptake to diffusion |

The input to the Monod form is a dimensionless field sum, not a measured concentration, and the
code estimates neither a diffusion constant nor an uptake rate: ℓ_s stands for √(D/k) without
separating D from k.

### Why it is used here

[[Analysis Radius Correlation]] reads a length off a correlation profile, which describes how the
strains are arranged but carries no mechanism. Here every donor counts, weighted by a kernel that
falls with distance, so a cell surrounded by many distant donors and one with a few close ones can
receive the same field, as diffusion would make them. The fit is per receiver channel, so it
assumes no direction between the strains: each channel's growth is fitted against the other
channel's field. The identifiability checks (`fit_status`, `saturation_status`, `ell_s_support`)
exist because the per-cell signal is weak, and a flat field must read as no measurement rather
than as a length.

### The mathematics

**Notation**, for one receiver cell-frame *i* of the fitted channel:

- j = a donor: a cell of the other channel in the same position and frame. Every such centroid in
  the lineage table counts, whether or not that donor has a growth rate.
- dᵢⱼ = the centroid distance in µm (pixels × `growth_analysis.pixel_size_um`).
- gᵢ = the receiver's `growth_rate_sliding_window` (h⁻¹); only receivers with a finite rate and at
  least one donor within r_max are fitted.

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

Diagnostics beside fit_status (they change no fitted value)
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

The fit's tools and fixed numbers, what the standard error of ℓ_s covers and how far the donor
sum reaches are under Reference (*The fit in detail*).

### What it cannot tell you

- **Whether the chamber matches the model.** The field is the free-space steady state in two
  dimensions: no walls, no opening that flushes the compound out, and donors and receivers paired
  in the same frame. The model has no depth term; `delta_r2_field_beyond_depth` says how much the
  field adds beyond depth, and [[Analysis Chamber Depth]] measures depth itself.
- **D and k, or a concentration.** ℓ_s is one length; the field is in arbitrary units.
- **Emission per donor**, unless the refit says so: the base field assumes every donor emits the
  same amount (*The emission-sensitivity term*), and the joint fit's `E_c` is usually confounded
  with the receiver's own ceiling (*Why `E_c` usually cannot be read as emission*).
- **Between-chamber uncertainty.** Every SE and R² here treats cell-frames as independent
  (*The fit in detail*, under Reference).
- **That a length validates another.** ℓ_s beside the peak radius is a description, not a
  check (*The length cross-check*).

## Reference

### ℓ_s is not λ

> **ℓ_s is not λ.** In FriendChip **λ is a growth rate**, h⁻¹ (the Greulich fit in
> [[Analysis Growth Model]] reports ρ = λ₀\*/λ₀, dimensionless). **ℓ_s** (this page) is the physical
> screening length √(D/k), in µm. Output from an older FriendChip version calls it
> `lambda_microns`, a name it then shared with the radius analysis' since-retired correlation
> length ξ, which invites reading the two as one measurement.

### The fit in detail

The fits use SciPy (`curve_fit` for least squares, `k0` for the Bessel function). The
`_MIN_DISTANCE_UM` floor is about one cell width: K₀ diverges at zero, and the floor changes the
field only for a donor centroid closer than that. `r_max` is explained under *Every donor in range counts* below. One
emission scale shared by every donor of a level cannot be seen by that level's own fit, because
`A·E·f/(K_m + E·f) ≡ A·f/(K_m/E + f)`: that is why the emission-sensitivity refit reweights donors
within a level and the joint fit shares the saturation curve across levels (see *The
emission-sensitivity term* and *The joint across-dose emission fit*).

The model's fixed numbers are module constants, checked against the code; the text names them:

| Constant | Value |
|---|---|
| `friendchip.runners.interaction_model._MIN_DISTANCE_UM` | 1.0 µm (the donor distance floor) |
| `friendchip.runners.interaction_model._NEIGHBOUR_DISTANCE_FACTOR` | 3.0 (× `screening_length_max_um`: r_max) |
| `friendchip.runners.interaction_model._MAX_DONORS_PER_CELL` | 256 (donors; the older cap, now only reported) |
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

**What the standard error of ℓ_s covers.** It comes from the fit and treats cell-frames as
independent. Measured on 8 experiments, it matches the spread between random subsamples (seed SD
over SE, median 0.89), but it does not cover differences between chambers: leaving one chamber out
at a time gave an error about 10 times larger (median 9.6; 16 of 17 groups above 2), about the size
of the scatter across dates. Read it as the fit's precision, not as the error of ℓ_s. The
ℓ_s-vs-level and ℓ_s cross-check figures say so on their foot: "Error bars: fit precision only,
not chamber-to-chamber spread."

**Every donor in range counts.** The field sums every donor within
`r_max` (`_NEIGHBOUR_DISTANCE_FACTOR` × the largest ℓ_s scanned) in the receiver's position and
frame. Counting only the `_MAX_DONORS_PER_CELL` nearest donors (as an older FriendChip version did) biases ℓ_s **upward** when donors are dense and ℓ_s long: on planted
chambers (60 × 48 µm, donor fraction 0.8) such a fit read ×1.42 / 3.4 / 6.3 the planted ℓ_s of
8 / 12 / 16 µm, and the full sum reads ×1.01 / 0.96 / 1.09. The distances are collected for the receivers the
fit actually samples (at most `_MAX_FIT_CELLS` per group, see *Notes*); a fit takes
about twice as long as with the cap and ~3 GB at peak. `field_share_beyond_256_donors` reports, at the fitted ℓ_s,
the share of the field the `_MAX_DONORS_PER_CELL`-donor cap would drop. On real data most groups barely move
(in one example, ℓ_s 2.81 / 6.89 / 7.43 → 2.76 / 5.56 / 7.21 µm), but a group
whose best fit is a long, chamber-wide field can move a lot: in one example 5.8 → 47 µm
(R² 0.063 → 0.089), where 51% of that field lies beyond the 256 nearest donors.

### What it reports

Files, in `whole_chamber/interaction_model/[<split>/]`, each name except `_job.json` ending
`_whole_chamber[_<split>]` before its extension (see *Splits*):

| File | Written when |
|---|---|
| `interaction_model_summary.csv` | always: one row per (channel, level), the table below |
| `interaction_model_screening_length_vs_<axis>.png` | a numeric grouping axis (`<axis>` is the bound factor's slug) |
| `interaction_model_params_vs_<axis>.png` | a numeric grouping axis |
| `interaction_model_monod_<channel>.png` | one per channel with at least one fit |
| `interaction_model_emission_scaling.csv` | the joint across-dose fit ran (see below) |
| `interaction_model_emission_scaling_vs_<axis>.png` | that, on a numeric grouping axis |
| `interaction_model_length_cross_check.csv`, `.png` | the split has a radius range table (see *The length cross-check*) |
| `_job.json` | always: the record of this run's files and settings that `verify` reads |

Every table this stage writes names its level column after the bound factor: `cm_concentration`
on the default `Cm` axis (or with nothing bound), the factor's slug otherwise (`medium`, …),
`pooled` on a pooled run. No written table has a column called `level`.

| Quantity | Meaning |
|---|---|
| **ℓ_s (+SE)** | the fitted interaction length |
| g0 | baseline (field-free) growth |
| A | amplitude of the growth response to the field |
| Km | half-saturation field level |
| R² | fit quality |
| converged (0/1) | 1 when the 4-parameter refine converged; 0 on a `no_fit` row, and when the refine failed and the row reports the grid scan's best ℓ_s instead. A grid-fallback row has no standard error, so it is never `identifiable`: its `fit_status` is the first failing check, or `unidentified_se` |
| **identifiable** (0/1) | whether the fit is a real measurement |
| **n_cells**, **n_positions** | the receiver cell-frames the fit used, and the chambers **those cells came from** |
| n_positions_requested | the receiver chambers the group started with, before donor pairing |
| n_positions_excluded_no_donors | chambers whose receivers all lost their donors (no donor within `r_max`, or no finite receiver growth) |
| n_positions_excluded_subsample | chambers dropped by the `_MAX_FIT_CELLS`-receiver subsample (each (channel, level) group draws its own cells, seeded from the channel name and level label, so a chamber removed from one group moves no other group's draw; the draw is made over the cells sorted by position, channel, frame and centroid, never in the order the lineage tables list them, so re-tracking the same masks draws the same cells) |
| **fit_status** | `ok` / `low_r2` / `screening_length_pinned_low` / `screening_length_pinned_high` / `unidentified_se` / `no_fit`. The checks run in this order, and the first that fails names the row: `no_fit` = no finite ℓ_s or R²; `low_r2` = R² below `_MIN_FIT_R2`; then the two pinned cuts; `unidentified_se` = the standard error on ℓ_s is missing or at least as large as ℓ_s. Pinned low = within `_LAMBDA_BOUND_TOL` of the fit range on a log scale; pinned high = within `_LAMBDA_BOUND_TOL` of the linear range (the values with the default window are under *The mathematics*). `ok` means the estimate is not at a bound, nothing more |
| **saturation_status** | beside `fit_status`, never part of it: `saturation_degenerate` when the amplitude is negative or K_m is at or below `_SATURATION_DEGENERATE_RATIO` × the 5th percentile of the field (`half_saturation_over_field_p5`; the Monod term is saturated for every receiver, so A is collinear with the baseline), else `saturation_unconstrained` when K_m is more than `_SATURATION_UNCONSTRAINED_RATIO` times the 95th percentile of the field the fit's receivers see (`half_saturation_over_field_p95`), else `ok`; `no_fit` when there is no fit to judge. The term is then linear and only **A/K_m** (`amplitude_over_half_saturation`) is identified, not A or K_m alone; ℓ_s is still identified, so `fit_status` and `identifiable` do not move. The raw A and K_m stay in the table, and the kinetics panels and the Monod legend do not present them as measurements. The measured ratios are gapped (at most 10.3, or at least 1.4e4), so the cut value does not matter. A degenerate row has no A or K_m to read either; the same panels refuse it, and its legend says "degenerate Monod" |
| delta_r2_field_beyond_depth | ADVISORY, gates nothing: R² of growth ~ field + depth minus growth ~ depth (linear, on the fit's own receivers, depth from the true opening). The model has no depth term; a value near 0 says the field adds nothing beyond where in the chamber the cell sits. NaN where the depth cannot be resolved |
| delta_r2_ell_s_vs_100um | ADVISORY, gates nothing: the R² the fit loses when ℓ_s is sent to `_ELL_S_REFERENCE_UM` µm (a field that is flat across the 60 µm chamber), both evaluated by the runner's own inner Monod fit on the fit's own receivers. NaN where there is no finite ℓ_s |
| **ell_s_support** | beside `fit_status`, never part of it: `weak` when `delta_r2_ell_s_vs_100um` is below `_ELL_S_WEAK_DELTA_R2` (the profile is nearly flat, so the printed length is weakly identified even when its iid interval is bounded), else `ok`; `no_fit` when there is no finite ℓ_s. A weak row stays in the table and the ℓ_s figure draws it hollow and unconnected, labelled "flat profile: length weakly identified". It is a statement about the screening length only. Measured on 11 fits in a drug split: the five printing 39-64 µm lose 0.0002-0.0020, the six under ~15 µm lose 0.009-0.154. `fit_status`, `identifiable`, `saturation_status` and every fitted value do not move |
| field_share_beyond_256_donors | the share of the field (at the fitted ℓ_s, uniform emission) that a cap on the `_MAX_DONORS_PER_CELL` nearest donors (an older FriendChip version's) drops; where it is large, an ℓ_s from that version was biased |
| **emission_beta** (+SE) | do *suppressed* donors emit more? See below |
| screening_length_weighted, r_squared_weighted | ℓ_s and fit quality of the emission-weighted refit |
| **emission_status** | `ok` / `beta_unresolved` / `beta_pinned` / `no_variation` / `refine_failed` / `not_fitted` |

A record from an older FriendChip version without the `saturation_status`,
`delta_r2_field_beyond_depth` and `ell_s_support` columns reads stale in `verify` until the stage
is re-run.

**A chamber too sparse to be a replicate is not a receiver population**: a position ×
channel whose `cells_per_frame_median` in the whole chamber's `growth_data.csv` (that split's row) is
below `growth_analysis.min_cells_per_frame` (default 20, `0` = off) leaves that channel's per-level
fit and the joint across-dose fit as receivers, before the subsample. Its cells stay **donors** to the
other channel in the same chamber — the field is physics in that chamber. It is named in the log, the
stage message and `details.sparse_excluded`; a level whose only receivers are sparse is skipped with a
log line. Measured on one experiment's drug split: one chamber's 2 mCherry cells per frame were 147 of
72,194 dose-0 receiver cell-frames (0.2%) but grew at 0.35 h⁻¹ against 0.005; on the same 20,000-cell
draw they carried half to three quarters of the fit's R² (0.0061 → 0.0028 without them over four
draws), the baseline level of the joint fit. The threshold is recorded in each split's `_job.json`
(*Which splits a re-run redoes*, below).
With no `growth_data.csv` the gate cannot run, and `details.sparse_gate_notes` says so.

Where the coupled gate is armed (a prototroph + auxotroph pair in a declared dose split) a pair with either strain below the threshold leaves the chamber whole: unlike a lone sparse strain it does not stay a donor, because the chamber is not a replicate of the co-culture at all and a donor's growth enters every donor's standardisation. Named in `details.coupled_excluded`, the stage message and the foot of each figure; each split's `_job.json` covers which positions it took, so a change in them redoes the split ([[Analysis Growth Analysis]] → *A pair leaves together*).

A position the user **declared excluded** (`growth_analysis.excluded_positions`, with its reason) leaves as a receiver of **both** channels. Unlike a lone sparse strain it does not stay a donor either: every donor's growth enters the within-group standardisation of every donor's suppression score (the emission term below), so a chamber kept as a donor would still move the emission fit of every other chamber. The whole chamber leaves every fit. Named with its reason in `details.declared_excluded`, on every figure, and in each split's `_job.json` ([[Analysis Growth Analysis]] → *A position you exclude*).

#### The emission-sensitivity term

The base model assumes **every donor emits the same amount**. A slower-growing donor may emit
more or less than a fast one, and the uniform model cannot tell. The extension weights each donor by
`w = max(0, 1 + emission_beta × suppression)`, where suppression is the donor's growth rate
standardised within the group and negated — a slow donor scores positive.

- `emission_beta > 0` — slower donors emit more; `< 0` — they emit less.
- `emission_beta ≈ 0` — emission is uniform; the base model was adequate.
- Check `emission_status` first, exactly as with `fit_status`. `beta_unresolved` means the standard
  error swallows the estimate; `beta_pinned` means it hit the ±`_EMISSION_BETA_BOUND` bound. Neither is a measurement.

The refit is **additive**: ℓ_s, g0, A, Km and R² are the uniform fit and are never altered by it, so the
two are directly comparable.

> **Scope limit worth knowing.** Because each (channel, dose) group is fitted separately, only
> *donor-to-donor* variation within one dose is identifiable. A dose-level emission change is exactly
> degenerate with `Km` (`A·Ef/(Km+Ef) ≡ A·f/(Km/E+f)`), so this column cannot test "does the drug
> change emission". That question is answered by the **joint across-dose fit** below instead.

### The joint across-dose emission fit

`interaction_model_emission_scaling.csv` (+ `interaction_model_emission_scaling_vs_<axis>.png` on
a numeric dose axis, where `<axis>` is the bound factor's slug — `cm`, `antibiotic`, …) answers the one question no per-dose fit can: **does donor emission change with
dose?** Each `channel` row is the **receiver's** fit, so the figure titles it *Partner emission*
and labels each line with the strain that receives it ("Received by Auxotroph (mCherry)").

The degeneracy above is a property of fitting one dose at a time. It disappears the moment the
*saturation curve* is shared, so every level that had enough receivers for its own per-level fit
(see *Notes*) is fitted **at once**:

```
growth = g0_c + A · (E_c · field(ℓ_s)) / (Km + E_c · field(ℓ_s))
```

with **ℓ_s, A and Km common to every level** and only the emission scale `E_c` and baseline `g0_c`
free per level. One global scale is still un-anchored, so the **lowest level with enough receivers
is the reference** with `E ≡ 1`, and every other `E_c` reads as *emission relative to that reference
level*. A level whose receivers were too few, or all from sparse chambers, is not in the joint fit, so
when the lowest dose drops out the next one up becomes the reference; on a categorical axis the
levels are taken in sort order of their labels. Read `reference_level` rather than assuming it. Above 1, donors at
that level emit more than at the reference; below 1, less. Read it **in the receiver's fit**. Either
direction, or none, is a result, not a failure.

| Column | Meaning |
|---|---|
| **emission_scale** (+SE) | `E_c` — donor emission at this level ÷ at the reference level |
| **is_reference** | 1 for the reference level, the lowest one in the fit (`E = 1` by construction, no SE) |
| **emission_differs_from_reference** | 1 when the ±`_EMISSION_DIFFERS_SE` SE interval on `E_c` clears 1 |
| emission_scale_pinned | 1 when `E_c` hit the `_EMISSION_SCALE_MIN`–`_EMISSION_SCALE_MAX` bound — not a measurement |
| reference_level | which level `E` is measured against |
| n_cells | the receiver cell-frames of this level in the joint fit (at most `_JOINT_MAX_CELLS_PER_LEVEL`, see *Notes*) |
| n_levels | how many levels the joint fit held |
| baseline_growth | `g0_c`, free per level |
| screening_length_um (+SE), amplitude, half_saturation | the **shared** parameters |
| **r_squared** vs **r_squared_uniform_emission** | the fit, and its nested null with every `E_c` = 1 |
| **r_squared_free_amplitude** | the equal-parameter *rival* reading (see below) |
| **emission_confounded_by_amplitude** | 1 when the rival buys back at least **`_EMISSION_RIVAL_TOL`** of the model's gain over the uniform-emission null — `E_c` is then not evidence about emission. Also 1 when letting emission vary buys nothing (no gain over the null), or when the null or the rival fit failed |
| delta_r_squared | how much letting emission vary buys. The honest headline number |
| **joint_status** | `ok` / `amplitude_negative` / `low_r2` / `screening_length_pinned_*` / `unidentified_se` / `single_level` / `refine_failed` / `no_fit` |
| joint_identifiable (0/1) | the joint fit's own gate: 1 only when `joint_status` is `ok`. The emission-scaling figure draws a channel as evidence only when this is 1 and the row is not confounded |

**How to read it**

1. **`joint_status` first**, same discipline as `fit_status`. `single_level` means only one level
   had enough receivers for a fit, so there is nothing to compare against. `amplitude_negative` means the fit found *more*
   field going with *less* growth — whatever that is it is not cross-feeding, so it is refused
   regardless of R² (domain before fit quality).
2. **`emission_confounded_by_amplitude` second, and it is the one that usually bites.** See below.
3. **`delta_r_squared` before any individual `E_c`.** The free-emission model is nested in the
   uniform one, so this is a like-for-like "did the extra freedom explain anything". A `delta` near
   zero means emission is flat across doses whatever the individual `E_c` look like.
4. **Only then the per-level `E_c`,** and only where `emission_differs_from_reference = 1`. That
   column says the ±`_EMISSION_DIFFERS_SE` SE interval clears 1 — it does *not* say the magnitude is precise; read the
   SE beside it, and treat `emission_scale_pinned = 1` as no value at all.
5. **Read the SEs as relative, not as inference.** Both they and R² treat cell-frames as
   independent; cells sharing a chamber are not. See [[Analysis Growth Significance]] for why
   between-experiment replication is what carries inference here.

#### Why `E_c` usually cannot be read as emission

`A` is **shared by assumption** — it and `E_c` both scale the response (`A` the plateau, `E_c` the
onset), so freeing both would reintroduce the exact confound this fit exists to remove. If the drug
also lowers the *receiver's* growth ceiling, that lands in `E_c` instead. (`g0_c` is free precisely
for the same reason at the other end: when both strains are drug-sensitive, a shared
baseline would push the receiver's own decline into `E_c` and **invert** the result.)

So the runner fits the rival explicitly: emission uniform, `A_c` free per level. It adds the same
number of parameters to the same null, so the two gains over that null compare directly — and if the
rival buys back **≥ `_EMISSION_RIVAL_TOL`** of the same improvement, `emission_confounded_by_amplitude = 1` (it is also 1
when the emission model gains nothing over the null, or a comparison fit failed).

> **On one example experiment this refuses everything, and that is the result.** Across its six
> (channel × split) fits, five fail `joint_status` outright (four on a negative
> amplitude, one on R²) and **all six** are flagged confounded. The one clean fit is one
> receiver in the drug split: its `E_c` ≈ 0.01 is the
> lower bound of the `_EMISSION_SCALE_MIN`–`_EMISSION_SCALE_MAX` box, and a value within `_LAMBDA_BOUND_TOL` of a bound is flagged `emission_scale_pinned`,
> not a measurement: it is not a 100× drop in emission. The rival buys back **99% of
> the model's own improvement over the same null** (ΔR² 0.0125 vs 0.0126). Two mechanisms explaining
> the same variance equally well means the data does not discriminate between them, and the
> receiver's own per-dose amplitude spans 56× over those doses.
> **Do not report a dose-dependent emission number from such an experiment.** Separating the two needs a
> design change — a monoculture receiver arm, or a receiver strain whose own growth the dose does not
> change, which holds the receiver's ceiling fixed by construction.

This view is a per-level statistic, so it is written on a **categorical** grouping axis too (`E`
then reads against the reference *medium*, the first label in sort order that had enough receivers). Only the `_vs_<axis>.png` plot is dose-gated.

**Where else to read it.** The **Interaction Model** tab of [[Command explore]] renders the same
table with a plain-English `verdict` column and draws refused fits dashed, and
[[Command growth-database]] ingests it as `interaction_model_emission` with a
`v_emission_across_dates` view that averages **only usable rows** and reports `n_usable` beside
`n_rows`. Both *report* the runner's own flags and never re-derive the gate — a second
implementation of it in a reader is how a refused number comes to be believed.

### The length cross-check

This stage's **ℓ_s** and [[Analysis Radius Correlation]]'s model-free peak radius look like
independent routes to the same physical scale — one fits a screened-diffusion Green's function to cell positions, the
other reads a length off an empirical correlation profile — so it is worth putting them side by side.
Measured on planted chambers, they are **not** the same quantity: the peak radius
rises with ℓ_s sublinearly and is shifted by the single-strain patch scale, so the cross-check
describes the data; it does not validate ℓ_s.

The peak radius comes from the radius analysis' interaction-range table,
`whole_chamber/radius_analysis/[<split>/]<prefix>_interaction_range_whole_chamber[_<split>].csv`.
That table is an input here: `growth_radius_analysis` writes it, and this stage reads it and
never rewrites or removes it. The table is found by its name, whatever the prefix. Each radius run
removes from its split folder a range table written under another
`growth_radius_analysis.output_prefix` (or an older spelling without the scope and split), so after
one the folder holds only the current prefix's table. A folder the radius analysis has not
re-run since its prefix changed can still hold two, and this stage reads the first in
alphabetical order.

`interaction_model_length_cross_check.csv` and `interaction_model_length_cross_check.png` put them
side by side, ℓ_s against the peak radius on a 1:1 plot. (A second panel and its columns, ℓ_s
against the radius analysis' exponential correlation length ξ, went with ξ: it was comparable in
0 of 24 groups on one example experiment. An older run's table keeps those columns until this
stage runs again.)

| Column | Meaning |
|---|---|
| level column (`cm_concentration`, or the bound factor's slug) | the level the row describes, taken from whichever side supplied it (see rule 2) |
| `screening_length_um`, `screening_length_se` | this stage's ℓ_s |
| `peak_radius_microns` | the radius of the most positive partner↔growth annulus correlation; blank when the group has none (see [[Analysis Radius Correlation]], `peak_status`) |
| `model_identifiable`, `model_fit_status`, `model_r_squared` | this stage's quality gate (see above) and its R² |
| `length_ratio_screening_over_peak`, `peak_comparable`, `agree_with_peak_within_2x` | ℓ_s vs the peak radius; `peak_comparable` is 1 only when the model passed its gate and the group has a peak, the agreement blank otherwise |

Read it with three rules:

1. **The comparison is a description — not a check.** The peak radius needs no fit and exists
   wherever a profile has a positive one (a group with no positive peak has none, never a weighted
   mean or a constant). On one example experiment the peak was comparable in 3 groups, with **2 of 3
   agreeing within 2×** (ℓ_s 7.03 µm vs peak 11.7; 6.67 vs 9.1; and 3.26 vs 9.1 at ratio 0.36).
   **That agreement does not validate ℓ_s.** On planted chambers with a
   known ℓ_s the annulus peak rises with ℓ_s only sublinearly and is shifted by the size of the
   single-strain patches; within-2× agreement happens in 81–86% of cases at ℓ_s 2–4 µm (69% at
   8 µm) whatever the true value. Read it as a description of the arrangement, not as a check.
2. **A `0` in `peak_comparable` means there is nothing to compare** — the model refused its own
   fit, or the group has no peak. Agreement is deliberately blank there and the point is drawn hollow. A
   refused fit is a result; the row is kept, never dropped. The peak comparison is gated on the
   **model's** flag alone, because a peak carries no fit and so no fit quality. A group only *one*
   side produced — this stage skips a level for too few receiver cell-frames while the radius
   analysis, which runs independently, still has a range row for it — is kept too, and **names its
   level**: the two sides' labels are coalesced after the join, so an A1-only row is not an
   anonymous blank. Where both sides matched, the mechanistic spelling is the one shown.
3. **The bar is a factor of two**, not a percentage. These are order-of-magnitude length scales
   from different models on the same cells; three decimals would be suspicious. Even 2× does not
   discriminate: on planted chambers ℓ_s and the peak agree within 2× in 81–86% of cases at
   ℓ_s 2–4 µm and 69% at 8 µm whatever the true ℓ_s.
The view works on a **categorical** grouping axis too: both axes are lengths in µm, so it carries
no dose gate, unlike the ℓ_s-vs-dose plot.

It is written only when the range table exists for the split. `growth_radius_analysis` runs before
this stage in `reanalyse`, so a full run always has it; running `interaction_model` alone on an
experiment that never had a radius analysis logs a skip and writes nothing.

### Splits

A multi-split timelapse is analysed **separately per split**, into
`interaction_model/<split>/` subfolders, and each file carries the split token after its scope token
(`interaction_model_summary_whole_chamber_starved.csv`) — the one `<analysis>/<split>/<name>_<scope>_<split>.ext` layout every split-aware
analysis uses. The subdirectory keeps the analysis directory's name constant so a glob, a
verifier and the database can all name it without a wildcard; the suffix keeps a file
self-describing once it leaves that directory. An unsplit experiment drops only the split folder
and the split token; its names keep `_whole_chamber`.
Whole chamber only (every donor counts): the tree is `whole_chamber/<analysis>/`, every name carries `_whole_chamber` before the split (`interaction_model_summary_whole_chamber_starved.csv`), and a copy an older FriendChip version left at the `Growth_rates_analysis/` root is never read by the stages or the warehouse: re-run the stage. The `explore` notebook does not read it either.

Splits are sequential **media switches**, so never pool them.

### Which splits a re-run redoes

A split whose outputs are current is kept as it stands, and only the others are fitted again. The
joint across-dose fit is across the levels of one split, so no file here holds two splits. The log
says which, and why (`Skipping interaction model, split 'starved' — complete`,
`Running interaction model, split 'starveddrug' — inputs changed`), the stage's message counts them
(`1 of 2 split(s) unchanged since the last run, outputs kept`), and `details.splits_reused` names
them. The rest of the report covers a kept split too: its fits are counted, and the positions with
data and those the gates left out are named as in the run that fitted it.

Each split's directory holds a record, `_job.json`, of what its files were made from. The split is
redone when any of this differs, or when a file the record lists is gone:

| What | When it changes |
|---|---|
| The split's own tables | a position's `_updated.csv` was rewritten (by name, size and modification time), appeared or went; so too the interaction-range table of `growth_radius_analysis` for this split, which the ℓ_s cross-check reads |
| The positions | another `positions.selected`, or a position with new tracking output |
| The levels | a position moved to another level, or the fits are grouped by another column of the sample sheet |
| What the gates left out | `growth_analysis.min_cells_per_frame`, `growth_analysis.excluded_positions` or its reasons, `analysis.factors.dose_splits`, or a chamber of **this** split that crossed the cell count |
| The chamber | the chamber depth, or a crop or stabilisation rectangle that moves the opening or the crop's height (`delta_r2_field_beyond_depth` reads the depth) |
| The other settings | `frame_stride`, the ℓ_s search window, the pixel size, the channels |
| The figures' look | a strain's colour or name, a chamber's shown name |

A change to another split's rows in the sample-wide tables does not redo this one. A split is also
redone when a position or the interaction-range table could not be read in it last time, and once
after an upgrade from a FriendChip version that recorded less. A split with nothing to fit (one
strain alone, or too few cells) leaves no record, so it is read again every time. `--test` and
`--force` redo every split. Use `--force` after changing the code that writes these files.

**A position whose lineage table cannot be read is reported, never dropped quietly.** It is
missing from that split's fits; the log and the stage message name it,
`details.failed_positions_by_split` lists it per split, the split writes no `_job.json`, and the
stage returns rc=1, never the "no co-cultured position" skip. It is not also listed in
`details.positions_without_data`.

`verify` asks the same question of each split's record, so it calls stale exactly the splits a
re-run would redo, and output from an older FriendChip version until the stage has run once.

### Re-running: superseded files are removed

Each run clears its own previous output files from each split's directory it is about to write into,
then writes the new set. Without this, anything that changes an output *name* — the grouping
axis's slug (`…_vs_cm.png` → `…_vs_antibiotic.png`), a metric token, a split suffix — would leave
BOTH spellings on disk, the old one indistinguishable from the current result except by its
timestamp. `friendchip status` cannot see it: a verifier asks only whether the files it
expects are present, and has no opinion about extra ones.

Only this analysis's own file families are touched — a file you put in the directory yourself
is left alone — and the clear runs only once the run has something to write, so a run that
produces nothing never deletes a previous good one.

### Config

Set in the webapp's interaction-model settings (*Frame stride*, *Screening length range*; the colour
preset under *Cell types*) or in the `interaction_model` section of the config file:

| Key | Default | Effect |
|---|---|---|
| `interaction_model.screening_length_min_um` | `1.0` | Lower end of the ℓ_s scan, in µm |
| `interaction_model.screening_length_max_um` | `50.0` | Upper end of the ℓ_s scan, in µm. It also sets `r_max`, the donor radius of the field: `_NEIGHBOUR_DISTANCE_FACTOR` × this value (150 µm with the defaults) |
| `interaction_model.frame_stride` | `10` | Only frames whose absolute frame number is a multiple of N are used, for donors and receivers alike, so at `10` one frame in ten enters every fit; `1` = every frame. Values below 1 are read as 1. A smaller stride gives each fit more cell-frames to draw from and costs more time. It is in each split's `_job.json`, so changing it makes `verify` call the split stale until the stage is re-run |
| `interaction_model.expt_config` | blank | Colour/label preset of the figures: which channel carries which cell type (`ProtAux`, `AuxProt`, `AuxAux`, `AuxAuxSwapped`). Blank: `general.experiment_type`, then the sample sheet. A value that contradicts the sample sheet is used, with a warning in the log. Figures only: no table changes |

The scan is a `_SCREENING_GRID_POINTS`-point log-spaced grid between the two; the refine that follows may move ℓ_s from
`_REFINE_LOWER_MULT` × the lower end to `_REFINE_UPPER_MULT` × the upper end, and `fit_status` calls an ℓ_s that lands at either end of
that box *pinned* (see *What it reports*). If many groups are pinned high, raise the upper end; a
larger upper end also widens `r_max`, so each fit sums more donors and takes longer. A lower end below
`_SCREENING_LENGTH_FLOOR_UM` (zero and negative values included) is read as `_SCREENING_LENGTH_FLOOR_UM`, and an upper end not above the lower one as `_SCREENING_LENGTH_MAX_FALLBACK_MULT` times it.

### Notes

- **Fixed group sizes, no config key.** A (channel, level) group is fitted only with at least
  `_MIN_CELLS_FOR_FIT` receiver cell-frames (`_TEST_MIN_CELLS_FOR_FIT` under `--test`); a group with
  more than `_MAX_FIT_CELLS` is subsampled to `_MAX_FIT_CELLS` before the fit, and the joint
  across-dose fit subsamples again to `_JOINT_MAX_CELLS_PER_LEVEL` per level. Both draws depend on
  the cells alone (where and when each cell-frame is), not on the track ids, so a re-track of the
  same masks fits the same cells; `_job.json` records the method as `subsample_method`, and a record
  from an older method reads stale.
- **`--positions` narrows this stage.** `positions.selected` (which `--positions` sets for one run) picks the tracked positions it reads, and every pooled table and figure in `whole_chamber/interaction_model/` is rebuilt from those alone; a later run over every position replaces them. When the selection leaves a tracked position out, the stage message says *Narrowed by positions.selected (--positions) to …*, `details.positions_selected` lists the positions read, and each split's `_job.json` records them, so `verify` and `friendchip status` call the output of a narrowed run stale under a config selecting other positions, and a full run's output stale under the narrowed one. A selection naming every tracked position (as the one `bio2tiff` saves does) records nothing. A selected position with no lineage rows in any split is named in the message and in `details.positions_without_data`, whatever the outcome; a selection naming no tracked position stops the stage with exit code 1. `--test` then reads the first `_TEST_MAX_POSITIONS` of the selected positions.
- Reads the lineage CSV centroids (x, y, growth) directly; position-parallel; dose-grouped (fails fast
  on partial dose metadata).
- **Single-channel-safe:** `run()` returns rc=0 (skip, no output) when no **position** holds two
  co-cultured channels, so it never breaks a single-channel experiment in `reanalyse`. The question
  is asked per position because that is where the pairing happens — donors are summed within one
  position and frame — so an experiment mixing a GFP-only and an mCherry-only position has two
  channels and no donors anywhere, and is a skip, not a failure. A split that *does* hold co-cultured positions and simply has too little data is
  still a failure, and the message names which splits were which.
