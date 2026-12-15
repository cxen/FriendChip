"""Adaptive hardware sizing for compute-heavy stages: GPU/RAM probing, the
probe→size→cap execution planner, per-worker VRAM/CPU caps, and the per-stage
budget calibration table. Probe → size → cap; INV-14/16/17/18.
"""
from __future__ import annotations

import math
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from friendchip.config.store import DEFAULT_MAX_GPU_JOBS, default_config
from friendchip.io.splits import tracked_span

from .allocation import (
    _effective_available_bytes,
    _effective_cpu_count,
    _effective_gpu_ceiling,
)
from .scope import (
    _crop_roi_from_config,
    _resolve_frame_range_for_position,
    _resolve_split_ranges,
    _section,
    logger,
)


def _host_available_bytes(config: Mapping[str, Any] | None = None) -> int | None:
    """Currently-available host RAM in bytes, clamped to the job allocation, or
    ``None`` if unknown.

    The RAM analogue of ``_gpu_free_bytes``: lets ``run_jobs_parallel`` size CPU
    concurrency to *measured* free memory rather than a fixed worker count. Uses
    psutil ``available`` (reclaimable cache included), not ``free``, then clamps it
    by ``_effective_available_bytes`` so a SLURM/cgroup memory grant (and the
    ``compute.max_ram_gb`` override) bounds it — the physical node's free RAM is not
    usable past the cgroup limit ([INV-20]). ``None`` when psutil is absent *and* no
    allocation ceiling is readable, so callers keep their fixed-``cap`` behaviour
    rather than guessing.
    """
    node_available: int | None
    try:
        import psutil  # ty: ignore[import-not-found]

        avail = int(psutil.virtual_memory().available)
        node_available = avail if avail > 0 else None
    except Exception:  # noqa: BLE001 - probe
        node_available = None
    return _effective_available_bytes(node_available, config)

def _gpu_mem_fraction(n_gpu_jobs: int) -> float:
    """Per-job share of one device, ``1/n`` rounded DOWN to 2 decimals.

    Post-Ray (v0.18.0) this is NOT a scheduler request: ``num_gpus > 0`` only
    marks a job as GPU-bound, and the value survives as the fallback
    ``vram_fraction`` when the card cannot be probed. The rounding is
    kept because the historical ladder — n=2..5 → {0.5, 0.33, 0.25, 0.2} — is
    what measurements and tests were recorded against; that ladder stopped at
    0.2 and silently capped every GPU stage at 5 jobs, which is why this is a
    formula now. ``n<=1`` returns the whole device; the 0.01 floor is inert.
    """
    n = max(1, int(n_gpu_jobs))
    if n <= 1:
        return 1.0
    return max(0.01, math.floor(100.0 / n) / 100.0)

_CUPY_CAN_COMPUTE: bool | None = None


def _cupy_can_compute() -> bool:
    """One-time smoke test: an elementwise kernel and an FFT on the device.

    Both fail — with an ImportError or a "CUDA headers" RuntimeError, not a CUDA
    error — in an env that ships cupy without the runtime wheels, which is the
    state `mem_info` cannot see. Cached per process.
    """
    global _CUPY_CAN_COMPUTE
    if _CUPY_CAN_COMPUTE is None:
        try:
            import cupy as cp  # ty: ignore[import-not-found]
            import cupyx.scipy.fft as cufft  # ty: ignore[import-not-found]

            x = cp.arange(8, dtype=cp.float32) + 1.0
            cufft.rfft(x)
            _CUPY_CAN_COMPUTE = bool(float(x.sum()) == 36.0)
        except Exception:  # noqa: BLE001 - probe
            _CUPY_CAN_COMPUTE = False
    return _CUPY_CAN_COMPUTE


def gpu_fft_module() -> Any | None:
    """``cupy`` when this process can compute on the device, else ``None``.

    The one door for an analysis runner's optional GPU path: the answer already
    includes the kernel + cuFFT smoke test, so a caller never has to guess whether
    the env that imported cupy can also run it.
    """
    if not _cupy_can_compute():
        return None
    import cupy as cp  # ty: ignore[import-not-found]

    return cp


def _gpu_free_bytes() -> tuple[int, int] | None:
    """Return ``(free, total)`` VRAM bytes on the current CUDA device, else None.

    Prefers CuPy's ``mem_info`` (the device 0 the workers will share); falls back
    to torch's ``mem_get_info``. ``None`` when neither reports a device, so callers
    keep their fixed-``max_gpu_jobs`` behaviour rather than guessing.
    """
    try:
        import cupy as cp  # ty: ignore[import-not-found]

        # `mem_info` is a DRIVER call and answers even when the env cannot run a
        # single kernel (cupy declared without its CUDA runtime), so the
        # card only counts once cupy has proved it can compute.
        if _cupy_can_compute():
            free, total = cp.cuda.Device().mem_info
            if total > 0:
                return int(free), int(total)
    except Exception:  # noqa: BLE001 - probe
        pass
    try:
        import torch  # ty: ignore[import-not-found]

        if torch.cuda.is_available():
            free, total = torch.cuda.mem_get_info()
            if total > 0:
                return int(free), int(total)
    except Exception:  # noqa: BLE001 - probe
        pass
    return None

def _auto_gpu_jobs(
    per_job_bytes: int | float | None,
    *,
    ceiling: int,
    n_jobs: int,
    headroom: float = 0.15,
    free_bytes: int | None = None,
) -> int:
    """How many GPU jobs to co-schedule on one device.

    ``usable_free // per_job_bytes``, clamped to ``[1, min(ceiling, n_jobs)]``.
    This is what makes the *same* config scale with the card — a 24 GB GPU admits
    more positions than an 8 GB one without retuning. ``ceiling`` is the user's
    ``compute.max_gpu_jobs`` safety bound; ``per_job_bytes`` is the per-position
    VRAM budget (auto-estimate or ``compute.gpu_mem_per_job_mb``). Falls back to
    ``min(ceiling, n_jobs)`` — the previous fixed behaviour — when free VRAM or
    the per-job estimate is unknown, so nothing regresses on an unprobeable card.

    The returned count only governs *admission*; the per-worker VRAM cap
    (``_cap_worker_vram``, [INV-14]) is the hard ceiling that keeps an optimistic
    estimate from OOM-ing the whole device.
    """
    bound = max(1, min(int(ceiling), max(1, int(n_jobs))))
    if not per_job_bytes or per_job_bytes <= 0:
        return bound
    if free_bytes is None:
        probe = _gpu_free_bytes()
        free_bytes = probe[0] if probe else None
    if not free_bytes or free_bytes <= 0:
        return bound
    usable = float(free_bytes) * max(0.0, 1.0 - float(headroom))
    if math.isinf(usable):
        # A hugely negative headroom overflowed the usable VRAM; `inf // n` is
        # NaN and `int()` raised on it. It admits the ceiling.
        return bound
    fits = int(usable // float(per_job_bytes))
    return max(1, min(bound, fits))

#: ``_ram_admission``'s fallbacks: this layer's own, not ``default_config()``'s
#: (whose ``ram_reserve_gb`` is 8). A caller with no config gets no reserve.
_RAM_HEADROOM_FALLBACK = 0.75
_RAM_RESERVE_FALLBACK_GB = 0.0
#: The largest reserve whose size in bytes is still a float: past it,
#: ``reserve_gb * 2**30`` is infinite and ``int()`` raised.
_RAM_RESERVE_MAX_GB = sys.float_info.max / 2**30
#: The same bound for ``gpu_mem_per_job_mb``, counted in MiB.
_GPU_BUDGET_MAX_MB = sys.float_info.max / 2**20


def _shipped_ram_reserve_gb() -> float:
    """``default_config()``'s ``compute.ram_reserve_gb``: what an unreadable
    reserve reads as, so the shipped value is stated once, in the store."""
    return float(default_config()["compute"]["ram_reserve_gb"])


def _compute_number(
    compute: Mapping[str, Any],
    key: str,
    default: float,
    *,
    section: str = "compute",
    unreadable_default: float | None = None,
) -> float:
    """``compute[key]`` as a float, ``default`` only when it is unset.

    Unset is a missing key, ``None`` or a blank string. The ``is None`` read the
    runner rules ask for: ``value or default`` rewrites a user's ``0`` to the
    default. A value that is not a number (a word such as ``"abc"``, a
    list, a mapping) is named in the log and read as unset: ``float()`` raised on
    it, stopping the stage at sizing with no setting named. A number
    spelt as a string is read as that number; a NaN or infinite one is returned
    as it is, for the caller to name. A caller whose unset fallback is not the
    shipped default (the RAM reserve's, no reserve) passes
    ``unreadable_default``, so a typo reads as the shipped value instead.

    Args:
        compute: The config section the key is read from.
        key: The setting's name within that section.
        default: What an unset value reads as, and an unreadable one unless
            ``unreadable_default`` is given.
        section: The section's name, for the log line naming an unreadable value.
        unreadable_default: The shipped default an unreadable value reads as,
            when it differs from ``default``; the log line then says so.
    """
    value = compute.get(key)
    if value is None or (isinstance(value, str) and not value.strip()):
        return float(default)
    try:
        return float(value)
    except (TypeError, ValueError):
        if unreadable_default is None:
            reading, used = "unset, as a missing key is", float(default)
        else:
            reading, used = "the shipped default", float(unreadable_default)
        logger.warning(
            "[compute] %s.%s is %r, which is not a number: reading it as %s (%s)",
            section,
            key,
            value,
            reading,
            f"{used:g}",
        )
        return used


def _finite_or(
    value: float,
    key: str,
    fallback: float,
    *,
    noun: str,
    reading: str = "the shipped default",
    section: str = "compute",
    low: float = -math.inf,
    high: float = math.inf,
    high_open: bool = False,
) -> float:
    """``value`` when it is finite; otherwise ``fallback``, with the setting named.

    ``_compute_number`` returns a NaN or infinite value as it is, for the caller
    to name. This is that naming, for a caller with no wording of its own: a NaN
    passes every clamp and sign test unnoticed, and ``int()`` raises on either. A finite value outside ``[low, high]`` is named and
    read the same way, as its infinite neighbour is: never raised on, never
    clamped unnamed.

    Args:
        value: The number ``_compute_number`` read.
        key: The setting's name within its section, for the log line.
        fallback: What a NaN or infinite value reads as.
        noun: What the setting is, as the log line says it is not (``"a
            reserve"``).
        reading: How the log line names ``fallback``.
        section: The section's name, for the log line.
        low: The smallest value the setting takes; below it reads as
            ``fallback``.
        high: The largest value the setting takes; above it reads as
            ``fallback``.
        high_open: Whether ``high`` itself is out of range too.
    """
    in_range = low <= value and (value < high if high_open else value <= high)
    if math.isfinite(value) and in_range:
        return value
    logger.warning(
        "[compute] %s.%s is %g, which is not %s: reading it as %s (%s)",
        section,
        key,
        value,
        noun,
        reading,
        f"{fallback:g}",
    )
    return float(fallback)


def _ram_admission(config: Mapping[str, Any] | None) -> tuple[float, int]:
    """``(ram_headroom_frac, reserve_bytes)`` for host-RAM admission ([INV-18]).

    The one read of the two shared-box knobs, for ``run_jobs_parallel``,
    ``_plan_gpu_execution`` and bio2tiff. ``ram_headroom_frac: 0`` is a real
    setting, not "unset": no share of free RAM, so ``_auto_ram_jobs`` admits its
    one-job floor alone — one job at a time. Only ``None`` or a missing key takes
    the fallback (0.75, and no reserve). A reserve that is not a number reads as
    the shipped reserve, never as none: a typo must not turn the shared-box
    courtesy off. So does a NaN or infinite one, named: ``int()``
    raised on it, stopping every stage that sizes by RAM. A NaN or
    infinite headroom is named and read as the fallback: a NaN one took the one-job
    floor unnamed, an infinite one raised in ``_auto_ram_jobs``. A
    reserve too large to count in bytes reads as an infinite one does.
    A finite value out of range reads as its infinite neighbour does, named: a
    headroom above 1 admitted more than the free RAM, a negative one took the
    one-job floor, and a negative reserve was no reserve.
    """
    compute = _section(config or {}, "compute")
    headroom = _compute_number(compute, "ram_headroom_frac", _RAM_HEADROOM_FALLBACK)
    reserve_gb = _compute_number(
        compute,
        "ram_reserve_gb",
        _RAM_RESERVE_FALLBACK_GB,
        unreadable_default=_shipped_ram_reserve_gb(),
    )
    headroom = _finite_or(
        headroom,
        "ram_headroom_frac",
        _RAM_HEADROOM_FALLBACK,
        noun="a share of free RAM (0 to 1)",
        reading="unset, as a missing key is",
        low=0.0,
        high=1.0,
    )
    # The line names the bound the value missed: a typed -1 read "not a reserve
    # (0 to 1.67e+299 GB)", a ceiling no one types.
    reserve_gb = _finite_or(
        reserve_gb,
        "ram_reserve_gb",
        _shipped_ram_reserve_gb(),
        noun=(
            "a reserve small enough to count in bytes "
            f"(at most {_RAM_RESERVE_MAX_GB:.3g} GB)"
            if reserve_gb > _RAM_RESERVE_MAX_GB
            else "a reserve (0 GB or more)"
        ),
        low=0.0,
        high=_RAM_RESERVE_MAX_GB,
    )
    return headroom, int(reserve_gb * 2**30)


def _auto_ram_jobs(
    per_job_bytes: int | float | None,
    *,
    ceiling: int,
    n_jobs: int,
    headroom_frac: float = _RAM_HEADROOM_FALLBACK,
    reserve_bytes: int = 0,
    available_bytes: int | None = None,
) -> int:
    """How many jobs host RAM admits — the RAM analogue of ``_auto_gpu_jobs``.

    ``(available_RAM − reserve) × headroom_frac // per_job_bytes`` clamped to
    ``[1, min(ceiling, n_jobs)]``. This stops a stage — GPU *or* CPU — from sizing
    past the box's real free memory. It matters most on the **GPU path**, which was
    otherwise sized by VRAM alone: a 12 GB card admits several positions, but each
    worker also holds its frame stack + model in *host* RAM (~GiB-scale), so on a
    memory-constrained or shared node host RAM binds first. On a shared box
    ``available_bytes`` already excludes what other tenants hold, and
    ``reserve_bytes`` (``compute.ram_reserve_gb``) carves out an absolute floor so
    FriendChip leaves room for them even when it starts on an otherwise-idle box.

    Falls back to ``min(ceiling, n_jobs)`` — the previous fixed behaviour — when
    available RAM or the per-job estimate is unknown (psutil absent), so nothing
    regresses where the probe is impossible. The count governs *admission* only;
    nothing enforces it at run time — the per-worker caps are what bind.
    """
    bound = max(1, min(int(ceiling), max(1, int(n_jobs))))
    if not per_job_bytes or per_job_bytes <= 0:
        return bound
    if available_bytes is None:
        available_bytes = _host_available_bytes()
    if not available_bytes or available_bytes <= 0:
        return bound
    usable = (float(available_bytes) - max(0.0, float(reserve_bytes))) * max(
        0.0, float(headroom_frac)
    )
    if math.isinf(usable):
        # A share so large the usable RAM overflowed (1e308 of it); `inf // n` is
        # NaN and `int()` raised on it. Past any RAM, it admits the
        # ceiling; below nothing, the floor.
        return bound if usable > 0 else 1
    fits = int(usable // float(per_job_bytes))
    return max(1, min(bound, fits))

def _cap_worker_vram(fraction: float) -> None:
    """Cap real VRAM use of the current process to ``fraction`` of the device.

    [INV-14] — a ``num_gpus`` request is *admission*, never enforcement: nothing
    stops a worker allocating the whole device. Any runner that submits
    GPU jobs must call this **inside the worker** so two co-scheduled jobs can't
    both grab the whole device. Caps both the torch caching allocator and the
    CuPy default mempool; each guard is best-effort (the other framework may be
    absent in a given env). Pass a value already reduced by headroom.
    """
    fraction = max(0.05, min(1.0, float(fraction)))
    try:
        import torch  # ty: ignore[import-not-found]

        if torch.cuda.is_available():
            torch.cuda.set_per_process_memory_fraction(fraction)
    except Exception:  # noqa: BLE001 - probe
        pass
    try:
        import cupy as cp  # ty: ignore[import-not-found]

        total = int(cp.cuda.Device().mem_info[1])
        cp.get_default_memory_pool().set_limit(size=int(total * fraction))
    except Exception:  # noqa: BLE001 - probe
        pass

#: Every "how many threads may you use" env var the compute stack reads. Set as a
#: group: a library that honours only one of them would otherwise slip the cap.
#: NUMBA_/PARLAY_ cover Omnipose's actual CPU hot path — its mask reconstruction is
#: ``@njit(parallel=True)`` numba, which ignores OMP_NUM_THREADS and defaults to ALL
#: cores, and its ``cluster=True`` DBSCAN runs on parlay.
THREAD_ENV_VARS = (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
    "NUMBA_NUM_THREADS",
    "PARLAY_NUM_THREADS",
)


def _cap_worker_cpu_threads(n: int) -> None:
    """Pin the current process to ``n`` CPU threads — the CPU analogue of
    ``_cap_worker_vram`` ([INV-17]).

    On the out-of-process GPU path several positions share the card, and their CPU
    postprocessing (Omnipose mask reconstruction, numpy/BLAS in STRACK) is the real
    bottleneck. Each framework otherwise grabs *all* cores, so N co-scheduled
    workers oversubscribe the box. Sizing ``n = cores // n_jobs`` and capping every
    worker to it packs the cores tightly with no oversubscription — there is no
    safety-margin knob, the goal is to *fill* the cores. Best-effort across the
    thread pools a worker might spin up (torch / OpenCV / OpenMP / BLAS / **numba** /
    **parlay**); each guard is independent so a missing framework is silently
    skipped. The env vars are set too, so pools created by libraries imported
    *after* this call inherit the cap — which is why callers must invoke this
    **before** importing the compute library (the Omnipose worker imports
    cellpose_omni only after this runs, so the numba/parlay env caps land at import).

    ``NUMBA_NUM_THREADS`` and ``PARLAY_NUM_THREADS`` cover Omnipose's actual CPU hot
    path: its mask reconstruction / flow-following is ``@njit(parallel=True)`` numba
    (which ignores ``OMP_NUM_THREADS`` and defaults to *all* cores), and its
    ``cluster=True`` DBSCAN runs on parlay (pinned to 1 only on ARM upstream, else
    uncapped). Without these two, N GPU workers each spun up ~``cpu_count()`` numba
    threads → ``N × cores`` oversubscription (load ~96 on a 24-core box) despite the
    OMP/BLAS caps — the [INV-17] gap this closes.
    """
    n = max(1, int(n))
    for var in THREAD_ENV_VARS:
        os.environ[var] = str(n)
    try:
        import torch  # ty: ignore[import-not-found]

        torch.set_num_threads(n)
    except Exception:  # noqa: BLE001 - probe
        pass
    try:
        import cv2  # ty: ignore[import-not-found]

        cv2.setNumThreads(n)
    except Exception:  # noqa: BLE001 - probe
        pass
    try:
        # Runtime cap too: if numba was already imported (so the env var was read at
        # its launch), set_num_threads still lowers the active pool. Clamped to the
        # launch ceiling NUMBA_NUM_THREADS, which we set above.
        import numba  # ty: ignore[import-not-found]

        numba.set_num_threads(n)
    except Exception:  # noqa: BLE001 - probe
        pass

def _cpu_pack(n_gpu_jobs: int, *, cores: int | None = None) -> tuple[int, int]:
    """Clamp GPU concurrency to CPU cores and return ``(n_jobs, threads_per_worker)``.

    The CPU sizing half of the GPU path ([INV-17]): co-scheduled GPU positions are
    really bottlenecked on CPU postprocessing, so never admit more jobs than there
    are cores (each worker needs ≥1 thread), then divide the cores evenly across the
    admitted jobs. ``threads_per_worker`` is fed to ``_cap_worker_cpu_threads`` in
    each worker so N workers fill the cores with no oversubscription — no
    safety-margin knob, the goal is to *pack* the cores. Single home for the CPU-count
    math so the runners keep [INV-13] clean; the count is the allocation-aware
    ``_effective_cpu_count`` (SLURM/cgroup ceiling), not raw ``os.cpu_count()``
    ([INV-20]). ``cores`` lets the GPU planner pass a config-clamped count
    (``compute.max_cpus``); ``None`` auto-detects.
    """
    if cores is None:
        cores = _effective_cpu_count()
    cores = max(1, int(cores))
    n = max(1, min(int(n_gpu_jobs), cores))
    return n, max(1, cores // n)

def _estimate_gpu_job_bytes(
    pixels: int | None,
    bytes_per_pixel: float,
    *,
    floor_bytes: int,
) -> int | None:
    """Data-derived per-job VRAM budget, mirroring bio2tiff's ``_per_position_bytes``.

    A blind flat constant under-fills a big card when the real footprint is small
    (and over-admits when it is large). Instead scale the budget by the *actual*
    per-position frame area — ``pixels × bytes_per_pixel`` — floored at
    ``floor_bytes`` (the model's resident footprint even on a tiny crop). This is
    the GPU analogue of bio2tiff sizing from measured dimensions rather than a
    guess: a small crop fills the card, a large crop throttles itself, with no
    retuning. Returns ``None`` when ``pixels`` is unknown so the caller falls back
    to its flat default. ``bytes_per_pixel`` is an empirical per-stage constant
    calibrated from a real run; the hard per-worker cap ([INV-14]) remains the OOM
    backstop, so this estimate governs *admission* only and can be realistic rather
    than inflated.
    """
    if not pixels or pixels <= 0:
        return None
    return max(int(floor_bytes), int(float(pixels) * float(bytes_per_pixel)))

def _max_frame_pixels(
    config: Mapping[str, Any], positions: list[str]
) -> int | None:
    """Largest per-position frame area (pixels) from the crop rects in config.

    The busiest position bounds GPU VRAM, so sizing uses the max area across the
    run. Reads ``crop_stabilisation`` rects via ``_crop_roi_from_config``; returns
    ``None`` when no selected position has a crop rect (uncropped experiment) so the
    caller falls back to its flat default rather than guessing a frame size.
    """
    best = 0
    for pos in positions:
        roi = _crop_roi_from_config(config, pos)
        if roi:
            _, _, w, h = roi
            if w > 0 and h > 0:
                best = max(best, int(w) * int(h))
    return best or None

def _estimate_ram_job_bytes(
    pixels: int | None,
    frames: int | None,
    bytes_per_pixel: float,
    *,
    baseline_bytes: int,
) -> int | None:
    """Data-derived per-job *host-RAM* budget — the RAM analogue of
    ``_estimate_gpu_job_bytes``.

    **Affine, not a product through the origin** (2026-08-11). A worker holds its
    frame stack in host RAM, so the footprint scales with ``pixels × frames`` — but
    it also carries a fixed cost that does not: the interpreter, the model weights,
    the framework's own buffers. Three direct per-worker RSS measurements of a
    segmentation run put that at **1.31 GiB + 6.34 MiB/frame** (40 → 1.56 GiB,
    120 → 2.06, 363 → 3.56; linear to three figures). An 811-frame movie's worker
    peaked above that line (7.39 GiB), so the segmentation slope is set to cover it
    and over-reserves the short clips a little (`SEGMENTATION_BUDGET`).

    The old form was ``max(floor, pixels × frames × bpp)``, and no constant fixes
    it: fit ``bpp`` at full length and the middle of the range is under-reserved;
    fit the middle and every short job over-reserves. The ``floor`` was the
    intercept standing in the wrong place in the expression — covering short jobs
    by accident while contributing nothing to long ones — so it is now the
    intercept itself, and there is one number for one thing.

    Returns ``None`` when either dimension is unknown so the caller keeps its
    conservative flat default. Governs admission only — unlike VRAM there is no
    hard per-worker RAM cap, so the headroom fraction + reserve remain the safety
    net.
    """
    if not pixels or pixels <= 0 or not frames or frames <= 0:
        return None
    return int(baseline_bytes) + int(
        float(pixels) * float(frames) * float(bytes_per_pixel)
    )


def _max_frame_count(
    config: Mapping[str, Any], positions: list[str], *, over_split_hull: bool = False
) -> int | None:
    """Largest per-position frame count from config frame ranges, or ``None``.

    The longest position bounds host RAM. Reads the resolved range via
    ``_resolve_frame_range_for_position`` (on a bio2tiff-exported experiment, its
    Mark-and-Find group's export range); returns ``None`` only when no selected
    position has a range at all, so the RAM estimate falls back to its flat default
    rather than guessing a clip length. The resolver once missed every group
    range, so this was ``None`` on every real config and the flat default
    governed every run.

    Args:
        config: The experiment config; the position frame ranges and, with
            ``over_split_hull``, ``splits.split_ranges`` are read.
        positions: The position names whose longest count is wanted.
        over_split_hull: Count the frames a stage tracked over the declared
            split span reads (tracking and lineage): the first
            split's start to the last split's end within the export range
            (`io.splits.tracked_span`), the export range when no split is
            declared.
    """
    hull_ranges = (
        _resolve_split_ranges(config, refuse_collisions=False)
        if over_split_hull else []
    )
    best = 0
    for pos in positions:
        rng = _resolve_frame_range_for_position(config, pos)
        if hull_ranges:
            rng = tracked_span(hull_ranges, rng)
        if rng is not None:
            n = int(rng[1]) - int(rng[0]) + 1
            if n > 0:
                best = max(best, n)
    return best or None

@dataclass(frozen=True)
class StageBudget:
    """Per-stage compute-budget constants — the single calibration table.

    Update these here after a validation run; runners import their budget instead of
    scattering module-level constants across files. ``*_bytes_per_pixel`` are
    empirical and govern *admission* only (the per-worker caps [INV-14]/[INV-17] and
    the RAM headroom are the backstops); ``default_*`` are the flat fallbacks used
    when frame dims/counts are unknown. Provisional — calibrate against measured peak
    VRAM / RSS on the next multi-position run.
    """

    gpu_bytes_per_pixel: float
    min_gpu_bytes: int
    default_gpu_bytes: int
    ram_bytes_per_pixel: float
    # The per-worker cost that does NOT scale with the data — interpreter, model
    # weights, fixed framework buffers. The intercept of an affine law, measured;
    # it replaced a `min_ram_bytes` floor that was this number in the wrong place
    # in the expression (see `_estimate_ram_job_bytes`).
    ram_baseline_bytes: int
    default_ram_bytes: int
    # Config section this budget belongs to, so `_plan_gpu_execution` can read a
    # per-stage `max_gpu_jobs` override without every runner passing its own name.
    stage: str = ""
    # The stage runs once per (position, channel) over the declared split span,
    # not the whole export, so its frame count is that span's
    # (`_max_frame_count(over_split_hull=True)`).
    frames_over_split_hull: bool = False

# Calibrated from direct per-worker RSS at three clip lengths. The measured law is
# AFFINE: 6.34 MiB/frame + 1.31 GiB baseline on a 179,469 px crop = 37 bytes/px/frame
# up to 363 frames; raised to 45 to cover an 811-frame worker.
# The earlier "over-reserves ~3x" reading was WRONG: a 40-frame clip,
# and per-worker RAM inferred by subtraction, which misses the baseline.
SEGMENTATION_BUDGET = StageBudget(
    stage="segmentation",
    gpu_bytes_per_pixel=2600,
    min_gpu_bytes=512 * 2**20,
    default_gpu_bytes=2500 * 2**20,
    # The SLOPE, set to COVER every measurement rather than fit the short ones.
    # 37 B/px (6.34 MiB/frame over 179,469 px) reproduced 40-363 frames to
    # within 1%. Then a worker of an 811-frame movie peaked at
    # 7,571 MiB where 37 reserved 6,772: measured 2026-12-02 as per-worker VmHWM
    # over a whole run, so any creep across a worker's jobs is in it, as
    # admission needs. With the intercept below, 45 covers 811 frames and
    # over-reserves 40 / 120 / 363 frames by 3 / 7 / 13%: an over-reserve only
    # admits fewer workers, an under-reserve risks the OOM killer. Pinned by
    # `SegmentationRamBudgetIsCalibratedTests`. Engages when the frame count is
    # known (`_max_frame_count`: the Mark-and-Find group's export range, so every
    # bio2tiff-exported experiment); the flat default governs a run with
    # no range anywhere.
    ram_bytes_per_pixel=45,
    # The measured INTERCEPT: 1.31 GiB of model + interpreter + fixed buffers,
    # which a worker carries whatever the clip length. This was a `min_ram_bytes`
    # floor until 2026-08-11 — the same number, but `max()`-ed against the product
    # instead of added to it, so it covered short jobs and vanished from long ones.
    ram_baseline_bytes=1341 * 2**20,
    # The measured full-length figure. Deliberately NOT lowered: this is the
    # budget for a run whose clip length is unknown, and unknown-length runs are
    # exactly the long ones. On this box it makes RAM admit 5 rather than 6 for a
    # full-length run — which is the probe->size->cap paradigm working, not a
    # regression: `compute.max_gpu_jobs` is a ceiling and RAM is genuinely the
    # binding resource there.
    default_ram_bytes=3712 * 2**20,
)

# Per-worker RSS measured across a 5x range of split lengths: tracking is nearly
# FLAT in frame count (0.851 GiB + 1.11 bytes/px/frame by least squares) — it walks
# timepoints holding one frame's masks, where segmentation carries the whole stack.
TRACKING_BUDGET = StageBudget(
    stage="tracking",
    # One tracking per (position, channel) over the declared split span.
    frames_over_split_hull=True,
    gpu_bytes_per_pixel=1500,
    min_gpu_bytes=256 * 2**20,
    default_gpu_bytes=1500 * 2**20,
    # The fitted slope is 1.11; 2 is deliberately ~2x that, because three points
    # over a 5x range do not resolve a slope this small and admission must not
    # UNDER-reserve. Still 5x below the 10 it replaces, which predicted 0.44 GiB
    # of variable term at 261 frames against a measured 0.04 GiB.
    ram_bytes_per_pixel=2,
    # The measured intercept, rounded up past the largest single reading (0.90).
    ram_baseline_bytes=900 * 2**20,
    # Unchanged, and deliberately generous: this is the budget for a run whose
    # length is unknown. 1.7x the measured full-length worker costs nothing here
    # because RAM does not bind for tracking on this box — VRAM and per-worker
    # latency do (tracking RAM is nearly flat in frame count; and the §3
    # concurrency item).
    default_ram_bytes=1536 * 2**20,
)

#: lineage's GPU use is cuCIM regionprops over one (mask, intensity) plane pair at a
#: time, so its device footprint is a few planes plus per-frame property tables.
#: Its RAM is the whole span's stacks, measured per worker on the corpus's longest
#: movie and densest position (164,866 px): 2.03 / 3.34 / 4.48 GiB at 300 / 600 /
#: 865 frames, affine at 0.73 GiB + 28.2 bytes/px/frame. The flat
#: 2,560 MiB it replaces under-admitted a job from ~420 frames on. Pinned by
#: `LineageRamBudgetIsCalibratedTests`.
LINEAGE_BUDGET = StageBudget(
    stage="lineage",
    gpu_bytes_per_pixel=64,
    min_gpu_bytes=256 * 2**20,
    default_gpu_bytes=768 * 2**20,
    # The measured law rounded up: within 6% over at 865 frames.
    ram_bytes_per_pixel=30,
    ram_baseline_bytes=768 * 2**20,
    # An unknown length is budgeted as the longest movie measured.
    default_ram_bytes=4864 * 2**20,
    # One lineage job per (position, channel) over the declared split span.
    frames_over_split_hull=True,
)

@dataclass(frozen=True)
class GpuExecutionPlan:
    """Resolved execution plan for a GPU-capable stage.

    Produced by ``_plan_gpu_execution`` and consumed by ``run_jobs_parallel`` (cap /
    ``num_gpus`` / ``ram_per_job_bytes`` / backend) + the worker's
    ``_apply_worker_caps`` (``vram_fraction`` / ``cpu_threads``). Single source of
    truth so segmentation and tracking cannot drift. Frozen + plain fields → picklable
    into a worker.
    """

    on_gpu: bool
    backend: str | None
    cap: int
    num_gpus: float
    vram_fraction: float | None
    cpu_threads: int | None
    ram_per_job_bytes: int | None
    init_gpu_in_worker: bool

def _plan_gpu_execution(
    config: Mapping[str, Any],
    *,
    on_gpu: bool,
    n_jobs: int,
    positions: list[str],
    budget: StageBudget,
    cpu_fallback_cap: int,
    cpu_fallback_backend: str | None = "thread",
) -> GpuExecutionPlan:
    """Centralised **probe → size → cap** for a GPU-capable stage.

    The single home for the GPU execution plan — it was copy-pasted between
    segmentation and tracking, so a fix (the RAM-admission change) had to be written
    twice and could drift. On the GPU path it sizes concurrency to
    ``min(VRAM, cores, RAM)`` — VRAM via ``_auto_gpu_jobs`` ([INV-16]), RAM via
    ``_auto_ram_jobs`` ([INV-18]), cores via ``_cpu_pack`` ([INV-17]) — derives the
    clean fractional ``num_gpus`` and the hard per-worker VRAM cap ([INV-14], from
    *free* VRAM ÷ N), and passes the RAM budget through as ``run_jobs_parallel``'s
    ``ram_per_job_bytes``, where it sizes the worker count by ``_auto_ram_jobs``.
    Off the GPU path it returns the CPU fallback: ``cpu_fallback_cap`` workers,
    RAM-sized, on ``cpu_fallback_backend``. That is a thread pool by default, right
    for work that releases the GIL (Omnipose's torch keeps ~16 cores busy from
    threads); a stage whose CPU path is pure Python/numpy passes
    ``None`` — the configured backend, ``native`` by default — or its positions
    serialise on the GIL (4 tracking positions took 3.8x one). Per-job
    budgets are **data-derived** from the real crop dims (``_estimate_gpu_job_bytes`` /
    ``_estimate_ram_job_bytes``); ``budget.default_*`` is the flat fallback only when
    dims/frames are unknown. ``compute.gpu_mem_per_job_mb`` (>0) overrides the VRAM
    budget; a negative one reads as auto, with a warning.
    """
    compute_cfg = _section(config, "compute")
    ram_per_job = (
        _estimate_ram_job_bytes(
            _max_frame_pixels(config, positions),
            _max_frame_count(
                config, positions, over_split_hull=budget.frames_over_split_hull
            ),
            budget.ram_bytes_per_pixel,
            baseline_bytes=budget.ram_baseline_bytes,
        )
        or budget.default_ram_bytes
    )

    if not on_gpu:
        # CPU fallback: the caller's backend, sized by RAM via run_jobs_parallel.
        return GpuExecutionPlan(
            on_gpu=False,
            backend=cpu_fallback_backend,
            cap=max(1, int(cpu_fallback_cap)),
            num_gpus=0.0,
            vram_fraction=None,
            cpu_threads=None,
            ram_per_job_bytes=ram_per_job,
            init_gpu_in_worker=False,
        )

    # `max_gpu_jobs` is the config ceiling, zeroed when the allocation names no GPU
    # (CUDA_VISIBLE_DEVICES / SLURM, [INV-20]); `compute.max_gpus` limits nothing at
    # all. A per-stage ceiling wins when set — the two GPU stages
    # have opposite profiles.
    # A missing, `null`, blank or `0` global ceiling is unset and reads as the
    # shipped default, like its sibling compute keys; a ceiling of zero
    # jobs is degenerate, so a `0` is not kept. A negative one is no ceiling
    # either: it reads as unset too, and the log says so, where it ran one job per
    # card with nothing said. The per-stage `0`, absent, `null` or blank
    # means "inherit the global": a sentinel. A negative per-stage value inherits
    # too, but it is a config error, so the log names it. The sign is
    # read before `int()`, which truncates a -0.5 to the silent 0. A NaN
    # or infinite value is no ceiling either, and is named the same way: `int()`
    # raised on it, and a NaN passes every sign test unnoticed.
    ceiling_raw = _compute_number(compute_cfg, "max_gpu_jobs", DEFAULT_MAX_GPU_JOBS)
    if not math.isfinite(ceiling_raw) or ceiling_raw < 0:
        logger.warning(
            "[compute] compute.max_gpu_jobs is %g, which is not a ceiling: "
            "reading it as unset (the shipped default, %d jobs per GPU)",
            ceiling_raw,
            DEFAULT_MAX_GPU_JOBS,
        )
        ceiling_raw = 0.0
    ceiling_cfg = int(ceiling_raw)
    if ceiling_cfg <= 0:
        ceiling_cfg = DEFAULT_MAX_GPU_JOBS
    if budget.stage:
        stage_raw = _compute_number(
            _section(config, budget.stage), "max_gpu_jobs", 0, section=budget.stage
        )
        if not math.isfinite(stage_raw) or stage_raw < 0:
            logger.warning(
                "[compute] %s.max_gpu_jobs is %g, which is not a ceiling: "
                "ignoring it, so compute.max_gpu_jobs applies (%d jobs per GPU)",
                budget.stage,
                stage_raw,
                ceiling_cfg,
            )
            stage_raw = 0.0
        stage_ceiling = int(stage_raw)
        if stage_ceiling > 0:
            ceiling_cfg = stage_ceiling
    ceiling = _effective_gpu_ceiling(ceiling_cfg, config)
    if ceiling <= 0:
        # The allocation explicitly names ZERO GPUs (SLURM's "NoDevFiles", an empty
        # CUDA_VISIBLE_DEVICES; `compute.max_gpus: 0` is auto, not zero) while the
        # caller's probe said a GPU is available — trust the allocation, not the
        # device the node happens to expose, and take the CPU path rather than
        # planning GPU work the scheduler will refuse ([INV-20]).
        logger.info(
            "[compute] allocation names 0 GPU(s) — using the CPU fallback "
            "(%d worker(s)) despite a GPU being visible on the node",
            max(1, int(cpu_fallback_cap)),
        )
        return GpuExecutionPlan(
            on_gpu=False,
            backend=cpu_fallback_backend,
            cap=max(1, int(cpu_fallback_cap)),
            num_gpus=0.0,
            vram_fraction=None,
            cpu_threads=None,
            ram_per_job_bytes=ram_per_job,
            init_gpu_in_worker=False,
        )
    # A NaN headroom passed every clamp unnamed (one job, the whole card per
    # worker), an infinite one gave one job and the 5% floor, and a -inf one
    # raised in `_auto_gpu_jobs`. A finite one out of range reads the
    # same way: 1 or more left no usable VRAM (one job, the 5% floor), and a
    # negative one admitted more than the free VRAM, both unnamed.
    headroom = _finite_or(
        _compute_number(compute_cfg, "gpu_mem_headroom", 0.15),
        "gpu_mem_headroom",
        0.15,
        noun="a VRAM headroom (0 to under 1)",
        low=0.0,
        high=1.0,
        high_open=True,
    )
    # `gpu_mem_per_job_mb`: > 0 is the user's per-job VRAM budget; a missing,
    # `null`, blank or `0` one is auto, the estimate from the crop area. A negative
    # one is auto too, but it is a config error, so the log names it;
    # so is a NaN (it read as auto unnamed) or an infinite one, and a
    # finite one too large to count in bytes, which raised in `int()`.
    budget_mb = _compute_number(compute_cfg, "gpu_mem_per_job_mb", 0)
    budget_unusable = (
        not math.isfinite(budget_mb) or budget_mb < 0 or budget_mb > _GPU_BUDGET_MAX_MB
    )
    if budget_mb > 0 and not budget_unusable:
        per_job_bytes = int(budget_mb * 2**20)  # explicit user override
    else:
        per_job_bytes = (
            _estimate_gpu_job_bytes(
                _max_frame_pixels(config, positions),
                budget.gpu_bytes_per_pixel,
                floor_bytes=budget.min_gpu_bytes,
            )
            or budget.default_gpu_bytes
        )
        if budget_unusable:
            logger.warning(
                "[compute] compute.gpu_mem_per_job_mb is %g, which is not a "
                "budget: reading it as unset (the automatic estimate, %.0f MiB "
                "per job)",
                budget_mb,
                per_job_bytes / 2**20,
            )

    vram = _gpu_free_bytes()
    free_b, total_b = vram if vram else (None, None)
    # VRAM admission: free ÷ per-job budget, clamped to the max_gpu_jobs ceiling.
    n_gpu_jobs = _auto_gpu_jobs(
        per_job_bytes,
        ceiling=ceiling,
        n_jobs=n_jobs,
        headroom=headroom,
        free_bytes=free_b,
    )
    # RAM admission ([INV-18]): fold in the host-RAM-derived count so concurrency =
    # min(VRAM, cores, RAM). Honours ram_headroom_frac (co-tenant courtesy) +
    # ram_reserve_gb (absolute floor); backs off to 1 on a contended box.
    ram_headroom, ram_reserve = _ram_admission(config)
    n_gpu_jobs = min(
        n_gpu_jobs,
        _auto_ram_jobs(
            ram_per_job,
            ceiling=ceiling,
            n_jobs=n_jobs,
            headroom_frac=ram_headroom,
            reserve_bytes=ram_reserve,
            available_bytes=_host_available_bytes(config),
        ),
    )
    # CPU pack-tight ([INV-17]): clamp to the allocated cores and split them evenly
    # per worker (allocation-aware count incl. the compute.max_cpus override).
    n_gpu_jobs, threads = _cpu_pack(n_gpu_jobs, cores=_effective_cpu_count(config))
    # No "seats" clamp any more: Ray seated floor(1/num_gpus) tasks, so the cap
    # used to be re-fitted to the rounded share (inert below n=100, which is why
    # it never bit). Without a scheduler the cap IS the concurrency.
    gpu_fraction = _gpu_mem_fraction(n_gpu_jobs)
    # Hard per-worker VRAM cap ([INV-14]) from *free* memory ÷ N (not a fraction of
    # total): N workers each capped at usable_free/N can't collectively exceed free
    # VRAM even if the per-job estimate was optimistic.
    if free_b and total_b:
        usable = float(free_b) * (1.0 - headroom)
        vram_fraction: float | None = max(
            0.05, min(1.0, (usable / n_gpu_jobs) / float(total_b))
        )
    else:
        vram_fraction = max(0.05, gpu_fraction * (1.0 - headroom))

    return GpuExecutionPlan(
        on_gpu=True,
        backend=None,  # default (native): spawned workers, per-job attribution
        cap=n_gpu_jobs,
        num_gpus=gpu_fraction,
        vram_fraction=vram_fraction,
        cpu_threads=threads,
        ram_per_job_bytes=ram_per_job,
        init_gpu_in_worker=True,
    )

def _apply_worker_caps(plan: GpuExecutionPlan) -> None:
    """Apply a GPU worker's real-VRAM + CPU-thread caps from its plan.

    Call once at the top of every ``num_gpus>0`` ``*_job`` adapter — [INV-14] (VRAM)
    and [INV-17] (CPU threads) in a single call, so a runner can't apply one and
    forget the other. No-op fields (CPU fallback) are skipped.
    """
    if plan.init_gpu_in_worker and plan.vram_fraction is not None:
        _cap_worker_vram(plan.vram_fraction)
    if plan.cpu_threads is not None:
        _cap_worker_cpu_threads(plan.cpu_threads)
