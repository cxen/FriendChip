from __future__ import annotations

import contextlib
import gc
import json
import logging
import math
import time
import warnings
from collections.abc import Mapping, Sequence
from functools import partial
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np

from friendchip.config.adapters import source_dir_path, source_directory
from friendchip.io.splits import VERIFICATIONS_DIR_NAME
from friendchip.io.tempnames import is_temp_name
from friendchip.runners._helpers import (
    _MASK_PRODUCER,
    _MASK_SUFFIX_MAP,
    JOB_MANIFEST_NAME,
    OPTICAL_FLOW_METHOD,
    PLOT_DPI,
    SEGMENTATION_DIR_NAME,
    ProgressCallback,
    ResumeDecision,
    _apply_plot_style,
    _apply_shift_and_crop,
    _as_exported,
    _chamber_depth_um,
    _clear_stale_outputs,
    _collect_masks,
    _crop_roi_from_config,
    _emit,
    _fit_title,
    _gpu_encode_setting,
    _list_tiff_files,
    _load_stab_shifts,
    _now_utc,
    _opening_depth_um,
    _phase_first_frame,
    _position_frame_shape,
    _resolve_channels,
    _resolve_frame_range_for_position,
    _resolve_pixel_size_um,
    _resolve_positions,
    _rotation_record,
    _save_figure_atomic,
    _section,
    _shift_for_frame,
    _stab_shifts_with_frames,
    _test_reduce_positions,
    _tiff_root,
    chamber_anchor,
    config_choice,
    config_switch,
    crop_stab_geometry_refusal,
    declared_interval_min,
    depth_offset_um,
    encode_pngs_to_mp4,
    find_denoised_root,
    fingerprint_params,
    flow_mask_types,
    flux_line_image_row,
    force_recompute,
    frame_pair_stride,
    job_is_complete,
    job_manifest_path,
    load_h5_dataset,
    log_resume_decision,
    manifest_contradicts_disk,
    measure_back_walls,
    not_acquired_frames,
    optical_flow_job_dir,
    raw_tiffs_refusal,
    read_job_manifest,
    report_job_progress,
    reporter_channels,
    restore_export_contrast,
    run_jobs_parallel,
    save_json_atomic,
    save_npy_atomic,
    save_text_atomic,
    source_position,
    write_job_manifest,
)
from friendchip.runners._helpers import (
    _frame_number_strict as _frame_number,
)
from friendchip.runners._helpers import (
    _load_image as _load_image_shared,
)
from friendchip.runners._helpers import (
    save_h5_atomic as _save_h5_atomic,
)
from friendchip.stages.base import ResumePreview, StageResult, disabled_result

logger = logging.getLogger("friendchip.optical_flow")

# The output root, and — deliberately — the ONLY module-level `*_DIR_NAME` here:
# the maintainers' output-tree audit pairs a runner's
# `_OUTPUT_GLOBS` with its single directory constant and skips a module that
# declares two. `Segmentation_masks` and `Tiff` are INPUTS and stay literals.
OPTICAL_FLOW_DIR_NAME = "Optical_flow_analysis"

# What this runner writes into one job directory — declared PRECISELY, widened at
# the point of use (`_stale_patterns`). Read by `_clear_stale_outputs`
# (a DELETE, so no `*.h5` that could match a user's file) and rglobbed by the audit
# as "what may appear". The six metrics are `_compute_farneback`'s fixed set.
_OUTPUT_GLOBS: tuple[str, ...] = (
    "magnitude.h5",
    "flow_x.h5",
    "flow_y.h5",
    "direction.h5",
    "divergence.h5",
    "curl.h5",
    "mean_magnitude.npy",
    "mean_flow_x.npy",
    "mean_flow_y.npy",
    "mean_direction.npy",
    "mean_divergence.npy",
    "mean_curl.npy",
    "magnitude_metadata.json",
    "flow_x_metadata.json",
    "flow_y_metadata.json",
    "direction_metadata.json",
    "divergence_metadata.json",
    "curl_metadata.json",
    "magnitude.csv",
    "flow_x.csv",
    "flow_y.csv",
    "direction.csv",
    "divergence.csv",
    "curl.csv",
    "frame_mapping.json",
    "summary_table.csv",
    # audit-exempt: the run-level figures are best-effort (a failed draw is a
    # warning, not a failed job), so demanding them would report a run whose
    # numbers are complete as a defect. They are still CLEARED, which is the half
    # that matters.
    "mean_magnitude_*.png",
    "kymograph_*.png",  # audit-exempt: as above
    # audit-exempt: the per-frame sheets and their movie are skipped wholesale
    # when `optical_flow.save_visualizations` is false (and always in test mode);
    # the two run-level figures above are drawn either way. Still CLEARED: a stale
    # per-frame sheet from a wider frame range is exactly the misrepresentation
    # this prevents.
    "flow_analysis_frames_*.png",  # audit-exempt: as above
    "flow_analysis_*.mp4",  # audit-exempt: as above
)

# Per-job RAM budget for admission (probe->size->cap), passed as
# run_jobs_parallel(ram_per_job_bytes=…). Steady state is ~1.4 GB; deliberately
# over-estimated to 2.5 GB because concurrent frame-stack loads over a share and
# the PNG buffers are the real peak.
_DEFAULT_RAM_PER_JOB_BYTES = 2560 * 2**20

# Farneback defaults (mirror the reference script)
_FB_PARAMS: dict[str, Any] = {
    "pyr_scale": 0.5,
    "levels": 10,
    "winsize": 7,
    "iterations": 10,
    "poly_n": 7,
    "poly_sigma": 1.5,
    "flags": 0,
}

# ---------------------------------------------------------------------------
# Frame-number extraction
# ---------------------------------------------------------------------------


#: Does a re-run of this stage SKIP work that is already complete? Read by
#: ``friendchip plan``; declared, not inferred by symbol grep. Kept honest
#: by a rule in the maintainers' test suite.
RESUMES_WORK = True

#: How many redo reasons ``preview_resume`` returns — a summary line, not a log.
_PREVIEW_REASON_SAMPLE = 3


def _filter_frame_range(
    files: list[Path],
    frame_range: list[int] | None,
) -> list[Path]:
    if not frame_range or len(frame_range) != 2:
        return files
    lo, hi = int(frame_range[0]), int(frame_range[1])
    result: list[Path] = []
    for f in files:
        try:
            fn = _frame_number(f)
        except ValueError:
            continue
        if lo <= fn <= hi:
            result.append(f)
    return result


def _display_units(
    px_um: float | None, dt_min: float | None, stride: int = 1
) -> dict[str, Any]:
    """Unit conversions for one pair's displacement field.

    A pair spans ``stride`` frames, so a displacement is per ``stride * dt_min``
    minutes — that is what rates divide by. TIME, on the other hand, is placed by
    absolute frame number, one ``dt_min`` per frame. The two were one
    ``dt_min``, which is right only at stride 1. Uncalibrated, everything stays in
    pixels per pair.
    """
    stride = max(1, int(stride or 1))
    if px_um and dt_min:
        pair_min = float(dt_min) * stride
        return {
            "to_speed": px_um * (60.0 / pair_min),
            "speed_unit": "µm/h",
            "to_rate": 60.0 / pair_min,
            "rate_unit": "1/h",
            "to_len": float(px_um),
            "len_unit": "µm",
            "hours_per_frame": float(dt_min) / 60.0,
        }
    per = "frame" if stride == 1 else f"{stride} frames"
    return {
        "to_speed": 1.0,
        "speed_unit": f"px/{per}",
        "to_rate": 1.0,
        "rate_unit": f"1/{per}",
        "to_len": 1.0,
        "len_unit": "px",
        "hours_per_frame": (float(dt_min) / 60.0) if dt_min else None,
    }


def _kymograph_columns(
    frame_pairs: list[tuple[int, int]], rows: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Place one row of ``rows`` per pair on the frame axis, blank across gaps.

    Returns ``(edges, columns)``: column ``k`` spans ``edges[k]..edges[k+1]``
    (absolute frame numbers). Each measured column spans exactly its pair's
    interval; where the next pair does not start at the previous one's end, a
    NaN column covers the unmeasured interval rather than the neighbours being
    stretched across it, which is what a dense ``imshow`` did.
    """
    rows = np.asarray(rows, dtype=float)
    n = min(len(frame_pairs), rows.shape[0])
    if n == 0:
        return np.zeros(0, dtype=np.int64), rows[:0]
    edges: list[int] = [int(frame_pairs[0][0])]
    cols: list[np.ndarray] = []
    blank = np.full(rows.shape[1:], np.nan)
    for k in range(n):
        a, b = int(frame_pairs[k][0]), int(frame_pairs[k][1])
        if a != edges[-1]:
            if a > edges[-1]:
                cols.append(blank)
                edges.append(a)
            else:
                # Overlapping pairs cannot come from one sorted mask list; start
                # the column where the last one ended rather than go backwards.
                a = edges[-1]
        cols.append(rows[k])
        edges.append(max(b, a + 1))
    return np.asarray(edges, dtype=np.int64), np.stack(cols, axis=0)


# ---------------------------------------------------------------------------
# Phase/denoised image collection and frame matching
# ---------------------------------------------------------------------------


def _collect_image_files(image_dir: Path) -> dict[int, Path]:
    """Return {frame_number: path} for TIFF images in a channel directory."""
    mapping: dict[int, Path] = {}
    for p in _list_tiff_files(image_dir):
        with contextlib.suppress(ValueError):
            mapping[_frame_number(p)] = p
    return mapping


def _resolve_image_source(
    denoised_root: Path | None,
    tiff_dir: Path,
    pos: str,
    channel: str,
    *,
    raw_pos: str | None = None,
) -> tuple[Path, bool]:
    """``(image_dir, apply_transform)`` for paired mode's intensity images.

    The single door for "which frames does paired mode compare, and do they still
    need the crop/stab applied on the way in?" — the same answer
    ``segmentation._resolve_channel_source`` gives, because it is the same
    question. ``denoising`` applies the shift-then-crop BEFORE writing
    ``Denoised_images/<method>/<pos>/<channel>/``, so those frames are already in
    the mask's coordinate system and must not be transformed a second time; raw
    ``Tiff/`` frames are not, and still must be.

    Re-cropping an already-cropped frame removes a SECOND offset (a 16×16
    denoised frame under roi ``[8, 8, 16, 16]`` comes back 8×8), and with no crop
    a nonzero shift is simply applied twice. ``_clean_flow`` only WARNS on the
    resulting mask/flow shape mismatch and falls back to a full-field threshold,
    so the stage succeeds with the wrong geometry.
    """
    if denoised_root is not None:
        denoised_ch_dir = denoised_root / pos / channel
        if denoised_ch_dir.is_dir():
            return denoised_ch_dir, False
    # chamber-source-exempt: `raw_pos` is the caller's `source_position`
    return tiff_dir / (raw_pos or pos) / channel, True


# ---------------------------------------------------------------------------
# Crop/stabilisation sidecar
# ---------------------------------------------------------------------------


def _position_geometry_refusal(
    config: Mapping[str, Any],
    *,
    pos: str,
    channels: Sequence[str],
    pairing_mode: str,
    tiff_dir: Path,
    denoised_root: Path | None,
) -> str | None:
    """[INV-06] at use: why this position's rects cannot be applied, or ``None``.

    Only paired mode APPLIES the rects (to the intensity frames it compares;
    unpaired reads masks segmentation already cropped), and only to a channel
    whose frames are the raw ones (`_resolve_image_source`: a denoised frame is
    already cropped). Asked once per position on the driver, where the config is,
    by run and by the verifier alike ([INV-11]); the overlap test comes with the
    door.
    """
    if pairing_mode != "paired":
        return None
    if not any(
        _resolve_image_source(
            denoised_root,
            tiff_dir,
            pos,
            ch,
            raw_pos=source_position(config, pos),
        )[1]
        for ch in channels
    ):
        return None
    return crop_stab_geometry_refusal(
        config,
        pos,
        frame_shape=lambda: _position_frame_shape(
            tiff_dir, source_position(config, pos)
        ),
    ) or raw_tiffs_refusal(config, pos, tiff_dir, channels)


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


def _geometry_key(sidecar: Mapping[str, Any]) -> Any:
    """The crop/stab geometry as a hashable summary, for the resume params.

    The ROI and the shift SERIES, not the whole sidecar: `first_fn` rides along
    because a re-export that starts at a different frame re-registers every pair.
    Rounded, because a shift is a float from an ECC solve and a last-digit wobble
    is not a geometry change.
    """
    crop = dict(sidecar.get("crop") or {})
    stab = dict(sidecar.get("stab") or {})
    shifts = stab.get("shifts") or []
    return {
        "roi": list(crop.get("roi") or []),
        **({"rotation_deg": crop["rotation_deg"]} if crop.get("rotation_deg") else {}),
        **(
            {"rotation_refused": crop["rotation_refused"]}
            if crop.get("rotation_refused")
            else {}
        ),
        "first_fn": stab.get("first_fn"),
        "frames": list(stab.get("frames") or []),
        "shifts": [[round(float(tx), 3), round(float(ty), 3)] for tx, ty in shifts],
    }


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


# ---------------------------------------------------------------------------
# Optical flow computation
# ---------------------------------------------------------------------------


def _compute_farneback(
    prev: np.ndarray, curr: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    import cv2  # type: ignore[import-untyped]

    pyr_scale: float = float(_FB_PARAMS["pyr_scale"])
    levels: int = int(_FB_PARAMS["levels"])
    winsize: int = int(_FB_PARAMS["winsize"])
    iterations: int = int(_FB_PARAMS["iterations"])
    poly_n: int = int(_FB_PARAMS["poly_n"])
    poly_sigma: float = float(_FB_PARAMS["poly_sigma"])
    flags: int = int(_FB_PARAMS["flags"])
    flow = cv2.calcOpticalFlowFarneback(  # ty: ignore[no-matching-overload]
        prev,
        curr,
        None,
        pyr_scale,
        levels,
        winsize,
        iterations,
        poly_n,
        poly_sigma,
        flags,
    )
    return flow[..., 0], flow[..., 1]


def _clean_flow(
    flow_x: np.ndarray,
    flow_y: np.ndarray,
    mask: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Suppress the bottom 5% of magnitudes (background/stationary pixels)."""
    mag = np.sqrt(flow_x**2 + flow_y**2)
    if mask is not None and mask.shape == mag.shape:
        valid = mag[mask > 0]
    else:
        if mask is not None and mask.shape != mag.shape:
            # Should not happen now that flow and masks share the cropped/stabilised
            # frame (see _sidecar_from_config); guard so a future regression degrades
            # to a full-frame threshold instead of an IndexError.
            logger.warning(
                "Flow %s and mask %s shape mismatch — using full-frame threshold",
                mag.shape,
                mask.shape,
            )
        valid = mag.ravel()
    if valid.size == 0:
        return flow_x, flow_y
    threshold = float(np.percentile(valid, 5))
    low = mag < threshold
    fx = flow_x.copy()
    fy = flow_y.copy()
    fx[low] = 0.0
    fy[low] = 0.0
    return fx, fy


def _compute_metrics(
    flow_x: np.ndarray,
    flow_y: np.ndarray,
) -> dict[str, np.ndarray]:
    magnitude = np.sqrt(flow_x**2 + flow_y**2).astype(np.float32)
    direction = np.arctan2(flow_y, flow_x).astype(np.float32)

    gy_x, gx_x = np.gradient(flow_x)
    gy_y, gx_y = np.gradient(flow_y)
    divergence = (gx_x + gy_y).astype(np.float32)
    curl = (gx_y - gy_x).astype(np.float32)

    return {
        "magnitude": magnitude,
        "direction": direction,
        "flow_x": flow_x.astype(np.float32),
        "flow_y": flow_y.astype(np.float32),
        "divergence": divergence,
        "curl": curl,
    }


# ---------------------------------------------------------------------------
# I/O helpers
# ---------------------------------------------------------------------------


def _save_results(
    data_dir: Path,
    frame_numbers: list[int],
    frame_pairs: list[tuple[int, int]],
    metrics_stack: dict[str, list[np.ndarray]],
    *,
    frame_stride: int | None = None,
    skipped_pairs: list[dict[str, Any]] | None = None,
    pairing_mode: str | None = None,
    image_source: Path | None = None,
) -> None:
    """Write HDF5 arrays, mean NPY, metadata JSON, and summary CSV."""
    data_dir.mkdir(parents=True, exist_ok=True)

    for metric_name, frames in metrics_stack.items():
        arr = np.stack(frames, axis=0)
        # Uncompressed: float32 flow fields do not deflate (7 % for a 100x slower
        # write, measured), and growth_of reads every plane back.
        _save_h5_atomic(
            data_dir / f"{metric_name}.h5", {metric_name: arr}, compression=None
        )
        mean_arr = arr.mean(axis=0).astype(np.float32)
        save_npy_atomic(data_dir / f"mean_{metric_name}.npy", mean_arr)
        meta = {
            "mean": float(mean_arr.mean()),
            "std": float(arr.std()),
            "max": float(arr.max()),
            "min": float(arr.min()),
        }
        save_json_atomic(data_dir / f"{metric_name}_metadata.json", meta)
        # Per-frame summary CSV (one row per frame, statistics over all pixels)
        csv_lines = ["Frame,Mean,Std,Max,Min"]
        for i, fn in enumerate(frame_numbers):
            if i < arr.shape[0]:
                f_arr = arr[i].ravel().astype(np.float64)
                csv_lines.append(
                    f"{fn},{float(f_arr.mean()):.6f},{float(f_arr.std()):.6f},"
                    f"{float(f_arr.max()):.6f},{float(f_arr.min()):.6f}"
                )
        save_text_atomic(data_dir / f"{metric_name}.csv", "\n".join(csv_lines) + "\n")

    # frame_mapping.json
    save_json_atomic(
        data_dir / "frame_mapping.json",
        {
            "frame_numbers": frame_numbers,
            "frame_pairs": [list(p) for p in frame_pairs],
            # The step every pair spans, and the neighbouring mask pairs that were
            # NOT measured and why — so a consumer can tell a gap from coverage
            # it never asked for.
            "frame_stride": frame_stride,
            "skipped_pairs": list(skipped_pairs or []),
            # What was ACTUALLY compared, and where it came from. The directory
            # name carries the mode too, but a name is a claim and this is the
            # record beside the data — and it is the only place that says
            # whether the intensity frames still needed the crop/stab applied
            # (applied twice before the fix).
            "pairing_mode": pairing_mode,
            "image_source": str(image_source) if image_source is not None else None,
        },
    )

    # summary_table.csv
    mag_frames = metrics_stack.get("magnitude", [])
    lines = [
        "Frame Number,Mean Magnitude,Std Magnitude,Mean Direction,Mean Divergence,Mean Curl"
    ]
    for i, fn in enumerate(frame_numbers):
        if i >= len(mag_frames):
            break
        mag = mag_frames[i]
        dir_f = (
            metrics_stack["direction"][i]
            if i < len(metrics_stack.get("direction", []))
            else np.zeros_like(mag)
        )
        div_f = (
            metrics_stack["divergence"][i]
            if i < len(metrics_stack.get("divergence", []))
            else np.zeros_like(mag)
        )
        curl_f = (
            metrics_stack["curl"][i]
            if i < len(metrics_stack.get("curl", []))
            else np.zeros_like(mag)
        )
        cell_px = mag[mag > 0]
        mean_mag = float(cell_px.mean()) if cell_px.size > 0 else 0.0
        std_mag = float(cell_px.std()) if cell_px.size > 0 else 0.0
        lines.append(
            f"{fn},{mean_mag:.6f},{std_mag:.6f},"
            f"{float(dir_f.mean()):.6f},{float(div_f.mean()):.6f},{float(curl_f.mean()):.6f}"
        )
    save_text_atomic(data_dir / "summary_table.csv", "\n".join(lines) + "\n")


def _save_summary_png(
    viz_dir: Path,
    channel: str,
    method: str,
    mean_magnitude: np.ndarray,
    *,
    profiles: dict[str, np.ndarray] | None = None,
    frame_numbers: list[int] | None = None,
    opening_side: str | None = None,
    px_um: float | None = None,
    chamber_depth_um: float | None = None,
    back_buffer_um: float = 0.0,
    dt_min: float | None = None,
    flux_row: int | None = None,
    frame_pairs: list[tuple[int, int]] | None = None,
    stride: int = 1,
) -> list[str]:
    """Save the run-level summaries: the mean speed map, and the kymographs.

    The mean map answers "where does biomass move in this chamber"; it is the
    figure that shows the outflow funnel. It says nothing about WHEN, which for a
    stage whose whole argument is a time series is half the question — so the
    kymograph beside it carries depth against time.

    Returns the figures that FAILED (an exception while drawing or saving), each
    named with its error, so the job records them as not drawn and the next plain
    run redraws them. A kymograph the data cannot make (no profile,
    fewer than two columns or rows) is declined by design, not lost.
    """
    lost: list[str] = []
    # OO Figure API (no pyplot/Gcf) — this runs inside run_jobs_parallel workers.
    try:
        from matplotlib.figure import Figure  # type: ignore[import-untyped]

        viz_dir.mkdir(parents=True, exist_ok=True)
        units = _display_units(px_um, dt_min, stride)
        to_speed, speed_unit = units["to_speed"], units["speed_unit"]

        h, w = mean_magnitude.shape
        fig = Figure(figsize=(6.6, 5.4))
        ax = fig.subplots()
        im = ax.imshow(
            mean_magnitude * to_speed,
            cmap=_speed_cmap(),
            interpolation="nearest",
            aspect="equal",
        )
        cb = fig.colorbar(im, ax=ax, fraction=0.046, pad=0.02)
        cb.set_label(f"Mean speed ({speed_unit})")
        if opening_side in ("top", "bottom"):
            if flux_row is not None:
                ax.axhline(flux_row, color="#00c8ff", lw=1.4, ls="--")
            ax.axhline(1 if opening_side == "top" else h - 2, color="#ffcc00", lw=3.0)
        _add_scale_bar(ax, px_um, w, h)
        ax.axis("off")
        ax.set_title(_fit_title(ax, f"{channel} — mean speed over the run"))
        fig.tight_layout()
        _save_figure_atomic(
            fig, viz_dir / f"mean_magnitude_{channel}_{method}.png", dpi=PLOT_DPI
        )
    except Exception as exc:  # noqa: BLE001 - besteffort
        # WARNING, not debug: a figure that was asked for and did not appear
        # is indistinguishable from one that was never requested, and that is
        # how the stationary-run kymograph went missing unnoticed.
        logger.warning("Could not save summary PNG for %s: %s", channel, exc)
        lost.append(f"the mean speed map ({exc})")

    try:
        _save_kymograph_png(
            viz_dir,
            channel,
            method,
            profiles=profiles,
            frame_numbers=frame_numbers,
            frame_pairs=frame_pairs,
            stride=stride,
            opening_side=opening_side,
            px_um=px_um,
            chamber_depth_um=chamber_depth_um,
            back_buffer_um=back_buffer_um,
            dt_min=dt_min,
            flux_row=flux_row,
        )
    except Exception as exc:  # noqa: BLE001 - besteffort
        logger.warning("Could not save kymograph PNG for %s: %s", channel, exc)
        lost.append(f"the kymograph ({exc})")
    return lost


#: Smallest colour span a kymograph panel may be built on. A MEASURED-ZERO field
#: is a legitimate result — a stationary sequence, the control case — and its
#: 99th percentile is exactly 0.0. `TwoSlopeNorm` REFUSES `vcenter >= vmax`, and
#: the refusal used to be swallowed at DEBUG, so such a run silently wrote no
#: kymograph at all and still reported success. The floor is far
#: below any real speed, so it changes no non-degenerate figure; what it buys is
#: that zero motion is DRAWN as zero motion rather than read as missing data.
_MIN_COLOUR_SPAN = 1e-6


def _depth_oriented(rows: np.ndarray, opening_side: str | None) -> np.ndarray:
    """Order per-row values so that index 0 is the row at the opening.

    Rows arrive in image order, and a kymograph's y axis is the distance from the
    opening. Only a bottom opening is reversed. Reversing the wrong way would draw the
    outflow as if it rose away from the mouth.

    With an unresolved orientation (``None``) the rows stay in image order.
    `_chamber_orientation` requires that a caller does not guess then. The caller must
    label such an axis as image rows.
    """
    if opening_side == "bottom":
        return rows[..., ::-1]
    return rows


def _save_kymograph_png(
    viz_dir: Path,
    channel: str,
    method: str,
    *,
    profiles: dict[str, np.ndarray] | None,
    frame_numbers: list[int] | None,
    opening_side: str | None,
    px_um: float | None,
    chamber_depth_um: float | None = None,
    back_buffer_um: float = 0.0,
    dt_min: float | None,
    flux_row: int | None,
    frame_pairs: list[tuple[int, int]] | None = None,
    stride: int = 1,
) -> None:
    """Draw outflow speed and local production by depth and time, with their means.

    Only here can a reader see whether the outflow's rise with depth persists through
    the run, and at which frames it breaks down. Below the kymographs are the
    whole-chamber means over time. The dashed line is the row `growth_of` integrates the
    flux across.

    With an unresolved orientation the axis is the image row, the speed is unsigned and
    no flux line is drawn.

    A column is placed at its pair's real frame interval (``frame_pairs``). An
    unmeasured interval is blank, never covered by stretching a neighbour. Without
    ``frame_pairs`` each column ends at its frame number and spans one ``stride``.

    Nothing is written for fewer than two pairs or rows, or without speed profiles.
    """
    from matplotlib.figure import Figure  # type: ignore[import-untyped]

    prof = profiles or {}
    speed = prof.get("speed")
    div = prof.get("divergence")
    if speed is None or speed.size == 0 or not frame_numbers:
        return
    n_t, h = speed.shape
    if n_t < 2 or h < 2:
        return

    units = _display_units(px_um, dt_min, stride)
    to_speed, speed_unit = units["to_speed"], units["speed_unit"]
    to_rate, rate_unit = units["to_rate"], units["rate_unit"]
    to_len, len_unit = units["to_len"], units["len_unit"]
    hours_per_frame = units["hours_per_frame"] if (px_um and dt_min) else None

    def _time(frames: np.ndarray) -> np.ndarray:
        f = np.asarray(frames, dtype=float)
        return (f - 1.0) * hours_per_frame if hours_per_frame else f

    t_label = "Time (h)" if hours_per_frame else "Frame"
    pairs = list(frame_pairs or [])
    if len(pairs) < n_t:
        step = max(1, int(stride or 1))
        pairs = [(int(f) - step, int(f)) for f in frame_numbers[:n_t]]

    # Orientation decides what this figure is ENTITLED to say. With an opening
    # resolved, rows are depth from the mouth and the sign of `speed` is outflow;
    # without one, `_process_job` already fell back to unsigned magnitude and the
    # rows are just image rows. Saying "Distance from opening" and drawing a flux
    # line over that is an invented geometry.
    oriented = opening_side in ("top", "bottom")
    sp = _depth_oriented(speed, opening_side)
    dv = _depth_oriented(div, opening_side) if (div is not None and div.size) else None
    edges, sp_cols = _kymograph_columns(pairs, sp)
    dv_cols = _kymograph_columns(pairs, dv)[1] if dv is not None else None
    t_edges = _time(edges)
    # Calibrated, depth reads from the TRUE chamber opening like every reported
    # depth (N4: the crop excludes the entrance, `depth_offset_um`), through the
    # one door; uncalibrated, it stays pixels inside the crop.
    anchored = bool(oriented and len_unit == "µm" and chamber_depth_um)
    depth_edges = (
        np.arange(h + 1, dtype=float) * to_len
        + (
            depth_offset_um(
                h,
                to_len,
                float(chamber_depth_um or 0.0),
                back_buffer_px=back_buffer_um / to_len,
            )
            if anchored
            else 0.0
        )
        if oriented
        else np.arange(h + 1, dtype=float)
    )
    # The depth (from the opening) of the row growth_of measures across.
    flux_depth = (
        float(
            _display_depth(
                flux_row, opening_side, h, units, chamber_depth_um, back_buffer_um
            )
        )
        if oriented and flux_row is not None
        else None
    )
    depth_label = (
        f"Distance from opening ({len_unit})"
        if oriented
        else "Image row (chamber orientation unresolved)"
    )
    speed_label = (
        f"Outflow speed ({speed_unit})" if oriented else f"Speed ({speed_unit})"
    )
    unresolved_note = "" if oriented else " — orientation unresolved, unsigned speed"

    n_panels = 3 if dv is not None else 2
    fig = Figure(figsize=(11, 3.1 * n_panels))
    axes = fig.subplots(n_panels, 1, sharex=True)

    def _sym_lim(a: np.ndarray, scale: float) -> float:
        finite = np.abs(a[np.isfinite(a)])
        if not finite.size:
            return 1.0
        # A measured-zero field is a legitimate result (a stationary sequence),
        # and its 99th percentile is 0.0 — which is not a usable colour limit.
        # Floor it rather than treat the run as unplottable.
        return max(float(np.percentile(finite, 99)) * scale, _MIN_COLOUR_SPAN)

    ax = axes[0]
    vmax = _sym_lim(sp, to_speed)
    # Diverging and centred on zero rather than viridis from zero: the outflow is
    # mostly positive, so a sequential map from 0 renders every INFLOW pixel as
    # the same darkest shade as a stationary one — and inflow is the anomaly worth
    # seeing (it is the signature of the spurious convergence at the mouth that
    # `flux_line_depth_frac` exists to step past). The two-slope norm keeps the
    # full positive range without mirroring an axis that is not symmetric.
    finite_sp = sp[np.isfinite(sp)]
    p1 = float(np.percentile(finite_sp, 1)) * to_speed if finite_sp.size else 0.0
    # Strictly ordered and strictly straddling zero, whatever the data. A
    # stationary run gives vmax == vcenter == 0 and matplotlib REFUSES to build
    # the norm; the refusal was caught and logged at DEBUG, so a normal
    # zero-motion run simply wrote no kymograph and still reported success.
    vmin = min(-_MIN_COLOUR_SPAN, p1)
    vmax = max(vmax, _MIN_COLOUR_SPAN)
    from matplotlib.colors import TwoSlopeNorm  # type: ignore[import-untyped]

    # pcolormesh on the real column edges: a gap is a blank column of its own
    # width, not a neighbour stretched across time that was never measured.
    # A diverging map centred on zero only means something once outflow has a
    # SIGN; with the orientation unresolved the values are unsigned magnitudes,
    # so half the map would stand for a state that cannot occur.
    mesh_kw: dict[str, Any] = (
        {"cmap": "PuOr_r", "norm": TwoSlopeNorm(vcenter=0.0, vmin=vmin, vmax=vmax)}
        if oriented
        else {"cmap": _speed_cmap(), "vmin": 0.0, "vmax": vmax}
    )
    im = ax.pcolormesh(
        t_edges,
        depth_edges,
        sp_cols.T * to_speed,
        shading="flat",
        **mesh_kw,
    )
    cb = fig.colorbar(im, ax=ax, fraction=0.03, pad=0.01)
    cb.set_label(speed_label, fontsize=9)
    if flux_depth is not None:
        ax.axhline(flux_depth, color="#00c8ff", lw=1.4, ls="--")
    _apply_plot_style(
        ax,
        xlabel="",
        ylabel=depth_label,
        title=(
            f"{channel} — outflow speed vs depth and time"
            if oriented
            else f"{channel} — speed vs image row and time{unresolved_note}"
        ),
    )

    if dv is not None and dv_cols is not None:
        ax = axes[1]
        dlim = _sym_lim(dv, to_rate)
        im = ax.pcolormesh(
            t_edges,
            depth_edges,
            dv_cols.T * to_rate,
            cmap="RdBu_r",
            vmin=-dlim,
            vmax=dlim,
            shading="flat",
        )
        cb = fig.colorbar(im, ax=ax, fraction=0.03, pad=0.01)
        cb.set_label(f"Production ({rate_unit})", fontsize=9)
        if flux_depth is not None:
            ax.axhline(flux_depth, color="#00c8ff", lw=1.4, ls="--")
        _apply_plot_style(
            ax,
            xlabel="",
            ylabel=depth_label,
            title=(
                "Local production vs depth and time"
                if oriented
                else "Local production vs image row and time"
            ),
        )

    ax = axes[-1]
    # One point per column at its END frame (the curr frame of the pair); a gap
    # column is NaN, so the line breaks there instead of bridging it.
    t = t_edges[1:]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        sp_mean = np.nanmean(sp_cols, axis=1) * to_speed
        dv_mean = (
            np.nanmean(dv_cols, axis=1) * to_rate
            if dv_cols is not None
            else np.full(t.size, np.nan)
        )
    ax.plot(t, sp_mean, color="#1f77b4", lw=1.2)
    with warnings.catch_warnings():
        # An all-NaN profile (nothing gated in) is "not measured", not an error.
        warnings.simplefilter("ignore", RuntimeWarning)
        sp_grand = float(np.nanmean(sp_mean))
    if math.isfinite(sp_grand):
        ax.axhline(sp_grand, color="#1f77b4", lw=0.9, ls="--")
    _apply_plot_style(
        ax,
        xlabel=t_label,
        ylabel=(
            f"Mean outflow ({speed_unit})" if oriented else f"Mean speed ({speed_unit})"
        ),
        title="Whole-chamber means",
    )
    if dv is not None:
        ax2 = ax.twinx()
        ax2.plot(t, dv_mean, color="#d62728", lw=1.2)
        ax2.axhline(0.0, color="gray", lw=0.6, ls=":")
        ax2.set_ylabel(f"Mean production ({rate_unit})", fontsize=9, color="#d62728")
        ax2.tick_params(axis="y", labelsize=8, colors="#d62728")

    fig.tight_layout()
    _save_figure_atomic(
        fig, viz_dir / f"kymograph_{channel}_{method}.png", dpi=PLOT_DPI
    )


def _to_uint8(a: np.ndarray) -> np.ndarray:
    if a.dtype == np.uint8:
        return a
    mx = float(a.max())
    return (
        (a.astype(np.float32) / mx * 255).astype(np.uint8)
        if mx > 0
        else a.astype(np.uint8)
    )


def _compute_consistent_ranges(
    metrics_stack: dict[str, list[np.ndarray]],
    profiles: dict[str, np.ndarray] | None = None,
) -> dict[str, tuple[float, float]]:
    """Compute global min/max ranges for consistent colormaps across all frames."""
    ranges: dict[str, tuple[float, float]] = {}
    mag_frames = metrics_stack.get("magnitude", [])
    if mag_frames:
        all_mag = np.concatenate([f.ravel() for f in mag_frames])
        pos = all_mag[all_mag > 0]
        ranges["magnitude"] = (
            0.0,
            float(np.percentile(pos, 99)) if pos.size > 0 else 1.0,
        )
    div_frames = metrics_stack.get("divergence", [])
    if div_frames:
        all_div = np.concatenate([f.ravel() for f in div_frames])
        abs_max = float(np.percentile(np.abs(all_div), 99))
        ranges["divergence"] = (-abs_max, abs_max if abs_max > 0 else 1.0)

    # Pinned y-limits for the depth profiles: an autoscaled axis changes its tick
    # label widths between frames and the re-laid-out grid makes the movie "jump".
    # Limits come from the SAME gated row means the panels plot — a per-pixel
    # percentile or an UNGATED row mean is far too wide (curve in a fifth of its axis).
    def _plotted_extremes(rows: np.ndarray | None) -> tuple[float, float] | None:
        """The min and max of what the profile panels actually DRAW.

        Binning the accumulated rows exactly as `_depth_profile` does, then taking
        the extremes of the median and of the 25-75 band across every frame, gives
        an axis that neither clips a frame nor wastes half its height. A
        percentile over the raw rows does the latter: the panels plot a binned
        median, which is much less extreme than the individual row means the
        percentile is computed from.
        """
        if (
            rows is None
            or rows.ndim != 2
            or rows.size == 0
            or not np.isfinite(rows).any()
        ):
            return None
        n_bins = 24
        h = rows.shape[1]
        idx = np.clip(
            np.digitize(np.arange(h), np.linspace(0, h, n_bins + 1)) - 1, 0, n_bins - 1
        )
        # Per bin, the envelope ACROSS FRAMES of what the panel draws (binned median
        # and 25-75 band), then extremes over bins. Not pooled: one pathological
        # frame contributes to every bin and no tail percentile excludes it.
        lo_v, hi_v = np.inf, -np.inf
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            for b in range(n_bins):
                block = rows[:, idx == b]
                if block.size == 0 or not np.isfinite(block).any():
                    continue
                for q in (25.0, 50.0, 75.0):
                    vals = np.nanpercentile(block, q, axis=1)
                    vals = vals[np.isfinite(vals)]
                    if vals.size == 0:
                        continue
                    lo_v = min(lo_v, float(np.percentile(vals, 2.0)))
                    hi_v = max(hi_v, float(np.percentile(vals, 98.0)))
        if not np.isfinite(lo_v) or not np.isfinite(hi_v) or hi_v <= lo_v:
            return None
        pad = 0.06 * (hi_v - lo_v)
        return (lo_v - pad, hi_v + pad)

    def _sym(rows: np.ndarray | None, pad: float = 1.15) -> tuple[float, float] | None:
        if rows is None or rows.size == 0 or not np.isfinite(rows).any():
            return None
        m = float(np.nanpercentile(np.abs(rows), 99)) * pad
        return (-m, m) if m > 0 else None

    prof = profiles or {}
    vr = _plotted_extremes(prof.get("speed"))
    if vr is None and metrics_stack.get("flow_y"):
        vr = _sym(
            np.concatenate([np.nanmean(f, axis=1) for f in metrics_stack["flow_y"]]),
            1.3,
        )
    if vr:
        ranges["velocity_profile"] = vr

    dr = _plotted_extremes(prof.get("divergence"))
    if dr is None and div_frames:
        dr = _sym(np.concatenate([np.nanmean(f, axis=1) for f in div_frames]), 1.3)
    if dr:
        # Production is signed and read against zero, so its axis is symmetric
        # even though the speed axis is not — outflow is directional and an axis
        # that mirrors it wastes half its height on values that never occur.
        dm = max(abs(dr[0]), abs(dr[1]))
        ranges["divergence_profile"] = (-dm, dm)
        # The production MAP shares the profile's scale rather than its own pixel
        # percentile: at full resolution divergence is dominated by cell outlines,
        # so a self-scaled map is a map of the outlines. Twice the profile scale
        # keeps a per-pixel field legible against a row-mean axis beside it —
        # measured at 4x the map was blank white with a few saturated blobs.
        ranges["production_map"] = (-dm * 2.0, dm * 2.0)
    return ranges


# Speed colour ramp shared by the vector overlay and the speed map, so an arrow
# and a pixel of one colour mean one speed. Viridis trimmed to 25-85%: the full
# ramp's dark end vanishes into greyscale cells (SLOW arrows invisible) and its
# yellow top washes out on bright cells; trimmed luminance 0.32-0.75 vs 0.08-0.87.
_SPEED_CMAP_NAME = "viridis"
_SPEED_CMAP_FLOOR = 0.25
_SPEED_CMAP_CEIL = 0.85


def _speed_cmap():  # matplotlib Colormap, imported lazily
    """The speed ramp with its unreadable ends removed."""
    # `matplotlib.colormaps`, never `pyplot.get_cmap`: this module renders inside
    # worker pools and pyplot's global figure manager is not safe there ([INV-12]).
    from matplotlib import colormaps  # type: ignore[import-untyped]
    from matplotlib.colors import (
        LinearSegmentedColormap,  # type: ignore[import-untyped]
    )

    base = colormaps[_SPEED_CMAP_NAME]
    if _SPEED_CMAP_FLOOR <= 0.0 and _SPEED_CMAP_CEIL >= 1.0:
        return base
    return LinearSegmentedColormap.from_list(
        f"{_SPEED_CMAP_NAME}_hi",
        base(np.linspace(_SPEED_CMAP_FLOOR, _SPEED_CMAP_CEIL, 256)),
    )


def _gated_row_means(
    values: np.ndarray,
    cells: np.ndarray | None,
    *,
    min_coverage: float = 0.05,
) -> np.ndarray:
    """Mean of `values` along each row, over biomass only, or NaN.

    A row whose biomass coverage is below `min_coverage` returns NaN rather than
    the mean of the two or three pixels it does have. At the very mouth of the
    chamber those means are enormous and arbitrary, and because they were plotted
    they also SET THE Y-LIMITS for every frame of the movie — the real curve was
    squashed into a fifth of the axis by a spike over a handful of pixels.
    """
    h, w = values.shape
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        if cells is None:
            return np.nanmean(values, axis=1).astype(np.float32)
        rows = np.nanmean(np.where(cells, values, np.nan), axis=1)
        rows[cells.sum(axis=1) / float(w) < min_coverage] = np.nan
        return rows.astype(np.float32)


def _display_depth(
    rows: Any,
    opening_side: str,
    h: int,
    units: Mapping[str, Any],
    chamber_depth_um: float | None,
    back_buffer_um: float,
) -> Any:
    """Depth of image rows on a figure's axis, in the axis' unit, through the one
    depth door.

    Calibrated (µm) with a chamber depth: from the TRUE opening, `_opening_depth_um`
    (N4), the crop measured from the back wall (*back_buffer_um*, in
    the field's rows as ``back_buffer_um / to_len``). Without one, inside the crop —
    the same door with a zero offset (the chamber depth set to the crop's own
    height), in µm or pixels as labelled.
    """
    to_len = float(units.get("to_len") or 1.0)
    if units.get("len_unit") == "µm" and chamber_depth_um:
        return _opening_depth_um(
            rows,
            opening_side,
            h,
            to_len,
            float(chamber_depth_um),
            back_buffer_px=back_buffer_um / to_len,
        )
    return _opening_depth_um(
        rows, opening_side, h, to_len, h * to_len, back_buffer_px=0.0
    )


def _depth_profile(
    values: np.ndarray,
    cells: np.ndarray | None,
    depth_px: np.ndarray,
    *,
    n_bins: int = 24,
    min_coverage: float = 0.05,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Bin a per-pixel field into a depth profile of row means.

    Returns ``(depth_centres, median, lo, hi)``, with the depths in the units of
    ``depth_px``. The band is the 25th to 75th percentile of the row means in each bin.

    A row whose biomass coverage is below ``min_coverage`` is left out
    (`_gated_row_means`). Its mean over a few pixels at the mouth would set the y-limits
    of every frame. Without ``cells`` no row is left out. A bin with no usable row is
    NaN.

    The band shows how much the rows of a bin disagree. It is not the per-pixel spread,
    which is about ten times noisier and would hide the curve.
    """
    row_mean = _gated_row_means(values, cells, min_coverage=min_coverage)
    lo_d, hi_d = float(depth_px.min()), float(depth_px.max())
    edges = np.linspace(lo_d, hi_d + 1e-6, n_bins + 1)
    idx = np.clip(np.digitize(depth_px, edges) - 1, 0, n_bins - 1)
    centres = 0.5 * (edges[:-1] + edges[1:])
    med = np.full(n_bins, np.nan)
    lo = np.full(n_bins, np.nan)
    hi = np.full(n_bins, np.nan)
    for b in range(n_bins):
        vals = row_mean[idx == b]
        vals = vals[~np.isnan(vals)]
        if vals.size == 0:
            continue
        med[b] = float(np.median(vals))
        lo[b] = float(np.percentile(vals, 25))
        hi[b] = float(np.percentile(vals, 75))
    return centres, med, lo, hi


def _smooth_field(a: np.ndarray, sigma: float = 2.0) -> np.ndarray:
    """Gaussian-blur a field for DISPLAY only (never for a stored quantity).

    A per-pixel divergence of a flow field computed on textured phase images is
    dominated by cell OUTLINES — every rod draws its own red/blue edge pair, and
    the production signal underneath is invisible at full resolution.
    """
    try:
        from scipy.ndimage import gaussian_filter  # type: ignore[import-untyped]

        return gaussian_filter(a.astype(np.float32), sigma=sigma)
    except Exception:  # noqa: BLE001 - besteffort
        return a


def _add_scale_bar(ax: Any, px_um: float | None, w: int, h: int) -> None:
    """Draw a 10 µm scale bar in the bottom-right of an image panel."""
    if not px_um:
        return
    bar_px = 10.0 / px_um
    if bar_px > w * 0.6:
        return
    x1 = w * 0.96
    x0 = x1 - bar_px
    y = h * 0.95
    ax.plot([x0, x1], [y, y], color="white", lw=3, solid_capstyle="butt")
    ax.text(
        (x0 + x1) / 2,
        y - h * 0.02,
        "10 µm",
        color="white",
        ha="center",
        va="bottom",
        fontsize=8,
        weight="bold",
    )


def _plot_flow_frame(
    prev_img: np.ndarray,
    curr_img: np.ndarray,
    mask_img: np.ndarray | None,
    metrics: dict[str, np.ndarray],
    viz_dir: Path,
    prev_fn: int,
    curr_fn: int,
    consistent_ranges: dict[str, tuple[float, float]],
    *,
    quiver_step: int = 20,
    dpi: int = 150,
    opening_side: str | None = None,
    px_um: float | None = None,
    chamber_depth_um: float | None = None,
    back_buffer_um: float = 0.0,
    dt_min: float | None = None,
    flux_row: int | None = None,
    series: dict[str, list[float]] | None = None,
    series_idx: int | None = None,
    stride: int = 1,
) -> Path | None:
    """Save the diagnostic sheet of one frame pair; return its path, None on failure.

    * Top row: the frame with the chamber geometry, the flow vectors coloured by speed,
      and the speed map.
    * Middle row: the production map, outflow against depth, and production against
      depth.
    * Bottom strip: where this frame sits in the run, over both whole-chamber series.

    Vectors and maps are drawn over biomass only. The depth profiles come from
    `_depth_profile`. Production is the divergence, a local growth rate; its map is
    smoothed for display.

    Without `opening_side` the two depth panels say that the orientation is unresolved.
    Without `series` the strip is omitted. A failure is logged at debug level.

    The canvas size must not depend on the data: every sheet is one movie frame.
    """
    # OO Figure API (no pyplot/Gcf) — this runs inside run_jobs_parallel workers.
    try:
        from matplotlib.figure import Figure  # type: ignore[import-untyped]

        mag = metrics.get("magnitude", np.zeros_like(prev_img, dtype=np.float32))
        flow_x = metrics.get("flow_x", np.zeros_like(prev_img, dtype=np.float32))
        flow_y = metrics.get("flow_y", np.zeros_like(prev_img, dtype=np.float32))
        divergence = metrics.get(
            "divergence", np.zeros_like(prev_img, dtype=np.float32)
        )
        h, w = flow_x.shape

        cells = None
        if mask_img is not None and mask_img.shape == flow_x.shape:
            cells = mask_img > 0

        # px/pair -> µm/h when the calibration is known; a pair spans `stride`
        # frames, so that is the interval a displacement is divided by.
        units = _display_units(px_um, dt_min, stride)
        to_speed, speed_unit = units["to_speed"], units["speed_unit"]
        len_unit = units["len_unit"]
        to_rate, rate_unit = units["to_rate"], units["rate_unit"]

        oriented = opening_side in ("top", "bottom")

        def _mark(ax: Any) -> None:
            if not oriented:
                return
            if flux_row is not None:
                ax.axhline(flux_row, color="#00c8ff", lw=1.4, ls="--")
            ax.axhline(1 if opening_side == "top" else h - 2, color="#ffcc00", lw=3.0)

        def _cbar(fig: Any, im: Any, ax: Any, label: str) -> None:
            # Inset colour bar: `fig.colorbar(..., ax=ax)` carves the bar out of the
            # panel and the grid reads ragged. HORIZONTAL and below: an image panel
            # holds its aspect, so a right-edge bar floats onto the NEXT panel's y-label.
            cax = ax.inset_axes([0.15, -0.06, 0.70, 0.030])
            cb = fig.colorbar(im, cax=cax, orientation="horizontal")
            cb.set_label(label, fontsize=8)
            cb.ax.tick_params(labelsize=7)

        has_strip = bool(series and series.get("frames"))
        fig = Figure(figsize=(15, 11.2))
        gs = fig.add_gridspec(
            3,
            3,
            height_ratios=[1.0, 1.0, 0.40 if has_strip else 0.001],
            hspace=0.30,
            wspace=0.26,
            left=0.06,
            right=0.97,
            top=0.92,
            bottom=0.07,
        )

        # --- Panel 1: the current frame, with the chamber geometry on it. -----
        ax = fig.add_subplot(gs[0, 0])
        ax.imshow(curr_img, cmap="gray", aspect="equal")
        _mark(ax)
        _add_scale_bar(ax, px_um, w, h)
        ax.axis("off")
        opening_txt = f" — opening {opening_side.upper()}" if opening_side else ""
        ax.set_title(_fit_title(ax, f"Frame {curr_fn}{opening_txt}"), fontsize=11)

        # --- Panel 2: flow vectors, coloured by speed, over biomass only. -----
        ax = fig.add_subplot(gs[0, 1])
        ax.imshow(curr_img, cmap="gray", aspect="equal")
        ys = np.arange(quiver_step, h, quiver_step)
        xs = np.arange(quiver_step, w, quiver_step)
        xg, yg = np.meshgrid(xs, ys)
        u = flow_x[np.ix_(ys, xs)].astype(np.float32).copy()
        # fy is NEGATED: imshow inverts the y-axis but quiver's default
        # angles="uv" resolves direction in screen space and ignores that, so a
        # positive fy ("downward in the image") would render pointing UP.
        v = -flow_y[np.ix_(ys, xs)].astype(np.float32).copy()
        spd = np.hypot(u, v) * to_speed
        if cells is not None:
            off = ~cells[np.ix_(ys, xs)]
            u[off] = np.nan
            v[off] = np.nan
        mag_vmin, mag_vmax = consistent_ranges.get(
            "magnitude", (0.0, float(mag.max()) or 1.0)
        )
        q = ax.quiver(
            xg,
            yg,
            u,
            v,
            spd,
            cmap=_speed_cmap(),
            clim=(mag_vmin * to_speed, mag_vmax * to_speed),
            scale=70,
            width=0.003,
        )
        key_len = max(1.0, round((mag_vmax * 0.6) or 1.0, 1))
        # The key sits BELOW the panel, where the colour bars are: at y=1.03 it
        # printed across the panel title.
        ax.quiverkey(
            q,
            0.85,
            -0.045,
            key_len,
            f"{key_len * to_speed:.0f} {speed_unit}",
            labelpos="W",
            coordinates="axes",
            fontproperties={"size": 8},
        )
        _mark(ax)
        ax.axis("off")
        ax.set_title(_fit_title(ax, "Flow vectors (biomass only)"), fontsize=11)

        # --- Panel 3: speed, clipped to biomass. ------------------------------
        ax = fig.add_subplot(gs[0, 2])
        mag_disp = mag.astype(np.float32).copy()
        if cells is not None:
            mag_disp[~cells] = np.nan
        im = ax.imshow(
            mag_disp * to_speed,
            cmap=_speed_cmap(),
            vmin=mag_vmin * to_speed,
            vmax=mag_vmax * to_speed,
            aspect="equal",
        )
        _cbar(fig, im, ax, f"Speed ({speed_unit})")
        _mark(ax)
        ax.axis("off")
        ax.set_title(_fit_title(ax, "Speed"), fontsize=11)

        # --- Panel 4: production = divergence, smoothed, as a rate. -----------
        ax = fig.add_subplot(gs[1, 0])
        div_disp = _smooth_field(divergence) * to_rate
        if cells is not None:
            div_disp = np.where(cells, div_disp, np.nan)
        # Scaled to the depth profile beside it (see `production_map` in
        # `_compute_consistent_ranges`), not to its own pixel percentile: a
        # self-scaled divergence map is a map of cell outlines.
        pm = consistent_ranges.get("production_map")
        if pm:
            dlim = abs(pm[1]) * to_rate
        else:
            dlim = (
                float(np.nanpercentile(np.abs(div_disp), 99))
                if np.isfinite(div_disp).any()
                else 1.0
            )
        dlim = dlim or 1.0
        im = ax.imshow(div_disp, cmap="RdBu_r", vmin=-dlim, vmax=dlim, aspect="equal")
        _cbar(fig, im, ax, f"Production ({rate_unit})")
        _mark(ax)
        ax.axis("off")
        ax.set_title(_fit_title(ax, "Local production (smoothed)"), fontsize=11)

        # --- Panels 5 and 6: the depth profiles. ------------------------------
        if oriented:
            # Through the one depth door, from the TRUE opening when calibrated (N4).
            # The row-index form `h - 1 - row` sat 1 px off every other depth on a
            # bottom opening, and the axis was the depth inside the crop, 11-13 µm
            # short of the one every other figure reports.
            depth_axis = _display_depth(
                np.arange(h), opening_side, h, units, chamber_depth_um, back_buffer_um
            )
            v_out = flow_y if opening_side == "bottom" else -flow_y
            flux_depth = float(depth_axis[flux_row]) if flux_row is not None else None

            ax = fig.add_subplot(gs[1, 1])
            c, med, lo, hi = _depth_profile(v_out, cells, depth_axis)
            ax.fill_between(
                c,
                lo * to_speed,
                hi * to_speed,
                color="#1f77b4",
                alpha=0.22,
                linewidth=0,
            )
            ax.plot(c, med * to_speed, color="#1f77b4", lw=1.8)
            if flux_depth is not None:
                ax.axvline(flux_depth, color="#00c8ff", ls="--")
            ax.axhline(0.0, color="k", lw=0.7, ls=":")
            vlo, vhi = consistent_ranges.get("velocity_profile", (-1.0, 1.0))
            ax.set_ylim(vlo * to_speed, vhi * to_speed)
            _apply_plot_style(
                ax,
                xlabel=f"Distance from opening ({len_unit})",
                ylabel=f"Speed toward opening ({speed_unit})",
                title="Outflow vs depth",
            )

            ax = fig.add_subplot(gs[1, 2])
            c, med, lo, hi = _depth_profile(divergence, cells, depth_axis)
            ax.fill_between(
                c, lo * to_rate, hi * to_rate, color="#d62728", alpha=0.22, linewidth=0
            )
            ax.plot(c, med * to_rate, color="#d62728", lw=1.8)
            if flux_depth is not None:
                ax.axvline(flux_depth, color="#00c8ff", ls="--")
            ax.axhline(0.0, color="k", lw=0.7, ls=":")
            dlo, dhi = consistent_ranges.get("divergence_profile", (-1.0, 1.0))
            ax.set_ylim(dlo * to_rate, dhi * to_rate)
            _apply_plot_style(
                ax,
                xlabel=f"Distance from opening ({len_unit})",
                ylabel=f"Production ({rate_unit})",
                title="Production vs depth",
            )
        else:
            for col in (1, 2):
                ax = fig.add_subplot(gs[1, col])
                ax.text(
                    0.5,
                    0.5,
                    "chamber orientation\nunresolved",
                    ha="center",
                    va="center",
                    transform=ax.transAxes,
                )
                ax.axis("off")

        # --- The time strip: where this frame sits in the run. ----------------
        if has_strip:
            assert series is not None
            ax = fig.add_subplot(gs[2, :])
            t = np.asarray(series.get("time_h") or series["frames"], dtype=float)
            prod = np.asarray(series.get("production", []), dtype=float)
            spd_s = np.asarray(series.get("speed", []), dtype=float)
            x_label = "Time (h)" if series.get("time_h") else "Frame"
            if prod.size == t.size and prod.size:
                ax.plot(
                    t, prod, color="#d62728", lw=1.2, label=f"Production ({rate_unit})"
                )
            ax2 = ax.twinx()
            if spd_s.size == t.size and spd_s.size:
                ax2.plot(
                    t,
                    spd_s,
                    color="#1f77b4",
                    lw=1.2,
                    label=f"Outflow speed ({speed_unit})",
                )
                ax2.set_ylabel(
                    f"Outflow speed ({speed_unit})", fontsize=9, color="#1f77b4"
                )
                ax2.tick_params(axis="y", labelsize=8, colors="#1f77b4")
                ax2.spines["top"].set_visible(False)
            if series_idx is not None and 0 <= series_idx < t.size:
                ax.axvline(t[series_idx], color="k", lw=1.4)
            ax.axhline(0.0, color="gray", lw=0.6, ls=":")
            _apply_plot_style(
                ax,
                xlabel=x_label,
                ylabel=f"Production ({rate_unit})",
                title="Where this frame sits in the run",
            )
            ax.tick_params(labelsize=8)

        when = f"   t = {(curr_fn - 1) * dt_min / 60.0:.1f} h" if dt_min else ""
        fig.suptitle(f"Optical flow: frames {prev_fn} → {curr_fn}{when}", fontsize=13)

        out_path = viz_dir / f"flow_analysis_frames_{prev_fn:03d}-{curr_fn:03d}.png"
        # NO tight_layout and NO bbox_inches="tight": both make the canvas depend on
        # the DATA (a tick label one character wider redistributes the whole grid),
        # and a movie frame must be figsize x dpi by construction. The gridspec above
        # carries explicit margins for the same reason.
        _save_figure_atomic(fig, out_path, dpi=dpi)
        return out_path
    except Exception as exc:  # noqa: BLE001 - besteffort
        logger.debug("Flow visualisation failed for %d-%d: %s", prev_fn, curr_fn, exc)
        return None


def _create_video_from_pngs(
    png_paths: list[Path],
    output_path: Path,
    *,
    fps: int = 5,
    gpu_encode: str = "auto",
) -> bool:
    """Create an MP4 from a sorted list of PNG files via the shared encoder.

    Was cv2's `mp4v` with no GPU path at all — measured 2026-08-13, one 359-frame
    flow-visualisation movie came to 66 MB of MPEG-4 Part 2, which most browsers
    refuse to play inline. Now NVENC -> libx264 -> mp4v like every other movie
    FriendChip writes, honouring `movies.gpu_encode`.
    """
    return encode_pngs_to_mp4(
        png_paths, output_path, fps=fps, quality=100, gpu_encode=gpu_encode
    )


#: A job's verdict from :func:`_job_applicability`.
#: ``ok`` — run it. ``absent`` — the channel is not at this position at all, so
#: there is nothing to do and nothing wrong. ``no_masks`` / ``insufficient`` — the
#: images ARE there and the masks are not, which is a real, actionable problem.
_JOB_OK, _JOB_ABSENT, _JOB_NO_MASKS, _JOB_INSUFFICIENT = (
    "ok",
    "absent",
    "no_masks",
    "insufficient",
)


def _job_applicability(
    *,
    masks_root: Path,
    tiff_dir: Path,
    denoised_root: Path | None,
    pos: str,
    channel: str,
    mask_type: str,
    frame_range: list[int] | None,
    raw_pos: str | None = None,
) -> tuple[str, str]:
    """Whether this job applies here, and if not, whether something is missing.

    Returns ``(verdict, reason)``. This is the one door for ``_process_job``, the
    verifier and ``preview_resume``. They must agree on what is a skip ([INV-11]).

    * ``_JOB_OK``: at least two masks of ``mask_type`` in the frame range.
    * ``_JOB_ABSENT``: neither masks nor images. The channel was not acquired at this
      position, and the job is skipped.
    * ``_JOB_NO_MASKS``: images are there and the mask directory is not. The job fails,
      because a deleted segmentation must not read as a channel that was never acquired.
    * ``_JOB_INSUFFICIENT``: the mask directory holds fewer than two such masks. The job
      fails.
    """
    mask_suffix = _MASK_SUFFIX_MAP.get(mask_type, f"_{mask_type}.tif")
    mask_dir = masks_root / pos / channel
    if not mask_dir.is_dir():
        img_source, _needs = _resolve_image_source(
            denoised_root,
            tiff_dir,
            pos,
            channel,
            raw_pos=raw_pos,
        )
        if not img_source.is_dir() or not _collect_image_files(img_source):
            return _JOB_ABSENT, f"no {channel} masks or images at {pos}"
        return _JOB_NO_MASKS, (
            f"{channel} images are present at {pos} but {mask_dir} is not — "
            "the channel was acquired and never segmented"
        )
    n_masks = len(
        _filter_frame_range(_collect_masks(mask_dir, mask_suffix), frame_range)
    )
    if n_masks < 2:
        return _JOB_INSUFFICIENT, (
            f"fewer than 2 '{mask_type}' masks ({mask_suffix}) in {mask_dir}"
        )
    return _JOB_OK, ""


def _job_dependencies(
    *,
    masks_root: Path,
    tiff_dir: Path,
    denoised_root: Path | None,
    pos: str,
    channel: str,
    mask_type: str,
    pairing_mode: str,
    frame_range: list[int] | None,
    geometry: Any,
    save_visualizations: bool,
    restore_contrast: bool = False,
    raw_pos: str | None = None,
) -> tuple[list[Path], dict[str, Any]]:
    """What this job is computed from: ``(inputs, params)`` for the resume record.

    ``_process_job``, the manifest it writes and ``preview_resume`` all take it from
    here, because they must agree ([INV-11]).

    The inputs are the masks in range and, for paired flow, the raw or denoised images.
    The parameters cover everything that changes the fields under ``data/``: the frame
    range, the pairing mode, the mask type, the image source and the crop/stab geometry.
    ``restores_contrast`` is recorded only when a raw export's contrast is restored.
    ``save_visualizations`` is there too, because turning it on must produce the
    figures.

    Two things are left out on purpose:

    * The split names: the flow never reads a split. `_record_params` still
      accepts a record that holds them.
    * The sheet's display values (pixel size, frame interval, opening side, flux-line
      depth). They would force a recompute for a cosmetic change. Changing them needs
      ``--force``.
    """
    mask_suffix = _MASK_SUFFIX_MAP.get(mask_type, f"_{mask_type}.tif")
    mask_dir = masks_root / pos / channel
    mask_files = (
        _filter_frame_range(_collect_masks(mask_dir, mask_suffix), frame_range)
        if mask_dir.is_dir()
        else []
    )

    inputs: list[Path] = list(mask_files)
    image_source_kind = "none"
    restored = False
    if pairing_mode == "paired":
        img_source, needs_transform = _resolve_image_source(
            denoised_root,
            tiff_dir,
            pos,
            channel,
            raw_pos=raw_pos,
        )
        image_source_kind = (
            f"{'raw' if needs_transform else 'denoised'}:{img_source.name}"
        )
        restored = restore_contrast and needs_transform
        if img_source.is_dir():
            inputs.extend(sorted(_collect_image_files(img_source).values()))

    params: dict[str, Any] = {
        "frame_range": frame_range,
        "pairing_mode": pairing_mode,
        "mask_type": mask_type,
        "image_source": image_source_kind,
        # The crop/stab rects as CONFIGURED, not the resolved ECC shifts: the
        # rects are what a user changes, and reading them costs a dict lookup
        # where resolving the shifts can recompute ECC over the share.
        "geometry": geometry,
        "save_visualizations": save_visualizations,
    }
    if restored:
        # A raw export's stretch restored on read, by
        # `restore_export_contrast`. Present only then, so a stretched tree's
        # record does not move.
        params["restores_contrast"] = True
    return inputs, params


def _record_params(
    data_dir: Path, params: Mapping[str, Any], splits: list[str] | None
) -> Mapping[str, Any]:
    """The parameters to check *data_dir*'s record against.

    ``params`` (`_job_dependencies`), or, for a record written while the split
    names were in the fingerprint, ``params`` plus those names, so an experiment
    whose splits have not changed since is not recomputed for the narrowing. `_process_job` upgrades such a record to the current hash.

    Args:
        data_dir: The job's ``data/`` directory, where its record lives.
        params: The job's current parameters, from `_job_dependencies`.
        splits: The configured split names, as the old fingerprint held them
            (``None`` when no split is declared).
    """
    legacy = {**params, "splits": splits}
    record = read_job_manifest(data_dir) or {}
    recorded = record.get("params_sha256")
    if recorded and recorded == fingerprint_params(legacy):
        return legacy
    return params


def _upgrade_record_params(data_dir: Path, params: Mapping[str, Any]) -> None:
    """Rewrite a legacy record's parameter hash to *params*'.

    Called only when `_record_params` matched the record under the old
    fingerprint, so the job is the same; without the upgrade a later change to
    the split list would read the record as stale and recompute it.

    Args:
        data_dir: The job's ``data/`` directory, where its record lives.
        params: The job's current parameters, from `_job_dependencies`.
    """
    record = read_job_manifest(data_dir)
    if record is None:
        return
    record["params_sha256"] = fingerprint_params(params)
    save_json_atomic(job_manifest_path(data_dir), record)


def _job_is_done(
    data_dir: Path,
    params: Mapping[str, Any],
    inputs: list[Path] | None = None,
    force: bool = False,
) -> ResumeDecision:
    """Is this job's output already there, in full?

    Reads the manifest CO-LOCATED with the results (inside ``data/``) and checks
    it against the files actually present. The old record lived in a
    ``checkpoints/`` SIBLING of ``data/``, so deleting the results left it behind
    and the job skipped — the same shape as the tracking bug measured on
    `rm -rf Tracking/Pos03` ([INV-21]).

    ``params``/``inputs`` come from ``_job_dependencies``, the one door — never
    built at the call site, which is how they came to be the empty list and a
    two-key dict.

    A job whose numbers are complete but whose figures are owed
    (``_figure_state``) is NOT done: a plain re-run redraws them from the stored
    fields (``_stored_fields``). Figures a redraw already gave up on
    are not owed, so the job is done.
    """
    decision = _data_is_done(data_dir, params, inputs, force=force)
    owed = (
        _figure_state(data_dir, bool(params.get("save_visualizations"))).owed
        if decision.complete
        else None
    )
    if owed:
        return ResumeDecision(False, f"figures not drawn last run ({owed})")
    return decision


def _data_is_done(
    data_dir: Path,
    params: Mapping[str, Any],
    inputs: list[Path] | None = None,
    force: bool = False,
) -> ResumeDecision:
    """Are the job's NUMBERS (``data/``) there in full, whatever its figures?"""
    return job_is_complete(
        data_dir,
        params=dict(params),
        inputs=inputs,
        check_inputs=bool(inputs),
        force=force,
    )


#: The record's key for per-frame sheets or a video the job did not produce and
#: the next plain run redraws.
_FIGURES_OWED_KEY = "figures_not_drawn"
#: The record's key for sheets or a video a REDRAW could not produce either. They
#: are named and no longer owed: a plain re-run does not try a third time, while
#: ``--force`` and a changed input (both recompute the job) do.
_FIGURES_GIVEN_UP_KEY = "figures_given_up"
#: On every record written since records say what was not drawn. A
#: record without it cannot say, so its figures are checked on disk instead.
_FIGURES_RECORDED_KEY = "figures_recorded"

_METRIC_NAMES = ("magnitude", "direction", "flow_x", "flow_y", "divergence", "curl")


class _FigureState(NamedTuple):
    """What a job's record says about its frame sheets and video."""

    owed: str | None  # not drawn; the next plain run redraws them
    given_up: str | None  # a redraw lost them too; named, not retried


def _figure_state(data_dir: Path, save_visualizations: bool) -> _FigureState:
    """The one reading of a job's figures, for the run, the preview and verify.

    No record is no statement: a job that never ran owes nothing. A record from
    before the note existed (no ``figures_recorded``) is read against the disk:
    with the visualisations on and no video beside ``data/``, the figures are
    owed, so a plain re-run draws them instead of skipping the job.
    """
    record = read_job_manifest(data_dir)
    if record is None:
        return _FigureState(None, None)
    if record.get(_FIGURES_GIVEN_UP_KEY):
        return _FigureState(None, str(record[_FIGURES_GIVEN_UP_KEY]))
    if record.get(_FIGURES_OWED_KEY):
        return _FigureState(str(record[_FIGURES_OWED_KEY]), None)
    if (
        save_visualizations
        and not record.get(_FIGURES_RECORDED_KEY)
        and not any((data_dir.parent / "visualizations").glob("flow_analysis_*.mp4"))
    ):
        return _FigureState(
            "the video (absent, and the record does not say what was drawn)", None
        )
    return _FigureState(None, None)


def _stored_fields(
    data_dir: Path,
) -> tuple[dict[tuple[int, int], int], dict[str, np.ndarray]] | None:
    """The flow fields a finished job stored, for redrawing its figures.

    Returns each measured frame pair's index into the stacks, and the six
    stacks; None when anything is unreadable or the stacks and the pair list
    disagree, and the caller then recomputes the job.
    """
    try:
        mapping = json.loads(
            (data_dir / "frame_mapping.json").read_text(encoding="utf-8")
        )
        pairs = [(int(a), int(b)) for a, b in mapping["frame_pairs"]]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    fields: dict[str, np.ndarray] = {}
    for name in _METRIC_NAMES:
        arr = load_h5_dataset(data_dir / f"{name}.h5", name)
        if arr is None or arr.ndim != 3 or arr.shape[0] != len(pairs):
            return None
        fields[name] = arr
    return {pair: i for i, pair in enumerate(pairs)}, fields


def _mark_job_done(
    data_dir: Path,
    job: str,
    params: Mapping[str, Any],
    inputs: list[Path] | None = None,
    figures_lost: str | None = None,
    given_up: bool = False,
) -> None:
    """Record completion INSIDE the output directory, after the results.

    ``figures_lost`` names per-frame sheets or a video that were not produced;
    the record then carries it, and the next plain run redraws them.
    With ``given_up`` (the loss happened on a redraw) it is recorded as
    ``figures_given_up`` instead, which no plain run retries.

    Takes the SAME ``params``/``inputs`` the resume decision was made from, so a
    record can never describe a narrower dependency set than the check that will
    read it back.
    """
    # Every file in data/ except the record itself and temp files. The skip set must
    # mirror `_count_outputs`. `_job.json` can already be there: a redraw of lost
    # figures keeps the old record. A record that counted itself would never match the
    # disk, and the job would never resume.
    outputs = (
        [
            p
            for p in data_dir.iterdir()
            if p.is_file()
            and p.name != JOB_MANIFEST_NAME
            and not p.name.endswith(".tmp")
            and not is_temp_name(p.name)
        ]
        if data_dir.is_dir()
        else []
    )
    write_job_manifest(
        data_dir,
        stage="optical_flow",
        job=job,
        outputs=outputs,
        inputs=inputs or [],
        params=dict(params),
        extra={
            "timestamp": _now_utc(),
            _FIGURES_RECORDED_KEY: True,
            **(
                {
                    (
                        _FIGURES_GIVEN_UP_KEY if given_up else _FIGURES_OWED_KEY
                    ): figures_lost
                }
                if figures_lost
                else {}
            ),
        },
    )


# ---------------------------------------------------------------------------
# Per-job processing
# ---------------------------------------------------------------------------


def _load_image(path: Path) -> np.ndarray | None:
    img = _load_image_shared(path, mode="gray")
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
            _load_image(p), p.parent.name, restore_contrast=restore_contrast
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


def _process_job(
    pos: str,
    channel: str,
    mask_type: str,
    pairing_mode: str,
    masks_root: Path,
    tiff_dir: Path,
    of_root: Path,
    sidecar: dict[str, Any],
    frame_range: list[int] | None,
    denoised_root: Path | None,
    save_visualizations: bool = True,
    splits: list[str] | None = None,
    gpu_encode: str = "auto",
    opening_side: str | None = None,
    px_um: float | None = None,
    dt_min: float | None = None,
    flux_config: Mapping[str, Any] | None = None,
    force: bool = False,
    chamber_depth_um: float | None = None,
    back_buffer_um: float = 0.0,
    restore_contrast: bool = False,
    raw_pos: str | None = None,
) -> str:
    """Process one (pos, channel, mask_type, pairing_mode) combination.

    ``restore_contrast`` (`restore_export_contrast` for this position and channel):
    paired mode's TIFF frames are a raw export, so each is stretched as read, as
    the export would have written it; a denoised source already was.

    Returns ``"ok"``, ``"skipped"`` or ``"failed"``. The three-way answer exists
    because a channel that was never acquired is not a failure — the same call
    `tracking`'s verifier already makes ("never acquired is not a failure; images
    present but masks missing still returns rc=1"). Conflating them made
    `optical_flow` return rc=1 on an experiment where five positions simply have no
    mCherry, which stops a `&&` chain: on the first full run of this stage,
    `growth_of` never executed for exactly that reason.
    """
    import cv2  # type: ignore[import-untyped]

    # Create once; reused for every frame pair in the paired-mode image path.
    clahe_obj = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))

    mask_suffix = _MASK_SUFFIX_MAP.get(mask_type, f"_{mask_type}.tif")
    mask_dir = masks_root / pos / channel
    # The one door, shared with the verifier and the preview ([INV-11]).
    verdict, why = _job_applicability(
        masks_root=masks_root,
        tiff_dir=tiff_dir,
        denoised_root=denoised_root,
        pos=pos,
        channel=channel,
        mask_type=mask_type,
        frame_range=frame_range,
        raw_pos=raw_pos,
    )
    if verdict == _JOB_ABSENT:
        # Never acquired for this position: nothing to do, and nothing wrong.
        # Reported as a skip so it cannot fail the stage.
        logger.info(
            "%s/%s: %s — channel not present for this position, skipping",
            pos,
            channel,
            why,
        )
        return "skipped"
    if verdict == _JOB_NO_MASKS:
        logger.warning("%s/%s: %s", pos, channel, why)
        return "failed"

    mask_files = _collect_masks(mask_dir, mask_suffix)
    mask_files = _filter_frame_range(mask_files, frame_range)
    if verdict == _JOB_INSUFFICIENT:
        # "fewer than 2 mask frames" named neither the cause nor the remedy. The
        # common case is a mask type that has to be GENERATED first — the shipped
        # default is `binary`, which only exists once `accessory_masks` has run —
        # and the symptom is a stage that appears to do nothing for no stated
        # reason. Say which suffix was sought, what produces it, and what is
        # actually on disk.
        available = sorted(
            t
            for t, suf in _MASK_SUFFIX_MAP.items()
            if t != mask_type and len(_collect_masks(mask_dir, suf)) >= 2
        )
        producer = _MASK_PRODUCER.get(mask_type)
        if not mask_files and producer and producer != "segmentation":
            logger.warning(
                "%s/%s: no '%s' masks (%s) in %s. `friendchip %s` writes them and "
                "has not run for this position. "
                "Run it first, or set optical_flow.mask_types to one of: %s",
                pos,
                channel,
                mask_type,
                mask_suffix,
                mask_dir,
                producer,
                ", ".join(available) or "none found",
            )
        else:
            logger.warning(
                "%s/%s: fewer than 2 '%s' masks (%s) in %s — skipping. Present "
                "instead: %s",
                pos,
                channel,
                mask_type,
                mask_suffix,
                mask_dir,
                ", ".join(available) or "none",
            )
        # The directory exists, so the channel WAS acquired — the selected mask type
        # simply has not been generated. That is a real, actionable problem (rc=1),
        # matching tracking's rule that "images present but masks missing" fails.
        return "failed"

    pairing_label = "paired" if pairing_mode == "paired" else "unpaired"
    analysis_dir = f"{mask_type}_{pairing_label}"
    job_dir = optical_flow_job_dir(of_root, pos, analysis_dir, channel)
    data_dir = job_dir / "data"
    viz_dir = job_dir / "visualizations"
    job_label = f"{pos}/{mask_type}/{channel}"

    # Resolve what this job is computed FROM before asking whether it is done.
    # The image resolution used to sit BELOW this check, with a comment saying a
    # complete job "does not need its inputs re-read" — but completeness cannot be
    # decided without them, which is precisely how the fingerprint came to be
    # empty. It costs one directory listing per job.
    job_inputs, job_params = _job_dependencies(
        masks_root=masks_root,
        tiff_dir=tiff_dir,
        denoised_root=denoised_root,
        pos=pos,
        channel=channel,
        mask_type=mask_type,
        pairing_mode=pairing_mode,
        frame_range=frame_range,
        geometry=_geometry_key(sidecar),
        save_visualizations=save_visualizations,
        restore_contrast=restore_contrast,
        raw_pos=raw_pos,
    )
    if not force and _record_params(data_dir, job_params, splits) is not job_params:
        _upgrade_record_params(data_dir, job_params)
    decision = _job_is_done(data_dir, job_params, job_inputs, force=force)
    log_resume_decision(job_label, decision)
    if decision.complete:
        return "ok"

    # This job is being redone, so clear what its last run left — after the resume
    # check (a complete job must not be wiped), before any write, so a NARROWER
    # re-run cannot leave the wider run's frames beside it. One declaration, two leaf dirs.
    # A job whose numbers are intact and whose record says a sheet or the video
    # was not drawn is REDRAWN from its stored fields: `data/` and its record stay
    # as they are (a worker killed part-way leaves the figures still owed), and
    # no flow is computed again.
    stored = (
        _stored_fields(data_dir)
        if not force
        and _data_is_done(data_dir, job_params, job_inputs, force=force).complete
        else None
    )
    if stored is not None:
        logger.info("%s: redrawing the figures from the stored flow fields", job_label)
    for _leaf in (viz_dir,) if stored is not None else (data_dir, viz_dir):
        if _leaf.is_dir():
            _clear_stale_outputs(_leaf, _OUTPUT_GLOBS)
    # Invalidate the previous completion claim BEFORE the outputs it describes are
    # replaced. `_OUTPUT_GLOBS` deliberately does not list the record (it is not an
    # output), so it survived the clear and vouched for a half-written directory
    # for the length of the recompute.
    if stored is None:
        with contextlib.suppress(OSError):
            (data_dir / JOB_MANIFEST_NAME).unlink(missing_ok=True)

    # The images paired mode compares, and whether they still need the crop/stab (a
    # denoised frame already has it, `_resolve_image_source`). A paired job
    # without images fails by name. It must never fall back to unpaired flow, which
    # would be written under the paired folder's name. The refusal comes
    # after the resume check: a complete job does not fail for images it no longer
    # needs, and a changed input set has already invalidated it.
    image_map: dict[int, Path] = {}
    images_need_transform = True
    img_source: Path | None = None
    if pairing_mode == "paired":
        img_source, images_need_transform = _resolve_image_source(
            denoised_root,
            tiff_dir,
            pos,
            channel,
            raw_pos=raw_pos,
        )
        image_map = _collect_image_files(img_source) if img_source.is_dir() else {}
        if not image_map:
            logger.error(
                "%s/%s: paired optical flow needs images, but %s holds none "
                "(directory %s). Export the TIFFs, or set "
                "optical_flow.pairing_mode to 'unpaired'.",
                pos,
                channel,
                img_source,
                "missing" if not img_source.is_dir() else "empty",
            )
            return "failed"

    # Only a paired job's own TIFF frames: `images_need_transform` is False for a
    # denoised source, which denoising stretched already.
    restore_images = (
        restore_contrast and pairing_mode == "paired" and images_need_transform
    )

    # Compute global intensity range once across a sample of frames so that
    # normalisation is consistent over the time series (matching legacy behaviour).
    global_range: tuple[float, float] | None = None
    if pairing_mode == "paired":
        all_image_paths = sorted(image_map.values(), key=lambda p: p.name)
        global_range = _compute_global_range(
            all_image_paths,
            sidecar,
            apply_transform=images_need_transform,
            restore_contrast=restore_images,
        )
        if global_range:
            logger.info(
                "Global intensity range for %s/%s: %.1f–%.1f",
                pos,
                channel,
                *global_range,
            )
        else:
            logger.debug(
                "Could not compute global range for %s/%s — using per-frame normalisation",
                pos,
                channel,
            )

    metrics_stack: dict[str, list[np.ndarray]] = {k: [] for k in _METRIC_NAMES}
    frame_numbers: list[int] = []
    frame_pairs: list[tuple[int, int]] = []
    viz_records: list[dict[str, Any]] = []
    # Measured pairs whose sheet cannot be drawn because an intensity image is no
    # longer there: a redraw reads the images only for the sheets, after the
    # pair loop, so one removed since the directory was listed is named here.
    sheet_image_missing: list[str] = []
    # Two whole-chamber scalars per frame pair, for the movie's time strip. They
    # are reductions of arrays already in hand, so they cost nothing beyond the
    # two means, and they are what makes a movie frame interpretable: without
    # them a viewer sees a field with no idea whether this moment is typical.
    series_production: list[float] = []
    series_speed: list[float] = []
    # Per-frame DEPTH profiles (one gated row mean per image row). Accumulated in
    # the loop because that is the only place the mask for every frame is in hand,
    # and one accumulation serves three consumers: the profile panels' pinned
    # limits, the production map's colour scale, and the kymograph summary.
    profile_rows_speed: list[np.ndarray] = []
    profile_rows_div: list[np.ndarray] = []

    # A pair is one stride of the mask set. A pair across a gap (1, 2, 5,
    # 6: 2 to 5) is dropped, not divided by its elapsed time. Farneback estimates small
    # displacements, and a three-step field is not three times a one-step one. The pair
    # is named in frame_mapping.json and counted in the log. `growth_of` applies the
    # same rule to what it reads. A uniform stride (every 10th frame) is not a gap.
    if pairing_mode == "paired":
        # A mixed-cadence export: the derived masks are on every Phase
        # frame but this channel's images only on the frames it was acquired. Pair
        # the acquired frames, so the stride is the channel's own cadence; a frame
        # merely missing its image is still named below.
        skipped_loops = not_acquired_frames(tiff_dir, raw_pos or pos, channel)
        if skipped_loops:
            before = len(mask_files)
            mask_files = [
                p for p in mask_files if _frame_number(p) not in skipped_loops
            ]
            logger.info(
                "%s/%s: %d mask frame(s) have no %s image (loops the microscope did "
                "not acquire it); paired flow compares the %d acquired frame(s)",
                pos,
                channel,
                before - len(mask_files),
                channel,
                len(mask_files),
            )
    all_fns = [_frame_number(p) for p in mask_files]
    stride = frame_pair_stride(all_fns) or 1
    skipped_pairs: list[dict[str, Any]] = []
    # Frames whose mask is valid and holds no biomass. The pair IS measured — the
    # flow field is real — but every biomass-gated reduction over it is
    # unavailable, so the count is reported rather than left to be inferred from
    # a gap in a curve.
    empty_mask_frames: list[int] = []

    # The current frame of one pair is the previous frame of the next: carry it
    # over instead of decoding and preparing every frame twice.
    carried: tuple[int, np.ndarray, np.ndarray] | None = None  # (fn, raw, prepared)
    for i in range(1, len(mask_files)):
        report_job_progress(i, len(mask_files) - 1)
        prev_mask_path = mask_files[i - 1]
        curr_mask_path = mask_files[i]

        prev_fn = all_fns[i - 1]
        curr_fn = all_fns[i]
        reuse = carried if carried is not None and carried[0] == prev_fn else None
        carried = None
        if curr_fn - prev_fn != stride:
            skipped_pairs.append({"pair": [prev_fn, curr_fn], "reason": "gap"})
            continue

        if stored is not None:
            # A redraw: the stored (cleaned) fields of this pair, as they are. The
            # flow is not computed, so no image is loaded or prepared here; the
            # sheets load their own below.
            stored_idx = stored[0].get((prev_fn, curr_fn))
            if stored_idx is None:
                continue  # not measured by the run whose fields these are
            m = {k: v[stored_idx] for k, v in stored[1].items()}
            fx, fy = m["flow_x"], m["flow_y"]
            mask_arr = _load_image(curr_mask_path)
        else:
            # Paired: load and prepare phase images; Unpaired: use masks as images
            if pairing_mode == "paired":
                # A mask frame whose intensity image is absent is NAMED and skipped,
                # exactly as a gap pair is. The lookup used to be
                # `image_map.get(fn, mask_path)`, so a missing image silently handed
                # Farneback the segmentation MASK — comparing a binary label field
                # against raw intensity, CLAHE-normalised as though it were an image,
                # with nothing in the log or the output saying so.
                prev_img_path = image_map.get(prev_fn)
                curr_img_path = image_map.get(curr_fn)
                if prev_img_path is None or curr_img_path is None:
                    skipped_pairs.append(
                        {"pair": [prev_fn, curr_fn], "reason": "missing_image"}
                    )
                    continue
                prev_raw = (
                    reuse[1]
                    if reuse
                    else _as_exported(
                        _load_image(prev_img_path),
                        channel,
                        restore_contrast=restore_images,
                    )
                )
                curr_raw = _as_exported(
                    _load_image(curr_img_path), channel, restore_contrast=restore_images
                )
                if prev_raw is None or curr_raw is None:
                    skipped_pairs.append(
                        {"pair": [prev_fn, curr_fn], "reason": "unreadable_image"}
                    )
                    continue
                prev_img = (
                    reuse[2]
                    if reuse
                    else _prepare_image(
                        prev_raw,
                        sidecar,
                        prev_fn,
                        apply_clahe=True,
                        global_range=global_range,
                        clahe=clahe_obj,
                        apply_transform=images_need_transform,
                    )
                )
                curr_img = _prepare_image(
                    curr_raw,
                    sidecar,
                    curr_fn,
                    apply_clahe=True,
                    global_range=global_range,
                    clahe=clahe_obj,
                    apply_transform=images_need_transform,
                )
            else:
                prev_raw = reuse[1] if reuse else _load_image(prev_mask_path)
                curr_raw = _load_image(curr_mask_path)
                if prev_raw is None or curr_raw is None:
                    skipped_pairs.append(
                        {"pair": [prev_fn, curr_fn], "reason": "unreadable_image"}
                    )
                    continue
                prev_img = reuse[2] if reuse else _to_uint8(prev_raw)
                curr_img = _to_uint8(curr_raw)
            carried = (curr_fn, curr_raw, curr_img)

            # Ensure same spatial shape
            if prev_img.shape != curr_img.shape:
                curr_img = cv2.resize(
                    curr_img,
                    (prev_img.shape[1], prev_img.shape[0]),
                    interpolation=cv2.INTER_NEAREST,
                )

            # Load mask to pass to clean_flow (in unpaired mode it IS curr_raw)
            mask_arr = (
                _load_image(curr_mask_path) if pairing_mode == "paired" else curr_raw
            )

            # Compute flow (Farneback is the sole method)
            try:
                fx, fy = _compute_farneback(prev_img, curr_img)
            except Exception as exc:  # noqa: BLE001 - besteffort
                logger.warning(
                    "Flow computation failed at pair (%d, %d): %s",
                    prev_fn,
                    curr_fn,
                    exc,
                )
                skipped_pairs.append(
                    {"pair": [prev_fn, curr_fn], "reason": "flow_failed"}
                )
                continue
            fx, fy = _clean_flow(fx, fy, mask_arr)
            m = _compute_metrics(fx, fy)

        # `None` means the mask is unknown (absent, or another shape than the flow
        # field). Only then does the whole field stand in. An all-False selection is a
        # valid mask with no biomass and must stay distinct: as `None` it would report
        # the background's mean as outflow and production.
        cells_now = (
            mask_arr > 0
            if (mask_arr is not None and mask_arr.shape == fx.shape)
            else None
        )
        mask_known = cells_now is not None
        empty_frame = mask_known and not bool(cells_now.any())
        if empty_frame:
            empty_mask_frames.append(curr_fn)
        if opening_side in ("top", "bottom"):
            out_now = fy if opening_side == "bottom" else -fy
        else:
            out_now = m["magnitude"]
        if empty_frame:
            # Not observed, not observed to be zero.
            series_production.append(float("nan"))
            series_speed.append(float("nan"))
        else:
            series_production.append(
                float(
                    np.mean(
                        m["divergence"][cells_now] if mask_known else m["divergence"]
                    )
                )
            )
            series_speed.append(
                float(np.mean(out_now[cells_now] if mask_known else out_now))
            )
        # The row gate gets the all-False selection, not None, so every row of an
        # empty frame is NaN rather than a background mean.
        profile_rows_speed.append(_gated_row_means(out_now, cells_now))
        profile_rows_div.append(_gated_row_means(m["divergence"], cells_now))

        for k, v in m.items():
            metrics_stack[k].append(v)
        frame_numbers.append(curr_fn)
        frame_pairs.append((prev_fn, curr_fn))

        if (
            save_visualizations
            and pairing_mode == "paired"
            and not (prev_fn in image_map and curr_fn in image_map)
        ):
            # Only a redraw gets here: it takes the flow from the stored fields
            # without reading the images, so a missing one is met only now.
            sheet_image_missing.append(f"{prev_fn}-{curr_fn}")
        elif save_visualizations:
            viz_records.append(
                {
                    "prev_fn": prev_fn,
                    "curr_fn": curr_fn,
                    "prev_loop_idx": i - 1,
                    "curr_loop_idx": i,
                    # Paired mode has both images (checked above, or by the compute
                    # path) — no `mask_path` default here either, or the per-frame
                    # sheet would draw a mask where the flow was computed from an image.
                    "prev_img_path": (
                        image_map[prev_fn]
                        if pairing_mode == "paired"
                        else prev_mask_path
                    ),
                    "curr_img_path": (
                        image_map[curr_fn]
                        if pairing_mode == "paired"
                        else curr_mask_path
                    ),
                    "curr_mask_path": curr_mask_path,
                    "metrics_idx": len(frame_numbers) - 1,
                    "is_paired": pairing_mode == "paired",
                }
            )

    if skipped_pairs:
        by_reason: dict[str, list[list[int]]] = {}
        for rec in skipped_pairs:
            by_reason.setdefault(rec["reason"], []).append(rec["pair"])
        logger.warning(
            "%s/%s/%s: %d of %d neighbouring mask pair(s) NOT measured (stride %d "
            "frame(s)): %s",
            pos,
            channel,
            mask_type,
            len(skipped_pairs),
            len(mask_files) - 1,
            stride,
            "; ".join(
                f"{reason} x{len(v)} e.g. " + ", ".join(f"{a}->{b}" for a, b in v[:5])
                for reason, v in sorted(by_reason.items())
            ),
        )

    if empty_mask_frames:
        logger.warning(
            "%s/%s/%s: %d of %d measured frame(s) have an EMPTY mask — their "
            "biomass-gated speed/production and depth profiles are unavailable "
            "(NaN), not zero. e.g. frame(s) %s",
            pos,
            channel,
            mask_type,
            len(empty_mask_frames),
            len(frame_numbers),
            ", ".join(str(f) for f in empty_mask_frames[:5]),
        )

    if not frame_numbers:
        logger.warning(
            "%s/%s/%s: no frames processed",
            pos,
            channel,
            mask_type,
        )
        return "failed"

    try:
        if stored is None:  # a redraw leaves data/ as it is
            _save_results(
                data_dir,
                frame_numbers,
                frame_pairs,
                metrics_stack,
                frame_stride=stride,
                skipped_pairs=skipped_pairs,
                pairing_mode=pairing_label,
                image_source=(img_source if img_source is not None else mask_dir),
            )
        mean_mag = np.stack(metrics_stack["magnitude"], axis=0).mean(axis=0)
        # Where growth_of measures, in this field's coordinates.
        flux_row = flux_line_image_row(
            flux_config or {}, mean_mag.shape[0], mean_mag.shape[1], opening_side
        )
        profiles = {
            "speed": np.stack(profile_rows_speed, axis=0)
            if profile_rows_speed
            else np.empty((0, 0)),
            "divergence": np.stack(profile_rows_div, axis=0)
            if profile_rows_div
            else np.empty((0, 0)),
        }
        summary_lost = _save_summary_png(
            viz_dir,
            channel,
            OPTICAL_FLOW_METHOD,
            mean_mag,
            profiles=profiles,
            frame_numbers=frame_numbers,
            frame_pairs=frame_pairs,
            stride=stride,
            opening_side=opening_side,
            px_um=px_um,
            chamber_depth_um=chamber_depth_um,
            back_buffer_um=back_buffer_um,
            dt_min=dt_min,
            flux_row=flux_row,
        )
        # Sheets or a video this run did not produce: recorded, so the next plain
        # run redraws them instead of skipping the job as complete.
        figures_lost: str | None = None
        if sheet_image_missing:
            logger.warning(
                "%s/%s/%s: %d frame sheet(s) not drawn: an intensity image is no "
                "longer there (missing_image; first: frames %s)",
                pos,
                channel,
                mask_type,
                len(sheet_image_missing),
                sheet_image_missing[0],
            )
        if save_visualizations and (viz_records or sheet_image_missing):
            try:
                consistent_ranges = _compute_consistent_ranges(metrics_stack, profiles)
                _units = _display_units(px_um, dt_min, stride)
                _to_rate = (60.0 / (dt_min * stride)) if dt_min else 1.0
                _to_speed = _units["to_speed"]
                series = {
                    "frames": [float(f) for f in frame_numbers],
                    "time_h": (
                        [(f - 1) * dt_min / 60.0 for f in frame_numbers]
                        if dt_min
                        else []
                    ),
                    "production": [v * _to_rate for v in series_production],
                    "speed": [v * _to_speed for v in series_speed],
                }
                png_paths: list[Path] = []
                # Frame pairs with no sheet: a movie that lost one is not encoded
                # (the encoder door's rule since it stopped skipping an unreadable
                # PNG in silence).
                lost: list[str] = list(sheet_image_missing)
                for rec in viz_records:
                    rec_idx: int = rec["metrics_idx"]
                    rec_metrics = {k: v[rec_idx] for k, v in metrics_stack.items() if v}
                    restore_rec = restore_images and bool(rec["is_paired"])
                    prev_raw2 = _as_exported(
                        _load_image(rec["prev_img_path"]),
                        channel,
                        restore_contrast=restore_rec,
                    )
                    curr_raw2 = _as_exported(
                        _load_image(rec["curr_img_path"]),
                        channel,
                        restore_contrast=restore_rec,
                    )
                    if prev_raw2 is None or curr_raw2 is None:
                        lost.append(f"{rec['prev_fn']}-{rec['curr_fn']}")
                        continue
                    if rec["is_paired"]:
                        prev_vis = _prepare_image(
                            prev_raw2,
                            sidecar,
                            rec["prev_fn"],
                            apply_clahe=True,
                            global_range=global_range,
                            clahe=clahe_obj,
                            apply_transform=images_need_transform,
                        )
                        curr_vis = _prepare_image(
                            curr_raw2,
                            sidecar,
                            rec["curr_fn"],
                            apply_clahe=True,
                            global_range=global_range,
                            clahe=clahe_obj,
                            apply_transform=images_need_transform,
                        )
                    else:
                        prev_vis = _to_uint8(prev_raw2)
                        curr_vis = _to_uint8(curr_raw2)
                    mask_raw2 = _load_image(rec["curr_mask_path"])
                    png = _plot_flow_frame(
                        prev_vis,
                        curr_vis,
                        mask_raw2,
                        rec_metrics,
                        viz_dir,
                        rec["prev_fn"],
                        rec["curr_fn"],
                        consistent_ranges,
                        opening_side=opening_side,
                        px_um=px_um,
                        chamber_depth_um=chamber_depth_um,
                        back_buffer_um=back_buffer_um,
                        dt_min=dt_min,
                        flux_row=flux_row,
                        series=series,
                        series_idx=rec_idx,
                        stride=stride,
                    )
                    if png is not None:
                        png_paths.append(png)
                    else:
                        lost.append(f"{rec['prev_fn']}-{rec['curr_fn']}")
                if stored is not None:
                    # Stored pairs a redraw could not reach have no sheet either.
                    lost += [
                        f"{a}-{b}" for a, b in sorted(set(stored[0]) - set(frame_pairs))
                    ]
                if lost:
                    figures_lost = (
                        f"{len(lost)} frame sheet(s), first frames {lost[0]}; no video"
                    )
                    logger.warning(
                        "%s/%s/%s: %d of %d frame sheet(s) could not be drawn "
                        "(first: frames %s); the video was NOT written",
                        pos,
                        channel,
                        mask_type,
                        len(lost),
                        len(viz_records) + len(sheet_image_missing),
                        lost[0],
                    )
                elif png_paths:
                    video_path = (
                        viz_dir / f"flow_analysis_{channel}_{OPTICAL_FLOW_METHOD}.mp4"
                    )
                    if _create_video_from_pngs(
                        sorted(png_paths), video_path, gpu_encode=gpu_encode
                    ):
                        logger.info(
                            "%s/%s/%s: %d frame PNGs + video written to %s",
                            pos,
                            channel,
                            mask_type,
                            len(png_paths),
                            viz_dir,
                        )
                    else:  # the encoder's own warning says why
                        figures_lost = "the video (encode failed)"
                        logger.warning(
                            "%s/%s/%s: %d frame PNGs written to %s; the video "
                            "was NOT written",
                            pos,
                            channel,
                            mask_type,
                            len(png_paths),
                            viz_dir,
                        )
            except Exception as exc:  # noqa: BLE001 - besteffort
                figures_lost = f"the frame sheets and video ({exc})"
                logger.warning(
                    "Per-frame visualization failed for %s/%s: %s", pos, channel, exc
                )
        # A run-level summary that failed is owed like a sheet: the job is not
        # finished, and the next plain run redraws it from the stored fields.
        if summary_lost:
            figures_lost = "; ".join(
                [*summary_lost, *([figures_lost] if figures_lost else [])]
            )
        # Lost again on a REDRAW (same stored fields, same inputs): not owed any
        # more, or every plain re-run would try it and verify would never pass.
        # Named in the record and by verify; `--force` tries again.
        given_up = bool(figures_lost) and stored is not None
        if given_up:
            logger.warning(
                "%s: the redraw could not draw them either (%s); a plain re-run "
                "will not try again (re-run with --force to)",
                job_label,
                figures_lost,
            )
        _mark_job_done(
            data_dir,
            job_label,
            job_params,
            job_inputs,
            figures_lost=figures_lost,
            given_up=given_up,
        )
        logger.info(
            "%s/%s/%s: %d frame pairs written to %s",
            pos,
            channel,
            mask_type,
            len(frame_numbers),
            data_dir,
        )
        return "ok"
    except Exception as exc:  # noqa: BLE001 - besteffort
        logger.error(
            "Failed to save results for %s/%s/%s: %s",
            pos,
            channel,
            mask_type,
            exc,
        )
        return "failed"


def _optical_flow_job(
    job: tuple[str, str, str, str, dict[str, Any]],
    *,
    masks_root: Path,
    tiff_dir: Path,
    of_root: Path,
    frame_ranges: Mapping[str, list[int] | None],
    denoised_root: Path | None,
    save_visualizations: bool,
    splits: list[str] | None,
    gpu_encode: str = "auto",
    orientations: dict[str, str] | None = None,
    px_um: float | None = None,
    chamber_depth_um: float | None = None,
    back_buffers_um: Mapping[str, float] | None = None,
    dt_min: float | None = None,
    flux_config: Mapping[str, Any] | None = None,
    force: bool = False,
    restore_contrast: frozenset[tuple[str, str]] = frozenset(),
    raw_positions: Mapping[str, str] | None = None,
) -> tuple[str, str]:
    """Single-arg adapter so ``run_jobs_parallel`` can drive ``_process_job``.

    Module-level (picklable by reference) so the multi-process backends can ship it
    to a worker. The optical-flow compute is CPU-bound (cv2 Farneback) and the
    workers are pyplot-free (OO ``Figure`` API), so the default multi-process backend
    gives true multi-process speedup with crash isolation. Returns ``(label, ok)``;
    ``run()`` collects per-job completion on the main thread via ``on_result``.
    Returns ``(label, status)`` where status is "ok" / "skipped" / "failed".
    """
    pos, channel, mask_type, pairing_mode, sidecar = job
    label = f"{pos}/{channel}/{mask_type}"
    status = _process_job(
        pos,
        channel,
        mask_type,
        pairing_mode,
        masks_root,
        tiff_dir,
        of_root,
        sidecar,
        frame_ranges.get(pos),
        denoised_root,
        save_visualizations,
        splits,
        gpu_encode,
        (orientations or {}).get(pos),
        px_um,
        dt_min,
        flux_config,
        force=force,
        chamber_depth_um=chamber_depth_um,
        back_buffer_um=(back_buffers_um or {}).get(pos, 0.0),
        restore_contrast=(pos, channel) in restore_contrast,
        raw_pos=(raw_positions or {}).get(pos),
    )
    return label, status


# ---------------------------------------------------------------------------
# Verification contract
# ---------------------------------------------------------------------------


class _OfScope(NamedTuple):
    """Everything `run()`, `verify_outputs` and `preview_resume` derive before
    dispatch ([INV-11]). ``frame_ranges`` is this stage's resume fingerprint
    (with the roots), so it is resolved here and nowhere else; ``splits_key``
    only reads a record written while the split names were in it
    (`_record_params`)."""

    source_dir: Path
    of_root: Path
    positions: list[str]
    channels: list[str]
    mask_types: list[str]
    pairing_mode: str
    frame_ranges: dict[str, list[int] | None]
    splits_key: list[str] | None
    masks_root: Path
    tiff_dir: Path
    denoised_root: Path | None
    denoised_missing: str | None
    save_visualizations: bool


#: How many frames past the first a ``--test`` run reads (11 frames in all).
_TEST_FRAME_SPAN = 10


def _position_frame_range(
    config: Mapping[str, Any],
    pos: str,
    *,
    test: bool,
    tiff_root: Path | None = None,
) -> list[int] | None:
    """The frames this stage reads at *pos*: the experiment's range there (its
    Mark-and-Find group, else the top level) through the shared resolver.

    ``optical_flow.frame_range`` is retired with every other per-stage narrowing; it once read the stage key alone and never the group range. Test mode keeps the first 11 frames of the range, and with
    no range configured the first 11 of the position's Phase listing under
    ``tiff_root`` (it used to read every frame then, so a "reduced" run
    was the full position).
    """
    found = _resolve_frame_range_for_position(config, pos)
    rng = list(found) if found is not None else None
    if test:
        if rng is None:
            first = (
                _phase_first_frame(tiff_root / source_position(config, pos))
                if tiff_root is not None
                else 0
            )
            rng = [first, first + _TEST_FRAME_SPAN]
        else:
            rng = [rng[0], min(rng[1], rng[0] + _TEST_FRAME_SPAN)]
    return rng


def _resolve_of_scope(config: Mapping[str, Any], *, test: bool = False) -> _OfScope:
    """THE scope of this stage, for `run()`, `verify_outputs` and `preview_resume`.

    `run()` used to re-derive most of it itself (positions, the test reduction,
    mask types, the frame range and its test narrowing, the roots) and took only
    the split key from here; it also expanded ``~`` where this did not, so with a
    ``~/…`` source the verifier resolved paths against the cwd.
    And test mode's ``save_visualizations = False`` lived in `run()` alone, while
    it is part of the job's resume params: every real ``--test`` job then read
    "stage parameters changed" in its own verification (O1).
    """
    src = source_dir_path(config) or Path("")
    of_cfg = _section(config, "optical_flow")
    positions = _test_reduce_positions(_resolve_positions(config), test=test)
    of_root = src / OPTICAL_FLOW_DIR_NAME
    if test:
        of_root = of_root / VERIFICATIONS_DIR_NAME

    raw_split_ranges = _section(config, "splits").get("split_ranges") or []
    splits_key: list[str] | None = (
        [str(sp.get("name", "")) for sp in raw_split_ranges if isinstance(sp, Mapping)]
        if isinstance(raw_split_ranges, list) and raw_split_ranges
        else None
    )

    denoised_root: Path | None = None
    denoised_missing: str | None = None
    denoised_method = str(of_cfg.get("denoised_method") or "")
    if denoised_method:
        # A METHOD name (the UI's "wavelet"), resolved to the directory denoising
        # writes. It was joined as a directory name, `Denoised_images/wavelet`, which
        # matches nothing the writer names (`wavelet_<params>`), so this never found
        # its input. Not strict: a missing set falls back to raw.
        denoised_root = find_denoised_root(
            config, src, method=denoised_method, strict=False
        )
        if denoised_root is None:
            denoised_missing = denoised_method

    return _OfScope(
        source_dir=src,
        of_root=of_root,
        positions=positions,
        channels=_resolve_channels(config),
        mask_types=flow_mask_types(config),
        pairing_mode=config_choice(config, "optical_flow.pairing_mode"),
        frame_ranges={
            p: _position_frame_range(
                config, p, test=test, tiff_root=_tiff_root(config, src)
            )
            for p in positions
        },
        splits_key=splits_key,
        masks_root=src / SEGMENTATION_DIR_NAME,
        tiff_dir=_tiff_root(config, src),
        denoised_root=denoised_root,
        denoised_missing=denoised_missing,
        save_visualizations=(
            False if test else config_switch(config, "optical_flow.save_visualizations")
        ),
    )


def _empty_scope_refusal(config: Mapping[str, Any], sc: _OfScope) -> str | None:
    """Why run refuses a scope with no position or no channel, or `None`.

    Run, verify and the preview all ask here ([INV-11]), so a config the run
    refuses never verifies complete over nothing found. Under
    ``acquisition.fluorescence_is_expression`` `_resolve_channels` drops every
    reporter, so a ``channels.selected`` of reporters only leaves no channel; the
    refusal names them rather than calling the selection empty.

    Args:
        config: The experiment config; `acquisition.fluorescence_is_expression` and
            `channels.selected` are read to name the reporters.
        sc: The stage's resolved scope (`_resolve_of_scope`).
    """
    if not sc.positions:
        return "No positions selected (positions.selected)"
    if sc.channels:
        return None
    reporters = reporter_channels(config)
    if not reporters:
        return "No channels selected (channels.selected)"
    return (
        "channels.selected holds only reporters under "
        f"acquisition.fluorescence_is_expression ({', '.join(reporters)}), which are "
        "measured and never a flow channel: no channel is left for optical flow. "
        "Add Phase to channels.selected."
    )


def _of_enabled(config: Mapping[str, Any]) -> bool:
    """``optical_flow.enabled``, with the stage's other switch and the frame
    interval its figures time their axes by checked when on.

    Both through `config_switch`: `bool()` / a truthy test read a
    quoted ``"false"`` as on. Raises `ValueError` naming the key, which run, the
    preview and verify each answer before anything else; a stage switched off is
    not refused for what it does not read.
    """
    if not config_switch(config, "optical_flow.enabled"):
        return False
    config_switch(config, "optical_flow.save_visualizations")
    declared_interval_min(config)
    return True


def preview_resume(config: Mapping[str, Any], *, test: bool = False) -> ResumePreview:
    """How many optical-flow jobs a re-run would SKIP, and how many redo.

    Read by ``friendchip plan``. Scope comes from
    ``_resolve_of_scope`` — shared with ``run()`` and the verifier — and the
    verdict from the same ``_job_is_done`` ``_process_job`` consults, over the
    dependencies ``_job_dependencies`` resolves for both ([INV-11]). It used to
    pass only the frame range and split names here, which is the same thinness
    the run side had: a preview promising a skip while the run
    recomputes is a status record about work that has not happened yet.

    A disabled stage is reported as a note rather than as work: `optical_flow` is
    off by default, and "0 jobs to skip" would read as "nothing to do here"
    instead of "you have not turned this on".

    Args:
        config: The experiment config: the `optical_flow` section (a disabled stage
            returns a note), the position and channel selections, frame ranges, splits,
            crop/stab rectangles and `--force`.
        test: Preview the test-mode run (the highest-numbered position, the first 11
            frames, under `Optical_flow_analysis/Verifications/`) instead of the full
            one.
    """
    try:
        enabled = _of_enabled(config)
    except ValueError as exc:
        return ResumePreview(
            "optical_flow", note=f"optical_flow would refuse to run: {exc}"
        )
    if not enabled:
        return ResumePreview("optical_flow", note="optical_flow.enabled is false")
    if not source_directory(config):
        return ResumePreview("optical_flow", note="source_directory is not set")

    sc = _resolve_of_scope(config, test=test)
    refusal = _empty_scope_refusal(config, sc)
    if refusal is not None:
        return ResumePreview("optical_flow", note=refusal)
    masks_root, tiff_dir, denoised_root = sc.masks_root, sc.tiff_dir, sc.denoised_root
    pairing_mode, of_root = sc.pairing_mode, sc.of_root

    pairing_label = "paired" if pairing_mode == "paired" else "unpaired"
    skip = redo = 0
    reasons: list[str] = []
    for pos in sc.positions:
        geometry = _geometry_key(_sidecar_from_config(config, pos, tiff_dir))
        frame_range = sc.frame_ranges[pos]
        for mask_type in sc.mask_types:
            analysis_dir = f"{mask_type}_{pairing_label}"
            for channel in sc.channels:
                verdict, _why = _job_applicability(
                    masks_root=masks_root,
                    tiff_dir=tiff_dir,
                    denoised_root=denoised_root,
                    pos=pos,
                    channel=channel,
                    mask_type=mask_type,
                    frame_range=frame_range,
                    raw_pos=source_position(config, pos),
                )
                if verdict == _JOB_ABSENT:
                    # run() does no work here, so it is a skip, not a redo.
                    skip += 1
                    continue
                # The WRITER's path, with no legacy fallback, because that is the
                # directory `_process_job` checks and writes. Reading the
                # pre-2026-08-23 `…/farneback/<channel>/` here found a complete
                # legacy manifest and promised a skip the run does not honour: it
                # recomputes into the current layout. The legacy read
                # is right for CONSUMERS and wrong for predicting this
                # runner.
                data_dir = (
                    optical_flow_job_dir(
                        of_root,
                        pos,
                        analysis_dir,
                        channel,
                    )
                    / "data"
                )
                job_inputs, job_params = _job_dependencies(
                    masks_root=masks_root,
                    tiff_dir=tiff_dir,
                    denoised_root=denoised_root,
                    pos=pos,
                    channel=channel,
                    mask_type=mask_type,
                    pairing_mode=pairing_mode,
                    frame_range=frame_range,
                    geometry=geometry,
                    save_visualizations=sc.save_visualizations,
                    restore_contrast=restore_export_contrast(
                        config, tiff_dir, pos, channel
                    ),
                    raw_pos=source_position(config, pos),
                )
                decision = _job_is_done(
                    data_dir,
                    _record_params(data_dir, job_params, sc.splits_key),
                    job_inputs,
                    force=force_recompute(config),
                )
                if decision.complete:
                    skip += 1
                    continue
                redo += 1
                if len(reasons) < _PREVIEW_REASON_SAMPLE:
                    reasons.append(f"{pos}/{mask_type}/{channel}: {decision.reason}")

    return ResumePreview("optical_flow", skip=skip, redo=redo, reasons=tuple(reasons))


def verify_optical_flow_outputs(
    config: Mapping[str, Any], sc: _OfScope
) -> dict[str, Any]:
    """Check each job's ``magnitude.h5``, and that it is this run's.

    An earlier run's file would pass a check that only asks whether one exists. This
    checks the job's record against the disk and the settings
    (``manifest_contradicts_disk``), over every input in ``_job_dependencies``. A record
    for frames 1–10 therefore fails under a config that now says 1–20.

    A channel that is not at a position is skipped here as in the run
    (``_process_job``). A job without a record is older than the records and is not
    reported as out of date ([INV-21]).

    A job with complete numbers whose frame sheets or video are missing is listed under
    ``figures_not_drawn`` and does not pass. Running the stage again draws them. Figures
    that a redraw gave up on are under ``figures_given_up`` and do not fail it
    (``_figure_state``).

    Args:
        config: The experiment config (the loaded `friendchip_config.json`); the
            crop/stab rectangles and the channel applicability at each position are read
            from it.
        sc: The stage's resolved scope (`_resolve_of_scope`): the roots, positions,
            channels, mask types, pairing mode, frame ranges and split names `run()`
            used.
    """
    masks_root, tiff_dir, denoised_root = sc.masks_root, sc.tiff_dir, sc.denoised_root
    positions, channels = sc.positions, sc.channels
    found: list[str] = []
    missing: list[str] = []
    stale: list[str] = []
    figures_not_drawn: list[str] = []
    figures_given_up: list[str] = []
    not_applicable: list[str] = []
    for pos in positions:
        # The refusal run() made, from the same door ([INV-11]).
        refusal = _position_geometry_refusal(
            config,
            pos=pos,
            channels=channels,
            pairing_mode=sc.pairing_mode,
            tiff_dir=tiff_dir,
            denoised_root=denoised_root,
        )
        geometry = (
            None
            if refusal is not None
            else _geometry_key(_sidecar_from_config(config, pos, tiff_dir))
        )
        frame_range = sc.frame_ranges[pos]
        for mask_type in sc.mask_types:
            for pairing_mode in [sc.pairing_mode]:
                analysis_dir = f"{mask_type}_{'paired' if pairing_mode == 'paired' else 'unpaired'}"
                for channel in channels:
                    key = f"{pos}/{analysis_dir}/{channel}/magnitude.h5"
                    verdict, why = _job_applicability(
                        masks_root=masks_root,
                        tiff_dir=tiff_dir,
                        denoised_root=denoised_root,
                        pos=pos,
                        channel=channel,
                        mask_type=mask_type,
                        frame_range=frame_range,
                        raw_pos=source_position(config, pos),
                    )
                    if verdict == _JOB_ABSENT:
                        # run() skips it, so verify must not expect it — but it is
                        # NAMED, because "how many did nothing" is the count a
                        # success message must not hide.
                        not_applicable.append(f"{pos}/{analysis_dir}/{channel}: {why}")
                        continue
                    if verdict != _JOB_OK:
                        # run() fails these, so verify reports them, with the cause.
                        missing.append(f"{key} ({why})")
                        continue
                    if refusal is not None:
                        # run() fails this position, so a leftover h5 is not a pass.
                        missing.append(f"{key} ({refusal})")
                        continue
                    # prefer_existing: a tree written before the dead <method>
                    # level was dropped must still verify, not report missing.
                    data_dir = (
                        optical_flow_job_dir(
                            sc.of_root,
                            pos,
                            analysis_dir,
                            channel,
                            prefer_existing=True,
                        )
                        / "data"
                    )
                    h5 = data_dir / "magnitude.h5"
                    (found if h5.exists() else missing).append(key)
                    job_inputs, job_params = _job_dependencies(
                        masks_root=masks_root,
                        tiff_dir=tiff_dir,
                        denoised_root=denoised_root,
                        pos=pos,
                        channel=channel,
                        mask_type=mask_type,
                        pairing_mode=pairing_mode,
                        frame_range=frame_range,
                        geometry=geometry,
                        save_visualizations=sc.save_visualizations,
                        restore_contrast=restore_export_contrast(
                            config, tiff_dir, pos, channel
                        ),
                        raw_pos=source_position(config, pos),
                    )
                    reason = manifest_contradicts_disk(
                        data_dir,
                        inputs=job_inputs,
                        params=_record_params(data_dir, job_params, sc.splits_key),
                        check_inputs=bool(job_inputs),
                    )
                    if reason:
                        stale.append(f"{key}: {reason}")
                        continue
                    figures = _figure_state(data_dir, sc.save_visualizations)
                    if figures.owed:
                        # Numbers complete, a sheet or the video not drawn: a
                        # plain re-run redraws them, so this is not a pass.
                        figures_not_drawn.append(
                            f"{pos}/{analysis_dir}/{channel}: {figures.owed}"
                        )
                    elif figures.given_up:
                        # A redraw lost them too: named, and no longer owed.
                        figures_given_up.append(
                            f"{pos}/{analysis_dir}/{channel}: {figures.given_up}"
                        )
    # Zero applicable jobs over a requested scope is not a pass. An enabled stage
    # asked for N positions and finding nothing to check for any of them is the
    # vacuous success [INV-21] is about — the disabled case is answered by the
    # caller, before any of this runs.
    # A scope the run refuses is never a pass ([INV-11]): with no channel or no
    # position the loops above check nothing.
    scope_error = _empty_scope_refusal(config, sc)
    if scope_error is None and not found and not missing:
        scope_error = (
            f"no optical-flow job applies to any of the {len(positions)} requested "
            f"position(s) — every configured channel is absent there"
        )
    return {
        "found": found,
        "missing": missing,
        "stale_jobs": stale,
        "figures_not_drawn": figures_not_drawn,
        "figures_given_up": figures_given_up,
        "not_applicable": not_applicable,
        "complete": (
            len(missing) == 0
            and not stale
            and not figures_not_drawn
            and scope_error is None
        ),
        **({"error": scope_error} if scope_error else {}),
    }


def verify_outputs(config: Mapping[str, Any], *, test: bool = False) -> dict[str, Any]:
    """The one door for this stage's verification — used by the registry AND by
    ``run()``, so the two cannot answer differently ([INV-11]).

    Args:
        config: The experiment config (the loaded `friendchip_config.json`); with
            `optical_flow.enabled` false the check returns complete with a note.
        test: Check what a `test=True` run writes (under
            `Optical_flow_analysis/Verifications/`) instead of the full run's outputs.
            The scope is `run()`'s own ([INV-11]).
    """
    # The experiment root lives under `experiment.`/`paths.`, not a bare
    # `config.get("source_directory")` — that returns "" and every verified path
    # goes RELATIVE to cwd (same class as the [INV-02] guard).
    try:
        enabled = _of_enabled(config)
    except ValueError as exc:  # run() refuses it too
        return {
            "found": [],
            "missing": [],
            "stale_jobs": [],
            "not_applicable": [],
            "figures_not_drawn": [],
            "figures_given_up": [],
            "complete": False,
            "error": str(exc),
        }
    if not enabled:
        # Deliberately complete: the stage does nothing when it is off, so
        # reporting it incomplete would make a disabled analysis look broken.
        return {
            "found": [],
            "missing": [],
            "stale_jobs": [],
            "not_applicable": [],
            "figures_not_drawn": [],
            "figures_given_up": [],
            "complete": True,
            "note": "optical_flow.enabled is false",
        }
    return verify_optical_flow_outputs(config, _resolve_of_scope(config, test=test))


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def run(
    config: Mapping[str, Any],
    *,
    test: bool = False,
    progress_callback: ProgressCallback | None = None,
) -> StageResult:
    """Farneback optical flow per position, mask type and channel (HDF5 output).

    Args:
        config: The experiment config: the `optical_flow` section (a disabled stage
            returns rc=0 with a note), the position and channel selections, frame
            ranges, splits and crop/stab rectangles.
        test: Test mode (`--test`): the highest-numbered position and the first 11
            frames, without visualisations, under
            `Optical_flow_analysis/Verifications/`.
        progress_callback: Called with each progress message (one string) on the driver;
            `None` sends them to the log at INFO instead.
    """
    t_start = time.monotonic()
    try:
        enabled = _of_enabled(config)
    except ValueError as exc:
        return StageResult("optical_flow", 1, str(exc))
    if not enabled:
        return disabled_result(
            "optical_flow",
            "Optical flow is disabled (optical_flow.enabled = false). "
            "Enable it in the config to run this analysis.",
        )

    if not source_directory(config):
        return StageResult("optical_flow", 1, "paths.source_directory is not set")
    if not _resolve_positions(config):
        return StageResult(
            "optical_flow", 1, "No positions selected (positions.selected)"
        )
    # [INV-11] the one scope, shared with verify_outputs and preview_resume.
    sc = _resolve_of_scope(config, test=test)
    if not sc.source_dir.is_dir():
        return StageResult(
            "optical_flow", 1, f"Source directory not found: {sc.source_dir}"
        )
    refusal = _empty_scope_refusal(config, sc)
    if refusal is not None:
        return StageResult("optical_flow", 1, refusal)
    if not sc.masks_root.is_dir():
        return StageResult(
            "optical_flow", 1, f"Segmentation_masks not found: {sc.masks_root}"
        )
    if sc.denoised_missing:
        logger.warning(
            "no denoised set for method %r (optical_flow.denoised_method) — falling back to raw TIFFs",
            sc.denoised_missing,
        )
    positions, channels, mask_types = sc.positions, sc.channels, sc.mask_types
    pairing_mode, masks_root, tiff_dir = sc.pairing_mode, sc.masks_root, sc.tiff_dir
    if test:
        logger.info(
            "Test mode: position=%s, frame_range=%s",
            positions[0],
            sc.frame_ranges[positions[0]],
        )

    logger.info(
        "Optical flow: %d position(s), %d channel(s), mask_types=%s, method=%s, pairing=%s",
        len(positions),
        len(channels),
        mask_types,
        OPTICAL_FLOW_METHOD,
        pairing_mode,
    )
    _emit(
        progress_callback,
        f"Optical flow: {len(positions)} position(s) × {len(channels)} channel(s)",
    )
    # Each chamber's back wall, measured and recorded before the depth axes are
    # drawn; an undecidable orientation simply has no depth panels.
    if not test:
        measure_back_walls(config, positions)
    anchors = {p: a for p in positions if (a := chamber_anchor(config, p)) is not None}
    px_um = _resolve_pixel_size_um(config, channels[0] if channels else "")

    # Build job list
    jobs: list[tuple[str, str, str, str, dict[str, Any]]] = []
    refused: dict[str, str] = {}
    for pos in positions:
        refusal = _position_geometry_refusal(
            config,
            pos=pos,
            channels=channels,
            pairing_mode=pairing_mode,
            tiff_dir=tiff_dir,
            denoised_root=sc.denoised_root,
        )
        if refusal is not None:
            # Fail THAT position by name; its siblings proceed.
            refused[pos] = refusal
            logger.error("%s", refusal)
            continue
        # Crop/stab come from config ([INV-05] retired the crop sidecar), so the
        # flow image matches the cropped masks segmentation produced. Building it
        # per position keeps the worker pure (the resolved sidecar travels in the
        # job tuple).
        sidecar = _sidecar_from_config(config, pos, tiff_dir)
        for mask_type in mask_types:
            for channel in channels:
                jobs.append((pos, channel, mask_type, pairing_mode, sidecar))

    failed: list[str] = []
    skipped: list[str] = []
    for pos in refused:
        for mask_type in mask_types:
            for channel in channels:
                verdict, _why = _job_applicability(
                    masks_root=masks_root,
                    tiff_dir=tiff_dir,
                    denoised_root=sc.denoised_root,
                    pos=pos,
                    channel=channel,
                    mask_type=mask_type,
                    frame_range=sc.frame_ranges[pos],
                    raw_pos=source_position(config, pos),
                )
                (skipped if verdict == _JOB_ABSENT else failed).append(
                    f"{pos}/{channel}/{mask_type}"
                )

    # Each (pos, channel, mask_type, pairing) job is independent; the
    # worker is pure (returns (label, ok)) and pyplot-free, so the default native
    # backend gives true multi-process speedup with crash isolation. Per-job
    # completion is reported on the main thread via on_result.
    def _collect(
        job: tuple[str, str, str, str, dict[str, Any]], result: tuple[str, str]
    ) -> None:
        label, status = result
        if status == "ok":
            _emit(progress_callback, f"Done: {label}")
        elif status == "skipped":
            skipped.append(label)
        else:
            failed.append(label)

    _, exec_failures = run_jobs_parallel(
        jobs,
        partial(
            _optical_flow_job,
            gpu_encode=_gpu_encode_setting(config),
            # The diagnostic sheet draws the chamber opening and the flux line
            # growth_of integrates across, so the movie and the number refer to the
            # same geometry. Unresolved orientation simply omits the depth panels.
            orientations={p: a.opening_side for p, a in anchors.items()},
            px_um=px_um,
            # Depth axes read from the TRUE opening, as every depth does (N4).
            chamber_depth_um=_chamber_depth_um(config),
            # Each crop's run past the back wall, in µm.
            back_buffers_um={
                p: a.back_buffer_px * float(px_um or 0.0) for p, a in anchors.items()
            },
            dt_min=declared_interval_min(config),
            # growth_of's settings, from which the one geometry door draws the line
            # exactly where growth_of measures.
            flux_config={"growth_of": dict(_section(config, "growth_of"))},
            # (pos, channel) pairs whose TIFFs are a raw export.
            restore_contrast=frozenset(
                (p, c)
                for p in positions
                for c in channels
                if restore_export_contrast(config, tiff_dir, p, c)
            ),
            # Each position's source image, for its raw frames.
            raw_positions={p: source_position(config, p) for p in positions},
            masks_root=masks_root,
            tiff_dir=tiff_dir,
            of_root=sc.of_root,
            frame_ranges=sc.frame_ranges,
            denoised_root=sc.denoised_root,
            save_visualizations=sc.save_visualizations,
            splits=sc.splits_key,
            force=force_recompute(config),
        ),
        config=config,
        ram_per_job_bytes=_DEFAULT_RAM_PER_JOB_BYTES,
        on_result=_collect,
        progress_callback=progress_callback,
    )
    for job, exc in exec_failures:
        pos, channel, mask_type, _pm, _sidecar = job
        label = f"{pos}/{channel}/{mask_type}"
        logger.error("Error in %s: %s", label, exc)
        failed.append(label)

    gc.collect()
    elapsed = time.monotonic() - t_start

    # The one door, so run and `friendchip verify` cannot disagree ([INV-11]).
    verification = verify_outputs(config, test=test)

    if failed:
        msg = f"Optical flow failed for: {', '.join(failed)}"
        if skipped:
            msg += f" ({len(skipped)} channel(s) not present, skipped)"
        logger.warning(msg)
        return StageResult(
            "optical_flow",
            1,
            msg,
            details={
                "failed": failed,
                "skipped": skipped,
                "elapsed_s": round(elapsed, 1),
                **verification,
            },
        )

    msg = (
        f"Optical flow complete in {elapsed:.1f}s — "
        f"{len(verification['found'])} output(s) written"
    )
    if skipped:
        # Named, not silent: a channel absent for some positions is a legitimate
        # experiment shape, but "how many did nothing" is exactly the count a
        # success message must not hide.
        msg += f", {len(skipped)} channel(s) not present (skipped)"
        logger.info("Skipped (channel not present): %s", ", ".join(sorted(skipped)))
    if verification.get("error"):
        msg += f" — {verification['error']}"
    if verification["missing"]:
        msg += f", {len(verification['missing'])} missing"
    if verification.get("figures_not_drawn"):
        msg += (
            f", {len(verification['figures_not_drawn'])} job(s) with figures not "
            "drawn (frame sheets, the video or a run-level summary; a plain re-run "
            "redraws them)"
        )
    if verification.get("figures_given_up"):
        msg += (
            f", {len(verification['figures_given_up'])} job(s) whose figures a "
            "redraw could not draw either (not retried; --force does)"
        )
    logger.info(msg)
    return StageResult(
        "optical_flow",
        0,
        msg,
        details={"elapsed_s": round(elapsed, 1), **verification},
    )
