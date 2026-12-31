"""Perimeter and solidity of every cell of a label image, whole image at once.

The same numbers as scikit-image's ``regionprops``, to the last bit, about ten times
faster: it measures one cell at a time. `CellShapeEqualsRegionpropsTests` holds the two
together.
"""

from __future__ import annotations

import numpy as np

__all__ = ["perimeter_and_solidity"]

#: What a border pixel adds to the perimeter, by its neighbourhood code: 1, plus 2 for
#: each border pixel beside it, plus 10 for each at a corner. scikit-image's
#: 4-neighbourhood estimator (Benkrid and Crookes 2000).
_PERIMETER_WEIGHTS = np.zeros(50)
_PERIMETER_WEIGHTS[[5, 7, 15, 17, 25, 27]] = 1
_PERIMETER_WEIGHTS[[21, 33]] = np.sqrt(2)
_PERIMETER_WEIGHTS[[13, 23]] = (1 + np.sqrt(2)) / 2
_NEIGHBOURS = (
    *(((dy, dx), 2) for dy, dx in ((0, 1), (2, 1), (1, 0), (1, 2))),
    *(((dy, dx), 10) for dy, dx in ((0, 0), (0, 2), (2, 0), (2, 2))),
)
#: The midpoints of a pixel's four sides, (x, y), in half pixels from its centre: the
#: corners scikit-image draws the hull through.
_SIDES = np.array([[0, -1], [0, 1], [-1, 0], [1, 0]], dtype=np.int32)


def perimeter_and_solidity(
    labels: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """``(label, perimeter, solidity)`` of every cell, by ascending label.

    Args:
        labels: A 2-D label image, 0 on the background.
    """
    rows, cols = np.nonzero(labels)
    ids, rank, area = np.unique(
        labels[rows, cols], return_inverse=True, return_counts=True
    )
    if not ids.size:
        return ids, np.zeros(0), np.zeros(0)
    return (
        ids,
        _perimeters(labels, rows, cols, rank, ids.size),
        area.astype(np.float64) / _hull_pixels(rows, cols, rank, ids.size),
    )


def _perimeters(
    labels: np.ndarray, rows: np.ndarray, cols: np.ndarray, rank: np.ndarray, n: int
) -> np.ndarray:
    height, width = labels.shape
    padded = np.pad(labels, 1)
    same = [
        padded[dy : dy + height, dx : dx + width] == labels
        for (dy, dx), weight in _NEIGHBOURS
        if weight == 2
    ]
    border = np.pad(
        np.where(np.all(same, axis=0), 0, labels), 1
    )  # a pixel is border when a side neighbour is another cell or none
    own = labels[rows, cols]
    on_border = border[rows + 1, cols + 1] > 0
    rows, cols, own, rank = (v[on_border] for v in (rows, cols, own, rank))
    code = np.ones(rows.size, dtype=np.int64)
    for (dy, dx), weight in _NEIGHBOURS:
        code += weight * (border[rows + dy, cols + dx] == own)
    size = _PERIMETER_WEIGHTS.size
    counts = np.bincount(rank * size + code, minlength=n * size).reshape(n, size)
    # Cell by cell: a matrix product may add the terms in another order.
    return np.array([_PERIMETER_WEIGHTS @ row for row in counts])


def _hull_pixels(
    rows: np.ndarray, cols: np.ndarray, rank: np.ndarray, n: int
) -> np.ndarray:
    """How many pixels each cell's convex hull holds, edges included.

    In whole half-pixels throughout, so no rounding decides a pixel on the edge.
    """
    import cv2  # type: ignore[import-untyped]

    height = int(rows.max()) + 1
    # `rows` and `cols` come in reading order, so a stable sort by cell keeps, for each
    # row of a cell, its first and last pixel at the two ends.
    line = rank.astype(np.int64) * height + rows
    order = np.argsort(line, kind="stable")
    line, cols = line[order], cols[order]
    first = np.flatnonzero(np.diff(line, prepend=-1))
    last = np.append(first[1:], line.size) - 1
    cell, row = np.divmod(line[first], height)
    ends = np.stack([cols[first], cols[last]], axis=1)
    centres = np.stack([2 * ends, np.repeat(2 * row[:, None], 2, axis=1)], axis=2)
    points = (centres[:, :, None, :] + _SIDES).reshape(first.size, 8, 2)
    points = points.astype(np.int32)
    starts = np.flatnonzero(np.diff(cell, prepend=-1))
    hulls = [
        cv2.convexHull(part.reshape(-1, 1, 2))[:, 0, :]
        for part in np.split(points, starts[1:])
    ]
    count = np.array([len(hull) for hull in hulls])
    corner = np.concatenate(hulls).astype(np.int64)
    owner = np.repeat(np.arange(n), count)
    begin = np.cumsum(count) - count
    following = np.arange(corner.shape[0]) + 1
    following[begin + count - 1] = begin

    # Every hull edge at every pixel row it crosses, as a fraction of whole numbers.
    x0, y0 = corner.T
    x1, y1 = corner[following].T
    down = y0 > y1
    x0, x1 = np.where(down, x1, x0), np.where(down, x0, x1)
    y0, y1 = np.minimum(y0, y1), np.maximum(y0, y1)
    top = y0 + (y0 & 1)
    crossed = np.where((y1 > y0) & (top <= y1), (y1 - top) // 2 + 1, 0)
    edge = np.repeat(np.arange(corner.shape[0]), crossed)
    nth = np.arange(edge.size) - np.repeat(np.cumsum(crossed) - crossed, crossed)
    y = top[edge] + 2 * nth
    over = x0[edge] * (y1[edge] - y) + x1[edge] * (y - y0[edge])
    under = 2 * (y1[edge] - y0[edge])
    # A corner on a pixel row counts too: it ends a level edge.
    level = (corner[:, 1] & 1) == 0
    at = np.concatenate(
        [owner[edge] * height + y // 2, owner[level] * height + corner[level, 1] // 2]
    )
    left = np.concatenate([-(-over // under), -(-corner[level, 0] // 2)])
    right = np.concatenate([over // under, corner[level, 0] // 2])
    lowest = np.full(n * height, np.iinfo(np.int64).max)
    highest = np.full(n * height, np.iinfo(np.int64).min)
    np.minimum.at(lowest, at, left)
    np.maximum.at(highest, at, right)
    held = np.flatnonzero(highest >= lowest)
    return np.bincount(held // height, highest[held] - lowest[held] + 1, minlength=n)
