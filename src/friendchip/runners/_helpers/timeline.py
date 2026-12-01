"""Where a timelapse's medium switched, and where each stretch of it is steady.

Two advisory measurements ``data_quality`` makes over the whole movie, for an
experiment whose switch frames are unknown or whose user does not know the system
fluctuates. Neither writes the config: they report, and
the user declares.

**Medium switches** leave two traces. A *disturbance* is a frame where most
positions jump at once in a signal that should change smoothly: median cell area
(a focus or pressure jump when a syringe is swapped) or a background level (the
new medium). A *growth change* is a step in the chamber's elongation rate, the
cells' answer. A disturbance followed within ``SWITCH_RESPONSE_H`` by a growth
change is the strongest candidate; each is also reported alone.

**Steady state** is judged on the DEPTH PROFILE, never on a chamber-wide mean: a
deep zone can reorganise while the chamber mean holds still, and a slow drift of
the mean can hide a profile that has settled (both seen on a real experiment,
2026-11-20). A stretch of frames is steady when the smoothed profile of (nearly)
every frame in it lies within the tolerance of the stretch's own median profile
(root mean square over the depth bins; the 90th percentile of the frames must
pass), and it lasts at least ``STEADY_MIN_H``. Comparing each frame with the
whole stretch, not with the frame an hour later, is what catches a slow drift:
a profile moving a little every hour passes an hour-by-hour test for the whole
movie. Stretches are grown greedily from the start of each segment. What lies
between them is named: *settling* after a switch, *transition* between two
steady stretches, *drifting* up to the end, a *disturbance* when a short break
holds one.

Every threshold is a constant here and is written into the verdict beside the
result, so a reader can judge the rule; none is a config key.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from functools import partial
from typing import Any

import numpy as np

from friendchip.io.names import position_name

#: A frame-to-frame jump is a disturbance in one position when its robust z (the
#: jump against that position's own median jump, scaled by 1.4826 x MAD) is at
#: least this. Measured 2026-11-20: a medium switch moved the median cell area
#: of 65% of one experiment's positions by z >= 4 (45% by z >= 6) and of 19% of
#: another's, so a disturbance is the weaker of the two traces and a growth
#: change the main one.
DISTURBANCE_Z = 4.0
#: ... and a disturbance of the movie when at least this share of the positions
#: (and at least ``DISTURBANCE_MIN_POSITIONS``, or all of them when fewer) jump
#: at that frame.
DISTURBANCE_SHARE = 0.5
DISTURBANCE_MIN_POSITIONS = 3
#: A MAD below this (in the signal's own units) is raised to it, so an integer
#: background whose frame-to-frame change is mostly 0 does not make every
#: one-count step a 10^9-sigma event.
_MAD_FLOOR = {"log_area": 0.002, "background": 0.5}

#: A step in the chamber's median elongation rate counts as a growth change when
#: the two sides differ by at least this (h^-1), each side spans at least
#: ``ONSET_MIN_SEGMENT_H``, and the step's t statistic is at least ``ONSET_T``.
ONSET_MIN_EFFECT_PER_H = 0.05
ONSET_MIN_SEGMENT_H = 0.5
ONSET_T = 8.0
#: A growth change this soon after a disturbance is that disturbance's answer.
SWITCH_RESPONSE_H = 1.0
#: A detected switch this close to a declared one agrees with it.
SWITCH_AGREE_FRAMES = 3

#: The steady-state rule (see the module docstring).
STEADY_MIN_H = 1.0
#: The share of a stretch's frames whose deviation must be within tolerance.
STEADY_FRAME_QUANTILE = 0.9
#: Two back-to-back steady stretches are one when their median profiles differ
#: by at most this many tolerances.
STEADY_MERGE_TOLS = 2.0
#: The tolerance is also at least this many times the smoothed profile's own
#: noise (see `steady_intervals`).
STEADY_NOISE_TOLS = 4.0
STEADY_SMOOTH_H = 0.25
#: Tolerance = max(floor, ``STEADY_REL_TOL`` x the 90th percentile of |profile|
#: over the segment), the floor in the value's units.
STEADY_REL_TOL = 0.08
STEADY_ABS_TOL = {"growth": 0.03, "reporter": 0.5}
#: A break between two steady intervals no longer than this that holds a
#: disturbance is that disturbance, not a transition.
DISTURBANCE_BREAK_H = 1.0


def thresholds() -> dict[str, Any]:
    """Every constant the two measurements use, for the verdict."""
    return {
        "disturbance_z": DISTURBANCE_Z,
        "disturbance_share": DISTURBANCE_SHARE,
        "disturbance_min_positions": DISTURBANCE_MIN_POSITIONS,
        "onset_min_effect_per_h": ONSET_MIN_EFFECT_PER_H,
        "onset_min_segment_h": ONSET_MIN_SEGMENT_H,
        "onset_t": ONSET_T,
        "switch_response_h": SWITCH_RESPONSE_H,
        "switch_agree_frames": SWITCH_AGREE_FRAMES,
        "steady_min_h": STEADY_MIN_H,
        "steady_frame_quantile": STEADY_FRAME_QUANTILE,
        "steady_merge_tols": STEADY_MERGE_TOLS,
        "steady_noise_tols": STEADY_NOISE_TOLS,
        "steady_smooth_h": STEADY_SMOOTH_H,
        "steady_rel_tol": STEADY_REL_TOL,
        "steady_abs_tol": dict(STEADY_ABS_TOL),
        "disturbance_break_h": DISTURBANCE_BREAK_H,
    }


def per_frame_signals(table: Any, *, reporters: Sequence[str] = ()) -> Any:
    """One lineage table's per-frame signals for the switch detector.

    Returns a pandas DataFrame indexed by nothing, with ``frame``, ``n_cells``,
    ``log_area`` (median ln cell area), ``elongation_per_frame`` (median over
    cells of the change in ln area from the cell's previous frame, same track,
    adjacent frame only), and, per reporter, each of its per-frame backgrounds
    (`FRAME_REPORTER_BACKGROUNDS`, ``background_<bg>_<r>``, the frame's median).
    Empty when the table lacks ``frame`` or ``area``.

    Args:
        table: A lineage per-cell table (a pandas DataFrame) with ``frame``,
            ``area`` and, for the elongation, ``trackID``.
        reporters: Reporter channel names whose per-frame background columns to
            read when present.
    """
    import pandas as pd

    from .scope import FRAME_REPORTER_BACKGROUNDS, reporter_background_column

    if table is None or "frame" not in table.columns or "area" not in table.columns:
        return pd.DataFrame()
    frame = pd.to_numeric(table["frame"], errors="coerce")
    area = pd.to_numeric(table["area"], errors="coerce")
    ok = frame.notna() & (area > 0)
    rows = pd.DataFrame({"frame": frame[ok].astype(int), "log_area": np.log(area[ok])})
    if "trackID" in table.columns:
        rows["trackID"] = pd.to_numeric(table.loc[ok, "trackID"], errors="coerce")
        rows = rows.sort_values(["trackID", "frame"])
        same = rows["trackID"].eq(rows["trackID"].shift()) & rows["frame"].diff().eq(1)
        rows["elongation"] = rows["log_area"].diff().where(same)
    else:
        rows["elongation"] = np.nan
    for reporter in reporters:
        for bg in reversed(FRAME_REPORTER_BACKGROUNDS):  # outside first, as before
            col = reporter_background_column(reporter, bg)
            if col in table.columns:
                rows[col] = pd.to_numeric(table.loc[ok, col], errors="coerce")
    grouped = rows.groupby("frame")
    out = grouped.size().to_frame("n_cells")
    out["log_area"] = grouped["log_area"].median()
    out["elongation_per_frame"] = grouped["elongation"].median()
    for col in rows.columns:
        if col.startswith("background_"):
            out[col] = grouped[col].median()
    return out.reset_index()


def _robust_z(values: np.ndarray, floor: float) -> np.ndarray:
    """Each value's distance from the median in units of 1.4826 x MAD (floored)."""
    finite = values[np.isfinite(values)]
    if finite.size < 3:
        return np.full_like(values, np.nan, dtype=float)
    med = float(np.median(finite))
    mad = 1.4826 * float(np.median(np.abs(finite - med)))
    return (values - med) / max(mad, floor)


def shared_disturbances(signals: Any) -> list[dict[str, Any]]:
    """Frames where most positions jump at once: ``[{frame, positions, of, signals}]``.

    *signals* holds ``position``, ``frame`` and the signal columns of
    `per_frame_signals` (several channels of one position may be present; their
    rows are averaged per frame first). A position jumps at frame f when the
    change from its previous frame (f-1, which must be present) has a robust z of
    at least `DISTURBANCE_Z`. Consecutive disturbed frames are one event, named by
    its first frame. Sorted by frame.

    Args:
        signals: A pandas DataFrame of per-position, per-frame signals.
    """
    if signals is None or signals.empty:
        return []
    columns = [c for c in signals.columns
               if c == "log_area" or c.startswith("background_")]
    per_pos = signals.groupby(["position", "frame"])[columns].mean().reset_index()
    positions = sorted(per_pos["position"].unique())
    n = len(positions)
    if n == 0:
        return []
    need = max(int(np.ceil(DISTURBANCE_SHARE * n)), min(DISTURBANCE_MIN_POSITIONS, n))
    hits: dict[int, dict[str, set[Any]]] = {}
    for col in columns:
        floor = _MAD_FLOOR["log_area" if col == "log_area" else "background"]
        for pos, rows in per_pos.groupby("position"):
            series = rows.set_index("frame")[col].sort_index()
            frames = series.index.to_numpy()
            jump = np.diff(series.to_numpy(dtype=float))
            adjacent = np.diff(frames) == 1
            jump[~adjacent] = np.nan
            z = _robust_z(jump, floor)
            for f, zz in zip(frames[1:], z, strict=True):
                if np.isfinite(zz) and abs(zz) >= DISTURBANCE_Z:
                    entry = hits.setdefault(int(f), {"positions": set(), "signals": set()})
                    entry["positions"].add(pos)
                    entry["signals"].add(col)
    events: list[dict[str, Any]] = []
    for f in sorted(hits):
        if len(hits[f]["positions"]) < need:
            continue
        if events and f - events[-1]["_last"] <= 1:
            events[-1]["_last"] = f
            events[-1]["positions"] = max(events[-1]["positions"], len(hits[f]["positions"]))
            events[-1]["signals"] = sorted(set(events[-1]["signals"]) | hits[f]["signals"])
            continue
        events.append({"frame": f, "_last": f, "positions": len(hits[f]["positions"]),
                       "of": n, "signals": sorted(hits[f]["signals"])})
    for e in events:
        e.pop("_last")
    return events


def growth_changes(
    series: Any, hours: Mapping[int, float], *, exclude: Iterable[int] = (),
) -> list[dict[str, Any]]:
    """Steps in a per-frame rate series (h^-1): ``[{frame, before_per_h, after_per_h}]``.

    Binary segmentation into stretches of constant mean: a stretch is cut at the
    frame that best separates two means, when each side spans at least
    `ONSET_MIN_SEGMENT_H`, the means differ by at least `ONSET_MIN_EFFECT_PER_H`
    and the step's t statistic reaches `ONSET_T`; each side is then searched
    again. A frame in *exclude* (a disturbance's own frame, whose area jump is
    not growth) is left out of the series. The frame reported is the first after
    the cut.

    Args:
        series: A pandas Series, absolute frame -> rate (h^-1); NaN is left out.
        hours: Absolute frame -> hours on the experiment's clock.
        exclude: Frames to leave out.
    """
    s = series.dropna()
    s = s[~s.index.isin(list(exclude))]
    frames = s.index.to_numpy(dtype=int)
    values = s.to_numpy(dtype=float)
    t_h = np.array([hours.get(int(f), np.nan) for f in frames], dtype=float)
    cuts: list[int] = []

    def search(lo: int, hi: int) -> None:
        if hi - lo < 4:
            return
        best = None
        for k in range(lo + 2, hi - 1):
            if not (np.isfinite(t_h[k - 1]) and np.isfinite(t_h[lo]) and np.isfinite(t_h[hi - 1])):
                continue
            if t_h[k - 1] - t_h[lo] < ONSET_MIN_SEGMENT_H or t_h[hi - 1] - t_h[k] < ONSET_MIN_SEGMENT_H:
                continue
            a, b = values[lo:k], values[k:hi]
            diff = float(b.mean() - a.mean())
            sd = float(np.sqrt((a.var(ddof=1) * (a.size - 1) + b.var(ddof=1) * (b.size - 1))
                               / max(a.size + b.size - 2, 1)))
            t = abs(diff) / (sd * np.sqrt(1 / a.size + 1 / b.size)) if sd > 0 else np.inf
            if abs(diff) >= ONSET_MIN_EFFECT_PER_H and t >= ONSET_T and (best is None or t > best[0]):
                best = (t, k)
        if best is None:
            return
        k = best[1]
        cuts.append(k)
        search(lo, k)
        search(k, hi)

    search(0, len(values))
    out = []
    bounds = [0, *sorted(cuts), len(values)]
    for i, k in enumerate(sorted(cuts), start=1):
        before = values[bounds[i - 1]:k]
        after = values[k:bounds[i + 1]]
        out.append({"frame": int(frames[k]), "before_per_h": round(float(before.mean()), 4),
                    "after_per_h": round(float(after.mean()), 4)})
    return out


def switch_candidates(
    disturbances: Sequence[Mapping[str, Any]],
    changes: Sequence[Mapping[str, Any]],
    hours: Mapping[int, float],
) -> list[dict[str, Any]]:
    """Pair each disturbance with a growth change within `SWITCH_RESPONSE_H` after it.

    ``kind`` is ``disturbance_and_growth_change`` (the strongest), else
    ``disturbance_only`` or ``growth_change_only``. Sorted by frame.

    Args:
        disturbances: `shared_disturbances` events.
        changes: `growth_changes` steps.
        hours: Absolute frame -> hours.
    """
    used: set[int] = set()
    out: list[dict[str, Any]] = []
    for d in disturbances:
        h0 = hours.get(int(d["frame"]))
        answer = None
        for c in changes:
            hc = hours.get(int(c["frame"]))
            if h0 is None or hc is None or c["frame"] in used:
                continue
            if 0 <= hc - h0 <= SWITCH_RESPONSE_H:
                answer = c
                break
        if answer is not None:
            used.add(int(answer["frame"]))
            out.append({"frame": int(d["frame"]), "kind": "disturbance_and_growth_change",
                        "growth_change_frame": int(answer["frame"])})
        else:
            out.append({"frame": int(d["frame"]), "kind": "disturbance_only"})
    for c in changes:
        if int(c["frame"]) not in used:
            out.append({"frame": int(c["frame"]), "kind": "growth_change_only"})
    return sorted(out, key=lambda e: e["frame"])


def uncheckable_switches(
    declared: Sequence[int], tracked: Iterable[int], hours: Mapping[int, float],
) -> list[int]:
    """Declared switches no tracked frame follows within `SWITCH_RESPONSE_H`:
    nothing the detector reads could confirm or contradict them (a switch
    inside the untracked frames before an inset split, for one).

    Args:
        declared: Declared switch frames.
        tracked: The frames some lineage table holds.
        hours: Absolute frame -> hours.
    """
    have = set(int(f) for f in tracked)
    out = []
    for f in declared:
        h0 = hours.get(int(f))
        near = [g for g in have if g >= f and h0 is not None
                and hours.get(g, np.inf) - h0 <= SWITCH_RESPONSE_H]
        if len(near) < 2:
            out.append(int(f))
    return out


def agrees_with_declared(
    candidates: Sequence[Mapping[str, Any]], declared: Sequence[int],
) -> bool | None:
    """Does every declared switch have a candidate within `SWITCH_AGREE_FRAMES`
    of it, and every strong candidate a declared switch? None with nothing declared.
    Pass only the declared switches that can be checked (`uncheckable_switches`).

    Args:
        candidates: `switch_candidates` entries.
        declared: Declared switch frames (excluding the movie's first frame).
    """
    if not declared:
        return None
    strong = [c["frame"] for c in candidates if c["kind"] == "disturbance_and_growth_change"]
    near = lambda f, pool: any(abs(int(f) - int(p)) <= SWITCH_AGREE_FRAMES for p in pool)  # noqa: E731
    return all(near(f, [c["frame"] for c in candidates]) for f in declared) and all(
        near(f, declared) for f in strong
    )


def _fits(seg: np.ndarray, tol: float, i0: int, i1: int) -> bool:
    """Whether frames [i0, i1] of *seg* (bins x frames) are one steady stretch:
    `STEADY_FRAME_QUANTILE` of its frames within *tol* (rms over bins) of the
    stretch's own median profile."""
    import warnings

    block = seg[:, i0:i1 + 1]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        ref = np.nanmedian(block, axis=1)
        dev = np.sqrt(np.nanmean((block - ref[:, None]) ** 2, axis=0))
    dev = dev[np.isfinite(dev)]
    return dev.size > 0 and float(np.quantile(dev, STEADY_FRAME_QUANTILE)) <= tol


def _profile_gap(seg: np.ndarray, a: Sequence[int], b: Sequence[int]) -> float:
    """RMS over bins between the median profiles of stretches *a* and *b*."""
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        pa = np.nanmedian(seg[:, a[0]:a[1] + 1], axis=1)
        pb = np.nanmedian(seg[:, b[0]:b[1] + 1], axis=1)
    both = np.isfinite(pa) & np.isfinite(pb)
    return float(np.sqrt(np.mean((pa[both] - pb[both]) ** 2))) if both.any() else np.inf


def _smooth(matrix: np.ndarray, width: int) -> np.ndarray:
    """A centred rolling median over frames (columns), NaN-aware."""
    if width <= 1:
        return matrix
    half = width // 2
    out = np.full_like(matrix, np.nan, dtype=float)
    for j in range(matrix.shape[1]):
        block = matrix[:, max(0, j - half): j + half + 1]
        with np.errstate(all="ignore"):
            if np.isfinite(block).any():
                import warnings

                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", RuntimeWarning)
                    out[:, j] = np.nanmedian(block, axis=1)
    return out


def steady_intervals(
    matrix: np.ndarray,
    frames: np.ndarray,
    hours: np.ndarray,
    segments: Sequence[tuple[int, int, str]],
    *,
    value_kind: str,
    disturbances: Iterable[int] = (),
) -> list[dict[str, Any]]:
    """The labelled intervals of one depth x time panel (see the module docstring).

    Returns ``[{start_frame, end_frame, kind, label}]`` with kind ``steady``
    (plus ``level``, the mean of its smoothed profile), ``settling``,
    ``transition``, ``drifting`` or ``disturbance``. Steady intervals are
    labelled ``S1``, ``S2``, ... with their span in hours since the segment
    began. Nothing is reported for frames with no data (an untracked stretch).

    Args:
        matrix: depth bins x frames, the panel's values (NaN = no data).
        frames: The absolute frame of each column, consecutive.
        hours: The hours of each column on the experiment's clock.
        segments: ``(first frame, last frame, how it starts)`` stretches between
            switches; ``how`` is ``switch`` (a medium switch) or ``start`` (the
            movie's first frame). No interval crosses a segment.
        value_kind: ``growth`` or ``reporter``: which `STEADY_ABS_TOL` floor.
        disturbances: Frames of shared disturbances (`shared_disturbances`).
    """
    frames = np.asarray(frames, dtype=int)
    hours = np.asarray(hours, dtype=float)
    finite_h = hours[np.isfinite(hours)]
    step_h = float(np.median(np.diff(finite_h))) if finite_h.size > 1 else 1.0 / 12
    width = max(1, int(round(STEADY_SMOOTH_H / step_h)) * 2 + 1)
    smooth = _smooth(np.asarray(matrix, dtype=float), width)
    has_data = np.isfinite(np.asarray(matrix, dtype=float)).any(axis=0)
    disturbed = set(int(f) for f in disturbances)
    out: list[dict[str, Any]] = []
    for first, last, _how in segments:
        cols = np.where((frames >= first) & (frames <= last))[0]
        cols = cols[has_data[cols]] if cols.size else cols
        if cols.size < 2:
            continue
        seg = smooth[:, cols]
        scale = np.nanpercentile(np.abs(seg), 90) if np.isfinite(seg).any() else 0.0
        # The panel's own noise: how far a frame's raw profile scatters around
        # the smoothed one, shrunk by the smoothing. A panel resting on few
        # cells or positions is noisier, and its tolerance widens with it, so
        # noise is not read as a sequence of tiny plateaus.
        raw = np.asarray(matrix, dtype=float)[:, cols]
        with np.errstate(all="ignore"):
            resid = np.sqrt(np.nanmean((raw - seg) ** 2, axis=0))
        resid = resid[np.isfinite(resid)]
        noise = float(np.median(resid)) / np.sqrt(width) if resid.size else 0.0
        tol = max(
            STEADY_ABS_TOL.get(value_kind, 0.0),
            STEADY_REL_TOL * float(scale),
            STEADY_NOISE_TOLS * noise,
        )
        seg_h = hours[cols]
        origin_h = hours[frames == first][0] if (frames == first).any() else seg_h[0]
        fits = partial(_fits, seg, tol)

        min_cols = max(2, int(np.ceil(STEADY_MIN_H / step_h)) + 1)
        steady: list[list[int]] = []  # [start index, end index] into cols
        a = 0
        while a + min_cols - 1 < cols.size:
            b = a + min_cols - 1
            if not fits(a, b):
                a += 1
                continue
            # grow: double the step while it fits, then bisect to the last fit
            step = min_cols
            while b + step < cols.size and fits(a, b + step):
                b += step
                step *= 2
            lo, hi = b, min(b + step, cols.size - 1)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if fits(a, mid):
                    lo = mid
                else:
                    hi = mid - 1
            steady.append([a, lo])
            a = lo + 1
        # Back-to-back stretches whose median profiles differ by at most
        # STEADY_MERGE_TOLS x tol are one: a profile drifting within that much
        # is chopped by the greedy fit, not changed.
        merged: list[list[int]] = []
        for st in steady:
            if merged and st[0] == merged[-1][1] + 1 and _profile_gap(
                seg, merged[-1], st
            ) <= STEADY_MERGE_TOLS * tol:
                merged[-1][1] = st[1]
            else:
                merged.append(list(st))
        steady = merged
        steady = [s for s in steady if seg_h[s[1]] - seg_h[s[0]] >= STEADY_MIN_H]
        pieces: list[dict[str, Any]] = []
        cursor = 0
        for n, (s0, s1) in enumerate(steady, start=1):
            if s0 > cursor:
                pieces.append({"i0": cursor, "i1": s0 - 1, "kind": None})
            level = float(np.nanmean(seg[:, s0:s1 + 1]))
            pieces.append({
                "i0": s0, "i1": s1, "kind": "steady", "level": round(level, 4),
                "label": f"S{n} {seg_h[s0] - origin_h:.1f}-{seg_h[s1] - origin_h:.1f} h",
            })
            cursor = s1 + 1
        if cursor <= cols.size - 1:
            pieces.append({"i0": cursor, "i1": cols.size - 1, "kind": None})
        n_steady = len(steady)
        for idx, piece in enumerate(pieces):
            if piece["kind"] is not None:
                continue
            before = any(p["kind"] == "steady" for p in pieces[:idx])
            after = any(p["kind"] == "steady" for p in pieces[idx + 1:])
            span_frames = {int(frames[c]) for c in cols[piece["i0"]:piece["i1"] + 1]}
            short = seg_h[piece["i1"]] - seg_h[piece["i0"]] <= DISTURBANCE_BREAK_H
            if before and after:
                kind = "disturbance" if short and (span_frames & disturbed) else "transition"
            elif after:
                kind = "settling"
            elif n_steady == 0:
                kind = "drifting"
            else:
                kind = "drifting"
            piece["kind"] = kind
            piece["label"] = {"settling": "settling", "transition": "transition",
                              "drifting": "not steady" if n_steady == 0 else "drifting",
                              "disturbance": "disturbance"}[kind]
        for piece in pieces:
            entry = {
                "start_frame": int(frames[cols[piece["i0"]]]),
                "end_frame": int(frames[cols[piece["i1"]]]),
                "kind": piece["kind"],
                "label": piece["label"],
            }
            if "level" in piece:
                entry["level"] = piece["level"]
            out.append(entry)
    return out


def window_check(
    intervals: Sequence[Mapping[str, Any]], first: int, last: int,
) -> dict[str, Any]:
    """How a declared analysis window [first, last] sits on one panel's intervals.

    ``frames_not_steady`` counts the window's frames inside a non-steady
    interval, ``plateaus`` the steady intervals overlapping it (two or more: the
    window spans a transition), ``first_steady_frame`` the earliest steady frame
    in it (None when none).

    Args:
        intervals: One panel's `steady_intervals`.
        first: The window's first frame.
        last: The window's last frame.
    """
    not_steady = 0
    plateaus = 0
    first_steady = None
    for item in intervals:
        lo, hi = max(first, int(item["start_frame"])), min(last, int(item["end_frame"]))
        if hi < lo:
            continue
        if item["kind"] == "steady":
            plateaus += 1
            first_steady = lo if first_steady is None else min(first_steady, lo)
        else:
            not_steady += hi - lo + 1
    return {"frames_not_steady": not_steady, "plateaus": plateaus,
            "first_steady_frame": first_steady}


# ---------------------------------------------------------------------------
# The whole-movie pass data_quality runs
# ---------------------------------------------------------------------------

#: A lineage table read for the timeline: one position's tables, a few columns.
_TIMELINE_RAM_PER_JOB_BYTES = 512 * 2**20
_GROWTH_COLUMN = "growth_rate_sliding_window"


def _timeline_job(
    job: tuple[int, Any, str],
    *,
    config: Mapping[str, Any],
    channels: tuple[str, ...],
    reporters: tuple[str, ...],
    bin_um: float,
    pixel_size_um: float,
    signal_reporters: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Module-level (picklable) worker: one position x split's signals and bins.

    ``reporters`` enter the depth x time bins; ``signal_reporters`` (default:
    ``reporters``) the per-frame background signals.
    """
    import pandas as pd

    from .depth_time import MAP_GROWTH, depth_time_bins, map_reporter_value
    from .lineage_outputs import split_lineage
    from .scope import (
        REPORTER_BACKGROUNDS,
        _depth_um,
        expression_columns,
        expression_value_column,
        read_lineage_csv,
        reporter_columns,
    )

    pos_num, pos_dir, split_token = job
    signals: list[Any] = []
    maps: list[Any] = []
    for channel in channels:
        files = split_lineage(pos_dir, channel, split_token)
        if files is None or not files.updated_csv.exists():
            continue
        csv = files.updated_csv
        wanted = ("trackID", "frame", "y", "area", _GROWTH_COLUMN,
                  *(c for r in {*reporters, *signal_reporters}
                    for c in reporter_columns(r)))
        table = read_lineage_csv(csv, wanted=wanted, required=("frame", "y"))
        if table is None:
            continue
        here = tuple(r for r in reporters
                     if all(c in table.columns for c in reporter_columns(r)))
        # `per_frame_signals` reads each background column that is there, so a
        # table measured before one background still gives the switch search its
        # per-frame backgrounds.
        sig = per_frame_signals(table, reporters=signal_reporters or reporters)
        if not sig.empty:
            sig.insert(0, "channel", channel)
            sig.insert(0, "position", int(pos_num))
            signals.append(sig)
        depth = _depth_um(config, position_name(int(pos_num)),
                          pd.to_numeric(table["y"], errors="coerce").to_numpy(float),
                          pixel_size_um)
        values: dict[str, Any] = {}
        if _GROWTH_COLUMN in table.columns:
            values[MAP_GROWTH] = pd.to_numeric(table[_GROWTH_COLUMN], errors="coerce")
        for reporter in here:
            every = expression_columns(table, reporter)
            for bg in REPORTER_BACKGROUNDS:
                values[map_reporter_value(reporter, bg)] = every[
                    expression_value_column(bg)]
        if values:
            m = depth_time_bins(depth, table["frame"], values, bin_um=bin_um)
            m.insert(0, "channel", channel)
            m.insert(0, "position", int(pos_num))
            maps.append(m)
    return {
        "signals": pd.concat(signals, ignore_index=True) if signals else pd.DataFrame(),
        "maps": pd.concat(maps, ignore_index=True) if maps else pd.DataFrame(),
    }


def declared_switches(
    config: Mapping[str, Any], first_frame: int,
) -> tuple[list[int], str | None]:
    """``(frames, source)``: the switches the user declared after *first_frame*.

    The condition timeline (``movies.timelapse_labels``) when it names any, else
    each declared split's first frame (``splits.split_ranges``), else none.

    Args:
        config: The experiment config.
        first_frame: The movie's first analysed frame (a switch there is the start).
    """
    from .scope import _resolve_split_ranges, condition_timeline

    timeline = sorted({f for _n, f in condition_timeline(config) if f > first_frame})
    if timeline:
        return timeline, "movies.timelapse_labels"
    starts = sorted({s for _n, s, _e in _resolve_split_ranges(config) if s > first_frame})
    if starts:
        return starts, "splits.split_ranges"
    return [], None


def measure_timeline(
    config: Mapping[str, Any],
    source_dir: Any,
    positions: Sequence[tuple[int, Any]],
    split_order: Sequence[str],
) -> dict[str, Any]:
    """The whole-movie switch and steady-state measurement over *positions*.

    Returns ``{"medium_switch": block, "steady_state": block, "signals": table,
    "hours": {frame: h}}``: the two verdict blocks (advisory; ``evaluated``
    false with a ``reason`` when there was nothing to read) and what the
    switch figure draws.

    Args:
        config: The experiment config.
        source_dir: The experiment's source directory (a Path).
        positions: ``(position number, Tracking/PosNN dir)`` for every position
            to read: all selected positions, not a QC sample, so the panels are
            the maps' panels.
        split_order: The split tokens tracking wrote, in order.
    """
    from functools import partial as _partial
    from pathlib import Path

    import pandas as pd

    from .depth_time import MAP_GROWTH, depth_time_panels
    from .factors import (
        POOLED_AXIS,
        REPORTER_FLAG_COLUMN,
        experiment_cell_groups,
        group_map_or_pooled,
        member_cell_identity,
        replicate_gate,
        reporter_exclusions,
        reporter_row_mask,
        sparse_channel_pairs,
        sparse_row_mask,
    )
    from .io import growth_time_clock
    from .parallel import run_jobs_parallel
    from .scope import (
        ANALYSIS_DIR_NAME,
        _resolve_pixel_size_um,
        _resolve_split_ranges,
        _section,
        growth_channels,
        reporter_channels,
        reporter_table_refusal,
    )

    source_dir = Path(source_dir)
    base: dict[str, Any] = {
        "advisory": True, "gates_verdict": False, "thresholds": thresholds(),
    }
    none: dict[str, Any] = {
        "medium_switch": {**base, "evaluated": False},
        "steady_state": {**base, "evaluated": False},
        "signals": pd.DataFrame(), "hours": {},
    }
    channels = tuple(growth_channels(config))
    # Every reporter's per-frame backgrounds feed the switch search; the maps
    # take reporters only when every table holds every reporter column, so a
    # table measured before one background leaves the maps without reporter
    # values instead of pooling some positions' values with none of others'.
    signal_reporters = tuple(reporter_channels(config))
    reporters = signal_reporters
    if reporters and reporter_table_refusal(
        [d for _p, d in positions], channels, split_order, reporters
    ):
        reporters = ()
    raw_bin = _section(config, "growth_depth_analysis").get("depth_bin_microns")
    bin_um = float(raw_bin if raw_bin is not None else 2.0)
    jobs = [(int(p), Path(d), tok) for p, d in positions for tok in split_order]
    results, _failures = run_jobs_parallel(
        jobs,
        _partial(_timeline_job, config=config, channels=channels, reporters=reporters,
                 signal_reporters=signal_reporters,
                 bin_um=bin_um, pixel_size_um=_resolve_pixel_size_um(config)),
        config=config, ram_per_job_bytes=_TIMELINE_RAM_PER_JOB_BYTES,
        dashboard_title="data_quality · timeline",
    )
    analysis = source_dir / ANALYSIS_DIR_NAME
    identity, _src = member_cell_identity(source_dir, dict(config), analysis)
    gate = replicate_gate(config)
    # A reporter-only exclusion leaves the reporter values' group
    # panels, as the maps' own panels do, so a recorded steady interval describes
    # the panel drawn under the same key; growth panels are untouched.
    reporter_out = reporter_exclusions(config) if reporters else {}
    sig_parts, map_parts = [], []
    for job, res in zip(jobs, results, strict=False):
        if not isinstance(res, dict):
            continue
        if not res["signals"].empty:
            sig_parts.append(res["signals"])
        m = res["maps"]
        if not m.empty:
            m = experiment_cell_groups(m, identity)
            pairs = sparse_channel_pairs(analysis, job[2], gate).pairs
            map_parts.append(m.assign(
                left_out=sparse_row_mask(m, pairs).to_numpy(),
                **{REPORTER_FLAG_COLUMN: reporter_row_mask(m, reporter_out).to_numpy()},
            ))
    if not sig_parts:
        why = "no lineage table could be read"
        return {**none,
                "medium_switch": {**none["medium_switch"], "reason": why},
                "steady_state": {**none["steady_state"], "reason": why}}
    signals = pd.concat(sig_parts, ignore_index=True)
    maps = pd.concat(map_parts, ignore_index=True) if map_parts else pd.DataFrame()
    frames = np.arange(int(signals["frame"].min()), int(signals["frame"].max()) + 1)
    grid = pd.DataFrame({
        "position": np.repeat(sorted(signals["position"].unique()), len(frames)),
        "frame": np.tile(frames, signals["position"].nunique()),
    })
    timed = growth_time_clock(grid, source_dir, config)
    hours_arr = timed.groupby("frame")["hours"].median().reindex(frames).to_numpy(float)
    hours = {int(f): float(h) for f, h in zip(frames, hours_arr, strict=True)}
    step_h = float(np.nanmedian(np.diff(hours_arr))) if len(frames) > 1 else 1.0

    # Medium switches
    disturbances = shared_disturbances(signals)
    per_pos = signals.groupby(["position", "frame"])["elongation_per_frame"].mean()
    elongation = per_pos.groupby("frame").median() / step_h
    changes = growth_changes(elongation, hours, exclude=[d["frame"] for d in disturbances])
    candidates = switch_candidates(disturbances, changes, hours)
    declared, declared_source = declared_switches(config, int(frames[0]))
    unchecked = uncheckable_switches(declared, signals["frame"].unique(), hours)
    medium_switch = {
        **base, "evaluated": True,
        "declared_switches": declared, "declared_source": declared_source,
        # Declared switches with no tracked frame after them: not judged.
        "declared_unchecked": unchecked,
        "disturbances": disturbances, "growth_changes": changes,
        "candidates": candidates,
        "agrees_with_declared": agrees_with_declared(
            candidates, [f for f in declared if f not in unchecked]
        ),
        "n_positions": int(signals["position"].nunique()),
    }

    # Steady state, per panel of the depth x time view
    boundaries = declared or [c["frame"] for c in candidates
                              if c["kind"] == "disturbance_and_growth_change"]
    starts = [int(frames[0]), *[int(b) for b in boundaries if b > frames[0]]]
    segments = [
        (s, (starts[i + 1] - 1) if i + 1 < len(starts) else int(frames[-1]),
         "start" if i == 0 else "switch")
        for i, s in enumerate(starts)
    ]
    try:
        axis, cm_map = group_map_or_pooled(
            source_dir, dict(config), sorted({int(p) for p, _d in positions})
        )
    except ValueError as exc:  # no sheet, or an unresolved grouping axis
        steady = {**base, "evaluated": False, "reason": f"grouping unavailable: {exc}"}
        return {"medium_switch": medium_switch, "steady_state": steady,
                "signals": signals, "hours": hours}
    pooled = axis.name == POOLED_AXIS.name
    panels_out: dict[str, dict[str, dict[str, list[dict[str, Any]]]]] = {}
    for channel in sorted(pd.unique(maps["channel"]), key=str) if not maps.empty else []:
        for col in sorted(c for c in maps.columns if c.endswith("_median")):
            value = col[: -len("_median")]
            for key, _title, rows in depth_time_panels(
                maps, value, dict(cm_map), pooled=pooled, channel=str(channel),
                axis=axis,
            ):
                matrix = rows.pivot_table(
                    index="depth_bin_center_um", columns="frame", values="value",
                    aggfunc="first",
                ).reindex(columns=frames)
                intervals = steady_intervals(
                    matrix.to_numpy(float), frames, hours_arr, segments,
                    value_kind="growth" if value == MAP_GROWTH else "reporter",
                    disturbances=[d["frame"] for d in disturbances],
                )
                panels_out.setdefault(str(channel), {}).setdefault(value, {})[key] = intervals
    windows = []
    for name, first, last in _resolve_split_ranges(config):
        per_panel = {
            f"{ch}/{key}": window_check(iv, first, last)
            for ch, by_value in panels_out.items()
            for key, iv in by_value.get(MAP_GROWTH, {}).items()
        }
        if not per_panel:
            continue
        windows.append({
            "split": name, "window": [first, last],
            "frames_not_steady_max": max(v["frames_not_steady"] for v in per_panel.values()),
            "plateaus_max": max(v["plateaus"] for v in per_panel.values()),
            "per_panel": per_panel,
        })
    steady = {
        **base, "evaluated": bool(panels_out),
        "basis": (f"depth profile ({bin_um:g} um bins) of each panel of the depth x "
                  "time maps: a group median, or a position when not grouped"),
        "segments": [{"start_frame": s, "end_frame": e, "starts_at": how}
                     for s, e, how in segments],
        "segment_source": declared_source or ("detected" if boundaries else None),
        "panels": panels_out,
        "windows": windows,
    }
    if not panels_out:
        from .depth_time import MIN_CELLS_PER_BIN

        steady["reason"] = (
            "no growth or reporter values in the lineage tables" if maps.empty
            else f"no depth bin holds {MIN_CELLS_PER_BIN} measured cell-frames"
        )
    return {"medium_switch": medium_switch, "steady_state": steady,
            "signals": signals, "hours": hours}


def switch_summary(block: Mapping[str, Any]) -> str:
    """One line on the medium switch, for the stage message and ``status``.

    Args:
        block: The verdict's ``medium_switch`` block.
    """
    if not block.get("evaluated"):
        return f"medium switch: not evaluated ({block.get('reason', 'no data')})"
    cands = block.get("candidates") or []
    words = {"disturbance_and_growth_change": "disturbance + growth change",
             "disturbance_only": "disturbance only",
             "growth_change_only": "growth change only"}
    found = ", ".join(f"{c['frame']} ({words.get(c['kind'], c['kind'])})" for c in cands)
    declared = block.get("declared_switches") or []
    agree = block.get("agrees_with_declared")
    unchecked = block.get("declared_unchecked") or []
    tail = (
        "no switch declared" if not declared
        else f"declared {', '.join(str(f) for f in declared)}: "
        + ("cannot be checked" if agree is None else "agrees" if agree else "does NOT agree")
        + (f" ({', '.join(str(f) for f in unchecked)} not tracked after the switch)"
           if unchecked else "")
    )
    return f"medium switch: candidates at frame {found or 'none'}; {tail}"


def window_summaries(block: Mapping[str, Any]) -> list[str]:
    """One line per declared analysis window against the steady intervals.

    Args:
        block: The verdict's ``steady_state`` block.
    """
    lines = []
    for w in block.get("windows") or []:
        first, last = w["window"]
        n = int(w.get("frames_not_steady_max") or 0)
        plateaus = int(w.get("plateaus_max") or 0)
        if n == 0 and plateaus <= 1:
            state = "steady throughout"
        elif n == 0:
            state = f"steady, but spans {plateaus} plateaus"
        else:
            state = f"up to {n} frame(s) not steady in some panel"
        lines.append(f"steady state: {w['split']} window {first}-{last}: {state}")
    return lines


def draw_switch_figure(
    signals: Any, hours: Mapping[int, float], block: Mapping[str, Any], out_path: Any,
) -> bool:
    """``data_quality_medium_switch``: the traces the switch detector read.

    Cell size (median ln area) and elongation rate per position (thin) and over
    positions (black), and each background level minus its own median when the
    tables carry any; a line at each declared switch (black, dashed), shared
    disturbance (orange) and growth change (purple). Returns False when there is
    nothing to draw.

    Args:
        signals: The per-position, per-frame signals (`per_frame_signals` rows).
        hours: Absolute frame -> hours.
        block: The verdict's ``medium_switch`` block.
        out_path: Where the PNG goes (a Path).
    """
    import pandas as pd
    from matplotlib.figure import Figure

    from .plotting import (
        PLOT_DPI,
        _apply_plot_style,
        _save_figure_atomic,
        active_footnote,
        wrap_footnote,
    )

    if signals is None or signals.empty or not block.get("evaluated"):
        return False
    step = float(np.nanmedian(np.diff(sorted(hours.values())))) if len(hours) > 1 else 1.0
    per_pos = signals.groupby(["position", "frame"]).mean(numeric_only=True).reset_index()
    # Every frame of the range, so an untracked stretch breaks the line instead
    # of being bridged by it.
    full = pd.MultiIndex.from_product(
        [sorted(per_pos["position"].unique()), sorted(hours)], names=["position", "frame"]
    )
    per_pos = per_pos.set_index(["position", "frame"]).reindex(full).reset_index()
    per_pos["hours"] = per_pos["frame"].map(hours)
    per_pos["elongation_per_h"] = per_pos["elongation_per_frame"] / step
    backgrounds = [c for c in per_pos.columns if c.startswith("background_")]
    rows = [("log_area", "Median ln cell area"),
            ("elongation_per_h", "Elongation rate (h⁻¹)")]
    if backgrounds:
        rows.append(("_background", "Background minus its median (counts)"))
    fig = Figure(figsize=(10, 2.4 * len(rows) + 1.2))
    axes = fig.subplots(len(rows), 1, sharex=True)
    axes = np.atleast_1d(axes)
    for ax, (col, label) in zip(axes, rows, strict=True):
        if col == "_background":
            for bcol in backgrounds:
                for _p, r in per_pos.groupby("position"):
                    ax.plot(r["hours"], r[bcol] - r[bcol].median(), lw=0.5, alpha=0.5)
        else:
            for _p, r in per_pos.groupby("position"):
                ax.plot(r["hours"], r[col], color="#9a9a9a", lw=0.5, alpha=0.6)
            med = per_pos.groupby("frame")[col].median().reindex(sorted(hours))
            ax.plot([hours.get(int(f), np.nan) for f in med.index], med.to_numpy(),
                    color="black", lw=1.2)
        for f in block.get("declared_switches") or []:
            ax.axvline(hours.get(int(f), np.nan), color="black", ls="--", lw=1.0)
        for d in block.get("disturbances") or []:
            ax.axvline(hours.get(int(d["frame"]), np.nan), color="#ff5a1f", lw=1.2)
        for c in block.get("growth_changes") or []:
            ax.axvline(hours.get(int(c["frame"]), np.nan), color="#8e44ad", lw=1.2)
        _apply_plot_style(ax, ylabel=label)
    axes[-1].set_xlabel("hours")
    fig.suptitle(
        "Medium switch: dashed = declared, orange = shared disturbance, "
        "purple = growth change", fontsize=10,
    )
    fig.tight_layout(rect=(0, 0, 1, 0.96))
    # The summary rides the stamped foot caption, the one text at the foot.
    # exclusion-footnote-exempt: per-position traces, not a level statistic; the
    # gate here only feeds the steady-state panels, which growth_depth_analysis
    # draws under active_exclusions.
    with active_footnote(wrap_footnote(fig, switch_summary(block))):
        _save_figure_atomic(fig, out_path, dpi=PLOT_DPI)
    return True
