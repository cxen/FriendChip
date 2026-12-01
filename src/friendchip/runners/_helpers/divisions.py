"""Division validation: is a recorded division a real one?

Checks each division a lineage table records against the mask stack lineage
writes beside it (``segmentations_strack.h5``) on three criteria (containment,
persistence, no re-merge) and returns one verdict per mother.
:func:`validate_divisions` is the one door; ``single_cell_analysis`` is its only
caller today and owns what is done with the verdicts (validated rates, the
refusal policy, the caveat). No per-division table is persisted (
user decision). Depends on ``io`` (frame index, label ids, lazy HDF5 frames) and
``scope.logger``; scipy is imported only when a division is checked.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .io import label_stack_ids, load_frame_index, open_h5_frames
from .lineage_outputs import (
    MASK_STACK_H5_NAME as DIVISION_MASK_FILE,
)
from .lineage_outputs import SplitLineage, lineage_files, window_planes
from .scope import logger

__all__ = [
    "DIVISION_CHECKS",
    "DIVISION_LINEAGE_COLUMNS",
    "DIVISION_MASK_FILE",
    "LARGE_DAUGHTER_MIN_SHARE",
    "SMALL_DAUGHTER_MAX_SHARE",
    "small_daughter_divisions",
    "validate_divisions",
]

_FRAME = "frame"
_AREA = "area"

#
# At a treated level the tracked division rate can RISE relative to growth while the
# cells get longer, which cannot be real: most of the extra "divisions" are tracker artefacts
# (a fragment or neighbour linked as the second daughter, two daughters that re-merge
# within a few frames, a link error), verified on masks by the division-validation
# review. STRACK and lineage stay as they are (Applet parity; no upstream
# rerun, the user's decision): each recorded division is checked HERE, against the mask
# stack lineage already writes, and raw and validated counts are reported side by side.
#
# The rule and its thresholds were tuned by a sweep on 114 hand-scored
# consensus events (recall 43/43, precision 0.77; every criterion rejects artefacts
# no other one does) and a per-date calibration recorded in that bead.
# A division is VALID when all three hold:
#   (a) containment — both daughters' birth masks lie >= 30% inside the mother's
#       last-frame mask dilated 1 px (4-connected, i.e. taxicab distance <= 1);
#   (b) persistence — the smaller daughter's track (by birth area) lasts >= 2
#       frames in the lineage table, counting every jump-gate segment;
#   (c) no re-merge — following both daughters by maximum overlap for 6 frames
#       after birth, no single label ever covers >= 70% of the two followed
#       objects' summed area while each has >= 50% of its pixels on it.
# Labels come from the lineage table's `labelID` column, which indexes
# `segmentations_strack.h5` (bbox + area matching mislabelled a mother in the
# tuning sweep's first pass). Not a symmetry filter: real filaments
# divide at the tips, so an asymmetric cut is not evidence of an artefact (as the
# division-validation notes record).
#
# Known blind spots, stated wherever the metrics are described: a MOTHER that is
# two merged cells passes every criterion (8/8 in the hand set); segmentation
# deletes masks within 3 px of the crop border, so a division at the
# crop edge can fail validation for that reason alone.
#
# Module constants, not config keys: they are the measured output of a tuning
# sweep, not a preference, and a user changing one would be re-running that sweep
# without its hand set. Re-tune in a new sweep bead, never here.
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
DIVISION_CHECKS: tuple[str, ...] = ("checked", "censored", "unverifiable", "unvalidated")

#: The lineage-table columns validation reads: the mask label and bounding box of
#: each row, and the daughters each dividing track names.
DIVISION_LINEAGE_COLUMNS: tuple[str, ...] = (
    "labelID", "trackID_d1", "trackID_d2",
    "edges_min_row", "edges_min_col", "edges_max_row", "edges_max_col",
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
    return (int(row["edges_min_row"]), int(row["edges_min_col"]),
            int(row["edges_max_row"]), int(row["edges_max_col"]))


def _division_crop(
    boxes: list[tuple[int, int, int, int]], shape: tuple[int, ...]
) -> tuple[slice, slice]:
    r0 = max(0, min(b[0] for b in boxes) - _DIV_CROP_PAD_PX)
    c0 = max(0, min(b[1] for b in boxes) - _DIV_CROP_PAD_PX)
    r1 = min(shape[0], max(b[2] for b in boxes) + _DIV_CROP_PAD_PX)
    c1 = min(shape[1], max(b[3] for b in boxes) + _DIV_CROP_PAD_PX)
    return slice(r0, r1), slice(c0, c1)


def _check_one_division(
    cache: _PlaneCache, i_m: int, crop: tuple[slice, slice],
    lab_m: int, lab_small: int, lab_large: int,
    area_m: float, area_small: float, area_large: float,
    small_lifetime: int,
) -> dict[str, Any]:
    """The three criteria for one division whose mother's last plane is ``i_m``."""
    from scipy import ndimage as ndi  # only this view needs it

    sy, sx = crop
    m0 = cache.plane(i_m)[sy, sx]
    m1 = cache.plane(i_m + 1)[sy, sx]
    mom, small, large = m0 == lab_m, m1 == lab_small, m1 == lab_large
    # The label must BE the table's object: a stack that does not match the table
    # (wrong file, wrong frame mapping) would otherwise validate noise.
    if (abs(int(mom.sum()) - area_m) > 1 or abs(int(small.sum()) - area_small) > 1
            or abs(int(large.sum()) - area_large) > 1):
        return {"division_check": "unverifiable"}
    # (a) containment
    grown = ndi.binary_dilation(mom, iterations=_DIV_CONTAINMENT_DILATION_PX)
    containment = min(float(grown[small].mean()), float(grown[large].mean()))
    # (c) no re-merge: follow both daughters by maximum overlap
    remerged = False
    cur1, cur2 = small, large
    for k in range(1, _DIV_REMERGE_WINDOW_FRAMES + 1):
        i = i_m + 1 + k
        mk = cache.plane(i)[sy, sx]
        o1 = np.bincount(mk[cur1])
        o2 = np.bincount(mk[cur2])
        o1[0] = 0
        o2[0] = 0
        if int(np.max(o1)) == 0 or int(np.max(o2)) == 0:
            break  # a follower vanished: nothing left to re-merge
        l1, l2 = int(np.argmax(o1)), int(np.argmax(o2))
        n1, n2 = int(cur1.sum()), int(cur2.sum())
        if (l1 == l2 and o1[l1] >= _DIV_REMERGE_DAUGHTER_ON_LABEL * n1
                and o2[l2] >= _DIV_REMERGE_DAUGHTER_ON_LABEL * n2):
            full = cache.areas(i)
            if float(full[l1]) / float(n1 + n2) >= _DIV_REMERGE_COVERAGE:
                remerged = True
                break
        cur1, cur2 = mk == l1, mk == l2
    return {
        "division_check": "checked",
        "division_containment": containment,
        "division_fail_containment": containment < _DIV_CONTAINMENT_MIN,
        "division_fail_persistence": small_lifetime < _DIV_PERSISTENCE_MIN_FRAMES,
        "division_fail_remerge": remerged,
    }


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
        raw: One lineage table (``track_output_strack_updated.csv``) as read,
            with every jump-gate segment; needs ``frame``, ``area`` and the
            ``trackID_d1`` / ``trackID_d2`` daughter columns. Without them,
            or empty, the answer is an empty set.
    """
    need = {_FRAME, _AREA, "trackID_d1", "trackID_d2"}
    if raw.empty or not need <= set(raw.columns):
        return set()
    df = raw.assign(_tid=pd.to_numeric(label_stack_ids(raw), errors="coerce"),
                    _f=pd.to_numeric(raw[_FRAME], errors="coerce"),
                    _a=pd.to_numeric(raw[_AREA], errors="coerce"))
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
        if (small / mother_area < SMALL_DAUGHTER_MAX_SHARE
                and large / mother_area >= LARGE_DAUGHTER_MIN_SHARE):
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
        raw: One lineage table (``track_output_strack_updated.csv``) as read,
            with every jump-gate segment; needs ``frame``, ``area`` and the
            ``trackID_d1`` / ``trackID_d2`` daughter columns. Also
            ``labelID`` and the four ``edges_*`` bounding-box columns.
        lineage_dir: The table's ``lineage/`` directory, holding
            ``segmentations_strack.h5`` (the label stack) and the frame index
            that maps absolute frames to its planes, or its `SplitLineage`.

    On a split cut out of a whole-movie stack only the planes up
    to the split's last frame are read: a division too close to it is
    ``censored`` as on a stack tracked for that split alone, so a
    split's verdicts depend on its own frames only. A cut whose window is not
    recorded is not validated (``None``).
    """
    need = {_FRAME, "labelID", "trackID_d1", "trackID_d2", _AREA,
            "edges_min_row", "edges_min_col", "edges_max_row", "edges_max_col"}
    if raw.empty or not need <= set(raw.columns):
        return None
    tid = label_stack_ids(raw)
    df = raw.assign(_tid=pd.to_numeric(tid, errors="coerce"),
                    _f=pd.to_numeric(raw[_FRAME], errors="coerce"))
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
        if (int(r1["_f"]) != f + 1 or int(r2["_f"]) != f + 1 or i_m < 0
                or fidx.to_index(f + 1) != i_m + 1):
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
                cache, i_m, _division_crop([_bbox(m), _bbox(r1), _bbox(r2)], shape),
                int(m["labelID"]), int(rs["labelID"]), int(rl["labelID"]),
                float(m[_AREA]), float(rs[_AREA]), float(rl[_AREA]),
                int(lifetime.loc[ds]),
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
            "stack belongs to this lineage table", files.lineage_dir, n_bad, len(todo),
            files.masks_h5.name,
        )
    return out
