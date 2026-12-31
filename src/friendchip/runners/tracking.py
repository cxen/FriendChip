"""Tracking runner: links each frame's cell masks into tracks with STRACK, per split.

Builds on the ideas of STrack (Todorov, Miguel Trabajo and van der Meer 2023, mSphere
8(2):e00658-22, doi:10.1128/msphere.00658-22, whose Text S1 gives the algorithm's
pseudocode, CC BY 4.0) and the Image Analysis Applet (A. Vaidyanathan): assigning
cells between frames by mask overlap, centroid distance and orientation, with division
calls, a momentum term and GPU arrays. Written for FriendChip from a behaviour
specification; see THIRD_PARTY_NOTICES.
"""

from __future__ import annotations

import contextlib
import ctypes
import gc
import importlib
import importlib.util
import json
import logging
import math
import os
import platform
import sys
import time
from collections.abc import Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np

from friendchip.config.adapters import source_directory
from friendchip.io.splits import (
    LAYOUT_KEY,
    PER_SPLIT_TRACKING_NOTE,
    SPAN_KEY,
    TRACKING_MANIFEST_NAME,
    VERIFICATIONS_DIR_NAME,
    WHOLE_MOVIE_LAYOUT,
    tracked_layout,
    tracked_per_split,
    tracked_span,
    tracking_split_dir_name,
)
from friendchip.runners._helpers import (
    FORCED_REASON,
    PACK_STEP_TABLE_COLUMNS,
    PACKTRACK_LINKING,
    SEGMENTATION_DIR_NAME,
    TRACKING_BUDGET,
    TRACKING_OUTPUT_DIR,
    ConfigRefusedError,
    GpuExecutionPlan,
    PackCells,
    ProgressCallback,
    ResumeDecision,
    _apply_worker_caps,
    _as_exported,
    _compute_global_range,
    _emit,
    _find_phase_channel_dir,
    _frame_number_strict,
    _load_image,
    _n_workers,
    _now_utc,
    _plan_gpu_execution,
    _position_frame_shape,
    _prepare_image,
    _resolve_backend,
    _resolve_channels,
    _resolve_frame_range_for_position,
    _resolve_positions,
    _resolve_split_ranges,
    _section,
    _sidecar_from_config,
    _test_reduce_positions,
    _tiff_root,
    config_choice,
    config_switch,
    crop_mask_shape_refusal,
    crop_stab_geometry_refusal,
    fingerprint_inputs,
    fingerprint_params,
    force_recompute,
    image_motion,
    inputs_fingerprint_matches,
    link_frame_pair,
    log_resume_decision,
    raw_tiffs_refusal,
    report_job_progress,
    resolve_channel_scope,
    restore_export_contrast,
    run_jobs_parallel,
    save_csv_atomic,
    save_json_atomic,
    source_position,
    split_skipped_channels,
)
from friendchip.stages.base import ResumePreview, StageResult

logger = logging.getLogger("friendchip.tracking")

TEST_FRAME_COUNT = 10
SPLIT_EXCLUDE_DIRS = frozenset({"masks", "midap_tracking"})

# Compute budget (GPU/RAM per-job constants) lives in _helpers.TRACKING_BUDGET —
# the single calibration table shared with segmentation; _plan_gpu_execution uses it.

#: ``tracking.method``: the image's own motion instead of STRACK.
PACKTRACK_METHOD = "packtrack"


def _by_packtrack(options: Mapping[str, Any]) -> bool:
    """Whether resolved tracking options name PackTrack; STRACK when they name none."""
    return "method" in options and options["method"] == PACKTRACK_METHOD


_TRACKING_OPTION_DEFAULTS: dict[str, object] = {
    "method": "packtrack",
    # A REQUEST, not a detection: run() ANDs it with the CuPy probe, so False
    # forces the CPU path on a box that has a GPU. The paths are NOT
    # device-independent: the GPU uses float32 + cuCIM, the CPU float64 +
    # scikit-image, so compare each device with its own baseline (one link in
    # 5.9 M differs over the parity workspace, from an exact orientation tie the
    # two libraries sign oppositely). Before it
    # was read here the key was consulted by _process_tp and copied out of the
    # config by nothing, so `"use_gpu": false` was silently ignored.
    "use_gpu": True,
    "use_momentum": True,
    "momentum_weight": 0.5,
    # A second daughter completes a division only when the two daughters' areas
    # sum to [lo, hi] x the mother's. None = the angle rule alone (STRACK as
    # shipped; Applet parity). Measured 2026-09-02 on a co-culture experiment of 2026-08-27: 50% of the
    # angle rule's "daughters" were >0.8 of the mother's area — a renamed cell,
    # not a division — which is where STRACK's 13% recall loss on unambiguous
    # continuations came from. Read by _process_tp; part of the
    # resume hash because it moves assignments.
    "division_area_band": [0.7, 1.3],
}

# ---------------------------------------------------------------------------
# CuPy / CUDA lazy state
# ---------------------------------------------------------------------------

_cp: Any | None = None
_scatter_add: Any | None = None
_cupy_import_attempted = False
_cupy_disabled_reason: str | None = None
_cuda_env_prepared = False
_cuda_runtime_loaded = False


#: Does a re-run of this stage SKIP work that is already complete? Read by
#: ``friendchip plan``; declared, not inferred by symbol grep. Kept honest
#: by a rule in the maintainers' test suite.
RESUMES_WORK = True

#: How many redo reasons ``preview_resume`` returns. A summary line, not a log —
#: naming every split of a 20-position experiment would bury the count it exists
#: to deliver.
_PREVIEW_REASON_SAMPLE = 3


def _prepend_env_path(var_name: str, new_path: str) -> None:
    current = os.environ.get(var_name, "")
    parts = current.split(":") if current else []
    if new_path in parts:
        return
    os.environ[var_name] = f"{new_path}:{current}" if current else new_path


def _prepare_cuda_toolkit_env() -> None:
    global _cuda_env_prepared, _cuda_runtime_loaded
    if _cuda_env_prepared:
        return
    if platform.system().lower() != "linux":
        _cuda_env_prepared = True
        return

    cuda_env_present = bool(os.environ.get("CUDA_PATH") or os.environ.get("CUDA_HOME"))
    targets_dir = Path(sys.prefix) / "targets" / "x86_64-linux"
    include_file = targets_dir / "include" / "cuda_fp16.h"
    if include_file.exists():
        toolkit_path = str(targets_dir)
        if not cuda_env_present:
            os.environ.setdefault("CUDA_PATH", toolkit_path)
            os.environ.setdefault("CUDA_HOME", toolkit_path)
            os.environ.setdefault("CUPY_CUDA_PATH", toolkit_path)
        nvcc = targets_dir / "bin" / "nvcc"
        if nvcc.exists():
            os.environ.setdefault("CUDACXX", str(nvcc))
        bin_dir = targets_dir / "bin"
        if bin_dir.exists():
            _prepend_env_path("PATH", str(bin_dir))

    # The NVIDIA pip wheels ship the toolkit under a CUDA-major namespace
    # (`nvidia.cu12` for the cu12x wheels, `nvidia.cu13` for cu13x). Probe both so
    # the same code works whichever CUDA line the env was solved against.
    cu_spec = None
    for _cu_ns in ("nvidia.cu12", "nvidia.cu13"):
        try:
            _spec = importlib.util.find_spec(_cu_ns)
        except (ModuleNotFoundError, ValueError):
            _spec = None
        if _spec and _spec.submodule_search_locations:
            cu_spec = _spec
            break
    if cu_spec and cu_spec.submodule_search_locations:
        lib_dir = Path(cu_spec.submodule_search_locations[0]) / "lib"
        if lib_dir.exists():
            _prepend_env_path("LD_LIBRARY_PATH", str(lib_dir))

    if not _cuda_runtime_loaded:
        search_roots: list[Path] = [Path(sys.prefix) / "lib", targets_dir / "lib"]
        if cu_spec and cu_spec.submodule_search_locations:
            search_roots.append(Path(cu_spec.submodule_search_locations[0]) / "lib")
        rtld_global = getattr(ctypes, "RTLD_GLOBAL", 0)
        # Do NOT preload libnvrtc: eagerly loading it with RTLD_GLOBAL breaks nvrtc's
        # own lookup of libnvrtc-builtins at JIT time ("failed to open
        # libnvrtc-builtins.so.<major>.<minor>"), disabling the GPU path. Only
        # libcudart is safe to preload; glob the SONAME to stay CUDA-major-agnostic.
        for root in search_roots:
            if not root.exists():
                continue
            candidates = sorted(root.glob("libcudart.so.*"))
            for candidate in candidates:
                try:
                    ctypes.CDLL(str(candidate), mode=rtld_global)
                    _cuda_runtime_loaded = True
                except OSError as exc:
                    logger.debug("Failed to preload %s: %s", candidate, exc)
                if _cuda_runtime_loaded:
                    break
            if _cuda_runtime_loaded:
                break

    _cuda_env_prepared = True


def _disable_cupy(reason: str) -> None:
    global _cp, _scatter_add, _cupy_disabled_reason
    if _cupy_disabled_reason:
        return
    _cp = None
    _scatter_add = None
    _cupy_disabled_reason = reason
    logger.warning("Disabling CuPy path: %s", reason)


def _ensure_cupy() -> bool:
    global _cp, _scatter_add, _cupy_import_attempted, _cupy_disabled_reason
    _prepare_cuda_toolkit_env()
    if _cupy_disabled_reason:
        return False
    if _cp is not None and _scatter_add is not None:
        return True
    if _cupy_import_attempted:
        return False
    _cupy_import_attempted = True

    try:
        cp_module = importlib.import_module("cupy")
    except ModuleNotFoundError:
        logger.info("CuPy not available — tracking will run on CPU")
        return False
    except Exception as exc:  # noqa: BLE001 - besteffort
        logger.info("CuPy import failed (%s) — tracking will run on CPU", exc)
        return False

    def _set_backend(scatter_fn: Any, message: str) -> bool:
        if scatter_fn is None:
            return False
        global _cp, _scatter_add
        _cp = cp_module
        _scatter_add = scatter_fn
        logger.info(message)
        return True

    for mod_path, attr in (
        ("cupyx.scatter_add", "scatter_add"),
        ("cupyx", "scatter_add"),
        ("cupy._scatter_", "scatter_add"),
    ):
        try:
            m = importlib.import_module(mod_path)
            if _set_backend(
                getattr(m, attr, None), "CuPy detected – GPU tracking enabled"
            ):
                return True
        except Exception as exc:  # noqa: BLE001 — backend probe; any failure → next
            logger.debug("scatter_add probe %s.%s failed: %s", mod_path, attr, exc)

    logger.info("CuPy available but scatter_add not found — tracking will run on CPU")
    return False


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


#: The split folder name. Defined in `io.splits` so the config check
#: (`split_name_collisions`) tests the folder a name really gets.
_sanitize_split_dir = tracking_split_dir_name


# ---------------------------------------------------------------------------
# Core tracking math
# ---------------------------------------------------------------------------


def _working_float(xp: Any) -> Any:
    """The float dtype a namespace computes in: float64 for NumPy, else float32.

    Keyed on identity, so anything that is not NumPy itself is treated as the
    device namespace. GPU tables print float32 values and CPU tables float64
    values; that split is preserved behaviour, not a choice made here.
    """
    return np.float64 if xp is np else xp.float32


def _require_namespace(xp: Any) -> Any:
    """Refuse a disabled device namespace with a message (never an ``assert``)."""
    if xp is None:
        raise RuntimeError(
            "array namespace is None: the CuPy path is disabled or was never enabled"
        )
    return xp


def _geometry_triple(
    label_values: Any, row_mean: Any, col_mean: Any, radians: Any
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Shape per-cell columns (host arrays) into the ``(xy, ids, angle)`` triple.

    ``xy`` is float32 with x = column mean and y = row mean; the means are the
    library's float64 values rounded once to float32. ``angle`` is the
    orientation in degrees: float64 radians times float64 ``180/pi`` (what
    ``np.degrees`` does), then rounded to float32. Shared by both geometry
    primitives so their tails cannot drift apart.
    """
    count = len(label_values)
    xy = np.empty((count, 2), dtype=np.float32)
    xy[:, 0] = np.asarray(col_mean, dtype=np.float64).astype(np.float32)
    xy[:, 1] = np.asarray(row_mean, dtype=np.float64).astype(np.float32)
    ids = np.asarray(label_values).astype(np.int32)
    angle = np.degrees(np.asarray(radians, dtype=np.float64)).astype(np.float32)
    return xy, ids, angle


def _cell_geometry(
    label_image: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Centroid and orientation of every cell in a host label image (scikit-image).

    Returns ``(xy, ids, angle)``: ``xy`` float32 (k, 2) as (x = column,
    y = row), ``ids`` int32 (k,) holding the label values present, in ascending
    order, ``angle`` float32 (k,) in degrees within [-90, 90], measured from the
    row axis. An image without cells gives shapes (0, 2), (0,), (0,).

    This is the host door: the CPU path, timepoint 0, the all-new-tracks branch
    and the GPU warm-up all use it, and the device primitive falls back to it.
    A square or round cell (equal row and column variance) gets scikit-image's
    tie value, -45 degrees; the device library answers +45 there, and both are
    kept as they are.
    """
    from skimage.measure import regionprops_table  # type: ignore[import-untyped]

    columns = regionprops_table(
        label_image, properties=("label", "centroid", "orientation")
    )
    return _geometry_triple(
        columns["label"],
        columns["centroid-0"],
        columns["centroid-1"],
        columns["orientation"],
    )


#: cuCIM's ``regionprops_table``, imported on the first device-geometry call.
_cucim_regionprops: Any = None


def _cell_geometry_on_device(
    device_label_image: Any,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """``_cell_geometry`` for a CuPy label image already on the device (cuCIM).

    Same host triple and conventions as ``_cell_geometry``, but the values are
    cuCIM's, which differ from scikit-image's in the low bits of near-round
    cells and in the sign of the degenerate +/-45 tie. Measured: about
    119.6 ms per frame on the host against 2.3 ms here. cuCIM reports a row for
    every label value from 1 to the largest; rows of values with no pixels are
    dropped. Raises on any failure (cuCIM missing, CUDA error, CuPy disabled);
    the caller redoes the frame on the host.
    """
    global _cucim_regionprops
    xp = _require_namespace(_cp)
    if _cucim_regionprops is None:
        from cucim.skimage.measure import (  # ty: ignore[import-not-found]
            regionprops_table as cucim_regionprops_table,
        )

        _cucim_regionprops = cucim_regionprops_table
    columns = _cucim_regionprops(
        device_label_image, properties=("label", "area", "centroid", "orientation")
    )
    host = {name: xp.asnumpy(values) for name, values in columns.items()}
    present = host["area"] > 0
    return _geometry_triple(
        host["label"][present],
        host["centroid-0"][present],
        host["centroid-1"][present],
        host["orientation"][present],
    )


def _label_pair_counts(
    mother_frame: Any,
    daughter_frame: Any,
    *,
    xp: Any,
    mother_flat: Any = None,
    daughter_flat: Any = None,
) -> tuple[Any, Any]:
    """Count the pixels of every (mother label, daughter label) pair of two frames.

    Returns ``(counts, daughter_flat)`` in ``xp``. ``counts`` is int32 with shape
    (max mother label + 1, max daughter label + 1), indexed by label VALUE:
    ``counts[a, b]`` is the number of pixels labelled ``a`` in the mother frame
    and ``b`` in the daughter frame. Row and column 0 count background, so the
    table sums to the pixel count and its column sums are daughter areas. An
    absent label gives an all-zero row or column.

    ``mother_flat`` / ``daughter_flat`` are already-uploaded flattened int32
    frames; a frame given that way is not uploaded again. The flattened int32
    daughter frame used is returned for ``_daughter_coverage_percent``.
    Negative pixel values or frames of unequal shape raise ``ValueError``.
    """
    xp = _require_namespace(xp)
    mother_shape = tuple(np.shape(mother_frame))
    daughter_shape = tuple(np.shape(daughter_frame))
    if mother_shape != daughter_shape:
        raise ValueError(
            f"mother frame shape {mother_shape} != daughter frame shape "
            f"{daughter_shape}"
        )
    if mother_flat is None:
        mother_flat = xp.asarray(mother_frame, dtype=xp.int32).ravel()
    if daughter_flat is None:
        daughter_flat = xp.asarray(daughter_frame, dtype=xp.int32).ravel()
    if mother_flat.size != daughter_flat.size:
        raise ValueError(
            f"mother frame has {mother_flat.size} pixels, daughter frame "
            f"{daughter_flat.size}"
        )

    def _largest_label(flat: Any, which: str) -> int:
        if flat.size == 0:
            return 0
        if int(flat.min()) < 0:
            raise ValueError(f"{which} frame holds a negative label value")
        return int(flat.max())

    n_mother = _largest_label(mother_flat, "mother") + 1
    n_daughter = _largest_label(daughter_flat, "daughter") + 1
    mother_index = mother_flat.astype(xp.int64)
    pair_index = mother_index * n_daughter + daughter_flat.astype(xp.int64)
    counts = xp.bincount(pair_index, minlength=n_mother * n_daughter)
    counts = counts.astype(xp.int32).reshape(n_mother, n_daughter)
    return counts, daughter_flat


def _daughter_coverage_percent(counts: Any, daughter_flat: Any, *, xp: Any) -> Any:
    """Percentage of each daughter's pixels that lie on each mother label.

    ``counts`` is ``_label_pair_counts``'s table; ``daughter_flat`` the
    flattened daughter frame it was built from, whose bincount gives the
    daughter areas. Returns shape (max mother label, max daughter label) with
    the background row and column removed: entry ``[a - 1, b - 1]`` is mother
    label ``a`` against daughter label ``b``. Computed in the namespace's
    working float, in this order: count / daughter size, rounded, then x 100,
    rounded. A daughter wholly inside one mother gives exactly 100. Columns of
    label values absent from the daughter frame hold 0 (no 0/0, no warning); callers
    never read them.
    """
    xp = _require_namespace(xp)
    work = _working_float(xp)
    n_daughter = counts.shape[1]
    areas = xp.bincount(daughter_flat, minlength=n_daughter)
    if areas.shape[0] != n_daughter:
        raise ValueError(
            f"daughter frame holds label {areas.shape[0] - 1}, beyond the "
            f"table's {n_daughter - 1}"
        )
    areas = areas[1:]
    divisor = xp.where(areas == 0, 1, areas).astype(work)
    share = counts[1:, 1:].astype(work) / divisor[None, :]
    return share * work(100)


def _centroid_distances(a: Any, b: Any, *, xp: Any) -> Any:
    """Euclidean distance between every centroid of ``a`` and every one of ``b``.

    ``a`` is (m, 2), ``b`` is (n, 2), both (x, y), host or ``xp`` arrays.
    Returns (m, n) in ``xp``'s working float, rows in ``a``'s order and columns
    in ``b``'s. Pinned order: dx and dy, each squared and rounded, x-term added
    first, then a correctly rounded square root (no ``hypot``, no expanded
    form); in float64 this equals ``scipy.spatial.distance.cdist`` bit for bit.
    """
    xp = _require_namespace(xp)
    work = _working_float(xp)
    n_rows = int(np.shape(a)[0])
    n_cols = int(np.shape(b)[0])
    if n_rows == 0 or n_cols == 0:
        return xp.zeros((n_rows, n_cols), dtype=work)
    left = xp.asarray(a, dtype=work)
    right = xp.asarray(b, dtype=work)
    dx = left[:, 0][:, None] - right[:, 0][None, :]
    dy = left[:, 1][:, None] - right[:, 1][None, :]
    dx_sq = dx * dx
    dy_sq = dy * dy
    return xp.sqrt(dx_sq + dy_sq)


#: Columns of the previous timepoint's table the motion prior reads.
_PRIOR_COLUMNS = (
    "Mask_nb",
    "Centroid_x",
    "Centroid_y",
    "Centroid_x_mother",
    "Centroid_y_mother",
)


def _apply_motion_prior(
    distances: np.ndarray,
    coverage: np.ndarray,
    daughter_xy: np.ndarray,
    mother_ids: np.ndarray,
    previous: Any,
    *,
    weight: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Pull each moving mother towards the daughters ahead of it.

    ``distances`` and ``coverage`` (percent) are (mothers x daughters), in rank order.
    ``previous`` is the previous timepoint's table.

    A mother is moving when the first row of its label in ``previous`` records a
    displacement from its own mother of at least 1 px. The alignment is the cosine
    between that heading and the line to a daughter. The distance is multiplied by
    ``1 - s * alignment`` where the alignment is above 0.6, and the coverage by
    ``1 + 1.2 * s * alignment`` where it is above 0.4.

    The strength ``s`` is ``weight / 10`` within an ulp, whatever the speed; keep its
    arithmetic exactly so. The pair arithmetic is float32, one rounding per
    step.

    Returns the two input objects themselves when nothing can move, otherwise two new
    float32 arrays, even at ``weight=0``. The inputs are never written to.
    """
    if previous is None or len(previous) == 0:
        return distances, coverage
    n_mothers, n_daughters = len(mother_ids), len(daughter_xy)
    if n_mothers == 0 or n_daughters == 0:
        return distances, coverage
    expected = (n_mothers, n_daughters)
    if np.shape(distances) != np.shape(coverage) or np.shape(distances) != expected:
        raise ValueError(
            f"motion prior: distances {np.shape(distances)} and coverage "
            f"{np.shape(coverage)} must both be (mothers, daughters) = {expected}"
        )
    if np.ndim(daughter_xy) != 2 or np.shape(daughter_xy)[1] != 2:
        raise ValueError(
            f"motion prior: daughter_xy is {np.shape(daughter_xy)}, not (n, 2)"
        )

    recorded = previous[list(_PRIOR_COLUMNS)]
    labels = recorded["Mask_nb"].to_numpy().astype(np.int64)
    unique_labels, first_row = np.unique(labels, return_index=True)
    wanted = np.asarray(mother_ids).astype(np.int64)
    slot = np.searchsorted(unique_labels, wanted)
    slot = np.minimum(slot, unique_labels.size - 1)
    found = unique_labels[slot] == wanted
    rows = first_row[slot]

    def recorded_at(name: str) -> np.ndarray:
        return recorded[name].to_numpy(dtype=np.float64)[rows]

    own_x, own_y = recorded_at("Centroid_x"), recorded_at("Centroid_y")
    step_x = np.where(found, own_x - recorded_at("Centroid_x_mother"), np.nan)
    step_y = np.where(found, own_y - recorded_at("Centroid_y_mother"), np.nan)
    speed = np.hypot(step_x, step_y)
    finite = np.isfinite(speed)
    moving = finite & (np.where(finite, speed, 0.0) >= 1.0)
    if not moving.any():
        return distances, coverage

    head_x = np.divide(step_x, speed, out=np.zeros(n_mothers), where=moving)
    head_y = np.divide(step_y, speed, out=np.zeros(n_mothers), where=moving)
    head_x, head_y = head_x.astype(np.float32), head_y.astype(np.float32)
    origin_x = np.where(moving, own_x, 0.0).astype(np.float32)
    origin_y = np.where(moving, own_y, 0.0).astype(np.float32)

    points = np.asarray(daughter_xy, dtype=np.float32)
    ray_x = points[None, :, 0] - origin_x[:, None]
    ray_y = points[None, :, 1] - origin_y[:, None]
    ray_length = np.sqrt(ray_x * ray_x + ray_y * ray_y)
    reaches = ray_length > 0
    unit_x = np.divide(ray_x, ray_length, out=np.zeros_like(ray_x), where=reaches)
    unit_y = np.divide(ray_y, ray_length, out=np.zeros_like(ray_y), where=reaches)
    alignment = unit_x * head_x[:, None] + unit_y * head_y[:, None]

    heading_length = np.sqrt(head_x * head_x + head_y * head_y)
    strength = np.minimum(heading_length / np.float32(10), np.float32(1))
    strength = strength * np.float32(weight)

    one = np.float32(1)
    pull = np.where(
        alignment > np.float32(0.6), one - strength[:, None] * alignment, one
    )
    boost_strength = np.float32(1.2) * strength
    boost = np.where(
        alignment > np.float32(0.4), one + boost_strength[:, None] * alignment, one
    )
    return (
        np.asarray(distances).astype(np.float32) * pull,
        np.asarray(coverage).astype(np.float32) * boost,
    )


def _warmup_gpu_kernels() -> bool:
    """Compile the CuPy kernels once, on the main thread, before the worker pool starts.

    CuPy compiles a kernel on its first use, once per dtype signature. This function
    runs the hot path's kernels with the hot path's dtypes, so that no two workers
    compile at the same time: label-pair counts, daughter coverage, centroid distances,
    the ``ix_`` gather and the copy to the host.

    Returns True when they all ran. If one fails, CuPy is disabled and the function
    returns False. The whole run then uses the CPU from the start, instead of switching
    partway. It also returns False when CuPy is absent.

    Two steps are not warmed. Momentum runs in numpy on both paths. The hot
    path's cuCIM centroids fall back to scikit-image per frame and need no warm-up to
    fail safely.
    """
    if _cp is None or _scatter_add is None:
        return False

    xp = _cp
    try:
        # Two tiny 2-cell label frames exercise every hot-path kernel, with the
        # hot path's dtypes (int32 frames, float32 coverage and distances).
        mother_frame = np.array(
            [[1, 1, 0, 0], [1, 1, 0, 0], [0, 0, 2, 2], [0, 0, 2, 2]], dtype=np.int32
        )
        daughter_frame = np.array(
            [[1, 1, 0, 0], [0, 1, 0, 0], [0, 0, 2, 2], [0, 0, 0, 2]], dtype=np.int32
        )
        mother_xy, _, _ = _cell_geometry(mother_frame)
        daughter_xy, _, _ = _cell_geometry(daughter_frame)

        pair_counts, uploaded_daughter = _label_pair_counts(
            mother_frame, daughter_frame, xp=xp
        )
        coverage = _daughter_coverage_percent(pair_counts, uploaded_daughter, xp=xp)
        distances = _centroid_distances(mother_xy, daughter_xy, xp=xp)

        # Exercise the ix_ advanced-index gather used in the real hot path.
        idx = xp.array([0, 1], dtype=xp.intp)
        coverage = coverage[xp.ix_(idx, idx)]
        distances = distances[xp.ix_(idx, idx)]

        _ = xp.asnumpy(distances)
        _ = xp.asnumpy(coverage)
        xp.cuda.Stream.null.synchronize()
        return True
    except Exception as exc:  # noqa: BLE001 - besteffort
        logger.warning("GPU warmup failed (%s); tracking will run on CPU", exc)
        _disable_cupy(str(exc))
        return False


# ---------------------------------------------------------------------------
# Per-timepoint processing
# ---------------------------------------------------------------------------


#: The nine columns of every timepoint table, in file sequence. Public: lineage
#: reads them by name, and the unnamed index column is written before them.
TRACKING_TABLE_COLUMNS: tuple[str, ...] = (
    "Timepoint",
    "Mask_nb",
    "Centroid_x",
    "Centroid_y",
    "Mother_mask",
    "Pctg_matching",
    "Centroid_x_mother",
    "Centroid_y_mother",
    "Distance_to_mother",
)

#: One row block of a timepoint table: (index values, column name -> 1-D array).
_RowBlock = tuple[Any, Mapping[str, np.ndarray]]


def _tracking_table(blocks: Sequence[_RowBlock] = ()) -> Any:
    """The one constructor of a timepoint table, from row blocks.

    Rows (and index values, integers) are the blocks' rows in the order given.
    Each column's dtype is ``np.result_type`` of that column's dtypes over the
    blocks that hold rows; a block without rows takes no part, so an empty
    beyond-cut block cannot turn a float32 distance column float64. The dtypes
    are the output format: pandas prints a float32 column in float32 form.
    No block with rows gives the empty table (the nine columns, no rows).

    Raises ValueError on a block with a missing or extra column, a column that
    is not 1-D of the index's length, or a non-integer index.
    """
    import pandas as pd

    expected = set(TRACKING_TABLE_COLUMNS)
    filled: list[tuple[np.ndarray, Mapping[str, np.ndarray]]] = []
    for position, (labels, values) in enumerate(blocks):
        names = set(values)
        if names != expected:
            raise ValueError(
                f"row block {position}: missing {sorted(expected - names)}, "
                f"extra {sorted(names - expected)}"
            )
        labels = np.asarray(labels)
        if labels.ndim != 1 or (labels.size and labels.dtype.kind not in "iu"):
            raise ValueError(
                f"row block {position}: the index must be 1-D integers, got "
                f"{labels.dtype} {labels.shape}"
            )
        for name in TRACKING_TABLE_COLUMNS:
            if np.shape(values[name]) != labels.shape:
                raise ValueError(
                    f"row block {position}: column {name} has shape "
                    f"{np.shape(values[name])}, the index {labels.shape}"
                )
        if labels.size:
            filled.append((labels, values))

    if not filled:
        return pd.DataFrame(columns=list(TRACKING_TABLE_COLUMNS))
    joined: dict[str, np.ndarray] = {}
    for name in TRACKING_TABLE_COLUMNS:
        parts = [np.asarray(values[name]) for _, values in filled]
        dtype = np.result_type(*(part.dtype for part in parts))
        joined[name] = np.concatenate(
            [part.astype(dtype, copy=False) for part in parts]
        )
    row_labels = np.concatenate([labels.astype(np.int64) for labels, _ in filled])
    return pd.DataFrame(joined, index=pd.Index(row_labels))


#: ``state`` key of the frame carried from one timepoint to the next (private).
_CARRIED_FRAME_KEY = "_carried_frame"

GeometryTriple = tuple[np.ndarray, np.ndarray, np.ndarray]


@dataclass
class _LabelFrame:
    """One decoded mask frame; a timepoint's daughter frame is the next one's mother.

    ``values`` are the frame's sorted distinct pixel values. ``geometry`` is the
    ``(xy, ids, angle)`` triple once one was computed for this frame, by
    whichever primitive computed it: the next timepoint must use exactly that
    triple for its mothers (the two primitives disagree on the sign of a
    degenerate cell's angle, so recomputing could move a link). ``device`` is
    the int32 device copy on the GPU path, reused to skip an upload.
    """

    path: Path
    image: np.ndarray
    values: np.ndarray
    geometry: GeometryTriple | None = None
    device: Any = None

    @property
    def cell_ids(self) -> np.ndarray:
        """The cell labels: the distinct values minus the smallest one, as int64.

        This assumes the smallest value is background 0 (true of every real mask).
        A frame without background therefore loses its smallest label, and a
        frame that is one value everywhere holds no cells. Kept as the tables
        have always been written; a change is its own filed, measured commit.
        """
        return self.values[1:].astype(np.int64)

    @property
    def holds_cells(self) -> bool:
        return self.values.size >= 2


class _Cells(NamedTuple):
    """A frame's cells by ascending label: rank ``i`` is row ``i`` everywhere."""

    ids: np.ndarray  # int64 (k,)
    xy: np.ndarray  # float32 (k, 2): x = column, y = row
    angle: np.ndarray  # float32 (k,): degrees from the row axis, in [-90, 90]


class _PairMatrices(NamedTuple):
    """Per (mother rank, daughter rank): coverage % and centroid distance.

    Both in the path's working float (float32 on the device, float64 on the
    host); the dtype reaches the printed tables, so it is never cast here.
    ``mother_size`` / ``daughter_size`` are the cells' pixel counts (int64).
    """

    coverage: np.ndarray
    distance: np.ndarray
    mother_size: np.ndarray
    daughter_size: np.ndarray


class _MainPathInputs(NamedTuple):
    mother: _Cells
    daughter: _Cells
    matrices: _PairMatrices
    daughter_geometry: GeometryTriple
    daughter_device: Any
    device_label: str


class _RowPlan(NamedTuple):
    """Which daughter goes in which table row, and why.

    ``linked_mothers`` / ``linked_daughters`` are rank pairs in offer sequence
    (overlap pass first, then distance pass); ``by_overlap`` marks the pairs
    linked by the overlap pass. ``beyond_daughters`` are unlinked daughters
    whose nearest open mother is at or past the distance cut, in emission
    sequence, with that distance in ``beyond_distance`` (float64).
    ``new_daughters`` are the rest, ascending.
    """

    linked_mothers: np.ndarray
    linked_daughters: np.ndarray
    by_overlap: np.ndarray
    beyond_daughters: np.ndarray
    beyond_distance: np.ndarray
    new_daughters: np.ndarray


def _decode_label_frame(path: Path) -> _LabelFrame:
    from skimage import io as skimage_io  # type: ignore[import-untyped]

    image = np.asarray(skimage_io.imread(path))
    return _LabelFrame(path=Path(path), image=image, values=np.unique(image))


def _cells_from_geometry(frame: _LabelFrame, geometry: GeometryTriple) -> _Cells:
    """Look each cell label up in a geometry triple (rows ascending by label).

    The lookup is the identity whenever the frame holds background, but it is
    kept rather than assumed. A cell label the primitive did not report is a
    broken primitive, not a frame to track: raise.
    """
    xy, geometry_ids, angle = geometry
    ids = frame.cell_ids
    rows = np.searchsorted(geometry_ids, ids)  # non-decreasing: ids ascend
    if ids.size and (
        int(rows[-1]) >= len(geometry_ids) or bool((geometry_ids[rows] != ids).any())
    ):
        raise ValueError(
            f"{frame.path.name}: the cell geometry does not report every cell label"
        )
    return _Cells(ids=ids, xy=xy[rows], angle=angle[rows])


def _pair_matrices(
    mother: _Cells,
    daughter: _Cells,
    mother_frame: Any,
    daughter_frame: Any,
    *,
    xp: Any,
    mother_flat: Any = None,
    daughter_flat: Any = None,
) -> _PairMatrices:
    """Coverage, distance and pixel counts for one frame pair, on host arrays.

    One implementation for both paths: the shared primitives in ``xp``
    (NumPy on the host, CuPy on the device), gathered at the cells' label
    values and moved to the host. Pixel counts are the row and column sums of
    the label-pair table (exact integers on either path).
    """
    counts, uploaded_daughter = _label_pair_counts(
        mother_frame,
        daughter_frame,
        xp=xp,
        mother_flat=mother_flat,
        daughter_flat=daughter_flat,
    )
    coverage_full = _daughter_coverage_percent(counts, uploaded_daughter, xp=xp)
    mother_index = xp.asarray(mother.ids - 1, dtype=xp.intp)
    daughter_index = xp.asarray(daughter.ids - 1, dtype=xp.intp)
    coverage = coverage_full[xp.ix_(mother_index, daughter_index)]
    distance = _centroid_distances(mother.xy, daughter.xy, xp=xp)
    mother_size = counts.sum(axis=1)[mother_index + 1]
    daughter_size = counts.sum(axis=0)[daughter_index + 1]
    to_host = np.asarray if xp is np else xp.asnumpy
    return _PairMatrices(
        coverage=to_host(coverage),
        distance=to_host(distance),
        mother_size=to_host(mother_size).astype(np.int64),
        daughter_size=to_host(daughter_size).astype(np.int64),
    )


def _host_main_path_inputs(
    mother: _LabelFrame, daughter: _LabelFrame
) -> _MainPathInputs:
    """The main path's inputs on the host: scikit-image geometry, float64 matrices.

    The daughter geometry is always computed here (replacing anything a failed
    device attempt produced); the mother's is the carried triple when the
    previous timepoint left one, whichever primitive made it.
    """
    daughter_geometry = _cell_geometry(daughter.image)
    mother_geometry = (
        mother.geometry if mother.geometry is not None else _cell_geometry(mother.image)
    )
    mother_cells = _cells_from_geometry(mother, mother_geometry)
    daughter_cells = _cells_from_geometry(daughter, daughter_geometry)
    matrices = _pair_matrices(
        mother_cells, daughter_cells, mother.image, daughter.image, xp=np
    )
    return _MainPathInputs(
        mother_cells, daughter_cells, matrices, daughter_geometry, None, "CPU"
    )


def _device_geometry_or_host(
    device_image: Any, frame: _LabelFrame, tp: int
) -> GeometryTriple:
    """cuCIM geometry of a device frame; the host primitive if cuCIM raises."""
    try:
        return _cell_geometry_on_device(device_image)
    except Exception as exc:  # noqa: BLE001 - besteffort
        logger.warning(
            "tp=%s: device cell geometry failed for %s (%s); using the host primitive",
            tp,
            frame.path.name,
            exc,
        )
        return _cell_geometry(frame.image)


def _device_main_path_inputs(
    mother: _LabelFrame, daughter: _LabelFrame, tp: int
) -> _MainPathInputs:
    """The main path's inputs on the device: cuCIM geometry, float32 matrices.

    Both frames go up as int32 once (the mother's copy is reused when the
    previous timepoint left it on the device) and their flattened views feed
    the label-pair counts, so nothing is uploaded twice. Raises on any device
    failure; the caller redoes the timepoint on the host.
    """
    xp = _require_namespace(_cp)
    mother_device = (
        mother.device
        if mother.device is not None
        else xp.asarray(mother.image, dtype=xp.int32)
    )
    daughter_device = xp.asarray(daughter.image, dtype=xp.int32)
    daughter_geometry = _device_geometry_or_host(daughter_device, daughter, tp)
    mother_geometry = (
        mother.geometry
        if mother.geometry is not None
        else _device_geometry_or_host(mother_device, mother, tp)
    )
    mother_cells = _cells_from_geometry(mother, mother_geometry)
    daughter_cells = _cells_from_geometry(daughter, daughter_geometry)
    matrices = _pair_matrices(
        mother_cells,
        daughter_cells,
        mother.image,
        daughter.image,
        xp=xp,
        mother_flat=mother_device.ravel(),
        daughter_flat=daughter_device.ravel(),
    )
    return _MainPathInputs(
        mother_cells,
        daughter_cells,
        matrices,
        daughter_geometry,
        daughter_device,
        "GPU",
    )


def _daughter_line_angle(dx: float, dy: float) -> float:
    """Orientation of the line along (dx, dy), in the regionprops convention.

    The heading ``atan2(dy, dx)`` in degrees is measured from +x; ``90 - heading``
    measures it from the +y (row) axis towards +x, and the +/-90 picks the
    representative in [-90, 90], so opposite directions give one line. A
    vertical line gives 0, a horizontal one +90 (towards +x) or -90 (towards
    -x), coincident points +90.
    """
    heading = math.degrees(math.atan2(dy, dx))
    return 90.0 - heading if heading >= 0 else -90.0 - heading


def _is_second_daughter(
    mother_angle: float,
    first_xy: np.ndarray,
    candidate_xy: np.ndarray,
    sizes: tuple[int, int, int],
    *,
    max_angle: int,
    size_band: tuple[float, float] | None,
) -> bool:
    """Decide whether a candidate is a mother's second daughter.

    Angle: the line from the first daughter to the candidate must lie strictly within
    ``max_angle`` degrees of the mother's major axis. Both are axial angles in [-90,
    90], where a line equals its reverse. They must be compared modulo 180: +89 and -89
    are 2 degrees apart. The centroid differences are float32 subtractions,
    and the rest is double.

    Size: with a band ``(lo, hi)``, the two daughters' pixel counts must sum to
    ``lo..hi`` (both inclusive) times the mother's, which must be above zero.
    ``size_band=None`` applies the angle test only. ``sizes`` is
    ``(mother, first daughter, candidate)``.
    """
    dx = float(candidate_xy[0] - first_xy[0])
    dy = float(candidate_xy[1] - first_xy[1])
    axial = abs(mother_angle - _daughter_line_angle(dx, dy)) % 180.0
    if not min(axial, 180.0 - axial) < max_angle:
        return False
    if size_band is None:
        return True
    mother_pixels, first_pixels, candidate_pixels = sizes
    if mother_pixels <= 0:
        return False
    ratio = float(first_pixels + candidate_pixels) / float(mother_pixels)
    return size_band[0] <= ratio <= size_band[1]


def _link_daughters(
    coverage: np.ndarray,
    distance: np.ndarray,
    mother_angle: np.ndarray,
    daughter_xy: np.ndarray,
    mother_size: np.ndarray,
    daughter_size: np.ndarray,
    *,
    max_dist: int,
    max_angle: int,
    size_band: tuple[float, float] | None,
) -> _RowPlan:
    """Link daughters to mothers from the two (mothers x daughters) matrices.

    A mother takes at most two daughters and a daughter at most one mother; a
    link is never undone. Pairs are offered one at a time: a taken daughter or
    a mother with two daughters ignores the offer; a mother with none takes the
    daughter as its continuation; a mother with one takes it as a second
    daughter only if ``_is_second_daughter`` accepts it.

    The overlap pass offers every pair with coverage > 0 by (coverage
    descending, mother rank, daughter rank); the distance pass every pair with
    distance < ``max_dist`` by (distance ascending, mother rank, daughter rank).
    Values compare exactly in the matrices' own dtype, and the secondary keys
    decide the many exact ties. A refused pair fails again whenever re-offered
    (the test depends only on the fixed first daughter), so nothing records it.
    """
    n_mothers, n_daughters = coverage.shape
    children = np.zeros(n_mothers, dtype=np.int64)
    first_child = np.full(n_mothers, -1, dtype=np.int64)
    taken = np.zeros(n_daughters, dtype=bool)
    linked: list[tuple[int, int, bool]] = []
    angles = mother_angle.astype(np.float64)

    def offer(mother_rank: int, daughter_rank: int, by_overlap: bool) -> None:
        if taken[daughter_rank] or children[mother_rank] >= 2:
            return
        if children[mother_rank] == 1:
            first = int(first_child[mother_rank])
            if not _is_second_daughter(
                float(angles[mother_rank]),
                daughter_xy[first],
                daughter_xy[daughter_rank],
                (
                    int(mother_size[mother_rank]),
                    int(daughter_size[first]),
                    int(daughter_size[daughter_rank]),
                ),
                max_angle=max_angle,
                size_band=size_band,
            ):
                return
        else:
            first_child[mother_rank] = daughter_rank
        children[mother_rank] += 1
        taken[daughter_rank] = True
        linked.append((mother_rank, daughter_rank, by_overlap))

    m_idx, d_idx = np.nonzero(coverage > 0)
    sequence = np.lexsort((d_idx, m_idx, -coverage[m_idx, d_idx]))
    for mother_rank, daughter_rank in zip(
        m_idx[sequence].tolist(), d_idx[sequence].tolist(), strict=True
    ):
        offer(mother_rank, daughter_rank, True)

    m_idx, d_idx = np.nonzero(distance < max_dist)
    # A taken daughter or a full mother stays so: their offers would be no-ops.
    still_open = ~taken[d_idx] & (children[m_idx] < 2)
    m_idx, d_idx = m_idx[still_open], d_idx[still_open]
    sequence = np.lexsort((d_idx, m_idx, distance[m_idx, d_idx]))
    for mother_rank, daughter_rank in zip(
        m_idx[sequence].tolist(), d_idx[sequence].tolist(), strict=True
    ):
        offer(mother_rank, daughter_rank, False)

    open_mothers = np.flatnonzero(children < 2)
    open_daughters = np.flatnonzero(~taken)
    beyond_daughters = np.zeros(0, dtype=np.intp)
    beyond_distance = np.zeros(0, dtype=np.float64)
    new_daughters = open_daughters
    if open_mothers.size and open_daughters.size:
        block = distance[np.ix_(open_mothers, open_daughters)]
        past_cut = block >= max_dist
        reached = past_cut.any(axis=0)
        nearest = np.argmin(np.where(past_cut, block, np.inf), axis=0)
        columns = np.arange(open_daughters.size)
        nearest_distance = block[nearest, columns].astype(np.float64)[reached]
        nearest_mother = open_mothers[nearest][reached]
        candidates = open_daughters[reached]
        sequence = np.lexsort((candidates, nearest_mother, nearest_distance))
        beyond_daughters = candidates[sequence]
        beyond_distance = nearest_distance[sequence]
        new_daughters = open_daughters[~reached]

    pairs = np.asarray([(m, d) for m, d, _ in linked], dtype=np.intp).reshape(-1, 2)
    return _RowPlan(
        linked_mothers=pairs[:, 0],
        linked_daughters=pairs[:, 1],
        by_overlap=np.asarray([flag for _, _, flag in linked], dtype=bool),
        beyond_daughters=beyond_daughters,
        beyond_distance=beyond_distance,
        new_daughters=new_daughters,
    )


def _founding_tracking_table(tp: int, cells: _Cells) -> Any:
    """Every cell its own new track: index = label, centroids promoted to float64."""
    zeros = np.zeros(cells.ids.size, dtype=np.int64)
    xy = cells.xy.astype(np.float64)
    block = {
        "Timepoint": np.full(cells.ids.size, tp, dtype=np.int64),
        "Mask_nb": cells.ids,
        "Centroid_x": xy[:, 0],
        "Centroid_y": xy[:, 1],
        "Mother_mask": zeros,
        "Pctg_matching": zeros,
        "Centroid_x_mother": xy[:, 0],
        "Centroid_y_mother": xy[:, 1],
        "Distance_to_mother": zeros,
    }
    return _tracking_table([(cells.ids, block)])


def _unlinked_rows(
    tp: int, daughter: _Cells, ranks: np.ndarray, distance: np.ndarray
) -> _RowBlock:
    """Rows of unlinked daughters: no mother (0), own centroid as the mother's."""
    ranks = ranks.astype(np.intp)
    zeros = np.zeros(ranks.size, dtype=np.int64)
    own_xy = daughter.xy[ranks]
    block = {
        "Timepoint": np.full(ranks.size, tp, dtype=np.int64),
        "Mask_nb": daughter.ids[ranks],
        "Centroid_x": own_xy[:, 0],
        "Centroid_y": own_xy[:, 1],
        "Mother_mask": zeros,
        "Pctg_matching": zeros,
        "Centroid_x_mother": own_xy[:, 0],
        "Centroid_y_mother": own_xy[:, 1],
        "Distance_to_mother": distance,
    }
    return ranks.astype(np.int64) + 1, block


def _linked_tracking_table(
    tp: int,
    mother: _Cells,
    daughter: _Cells,
    coverage: np.ndarray,
    distance: np.ndarray,
    plan: _RowPlan,
) -> Any:
    """The main-path table: one row per daughter, index = its 1-based rank.

    Three row blocks, in this sequence: the links (overlap pass, then distance
    pass), the beyond-cut rows, the new rows. Their dtypes, combined by
    ``_tracking_table``, are the output format: centroids float32; linked
    ``Pctg_matching`` float64 (0.0 for a distance-pass link) and linked
    ``Distance_to_mother`` in the distance matrix's own dtype; beyond-cut
    distances float64; every other unlinked value an integer 0.
    """
    linked_m = plan.linked_mothers.astype(np.intp)
    linked_d = plan.linked_daughters.astype(np.intp)
    pctg = np.zeros(linked_d.size, dtype=np.float64)
    overlap_rows = np.flatnonzero(plan.by_overlap)
    pctg[overlap_rows] = coverage[
        linked_m[overlap_rows], linked_d[overlap_rows]
    ].astype(np.float64)
    own_xy = daughter.xy[linked_d]
    mother_xy = mother.xy[linked_m]
    linked = {
        "Timepoint": np.full(linked_d.size, tp, dtype=np.int64),
        "Mask_nb": daughter.ids[linked_d],
        "Centroid_x": own_xy[:, 0],
        "Centroid_y": own_xy[:, 1],
        "Mother_mask": mother.ids[linked_m],
        "Pctg_matching": pctg,
        "Centroid_x_mother": mother_xy[:, 0],
        "Centroid_y_mother": mother_xy[:, 1],
        "Distance_to_mother": distance[linked_m, linked_d],
    }
    beyond = _unlinked_rows(
        tp, daughter, plan.beyond_daughters, plan.beyond_distance.astype(np.float64)
    )
    new = _unlinked_rows(
        tp,
        daughter,
        plan.new_daughters,
        np.zeros(plan.new_daughters.size, dtype=np.int64),
    )
    return _tracking_table([(linked_d.astype(np.int64) + 1, linked), beyond, new])


def _write_tracking_table(
    output_dir: Path, tp: int, table: Any, state: dict[str, Any], label: str
) -> None:
    save_csv_atomic(output_dir / f"tracking_table_time{tp}.csv", table, index=True)
    state["previous_table"] = table
    logger.info("tp=%s: %d cells (%s)", tp, len(table), label)


def _process_tp(
    tp: int,
    files: Sequence[Path],
    output_dir: Path,
    *,
    state: dict[str, Any],
    options: dict[str, Any],
    max_dist: int = 50,
    max_angle: int = 30,
) -> bool:
    """Write ``tracking_table_time{tp}.csv``: link frame ``tp``'s cells to ``tp-1``'s.

    ``tp`` is the 0-based position in the split's ``files``. ``state`` is one dict per
    split, passed along its timepoints. ``state["previous_table"]`` is always the table
    just written, which the motion prior reads at the next timepoint.

    Timepoint 0 starts every cell as its own track. After that, each cell of frame
    ``tp`` is linked to at most one mother in frame ``tp-1`` (`_link_daughters`) or
    written as an unlinked row.

    The GPU path runs when ``options["use_gpu"]`` is set and CuPy works. A device
    failure disables CuPy for the process and redoes this timepoint on the host. The two
    paths are not expected to print identical tables (float32 against float64 matrices,
    cuCIM against scikit-image angles).

    Returns False, writing no table, when ``tp`` is past the end or a frame cannot be
    read at ``tp >= 1``. A malformed option raises before anything is written.
    """
    if _by_packtrack(options):
        return _process_tp_packtrack(tp, files, Path(output_dir), state=state)
    use_gpu = bool(options.get("use_gpu", True))
    use_momentum = bool(options.get("use_momentum", True))
    momentum_weight = float(options.get("momentum_weight", 0.5))
    size_band = _division_area_band(options)

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    if tp >= len(files):
        logger.error("tp=%s is past the end of a %d-frame split", tp, len(files))
        return False

    if tp == 0:
        frame = _decode_label_frame(files[0])
        if frame.holds_cells:
            cells = _cells_from_geometry(frame, _cell_geometry(frame.image))
            table = _founding_tracking_table(0, cells)
        else:
            table = _tracking_table()
        _write_tracking_table(output_dir, 0, table, state, "initial table")
        return True

    carried = state.get(_CARRIED_FRAME_KEY)
    try:
        daughter = _decode_label_frame(files[tp])
        if isinstance(carried, _LabelFrame) and carried.path == Path(files[tp - 1]):
            mother = carried
        else:
            mother = _decode_label_frame(files[tp - 1])
    except Exception as exc:  # noqa: BLE001 - boundary
        logger.error("tp=%s: could not read the mask frames (%s)", tp, exc)
        return False
    state[_CARRIED_FRAME_KEY] = daughter

    if not daughter.holds_cells:
        label = "no daughters" if mother.holds_cells else "no cells"
        _write_tracking_table(output_dir, tp, _tracking_table(), state, label)
        return True
    if not mother.holds_cells:
        daughter.geometry = _cell_geometry(daughter.image)
        cells = _cells_from_geometry(daughter, daughter.geometry)
        table = _founding_tracking_table(tp, cells)
        _write_tracking_table(output_dir, tp, table, state, "all new tracks")
        return True

    inputs: _MainPathInputs | None = None
    if use_gpu and _ensure_cupy():
        try:
            inputs = _device_main_path_inputs(mother, daughter, tp)
        except Exception as exc:  # noqa: BLE001 - boundary
            logger.warning(
                "tp=%s: GPU tracking failed (%s); redoing this timepoint on the CPU",
                tp,
                exc,
            )
            _disable_cupy(str(exc))
    if inputs is None:
        inputs = _host_main_path_inputs(mother, daughter)
    daughter.geometry = inputs.daughter_geometry
    daughter.device = inputs.daughter_device

    distance = inputs.matrices.distance
    coverage = inputs.matrices.coverage
    previous = state.get("previous_table")
    if use_momentum and previous is not None:
        distance, coverage = _apply_motion_prior(
            distance,
            coverage,
            inputs.daughter.xy,
            inputs.mother.ids,
            previous,
            weight=momentum_weight,
        )

    plan = _link_daughters(
        coverage,
        distance,
        inputs.mother.angle,
        inputs.daughter.xy,
        inputs.matrices.mother_size,
        inputs.matrices.daughter_size,
        max_dist=max_dist,
        max_angle=max_angle,
        size_band=size_band,
    )
    table = _linked_tracking_table(
        tp, inputs.mother, inputs.daughter, coverage, distance, plan
    )
    _write_tracking_table(output_dir, tp, table, state, inputs.device_label)

    return True


# ---------------------------------------------------------------------------
# tracking.method: packtrack — links from the image's own motion
# ---------------------------------------------------------------------------


class PackSource(NamedTuple):
    """What a worker needs to read one position's Phase images as its masks were cut."""

    images: dict[int, Path]  # absolute frame number -> raw Phase TIFF
    sidecar: dict[str, Any]  # crop, turn and stabilisation shifts (optical_flow's)
    restore_contrast: bool  # a raw export is stretched as read


def _phase_images(config: Mapping[str, Any], pos: str) -> dict[int, Path]:
    """``{absolute frame number: raw Phase TIFF}`` of one position; empty with none.

    A stand-in fluorescence folder is never taken for Phase: its brightness changes
    with the strain, and the motion must be the whole pack's.
    """
    from friendchip.image.channels import is_phase_channel

    pos_dir = _tiff_root(
        config, Path(source_directory(config)).expanduser()
    ) / source_position(config, pos)
    phase = _find_phase_channel_dir(pos_dir) if pos_dir.is_dir() else None
    if phase is None or not is_phase_channel(phase.name):
        return {}
    images: dict[int, Path] = {}
    for path in sorted(phase.glob("*.tif")):
        if not path.name.startswith("."):
            with contextlib.suppress(ValueError):
                images[_frame_number_strict(path)] = path
    return images


def _pack_source(config: Mapping[str, Any], pos: str) -> PackSource | str:
    """One position's `PackSource`, or why its images cannot be used.

    Resolved on the driver, where the config is. The masks were cut with this crop, turn
    and shift, so a position whose geometry or raw frames any stage refuses is refused
    here too, by name ([INV-06]).
    """
    images = _phase_images(config, pos)
    if not images:
        return "tracking.method is packtrack, which reads the Phase TIFFs, and there are none"
    root = _tiff_root(config, Path(source_directory(config)).expanduser())
    phase = next(iter(images.values())).parent.name
    refusal = crop_stab_geometry_refusal(
        config,
        pos,
        frame_shape=lambda: _position_frame_shape(root, source_position(config, pos)),
    ) or raw_tiffs_refusal(config, pos, root, [phase])
    if refusal:
        return refusal
    return PackSource(
        images=images,
        sidecar=_sidecar_from_config(config, pos, root),
        restore_contrast=restore_export_contrast(
            config, root, source_position(config, pos), phase
        ),
    )


def _tracking_inputs(
    files: Sequence[Path], images: Mapping[int, Path] | None
) -> list[Path]:
    """The files a group's tables are computed from: the masks, and PackTrack's images.

    The one list run, verify and the preview fingerprint. An image missing here changes
    the fingerprint, so the group reads as changed; the run itself refuses it.
    """
    if images is None:
        return list(files)
    frames = [_frame_number_strict(path) for path in files]
    return [*files, *(images[f] for f in frames if f in images)]


#: The most one job keeps of a chamber's motion for its next channel, bytes. A chamber
#: of 60 um over 600 frames takes 0.4 GB; a larger one measures it again.
PACK_KEEP_BYTES = 768 * 2**20
#: Motion is kept as whole numbers of 1 / this px, which is what `cell_steps` reads.
_KEPT_STEPS_PER_PX = 64


class _PackReader:
    """The motion between a position's Phase frames, prepared as `optical_flow` does.

    One reader serves every channel of the position: the images and the motion are the
    whole pack's, so the first channel's motion is kept for the next.
    """

    def __init__(self, source: PackSource, *, keep: bool = False) -> None:
        self.images = source.images
        self._source = source
        self._room = PACK_KEEP_BYTES if keep else 0
        self._kept: dict[tuple[int, int], np.ndarray] = {}
        self._last: tuple[int, np.ndarray] | None = None
        self._tools: tuple[Any, tuple[float, float] | None] | None = None

    def _read(self, frame: int) -> np.ndarray:
        """The Phase image of ``frame``, cropped and registered as its mask."""
        if self._last is not None and self._last[0] == frame:
            return self._last[1]
        path = self.images.get(frame)
        if path is None:
            raise FileNotFoundError(f"no Phase image for frame {frame}")
        if self._tools is None:
            import cv2  # type: ignore[import-untyped]

            self._tools = (
                cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)),
                _compute_global_range(
                    [self.images[f] for f in sorted(self.images)],
                    self._source.sidecar,
                    restore_contrast=self._source.restore_contrast,
                ),
            )
        clahe, global_range = self._tools
        raw = _as_exported(
            _load_image(path),
            path.parent.name,
            restore_contrast=self._source.restore_contrast,
        )
        if raw is None:
            raise OSError(f"unreadable Phase image: {path.name}")
        image = _prepare_image(
            raw,
            self._source.sidecar,
            frame,
            apply_clahe=True,
            global_range=global_range,
            clahe=clahe,
        )
        self._last = (frame, image)
        return image

    def motion(self, before: int, after: int) -> np.ndarray:
        """`image_motion` from frame ``before`` to ``after``."""
        kept = self._kept.get((before, after))
        if kept is not None:
            return kept.astype(np.float32) / _KEPT_STEPS_PER_PX
        earlier = self._read(before)
        motion = image_motion(earlier, self._read(after))
        whole = np.rint(motion * _KEPT_STEPS_PER_PX)
        small = whole.astype(np.int16)
        if small.nbytes <= self._room and np.array_equal(small, whole):
            self._room -= small.nbytes
            self._kept[before, after] = small
        return motion


@dataclass
class _PackFrame:
    """One timepoint's cells; the next timepoint's mothers."""

    path: Path
    frame: int
    cells: PackCells


def _read_pack_frame(path: Path) -> _PackFrame:
    from skimage import io as skimage_io  # type: ignore[import-untyped]

    labels = np.asarray(skimage_io.imread(path))
    return _PackFrame(path, _frame_number_strict(path), PackCells(labels))


def _pack_founding_table(tp: int, daughter: PackCells) -> Any:
    """Every cell of ``daughter`` as a new track: the first frame, or one after none."""
    xy = np.stack([daughter.x, daughter.y], axis=1).astype(np.float32)
    table = _founding_tracking_table(
        tp, _Cells(ids=daughter.ids, xy=xy, angle=np.zeros(daughter.n, np.float32))
    )
    for name in PACK_STEP_TABLE_COLUMNS:
        table[name] = np.full(len(table), np.nan)
    return table


def _process_tp_packtrack(
    tp: int, files: Sequence[Path], output_dir: Path, *, state: dict[str, Any]
) -> bool:
    """`_process_tp` for ``tracking.method: packtrack``: the same table, plus the steps.

    ``state["pack_reader"]`` gives the motion. ``Pctg_matching`` is the share of the
    daughter lying on her mother once the mother is moved by the predicted step, and
    ``Distance_to_mother`` the plain distance between the two centroids.
    """
    reader: _PackReader = state["pack_reader"]
    if tp >= len(files):
        logger.error("tp=%s is past the end of a %d-frame split", tp, len(files))
        return False
    carried = state.get(_CARRIED_FRAME_KEY)
    try:
        daughter = _read_pack_frame(files[tp])
        if tp == 0:
            mother = None
        elif isinstance(carried, _PackFrame) and carried.path == files[tp - 1]:
            mother = carried
        else:
            mother = _read_pack_frame(files[tp - 1])
        if mother is not None and mother.cells.n and daughter.cells.n:
            motion = reader.motion(mother.frame, daughter.frame)
            for cells in (mother.cells, daughter.cells):
                refusal = crop_mask_shape_refusal(
                    motion.shape[1:], cells.index_image.shape
                )
                if refusal:
                    raise ValueError(refusal)
    except (OSError, ValueError) as exc:
        logger.error("tp=%s: could not read the frames (%s)", tp, exc)
        return False
    state[_CARRIED_FRAME_KEY] = daughter
    b = daughter.cells
    if mother is None or not (mother.cells.n and b.n):
        table = _pack_founding_table(tp, b)
        _write_tracking_table(output_dir, tp, table, state, "all new tracks")
        return True

    a = mother.cells
    links = link_frame_pair(a, b, motion)
    m, d = links.mothers, links.daughters
    own = np.stack([b.x, b.y], axis=1).astype(np.float32)
    theirs = np.stack([a.x, a.y], axis=1).astype(np.float32)
    linked = {
        "Timepoint": np.full(d.size, tp, dtype=np.int64),
        "Mask_nb": b.ids[d],
        "Centroid_x": own[d, 0],
        "Centroid_y": own[d, 1],
        "Mother_mask": a.ids[m],
        "Pctg_matching": links.coverage,
        "Centroid_x_mother": theirs[m, 0],
        "Centroid_y_mother": theirs[m, 1],
        "Distance_to_mother": np.hypot(b.x[d] - a.x[m], b.y[d] - a.y[m]),
    }
    new = np.setdiff1d(np.arange(b.n), d)
    unlinked = _unlinked_rows(
        tp,
        _Cells(ids=b.ids, xy=own, angle=np.zeros(b.n, np.float32)),
        new,
        np.zeros(new.size, dtype=np.int64),
    )
    table = _tracking_table([(d + 1, linked), unlinked])
    for axis, name in (
        (1, PACK_STEP_TABLE_COLUMNS[0]),
        (0, PACK_STEP_TABLE_COLUMNS[1]),
    ):
        steps = np.full(new.size, np.nan)
        table[name] = np.concatenate([links.steps[m, axis], steps])
    _write_tracking_table(output_dir, tp, table, state, "packtrack")
    return True


# ---------------------------------------------------------------------------
# File collection
# ---------------------------------------------------------------------------


def _collect_mask_files(
    channel_dir: Path,
    split_ranges: list[tuple[str, int, int]],
    *,
    frame_range: tuple[int, int] | None = None,
) -> dict[str, list[Path]]:
    """Collect *_cp_masks.tif files and group them by split.

    Returns ``{"<split_name>": [path, ...], ...}`` where the key is
    the split name (or empty string for root files with no split).
    Files within each group are sorted by frame number.

    When ``frame_range`` is provided, only files whose frame number falls
    within [start, end] (inclusive, 1-based) are included.
    """
    candidate_files: list[Path] = []
    seen: set[Path] = set()

    for f in sorted(channel_dir.glob("*_cp_masks.tif")):
        if not f.name.startswith(".") and f not in seen:
            candidate_files.append(f)
            seen.add(f)

    for sub in sorted(
        d
        for d in channel_dir.iterdir()
        if d.is_dir()
        and d.name not in SPLIT_EXCLUDE_DIRS
        and not d.name.startswith(".")
    ):
        for f in sorted(sub.glob("*_cp_masks.tif")):
            if not f.name.startswith(".") and f not in seen:
                candidate_files.append(f)
                seen.add(f)

    if not candidate_files:
        return {}

    def _key(p: Path) -> tuple[int, str]:
        try:
            return (_frame_number_strict(p), p.name)
        except ValueError:
            return (10**9, p.name)

    candidate_files.sort(key=_key)

    # Apply frame_range filter before split assignment
    if frame_range is not None:
        fr_start, fr_end = frame_range
        filtered: list[Path] = []
        for f in candidate_files:
            try:
                fn = _frame_number_strict(f)
                if fr_start <= fn <= fr_end:
                    filtered.append(f)
            except ValueError:
                filtered.append(f)
        candidate_files = filtered

    if not candidate_files:
        return {}

    if split_ranges:
        groups: dict[str, list[Path]] = {}
        unnumbered: set[Path] = set()
        for f in candidate_files:
            try:
                fn = _frame_number_strict(f)
            except ValueError:
                fn = None
                unnumbered.add(f)
            assigned = ""
            if fn is not None:
                for name, fs, fe in split_ranges:
                    if fs <= fn <= fe:
                        assigned = name
                        break
            groups.setdefault(assigned, []).append(f)
        # With split_ranges defined, a numbered frame outside every range is excluded on
        # purpose (e.g. a settling gap between two splits) and is not tracked as a root
        # group. That holds whatever folder the file sits in. A legacy nested
        # ``<channel>/<split>/`` tree still holds the split's old range, so sorting by
        # folder name would bring excluded frames back. Only a file with no
        # parseable frame number is placed by its folder.
        unassigned = groups.pop("", [])
        dropped = 0
        for f in unassigned:
            sub = f.parent
            if (
                f in unnumbered
                and sub != channel_dir
                and sub.name not in SPLIT_EXCLUDE_DIRS
            ):
                groups.setdefault(sub.name, []).append(f)
            else:
                dropped += 1
        if dropped:
            logger.info(
                "split_ranges defined: excluded %d frame(s) outside every split range",
                dropped,
            )
    else:
        # No config split_ranges: detect splits from directory structure
        groups = {}
        for f in candidate_files:
            sub = f.parent
            if sub != channel_dir and sub.name not in SPLIT_EXCLUDE_DIRS:
                groups.setdefault(sub.name, []).append(f)
            else:
                groups.setdefault("", []).append(f)

    for key in groups:
        groups[key].sort(key=_key)

    return groups


# ---------------------------------------------------------------------------
# Split processing
# ---------------------------------------------------------------------------


def _process_split(
    files: list[Path],
    output_dir: Path,
    *,
    split_label: str | None,
    source_dir: Path,
    options: dict[str, Any],
    max_distance: int,
    max_angle: int,
    resume: bool = True,
    force: bool = False,
    progress_offset: int = 0,
    progress_total: int | None = None,
    worked: list[str] | None = None,
    span: tuple[int, int] | None = None,
    pack: _PackReader | None = None,
) -> bool:
    """Track one split: one CSV per timepoint, then the manifest.

    With ``resume``, a split whose manifest still describes its outputs is skipped and
    returns True. Returns False when there are no files or a timepoint fails.

    The manifest must say ``completed: false`` before the first table is written, and
    the complete one is written last. A run that stops partway then leaves no record
    that vouches for a mixture of old and new tables.

    ``span`` is the declared split span, given when this group is the channel's one
    tracking over it (`io.splits.tracked_span`). The manifest then carries
    the whole-movie layout marker and the span from its first write, and the span is
    part of the resume decision.

    ``worked``, when given, gets the split's label if it was not resumed, for reporting
    only. ``pack`` gives the position's motion under
    ``tracking.method: packtrack``; its images are inputs of the tables. ``progress_offset`` and ``progress_total`` give one dashboard
    bar across a channel's groups.
    """
    # Resume from the manifest CO-LOCATED with the outputs, validated against
    # them — never from the sibling checkpoint file, which outlived a deletion of
    # the very outputs it described. Measured: `rm -rf Tracking/Pos03` then
    # re-running printed "Pos03/Phase — done" three times and finished in 19.8 s
    # having written nothing, because the skip test was `if ckpt.get("completed")`
    # and validated nothing ([INV-21]).
    inputs = _tracking_inputs(files, pack.images if pack is not None else None)
    if resume:
        decision = _split_is_complete(
            output_dir,
            expected=len(files),
            inputs=inputs,
            params=_tracking_job_params(max_distance, max_angle, options, span=span),
            force=force,
            span=span,
        )
        log_resume_decision(f"{split_label or '(root)'} → {output_dir.name}", decision)
        if decision.complete:
            return True

    if worked is not None:
        worked.append(split_label or "(root)")
    if not files:
        logger.warning("No files for split %s", split_label or "(root)")
        return False

    output_dir.mkdir(parents=True, exist_ok=True)

    # Drop timepoint tables left by a LONGER previous run of this split: per-frame
    # files are named by POSITION within the split (tp = 0..N-1), so narrowing the
    # range strands the old tail, and lineage globs this directory and re-indexes
    # the strays onto frames that do not exist.
    for stale in output_dir.glob("tracking_table_time*.csv"):
        try:
            tp_index = int(stale.stem.removeprefix("tracking_table_time"))
        except ValueError:
            continue
        if tp_index >= len(files):
            with contextlib.suppress(OSError):
                stale.unlink()
                logger.info(
                    "Removed stale timepoint table %s (split now has %d frame(s))",
                    stale.name,
                    len(files),
                )

    # Invalidate before the first write. The timepoint CSVs are overwritten one at a
    # time, so after a recompute that fails partway the old manifest would describe a
    # mixture of old and new tables. Deleting it is not enough:
    # `verify_tracking_outputs` consults the manifest only when the file exists, because
    # legacy trees have none. Run and verify both reject an explicit `completed: false`.
    in_progress_path = output_dir.parent / TRACKING_MANIFEST_NAME
    # The layout marker from the first write: the tree being written is the
    # whole-movie one, complete or not (`tracked_layout(of="tracking")`).
    marker = (
        {LAYOUT_KEY: WHOLE_MOVIE_LAYOUT, SPAN_KEY: [int(span[0]), int(span[1])]}
        if span is not None
        else {}
    )
    save_json_atomic(
        in_progress_path,
        {
            "completed": False,
            "in_progress": True,
            "split_label": split_label,
            **marker,
            "num_files": len(files),
            "tracking_output_dir": str(_best_relative(output_dir, source_dir)),
            "last_updated": _now_utc(),
        },
    )

    state: dict[str, Any] = {}
    if pack is not None:
        state["pack_reader"] = pack

    bar_total = progress_total if progress_total is not None else len(files)
    for tp in range(len(files)):
        report_job_progress(progress_offset + tp + 1, bar_total)
        ok = _process_tp(
            tp,
            files,
            output_dir,
            state=state,
            options=options,
            max_dist=max_distance,
            max_angle=max_angle,
        )
        if not ok:
            logger.warning("Failed at tp=%s for split %s", tp, split_label or "(root)")
            return False

    manifest: dict[str, Any] = {
        "completed": True,
        "split_label": split_label,
        **marker,
        "num_files": len(files),
        "files_processed": [str(_best_relative(f, source_dir)) for f in files],
        "tracking_output_dir": str(_best_relative(output_dir, source_dir)),
        "inputs_fingerprint": fingerprint_inputs(inputs),
        "params_sha256": fingerprint_params(
            _tracking_job_params(max_distance, max_angle, options, span=span)
        ),
        "last_updated": _now_utc(),
    }
    save_json_atomic(in_progress_path, manifest)

    return True


def _division_area_band(options: Mapping[str, Any]) -> tuple[float, float] | None:
    """``tracking.division_area_band`` as ``(lo, hi)``, or None when off.

    Off on anything blank (None, "", []) so an older config behaves as shipped;
    a malformed value is a config error, not a silent fallback to the angle rule.
    """
    raw = options.get("division_area_band")
    if raw is None or raw == "" or raw == []:
        return None
    try:
        lo, hi = (float(raw[0]), float(raw[1]))
    except (TypeError, ValueError, IndexError) as exc:
        raise ConfigRefusedError(
            f"tracking.division_area_band must be [lo, hi], got {raw!r}"
        ) from exc
    if not (0 < lo < hi):
        raise ConfigRefusedError(
            f"tracking.division_area_band needs 0 < lo < hi, got {raw!r}"
        )
    return (lo, hi)


#: ``tracking.<key>``: (value when absent, the unit a fraction is cut down to).
_TRACKING_LIMITS: dict[str, tuple[int, str]] = {
    "max_distance": (50, "pixels"),
    "max_angle": (30, "degrees"),
}


def _tracking_limit(tracking: Mapping[str, Any], key: str, *, warn: bool) -> int:
    """``tracking.<key>`` as the whole number the tracker uses, or ConfigRefusedError.

    A number >= 0 is valid, as an int, a float or a numeric string; a fraction is
    cut down to a whole number, said once in the log when ``warn``. Anything else
    (negative, non-numeric, null, a boolean, infinite) names the key:
    it used to be clamped to 0 or raise inside the run.
    """
    default, unit = _TRACKING_LIMITS[key]
    raw = tracking.get(key, default)
    problem = f"tracking.{key} must be a number >= 0, got {raw!r}"
    if raw is None or isinstance(raw, bool):
        raise ConfigRefusedError(problem)
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ConfigRefusedError(problem) from exc
    if not math.isfinite(value) or value < 0:
        raise ConfigRefusedError(problem)
    whole = int(value)
    if warn and whole != value:
        logger.warning("tracking.%s=%r is used as %d (whole %s)", key, raw, whole, unit)
    return whole


def _tracking_limits(
    config: Mapping[str, Any], *, warn: bool = False
) -> tuple[int, int]:
    """``(max_distance, max_angle)``, with the division band and the switches checked too.

    The one resolver ``run()``, the verifier and the resume preview share, so the
    three agree on the values and on what is refused.

    Args:
        config: The experiment config; its `tracking` section is read.
        warn: Log a warning when a fractional value is cut down (``run()`` only,
            so a run says it once).

    Raises:
        ConfigRefusedError: (a ValueError) naming the first invalid key and its
            value, so a verify says the config is refused and judges nothing.
    """
    tracking = _section(config, "tracking")
    limits = (
        _tracking_limit(tracking, "max_distance", warn=warn),
        _tracking_limit(tracking, "max_angle", warn=warn),
    )
    _division_area_band(_tracking_options(config))
    return limits


def _tracking_job_params(
    max_distance: int,
    max_angle: int,
    options: Mapping[str, Any],
    *,
    span: tuple[int, int] | None = None,
) -> dict[str, Any]:
    """The tracking settings that change the CSVs, and only those.

    ``span``, the declared split span a whole-movie tracking covers, is one of them; the split ranges inside it are not, so a
    split moved inside the span re-tracks nothing. Absent (``None``) it adds no
    key, so an unsplit run's hash is the one recorded before the span existed.

    Deliberately EXCLUDES ``use_gpu``, which is present in ``options`` but must not
    invalidate finished work: the two paths differ only where a cell's orientation
    is an exact tie (cuCIM and scikit-image sign it oppositely; one link in 5.9
    million, none in starvedDrug), so each device keeps its own baseline.
    Hashing it would redo every split whenever a run landed on a node without a
    GPU, or with one.

    Anything that does move an assignment belongs here; the manifest records the
    hash and :func:`_split_is_complete` refuses to resume across a change.

    ``tracking.method: packtrack`` reads none of STRACK's settings, so its record holds the
    method alone; STRACK's holds no method, so its hash is the one recorded before
    there was a choice.
    """
    if _by_packtrack(options):
        return {
            "method": PACKTRACK_METHOD,
            "linking": PACKTRACK_LINKING,
            **(
                {"tracked_span": [int(span[0]), int(span[1])]}
                if span is not None
                else {}
            ),
        }
    return {
        "max_distance": max_distance,
        "max_angle": max_angle,
        "use_momentum": options.get("use_momentum"),
        "momentum_weight": options.get("momentum_weight"),
        "division_area_band": _division_area_band(options),
        # Not a setting: the division cone compares axial angles modulo 180.
        # Outputs tracked before that fix, under the raw difference, record no such key,
        # so they read as changed settings and re-track once.
        "division_angle": "axial",
        **({"tracked_span": [int(span[0]), int(span[1])]} if span is not None else {}),
    }


def _split_is_complete(
    output_dir: Path,
    *,
    expected: int,
    inputs: list[Path] | None = None,
    params: Mapping[str, Any] | None = None,
    force: bool = False,
    span: tuple[int, int] | None = None,
) -> ResumeDecision:
    """Is this split's tracking output already there, in full?

    Reads ``tracking_manifest.json`` — which the stage already writes BESIDE the
    outputs, recording ``num_files`` — and checks it against the timepoint CSVs
    actually present. The manifest is deleted along with the outputs, so unlike
    the old sibling checkpoint it cannot describe work that no longer exists.

    The record's layout must be the one asked for: with ``span``,
    the whole-movie marker over that span; without, no marker. An unsplit run
    over the same frames is otherwise complete for a whole-movie tracking and
    would resume without the marker every reader asks, and a whole-movie record
    would stand for an unsplit run once the splits are removed.
    """
    if force:
        return ResumeDecision(False, FORCED_REASON)
    manifest_path = output_dir.parent / TRACKING_MANIFEST_NAME
    if not manifest_path.is_file():
        return ResumeDecision(False, "no tracking manifest")
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return ResumeDecision(False, f"unreadable manifest ({exc})")
    if not isinstance(data, dict) or not data.get("completed"):
        return ResumeDecision(False, "manifest does not record completion")
    recorded_layout = tracked_layout(output_dir.parent, of="tracking")
    if span is not None and (
        not recorded_layout.whole_movie or recorded_layout.span != tuple(span)
    ):
        return ResumeDecision(
            False,
            f"not a tracking over the declared split span {span[0]}-{span[1]}",
        )
    if span is None and recorded_layout.whole_movie:
        return ResumeDecision(
            False, "a whole-movie tracking, and no split span is declared now"
        )

    recorded = data.get("num_files")
    if isinstance(recorded, int) and expected and recorded != expected:
        return ResumeDecision(
            False, f"manifest covers {recorded} file(s), {expected} requested"
        )
    if not output_dir.is_dir():
        return ResumeDecision(False, "output directory missing")
    # The EXPECTED files by name, not "how many CSVs are in here". A count over
    # every .csv is satisfied by any file that happens to be one: delete
    # tracking_table_time1.csv, leave a backup.csv beside it, and the count is
    # unchanged, so run and preview skipped an incomplete split — while
    # `verify_tracking_outputs`, which does check the canonical names, reported the
    # gap that re-running could not then repair without --force.
    n_expected = recorded if isinstance(recorded, int) else expected
    missing = [
        f"tracking_table_time{tp}.csv"
        for tp in range(n_expected or 0)
        if not (output_dir / f"tracking_table_time{tp}.csv").is_file()
    ]
    if missing:
        return ResumeDecision(
            False,
            f"{len(missing)} timepoint table(s) missing (e.g. {missing[0]})",
        )
    present = n_expected or 0

    # R5 — the inputs must still be the ones these outputs were computed from.
    # Re-segmenting a position and re-running tracking used to skip: the outputs
    # existed, but the masks behind them no longer did. Absent on a pre-R5
    # manifest, in which case there is nothing to compare and the count check
    # above stands alone.
    # Through `inputs_fingerprint_matches`, not a bare `!=`: the hash's VALUE
    # changed when the mtime grid went in, and the matcher accepts the
    # older spelling so the upgrade does not re-track every position once.
    recorded_fp = data.get("inputs_fingerprint") or ""
    if recorded_fp and inputs and not inputs_fingerprint_matches(recorded_fp, inputs):
        return ResumeDecision(False, "segmentation masks changed since tracking")

    # Stage params — the [INV-21] tier this manifest was missing. Without it,
    # editing max_distance/max_angle/momentum and re-running SKIPPED every split
    # and silently kept tracks computed under the old settings. Absent on a
    # manifest written before this landed, in which case the checks above stand
    # alone rather than invalidating work that is probably fine.
    recorded_params = data.get("params_sha256") or ""
    if (
        recorded_params
        and params is not None
        and fingerprint_params(params) != recorded_params
    ):
        return ResumeDecision(False, "tracking settings changed since these outputs")

    return ResumeDecision(True, f"{present} timepoint CSV(s) present")


def _best_relative(path: Path, base: Path) -> Path:
    try:
        return path.resolve().relative_to(base.resolve())
    except ValueError:
        return path


# ---------------------------------------------------------------------------
# Channel / position processing
# ---------------------------------------------------------------------------


def _resolve_mask_groups(
    channel_dir: Path,
    split_ranges: list[tuple[str, int, int]],
    *,
    frame_range: tuple[int, int] | None,
    test_frame_count: int | None,
) -> dict[str, list[Path]]:
    """Split→files grouping for a channel, after test-mode last-N reduction.

    Shared by ``_process_channel`` (run) and ``verify_tracking_outputs``
    ([INV-11]) so both agree on the exact per-split frame scope — the run writes
    one ``tracking_table_time{tp}.csv`` per file here, and verify expects exactly
    those. Returns ``{}`` when there are no mask files (the channel dir is missing
    or empty).

    With ``split_ranges`` declared there is ONE group, the root (``""``): every
    numbered mask inside the declared split span (`io.splits.tracked_span`, the
    first split's start to the last split's end within ``frame_range``), frames
    between splits included, so each medium switch is tracked through. Splits are cut from the one lineage table downstream. Without
    a declaration, legacy nested ``<channel>/<split>/`` mask folders still group
    by folder.
    """
    if not channel_dir.is_dir():
        return {}
    span = tracked_span(split_ranges, frame_range)
    if span is not None:
        groups = _collect_mask_files(
            channel_dir,
            [(_SPAN_GROUP, *span)],
            frame_range=frame_range,
        )
        # A file with no frame number cannot be placed in the span; the legacy
        # by-folder fallback would make it a split of its own.
        unplaced = sum(len(v) for k, v in groups.items() if k != _SPAN_GROUP)
        if unplaced:
            logger.warning(
                "%s: %d mask file(s) with no frame number left out of the tracked "
                "span %d-%d",
                channel_dir,
                unplaced,
                *span,
            )
        groups = {"": groups[_SPAN_GROUP]} if groups.get(_SPAN_GROUP) else {}
    else:
        groups = _collect_mask_files(
            channel_dir,
            split_ranges,
            frame_range=frame_range,
        )
    if not groups:
        return {}
    if test_frame_count is not None:
        # Restrict to the last N frames across all groups
        all_files: list[Path] = []
        for files in groups.values():
            all_files.extend(files)

        def _fn(p: Path) -> tuple[int, str]:
            try:
                return (_frame_number_strict(p), p.name)
            except ValueError:
                return (10**9, p.name)

        all_sorted = sorted(all_files, key=_fn)
        keep = set(all_sorted[-test_frame_count:])
        groups = {k: [f for f in v if f in keep] for k, v in groups.items()}
        groups = {k: v for k, v in groups.items() if v}
    return groups


def _root_span(
    split_ranges: list[tuple[str, int, int]],
    frame_range: tuple[int, int] | None,
    groups: Mapping[str, list[Path]],
    test_frame_count: int | None,
) -> tuple[int, int] | None:
    """The span the root group's record carries: run, verify and preview alike.

    The declared split span (`io.splits.tracked_span`), or ``None`` with no split
    declared. A ``--test`` run keeps only the last frames, so its record names
    the frames it tracked, never the span it did not.
    """
    span = tracked_span(split_ranges, frame_range)
    files = groups.get("", [])
    if span is None or test_frame_count is None or not files:
        return span
    return _frame_number_strict(files[0]), _frame_number_strict(files[-1])


#: The group key `_resolve_mask_groups` collects the declared split span under: no
#: folder name can be it, so a legacy unnumbered mask's folder never joins it.
_SPAN_GROUP = "\x00span"


def _split_output_dir(channel_output: Path, split_name: str) -> Path:
    """tracking_output dir for a split. Shared by run + verify so the path
    layout (root vs ``<split>/`` subdir) can't drift between them."""
    if split_name == "":
        return channel_output / TRACKING_OUTPUT_DIR
    return channel_output / _sanitize_split_dir(split_name) / TRACKING_OUTPUT_DIR


def _process_channel(
    pos: str,
    channel: str,
    masks_root: Path,
    tracking_root: Path,
    source_dir: Path,
    split_ranges: list[tuple[str, int, int]],
    options: dict[str, Any],
    max_distance: int,
    max_angle: int,
    *,
    test_frame_count: int | None = None,
    resume: bool = True,
    force: bool = False,
    frame_range: tuple[int, int] | None = None,
    worked: list[str] | None = None,
    pack: _PackReader | None = None,
) -> bool:
    t0 = time.monotonic()
    channel_dir = masks_root / pos / channel
    if not channel_dir.is_dir():
        logger.warning("Masks directory not found: %s", channel_dir)
        return False

    groups = _resolve_mask_groups(
        channel_dir,
        split_ranges,
        frame_range=frame_range,
        test_frame_count=test_frame_count,
    )
    if not groups:
        logger.warning("No mask files found in %s/%s", pos, channel)
        return False
    # With splits declared the root group is the one tracking over their span.
    span = _root_span(split_ranges, frame_range, groups, test_frame_count)

    if test_frame_count is not None:
        total = sum(len(v) for v in groups.values())
        logger.info("Test mode: %s/%s restricted to %d frames", pos, channel, total)

    channel_output = tracking_root / pos / channel
    channel_output.mkdir(parents=True, exist_ok=True)

    any_success = False

    # Root (unsplit) files
    root_files = groups.pop("", [])
    # One dashboard bar spans every timepoint this channel will process.
    tp_total = len(root_files) + sum(len(f) for f in groups.values())
    tp_done = 0
    if root_files:
        ok = _process_split(
            root_files,
            _split_output_dir(channel_output, ""),
            split_label=None,
            source_dir=source_dir,
            options=options,
            max_distance=max_distance,
            max_angle=max_angle,
            resume=resume,
            force=force,
            progress_offset=tp_done,
            progress_total=tp_total,
            worked=worked,
            span=span,
            pack=pack,
        )
        tp_done += len(root_files)
        if ok:
            any_success = True

    # Named splits
    for split_name, split_files in sorted(groups.items()):
        if not split_files:
            continue
        ok = _process_split(
            split_files,
            _split_output_dir(channel_output, split_name),
            split_label=split_name,
            source_dir=source_dir,
            options=options,
            max_distance=max_distance,
            max_angle=max_angle,
            resume=resume,
            force=force,
            progress_offset=tp_done,
            progress_total=tp_total,
            worked=worked,
            pack=pack,
        )
        tp_done += len(split_files)
        if ok:
            any_success = True

    logger.info("%s/%s done in %.1fs", pos, channel, time.monotonic() - t0)
    return any_success


# ---------------------------------------------------------------------------
# Output contract
# ---------------------------------------------------------------------------


def verify_tracking_outputs(
    config: Mapping[str, Any],
    positions: list[str],
    channels: list[str],
    tracking_root: Path,
    masks_root: Path,
    *,
    split_ranges: list[tuple[str, int, int]] | None = None,
    frame_ranges: Mapping[str, tuple[int, int] | None] | None = None,
    test_frame_count: int | None = None,
) -> dict[str, Any]:
    """Verify every expected timepoint CSV exists, over the run's own scope.

    [INV-11]: ``_resolve_mask_groups`` gives each split's frames from the masks, as in
    the run, and each split must have ``tracking_table_time{0..N-1}.csv``. One file
    would not be enough, because a run that stopped after the first frame leaves one.

    The masks cannot tell this run's files from an earlier run's. Each split's
    ``tracking_manifest.json`` is therefore read too, through ``_split_is_complete``,
    which resuming also uses. It finds a position that was segmented again after it was
    tracked.

    A split without a manifest is older than the manifests and is not reported.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`); the
            `tracking` section and the sample sheet's per-position channel declaration
            are read.
        positions: The position names to check (`PosNN`), already reduced for test mode
            by the caller.
        channels: The channel names to check (tracking's channel selection).
        tracking_root: The tracking output root (`Tracking/`, or
            `Tracking/Verifications/` for a test run); each channel is read at
            `<root>/<position>/<channel>/`.
        masks_root: The `Segmentation_masks/` root the expected per-split frame scope is
            derived from.
        split_ranges: `(label, start frame, end frame)` per split, from
            `_resolve_split_ranges`. `None` or empty groups the masks by the split
            subdirectory they are in.
        frame_ranges: Position -> the experiment's `(start, end)` frame range there; a
            position absent or mapped to `None` takes every mask.
        test_frame_count: In test mode, how many frames are kept: the last N mask frames
            across all splits (`run()` passes 10). `None` keeps every frame.
    """
    found: list[str] = []
    missing: list[str] = []
    stale: list[str] = []

    # run() refuses an invalid tracking setting, so nothing can be certified
    # against it, and no manifest can be compared with it.
    try:
        limits: tuple[int, int] | None = _tracking_limits(config)
    except ValueError as exc:
        limits = None
        missing.append(f"tracking settings: {exc}")

    # [INV-11] mirrors run: a (position, channel) never acquired is not part of
    # run()'s scope, so it must not be part of the verifier's either — but a
    # channel the metadata DECLARES and the tree does not hold is a dropped
    # acquisition that run() fails on, so it is reported here rather than
    # quietly left out of the scope it would otherwise shrink.
    jobs, _not_acquired, missing_declared = resolve_channel_scope(
        config, positions, channels
    )
    for label in missing_declared:
        missing.append(f"{label}: images missing for a declared multi-strain channel")
    if not jobs:
        missing.append(
            f"no position/channel has source images to track "
            f"({len(positions)} position(s) x {len(channels)} channel(s))"
        )
    for pos, channel in jobs:
        channel_dir = masks_root / pos / channel
        frame_range = (frame_ranges or {}).get(pos)
        groups = _resolve_mask_groups(
            channel_dir,
            split_ranges or [],
            frame_range=frame_range,
            test_frame_count=test_frame_count,
        )
        span = _root_span(split_ranges or [], frame_range, groups, test_frame_count)
        channel_output = tracking_root / pos / channel
        if not groups:
            # No masks to track here → the run produced no output for this
            # channel. Report it rather than vacuously passing.
            missing.append(f"{pos}/{channel}: no mask frames to track")
            continue
        for split_name, files in sorted(groups.items()):
            out_dir = _split_output_dir(channel_output, split_name)
            label = f"{pos}/{channel}" + (f"/{split_name}" if split_name else "")
            n_expected = len(files)
            n_present = sum(
                1
                for tp in range(n_expected)
                if (out_dir / f"tracking_table_time{tp}.csv").exists()
            )
            entry = f"{label}: {n_present}/{n_expected} timepoint CSV(s)"
            if n_present == n_expected:
                found.append(entry)
            else:
                missing.append(
                    entry
                    + _per_split_note(channel_output, split_name, bool(split_ranges))
                )
            if (
                limits is not None
                and (out_dir.parent / TRACKING_MANIFEST_NAME).is_file()
            ):
                # Same params run() would use, so verify and run cannot disagree
                # about whether these outputs match the CURRENT settings ([INV-11]).
                root_span = span if split_name == "" else None
                options = _tracking_options(config)
                images = _phase_images(config, pos) if _by_packtrack(options) else None
                decision = _split_is_complete(
                    out_dir,
                    expected=n_expected,
                    inputs=_tracking_inputs(files, images),
                    params=_tracking_job_params(*limits, options, span=root_span),
                    span=root_span,
                )
                if not decision.complete:
                    stale.append(f"{label}: {decision.reason}")

    return {
        "found": found,
        "missing": missing,
        "stale_jobs": stale,
        "complete": len(missing) == 0 and not stale,
    }


def _per_split_note(channel_output: Path, split_name: str, declared: bool) -> str:
    """``"; <PER_SPLIT_TRACKING_NOTE>"`` for a root job beside per-split tracking.

    With splits declared the job is the channel root (``split_name`` empty, the
    declared span); a channel an older tracking wrote per split has none, and
    is not "missing" but in the older layout, which the run re-tracks. Empty otherwise, and with no split declared, where the root
    job is the unsplit run and re-tracking gives no whole-movie tree.
    """
    if not declared or split_name or not tracked_per_split(channel_output):
        return ""
    return f"; {PER_SPLIT_TRACKING_NOTE}"


def preview_resume(config: Mapping[str, Any], *, test: bool = False) -> ResumePreview:
    """How many splits a re-run would SKIP, and how many it would redo.

    Read by ``friendchip plan``. Asks :func:`_split_is_complete`, the same
    decision ``_process_split`` makes, over the same ``_resolve_mask_groups`` the run and
    verifier share ([INV-11]); never a second enumeration. Stats every mask frame, so
    do not call per job. An absent masks tree is ``unknown`` with a note, not "redo all".

    Args:
        config: The experiment config: the source directory, position selection,
            tracking's channel selection, split ranges, frame ranges and the `tracking`
            section.
        test: Preview the test-mode run (the highest-numbered position, the last 10 mask
            frames across all splits, under `Tracking/Verifications/`) instead of the
            full one.
    """
    src_raw = source_directory(config)
    if not src_raw:
        return ResumePreview("tracking", note="source_directory is not set")
    src = Path(src_raw).expanduser()
    masks_root = src / SEGMENTATION_DIR_NAME
    if not masks_root.is_dir():
        return ResumePreview(
            "tracking", note=f"no segmentation masks yet at {masks_root}"
        )

    positions = _test_reduce_positions(_resolve_positions(config), test=test)
    channels = _resolve_channels(config, "tracking")
    tracking_root = (
        src / "Tracking" / VERIFICATIONS_DIR_NAME if test else src / "Tracking"
    )
    split_ranges = _resolve_split_ranges(config)
    frame_ranges = _frame_ranges(config, positions)
    test_frame_count = TEST_FRAME_COUNT if test else None

    try:
        limits = _tracking_limits(config)
    except ValueError as exc:
        return ResumePreview("tracking", note=f"tracking would refuse to run: {exc}")
    options = _tracking_options(config)

    jobs, _not_acquired, missing_declared = resolve_channel_scope(
        config, positions, channels
    )

    skip = redo = unknown = 0
    reasons: list[str] = []
    # A declared-but-absent acquisition is what run() REFUSES on, so the preview
    # must not answer for it: it is unknown, and it is named.
    for label in missing_declared:
        unknown += 1
        if len(reasons) < _PREVIEW_REASON_SAMPLE:
            reasons.append(
                f"{label}: images missing for a declared multi-strain channel"
            )
    for pos, channel in jobs:
        groups = _resolve_mask_groups(
            masks_root / pos / channel,
            split_ranges or [],
            frame_range=frame_ranges.get(pos),
            test_frame_count=test_frame_count,
        )
        if not groups:
            unknown += 1
            continue
        span = _root_span(
            split_ranges or [], frame_ranges.get(pos), groups, test_frame_count
        )
        images = _phase_images(config, pos) if _by_packtrack(options) else None
        for split_name, files in sorted(groups.items()):
            out_dir = _split_output_dir(tracking_root / pos / channel, split_name)
            root_span = span if split_name == "" else None
            decision = _split_is_complete(
                out_dir,
                expected=len(files),
                inputs=_tracking_inputs(files, images),
                params=_tracking_job_params(*limits, options, span=root_span),
                force=force_recompute(config),
                span=root_span,
            )
            if decision.complete:
                skip += 1
                continue
            redo += 1
            label = f"{pos}/{channel}" + (f"/{split_name}" if split_name else "")
            if len(reasons) < _PREVIEW_REASON_SAMPLE:
                note = _per_split_note(
                    tracking_root / pos / channel, split_name, bool(split_ranges)
                )
                reasons.append(f"{label}: {decision.reason}{note}")

    return ResumePreview(
        "tracking", skip=skip, redo=redo, unknown=unknown, reasons=tuple(reasons)
    )


def verify_outputs(config: Mapping[str, Any], *, test: bool = False) -> dict[str, Any]:
    """Thin wrapper so registry.verify_stage can call verification with just config.

    Args:
        config: The experiment config: the source directory, position selection,
            tracking's channel selection, split ranges, frame ranges and the `tracking`
            section.
        test: Check what a `test=True` run writes (under `Tracking/Verifications/`)
            instead of the full run's outputs. The scope is `run()`'s own ([INV-11]).
    """
    src = Path(source_directory(config)).expanduser()
    positions = _resolve_positions(config)
    channels = _resolve_channels(config, "tracking")
    # [INV-11] same test-mode reduction as run(), via _test_reduce_positions.
    positions = _test_reduce_positions(positions, test=test)
    masks_root = src / SEGMENTATION_DIR_NAME
    tracking_root = (
        src / "Tracking" / VERIFICATIONS_DIR_NAME if test else src / "Tracking"
    )
    return verify_tracking_outputs(
        config,
        positions,
        channels,
        tracking_root,
        masks_root,
        split_ranges=_resolve_split_ranges(config),
        frame_ranges=_frame_ranges(config, positions),
        test_frame_count=TEST_FRAME_COUNT if test else None,
    )


# ---------------------------------------------------------------------------
# Config helpers
# ---------------------------------------------------------------------------


def _frame_ranges(
    config: Mapping[str, Any], positions: Iterable[str]
) -> dict[str, tuple[int, int] | None]:
    """``{position: the experiment's frame range there}``, via the shared door.

    Tracking used to read its own ``tracking.frame_range`` (retired)
    and never the experiment's range: every other stage up to it takes the
    Mark-and-Find group's export window, and tracking took every mask on disk.
    """
    return {pos: _resolve_frame_range_for_position(config, pos) for pos in positions}


def _tracking_options(config: Mapping[str, Any]) -> dict[str, Any]:
    """The tracking options every worker is handed, the two switches resolved.

    ``use_gpu`` and ``use_momentum`` go through `config_switch`: copied raw, a
    quoted ``"false"`` reached the worker's ``bool()`` as on. Raises
    `ValueError` naming the key; `_tracking_limits` calls this, so run, verify and
    the preview refuse it alike.
    """
    tracking = _section(config, "tracking")
    options: dict[str, Any] = dict(_TRACKING_OPTION_DEFAULTS)
    for key in ("use_gpu", "use_momentum"):
        options[key] = config_switch(
            config, f"tracking.{key}", default=bool(_TRACKING_OPTION_DEFAULTS[key])
        )
    options["method"] = config_choice(config, "tracking.method")
    for key in ("momentum_weight", "division_area_band"):
        if key in tracking:
            options[key] = tracking[key]
    return options


# ---------------------------------------------------------------------------
# Parallel worker adapter
# ---------------------------------------------------------------------------


def _track_channels_job(
    job: tuple[str, tuple[str, ...]],
    *,
    masks_root: Path,
    tracking_root: Path,
    source_dir: Path,
    split_ranges: list[tuple[str, int, int]],
    options: dict[str, Any],
    max_distance: int,
    max_angle: int,
    test_frame_count: int | None,
    resume: bool,
    frame_ranges: Mapping[str, tuple[int, int] | None],
    plan: GpuExecutionPlan,
    force: bool = False,
    pack_sources: Mapping[str, PackSource] | None = None,
) -> list[tuple[str, bool, bool]]:
    """Single-arg adapter so ``run_jobs_parallel`` can drive ``_process_channel``.

    A STRACK job is one channel. A PackTrack job is a position with all its channels, one
    after the other, because they share the image motion.

    Module-level (picklable by reference) for the out-of-process backends. When
    ``plan.init_gpu_in_worker`` is set the worker runs out-of-process and owns its own
    CUDA context: it imports CuPy, then ``_apply_worker_caps`` caps real VRAM
    ([INV-14] — nothing outside the worker enforces VRAM) and pins its CPU thread
    pools ([INV-17]) so co-scheduled positions fill the cores without the numpy/BLAS
    pools oversubscribing, then it JIT-warms the kernels, and ``options["use_gpu"]``
    is overwritten with the per-worker result. For an in-process backend
    (thread/serial) the main process already detected and warmed the shared context,
    so the worker trusts the ``options`` it was handed. Returns ``(label, ok,
    changed)`` per channel so the caller can attribute per-job success without needing the job
    to be hashable; ``changed`` is False when every split resumed.
    """
    pos, channels = job
    opts = dict(options)
    # A CPU plan never sets init_gpu_in_worker, but the user's request is honoured
    # here too so a worker cannot switch the GPU back on behind a `use_gpu: false`.
    if plan.init_gpu_in_worker and opts.get("use_gpu", True):
        if _ensure_cupy():
            _apply_worker_caps(plan)
            opts["use_gpu"] = _warmup_gpu_kernels()
        else:
            opts["use_gpu"] = False
    source = (pack_sources or {}).get(pos)
    pack = _PackReader(source, keep=len(channels) > 1) if source is not None else None
    done: list[tuple[str, bool, bool]] = []
    for channel in channels:
        worked: list[str] = []
        try:
            ok = _process_channel(
                pos=pos,
                channel=channel,
                masks_root=masks_root,
                tracking_root=tracking_root,
                source_dir=source_dir,
                split_ranges=split_ranges,
                options=opts,
                max_distance=max_distance,
                max_angle=max_angle,
                test_frame_count=test_frame_count,
                resume=resume,
                force=force,
                frame_range=frame_ranges.get(pos),
                worked=worked,
                pack=pack,
            )
        except Exception as exc:
            if len(channels) == 1:
                raise
            # One channel's failure is its own: the position's others are tracked.
            logger.exception("Error tracking %s/%s: %s", pos, channel, exc)
            ok, worked = False, [channel]
        done.append((f"{pos}/{channel}", ok, bool(worked)))
    return done


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def _warn_retired_split_selection(config: Mapping[str, Any]) -> None:
    """Say so when a config still holds the retired ``tracking.selected_splits``.

    Retired in the default_config key audit (REMOVED_KEYS): a config that
    held it tracked only the named splits, so a run that now covers every split says
    that, instead of widening the scope in silence. The analyses' own choice is
    ``growth_analysis.selected_splits``.
    """
    held = _section(config, "tracking")
    if held.get("selected_splits"):
        logger.warning(
            "tracking.selected_splits is retired and ignored: tracking runs every "
            "split (%s). Restrict the analyses with growth_analysis.selected_splits "
            "instead; `friendchip migrate` removes the stale key.",
            held.get("selected_splits"),
        )


def _skip_sentence(declared_absent: list[str], not_acquired: list[str]) -> str:
    """``"N declared absent (..), M not acquired (..)"``, a zero count left out.

    The skip list from ``resolve_channel_scope`` holds both kinds; the sheet's
    declared absence is not "not acquired".
    """
    parts = []
    if declared_absent:
        parts.append(
            f"{len(declared_absent)} declared absent ({', '.join(declared_absent)})"
        )
    if not_acquired:
        parts.append(f"{len(not_acquired)} not acquired ({', '.join(not_acquired)})")
    return ", ".join(parts)


def run(
    config: Mapping[str, Any],
    *,
    test: bool = False,
    progress_callback: ProgressCallback | None = None,
) -> StageResult:
    """Track each channel's masks with STRACK, once per (position, channel).

    With `splits.split_ranges` declared, each (position, channel) is tracked once
    over the declared split span (the first split's start to the last split's
    end, within the position's export range) into the channel root's
    `tracking_output/`, its `tracking_manifest.json` carrying the whole-movie
    layout marker and the span; no `<split>/` folder is written, and one an
    earlier per-split run left is not touched (lineage names it superseded).
    Moving a split inside the span re-tracks nothing; changing the span
    re-tracks the movie. Without a declaration the unsplit run
    tracks the export range, as before.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`);
            `paths.source_directory`, the position and channel selections, the split
            ranges, the frame ranges and the `tracking` section are read.
        test: Test mode (`--test`): the highest-numbered position and the last 10 mask
            frames a full run tracks, under `Tracking/Verifications/`. Never resumes.
        progress_callback: Called with each progress message (one string) on the driver;
            `None` sends them to the log at INFO instead.
    """
    t_start = time.monotonic()
    _warn_retired_split_selection(config)

    src_dir_str = source_directory(config)
    if not src_dir_str:
        return StageResult("tracking", 1, "paths.source_directory is not set")
    source_dir = Path(src_dir_str).expanduser()
    if not source_dir.is_dir():
        return StageResult("tracking", 1, f"Source directory not found: {source_dir}")

    positions = _resolve_positions(config)
    channels = _resolve_channels(config, "tracking")
    if not positions:
        return StageResult(
            "tracking", 1, "No positions selected in config (positions.selected)"
        )
    if not channels:
        return StageResult(
            "tracking", 1, "No channels selected in config (channels.selected)"
        )

    masks_root = source_dir / SEGMENTATION_DIR_NAME
    if not masks_root.is_dir():
        return StageResult(
            "tracking", 1, f"Segmentation masks directory not found: {masks_root}"
        )

    split_ranges = _resolve_split_ranges(config)
    # Refused here, before anything is written or probed: a bad value used to be
    # clamped to 0 without a word, or fail every job alike in its worker.
    # The switches are resolved inside the same try.
    try:
        max_distance, max_angle = _tracking_limits(config, warn=True)
        options = _tracking_options(config)
    except ValueError as exc:
        return StageResult("tracking", 1, str(exc))

    # [INV-11] test-mode position reduction shared with verify_outputs.
    positions = _test_reduce_positions(positions, test=test)
    frame_ranges = _frame_ranges(config, positions)
    if test:
        tracking_root = source_dir / "Tracking" / VERIFICATIONS_DIR_NAME
        test_frame_count = TEST_FRAME_COUNT
        logger.info(
            "Test mode: position=%s, max_frames=%d, output=%s",
            positions[0],
            test_frame_count,
            tracking_root,
        )
    else:
        tracking_root = source_dir / "Tracking"
        test_frame_count = None

    tracking_root.mkdir(parents=True, exist_ok=True)

    # Test mode never resumes: it deliberately processes a reduced frame set, so a
    # manifest from it would describe a subset that a later full run must not honour.
    resume = not test
    # --force reaches the split decision itself (not just `resume=False`), so the
    # log says WHY each split is redone rather than going quiet.
    force = force_recompute(config)
    if force:
        logger.info("--force: every split is re-tracked, whatever its manifest says")

    # GPU capability gate. A real GPU run needs both CuPy to import *and* its
    # kernels to JIT-compile (bioio ships cupy for device detection only, without
    # the CUDA headers nvrtc needs — so the import succeeds but the compile does
    # not). Probe both here so the backend choice and the CPU fallback are
    # deterministic. On an out-of-process backend each worker rebuilds its own
    # context, so we release the probe's device memory and let the main process
    # hold only the small primary context while N workers share the card.
    compute_cfg = _section(config, "compute")
    requested_backend = _resolve_backend(None, compute_cfg)
    out_of_process = requested_backend in ("native", "process")
    by_packtrack = _by_packtrack(options)
    gpu_requested = bool(options.get("use_gpu", True)) and not by_packtrack
    if by_packtrack:
        logger.info("tracking.method=packtrack runs on the CPU; the GPU is not probed")
    elif not gpu_requested:
        logger.info("tracking.use_gpu=false: CPU path forced, the GPU is not probed")
    gpu_available = gpu_requested and _ensure_cupy()
    if gpu_available:
        gpu_available = _warmup_gpu_kernels()
    if gpu_available and out_of_process and _cp is not None:
        with contextlib.suppress(Exception):
            _cp.get_default_memory_pool().free_all_blocks()

    # A co-culture experiment may contain monoculture positions. Tracking a
    # channel that was never acquired there is "does not apply", not "failed" —
    # the full cross product made five such positions abort the whole stage.
    jobs, not_acquired, missing_declared = resolve_channel_scope(
        config, positions, channels
    )
    if missing_declared:
        # Declared multi-strain but the images are absent: a dropped acquisition,
        # not a monoculture. Loud, per the guard's own contract.
        return StageResult(
            "tracking",
            1,
            "Images missing for position/channel(s) the metadata declares "
            f"multi-strain: {', '.join(missing_declared)}",
            details={"missing_but_declared": missing_declared},
        )
    # One list from the door; told apart here so a declared absence is not
    # called "not acquired" while its Tiff exists.
    declared_absent, never_acquired = split_skipped_channels(config, not_acquired)
    skip_note = _skip_sentence(declared_absent, never_acquired)
    if not_acquired:
        logger.info("Skipping position/channel(s): %s", skip_note)
        if progress_callback:
            progress_callback(f"Skipping position/channel(s): {skip_note}")
    if not jobs:
        return StageResult(
            "tracking",
            1,
            "No position/channel has source images to track "
            f"({len(positions)} position(s) × {len(channels)} channel(s) all absent)",
        )

    # PackTrack reads each position's Phase images. A position whose images cannot be used
    # fails by name and the others go on.
    pack_sources: dict[str, PackSource] = {}
    refused: list[str] = []
    if by_packtrack:
        wanted = list(dict.fromkeys(pos for pos, _ in jobs))
        # raw-pool-exempt: folder listings on a network share overlap; not a job loop
        with ThreadPoolExecutor(max_workers=_n_workers(len(wanted), cap=6)) as pool:
            sources = list(pool.map(partial(_pack_source, config), wanted))
        for pos, source in zip(wanted, sources, strict=True):
            if isinstance(source, str):
                logger.error("%s: %s", pos, source)
                refused.append(f"{pos} ({source})")
            else:
                pack_sources[pos] = source
        jobs = [job for job in jobs if job[0] in pack_sources]
        if not jobs:
            return StageResult(
                "tracking", 1, f"Tracking refused for: {', '.join(refused)}"
            )
    # One job per channel; PackTrack takes a position's channels together.
    work = [
        (pos, tuple(ch for p, ch in jobs if p == pos))
        for pos in dict.fromkeys(pos for pos, _ in jobs)
    ]
    if not by_packtrack:
        work = [(pos, (ch,)) for pos, ch in jobs]

    # Centralised probe->size->cap (`_plan_gpu_execution`, shared with segmentation).
    # GPU path: multi-process, concurrency = min(VRAM, cores, RAM) bounded by
    # ``compute.max_gpu_jobs``, real VRAM capped in each worker ([INV-14]), each
    # worker warming its own CUDA context. CPU fallback: the configured backend
    # (native by default), cap 4 — the CPU path is numpy/Python under the GIL, so a
    # thread pool ran the positions one after another.
    plan = _plan_gpu_execution(
        config,
        on_gpu=gpu_available and out_of_process,
        n_jobs=len(work),
        positions=positions,
        budget=TRACKING_BUDGET,
        # PackTrack has no GPU path: one single-threaded job per core, held by RAM.
        cpu_fallback_cap=_n_workers(len(work), cap=len(work)) if by_packtrack else 4,
        cpu_fallback_backend=None,
    )
    # The device is the PLAN's, never the probe's: the fallback (a thread/serial
    # backend, or an allocation naming 0 GPUs) sizes and caps no VRAM, so a job may
    # touch the GPU only when the plan put it there.
    options["use_gpu"] = plan.on_gpu
    # A resolved `serial` stays serial; the CPU fallback's None resolves to the
    # configured backend inside run_jobs_parallel.
    backend = "serial" if requested_backend == "serial" else plan.backend
    # Momentum is numpy on both paths (see _apply_motion_prior), so it is
    # NOT switched off with the GPU: a CPU-only box must track the same way.
    compute_label = (
        "GPU (CuPy)"
        if plan.on_gpu
        else "CPU (tracking.method=packtrack)"
        if by_packtrack
        else "CPU (tracking.use_gpu=false)"
        if not gpu_requested
        else f"CPU (GPU visible; backend={requested_backend} / allocation plans the "
        "CPU fallback)"
        if gpu_available
        else "CPU"
    )

    settings = (
        PACKTRACK_LINKING
        if by_packtrack
        else f"momentum={options.get('use_momentum', False)}, "
        f"max_dist={max_distance}, max_angle={max_angle}"
    )
    logger.info(
        "Tracking: compute=%s, %s, backend=%s, %s=%d",
        compute_label,
        settings,
        backend or "native",
        # The CPU fallback's cap is a CPU worker count, not GPU jobs.
        "gpu_jobs" if plan.on_gpu else "cpu_jobs",
        plan.cap,
    )
    if progress_callback:
        progress_callback(
            f"Tracking: compute={compute_label}, "
            + (
                "method=packtrack, "
                if by_packtrack
                else f"momentum={'on' if options.get('use_momentum') else 'off'}, "
            )
            + f"{len(positions)} position(s) × {len(channels)} channel(s)"
        )

    ram_per_job = plan.ram_per_job_bytes
    if by_packtrack and ram_per_job is not None:
        ram_per_job += PACK_KEEP_BYTES

    def _report_channels(_job: Any, done: list[tuple[str, bool, bool]]) -> None:
        for label, _ok, _changed in done:
            _emit(progress_callback, f"Tracking {label} — done")

    failed: list[str] = list(refused)
    #: Did any job do work rather than resume? Reported, never read ([INV-21]).
    outputs_changed = False
    try:
        results, exec_failures = run_jobs_parallel(
            work,
            partial(
                _track_channels_job,
                masks_root=masks_root,
                tracking_root=tracking_root,
                source_dir=source_dir,
                split_ranges=split_ranges,
                options=options,
                max_distance=max_distance,
                max_angle=max_angle,
                test_frame_count=test_frame_count,
                resume=resume,
                force=force,
                frame_ranges=frame_ranges,
                plan=plan,
                pack_sources=pack_sources,
            ),
            config=config,
            backend=backend,
            num_gpus=plan.num_gpus,
            cap=plan.cap,
            ram_per_job_bytes=ram_per_job,
            on_result=_report_channels,
            progress_callback=progress_callback,
        )
        for label, ok, changed in (one for job in results for one in job):
            if not ok:
                failed.append(label)
            outputs_changed = outputs_changed or changed
        for job, exc in exec_failures:
            labels = [f"{job[0]}/{channel}" for channel in job[1]]
            logger.error("Error tracking %s: %s", ", ".join(labels), exc)
            failed.extend(labels)
            outputs_changed = True  # a worker that died may have written part
    finally:
        try:
            torch_mod = sys.modules.get("torch")
            if (
                torch_mod
                and hasattr(torch_mod, "cuda")
                and torch_mod.cuda.is_available()
            ):
                torch_mod.cuda.empty_cache()
        except Exception:  # noqa: BLE001 - cleanup
            pass
        gc.collect()

    elapsed = time.monotonic() - t_start
    verification = verify_tracking_outputs(
        config,
        positions,
        channels,
        tracking_root,
        masks_root,
        split_ranges=split_ranges,
        frame_ranges=frame_ranges,
        test_frame_count=test_frame_count,
    )

    if failed:
        msg = f"Tracking failed for: {', '.join(failed)}"
        logger.warning(msg)
        return StageResult(
            "tracking",
            1,
            msg,
            details={
                "failed": failed,
                "elapsed_s": round(elapsed, 1),
                "compute_device": compute_label,
                "outputs_changed": outputs_changed,
                **verification,
            },
        )

    # `found` carries ONE entry per (position, channel, SPLIT) — the label built
    # in `verify_tracking_outputs` appends the split name — while `not_acquired`
    # below is per (position, channel). Naming the split-scoped unit keeps one
    # sentence from reporting two denominators under one noun: on a 20x3
    # experiment with 3 splits this read "180 position/channel(s) done, 3 not
    # acquired", i.e. 180 of 183, when there are only 60 position/channels.
    msg = (
        f"Tracking complete in {elapsed:.1f}s — "
        f"{len(verification['found'])} position/channel/split output(s) done"
    )
    if verification["missing"]:
        msg += f", {len(verification['missing'])} missing output(s)"
    # Name the skips in the message, not only the log: a silently absent
    # position/channel is the loss this stage used to report as a failure.
    if not_acquired:
        msg += f", {skip_note}"
    logger.info(msg)
    return StageResult(
        "tracking",
        0,
        msg,
        details={
            "elapsed_s": round(elapsed, 1),
            "compute_device": compute_label,
            "not_acquired": not_acquired,
            "declared_absent": declared_absent,
            "outputs_changed": outputs_changed,
            **verification,
        },
    )
