"""Shared statistical fits whose SOLVER is part of the contract.

``_check_monotonic`` (the Greulich fit's monotonicity guard, also the radius
sweep's shape gate) lives here so neither runner imports the other. ``_fit_random_intercept`` lives here because a ``lbfgs``-pinned
mixed-effects fit
reports a between-group variance of exactly 0 on data that has one, and the same
defect shipped from two runners; ``partner_effect_adjusted``
is shared by ``growth_analysis`` and ``growth_time_analysis``. Import from the
package ``__init__``. Depends on numpy and ``scope.logger`` at import: the caller
builds the statsmodels model, so this module imports without statsmodels, and
``partner_effect_adjusted`` imports scipy's t quantile only when it runs.
``dunnett_against_level_zero`` is shared by ``growth_significance`` and
``growth_significance_multi`` and imports scipy when it runs.
"""
from __future__ import annotations

from typing import Any

import numpy as np

from .scope import logger

__all__ = [
    "DUNNETT_COLUMNS",
    "_MONO_REBOUND_FRAC",
    "_check_monotonic",
    "_fit_random_intercept",
    "_random_intercept_variance",
    "dunnett_against_level_zero",
    "has_positive_baseline",
    "partner_effect_adjusted",
]


def has_positive_baseline(baseline: Any) -> Any:
    """True where a level-0 mean can normalise a rate: finite AND strictly positive.

    The one comparison every ratio-to-level-0 view shares. A NEGATIVE baseline is
    not a noisy denominator: the signed rate (``growth_rate_all_windows``) can be
    negative in a shrinking population, and dividing by it reverses the order
    (baseline -1 and dosed -0.5 become 1 and 0.5, a rise filed as a reduction). Takes a scalar or an array/Series and answers in
    kind; NaN is not positive.

    Args:
        baseline: The level-0 mean(s) a rate would be divided by: a scalar gives
            a ``bool``, an array or Series a boolean array of the same shape.
    """
    arr = np.asarray(baseline, dtype=float)
    out = np.isfinite(arr) & (arr > 0)
    return bool(out) if out.ndim == 0 else out


def _random_intercept_variance(result: Any) -> float:
    """The fitted between-group variance, or NaN if it cannot be read."""
    try:
        return float(np.asarray(result.cov_re)[0, 0])
    except Exception:  # noqa: BLE001 - besteffort
        return float("nan")


#: statsmodels starts every MixedLM fit at ``cov_re_unscaled = I`` (the random
#: effect variance relative to the residual scale). A result still there did not
#: move: on ~2.5 M window rows the gradient optimisers hand the start back with
#: ``converged=True``, which reads as ICC exactly 0.5.
_START_COV_RE_UNSCALED = 1.0
_AT_START_TOL = 1e-6


def _random_intercept_at_start(result: Any) -> bool:
    """True when the fit returned statsmodels' starting random-effect variance."""
    try:
        unscaled = float(np.asarray(result.cov_re_unscaled)[0, 0])
    except Exception:  # noqa: BLE001 - besteffort: a result without it cannot be judged
        return False
    return bool(abs(unscaled - _START_COV_RE_UNSCALED) < _AT_START_TOL)


def _fit_random_intercept(model: Any) -> tuple[Any, str]:
    """Fit a random-intercept model without taking one optimiser's word for it.

    Two failure shapes, both reported as ``converged=True``: a fit pinned to
    ``lbfgs`` rails the random-effect variance to 0 on data that has one,
    and on a large table (millions of window rows) the gradient optimisers never
    leave the starting point, so the variance equals the residual scale and the
    ICC reads exactly 0.5. This uses statsmodels' own optimiser sequence
    and retries on either shape. Returns ``(result, optimiser)``: ``"default"``,
    the retry that recovered a variance, ``"start"`` if every one stayed at the
    starting point (the variance is not an estimate), or ``"boundary"`` if every
    one returned zero.

    """
    result = model.fit()
    stuck = _random_intercept_at_start(result)
    if _random_intercept_variance(result) > 0 and not stuck:
        return result, "default"
    for method in ("powell", "cg"):
        try:
            alt = model.fit(method=method)
        except Exception as exc:  # noqa: BLE001 - besteffort: try the next optimiser
            logger.debug("Random-intercept retry with %s failed: %s", method, exc)
            continue
        if _random_intercept_at_start(alt):
            continue
        if _random_intercept_variance(alt) > 0:
            return alt, method
    return result, ("start" if stuck else "boundary")


# ---------------------------------------------------------------------------
# Density/depth-adjusted partner effect
# (Tier 2 of density-adjusted reporting)
# ---------------------------------------------------------------------------

#: Coefficients are reported per 0.1 density unit, not per unit. A full 0 -> 1
#: density span is an extrapolation nothing in the data supports — the chamber is
#: packed from the start (~0.87 occupancy in every split), so the observed range
#: is a narrow band and a per-unit slope invites reading a number off the end of
#: it.
_DENSITY_SCALE = 0.1
#: Depth per 10 µm, for the same reason: the imaged region is <60 µm deep.
_DEPTH_SCALE = 10.0
#: At or above this VIF, the partner and own terms are close to redundant and
#: only the SIGN of b_partner (and how it moves across splits) should be quoted.
#: The one threshold: growth_radius_analysis's `vif_unreliable` flag reads it.
_VIF_UNRELIABLE = 10.0


def _vif(design: np.ndarray, col: int) -> float:
    """Variance-inflation factor for one column of a design matrix.

    ``1 / (1 - R²)`` where R² is from regressing that column on the others. NaN
    when it cannot be computed (a constant column, too few rows) and ``inf`` on
    exact collinearity — both of which a caller must render rather than silently
    treat as a small number.
    """
    n, k = design.shape
    if k < 2 or n <= k:
        return float("nan")
    target = design[:, col]
    others = np.delete(design, col, axis=1)
    if np.ptp(target) == 0:
        return float("nan")
    # Intercept, so the R² below is the usual centred one.
    others = np.column_stack([np.ones(n), others])
    try:
        beta, *_ = np.linalg.lstsq(others, target, rcond=None)
    except np.linalg.LinAlgError:
        return float("nan")
    resid = target - others @ beta
    ss_res = float(np.sum(resid ** 2))
    ss_tot = float(np.sum((target - target.mean()) ** 2))
    if ss_tot <= 0:
        return float("nan")
    r2 = 1.0 - ss_res / ss_tot
    if r2 >= 1.0:
        return float("inf")
    return float(1.0 / (1.0 - r2))


def _group_demean(cols: list[np.ndarray], groups: np.ndarray) -> list[np.ndarray]:
    """Each column minus its mean within its group (the fixed-effects transform)."""
    _, inv, cnt = np.unique(groups, return_inverse=True, return_counts=True)
    return [c - (np.bincount(inv, c) / cnt)[inv] for c in cols]


def _cluster_robust_cov(
    design: np.ndarray, resid: np.ndarray, clusters: np.ndarray, bread: np.ndarray,
    n_params: int,
) -> tuple[np.ndarray, int]:
    """CR1 sandwich covariance clustered by ``clusters``, and the cluster count.

    ``n_params`` counts every parameter the model estimated, the absorbed fixed
    effects included, for the small-sample factor G/(G-1)·(n-1)/(n-k).
    """
    keys, inv = np.unique(clusters, return_inverse=True)
    n_clusters = int(keys.size)
    scores = np.zeros((n_clusters, design.shape[1]))
    np.add.at(scores, inv, design * resid[:, None])
    n = resid.size
    factor = (n_clusters / (n_clusters - 1)) * ((n - 1) / (n - n_params))
    return factor * bread @ (scores.T @ scores) @ bread, n_clusters


def track_clustered_slope_p(
    x: Any, y: Any, track: Any, *, rank: bool = False, min_tracks: int = 3
) -> tuple[float, int]:
    """``(two-sided p, n_tracks)`` of the slope of ``y`` on ``x``, SEs clustered by track.

    OLS of ``y`` on ``x`` with an intercept (both replaced by their ranks when
    ``rank`` is set: the rank regression whose slope has the sign of Spearman's
    rho), CR1 sandwich by ``track`` (``_cluster_robust_cov``, the small-sample
    factor G/(G-1)(n-1)/(n-2)) and p from t(n_tracks - 1). The rows of a lineage
    table are overlapping sliding windows, many to a track, so a p over the rows
    (scipy's correlation test) treats them as independent and is far too small
    (the same fix as ``partner_effect_adjusted``). The
    statistic is the caller's; this is the p only.

    NaN p when fewer than ``min_tracks`` tracks, a constant ``x`` or ``y``, or a
    singular fit; the track count is returned either way. Non-finite rows are
    dropped first. A NaN track id counts as one track (``numpy.unique``).

    Args:
        x: The regressor per row (e.g. depth in µm), flattened.
        y: The response per row (e.g. a window's growth rate), same length.
        track: Each row's track id, the cluster; same length.
        rank: Regress the ranks of ``y`` on the ranks of ``x`` instead of the
            raw values.
        min_tracks: The fewest distinct tracks (after dropping non-finite rows)
            that give a p; below it the p is NaN.
    """
    from scipy.stats import rankdata
    from scipy.stats import t as _t

    xs = np.asarray(x, dtype=float).ravel()
    ys = np.asarray(y, dtype=float).ravel()
    trk = np.asarray(track).ravel()
    keep = np.isfinite(xs) & np.isfinite(ys)
    xs, ys, trk = xs[keep], ys[keep], trk[keep]
    n_tracks = int(np.unique(trk).size) if trk.size else 0
    if xs.size < 3 or n_tracks < min_tracks or np.ptp(xs) == 0 or np.ptp(ys) == 0:
        return float("nan"), n_tracks
    if rank:
        xs, ys = rankdata(xs), rankdata(ys)
    design = np.column_stack([np.ones(xs.size), xs])
    try:
        beta = np.linalg.lstsq(design, ys, rcond=None)[0]
        resid = ys - design @ beta
        bread = np.linalg.inv(design.T @ design)
    except np.linalg.LinAlgError:
        return float("nan"), n_tracks
    cov, n_clusters = _cluster_robust_cov(design, resid, trk, bread, 2)
    var = float(cov[1, 1])
    if not np.isfinite(var) or var <= 0.0:
        return float("nan"), n_tracks
    t_stat = float(beta[1]) / float(np.sqrt(var))
    return float(2.0 * _t.sf(abs(t_stat), n_clusters - 1)), n_clusters


# The SE ratios below were measured on 20250612.
def partner_effect_adjusted(
    growth: Any,
    partner_density: Any,
    own_density: Any,
    depth_um: Any,
    *,
    position: Any = None,
    track: Any = None,
) -> dict[str, Any]:
    """``growth ~ chamber + b_partner·partner + b_own·own + b_depth·depth``.

    Returns each coefficient with its standard error, plus a 95% CI for the
    partner term, ``r_squared``, ``n`` and ``vif`` (the partner column's
    variance-inflation factor). Plain numpy — no new dependency.

    **All three terms are results, not only adjustments.** ``partner`` is the
    amount of the other strain nearby, ``own`` the amount of the cell's own
    strain, ``depth`` its distance from the chamber opening. Report them; do not
    describe this as "controlling for" density and depth, which invites deleting
    the terms whose values are the finding.

    **Joint regression, not residualisation.** Regressing growth on own density
    and then regressing the residual on partner is unbiased only if *both* sides
    are residualised (Frisch–Waugh–Lovell). Joint is simpler and correct, and it
    is what makes the standard errors comparable across terms.

    **Within the chamber, clustered by track**. The rows are
    overlapping sliding windows, ~20 to a track, thousands of tracks to a chamber
    and a few chambers to a level, so they are not independent: on one experiment the
    iid SE was 1.2-4.7x too small against track clustering and up to 20x against
    chamber clustering, and on planted windows the iid interval held a planted
    b_partner 5-62% of the time. With ``position`` given, each chamber gets its
    own intercept (fixed effects, fitted as the within-chamber transform), so
    ``b_partner`` is the WITHIN-chamber association: a chamber whose growth and
    partner density are both high for another reason (its place on the chip, its
    loading) cannot make it. With ``track`` given, the SEs are cluster-robust
    (CR1) by track and the interval uses t(n_tracks - 1). Planted, that held
    0.93-0.97 on every scenario scored, chamber confounding and chamber-wide
    frame shocks included; clustering by chamber instead held 0.91-0.97 at 3-10x
    the width and 0.68 under the confound (``synthetic-validation/
    k_partner_effect_se_fc-9g9.99`` on the share). One chamber is the same model:
    its intercept is the only one. Without ``track`` the SEs are iid (the old,
    too-narrow interval) and ``se_method`` says so; the runner always passes both.
    Not covered: a window rate is a 5-frame mean regressed on its middle frame's
    partner, an errors-in-variables attenuation (~5% where partner wanders within
    a window; real partner is 0.83-0.98 within-track ICC), and mother/daughter
    tracks of one lineage are treated as independent clusters.

    **Call this PER SPLIT.** Splits are sequential media switches, not time
    slices, so a pooled fit mixes conditions and estimates a "partner effect"
    that belongs to none of them.

    Scaling: ``b_partner``/``b_own`` are per **0.1** density unit and ``b_depth``
    per **10 µm**, so the reported numbers sit inside the observed range rather
    than extrapolating across it.

    Rows with a non-finite value in any column are dropped — ``own_density`` and
    ``partner_density`` are NaN where the proximity table could not measure them
    (never 0.0, which would be a real measurement), so this is the intended
    reading of "unmeasurable" and not a convenience.

    ``intercept`` is the average chamber's: mean growth minus the slopes times the
    mean covariates (with one chamber, its own intercept). ``r_squared`` is the
    WITHIN-chamber R², the share of the variance around each chamber's mean that
    partner, own and depth explain (with one chamber, the ordinary R²).

    Returns a dict whose numeric entries are NaN when the fit is not identified
    (fewer rows than parameters, or a degenerate column). It never raises: a
    group that cannot be fitted is a row in the output table saying so, not a
    dead stage.

    Args:
        growth: The growth rate per row (one sliding window), in the caller's
            unit (h⁻¹).
        partner_density: The partner fraction within the distance (0-1) per
            row; NaN = unmeasured. Reported per 0.1.
        own_density: The own-strain fraction within the distance (0-1), focal
            cell excluded; NaN = unmeasured. Reported per 0.1.
        depth_um: Distance from the chamber opening in µm per row. Reported per
            10 µm.
        position: Each row's chamber (position) id for the fixed effects;
            ``None`` treats every row as one chamber.
        track: Each row's track id for the cluster-robust SEs; ``None`` (or
            fewer than two tracks) gives iid SEs and a 1.96 interval. Every
            given column must have the same length, else no fit.
    """
    nan = float("nan")
    empty = {
        "n": 0, "b_partner": nan, "b_partner_se": nan,
        "ci95_lo": nan, "ci95_hi": nan,
        "b_own": nan, "b_own_se": nan,
        "b_depth": nan, "b_depth_se": nan,
        "intercept": nan, "r_squared": nan, "vif": nan,
        "partner_significant": 0.0,
        "n_positions": 0, "n_tracks": 0, "se_method": "",
    }

    cols = [np.asarray(a, dtype=float).ravel() for a in
            (growth, partner_density, own_density, depth_um)]
    n_all = cols[0].size
    pos = (np.zeros(n_all, dtype=np.int64) if position is None
           else np.asarray(position).ravel())
    trk = None if track is None else np.asarray(track).ravel()
    sizes = {c.size for c in cols} | {pos.size} | ({trk.size} if trk is not None else set())
    if len(sizes) != 1:
        logger.warning(
            "partner_effect_adjusted: column lengths differ (%s); returning no fit.",
            [c.size for c in cols] + [pos.size] + ([trk.size] if trk is not None else []),
        )
        return dict(empty)
    finite = np.ones(n_all, dtype=bool)
    for c in cols:
        finite &= np.isfinite(c)
    y = cols[0][finite]
    partner = cols[1][finite] / _DENSITY_SCALE
    own = cols[2][finite] / _DENSITY_SCALE
    depth = cols[3][finite] / _DEPTH_SCALE
    pos = pos[finite]
    if trk is not None:
        trk = trk[finite]

    n = int(y.size)
    n_positions = int(np.unique(pos).size)
    n_slopes = 3
    n_params = n_positions + n_slopes
    if n <= n_params:
        return dict(empty, n=n)

    # The within-chamber transform: each column minus its chamber's mean. The
    # slopes and their influence per row are the dummy-variable fit's exactly
    # (Frisch–Waugh–Lovell), without a column per chamber.
    y_w, partner_w, own_w, depth_w = _group_demean([y, partner, own, depth], pos)
    design = np.column_stack([partner_w, own_w, depth_w])
    # A column that does not vary within the chambers carries no information and
    # makes the normal equations singular; say so rather than returning a
    # coefficient the solver invented from noise.
    if any(np.ptp(col) == 0 for col in (partner_w, own_w, depth_w)):
        logger.info(
            "partner_effect_adjusted: a predictor does not vary within the chambers "
            "over %d rows; no fit.", n,
        )
        return dict(empty, n=n, n_positions=n_positions)

    try:
        beta, _res, rank, _sv = np.linalg.lstsq(design, y_w, rcond=None)
    except np.linalg.LinAlgError:
        logger.warning("partner_effect_adjusted: lstsq failed; returning no fit.")
        return dict(empty, n=n, n_positions=n_positions)
    if rank < n_slopes:
        logger.info(
            "partner_effect_adjusted: design is rank-deficient (%d < %d); no fit.",
            rank, n_slopes,
        )
        return dict(empty, n=n, n_positions=n_positions)

    resid = y_w - design @ beta
    ss_res = float(np.sum(resid ** 2))
    ss_tot = float(np.sum(y_w ** 2))
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else nan
    intercept = float(y.mean() - beta @ np.array([partner.mean(), own.mean(), depth.mean()]))

    try:
        bread = np.linalg.inv(design.T @ design)
    except np.linalg.LinAlgError:
        bread = None
    n_tracks = 0
    if bread is None:
        se = np.full(n_slopes, nan)
        quantile = nan
        se_method = ""
    elif trk is not None and np.unique(trk).size >= 2:
        cov, n_tracks = _cluster_robust_cov(design, resid, trk, bread, n_params)
        se = np.sqrt(np.diag(cov))
        from scipy.stats import t as _t

        quantile = float(_t.ppf(0.975, n_tracks - 1))
        se_method = "chamber_fixed_effects_cr1_track"
    else:
        dof = n - n_params
        sigma2 = ss_res / dof if dof > 0 else nan
        se = np.sqrt(np.diag(bread) * sigma2)
        # 1.96: n is in the thousands here. The iid interval is too narrow on
        # these rows (see above); kept only for a caller without track ids.
        quantile = 1.96
        se_method = "chamber_fixed_effects_iid"

    b_partner, se_partner = float(beta[0]), float(se[0])
    half = quantile * se_partner if np.isfinite(se_partner) else nan
    lo, hi = (b_partner - half, b_partner + half) if np.isfinite(half) else (nan, nan)

    return {
        "n": n,
        "b_partner": b_partner,
        "b_partner_se": se_partner,
        "ci95_lo": float(lo) if np.isfinite(lo) else nan,
        "ci95_hi": float(hi) if np.isfinite(hi) else nan,
        "b_own": float(beta[1]),
        "b_own_se": float(se[1]),
        "b_depth": float(beta[2]),
        "b_depth_se": float(se[2]),
        "intercept": intercept,
        "r_squared": float(r2) if np.isfinite(r2) else nan,
        # Within the chambers: partner on own and depth after each chamber's mean.
        "vif": _vif(design, 0),
        # "Significant" here means only that the 95% CI excludes zero. It is a
        # descriptive flag: dose is confounded with chamber position within one
        # experiment, so a single-experiment p-value is not inference.
        "partner_significant": float(
            bool(np.isfinite(lo) and np.isfinite(hi) and (lo > 0 or hi < 0))
        ),
        "n_positions": n_positions,
        "n_tracks": n_tracks,
        "se_method": se_method,
    }


# A dose whose mean normalised growth rebounds more than this fraction of the Cm=0
# baseline above a prior trough marks the response non-monotone. The Greulich model is
# monotone-decreasing BY CONSTRUCTION, so a cross-feeding peak is refused, not fitted
# (applicability review finding 3). Fixed 15% of baseline, not SEM-aware.
_MONO_REBOUND_FRAC = 0.15


def _check_monotonic(x: Any, y: Any) -> tuple[bool, str]:
    """Is the (x-sorted) dose-response monotone non-increasing within noise?

    Scans left→right tracking the running minimum; the largest *rebound* (a value
    rising above a prior trough) is the non-monotonicity signal — it catches both
    an intermediate peak and a high-dose recovery. Returns (is_monotone, reason).
    ``y`` is normalised growth (Cm=0 baseline ≈ 1), so the tolerance is a fraction
    of that baseline.
    """
    import numpy as np

    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    order = np.argsort(x)
    ys = y[order]
    if ys.size < 2:
        return True, "monotone (too few points to violate)"
    baseline = float(abs(ys[0])) if np.isfinite(ys[0]) and ys[0] != 0 else 1.0
    tol = _MONO_REBOUND_FRAC * baseline
    running_min = float("inf")
    max_rebound = 0.0
    for yi in ys:
        if not np.isfinite(yi):
            continue
        running_min = min(running_min, yi)
        max_rebound = max(max_rebound, yi - running_min)
    if max_rebound > tol:
        return False, f"rebound {max_rebound:.3g} > {tol:.3g} above a prior trough"
    return True, "monotone-decreasing"


#: The columns of a Dunnett table, one row per dosed level.
DUNNETT_COLUMNS: tuple[str, ...] = (
    "reference", "level_label", "n_reference", "n", "mean_reference", "mean",
    "mean_diff", "statistic", "p_adj", "ci_low", "ci_high", "reject",
    "alternative", "seed",
)

#: scipy's Dunnett p is a multivariate-t integral estimated by randomised
#: quasi-Monte Carlo: unseeded, the same table gives a different p each run.
DUNNETT_SEED = 0


def dunnett_against_level_zero(
    samples: Any, levels: Any, *, alpha: float,
) -> Any:
    """Dunnett's test of every dosed level against level 0.

    ``samples`` maps a level label to its values, ``levels`` the same label to
    its level (the numeric dose). The reference is the level equal to 0. Each
    dosed level is compared with it, two-sided, the family-wise error held over
    the dosed levels — the many-to-one test the drug-free control asks for,
    where Tukey HSD pays for every pair. ``p_adj`` is already adjusted; ``ci_low``
    / ``ci_high`` bound ``mean - mean_reference`` at ``1 - alpha``.

    Returns a DataFrame of :data:`DUNNETT_COLUMNS`, one row per dosed level in
    dose order, or a
    string saying why there is none: no level 0, no dosed level, or a group
    with no value. A level-0 group with no spread is a REFERENCE (a normalised
    view's ratios are exactly 1), not a sample, and the caller must not send one.

    Args:
        samples: ``{level label: values}``; non-finite values are dropped.
        levels: ``{level label: numeric dose}`` for the same labels; the first
            label whose dose is 0 is the reference, and the dosed rows are
            sorted by dose.
        alpha: The family-wise significance level; ``reject`` is ``p_adj <
            alpha`` and the intervals are at ``1 - alpha``.
    """
    import pandas as pd
    from scipy.stats import dunnett

    zero = [label for label, level in levels.items()
            if np.isclose(float(level), 0.0)]
    if not zero:
        return "no level 0 to compare against"
    reference = zero[0]
    control = np.asarray(samples[reference], dtype=float)
    control = control[np.isfinite(control)]
    dosed = []
    for label, values in samples.items():
        if label == reference:
            continue
        values = np.asarray(values, dtype=float)
        dosed.append((label, values[np.isfinite(values)]))
    if not dosed:
        return "no dosed level"
    dosed.sort(key=lambda item: float(levels[item[0]]))
    if control.size == 0 or any(v.size == 0 for _, v in dosed):
        return "a level has no value"
    result = dunnett(
        *[v for _, v in dosed], control=control,
        rng=np.random.default_rng(DUNNETT_SEED),
    )
    ci = result.confidence_interval(confidence_level=1.0 - alpha)
    rows = []
    for i, (label, values) in enumerate(dosed):
        p = float(np.atleast_1d(result.pvalue)[i])
        rows.append({
            "reference": reference,
            "level_label": label,
            "n_reference": int(control.size),
            "n": int(values.size),
            "mean_reference": float(control.mean()),
            "mean": float(values.mean()),
            "mean_diff": float(values.mean() - control.mean()),
            "statistic": float(np.atleast_1d(result.statistic)[i]),
            "p_adj": p,
            "ci_low": float(np.atleast_1d(ci.low)[i]),
            "ci_high": float(np.atleast_1d(ci.high)[i]),
            "reject": bool(p < alpha),
            "alternative": "two-sided",
            "seed": DUNNETT_SEED,
        })
    return pd.DataFrame(rows, columns=list(DUNNETT_COLUMNS))
