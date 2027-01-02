"""Partner and own-channel density around a cell: the one implementation.

Every proximity number is the share of a disk of radius R, centred on a cell, that a
mask covers: the partner channel's (``partner``), or the cell's own channel without the
cell itself (``own``). The definition:

* **Centre**: the table's ``x``/``y``, rounded with ``np.rint``
  (:func:`centroid_pixels`).
* **Denominator**: the disk's pixels inside the frame and the chamber, never πR². Pixels
  past a measured wall are left out (`back_wall.chamber_window`).
* **Own density leaves the cell out**, by label. The own mask must therefore be a label
  image whose ids the caller passes: ``tracking_strack.h5``'s ``labels`` carry
  ``track_output_strack.csv``'s ``trackID``. A table from after the jump gate passes
  ``label_stack_ids``.

:class:`DiskSampler` gives exact integer counts, and :func:`density_fractions` divides
them.

``DENSITY_DEFINITION`` names this definition. Anything that stores a density records it,
so a change here makes every stored value out of date.
"""

# The label-id check above was on 20250612 Pos02.
from __future__ import annotations

import importlib
import logging
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

# The distance token names both the proximity columns and the interface scopes,
# so it lives with the scope layout and is re-exported here.
from friendchip.io.scopes import distance_token as distance_token

#: Bump when any rule above changes; resume records fingerprint it.
DENSITY_DEFINITION = "rint-centroid/in-frame-disk/own-excludes-focal-label/v1"


def distance_radius_px(radius_um: float, pixel_size_um: float) -> float:
    """A µm distance as the pixel radius the disk is drawn at (6 d.p., unrounded).

    Args:
        radius_um: The distance in µm.
        pixel_size_um: The image's pixel size in µm/px; ``<= 0`` raises
            ``ValueError``.
    """
    if pixel_size_um <= 0:
        raise ValueError(f"pixel size must be positive, got {pixel_size_um!r}")
    return round(float(radius_um) / float(pixel_size_um), 6)


def centroid_pixels(x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """``(ys, xs)`` as int64 pixel indices — the one rounding rule (``np.rint``).

    Args:
        x: Centroid column coordinates in pixels (array-like).
        y: Centroid row coordinates in pixels (array-like, same length as ``x``).
    """
    xs = np.rint(np.asarray(x, dtype=np.float64)).astype(np.int64)
    ys = np.rint(np.asarray(y, dtype=np.float64)).astype(np.int64)
    return ys, xs


#: The rule a lineage row is left out of every analysis by: its
#: rounded centroid (`centroid_pixels`) lies past a measured wall, outside the
#: pixels `chamber_bounds` keeps. The density disks clip to the same pixels.
OUTSIDE_CHAMBER_RULE = "rint-centroid-outside-chamber-window/v1"


def chamber_bounds(
    window: Sequence[int], shape: tuple[int, int]
) -> tuple[int, int, int, int]:
    """The chamber's pixels in a frame, ``(row0, row1, col0, col1)`` half-open.

    The ONE reading of a chamber window: the density disks clip to it and
    `outside_chamber` judges a centroid by it.

    Args:
        window: Pixels past the chamber's walls, ``(top, bottom, left, right)``
            (`back_wall.chamber_window`); all 0 is the whole frame.
        shape: The frame's ``(height, width)`` in pixels.
    """
    height, width = int(shape[0]), int(shape[1])
    top, bottom, left, right = (max(0, int(v)) for v in window)
    return (top, max(top, height - bottom), left, max(left, width - right))


def outside_chamber(
    x: np.ndarray, y: np.ndarray, bounds: tuple[int, int, int, int]
) -> np.ndarray:
    """Whether each centroid lies outside the chamber (`OUTSIDE_CHAMBER_RULE`).

    A crop drawn with a margin past a wall holds background there, and what
    segmentation finds in it (wall texture, debris) is no cell of the chamber.
    A cell straddling the wall line keeps its row while its centre is inside.

    Args:
        x: Centroid columns in pixels.
        y: Centroid rows in pixels, same length as ``x``.
        bounds: The chamber's pixels (`chamber_bounds`).
    """
    ys, xs = centroid_pixels(x, y)
    row0, row1, col0, col1 = bounds
    return (ys < row0) | (ys >= row1) | (xs < col0) | (xs >= col1)


#: ``(chamber bounds, frame shape)``: what `chamber_frames` gives a position.
ChamberFrame = tuple[tuple[int, int, int, int], tuple[int, int]]


def rows_outside_chamber(
    table: Any, chamber_frame: ChamberFrame | None
) -> tuple[np.ndarray, str | None]:
    """``(left out, reason not applied)``: which rows of a lineage table lie past a
    measured wall (`outside_chamber`), the one row rule every reader shares.

    No row is left out with no ``chamber_frame`` or no ``x``/``y`` columns. With a
    centroid outside the frame itself none is either, and the reason says why:
    the crop changed since the cells were measured.

    Args:
        table: A lineage per-cell table (a pandas DataFrame).
        chamber_frame: The position's `chamber_frames` entry, or None.
    """
    import pandas as pd

    none = np.zeros(len(table), dtype=bool)
    if chamber_frame is None or not {"x", "y"} <= set(table.columns):
        return none, None
    bounds, shape = chamber_frame
    x = pd.to_numeric(table["x"], errors="coerce").to_numpy(dtype=np.float64)
    y = pd.to_numeric(table["y"], errors="coerce").to_numpy(dtype=np.float64)
    off_frame = outside_chamber(x, y, (0, int(shape[0]), 0, int(shape[1])))
    if off_frame.any():
        return none, (
            f"{int(off_frame.sum())} centroids lie outside the {shape[0]}x{shape[1]} "
            "crop: the crop changed since the cells were measured"
        )
    return outside_chamber(x, y, bounds), None


def disk_row_spans(radius: float) -> tuple[np.ndarray, np.ndarray]:
    """The disk ``x² + y² <= radius²`` on a ``(2r+1)²`` grid, ``r = round(radius)``,
    as per-row half-widths ``(dys, half_widths)``.

    Row ``dy`` of that kernel is the contiguous run ``[-hw, hw]`` (the disk is
    convex and symmetric), so a disk count is a sum of row-segment sums. Rows
    the kernel leaves empty are dropped. The kernel never truncates the disk
    (``round(radius) >= floor(radius)``), so this is the whole disk; the tests pin
    it against a brute-force walk over every pixel of the frame.

    Args:
        radius: The disk radius in pixels (not rounded for the membership test,
            only for the grid size).
    """
    r = int(round(radius))
    y, x = np.ogrid[-r : r + 1, -r : r + 1]
    kernel = (x * x + y * y) <= radius * radius
    dys = np.arange(-r, r + 1)
    keep = kernel.any(axis=1)
    return dys[keep], (kernel.sum(axis=1)[keep] // 2).astype(np.int64)


def _disc_count_rows(
    rowcum: np.ndarray,
    dys: np.ndarray,
    hws: np.ndarray,
    ys: np.ndarray,
    xs: np.ndarray,
    row0: int,
    row1: int,
    col0: int,
    col1: int,
) -> np.ndarray:
    """`FrameDiskSampler.counts_at` as a loop over cells and disk rows.

    The same clipping, in the same order, as `FrameDiskSampler._segments`; compiled
    by `_compiled_kernels` when numba is installed. Every argument is int64, and the
    bounds lie inside ``rowcum``'s frame (the caller checks: no index is checked here).
    """
    out = np.zeros(ys.size, dtype=np.int64)
    for i in range(ys.size):
        total = 0
        for k in range(dys.size):
            row = ys[i] + dys[k]
            if row < row0 or row >= row1:
                continue
            hi = min(max(xs[i] + hws[k], col0 - 1), col1 - 1)
            lo = min(max(xs[i] - hws[k], col0), col1)
            if hi >= lo:
                total += rowcum[row, hi + 1] - rowcum[row, lo]
        out[i] = total
    return out


def _disc_area_rows(
    dys: np.ndarray,
    hws: np.ndarray,
    ys: np.ndarray,
    xs: np.ndarray,
    row0: int,
    row1: int,
    col0: int,
    col1: int,
) -> np.ndarray:
    """`FrameDiskSampler.area_at` as a loop over cells and disk rows (see
    `_disc_count_rows`)."""
    out = np.zeros(ys.size, dtype=np.int64)
    for i in range(ys.size):
        total = 0
        for k in range(dys.size):
            row = ys[i] + dys[k]
            if row < row0 or row >= row1:
                continue
            hi = min(max(xs[i] + hws[k], col0 - 1), col1 - 1)
            lo = min(max(xs[i] - hws[k], col0), col1)
            if hi >= lo:
                total += hi - lo + 1
        out[i] = total
    return out


#: ``(counts, area)`` once resolved; ``None`` = the numpy gather serves every call.
_KERNELS: tuple[Callable[..., np.ndarray], Callable[..., np.ndarray]] | None = None
_KERNELS_RESOLVED = False


def _compile_loops(
    what: str, loops: Sequence[tuple[str, Callable[..., Any]]]
) -> tuple[Callable[..., Any], ...] | None:
    """*loops* (``(signature, function)`` pairs) compiled by numba, or None.

    None without numba, with its JIT switched off, or when a compile fails: the
    caller's numpy path then serves. Eager, one thread (no ``parallel``), cached on
    disk first and uncached where numba finds no writable place.
    """
    try:
        numba = importlib.import_module("numba")
    except ImportError:
        return None
    # A directory that merely shares the name imports as an empty package: no
    # ``config`` there reads as the JIT being off.
    if getattr(getattr(numba, "config", None), "DISABLE_JIT", True):
        return None
    for cache in (True, False):
        try:
            return tuple(
                numba.njit(signature, nogil=True, cache=cache)(function)
                for signature, function in loops
            )
        except Exception as exc:  # noqa: BLE001 - besteffort
            # No writable cache place, or a compile numba cannot do here:
            # try without the cache, then leave the numpy path in charge.
            logging.getLogger(__name__).debug(
                "%s: numba compile (cache=%s) failed: %s", what, cache, exc
            )
    return None


def _compiled_kernels() -> (
    tuple[Callable[..., np.ndarray], Callable[..., np.ndarray]] | None
):
    """The two disc loops compiled by numba, or None where they cannot be.

    numba is optional: without it, with its JIT switched off, or when the compile
    fails, the numpy gather runs and gives the same integers. The loops are compiled
    once per process, eagerly, on one thread (no ``parallel``), so a worker's thread
    cap needs nothing from here. The machine code is cached on disk where numba finds
    a writable place (``NUMBA_CACHE_DIR``, else ``__pycache__`` beside this file, else
    the account's own cache directory, so a read-only shared install still caches per
    account); with none, it is compiled again in each process.
    """
    global _KERNELS, _KERNELS_RESOLVED
    if _KERNELS_RESOLVED:
        return _KERNELS
    i8 = "int64[::1]"
    cells = f"{i8}, {i8}, {i8}, {i8}, int64, int64, int64, int64"
    compiled = _compile_loops(
        "disc counts",
        (
            (f"int64[::1](int64[:, ::1], {cells})", _disc_count_rows),
            (f"int64[::1]({cells})", _disc_area_rows),
        ),
    )
    kernels = (compiled[0], compiled[1]) if compiled is not None else None
    _KERNELS, _KERNELS_RESOLVED = kernels, True
    return kernels


# The field-vs-sample ratio below was measured on 20260820.
class DiskSampler:
    """Disk-occupancy counts at CELL CENTROIDS from row prefix sums — no field.

    The proximity measurements (`neighbourhood_counts` below, for every stage)
    used to convolve a dense H×W occupancy map per (frame, radius, channel) by
    FFT and read it at the cells — ~1800× more field than sample on one experiment,
    and 31 % of the radius stage after its FFT hoist. Here
    each frame pays one ``np.cumsum`` per row, and each radius is one
    ``(n_cells, rows)`` gather of segment sums. Exact int64 integers, where the
    FFT path was ``np.rint`` of a float that matched them in every tested case;
    the caller casts to the dtype its downstream arithmetic always used.

    With numba installed the gather is a compiled loop over cells and disk rows on
    the same prefix sums (`_compiled_kernels`), about ten times faster and the same
    integers.
    """

    def __init__(self, radii: Sequence[float]) -> None:
        self._spans = {float(r): disk_row_spans(float(r)) for r in radii}

    def frame(
        self, mask: np.ndarray, *, window: tuple[int, int, int, int]
    ) -> FrameDiskSampler:
        """A handle that prefix-sums *mask* once and serves every radius from it.

        Args:
            mask: The frame's mask or label image (non-zero = occupied).
            window: Pixels past the chamber's walls to leave out, ``(top, bottom, left,
                right)`` (`back_wall.chamber_window`). All 0 is the whole frame.
                Required.
        """
        binary = mask > 0
        height, width = int(binary.shape[0]), int(binary.shape[1])
        rowcum = np.zeros((height, width + 1), dtype=np.int64)
        np.cumsum(binary, axis=1, out=rowcum[:, 1:])
        bounds = chamber_bounds(window, (height, width))
        return FrameDiskSampler(rowcum, (height, width), self._spans, bounds)


class FrameDiskSampler:
    """One frame's row prefix sums, sampled per radius at cell coordinates."""

    def __init__(
        self,
        rowcum: np.ndarray,
        shape: tuple[int, int],
        spans: dict[float, tuple[np.ndarray, np.ndarray]],
        bounds: tuple[int, int, int, int] | None = None,
    ) -> None:
        self._rowcum = rowcum
        self.shape = shape
        self._spans = spans
        #: The chamber's pixels, ``(row0, row1, col0, col1)`` half-open.
        self.bounds = bounds if bounds is not None else (0, shape[0], 0, shape[1])

    def _segments(
        self, radius: float, ys: np.ndarray, xs: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        dys, hws = self._spans[float(radius)]
        row0, row1, col0, col1 = self.bounds
        rows = ys[:, None] + dys[None, :]
        in_rows = (rows >= row0) & (rows < row1)
        # Clip the segment to the chamber inside the frame: the FFT's zero padding
        # contributed nothing outside the frame, and the effective area counted
        # only in-frame pixels; past a measured wall is background.
        hi = np.clip(xs[:, None] + hws[None, :], col0 - 1, col1 - 1)
        lo = np.clip(xs[:, None] - hws[None, :], col0, col1)
        return rows, in_rows, lo, hi

    def _compiled_args(
        self, radius: float, ys: np.ndarray, xs: np.ndarray
    ) -> tuple[Any, ...] | None:
        """The compiled loops' shared arguments, or None where the numpy gather must
        serve: no compiled loop, or an input the loop does not index safely."""
        dys, hws = self._spans[float(radius)]
        if _compiled_kernels() is None:
            return None
        ys, xs = np.asarray(ys), np.asarray(xs)
        row0, row1, col0, col1 = self.bounds
        rowcum = self._rowcum
        if not (
            ys.ndim == 1
            and xs.shape == ys.shape
            and ys.dtype.kind in "iu"
            and xs.dtype.kind in "iu"
            and rowcum.ndim == 2
            and rowcum.dtype == np.int64
            and rowcum.flags.c_contiguous
            and 0 <= row0 <= row1 <= rowcum.shape[0]
            and 0 <= col0 <= col1 < rowcum.shape[1]
        ):
            return None
        return (
            np.ascontiguousarray(dys, dtype=np.int64),
            np.ascontiguousarray(hws, dtype=np.int64),
            np.ascontiguousarray(ys, dtype=np.int64),
            np.ascontiguousarray(xs, dtype=np.int64),
            int(row0),
            int(row1),
            int(col0),
            int(col1),
        )

    def counts_at(self, radius: float, ys: np.ndarray, xs: np.ndarray) -> np.ndarray:
        """Occupied pixels within *radius* of each ``(ys, xs)``, int64."""
        args = self._compiled_args(radius, ys, xs)
        kernels = _compiled_kernels()
        if args is not None and kernels is not None:
            return kernels[0](self._rowcum, *args)
        rows, in_rows, lo, hi = self._segments(radius, ys, xs)
        rows_c = np.clip(rows, 0, self.shape[0] - 1)
        seg = self._rowcum[rows_c, hi + 1] - self._rowcum[rows_c, lo]
        seg = np.where(in_rows & (hi >= lo), seg, 0)
        return seg.sum(axis=1)

    def area_at(self, radius: float, ys: np.ndarray, xs: np.ndarray) -> np.ndarray:
        """In-frame pixels of the disk at each ``(ys, xs)`` (the border-clipped
        divisor a dense convolution of a ones-frame gave), int64."""
        args = self._compiled_args(radius, ys, xs)
        kernels = _compiled_kernels()
        if args is not None and kernels is not None:
            return kernels[1](*args)
        _rows, in_rows, lo, hi = self._segments(radius, ys, xs)
        width = np.clip(hi - lo + 1, 0, None)
        return np.where(in_rows, width, 0).sum(axis=1)


#: How `perimeter_profile` measures a neighbourhood, for a record that stores one.
PERIMETER_DEFINITION = "perimeter-edt/within-a-distance/both-strain-denominator/v1"


#: The longest reach (pixels) the compiled ring loop serves: its step table holds
#: one entry per squared distance, ``(reach + 2)²`` of them. Past it, the transform.
_PERIMETER_LOOP_MAX_REACH = 1024


def _perimeter_ring_counts(
    partner: np.ndarray,
    both: np.ndarray,
    ys: np.ndarray,
    xs: np.ndarray,
    lo: np.ndarray,
    hi: np.ndarray,
    step_lut: np.ndarray,
    reach: int,
    n_steps: int,
    row0: int,
    row1: int,
    col0: int,
    col1: int,
    out_p: np.ndarray,
    out_b: np.ndarray,
) -> None:
    """`perimeter_profile`'s loop over cells with an exact integer distance transform.

    Cell ``i`` owns the pixels ``ys[lo[i]:hi[i]], xs[lo[i]:hi[i]]``. For each pixel of
    its window the SQUARED distance to the cell's nearest pixel is found as an integer
    (a column pass, then the lower envelope of parabolas along each row), and
    ``step_lut[d²]`` is the step the float expression gives that distance, so the
    counts are the transform's. Compiled by `_compiled_perimeter_kernel` when numba is
    installed. ``partner`` and ``both`` are uint8 frames of one shape, everything else
    int64, and the bounds lie inside the frame (the caller checks: no index is
    checked here). Fills ``out_p`` and ``out_b``, cumulative along the steps.
    """
    far = 1 << 28
    n_lut = step_lut.size
    height, width = partner.shape
    g = np.empty((height, width), np.int64)
    s = np.empty(width, np.int64)
    t = np.empty(width, np.int64)
    hp = np.empty(n_steps, np.int64)
    hb = np.empty(n_steps, np.int64)
    colhas = np.empty(width, np.uint8)
    for i in range(lo.size):
        a, b = lo[i], hi[i]
        if b <= a:
            continue
        ymin, ymax, xmin, xmax = height, -1, width, -1
        for k in range(a, b):
            y, x = ys[k], xs[k]
            if y < ymin:
                ymin = y
            if y > ymax:
                ymax = y
            if x < xmin:
                xmin = x
            if x > xmax:
                xmax = x
        # The transform's window: `reach` around the cell's box, clipped to the
        # chamber but always holding the whole cell.
        wy0 = min(max(ymin - reach, row0), ymin)
        wy1 = max(min(ymax + reach + 1, row1), ymax + 1)
        wx0 = min(max(xmin - reach, col0), xmin)
        wx1 = max(min(xmax + reach + 1, col1), xmax + 1)
        # g[y, x]: rows from (y, x) to the cell's nearest pixel in column x.
        for x in range(xmin, xmax + 1):
            colhas[x] = 0
            for y in range(wy0, wy1):
                g[y, x] = far
        for k in range(a, b):
            g[ys[k], xs[k]] = 0
            colhas[xs[k]] = 1
        for x in range(xmin, xmax + 1):
            if colhas[x] == 0:
                continue
            for y in range(wy0 + 1, wy1):
                v = g[y - 1, x] + 1
                if v < g[y, x]:
                    g[y, x] = v
            for y in range(wy1 - 2, wy0 - 1, -1):
                v = g[y + 1, x] + 1
                if v < g[y, x]:
                    g[y, x] = v
        for k in range(n_steps):
            hp[k] = 0
            hb[k] = 0
        # What is counted: the window's pixels inside the chamber.
        ey0, ey1 = max(wy0, row0), min(wy1, row1)
        ex0, ex1 = max(wx0, col0), min(wx1, col1)
        for y in range(ey0, ey1):
            # The lower envelope over the cell's columns: s[j] is the column whose
            # parabola is lowest from t[j] on.
            q = -1
            for u in range(xmin, xmax + 1):
                if colhas[u] == 0:
                    continue
                gu2 = g[y, u] * g[y, u]
                while q >= 0:
                    sq, tq = s[q], t[q]
                    gs = g[y, sq]
                    if (tq - sq) * (tq - sq) + gs * gs > (tq - u) * (tq - u) + gu2:
                        q -= 1
                    else:
                        break
                if q < 0:
                    q = 0
                    s[0] = u
                    t[0] = ex0
                else:
                    sq = s[q]
                    gs = g[y, sq]
                    w = 1 + (u * u - sq * sq + gu2 - gs * gs) // (2 * (u - sq))
                    if w < ex1:
                        q += 1
                        s[q] = u
                        t[q] = w
            for x in range(ex1 - 1, ex0 - 1, -1):
                while q > 0 and x < t[q]:
                    q -= 1
                if both[y, x] != 0:
                    sq = s[q]
                    gs = g[y, sq]
                    d2 = (x - sq) * (x - sq) + gs * gs
                    # Step k holds (k·step, (k+1)·step]; the cell itself is out.
                    if d2 > 0 and d2 < n_lut:
                        step = step_lut[d2]
                        if step < n_steps:
                            hb[step] += 1
                            if partner[y, x] != 0:
                                hp[step] += 1
        total_p = 0
        total_b = 0
        for k in range(n_steps):
            total_p += hp[k]
            total_b += hb[k]
            out_p[i, k] = total_p
            out_b[i, k] = total_b


#: The ring loop once resolved; ``None`` = the distance transform serves every call.
_PERIMETER_KERNEL: Callable[..., None] | None = None
_PERIMETER_KERNEL_RESOLVED = False


def _compiled_perimeter_kernel() -> Callable[..., None] | None:
    """`_perimeter_ring_counts` compiled by numba, or None where it cannot be.

    As `_compiled_kernels`: numba is optional, and without it (the tracking
    environment has none), with its JIT off or after a failed compile, the distance
    transform runs and gives the same integers. Resolved once per process, apart
    from the disc loops, so neither compile can switch the other off.
    """
    global _PERIMETER_KERNEL, _PERIMETER_KERNEL_RESOLVED
    if _PERIMETER_KERNEL_RESOLVED:
        return _PERIMETER_KERNEL
    u8, i8, out = "uint8[:, ::1]", "int64[::1]", "int64[:, ::1]"
    signature = (
        f"void({u8}, {u8}, {i8}, {i8}, {i8}, {i8}, {i8}, "
        f"int64, int64, int64, int64, int64, int64, {out}, {out})"
    )
    compiled = _compile_loops("perimeter rings", ((signature, _perimeter_ring_counts),))
    kernel = compiled[0] if compiled is not None else None
    _PERIMETER_KERNEL, _PERIMETER_KERNEL_RESOLVED = kernel, True
    return kernel


def _perimeter_loop_args(
    partner: np.ndarray,
    both: np.ndarray,
    bounds: tuple[int, int, int, int],
    step_px: float,
    reach: int,
    n_steps: int,
) -> tuple[Any, ...] | None:
    """The compiled ring loop's frame arguments, or None where the transform must
    serve: no compiled loop, or an input the loop does not index safely."""
    if _compiled_perimeter_kernel() is None:
        return None
    height, width = both.shape
    if not (
        partner.shape == both.shape
        and all(isinstance(b, (int, np.integer)) for b in bounds)
        and 0 <= bounds[0] <= bounds[1] <= height
        and 0 <= bounds[2] <= bounds[3] <= width
        and 0 < reach <= _PERIMETER_LOOP_MAX_REACH
    ):
        return None
    # The transform's own float expression, once per squared distance that can
    # count: a pixel further than the reach falls in no step.
    d2 = np.arange((reach + 2) ** 2 + 1, dtype=np.int64)
    dist = np.sqrt(d2.astype(np.float64))
    steps = np.ceil(dist / step_px - 1e-9)
    if not (np.abs(steps) < 2.0**62).all() or steps[1:].min() < 1:
        return (
            None  # a step that is no whole number in range: the transform's to answer
        )
    step_lut = steps.astype(np.int64) - 1
    return (
        np.ascontiguousarray(partner, dtype=np.uint8),
        np.ascontiguousarray(both, dtype=np.uint8),
        step_lut,
        int(reach),
        int(n_steps),
        *(int(b) for b in bounds),
    )


def perimeter_profile(
    own_labels: np.ndarray,
    partner_labels: np.ndarray,
    cell_labels: np.ndarray,
    *,
    step_px: float,
    n_steps: int,
    bounds: tuple[int, int, int, int] | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """``(partner, both)`` pixels WITHIN each distance of each cell's own outline.

    Dal Co et al. (2020) measure a neighbourhood from the cell's perimeter, so this
    counts outward from the cell's own pixels rather than from its centroid
    (`neighbourhood_counts`). Both arrays are cumulative and aligned with
    ``cell_labels``: step ``k`` holds every pixel whose distance to the nearest pixel of
    the cell is in ``(0, (k + 1) · step_px]``. The cell's own pixels sit at distance 0
    and are never counted, as in the authors' deposited data. Distances are exact
    pixel-centre ones, so a pixel touching the cell lies at 1. Pixels past ``bounds``
    are left out, and a label absent from the frame gets zeros.

    Args:
        own_labels: The focal cells' channel label image for this frame (2-D ints).
        partner_labels: The other channel's label (or mask) image for this frame.
        cell_labels: The focal cells' label ids in ``own_labels``.
        step_px: The width of one distance step, in pixels (> 0).
        n_steps: How many steps to measure; the reach is ``step_px · n_steps``.
        bounds: The chamber's pixels (`chamber_bounds`); ``None`` is the whole frame.

    With numba installed the counting is a compiled loop over an exact integer
    distance transform (`_perimeter_ring_counts`), about seven times faster and the
    same integers; without it, scipy's transform runs per cell.

    Raises:
        ValueError: ``step_px`` is not positive, or ``n_steps`` is not positive.
    """
    if step_px <= 0:
        raise ValueError(f"step must be positive, got {step_px!r}")
    if n_steps <= 0:
        raise ValueError(f"the number of steps must be positive, got {n_steps!r}")
    labels = np.asarray(cell_labels, dtype=np.int64)
    height, width = own_labels.shape
    row0, row1, col0, col1 = bounds or (0, height, 0, width)
    reach = int(math.ceil(step_px * n_steps))
    partner = partner_labels > 0
    both = partner | (own_labels > 0)
    out_p = np.zeros((labels.size, n_steps), dtype=np.int64)
    out_b = np.zeros((labels.size, n_steps), dtype=np.int64)
    ys, xs = np.nonzero(own_labels)
    if ys.size == 0 or labels.size == 0:
        return out_p, out_b
    order = np.argsort(own_labels[ys, xs], kind="stable")
    ys, xs = ys[order], xs[order]
    ids = own_labels[ys, xs]
    lo = np.searchsorted(ids, labels, side="left")
    hi = np.searchsorted(ids, labels, side="right")
    kernel = _compiled_perimeter_kernel()
    args = _perimeter_loop_args(
        partner, both, (row0, row1, col0, col1), step_px, reach, n_steps
    )
    if kernel is not None and args is not None:
        frames, rest = args[:2], args[2:]
        cells = (np.ascontiguousarray(a, dtype=np.int64) for a in (ys, xs, lo, hi))
        kernel(*frames, *cells, *rest, out_p, out_b)
        return out_p, out_b
    from scipy import ndimage  # local: this module stays importable without scipy

    for i in range(labels.size):
        if hi[i] <= lo[i]:
            continue
        y, x = ys[lo[i] : hi[i]], xs[lo[i] : hi[i]]
        # A window of `reach` around the cell's box, clipped to the chamber but
        # always holding the whole cell, so its own pixels seed the transform.
        wy0 = min(max(int(y.min()) - reach, row0), int(y.min()))
        wy1 = max(min(int(y.max()) + reach + 1, row1), int(y.max()) + 1)
        wx0 = min(max(int(x.min()) - reach, col0), int(x.min()))
        wx1 = max(min(int(x.max()) + reach + 1, col1), int(x.max()) + 1)
        seed = np.ones((wy1 - wy0, wx1 - wx0), dtype=np.uint8)
        seed[y - wy0, x - wx0] = 0
        dist = ndimage.distance_transform_edt(seed)
        # Step k holds (k·step, (k+1)·step]; the cell itself (distance 0) is out.
        step = np.ceil(dist / step_px - 1e-9).astype(np.int64) - 1
        inside = (dist > 0) & (step < n_steps)
        if bounds is not None:
            keep = np.zeros_like(inside)
            keep[
                max(0, row0 - wy0) : max(0, row1 - wy0),
                max(0, col0 - wx0) : max(0, col1 - wx0),
            ] = True
            inside &= keep
        step = step[inside]
        np.cumsum(
            np.bincount(step[partner[wy0:wy1, wx0:wx1][inside]], minlength=n_steps),
            out=out_p[i],
        )
        np.cumsum(
            np.bincount(step[both[wy0:wy1, wx0:wx1][inside]], minlength=n_steps),
            out=out_b[i],
        )
    return out_p, out_b


@dataclass(frozen=True)
class NeighbourhoodCounts:
    """Exact per-cell counts at each radius, aligned with the cells passed in.

    ``inside`` marks cells whose rounded centroid lies in the frame; for the rest
    every count and ``area`` is 0 and :func:`density_fractions` returns NaN — a density
    that could not be MEASURED, never a real 0.0.
    """

    inside: np.ndarray
    area: dict[float, np.ndarray]
    own: dict[float, np.ndarray]
    partner: dict[float, np.ndarray]


def _focal_pixels_within(
    own_labels: np.ndarray,
    cell_labels: np.ndarray,
    ys: np.ndarray,
    xs: np.ndarray,
    radii: Sequence[float],
    bounds: tuple[int, int, int, int] | None = None,
) -> np.ndarray:
    """``(n_cells, n_radii)`` pixels of each cell's OWN label inside each disk.

    One pass over the frame's labelled pixels: each pixel is charged to the cell
    whose label it carries, binned by the smallest radius whose disk holds it,
    and the bins are cumulated — so a whole radius ladder costs one ``bincount``
    rather than a Python loop over cells × radii. A label no row names charges
    nothing; if two rows name one label (the tables never do) the later row gets
    the pixels.
    """
    n, nr = int(cell_labels.size), len(radii)
    out = np.zeros((n, nr), dtype=np.int64)
    if n == 0 or nr == 0:
        return out
    max_label = int(own_labels.max(initial=0))
    if max_label <= 0:
        return out
    lut = np.full(max_label + 1, -1, dtype=np.int64)
    named = (cell_labels > 0) & (cell_labels <= max_label)
    lut[cell_labels[named]] = np.flatnonzero(named)
    py, px = np.nonzero(own_labels > 0)
    if bounds is not None:
        # The disk counted only the chamber's pixels: so is the cell subtracted.
        row0, row1, col0, col1 = bounds
        held = (py >= row0) & (py < row1) & (px >= col0) & (px < col1)
        py, px = py[held], px[held]
    owner = lut[own_labels[py, px]]
    keep = owner >= 0
    owner, py, px = owner[keep], py[keep], px[keep]
    if owner.size == 0:
        return out
    d2 = (py - ys[owner]) ** 2 + (px - xs[owner]) ** 2
    r2 = np.asarray([float(r) * float(r) for r in radii], dtype=np.float64)
    order = np.argsort(r2, kind="stable")
    # First radius (in ascending order) whose disk holds the pixel; nr = none.
    ring = np.searchsorted(r2[order], d2, side="left")
    binned = np.bincount(owner * (nr + 1) + ring, minlength=n * (nr + 1))
    within = np.cumsum(binned.reshape(n, nr + 1)[:, :nr], axis=1)
    out[:, order] = within
    return out


def neighbourhood_counts(
    own_labels: np.ndarray,
    own_frame: FrameDiskSampler,
    partner_frame: FrameDiskSampler,
    cell_labels: np.ndarray,
    x: np.ndarray,
    y: np.ndarray,
    radii: Sequence[float],
) -> NeighbourhoodCounts:
    """Own (focal cell excluded) and partner counts plus disk area, per radius.

    *own_labels* is the focal cells' channel label image for this frame and
    *own_frame* / *partner_frame* its and the partner channel's
    :meth:`DiskSampler.frame` handles (prefix-summed once per frame by the caller,
    which may query each from both sides). *cell_labels*, *x*, *y* describe the
    focal cells: their ids in *own_labels* and their centroids. Bounds and area
    follow the PARTNER frame's shape.

    Args:
        own_labels: The focal channel's label image for this frame (2-D ints).
        own_frame: The focal channel's per-frame disk sampler; its counts are
            reduced by the focal cell's own pixels inside the disk.
        partner_frame: The partner channel's per-frame disk sampler.
        cell_labels: The focal cells' label ids in ``own_labels``.
        x: The focal cells' centroid columns, in pixels.
        y: The focal cells' centroid rows, in pixels. A centroid that rounds
            outside the frame is ``inside=False`` with zero counts.
        radii: The disk radii in pixels (`distance_radius_px`), one result per
            radius, keyed by ``float(radius)``.
    """
    labels = np.asarray(cell_labels, dtype=np.int64)
    ys, xs = centroid_pixels(x, y)
    n = int(labels.size)
    height, width = partner_frame.shape
    if own_frame.bounds != partner_frame.bounds:
        raise ValueError(
            f"the two channels' chamber windows differ: {own_frame.bounds} vs "
            f"{partner_frame.bounds}"
        )
    # In the FRAME, not the chamber: proximity measures every row lineage wrote.
    # A centroid past a measured wall is no cell of the chamber
    # (`outside_chamber`): growth_analysis leaves that row out of every
    # analysis, so its density here is never read.
    inside = (ys >= 0) & (ys < height) & (xs >= 0) & (xs < width)
    idx = np.flatnonzero(inside)
    yi, xi = ys[idx], xs[idx]
    focal = _focal_pixels_within(
        own_labels, labels[idx], yi, xi, radii, own_frame.bounds
    )
    area: dict[float, np.ndarray] = {}
    own: dict[float, np.ndarray] = {}
    partner: dict[float, np.ndarray] = {}
    for k, radius in enumerate(radii):
        r = float(radius)
        a = np.zeros(n, dtype=np.int64)
        o = np.zeros(n, dtype=np.int64)
        p = np.zeros(n, dtype=np.int64)
        if idx.size:
            a[idx] = partner_frame.area_at(r, yi, xi)
            o[idx] = np.clip(own_frame.counts_at(r, yi, xi) - focal[:, k], 0, None)
            p[idx] = partner_frame.counts_at(r, yi, xi)
        area[r], own[r], partner[r] = a, o, p
    return NeighbourhoodCounts(inside=inside, area=area, own=own, partner=partner)


def density_fractions(
    counts: NeighbourhoodCounts, radius: float
) -> tuple[np.ndarray, np.ndarray]:
    """``(own_fraction, partner_fraction)`` at *radius*, float64, NaN = unmeasured.

    Args:
        counts: The `neighbourhood_counts` result; each count is divided by the
            in-frame disk area. A cell outside the frame or with zero area is NaN.
        radius: One of the pixel radii ``counts`` was computed at.
    """
    r = float(radius)
    area = counts.area[r].astype(np.float64)
    ok = counts.inside & (area > 0)
    safe = np.where(ok, area, 1.0)
    own = np.where(ok, counts.own[r] / safe, np.nan)
    partner = np.where(ok, counts.partner[r] / safe, np.nan)
    return own, partner


# ---------------------------------------------------------------------------
# The proximity stage's table, and the ONE interface definition
# ---------------------------------------------------------------------------

# The proximity table's name is spelled by the lineage-output door.
from .lineage_outputs import PROXIMITY_CSV_NAME as PROXIMITY_CSV_NAME  # noqa: E402
from .lineage_outputs import SplitLineage, lineage_files, window_planes  # noqa: E402


def partner_fraction_column(radius_um: float) -> str:
    """The proximity table's column for the share of a cell's surroundings the other
    strain covers.

    Args:
        radius_um: The radius of the surroundings, in µm.
    """
    return f"partner_fraction_{distance_token(radius_um)}"


def own_fraction_column(radius_um: float) -> str:
    """The proximity table's column for the share of a cell's surroundings its own strain
    covers.

    Args:
        radius_um: The radius of the surroundings, in µm.
    """
    return f"own_fraction_{distance_token(radius_um)}"


def interface_verdicts(
    lineage_dir: Path | SplitLineage,
    distances_um: Sequence[float],
    threshold: float | Mapping[float, float],
) -> dict[float, dict[tuple[int, int], bool]] | None:
    """``{distance: {(trackID, frame): at the interface}}`` from the proximity table.

    The one interface definition: a cell-frame is at the interface at R when
    ``partner_fraction_<R>um >= threshold``. One that could not be measured (NaN) is
    not.

    The keys are the label stack's ids, as in ``track_output_strack.csv`` before the
    jump gate. A table from after the gate looks a segment up through
    ``rekey_by_source_track``.

    None when the ``proximity`` stage has not written this directory's table. A distance
    that the table lacks is absent from the result.

    On a split cut out of a whole-movie tree the table is the movie's. Only the
    cell-frames inside the cut's window are judged, so counts of the verdicts are the
    split's own.

    Args:
        lineage_dir: One channel's (and split's) ``lineage/`` directory, where
            ``proximity_strack.csv`` lives, or its `SplitLineage`.
        distances_um: The distances in µm to judge, as in
            ``growth_radius_analysis.distances_microns``.
        threshold: The partner-fraction cut (0-1), one number for every
            distance or ``{distance µm: cut}``; a mapping must hold every
            requested distance the table carries (``KeyError`` otherwise).

    Raises:
        ValueError: ``lineage_dir`` is a split cut with no recorded window.
    """
    import pandas as pd

    files = lineage_files(lineage_dir)
    table = files.proximity_csv
    if not table.is_file():
        return None
    df = pd.read_csv(table)
    if files.is_cut:
        df = df.iloc[window_planes(files, df["frame"].astype(int).tolist())]
    keys = list(
        zip(
            df["trackID"].astype(int).tolist(),
            df["frame"].astype(int).tolist(),
            strict=True,
        )
    )
    out: dict[float, dict[tuple[int, int], bool]] = {}
    for d in distances_um:
        col = partner_fraction_column(d)
        if col not in df.columns:
            continue
        values = df[col].to_numpy(dtype=float)
        cut = threshold[float(d)] if isinstance(threshold, Mapping) else threshold
        selected = (np.isfinite(values) & (values >= cut)).tolist()
        out[float(d)] = dict(zip(keys, selected, strict=True))
    return out
