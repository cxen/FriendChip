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
        source_bits: The digitizer depth as a string: ``"8"`` or ``"12"`` is scaled
            up to the full 16-bit range (saturating, never wrapping); ``"16"`` or
            any other value is cast to uint16 unscaled.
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


def scale_contrast_f(
    image: np.ndarray,
    low: float,
    high: float,
) -> np.ndarray:
    """Contrast scaling for fluorescence channels.

    Stretches the whole frame between two intensity percentiles onto uint16; a
    frame whose two percentiles are equal comes back all zero.

    Args:
        image: The frame to scale; not mutated (a float32 copy is used).
        low: Lower percentile as a fraction in [0, 1] (0.001 = the 0.1th percentile),
            mapped to 0.
        high: Upper percentile as a fraction in [0, 1], mapped to 65535; values
            outside the window are clipped.
    """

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
        image: The frame to scale; not mutated (a float32 copy is used).
        low: Lower percentile as a fraction in [0, 1] of the centre region, mapped
            to 0.
        high: Upper percentile as a fraction in [0, 1] of the centre region,
            mapped to 65535; values outside the window are clipped.
    """

    image = image.astype(np.float32)
    # Centre third on each axis independently — using shape[0] for both axes
    # takes an off-centre (and possibly clamped) column band on a non-square image.
    h, w = image.shape[:2]
    rs = slice(h // 3, (2 * h) // 3)
    cs = slice(w // 3, (2 * w) // 3)
    middle_region = image[rs, cs]
    min_i = float(np.percentile(middle_region, low * 100))
    max_i = float(np.percentile(middle_region, high * 100))
    if np.isclose(max_i, min_i):
        return np.full_like(image, 0, dtype=np.uint16)

    img_scaled = np.clip((image - min_i) / (max_i - min_i), 0, 1)
    img_scaled = np.nan_to_num(img_scaled, nan=0.0)
    return (img_scaled * 65535).astype(np.uint16)


def adjust_contrast(image: np.ndarray, *, is_phase: bool = False) -> np.ndarray:
    """Apply the legacy export contrast transform.

    Args:
        image: The frame to transform; not mutated.
        is_phase: ``True`` for a phase/transmitted-light channel (centre-region
            0.1-99.9 percentile stretch, then gamma 0.6); ``False`` for
            fluorescence (whole-frame 0.1-99.9 percentile stretch).
    """

    if is_phase:
        img_rescale = scale_contrast_p(image, 0.001, 0.999)
        img_rescale = (img_rescale / 65535).astype(np.float32)
        img_rescale = exposure.adjust_gamma(img_rescale, gamma=0.6)
        return (img_rescale * 65535).astype(np.uint16)
    return scale_contrast_f(image, 0.001, 0.999)
