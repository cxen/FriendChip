"""Division validation: is a recorded division a real one?

Checks each division a lineage table records against the mask stack lineage
writes beside it (``segmentations_strack.h5``) on three criteria (containment,
persistence, no re-merge) and returns one verdict per mother.
:func:`validate_divisions` is the one door. The verdicts are counted by
:func:`division_validation_counts`, pooled into a keep fraction by
:func:`pooled_keep_fraction`, and judged per (channel, level) by
:func:`division_refusal`, the one refusal rule and its thresholds;
what a stage does with a refused level (``single_cell_analysis`` blanks its
division rates, the caveat travels with them) stays the stage's. No
per-division table is persisted (user decision). Depends on
``io`` (frame index, label ids, lazy HDF5 frames), ``factors`` (the level's
axis and label) and ``scope.logger``; OpenCV is imported only when a division
is checked.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .factors import axis_is_numeric, level_label
from .io import label_stack_ids, load_frame_index, open_h5_frames
from .lineage_outputs import (
    MASK_STACK_H5_NAME as DIVISION_MASK_FILE,
)
from .lineage_outputs import SplitLineage, lineage_files, window_planes
from .packtrack import PACK_STEP_LINEAGE_COLUMNS
from .scope import logger

__all__ = [
    "DIVISION_CHECKS",
    "DIVISION_COUNT_COLUMNS",
    "DIVISION_FAIL_COLUMNS",
    "DIVISION_LINEAGE_COLUMNS",
    "DIVISION_MASK_FILE",
    "LARGE_DAUGHTER_MIN_SHARE",
    "SMALL_DAUGHTER_MAX_SHARE",
    "_DIV_KEEP_FLOOR",
    "_DIV_KEEP_RELATIVE_MIN",
    "_DIV_MIN_CHECKED",
    "division_refusal",
    "division_validation_counts",
    "pooled_keep_fraction",
    "small_daughter_divisions",
    "validate_divisions",
]

_FRAME = "frame"
_AREA = "area"

# Each recorded division is checked against the mask stack; STRACK and lineage stay as
# they are. It is VALID when (a) both daughters' birth masks lie >= 30%
# inside the mother's last mask dilated 1 px, (b) the smaller daughter lasts >= 2 frames
# over all segments, and (c) for 6 frames no label covers >= 70% of the two with >= 50%
# of each on it. (c) costs some real divisions but stops repeat counts. A
# mother of two merged cells passes; a division at the crop edge can fail.
# Tuned in a sweep whose precision is in-sample: re-tune in a new sweep,
# never on the held-out events, and never as config keys.
_DIV_CONTAINMENT_MIN = 0.30
_DIV_CONTAINMENT_DILATION_PX = 1
_DIV_PERSISTENCE_MIN_FRAMES = 2
_DIV_REMERGE_WINDOW_FRAMES = 6
_DIV_REMERGE_COVERAGE = 0.70
_DIV_REMERGE_DAUGHTER_ON_LABEL = 0.50
#: Pixels around the mother + daughters' bounding boxes that a division's masks
#: are cut to (the sweep's crop, so a follower is measured the same way).
_DIV_CROP_PAD_PX = 40
#: Planes read per HDF5 access while streaming the mask stack.
_DIV_READ_BLOCK = 32
#: Not a tuned criterion: the share of a lineage folder's divisions whose labels
#: do not match the mask stack above which the log warns that the stack may not
#: belong to the table. The divisions are counted unverifiable
#: either way; this only decides the warning.
_DIV_UNMATCHED_WARN_SHARE = 0.05
#: A recorded division whose smaller daughter is under this share of the mother's
#: area and whose larger daughter is at or above `LARGE_DAUGHTER_MIN_SHARE` of it
#: (areas at each daughter's first frame, the mother's at its last) is REPORTED
#: apart, in counts and shares beside the raw and validated ones. It
#: is a count, not a rule: nothing is removed from a rate, a verdict or a refusal
#: for it. The cuts are the ones the corpus count was taken at (5.2 M recorded
#: divisions). They are in `single_cell_analysis`'s `_job.json`.
SMALL_DAUGHTER_MAX_SHARE = 0.20
LARGE_DAUGHTER_MIN_SHARE = 0.80

#: The dataset of `DIVISION_MASK_FILE`, the mask stack the lineage table's
#: `labelID` indexes (its name is the lineage-output door's, imported above).
_DIV_MASK_KEY = "segmentations"

#: `division_check` values carried on each dividing track.
#: checked       — all three criteria evaluated; the fail columns say which failed
#: censored      — the 6-frame re-merge window runs past the analysis window
#: unverifiable  — a daughter is missing, is not born the frame after, or a
#:                 label's mask does not match the table's area (±1 px)
#: unvalidated   — validation could not run: no readable mask stack beside the
#:                 lineage table, or a table without `labelID` / bounding boxes
DIVISION_CHECKS: tuple[str, ...] = (
    "checked",
    "censored",
    "unverifiable",
    "unvalidated",
)

#: The lineage-table columns validation reads: the mask label and bounding box of
#: each row, the daughters each dividing track names, and, where tracking followed the
#: image's motion, the step it predicted (absent from a STRACK table).
DIVISION_LINEAGE_COLUMNS: tuple[str, ...] = (
    "labelID",
    "trackID_d1",
    "trackID_d2",
    "edges_min_row",
    "edges_min_col",
    "edges_max_row",
    "edges_max_col",
    *PACK_STEP_LINEAGE_COLUMNS,
)


class _PlaneCache:
    """The mask stack streamed forward in blocks, with each plane's label areas.

    Divisions are visited in frame order, so a plane is read once and dropped
    when the next division starts after it: a stack is never held whole (one
    measured position is ~250 MB of int32 labels).
    """

    def __init__(self, frames: Any) -> None:
        self._frames = frames
        self._planes: dict[int, np.ndarray] = {}
        self._areas: dict[int, np.ndarray] = {}
        self.n = len(frames)

    def plane(self, i: int) -> np.ndarray:
        if i not in self._planes:
            hi = min(self.n, i + _DIV_READ_BLOCK)
            block = self._frames.read_many(range(i, hi))
            for j, p in zip(range(i, hi), block, strict=True):
                if j not in self._planes:
                    self._planes[j] = p
        return self._planes[i]

    def areas(self, i: int) -> np.ndarray:
        if i not in self._areas:
            self._areas[i] = np.bincount(self.plane(i).ravel())
        return self._areas[i]

    def drop_before(self, i: int) -> None:
        for j in [j for j in self._planes if j < i]:
            del self._planes[j]
            self._areas.pop(j, None)


def _bbox(row: Any) -> tuple[int, int, int, int]:
    return (
        int(row["edges_min_row"]),
        int(row["edges_min_col"]),
        int(row["edges_max_row"]),
        int(row["edges_max_col"]),
    )


def _division_crop(
    boxes: list[tuple[int, int, int, int]], shape: tuple[int, ...]
) -> tuple[slice, slice]:
    r0 = max(0, min(b[0] for b in boxes) - _DIV_CROP_PAD_PX)
    c0 = max(0, min(b[1] for b in boxes) - _DIV_CROP_PAD_PX)
    r1 = min(shape[0], max(b[2] for b in boxes) + _DIV_CROP_PAD_PX)
    c1 = min(shape[1], max(b[3] for b in boxes) + _DIV_CROP_PAD_PX)
    return slice(r0, r1), slice(c0, c1)


def _share(mask: np.ndarray, selection: np.ndarray, n_selected: int) -> float:
    """The share of ``selection``'s ``n_selected`` pixels that lie on ``mask``.

    The mean of ``mask[selection]`` from a count; an empty selection keeps that
    mean's NaN.
    """
    if not n_selected:
        return float(mask[selection].mean())
    return float(np.count_nonzero(mask & selection)) / n_selected


def _grown(mask: np.ndarray, iterations: int) -> np.ndarray:
    """``mask`` (bool, 2-D) dilated by ``iterations`` pixels, 4-connected, nothing
    coming in from past the edge."""
    import cv2  # type: ignore[import-untyped]  # only this view needs it

    if mask.size == 0:
        return mask.copy()  # OpenCV refuses an empty image; nothing to grow
    cross = cv2.getStructuringElement(cv2.MORPH_CROSS, (3, 3))
    grown = cv2.dilate(
        np.ascontiguousarray(mask).view(np.uint8), cross, iterations=iterations
    )
    return grown.view(bool)


def _moved(mask: np.ndarray, step: tuple[int, int]) -> np.ndarray:
    """``mask`` moved by whole ``(rows, columns)``; what leaves the frame is lost and
    what enters is empty."""
    dy, dx = step
    h, w = mask.shape
    moved = np.zeros_like(mask)
    if abs(dy) < h and abs(dx) < w:
        moved[max(dy, 0) : h + min(dy, 0), max(dx, 0) : w + min(dx, 0)] = mask[
            max(-dy, 0) : h + min(-dy, 0), max(-dx, 0) : w + min(-dx, 0)
        ]
    return moved


def _check_one_division(
    cache: _PlaneCache,
    i_m: int,
    crop: tuple[slice, slice],
    lab_m: int,
    lab_small: int,
    lab_large: int,
    area_m: float,
    area_small: float,
    area_large: float,
    small_lifetime: int,
    step: tuple[int, int] = (0, 0),
) -> dict[str, Any]:
    """The three criteria for one division whose mother's last plane is ``i_m``.

    ``step`` is how far the images say the mother moved into the next plane, in whole
    ``(rows, columns)``. Containment then counts at her place or where she went,
    whichever holds the daughters better: near the opening a mother moves by more than
    her width in a frame, and her real daughters lie off her old place.
    """
    sy, sx = crop
    m0 = cache.plane(i_m)[sy, sx]
    m1 = cache.plane(i_m + 1)[sy, sx]
    mom, small, large = m0 == lab_m, m1 == lab_small, m1 == lab_large
    # The label must BE the table's object: a stack that does not match the table
    # (wrong file, wrong frame mapping) would otherwise validate noise.
    n_small, n_large = int(np.count_nonzero(small)), int(np.count_nonzero(large))
    if (
        abs(int(np.count_nonzero(mom)) - area_m) > 1
        or abs(n_small - area_small) > 1
        or abs(n_large - area_large) > 1
    ):
        return {"division_check": "unverifiable"}
    # (a) containment
    grown = _grown(mom, _DIV_CONTAINMENT_DILATION_PX)
    containment = min(_share(grown, small, n_small), _share(grown, large, n_large))
    if step != (0, 0):
        moved = _moved(grown, step)
        containment = max(
            containment,
            min(_share(moved, small, n_small), _share(moved, large, n_large)),
        )
    # (c) no re-merge: follow both daughters by maximum overlap
    remerged = False
    cur1, cur2 = small, large
    n1, n2 = n_small, n_large
    for k in range(1, _DIV_REMERGE_WINDOW_FRAMES + 1):
        i = i_m + 1 + k
        mk = cache.plane(i)[sy, sx]
        o1 = np.bincount(mk[cur1])
        o2 = np.bincount(mk[cur2])
        o1[0] = 0
        o2[0] = 0
        l1, l2 = int(np.argmax(o1)), int(np.argmax(o2))
        if int(o1[l1]) == 0 or int(o2[l2]) == 0:
            break  # a follower vanished: nothing left to re-merge
        if (
            l1 == l2
            and o1[l1] >= _DIV_REMERGE_DAUGHTER_ON_LABEL * n1
            and o2[l2] >= _DIV_REMERGE_DAUGHTER_ON_LABEL * n2
        ):
            full = cache.areas(i)
            if float(full[l1]) / float(n1 + n2) >= _DIV_REMERGE_COVERAGE:
                remerged = True
                break
        cur1, cur2 = mk == l1, mk == l2
        n1, n2 = int(np.count_nonzero(cur1)), int(np.count_nonzero(cur2))
    return {
        "division_check": "checked",
        "division_containment": containment,
        "division_fail_containment": containment < _DIV_CONTAINMENT_MIN,
        "division_fail_persistence": small_lifetime < _DIV_PERSISTENCE_MIN_FRAMES,
        "division_fail_remerge": remerged,
    }


def _predicted_step(row: Any) -> tuple[int, int]:
    """The whole ``(rows, columns)`` step tracking recorded into ``row``'s frame, or none.

    ``row`` is a daughter's first row, whose step is her mother's. A STRACK table has no
    such column, and its divisions are judged at the mother's place alone, as before.
    """
    x, y = (row.get(name) for name in PACK_STEP_LINEAGE_COLUMNS)
    if x is None or y is None or pd.isna(x) or pd.isna(y):
        return (0, 0)
    return (round(float(y)), round(float(x)))


def small_daughter_divisions(raw: pd.DataFrame) -> set[int]:
    """The mothers whose recorded division has the small-daughter shape.

    Table geometry only, no mask stack: ``raw`` is the ``_updated.csv`` as read. A
    recorded division is the last row of an original track (``label_stack_ids``)
    that names two daughters, exactly as in :func:`validate_divisions`, so one
    division is one mother. Its daughters are the first rows of the two tracks
    named; the smaller daughter's area is under ``SMALL_DAUGHTER_MAX_SHARE`` of the
    mother's and the larger's at least ``LARGE_DAUGHTER_MIN_SHARE`` of it. A
    division with a daughter missing from the table, or no mother area, is not
    counted. Does not touch the verdicts: it is a separate read of the same table.

    Args:
        raw: One lineage table as read, with every jump-gate segment. Needs ``frame``,
            ``area``, ``trackID_d1`` and ``trackID_d2``; without them, or empty, the
            answer is an empty set.
    """
    need = {_FRAME, _AREA, "trackID_d1", "trackID_d2"}
    if raw.empty or not need <= set(raw.columns):
        return set()
    df = raw.assign(
        _tid=pd.to_numeric(label_stack_ids(raw), errors="coerce"),
        _f=pd.to_numeric(raw[_FRAME], errors="coerce"),
        _a=pd.to_numeric(raw[_AREA], errors="coerce"),
    )
    df = df.dropna(subset=["_tid", "_f"])
    if df.empty:
        return set()
    grp = df.groupby("_tid")
    first = df.loc[grp["_f"].idxmin()].set_index("_tid")
    last = df.loc[grp["_f"].idxmax()].set_index("_tid")
    div = last[last["trackID_d1"].notna() & last["trackID_d2"].notna()]
    out: set[int] = set()
    for mid, m in div.iterrows():
        d1, d2 = int(m["trackID_d1"]), int(m["trackID_d2"])
        mother_area = float(m["_a"])
        if d1 not in first.index or d2 not in first.index or not mother_area > 0:
            continue
        a1, a2 = float(first.loc[d1, "_a"]), float(first.loc[d2, "_a"])
        small, large = min(a1, a2), max(a1, a2)
        if (
            small / mother_area < SMALL_DAUGHTER_MAX_SHARE
            and large / mother_area >= LARGE_DAUGHTER_MIN_SHARE
        ):
            out.add(int(mid))
    return out


def validate_divisions(
    raw: pd.DataFrame, lineage_dir: Path | SplitLineage
) -> dict[int, dict[str, Any]] | None:
    """Check every recorded division in one lineage table against its mask stack.

    ``raw`` is the ``_updated.csv`` as read, BEFORE the pre-jump restriction: a
    daughter's persistence counts every one of its segments, as the sweep did.
    A recorded division is the last row of an original track (``label_stack_ids``:
    ``source_trackID``, else ``trackID``) that names two daughters. Returns ``{mother original trackID: verdict}``;
    each verdict carries ``division_check`` (one of ``DIVISION_CHECKS``) and, when
    ``checked``, the three ``division_fail_*`` booleans. ``None`` when validation
    cannot run at all (no mask stack, or a table without the label columns): the
    caller marks every division ``unvalidated``.

    Args:
        raw: One lineage table as read, with every jump-gate segment. Needs ``frame``,
            ``area``, ``labelID``, ``trackID_d1``, ``trackID_d2`` and the four
            ``edges_*`` columns.
        lineage_dir: The table's ``lineage/`` directory, holding
            ``segmentations_strack.h5`` (the label stack) and the frame index
            that maps absolute frames to its planes, or its `SplitLineage`.

    On a split cut out of a whole-movie stack only the planes up
    to the split's last frame are read: a division too close to it is
    ``censored`` as on a stack tracked for that split alone, so a
    split's verdicts depend on its own frames only. A cut whose window is not
    recorded is not validated (``None``).
    """
    need = {
        _FRAME,
        "labelID",
        "trackID_d1",
        "trackID_d2",
        _AREA,
        "edges_min_row",
        "edges_min_col",
        "edges_max_row",
        "edges_max_col",
    }
    if raw.empty or not need <= set(raw.columns):
        return None
    tid = label_stack_ids(raw)
    df = raw.assign(
        _tid=pd.to_numeric(tid, errors="coerce"),
        _f=pd.to_numeric(raw[_FRAME], errors="coerce"),
    )
    df = df.dropna(subset=["_tid", "_f"])
    if df.empty:
        return {}
    grp = df.groupby("_tid")
    first = df.loc[grp["_f"].idxmin()].set_index("_tid")
    last = df.loc[grp["_f"].idxmax()].set_index("_tid")
    lifetime = grp.size()
    div = last[last["trackID_d1"].notna() & last["trackID_d2"].notna()]
    if div.empty:
        return {}

    files = lineage_files(lineage_dir)
    frames = open_h5_frames(files.masks_h5, _DIV_MASK_KEY, dtype=np.int32)
    if frames is None or len(frames) == 0:
        return None
    # The absolute-frame mapping: `tracking_strack.h5` carries it as data on a
    # current output; the mask file itself never does, and falls back to the
    # manifest beside it. Both stacks are written from the same planes.
    fidx = load_frame_index(files.tracks_h5)
    if not fidx.is_absolute:
        fidx = load_frame_index(files.masks_h5)
    cache = _PlaneCache(frames)
    if files.is_cut:
        try:
            planes = window_planes(files, [fidx.to_frame(i) for i in range(cache.n)])
        except ValueError as exc:
            logger.warning("Divisions not validated: %s", exc)
            return None
        cache.n = max(planes) + 1 if planes else 0
    shape = tuple(frames.shape[1:])

    out: dict[int, dict[str, Any]] = {}
    todo: list[tuple[int, int, Any]] = []
    for mid, m in div.iterrows():
        mother = int(mid)
        d1, d2 = int(m["trackID_d1"]), int(m["trackID_d2"])
        f = int(m["_f"])
        if d1 not in first.index or d2 not in first.index:
            out[mother] = {"division_check": "unverifiable"}
            continue
        r1, r2 = first.loc[d1], first.loc[d2]
        i_m = fidx.to_index(f)
        if (
            int(r1["_f"]) != f + 1
            or int(r2["_f"]) != f + 1
            or i_m < 0
            or fidx.to_index(f + 1) != i_m + 1
        ):
            out[mother] = {"division_check": "unverifiable"}
            continue
        if i_m + 1 + _DIV_REMERGE_WINDOW_FRAMES >= cache.n:
            out[mother] = {"division_check": "censored"}
            continue
        todo.append((i_m, mother, (m, r1, r2, d1, d2)))

    n_bad = 0
    for i_m, mother, (m, r1, r2, d1, d2) in sorted(todo, key=lambda t: t[0]):
        cache.drop_before(i_m)
        a1, a2 = float(r1[_AREA]), float(r2[_AREA])
        small_first = a1 <= a2
        rs, rl = (r1, r2) if small_first else (r2, r1)
        ds = d1 if small_first else d2
        try:
            verdict = _check_one_division(
                cache,
                i_m,
                _division_crop([_bbox(m), _bbox(r1), _bbox(r2)], shape),
                int(m["labelID"]),
                int(rs["labelID"]),
                int(rl["labelID"]),
                float(m[_AREA]),
                float(rs[_AREA]),
                float(rl[_AREA]),
                int(lifetime.loc[ds]),
                _predicted_step(rs),
            )
        except (ValueError, IndexError, KeyError) as exc:
            logger.debug("Division of track %d not checkable: %s", mother, exc)
            verdict = {"division_check": "unverifiable"}
        n_bad += verdict["division_check"] == "unverifiable"
        out[mother] = verdict
    if todo and n_bad > _DIV_UNMATCHED_WARN_SHARE * len(todo):
        # More than a stray label: the stack and the table disagree, so the
        # divisions here are reported unverifiable rather than judged.
        logger.warning(
            "%s: %d of %d divisions' labels do not match %s — check that the mask "
            "stack belongs to this lineage table",
            files.lineage_dir,
            n_bad,
            len(todo),
            files.masks_h5.name,
        )
    return out


# ---------------------------------------------------------------------------
# Counting the verdicts, and the refusal: one rule for every stage that rests on
# recorded divisions, moved here from single_cell_analysis.
# ---------------------------------------------------------------------------

_NAN = float("nan")

#: Where a division is refused (the chosen design: validate here, never in
#: tracking). Set from the tuning sweep's calibration (where
#: its per-date table is recorded).
#: RELATIVE: a level keeping < 0.85 × the reference level's fraction loses far
#: more to validation than the control does. The cut is set so that the control's
#: own variation from one date to the next does not trip it, while a treated level
#: losing markedly more than its own date's control does.
#: FLOOR: a level keeping < 0.50 is refused whatever the reference — more than
#: half its recorded divisions are artefacts, so the raw rate is over 2× the
#: validated one. A reference below it (a strain that barely grows there, for
#: example) is no clean control.
_DIV_KEEP_RELATIVE_MIN = 0.85
_DIV_KEEP_FLOOR = 0.50
#: Fewer checkable divisions than this at a level (or at its reference) and the
#: keep fraction is too noisy to judge: the level is `unassessed`, not refused.
_DIV_MIN_CHECKED = 20

#: The three criteria's per-division fail flags (a verdict's ``division_fail_*``)
#: and the count column each is summed into.
DIVISION_FAIL_COLUMNS: tuple[tuple[str, str], ...] = (
    ("division_fail_containment", "n_rejected_containment"),
    ("division_fail_persistence", "n_rejected_persistence"),
    ("division_fail_remerge", "n_rejected_remerge"),
)
#: Per-position/level count columns of the validation, summed when pooling.
DIVISION_COUNT_COLUMNS: tuple[str, ...] = (
    "n_divisions_checked",
    "n_divisions_validated",
    "n_divisions_censored",
    "n_divisions_unverifiable",
    "n_divisions_unvalidated",
    *(count for _, count in DIVISION_FAIL_COLUMNS),
    "n_divisions_small_daughter",
    "n_divisions_small_daughter_validated",
)


def division_validation_counts(divided: pd.DataFrame) -> dict[str, float]:
    """Validation counts over one group's recorded divisions.

    One row per division (a dividing track, or its mother), carrying its
    verdict's ``division_check`` and, when ``checked``, the ``division_fail_*``
    flags of ``DIVISION_FAIL_COLUMNS``. A frame without ``division_check`` (built
    before validation existed, or by a test) counts every division as
    ``unvalidated``, never as valid. Returns one value per
    ``DIVISION_COUNT_COLUMNS`` entry; the small-daughter counts are NaN, not 0,
    without a ``division_small_daughter`` column.

    Args:
        divided: The group's divisions, one row each: ``division_check`` (one of
            ``DIVISION_CHECKS``), the fail flags, and optionally
            ``division_small_daughter``.
    """
    if "division_check" in divided.columns:
        check = divided["division_check"]
    else:
        check = pd.Series("unvalidated", index=divided.index, dtype=object)
    checked = divided[check == "checked"]
    fails = pd.DataFrame(
        {
            col: (pd.to_numeric(checked[col], errors="coerce").fillna(0.0) > 0)
            if col in checked.columns
            else False
            for col, _ in DIVISION_FAIL_COLUMNS
        },
        index=checked.index,
    )
    n_checked = int(len(checked))
    n_valid = int((~fails.any(axis=1)).sum()) if n_checked else 0
    counts: dict[str, float] = {
        "n_divisions_checked": n_checked,
        "n_divisions_validated": n_valid,
        "n_divisions_censored": int((check == "censored").sum()),
        "n_divisions_unverifiable": int((check == "unverifiable").sum()),
        "n_divisions_unvalidated": int((check.isna() | (check == "unvalidated")).sum()),
    }
    for col, count in DIVISION_FAIL_COLUMNS:
        counts[count] = int(fails[col].sum()) if n_checked else 0
    # The small-daughter shape, counted over the same divisions and
    # removing none of them: recorded, and among those that passed all three
    # criteria. A frame without the flag (built before it) has no count, not 0.
    if "division_small_daughter" in divided.columns:
        shaped = (
            pd.to_numeric(divided["division_small_daughter"], errors="coerce").fillna(0)
            > 0
        )
        counts["n_divisions_small_daughter"] = int(shaped.sum())
        passed = checked.index[~fails.any(axis=1)] if n_checked else checked.index
        counts["n_divisions_small_daughter_validated"] = int(shaped.loc[passed].sum())
    else:
        counts["n_divisions_small_daughter"] = _NAN
        counts["n_divisions_small_daughter_validated"] = _NAN
    return counts


def pooled_keep_fraction(pooled: pd.DataFrame) -> pd.Series:
    """The keep fraction of pooled counts: validated ÷ checked, NaN where none was checked.

    Computed from the SUMMED counts, never averaged over positions, so a level's
    fraction weighs each checked division once.

    Args:
        pooled: One row per pooled group, with the summed
            ``n_divisions_checked`` and ``n_divisions_validated``.
    """
    n_chk = pd.to_numeric(pooled["n_divisions_checked"], errors="coerce")
    return pd.to_numeric(
        pooled["n_divisions_validated"], errors="coerce"
    ) / n_chk.where(n_chk > 0)


def division_refusal(pooled: pd.DataFrame) -> pd.DataFrame:
    """Decide, per (channel, level), whether the division metrics may be read.

    They are refused, with a reason, where validation removes far more recorded
    divisions than at the same channel's reference level. The caller passes
    one split at a time. The thresholds are ``_DIV_KEEP_RELATIVE_MIN`` and
    ``_DIV_KEEP_FLOOR``.

    Adds ``reference_level``, ``reference_keep_fraction``, ``division_metrics_status``
    (``ok`` / ``refused`` / ``unassessed`` / ``unvalidated``) and
    ``division_status_reason``.

    **The reference** is level 0 of a numeric axis. An axis with no level 0
    (categorical, or numeric without a zero) names no control, so the channel's level
    that keeps the largest fraction is used. A single level, as in an ungrouped run, is
    judged on the floor alone. The reason states which was used.

    Args:
        pooled: One split's table, one row per (channel, level), with the division
            counts and ``division_keep_fraction``; ``n_divisions`` is NaN when
            unobservable. Returned as a copy.
    """
    out = pooled.copy()
    for col in ("reference_level", "division_status_reason", "division_metrics_status"):
        out[col] = pd.Series([None] * len(out), index=out.index, dtype=object)
    out["reference_keep_fraction"] = _NAN
    if out.empty:
        return out
    numeric = axis_is_numeric(out)
    lvl_num = pd.to_numeric(out["level"], errors="coerce") if numeric else None
    has_zero = bool(lvl_num is not None and (lvl_num == 0).any())
    for _, grp in out.groupby(out["channel"].astype(str), sort=False):
        n_chk = pd.to_numeric(grp["n_divisions_checked"], errors="coerce")
        keep = pd.to_numeric(grp["division_keep_fraction"], errors="coerce")
        n_unvalidated = pd.to_numeric(grp["n_divisions_unvalidated"], errors="coerce")
        enough = (n_chk >= _DIV_MIN_CHECKED) & keep.notna()
        ref_idx: Any = None
        if has_zero and lvl_num is not None:
            zero = [i for i in grp.index if lvl_num.loc[i] == 0]
            if zero and bool(enough.loc[zero[0]]):
                ref_idx = zero[0]
                no_ref = ""
            else:
                no_ref = (
                    f"level 0, the reference, has fewer than {_DIV_MIN_CHECKED} "
                    "checkable divisions for this channel"
                )
            basis = "the axis's zero level"
        else:
            cands = keep[enough]
            if len(grp) > 1 and not cands.empty:
                ref_idx = cands.idxmax()
            why_best = "the axis is categorical" if not numeric else "no level 0"
            basis = f"the best-kept level; {why_best}, so no level is the control"
            no_ref = (
                f"no level of this channel has {_DIV_MIN_CHECKED} checkable "
                "divisions to serve as the reference"
            )
        ref_keep = float(keep.loc[ref_idx]) if ref_idx is not None else _NAN
        ref_label = (
            level_label(out.loc[ref_idx, "level"], prefix="")
            if ref_idx is not None
            else None
        )
        for i in grp.index:
            k, n = float(keep.loc[i]), n_chk.loc[i]
            n_unval = n_unvalidated.loc[i]
            if ref_idx is not None:
                out.at[i, "reference_level"] = ref_label
                out.at[i, "reference_keep_fraction"] = ref_keep
            if pd.isna(out.loc[i, "n_divisions"]):
                status, why = (
                    "unassessed",
                    "no division could be observed (the lineage table has no split column)",
                )
            elif (pd.isna(n) or n == 0) and n_unval > 0:
                status, why = (
                    "unvalidated",
                    (
                        f"divisions could not be validated: no {DIVISION_MASK_FILE} mask stack, "
                        "or no labelID/bounding-box columns, beside the lineage table"
                    ),
                )
            elif not bool(enough.loc[i]):
                status, why = (
                    "unassessed",
                    (
                        f"only {0 if pd.isna(n) else int(n)} checkable divisions "
                        f"(fewer than {_DIV_MIN_CHECKED})"
                    ),
                )
            elif k < _DIV_KEEP_FLOOR:
                status, why = (
                    "refused",
                    (
                        f"validation kept only {k:.2f} of {int(n)} checkable divisions "
                        f"(below {_DIV_KEEP_FLOOR:.2f}): most recorded divisions here are "
                        "tracker artefacts"
                    ),
                )
            elif i == ref_idx:
                status, why = (
                    "ok",
                    (
                        f"reference level ({basis}): validation kept {k:.2f} of "
                        f"{int(n)} checkable divisions"
                    ),
                )
            elif ref_idx is None:
                if len(grp) == 1:
                    status, why = (
                        "ok",
                        (
                            f"one level, judged on the floor alone: validation kept "
                            f"{k:.2f} of {int(n)} checkable divisions"
                        ),
                    )
                else:
                    status, why = "unassessed", f"no reference: {no_ref}"
            elif ref_keep < _DIV_KEEP_FLOOR:
                status, why = (
                    "refused",
                    (
                        f"the reference level {ref_label} itself keeps only "
                        f"{ref_keep:.2f} (below {_DIV_KEEP_FLOOR:.2f}), so there is no "
                        "clean control to judge this level against"
                    ),
                )
            elif k < _DIV_KEEP_RELATIVE_MIN * ref_keep:
                status, why = (
                    "refused",
                    (
                        f"validation kept {k:.2f} of {int(n)} checkable divisions against "
                        f"{ref_keep:.2f} at the reference level {ref_label} ({basis}); "
                        f"below {_DIV_KEEP_RELATIVE_MIN:.2f}× the reference, far more "
                        "recorded divisions here are tracker artefacts"
                    ),
                )
            else:
                status, why = (
                    "ok",
                    (
                        f"validation kept {k:.2f} of {int(n)} checkable divisions against "
                        f"{ref_keep:.2f} at the reference level {ref_label} ({basis})"
                    ),
                )
            out.at[i, "division_metrics_status"] = status
            out.at[i, "division_status_reason"] = why
    return out
