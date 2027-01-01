"""Link one frame's cells to the next by the image's own motion.

The linker behind ``tracking.method: packtrack``. A cell in a packed chamber moves because
its neighbours move, so its next place is read from the images, not its history.

1. A cell's step is the median optical flow of the Phase image under its mask.
2. A link costs minus the log of its plausibility: overlap and distance after the step,
   area growth, length, orientation.
3. A division is one event with two daughters, costed on their union, line-up and split.
4. One integer program picks the cheapest set for the whole frame. An unlinked cell ends or
   starts a track at a fixed cost.

Pure array code. The costs are constants, not config keys: tuned on one experiment, then
frozen before a held-out test on another microscope.
"""

from __future__ import annotations

from collections.abc import Sequence
from itertools import chain
from typing import Any, NamedTuple

import numpy as np

__all__ = [
    "PACKTRACK_LINKING",
    "PACK_STEP_LINEAGE_COLUMNS",
    "PACK_STEP_TABLE_COLUMNS",
    "PackCells",
    "FrameLinks",
    "cell_steps",
    "image_motion",
    "link_frame_pair",
]

#: The method's name, in every tracking record: a changed cost re-tracks.
PACKTRACK_LINKING = "dis-flow-frame-assignment/v2"

#: The two columns a PackTrack tracking table adds: the step, in px, the images predicted for
#: the cell this row continues; NaN when the row continues none.
PACK_STEP_TABLE_COLUMNS: tuple[str, str] = ("Step_x", "Step_y")
#: The same two in the lineage table. `validate_divisions` reads them.
PACK_STEP_LINEAGE_COLUMNS: tuple[str, str] = ("pack_step_x", "pack_step_y")

# Costs are in natural-log units (nats).
#: A track that ends, and one that starts.
_END_COST = 5.0
_START_COST = 5.0
#: A division, before its shape is judged.
_DIVISION_COST = 3.0
#: How far from its predicted place a cell with no overlap is still looked for, px.
_REACH_PX = 12.0
#: Spread of the distance from the predicted place, px: a floor, plus a share of the step.
_POSITION_SPREAD_PX = 1.0
_POSITION_SPREAD_PER_STEP = 0.25
_POSITION_WEIGHT = 1.5
#: Expected ln(area) growth over one frame, and the spread around it.
_LOG_GROWTH = 0.03
_LOG_AREA_SPREAD = 0.12
_AREA_WEIGHT = 2.0
#: Length and orientation: the smallest evidence, since area and overlap carry most of it.
_SHAPE_WEIGHT = 0.5
_LOG_LENGTH_SPREAD = 0.15
_ANGLE_SPREAD_DEG = 15.0
#: The overlap term's floor, so a cell with no overlap has a finite cost.
_OVERLAP_FLOOR = 0.05
#: A daughter has at least this share of its pixels on the mother's place.
_DAUGHTER_MIN_COVER = 0.2
_DIVISION_LOG_AREA_SPREAD = 0.15
#: The daughters' line against the mother's long axis, times |sin(angle)|.
_LINE_UP_WEIGHT = 3.0
#: A daughter under this share of the pair costs extra: usually a mask fragment.
_SMALL_DAUGHTER_SHARE = 0.2
_SMALL_DAUGHTER_COST = 3.0
#: Daughters tried per mother, best covered first.
_MAX_DAUGHTERS_TRIED = 6
#: The flow is sorted as whole numbers of 1 / this px.
_FLOW_STEPS_PER_PX = 64


class PackCells:
    """The cells of one label image, by ascending label, with what linking reads.

    ``y``/``x`` are centroids, ``length``/``width`` the axes of the ellipse with the
    cell's second moments, and ``angle`` its long axis from +x in radians, modulo pi.
    ``index_image`` holds each pixel's cell rank, -1 on the background.
    """

    def __init__(self, labels: np.ndarray) -> None:
        rows, cols = np.nonzero(labels)
        values = labels[rows, cols].astype(np.int64)
        counts = np.bincount(values)
        self.ids: np.ndarray = np.nonzero(counts)[0].astype(np.int64)
        self.n = int(self.ids.size)
        rank = np.full(counts.size, -1, dtype=np.int64)
        rank[self.ids] = np.arange(self.n)
        self.rows, self.cols, self.rank = rows, cols, rank[values]
        self.index_image = np.full(labels.shape, -1, dtype=np.int32)
        self.index_image[rows, cols] = self.rank
        pixels = counts[self.ids]
        self.area: np.ndarray = pixels.astype(np.float64)
        self.start = np.concatenate([[0], np.cumsum(pixels)])

        self.y, self.x = self._mean(rows), self._mean(cols)
        dy, dx = rows - self.y[self.rank], cols - self.x[self.rank]
        # 1/12: the second moment of one pixel, so a one-pixel cell has a length.
        yy = self._mean(dy * dy) + 1 / 12
        xx = self._mean(dx * dx) + 1 / 12
        xy = self._mean(dx * dy)
        half, spread = (yy + xx) / 2, np.sqrt(((yy - xx) / 2) ** 2 + xy**2)
        self.length = 4 * np.sqrt(half + spread)
        self.width = 4 * np.sqrt(np.maximum(half - spread, 1e-6))
        self.angle = 0.5 * np.arctan2(2 * xy, xx - yy)

    def _mean(self, values: np.ndarray) -> np.ndarray:
        return np.bincount(self.rank, values, self.n) / self.area


class FrameLinks(NamedTuple):
    """The links of one frame pair, as ranks into the two frames' cells.

    One row per linked daughter, ordered by mother rank, then daughter rank: a mother
    with two rows divided. ``coverage`` is the percentage of each linked daughter that
    lies on her mother once the mother is moved by her step; ``steps`` is every mother's
    predicted ``(dy, dx)``.
    """

    mothers: np.ndarray
    daughters: np.ndarray
    coverage: np.ndarray
    steps: np.ndarray


def image_motion(previous: np.ndarray, current: np.ndarray) -> np.ndarray:
    """Dense motion between two prepared 8-bit images, as ``(2, H, W)``: dy, then dx.

    OpenCV's DIS optical flow, medium preset. Measured against the Farneback field of
    the `optical_flow` stage on the same frames, it is about four times faster and links
    fast cells better.

    Args:
        previous: The earlier frame, uint8.
        current: The later frame, uint8, of the same shape.
    """
    import cv2  # type: ignore[import-untyped]

    # Absent from the stubs, present in every OpenCV 4 and 5 build.
    preset = cv2.DISOPTICAL_FLOW_PRESET_MEDIUM
    solver = cv2.DISOpticalFlow_create(preset)  # ty: ignore[missing-attribute]
    flow = solver.calc(previous, current, None)  # ty: ignore[no-matching-overload]
    return np.stack([flow[..., 1], flow[..., 0]])


def cell_steps(cells: PackCells, motion: np.ndarray) -> np.ndarray:
    """The median motion ``(dy, dx)`` under every cell, to 1/64 px.

    Args:
        cells: The earlier frame's cells.
        motion: `image_motion`'s field, of the label image's shape.
    """
    steps = np.zeros((cells.n, 2))
    first = cells.start[:-1]
    size = cells.start[1:] - first
    pixel = cells.rows * cells.index_image.shape[1] + cells.cols
    # One integer sort per component: the cell's rank in the high bits, its motion in
    # the low ones, so each cell's values come out together and in order.
    offset, mask, key = 1 << 19, (1 << 20) - 1, cells.rank << 20
    for axis in (0, 1):
        whole = np.rint(motion[axis].ravel()[pixel] * _FLOW_STEPS_PER_PX)
        whole = np.clip(whole, -offset, offset - 1).astype(np.int64)
        ordered = np.sort(key + whole + offset) & mask
        middle = ordered[first + (size - 1) // 2] + ordered[first + size // 2]
        steps[:, axis] = (0.5 * middle - offset) / _FLOW_STEPS_PER_PX
    return steps


def _overlap_pixels(
    mothers: PackCells, daughters: PackCells, steps: np.ndarray
) -> np.ndarray:
    """Pixels every mother, moved by her whole-pixel step, shares with every daughter.

    Flat, one entry per pair: ``mother * daughters.n + daughter``, the key every pair is
    named by below.
    """
    whole = np.rint(steps).astype(np.int64)
    rows = mothers.rows + whole[mothers.rank, 0]
    cols = mothers.cols + whole[mothers.rank, 1]
    height, width = daughters.index_image.shape
    inside = (rows >= 0) & (rows < height) & (cols >= 0) & (cols < width)
    hit = daughters.index_image[rows[inside], cols[inside]]
    on_cell = hit >= 0
    return np.bincount(
        mothers.rank[inside][on_cell] * daughters.n + hit[on_cell],
        minlength=mothers.n * daughters.n,
    )


def _near_pairs(a: PackCells, b: PackCells, steps: np.ndarray) -> np.ndarray:
    """The pairs whose daughter lies about `_REACH_PX` or less from the predicted place.

    A hair over the reach, so the exact test in `_link_costs` decides the edge.
    """
    from scipy.spatial import KDTree

    places = np.stack([a.y + steps[:, 0], a.x + steps[:, 1]], axis=1)
    tree = KDTree(np.stack([b.y, b.x], axis=1))
    found = tree.query_ball_point(places, _REACH_PX + 1e-3)
    count = np.fromiter(map(len, found), np.int64, a.n)
    daughters = np.fromiter(chain.from_iterable(found), np.int64, int(count.sum()))
    return np.repeat(np.arange(a.n), count) * b.n + daughters


def _heavy(deviation: np.ndarray, weight: float) -> np.ndarray:
    """A cost that grows with the log of a large deviation, so one outlier cannot rule."""
    return weight * np.log1p(deviation * deviation)


def _overlap_cost(shared: np.ndarray, total: np.ndarray) -> np.ndarray:
    return -np.log(_OVERLAP_FLOOR + (1 - _OVERLAP_FLOOR) * shared / (total - shared))


def _link_costs(
    a: PackCells,
    b: PackCells,
    shared: np.ndarray,
    pairs: np.ndarray,
    steps: np.ndarray,
    spread: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """``(pair, cost)`` of the ``pairs`` that overlap or lie within reach."""
    i, j = np.divmod(pairs, b.n)
    gap = (b.y[j] - a.y[i] - steps[i, 0]) ** 2 + (b.x[j] - a.x[i] - steps[i, 1]) ** 2
    keep = (shared[pairs] > 0) | (gap < _REACH_PX**2)
    i, j, gap, pairs = i[keep], j[keep], gap[keep], pairs[keep]
    growth = np.log(b.area[j] / a.area[i]) - _LOG_GROWTH
    length = np.log(b.length[j] / a.length[i]) / _LOG_LENGTH_SPREAD
    turn = np.abs((b.angle[j] - a.angle[i] + np.pi / 2) % np.pi - np.pi / 2)
    # A round cell has no orientation to keep.
    elongation = np.clip(1 - a.width / a.length, 0, 1)[i]
    cost = (
        _heavy(growth / _LOG_AREA_SPREAD, _AREA_WEIGHT)
        + _heavy(length, _SHAPE_WEIGHT)
        + elongation * _heavy(np.degrees(turn) / _ANGLE_SPREAD_DEG, _SHAPE_WEIGHT)
        + _POSITION_WEIGHT * np.log1p(gap / spread[i] ** 2)
        + _overlap_cost(shared[pairs], a.area[i] + b.area[j])
    )
    return pairs, cost


#: The pairs of ``k`` things, for every number of daughters tried.
_PAIRS_OF = {k: np.triu_indices(k, 1) for k in range(2, _MAX_DAUGHTERS_TRIED + 1)}


def _daughter_pairs(
    b: PackCells, shared: np.ndarray, touching: np.ndarray
) -> np.ndarray:
    """Every two daughters lying on one mother's place, as one key each.

    The key is ``(mother * b.n + daughter) * b.n + daughter``; ``touching`` holds the
    pairs that overlap, ascending.
    """
    mother, daughter = np.divmod(touching, b.n)
    cover = shared[touching] / b.area[daughter]
    keep = cover >= _DAUGHTER_MIN_COVER
    mother, daughter, cover = mother[keep], daughter[keep], cover[keep]
    first = np.flatnonzero(np.diff(mother, prepend=-1))
    count = np.diff(first, append=mother.size)
    keys = [np.zeros(0, dtype=np.int64)]
    for k, (one, two) in _PAIRS_OF.items():
        start = first[count == k]
        found = daughter[start[:, None] + np.arange(k)]
        keys.append(
            (
                (mother[start][:, None] * b.n + found[:, one]) * b.n + found[:, two]
            ).ravel()
        )
    one, two = _PAIRS_OF[_MAX_DAUGHTERS_TRIED]
    many = count > _MAX_DAUGHTERS_TRIED
    for start, size in zip(first[many], count[many], strict=True):
        best = np.argsort(-cover[start : start + size], kind="stable")
        found = np.sort(daughter[start + best[:_MAX_DAUGHTERS_TRIED]])
        keys.append((mother[start] * b.n + found[one]) * b.n + found[two])
    return np.sort(np.concatenate(keys))


def _division_costs(
    a: PackCells,
    b: PackCells,
    shared: np.ndarray,
    triples: np.ndarray,
    steps: np.ndarray,
    spread: np.ndarray,
) -> np.ndarray:
    """The cost of each of `_daughter_pairs`' keys as one division."""
    mother_daughter, k = np.divmod(triples, b.n)
    m, j = np.divmod(mother_daughter, b.n)
    total = b.area[j] + b.area[k]
    gap_y = (b.area[j] * b.y[j] + b.area[k] * b.y[k]) / total - a.y[m] - steps[m, 0]
    gap_x = (b.area[j] * b.x[j] + b.area[k] * b.x[k]) / total - a.x[m] - steps[m, 1]
    growth = np.log(total / a.area[m]) - _LOG_GROWTH
    line = np.arctan2(b.y[k] - b.y[j], b.x[k] - b.x[j])
    share = np.minimum(b.area[j], b.area[k]) / total
    return (
        _DIVISION_COST
        + _heavy(growth / _DIVISION_LOG_AREA_SPREAD, _AREA_WEIGHT)
        + _heavy(np.hypot(gap_y, gap_x) / spread[m], _POSITION_WEIGHT)
        + _overlap_cost(
            shared[mother_daughter] + shared[m * b.n + k], a.area[m] + total
        )
        + _LINE_UP_WEIGHT * np.abs(np.sin(line - a.angle[m]))
        + np.where(share < _SMALL_DAUGHTER_SHARE, _SMALL_DAUGHTER_COST, 0.0)
    )


def _cheapest_set(
    n_mothers: int,
    n_daughters: int,
    links: np.ndarray,
    link_gain: np.ndarray,
    divisions: np.ndarray,
    division_gain: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Which links and divisions to take: each cell used once, the total cost least.

    Solved first without asking for whole numbers, which is far cheaper. An answer that
    is whole anyway is the optimum. Where it is not, only the cells connected to a
    fraction are solved again, with whole numbers asked for.
    """
    from scipy import sparse
    from scipy.sparse.csgraph import connected_components

    n_links, n_all = len(links), len(links) + len(divisions)
    if n_all == 0:
        return np.zeros(0, dtype=bool), np.zeros(0, dtype=bool)
    each = np.arange(n_links)
    column = np.concatenate(
        [each, each, np.repeat(np.arange(len(divisions)) + n_links, 3)]
    )
    row = np.concatenate(
        [
            links[:, 0],
            n_mothers + links[:, 1],
            (divisions + np.array([0, n_mothers, n_mothers])).ravel(),
        ]
    )
    n_cells = n_mothers + n_daughters
    ones = np.ones(column.size)
    used = sparse.csr_array((ones, (row, column)), shape=(n_cells, n_all))
    gain = np.concatenate([link_gain, division_gain])
    share = _solve(gain, used, whole=False)
    taken = share > 0.5
    split = (share > _WHOLE) & (share < 1 - _WHOLE)
    if split.any():
        graph = sparse.coo_array(
            (ones, (row, n_cells + column)), shape=(n_cells + n_all, n_cells + n_all)
        )
        group = connected_components(graph, directed=False)[1]
        again = np.isin(group[n_cells:], group[n_cells:][split])
        rows = np.unique(row[again[column]])
        taken[again] = _solve(gain[again], used[rows][:, again], whole=True) > 0.5
    return taken[:n_links], taken[n_links:]


#: A share this near 0 or 1 is whole.
_WHOLE = 1e-7


def _solve(gain: np.ndarray, used: Any, *, whole: bool) -> np.ndarray:
    """The cheapest shares in 0..1 that use no cell more than once."""
    from scipy.optimize import Bounds, LinearConstraint, milp

    # The solver's presolve stays on for both steps. Off in the relaxed step it saved
    # about 3 ms a frame pair and took the same set wherever the costs differed, but
    # between two sets of exactly equal cost it took the other one in 29 of 2,000
    # planted problems: the links would no longer be the same.
    solved = milp(
        gain,
        constraints=LinearConstraint(used, -np.inf, 1),
        bounds=Bounds(0, 1),
        integrality=np.full(gain.size, int(whole)),
    )
    if solved.x is None:
        raise RuntimeError(f"PackTrack: no assignment found ({solved.message})")
    return solved.x


def link_frame_pair(
    mothers: PackCells, daughters: PackCells, motion: np.ndarray
) -> FrameLinks:
    """Link one frame's cells to the next frame's, divisions included.

    Args:
        mothers: The earlier frame's cells.
        daughters: The later frame's cells.
        motion: `image_motion` between the two frames, of the label images' shape.

    Raises:
        ValueError: the two label images or the motion field differ in shape.
        RuntimeError: the assignment has no solution (a solver failure, not a frame
            without links).
    """
    shape = mothers.index_image.shape
    if daughters.index_image.shape != shape or motion.shape != (2, *shape):
        raise ValueError(
            f"PackTrack: masks {shape} and {daughters.index_image.shape}, motion "
            f"{motion.shape}: all must cover one crop"
        )
    steps = cell_steps(mothers, motion)
    none = np.zeros(0, dtype=np.int64)
    if not (mothers.n and daughters.n):
        return FrameLinks(none, none, np.zeros(0), steps)

    spread = _POSITION_SPREAD_PX + _POSITION_SPREAD_PER_STEP * np.hypot(*steps.T)
    one_link = _END_COST + _START_COST  # what a link saves: an end and a start
    shared = _overlap_pixels(mothers, daughters, steps)
    touching = np.flatnonzero(shared)
    near = np.union1d(touching, _near_pairs(mothers, daughters, steps))
    pairs, cost = _link_costs(mothers, daughters, shared, near, steps, spread)
    keep = cost < one_link
    links = np.stack(np.divmod(pairs[keep], daughters.n), axis=1)
    link_gain = cost[keep] - one_link
    twos = _daughter_pairs(daughters, shared, touching)
    cost = _division_costs(mothers, daughters, shared, twos, steps, spread)
    keep = cost < one_link + _START_COST
    mother_first, second = np.divmod(twos[keep], daughters.n)
    divisions = np.stack([*np.divmod(mother_first, daughters.n), second], axis=1)
    take_link, take_division = _cheapest_set(
        mothers.n,
        daughters.n,
        links,
        link_gain,
        divisions,
        cost[keep] - one_link - _START_COST,
    )
    chosen: Sequence[Any] = (
        links[take_link],
        divisions[take_division][:, [0, 1]],
        divisions[take_division][:, [0, 2]],
    )
    taken = np.concatenate(chosen).astype(np.int64)
    taken = taken[np.lexsort((taken[:, 1], taken[:, 0]))]
    on_moved = shared[taken[:, 0] * daughters.n + taken[:, 1]]
    coverage = 100.0 * on_moved / daughters.area[taken[:, 1]]
    return FrameLinks(taken[:, 0], taken[:, 1], coverage, steps)
