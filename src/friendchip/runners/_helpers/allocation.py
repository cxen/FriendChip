"""Allocation-aware resource ceilings (SLURM / cgroup) for the sizing paradigm.

FriendChip sizes concurrency by *probing real hardware at runtime* (probe → size →
cap). On a SLURM/cgroup-confined node the
kernel and ``/proc`` still report the **physical** box, but the job is allocated only
a slice — so an unmodified probe over-sizes and the task thrashes its shared cores or
gets cgroup-OOM-killed. This module is the single home for "what did this job actually
get allocated", so the existing sizers (``_n_workers``, ``_cpu_pack``,
``_host_available_bytes``, ``_plan_gpu_execution``, ``run_jobs_parallel``) consume a
*ceiling* rather than the raw node number — the probe now reads the allocation.

Precedence, highest first: **explicit config override → SLURM env / cgroup limit →
physical node**. Every function is best-effort: an unreadable signal is skipped, and
with no signal at all the result degrades to the physical-node value — so this is a
no-op on an unconfined workstation and on macOS (the self-hosted Mac runner).

Stdlib-only and importing nothing from the package, so it sits *below* ``scope.py`` in
the dependency order and ``scope`` can import ``_effective_cpu_count`` from here
without a cycle. Overrides are read from a plain ``compute`` dict (``max_cpus`` /
``max_ram_gb`` / ``max_gpus``, ``0`` = auto) rather than via ``_section`` for the same
reason.
"""
from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from typing import Any

logger = logging.getLogger("friendchip.runners")

_CGROUP_ROOT = "/sys/fs/cgroup"
_PROC_SELF_CGROUP = "/proc/self/cgroup"


def _under_slurm() -> bool:
    """True when running inside a SLURM allocation (``SLURM_JOB_ID`` set)."""
    return "SLURM_JOB_ID" in os.environ


def _compute_section(config: Mapping[str, Any] | None) -> Mapping[str, Any]:
    """The ``compute`` sub-dict, or an empty mapping. Inlined to avoid importing
    ``scope._section`` (would create an import cycle: scope imports this module)."""
    if not config:
        return {}
    section = config.get("compute")
    return section if isinstance(section, Mapping) else {}


def _env_int(name: str) -> int | None:
    """Parse a positive int env var, else ``None`` (absent / malformed / non-positive)."""
    raw = os.environ.get(name)
    if not raw:
        return None
    try:
        value = int(raw.strip())
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def _read_int_file(path: str) -> int | None:
    """Read a single integer from a cgroup pseudo-file; ``None`` on any failure
    (file absent, ``"max"`` sentinel, unreadable, non-numeric)."""
    try:
        with open(path) as fh:
            raw = fh.read().strip()
    except OSError:
        return None
    if not raw or raw == "max":
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def _node_cpu_count() -> int:
    """Physical-node logical CPU count (the legacy probe value), floored at 1."""
    return os.cpu_count() or 1


def _affinity_cpu_count() -> int | None:
    """Cores this process may actually run on, honouring a cgroup cpuset / CPU
    affinity mask (which SLURM sets from ``--cpus-per-task``). Uses
    ``os.process_cpu_count`` (py3.13+, affinity-aware on Linux) then
    ``os.sched_getaffinity`` (Linux); ``None`` where neither exists (macOS)."""
    proc_count = getattr(os, "process_cpu_count", None)
    if callable(proc_count):
        try:
            n = proc_count()
        except Exception:  # noqa: BLE001 - probe
            n = None
        if n and n > 0:
            return int(n)
    getaffinity = getattr(os, "sched_getaffinity", None)
    if callable(getaffinity):
        try:
            return len(getaffinity(0)) or None
        except Exception:  # noqa: BLE001 - probe
            return None
    return None


def _allocated_cpus() -> int:
    """Auto-detected CPU ceiling for this job — ``min`` of every signal present:
    the physical node, the affinity/cpuset mask, and ``SLURM_CPUS_PER_TASK`` /
    ``SLURM_CPUS_ON_NODE``. Floored at 1. No config override here (see
    ``_effective_cpu_count``)."""
    candidates = [_node_cpu_count()]
    affinity = _affinity_cpu_count()
    if affinity:
        candidates.append(affinity)
    for var in ("SLURM_CPUS_PER_TASK", "SLURM_CPUS_ON_NODE"):
        slurm = _env_int(var)
        if slurm:
            candidates.append(slurm)
            break
    return max(1, min(candidates))


def _cgroup_self_paths() -> list[str]:
    """This process's own cgroup path(s), relative to ``/sys/fs/cgroup``.

    ``/sys/fs/cgroup/memory.max`` — the absolute path the original implementation
    read — only names *this job's* limit when a cgroup **namespace** makes the job's
    cgroup the root. Containers get one; SLURM's namespace support is a separate
    optional plugin, so under a plain ``sbatch`` that file is the root cgroup's (or,
    on this box, absent entirely) and the whole branch is dead. Resolving the real
    path from ``/proc/self/cgroup`` is what makes the v2 read work under SLURM.

    Returns the v2 unified path first (``0::/…``), then any v1 ``memory``
    controller path. Empty when unreadable.
    """
    paths: list[str] = []
    try:
        with open(_PROC_SELF_CGROUP) as fh:
            lines = fh.read().splitlines()
    except OSError:
        return paths
    for line in lines:
        parts = line.split(":", 2)
        if len(parts) != 3:
            continue
        hierarchy, controllers, path = parts
        is_v2_unified = hierarchy == "0" and controllers == ""
        is_v1_memory = "memory" in controllers.split(",")
        if is_v2_unified or is_v1_memory:
            paths.append(path)
    return paths


def _cgroup_v2_headroom() -> int | None:
    """Remaining bytes inside this process's cgroup-v2 memory limits, or ``None``.

    Walks from the process's own cgroup up toward the root and takes the MINIMUM
    headroom across every enclosing limit — not the nearest one. cgroup limits are
    hierarchical by contract: an ancestor's restriction cannot be escaped, and its
    ``memory.current`` includes every descendant, so a parent under pressure from a
    SIBLING binds us even though our own cgroup looks roomy.

    That is the shape this got wrong, and it fails in the dangerous direction. A
    child with ``max=8GiB``/``current=2GiB`` reported 6 GiB while its parent with
    ``max=64GiB``/``current=63GiB`` had 1 GiB left; node-wide free RAM and the
    SLURM nominal grant both agree with the child, so nothing else in the sizing
    chain would have caught it and admission over-subscribed by 6x.

    Falls back to the absolute path (correct inside a cgroup namespace, e.g. a
    container) when ``/proc/self/cgroup`` is unreadable. ``None`` only when NO
    enclosing cgroup states a numeric limit — an unlimited (``max``) level is not
    a constraint and is skipped, never read as zero headroom.
    """
    candidates: list[str] = []
    for rel in _cgroup_self_paths():
        parts = [p for p in rel.split("/") if p]
        # nearest first: /a/b/c, /a/b, /a, /
        while True:
            candidates.append(os.path.join(_CGROUP_ROOT, *parts))
            if not parts:
                break
            parts = parts[:-1]
    candidates.append(_CGROUP_ROOT)  # namespace case / no /proc signal

    seen: set[str] = set()
    headrooms: list[int] = []
    for base in candidates:
        if base in seen:
            continue
        seen.add(base)
        limit = _read_int_file(os.path.join(base, "memory.max"))
        if not limit:
            # Absent, unreadable, or the literal "max" (unlimited): this level
            # enforces nothing, and the walk continues upward rather than
            # stopping — an unlimited child under a limited parent is the
            # ordinary shape of a container inside a slice.
            continue
        current = _read_int_file(os.path.join(base, "memory.current")) or 0
        headrooms.append(max(1, limit - current))
    return min(headrooms) if headrooms else None


def _cgroup_v1_headroom() -> int | None:
    """Remaining bytes inside this process's cgroup-v1 memory limits, or ``None``.

    The v1 counterpart of :func:`_cgroup_v2_headroom`, and hierarchical for the same
    reason — so it takes the MINIMUM headroom across every enclosing limit rather
    than the nearest one. It also subtracts ``memory.usage_in_bytes``, which it
    previously did not: returning the LIMIT where the v2 reader returns the
    HEADROOM made the same allocation look roomier under v1 than under v2 by
    however much was already in use.
    """
    bases = [
        os.path.join(_CGROUP_ROOT, "memory", rel.lstrip("/"))
        for rel in _cgroup_self_paths()
    ]
    bases.append(os.path.join(_CGROUP_ROOT, "memory"))
    seen: set[str] = set()
    headrooms: list[int] = []
    for base in bases:
        parts = [p for p in base[len(_CGROUP_ROOT):].split("/") if p]
        while parts:
            directory = os.path.join(_CGROUP_ROOT, *parts)
            parts = parts[:-1]
            if directory in seen:
                continue
            seen.add(directory)
            limit = _read_int_file(os.path.join(directory, "memory.limit_in_bytes"))
            # v1 uses a huge sentinel (~PB) for "unlimited"; ignore implausibly large.
            if not limit or limit >= (1 << 60):
                continue
            usage = _read_int_file(
                os.path.join(directory, "memory.usage_in_bytes")
            ) or 0
            headrooms.append(max(1, limit - usage))
    return min(headrooms) if headrooms else None


def _slurm_memory_bytes() -> int | None:
    """The SLURM memory grant in bytes, or ``None`` when SLURM states none.

    ``--mem`` → ``SLURM_MEM_PER_NODE``; ``--mem-per-cpu`` → ``SLURM_MEM_PER_CPU``;
    ``--mem-per-gpu`` → ``SLURM_MEM_PER_GPU``. All three are MiB. The GPU form was
    missing, so a ``--mem-per-gpu`` job produced NO memory signal at all and
    [INV-20] silently reverted to node-wide sizing.
    """
    node_mib = _env_int("SLURM_MEM_PER_NODE")
    if node_mib:
        return node_mib * 2**20
    per_cpu_mib = _env_int("SLURM_MEM_PER_CPU")
    if per_cpu_mib:
        return per_cpu_mib * _allocated_cpus() * 2**20
    per_gpu_mib = _env_int("SLURM_MEM_PER_GPU")
    if per_gpu_mib:
        gpus = _allocated_gpus() or 1
        return per_gpu_mib * max(1, gpus) * 2**20
    return None


_WARNED_NO_MEMORY_SIGNAL = False


def _allocated_memory_bytes() -> int | None:
    """Auto-detected host-RAM ceiling for this job in bytes, or ``None`` when no
    confinement signal is readable (unconfined box → caller keeps the psutil value).

    ``min`` of whichever are present: the cgroup v2 headroom, the cgroup v1
    headroom, and the SLURM grant. Each cgroup reader takes the minimum headroom
    across EVERY enclosing limit, not the nearest one — the limits are
    hierarchical, so a parent squeezed by a sibling binds us however roomy our own
    level looks. Both readers resolve this process's OWN cgroup via
    ``/proc/self/cgroup`` rather than reading the absolute root path, which is what
    makes them work under a plain ``sbatch``.

    All three candidates are "bytes we may still use", which is why they can be
    min-ed against each other. The v1 reader used to return the LIMIT instead, so
    the same allocation read roomier under v1 than v2 by whatever was already in
    use; it now subtracts ``memory.usage_in_bytes`` like its v2 counterpart.

    Warns once when running under SLURM with **no** signal at all: that is the case
    where [INV-20] silently degrades to node-wide sizing, and the whole point of the
    invariant is that it must not do so unnoticed.
    """
    global _WARNED_NO_MEMORY_SIGNAL
    candidates = [
        v for v in (_cgroup_v2_headroom(), _cgroup_v1_headroom(), _slurm_memory_bytes())
        if v and v > 0
    ]
    if not candidates:
        if _under_slurm() and not _WARNED_NO_MEMORY_SIGNAL:
            _WARNED_NO_MEMORY_SIGNAL = True
            logger.warning(
                "[allocation] under SLURM but no memory grant is readable (no cgroup "
                "memory.max, no SLURM_MEM_PER_{NODE,CPU,GPU}) — sizing will use the "
                "NODE's memory, which over-admits inside the allocation. Set "
                "compute.max_ram_gb to the job's --mem to restore [INV-20]."
            )
        return None
    return min(candidates)


# SLURM writes this sentinel into CUDA_VISIBLE_DEVICES when a job is allocated NO
# GPU, so the variable is *set* while naming no device. Counting it as one device
# is what made a CPU-only allocation plan GPU work it could not run. Ray used to
# special-case the same string (``ray/_private/accelerators/nvidia_gpu.py``), which
# is where this list came from; it is still the right list.
_GPU_ABSENT_SENTINELS = frozenset({"nodevfiles", "void", "none"})


def _allocated_gpus() -> int | None:
    """Auto-detected GPU **device** count for this job, or ``None`` when
    undeterminable. SLURM sets ``CUDA_VISIBLE_DEVICES`` per GRES, so its length is
    the allocation; falls back to ``SLURM_GPUS_ON_NODE`` / ``SLURM_GPUS``.

    ``0`` is a real answer ("explicitly no GPU"), distinct from ``None`` ("no signal
    — assume the whole box"). Callers must test ``is None``, never truthiness.
    """
    visible = os.environ.get("CUDA_VISIBLE_DEVICES")
    if visible is not None:
        # Empty string => explicitly no GPU; otherwise count comma-separated ids,
        # discarding SLURM's no-GPU sentinel (which is a token, not a device).
        ids = [
            tok for tok in visible.split(",")
            if tok.strip() != "" and tok.strip().lower() not in _GPU_ABSENT_SENTINELS
        ]
        return len(ids)
    for var in ("SLURM_GPUS_ON_NODE", "SLURM_GPUS"):
        n = _env_int(var)
        if n:
            return n
    return None


def _effective_gpu_count(config: Mapping[str, Any] | None = None) -> int | None:
    """Final GPU **device** count: ``_allocated_gpus()`` clamped by the
    ``compute.max_gpus`` override (``>0``). ``None`` when no signal exists.

    This is the allocation-ceiling sibling of ``_effective_cpu_count`` /
    ``_effective_available_bytes``, and it is what ``max_gpus`` is documented to
    mean (an allocation-ceiling override). It is NOT a
    concurrency ceiling — see ``_effective_gpu_ceiling``.
    """
    allocated = _allocated_gpus()
    override = _env_int_like(_compute_section(config).get("max_gpus"))
    if allocated is None:
        return override
    if override:
        return min(allocated, override)
    return allocated


def _effective_cpu_count(config: Mapping[str, Any] | None = None) -> int:
    """Final CPU ceiling: ``_allocated_cpus()`` further clamped by the
    ``compute.max_cpus`` override (``>0``). Floored at 1. The single value every CPU
    sizer should read instead of ``os.cpu_count()`` ([INV-13]/[INV-20])."""
    cores = _allocated_cpus()
    override = _env_int_like(_compute_section(config).get("max_cpus"))
    if override:
        cores = min(cores, override)
    return max(1, cores)


def _effective_available_bytes(
    node_available: int | None, config: Mapping[str, Any] | None = None
) -> int | None:
    """Final host-RAM ceiling: the measured ``node_available`` clamped by the
    allocation (``_allocated_memory_bytes``) and the ``compute.max_ram_gb`` override
    (``>0``). ``None`` only when *both* the measurement and every ceiling are unknown,
    in which case the caller keeps its fixed-``cap`` fallback."""
    candidates = [v for v in (node_available, _allocated_memory_bytes()) if v and v > 0]
    override_gb = _compute_section(config).get("max_ram_gb")
    try:
        override = int(float(override_gb) * 2**30) if override_gb else 0
    except (TypeError, ValueError):
        override = 0
    if override > 0:
        candidates.append(override)
    return min(candidates) if candidates else None


def _effective_gpu_ceiling(
    config_ceiling: int, config: Mapping[str, Any] | None = None
) -> int:
    """A stage's GPU-job ceiling (``compute.max_gpu_jobs``), or ``0`` when this job
    was allocated no GPU at all.

    **``max_gpu_jobs`` counts jobs PER DEVICE, not devices.** Several positions
    sharing one card is the whole basis of ``_plan_gpu_execution``'s
    probe → size → cap — each worker caps its own VRAM ([INV-14]) so the card holds
    them all. So the *device count* must not clamp it: doing so collapsed
    segmentation and tracking to one position at a time under a normal
    ``--gres=gpu:1``, which is every single-GPU SLURM job — i.e. the V100 deploy.
    The device-count ceiling lives in ``_effective_gpu_count``, which is where a
    device count belongs.

    ``0`` (no GPU allocated) is returned as ``0`` rather than floored to 1, so the
    caller can fall back to its CPU path instead of planning GPU work it cannot run.
    """
    devices = _effective_gpu_count(config)
    if devices is not None and devices <= 0:
        return 0
    return max(1, int(config_ceiling))


def _env_int_like(value: Any) -> int | None:
    """Coerce a config value to a positive int, else ``None`` (``0``/unset = auto)."""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None
