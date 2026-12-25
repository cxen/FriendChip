"""Where a timelapse's medium switched, and where each stretch of it is steady.

``data_quality`` measures both over the whole movie. Advisory:
they never write the config, and the verdict records the thresholds below.

**Medium switches.** A *disturbance* is a frame where most positions jump at once in
cell area or background. A *growth change* is a step in the elongation rate. The first
followed by the second within ``SWITCH_RESPONSE_H`` is the strongest candidate.

**Steady state** is judged on the depth profile, because a chamber mean can hold still
while a deep zone changes. A stretch is steady when nearly every frame's smoothed
profile lies within the tolerance of the stretch's median profile, for at least
``STEADY_MIN_H``.

**At each declared switch**, `switch_cohort` follows its cells and
`_switch_evidence` sets what happened beside the usual.

`find_shared_disturbances` also labels the growth windows that hold a disturbance.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from functools import partial
from itertools import pairwise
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
#: A position's usual change is judged from at least this many changes between
#: consecutive frames; with fewer none of its jumps is told from it.
_MIN_JUMPS = 3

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
#: How long before and after a declared switch the followed cells are compared
#: with every cell. Measured on six positions of a co-culture experiment,
#: 2026-11-26, as the share of the starting cells followed: 55% to
#: 82% over half an hour each side, 40% to 74% over one, 25% to 65% over two. A
#: longer window leaves fewer of the first cells; one hour still holds an answer
#: that takes half an hour to arrive.
SWITCH_COHORT_H = 1.0
#: The hours of movie each switch's figure shows on either side. Drawing only: no
#: number in the verdict reads it.
SWITCH_VIEW_H = 3.0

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


def _steady_value_kind(value: str) -> str | None:
    """Which `STEADY_ABS_TOL` floor a depth x time value takes: ``growth`` for
    the growth rate, ``reporter`` for a reporter's value (one outside
    `NOT_REPORTER_VALUES`), None for a value that is neither (the speed toward
    the exit), which has no floor and is not judged."""
    from .depth_time import MAP_GROWTH, NOT_REPORTER_VALUES

    if value == MAP_GROWTH:
        return "growth"
    return None if value in NOT_REPORTER_VALUES else "reporter"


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
        "switch_cohort_h": SWITCH_COHORT_H,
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


#: The per-frame tracking events `tracking_counts` counts, each with the count its
#: rate is a share of: the frame's cells, the frame before's, or the links between.
TRACKING_RATES = {
    "births_without_mother": "n_cells",
    "ends_without_division": "cells_before",
    "steps_over_gate": "links",
}


def tracking_counts(
    table: Any,
    *,
    max_rate_per_h: float,
    nominal_min: float,
    frame_minutes: Mapping[int, float] | None = None,
) -> Any:
    """One lineage table's tracking events per frame, each on the step that ends there.

    Returns a pandas DataFrame with ``frame``, ``cells_before`` (cells on the frame
    before), ``links`` (tracks on both frames), ``steps_over_gate`` (links whose change
    in ln area is faster than the growth gate allows), ``births_without_mother``
    (tracks that start here and name no mother) and ``ends_without_division`` (tracks
    whose last frame was the one before and that no track names as mother; a cell that
    left by the chamber's opening is one). Only frames whose previous frame the table
    also holds: on its first, every track would be a birth. The last two are absent
    without a ``trackID_mother`` column; empty without ``trackID``.

    Args:
        table: A lineage per-cell table (a pandas DataFrame) with ``trackID``,
            ``frame``, ``area`` and ``trackID_mother``. Not modified.
        max_rate_per_h: The growth gate, the fastest change in ln area per hour.
        nominal_min: The configured minutes between frames.
        frame_minutes: The position's recorded ``{frame: minutes}``. The gate is a
            rate, so a pause in the imaging allows a larger step.
    """
    import pandas as pd

    from friendchip.io.frame_times import frame_time_axis

    from .io import restore_track_identity

    if "trackID" not in table.columns:
        return pd.DataFrame()
    # The mothers name the lineage stage's ids, not a jump-gate segment's.
    rows = restore_track_identity(table, pre_jump_only=False)
    wanted = [
        c for c in ("trackID", "frame", "area", "trackID_mother") if c in rows.columns
    ]
    rows = rows[wanted].apply(pd.to_numeric, errors="coerce")
    rows = rows.dropna(subset=["trackID", "frame"]).sort_values(["trackID", "frame"])
    cells = rows.groupby("frame").size()
    frames = cells.index[(cells.index - 1).isin(cells.index)]
    out = pd.DataFrame({"cells_before": cells.reindex(frames - 1).to_numpy()}, frames)
    to_x, _source = frame_time_axis(
        rows["frame"].to_numpy(int), frame_minutes, nominal_min
    )
    at = pd.Series(np.asarray(to_x(rows["frame"].to_numpy(int)), float), rows.index)
    linked = rows["trackID"].eq(rows["trackID"].shift()) & rows["frame"].diff().eq(1)
    with np.errstate(divide="ignore", invalid="ignore"):
        step = np.log(rows["area"]).diff().abs()
    over = linked & (step > max_rate_per_h * nominal_min / 60 * at.diff())

    def per_frame(events: Any) -> np.ndarray:
        return events.value_counts().reindex(frames, fill_value=0).to_numpy(int)

    out["links"] = per_frame(rows.loc[linked, "frame"])
    out["steps_over_gate"] = per_frame(rows.loc[over, "frame"])
    if "trackID_mother" in rows.columns:
        tracks = rows.groupby("trackID").agg(
            first=("frame", "min"),
            last=("frame", "max"),
            mother=("trackID_mother", "first"),
        )
        out["births_without_mother"] = per_frame(
            tracks.loc[tracks["mother"].isna(), "first"]
        )
        divided = tracks.index.isin(tracks["mother"].dropna())
        out["ends_without_division"] = per_frame(tracks.loc[~divided, "last"] + 1)
    out.index = out.index.astype(int)
    return out.rename_axis("frame").reset_index()


def switch_cohort(table: Any, switch: int, steps: int) -> dict[str, Any] | None:
    """Every cell's elongation either side of *switch*, and the followed cells'.

    The pooled rate also moves when slow cells arrive or fast ones leave. The cohort is
    the cells on the window's first frame whose family (``trackID_mother``) has a cell
    on every frame of the window. Following one trackID would choose the cells that did
    not divide, the slow growers.

    Both rates are the frame's median elongation (`per_frame_signals`), averaged over
    *steps* frame steps on each side. The step that ends on the switch frame is left
    out, because a focus or pressure jump lands there.

    Returns ``all_cells_before`` / ``all_cells_after`` / ``cohort_before`` /
    ``cohort_after`` (change in ln area per frame, or None), and the counts
    ``cells_at_start``, ``cells_followed``, ``cells_at_end`` and
    ``cohort_cells_at_end``. ``{"reason": ...}`` when the table cannot link a cell to
    its daughters. None when it lacks either end of the window.

    Args:
        table: A lineage per-cell table (a pandas DataFrame) with ``trackID``,
            ``frame``, ``area`` and ``trackID_mother``. Not modified.
        switch: The first frame in the new medium.
        steps: Frame steps to read on each side.
    """
    import pandas as pd

    from .io import restore_track_identity

    lo, hi = int(switch) - int(steps) - 1, int(switch) + int(steps)
    frame = pd.to_numeric(table["frame"], errors="coerce")
    rows = table[frame.between(lo, hi)]
    if not {lo, hi} <= set(frame[rows.index]):
        return None
    absent = [c for c in ("trackID", "trackID_mother") if c not in table.columns]
    if absent:
        return {
            "reason": f"the lineage table has no {' or '.join(absent)} column, "
            "so a cell cannot be followed through its divisions"
        }
    # The mothers name the lineage stage's ids, not a jump-gate segment's.
    rows = restore_track_identity(rows)
    rows = pd.DataFrame(
        {
            c: pd.to_numeric(rows[c], errors="coerce")
            for c in ("trackID", "frame", "area", "trackID_mother")
        }
    )
    rows = rows[rows["trackID"].notna() & (rows["area"] > 0)]
    tracks = (
        rows.groupby("trackID")
        .agg(start=("frame", "min"), mother=("trackID_mother", "first"))
        .sort_values("start")
    )  # a mother before her daughters
    family: dict[float, float] = {}
    for track, start, mother in tracks.itertuples():
        founder = track if start == lo else family.get(mother)
        if founder is not None:
            family[track] = founder
    of = rows["trackID"].map(family)
    seen = rows["frame"].groupby(of).nunique()
    cohort = rows[of.isin(seen.index[seen == hi - lo + 1])]

    def sides(part: Any) -> tuple[float | None, float | None]:
        if part.empty:
            return None, None
        rate = per_frame_signals(part).set_index("frame")["elongation_per_frame"]
        before = float(rate[(rate.index > lo) & (rate.index < switch)].mean())
        after = float(rate[rate.index > switch].mean())
        return (
            before if np.isfinite(before) else None,
            after if np.isfinite(after) else None,
        )

    all_before, all_after = sides(rows)
    cohort_before, cohort_after = sides(cohort)
    return {
        "all_cells_before": all_before,
        "all_cells_after": all_after,
        "cohort_before": cohort_before,
        "cohort_after": cohort_after,
        "cells_at_start": int((rows["frame"] == lo).sum()),
        "cells_followed": int((cohort["frame"] == lo).sum()),
        "cells_at_end": int((rows["frame"] == hi).sum()),
        "cohort_cells_at_end": int((cohort["frame"] == hi).sum()),
    }


def _robust_z(values: np.ndarray, floor: float) -> np.ndarray:
    """Each value's distance from the median in units of 1.4826 x MAD (floored)."""
    finite = values[np.isfinite(values)]
    if finite.size < _MIN_JUMPS:
        return np.full_like(values, np.nan, dtype=float)
    med = float(np.median(finite))
    mad = 1.4826 * float(np.median(np.abs(finite - med)))
    return (values - med) / max(mad, floor)


def shared_disturbances(signals: Any) -> list[dict[str, Any]]:
    """Frames where most positions jump at once:
    ``[{frame, last_frame, positions, of, signals}]``.

    *signals* holds ``position``, ``frame`` and the signal columns of
    `per_frame_signals` (several channels of one position may be present; their
    rows are averaged per frame first). A position jumps at frame f when the
    change from its previous frame (f-1, which must be present) has a robust z of
    at least `DISTURBANCE_Z`. Consecutive disturbed frames are one event, every
    frame from ``frame`` to ``last_frame`` disturbed. Sorted by frame.

    Args:
        signals: A pandas DataFrame of per-position, per-frame signals.
    """
    if signals is None or signals.empty:
        return []
    columns = [
        c for c in signals.columns if c == "log_area" or c.startswith("background_")
    ]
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
                    entry = hits.setdefault(
                        int(f), {"positions": set(), "signals": set()}
                    )
                    entry["positions"].add(pos)
                    entry["signals"].add(col)
    events: list[dict[str, Any]] = []
    for f in sorted(hits):
        if len(hits[f]["positions"]) < need:
            continue
        if events and f - events[-1]["last_frame"] <= 1:
            events[-1]["last_frame"] = f
            events[-1]["positions"] = max(
                events[-1]["positions"], len(hits[f]["positions"])
            )
            events[-1]["signals"] = sorted(
                set(events[-1]["signals"]) | hits[f]["signals"]
            )
            continue
        events.append(
            {
                "frame": f,
                "last_frame": f,
                "positions": len(hits[f]["positions"]),
                "of": n,
                "signals": sorted(hits[f]["signals"]),
            }
        )
    return events


def growth_changes(
    series: Any,
    hours: Mapping[int, float],
    *,
    exclude: Iterable[int] = (),
) -> list[dict[str, Any]]:
    """Steps in a per-frame rate series (h^-1): ``[{frame, before_per_h, after_per_h}]``.

    Binary segmentation into stretches of constant mean: a stretch is cut at the
    frame that best separates two means, when each side spans at least
    `ONSET_MIN_SEGMENT_H`, the means differ by at least `ONSET_MIN_EFFECT_PER_H`
    and the step's t statistic reaches `ONSET_T`; each side is then searched
    again. A frame in *exclude* (every frame of a disturbance, whose area jump
    is not growth: `disturbed_frames`) is left out of the series. The frame reported is the first after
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
            if not (
                np.isfinite(t_h[k - 1])
                and np.isfinite(t_h[lo])
                and np.isfinite(t_h[hi - 1])
            ):
                continue
            if (
                t_h[k - 1] - t_h[lo] < ONSET_MIN_SEGMENT_H
                or t_h[hi - 1] - t_h[k] < ONSET_MIN_SEGMENT_H
            ):
                continue
            a, b = values[lo:k], values[k:hi]
            diff = float(b.mean() - a.mean())
            sd = float(
                np.sqrt(
                    (a.var(ddof=1) * (a.size - 1) + b.var(ddof=1) * (b.size - 1))
                    / max(a.size + b.size - 2, 1)
                )
            )
            t = (
                abs(diff) / (sd * np.sqrt(1 / a.size + 1 / b.size))
                if sd > 0
                else np.inf
            )
            if (
                abs(diff) >= ONSET_MIN_EFFECT_PER_H
                and t >= ONSET_T
                and (best is None or t > best[0])
            ):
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
        before = values[bounds[i - 1] : k]
        after = values[k : bounds[i + 1]]
        out.append(
            {
                "frame": int(frames[k]),
                "before_per_h": round(float(before.mean()), 4),
                "after_per_h": round(float(after.mean()), 4),
            }
        )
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
            out.append(
                {
                    "frame": int(d["frame"]),
                    "kind": "disturbance_and_growth_change",
                    "growth_change_frame": int(answer["frame"]),
                }
            )
        else:
            out.append({"frame": int(d["frame"]), "kind": "disturbance_only"})
    for c in changes:
        if int(c["frame"]) not in used:
            out.append({"frame": int(c["frame"]), "kind": "growth_change_only"})
    return sorted(out, key=lambda e: e["frame"])


def uncheckable_switches(
    declared: Sequence[int],
    tracked: Iterable[int],
    hours: Mapping[int, float],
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
        near = [
            g
            for g in have
            if g >= f
            and h0 is not None
            and hours.get(g, np.inf) - h0 <= SWITCH_RESPONSE_H
        ]
        if len(near) < 2:
            out.append(int(f))
    return out


def _switch_near(frame: int, switches: Iterable[int]) -> int | None:
    """The one of *switches* nearest to *frame*, within `SWITCH_AGREE_FRAMES`
    of it (the earlier of two as near), or None."""
    near = [int(s) for s in switches if abs(int(s) - int(frame)) <= SWITCH_AGREE_FRAMES]
    return min(near, key=lambda s: (abs(s - int(frame)), s), default=None)


def agrees_with_declared(
    candidates: Sequence[Mapping[str, Any]],
    declared: Sequence[int],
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
    found = [c["frame"] for c in candidates]
    return all(_switch_near(f, found) is not None for f in declared) and all(
        _switch_near(c["frame"], declared) is not None
        for c in candidates
        if c["kind"] == "disturbance_and_growth_change"
    )


def _fits(seg: np.ndarray, tol: float, i0: int, i1: int) -> bool:
    """Whether frames [i0, i1] of *seg* (bins x frames) are one steady stretch:
    `STEADY_FRAME_QUANTILE` of its frames within *tol* (rms over bins) of the
    stretch's own median profile."""
    import warnings

    block = seg[:, i0 : i1 + 1]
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
        pa = np.nanmedian(seg[:, a[0] : a[1] + 1], axis=1)
        pb = np.nanmedian(seg[:, b[0] : b[1] + 1], axis=1)
    both = np.isfinite(pa) & np.isfinite(pb)
    return float(np.sqrt(np.mean((pa[both] - pb[both]) ** 2))) if both.any() else np.inf


def _smooth(matrix: np.ndarray, width: int) -> np.ndarray:
    """A centred rolling median over frames (columns), NaN-aware."""
    if width <= 1:
        return matrix
    half = width // 2
    out = np.full_like(matrix, np.nan, dtype=float)
    for j in range(matrix.shape[1]):
        block = matrix[:, max(0, j - half) : j + half + 1]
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
            switches; ``how`` is ``switch`` or ``start`` (the movie's first frame). No
            interval crosses a segment.
        value_kind: ``growth`` or ``reporter``: which `STEADY_ABS_TOL` floor.
        disturbances: Every frame of the shared disturbances, each event's
            whole span (`disturbed_frames`).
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
            if (
                merged
                and st[0] == merged[-1][1] + 1
                and _profile_gap(seg, merged[-1], st) <= STEADY_MERGE_TOLS * tol
            ):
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
            level = float(np.nanmean(seg[:, s0 : s1 + 1]))
            pieces.append(
                {
                    "i0": s0,
                    "i1": s1,
                    "kind": "steady",
                    "level": round(level, 4),
                    "label": f"S{n} {seg_h[s0] - origin_h:.1f}-{seg_h[s1] - origin_h:.1f} h",
                }
            )
            cursor = s1 + 1
        if cursor <= cols.size - 1:
            pieces.append({"i0": cursor, "i1": cols.size - 1, "kind": None})
        n_steady = len(steady)
        for idx, piece in enumerate(pieces):
            if piece["kind"] is not None:
                continue
            before = any(p["kind"] == "steady" for p in pieces[:idx])
            after = any(p["kind"] == "steady" for p in pieces[idx + 1 :])
            span_frames = {int(frames[c]) for c in cols[piece["i0"] : piece["i1"] + 1]}
            short = seg_h[piece["i1"]] - seg_h[piece["i0"]] <= DISTURBANCE_BREAK_H
            if before and after:
                kind = (
                    "disturbance"
                    if short and (span_frames & disturbed)
                    else "transition"
                )
            elif after:
                kind = "settling"
            elif n_steady == 0:
                kind = "drifting"
            else:
                kind = "drifting"
            piece["kind"] = kind
            piece["label"] = {
                "settling": "settling",
                "transition": "transition",
                "drifting": "not steady" if n_steady == 0 else "drifting",
                "disturbance": "disturbance",
            }[kind]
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
    intervals: Sequence[Mapping[str, Any]],
    first: int,
    last: int,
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
    return {
        "frames_not_steady": not_steady,
        "plateaus": plateaus,
        "first_steady_frame": first_steady,
    }


# ---------------------------------------------------------------------------
# The whole-movie pass data_quality runs
# ---------------------------------------------------------------------------

#: A timeline worker's fixed footprint (interpreter, numpy, pandas), and the
#: admission when no table a job reads can be measured.
_TIMELINE_RAM_BASE_BYTES = 512 * 2**20
#: Worker RAM per byte of the lineage CSVs one job reads. A job reads a few
#: columns (`read_lineage_csv`'s ``usecols``), so its peak grows with the
#: table's rows, which its bytes track. Measured 2026-12-11 on a 24-column
#: lineage table of a co-culture experiment, above a ~120 MiB
#: interpreter: the movie-signals read took 0.7x to 0.9x the table's bytes
#: (36 and 179 MiB tables), a split's read of nine columns with its depth x
#: time bins 1.4x to 1.8x. 2 covers both; a reporter table, which reads more
#: columns, has the floor's spare ~390 MiB beside it.
_TIMELINE_RAM_PER_CSV_BYTE = 2.0
_GROWTH_COLUMN = "growth_rate_sliding_window"
#: The split slot of the one timeline job per position that reads the per-frame
#: signals of each channel tracked over the whole movie from the movie's own
#: table. No split's token has a space or a parenthesis.
MOVIE_SIGNALS = "(whole movie)"


def _unread_split(split_token: str) -> str | None:
    """A ``tables_not_read`` entry's split: the token, or None for the whole
    movie's table (`MOVIE_SIGNALS`)."""
    return None if split_token == MOVIE_SIGNALS else split_token


def _timeline_job(
    job: tuple[int, Any, str],
    *,
    config: Mapping[str, Any],
    channels: tuple[str, ...],
    reporters: tuple[str, ...],
    bin_um: float,
    pixel_size_um: float,
    signal_reporters: tuple[str, ...] = (),
    switches: tuple[int, ...] = (),
    cohort_steps: int = 0,
    frame_minutes: Mapping[int, Mapping[int, float]] | None = None,
) -> dict[str, Any]:
    """Worker for one position x split: its signals and depth x time bins.

    ``reporters`` enter the bins; ``signal_reporters`` (default: ``reporters``) the
    per-frame background signals.

    On a channel tracked over the whole movie, a split's job gives only its bins, from
    the split's cut. The per-frame signals come from the job whose split slot is
    `MOVIE_SIGNALS`, which reads the movie's own table. That table also holds the frames
    between two splits, where a medium switch often falls.

    Each of ``switches`` is measured by `switch_cohort` over ``cohort_steps`` frame
    steps a side, and with any of them the signals carry `tracking_counts`, timed by
    ``frame_minutes`` (position to recorded ``{frame: minutes}``).

    ``jumps`` is what the search for shared disturbances reads (`_jump_signals`).
    ``windows`` counts the split's growth windows labelled with one (`_label_counts`).

    ``not_read`` names each table that could not be read. The job goes on without it.
    """
    import pandas as pd

    from .back_wall import chamber_frames
    from .depth_time import MAP_GROWTH, depth_time_bins, map_reporter_value
    from .lineage_outputs import channel_lineages, split_lineage
    from .scope import (
        REPORTER_BACKGROUNDS,
        _depth_um,
        expression_columns,
        expression_value_column,
        frame_interval_min,
        read_lineage_csv,
        reporter_columns,
    )

    pos_num, pos_dir, split_token = job
    # The rows every analysis leaves out past a measured wall leave the signals,
    # the jumps and the bins too.
    chamber = chamber_frames(config, [int(pos_num)]).get(int(pos_num))
    signals: list[Any] = []
    maps: list[Any] = []
    cohorts: list[dict[str, Any]] = []
    jumps: list[Any] = []
    windows: list[dict[str, Any]] = []
    not_read: list[dict[str, Any]] = []
    followed = ("source_trackID", "trackID_mother") if switches else ()

    def unread(channel: str, exc: Exception) -> None:
        not_read.append(
            {
                "position": position_name(int(pos_num)),
                "channel": channel,
                "split": _unread_split(split_token),
                "reason": str(exc),
            }
        )

    def add_signals(table: Any, channel: str) -> None:
        # `per_frame_signals` reads each background column that is there, so a
        # table measured before one background still gives the switch search its
        # per-frame backgrounds.
        sig = per_frame_signals(table, reporters=signal_reporters or reporters)
        if not sig.empty:
            if switches:
                counts = tracking_counts(
                    table,
                    max_rate_per_h=_growth_gate_per_h(config),
                    nominal_min=frame_interval_min(config),
                    frame_minutes=(frame_minutes or {}).get(int(pos_num)),
                )
                if not counts.empty:
                    sig = sig.merge(counts, on="frame", how="left")
            sig.insert(0, "channel", channel)
            sig.insert(0, "position", int(pos_num))
            signals.append(sig)
        for switch in switches:
            rates = switch_cohort(table, switch, cohort_steps)
            if rates is not None:
                cohorts.append(
                    {
                        "position": int(pos_num),
                        "channel": channel,
                        "switch": switch,
                        **rates,
                    }
                )

    every_reporter = {*reporters, *signal_reporters}
    for channel in channels:
        if split_token == MOVIE_SIGNALS:
            whole = [
                h for h in channel_lineages(pos_dir, channel) if h.layout.whole_movie
            ]
            if whole and whole[0].movie_csv.exists():
                try:
                    table = read_lineage_csv(
                        whole[0].movie_csv,
                        wanted=(
                            "trackID",
                            "frame",
                            "area",
                            *_CENTROID_COLUMNS,
                            *followed,
                            *(c for r in every_reporter for c in reporter_columns(r)),
                        ),
                        required=("frame", "area"),
                        raise_unreadable=True,
                    )
                except (OSError, ValueError) as exc:
                    unread(channel, exc)
                    continue
                table = _inside_chamber(table, chamber)
                if table is not None:
                    add_signals(table, channel)
                    jumps.append(
                        _jump_signals(
                            table, pos_num, channel, signal_reporters or reporters
                        )
                    )
            continue
        files = split_lineage(pos_dir, channel, split_token)
        if files is None:
            continue
        failed_csv = None
        if not files.layout.whole_movie:
            try:
                jumps.append(
                    _read_jump_signals(
                        _signal_csv(files),
                        pos_num,
                        channel,
                        signal_reporters or reporters,
                        chamber,
                    )
                )
            except (OSError, ValueError) as exc:
                unread(channel, exc)
                failed_csv = _signal_csv(files)
        counted = {
            "position": int(pos_num),
            "channel": channel,
            "split": split_token,
            "counts": None,
        }
        windows.append(counted)
        if not files.updated_csv.exists():
            continue
        # Beside a fit of an earlier lineage run, the table lineage wrote: its
        # signals are this tracking's and its rates absent, not another's.
        # data_quality refuses the ones its own checks read.
        csv = files.updated_or_raw()
        if csv == failed_csv:  # named once, above
            continue
        wanted = (
            "trackID",
            "frame",
            *_CENTROID_COLUMNS,
            "area",
            _GROWTH_COLUMN,
            SHARED_DISTURBANCE_COLUMN,
            *followed,
            *(c for r in every_reporter for c in reporter_columns(r)),
        )
        try:
            table = _inside_chamber(
                read_lineage_csv(
                    csv, wanted=wanted, required=("frame", "y"), raise_unreadable=True
                ),
                chamber,
            )
        except (OSError, ValueError) as exc:
            unread(channel, exc)
            continue
        if table is None:
            continue
        if csv == files.updated_csv:
            counted["counts"] = _label_counts(table)
        here = tuple(
            r for r in reporters if all(c in table.columns for c in reporter_columns(r))
        )
        if not files.layout.whole_movie:
            add_signals(table, channel)
        depth = _depth_um(
            config,
            position_name(int(pos_num)),
            pd.to_numeric(table["y"], errors="coerce").to_numpy(float),
            pixel_size_um,
        )
        values: dict[str, Any] = {}
        if _GROWTH_COLUMN in table.columns:
            values[MAP_GROWTH] = pd.to_numeric(table[_GROWTH_COLUMN], errors="coerce")
        for reporter in here:
            every = expression_columns(table, reporter)
            for bg in REPORTER_BACKGROUNDS:
                values[map_reporter_value(reporter, bg)] = every[
                    expression_value_column(bg)
                ]
        if values:
            m = depth_time_bins(depth, table["frame"], values, bin_um=bin_um)
            m.insert(0, "channel", channel)
            m.insert(0, "position", int(pos_num))
            maps.append(m)
    return {
        "signals": pd.concat(signals, ignore_index=True) if signals else pd.DataFrame(),
        "maps": pd.concat(maps, ignore_index=True) if maps else pd.DataFrame(),
        "cohorts": cohorts,
        "jumps": jumps,
        "windows": windows,
        "not_read": not_read,
    }


def _timeline_ram_per_job(
    jobs: Sequence[tuple[int, Any, str]], channels: Sequence[str]
) -> int:
    """The RAM to admit each timeline job with: the largest job's tables, sized.

    One value per dispatch, so the worst job's: the bytes of the lineage tables
    a job reads, summed over its channels, through the doors the worker reads
    them by (`MOVIE_SIGNALS`: each whole-movie channel's movie table; a split:
    its table, a cut's included). A movie's table holds every split's rows, so
    the job reading it is the largest by far; a fixed admission let several
    run at once on a long movie whatever their size (probe, then size; the
    worker caps itself by reading only the columns it needs). Never below
    `_TIMELINE_RAM_BASE_BYTES`, which is also the answer when nothing can be
    measured.
    """
    import logging
    from pathlib import Path

    from .lineage_outputs import channel_lineages, split_lineage

    # The worker says what it cannot read; sizing it says nothing.
    unsaid = logging.getLogger(f"{__name__}.sizing")
    unsaid.setLevel(logging.CRITICAL + 1)
    largest = 0
    for _pos, pos_dir, split_token in jobs:
        tables: list[Path] = []
        try:
            for channel in channels:
                if split_token == MOVIE_SIGNALS:
                    tables += [
                        h.movie_csv
                        for h in channel_lineages(Path(pos_dir), channel)
                        if h.layout.whole_movie
                    ][:1]
                    continue
                files = split_lineage(
                    Path(pos_dir), channel, split_token, log=unsaid, unfinished=True
                )
                if files is not None:
                    tables.append(files.updated_csv)
        except (OSError, ValueError):
            # On the driver, a tree the worker would fail on costs that job,
            # never the whole pass: it is left to the worker to say.
            pass
        largest = max(largest, _bytes_on_disk(tables))
    return _TIMELINE_RAM_BASE_BYTES + int(largest * _TIMELINE_RAM_PER_CSV_BYTE)


def _bytes_on_disk(tables: Iterable[Any]) -> int:
    """The summed size of the files that are there."""
    total = 0
    for table in tables:
        try:
            total += table.stat().st_size
        except OSError:
            continue
    return total


# ---------------------------------------------------------------------------
# Shared disturbances: which growth windows hold one
# ---------------------------------------------------------------------------

#: The column of the fitted lineage table naming the shared disturbances a row's
#: fit window holds (``40`` or ``40;41``). Blank: none. `NOT_ASSESSED`: nobody
#: could look. See `SHARED_DISTURBANCE_NOTE` for what a blank does not say.
SHARED_DISTURBANCE_COLUMN = "shared_disturbance_frames"
#: The column's value on a window of a movie no disturbance could be looked for
#: in: never a blank, which says the search ran and found none.
NOT_ASSESSED = "not assessed"
#: What a shared disturbance is and is not, in the one wording the figures, the
#: verdict and ``friendchip status`` carry.
SHARED_DISTURBANCE_NOTE = (
    "a frame where cell size or background jumped at once in at least "
    f"{DISTURBANCE_SHARE:.0%} of the positions; a jolt in a single chamber is not marked"
)
#: growth_analysis's record of the shared disturbances it labelled the windows
#: with, at the root of its output directory.
SHARED_DISTURBANCE_RECORD_NAME = "shared_disturbances.json"
#: Bump when the record's fields change meaning: an older one is measured again.
_DISTURBANCE_RECORD_SCHEMA = 1


def disturbance_rule() -> dict[str, Any]:
    """The constants `shared_disturbances` decides by: part of the key a growth fit
    and the record are current under, so a changed rule labels again."""
    return {
        "disturbance_z": DISTURBANCE_Z,
        "disturbance_share": DISTURBANCE_SHARE,
        "disturbance_min_positions": DISTURBANCE_MIN_POSITIONS,
        "mad_floor": dict(_MAD_FLOOR),
    }


def disturbed_frames(events: Iterable[Mapping[str, Any]]) -> list[int]:
    """Every frame of *events*, each event's whole span (``frame`` to ``last_frame``).

    Args:
        events: `shared_disturbances` events.
    """
    return sorted(
        {
            f
            for e in events
            for f in range(int(e["frame"]), int(e.get("last_frame", e["frame"])) + 1)
        }
    )


def frames_text(frames: Iterable[int]) -> str:
    """``frame 40`` or ``frames 40, 41``, as the figures and ``status`` name them.

    Args:
        frames: Disturbed frames.
    """
    names = [str(int(f)) for f in frames]
    return f"frame{'' if len(names) == 1 else 's'} {', '.join(names)}"


def frames_inside(frames: Iterable[int], window: tuple[int, int]) -> list[int]:
    """The disturbed frames a growth window inside *window* could hold: the jump at
    frame f is the step from f-1 to f, so both must lie in it.

    Args:
        frames: Disturbed frames.
        window: The first and last frame of a table.
    """
    first, last = window
    return [int(f) for f in frames if first < int(f) <= last]


def disturbances_held(
    track_frames: Sequence[int],
    window_len: int,
    disturbed: Iterable[int],
) -> list[list[int]]:
    """For each run of *window_len* consecutive rows of one track, the disturbed
    frames it holds.

    A disturbance at frame f is the change from f-1 to f, so a window holds it only
    when the track has a row on both, inside the window: one that starts at f, or
    ends at f-1, holds the settled cell on one side of the jump only. The frames are
    the track's own, so a gap is not filled in: a window with f-1 but no row on f is
    not labelled.

    Args:
        track_frames: The track's frames, ascending.
        window_len: Rows in one fit window.
        disturbed: The disturbed frames.
    """
    row_of = {int(f): i for i, f in enumerate(track_frames)}
    held: list[list[int]] = [
        [] for _ in range(max(0, len(track_frames) - window_len + 1))
    ]
    for f in sorted({int(d) for d in disturbed}):
        before, at = row_of.get(f - 1), row_of.get(f)
        if before is None or at is None:
            continue
        for k in range(max(0, at - window_len + 1), min(before, len(held) - 1) + 1):
            held[k].append(f)
    return held


#: The centroid columns a signal table is read with, so `_inside_chamber` can
#: leave out what lies past a measured wall.
_CENTROID_COLUMNS = ("x", "y")


def _inside_chamber(table: Any, chamber_frame: Any) -> Any:
    """*table* without the rows centred past a measured wall: the rows every
    analysis leaves out (`rows_outside_chamber`), so a wall's objects
    neither move a frame's median nor vote for a shared jump. Unchanged with no
    ``chamber_frame`` or no centroids, and when the crop changed since the cells
    were measured (the growth fit says so)."""
    from .density import rows_outside_chamber

    if table is None:
        return None
    outside, _reason = rows_outside_chamber(table, chamber_frame)
    return table[~outside] if outside.any() else table


def _jump_signals(
    table: Any,
    pos_num: int,
    channel: str,
    reporters: Sequence[str],
) -> Any:
    """One lineage table's `shared_disturbances` input: the per-frame cell size and
    backgrounds, with the position and channel. Empty when it has none."""
    signals = per_frame_signals(table, reporters=reporters)
    if signals.empty:
        return signals
    signals = signals.drop(columns="elongation_per_frame")
    signals.insert(0, "channel", channel)
    signals.insert(0, "position", int(pos_num))
    return signals


def _read_jump_signals(
    csv: Any,
    pos_num: int,
    channel: str,
    reporters: Sequence[str],
    chamber_frame: Any = None,
) -> Any:
    """`_jump_signals` of the lineage table at *csv*, inside the chamber
    (`_inside_chamber`). A table that cannot be read raises: a search made
    without it would ask other positions."""
    from .scope import read_lineage_csv, reporter_columns

    table = (
        read_lineage_csv(
            csv,
            wanted=(
                "frame",
                "area",
                *_CENTROID_COLUMNS,
                *(c for r in reporters for c in reporter_columns(r)),
            ),
            required=("frame", "area"),
            raise_unreadable=True,
        )
        if csv.exists()
        else None
    )
    return _jump_signals(
        _inside_chamber(table, chamber_frame), pos_num, channel, reporters
    )


def _signal_csv(files: Any) -> Any:
    """The table a lineage handle's jumps are read from: the one the lineage stage
    wrote, whole movie or split, so they are the same before and after the growth
    fit, which drops rows under ``truncate_at_jump``. The fitted table only where
    the other is gone."""
    return files.movie_csv if files.movie_csv.exists() else files.updated_csv


def _asked_positions(
    config: Mapping[str, Any],
    tracking_root: Any,
) -> list[tuple[int, Any]]:
    """``[(position, Tracking/PosNN)]`` a shared disturbance is decided over: the ones
    the config FILE selects (none: every tracked one), whatever ``--positions`` or
    ``--test`` narrowed the run to. Which frames are shared depends on who is asked,
    so a narrowed run must not label the same windows otherwise."""
    from .scope import _discover_tracking_positions, _file_positions_int

    return list(
        _discover_tracking_positions(
            tracking_root, _file_positions_int(config) or None, config=config
        )
    )


def movie_split_order(
    config: Mapping[str, Any],
    tracking_root: Any,
) -> tuple[list[str], list[str]]:
    """``(the splits read, the stale tracking folders left alone)`` of every split
    the movie holds, whatever a stage's ``selected_splits`` leaves out: one answer
    for `data_quality` and the search for shared disturbances. Raises ``ValueError``
    on a split declaration two folders would share.

    Args:
        config: The experiment config.
        tracking_root: The experiment's ``Tracking/`` directory (a Path).
    """
    from friendchip.io.splits import CHANNEL_SPLIT_EXCLUDES, analysis_split_run_order

    from .scope import _resolve_split_ranges, growth_channels

    return analysis_split_run_order(
        tracking_root,
        declared=[name for name, _s, _e in _resolve_split_ranges(config)],
        # The channels this experiment actually holds a strain in, never the literal
        # pair: the pair discovers no split on a Phase-only experiment.
        channels=growth_channels(config),
        excludes=CHANNEL_SPLIT_EXCLUDES,
    )


def _signal_tables(
    config: Mapping[str, Any],
    tracking_root: Any,
) -> tuple[dict[int, list[tuple[str, str, Any]]], tuple[str, ...]]:
    """``({position: [(channel, split, table)]}, reporters)``: what a search for
    shared disturbances reads, and what a whole `data_quality` run reads for it.

    Every declared split, whatever a stage's ``selected_splits`` leaves out; on a
    channel tracked over the whole movie, the movie's table once. Raises
    ``ValueError`` on a split declaration two folders would share.
    """
    import logging

    from .lineage_outputs import channel_lineages, split_lineage
    from .scope import growth_channels, reporter_channels

    # The fit says what it cannot read; looking for its tables says nothing.
    unsaid = logging.getLogger(f"{__name__}.sizing")
    unsaid.setLevel(logging.CRITICAL + 1)
    channels = growth_channels(config)
    split_order, _stale = movie_split_order(config, tracking_root)
    tables: dict[int, list[tuple[str, str, Any]]] = {}
    for pos, pos_dir in _asked_positions(config, tracking_root):
        mine = tables.setdefault(int(pos), [])
        for channel in channels:
            whole = [
                h for h in channel_lineages(pos_dir, channel) if h.layout.whole_movie
            ]
            if whole:
                mine.append((channel, "", _signal_csv(whole[0])))
                continue
            for token in split_order:
                files = split_lineage(pos_dir, channel, token, log=unsaid)
                if files is not None:
                    mine.append((channel, token, _signal_csv(files)))
    return tables, tuple(reporter_channels(config))


#: The search key's entries naming the chambers read inside their walls, present
#: only where a crop runs past one (`_search_key`).
_CHAMBER_KEYS = ("chambers", "outside_chamber_rule")


def _search_key(
    tables: Mapping[int, Sequence[tuple[str, str, Any]]],
    reporters: Sequence[str],
    chambers: Mapping[int, Any] | None = None,
) -> dict[str, Any]:
    """What a record of the shared disturbances is current under: the positions, the
    tables by name, size and time, the reporters and the rule, and, where a crop
    runs past a measured wall, each such chamber's bounds, so that a
    record from before the walls, or before they moved, is searched again while
    one with no wall to clip stays current."""
    from .density import OUTSIDE_CHAMBER_RULE
    from .resume import fingerprint_inputs

    clipped: dict[str, Any] = {}
    if chambers:
        clipped = {
            "chambers": {
                position_name(pos): {
                    "bounds": [int(v) for v in bounds],
                    "frame_shape": [int(v) for v in shape],
                }
                for pos, (bounds, shape) in sorted(chambers.items())
            },
            "outside_chamber_rule": OUTSIDE_CHAMBER_RULE,
        }
    return clipped | {
        "positions": [position_name(pos) for pos in tables],
        "tables": {
            "/".join(
                x for x in (position_name(pos), channel, split) if x
            ): fingerprint_inputs([csv])
            for pos, read in tables.items()
            for channel, split, csv in read
        },
        "reporters": list(reporters),
        "rule": disturbance_rule(),
    }


def _disturbance_job(
    job: tuple[int, Sequence[tuple[str, str, Any]]],
    *,
    reporters: tuple[str, ...],
    chambers: Mapping[int, Any] | None = None,
) -> list[Any]:
    """Module-level (picklable) worker: one position's jump signals, inside its
    chamber's walls."""
    pos_num, read = job
    frame = (chambers or {}).get(int(pos_num))
    return [
        _read_jump_signals(csv, pos_num, channel, reporters, frame)
        for channel, _split, csv in read
    ]


def _too_short_to_judge(signals: Any) -> bool:
    """Whether no position has `_MIN_JUMPS` changes between adjacent frames in any
    one signal, so that no jump could have been told from its usual changes."""
    columns = [
        c for c in signals.columns if c == "log_area" or c.startswith("background_")
    ]
    per_pos = signals.groupby(["position", "frame"])[columns].mean().reset_index()
    for _pos, rows in per_pos.groupby("position"):
        rows = rows.sort_values("frame")
        adjacent = rows["frame"].diff().eq(1)
        if any(
            int(rows[c].diff()[adjacent].notna().sum()) >= _MIN_JUMPS for c in columns
        ):
            return False
    return True


def shared_disturbance_record_path(analysis_dir: Any) -> Any:
    """Where growth_analysis records the shared disturbances it labelled by: the one
    locator its readers use.

    Args:
        analysis_dir: ``Growth_rates_analysis/`` (a Path), or the
            ``Verifications/`` directory a ``--test`` run writes in its place.
    """
    return analysis_dir / SHARED_DISTURBANCE_RECORD_NAME


def read_shared_disturbances(analysis_dir: Any) -> dict[str, Any] | None:
    """growth_analysis's record of the shared disturbances, or None when there is
    none to read (a tree analysed before it existed).

    Args:
        analysis_dir: As `shared_disturbance_record_path` takes it.
    """
    import json

    try:
        record = json.loads(
            shared_disturbance_record_path(analysis_dir).read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        return None
    if (
        not isinstance(record, dict)
        or record.get("schema_version") != _DISTURBANCE_RECORD_SCHEMA
        or not isinstance(record.get("frames"), list)
    ):
        return None
    return record


def recorded_disturbed_frames(analysis_dir: Any) -> list[int]:
    """The shared disturbances' frames a figure may shade: the recorded ones, and
    none without a record or when nobody could look.

    Args:
        analysis_dir: As `shared_disturbance_record_path` takes it.
    """
    record = read_shared_disturbances(analysis_dir)
    return (
        [int(f) for f in record["frames"]] if record and record.get("evaluated") else []
    )


def current_shared_disturbances(
    config: Mapping[str, Any],
    tracking_root: Any,
    analysis_dir: Any,
) -> dict[str, Any] | None:
    """The record in *analysis_dir* when it still answers for the tables there now:
    the same positions, reporters and rule, every table unchanged ([INV-21]).

    Args:
        config: The experiment config.
        tracking_root: The experiment's ``Tracking/`` directory (a Path).
        analysis_dir: As `shared_disturbance_record_path` takes it.
    """
    record = read_shared_disturbances(analysis_dir)
    if record is None:
        return None
    from .back_wall import chamber_frames

    try:
        tables, reporters = _signal_tables(config, tracking_root)
    except ValueError:
        return None
    key = _search_key(tables, reporters, chamber_frames(config, tables))
    # The chamber entries are absent where no crop runs past a wall: a record
    # holding them answers for other tables than the ones read now.
    asked = {*key, *_CHAMBER_KEYS}
    return record if all(record.get(k) == key.get(k) for k in asked) else None


def find_shared_disturbances(
    config: Mapping[str, Any],
    tracking_root: Any,
) -> dict[str, Any]:
    """Look for the movie's shared disturbances in the tables lineage wrote: the
    record growth_analysis labels its windows by.

    The search is `data_quality`'s, `shared_disturbances` over the same tables, so
    the two name the same frames. ``evaluated`` is false, with a ``reason``, when
    nothing could be looked for: no readable table, a table that could not be read
    (the search would ask other positions), or too few consecutive frames
    in every position. With one or two positions the search runs, and a frame counts
    when every one of them jumps: with one, that is a single chamber's own jump.

    Args:
        config: The experiment config.
        tracking_root: The experiment's ``Tracking/`` directory (a Path).
    """
    import pandas as pd

    from .parallel import run_jobs_parallel

    record: dict[str, Any] = {
        "schema_version": _DISTURBANCE_RECORD_SCHEMA,
        "note": f"A shared disturbance is {SHARED_DISTURBANCE_NOTE}.",
        "evaluated": False,
        "reason": None,
        "frames": [],
        "disturbances": [],
        "n_positions": 0,
    }
    try:
        tables, reporters = _signal_tables(config, tracking_root)
    except ValueError as exc:
        return {**record, "reason": str(exc)}
    from .back_wall import chamber_frames

    chambers = chamber_frames(config, tables)
    # The key before the read: a table rewritten meanwhile leaves a record that is
    # not current, never one vouched for.
    record |= _search_key(tables, reporters, chambers)
    jobs = list(tables.items())
    largest = max(
        (_bytes_on_disk(csv for _c, _s, csv in read) for _p, read in jobs), default=0
    )
    results, failures = run_jobs_parallel(
        jobs,
        partial(_disturbance_job, reporters=reporters, chambers=chambers),
        config=config,
        ram_per_job_bytes=(
            _TIMELINE_RAM_BASE_BYTES + int(largest * _TIMELINE_RAM_PER_CSV_BYTE)
        ),
        dashboard_title="growth_analysis · shared disturbances",
    )
    if failures:
        # A position left out would change who is asked, and so the answer.
        (pos, _read), exc = failures[0]
        return {**record, "reason": f"{position_name(pos)} could not be read: {exc}"}
    parts = [r for read in results for r in read if not r.empty]
    if not parts:
        return {**record, "reason": "no lineage table could be read"}
    signals = pd.concat(parts, ignore_index=True)
    record["n_positions"] = int(signals["position"].nunique())
    if _too_short_to_judge(signals):
        return {
            **record,
            "reason": f"no position has {_MIN_JUMPS} changes between "
            "consecutive frames to judge a jump by",
        }
    events = shared_disturbances(signals)
    return {
        **record,
        "evaluated": True,
        "disturbances": events,
        "frames": disturbed_frames(events),
    }


def label_state(labels: Any) -> tuple[Any, Any]:
    """``(assessed, holds one)`` per row of `SHARED_DISTURBANCE_COLUMN`, as two
    boolean Series: the one reading of the column. A column of single frames comes
    back from a CSV as numbers unless read as text, and both are read here.

    Args:
        labels: The column as a pandas Series.
    """
    unassessed = labels.astype("string").str.strip().eq(NOT_ASSESSED).fillna(False)
    blank = labels.isna() | labels.astype("string").str.strip().eq("").fillna(False)
    return ~unassessed.astype(bool), ~(blank | unassessed).astype(bool)


def _label_counts(table: Any) -> dict[str, Any] | None:
    """How many of a fitted table's growth windows hold a shared disturbance, as
    labelled: ``{"windows", "disturbed", "frames"}``, or None when its windows were
    not labelled (fitted before the column existed, or not assessed)."""
    if _GROWTH_COLUMN not in table.columns:
        return {"windows": 0, "disturbed": 0, "frames": []}
    rated = table[_GROWTH_COLUMN].notna()
    if not rated.any():
        return {"windows": 0, "disturbed": 0, "frames": []}
    if SHARED_DISTURBANCE_COLUMN not in table.columns:
        return None
    labels = table.loc[rated, SHARED_DISTURBANCE_COLUMN]
    assessed, holds = label_state(labels)
    if not assessed.all():
        return None
    frames = {
        int(float(f))
        for value in labels[holds].astype(str).unique()
        for f in value.split(";")
    }
    return {
        "windows": int(rated.sum()),
        "disturbed": int(holds.sum()),
        "frames": sorted(frames),
    }


def _disturbed_windows_block(
    counts: Sequence[Mapping[str, Any]],
    record: Mapping[str, Any] | None,
    events: Sequence[Mapping[str, Any]],
    *,
    comparable: bool,
) -> dict[str, Any]:
    """The verdict's ``shared_disturbance_windows``: the growth windows holding a
    shared disturbance, per split and position, counted from the labels
    growth_analysis wrote and never derived again.

    ``agrees_with_disturbances`` compares the frames it labelled by with the ones
    this run found: false when the tables or the rule changed since, null when there
    is nothing to compare (not *comparable*: this run read other positions, under
    ``--positions`` or ``--test``, or could not read a table; no record; not
    assessed).
    """
    from friendchip.io.splits import describe_split_token

    block: dict[str, Any] = {
        "advisory": True,
        "gates_verdict": False,
        "evaluated": False,
        "meaning": SHARED_DISTURBANCE_NOTE,
        "splits": {},
        "not_labelled": {},
        "agrees_with_disturbances": None,
    }
    for entry in counts:
        split = describe_split_token(entry["split"])
        name = position_name(int(entry["position"]))
        if entry["counts"] is None:
            names = block["not_labelled"].setdefault(split, [])
            if name not in names:
                names.append(name)
            continue
        here = block["splits"].setdefault(
            split, {"windows": 0, "disturbed": 0, "frames": [], "positions": {}}
        )
        at = here["positions"].setdefault(name, {"windows": 0, "disturbed": 0})
        for total in (here, at):
            total["windows"] += entry["counts"]["windows"]
            total["disturbed"] += entry["counts"]["disturbed"]
        here["frames"] = sorted({*here["frames"], *entry["counts"]["frames"]})
    block["evaluated"] = bool(block["splits"])
    if not block["evaluated"]:
        why = (record or {}).get("reason")
        block["reason"] = (
            f"growth_analysis could not look for one: {why}"
            if why
            else "the growth windows carry no label; re-run growth_analysis"
        )
    if comparable and record is not None and record.get("evaluated"):
        block["agrees_with_disturbances"] = list(record["frames"]) == disturbed_frames(
            events
        )
    return block


def disturbed_window_summaries(block: Mapping[str, Any]) -> list[str]:
    """How many growth windows hold a shared disturbance, for the stage message and
    ``status``: one line saying what is counted, one per split that has any.

    Args:
        block: The verdict's ``shared_disturbance_windows`` block.
    """
    if not block:
        return []
    if not block.get("evaluated"):
        return [
            "shared disturbances: growth windows not labelled "
            f"({block.get('reason', 'no data')})"
        ]
    from friendchip.io.splits import ROOT_SPLIT_LABEL

    def shown(split: str) -> str:
        return "the movie" if split == ROOT_SPLIT_LABEL else split

    splits = {shown(name): s for name, s in (block.get("splits") or {}).items()}
    hit = {name: s for name, s in splits.items() if s["disturbed"]}
    tail = ""
    if block.get("not_labelled"):
        tail += "; not labelled: " + ", ".join(
            f"{'/'.join(names)} ({shown(split)})"
            for split, names in block["not_labelled"].items()
        )
    if block.get("agrees_with_disturbances") is False:
        tail += (
            "; labelled by other frames than this check found: re-run growth_analysis"
        )
    lines = [
        f"shared disturbances ({block.get('meaning', SHARED_DISTURBANCE_NOTE)}): "
        + (
            f"held by growth windows in {', '.join(hit)}"
            if hit
            else "no growth window holds one"
        )
        + tail
    ]
    for name, s in hit.items():
        per_position = ", ".join(
            f"{pos} {n['disturbed']} of {n['windows']}"
            for pos, n in s["positions"].items()
        )
        lines.append(
            f"shared disturbance in {name}, {frames_text(s['frames'])}: "
            f"{s['disturbed']} of {s['windows']} growth windows hold one ({per_position})"
        )
    return lines


def declared_switches(
    config: Mapping[str, Any],
    first_frame: int,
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
    starts = sorted(
        {s for _n, s, _e in _resolve_split_ranges(config) if s > first_frame}
    )
    if starts:
        return starts, "splits.split_ranges"
    return [], None


def _growth_gate_per_h(config: Mapping[str, Any]) -> float:
    """``growth_analysis.max_step_growth_rate_per_hour``, the jump gate of the growth
    fit, or its default when unset (0 is a setting)."""
    from friendchip.config.store import DEFAULT_MAX_STEP_GROWTH_RATE_PER_HOUR

    from .scope import _section

    rate = _section(config, "growth_analysis").get("max_step_growth_rate_per_hour")
    return DEFAULT_MAX_STEP_GROWTH_RATE_PER_HOUR if rate is None else float(rate)


def _recorded_minutes(
    source_dir: Any, config: Mapping[str, Any]
) -> dict[int, dict[int, float]]:
    """Each position's recorded acquisition times, ``{frame: minutes}``."""
    from friendchip.io.frame_times import load_frame_minutes

    from .scope import chamber_aliases, member_tiff_root

    return load_frame_minutes(
        member_tiff_root(source_dir, config), chamber_aliases(config)
    )


def _frame_step_h(
    recorded: Mapping[int, Mapping[int, float]],
    config: Mapping[str, Any],
    positions: Iterable[int],
) -> float:
    """Hours between frames: the median step of *positions*' recorded acquisition
    times, else the nominal ``growth_analysis.time_between_images_min``. The one interval
    this module sizes the followed cells' window by and turns a change per frame
    into a rate with, so the two cannot differ."""
    from .scope import frame_interval_min

    steps = [
        (b[1] - a[1]) / (b[0] - a[0])
        for pos in positions
        for a, b in pairwise(sorted(recorded.get(int(pos), {}).items()))
    ]
    minutes = float(np.median(steps)) if steps else float("nan")
    return (minutes if minutes > 0 else frame_interval_min(config)) / 60.0


_COHORT_RATES = ("all_cells_before", "all_cells_after", "cohort_before", "cohort_after")
_COHORT_COUNTS = (
    "cells_at_start",
    "cells_followed",
    "cells_at_end",
    "cohort_cells_at_end",
)


def _cohort_rates(
    rows: Sequence[Mapping[str, Any]],
    declared: Sequence[int],
    channels: Sequence[str],
    identity: Mapping[str, Any] | None,
    *,
    steps: int,
    step_h: float,
    tracked: tuple[int, int],
) -> list[dict[str, Any]]:
    """The verdict's ``cohort_rates``: one entry per declared switch.

    ``tracked`` is the first and last frame some lineage table holds: a window
    that passes either has that for its reason.

    Per channel (per cell type of a channel that holds two, as the maps'
    panels), each rate (h^-1) is the median over the positions that give all four,
    so both arms are the same positions; the counts are summed over them. A
    channel none of whose positions does has a ``reason`` instead.
    """
    import pandas as pd

    from .factors import channel_groups, experiment_cell_groups

    table = experiment_cell_groups(
        pd.DataFrame(
            list(rows),
            columns=[
                "position",
                "channel",
                "switch",
                "reason",
                *_COHORT_RATES,
                *_COHORT_COUNTS,
            ],
        ),
        identity,
    )

    def numbers(rates: Mapping[str, Any], counts: Mapping[str, Any]) -> dict[str, Any]:
        return {
            **{k: round(float(rates[k]) / step_h, 4) for k in _COHORT_RATES},
            **{k: int(counts[k]) for k in _COHORT_COUNTS},
        }

    first, last = tracked
    out = []
    for switch in declared:
        lo, hi = int(switch) - steps - 1, int(switch) + steps
        around = f"the window of {SWITCH_COHORT_H:g} h on each side of the switch"
        unread = (
            f"{around} starts before the first tracked frame ({first})"
            if lo < first
            else f"{around} ends after the last tracked frame ({last})"
            if hi > last
            else f"no lineage table holds both ends of frames {lo}-{hi} (on a "
            "tree tracked per split the tracks restart at each split)"
        )
        per_channel: dict[str, Any] = {}
        for channel in channel_groups(table, channels):
            mine = table[(table["switch"] == switch) & (table["channel"] == channel)]
            rated = mine.dropna(subset=list(_COHORT_RATES)).sort_values("position")
            if rated.empty:
                said = mine["reason"].dropna()
                per_channel[channel] = {
                    "reason": (
                        str(said.iloc[0])
                        if len(said)
                        else f"no cell could be followed through frames {lo}-{hi}"
                        if len(mine)
                        else unread
                    )
                }
                continue
            per_channel[channel] = {
                **numbers(
                    rated[list(_COHORT_RATES)].median(),
                    rated[list(_COHORT_COUNTS)].sum(),
                ),
                "n_positions": len(rated),
                "positions": {
                    position_name(int(r["position"])): numbers(r, r)
                    for r in rated.to_dict("records")
                },
            }
        out.append({"frame": int(switch), "window": [lo, hi], "channels": per_channel})
    return out


def _dose_levels(
    source_dir: Any,
    config: Mapping[str, Any],
    analysis: Any,
    gate: Any,
    declared: Sequence[int],
) -> dict[int, tuple[str, dict[int, str], frozenset[tuple[int, str]]]]:
    """``{switch: (split, {position: level}, (position, channel) left out)}`` of the
    declared switches that start a dose split.

    A switch starts the split its own label names (``movies.timelapse_labels``), or the
    one whose first frame it is. Its analysis window may start hours later, so that
    frame alone does not find it. Empty when no dose split is declared or the dose does
    not vary. What the replicate gate leaves out of that split's level statistics is
    left out of its levels here.
    """
    from friendchip.io.splits import sanitize_split_label

    from .factors import dose_axis, dose_splits, level_text, sparse_channel_pairs
    from .scope import _resolve_split_ranges, condition_timeline

    doses = dose_splits(config)
    axis = dose_axis(source_dir, dict(config), quiet=True) if doses else None
    if axis is None:
        return {}
    named = [
        *condition_timeline(config),
        *((name, start) for name, start, _end in _resolve_split_ranges(config)),
    ]
    level_of = {int(p): level_text(v, axis) for p, v in axis.values.items()}
    out = {}
    for switch in declared:
        for name, start in named:
            token = sanitize_split_label(str(name or ""))
            if int(start) == int(switch) and token in doses:
                pairs = sparse_channel_pairs(analysis, token, gate).pairs
                out[int(switch)] = (token, level_of, pairs)
                break
    return out


def _switch_evidence(
    signals: Any,
    declared: Sequence[int],
    hours: Mapping[int, float],
    channels: Sequence[str],
    disturbances: Sequence[Mapping[str, Any]],
    *,
    steps: int,
    step_h: float,
    levels: Mapping[int, tuple[str, dict[int, str], frozenset[tuple[int, str]]]],
) -> list[dict[str, Any]]:
    """The verdict's ``switch_evidence``: one entry per declared switch, found beside
    its ``cohort_rates`` by ``frame``. Numbers only.

    Per channel (per cell type of a channel that holds two), over every position read:
    the step in cell size, the growth change after the switch, and the tracking events,
    each beside its usual value on the stretch before the switch and on the one after.
    A stretch runs from one declared switch to the next, without the frames within
    `SWITCH_AGREE_FRAMES` of either. ``levels`` (`_dose_levels`) adds the cell size and
    growth of each dose. A channel with no table that holds both the switch frame and
    the one before has a ``reason`` instead.
    """
    from .factors import channel_groups, sparse_row_mask

    if signals.empty or not declared:
        return []
    first, last = int(signals["frame"].min()), int(signals["frame"].max())
    disturbed = disturbed_frames(disturbances)
    cuts = [first - 1, *(int(f) for f in declared), last + 1]
    out = []
    for i, switch in enumerate(int(f) for f in declared):
        near = range(switch - SWITCH_AGREE_FRAMES, switch + SWITCH_AGREE_FRAMES + 1)
        stretches = {
            "before": range(cuts[i] + SWITCH_AGREE_FRAMES + 1, near.start),
            "after": range(near.stop, cuts[i + 2] - SWITCH_AGREE_FRAMES),
        }
        if i == 0:  # the movie's start is no switch
            stretches["before"] = range(first, near.start)
        if i == len(declared) - 1:  # nor is its end
            stretches["after"] = range(near.stop, last + 1)
        window = (switch - steps - 1, switch + steps)
        split, level_of, left_out = levels.get(switch, (None, {}, frozenset()))

        def cells(
            rows: Any,
            *,
            at: int = switch,
            near: range = near,
            stretches: Mapping[str, range] = stretches,
            until: int = cuts[i + 2],
        ) -> dict[str, Any]:
            rows = rows[rows["position"].isin(_positions_across(rows, at))]
            return {
                "area_step": _area_step(rows, near, stretches),
                **_growth_after(
                    rows, at, until, hours, step_h=step_h, exclude=disturbed
                ),
            }

        per_channel: dict[str, Any] = {}
        for channel in channel_groups(signals, channels):
            mine = signals[signals["channel"] == channel]
            if not _positions_across(mine, switch):
                per_channel[channel] = {
                    "reason": (
                        f"the switch is after the last tracked frame ({last})"
                        if switch > last
                        else "no lineage table holds both the switch frame and the "
                        "one before it (on a tree tracked per split the tracks "
                        "restart at each split)"
                    )
                }
                continue
            per_channel[channel] = {
                **cells(mine),
                "tracking": _tracking_rates(mine, near, stretches),
            }
            if split is not None:
                kept = mine[~sparse_row_mask(mine, left_out)]
                level = kept["position"].map(level_of)
                per_channel[channel]["levels"] = {
                    text: cells(kept[level == text])
                    for text in dict.fromkeys(level_of.values())
                    if _positions_across(kept[level == text], switch)
                }
        out.append(
            {
                "frame": switch,
                "window": list(window),
                "disturbances": [
                    {"offset": int(d["frame"]) - switch, **d}
                    for d in disturbances
                    if d["frame"] <= window[1] and d["last_frame"] >= window[0]
                ],
                "level_split": split,
                "channels": per_channel,
            }
        )
    return out


def _positions_across(rows: Any, switch: int) -> list[int]:
    """The positions of *rows* with a table that holds *switch* and the frame before."""
    if "cells_before" not in rows.columns:
        return []
    here = rows[(rows["frame"] == switch) & rows["cells_before"].notna()]
    return sorted(int(p) for p in here["position"].unique())


def _beside_usual(
    series: Any, near: range, stretches: Mapping[str, range]
) -> dict[str, Any]:
    """The largest value of a per-frame *series* among the frames *near* the switch,
    its frame, and the median and largest size of the series on each stretch (None
    where a stretch holds no value)."""
    series = series.dropna()
    here = series[series.index.isin(near)]
    out: dict[str, Any] = {"at_switch": None, "frame": None}
    if len(here):
        frame = int(here.abs().idxmax())
        out = {"at_switch": round(float(here[frame]), 4), "frame": frame}
    for side, frames in stretches.items():
        usual = series[series.index.isin(frames)].abs()
        out[side] = {
            "median": round(float(usual.median()), 4) if len(usual) else None,
            "maximum": round(float(usual.max()), 4) if len(usual) else None,
        }
    return out


def _area_step(
    rows: Any, near: range, stretches: Mapping[str, range]
) -> dict[str, Any]:
    """The frame-to-frame change in median ln cell area, the median over positions,
    at the switch beside its usual size; how many positions jump there by the rule of
    a shared disturbance (`DISTURBANCE_Z`), and each position's change on that frame."""
    area = rows.pivot_table(index="frame", columns="position", values="log_area")
    jumps = area.reindex(range(int(area.index.min()), int(area.index.max()) + 1)).diff()
    out = _beside_usual(jumps.median(axis=1), near, stretches)
    z = jumps.apply(
        lambda v: _robust_z(v.to_numpy(float), _MAD_FLOOR["log_area"]), raw=False
    )
    jumped = (z[z.index.isin(near)].abs() >= DISTURBANCE_Z).any()
    out["positions_jumped"] = int(jumped.sum())
    out["of"] = int(area.shape[1])
    if out["frame"] is not None:
        out["positions"] = {
            position_name(int(p)): round(float(v), 4)
            for p, v in jumps.loc[out["frame"]].dropna().items()
        }
    return out


def _growth_after(
    rows: Any,
    switch: int,
    until: int,
    hours: Mapping[int, float],
    *,
    step_h: float,
    exclude: Sequence[int],
) -> dict[str, Any]:
    """The first growth change (`growth_changes`) of the median elongation rate over
    positions from the switch to the next one (``until``), its delay, and how many
    positions' own rates change the same way within `SWITCH_RESPONSE_H` of it. A
    change of the median that no position shows is passed over."""

    def changes(rate: Any) -> list[dict[str, Any]]:
        return [
            c
            for c in growth_changes(rate / step_h, hours, exclude=exclude)
            if switch - SWITCH_AGREE_FRAMES <= c["frame"] < until - SWITCH_AGREE_FRAMES
        ]

    def hours_from(frame: int, start: int) -> float:
        return float(hours.get(frame, np.nan) - hours.get(start, np.nan))

    rates = rows.pivot_table(
        index="frame", columns="position", values="elongation_per_frame"
    )
    found = changes(rates.median(axis=1)) if not rates.empty else []
    out: dict[str, Any] = {
        "growth_change_frame": None,
        "delay_h": None,
        "before_per_h": None,
        "after_per_h": None,
        "positions_changed": 0,
        "of": int(rates.shape[1]),
    }
    own = [changes(rates[p]) for p in rates.columns] if found else []
    for change in found:
        rose = change["after_per_h"] > change["before_per_h"]
        alike = sum(
            any(
                (c["after_per_h"] > c["before_per_h"]) == rose
                and abs(hours_from(c["frame"], change["frame"])) <= SWITCH_RESPONSE_H
                for c in position
            )
            for position in own
        )
        if alike:
            return {
                **out,
                "growth_change_frame": change["frame"],
                "delay_h": round(hours_from(change["frame"], switch), 2),
                "before_per_h": change["before_per_h"],
                "after_per_h": change["after_per_h"],
                "positions_changed": alike,
            }
    return out


def _pooled_rate(rows: Any, event: str) -> Any:
    """The share of cells (or links) with *event* (`TRACKING_RATES`) per frame, over
    every position of *rows*: a pandas Series, frame to share."""
    known = rows.dropna(subset=[event, "cells_before"])
    sums = known.groupby("frame")[[event, TRACKING_RATES[event]]].sum()
    return sums[event] / sums[TRACKING_RATES[event]].where(lambda n: n > 0)


def _tracking_rates(
    rows: Any, near: range, stretches: Mapping[str, range]
) -> dict[str, Any]:
    """Each tracking rate of `TRACKING_RATES` at the switch beside its usual size, and
    a ``reason`` when the tables name no mothers, so births and ends are not told."""
    out: dict[str, Any] = {
        event: _beside_usual(_pooled_rate(rows, event), near, stretches)
        for event in TRACKING_RATES
        if event in rows.columns and rows[event].notna().any()
    }
    if len(out) < len(TRACKING_RATES):
        out["reason"] = (
            "the lineage tables have no trackID_mother column, so a birth or an end "
            "cannot be told from a division"
        )
    return out


def measure_timeline(
    config: Mapping[str, Any],
    source_dir: Any,
    positions: Sequence[tuple[int, Any]],
    split_order: Sequence[str],
) -> dict[str, Any]:
    """The whole-movie switch and steady-state measurement over *positions*.

    Returns ``{"medium_switch": block, "steady_state": block,
    "shared_disturbance_windows": block, "signals": table, "hours": {frame: h},
    "step_h": hours between frames}``: the three verdict blocks (advisory;
    ``evaluated`` false with a ``reason`` when there was nothing to read) and what
    the switch figure draws. The switch and steady-state blocks name each lineage
    table that could not be read in ``tables_not_read`` (position, channel, split
    or None for the whole movie's table, reason); they are judged over the rest.

    Args:
        config: The experiment config.
        source_dir: The experiment's source directory (a Path).
        positions: ``(position number, Tracking/PosNN dir)`` for every position
            to read: all selected positions, not a QC sample, so the panels are
            the maps' panels.
        split_order: The split tokens tracking wrote, in order. On a whole-movie channel
            each is a cut, for the depth bins only.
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
        _resolve_tracking_root,
        _section,
        growth_channels,
        reporter_channels,
        reporter_table_refusal,
    )

    source_dir = Path(source_dir)
    base: dict[str, Any] = {
        "advisory": True,
        "gates_verdict": False,
        "thresholds": thresholds(),
    }
    recorded = _recorded_minutes(source_dir, config)
    step_h = _frame_step_h(recorded, config, [p for p, _d in positions])
    none: dict[str, Any] = {
        "medium_switch": {**base, "evaluated": False},
        "steady_state": {**base, "evaluated": False},
        "signals": pd.DataFrame(),
        "hours": {},
        "step_h": step_h,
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
    # Each position's channels tracked over the whole movie: their switch
    # signals from the movie's table, once.
    jobs += [(int(p), Path(d), MOVIE_SIGNALS) for p, d in positions]
    # Before the first tracked frame is known, so every frame `declared_switches`
    # can answer below: a condition timeline that names only the movie's start
    # leaves it to the splits'.
    switch_frames = {
        *declared_switches(config, 0)[0],
        *(start for _n, start, _e in _resolve_split_ranges(config)),
    }
    cohort_steps = max(1, round(SWITCH_COHORT_H / step_h))
    results, failures = run_jobs_parallel(
        jobs,
        _partial(
            _timeline_job,
            config=config,
            channels=channels,
            reporters=reporters,
            signal_reporters=signal_reporters,
            switches=tuple(sorted(switch_frames)),
            cohort_steps=cohort_steps,
            frame_minutes={int(p): recorded.get(int(p), {}) for p, _d in positions},
            bin_um=bin_um,
            pixel_size_um=_resolve_pixel_size_um(config),
        ),
        config=config,
        ram_per_job_bytes=_timeline_ram_per_job(jobs, channels),
        dashboard_title="data_quality · timeline",
    )
    # `results` holds the jobs that returned, in job order: pair each with its own
    # job, not with the failed one before it.
    failed_jobs = {job for job, _exc in failures}
    done = [job for job in jobs if job not in failed_jobs]
    # Each table that could not be read, and each job that failed, named in both
    # blocks: the searches go on over the rest, never as if it held no
    # rows.
    not_read: list[dict[str, Any]] = [
        {
            "position": position_name(int(pos)),
            "channel": None,
            "split": _unread_split(tok),
            "reason": str(exc),
        }
        for (pos, _d, tok), exc in failures
    ]
    for res in results:
        if isinstance(res, dict):
            not_read += res.get("not_read") or []
    base["tables_not_read"] = not_read
    for block in ("medium_switch", "steady_state"):
        none[block]["tables_not_read"] = not_read
    analysis = source_dir / ANALYSIS_DIR_NAME
    identity, _src = member_cell_identity(source_dir, dict(config), analysis)
    gate = replicate_gate(config)
    # A reporter-only exclusion leaves the reporter values' group
    # panels, as the maps' own panels do, so a recorded steady interval describes
    # the panel drawn under the same key; growth panels are untouched.
    reporter_out = reporter_exclusions(config) if reporters else {}
    sig_parts, map_parts, jump_parts, window_counts = [], [], [], []
    cohort_rows: list[dict[str, Any]] = []
    for job, res in zip(done, results, strict=False):
        if not isinstance(res, dict):
            continue
        if not res["signals"].empty:
            sig_parts.append(res["signals"])
        cohort_rows += res["cohorts"]
        jump_parts += [j for j in res["jumps"] if not j.empty]
        window_counts += res["windows"]
        m = res["maps"]
        if not m.empty:
            m = experiment_cell_groups(m, identity)
            pairs = sparse_channel_pairs(analysis, job[2], gate).pairs
            map_parts.append(
                m.assign(
                    left_out=sparse_row_mask(m, pairs).to_numpy(),
                    **{
                        REPORTER_FLAG_COLUMN: reporter_row_mask(
                            m, reporter_out
                        ).to_numpy()
                    },
                )
            )
    disturbances = shared_disturbances(
        pd.concat(jump_parts, ignore_index=True) if jump_parts else None
    )
    tracking_root = _resolve_tracking_root(source_dir)
    disturbed_windows = _disturbed_windows_block(
        window_counts,
        read_shared_disturbances(analysis),
        disturbances,
        # Another set of positions answers another question, and so does a set
        # with a table that could not be read.
        comparable=not not_read
        and tracking_root is not None
        and {int(p) for p, _d in positions}
        == {int(p) for p, _d in _asked_positions(config, tracking_root)},
    )
    if not sig_parts:
        why = "no lineage table could be read"
        return {
            **none,
            "shared_disturbance_windows": disturbed_windows,
            "medium_switch": {**none["medium_switch"], "reason": why},
            "steady_state": {**none["steady_state"], "reason": why},
        }
    signals = experiment_cell_groups(pd.concat(sig_parts, ignore_index=True), identity)
    maps = pd.concat(map_parts, ignore_index=True) if map_parts else pd.DataFrame()
    frames = np.arange(int(signals["frame"].min()), int(signals["frame"].max()) + 1)
    grid = pd.DataFrame(
        {
            "position": np.repeat(sorted(signals["position"].unique()), len(frames)),
            "frame": np.tile(frames, signals["position"].nunique()),
        }
    )
    timed = growth_time_clock(grid, source_dir, config)
    hours_arr = timed.groupby("frame")["hours"].median().reindex(frames).to_numpy(float)
    hours = {int(f): float(h) for f, h in zip(frames, hours_arr, strict=True)}

    # Medium switches
    per_pos = signals.groupby(["position", "frame"])["elongation_per_frame"].mean()
    elongation = per_pos.groupby("frame").median() / step_h
    # Every frame of each disturbance, its whole span: its later
    # frames' area jump is no more growth than its first's.
    disturbed = disturbed_frames(disturbances)
    changes = growth_changes(elongation, hours, exclude=disturbed)
    candidates: list[dict[str, Any]] = switch_candidates(disturbances, changes, hours)
    declared, declared_source = declared_switches(config, int(frames[0]))
    unchecked = uncheckable_switches(declared, signals["frame"].unique(), hours)
    checked = [f for f in declared if f not in unchecked]
    # The switch each candidate is judged against, by the rule of the one answer
    # for all of them below.
    candidates = [
        {**c, "declared_switch": _switch_near(c["frame"], checked)} for c in candidates
    ]
    medium_switch = {
        **base,
        "evaluated": True,
        "declared_switches": declared,
        "declared_source": declared_source,
        # Declared switches with no tracked frame after them: not judged.
        "declared_unchecked": unchecked,
        "disturbances": disturbances,
        "growth_changes": changes,
        "candidates": candidates,
        "agrees_with_declared": agrees_with_declared(candidates, checked),
        "n_positions": int(signals["position"].nunique()),
        # Every position read, as the traces above: evidence beside the switch,
        # never a level statistic, so no gate leaves one out.
        "cohort_rates": _cohort_rates(
            cohort_rows,
            declared,
            channels,
            identity,
            steps=cohort_steps,
            step_h=step_h,
            tracked=(int(frames[0]), int(frames[-1])),
        ),
        "switch_evidence": _switch_evidence(
            signals,
            declared,
            hours,
            channels,
            disturbances,
            steps=cohort_steps,
            step_h=step_h,
            levels=_dose_levels(source_dir, config, analysis, gate, declared),
        ),
    }

    # Steady state, per panel of the depth x time view
    boundaries = declared or [
        c["frame"] for c in candidates if c["kind"] == "disturbance_and_growth_change"
    ]
    starts = [int(frames[0]), *[int(b) for b in boundaries if b > frames[0]]]
    segments = [
        (
            s,
            (starts[i + 1] - 1) if i + 1 < len(starts) else int(frames[-1]),
            "start" if i == 0 else "switch",
        )
        for i, s in enumerate(starts)
    ]
    try:
        axis, cm_map = group_map_or_pooled(
            source_dir, dict(config), sorted({int(p) for p, _d in positions})
        )
    except ValueError as exc:  # no sheet, or an unresolved grouping axis
        steady = {**base, "evaluated": False, "reason": f"grouping unavailable: {exc}"}
        return {
            "medium_switch": medium_switch,
            "steady_state": steady,
            "shared_disturbance_windows": disturbed_windows,
            "signals": signals,
            "hours": hours,
            "step_h": step_h,
        }
    pooled = axis.name == POOLED_AXIS.name
    panels_out: dict[str, dict[str, dict[str, list[dict[str, Any]]]]] = {}
    for channel in (
        sorted(pd.unique(maps["channel"]), key=str) if not maps.empty else []
    ):
        for col in sorted(c for c in maps.columns if c.endswith("_median")):
            value = col[: -len("_median")]
            value_kind = _steady_value_kind(value)
            if value_kind is None:
                continue
            for key, _title, rows in depth_time_panels(
                maps,
                value,
                dict(cm_map),
                pooled=pooled,
                channel=str(channel),
                axis=axis,
            ):
                matrix = rows.pivot_table(
                    index="depth_bin_center_um",
                    columns="frame",
                    values="value",
                    aggfunc="first",
                ).reindex(columns=frames)
                intervals = steady_intervals(
                    matrix.to_numpy(float),
                    frames,
                    hours_arr,
                    segments,
                    value_kind=value_kind,
                    disturbances=disturbed,
                )
                panels_out.setdefault(str(channel), {}).setdefault(value, {})[key] = (
                    intervals
                )
    windows = []
    for name, first, last in _resolve_split_ranges(config):
        per_panel = {
            f"{ch}/{key}": window_check(iv, first, last)
            for ch, by_value in panels_out.items()
            for key, iv in by_value.get(MAP_GROWTH, {}).items()
        }
        if not per_panel:
            continue
        windows.append(
            {
                "split": name,
                "window": [first, last],
                "frames_not_steady_max": max(
                    v["frames_not_steady"] for v in per_panel.values()
                ),
                "plateaus_max": max(v["plateaus"] for v in per_panel.values()),
                "per_panel": per_panel,
            }
        )
    steady = {
        **base,
        "evaluated": bool(panels_out),
        "basis": (
            f"depth profile ({bin_um:g} um bins) of each panel of the depth x "
            "time maps: a group median, or a position when not grouped"
        ),
        "segments": [
            {"start_frame": s, "end_frame": e, "starts_at": how}
            for s, e, how in segments
        ],
        "segment_source": declared_source or ("detected" if boundaries else None),
        "panels": panels_out,
        "windows": windows,
    }
    if not panels_out:
        from .depth_time import MIN_CELLS_PER_BIN

        steady["reason"] = (
            "no growth or reporter values in the lineage tables"
            if maps.empty
            else f"no depth bin holds {MIN_CELLS_PER_BIN} measured cell-frames"
        )
    return {
        "medium_switch": medium_switch,
        "steady_state": steady,
        "shared_disturbance_windows": disturbed_windows,
        "signals": signals,
        "hours": hours,
        "step_h": step_h,
    }


def switch_summary(block: Mapping[str, Any]) -> str:
    """One line on the medium switch, for the stage message and ``status``.

    Args:
        block: The verdict's ``medium_switch`` block.
    """
    if not block.get("evaluated"):
        return f"medium switch: not evaluated ({block.get('reason', 'no data')})"
    cands = block.get("candidates") or []
    words = {
        "disturbance_and_growth_change": "disturbance + growth change",
        "disturbance_only": "disturbance only",
        "growth_change_only": "growth change only",
    }
    found = ", ".join(
        f"{c['frame']} ({words.get(c['kind'], c['kind'])})" for c in cands
    )
    declared = block.get("declared_switches") or []
    agree = block.get("agrees_with_declared")
    unchecked = block.get("declared_unchecked") or []
    tail = (
        "no switch declared"
        if not declared
        else f"declared {', '.join(str(f) for f in declared)}: "
        + (
            "cannot be checked"
            if agree is None
            else "agrees"
            if agree
            else "does NOT agree"
        )
        + (
            f" ({', '.join(str(f) for f in unchecked)} not tracked after the switch)"
            if unchecked
            else ""
        )
    )
    return f"medium switch: candidates at frame {found or 'none'}; {tail}"


#: How the switch figure's foot names each candidate kind, in the order it lists them.
_FIGURE_KIND_WORDS = {
    "disturbance_and_growth_change": "disturbance + growth change",
    "disturbance_only": "disturbance",
    "growth_change_only": "growth change",
}


#: The candidate frames the switch figure's foot names before it shortens the
#: verdict's detail to name more.
_FIGURE_MIN_FRAMES = 4


def _frames_named(frames: Sequence[Any], k: int) -> str:
    """The first *k* of *frames*, then "and N more" for the rest."""
    shown = ", ".join(str(f) for f in frames[:k])
    rest = len(frames) - k
    return " ".join(t for t in (shown, f"and {rest} more" if rest else "") if t)


def _switch_figure_note(block: Mapping[str, Any]) -> str:
    """The medium-switch figure's foot: the candidate frames grouped
    by kind, then the declared switches' verdict, in at most
    `FIGURE_NOTE_MAX_WORDS` words however many candidates there are. The
    verdict is never cut; the frames past what fits are counted "and N more".
    The status line (`switch_summary`) keeps the full list.

    Args:
        block: The verdict's ``medium_switch`` block.
    """
    from .plotting import FIGURE_NOTE_MAX_WORDS

    cands = sorted(block.get("candidates") or [], key=lambda c: int(c["frame"]))
    declared = list(block.get("declared_switches") or [])
    unchecked = list(block.get("declared_unchecked") or [])
    agree = block.get("agrees_with_declared")
    verdict = (
        "cannot be checked"
        if agree is None
        else "agrees"
        if agree
        else "does NOT agree"
    )

    def head(k: int) -> str:
        if not cands:
            return "Candidate frames: none."
        groups: dict[str, list[int]] = {}
        for c in cands[:k]:
            groups.setdefault(str(c["kind"]), []).append(int(c["frame"]))
        order = [*_FIGURE_KIND_WORDS, *sorted(set(groups) - set(_FIGURE_KIND_WORDS))]
        parts = [
            f"{_FIGURE_KIND_WORDS.get(kind, kind)} {_frames_named(fs, len(fs))}"
            for kind in order
            if (fs := groups.get(kind))
        ]
        rest = len(cands) - k
        if rest:
            parts.append(f"and {rest} more")
        return "Candidate frames: " + "; ".join(parts) + "."

    def tail(kd: int, with_unchecked: bool) -> str:
        if not declared:
            return "No switch declared."
        text = f"Declared {_frames_named(declared, kd)}: {verdict}"
        if unchecked and with_unchecked:
            named = ", ".join(str(f) for f in unchecked)
            text += f" ({named} not tracked after it)"
        return text + "."

    # The frames first (a few of them before the verdict's detail), then the
    # verdict's untracked switches, then its declared frames.
    note = ""
    for least in (min(len(cands), _FIGURE_MIN_FRAMES), 0):
        for with_unchecked in (True, False):
            for kd in range(len(declared), 0, -1) if declared else (0,):
                for k in range(len(cands), least - 1, -1):
                    note = f"{head(k)} {tail(kd, with_unchecked)}"
                    if len(note.split()) <= FIGURE_NOTE_MAX_WORDS:
                        return note
    return note


def switch_cohort_summaries(block: Mapping[str, Any]) -> list[str]:
    """One line per declared switch with both rates of at least one channel.

    Args:
        block: The verdict's ``medium_switch`` block.
    """
    hours = (block.get("thresholds") or {}).get("switch_cohort_h", SWITCH_COHORT_H)
    lines = []
    for entry in block.get("cohort_rates") or []:
        parts = [
            f"{channel} {r['all_cells_before']:z.2f} to {r['all_cells_after']:z.2f}, "
            f"followed {r['cohort_before']:z.2f} to {r['cohort_after']:z.2f} "
            f"({r['cells_followed']} of {r['cells_at_start']} cells)"
            for channel, r in entry["channels"].items()
            if "reason" not in r
        ]
        if parts:
            lines.append(
                f"switch at frame {entry['frame']}: growth (h⁻¹) {hours:g} h before to "
                f"{hours:g} h after, of all cells and of the cells followed across it: "
                + "; ".join(parts)
            )
    return lines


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


def _add_frame_axis(ax: Any, hours: Mapping[int, float]) -> None:
    """Count frames along the top of *ax*, whose x is hours: the figure's foot names
    frames. Each tick sits at its own frame's hour, so a pause in the imaging
    moves the ticks apart instead of shifting every later one."""
    from matplotlib.ticker import MaxNLocator

    last, first = max(hours), min(hours)
    ticks = [
        int(f)
        for f in MaxNLocator(nbins=10, integer=True).tick_values(first, last)
        if int(f) in hours
    ]
    top = ax.secondary_xaxis("top")
    top.set_xticks([hours[f] for f in ticks], labels=[str(f) for f in ticks])
    top.set_xlabel("Frame", fontsize=9)
    top.tick_params(labelsize=8)


def draw_switch_figure(
    signals: Any,
    hours: Mapping[int, float],
    block: Mapping[str, Any],
    out_path: Any,
    *,
    step_h: float,
) -> bool:
    """``data_quality_medium_switch``: the traces the switch detector read.

    Cell size (median ln area) and elongation rate per position (thin) and over
    positions (black), and each background level minus its own median when the
    tables carry any; a line at each declared switch (black, dashed), shared
    disturbance (orange) and growth change (purple). Time runs in hours, with the
    frames the foot names counted along the top. Returns False when there is nothing
    to draw.

    Args:
        signals: The per-position, per-frame signals (`per_frame_signals` rows).
        hours: Absolute frame -> hours.
        block: The verdict's ``medium_switch`` block.
        out_path: Where the PNG goes (a Path).
        step_h: Hours between frames, as `measure_timeline` returns it.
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
    per_pos = (
        signals.groupby(["position", "frame"]).mean(numeric_only=True).reset_index()
    )
    # Every frame of the range, so an untracked stretch breaks the line instead
    # of being bridged by it.
    full = pd.MultiIndex.from_product(
        [sorted(per_pos["position"].unique()), sorted(hours)],
        names=["position", "frame"],
    )
    per_pos = per_pos.set_index(["position", "frame"]).reindex(full).reset_index()
    per_pos["hours"] = per_pos["frame"].map(hours)
    per_pos["elongation_per_h"] = per_pos["elongation_per_frame"] / step_h
    backgrounds = [c for c in per_pos.columns if c.startswith("background_")]
    rows = [
        ("log_area", "Median ln cell area"),
        ("elongation_per_h", "Elongation rate (h⁻¹)"),
    ]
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
            ax.plot(
                [hours.get(int(f), np.nan) for f in med.index],
                med.to_numpy(),
                color="black",
                lw=1.2,
            )
        for f in block.get("declared_switches") or []:
            ax.axvline(hours.get(int(f), np.nan), color="black", ls="--", lw=1.0)
        for d in block.get("disturbances") or []:
            ax.axvline(hours.get(int(d["frame"]), np.nan), color="#ff5a1f", lw=1.2)
        for c in block.get("growth_changes") or []:
            ax.axvline(hours.get(int(c["frame"]), np.nan), color="#8e44ad", lw=1.2)
        _apply_plot_style(ax, ylabel=label)
    axes[-1].set_xlabel("Hours")
    _add_frame_axis(axes[0], hours)
    fig.suptitle(
        "Medium switch: dashed = declared, orange = shared disturbance, "
        "purple = growth change",
        fontsize=10,
    )
    fig.tight_layout(rect=(0, 0, 1, 0.96))
    # The summary rides the stamped foot caption, the one text at the foot,
    # held to the note budget.
    # exclusion-footnote-exempt: per-position traces, not a level statistic; the
    # gate here only feeds the steady-state panels, which growth_depth_analysis
    # draws under active_exclusions.
    with active_footnote(wrap_footnote(fig, _switch_figure_note(block))):
        _save_figure_atomic(fig, out_path, dpi=PLOT_DPI)
    return True


#: The panels of `draw_switch_evidence_figure` under the growth, cell-size and
#: background ones: each `TRACKING_RATES` event and its axis label.
_TRACKING_LABELS = {
    "births_without_mother": "New tracks,\nno mother (%)",
    "ends_without_division": "Tracks lost\nor exited (%)",
    "steps_over_gate": "Steps over the\ngrowth gate (%)",
}


def draw_switch_evidence_figure(
    signals: Any,
    hours: Mapping[int, float],
    block: Mapping[str, Any],
    switch: int,
    out_path: Any,
    *,
    step_h: float,
    palette: Mapping[str, str],
) -> bool:
    """``data_quality_switch_<frame>``: what ``switch_evidence`` is read from, over
    `SWITCH_VIEW_H` on either side of one declared switch.

    One line per channel (per cell type of a channel that holds two): the median over
    positions, with the middle half of the positions shaded. From the top: elongation
    rate, with the followed cells' mean before and after as thick bars; median ln cell
    area; each background minus its own median, when the tables carry any; and the
    tracking events, pooled over positions. The switch is dashed, each shared
    disturbance orange. Returns False when no channel has evidence.

    Args:
        signals: The per-position, per-frame signals `measure_timeline` returns.
        hours: Absolute frame -> hours.
        block: The verdict's ``medium_switch`` block.
        switch: The declared switch, a frame of ``switch_evidence``.
        out_path: Where the PNG goes (a Path).
        step_h: Hours between frames, as `measure_timeline` returns it.
        palette: Channel -> colour (`channel_color_map`).
    """
    from matplotlib.figure import Figure

    from .plotting import (
        PLOT_DPI,
        _apply_plot_style,
        _save_figure_atomic,
        active_footnote,
        wrap_footnote,
    )
    from .scope import channel_colour, channel_legend

    entries = {int(e["frame"]): e for e in block.get("switch_evidence") or []}
    found = entries.get(int(switch), {}).get("channels") or {}
    channels = [ch for ch, got in found.items() if "reason" not in got]
    at = hours.get(int(switch))
    if not channels or at is None:
        return False
    # Every frame of the view, so an untracked one breaks the line.
    view = [f for f in sorted(hours) if abs(hours[f] - at) <= SWITCH_VIEW_H]
    since = {f: hours[f] - at for f in view}
    x = list(since.values())
    shown = signals[signals["frame"].isin(view)]
    backgrounds = [
        c
        for c in shown.columns
        if c.startswith("background_") and shown[c].notna().any()
    ]
    events = [
        e for e in _TRACKING_LABELS if e in shown.columns and shown[e].notna().any()
    ]
    labels = [
        "Elongation\nrate (h⁻¹)",
        "Median ln\ncell area",
        *(["Background minus\nits median (counts)"] if backgrounds else []),
        *(_TRACKING_LABELS[e] for e in events),
    ]
    fig = Figure(figsize=(9, 1.9 * len(labels) + 1.0))
    axes = list(np.atleast_1d(fig.subplots(len(labels), 1, sharex=True)))

    def per_position(rows: Any, column: str) -> Any:
        return rows.pivot_table(
            index="frame", columns="position", values=column
        ).reindex(view)

    def band(ax: Any, table: Any, colour: str, label: str | None = None) -> None:
        ax.plot(x, table.median(axis=1).to_numpy(), color=colour, lw=1.3, label=label)
        low, high = (table.quantile(q, axis=1).to_numpy() for q in (0.25, 0.75))
        ax.fill_between(x, low, high, color=colour, alpha=0.2, lw=0)

    followed = {
        int(e["frame"]): e["channels"] for e in block.get("cohort_rates") or []
    }.get(int(switch), {})
    for channel in channels:
        rows = shown[shown["channel"] == channel]
        colour = channel_colour(palette, channel)
        rate = per_position(rows, "elongation_per_frame") / step_h
        band(axes[0], rate, colour, channel_legend(palette, channel))
        kept = followed.get(channel) or {}
        if "cohort_before" in kept:
            for key, span in (
                ("cohort_before", (-SWITCH_COHORT_H, 0)),
                ("cohort_after", (0, SWITCH_COHORT_H)),
            ):
                axes[0].plot(
                    span,
                    [kept[key]] * 2,
                    color=colour,
                    lw=5,
                    alpha=0.45,
                    solid_capstyle="butt",
                )
        band(axes[1], per_position(rows, "log_area"), colour)
        for ax, event in zip(axes[len(labels) - len(events) :], events, strict=True):
            share = 100 * _pooled_rate(rows, event).reindex(view)
            ax.plot(x, share.to_numpy(), color=colour, lw=1.3)
    for i, column in enumerate(backgrounds):
        table = per_position(shown, column)
        band(
            axes[2], table - table.median(), f"C{i}", column.removeprefix("background_")
        )
    jolted = [
        f for f in disturbed_frames(block.get("disturbances") or []) if f in since
    ]
    for ax, label in zip(axes, labels, strict=True):
        ax.axvline(0, color="black", ls="--", lw=1.0)
        for f in jolted:
            ax.axvline(since[f], color="#ff5a1f", lw=1.2, alpha=0.6, zorder=0)
        _apply_plot_style(ax, ylabel=label)
    for ax in axes[len(labels) - len(events) :]:
        ax.set_ylim(bottom=0)  # once every channel is drawn: it stops the autoscale
    axes[-1].set_xlabel("Hours from the declared switch")
    _add_frame_axis(axes[0], since)
    fig.suptitle(f"Declared switch at frame {int(switch)}", fontsize=11)
    # One line of legend under the title, clear of the panels and the frame axis.
    head = 0.7 / float(fig.get_figheight())
    fig.legend(
        *axes[0].get_legend_handles_labels(),
        loc="upper center",
        bbox_to_anchor=(0.5, 1 - 0.5 * head),
        ncol=len(channels),
        fontsize=9,
        frameon=False,
    )
    if backgrounds:
        axes[2].legend(fontsize=7, frameon=False, loc="upper right")
    fig.align_ylabels(axes)
    fig.tight_layout(rect=(0, 0, 1, 1 - 0.75 * head))
    # exclusion-footnote-exempt: every position read, as `switch_evidence` itself; the
    # gate feeds only the verdict's per-dose numbers, which are not drawn.
    note = (
        "Lines: median over positions; bands: middle half. Thick bars: the followed "
        "cells. Dashed: the switch."
    )
    if jolted:
        note += " Orange: shared disturbance."
    with active_footnote(wrap_footnote(fig, note)):
        _save_figure_atomic(fig, out_path, dpi=PLOT_DPI)
    return True
