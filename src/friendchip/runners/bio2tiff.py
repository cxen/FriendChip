from __future__ import annotations

import fnmatch
import gc
import glob
import hashlib
import json
import logging
import re
import threading
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import psutil

from friendchip.runners._helpers import CHAMBER_NUMBER_OFFSET

if not hasattr(np, "round_"):
    setattr(np, "round_", np.round)  # numpy<2 compat shim

from friendchip.config.adapters import image_source_directory, source_directory
from friendchip.image.channels import (
    ChannelNaming,
    NamingInputs,
    get_scene_channel_names,
    is_phase_channel,
    newly_named_channels,
)
from friendchip.image.contrast import adjust_contrast, convert_digitizer_bits
from friendchip.io.discovery import (
    TIFF_SET_SUFFIX,
    is_real_data_file,
    iter_microscopy_files,
    list_microscopy_input_files,
    no_raw_files_message,
)
from friendchip.io.splits import VERIFICATIONS_DIR_NAME
from friendchip.io.tiff_set import open_raw_image, read_tiff_set
from friendchip.runners._helpers import (
    NOT_ACQUIRED_KEY,
    ProgressCallback,
    _effective_cpu_count,
    _emit,
    _host_available_bytes,
    _is_fluor_channel,
    _n_workers,
    _ram_admission,
    _resolve_positions,
    _section,
    channel_naming_inputs,
    declared_channels,
    export_settings,
    force_recompute,
    frame_runs,
    log_resume_decision,
    name_list,
    report_job_progress,
    run_jobs_parallel,
    save_json_atomic,
    save_tiff_atomic,
    source_position,
)
from friendchip.runners._helpers import _tiff_root as _output_root
from friendchip.runners._helpers.resume import ResumeDecision
from friendchip.stages.base import ResumePreview, StageResult

logger = logging.getLogger("friendchip.bio2tiff")

#: Each frame already exported under the same transform and source is
#: reused; `preview_resume` counts it for `friendchip plan`.
RESUMES_WORK = True
#: The count has to open each raw file's header for its scenes, channels and
#: frame counts — over the share, a data read rather than a directory walk.
PREVIEW_IS_EXPENSIVE = True
PREVIEW_COST = (
    "counting this stage opens each raw file's header over the share "
    "(78 s on a 20-position experiment)"
)

ImageFactory = Callable[[Path], Any]
ImageWriter = Callable[[Path, np.ndarray], None]


@dataclass(frozen=True)
class ProcessingGroup:
    """Positions exported together, over one range of frames."""

    group_id: str
    positions: tuple[int, ...]
    start_frame: int
    end_frame: int


@dataclass(frozen=True)
class DetectedPositionGroup:
    """Positions the raw file holds under one name, with their frame count."""

    group_id: str
    positions: tuple[int, ...]
    frame_count: int
    #: Later than 1 only for imported TIFFs numbered from later on.
    first_frame: int = 1


@dataclass(frozen=True)
class Bio2TiffInspection:
    """What a look into one raw file found, before anything is exported: its positions,
    frames and channels, how each channel was named, and what could not be read.
    """

    reference_file: Path
    scene_count: int
    frame_count: int
    channels: tuple[str, ...]
    scene_names: tuple[str, ...]
    position_groups: tuple[DetectedPositionGroup, ...]
    # What the inspection could not read and stood in for: shown
    # beside the patch by `discover_bio2tiff_inputs`, never silent.
    warnings: tuple[str, ...] = ()
    #: The file's own channel names, in order (the webapp's naming table needs
    #: them), and how each was named.
    raw_channels: tuple[str, ...] = ()
    naming_notes: tuple[str, ...] = ()
    #: The raw channels nobody named, so not offered for selection.
    unnamed_raw_channels: tuple[str, ...] = ()
    # The subset of `warnings` that only says a channel has no name: the webapp's
    # channel table says that on the channel's own row.
    naming_warnings: tuple[str, ...] = ()


def _selected_channels(config: Mapping[str, Any]) -> tuple[str, ...]:
    channels = _section(config, "channels")
    return tuple(name_list(channels.get("selected")))


def _with_promoted(config: Mapping[str, Any], raw: str, name: str) -> dict[str, Any]:
    """A copy of ``config`` with ``name`` selected and ``raw`` out of the scan's
    unnamed record, so the next file of the run does not select it twice and
    the stage's patch carries both (`newly_named_channels`)."""
    out = dict(config)
    chans = dict(_section(config, "channels"))
    chans["selected"] = [*name_list(chans.get("selected")), name]
    b2t = dict(_section(config, "bio2tiff"))
    b2t["unnamed_raw_channels"] = [
        r for r in b2t.get("unnamed_raw_channels") or [] if str(r).strip() != raw
    ]
    out["channels"], out["bio2tiff"] = chans, b2t
    return out


def _scene_count(img: Any) -> int:
    try:
        scenes = img.scenes
        if isinstance(scenes, tuple):
            return len(scenes)
        return int(scenes)
    except (AttributeError, TypeError, ValueError):
        for attr in ("_scenes", "series", "series_count"):
            if hasattr(img, attr):
                value = getattr(img, attr)
                try:
                    return len(value)
                except TypeError:
                    return int(value)
        raise ValueError(
            "Cannot determine number of positions in microscopy file"
        ) from None


def _scene_names(img: Any) -> list[str]:
    try:
        scenes = getattr(img, "scenes")
    except AttributeError:
        return []
    if isinstance(scenes, (list, tuple)):
        return [str(scene) for scene in scenes]
    return []


def _is_generic_position_name(name: str) -> bool:
    return bool(
        re.fullmatch(
            r"(?:xy)?pos(?:ition)?(?:[:_\s-]*\d+)?",
            name.strip(),
            flags=re.IGNORECASE,
        )
    )


def _fallback_group_id(reference_file: Path) -> str:
    return reference_file.stem or "Positions"


def detect_position_groups_from_scene_names(
    scene_names: Iterable[str],
    *,
    fallback_group_id: str,
) -> tuple[tuple[str, tuple[int, ...]], ...]:
    """Group a file's positions by the names it gives them, as ``(name, position
    numbers)`` pairs.

    Leica Mark-and-Find names group by the part before the slash. Otherwise a name
    that is more than a position number starts a group, which holds the positions
    after it.

    Args:
        scene_names: The names, in the order of the file.
        fallback_group_id: The group's name where the file gives none.
    """
    names = [str(name).strip() for name in scene_names]
    mark_and_find: dict[str, list[int]] = {}
    for idx, name in enumerate(names, start=1):
        if "Mark_and_Find" not in name:
            continue
        group_id = name.split("/", 1)[0].strip() if "/" in name else name.strip()
        if not group_id:
            group_id = fallback_group_id
        mark_and_find.setdefault(group_id, []).append(idx)
    if mark_and_find:
        return tuple(
            (group_id, tuple(positions))
            for group_id, positions in mark_and_find.items()
        )

    groups: dict[str, list[int]] = {}
    active_group: str | None = None
    for idx, name in enumerate(names, start=1):
        if name and not _is_generic_position_name(name):
            active_group = name
        if active_group is None:
            active_group = fallback_group_id
        groups.setdefault(active_group, []).append(idx)

    if groups:
        return tuple(
            (group_id, tuple(positions)) for group_id, positions in groups.items()
        )
    return ((fallback_group_id, tuple(range(1, len(names) + 1))),)


def _raw_channel_names(img: Any) -> list[str]:
    """The file's channel names, padded/truncated to its channel count (an
    unnamed channel is ``Channel<N>``, a raw name like any other)."""
    raw_names = get_scene_channel_names(img)
    try:
        channel_count = int(getattr(img.dims, "C", len(raw_names)) or 0)
    except (AttributeError, TypeError, ValueError):
        channel_count = len(raw_names)
    if len(raw_names) > channel_count > 0:
        return raw_names[:channel_count]
    return raw_names + [
        f"Channel{idx}" for idx in range(len(raw_names) + 1, channel_count + 1)
    ]


def _channel_labels(img: Any, naming: NamingInputs | None = None) -> list[str | None]:
    """The stored name of each of the file's channels, None where nobody named it.

    Named by `image.channels.name_channels`: the user's
    declaration, Phase, or the sample sheet's fluorophore of the channel's
    spectral family — never a filter word turned into a fluorophore name.
    """
    return list((naming or NamingInputs()).name(_raw_channel_names(img)).labels)


def _frame_count(img: Any) -> int:
    try:
        return int(getattr(img.dims, "T", 1) or 1)
    except (AttributeError, TypeError, ValueError):
        return 1


# Maximum write futures queued per position before the reading thread blocks.
# Must match the value used in _process_position_for_export.
_MAX_WRITE_PENDING = 4


_FRAME_BYTES_FALLBACK = 2000 * 2000 * 2  # 8 MiB


def _estimate_frame_bytes(img: Any) -> int:
    """Bytes for one 2-D frame (Y × X × dtype itemsize) from BioIO metadata."""
    try:
        h = int(getattr(img.dims, "Y", 0) or 0)
        w = int(getattr(img.dims, "X", 0) or 0)
        if h <= 0 or w <= 0:
            logger.warning(
                "Could not read image dimensions (got %dx%d); using 8 MiB/frame for RAM budgeting",
                h,
                w,
            )
            return _FRAME_BYTES_FALLBACK
        dtype = getattr(img, "dtype", None)
        itemsize: int = dtype.itemsize if hasattr(dtype, "itemsize") else 2
        return h * w * itemsize
    except Exception as exc:  # noqa: BLE001 - besteffort
        logger.warning(
            "Could not estimate frame size from metadata (%s); using 8 MiB/frame", exc
        )
        return _FRAME_BYTES_FALLBACK


_READER_FIXED = 50 << 20  # 50 MiB per BioIO reader (metadata + fixed state)


def _per_position_bytes(
    frame_bytes: int, n_channels: int, batch_frames: int = 1
) -> int:
    """Bounded per-position resident footprint for the LAZY (dask) read path.

    Because frames are read in bounded blocks via ``get_image_dask_data`` (no
    whole-scene preload), a position only ever holds one channel's read block plus
    its short write pipeline and the reader's fixed overhead — the footprint does
    NOT scale with scene length. The write pipeline bounds in-flight frames at
    ``_MAX_WRITE_PENDING``; ``×2+1`` and ``×n_channels`` over-budget for the frame
    being computed and channel interleaving. ``batch_frames × frame_bytes`` is the
    one channel block held during a batched read (bio2tiff's positions run as
    threads of one process, so no per-worker hard cap exists — lean generous).
    """
    per_frame = max(1, frame_bytes) * max(1, n_channels)
    write_pipeline = (_MAX_WRITE_PENDING * 2 + 1) * per_frame
    read_block = max(1, batch_frames) * max(1, frame_bytes)
    return write_pipeline + read_block + _READER_FIXED


def _safe_pos_workers(
    n_positions: int,
    per_pos_bytes: int,
    write_pool_bytes: int = 0,
    *,
    ram_fraction: float = 0.40,
    reserve_bytes: int = 0,
    available_bytes: int | None = None,
) -> int:
    """Position-worker count that fits the per-position footprint in free RAM.

    bio2tiff's positions are threads of one process, so nothing caps a worker's RAM and
    this admission is the only bound. The caller estimates ``per_pos_bytes`` with
    ``_per_position_bytes`` and passes the budget:

    * ``available_bytes``: from ``_host_available_bytes(config)``, the allocation-aware
      door ([INV-20]). Without it the physical node's free RAM is read, which is wrong
      inside a cgroup.
    * ``reserve_bytes``: ``compute.ram_reserve_gb``, the share held back for co-tenants
      on a shared box.
    * ``ram_fraction``: ``compute.ram_headroom_frac``, the share of what is left that
      this run MAY use.

    ``write_pool_bytes`` comes off the result. Sizing floors at one worker, so a tight
    allocation, or one with nothing left, still exports, just serially. Falls back to
    ``n_positions`` when the budget is unknown or the estimate is unusable.
    """
    cpu_ceiling = max(1, n_positions)
    if per_pos_bytes <= 0:
        return cpu_ceiling
    if available_bytes is None:
        # No caller-supplied budget: keep the historical local probe so a direct
        # call still sizes to something, rather than silently admitting all.
        try:
            available_bytes = psutil.virtual_memory().available
        except Exception:  # noqa: BLE001 - besteffort
            return cpu_ceiling
    usable = max(
        0.0, (available_bytes - reserve_bytes) * ram_fraction - write_pool_bytes
    )
    safe = max(1, int(usable / per_pos_bytes))
    return max(1, min(cpu_ceiling, safe))


# Filesystem types whose throughput is latency/seek-bound under concurrency, so
# extra concurrent readers contend for one link rather than scaling. autofs is
# included as network-leaning: in practice it only ever fronts a network share,
# and once that share is mounted its cifs/nfs entry shadows the autofs one (the
# last-wins parse below), so autofs surfaces only pre-mount — when "network" is
# the safe assumption.
_NETWORK_FSTYPES = frozenset(
    {
        "cifs",
        "smbfs",
        "smb2",
        "smb3",
        "nfs",
        "nfs4",
        "ncpfs",
        "afpfs",
        "9p",
        "glusterfs",
        "fuse.glusterfs",
        "ceph",
        "fuse.ceph",
        "lustre",
        "beegfs",
        "davfs",
        "webdav",
        "fuse.sshfs",
        "fuse.rclone",
        "autofs",
    }
)
# I/O ceilings on concurrent position readers (the binding resource for bio2tiff).
_NETWORK_POS_CEILING = 4  # latency-bound storage: more readers thrash the link
_LOCAL_POS_CEILING = 8  # SSD/NVMe: concurrency is CPU/RAM-bound, not seek-bound


def _effective_fstype(mounts_text: str, path: str) -> str | None:
    """Filesystem type serving ``path``, parsed from /proc/mounts content.

    Picks the mount whose mountpoint is the longest prefix of ``path``; on stacked
    mounts at the same point (e.g. autofs then cifs at ``/mnt/share``) the LAST
    entry wins, matching the kernel's active overlay. Returns ``None`` if nothing
    matches. Pure (text in, type out) so it is testable without a real mount.
    """
    realpath = str(Path(path).resolve())
    best_mp: str | None = None
    best_fstype: str | None = None
    for line in mounts_text.splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        # /proc/mounts octal-escapes spaces in the mountpoint as \040.
        mountpoint = parts[1].replace("\\040", " ")
        fstype = parts[2]
        # >= so a later entry at the same (or longer) mountpoint length — a stacked
        # or more-specific mount — overrides an earlier one.
        if (
            realpath == mountpoint or realpath.startswith(mountpoint.rstrip("/") + "/")
        ) and (best_mp is None or len(mountpoint) >= len(best_mp)):
            best_mp = mountpoint
            best_fstype = fstype
    return best_fstype


def _storage_is_network(path: Path | str) -> bool | None:
    """True if ``path`` lives on a network filesystem, ``None`` if undeterminable."""
    try:
        with open("/proc/mounts", encoding="utf-8") as handle:
            mounts_text = handle.read()
    except OSError:
        return None
    fstype = _effective_fstype(mounts_text, str(path))
    if fstype is None:
        return None
    return fstype.lower() in _NETWORK_FSTYPES


def _auto_pos_ceiling(*paths: Path | str | None) -> tuple[int, str]:
    """Resolve the I/O position ceiling from storage type (the probe → size step).

    Network/latency-bound storage → low ceiling (extra readers thrash the share);
    local SSD/NVMe → higher ceiling (concurrency is CPU/RAM-bound). When storage
    is undeterminable (no /proc/mounts, exotic mount) it falls back to the network
    ceiling: under-using a fast local disk is a mild loss, whereas over-subscribing
    a share is the severe slowdown this guards against.
    """
    classes = [_storage_is_network(p) for p in paths if p is not None]
    if any(c is True for c in classes):
        return _NETWORK_POS_CEILING, "network"
    if classes and all(c is False for c in classes):
        return _LOCAL_POS_CEILING, "local"
    return _NETWORK_POS_CEILING, "unknown"


def _coerce_range(value: Any, *, label: str) -> tuple[int, int]:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError(f"{label} must be a two-item range")
    start, end = int(value[0]), int(value[1])
    if start < 1 or end < start:
        raise ValueError(f"{label} must satisfy 1 <= start <= end")
    return start, end


def build_processing_groups(
    config: Mapping[str, Any],
    *,
    scene_count: int | None = None,
    test: bool = False,
) -> list[ProcessingGroup]:
    """Resolve config position/frame selections into concrete work units.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`);
            `positions.mark_and_find_groups_selection` (each group's `position_range`
            and `frame_range`; required) and `positions.mark_and_find_groups_detected`
            (each group's detected position numbers) are read.
        scene_count: The number of scenes (positions) in the raw file; a selected
            position outside `1..scene_count` is dropped. `None` keeps every selected
            position.
        test: Test mode: keep only the first group's first position and the first frame
            of its range.
    """

    positions_section = _section(config, "positions")
    detected = positions_section.get("mark_and_find_groups_detected")
    detected_groups = detected if isinstance(detected, Mapping) else {}
    selection = positions_section.get("mark_and_find_groups_selection")
    if not isinstance(selection, Mapping) or not selection:
        raise ValueError("Missing positions.mark_and_find_groups_selection")

    groups: list[ProcessingGroup] = []
    for raw_group_id, raw_meta in selection.items():
        if not isinstance(raw_meta, Mapping):
            raise ValueError(f"Invalid selection for group {raw_group_id!s}")
        group_id = str(raw_group_id)
        start_pos, end_pos = _coerce_range(
            raw_meta.get("position_range"),
            label=f"{group_id}.position_range",
        )
        start_frame, end_frame = _coerce_range(
            raw_meta.get("frame_range"),
            label=f"{group_id}.frame_range",
        )

        detected_positions = detected_groups.get(group_id)
        if isinstance(detected_positions, (list, tuple)) and detected_positions:
            selected_positions = tuple(
                int(position)
                for position in detected_positions
                if start_pos <= int(position) <= end_pos
            )
        else:
            selected_positions = tuple(range(start_pos, end_pos + 1))

        if scene_count is not None:
            selected_positions = tuple(
                position
                for position in selected_positions
                if 1 <= position <= scene_count
            )
        if not selected_positions:
            continue

        groups.append(
            ProcessingGroup(
                group_id=group_id,
                positions=selected_positions,
                start_frame=start_frame,
                end_frame=end_frame,
            )
        )

    if not groups:
        raise ValueError("No valid bio2tiff positions remain after applying config")

    if test:
        first = groups[0]
        return [
            ProcessingGroup(
                group_id=first.group_id,
                positions=(first.positions[0],),
                start_frame=first.start_frame,
                end_frame=first.start_frame,
            )
        ]
    return groups


def _open_bioimage(path: Path) -> Any:
    return open_raw_image(path)


def _write_tiff(path: Path, image: np.ndarray) -> None:
    save_tiff_atomic(path, image)


def _process_and_write(
    write_fn: ImageWriter,
    path: Path,
    raw: np.ndarray,
    digitizer_bits: str,
    is_phase: bool,
    apply_contrast: bool,
) -> None:
    """Convert + contrast-adjust + write a single frame in a worker thread.

    Keeps CPU work off the main thread so BioIO reads can overlap with
    the previous frame's processing.
    """
    converted = convert_digitizer_bits(raw, digitizer_bits)
    if apply_contrast:
        converted = adjust_contrast(converted, is_phase=is_phase)
    write_fn(path, converted)


#: A fluorescence plane the microscope did not acquire: ``blank`` is constant over
#: the whole plane (all zero included), ``repeated`` is byte-identical to the
#: previous frame's plane of the same channel. A camera frame is never either (read
#: noise alone moves every pixel). Exported, such a plane reads as a real frame and
#: the identity calls fail or go dark on it, so the position is refused instead.
# A mixed-cadence file whose skipped loops hold placeholder planes is believed to
# write both, the disjoint-cadence design's layout b (unverified); this
# check is the refusal of that layout.
PLANE_BLANK = "blank"
PLANE_REPEATED = "repeated"
_PLANE_WHY = {
    PLANE_BLANK: "blank (one value over the whole plane)",
    PLANE_REPEATED: "byte-identical to the previous frame",
}
#: How many frame runs a refusal message spells out before "and N more"; the
#: export record keeps every run.
_REFUSAL_RUNS_SHOWN = 6


def _plane_defect(
    raw: np.ndarray, previous_digest: bytes | None
) -> tuple[str | None, bytes]:
    """``(defect or None, digest)`` of one RAW plane, before any conversion.

    The digest (SHA-256 of the plane's bytes, ~3 ms for a 2048 x 2048 uint16
    plane; ``hashlib`` releases the GIL, so sibling positions keep reading) is
    what the next frame is compared with: one hash per plane, no plane kept.
    ``previous_digest`` is the digest of frame ``n - 1`` of the same channel, or
    ``None`` when there is none to compare with (the range's first frame).
    """
    plane = np.ascontiguousarray(raw)
    digest = hashlib.sha256(memoryview(plane).cast("B")).digest()
    if plane.size == 0 or plane.min() == plane.max():
        return PLANE_BLANK, digest
    if previous_digest is not None and digest == previous_digest:
        return PLANE_REPEATED, digest
    return None, digest


def _spell_runs(runs: Sequence[Sequence[int]]) -> str:
    """``"2-3, 5-6, 8"`` for a message, the first `_REFUSAL_RUNS_SHOWN` runs."""
    shown = [
        f"{lo}" if lo == hi else f"{lo}-{hi}" for lo, hi in runs[:_REFUSAL_RUNS_SHOWN]
    ]
    extra = len(runs) - len(shown)
    return ", ".join(shown) + (f" and {extra} more run(s)" if extra > 0 else "")


def plane_refusal_message(refusal: Mapping[str, Any]) -> str:
    """The one wording of a refused position, for the run's failure line and for
    ``friendchip verify bio2tiff`` (both read the same `refused_positions` entry).

    Args:
        refusal: One `refused_positions` entry of the export record: ``file``,
            ``position``, ``frame_range``, ``last_frame`` and ``planes`` (channel ->
            defect kind -> frame runs).
    """
    planes = refusal.get("planes") or {}
    parts = [
        f"{channel} {'frame' if len(runs) == 1 and runs[0][0] == runs[0][1] else 'frames'}"
        f" {_spell_runs(runs)} {_PLANE_WHY.get(kind, kind)}"
        for channel, kinds in sorted(planes.items())
        for kind, runs in sorted(kinds.items())
    ]
    lo, hi = (list(refusal.get("frame_range") or []) + [None, None])[:2]
    # Only trailing frames bad (an acquisition stopped before its last loop
    # left the slot unfilled): the fix is one number, so say it.
    bad = sorted(
        {
            frame
            for kinds in planes.values()
            for runs in kinds.values()
            for first, last in runs
            for frame in range(int(first), int(last) + 1)
        }
    )
    last_frame = refusal.get("last_frame")
    trailing = (
        bad
        and last_frame is not None
        and bad == list(range(bad[0], int(last_frame) + 1))
        and lo is not None
        and bad[0] > int(lo)
    )
    fix = (
        f"they are the last frames, so end the frame range at {bad[0] - 1} "
        f"({lo}-{hi} now)"
        if trailing
        else f"if these frames are real but unusable, narrow the frame range ({lo}-{hi} now)"
    )
    return (
        f"{refusal.get('file') or refusal.get('source')}:{refusal.get('position')}: "
        f"refused, nothing exported for this position: {'; '.join(parts)}. "
        "A blank plane is no camera frame (a slot the microscope never filled) and "
        f"would be exported as a real one; {fix}."
    )


#: The stage-details key listing the not-acquired frames per position x channel; the
#: record entry's key is `NOT_ACQUIRED_KEY`, read back by `not_acquired_frames`
#: (the mixed-cadence export).
NOT_ACQUIRED_PLANES_KEY = "not_acquired_planes"


def _ordinal(n: int) -> str:
    """``2nd``, ``3rd``, ``11th``: the step of a cadence, for a message."""
    suffix = (
        "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    )
    return f"{n}{suffix}"


def _not_acquired_summary(
    file_name: str,
    pos_name: str,
    channel_name: str,
    not_acquired: Sequence[int],
    frame_start: int,
    frame_end: int,
) -> dict[str, Any]:
    """One position x channel's not-acquired slots, for the log and the details.

    ``every`` is the cadence when the acquired frames are evenly spaced more than
    one frame apart (an "every Nth loop" acquisition), else ``None``: a repeat that
    breaks the pattern is still not an acquisition, but the message says it is
    irregular, since it is not a cadence anyone set.
    """
    gone = set(not_acquired)
    acquired = [f for f in range(frame_start, frame_end + 1) if f not in gone]
    steps = {b - a for a, b in zip(acquired, acquired[1:], strict=False)}
    every = steps.pop() if len(steps) == 1 and min(steps | {2}) > 1 else None
    return {
        "file": file_name,
        "position": pos_name,
        "channel": channel_name,
        "frames": frame_runs(gone),
        "acquired": len(acquired),
        "of": frame_end - frame_start + 1,
        "every": every,
    }


def not_acquired_message(summary: Mapping[str, Any]) -> str:
    """The one wording of a channel's not-acquired slots (`_not_acquired_summary`).

    Args:
        summary: One `_not_acquired_summary` entry: ``file``, ``position``,
            ``channel``, ``frames`` (runs), ``acquired``, ``of`` and ``every``.
    """
    every = summary.get("every")
    cadence = (
        f"acquired every {_ordinal(int(every))} frame"
        if every
        else "acquired IRREGULARLY"
    )
    return (
        f"{summary.get('file')}:{summary.get('position')}/{summary.get('channel')}: "
        f"{cadence} ({summary.get('acquired')} of {summary.get('of')} frames); "
        f"frames {_spell_runs(summary.get('frames') or [])} were not acquired and "
        "are not exported. Segmentation carries each cell's strain onto those "
        "Phase frames."
    )


def _known_not_acquired(
    record: Mapping[str, Any] | None,
    base_filename: str,
    invalidated: Collection[tuple[str, str]],
) -> dict[tuple[str, str], frozenset[int]]:
    """``(dir, prefix)`` -> the frames a previous export of this source recorded as
    not acquired, for the entries still valid (stamped, not invalidated). The run
    and its preview both seed the per-frame decision from it."""
    known: dict[tuple[str, str], frozenset[int]] = {}
    for entry in (record or {}).get("files") or []:
        if not isinstance(entry, Mapping) or not entry.get(NOT_ACQUIRED_KEY):
            continue
        triple = _entry_triple(entry)
        key = (str(entry.get("dir")), str(entry.get("prefix")))
        if (
            triple is None
            or triple[0] != base_filename
            or key in invalidated
            or entry.get("invalidated")
            or not isinstance(entry.get("params"), Mapping)
        ):
            continue
        frames: set[int] = set()
        for span in entry.get(NOT_ACQUIRED_KEY) or []:
            try:
                frames.update(range(int(span[0]), int(span[1]) + 1))
            except (TypeError, ValueError, IndexError):
                continue
        known[key] = frozenset(frames)
    return known


def _export_family(base_filename: str, pos_name: str, channel_name: str) -> str:
    """The glob every export of (source stem, position, channel) matches, at any
    frame range: ``<base>_<PosNN>_*_<Channel>_*``.

    ONE rule for both halves of a re-export at a new frame range: the old range's
    TIFFs it deletes (`_remove_stale_bio2tiff_files`, ``+ ".tif"``) and the old
    range's record entry it drops (`write_export_record`, matched on the entry's
    prefix). The record kept that entry while the disk lost its files, so
    `friendchip verify bio2tiff` reported every old frame missing. Keyed on the source stem too: two sources may share a directory.
    """
    return f"{base_filename}_{pos_name}_*_{channel_name}_*"


def _entry_triple(entry: Mapping[str, Any]) -> tuple[str, str, str] | None:
    """``(source stem, PosNN, Channel)`` of a record entry, from ``dir`` + ``prefix``.

    ``dir`` is ``PosNN/<Channel>`` and ``prefix`` is
    ``<base>_<PosNN>_<start>-<end>_<Channel>_``; anything else is not a bio2tiff
    export entry (it belongs to no family and is never dropped or invalidated).
    """
    parts = str(entry.get("dir") or "").split("/")
    prefix = str(entry.get("prefix") or "")
    if len(parts) != 2:
        return None
    pos_name, channel_name = parts
    head = prefix.removesuffix(f"_{channel_name}_")
    base, sep, _range = head.rpartition(f"_{pos_name}_")
    if head == prefix or not sep or not base:
        return None
    return base, pos_name, channel_name


def _entry_family(entry: Mapping[str, Any]) -> str | None:
    """`_export_family` of a record entry (None when it is not an export entry)."""
    triple = _entry_triple(entry)
    return _export_family(*triple) if triple is not None else None


def _export_params(digitizer_bits: str, apply_contrast: bool) -> dict[str, Any]:
    """What `_process_and_write` turns a raw frame into a TIFF with.

    Both apply to EVERY channel (contrast has a phase and a fluorescence form), so
    both fingerprint every entry. With the source identity, this is what a frame's
    reuse is checked against.
    """
    return {
        "digitizer_bits": str(digitizer_bits),
        "contrast_adjustment": bool(apply_contrast),
    }


def _has_tiffs(output_root: Path, key: tuple[str, str]) -> bool:
    """Whether any TIFF of the record key ``(dir, prefix)`` is on disk."""
    pattern = glob.escape(key[1]) + "*.tif"
    return next((output_root / key[0]).glob(pattern), None) is not None


def _recorded_keys(record: Mapping[str, Any] | None) -> frozenset[tuple[str, str]]:
    """The ``(dir, prefix)`` of every entry the export record holds."""
    return frozenset(
        (str(entry.get("dir")), str(entry.get("prefix")))
        for entry in (record or {}).get("files") or []
        if isinstance(entry, Mapping)
    )


def _presence_reuse_refused(
    output_root: Path,
    key: tuple[str, str],
    recorded: Collection[tuple[str, str]],
    params: Mapping[str, Any],
) -> bool:
    """Whether a channel's TIFFs that NO record entry names must be exported again.

    Their transform is unknown, and every reader takes them as stretched
    (`export_was_raw`). Reused under a raw export they would be stamped
    ``contrast_adjustment: false`` and then stretched a second time on read, so with
    contrast off every frame is written again. A params-less entry is
    the same case (`_changed_entries`). Asked per channel, never of the whole tree:
    the record is written while the export runs, so after a killed run it can name
    some channels of an old tree and not others.
    """
    return (
        params.get("contrast_adjustment") is False
        and key not in recorded
        and _has_tiffs(output_root, key)
    )


def _source_identity(path: Path) -> dict[str, Any]:
    """``{name, size}`` of a raw file. No mtime, for `_phase_listing`'s reason: the
    tree is copied between the share and local disk ("work locally"), and a
    byte-identical copy does not reliably keep its nanosecond mtime."""
    try:
        size: int | None = Path(path).stat().st_size
    except OSError:
        size = None
    identity: dict[str, Any] = {"name": Path(path).name, "size": size}
    if Path(path).suffix.lower() == TIFF_SET_SUFFIX:
        # A list of TIFFs can change and keep its length: its own digest tells
        # (names, and the size and time of the files it opened).
        identity["content"] = read_tiff_set(path).get("content")
    return identity


def _unacquired_in_source(img: Any, channel_idx: int) -> frozenset[int]:
    """Frames the source says the channel has no image for. Only a `.tiffset` knows
    (a channel imaged every few frames has no file between); empty for a raw file,
    whose skipped planes are found by reading them (`_plane_defect`)."""
    missing = getattr(img, "missing_frames", None)
    return frozenset(missing(channel_idx)) if callable(missing) else frozenset()


def _invalidate_changed_entries(
    output_root: Path,
    base_filename: str,
    params: Mapping[str, Any],
    source: Mapping[str, Any],
    *,
    force: bool,
) -> set[tuple[str, str]]:
    """Mark this source's record entries that no longer describe their TIFFs.

    Run on the driver BEFORE a file's positions are dispatched, and written at
    once, so a re-export killed part-way never leaves the old entry vouching for a
    directory holding frames of BOTH transforms. An ``invalidated`` entry is never
    reused, whatever the settings, until a run has cleared the channel's old TIFFs
    and restamped it (`_RunningExportRecord.begin`). Three states: no ``params`` (written before the
    fingerprint; reused by presence and stamped this run), stamped (compared),
    invalidated (re-exported). An unstamped entry under contrast off is invalidated
    too: its frames are read as stretched (`_presence_reuse_refused`).
    ``--force`` invalidates every entry of the source
    up front, for the same reason. Returns the invalidated ``(dir, prefix)`` set.
    """
    path = output_root / EXPORT_RECORD_NAME
    record = read_export_record(output_root)
    if record is None:
        return set()
    invalid, changed = _changed_entries(
        record, base_filename, params, source, force=force
    )
    if changed:
        try:
            save_json_atomic(path, record)
        except OSError as exc:
            logger.warning("Could not invalidate entries in %s: %s", path, exc)
    return invalid


def _changed_entries(
    record: dict[str, Any],
    base_filename: str,
    params: Mapping[str, Any],
    source: Mapping[str, Any],
    *,
    force: bool,
) -> tuple[set[tuple[str, str]], bool]:
    """`_invalidate_changed_entries`' decision without the write: the invalidated
    ``(dir, prefix)`` set, and whether ``record`` (marked in place) changed. The
    preview asks this on a copy, so `plan` and the run judge an entry alike."""
    changed = False
    invalid: set[tuple[str, str]] = set()
    for entry in record.get("files") or []:
        if not isinstance(entry, dict):
            continue
        triple = _entry_triple(entry)
        if triple is None or triple[0] != base_filename:
            continue
        key = (str(entry.get("dir")), str(entry.get("prefix")))
        if entry.get("invalidated"):
            invalid.add(key)
            continue
        recorded = entry.get("params")
        stale = (
            force
            or (
                # Presence-only frames are read as stretched; never stamp them raw
                # (`_presence_reuse_refused`).
                not isinstance(recorded, Mapping)
                and params.get("contrast_adjustment") is False
            )
            or (
                isinstance(recorded, Mapping)
                and (
                    dict(recorded) != dict(params)
                    or (
                        isinstance(entry.get("source"), Mapping)
                        and dict(entry["source"]) != dict(source)
                    )
                )
            )
        )
        if stale:
            entry.pop("params", None)
            entry.pop("source", None)
            entry["invalidated"] = True
            invalid.add(key)
            changed = True
    return invalid, changed


def _frame_output_path(
    output_root: Path,
    base_filename: str,
    pos_name: str,
    group: ProcessingGroup,
    channel_name: str,
    frame_number: int,
) -> Path:
    """Where one frame's TIFF goes ([INV-04]); the name embeds the group's range."""
    filename = (
        f"{base_filename}_{pos_name}_{group.start_frame}-{group.end_frame}_"
        f"{channel_name}_{frame_number:03d}.tif"
    )
    return output_root / pos_name / channel_name / filename


def _frame_is_reusable(output_path: Path, *, force: bool, redo: bool) -> bool:
    """THE per-frame resume decision, for the run and its preview: a non-empty
    TIFF already there is reused unless ``--force`` or its channel's record entry
    was invalidated (``redo``: another transform or source)."""
    return (
        not force
        and not redo
        and output_path.exists()
        and output_path.stat().st_size > 0
    )


def _channel_resume_decision(
    n_frames: int, n_missing: int, *, redo: bool
) -> ResumeDecision:
    """One position × channel's verdict, said once rather than per frame."""
    if n_missing == 0:
        return ResumeDecision(
            True, f"all {n_frames} frame(s) already exported with these settings"
        )
    if redo:
        return ResumeDecision(
            False, "exported with another transform or source — every frame again"
        )
    return ResumeDecision(False, f"{n_missing} of {n_frames} frame(s) to export")


def _export_channels(
    all_labels: Sequence[str | None],
    selected_channel_names: Sequence[str],
    absent_channels: Collection[str],
) -> tuple[list[tuple[int, str]], list[str], list[str]]:
    """``(channel_pairs, missing, dropped)`` for one position: the ``(raw index,
    name)`` pairs to export, the selected names the file lacks (a failure), and
    the ones the sheet declares absent here (not exported). Shared by the run
    and its preview, so both export the same channels."""
    # A channel nobody named is never exported; the run start
    # said so once, with how to declare it.
    channel_pairs = [(i, lab) for i, lab in enumerate(all_labels) if lab]
    if selected_channel_names:
        labels_by_name = {
            label.strip().lower(): (idx, label) for idx, label in channel_pairs
        }
        # A channel the sheet declares absent HERE needs no raw channel.
        absent_lower = {c.strip().lower() for c in absent_channels}
        missing = [
            name
            for name in selected_channel_names
            if name.strip().lower() not in labels_by_name
            and name.strip().lower() not in absent_lower
        ]
        if missing:
            return [], missing, []
        channel_pairs = [
            labels_by_name[name.strip().lower()]
            for name in selected_channel_names
            if name.strip().lower() in labels_by_name
        ]
    dropped: list[str] = []
    if absent_channels:
        # After the selection, so a declared-absent channel is neither "not
        # found" nor exported: the sheet says it holds no strain HERE.
        lowered = {c.strip().lower() for c in absent_channels}
        dropped = [
            name for _i, name in channel_pairs if name.strip().lower() in lowered
        ]
        channel_pairs = [
            (i, name)
            for i, name in channel_pairs
            if name.strip().lower() not in lowered
        ]
    return channel_pairs, [], dropped


def _remove_stale_bio2tiff_files(
    output_root: Path,
    pos_name: str,
    base_filename: str,
    channel_name: str,
    frame_start: int,
    frame_end: int,
    *,
    include_current: bool = False,
) -> int:
    """Delete bio2tiff output files for this position/channel with a different frame range.

    Only removes files that strictly follow the bio2tiff naming convention and
    have a different ``{start}-{end}`` component, so files from other tools or
    frame ranges chosen by the user are never touched. ``include_current`` also
    removes the CURRENT range's files: their record entry was invalidated (another
    transform or source), so none of them may be reused.
    """
    channel_dir = output_root / pos_name / channel_name
    if not channel_dir.is_dir():
        return 0
    current_prefix = (
        f"{base_filename}_{pos_name}_{frame_start}-{frame_end}_{channel_name}_"
    )
    stale_pattern = _export_family(base_filename, pos_name, channel_name) + ".tif"
    removed = 0
    for path in channel_dir.glob(stale_pattern):
        if include_current or not path.name.startswith(current_prefix):
            try:
                path.unlink()
                removed += 1
            except OSError:
                pass
    return removed


def _cleanup_image(img: Any) -> None:
    try:
        reader = getattr(img, "_reader", None)
        clear_cache = getattr(reader, "clear_cache", None)
        if callable(clear_cache):
            clear_cache()
    except Exception:  # noqa: BLE001 - cleanup
        pass
    gc.collect()


def _drain_to(
    pending: list[tuple[Future[None], str]],
    target: int,
    failures: list[str],
) -> int:
    """Drain oldest write futures until len(pending) <= target.

    Returns the count of futures that completed without error.
    Futures are resolved in submission order (FIFO) to bound peak memory:
    the oldest submitted image is freed as soon as its write finishes.
    """
    written = 0
    while len(pending) > target:
        future, label = pending.pop(0)
        try:
            future.result()
            written += 1
        except Exception as exc:  # noqa: BLE001 - besteffort
            failures.append(f"{label}: write error: {exc}")
    return written


def inspect_bio2tiff_reference(
    microscopy_path: str | Path,
    *,
    image_factory: ImageFactory | None = None,
    naming: NamingInputs | None = None,
) -> Bio2TiffInspection:
    """Read one raw file's positions, frames and channels without exporting anything.

    Args:
        microscopy_path: The raw file.
        image_factory: Opens the file; ``None`` uses the built-in reader.
        naming: What the config and sample sheet say of the channel names; ``None``
            names them from the file alone.

    Raises:
        ValueError: The file holds more positions than FriendChip can number.
    """
    path = Path(microscopy_path).expanduser()
    factory = image_factory or _open_bioimage
    img = None
    try:
        img = factory(path)
        scene_count = _scene_count(img)
        if scene_count >= CHAMBER_NUMBER_OFFSET:
            # A chamber's number is CHAMBER_NUMBER_OFFSET + NN*100 + k:
            # an acquired position that high would share a chamber's number.
            raise ValueError(
                f"{path.name} holds {scene_count} positions; FriendChip numbers "
                f"acquired positions below {CHAMBER_NUMBER_OFFSET}"
            )
        scene_names = tuple(_scene_names(img))
        if not scene_names and scene_count > 0:
            scene_names = tuple(f"Pos{idx:02d}" for idx in range(1, scene_count + 1))
        raw_groups = detect_position_groups_from_scene_names(
            scene_names,
            fallback_group_id=_fallback_group_id(path),
        )
        # Imported TIFFs keep the numbers in their names, so a scene between two of
        # them may hold nothing, and the frames may start later than 1.
        present = getattr(img, "position_numbers", None)
        if present is not None:
            raw_groups = ((_fallback_group_id(path), tuple(present)),)
        counted: list[tuple[str, tuple[int, ...], int | None]] = []
        warnings: list[str] = []
        for group_id, positions in raw_groups:
            group_frame_count: int | None = 1
            if positions:
                try:
                    img.set_scene(int(positions[0]) - 1)
                    # Positions of one TIFF set may end at different frames.
                    group_frame_count = getattr(
                        img, "last_frame", None
                    ) or _frame_count(img)
                except Exception as exc:  # noqa: BLE001 - besteffort
                    # A guessed 1 became `frame_range: [1, 1]` in the patch, and the
                    # next export wrote ONE frame per position for this group with
                    # no warning. Stand in the file's own frame count, and say so.
                    group_frame_count = None
                    warnings.append(
                        f"{path.name}: group {group_id}: scene "
                        f"{int(positions[0])} could not be read ({exc}); its frame "
                        "count is the file's"
                    )
                    logger.warning("%s", warnings[-1])
            counted.append((group_id, positions, group_frame_count))
        if scene_count > 0:
            img.set_scene(0)
        frame_count = _frame_count(img)
        position_groups = [
            DetectedPositionGroup(
                group_id=group_id,
                positions=positions,
                frame_count=frame_count if n is None else n,
                first_frame=int(getattr(img, "first_frame", 1)),
            )
            for group_id, positions, n in counted
        ]
        raw = _raw_channel_names(img)
        named = (naming or NamingInputs()).name(raw)
        # Only the channels someone named become `channels.selected`; each other
        # one is said, with how to name it.
        naming_warnings = tuple(
            f"channel {u} — not selected; name it in acquisition.channel_names "
            "or the Bio2TIFF step"
            for u in named.unresolved
        )
        warnings.extend(naming_warnings)
        return Bio2TiffInspection(
            reference_file=path,
            scene_count=scene_count,
            frame_count=frame_count,
            channels=tuple(lab for lab in named.labels if lab),
            scene_names=scene_names,
            position_groups=tuple(position_groups),
            warnings=tuple(warnings),
            raw_channels=tuple(raw),
            naming_notes=named.notes,
            unnamed_raw_channels=tuple(
                r
                for r, lab in zip(named.raw_names, named.labels, strict=True)
                if not lab
            ),
            naming_warnings=naming_warnings,
        )
    finally:
        if img is not None:
            _cleanup_image(img)


def bio2tiff_config_patch_from_inspection(
    inspection: Bio2TiffInspection,
) -> dict[str, Any]:
    """The config changes that select everything an inspected file offers.

    A channel nobody named is recorded and not selected.

    Args:
        inspection: What `inspect_bio2tiff_reference` found.
    """
    scene_count = max(1, int(inspection.scene_count))
    frame_count = max(1, int(inspection.frame_count))
    channels = [str(channel) for channel in inspection.channels if str(channel)]
    position_groups = inspection.position_groups or (
        DetectedPositionGroup(
            _fallback_group_id(inspection.reference_file),
            tuple(range(1, scene_count + 1)),
            frame_count,
        ),
    )
    detected_groups = {
        group.group_id: list(group.positions) for group in position_groups
    }
    selection = {}
    selected_positions: list[int] = []
    detected_group_payload: list[dict[str, Any]] = []
    for group in position_groups:
        if not group.positions:
            continue
        positions = list(group.positions)
        selected_positions.extend(positions)
        selection[group.group_id] = {
            "position_range": [min(positions), max(positions)],
            "frame_range": [group.first_frame, max(1, int(group.frame_count))],
        }
        detected_group_payload.append(
            {
                "group_id": group.group_id,
                "positions": positions,
                "frame_count": max(1, int(group.frame_count)),
            }
        )
    return {
        "positions": {
            "selected": [
                f"Pos{position:02d}" for position in sorted(set(selected_positions))
            ],
            "mark_and_find_groups_detected": detected_groups,
            "mark_and_find_groups_selection": selection,
        },
        "channels": {
            "selected": channels,
        },
        "bio2tiff": {
            "reference_file": inspection.reference_file.name,
            "detected_scene_count": scene_count,
            "detected_frame_count": frame_count,
            "detected_channels": channels,
            # Never offered for selection: a declaration of one selects it
            # (`select_declared_channels`). Written empty too, so a
            # re-scan that names everything clears an older record.
            "unnamed_raw_channels": list(inspection.unnamed_raw_channels),
            "detected_raw_channels": list(inspection.raw_channels),
            "detected_scene_names": list(inspection.scene_names),
            "detected_position_groups": detected_group_payload,
        },
    }


def discover_bio2tiff_inputs(
    config: Mapping[str, Any],
    *,
    files: Iterable[Path] | None = None,
    image_factory: ImageFactory | None = None,
) -> dict[str, Any]:
    """Find an experiment's raw files, inspect the first usable one, and say what to
    select.

    The answer holds the files, what the inspected one contains, the config changes
    that select it, and the errors. Nothing is saved.

    Args:
        config: The experiment config, read for its raw-image folder.
        files: The raw files to look at; ``None`` lists the folder.
        image_factory: Opens a raw file; ``None`` uses the built-in reader.
    """
    image_dir_text = image_source_directory(config)
    if not image_dir_text:
        return {
            "sourceDirectory": "",
            "files": [],
            "reference": None,
            "patch": None,
            "errors": ["Config is missing paths.source_directory."],
        }

    image_dir = Path(image_dir_text).expanduser()
    microscopy_files = (
        list(files) if files is not None else list(iter_microscopy_files(image_dir))
    )
    file_payload = (
        list_microscopy_input_files(image_dir)
        if files is None
        else [
            {
                "name": path.name,
                "path": str(path),
                "sizeBytes": path.stat().st_size if path.exists() else None,
            }
            for path in microscopy_files
        ]
    )
    if not microscopy_files:
        return {
            "sourceDirectory": str(image_dir),
            "files": file_payload,
            "reference": None,
            "patch": None,
            "errors": [no_raw_files_message(image_dir)],
        }

    errors: list[str] = []
    for microscopy_path in microscopy_files:
        try:
            inspection = inspect_bio2tiff_reference(
                microscopy_path,
                image_factory=image_factory,
                naming=channel_naming_inputs(config),
            )
        except Exception as exc:  # noqa: BLE001 - besteffort
            errors.append(f"{microscopy_path.name}: {exc}")
            continue
        patch = bio2tiff_config_patch_from_inspection(inspection)
        errors.extend(inspection.warnings)
        return {
            "sourceDirectory": str(image_dir),
            "files": file_payload,
            "reference": {
                "name": inspection.reference_file.name,
                "path": str(inspection.reference_file),
                "sceneCount": inspection.scene_count,
                "frameCount": inspection.frame_count,
                "channels": list(inspection.channels),
                # The file's own names and how each was named, for the naming
                # table.
                "rawChannels": list(inspection.raw_channels),
                "channelNaming": list(inspection.naming_notes),
                "sceneNames": list(inspection.scene_names),
                "positionGroups": [
                    {
                        "groupId": group.group_id,
                        "positions": list(group.positions),
                        "frameCount": group.frame_count,
                    }
                    for group in inspection.position_groups
                ],
            },
            "patch": patch,
            "errors": errors,
            # What the page shows above the tables. A channel with no name is left
            # out: its own row in the channel table says so, with the reason.
            "scanWarnings": [e for e in errors if e not in inspection.naming_warnings],
        }

    return {
        "sourceDirectory": str(image_dir),
        "files": file_payload,
        "reference": None,
        "patch": None,
        "errors": errors,
    }


def verify_expected_outputs(expected_outputs: Iterable[Path]) -> dict[str, Any]:
    """Verify expected TIFF outputs exist and are non-empty.

    Args:
        expected_outputs: The TIFF paths the export planned to write; each must exist
            and be non-empty.
    """

    expected = list(expected_outputs)
    missing = [path for path in expected if not path.exists()]
    empty = [path for path in expected if path.exists() and path.stat().st_size <= 0]
    failed = missing + empty
    return {
        "expected_images": len(expected),
        "verified_images": len(expected) - len(failed),
        "missing_outputs": [str(path) for path in missing],
        "empty_outputs": [str(path) for path in empty],
    }


EXPORT_RECORD_NAME = "_bio2tiff_export.json"
#: The export record's list of positions refused for planes that are not
#: acquisitions; absent when none is.
REFUSED_POSITIONS_KEY = "refused_positions"
#: The export record's positions still to export, per source stem: what a killed
#: export, or a position that failed, leaves behind. Absent when none is.
UNFINISHED_KEY = "unfinished"


def _refusal_key(refusal: Mapping[str, Any]) -> tuple[str, str]:
    """``(source stem, PosNN)``: what one refusal is about."""
    return str(refusal.get("source") or ""), str(refusal.get("position") or "")


def _export_record_entries(
    expected: Iterable[Path], output_root: Path
) -> tuple[list[dict[str, Any]], list[str]]:
    """Fold an export's expected paths into compact per-directory entries.

    The prefix and the frame-number width are read off the FILENAMES the export
    actually planned, never re-spelled here: a second copy of the naming rule is
    a rule that drifts. A name that does not end in ``_<digits>.tif`` is kept
    literally rather than guessed at.
    """
    groups: dict[tuple[str, str, int], list[int]] = {}
    literal: list[str] = []
    for path in expected:
        try:
            rel_dir = path.parent.relative_to(output_root).as_posix()
        except ValueError:
            literal.append(str(path))
            continue
        stem, sep, tail = path.name.rpartition("_")
        number, _, ext = tail.partition(".")
        if not sep or not number.isdigit() or ext != "tif":
            literal.append(f"{rel_dir}/{path.name}")
            continue
        groups.setdefault((rel_dir, f"{stem}_", len(number)), []).append(int(number))

    entries: list[dict[str, Any]] = []
    for (rel_dir, prefix, width), frames in sorted(groups.items()):
        runs = frame_runs(frames)
        entries.append(
            {
                "dir": rel_dir,
                "prefix": prefix,
                "width": width,
                "frames": runs,
            }
        )
    return entries, sorted(set(literal))


def _expand_export_record(
    record: Mapping[str, Any], output_root: Path
) -> dict[str, list[Path]]:
    """The recorded export as ``{position: [expected path, ...]}``."""
    by_position: dict[str, list[Path]] = {}

    def _add(rel: str) -> None:
        parts = rel.split("/")
        if not parts:
            return
        by_position.setdefault(parts[0], []).append(output_root / rel)

    for entry in record.get("files") or []:
        if not isinstance(entry, Mapping):
            continue
        rel_dir = str(entry.get("dir") or "")
        prefix = str(entry.get("prefix") or "")
        width = int(entry.get("width") or 3)
        for span in entry.get("frames") or []:
            try:
                lo, hi = int(span[0]), int(span[1])
            except (TypeError, ValueError, IndexError):
                continue
            for frame in range(lo, hi + 1):
                _add(f"{rel_dir}/{prefix}{frame:0{width}d}.tif")
    for rel in record.get("literal") or []:
        _add(str(rel))
    return by_position


def write_export_record(
    output_root: Path,
    expected: Iterable[Path],
    *,
    params: Mapping[str, Any] | None = None,
    sources: Mapping[str, Mapping[str, Any]] | None = None,
    refused: Sequence[Mapping[str, Any]] = (),
    not_acquired: Iterable[Path] = (),
    unfinished: Mapping[str, Collection[str]] | None = None,
) -> Path | None:
    """Record what this export EXPECTED to write, beside the TIFFs it wrote.

    [INV-21]: the record is co-located, so deleting the tree deletes it too, and
    ``friendchip verify bio2tiff`` can ask the one question a directory listing
    cannot — *which* channels and *which* frames were meant to be here. Existing
    entries for directories this run did not touch are KEPT: a re-export of two
    positions must not make the other twenty invisible to verification. An entry
    this run SUPERSEDES — same directory and `_export_family`, another frame range,
    whose TIFFs `_remove_stale_bio2tiff_files` has just deleted — goes.

    ``params`` (`_export_params`) and ``sources`` (source stem -> `_source_identity`)
    stamp each entry this run wrote, which is what the next run's reuse is checked
    against (`_invalidate_changed_entries`); an entry written without them is the
    legacy, presence-only kind.

    Args:
        output_root: The TIFF root the export wrote into (`Tiff/`, or
            `Tiff/Verifications/` for a test export); the record is written there as
            `_bio2tiff_export.json`.
        expected: The TIFF paths this export planned to write, folded into one entry per
            directory.
        params: The export parameters to stamp on each entry this run wrote
            (`_export_params`); `None` writes entries without them (the presence-only
            kind).
        sources: Source file stem -> its identity (`_source_identity`), stamped on each
            entry whose source is named; `None` or empty stamps none.
        refused: The positions this run refused, one ``{source, file, position,
            frame_range, planes}`` each, recorded under ``refused_positions`` until the
            position exports cleanly.
        not_acquired: The TIFF paths not written because the plane repeated the one
            before it. Recorded as ``not_acquired`` frame runs on the
            matching entry.
        unfinished: Source file stem -> its positions still to export, replacing that
            source's list in the record (empty clears it); `None` changes no list.
    """
    path = output_root / EXPORT_RECORD_NAME
    previous: dict[str, Any] = {}
    if path.is_file():
        try:
            previous = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.debug("Ignoring an unreadable export record at %s: %s", path, exc)
            previous = {}
    content = _merged_export_record(
        previous,
        output_root,
        expected,
        params=params,
        sources=sources,
        refused=refused,
        not_acquired=not_acquired,
        unfinished=unfinished,
    )
    if not previous and not any(content.values()):
        return None  # nothing to say, and nothing (readable) there to correct
    return _save_export_record(path, content)


def _save_export_record(path: Path, content: Mapping[str, Any]) -> Path | None:
    """Write the record atomically; one that says nothing is removed, not written.

    An empty record would read as "an export recorded nothing", which is not what
    the absence of one means (a tree from before the record).
    """
    try:
        if not any(content.values()):
            path.unlink(missing_ok=True)
            return None
        save_json_atomic(path, content)
    except OSError as exc:
        logger.warning("Could not write the export record at %s: %s", path, exc)
        return None
    return path


def _merged_export_record(
    previous: Mapping[str, Any],
    output_root: Path,
    expected: Iterable[Path] = (),
    *,
    params: Mapping[str, Any] | None = None,
    sources: Mapping[str, Mapping[str, Any]] | None = None,
    refused: Sequence[Mapping[str, Any]] = (),
    not_acquired: Iterable[Path] = (),
    begun: Iterable[tuple[str, str]] = (),
    unfinished: Mapping[str, Collection[str]] | None = None,
) -> dict[str, Any]:
    """``previous`` with this export's entries merged in (`write_export_record`).

    ``begun`` names channels whose export has just started, as ``(dir, prefix)``:
    their entry carries the transform and the source but claims no frame.
    """
    entries, literal = _export_record_entries(expected, output_root)
    skipped, _ = _export_record_entries(not_acquired, output_root)
    by_key = {(e["dir"], e["prefix"]): e for e in entries}
    for gap in skipped:
        entry = by_key.get((gap["dir"], gap["prefix"]))
        if entry is None:
            entry = {**gap, "frames": []}
            entries.append(entry)
            by_key[(gap["dir"], gap["prefix"])] = entry
        entry[NOT_ACQUIRED_KEY] = gap["frames"]
    entries += [
        {"dir": rel_dir, "prefix": prefix, "frames": []} for rel_dir, prefix in begun
    ]
    for entry in entries:
        triple = _entry_triple(entry)
        if params is not None:
            entry["params"] = dict(params)
        if sources and triple is not None and triple[0] in sources:
            entry["source"] = dict(sources[triple[0]])
    written = {(e["dir"], e["prefix"]) for e in entries}
    families = {
        (e["dir"], fam) for e in entries if (fam := _entry_family(e)) is not None
    }

    def _superseded(entry: Mapping[str, Any]) -> bool:
        if (entry.get("dir"), entry.get("prefix")) in written:
            return True
        return any(
            entry.get("dir") == d and fnmatch.fnmatchcase(str(entry.get("prefix")), fam)
            for d, fam in families
        )

    refused_keys = {_refusal_key(r) for r in refused}

    def _refused_here(entry: Mapping[str, Any]) -> bool:
        triple = _entry_triple(entry)
        return triple is not None and (triple[0], triple[1]) in refused_keys

    kept = [
        entry
        for entry in (previous.get("files") or [])
        if isinstance(entry, Mapping)
        and not _superseded(entry)
        and not _refused_here(entry)
    ]
    merged_literal = sorted(
        set(literal) | {str(rel) for rel in (previous.get("literal") or [])}
    )
    exported_keys = {
        (triple[0], triple[1])
        for e in entries
        if (triple := _entry_triple(e)) is not None
    }
    refusals = sorted(
        [
            dict(r)
            for r in (previous.get(REFUSED_POSITIONS_KEY) or [])
            if isinstance(r, Mapping)
            and _refusal_key(r) not in refused_keys | exported_keys
        ]
        + [dict(r) for r in refused],
        key=_refusal_key,
    )
    content: dict[str, Any] = {
        "files": sorted(
            kept + entries, key=lambda e: (e.get("dir", ""), e.get("prefix", ""))
        ),
        "literal": merged_literal,
    }
    if refusals:
        content[REFUSED_POSITIONS_KEY] = refusals
    waiting = {
        str(stem): list(names)
        for stem, names in (previous.get(UNFINISHED_KEY) or {}).items()
    }
    waiting |= {stem: sorted(names) for stem, names in (unfinished or {}).items()}
    if any(waiting.values()):
        content[UNFINISHED_KEY] = {k: v for k, v in sorted(waiting.items()) if v}
    return content


class _RunningExportRecord:
    """The export record kept true while one source file is being exported, so a
    killed export resumes instead of starting again.

    Three writes, never one per frame:

    * at the start, the positions still to export go under ``unfinished``, which is
      what stops `verify_bio2tiff_outputs` passing a killed export;
    * `begin`, before a position's first frame, stamps each channel that holds no
      TIFF yet with this run's transform and source, and claims no frame. Every TIFF
      that then appears is this run's and complete (each is renamed into place), so
      the next run reuses it by presence;
    * `finish` records the position's frames and takes it off ``unfinished``.

    Per position, not per time interval: a position boundary is when a claim becomes
    true, and two small files beside a position's hundreds of TIFFs cost a network
    share nothing. A channel already holding TIFFs that this run cannot vouch for is
    not stamped until the export ends.
    """

    def __init__(
        self,
        output_root: Path,
        source_stem: str,
        *,
        params: Mapping[str, Any],
        source: Mapping[str, Any],
        invalidated: Collection[tuple[str, str]],
        wanted: Mapping[str, tuple[str, Collection[str]]],
    ) -> None:
        """``wanted``: position -> (its files' ``<start>-<end>``, the selected channel
        names it should hold; empty = every named one, known only to `begin`)."""
        self._root = output_root
        self._stem = source_stem
        self._params = params
        self._source = source
        self._lock = threading.Lock()  # begin: position threads; finish: the driver
        self._record: dict[str, Any] = read_export_record(output_root) or {}
        self.recorded = _recorded_keys(self._record)
        self._vouched = self.recorded - frozenset(invalidated)
        earlier = (self._record.get(UNFINISHED_KEY) or {}).get(source_stem) or []
        held: dict[tuple[str, str], set[str]] = {}
        for rel_dir, prefix in self._vouched:
            triple = _entry_triple({"dir": rel_dir, "prefix": prefix})
            if triple is not None and triple[0] == source_stem:
                _base, pos_name, channel = triple
                frames = prefix.removesuffix(f"_{channel}_").rpartition("_")[2]
                held.setdefault((pos_name, frames), set()).add(channel.lower())
        self.unfinished = {
            pos_name
            for pos_name, (frames, channels) in wanted.items()
            if pos_name in earlier
            or not (have := held.get((pos_name, frames)))
            or {c.strip().lower() for c in channels} - have
        }
        if self.unfinished or earlier:
            self._save()

    def _save(self, expected: Iterable[Path] = (), **merged: Any) -> None:
        self._record = _merged_export_record(
            self._record,
            self._root,
            expected,
            params=self._params,
            sources={self._stem: self._source},
            unfinished={self._stem: self.unfinished},
            **merged,
        )
        _save_export_record(self._root / EXPORT_RECORD_NAME, self._record)

    def begin(self, pos_name: str, keys: Iterable[tuple[str, str]]) -> None:
        """A position is about to write its first frame, its old TIFFs already gone."""
        fresh = [
            key
            for key in keys
            if key not in self._vouched and not _has_tiffs(self._root, key)
        ]
        if fresh:
            with self._lock:
                self.unfinished.add(pos_name)
                self._save(begun=fresh)

    def finish(self, pos_name: str, result: Mapping[str, Any]) -> None:
        """A position is done. One that failed stays unfinished, except a refused one,
        whose refusal is what the record says of it."""
        if result["failures"] and not result.get("refused"):
            return
        with self._lock:
            if pos_name not in self.unfinished:
                return  # recorded in full before this run
            self.unfinished.discard(pos_name)
            self._save(
                result["expected_outputs"],
                refused=[result["refused"]] if result.get("refused") else [],
                not_acquired=result.get("not_acquired_outputs", ()),
            )


def read_export_record(output_root: Path) -> dict[str, Any] | None:
    """The co-located export record, or ``None`` when there is none to read.

    An ABSENT record is deliberately not a finding: every tree exported before
    this stage recorded one has none, and failing those would be a reporting
    regression rather than a discovery.

    Args:
        output_root: The TIFF root to read `_bio2tiff_export.json` from (`Tiff/`).
    """
    path = output_root / EXPORT_RECORD_NAME
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Unreadable export record at %s: %s", path, exc)
        return None
    return data if isinstance(data, dict) else None


def verify_bio2tiff_outputs(config: Mapping[str, Any]) -> dict[str, Any]:
    """Verify the configured positions' TIFFs are present, not empty and readable.

    Called by ``friendchip verify bio2tiff``. The expected files come from the export's
    own record, ``_bio2tiff_export.json``, filtered to ``positions.selected``
    ([INV-11]). Only the record knows which channels and frames the export was for. A
    folder listing would pass a position that holds one frame of one channel. A
    position the record lists as unfinished, after a killed or failed export, fails.

    Trees exported before the record existed have none. The check then scans the
    folders, which says less, and ``expected_from`` in the result states which was used.

    Each file must be readable: ``PIL Image.verify()`` finds truncated and corrupt
    files, which segmentation would otherwise read. Test output under ``Verifications/``
    is left out.

    Args:
        config: The experiment config: the source and TIFF directories and
            `positions.selected`. The channel selection is not read; every channel in
            the record is checked.
    """
    # source_directory, not the image dir: verify checks the TIFFs bio2tiff WROTE,
    # which live under the working directory even when the raw image does not.
    from friendchip.config.adapters import source_directory

    src_str = source_directory(config)
    if not src_str:
        return {
            "ok": False,
            "verified_files": 0,
            "missing_files": ["source_directory not configured"],
        }
    try:
        export_settings(config)
    except ValueError as exc:  # run() refuses it too
        return {
            "ok": False,
            "verified_files": 0,
            "missing_files": [],
            "error": str(exc),
        }

    tiff_root = _output_root(config, Path(src_str))
    if not tiff_root.is_dir():
        return {"ok": False, "verified_files": 0, "missing_files": [str(tiff_root)]}

    def _pos_tiffs(root: Path) -> list[Path]:
        return sorted(
            p
            for p in root.rglob("*.tif")
            if VERIFICATIONS_DIR_NAME not in p.parts and is_real_data_file(p)
        )

    # What bio2tiff exports are the ACQUIRED positions: a chamber's is its source
    # image's, once however many chambers it has.
    positions = list(
        dict.fromkeys(source_position(config, p) for p in _resolve_positions(config))
    )
    missing: list[str] = []
    expected: list[Path] = []
    record = read_export_record(tiff_root)
    expected_from = "export record" if record is not None else "discovery"
    refused: list[dict[str, Any]] = []

    if record is not None:
        recorded = _expand_export_record(record, tiff_root)
        refusals_by_pos: dict[str, list[dict[str, Any]]] = {}
        for refusal in record.get(REFUSED_POSITIONS_KEY) or []:
            if isinstance(refusal, Mapping):
                refusals_by_pos.setdefault(str(refusal.get("position")), []).append(
                    dict(refusal)
                )
        unfinished_by_pos: dict[str, list[str]] = {}
        for stem, names in (record.get(UNFINISHED_KEY) or {}).items():
            for name in names:
                unfinished_by_pos.setdefault(str(name), []).append(str(stem))
        wanted = positions or sorted(
            set(recorded) | set(refusals_by_pos) | set(unfinished_by_pos)
        )
        for pos in wanted:
            pos_expected = recorded.get(pos) or []
            missing.extend(
                f"{tiff_root / pos}: the export of {stem} did not finish this "  # chamber-source-exempt: sources
                "position; run bio2tiff again, it continues where it stopped"
                for stem in unfinished_by_pos.get(pos, ())
            )
            if refusals_by_pos.get(pos):
                # The run refused it for planes that are not acquisitions:
                # say why, not just that the directory is empty.
                refused.extend(refusals_by_pos[pos])
                missing.extend(plane_refusal_message(r) for r in refusals_by_pos[pos])
                expected.extend(pos_expected)
            elif not pos_expected and pos not in unfinished_by_pos:
                # A selected position the export never recorded is a real gap —
                # the same verdict the old listing gave an empty directory, and
                # now it also fires when the directory holds someone else's file.
                missing.append(str(tiff_root / pos))  # chamber-source-exempt: sources
            else:
                expected.extend(pos_expected)
        for path in expected:
            if not path.exists():
                missing.append(str(path))
    elif positions:
        for pos in positions:
            pos_dir = tiff_root / pos  # chamber-source-exempt: sources, above
            pos_tiffs = _pos_tiffs(pos_dir) if pos_dir.is_dir() else []
            if not pos_tiffs:
                # A selected position with no exported TIFFs is a real gap.
                missing.append(str(pos_dir))
            else:
                expected.extend(pos_tiffs)
    else:
        expected = _pos_tiffs(tiff_root)

    if not expected and not missing:
        return {
            "ok": False,
            "verified_files": 0,
            "missing_files": [str(tiff_root)],
            "expected_from": expected_from,
        }

    from PIL import Image, UnidentifiedImageError

    bad: list[str] = list(missing)
    present = [path for path in expected if path.exists()]
    for path in present:
        if path.stat().st_size == 0:
            bad.append(str(path))
            continue
        try:
            with Image.open(path) as img:
                img.verify()
        except (UnidentifiedImageError, OSError, ValueError):
            bad.append(str(path))

    return {
        "ok": len(bad) == 0,
        "verified_files": len(present) - (len(bad) - len(missing)),
        "missing_files": bad,
        "expected_images": len(expected),
        "expected_from": expected_from,
        **({REFUSED_POSITIONS_KEY: refused} if refused else {}),
    }


def _declared_channels_by_position(
    config: Mapping[str, Any],
) -> dict[int, tuple[str, ...]]:
    """The sheet's ``{position: channels holding a strain}``, or ``{}`` when it cannot say."""
    try:
        return declared_channels(Path(source_directory(config)), dict(config))
    except Exception as exc:  # noqa: BLE001 - besteffort: metadata must never fail an export
        logger.debug("Could not read the strain declaration: %s", exc)
        return {}


def _absent_channels_for(
    declared: Mapping[int, tuple[str, ...]],
    position_index: int,
    selected_channel_names: tuple[str, ...],
) -> frozenset[str]:
    """Selected fluorescence channels the sheet declares hold NO strain at this position.

    Empty unless the sheet positively names other channels for the position — no
    sheet, no species column, an uncovered position, all give ``frozenset()`` and the
    export behaves exactly as before. Phase-like channels are never absent.
    """
    names = declared.get(int(position_index))
    if not names:
        return frozenset()
    held = {n.lower() for n in names}
    return frozenset(
        c
        for c in selected_channel_names
        if _is_fluor_channel(c) and c.strip().lower() not in held
    )


def _naming_refusal(
    named: ChannelNaming,
    selected: tuple[str, ...],
    declared_by_position: Mapping[int, tuple[str, ...]],
    positions: Sequence[int],
    file_name: str,
    progress_callback: ProgressCallback | None,
) -> str | None:
    """Print how this file's channels were named; refuse the file when a selected
    channel is supplied by no raw channel and the sheet does not declare it
    absent at every position. An unnamed raw channel nobody
    selected is only reported, once, with how to declare it."""
    for note in named.notes:
        _emit(progress_callback, f"  channel {note}")
    # A channel the file names but nobody selected is not exported; say so, or a
    # declared channel vanishes from every stage after this one without a
    # word (FITC declared as Green after the scan, rc=0 downstream). (An
    # empty selection exports every named channel, so nothing is left out.)
    chosen = {c.strip().lower() for c in selected}
    for raw, lab in zip(named.raw_names, named.labels, strict=True):
        if chosen and lab and lab.strip().lower() not in chosen:
            msg = (
                f"  {file_name}: channel {raw} is named {lab}, but {lab} is not in "
                f"channels.selected, so it is NOT exported. To export it, add it "
                f"there or re-Scan in the webapp's Bio2TIFF step"
            )
            logger.warning(msg.strip())
            _emit(progress_callback, msg)
    resolved = {lab.strip().lower() for lab in named.labels if lab}
    absent_everywhere = (
        set.intersection(
            *(
                {
                    c.strip().lower()
                    for c in _absent_channels_for(declared_by_position, p, selected)
                }
                for p in positions
            )
        )
        if positions
        else set()
    )
    missing = [
        c
        for c in selected
        if c.strip().lower() not in resolved
        and c.strip().lower() not in absent_everywhere
    ]
    howto = (
        'declare it in the config: "acquisition": {"channel_names": '
        '[{"raw": "<raw name>", "name": "<fluorophore>"}]}, or in the webapp\'s '
        "Bio2TIFF step"
    )
    if named.unresolved and not missing:
        _emit(
            progress_callback,
            f"  {file_name}: not exported, nobody named it — "
            + "; ".join(named.unresolved)
            + f". To export it, {howto}.",
        )
    if not missing:
        return None
    return (
        f"{file_name}: selected channel(s) {', '.join(missing)} are named by none of "
        f"the file's channels ({'; '.join(named.unresolved) or 'all named otherwise'}). "
        f"The name comes from your declaration or the sample sheet, never the "
        f"microscope's filter label — {howto}."
    )


def _process_position_for_export(
    *,
    microscopy_path: Path,
    position_index: int,
    group: ProcessingGroup,
    base_filename: str,
    output_root: Path,
    image_factory: ImageFactory,
    write_image: ImageWriter,
    write_executor: ThreadPoolExecutor,
    selected_channel_names: tuple[str, ...],
    digitizer_bits: str,
    apply_contrast: bool,
    read_batch: int,
    progress_callback: ProgressCallback | None,
    absent_channels: frozenset[str] = frozenset(),
    force: bool = False,
    invalidated: frozenset[tuple[str, str]] = frozenset(),
    naming: NamingInputs | None = None,
    known_not_acquired: Mapping[tuple[str, str], frozenset[int]] | None = None,
    running_record: _RunningExportRecord | None = None,
) -> dict[str, Any]:
    """Process one position: open a dedicated reader, extract all frames, write TIFFs.

    Positions of one file run concurrently, so each call opens its own reader. Frame
    writes go to the caller's ``write_executor``.

    * ``absent_channels`` hold NO strain here by the sample sheet and are not exported
      (user, 2026-09-08).
    * A TIFF already there is reused, unless ``force`` or its
      ``(dir, prefix)`` is in ``invalidated``: that channel is cleared and exported in
      full.
      So is one whose TIFFs no record names, with contrast off
      (`_presence_reuse_refused`).
    * ``known_not_acquired`` names frames a previous run recorded as not acquired;
      ``force`` or a cleared channel ignores it.
    * ``running_record`` is told when the first frame is about to be written.

    Every fluorescence plane read is checked (`_plane_defect`). One BLANK
    plane refuses the position: all its TIFFs are removed and ``result["refused"]``
    names every frame. A REPEATED plane is a slot the microscope did not acquire: it is not written and goes to ``result["not_acquired_outputs"]``.
    Reused frames are not re-checked, except the one before a read span.
    """
    result: dict[str, Any] = {
        "images_written": 0,
        "images_skipped": 0,
        "files_removed": 0,
        "positions_processed": 0,
        "failures": [],
        "expected_outputs": [],
    }
    pos_name = f"Pos{position_index:02d}"
    img: Any = None
    try:
        img = image_factory(microscopy_path)
        img.set_scene(position_index - 1)
        all_labels = _channel_labels(img, naming)
        if not all_labels:
            result["failures"].append(
                f"{microscopy_path.name}:{pos_name}: no channels detected"
            )
            return result

        channel_pairs, missing_channels, dropped = _export_channels(
            all_labels, selected_channel_names, absent_channels
        )
        if missing_channels:
            result["failures"].append(
                f"{microscopy_path.name}:{pos_name}: selected "
                "channel(s) not found: " + ", ".join(missing_channels)
            )
            return result
        if dropped:
            _emit(
                progress_callback,
                f"  {pos_name}: {', '.join(dropped)} declared absent by the sample sheet "
                "— not exported",
            )

        n_frames = _frame_count(img)
        frame_start = group.start_frame
        frame_end = min(group.end_frame, n_frames)
        if frame_start > frame_end:
            result["failures"].append(
                f"{microscopy_path.name}:{pos_name}: frame range "
                f"{group.start_frame}-{group.end_frame} exceeds "
                f"available frames 1-{n_frames}"
            )
            return result

        # Stale-removal must match the range embedded in the output filenames
        # (group.start_frame-group.end_frame below), NOT the clamped frame_end.
        # If group.end_frame exceeds the available frames, the clamped value
        # would never match the just-written filenames, so every resume run
        # would treat its own output as stale and delete+rewrite it.
        redo: set[str] = set()
        keys: list[tuple[str, str]] = []
        recorded = running_record.recorded if running_record else frozenset()
        params = _export_params(digitizer_bits, apply_contrast)
        for _idx, channel_name in channel_pairs:
            prefix = (
                f"{base_filename}_{pos_name}_{group.start_frame}-{group.end_frame}_"
                f"{channel_name}_"
            )
            key = (f"{pos_name}/{channel_name}", prefix)
            keys.append(key)
            unknown = _presence_reuse_refused(output_root, key, recorded, params)
            if unknown or key in invalidated:
                redo.add(channel_name)
                why = (
                    "TIFFs of unknown contrast, named by no export record"
                    if unknown
                    else "exported with another transform or source"
                )
                _emit(
                    progress_callback,
                    f"  {pos_name}/{channel_name}: {why} — re-exporting every frame",
                )
            result["files_removed"] += _remove_stale_bio2tiff_files(
                output_root,
                pos_name,
                base_filename,
                channel_name,
                group.start_frame,
                group.end_frame,
                include_current=channel_name in redo,
            )
        if running_record is not None:
            running_record.begin(pos_name, keys)
        _emit(
            progress_callback,
            (
                f"Writing {microscopy_path.name}:{pos_name} "
                f"frames {frame_start}-{frame_end}, channels "
                + ", ".join(channel_name for _idx, channel_name in channel_pairs)
            ),
        )

        pending: list[tuple[Future[None], str]] = []
        # Bound in-flight writes per position; the shared write_executor
        # is also used by sibling positions, so keep the local queue short.
        # _MAX_WRITE_PENDING is the module constant used by _per_position_bytes
        # to budget RAM; change both together.
        max_pending = _MAX_WRITE_PENDING
        # BATCHED LAZY read: get_image_dask_data computes only the requested frames
        # (the eager get_image_data caches the WHOLE scene: 15.3 GiB for 5 frames of
        # an 853-frame scene). One .compute() per frame is one network round-trip, so
        # pull `read_batch` frames per channel per .compute(); memory stays one block.
        batch = max(1, read_batch)
        n_missing_by_channel = {name: 0 for _idx, name in channel_pairs}
        # Every plane of a non-transmitted channel this run reads is checked, and
        # Phase is exempt. ``last_digest`` is the channel's latest
        # read plane as (frame number, digest), across blocks; a plane is compared
        # only with frame n - 1, which the read below always includes.
        checked = {name: not is_phase_channel(name) for _idx, name in channel_pairs}
        last_digest: dict[str, tuple[int, bytes]] = {}
        defects: dict[str, dict[str, list[int]]] = {}
        # Frames of each channel that are a repeat of the previous plane: slots
        # not acquired. Seeded from the record unless this channel
        # is re-exported in full; a missing frame found to be one is not missing.
        known = known_not_acquired or {}
        not_acq: dict[str, set[int]] = {}
        unacquired = {
            name: _unacquired_in_source(img, idx) for idx, name in channel_pairs
        }
        for _idx, channel_name in channel_pairs:
            prefix = (
                f"{base_filename}_{pos_name}_{group.start_frame}-{group.end_frame}_"
                f"{channel_name}_"
            )
            seeded = (
                set()
                if force or channel_name in redo
                else set(known.get((f"{pos_name}/{channel_name}", prefix), ()))
            )
            not_acq[channel_name] = seeded | unacquired[channel_name]
        n_missing_not_acq = {name: 0 for _idx, name in channel_pairs}
        try:
            for block_start in range(frame_start - 1, frame_end, batch):
                block_end = min(block_start + batch, frame_end)
                block_frames = list(range(block_start, block_end))
                for frame_idx in block_frames:
                    frame_number = frame_idx + 1
                    report_job_progress(
                        frame_number - frame_start, frame_end - frame_start + 1
                    )
                    if (
                        frame_number in (frame_start, frame_end)
                        or frame_number % 10 == 0
                    ):
                        _emit(
                            progress_callback,
                            (
                                f"{microscopy_path.name}:{pos_name}: "
                                f"frame {frame_number}/{frame_end}"
                            ),
                        )
                for channel_idx, channel_name in channel_pairs:
                    missing: list[tuple[int, Path]] = []
                    if defects:
                        # Refused: nothing more is written. A checked channel is
                        # still read to the end, so the refusal names every frame.
                        if not checked[channel_name]:
                            continue
                        span_start, span_end = block_frames[0], block_frames[-1]
                    else:
                        # Record expected outputs and skip already-exported
                        # frames, collecting only the missing ones to read.
                        for frame_idx in block_frames:
                            if frame_idx + 1 in not_acq[channel_name]:
                                continue  # recorded as not acquired: nothing to write
                            output_path = _frame_output_path(
                                output_root,
                                base_filename,
                                pos_name,
                                group,
                                channel_name,
                                frame_idx + 1,
                            )
                            result["expected_outputs"].append(output_path)
                            # `force=` is the resume decision, not a filter applied
                            # after it: a forced export must re-read and overwrite.
                            if _frame_is_reusable(
                                output_path, force=force, redo=channel_name in redo
                            ):
                                result["images_skipped"] += 1
                            else:
                                missing.append((frame_idx, output_path))
                        n_missing_by_channel[channel_name] += len(missing)
                        if not missing:
                            continue
                        # Read the contiguous span covering the missing frames in
                        # one lazy compute; on a fresh run this is the whole block.
                        span_start = missing[0][0]
                        span_end = missing[-1][0]
                    if checked[channel_name]:
                        prev = last_digest.get(channel_name)
                        if span_start > 0 and (prev is None or prev[0] != span_start):
                            # Frame n - 1 was reused, not read, or lies before the
                            # range: read it too, so the plane is still compared
                            # with its neighbour (a range may start on a copy).
                            span_start -= 1
                    span_frames = list(range(span_start, span_end + 1))
                    image = img.get_image_dask_data("TYX", T=span_frames, C=channel_idx)
                    if image is None:
                        continue
                    block = np.asarray(image.compute())
                    del image  # release dask state before queuing writes
                    pos_in_span = {fi: i for i, fi in enumerate(span_frames)}
                    if checked[channel_name]:
                        for frame_idx in span_frames:
                            if frame_idx + 1 in unacquired[channel_name]:
                                continue  # no image to judge
                            prev = last_digest.get(channel_name)
                            defect, digest = _plane_defect(
                                block[pos_in_span[frame_idx]],
                                prev[1] if prev and prev[0] == frame_idx else None,
                            )
                            # Keyed by the 1-based frame number: the next plane
                            # (index frame_idx + 1) compares with it.
                            last_digest[channel_name] = (frame_idx + 1, digest)
                            if frame_idx + 1 < frame_start:
                                continue  # read only as a neighbour
                            if defect == PLANE_REPEATED:
                                not_acq[channel_name].add(frame_idx + 1)
                            elif defect is not None:
                                defects.setdefault(channel_name, {}).setdefault(
                                    defect, []
                                ).append(frame_idx + 1)
                    if defects:
                        del block
                        continue
                    is_phase = is_phase_channel(channel_name)
                    for frame_idx, output_path in missing:
                        if frame_idx + 1 in not_acq[channel_name]:
                            n_missing_not_acq[channel_name] += 1
                            continue
                        raw = block[pos_in_span[frame_idx]]
                        label = f"{microscopy_path.name}:{pos_name}:{output_path.name}"
                        future = write_executor.submit(
                            _process_and_write,
                            write_image,
                            output_path,
                            raw,
                            digitizer_bits,
                            is_phase,
                            apply_contrast,
                        )
                        pending.append((future, label))
                        result["images_written"] += _drain_to(
                            pending, max_pending, result["failures"]
                        )
                    del block
        finally:
            result["images_written"] += _drain_to(pending, 0, result["failures"])

        if defects:
            # After the drain, so no queued write lands after the delete. Every
            # channel of the position goes, Phase included: it is the POSITION
            # that is refused, and a Phase-only directory would be segmented.
            for _idx, channel_name in channel_pairs:
                _remove_stale_bio2tiff_files(
                    output_root,
                    pos_name,
                    base_filename,
                    channel_name,
                    group.start_frame,
                    group.end_frame,
                    include_current=True,
                )
            refusal = {
                "source": base_filename,
                "file": microscopy_path.name,
                "position": pos_name,
                "frame_range": [group.start_frame, group.end_frame],
                "last_frame": frame_end,
                "planes": {
                    channel: {
                        kind: frame_runs(frames) for kind, frames in kinds.items()
                    }
                    for channel, kinds in sorted(defects.items())
                },
            }
            message = plane_refusal_message(refusal)
            logger.warning(message)
            if progress_callback is not None:  # without one, _emit would log it twice
                _emit(progress_callback, message)
            result.update(
                images_written=0,
                images_skipped=0,
                expected_outputs=[],
                refused=refusal,
            )
            result["failures"].append(message)
            return result

        not_acquired_paths: set[Path] = set()
        for _idx, channel_name in channel_pairs:
            frames = sorted(
                f for f in not_acq[channel_name] if frame_start <= f <= frame_end
            )
            for frame_number in frames:
                path = _frame_output_path(
                    output_root,
                    base_filename,
                    pos_name,
                    group,
                    channel_name,
                    frame_number,
                )
                not_acquired_paths.add(path)
                # A TIFF already there (an export from before the check) holds a
                # copy of the previous frame, never an acquisition.
                if path.exists():
                    path.unlink(missing_ok=True)
                    result["files_removed"] += 1
            if frames:
                summary = _not_acquired_summary(
                    microscopy_path.name,
                    pos_name,
                    channel_name,
                    frames,
                    frame_start,
                    frame_end,
                )
                result.setdefault("not_acquired", []).append(summary)
                _emit(progress_callback, not_acquired_message(summary))
            log_resume_decision(
                f"bio2tiff {microscopy_path.name}:{pos_name}/{channel_name}",
                _channel_resume_decision(
                    frame_end - frame_start + 1 - len(frames),
                    n_missing_by_channel[channel_name]
                    - n_missing_not_acq[channel_name],
                    redo=force or channel_name in redo,
                ),
            )
        if not_acquired_paths:
            result["expected_outputs"] = [
                p for p in result["expected_outputs"] if p not in not_acquired_paths
            ]
            result["not_acquired_outputs"] = sorted(not_acquired_paths)

        pos_skipped = result["images_skipped"]
        if pos_skipped > 0:
            _emit(
                progress_callback,
                f"Resumed {microscopy_path.name}:{pos_name}: "
                f"skipped {pos_skipped} already-exported frame(s)",
            )
        result["positions_processed"] = 1
        _emit(progress_callback, f"Finished {microscopy_path.name}:{pos_name}")

    except Exception as exc:  # noqa: BLE001 - boundary
        result["failures"].append(f"{microscopy_path.name}:{pos_name}: {exc}")
        _emit(
            progress_callback,
            f"Error {microscopy_path.name}:{pos_name}: {exc}",
        )
    finally:
        if img is not None:
            _cleanup_image(img)

    return result


def _refused(message: str, details: Mapping[str, Any] | None = None) -> StageResult:
    """The export refused before it wrote, removed or moved anything.

    Its details say so (`REFUSED_BEFORE_WRITING`, and ``outputs_changed:
    False``), so the stage report keeps the time the TIFFs last changed and
    ``friendchip status`` does not call the stages that read them built on
    missing input. `stages.registry.run_stage` takes both keys out
    again when the report this refusal replaces is of a run that failed or never
    finished, whose half-written TIFFs it would hide.
    """
    from friendchip.stages.reports import REFUSED_BEFORE_WRITING

    return StageResult(
        "bio2tiff",
        1,
        message,
        {
            **(details or {}),
            "outputs_changed": False,
            REFUSED_BEFORE_WRITING: True,
        },
    )


def run_bio2tiff_export(
    config: Mapping[str, Any],
    *,
    test: bool = False,
    files: Iterable[Path] | None = None,
    image_factory: ImageFactory | None = None,
    write_image: ImageWriter | None = None,
    verify_outputs: bool = True,
    progress_callback: ProgressCallback | None = None,
    frame_timestamps: Callable[[Path], Mapping[str, Any]] | None = None,
) -> StageResult:
    """Run the native non-interactive microscopy container to TIFF export.

    ``frame_timestamps`` is the acquisition-time reader behind
    ``Tiff/_frame_times.json`` (default :func:`friendchip.inspect.read_frame_timestamps`);
    injectable so a test with a fake image factory need not fake a raw file.

    Args:
        config: The experiment config: directories, position groups, channels, export
            settings and `--force`. A channel the sheet newly names is selected through
            the config patch.
        test: Test mode (`--test`): the first raw file, its first position and one
            frame, under `<Tiff root>/Verifications/`. No config patch is proposed.
        files: The raw `.lif` / `.nd2` files to export; `None` lists the image
            directory.
        image_factory: Opens one raw file as an image object (default `bioio.BioImage`);
            injectable for tests.
        write_image: Writes one frame array to a path (default an atomic TIFF write);
            injectable for tests.
        verify_outputs: When true (the default), check every planned TIFF exists and is
            non-empty after the export; when false, report the expected count with none
            verified.
        progress_callback: Called with each progress message (one string) on the driver;
            `None` sends them to the log at INFO instead.
        frame_timestamps: Reads one raw file's per-frame acquisition times for
            `Tiff/_frame_times.json`; `None` uses
            `friendchip.inspect.read_frame_timestamps`.
    """

    source_dir_text = source_directory(config)
    if not source_dir_text:
        return _refused("Config is missing paths.source_directory.")

    source_dir = Path(source_dir_text).expanduser()
    # Input and output part company only under "Work locally" staging: the raw
    # acquisition stays at the origin (a 101 GiB .lif on the measured experiment,
    # streamed once at line rate) while every output goes to the local
    # `source_dir`. Without staging `image_dir == source_dir`, as before.
    image_dir = Path(image_source_directory(config)).expanduser()
    if not image_dir.exists():
        return _refused(f"Source directory does not exist: {image_dir}")
    # Refused before the first directory is made.
    try:
        digitizer_bits, apply_contrast = export_settings(config)
    except ValueError as exc:
        return _refused(str(exc))
    source_dir.mkdir(parents=True, exist_ok=True)

    if digitizer_bits not in {"8", "12", "16"}:
        return _refused("acquisition.digitizer_bits must be one of 8, 12, or 16.")
    # Read ONCE here and threaded down, rather than consulted at the per-frame
    # decision: that decision runs inside a worker thread per frame, and it must
    # ask the same question the run announced (see the log line below).
    force = force_recompute(config)

    # Scan `image_dir`, NOT `source_dir`: under staging the raw acquisition never
    # moves, so scanning the (empty, freshly created) working directory found
    # nothing and the stage failed with "No .lif or .nd2 files found" naming a
    # directory that was never meant to hold one.
    microscopy_files = (
        list(files) if files is not None else list(iter_microscopy_files(image_dir))
    )
    if test:
        microscopy_files = microscopy_files[:1]
    if not microscopy_files:
        return _refused(no_raw_files_message(image_dir))

    # Output names carry the source STEM only (the Tiff/ schema is immutable,
    # [INV-04]), so `sample.lif` and `sample.nd2` would write the same TIFFs and
    # the second source would be "resumed" from the first one's pixels.
    # Refuse before anything is written.
    by_stem: dict[str, list[str]] = {}
    for path in microscopy_files:
        by_stem.setdefault(Path(path).stem, []).append(Path(path).name)
    clashes = {stem: names for stem, names in by_stem.items() if len(names) > 1}
    if clashes:
        detail = "; ".join(
            f"{', '.join(names)} -> '{stem}'" for stem, names in sorted(clashes.items())
        )
        return _refused(
            "Two source files would export to the same TIFF names "
            f"({detail}). Rename or move one of them out of {image_dir}.",
            {"source_conflicts": clashes},
        )

    output_root = _output_root(config, source_dir)
    if test:
        output_root = output_root / VERIFICATIONS_DIR_NAME
    # How each raw channel is named, decided once for the run.
    naming = channel_naming_inputs(config, source_dir)
    image_factory = image_factory or _open_bioimage
    write_image = write_image or _write_tiff
    selected_channel_names = _selected_channels(config)
    # Raw channels this run selects because the sheet now names them (item 5),
    # and the config as it will read once the patch below is applied.
    promoted: list[str] = []
    carry_config: Mapping[str, Any] = config
    # The sample sheet gates the export: a channel it declares holds no strain at
    # a position is not written for that position (see _absent_channels_for).
    declared_by_position = _declared_channels_by_position(config)
    _emit(
        progress_callback,
        (
            f"Starting {'test ' if test else ''}Bio2TIFF export: "
            f"{len(microscopy_files)} source file(s) -> {output_root}"
        ),
    )
    if selected_channel_names:
        _emit(
            progress_callback,
            "Selected channels: " + ", ".join(selected_channel_names),
        )

    # Shared write pool (CPU convert+adjust+tifffile), sized by _n_workers and capped
    # at 8 to avoid thrashing networked storage; position concurrency (the RAM-bound
    # axis) is sized per file by _safe_pos_workers. It stays a raw pool (marked below):
    # a long-lived un-picklable executor passed INTO each position job.
    max_workers = _n_workers(8, cap=8)

    if force:
        # Say it, because a forced export costs the whole read again and the only
        # other evidence is the absence of a "resumed" note in the final message.
        logger.info(
            "bio2tiff: --force — re-exporting every frame, ignoring existing TIFFs"
        )
        _emit(progress_callback, "Force: re-exporting every frame")

    files_processed = 0
    positions_processed = 0
    images_written = 0
    images_skipped = 0
    files_removed = 0
    expected_outputs: list[Path] = []
    failures: list[str] = []
    files_seen: list[str] = []
    groups_seen: list[dict[str, Any]] = []
    export_params = _export_params(digitizer_bits, apply_contrast)
    running_records: dict[str, _RunningExportRecord] = {}
    sources: dict[str, dict[str, Any]] = {}
    refused_positions: list[dict[str, Any]] = []
    not_acquired_outputs: list[Path] = []
    not_acquired_planes: list[dict[str, Any]] = []

    # Paradigm consistency: bio2tiff sizes position concurrency to free RAM with
    # the pipeline's one read of the headroom fraction and the reserve
    # (`_ram_admission`: 0 is a real headroom, one worker; only None is unset).
    # The available figure is the ALLOCATION's ([INV-20]), not the physical
    # node's free RAM: `_host_available_bytes` folds in the SLURM/cgroup grant
    # and compute.max_ram_gb; None means nothing is knowable, and
    # _safe_pos_workers then keeps its own probe.
    _compute = _section(config, "compute")
    ram_fraction, ram_reserve_bytes = _ram_admission(config)
    allocation_available = _host_available_bytes(config)
    # bio2tiff's binding resource is source/sink I/O, not RAM: over a network
    # share, one reader per position thrashes the link, so RAM-sizing alone
    # over-subscribes it. 0 (or unset) → auto-detect the storage type per file
    # (_auto_pos_ceiling: network → few readers, local SSD → more); a positive
    # value is an explicit override ceiling (escape hatch for the rare case the
    # probe misclassifies, e.g. a fast NFS or a slow USB disk).
    _max_pos = _compute.get("bio2tiff_max_positions")
    configured_pos_ceiling = int(_max_pos) if _max_pos is not None else 0
    # Frames read per channel in one lazy block (amortises per-frame round-trips).
    _read_batch = _compute.get("bio2tiff_read_batch")
    read_batch = int(_read_batch) if _read_batch is not None else 8
    read_batch = read_batch if read_batch >= 1 else 1

    # raw-pool-exempt: long-lived write pool shared INTO every position job
    with ThreadPoolExecutor(max_workers=max_workers) as write_executor:
        for microscopy_path in microscopy_files:
            img = None
            frame_bytes = _FRAME_BYTES_FALLBACK  # overwritten below
            # What admission sizes for when nothing narrows it; overwritten below
            # with the file's own count.
            n_file_channels = 3
            try:
                _emit(progress_callback, f"Opening {microscopy_path.name}")
                # Metadata-only pass: open once to discover scene count, build
                # groups, and sample frame dimensions for RAM budgeting.
                img = image_factory(microscopy_path)
                files_seen.append(str(microscopy_path))
                total_scenes = _scene_count(img)
                try:
                    img.set_scene(0)
                    frame_bytes = _estimate_frame_bytes(img)
                    n_file_channels = max(1, len(_raw_channel_names(img)))
                except (AttributeError, RuntimeError, ValueError) as exc:
                    logger.warning(
                        "Could not estimate frame size for %s: %s",
                        microscopy_path.name,
                        exc,
                    )
                raw_names = _raw_channel_names(img)
                groups = build_processing_groups(
                    config,
                    scene_count=total_scenes,
                    test=test,
                )
                named = naming.name(raw_names)
                # A channel the scan could not name, nameable now that the sheet
                # names its fluorophore, is selected as a declaration would select
                # it; the config learns it from the patch.
                for raw, lab in newly_named_channels(carry_config, named):
                    selected_channel_names = (*selected_channel_names, lab)
                    promoted.append(raw)
                    carry_config = _with_promoted(carry_config, raw, lab)
                    why = (
                        "the sample sheet now names it; the scan could not, so it "
                        "was never offered"
                    )
                    # A test run saves no config, so it must not say
                    # it added the channel to the selection.
                    msg = (
                        f"{lab} ({raw}) is exported in this test run — {why}. "
                        "A test run saves no config; a full run adds it to "
                        "channels.selected"
                        if test
                        else f"channels.selected: added {lab} ({raw}) — {why}"
                    )
                    logger.warning(msg)
                    _emit(progress_callback, msg)
                # Before any position of this file is exported: the positions
                # it WILL export decide which channels must be named.
                refusal = _naming_refusal(
                    named,
                    selected_channel_names,
                    declared_by_position,
                    sorted({p for g in groups for p in g.positions}),
                    microscopy_path.name,
                    progress_callback,
                )
                if refusal:
                    failures.append(refusal)
                    _emit(progress_callback, refusal)
                    continue
                groups_seen.extend(
                    {
                        "file": str(microscopy_path),
                        "group": group.group_id,
                        "positions": list(group.positions),
                        "frame_range": [group.start_frame, group.end_frame],
                    }
                    for group in groups
                )
                base_filename = microscopy_path.stem
            except Exception as exc:  # noqa: BLE001 - besteffort
                failures.append(f"{microscopy_path.name}: {exc}")
                _emit(progress_callback, f"Error {microscopy_path.name}: {exc}")
                continue
            finally:
                if img is not None:
                    _cleanup_image(img)

            # Resolve the I/O position ceiling for this file. The metadata pass
            # above already opened the source, so an automounted share is now
            # mounted and its real fstype (cifs/nfs/…) is visible to the probe.
            if configured_pos_ceiling > 0:
                pos_ceiling, ceiling_reason = configured_pos_ceiling, "config override"
            else:
                pos_ceiling, ceiling_reason = _auto_pos_ceiling(
                    microscopy_path, output_root
                )

            for group in groups:
                _emit(
                    progress_callback,
                    (
                        f"{microscopy_path.name}: group {group.group_id}, "
                        f"{len(group.positions)} position(s), frames "
                        f"{group.start_frame}-{group.end_frame}"
                    ),
                )

            sources[base_filename] = _source_identity(microscopy_path)
            invalidated = frozenset(
                _invalidate_changed_entries(
                    output_root,
                    base_filename,
                    export_params,
                    sources[base_filename],
                    force=force,
                )
            )
            known_not_acquired = _known_not_acquired(
                read_export_record(output_root), base_filename, invalidated
            )

            # Build flat list of all position jobs across groups.
            pos_jobs = [
                (position_index, group)
                for group in groups
                for position_index in group.positions
            ]
            n_positions = len(pos_jobs)
            # An empty selection exports EVERY channel in the file, so admission
            # sizes for every one; it assumed 3, and bio2tiff has no per-worker
            # cap to catch an under-estimate.
            n_sel_channels = (
                min(len(selected_channel_names), n_file_channels)
                if selected_channel_names
                else n_file_channels
            )
            write_pool_bytes = max_workers * 2 * frame_bytes

            # The position loop goes through the one job loop, which
            # brings the dashboard, job-order results and failure accounting. Jobs
            # are the position labels, so the dashboard rows read as they always did.
            jobs_by_label = {f"Pos{p:02d}": (p, g) for p, g in pos_jobs}
            running_record = running_records[base_filename] = _RunningExportRecord(
                output_root,
                base_filename,
                params=export_params,
                source=sources[base_filename],
                invalidated=invalidated,
                wanted={
                    label: (
                        f"{g.start_frame}-{g.end_frame}",
                        set(selected_channel_names)
                        - _absent_channels_for(
                            declared_by_position, p, selected_channel_names
                        ),
                    )
                    for label, (p, g) in jobs_by_label.items()
                },
            )

            def _dispatch(
                label: str,
                jobs_by_label: Any = jobs_by_label,
                microscopy_path: Any = microscopy_path,
                base_filename: Any = base_filename,
                invalidated: Any = invalidated,
                selected_channel_names: Any = selected_channel_names,
                known_not_acquired: Any = known_not_acquired,
                running_record: Any = running_record,
            ) -> dict[str, Any]:
                # Idempotent (WorkerTasksAreIdempotentTests): every frame is written
                # atomically to its own path and skipped when present; under --force
                # a re-run rewrites the same frames. The thread backend records a
                # raising job as failed and does not retry it.
                pos_idx, grp = jobs_by_label[label]
                return _process_position_for_export(
                    naming=naming,
                    absent_channels=_absent_channels_for(
                        declared_by_position, pos_idx, selected_channel_names
                    ),
                    microscopy_path=microscopy_path,
                    position_index=pos_idx,
                    group=grp,
                    base_filename=base_filename,
                    output_root=output_root,
                    image_factory=image_factory,
                    write_image=write_image,
                    write_executor=write_executor,
                    selected_channel_names=selected_channel_names,
                    digitizer_bits=digitizer_bits,
                    apply_contrast=apply_contrast,
                    read_batch=read_batch,
                    progress_callback=progress_callback,
                    force=force,
                    invalidated=invalidated,
                    known_not_acquired=known_not_acquired,
                    running_record=running_record,
                )

            # Size → cap. With batched lazy reads a position's footprint is bounded by
            # read block + write pipeline + reader overhead (not scene length), so a static
            # estimate is accurate. Clamp to free RAM (_safe_pos_workers), then to the
            # I/O ceiling (pos_ceiling): over a share the binding resource is I/O, not RAM.
            per_pos_bytes = _per_position_bytes(frame_bytes, n_sel_channels, read_batch)
            ram_workers = _safe_pos_workers(
                n_positions,
                per_pos_bytes,
                write_pool_bytes,
                ram_fraction=ram_fraction,
                reserve_bytes=ram_reserve_bytes,
                available_bytes=allocation_available,
            )
            # The allocation's core ceiling too ([INV-20]): run_jobs_parallel clamps
            # every cap to it, so the line below states the concurrency that runs.
            pos_workers = max(
                1,
                min(
                    ram_workers, pos_ceiling, n_positions, _effective_cpu_count(config)
                ),
            )
            _emit(
                progress_callback,
                (
                    f"{microscopy_path.name}: {pos_workers} concurrent position(s) "
                    f"(I/O cap {pos_ceiling} [{ceiling_reason}], "
                    f"RAM admits {ram_workers}; "
                    f"~{per_pos_bytes >> 20} MiB/position, "
                    # The number the admission actually used, not a second probe:
                    # printing the node's free RAM beside an allocation-derived
                    # count is how a reader concludes the sizing is broken.
                    f"{(allocation_available or 0) >> 20} MiB available, "
                    f"reserve {ram_reserve_bytes >> 20} MiB, "
                    f"headroom {ram_fraction:.0%}; read batch {read_batch})"
                ),
            )
            # A bare cap, on purpose: admission is `_safe_pos_workers` above, which
            # charges the shared write pool's bytes and honours a 0.0 headroom as
            # one worker; run_jobs_parallel's RAM estimate has neither term, and
            # the I/O ceiling is not a RAM bound at all. backend="thread": the
            # write pool and the readers' state cannot cross a process.
            pos_results, pos_raised = run_jobs_parallel(
                list(jobs_by_label),
                _dispatch,
                config=config,
                backend="thread",
                cap=pos_workers,
                on_result=running_record.finish,
                progress_callback=progress_callback,
                dashboard_title=f"bio2tiff {microscopy_path.name}",
                # A position reports its errors in result["failures"] rather than
                # raising, so a failed position must not render as done.
                result_failure=lambda res: "; ".join(res["failures"]) or None,
            )
            # A position that RAISED used to abort the whole run; it is now that
            # position's failure, counted like any other.
            for label, exc in pos_raised:
                failures.append(f"{microscopy_path.name}:{label}: {exc}")

            for pos_result in pos_results:
                images_written += pos_result["images_written"]
                images_skipped += pos_result["images_skipped"]
                files_removed += pos_result.get("files_removed", 0)
                positions_processed += pos_result["positions_processed"]
                failures.extend(pos_result["failures"])
                expected_outputs.extend(pos_result["expected_outputs"])
                not_acquired_outputs.extend(pos_result.get("not_acquired_outputs", ()))
                not_acquired_planes.extend(pos_result.get("not_acquired", ()))
                if pos_result.get("refused"):
                    refused_positions.append(pos_result["refused"])

            files_processed += 1
            _emit(progress_callback, f"Finished {microscopy_path.name}")

    # The record goes down BEFORE verification, and whatever the outcome: it says
    # what this export was FOR, and a partial export is exactly the case standalone
    # verification has to be able to see.
    write_export_record(
        output_root,
        expected_outputs,
        params=export_params,
        sources=sources,
        refused=refused_positions,
        not_acquired=not_acquired_outputs,
        # What is left is what failed: said until an export finishes it.
        unfinished={stem: r.unfinished for stem, r in running_records.items()},
    )
    # When each frame was acquired, beside the export record and on
    # every run — a fully resumed export too — so growth fits can use the real
    # interval. Best-effort: an untimed source never fails the export.
    clock_changed = False
    if files_seen:
        from friendchip.io.frame_times import FRAME_TIMES_NAME, write_frame_times

        # The clock seven later stages read: a first record, or a re-timed one, on
        # a fully resumed export still changes their input.
        clock = output_root / FRAME_TIMES_NAME

        def _clock_bytes() -> bytes | None:
            # An unreadable record reads as absent (the write is best-effort too).
            try:
                return clock.read_bytes()
            except OSError:
                return None

        clock_before = _clock_bytes()
        write_frame_times(
            output_root, [Path(f) for f in files_seen], timestamps=frame_timestamps
        )
        clock_changed = _clock_bytes() != clock_before

    _emit(
        progress_callback, f"Verifying {len(expected_outputs)} expected TIFF image(s)"
    )
    verification: dict[str, Any] = (
        verify_expected_outputs(expected_outputs)
        if verify_outputs
        else {
            "expected_images": len(expected_outputs),
            "verified_images": 0,
            "missing_outputs": [],
            "empty_outputs": [],
        }
    )
    for missing in verification["missing_outputs"]:
        failures.append(f"missing expected output: {missing}")
    for empty in verification["empty_outputs"]:
        failures.append(f"empty expected output: {empty}")

    # Derive positions.selected from all planned groups so downstream stages
    # (denoising, segmentation, tracking) know which positions were exported.
    # Sort numerically before formatting so Pos100 follows Pos99 (not Pos10) —
    # consistent with bio2tiff_config_patch_from_inspection. Sorting the
    # formatted strings would order them lexically and scramble >99 positions.
    all_pos_names = [
        f"Pos{pos:02d}"
        for pos in sorted(
            {
                pos
                for g in groups_seen
                for pos in g.get("positions", [])
                if isinstance(pos, int)
            }
        )
    ]

    frames_changed = bool(images_written or files_removed or failures)
    details = {
        "files_processed": files_processed,
        "files_seen": files_seen,
        "groups": groups_seen,
        "positions_processed": positions_processed,
        "images_written": images_written,
        "images_skipped": images_skipped,
        # Whether this run changed what the later stages read: a TIFF
        # written or removed, a failure (a refused position's TIFFs go), or a
        # `_frame_times.json` whose bytes differ from the one before. A
        # fully resumed export that rewrites the same record says False, so
        # `friendchip status` does not call its readers stale. The two parts are
        # said apart too, because most readers read only one.
        "outputs_changed": frames_changed or clock_changed,
        "frames_changed": frames_changed,
        "clock_changed": clock_changed,
        "output_directory": str(output_root),
        **verification,
    }
    # A test export covers one position of one group, so a patch from it would
    # narrow the real `positions.selected` to that position: a test proposes
    # none, and the callers' door saves none under test either.
    config_patch: dict[str, Any] = (
        {} if test else {"positions": {"selected": all_pos_names}}
    )
    if refused_positions:
        # Also in the export record; here so the stage report says it.
        details[REFUSED_POSITIONS_KEY] = refused_positions
    if not_acquired_planes:
        # Each channel's cadence, so the stage report says the export has fewer
        # fluorescence frames than Phase frames.
        details[NOT_ACQUIRED_PLANES_KEY] = sorted(
            not_acquired_planes,
            key=lambda d: (d["file"], d["position"], d["channel"]),
        )
    if promoted:
        if not test:
            config_patch["channels"] = {"selected": list(selected_channel_names)}
            config_patch["bio2tiff"] = {
                "unnamed_raw_channels": list(
                    carry_config.get("bio2tiff", {}).get("unnamed_raw_channels", [])
                )
            }
        details["channels_selected_from_sheet"] = promoted
    if config_patch:
        details["config_patch"] = config_patch

    if failures:
        message = "bio2tiff completed with errors:\n" + "\n".join(
            f"- {failure}" for failure in failures
        )
        details["failures"] = failures
        _emit(progress_callback, "Bio2TIFF completed with errors.")
        return StageResult(
            "bio2tiff",
            1,
            message,
            details,
        )

    resume_note = (
        f", {images_skipped} resumed from previous run" if images_skipped else ""
    )
    _emit(
        progress_callback,
        f"Bio2TIFF complete: verified {verification['verified_images']} image(s){resume_note}.",
    )
    return StageResult(
        "bio2tiff",
        0,
        (
            f"bio2tiff wrote {images_written} and verified {verification['verified_images']} "
            f"image(s) from {files_processed} file(s) to {output_root}{resume_note}"
        ),
        details,
    )


def preview_resume(
    config: Mapping[str, Any],
    *,
    test: bool = False,
    files: Iterable[Path] | None = None,
    image_factory: ImageFactory | None = None,
) -> ResumePreview:
    """What a re-run would reuse, per position × channel.

    Asks the run's own questions: the same files, groups, channel selection and
    output names, each record entry judged by `_changed_entries` (on a copy, so
    nothing is written) and each frame by `_frame_is_reusable`. A pair is
    *skip* when every frame would be reused, *redo* when any would be exported.
    A file or position it cannot read (or whose channels the run would refuse)
    is *unknown*, with the reason. Opening each raw header is why this preview
    is gated behind ``--count-all`` (`PREVIEW_IS_EXPENSIVE`).

    Args:
        config: The experiment config, read as `run_bio2tiff_export` reads it, except
            that a channel the sheet newly names is not selected.
        test: Preview the test-mode run (the first raw file, its first group's first
            position and first frame, under `<Tiff root>/Verifications/`) instead of the
            full one.
        files: The raw files to preview; `None` lists the image directory, as the run
            does.
        image_factory: Opens one raw file as an image object (default `bioio.BioImage`);
            injectable for tests.
    """
    import copy

    source_dir_text = source_directory(config)
    if not source_dir_text:
        return ResumePreview("bio2tiff", note="source_directory not set in config")
    source_dir = Path(source_dir_text).expanduser()
    image_dir = Path(image_source_directory(config)).expanduser()
    if not image_dir.exists():
        return ResumePreview(
            "bio2tiff", note=f"source directory does not exist: {image_dir}"
        )
    try:
        digitizer_bits, apply_contrast = export_settings(config)
    except ValueError as exc:
        return ResumePreview("bio2tiff", note=f"bio2tiff would refuse to run: {exc}")
    params = _export_params(digitizer_bits, apply_contrast)
    force = force_recompute(config)
    microscopy_files = (
        list(files) if files is not None else list(iter_microscopy_files(image_dir))
    )
    if test:
        microscopy_files = microscopy_files[:1]
    if not microscopy_files:
        return ResumePreview("bio2tiff", note=f"no .lif or .nd2 files in {image_dir}")
    output_root = _output_root(config, source_dir)
    if test:
        output_root = output_root / VERIFICATIONS_DIR_NAME
    naming = channel_naming_inputs(config, source_dir)
    factory = image_factory or _open_bioimage
    # The config's selection as written: a channel the run would select because
    # the sheet now names it (`newly_named_channels`) is not previewed here.
    selected = _selected_channels(config)
    declared_by_position = _declared_channels_by_position(config)
    record = read_export_record(output_root)
    recorded = _recorded_keys(record)

    skip = redo = unknown = 0
    reasons: list[str] = []
    for microscopy_path in microscopy_files:
        img = None
        try:
            img = factory(microscopy_path)
            groups = build_processing_groups(
                config, scene_count=_scene_count(img), test=test
            )
            positions = sorted({p for g in groups for p in g.positions})
            refusal = _naming_refusal(
                naming.name(_raw_channel_names(img)),
                selected,
                declared_by_position,
                positions,
                microscopy_path.name,
                None,
            )
            if refusal:
                unknown += len(positions)
                reasons.append(refusal)
                continue
            base_filename = microscopy_path.stem
            invalidated = (
                _changed_entries(
                    copy.deepcopy(record),
                    base_filename,
                    params,
                    _source_identity(microscopy_path),
                    force=force,
                )[0]
                if record is not None
                else set()
            )
            known = _known_not_acquired(record, base_filename, invalidated)
            for group in groups:
                for position_index in group.positions:
                    pos_name = f"Pos{position_index:02d}"
                    img.set_scene(position_index - 1)
                    all_labels = _channel_labels(img, naming)
                    channel_pairs, missing, _dropped = _export_channels(
                        all_labels,
                        selected,
                        _absent_channels_for(
                            declared_by_position, position_index, selected
                        ),
                    )
                    frame_start = group.start_frame
                    frame_end = min(group.end_frame, _frame_count(img))
                    # The run's three per-position failures; a position whose
                    # channels are all declared absent exports nothing and is
                    # neither skip nor redo.
                    if not all_labels or missing or frame_start > frame_end:
                        unknown += 1
                        reasons.append(
                            f"{microscopy_path.name}:{pos_name}: the run would "
                            "refuse this position"
                        )
                        continue
                    for _idx, channel_name in channel_pairs:
                        prefix = (
                            f"{base_filename}_{pos_name}_"
                            f"{group.start_frame}-{group.end_frame}_{channel_name}_"
                        )
                        key = (f"{pos_name}/{channel_name}", prefix)
                        is_redo = key in invalidated or _presence_reuse_refused(
                            output_root, key, recorded, params
                        )
                        # The run's seed: recorded not-acquired slots are neither
                        # expected nor missing.
                        gone = _unacquired_in_source(img, _idx) | (
                            frozenset()
                            if force or is_redo
                            else known.get(key, frozenset())
                        )
                        frames = [
                            f
                            for f in range(frame_start, frame_end + 1)
                            if f not in gone
                        ]
                        n_missing = sum(
                            not _frame_is_reusable(
                                _frame_output_path(
                                    output_root,
                                    base_filename,
                                    pos_name,
                                    group,
                                    channel_name,
                                    frame_number,
                                ),
                                force=force,
                                redo=is_redo,
                            )
                            for frame_number in frames
                        )
                        decision = _channel_resume_decision(
                            len(frames),
                            n_missing,
                            redo=force or is_redo,
                        )
                        if decision.complete:
                            skip += 1
                        else:
                            redo += 1
                            reasons.append(
                                f"{microscopy_path.name}:{pos_name}/{channel_name}: "
                                f"{decision.reason}"
                            )
        except Exception as exc:  # noqa: BLE001 - probe: a count never fails plan
            unknown += 1
            reasons.append(f"{microscopy_path.name}: could not be read: {exc}")
        finally:
            if img is not None:
                _cleanup_image(img)
    return ResumePreview(
        "bio2tiff", skip=skip, redo=redo, unknown=unknown, reasons=tuple(reasons[:5])
    )


def run(
    config: Mapping[str, Any],
    *,
    test: bool = False,
    progress_callback: ProgressCallback | None = None,
) -> StageResult:
    """Export the raw `.lif` / `.nd2` timelapses to `Tiff/PosNN/<Channel>/` ([INV-04]).

    Args:
        config: The experiment config: the source directory, raw-file location, position
            and channel selections, frame ranges, channel names and export settings.
        test: Test mode (`--test`): the first raw file, its first position and one
            frame, under `Tiff/Verifications/`. No config patch is proposed.
        progress_callback: Called with each progress message (one string) on the driver;
            `None` sends them to the log at INFO instead.
    """
    return run_bio2tiff_export(
        config,
        test=test,
        progress_callback=progress_callback,
    )
