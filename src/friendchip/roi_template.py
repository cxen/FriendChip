"""Seed a position's stabilisation ROI from a template of hand-picked ones.

Z-scored row-mean profiles are aligned on the label band (down positions flipped),
averaged and resampled to a canonical length, so one template serves both frame
heights. `locate_band` circularly cross-correlates against the template and its
mirror, masking shifts that put the entrance below the frame. Known
limit: a band/entrance amplitude inversion snaps to the wrong feature (
won't-fix). A seeder, not an autopilot: peak prominence does not predict error.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # numpy is a runtime dep; the guard keeps import cost off the CLI
    import numpy as np

# Profiles are resampled to this many rows before averaging or correlating, so a
# 1024-row and a 2048-row frame describe the same chip cross-section.
CANONICAL_ROWS = 1024

# Below this many hand-labelled positions the template is not worth building: it
# would be an average of one or two chips' noise, and the measured failure of
# single-label calibration is the reason to refuse rather than try.
MIN_LABELLED_POSITIONS = 3

# The in-frame mask (see `locate_band`). An alignment may put the template's
# entrance this many canonical rows past the bottom edge and still count — the
# hand-drawn entrance is not a point, and 60 vs 120 gave identical results on the
# 346-position validation set. `_ENTRANCE_EXCLUSION_ROWS` is how far from the
# band the template's entrance must be searched for (each feature is a double
# peak ~60 rows wide, so the band's own shoulders must not be mistaken for it);
# `_ENTRANCE_SMOOTH_ROWS` is the boxcar that finds it.
ENTRANCE_MASK_TOL_ROWS = 60
_ENTRANCE_EXCLUSION_ROWS = 160
_ENTRANCE_SMOOTH_ROWS = 15


@dataclass(frozen=True)
class RoiTemplate:
    """An averaged chip cross-section, in canonical orientation and length."""

    profile: np.ndarray
    n_samples: int

    @property
    def rows(self) -> int:
        return int(len(self.profile))


def row_profile(frame: np.ndarray) -> np.ndarray:
    """z-scored row-mean intensity — the chip's cross-section, illumination removed.

    Args:
        frame: One raw frame, rows × columns. Extra dimensions are reduced first:
            a trailing axis of length 4 or less (colour channels) keeps its first
            plane, otherwise a leading axis is squeezed.
    """
    import numpy as np

    arr = np.asarray(frame)
    while arr.ndim > 2:
        arr = arr[..., 0] if arr.shape[-1] <= 4 else np.squeeze(arr, axis=0)
    prof = np.asarray(arr, dtype=np.float64).mean(axis=1)
    return (prof - prof.mean()) / (prof.std() + 1e-6)


def _resample(profile: np.ndarray, rows: int) -> np.ndarray:
    import numpy as np

    return np.interp(
        np.linspace(0, len(profile) - 1, rows), np.arange(len(profile)), profile
    )


def _canonicalise(
    profile: np.ndarray, centre: float, rows: int
) -> np.ndarray:
    """Put the band at the middle, flipping frames whose band sits low.

    Without the flip the average is of two mirror-image populations and cancels
    towards flat — the template would describe no chip at all.
    """
    import numpy as np

    if centre > rows / 2:
        profile, centre = profile[::-1], rows - centre
    return np.roll(profile, int(rows / 2 - centre))


def build_template(
    samples: list[tuple[np.ndarray, float, int]],
    *,
    rows: int = CANONICAL_ROWS,
) -> RoiTemplate | None:
    """Average ``(profile, band_centre_px, frame_height)`` triples into a template.

    ``None`` when there are too few to be worth it — the caller must say so rather
    than seed from a template it knows is thin.

    Args:
        samples: One ``(profile, band_centre_px, frame_height)`` per hand-labelled
            position: its ``row_profile``, the centre row of its stabilisation
            rect in frame pixels, and its frame height in px. A sample with a
            non-positive height or a profile shorter than two rows is dropped.
        rows: The canonical length every profile is resampled to.
    """
    import numpy as np

    if len(samples) < MIN_LABELLED_POSITIONS:
        return None
    stack = [
        _canonicalise(_resample(prof, rows), centre * rows / height, rows)
        for prof, centre, height in samples
        if height > 0 and len(prof) > 1
    ]
    if len(stack) < MIN_LABELLED_POSITIONS:
        return None
    return RoiTemplate(profile=np.mean(stack, axis=0), n_samples=len(stack))


def _entrance_offset(template_profile: np.ndarray) -> int:
    """Rows from the template's band (at ``rows/2``) DOWN to its entrance, circular.

    The entrance is the strongest smoothed peak more than
    ``_ENTRANCE_EXCLUSION_ROWS`` from the band; the offset is taken modulo ``rows``
    so it is always in ``(0, rows)`` — "below the band" in canonical orientation,
    even when the averaged entrance straddles the wrap.
    """
    import numpy as np

    rows = len(template_profile)
    smooth = np.convolve(
        template_profile, np.ones(_ENTRANCE_SMOOTH_ROWS) / _ENTRANCE_SMOOTH_ROWS, "same"
    )
    near_band = np.abs(np.arange(rows) - rows / 2) < _ENTRANCE_EXCLUSION_ROWS
    entrance = int(np.argmax(np.where(near_band, -np.inf, smooth)))
    return (entrance - rows // 2) % rows


def locate_band(
    template: RoiTemplate, profile: np.ndarray, height: int
) -> tuple[float, bool]:
    """Return ``(band_centre_px, flipped)`` for one position's profile.

    Circular cross-correlation against the template and its mirror; the better
    score decides the orientation, so "which way up is this chip?" is measured
    from the whole cross-section rather than guessed from which end is brighter.

    Alignments that put the template's entrance below the bottom of the frame are
    masked out before the argmax, per orientation. Without that, the mirrored
    orientation can wrap the entrance round to within ~50 rows of the real one and
    win on noise — the right centre with the wrong ``flipped`` verdict, which is
    the field the crop side is keyed on.

    Args:
        template: The template ``build_template`` returned.
        profile: The position's ``row_profile``.
        height: The position's frame height in px; the centre is returned in
            these rows.
    """
    import numpy as np

    rows = template.rows
    query = _resample(profile, rows)
    ft = np.conj(np.fft.rfft(template.profile))
    # The in-frame mask: shift k puts the template's band at row (rows/2 + k) and
    # its entrance `sep` rows below that (circularly). An alignment whose entrance
    # lands past the bottom edge (beyond `ENTRANCE_MASK_TOL_ROWS` of slack) is not
    # an alignment of this chip, whatever it scores — see the module docstring.
    sep = _entrance_offset(template.profile)
    band_row = (rows / 2 + np.arange(rows)) % rows
    in_frame = band_row + sep < rows + ENTRANCE_MASK_TOL_ROWS
    best: tuple[float, int, bool] | None = None
    for flipped in (False, True):
        q = query[::-1] if flipped else query
        cc = np.fft.irfft(np.fft.rfft(q) * ft, n=rows)
        cc = np.where(in_frame, cc, -np.inf)
        k = int(np.argmax(cc))
        if best is None or cc[k] > best[0]:
            best = (float(cc[k]), k, flipped)
    assert best is not None
    _, k, flipped = best
    centre = (rows / 2 + k) % rows
    if flipped:
        centre = rows - centre
    return centre * height / rows, flipped


def _canonical_crop_offset(
    stab: list[int], crop: list[int], height: int
) -> float:
    """Band-centre → crop-centre offset, in the band-high (unflipped) convention."""
    band_centre = (stab[1] + stab[3]) / 2
    offset = float((crop[1] + crop[3]) / 2 - band_centre)
    return -offset if band_centre > height / 2 else offset


# The chip measured below is 20260820.
def band_to_crop_offsets(
    labelled: list[tuple[list[int], list[int], int]],
) -> tuple[float, float, float, float, float] | None:
    """Learn where the CROP box sits relative to the band, on this chip.

    ``labelled`` is ``(stab_rect, crop_rect, frame_height)`` triples, rects as
    ``[x0, y0, x1, y1]``. Returns the medians of
    ``(band_height, crop_offset_from_band, crop_height, crop_x0, crop_x1)``, with
    the offset in the **canonical** orientation `propose_rects` expects: positive
    means "crop below the band", as it is on a chip whose band sits in the upper
    half of the frame.

    The chip is rigid: the label band, the entrance and the chambers keep fixed
    offsets, and only the whole assembly moves in the frame. So once the band is
    located the crop box follows from an offset — which is what makes seeding worth
    doing at all, rather than seeding the stab rect and leaving the user the other
    twenty draws. Medians, not means, because one mis-drawn rect among twenty
    should not move the answer (and the measurement that killed single-label
    calibration is the same lesson).

    **The sign must be canonicalised before the median, and the frame height is
    what says which way to flip** — the same `centre > rows / 2` rule that
    `_canonicalise` applies when building the template, so the two halves of the
    seed agree on what "unflipped" means. A raw offset is signed in FRAME
    coordinates, so a band-high position contributes +300 and a band-low one −300
    for the very same chip. Median them together and the answer is not a
    compromise, it is whichever orientation happened to hold the majority — and
    since `propose_rects` then mirrors it for the *proposed* position, a
    band-low-majority set puts EVERY crop box on the wrong side of its band, in
    both orientations at once. Measured on one chip (9 band-high, 11 band-low):
    the raw median was −79.75, a value no position on that chip has.

    ``None`` when there is nothing to learn from.

    Args:
        labelled: One ``(stab_rect, crop_rect, frame_height)`` per hand-labelled
            position, rects ``[x0, y0, x1, y1]`` in px; a triple whose rects are
            not four numbers or whose height is non-positive is skipped.
    """
    import numpy as np

    rows = [
        (
            float(stab[3] - stab[1]),
            _canonical_crop_offset(stab, crop, height),
            float(crop[3] - crop[1]),
            float(crop[0]),
            float(crop[2]),
        )
        for stab, crop, height in labelled
        if len(stab) == 4 and len(crop) == 4 and height > 0
    ]
    if not rows:
        return None
    arr = np.asarray(rows, dtype=np.float64)
    med = np.median(arr, axis=0)
    return (float(med[0]), float(med[1]), float(med[2]), float(med[3]), float(med[4]))


def propose_rects(
    centre: float,
    flipped: bool,
    offsets: tuple[float, float, float, float, float],
    *,
    width: int,
    height: int,
) -> tuple[list[int], list[int]]:
    """Build ``(stab_rect, crop_rect)`` around a located band.

    The stabilisation strip spans the full width — ECC is translation-only, so a
    full-width strip over the landmark row registers better than a tight box on one
    label (the same reasoning as ``_detect_bright_rect``). The crop offset is
    MIRRORED for a flipped position, or every upside-down chip gets its crop box on
    the wrong side of the band. That mirror is only correct because ``offsets``
    arrives in the canonical band-high convention — see `band_to_crop_offsets`,
    where mixing the two orientations under one median put the crop on the wrong
    side for *both*.

    Rects are clamped into the frame, which means a proposal built on the wrong
    side of the band comes back as a sliver against an edge rather than an error.
    The caller must reject a crop shorter than the ``crop_height`` it asked for
    (`webapp.blueprints.crop` does, as a named skip) — a clamped rect that is
    handed over as a proposal is a status record that lies about its subject.

    Args:
        centre: The band's centre row in px, from ``locate_band``.
        flipped: Whether the position is upside down relative to the template
            (from ``locate_band``); the crop offset is mirrored when True.
        offsets: The ``band_to_crop_offsets`` medians, in the canonical
            orientation.
        width: The frame width in px; the stab strip spans all of it.
        height: The frame height in px; both rects are clamped to it.
    """
    band_h, crop_off, crop_h, crop_x0, crop_x1 = offsets
    if flipped:
        crop_off = -crop_off
    stab_y0 = int(round(centre - band_h / 2))
    stab_y1 = int(round(centre + band_h / 2))
    crop_c = centre + crop_off
    crop_y0 = int(round(crop_c - crop_h / 2))
    crop_y1 = int(round(crop_c + crop_h / 2))

    def _clamp(v: int, hi: int) -> int:
        return max(0, min(hi, v))

    return (
        [0, _clamp(stab_y0, height), int(width), _clamp(stab_y1, height)],
        [
            _clamp(int(round(crop_x0)), width),
            _clamp(crop_y0, height),
            _clamp(int(round(crop_x1)), width),
            _clamp(crop_y1, height),
        ],
    )
