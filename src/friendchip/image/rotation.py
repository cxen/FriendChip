"""The one rotation that straightens a chip imaged off-axis.

A chip that is not aligned with the camera axes shows its chambers tilted, and
an axis-aligned crop cannot frame a tilted chamber. The Crop / Stab page lets a
user turn each exported image by a small angle; every stage that applies the
crop and stabilisation on the fly then turns the full frame by that angle about
its centre FIRST, so the crop and stabilisation rectangles, the ECC shifts and
every mask are in the turned frame's coordinates.

Pure numpy: the matrix here is the one ``cv2.warpAffine`` is given
(``_helpers.imaging``) and the one the bounds test inverts (``rect_outside_frame``),
so the pixels a stage reads and the region a save accepts cannot disagree about
sign or centre.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np

#: The largest turn accepted, in degrees either way. Straightening a chip needs a
#: few degrees; a quarter turn is a different acquisition, not a misalignment.
MAX_ROTATION_DEG = 10.0

#: Config key: ``crop_stabilisation.<ROTATION_KEY>`` maps an exported image's name
#: (``PosNN``) to its angle. Keyed by IMAGE, never by chamber: the chambers of an
#: image share its frame, and their crops are compared in it.
ROTATION_KEY = "image_rotation_deg"


def rotation_refusal(value: object) -> str | None:
    """Why ``value`` is not an angle this module accepts, or ``None``.

    A number (never a bool), finite, within ``MAX_ROTATION_DEG`` either way.

    Args:
        value: The angle as written in the config or sent by the webapp.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return f"the rotation must be a number of degrees, not {value!r}"
    if not math.isfinite(float(value)):
        return f"the rotation must be a finite number of degrees, not {value!r}"
    if abs(float(value)) > MAX_ROTATION_DEG:
        return (
            f"the rotation {float(value):g} degrees is beyond the "
            f"{MAX_ROTATION_DEG:g} degrees either way that straightening a chip needs"
        )
    return None


def rotation_matrix(angle_deg: float, shape: Sequence[int]) -> np.ndarray:
    """The 2x3 affine matrix turning a frame of ``shape`` by ``angle_deg``.

    About the frame's centre pixel ``((w - 1) / 2, (h - 1) / 2)``; a positive
    angle turns the image counter-clockwise as displayed (y down), as
    ``cv2.getRotationMatrix2D`` does. Maps a source pixel to its turned place:
    ``turned = M[:, :2] @ source + M[:, 2]``. The canvas keeps the frame's size.

    Args:
        angle_deg: The turn in degrees.
        shape: The frame's shape, ``(height, width, ...)``.
    """
    h, w = int(shape[0]), int(shape[1])
    cx, cy = (w - 1) / 2.0, (h - 1) / 2.0
    a = math.radians(float(angle_deg))
    cos, sin = math.cos(a), math.sin(a)
    return np.array(
        [
            [cos, sin, (1.0 - cos) * cx - sin * cy],
            [-sin, cos, sin * cx + (1.0 - cos) * cy],
        ],
        dtype=np.float64,
    )


def source_points(
    points: np.ndarray, angle_deg: float, shape: Sequence[int]
) -> np.ndarray:
    """Where turned-frame ``points`` (N x 2, ``x, y``) come from in the source frame.

    Args:
        points: Pixel positions in the turned frame, one ``(x, y)`` per row.
        angle_deg: The turn in degrees.
        shape: The source frame's shape, ``(height, width, ...)``.
    """
    m = rotation_matrix(angle_deg, shape)
    pts = np.asarray(points, dtype=np.float64).reshape(-1, 2)
    # turned = A @ src + t  →  src = A^T @ (turned - t), A being orthonormal.
    return (pts - m[:, 2]) @ m[:, :2]


def rect_leaves_source(
    rect: Sequence[int], angle_deg: float, shape: Sequence[int]
) -> bool:
    """True when a turned-frame rect covers pixels the source frame never held.

    Turning a frame leaves its corners empty; a crop or stabilisation rectangle
    reaching into them would read pixels made up at the border, not imaged. The
    rect's four corner pixel centres are mapped back to the source frame (the
    rect and the frame are convex, so the corners decide). At 0 degrees this
    is the plain bounds test.

    Args:
        rect: ``[left, top, right, bottom]`` in the turned frame, right and bottom
            exclusive.
        angle_deg: The turn in degrees.
        shape: The source frame's shape, ``(height, width, ...)``.
    """
    x0, y0, x1, y1 = (int(v) for v in rect)
    corners = np.array(
        [[x0, y0], [x1 - 1, y0], [x0, y1 - 1], [x1 - 1, y1 - 1]], dtype=np.float64
    )
    src = source_points(corners, angle_deg, shape)
    h, w = int(shape[0]), int(shape[1])
    # A hair of slack so a rect drawn exactly to the edge at 0 degrees, whose
    # corners round-trip through cos/sin, is not refused by float noise.
    eps = 1e-6
    return bool(
        (src[:, 0] < -eps).any()
        or (src[:, 0] > w - 1 + eps).any()
        or (src[:, 1] < -eps).any()
        or (src[:, 1] > h - 1 + eps).any()
    )


def _imaged_columns(
    y: float, angle_deg: float, shape: Sequence[int]
) -> tuple[float, float]:
    """The x-interval of turned-frame row ``y`` the source frame covers (may be empty).

    Each source bound is linear in x along the row, so the interval is their
    intersection.
    """
    m = rotation_matrix(angle_deg, shape)
    a, t = m[:, :2], m[:, 2]
    h, w = int(shape[0]), int(shape[1])
    # source = a.T @ (p - t) with p = (x, y): source_k = c_k * x + d_k.
    lo, hi = -math.inf, math.inf
    for k, upper in ((0, w - 1), (1, h - 1)):
        c = a[0, k]
        d = a[1, k] * (y - t[1]) - a[0, k] * t[0]
        if abs(c) < 1e-12:
            if not (-1e-6 <= d <= upper + 1e-6):
                return (math.inf, -math.inf)
            continue
        x0, x1 = (0 - d) / c, (upper - d) / c
        lo, hi = max(lo, min(x0, x1)), min(hi, max(x0, x1))
    return lo, hi


def fit_columns(
    rect: Sequence[int], angle_deg: float, shape: Sequence[int]
) -> list[int] | None:
    """``rect`` with its left and right edges pulled in to the imaged columns.

    A stabilisation rectangle is a full-width strip over the label band; on a
    turned frame its ends reach the empty corners. Only the x-extent changes, the
    band (what the registration reads) stays. The imaged region is convex, so its
    columns over the rect's rows are the intersection of its first and last row's.
    ``None`` when no column is imaged on every row. Unchanged at 0 degrees, or
    when it already fits.

    Args:
        rect: ``[left, top, right, bottom]`` in the turned frame, right and bottom
            exclusive.
        angle_deg: The turn in degrees.
        shape: The source frame's shape, ``(height, width, ...)``.
    """
    x0, y0, x1, y1 = (int(v) for v in rect)
    if not rect_leaves_source(rect, angle_deg, shape):
        return [x0, y0, x1, y1]
    lo_a, hi_a = _imaged_columns(y0, angle_deg, shape)
    lo_b, hi_b = _imaged_columns(y1 - 1, angle_deg, shape)
    left = max(x0, math.ceil(max(lo_a, lo_b) - 1e-6))
    right = min(x1, math.floor(min(hi_a, hi_b) + 1e-6) + 1)
    if right <= left:
        return None
    fitted = [left, y0, right, y1]
    return None if rect_leaves_source(fitted, angle_deg, shape) else fitted
