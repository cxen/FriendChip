from __future__ import annotations

import numpy as np
from skimage import exposure

_DIGITIZER_SCALE = {
    "8": np.float32((2**16 - 1) / (2**8 - 1)),
    "12": np.float32((2**16 - 1) / (2**12 - 1)),
}


def convert_digitizer_bits(image: np.ndarray, source_bits: str) -> np.ndarray:
    """Convert 8/12/16-bit source image data to uint16.

    Args:
        image: The raw pixel array; not mutated.
        source_bits: The digitizer depth as a string. ``"8"`` and ``"12"`` are scaled up
            to the 16-bit range; ``"16"`` or any other value is cast unscaled.
    """

    if source_bits == "16":
        return np.asarray(image, dtype=np.uint16)

    scale = _DIGITIZER_SCALE.get(str(source_bits))
    if scale is None:
        return np.asarray(image, dtype=np.uint16)

    # Clip in a wider float intermediate before the unsafe cast: a malformed
    # source value at/over its nominal bit-depth max (e.g. a 12-bit value ≥ 4096)
    # times the ~16× scale overflows uint16 and *wraps* to a small value instead
    # of saturating.
    scaled = np.clip(np.asarray(image, dtype=np.float32) * scale, 0, 65535)
    return scaled.astype(np.uint16)


#: Every value a uint16 pixel can take, in order: the index of a lookup table.
_UINT16_LEVELS = np.arange(65536, dtype=np.uint16)


def is_native_uint16_plane(image: np.ndarray) -> bool:
    """Whether a frame can be stretched through a 65,536-entry lookup table.

    True only for a plain two-dimensional ``numpy.ndarray`` of native-order uint16
    with at least one pixel, the frame a camera export holds. Every other input (8-bit,
    float, signed, byte-swapped, colour, a subclass, empty) keeps the per-pixel
    arithmetic.

    Args:
        image: The frame as read.
    """

    return (
        type(image) is np.ndarray
        and image.ndim == 2
        and image.size > 0
        and image.dtype == np.uint16
        and image.dtype.isnative
    )


def uint16_percentiles(
    region: np.ndarray, percentiles: tuple[float, ...]
) -> list[float]:
    """Percentiles of a uint16 region from one histogram, as ``numpy.percentile`` gives.

    Each value equals ``float(numpy.percentile(region.astype(numpy.float32), p))``
    under numpy's default ``linear`` method: the same virtual index in float64, the
    same two neighbouring order statistics, the same float32 interpolation between
    them. The order statistics come from the cumulative histogram, so the region is
    never sorted or partitioned.

    Args:
        region: A non-empty native uint16 array of any shape; not mutated.
        percentiles: The percentiles to take, each in [0, 100].
    """

    counts = np.bincount(region.ravel(), minlength=65536)
    cumulative = np.cumsum(counts)
    n = int(region.size)
    values: list[float] = []
    for percentile in percentiles:
        quantile = np.true_divide(percentile, 100)
        if not 0.0 <= quantile <= 1.0:
            raise ValueError("Percentiles must be in the range [0, 100]")
        virtual_index = (n - 1) * quantile
        if virtual_index >= n - 1:
            previous_index = next_index = n - 1
        else:
            previous_index = int(np.floor(virtual_index))
            next_index = previous_index + 1
        gamma = float(virtual_index - np.floor(virtual_index))
        # The k-th order statistic (0-based) is the first level whose cumulative
        # count exceeds k.
        previous = np.float32(np.searchsorted(cumulative, previous_index, side="right"))
        following = np.float32(np.searchsorted(cumulative, next_index, side="right"))
        difference = following - previous
        value = previous + difference * gamma
        if gamma >= 0.5:
            value = following - difference * (1 - gamma)
        values.append(float(value))
    return values


def _centre_third(image: np.ndarray) -> np.ndarray:
    """The centre third of a frame on each axis: where Phase percentiles are taken.

    Each axis takes its own thirds: using ``shape[0]`` for both takes an off-centre
    (and possibly clamped) column band on a non-square image.
    """

    h, w = image.shape[:2]
    return image[h // 3 : (2 * h) // 3, w // 3 : (2 * w) // 3]


def _stretch_table(region: np.ndarray, low: float, high: float) -> np.ndarray:
    """The percentile stretch of `scale_contrast_f` as a table over every uint16 level.

    ``table[image]`` is what the per-pixel arithmetic gives on a uint16 frame whose
    percentiles are taken over `region`: the same float32 operations in the same
    order, done once per level in place of once per pixel.
    """

    min_i, max_i = uint16_percentiles(region, (low * 100, high * 100))
    if np.isclose(max_i, min_i):
        return np.zeros(65536, dtype=np.uint16)
    levels = _UINT16_LEVELS.astype(np.float32)
    scaled = np.clip((levels - min_i) / (max_i - min_i), 0, 1)
    scaled = np.nan_to_num(scaled, nan=0.0)
    return (scaled * 65535).astype(np.uint16)


def _phase_gamma(img_rescale: np.ndarray) -> np.ndarray:
    """The export's Phase gamma (0.6) on stretched uint16 values, back onto uint16."""

    img_rescale = (img_rescale / 65535).astype(np.float32)
    img_rescale = exposure.adjust_gamma(img_rescale, gamma=0.6)
    return (img_rescale * 65535).astype(np.uint16)


def scale_contrast_f(
    image: np.ndarray,
    low: float,
    high: float,
) -> np.ndarray:
    """Contrast scaling for fluorescence channels.

    Stretches the whole frame between two intensity percentiles onto uint16; a
    frame whose two percentiles are equal comes back all zero.

    Args:
        image: The frame to scale; not mutated. A two-dimensional native uint16
            frame goes through a lookup table, any other a float32 copy; same
            result.
        low: Lower percentile as a fraction in [0, 1] (0.001 = the 0.1th percentile),
            mapped to 0.
        high: Upper percentile as a fraction in [0, 1], mapped to 65535; values
            outside the window are clipped.
    """

    if is_native_uint16_plane(image):
        return _stretch_table(image, low, high)[image]
    image = image.astype(np.float32)
    min_i = float(np.percentile(image, low * 100))
    max_i = float(np.percentile(image, high * 100))
    if np.isclose(max_i, min_i):
        return np.full_like(image, 0, dtype=np.uint16)

    img_scaled = np.clip((image - min_i) / (max_i - min_i), 0, 1)
    img_scaled = np.nan_to_num(img_scaled, nan=0.0)
    return (img_scaled * 65535).astype(np.uint16)


def scale_contrast_p(
    image: np.ndarray,
    low: float,
    high: float,
) -> np.ndarray:
    """Contrast scaling for phase/transmitted-light channels.

    Like :func:`scale_contrast_f`, but the percentiles are taken over the centre
    third of the frame on each axis, then applied to the whole frame.

    Args:
        image: The frame to scale; not mutated. A two-dimensional native uint16
            frame goes through a lookup table, any other a float32 copy; same
            result.
        low: Lower percentile as a fraction in [0, 1] of the centre region, mapped
            to 0.
        high: Upper percentile as a fraction in [0, 1] of the centre region,
            mapped to 65535; values outside the window are clipped.
    """

    if is_native_uint16_plane(image) and _centre_third(image).size:
        return _stretch_table(_centre_third(image), low, high)[image]
    image = image.astype(np.float32)
    middle_region = _centre_third(image)
    min_i = float(np.percentile(middle_region, low * 100))
    max_i = float(np.percentile(middle_region, high * 100))
    if np.isclose(max_i, min_i):
        return np.full_like(image, 0, dtype=np.uint16)

    img_scaled = np.clip((image - min_i) / (max_i - min_i), 0, 1)
    img_scaled = np.nan_to_num(img_scaled, nan=0.0)
    return (img_scaled * 65535).astype(np.uint16)


def adjust_contrast(image: np.ndarray, *, is_phase: bool = False) -> np.ndarray:
    """Apply the legacy export contrast transform.

    A two-dimensional native uint16 frame (`is_native_uint16_plane`) takes its
    percentiles from one histogram and its values from a lookup table over the
    65,536 levels, the same result bit for bit; any other input is computed per pixel.

    Args:
        image: The frame to transform; not mutated.
        is_phase: ``True`` for a phase/transmitted-light channel (centre-region
            0.1-99.9 percentile stretch, then gamma 0.6); ``False`` for
            fluorescence (whole-frame 0.1-99.9 percentile stretch).
    """

    if is_phase:
        if is_native_uint16_plane(image) and _centre_third(image).size:
            # Stretch and gamma are both per-level, so one table holds the two.
            table = _stretch_table(_centre_third(image), 0.001, 0.999)
            return _phase_gamma(table)[image]
        return _phase_gamma(scale_contrast_p(image, 0.001, 0.999))
    return scale_contrast_f(image, 0.001, 0.999)
