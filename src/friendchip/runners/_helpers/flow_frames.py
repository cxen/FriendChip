"""The frames image motion is measured on: cropped, registered, 8-bit.

Two stages measure motion between frames, `optical_flow` and `tracking` under
``tracking.method: packtrack``. Both must see each frame exactly as its mask was cut,
with one brightness range over the whole series, so both prepare it here.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np

from .imaging import (
    _apply_shift_and_crop,
    _as_exported,
    _load_image,
    _load_stab_shifts,
    _phase_first_frame,
    _shift_for_frame,
    _stab_shifts_with_frames,
)
from .scope import _crop_roi_from_config, _rotation_record, logger, source_position

__all__ = [
    "_compute_global_range",
    "_load_gray_image",
    "_prepare_image",
    "_rotation_of",
    "_roi_tuple",
    "_sidecar_from_config",
]


def _sidecar_from_config(
    config: Mapping[str, Any], pos: str, tiff_root: Path
) -> dict[str, Any]:
    """Resolve crop ROI + per-frame stab shifts for a position from config.

    [INV-05] retired the on-disk crop/stab sidecars: crop/stab are applied
    on-the-fly from ``crop_stabilisation`` config, exactly as the
    segmentation/denoising path does. Returning the same ``{"crop": {"roi": …},
    "stab": {"shifts": …}}`` shape keeps ``_prepare_image`` / the job tuple
    unchanged. Shifts are loaded from the crop/stab cache (recomputed only on a
    cache miss) here on the main thread.
    """
    crop: dict[str, Any] = {}
    roi = _crop_roi_from_config(config, pos)
    if roi is not None:
        crop["roi"] = list(roi)
    # The image's turn; absent at 0, so an unturned key is unchanged.
    # A hand-edited angle that is no angle never raises here, on the driver: paired
    # mode refuses the position first (`_position_geometry_refusal`), and unpaired
    # mode turns nothing, so the refusal is carried and no shift is resolved for
    # a turn that cannot be made.
    rotation = _rotation_record(config, pos)
    crop.update(rotation)

    stab: dict[str, Any] = {}
    if tiff_root.is_dir() and "rotation_refused" not in rotation:
        # Load the cached ECC shifts (meta/stabilisation_shifts.json) written by
        # crop/stab — matching segmentation/denoising/lineage/movies/data_quality.
        # Was _stab_shifts_from_config, which RECOMPUTES ECC per position over SMB
        # (a redundant ~minutes/position pre-pass); _load_stab_shifts recomputes only
        # on a genuine cache miss.
        shifts = _load_stab_shifts(config, pos, tiff_root)
        if shifts:
            stab["shifts"] = [[float(tx), float(ty)] for tx, ty in shifts]
            # The frame each shift was computed from, so _prepare_image looks a
            # frame up by its OWN number: the bare list fell back to positional
            # lookup, and a gap in the Phase listing gave a frame its neighbour's
            # shift.
            frames = getattr(shifts, "frames", None)
            if frames is not None:
                stab["frames"] = list(frames)
            # shifts[0] aligns to the first frame of the Phase listing (the ECC
            # reference). Record that frame number so _prepare_image can resolve
            # each frame's shift by absolute frame number via _shift_for_frame —
            # robust to a split / sub-range export, unlike positional indexing.
            stab["first_fn"] = _phase_first_frame(
                tiff_root / source_position(config, pos)
            )

    return {"crop": crop, "stab": stab}


def _rotation_of(sidecar: Mapping[str, Any]) -> float:
    """The image's turn carried in the config-derived sidecar, or 0."""
    return float((sidecar.get("crop") or {}).get("rotation_deg") or 0.0)


def _roi_tuple(sidecar: dict[str, Any]) -> tuple[int, int, int, int] | None:
    """Crop ROI (x, y, w, h) carried in the config-derived sidecar, or None."""
    roi = sidecar.get("crop", {}).get("roi")
    if isinstance(roi, (list, tuple)) and len(roi) == 4:
        try:
            return (int(roi[0]), int(roi[1]), int(roi[2]), int(roi[3]))
        except (TypeError, ValueError):
            return None
    return None


def _prepare_image(
    img_raw: np.ndarray,
    sidecar: dict[str, Any],
    frame_number: int,
    *,
    apply_clahe: bool = True,
    global_range: tuple[float, float] | None = None,
    clahe: Any = None,
    apply_transform: bool = True,
) -> np.ndarray:
    """Apply crop, stabilisation shift, and optional CLAHE to one frame.

    When global_range is provided (pre-computed across all frames), it is used
    instead of per-frame percentiles so that consistent normalisation is applied
    across the entire time series, matching the legacy behaviour.

    Pass a pre-created cv2.CLAHE object via *clahe* to avoid re-creating it per
    frame. When omitted and apply_clahe is True, a new object is created.

    ``apply_transform=False`` says the frame is ALREADY in the registered/cropped
    coordinate system — see ``_resolve_image_source``. Normalisation and CLAHE
    still run; only the shift/crop is skipped.
    """
    import cv2  # type: ignore[import-untyped]

    img = img_raw.copy()

    # Apply the SAME shift-then-crop as the segmentation/denoising path
    # (_apply_shift_and_crop) so the flow image matches the cropped masks
    # segmentation produced. Crop comes from config ([INV-05] retired the crop
    # sidecar); applying the full-size flow against a cropped mask is the
    # shape-mismatch that used to crash _clean_flow on crop-enabled experiments.
    if apply_transform:
        tx = ty = 0.0
        stab = sidecar.get("stab", {})
        shifts = stab.get("shifts")
        if isinstance(shifts, list) and shifts:
            # Key the shift on the absolute frame number (frame_n - first_fn), the
            # canonical _shift_for_frame path — not a positional index, which
            # mis-registers when the mask listing is a sub-range of the Tiff export.
            pairs = [(float(s[0]), float(s[1])) for s in shifts]
            frames = stab.get("frames")
            shift = _shift_for_frame(
                _stab_shifts_with_frames(pairs, [int(f) for f in frames])
                if isinstance(frames, list)
                else pairs,
                frame_number,
                int(stab.get("first_fn", 0)),
            )
            tx, ty = float(shift[0]), float(shift[1])
        img = _apply_shift_and_crop(
            img, tx, ty, _roi_tuple(sidecar), rotation_deg=_rotation_of(sidecar)
        )

    if img.dtype != np.uint8:
        if global_range is not None:
            lo, hi = global_range
            span = float(hi - lo) if hi > lo else 1.0
            img_norm = np.clip(
                (img.astype(np.float32) - lo) / span * 255, 0, 255
            ).astype(np.uint8)
        else:
            p1, p99 = np.percentile(img, [1, 99])
            span = float(p99 - p1) if p99 > p1 else 1.0
            img_norm = np.clip(
                (img.astype(np.float32) - p1) / span * 255, 0, 255
            ).astype(np.uint8)
    else:
        img_norm = img

    if apply_clahe:
        effective_clahe = (
            clahe
            if clahe is not None
            else cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        )
        img_norm = effective_clahe.apply(img_norm)

    return img_norm


def _load_gray_image(path: Path) -> np.ndarray | None:
    """The image as one gray plane, or None with a warning when it cannot be read."""
    img = _load_image(path, mode="gray")
    if img is None:
        logger.warning("Could not read %s", path)
    return img


def _compute_global_range(
    image_paths: list[Path],
    sidecar: dict[str, Any],
    sample_size: int = 10,
    *,
    apply_transform: bool = True,
    restore_contrast: bool = False,
) -> tuple[float, float] | None:
    """The 1st and 99th intensity percentiles over a sample of the frames, or None.

    At most ``sample_size`` frames are read, at an even stride over the whole sequence.
    Do not sample at random: the range would change between runs, and the flow fields
    with it. Only pixels above 0 count.

    Pass ``apply_transform=False`` when the frames are already cropped (a denoised
    source, ``_resolve_image_source``). Cropping them again would measure part of the
    chamber and normalise the whole series to it. Only the crop and the turn are applied
    here, never the stabilisation shift.

    Returns None when there are no images or no readable pixel above 0.
    """
    if not image_paths:
        return None
    if len(image_paths) > sample_size:
        step = len(image_paths) / float(sample_size)
        sampled = [image_paths[int(i * step)] for i in range(sample_size)]
    else:
        sampled = list(image_paths)
    intensities: list[float] = []
    for p in sampled:
        # A raw export's contrast first, as every frame the flow reads.
        img = _as_exported(
            _load_gray_image(p), p.parent.name, restore_contrast=restore_contrast
        )
        if img is None:
            continue
        if apply_transform:
            img = _apply_shift_and_crop(
                img,
                0.0,
                0.0,
                _roi_tuple(sidecar),
                rotation_deg=_rotation_of(sidecar),
            )
        flat = img[img > 0].ravel().astype(np.float64)
        if flat.size > 0:
            intensities.extend(flat.tolist())
    if not intensities:
        return None
    arr = np.asarray(intensities)
    return float(np.percentile(arr, 1)), float(np.percentile(arr, 99))
