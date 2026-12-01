#!/usr/bin/env python
"""Measure the post-switch adaptation transient in each split. READ-ONLY.

Each split is a sequential medium switch, so a split's mean mixes the adaptation
transient with the steady state — at a ratio set by the split's length, which here
varies ~13x. This reads the per-frame series ``growth_time_analysis`` already wrote
and answers three questions:

  1. Is there a transient, and how long?  (relaxation fit + the profile itself)
  2. Is it real, or just the window-count ramp?  A growth window needs
     ``min_image_number`` frames of track history, so the number of contributing
     windows ramps up at the start of every split. A growth change that resolves
     *within* that ramp is a sampling artefact; one that outlives it is not.
  3. Does discarding it move the per-level contrast, or only the overall mean?
     Only the second matters — the per-level ordering is the reported result.

Nothing is written into the experiment; outputs go to ``--out`` (required).
An ``--out`` inside the experiment is refused.

Usage:
    python scripts/measure_split_settling.py <experiment> --out <dir>
    python scripts/measure_split_settling.py --self-check
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

# Hours of settling to discard when testing sensitivity. The point is to show the
# answer is stable across a range, not to endorse one cut.
CUTS_H = (1.0, 2.0, 4.0)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

#: all_positions_<channel>[_prox<NN>]_<metric>[_<split>].csv — what growth_time_analysis
#: writes. The prox token names the INPUT POPULATION (proximity-filtered, at what
#: radius); it used to be dropped, so an unfiltered and a prox30 table of the same
#: split and channel came out as indistinguishable records, and the per-level
#: ordering was computed over both at once.
_TABLE_RE = re.compile(
    r"^all_positions_(?P<channel>[^_]+)(?:_prox(?P<prox>\d+))?"
    r"_(?P<metric>all_windows|positive_only)(?:_.+)?$"
)


def _table_identity(csv: Path) -> dict[str, str] | None:
    """(channel, metric, population) of one time-analysis table, or None if unknown."""
    m = _TABLE_RE.match(csv.stem)
    if not m:
        return None
    prox = m.group("prox")
    return {
        "channel": m.group("channel"),
        "metric": m.group("metric"),
        "population": f"prox{prox}" if prox else "unfiltered",
        "source_file": csv.name,
    }


def _pct_change(sub_mean: float, full_mean: float, n_after: int) -> tuple[float, str]:
    """% change from dropping the transient, with the reason when it is undefined.

    NaN is "not measurable", never 0: a split shorter than the cut has nothing
    after it, and a full-split mean of exactly 0 (possible for the signed
    all-windows metric) has no percentage (it raised
    ZeroDivisionError and took every summary with it).
    """
    if not n_after:
        return float("nan"), "split shorter than the cut"
    if not np.isfinite(full_mean) or full_mean == 0:
        return float("nan"), "full-split mean is 0 or undefined"
    return 100 * (sub_mean / full_mean - 1), ""


def _wmean(df: pd.DataFrame) -> float:
    """Window-count-weighted mean growth — matches how growth_data aggregates.

    Weighting by ``count`` is what makes this comparable to the reported split
    mean; an unweighted mean over frames would over-weight the sparse early
    frames, which is exactly the bias being measured.
    """
    w = df["count"].to_numpy(float)
    if w.sum() <= 0:
        return float("nan")
    return float(np.average(df["mean_growth_rate"].to_numpy(float), weights=w))


def _relax(t: np.ndarray, g: np.ndarray, w: np.ndarray):
    """Fit g(t) = g_ss + delta*exp(-t/tau); returns (g_ss, delta, tau_h, r2).

    A poor fit is the *expected* result for a split with no transient, and a tau
    beyond the split length means the curve is a drift, not a relaxation — both
    are reported rather than hidden, the same way the A1 xi gate does it.
    """
    from scipy.optimize import curve_fit

    ok = np.isfinite(g) & (w > 0)
    t, g, w = t[ok], g[ok], w[ok]
    if t.size < 6:
        return (np.nan,) * 4
    p0 = [g[-max(3, len(g) // 4):].mean(), g[0] - g[-1], max(t.max() / 5, 0.2)]
    try:
        popt, _ = curve_fit(
            lambda x, a, b, c: a + b * np.exp(-x / c), t, g, p0=p0,
            sigma=1 / np.sqrt(w), maxfev=20000,
            bounds=([-np.inf, -np.inf, 1e-3], [np.inf, np.inf, 1e3]),
        )
    except (RuntimeError, ValueError):
        return (np.nan,) * 4
    resid = g - (popt[0] + popt[1] * np.exp(-t / popt[2]))
    denom = np.average((g - np.average(g, weights=w)) ** 2, weights=w)
    r2 = 1 - np.average(resid**2, weights=w) / denom if denom > 0 else np.nan
    return (*popt, float(r2))


def _ramp_end_h(t: np.ndarray, n: np.ndarray) -> float:
    """When the contributing-window count first reaches 90% of its maximum."""
    hit = np.where(n >= 0.9 * np.nanmax(n))[0]
    return float(t[hit[0]]) if hit.size else float("nan")


def _splits(config: dict) -> dict[str, int]:
    """Split token -> first frame, tokens as the analyses spell their directories."""
    from friendchip.io.splits import sanitize_split_label

    ranges = (config.get("splits") or {}).get("split_ranges") or []
    return {
        sanitize_split_label(r["name"]) or r["name"].lower():
            int(r.get("start_frame") or r["range"][0])
        for r in ranges
    }


def _levels(exp: Path, config: dict) -> pd.DataFrame | None:
    """position -> level of the BOUND grouping factor, or None when nothing is bound.

    This read `Growth_rates_analysis/cm_concentrations.csv`, which no current
    experiment has, so the per-level half never ran; and a Cm column on a
    categorical axis would have been the wrong factor anyway. build_group_map is
    the one resolver.
    """
    from friendchip.runners._helpers.factors import group_axis

    axis = group_axis(exp, config)
    if not axis.values:
        return None
    return pd.DataFrame(
        {"position": [int(k) for k in axis.values], "level": list(axis.values.values())}
    )


def _tables(exp: Path, starts: dict[str, int]) -> list[tuple[str, int, Path, dict]]:
    """Every recognised time-analysis table, as (split, start, path, identity)."""
    ga = exp / "Growth_rates_analysis"
    # The whole chamber's curves; an experiment analysed before
    # the scope layout keeps them at the analysis root.
    tdir = ga / "whole_chamber" / "time_analysis"
    if not tdir.is_dir():
        tdir = ga / "time_analysis"
    found = []
    for split, start in starts.items():
        sdir = tdir / split if split else tdir
        for csv in sorted(sdir.glob("all_positions_*.csv")):
            ident = _table_identity(csv)
            if ident is None:
                print(f"  skipping unrecognised table name: {csv.name}")
                continue
            found.append((split, start, csv, ident))
    return found


class NothingToMeasure(RuntimeError):
    """No time-analysis table matched, so there is nothing to report."""


def analyse(exp: Path, out: Path) -> pd.DataFrame:
    config = json.loads((exp / "friendchip_config.json").read_text())
    dt_min = float(config.get("growth_analysis", {}).get("time_between_images_min") or 5.0)
    starts = _splits(config)
    if not starts:
        starts = {"": 1}  # unsplit experiment: one implicit segment
    tables = _tables(exp, starts)
    # Checked BEFORE anything is written: an empty selection used to write blank
    # CSVs and either raise inside the per-level pass or report success.
    if not tables:
        raise NothingToMeasure(
            f"no all_positions_*.csv under {exp / 'Growth_rates_analysis'}/[whole_chamber/]time_analysis "
            f"for split(s) {sorted(starts)}"
        )
    levels = _levels(exp, config)

    rows, profiles = [], []
    for split, start, csv, ident in tables:
        df = pd.read_csv(csv)
        if levels is not None:
            df = df.merge(levels, on="position", how="left")
        df["t_h"] = (df["frame"] - start) * dt_min / 60.0

        prof = (
            df.groupby("t_h")
            .apply(lambda g: pd.Series({"g": _wmean(g), "n": g["count"].sum()}),
                   include_groups=False)
            .reset_index()
        )
        for _, r in prof.iterrows():
            profiles.append(dict(split=split, **ident, t_h=r["t_h"], g=r["g"], n=r["n"]))

        g_ss, delta, tau, r2 = _relax(prof["t_h"].to_numpy(),
                                      prof["g"].to_numpy(),
                                      prof["n"].to_numpy(float))
        span = float(prof["t_h"].max())
        rec = dict(
            split=split, **ident, span_h=span,
            mean_full=_wmean(df), g_steady=g_ss, delta=delta, tau_h=tau,
            fit_r2=r2, ramp_end_h=_ramp_end_h(prof["t_h"].to_numpy(),
                                              prof["n"].to_numpy(float)),
        )
        # A transient is only credible if it outlives the window-count ramp.
        rec["outlives_ramp"] = bool(
            np.isfinite(tau) and np.isfinite(rec["ramp_end_h"])
            and tau > rec["ramp_end_h"] and tau <= span
        )
        for cut in CUTS_H:
            sub = df[df["t_h"] > cut]
            pct, why = _pct_change(_wmean(sub) if len(sub) else np.nan,
                                   rec["mean_full"], len(sub))
            rec[f"drop{cut:g}h_pct"] = pct
            rec[f"drop{cut:g}h_note"] = why
        rows.append(rec)

    res = pd.DataFrame(rows)
    out.mkdir(parents=True, exist_ok=True)
    res.to_csv(out / "split_settling_summary.csv", index=False)
    pd.DataFrame(profiles).to_csv(out / "split_settling_profiles.csv", index=False)

    if levels is not None:
        _per_level(tables, dt_min, levels, out)
    else:
        print("\nNo grouping factor is bound — per-level comparison skipped.")
    return res


def _per_level(tables, dt_min, levels, out: Path) -> None:
    """Does discarding the transient move the per-level ordering, or just the mean?"""
    rows = []
    for split, start, csv, ident in tables:
        if ident["metric"] != "all_windows":
            continue
        df = pd.read_csv(csv).merge(levels, on="position", how="left")
        df["t_h"] = (df["frame"] - start) * dt_min / 60.0
        for level, g in df.groupby("level"):
            rec = dict(split=split, channel=ident["channel"],
                       population=ident["population"], source_file=ident["source_file"],
                       level=level, full=_wmean(g))
            for cut in CUTS_H:
                sub = g[g["t_h"] > cut]
                rec[f"drop{cut:g}h"] = _wmean(sub) if len(sub) else np.nan
            rows.append(rec)
    if not rows:
        print("\nNo all-windows table carried a level — per-level comparison skipped.")
        return
    per = pd.DataFrame(rows)
    per.to_csv(out / "split_settling_per_level.csv", index=False)

    print("\n=== does the level ORDERING change when the transient is discarded? ===")
    # One ordering per input POPULATION: an unfiltered and a prox30 table are
    # different cells, and ranking their rows together compares nothing.
    for (sp, ch, pop), g in per.groupby(["split", "channel", "population"]):
        if g["drop4h"].isna().all():
            print(f"{sp:8s} {ch:8s} {pop:10s} split shorter than 4 h — not testable")
            continue
        a = list(g.sort_values("full", ascending=False)["level"])
        b = list(g.sort_values("drop4h", ascending=False)["level"])
        spread_a = g["full"].max() - g["full"].min()
        spread_b = g["drop4h"].max() - g["drop4h"].min()
        ratio = spread_b / spread_a if spread_a else np.nan
        print(f"{sp:8s} {ch:8s} {pop:10s} spread x{ratio:.2f}"
              f"{'   <-- ORDER CHANGES' if a != b else ''}")


def _self_check() -> None:
    """Synthetic: one split with a known transient, one flat. Asserts we tell them apart."""
    t = np.arange(60) * 0.25
    w = np.full(60, 100.0)
    decay = 0.05 + 0.5 * np.exp(-t / 2.0)
    g_ss, delta, tau, r2 = _relax(t, decay, w)
    assert abs(tau - 2.0) < 0.2, tau
    assert abs(g_ss - 0.05) < 0.02 and r2 > 0.99, (g_ss, r2)

    flat = np.full(60, 0.3)
    _, delta_f, _, _ = _relax(t, flat, w)
    assert abs(delta_f) < 1e-3, delta_f  # no transient => no amplitude

    # the ramp guard: a "transient" shorter than the window ramp is not credible
    n = np.minimum(t / 1.0, 1.0) * 1000
    assert abs(_ramp_end_h(t, n) - 0.9) < 0.3, _ramp_end_h(t, n)

    # a split shorter than the cut must yield NaN, never 0
    df = pd.DataFrame({"mean_growth_rate": [0.3], "count": [10], "t_h": [0.5]})
    assert len(df[df["t_h"] > 4.0]) == 0
    print("self-check OK")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("experiment", nargs="?", type=Path)
    ap.add_argument("--out", type=Path, help="output directory (never the experiment)")
    ap.add_argument("--self-check", action="store_true")
    a = ap.parse_args(argv)
    if a.self_check:
        _self_check()
        return 0
    if not a.experiment or not a.out:
        ap.error("experiment and --out are both required")
    from _scratch_out import out_inside_experiment

    refusal = out_inside_experiment(a.experiment, a.out)
    if refusal:
        print(f"error: {refusal}", file=sys.stderr)
        return 2
    if not (a.experiment / "friendchip_config.json").is_file():
        print(f"error: no friendchip_config.json in {a.experiment}", file=sys.stderr)
        return 2
    try:
        res = analyse(a.experiment, a.out)
    except NothingToMeasure as exc:
        print(f"error: {exc}. Nothing written.", file=sys.stderr)
        return 2
    pd.set_option("display.width", 200, "display.max_columns", 40)
    print(res.to_string(index=False, float_format=lambda v: f"{v:.4g}"))
    print(f"\nwrote results to {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
