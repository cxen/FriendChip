"""Build the cell lineages from the tracking tables.

Each track keeps one id, with its mother and daughters. The growth stages read the
result. Per position, channel and split, it writes to
``Tracking/PosNN/<Channel>/[<split>/]lineage/``:

* ``track_output_strack.csv``: one row per cell and frame, with the lineage ids and the
  cell properties (area, bounding box, centroid, intensity, axis lengths, perimeter,
  solidity);
* ``tracking_strack.h5``: the normalised images and the mask stack relabelled to track
  ids ("images", "labels");
* ``segmentations_strack.h5``: the original mask stack ("segmentations").

Cell properties are measured with cuCIM on the GPU, or scikit-image on the CPU.
Perimeter and solidity come from the host on either route (`perimeter_and_solidity`).

Builds on ideas of the Image Analysis Applet (A. Vaidyanathan), written for FriendChip
from a behaviour specification; see THIRD_PARTY_NOTICES, which also has the MIT notice
of MIDAP, whose output format this stage writes.
"""

from __future__ import annotations

import contextlib
import gc
import importlib
import io
import json
import logging
import re
import shutil
import warnings
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from typing import Any, TypeVar

import numpy as np

from friendchip.config.adapters import source_directory
from friendchip.image.channels import (
    NONFLUOR_CHANNEL,
    derivation_channels,
    image_folder,
    position_pair,
)
from friendchip.io.discovery import is_real_data_file
from friendchip.io.splits import (
    LAYOUT_KEY,
    LINEAGE_MANIFEST_NAME,
    RESERVED_SPLIT_DIR_NAMES,
    SPAN_KEY,
    STALE_ROOT_FOLDER_LABEL,
    TRACKING_MANIFEST_NAME,
    VERIFICATIONS_DIR_NAME,
    WHOLE_MOVIE_LAYOUT,
    TrackedLayout,
    split_folders_spelt_without_sign,
    tracked_layout,
    tracked_span,
    tracking_channel_names,
    tracking_split_dir_name,
    undeclared_split_folder,
    warn_split_folder_without_sign,
)
from friendchip.runners._helpers import (
    FILE_POSITIONS_KEY,
    LINEAGE_BUDGET,
    LINEAGE_DIR_NAME,
    PACK_STEP_LINEAGE_COLUMNS,
    PACK_STEP_TABLE_COLUMNS,
    RAW_LINEAGE_CSV_NAME,  # lineage-door-exempt: the name of the table it writes
    REPORTER_BACKGROUNDS,
    SEGMENTATION_DIR_NAME,
    TRACKING_DIR_NAME,
    TRACKING_OUTPUT_DIR,
    GpuExecutionPlan,
    ProgressCallback,
    _apply_shift_and_crop,
    _apply_worker_caps,
    _crop_roi_from_config,
    _emit,
    _first_listed_frame,
    _frame_number_from_name,
    _list_tiff_files,
    _load_stab_shifts,
    _n_workers,
    _plan_gpu_execution,
    _position_frame_shape,
    _resolve_channels,
    _resolve_frame_range_for_position,
    _resolve_pixel_size_um,
    _resolve_positions,
    _resolve_split_ranges,
    _rotation_from_config,
    _rotation_record,
    _section,
    _shift_for_frame,
    _stab_rect_from_config,
    _test_reduce_positions,
    _tiff_root,
    config_switch,
    crop_mask_shape_refusal,
    crop_stab_geometry_refusal,
    force_recompute,
    gpu_fft_module,
    job_is_complete,
    job_manifest_path,
    lineage_files,
    log_resume_decision,
    manifest_contradicts_disk,
    not_acquired_frames,
    perimeter_and_solidity,
    raw_tiffs_refusal,
    report_job_progress,
    reporter_background_column,
    reporter_channels,
    reporter_columns,
    reporter_export_refusal,
    resolve_channel_scope,
    rotate_frame,
    run_jobs_parallel,
    save_csv_atomic,
    save_h5_atomic,
    save_json_atomic,
    save_text_atomic,
    sheet_channel_declaration,
    source_position,
    without_position_prefix,
    write_job_manifest,
)
from friendchip.stages.base import ResumePreview, StageResult

logger = logging.getLogger("friendchip.lineage")

TRACKING_TABLE_RE = re.compile(r"tracking_table_time(\d+)\.csv$")
# TRACKING_MANIFEST_NAME: written by the tracking stage beside each split's
# tracking_output/ dir. Its ``files_processed`` is the authoritative
# split→mask-frames mapping (segmentation masks are NOT split-partitioned; see
# _collect_seg_masks).

# Exactly what _process_lineage_task writes. `lineage/` is shared — growth_analysis
# adds track_output_strack_updated.csv + its jump-gate sidecar here — so the resume
# manifest has to name this stage's own outputs rather than list the directory.
_LINEAGE_OUTPUT_NAMES = frozenset(
    {
        "tracking_strack.h5",  # lineage-door-exempt: what this stage writes
        "segmentations_strack.h5",  # lineage-door-exempt: what this stage writes
        RAW_LINEAGE_CSV_NAME,  # lineage-door-exempt: what this stage writes
        LINEAGE_MANIFEST_NAME,
    }
)

_LINEAGE_DEFAULTS: dict[str, object] = {
    "skip_cell_props": False,
}

# ---------------------------------------------------------------------------
# Lazy GPU state (cuCIM / CuPy)
# ---------------------------------------------------------------------------

_cp: Any | None = None
_rp_table_gpu: Any | None = None
_gpu_attempted = False


#: Does a re-run of this stage SKIP work that is already complete? Read by
#: ``friendchip plan``; declared, not inferred by symbol grep. Kept honest
#: by a rule in the maintainers' test suite.
RESUMES_WORK = True

#: How many redo reasons ``preview_resume`` returns — a summary line, not a log.
_PREVIEW_REASON_SAMPLE = 3


def _ensure_gpu_cell_props() -> bool:
    global _cp, _rp_table_gpu, _gpu_attempted
    if _gpu_attempted:
        return _cp is not None
    _gpu_attempted = True
    try:
        import cupy as cp_mod  # type: ignore[import-untyped]  # ty: ignore[import-not-found]

        # cuCIM prints a one-shot stdout probe line (cuVS/pylibraft distance check,
        # intentionally absent from this env; only feret_diameter_max needs it) on
        # the regionprops_table ATTRIBUTE access (lazy submodule import), so both
        # must sit inside the redirect. A real ImportError still raises.
        with (
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            cucim_measure = importlib.import_module("cucim.skimage.measure")
            rp_table_gpu = cucim_measure.regionprops_table
        _cp = cp_mod
        _rp_table_gpu = rp_table_gpu
        logger.info("cuCIM / CuPy detected — GPU cell properties enabled")
        return True
    except Exception as exc:  # noqa: BLE001 - besteffort
        logger.info(
            "GPU cell props unavailable (%s) — using scikit-image CPU path", exc
        )
        return False


# ---------------------------------------------------------------------------
# Tracking table discovery
# ---------------------------------------------------------------------------


def _discover_tracking_dirs(channel_output: Path) -> list[tuple[Path, str | None]]:
    """Return (tracking_output_dir, split_name | None) pairs under channel_output."""
    results: list[tuple[Path, str | None]] = []
    root_output = channel_output / TRACKING_OUTPUT_DIR
    if root_output.is_dir():
        results.append((root_output, None))
    if not channel_output.is_dir():
        return results
    # Every name a split may not have (`RESERVED_SPLIT_DIR_NAMES`), the set the
    # config check refuses, so the two cannot drift. It holds `Verifications`,
    # where a --test run's lineage output goes (see `_resolve_lineage_jobs`): the
    # loop only accepts a child that CONTAINS a `tracking_output/`, and that one
    # holds a `lineage/`, but naming it means a leftover test tree can never be
    # promoted to a split by a later change to what lives under it.
    skip = RESERVED_SPLIT_DIR_NAMES
    for child in sorted(channel_output.iterdir()):
        if not child.is_dir() or child.name in skip:
            continue
        split_output = child / TRACKING_OUTPUT_DIR
        if split_output.is_dir():
            results.append((split_output, child.name))
    return results


def _parse_table_frame(path: Path) -> int | None:
    m = TRACKING_TABLE_RE.search(path.name)
    return int(m.group(1)) if m else None


def _load_successor_map(table_path: Path) -> dict[int, list[int]]:
    """One tracking table as ``{predecessor label: [successor labels]}``.

    ``table_path`` is ``tracking_table_time{t}.csv`` for some ``t >= 1``: each row
    is a cell of mask frame ``t`` (``Mask_nb``) and the frame ``t - 1`` label it
    continues (``Mother_mask``, ``0`` for none). Each successor list is the
    ``Mask_nb`` subsequence, in the table's row order, of the rows naming that
    predecessor; a predecessor's rows are not contiguous on disk, and the order is
    never sorted because the track walk reads the first entry as daughter 1.
    Keys follow first appearance. Keys and items are Python ``int``.

    All or nothing: an absent file is ``{}`` silently; one that exists but cannot
    be read or converted (a missing column, a NaN) is ``{}`` with one warning.
    Runs inside the read-ahead pool, so it touches no shared state.
    """
    if not table_path.is_file():
        return {}
    import pandas as pd

    try:
        table = pd.read_csv(table_path, usecols=["Mother_mask", "Mask_nb"])
        predecessors = table["Mother_mask"].astype("int64").to_numpy()
        successors = table["Mask_nb"].astype("int64").to_numpy()
        uniq, first_row, group_of_row, group_size = np.unique(
            predecessors, return_index=True, return_inverse=True, return_counts=True
        )
        # A stable sort by group keeps every group's rows in table order.
        grouped = np.split(
            successors[np.argsort(group_of_row, kind="stable")],
            np.cumsum(group_size)[:-1],
        )
        return {
            int(uniq[g]): grouped[g].tolist()
            for g in np.argsort(first_row, kind="stable").tolist()
        }
    except Exception as exc:  # noqa: BLE001 - besteffort
        logger.warning("Could not read tracking table %s: %s", table_path, exc)
        return {}


def _read_lineage_dicts_from_tables(
    tracking_dir: Path,
    *,
    max_frames: int | None = None,
) -> tuple[list[dict[int, list[int]]], int]:
    """Read a ``tracking_output/`` directory into per-frame successor maps.

    Returns ``(successor_maps, n_frames)``. Element ``f`` maps a label in mask
    stack frame ``f`` to the labels in stack frame ``f + 1`` that continue it,
    read from ``tracking_table_time{f + 1}.csv`` by ``_load_successor_map`` (see
    there for the order contract with ``_assign_tracks_dfs``). Table 0 has no
    predecessor frame, so it is counted but never read.

    ``n_frames`` is one more than the largest table index found (names ending in
    ``tracking_table_time<n>.csv``), after ``max_frames`` keeps only the lowest
    that many indices; the list has ``n_frames - 1`` elements, ``{}`` where the
    canonical table is missing or unreadable. Nothing found (or no directory):
    ``([], 0)``. The tables are loaded through ``_read_images_ordered`` because
    on the share each small file is a latency-bound round trip.

    The successor-map layout is MIDAP's lineage dictionary (MIT; see
    THIRD_PARTY_NOTICES).
    """
    if not tracking_dir.is_dir():
        return [], 0
    found: list[tuple[int, Path]] = []
    for entry in tracking_dir.iterdir():
        index = _parse_table_frame(entry)
        if index is not None:
            found.append((index, entry))
    found.sort(key=lambda pair: pair[0])
    if max_frames is not None:
        found = found[:max_frames]
    if not found:
        return [], 0
    n_frames = found[-1][0] + 1
    canonical = [
        tracking_dir / f"tracking_table_time{t}.csv" for t in range(1, n_frames)
    ]
    loaded = _read_images_ordered(canonical, _load_successor_map)
    return [link if link is not None else {} for link in loaded], n_frames


# ---------------------------------------------------------------------------
# Lineage builder (depth-first traversal)
# ---------------------------------------------------------------------------

#: Column order of the lineage table (MIDAP's format; public, do not rename).
LINEAGE_TABLE_COLUMNS = (
    "frame",
    "labelID",
    "trackID",
    "lineageID",
    "trackID_d1",
    "trackID_d2",
    "split",
    "trackID_mother",
    "first_frame",
    "last_frame",
)


def _assign_tracks_dfs(
    lineage_dicts: list[dict[int, list[int]]],
    seg_stack: np.ndarray,
    n_frames: int,
) -> Any:
    """Build the lineage table from per-frame successor links and the mask stack.

    ``lineage_dicts[f]`` maps a label in stack frame ``f`` to the ordered list of its
    successors in ``f + 1``. ``seg_stack`` is only read. Every label no link has reached
    starts a tree, by frame and then by label.

    Each tree is walked depth-first, pre-order. One successor continues the track. Two
    are a division: daughter 1 is the first listed, both ids are allocated at once, and
    the second daughter's subtree is written first. Any other number ends the track. A
    merge goes to the path that reaches it first.

    This order fixes the row order and the track ids, and files are compared byte for
    byte. The walk is iterative because of the recursion limit.

    Returns ``LINEAGE_TABLE_COLUMNS`` with a 1-based ``RangeIndex`` (``globalID``).
    ``frame`` is the stack index. Daughter and mother ids are float64, NaN for none.
    """
    import pandas as pd

    n_stack = int(seg_stack.shape[0])
    n_links = len(lineage_dicts)
    next_id = 1
    written: set[tuple[int, int]] = set()
    # One list per column and plain tuples on the stack: a dict per row and an
    # object per pending cell were most of this walk's time.
    frames: list[int] = []
    labels: list[int] = []
    tracks: list[int] = []
    trees: list[int] = []
    splits: list[int] = []
    mothers: list[float] = []
    division_ids: dict[int, tuple[int, int]] = {}
    nan = float("nan")
    no_successors: list[int] = []  # never written to

    for root_frame in range(min(n_frames, n_stack)):
        present = np.unique(seg_stack[root_frame])
        for root_label in present[present > 0].tolist():
            root_label = int(root_label)
            if (root_frame, root_label) in written:
                continue
            tree_id = next_id
            next_id += 1
            # (frame, label, track, mother track or None)
            work: list[tuple[int, int, int, int | None]] = [
                (root_frame, root_label, tree_id, None)
            ]
            while work:
                frame_ix, label, track, parent_track = work.pop()
                key = (frame_ix, label)
                if key in written:
                    continue
                written.add(key)
                successors = no_successors
                if frame_ix < n_links:
                    successors = lineage_dicts[frame_ix].get(label, no_successors)
                n_successors = len(successors)
                frames.append(frame_ix)
                labels.append(label)
                tracks.append(track)
                trees.append(tree_id)
                splits.append(1 if n_successors == 2 else 0)
                mothers.append(nan if parent_track is None else float(parent_track))
                next_frame = frame_ix + 1
                if next_frame >= n_frames:
                    continue
                if n_successors == 1:
                    work.append((next_frame, int(successors[0]), track, parent_track))
                elif n_successors == 2:
                    first_id = next_id
                    second_id = next_id + 1
                    next_id += 2
                    division_ids[track] = (first_id, second_id)
                    # LIFO: the second-listed successor is pushed last, so its
                    # subtree is walked first.
                    work.append((next_frame, int(successors[0]), first_id, track))
                    work.append((next_frame, int(successors[1]), second_id, track))

    if not frames:
        empty = pd.DataFrame(columns=list(LINEAGE_TABLE_COLUMNS))
        empty.index = pd.RangeIndex(1, 1)
        return empty
    table = pd.DataFrame(
        {
            "frame": frames,
            "labelID": labels,
            "trackID": tracks,
            "lineageID": trees,
            "split": splits,
            "trackID_mother": mothers,
        }
    )

    for column in ("frame", "labelID", "trackID", "lineageID", "split"):
        table[column] = table[column].astype("int64")
    table["trackID_mother"] = table["trackID_mother"].astype("float64")
    track_col = table["trackID"]
    table["trackID_d1"] = track_col.map(
        {t: float(ids[0]) for t, ids in division_ids.items()}
    ).astype("float64")
    table["trackID_d2"] = track_col.map(
        {t: float(ids[1]) for t, ids in division_ids.items()}
    ).astype("float64")
    frames_by_track = table.groupby("trackID", sort=False)["frame"]
    table["first_frame"] = frames_by_track.transform("min").astype("int64")
    table["last_frame"] = frames_by_track.transform("max").astype("int64")
    table = table.loc[:, list(LINEAGE_TABLE_COLUMNS)]
    table.index = pd.RangeIndex(1, len(table) + 1)
    return table


# ---------------------------------------------------------------------------
# Relabel the mask stack from segmentation label to track id
# ---------------------------------------------------------------------------


#: `_relabel_stack_by_track` builds a per-frame lookup table only while the largest
#: label is at most this many times the frame's pixel count (plus a uint16's range);
#: above it the table would cost more than the search it replaces.
_RELABEL_TABLE_MAX_FACTOR = 4


def _relabel_stack_by_track(label_stack: np.ndarray, track_df: Any) -> np.ndarray:
    """Return a copy of ``label_stack`` with each cell's label replaced by its track.

    ``track_df`` needs ``frame``, ``labelID`` and ``trackID``. ``frame`` is the
    **positional** stack index (0-based), never the absolute frame number:
    this runs before the lineage CSV's frames are rewritten. In stack slot
    ``f`` a pixel whose value matches a row's ``labelID`` at ``frame == f``
    takes that row's ``trackID``; every other pixel (background, or a label
    with no row) keeps its value. Rows outside ``[0, n_slots)`` are ignored.

    The input is not modified, and the result keeps its shape and dtype. A
    ``trackID`` that the dtype cannot hold raises instead of wrapping.
    """
    relabelled = label_stack.copy()
    if len(track_df) == 0:
        return relabelled

    n_slots = label_stack.shape[0]
    row_frames = track_df["frame"].to_numpy().astype(np.int64)
    row_labels = track_df["labelID"].to_numpy().astype(np.int64)
    row_tracks = track_df["trackID"].to_numpy().astype(np.int64)

    in_range = (row_frames >= 0) & (row_frames < n_slots)
    row_frames = row_frames[in_range]
    row_labels = row_labels[in_range]
    row_tracks = row_tracks[in_range]
    if row_tracks.size == 0:
        return relabelled

    if np.issubdtype(relabelled.dtype, np.integer):
        limits = np.iinfo(relabelled.dtype)
        if row_tracks.min() < limits.min or row_tracks.max() > limits.max:
            raise OverflowError(
                f"trackID range [{row_tracks.min()}, {row_tracks.max()}] does not "
                f"fit the mask dtype {relabelled.dtype}"
            )

    # Sort by (frame, label); a stable sort keeps table order among equal keys,
    # and searching with side="right" then picks the last such row.
    by_frame_label = np.lexsort((row_labels, row_frames))
    row_frames = row_frames[by_frame_label]
    row_labels = row_labels[by_frame_label]
    row_tracks = row_tracks[by_frame_label].astype(relabelled.dtype)

    slot_ids, slot_starts = np.unique(row_frames, return_index=True)
    slot_stops = np.append(slot_starts[1:], row_frames.size)
    by_table = np.issubdtype(label_stack.dtype, np.integer)
    for slot, start, stop in zip(
        slot_ids.tolist(), slot_starts.tolist(), slot_stops.tolist(), strict=True
    ):
        keys = row_labels[start:stop]
        targets = row_tracks[start:stop]
        plane = label_stack[slot]
        if plane.size == 0:
            continue
        if by_table:
            low = int(plane.min())
            top = int(plane.max())
            if low >= 0 and top <= _RELABEL_TABLE_MAX_FACTOR * plane.size + 65535:
                # One table per frame, every label to itself and a row's label
                # to its track; a row whose label is not in the frame can match
                # no pixel.
                last_of_run = np.append(keys[1:] != keys[:-1], True)
                usable = last_of_run & (keys >= 0) & (keys <= top)
                table = np.arange(top + 1, dtype=relabelled.dtype)
                table[keys[usable]] = targets[usable]
                relabelled[slot] = table[plane]
                continue
        # Negative labels, a label far above the pixel count, a non-integer stack.
        hit_ix = np.searchsorted(keys, plane, side="right") - 1
        safe_ix = np.clip(hit_ix, 0, keys.size - 1)
        matched = (hit_ix >= 0) & (keys[safe_ix] == plane)
        relabelled[slot][matched] = targets[safe_ix[matched]]
    return relabelled


# ---------------------------------------------------------------------------
# Image loading
# ---------------------------------------------------------------------------


def _load_image_safe(path: Path) -> np.ndarray | None:
    try:
        from skimage import io as skio

        return skio.imread(str(path))
    except Exception as exc:  # noqa: BLE001 - besteffort
        logger.warning("Failed to read %s: %s", path, exc)
        return None


# Per-task SMB read overlap: raw + mask TIFFs are latency-bound round trips. The
# single-task read curve knees at ~8 threads; with GPU-path task concurrency of 2,
# a width of 4 keeps the aggregate near that knee. Documented I/O-bound raw pool (cf. bio2tiff).
_RAW_READ_WORKERS = 4
_T = TypeVar("_T")


def _read_images_ordered(
    items: list[Any], loader: Callable[[Any], _T | None]
) -> list[_T | None]:
    """Apply *loader* to *items* concurrently (I/O-bound SMB overlap), in order.

    Output aligns 1:1 with *items*; a ``None`` result (a failed read) is kept in
    place so callers skip it exactly as in the sequential path. *loader* may do
    more than read — the raw path reads *and* applies the cv2 crop/stab transform
    inside the worker, so the pool returns the small cropped frame rather than the
    full-size raw (peak memory unchanged from the per-file path). Falls back to a
    plain sequential pass when the pool would be a single worker.
    """
    if not items:
        return []
    workers = _n_workers(len(items), cap=_RAW_READ_WORKERS)
    if workers <= 1:
        return [loader(it) for it in items]
    # raw-pool-exempt: ordered read-ahead inside one job, width 4 measured
    with ThreadPoolExecutor(max_workers=workers) as ex:
        return list(ex.map(loader, items))


class _UnalignedFramesError(RuntimeError):
    """A tracked frame's input cannot be placed in its slot.

    Raised instead of compacting the stack: a mask stack one frame short shifts
    every later mask against the tracking tables, which name labels per
    timepoint, and nothing downstream can detect that.
    """


def _load_seg_stack(mask_files: list[Path]) -> np.ndarray:
    """Load _cp_masks.tif files as an int32 stack (reads overlapped over SMB).

    One slot per file, in order. An unreadable mask raises
    :class:`_UnalignedFramesError` rather than being dropped: the tracking tables
    link labels timepoint by timepoint, so a dropped middle mask would pair every
    later table with the wrong frame's labels.
    """
    loaded = _read_images_ordered(mask_files, _load_image_safe)
    bad = [p.name for p, img in zip(mask_files, loaded, strict=True) if img is None]
    if bad:
        raise _UnalignedFramesError(
            f"{len(bad)} tracked mask(s) unreadable: {', '.join(bad)}"
        )
    frames = [img.astype(np.int32) for img in loaded if img is not None]
    if not frames:
        return np.zeros((0, 1, 1), dtype=np.int32)
    return np.stack(frames)


def _load_raw_slots(
    tiff_files: list[Path | None],
    crop_roi: tuple[int, int, int, int] | None,
    stab_shifts: list[tuple[float, float]] | None,
    n_frames: int,
    *,
    first_fn: int = 0,
    rotation_deg: float,
) -> tuple[np.ndarray, list[int]]:
    """Load raw TIFFs slot for slot; return ``(stack, invalid slot indices)``.

    Each image is turned, shifted and cropped. The stack is float32, divided by its own
    maximum.

    A stabilisation shift is looked up by absolute frame number through
    ``_shift_for_frame``. ``first_fn`` is the first frame of the position's Tiff
    listing, the ECC reference. Never look a shift up by list position or by the first
    mask's frame: an export that does not start at frame 1 would be misregistered
    against its masks.

    A ``None`` entry (no raw file for that mask) or a failed read keeps its slot as an
    all-zero frame and is listed as invalid. Dropping it would move every later image
    onto an earlier mask. With no readable frame the stack is empty.
    """
    files = tiff_files[:n_frames]

    def _read_transform(item: tuple[int, Path | None]) -> np.ndarray | None:
        # Read + crop/stab in the worker so the pool returns the small cropped
        # float32 frame, not the full-size raw.
        _idx, path = item
        if path is None:
            return None
        img = _load_image_safe(path)
        if img is None:
            return None
        tx, ty = _shift_for_frame(stab_shifts, _frame_number_from_name(path), first_fn)
        img = _apply_shift_and_crop(img, tx, ty, crop_roi, rotation_deg=rotation_deg)
        return img.astype(np.float32)

    loaded = _read_images_ordered(list(enumerate(files)), _read_transform)
    invalid = [i for i, f in enumerate(loaded) if f is None]
    template = next((f for f in loaded if f is not None), None)
    if template is None:
        return np.zeros((0, 1, 1), dtype=np.float32), invalid
    blank = np.zeros_like(template)
    arr = np.stack([f if f is not None else blank for f in loaded])
    mx = float(arr.max())
    if mx > 0:
        arr = arr / mx
    return arr, invalid


# ---------------------------------------------------------------------------
# Mask and TIFF discovery
# ---------------------------------------------------------------------------


def _collect_raw_tiffs_by_stems(
    tiff_channel_dir: Path, mask_files: list[Path]
) -> list[Path | None]:
    """Find raw TIFFs matching mask files by removing the ``_cp_masks`` suffix.

    For each mask ``stem_cp_masks.tif`` looks for ``stem.tif`` / ``stem.tiff``
    in *tiff_channel_dir*. The result is SLOT-ALIGNED with *mask_files*: a mask
    with no raw file gets ``None`` in its own slot. It used to be skipped, which
    shortened the list and shifted every later raw frame onto an earlier mask in
    both consumers, lineage and data_quality L2b.
    """
    result: list[Path | None] = []
    for mask_path in mask_files:
        stem = mask_path.stem  # already stripped of .tif extension
        tiff_stem = stem.removesuffix("_cp_masks")
        stems = [tiff_stem]
        head, held, tail = tiff_stem.rpartition(NONFLUOR_CHANNEL)
        if held:  # derived from Phase and imaged in it alone
            stems.append(head + tiff_channel_dir.name + tail)
        found: Path | None = None
        for name in (s + ext for s in stems for ext in (".tif", ".tiff")):
            candidate = tiff_channel_dir / name  # chamber-source-exempt: a file
            if candidate.exists():
                found = candidate
                break
        result.append(found)
    return result


def _manifest_mask_names(tracking_dir: Path) -> list[str] | None:
    """The tracked mask basenames, in tracking order, from ``tracking_manifest.json``.

    Timepoint ``tp`` of the tracking tables is ``files_processed[tp]``, so the
    ORDER is the frame identity of every table. None when the manifest is
    missing, unreadable or lists nothing (a legacy tracking run).
    """
    manifest = tracking_dir.parent / TRACKING_MANIFEST_NAME
    try:
        data = json.loads(manifest.read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    names = [Path(p).name for p in data.get("files_processed", []) or [] if p]
    return names or None


def _split_mask_names_from_manifest(tracking_dir: Path) -> set[str] | None:
    """Basenames of the masks this tracking output was made from, or None.

    Masks lie flat under ``Segmentation_masks/PosNN/<Channel>/`` for every split, and
    the folder cannot say which ones a split used. The names come from
    ``files_processed`` in the tracking manifest. The root group reads its own manifest
    the same way.

    The stack must be built from these names to align with the tracking tables. The
    first N masks of the folder are wrong for any split that does not start at the first
    mask.

    Returns None when the manifest is missing, unreadable or lists no file.
    `_manifest_mask_names` gives the same names in tracking order.
    """
    names = _manifest_mask_names(tracking_dir)
    return set(names) if names else None


def _first_n_fallback_refusal(
    config: Mapping[str, Any] | None,
    pos_name: str,
    split_label: str | None,
    mask_files: list[Path],
) -> str | None:
    """Why the manifest-less first-N mask fallback would mis-register, or None.

    First-N is right only when the tracked group starts at the first mask on
    disk. A group that starts later — every split after the first, or a
    position whose frame range starts past its first mask — would pair each
    tracking table with the wrong frame and still finish rc=0: 20250529
    starved/starvedDrug lost 2,130 of 26,637 rows and growth rates moved up to 70%. The group's start comes from the config the way tracking
    groups the masks (`splits.split_ranges` ∩ the position's frame range);
    a named split that cannot be located there is refused too, since nothing
    then says where it starts.
    """
    if not mask_files or (split_label and mask_files[0].parent.name == split_label):
        # A legacy nested ``<Channel>/<split>/`` mask dir holds the split's own
        # masks, so first-N within it starts where the split does.
        return None
    lo: int | None = None
    if config is not None:
        frame_range = _resolve_frame_range_for_position(config, pos_name)
        if frame_range is not None:
            lo = frame_range[0]
    if split_label:
        try:
            ranges = _resolve_split_ranges(config) if config is not None else []
        except ValueError:
            ranges = []
        start = next(
            (
                s
                for name, s, _e in ranges
                if name.strip().casefold() == split_label.strip().casefold()
            ),
            None,
        )
        if start is None:
            return (
                f"no tracking manifest beside the {split_label!r} tracking output "
                "and the split is not in splits.split_ranges — cannot tell which "
                "masks its tables index; re-run tracking for this split"
            )
        lo = start if lo is None else max(lo, start)
    first_mask = _frame_number_from_name(mask_files[0])
    if lo is not None and first_mask < lo:
        return (
            f"no tracking manifest, and the group starts at frame {lo} while the "
            f"first mask on disk is frame {first_mask}, so tables and masks cannot "
            "be paired; re-run tracking to write tracking_manifest.json"
        )
    return None


def _collect_seg_masks(
    seg_channel_dir: Path,
    split_label: str | None,
    *,
    max_files: int | None = None,
    allowed_names: set[str] | None = None,
) -> list[Path]:
    """Find *_cp_masks.tif files for a channel/split combination, in frame order.

    Segmentation is not split-aware: all masks live directly in ``seg_channel_dir``
    regardless of split. ``allowed_names`` (from the split's tracking manifest)
    restricts the flat mask set to exactly the split's frames so the returned stack
    aligns with the tracking tables — the fix for the non-first-split mis-registration
    described in :func:`_split_mask_names_from_manifest`. Sorted by frame number to
    match the tracking stage's own ordering.
    """
    search_dir = seg_channel_dir
    if split_label:
        split_dir = seg_channel_dir / split_label
        if split_dir.is_dir():
            search_dir = split_dir
    if not search_dir.is_dir():
        return []
    files = sorted(
        (
            p
            for p in search_dir.iterdir()
            if p.is_file()
            and p.name.lower().endswith("_cp_masks.tif")
            and not p.name.startswith(".")
        ),
        key=lambda p: (_frame_number_from_name(p), p.name),
    )
    if allowed_names is not None:
        files = [p for p in files if p.name in allowed_names]
    return files[:max_files] if max_files is not None else files


def _collect_raw_tiffs(tiff_channel_dir: Path, n_frames: int) -> list[Path]:
    """Collect raw TIFF files for a channel in frame order, capped at n_frames.

    Through the listing door: dot-files out, and FRAME order rather than name
    order, which differ once an export passes frame 999 (`_1000` name-sorts
    between `_100` and `_101`; the corpus tops out at 865).
    """
    if not tiff_channel_dir.is_dir():
        return []
    return _list_tiff_files(tiff_channel_dir)[:n_frames]


# ---------------------------------------------------------------------------
# HDF5 / CSV writers
# ---------------------------------------------------------------------------


def _write_hdf5_files(
    output_dir: Path,
    images: np.ndarray,
    labels: np.ndarray,
    segmentations: np.ndarray,
    frame_numbers: np.ndarray | None = None,
) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    # lineage-door-exempt: the writer spells what it writes
    data_file = output_dir / "tracking_strack.h5"
    # lineage-door-exempt: the writer spells what it writes
    seg_file = output_dir / "segmentations_strack.h5"
    # Route through save_h5_atomic (the single writer for runner HDF5
    # outputs) for atomic temp+os.replace, gzip, and ESTALE retry on the SMB
    # share — a raw h5py.File write left a partial .h5 on a mid-write crash.
    datasets: dict[str, np.ndarray] = {
        "images": images.astype(np.float32),
        "labels": labels.astype(np.int32),
    }
    if frame_numbers is not None:
        # frames[i] is the absolute 1-based frame number of labels[i] — the
        # index↔frame mapping stored as DATA rather than left as a convention
        # each consumer re-derives (the absolute-frame-numbering plan).
        datasets["frames"] = frame_numbers.astype(np.int32)
    # The Phase images are stored as they are: gzip saved a third of their bytes
    # for most of the stack's write time; the labels stay compressed.
    save_h5_atomic(data_file, datasets, uncompressed=("images",))
    save_h5_atomic(seg_file, {"segmentations": segmentations.astype(np.int32)})
    return data_file, seg_file


def _table_csv_text(table: Any, *, index: bool, index_label: str | None) -> str:
    """The text pandas prints for ``table`` with these index options, byte for byte.

    A table of plain NumPy float32/float64 and integer columns, under unique column
    names and (when written) a plain integer index, is printed a column at a time and
    the rows joined: pandas' own conversion per value, without its row-by-row writer. The header line is pandas'. Every other table (no rows, a text, bool
    or extension column, one field a row, which the csv module quotes when empty) is
    pandas' text unchanged.
    """
    import os

    import pandas as pd

    def by_pandas() -> str:
        return table.to_csv(  # atomic-exempt: in-memory string, no file
            index=index, index_label=index_label
        )

    if type(table) is not pd.DataFrame or len(table) == 0:
        return by_pandas()
    columns = table.columns
    if isinstance(columns, pd.MultiIndex) or not columns.is_unique:
        return by_pandas()
    if len(columns) + (1 if index else 0) < 2:
        return by_pandas()

    def plain(dtype: Any, kinds: str) -> bool:
        return (
            isinstance(dtype, np.dtype)
            and dtype.kind in kinds
            and (dtype.kind != "f" or dtype.itemsize in (4, 8))
        )

    if not all(plain(dtype, "fiu") for dtype in table.dtypes.tolist()):
        return by_pandas()
    fields: list[list[str]] = []
    if index:
        row_index = table.index
        if isinstance(row_index, pd.MultiIndex) or not plain(row_index.dtype, "iu"):
            return by_pandas()
        fields.append(list(map(str, row_index.to_numpy().tolist())))
    for position in range(len(columns)):
        values = table.iloc[:, position].to_numpy()
        if values.dtype.kind != "f":
            fields.append(list(map(str, values.tolist())))
        elif values.dtype.itemsize == 8:
            # A float64 is a Python float, whose repr is the text NumPy gives it
            # (the shortest that reads back, the same exponent rule) at under half
            # the time; a missing value is written as nothing.
            fields.append(["" if v != v else repr(v) for v in values.tolist()])
        else:
            # pandas' own conversion: a float32 prints in float32 form.
            text = values.astype(str)
            text[np.isnan(values)] = ""
            fields.append(text.tolist())
    header = table.iloc[:0].to_csv(  # atomic-exempt: in-memory string, no file
        index=index, index_label=index_label
    )
    sep = os.linesep
    return header + sep.join(map(",".join, zip(*fields, strict=True))) + sep


class _HeldTable:
    """The lineage table between its post-processing steps, in memory.

    `_add_cell_props`, `_apply_absolute_frames` and the confidence merge each did
    read_csv -> modify -> write on the same file, over SMB. The table is parsed
    once from the text it starts as, so its dtypes are a CSV's, and printed once at the
    end (`save_text_atomic`). `read` and `write` take what pandas' calls took, and the
    text is the one those round trips gave.
    """

    def __init__(self, text: str) -> None:
        import io

        import pandas as pd

        self._table = pd.read_csv(io.StringIO(text))
        self._index_label: str | None = None

    def read(self, *, index_col: int | None = None) -> Any:
        """The table as `pandas.read_csv` would give it; the caller may change it."""
        table = (
            self._table.copy()
            if self._index_label is None
            else self._table.reset_index(names=self._index_label)
        )
        return table if index_col is None else table.set_index(table.columns[index_col])

    def write(self, df: Any, *, index: bool, index_label: str | None = None) -> None:
        """Hold ``df``, with its index as the first column when ``index`` is set."""
        self._table = df
        self._index_label = (index_label or "") if index else None

    @property
    def text(self) -> str:
        """The table as CSV."""
        return _table_csv_text(
            self._table,
            index=self._index_label is not None,
            index_label=self._index_label,
        )


def _chain_read(csv_file: Path, buf: _HeldTable | None, **kwargs: Any) -> Any:
    if buf is not None:
        return buf.read(**kwargs)
    import pandas as pd

    return pd.read_csv(str(csv_file), **kwargs)


def _chain_write(
    csv_file: Path, df: Any, buf: _HeldTable | None, **kwargs: Any
) -> None:
    if buf is not None:
        buf.write(df, **kwargs)
    else:
        save_csv_atomic(str(csv_file), df, **kwargs)


def _carries_identity_confidence(
    channel: str, config: Mapping[str, Any] | None
) -> bool:
    """Whether ``channel`` is one of the Phase derivation's two channels — the ones
    whose lineage table carries ``assignment_confidence``.

    The segmentation's own pair (`image.channels.derivation_channels`), keyed on the
    spectral family, never on the word: a user who named the channels "Green" /
    "Red" got derived masks and an identity sidecar, and must get the column too. Resolved over the experiment's channels — not `lineage.channels`,
    which may narrow this stage to one of the two.
    """
    cfg = config or {}
    pair = derivation_channels(cfg, _resolve_channels(cfg) or [channel])
    return channel in (pair.target, pair.source)


def _is_red_only_position(
    channel: str, pos_name: str, config: Mapping[str, Any] | None
) -> bool:
    """Whether ``channel`` is the derivation's source at a position whose sheet
    declares the target absent: segmentation tracks those masks directly, so no
    identity confidence exists there and none is expected.

    Segmentation's own per-position decision (`image.channels.position_pair`, where
    the mCherry-only position fix moved the door `_position_pair`), not a
    second reading of the sheet. Only used to word a log line; it moves no column, value
    or fingerprint.
    """
    cfg = config or {}
    pair = derivation_channels(cfg, _resolve_channels(cfg) or [channel])
    if pair.target is None or channel != pair.source:
        return False
    declared = sheet_channel_declaration(cfg)
    return position_pair(pair, declared, pos_name).target is None


def _confidence_sidecar_dir(seg_channel_dir: Path, split_label: str | None) -> Path:
    """Where a channel's confidence sidecars live: the split subdirectory when the
    masks were written split-wise, the channel directory otherwise."""
    if split_label:
        split_seg_dir = seg_channel_dir / split_label
        if split_seg_dir.is_dir():
            return split_seg_dir
    return seg_channel_dir


#: Written by segmentation's derivation beside each derived channel's masks.
IDENTITY_CONFIDENCE_NAME = "identity_confidence.json"


def _add_identity_confidence(
    csv_file: Path,
    seg_dir: Path,
    mask_files: list[Path],
    *,
    buf: _HeldTable | None = None,
    red_only: Callable[[], bool] | None = None,
) -> None:
    """Merge ``identity_confidence.json`` into the lineage CSV as ``assignment_confidence``.

    One definition on both strains: the share of the called colour in
    the CALIBRATED two-channel signal — each channel taken above its dark floor and
    scaled — the number the validated identity rule compares with
    ``calibrated_ratio_threshold``. Until then GFP's column was the raw share from
    ``gfp_assignment_confidence.json``, with the GFP channel's dark floor inside
    every mean, and 1.0 for any label it did not score; that sidecar is retired.

    A label the sidecar does not score is NaN — never a default: it says
    "unmeasured" (rule ``mask_only``, fluorescence missing on that frame, no
    calibration reference, or segmented before mCherry cells were scored too), and the sidecar carries which. The column is written even with no
    sidecar so the schema is stable.
    """
    lookup: dict[tuple[int, int], float] = {}
    sidecar_path = seg_dir / IDENTITY_CONFIDENCE_NAME
    if sidecar_path.is_file():
        try:
            sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            logger.warning(
                "Could not read identity confidence %s: %s", sidecar_path, exc
            )
            sidecar = {}
        if sidecar.get("measured") is False:
            logger.info(
                "%s: identity confidence unmeasured — %s",
                sidecar_path,
                sidecar.get("reason") or "no reason recorded",
            )
        frames = sidecar.get("frames") or {}
        # Keyed by the stack index: this runs before _apply_absolute_frames.
        # mask_files must be the exact, slot-aligned list the stack was built from.
        for f_idx, mask_path in enumerate(mask_files):
            entry = frames.get(mask_path.stem.removesuffix("_cp_masks")) or {}
            for label_str, value in (entry.get("calibrated") or {}).items():
                with contextlib.suppress(ValueError, TypeError):
                    lookup[(f_idx, int(label_str))] = float(value)
    elif red_only is not None and red_only():
        logger.info(
            "%s: red-only position: masks are tracked directly, confidence not "
            "applicable — assignment_confidence written as NaN",
            seg_dir,
        )
    else:
        logger.info(
            "%s: no %s — assignment_confidence written as NaN (segmented by an "
            "older version, or the masks are not derived)",
            seg_dir,
            IDENTITY_CONFIDENCE_NAME,
        )
    try:
        df = _chain_read(csv_file, buf)
        pairs = list(
            zip(df["frame"].astype(int), df["labelID"].astype(int), strict=False)
        )
        nan = float("nan")
        df["assignment_confidence"] = [lookup.get(p, nan) for p in pairs]
        _chain_write(csv_file, df, buf, index=False)
    except Exception as exc:  # noqa: BLE001 - besteffort
        logger.warning("Could not write assignment_confidence to %s: %s", csv_file, exc)


def _add_pack_steps(
    csv_file: Path, tracking_dir: Path, n_frames: int, *, buf: _HeldTable | None = None
) -> None:
    """Carry the predicted steps of a PackTrack tracking into the lineage table.

    Adds ``PACK_STEP_LINEAGE_COLUMNS``: the step, in px, tracking predicted for the cell
    each row continues, NaN on a track's founder. A STRACK tracking has none, and its
    lineage table gets no column. ``frame`` must still be the stack index, which is the
    tracking table's number.
    """
    import pandas as pd

    names = list(PACK_STEP_TABLE_COLUMNS)

    def steps(path: Path) -> Any | None:
        header = pd.read_csv(path, nrows=0).columns
        if not set(names) <= set(header):
            return None
        table = pd.read_csv(path, usecols=["Timepoint", "Mask_nb", *names])
        return table.astype({"Timepoint": np.int64, "Mask_nb": np.int64})

    tables = [tracking_dir / f"tracking_table_time{t}.csv" for t in range(1, n_frames)]
    if not tables or steps(tables[0]) is None:
        return
    found = [t for t in _read_images_ordered(tables, steps) if t is not None and len(t)]
    if not found:
        return
    x, y = (
        pd.concat(found).set_index(["Timepoint", "Mask_nb"])[name] for name in names
    )
    df = _chain_read(csv_file, buf)
    cells = pd.MultiIndex.from_frame(df[["frame", "labelID"]].astype(np.int64))
    for name, step in zip(PACK_STEP_LINEAGE_COLUMNS, (x, y), strict=True):
        df[name] = step.reindex(cells).to_numpy()
    _chain_write(csv_file, df, buf, index=False)


def _blank_intensity(
    csv_file: Path, stack_indices: list[int], *, buf: _HeldTable | None = None
) -> None:
    """Set the intensity columns to NaN on rows at the given POSITIONAL frames.

    Those slots hold a blank frame because their raw image is missing or
    unreadable; regionprops over zeros would report 0.0 as if it
    had been measured. Geometry comes from the mask and stays.
    """
    df = _chain_read(csv_file, buf)
    if "frame" not in df.columns:
        return
    cols = [c for c in df.columns if c.startswith("intensity_")]
    if not cols:
        return
    hit = df["frame"].isin(list(stack_indices))
    if not hit.any():
        return
    df.loc[hit, cols] = np.nan
    _chain_write(csv_file, df, buf, index=False)


# ---------------------------------------------------------------------------
# Cell properties (GPU and CPU paths)
# ---------------------------------------------------------------------------


# The 9 regionprops the lineage CSV carries. None is distance-based, so the GPU
# path needs no cuVS/pylibraft. A distance-based property (feret_diameter_max,
# perimeter distance) would: compute it without cuVS, or add cuvs-cu12/pylibraft.
_CELL_PROP_NAMES = [
    "label",
    "area",
    "bbox",
    "centroid",
    "intensity_mean",
    "intensity_min",
    "intensity_max",
    "minor_axis_length",
    "major_axis_length",
]
_CELL_PROP_RENAME = {
    "label": "trackID",
    "bbox-0": "edges_min_row",
    "bbox-1": "edges_min_col",
    "bbox-2": "edges_max_row",
    "bbox-3": "edges_max_col",
    "centroid-0": "y",
    "centroid-1": "x",
}


def _canonical_prop_columns() -> list[str]:
    """The lineage CSV's cell-property columns, in a fixed order.

    cuCIM returns its keys in an order that changes from process to process;
    scikit-image follows the requested order. Write the CSV in this order on both
    routes. Otherwise two runs of the same code on the same inputs give different bytes,
    and an output-tree comparison against a baseline fails ([INV-23]).

    The list is derived from ``_CELL_PROP_NAMES``, and a property added there appears
    here. ``bbox`` and ``centroid`` expand to one column per element, by scikit-image's
    convention for 2-D input. ``CellPropColumnOrderIsDeterministicTests`` holds the list
    to a real scikit-image call.
    """
    expanded: list[str] = []
    for name in _CELL_PROP_NAMES:
        if name == "bbox":
            expanded += [f"bbox-{i}" for i in range(4)]
        elif name == "centroid":
            expanded += [f"centroid-{i}" for i in range(2)]
        else:
            expanded.append(name)
    return [_CELL_PROP_RENAME.get(c, c) for c in expanded]


_CELL_PROP_COLUMNS = _canonical_prop_columns()


def _regionprops_stack(
    images: np.ndarray,
    labels: np.ndarray,
    *,
    rp_table: Callable[..., Mapping[str, Any]],
    asarray: Callable[[np.ndarray], Any],
    concatenate: Callable[[list[Any]], Any] = np.concatenate,
    to_host: Callable[[Any], np.ndarray] = np.asarray,
) -> Any:
    """Measure ``_CELL_PROP_NAMES`` on every frame of a job, as one table.

    ``rp_table`` is a ``regionprops_table`` (scikit-image on the host, cuCIM on the
    device), called once per stack frame. Images pass with no dtype change: intensities
    are measured on the normalised float32 stack written to the h5.

    Rows with zero area are dropped per frame, on the backend's own arrays. cuCIM
    returns one for every absent label, and dropping them there bounds device memory.
    The kept rows are joined and moved to the host once per column.

    Do not cast a column: the CSV prints a float32 shorter than the same value widened.
    Device and host print different text for the same cell, and each route is its own
    reference.

    Columns are the canonical ``_CELL_PROP_COLUMNS``, then any other the backend
    returned, then ``frame`` (the int64 stack index). Returns an empty ``DataFrame()``
    when no row is kept.
    """
    import pandas as pd

    n_stack = int(labels.shape[0])
    plan: list[tuple[str, str]] | None = None
    kept_by_key: dict[str, list[Any]] = {}
    frame_parts: list[np.ndarray] = []
    for stack_ix in range(n_stack):
        measured = rp_table(
            asarray(labels[stack_ix]),
            intensity_image=asarray(images[stack_ix]),
            properties=_CELL_PROP_NAMES,
        )
        report_job_progress(stack_ix + 1, n_stack)
        if plan is None:
            renamed = {_CELL_PROP_RENAME.get(k, k): k for k in measured}
            canonical = [c for c in _CELL_PROP_COLUMNS if c in renamed]
            others = [c for c in renamed if c not in _CELL_PROP_COLUMNS]
            plan = [(renamed[c], c) for c in canonical + others]
            kept_by_key = {source: [] for source, _ in plan}
        present = measured["area"] > 0 if "area" in measured else None
        n_kept = 0
        for source, _ in plan:
            column = measured[source]
            if present is not None:
                column = column[present]
            kept_by_key[source].append(column)
            n_kept = len(column)
        frame_parts.append(np.full(n_kept, stack_ix, dtype=np.int64))

    frame_col = np.concatenate(frame_parts) if frame_parts else None
    if plan is None or frame_col is None or frame_col.size == 0:
        return pd.DataFrame()
    assembled = {
        target: to_host(concatenate(kept_by_key[source])) for source, target in plan
    }
    assembled["frame"] = frame_col
    return pd.DataFrame(assembled, index=pd.RangeIndex(int(frame_col.size)))


#: The cell outline properties, measured with scikit-image on the HOST whichever
#: backend measured `_CELL_PROP_NAMES`. On a packed chamber every cell
#: touches a neighbour, which sends cuCIM's perimeter to its slow fallback, and its
#: solidity builds the convex hull on the CPU anyway: measured on a co-culture
#: experiment, 2026-12-16, 40 frames, device 1.6 ms/frame without
#: them, 47 with perimeter, 64 with solidity, against +5 and +22 ms/frame on the
#: host. The device and host values agreed (perimeter to 1e-5 px, solidity
#: exactly), so the host route changes no number. Circularity, 4 pi area /
#: perimeter^2, is derived from them downstream.
_SHAPE_PROP_NAMES = ("perimeter", "solidity")


def _shape_props_stack(labels: np.ndarray) -> Any:
    """``_SHAPE_PROP_NAMES`` of every cell of a job's label stack, on the host.

    One row per label present in a stack frame, keyed like the other properties:
    ``frame`` (the int64 stack index) and ``trackID`` (the label). An empty
    ``DataFrame()`` when no frame holds a cell.

    Args:
        labels: The job's relabelled mask stack (frames x rows x columns), the
            one written to ``tracking_strack.h5``.
    """
    import pandas as pd

    parts = []
    for stack_ix in range(int(labels.shape[0])):
        cells, *measured = perimeter_and_solidity(np.asarray(labels[stack_ix]))
        if not cells.size:
            continue
        parts.append(
            pd.DataFrame(
                {
                    "frame": np.full(cells.size, stack_ix, dtype=np.int64),
                    "trackID": cells.astype(np.int64),
                    **dict(zip(_SHAPE_PROP_NAMES, measured, strict=True)),
                }
            )
        )
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()


def _merge_props_into_csv(
    props_df: Any, csv_file: Path, *, buf: _HeldTable | None = None
) -> None:
    """Left-merge a props DataFrame into the lineage CSV on (frame, trackID)."""
    df = _chain_read(csv_file, buf)
    merged = (
        df.merge(props_df, on=["frame", "trackID"], how="left")
        if not props_df.empty
        else df
    )
    _chain_write(csv_file, merged, buf, index=False)


#: Fewer free pixels than this in a frame is no estimate of its background.
_REPORTER_MIN_BACKGROUND_PIXELS = 100
#: Pixels left clear around the crop rect, which is drawn on the reference frame:
#: the largest drift measured on the experiment this was built for is 19 px.
_REPORTER_OUTSIDE_MARGIN_PX = 40
#: The side, in µm, of the square around each cell pixel whose cell-free pixels
#: give the ``local`` reporter background. Measured on a reporter
#: experiment, 2026-11-27: the field varied 1.5-1.7x along the chamber in
#: every position, so a per-frame median read the gradient as expression; a 51 px
#: box at 0.13 µm/px took the cell / background ratio from 0.72-1.42 across the
#: chamber to 0.96-1.09. Converted to an odd pixel count by `_local_box_px`.
REPORTER_LOCAL_BOX_UM = 6.6
#: Fewer cell-free pixels than this in the box around a cell (averaged over the
#: cell's pixels) is no estimate of its local background: the cell reads NaN.
#: Measured on the same experiment: at 50, 7-37% of a packed chamber's
#: cells read NaN with no steadier ratio along the chamber; at 10, at most 0.2%.
REPORTER_LOCAL_MIN_FREE_PIXELS = 10
#: Which cell-free pixels the ``local`` background may use: those inside the
#: chamber's footprint, a pixel some cell covers in at least this share of the
#: frames since a cell first covered it, over the job's frames. The medium channel beyond the
#: opening (bright, cells rarely there) and the PDMS beyond the walls (never
#: covered) are then left out. Measured on a reporter experiment, 2026-11-27,
#: where the field is brightest at the opening. Without the footprint
#: the depth tenth nearest it read 41-48 counts below the chamber's middle and
#: the closed end's up to 59 above (a typical signal is ~10); with it, 19-25
#: below and 12-20 above, the rest of the trend possibly the cells' own. A share
#: of all frames instead left a chamber's growth front without a value (5% of
#: one position's cells); since-first-covered does not (0.09%).
REPORTER_LOCAL_FOOTPRINT_SHARE = 0.5
#: The fewest frames a footprint share is taken over, so a pixel a cell first
#: covers on the job's last frame or two (a cell passing the opening) is not in.
_FOOTPRINT_MIN_FRAMES = 3


#: The height, in µm, of the band of chamber depth, centred on a cell's centroid
#: row and across the whole chamber, whose cell-free in-chamber pixels give the
#: ``band`` reporter background: their MEDIAN. Measured on a reporter
#: experiment, 2026-11-27: it follows the field along the chamber as
#: ``local`` does, but one bright cluster's light is a small share of a band's
#: free pixels where it is most of a 6.6 µm box's, so a clustered ON cell read
#: 0.66 of its band reading against ``local`` (isolated ON cells 0.85).
#: Converted to an odd pixel count by `_band_px`.
REPORTER_BAND_UM = 4.0
#: Fewer cell-free pixels than this in a cell's band is no estimate: the cell reads NaN.
#: Its own number, not the frame background's 100: a small packed chamber has fewer free
#: pixels in a band, and at 100 one of 171 cells a frame read NaN for 78% of them. At 25
#: every cell of it is measured, and a band that held 100 reads as before.
REPORTER_BAND_MIN_FREE_PIXELS = 25


def _band_px(pixel_size_um: float) -> int:
    """`REPORTER_BAND_UM` as an odd pixel count, at least 3."""
    half = round(REPORTER_BAND_UM / (2.0 * float(pixel_size_um)))
    return max(3, 2 * int(half) + 1)


def _reporter_band_backgrounds(
    image: np.ndarray,
    labels: np.ndarray,
    cells: np.ndarray,
    band_px: int,
    chamber: np.ndarray | None = None,
) -> np.ndarray:
    """Each tracked cell's ``band`` background, in `_reporter_frame_measures`' order.

    The median of the cell-free pixels (``cells == 0``, every segmented cell
    counted) in the ``band_px`` rows centred on the cell's centroid row, across
    the frame; with ``chamber`` (`_chamber_footprint`) only those inside it. The
    chamber's depth runs along the rows, so the band follows the field along the
    chamber like ``local``, and the median over a whole band is not carried by
    one cluster's spill. NaN below `REPORTER_BAND_MIN_FREE_PIXELS`
    free pixels in the band.
    """
    free_mask = cells == 0
    if chamber is not None:
        free_mask &= chamber
    inside = labels > 0
    rows = np.nonzero(inside)[0]
    ids, inverse = np.unique(labels[inside], return_inverse=True)
    centroid = np.rint(
        np.bincount(inverse, weights=rows.astype(np.float64), minlength=ids.size)
        / np.maximum(np.bincount(inverse, minlength=ids.size), 1)
    ).astype(np.int64)
    half = band_px // 2
    n_rows = image.shape[0]
    by_row: dict[int, float] = {}
    out = np.full(ids.size, np.nan, dtype=np.float64)
    for i, r in enumerate(centroid.tolist()):
        if r not in by_row:
            lo, hi = max(0, r - half), min(n_rows, r + half + 1)
            pixels = image[lo:hi][free_mask[lo:hi]]
            by_row[r] = (
                float(np.median(pixels))
                if pixels.size >= REPORTER_BAND_MIN_FREE_PIXELS
                else float("nan")
            )
        out[i] = by_row[r]
    return out


def _reporter_dirs(
    config: Mapping[str, Any] | None, tiff_channel_dir: Path | None
) -> list[Path]:
    """Each reporter's TIFF directory, beside the tracked channel's."""
    if config is None or tiff_channel_dir is None:
        return []
    # chamber-source-exempt: beside the tracked channel's (already the source's)
    return [tiff_channel_dir.parent / name for name in reporter_channels(config)]


def _reporter_frame_measures(
    image: np.ndarray, labels: np.ndarray, cells: np.ndarray
) -> tuple[np.ndarray, np.ndarray, float]:
    """``(track ids, their mean counts, the frame's gap background)`` for one reporter.

    The gap background is the median over the in-crop pixels no segmented cell
    covers, ``cells`` holding every segmented cell, tracked or not. Those pixels
    are the gaps between cells, where the neighbours' light lands, so it rises with
    the signal it is subtracted from: read the backgrounds together, see
    `_outside_chamber_background` and `_reporter_local_backgrounds`. NaN below `_REPORTER_MIN_BACKGROUND_PIXELS`.
    """
    inside = labels > 0
    ids, inverse = np.unique(labels[inside], return_inverse=True)
    means = np.bincount(
        inverse, weights=image[inside].astype(np.float64), minlength=ids.size
    ) / np.bincount(inverse, minlength=ids.size)
    gaps = image[cells == 0]
    background = (
        float(np.median(gaps))
        if gaps.size >= _REPORTER_MIN_BACKGROUND_PIXELS
        else float("nan")
    )
    return ids, means, background


def _local_box_px(pixel_size_um: float) -> int:
    """`REPORTER_LOCAL_BOX_UM` as an odd pixel count, at least 3."""
    half = round(REPORTER_LOCAL_BOX_UM / (2.0 * float(pixel_size_um)))
    return max(3, 2 * int(half) + 1)


def _chamber_footprint(seg_stack: np.ndarray) -> np.ndarray | None:
    """The pixels inside the chamber, by how cells cover them.

    A pixel is in when some segmented cell covered it in at least
    `REPORTER_LOCAL_FOOTPRINT_SHARE` of the frames since a cell first did (at
    least `_FOOTPRINT_MIN_FRAMES` frames counted). The PDMS beyond a wall is
    never covered and a cell crosses the medium channel once, so both stay out;
    a part of the chamber the colony fills during the movie stays covered once
    filled, so it comes in. ``None`` (no restriction) when no pixel is covered.
    """
    # Too few frames to tell a chamber from a passing cell: no restriction.
    if seg_stack.ndim != 3 or seg_stack.shape[0] < _FOOTPRINT_MIN_FRAMES:
        return None
    covered = seg_stack > 0
    n = covered.shape[0]
    ever = covered.any(axis=0)
    if not ever.any():
        return None
    first = np.argmax(covered, axis=0)
    since = np.maximum(n - first, _FOOTPRINT_MIN_FRAMES)
    share = covered.sum(axis=0) / since
    return ever & (share >= REPORTER_LOCAL_FOOTPRINT_SHARE)


def _reporter_local_backgrounds(
    image: np.ndarray,
    labels: np.ndarray,
    cells: np.ndarray,
    box_px: int,
    chamber: np.ndarray | None = None,
) -> np.ndarray:
    """Each tracked cell's ``local`` background, in `_reporter_frame_measures`' order.

    For every pixel, the sum and the count of the cell-free pixels (``cells == 0``,
    ``cells`` holding every segmented cell, tracked or not) in the ``box_px`` square
    around it, the frame's edge contributing nothing; a cell's local background is
    its pixels' sums over its pixels' counts, so a cell reads the cell-free pixels
    around IT, and a field that varies across the chamber is not read as expression. Like the gap background it collects the neighbours' light; unlike it,
    it follows the field. With ``chamber`` (`_chamber_footprint`) only the
    cell-free pixels inside it count, so a box at the opening or a wall does not
    take in the medium channel or the PDMS. NaN where the cell's pixels
    see fewer than `REPORTER_LOCAL_MIN_FREE_PIXELS` cell-free pixels on average (a
    packed neighbourhood).
    """
    from scipy.ndimage import uniform_filter

    free_mask = cells == 0
    if chamber is not None:
        free_mask &= chamber
    free = free_mask.astype(np.float64)
    signal = image.astype(np.float64) * free
    # Box means; the box area cancels in the ratio and is put back for the floor.
    sums = uniform_filter(signal, size=box_px, mode="constant", cval=0.0)
    counts = uniform_filter(free, size=box_px, mode="constant", cval=0.0)
    inside = labels > 0
    ids, inverse = np.unique(labels[inside], return_inverse=True)
    n_px = np.bincount(inverse, minlength=ids.size).astype(np.float64)
    cell_sums = np.bincount(inverse, weights=sums[inside], minlength=ids.size)
    cell_counts = np.bincount(inverse, weights=counts[inside], minlength=ids.size)
    mean_free = cell_counts * float(box_px * box_px) / np.maximum(n_px, 1.0)
    with np.errstate(divide="ignore", invalid="ignore"):
        local = cell_sums / cell_counts
    local[~(mean_free >= REPORTER_LOCAL_MIN_FREE_PIXELS)] = np.nan
    return local


def _outside_chamber_background(
    image: np.ndarray,
    crop_roi: tuple[int, int, int, int] | None,
    rotation_deg: float = 0.0,
) -> float:
    """The median of the UNCROPPED frame beyond the crop rect and its margin.

    The other bound on a reporter's background. No cell's light reaches it, but
    neither does anything else filling the chamber, so subtracting it errs low and
    can read a cell dimmer than its surroundings as positive. NaN with no crop rect,
    where the whole frame is the chamber. On a turned image the crop
    rect is in the turned frame, so the frame is turned first and the corners the
    turn leaves empty are not background.
    """
    if crop_roi is None:
        return float("nan")
    x, y, w, h = crop_roi
    margin = _REPORTER_OUTSIDE_MARGIN_PX
    outside = np.ones(image.shape, dtype=bool)
    if rotation_deg:
        image = rotate_frame(image, rotation_deg, fill="zero")
        imaged = rotate_frame(
            np.ones(image.shape[:2], dtype=np.float32), rotation_deg, fill="zero"
        )
        outside &= (imaged >= 1.0 - 1e-6).reshape(
            outside.shape[:2] + (1,) * (outside.ndim - 2)
        )
    outside[
        max(0, y - margin) : y + h + margin, max(0, x - margin) : x + w + margin
    ] = False
    pixels = image[outside]
    if pixels.size < _REPORTER_MIN_BACKGROUND_PIXELS:
        return float("nan")
    return float(np.median(pixels))


#: A position's outside-chamber reporter background is called raised
#: when it sits above the experiment's floor by more than this many typical cell
#: signals: then a glow over that field is as large as what the cells add, and
#: neither background subtraction can be read there. Measured on a reporter
#: experiment, 2026-11-20: one position's outside background sat
#: about 370 counts over a floor the other 14 shared within 20, against a cell
#: signal of about 40.
REPORTER_GLOW_SIGNAL_MULTIPLE = 1.0
#: Positions with a measured outside background the check needs: with two the
#: floor is a point between them, not a position's value.
REPORTER_GLOW_MIN_POSITIONS = 3
#: The floor is this percentile of the positions' outside backgrounds,
#: taken as the position at or below it (``method="lower"``), so the floor is
#: always one position's own value: a glow only adds to the camera's floor, so the
#: clean positions are the low tail. The median moved up into the glow once half
#: the positions or more glowed and then named too few of them; an interpolated
#: quartile does the same with few positions (415, 475, 480 gives 445, naming
#: neither glowing one). The lower quartile stays on a clean position until about
#: three quarters glow. With four positions or fewer it is their minimum, so
#: there one position reading low sets the floor; with more it does not. On the
#: reporter experiment of 2026-11-20
#: the 14 clean positions sit within 5 counts of each other, under a
#: cell signal of 8 (GFP) to 60 (mCherry), so both floors name the same two.
REPORTER_GLOW_FLOOR_PERCENTILE = 25
#: The frames a ``--test`` run builds per job: the first this many tracking
#: tables of each channel's first split.
TEST_RUN_FRAMES = 5
#: What the reporter background check compared, recorded on each reporter's
#: check: a ``--test`` run builds `TEST_RUN_FRAMES` frames of one
#: position's first split, so the other positions' earlier tables enter it over
#: the same window, never over the whole movie, which a slow drift or a split's
#: later medium would set apart from those few frames. A full run and a run
#: ``--positions`` narrowed read every split whole.
GLOW_WINDOW_TEST_RUN = (
    f"first split, first {TEST_RUN_FRAMES} frames of each table (a --test run)"
)
GLOW_WINDOW_WHOLE_MOVIE = "every split, whole movie"


def _position_reporter_levels(
    tables: Sequence[Path], reporters: Sequence[str], *, first_frames: int | None = None
) -> dict[str, tuple[float, float]]:
    """One position's ``(outside background, cell signal)`` per reporter.

    The outside background is the median over the position's frames of the
    frame's ``background_outside_<reporter>`` (a frame read by two tables, two
    channels say, counts once); the cell signal is the median over its
    cell-frames of the mean minus that background. NaN where nothing is measured.
    Each table is read once for every reporter.

    Args:
        tables: The position's lineage tables.
        reporters: The reporter channels whose columns are read.
        first_frames: Read only each table's lowest this many distinct
            ``frame`` values, a ``--test`` run's window; a table numbers its
            frames absolutely, so that is its own first frames, whatever
            frame its split starts on. None reads every frame.
    """
    import pandas as pd

    cols = {
        r: (reporter_columns(r)[0], reporter_background_column(r, "outside"))
        for r in reporters
    }
    wanted = {"frame", *(c for pair in cols.values() for c in pair)}
    parts: dict[str, list[Any]] = {r: [] for r in reporters}
    for table in tables:
        try:
            part = pd.read_csv(table, usecols=lambda c: c in wanted)
        except (OSError, ValueError, pd.errors.ParserError) as exc:
            logger.warning(
                "%s: reporter background check cannot read it: %s", table, exc
            )
            continue
        if "frame" not in part.columns:
            continue
        if first_frames is not None:
            frame = pd.to_numeric(part["frame"], errors="coerce")
            window = np.sort(frame.dropna().unique())[:first_frames]
            part = part[frame.isin(window)]
        for r, pair in cols.items():
            if set(pair) <= set(part.columns):
                parts[r].append(part[["frame", *pair]])
    out: dict[str, tuple[float, float]] = {}
    for r, (mean_col, outside_col) in cols.items():
        if not parts[r]:
            out[r] = (float("nan"), float("nan"))
            continue
        cells = pd.concat(parts[r], ignore_index=True)
        outside = pd.to_numeric(cells[outside_col], errors="coerce")
        mean = pd.to_numeric(cells[mean_col], errors="coerce")
        per_frame = outside.groupby(cells["frame"]).first().dropna()
        signal = (mean - outside).dropna()
        out[r] = (
            float(per_frame.median()) if per_frame.size else float("nan"),
            float(signal.median()) if signal.size else float("nan"),
        )
    return out


def _raised_outside_backgrounds(
    tables: Mapping[str, Sequence[Path]],
    reporters: Sequence[str],
    *,
    earlier: Mapping[str, Sequence[Path]] | None = None,
    first_frames: int | None = None,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """The positions whose outside-chamber background is raised.

    A position is raised when its outside background exceeds the floor by more than
    `REPORTER_GLOW_SIGNAL_MULTIPLE` × the typical cell signal. The floor is the
    `REPORTER_GLOW_FLOOR_PERCENTILE` percentile over positions, taken as one position's
    own value. The typical signal is the median over positions
    (`_position_reporter_levels`). The check is advisory: nothing is dropped.

    ``tables`` are this run's, by position. ``earlier`` are those of the experiment's
    other positions (`_earlier_reporter_tables`). They count towards the floor, the
    signal and `REPORTER_GLOW_MIN_POSITIONS`, and they are named too,
    because `friendchip status` reads only this run's report.
    ``first_frames`` limits every table to its lowest that many frames, a ``--test``
    run's window.

    Returns the raised positions, one dict each, and per reporter what the check used or
    why it did not run (``not_assessed``).
    """
    raised: list[dict[str, Any]] = []
    check: dict[str, dict[str, Any]] = {}
    others = {p: v for p, v in (earlier or {}).items() if p not in tables}
    by_position = {
        pos: _position_reporter_levels(paths, reporters, first_frames=first_frames)
        for pos, paths in sorted({**others, **tables}.items())
    }
    for reporter in reporters:
        levels = {pos: v[reporter] for pos, v in by_position.items()}
        measured = {pos: v for pos, v in levels.items() if np.isfinite(v[0])}
        if len(measured) < REPORTER_GLOW_MIN_POSITIONS:
            check[reporter] = {
                "not_assessed": (
                    f"{len(measured)} position(s) with an outside background, fewer "
                    f"than {REPORTER_GLOW_MIN_POSITIONS} positions"
                )
            }
            continue
        floor = float(
            np.percentile(
                [o for o, _s in measured.values()],
                REPORTER_GLOW_FLOOR_PERCENTILE,
                method="lower",
            )
        )
        signals = [s for _o, s in measured.values() if np.isfinite(s)]
        signal = float(np.median(signals)) if signals else float("nan")
        if not signal > 0:
            check[reporter] = {
                "not_assessed": (
                    f"the typical cell signal over the outside background is {signal:.1f}, "
                    "not positive"
                )
            }
            continue
        threshold = REPORTER_GLOW_SIGNAL_MULTIPLE * signal
        check[reporter] = {
            "floor": floor,
            "typical_signal": signal,
            "threshold": threshold,
            "positions": len(measured),
            "positions_from_earlier_runs": sorted(p for p in measured if p in others),
        }
        for pos, (outside, _s) in measured.items():
            excess = outside - floor
            if excess > threshold:
                raised.append(
                    {
                        "position": pos,
                        "reporter": reporter,
                        "outside_background": outside,
                        "floor": floor,
                        "excess": excess,
                        "typical_signal": signal,
                    }
                )
    return raised, check


def _earlier_reporter_tables(
    config: Mapping[str, Any], built: Mapping[str, Sequence[Path]], *, test: bool
) -> tuple[dict[str, list[Path]], list[str]]:
    """Lineage tables of the positions this run did not build, and those left out.

    They are needed by a run narrowed with ``--positions`` and by a
    ``test`` run. Any other run gets empty results.

    The positions are those the config file selects, resolved as a full run by
    `_resolve_lineage_scope_full`. A ``test`` run reads the real tree and never writes
    to it. Only tables already on disk count. A table whose record says it was built
    under other settings (`_earlier_table_contradiction`) is left out and returned as
    ``"PosNN/<channel>/<split>: <reason>"``.

    Under ``test`` only the first split of each (position, channel) is read, the one a
    test run builds.

    A scope that cannot be resolved gives empty results: this advisory check never
    refuses a run.
    """
    if FILE_POSITIONS_KEY in config:
        selected = list(config.get(FILE_POSITIONS_KEY) or [])
        if not selected:
            return {}, []
        wide = {k: v for k, v in config.items() if k != FILE_POSITIONS_KEY}
        wide["positions"] = {**_section(config, "positions"), "selected": selected}
    elif test:
        wide = dict(config)
    else:
        return {}, []
    try:
        resolved, *_left_out = _resolve_lineage_scope_full(wide, test=False)
    except ValueError:
        return {}, []  # the run itself resolved; the advisory never refuses it
    tables: dict[str, list[Path]] = {}
    left_out: list[str] = []
    seen: set[tuple[str, str]] = set()
    for pos, channel, _tracking_dir, split, output_dir in resolved:
        if test and (pos, channel) in seen:
            continue
        seen.add((pos, channel))
        table = lineage_files(output_dir).raw_csv
        if pos in built or not table.is_file():
            continue
        reason = _earlier_table_contradiction(wide, pos, output_dir)
        if reason:
            left_out.append(f"{pos}/{channel}/{split or '(root)'}: {reason}")
            continue
        tables.setdefault(pos, []).append(table)
    return tables, left_out


def _earlier_table_contradiction(
    config: Mapping[str, Any], pos_name: str, output_dir: Path
) -> str | None:
    """Why an earlier run's lineage table here is not this experiment's as
    configured now, else None.

    Its record against the settings the table depends on (`_lineage_job_params`,
    at the input schema the record was written under: the crop and stab rects,
    the lineage section, the reporter channels) and the outputs it lists. The
    input files are not fingerprinted: that stats every mask and TIFF of every
    other position on the driver, and a table whose inputs moved since is still
    the one the downstream stages read. A table with no record passes, as in
    `verify_lineage_outputs` ([INV-21]: an absent record is not a contradiction).
    """
    recorded = _recorded_input_schema(output_dir)
    schema = 1 if 0 < recorded < _LINEAGE_INPUT_SCHEMA else _LINEAGE_INPUT_SCHEMA
    try:
        return manifest_contradicts_disk(
            output_dir,
            params=_lineage_job_params(config, pos_name, input_schema=schema),
            owns_dir=False,
        )
    except OSError as exc:
        return f"its record cannot be read ({exc})"


def _add_reporter_columns(
    csv_file: Path,
    reporter_dir: Path,
    *,
    mask_files: Sequence[Path],
    label_stack: np.ndarray,
    seg_stack: np.ndarray,
    crop_roi: Any,
    stab_shifts: Any,
    first_fn: int,
    rotation_deg: float,
    local_box_px: int,
    band_px: int,
    buf: _HeldTable | None = None,
) -> int:
    """Merge a reporter's mean and its backgrounds into the table.

    The columns `reporter_columns` names: ``intensity_mean_<reporter>`` and one
    ``background_<bg>_<reporter>`` per `REPORTER_BACKGROUNDS` entry (``gap`` and
    ``outside`` one number per frame, ``local`` per cell at ``local_box_px``,
    ``band`` per cell over ``band_px`` rows).

    Measured on the TIFF frame with the mask's frame number, through the tracked
    channel's crop and shifts: the channels of one position share a registration.
    Streams frame by frame, so it adds one plane of RAM per job. An all-zero frame
    (a slot the microscope never filled) and a missing one are not measurements of
    anything, so their cells get NaN, never 0. Returns how many frames that was.
    Called on the positional ``frame``, like `_merge_props_into_csv`'s other caller.
    """
    import pandas as pd

    name = reporter_dir.name
    by_frame = {_frame_number_from_name(p): p for p in _list_tiff_files(reporter_dir)}
    if not by_frame:
        raise FileNotFoundError(f"no TIFFs for reporter {name} in {reporter_dir}")
    mean_col = reporter_columns(name)[0]
    chamber = _chamber_footprint(seg_stack)
    parts: list[pd.DataFrame] = []
    unmeasured = 0
    for stack_ix, mask_path in enumerate(mask_files):
        frame_number = _frame_number_from_name(mask_path)
        path = by_frame.get(frame_number)
        image = _load_image_safe(path) if path is not None else None
        if image is None or not np.any(image):
            unmeasured += 1
            continue
        outside = _outside_chamber_background(image, crop_roi, rotation_deg)
        tx, ty = _shift_for_frame(stab_shifts, frame_number, first_fn)
        image = _apply_shift_and_crop(
            image, tx, ty, crop_roi, rotation_deg=rotation_deg
        )
        ids, means, gap = _reporter_frame_measures(
            image, label_stack[stack_ix], seg_stack[stack_ix]
        )
        backgrounds = {
            "gap": gap,
            "outside": outside,
            "local": _reporter_local_backgrounds(
                image,
                label_stack[stack_ix],
                seg_stack[stack_ix],
                local_box_px,
                chamber,
            ),
            "band": _reporter_band_backgrounds(
                image,
                label_stack[stack_ix],
                seg_stack[stack_ix],
                band_px,
                chamber,
            ),
        }
        parts.append(
            pd.DataFrame(
                {
                    "frame": stack_ix,
                    "trackID": ids,
                    mean_col: means,
                    **{
                        reporter_background_column(name, bg): backgrounds[bg]
                        for bg in REPORTER_BACKGROUNDS
                    },
                }
            )
        )
    if not parts:
        raise ValueError(f"reporter {name}: none of {len(mask_files)} frames is usable")
    _merge_props_into_csv(pd.concat(parts, ignore_index=True), csv_file, buf=buf)
    return unmeasured


def _add_cell_props_device(
    images: np.ndarray,
    labels: np.ndarray,
    csv_file: Path,
    *,
    buf: _HeldTable | None = None,
) -> bool:
    """The device route: one job's cell properties via cuCIM on CuPy, merged in.

    Uses the backend ``_ensure_gpu_cell_props`` found; with none, returns
    ``False`` at once and logs nothing. The whole job runs on the device -- frames
    are never mixed with host-route ones. Any failure (CUDA, out of memory, cuCIM,
    the merge) logs one warning and returns ``False`` with the text untouched,
    because the merge's single write is the last step; the dispatcher then runs
    the host route for the whole job. Failures are not cached.
    """
    if _cp is None or _rp_table_gpu is None:
        return False
    try:
        measured = _regionprops_stack(
            images,
            labels,
            rp_table=_rp_table_gpu,
            asarray=_cp.asarray,
            concatenate=_cp.concatenate,
            to_host=_cp.asnumpy,
        )
        _merge_props_into_csv(measured, csv_file, buf=buf)
    except Exception as exc:  # noqa: BLE001 - besteffort
        logger.warning("GPU cell properties failed: %s", exc)
        return False
    return True


def _add_cell_props_cpu(
    images: np.ndarray,
    labels: np.ndarray,
    csv_file: Path,
    *,
    buf: _HeldTable | None = None,
) -> None:
    """Append regionprops columns to CSV via scikit-image (CPU fallback)."""
    from skimage.measure import regionprops_table as skimage_rp_table

    props_df = _regionprops_stack(
        images, labels, rp_table=skimage_rp_table, asarray=np.asarray
    )
    _merge_props_into_csv(props_df, csv_file, buf=buf)


def _add_cell_props(
    images: np.ndarray,
    labels: np.ndarray,
    csv_file: Path,
    *,
    use_gpu: bool = True,
    buf: _HeldTable | None = None,
) -> None:
    """Compute and append cell properties to the lineage CSV from in-memory stacks.

    ``_CELL_PROP_NAMES`` on the device when it is there, else on the host; then
    ``_SHAPE_PROP_NAMES`` on the host either way.
    """
    gpu_ok = use_gpu and _ensure_gpu_cell_props()
    if not (gpu_ok and _add_cell_props_device(images, labels, csv_file, buf=buf)):
        if gpu_ok:
            logger.info("GPU cell properties failed; falling back to CPU")
        _add_cell_props_cpu(images, labels, csv_file, buf=buf)
    _merge_props_into_csv(_shape_props_stack(labels), csv_file, buf=buf)


# ---------------------------------------------------------------------------
# Per-task processor
# ---------------------------------------------------------------------------


_FRAME_NUMBERING_MARKER = "absolute_1based"


def _apply_absolute_frames(
    csv_file: Path,
    output_dir: Path,
    frame_numbers: list[int],
    *,
    buf: _HeldTable | None = None,
    layout: TrackedLayout | None = None,
) -> bool:
    """Rewrite the CSV's positional ``frame`` as the absolute number, + a marker.

    Runs *after* ``_add_cell_props`` because that merges on the positional frame;
    remapping earlier would break the join. The marker is what lets a reader tell
    this file from a legacy one — they are not distinguishable by inspection,
    since a legitimate first split also starts at 0
    (the absolute-frame-numbering plan).

    On a whole-movie tracking (``layout``) the record also carries
    the layout marker and the tracked span, which is how every reader of
    ``lineage/`` knows the root holds every split's rows (`tracked_layout`).
    Returns whether the record was written: a table left positional gets none.
    """
    import pandas as pd

    df = _chain_read(csv_file, buf, index_col=0)
    if "frame" not in df.columns:
        return False
    idx = pd.to_numeric(df["frame"], errors="coerce")
    lookup = pd.Series(frame_numbers, dtype="int64")
    mapped = idx.map(lambda v: lookup.get(int(v), -1) if pd.notna(v) else -1)
    if (mapped < 0).any():
        # A positional frame with no mask behind it: leave the file positional
        # rather than write a half-mapped column, which would be worse than
        # either convention.
        logger.warning(
            "%s: %d frame(s) outside the mask stack — keeping positional "
            "numbering for this output",
            csv_file,
            int((mapped < 0).sum()),
        )
        return False
    df["frame"] = mapped.astype(int)
    for col in ("first_frame", "last_frame"):
        if col in df.columns:
            df[col] = df.groupby("trackID")["frame"].transform(
                "min" if col == "first_frame" else "max"
            )
    _chain_write(csv_file, df, buf, index=True, index_label="globalID")
    save_json_atomic(
        output_dir / LINEAGE_MANIFEST_NAME,
        {
            "schema_version": 2,
            "frame_numbering": _FRAME_NUMBERING_MARKER,
            "first_frame": int(frame_numbers[0]),
            "n_frames": len(frame_numbers),
            # Row/track counts: analysis stages are cell-bound, not image-bound, and
            # nothing upstream of lineage knows cell counts (frames under-predict by
            # the density factor). growth_radius_analysis sizes its RAM budget from
            # this; readers must tolerate its ABSENCE and fall back to file size.
            "n_rows": int(len(df)),
            "n_tracks": int(df["trackID"].nunique()) if "trackID" in df.columns else 0,
            **(
                {LAYOUT_KEY: WHOLE_MOVIE_LAYOUT, SPAN_KEY: list(layout.span)}
                if layout is not None and layout.whole_movie and layout.span
                else {}
            ),
        },
    )
    return True


def _recorded_job_extra(output_dir: Path) -> dict[str, Any]:
    """Read back a completed job's own manifest (for a skipped job's totals)."""
    try:
        data = json.loads(job_manifest_path(output_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


#: Which input list a lineage record was written over. ``1`` is the tracking
#: tables alone — every record written before 2026-09-19. ``2`` adds the
#: segmentation masks, the raw TIFFs and the confidence sidecar.
_LINEAGE_INPUT_SCHEMA = 2


def _recorded_input_schema(output_dir: Path) -> int:
    """The input schema the record here was written under; ``0`` when there is none.

    No record and an OLD record are different facts: the first must be
    fingerprinted at the current schema (there is nothing to be compatible with),
    the second compared against the inputs it was actually written over.
    """
    extra = _recorded_job_extra(output_dir)
    if not extra:
        return 0
    try:
        return int(extra.get("input_schema", 1))
    except (TypeError, ValueError):
        return 1


def _lineage_resume_args(
    config: Mapping[str, Any] | None,
    pos_name: str,
    tracking_dir: Path,
    output_dir: Path,
    *,
    seg_channel_dir: Path | None,
    tiff_channel_dir: Path | None,
    split_label: str | None,
) -> tuple[list[Path], dict[str, Any], bool]:
    """``(inputs, params, legacy)`` to compare THIS directory's record against.

    A record written under the older input schema is compared against the inputs
    it was actually written over. A fingerprint computed from a DIFFERENT input
    list is not evidence of staleness — it is absence of evidence — and treating
    it as "inputs changed" re-runs lineage for every experiment ever processed:
    measured on the 2025-05-29 experiment, 180 of 180 jobs, for a GPU stage the corpus rerun deliberately excludes. The same discipline `manifest_contradicts_disk`
    applies to an ABSENT manifest, one level down.

    What it costs is that such a record cannot answer the question the fuller
    fingerprint added — whether the masks and raw TIFFs still match the
    outputs — so every caller SAYS so rather than resuming quietly. Any rebuild writes
    schema ``_LINEAGE_INPUT_SCHEMA`` and the full check applies from then on.
    """
    recorded = _recorded_input_schema(output_dir)
    if 0 < recorded < _LINEAGE_INPUT_SCHEMA:
        return (
            _lineage_inputs(tracking_dir),
            _lineage_job_params(config, pos_name, input_schema=1),
            True,
        )
    return (
        _lineage_inputs(
            tracking_dir,
            seg_channel_dir=seg_channel_dir,
            tiff_channel_dir=tiff_channel_dir,
            split_label=split_label,
            reporter_dirs=_reporter_dirs(config, tiff_channel_dir),
        ),
        _lineage_job_params(config, pos_name, input_schema=_LINEAGE_INPUT_SCHEMA),
        False,
    )


def _lineage_job_params(
    config: Mapping[str, Any] | None,
    pos_name: str,
    *,
    input_schema: int = _LINEAGE_INPUT_SCHEMA,
) -> dict[str, Any]:
    """The non-file inputs that change what this job writes.

    The crop rect and stabilisation *rect* both alter the raw stack stored in
    ``tracking_strack.h5`` and every intensity column derived from it, so a
    change to either must invalidate the output. The rect is read from config,
    not resolved through ``_load_stab_shifts`` — that recomputes ECC on a cache
    miss, which would make the resume check cost more than the job it skips, and
    the rect is precisely what invalidates the cached shifts.
    """
    if config is None:
        return {}
    params: dict[str, Any] = {
        "lineage": dict(_section(config, "lineage")),
        "crop_roi": _crop_roi_from_config(config, pos_name),
        "stab_rect": _stab_rect_from_config(config, pos_name),
        **_rotation_record(config, pos_name),
        # What the cell-property columns are, so a table measured before the
        # outline properties reads "params changed" and is measured
        # again: every experiment's, by the user's decision (2026-12-16).
        "cell_props": [*_CELL_PROP_NAMES, *_SHAPE_PROP_NAMES],
    }
    # Omitted at schema 1, so a legacy record's hash is reproduced EXACTLY —
    # adding a key would make every pre-2026-09-19 record read "params changed".
    if input_schema > 1:
        params["input_schema"] = int(input_schema)
    # Only when on, so turning this feature into the code rewrites no other
    # experiment's record.
    reporters = reporter_channels(config)
    if reporters:
        params["reporter_channels"] = reporters
        # What the reporter columns are, so a table measured before the local
        # background, or at another box, reads "params changed" and is
        # measured again; only here, so no other experiment's record moves.
        params["reporter_backgrounds"] = {
            "backgrounds": list(REPORTER_BACKGROUNDS),
            "local_box_px": _local_box_px(_resolve_pixel_size_um(config)),
            "local_min_free_pixels": REPORTER_LOCAL_MIN_FREE_PIXELS,
            "local_footprint_share": REPORTER_LOCAL_FOOTPRINT_SHARE,
            # the footprint's rule, named so that changing it re-measures
            "local_footprint": "covered_since_first",
            "local_footprint_min_frames": _FOOTPRINT_MIN_FRAMES,
            # The band background: a table from before it lacks the
            # column and reads "params changed" here, so it is measured again.
            "band_px": _band_px(_resolve_pixel_size_um(config)),
            "band_statistic": "median",
            "band_min_free_px": REPORTER_BAND_MIN_FREE_PIXELS,
        }
    return params


def _lineage_inputs(
    tracking_dir: Path,
    *,
    seg_channel_dir: Path | None = None,
    tiff_channel_dir: Path | None = None,
    split_label: str | None = None,
    reporter_dirs: Sequence[Path] = (),
) -> list[Path]:
    """The files this job is computed from, for the resume fingerprint.

    They are the per-timepoint tracking tables, the tracking manifest, and every data
    file in the mask, raw TIFF and reporter directories.
    ``identity_confidence.json`` lies in the mask directory. Fingerprint
    the tables themselves: a re-track rewrites them under the same names. The manifest
    cannot stand in for the masks, because it records their names at tracking time.

    Directories are listed whole, not resolved through `_collect_seg_masks` or
    `_collect_raw_tiffs`. A superset can only invalidate too often, never allow a wrong
    skip. An unreadable directory adds nothing. Junk and temporary files are left out.

    The listing costs one stat per file. `run()` therefore decides in the worker;
    `preview_resume` pays the cost on the driver.
    """
    inputs = sorted(tracking_dir.glob("tracking_table_time*.csv"))
    inputs.append(tracking_dir.parent / TRACKING_MANIFEST_NAME)
    for directory in [
        *_lineage_input_dirs(seg_channel_dir, tiff_channel_dir, split_label),
        *[d for d in reporter_dirs if d.is_dir()],
    ]:
        # An unreadable directory degrades to "no inputs from here" — the same
        # safe direction as above.
        with contextlib.suppress(OSError):
            # Not junk or a writer's temp: Finder must not re-run a stage.
            inputs += [p for p in directory.iterdir() if is_real_data_file(p)]
    return inputs


def _lineage_source_dirs(
    config: Mapping[str, Any], pos_name: str, channel: str
) -> tuple[Path, Path]:
    """``(seg_channel_dir, tiff_channel_dir)`` for one job, the way ``run()`` builds them.

    One door, because `verify_lineage_outputs` and `preview_resume` must fingerprint
    the SAME files the worker does; re-spelling the two roots in three places is how
    they would come apart.
    """
    source_dir = Path(source_directory(config))
    return (
        source_dir / SEGMENTATION_DIR_NAME / pos_name / channel,
        # The non-fluorescent strain's images are Phase's.
        image_folder(
            _tiff_root(config, source_dir) / source_position(config, pos_name), channel
        ),
    )


def _lineage_geometry_refusal(config: Mapping[str, Any], pos_name: str) -> str | None:
    """Why lineage refuses ``pos_name``'s crop/stab geometry, else ``None``.

    [INV-06] at use: lineage applies the image's turn, crop and stabilisation to
    every raw frame it measures, so a position the geometry door refuses (a turn
    with no crop among them, whose empty corners would be read as mirrored image)
    is refused here, by name, as in the stages that cut the masks.
    One door for the job, `verify_lineage_outputs` and `preview_resume`
    ([INV-11]); the frame is the raw one the rects were drawn on, read lazily.
    """
    tiff_root = _tiff_root(config, Path(source_directory(config)))
    return crop_stab_geometry_refusal(
        config,
        pos_name,
        frame_shape=lambda: _position_frame_shape(
            tiff_root, source_position(config, pos_name)
        ),
    ) or raw_tiffs_refusal(
        config,
        pos_name,
        tiff_root,
        [*_resolve_channels(config), *reporter_channels(config)],
    )


def _own_geometry_refusal(config: Mapping[str, Any], pos_name: str) -> str | None:
    """The door's refusal of ``pos_name``'s OWN recorded geometry, else ``None``.

    The door asked with every other position's entry left out and no frame to
    measure: so only what this job's record fingerprints (its turn, crop and
    stabilisation rect) can refuse it. A chamber refused because a SIBLING's
    crop now overlaps it, or a rect refused against a frame re-exported since,
    was not built under the refusal, and gives ``None`` here.
    """
    section = dict(_section(config, "crop_stabilisation"))
    positions = section.get("positions") or {}
    section["positions"] = {
        name: entry for name, entry in positions.items() if str(name) == str(pos_name)
    }
    return crop_stab_geometry_refusal(
        {**config, "crop_stabilisation": section}, pos_name
    )


def _disown_refused_outputs(
    config: Mapping[str, Any], pos_name: str, output_dir: Path
) -> tuple[list[str], list[str]]:
    """Remove the job's ``lineage/`` folder while its position's geometry is refused.

    Later stages would otherwise keep reading a table built under geometry the stage
    refuses. The whole folder goes: lineage's table and stacks, and what
    later stages derived from them in place. The tracking tables, masks and TIFFs lie
    outside it and stay.

    The folder goes whatever settings its record holds (user, 2026-12-09).
    Only the position's own turn, crop and stabilisation rect count
    (`_own_geometry_refusal`), never a sibling chamber's crop or the frame's size.

    A folder without lineage's own record (``_job.json``, stage ``lineage``) is kept.
    Under ``--test`` the caller passes the `Verifications/` folder, never the real one.

    Returns ``(removed, survived)``, relative to ``output_dir`` and read back from disk
    after the removal.
    """
    if _recorded_job_extra(output_dir).get("stage") != "lineage":
        return [], []
    if _own_geometry_refusal(config, pos_name) is None:
        return [], []
    files = sorted(path for path in output_dir.rglob("*") if path.is_file())
    shutil.rmtree(output_dir, ignore_errors=True)
    removed = [str(p.relative_to(output_dir)) for p in files if not p.exists()]
    survived = [str(p.relative_to(output_dir)) for p in files if p.exists()]
    logger.warning(
        "%s: lineage outputs of a position whose crop/stab geometry is refused "
        "removed from %s: %s",
        pos_name,
        output_dir,
        ", ".join(removed) or "none",
    )
    if survived:
        logger.warning(
            "%s: could not remove from %s: %s",
            pos_name,
            output_dir,
            ", ".join(survived),
        )
    return removed, survived


def _lineage_input_dirs(
    seg_channel_dir: Path | None,
    tiff_channel_dir: Path | None,
    split_label: str | None,
) -> list[Path]:
    """The directories whose CONTENTS one lineage job reads.

    Both spellings of the mask directory are included when the job is split:
    segmentation is not split-aware, so `_collect_seg_masks` searches
    `<channel>/<split>/` when it exists and `<channel>/` otherwise, and the
    confidence sidecar follows the same rule. Listing both covers whichever one
    the job will actually take, including a split directory that appears later.
    """
    dirs: list[Path] = []
    if seg_channel_dir is not None:
        dirs.append(seg_channel_dir)
        if split_label:
            dirs.append(seg_channel_dir / split_label)
    if tiff_channel_dir is not None:
        dirs.append(tiff_channel_dir)
    return [d for d in dirs if d.is_dir()]


def _process_lineage_task(
    *,
    pos_name: str,
    channel: str,
    tracking_dir: Path,
    split_label: str | None,
    seg_channel_dir: Path,
    tiff_channel_dir: Path,
    output_dir: Path,
    skip_cell_props: bool,
    max_frames: int | None,
    progress_callback: ProgressCallback | None,
    config: Mapping[str, Any] | None = None,
    use_gpu: bool = True,
) -> dict[str, Any]:
    split_tag = split_label or "(root)"

    # [INV-06] at use, BEFORE the resume check: a table an earlier run built
    # under geometry refused now (a turn with no crop) must not
    # resume as done.
    refusal = (
        _lineage_geometry_refusal(config, pos_name) if config is not None else None
    )
    if refusal is not None:
        # What an earlier run built for this position is disowned, whichever
        # geometry it was built under, or every later stage keeps reading its
        # intensities.
        removed, survived = _disown_refused_outputs(config or {}, pos_name, output_dir)
        error = (
            refusal
            + (
                f"; the lineage outputs an earlier run built for it were removed "
                f"({len(removed)} file(s) in {output_dir})"
                if removed
                else ""
            )
            + (
                f"; these could not be removed and a later stage may still read "
                f"them: {', '.join(survived)}"
                if survived
                else ""
            )
        )
        return {
            "ok": False,
            "pos": pos_name,
            "channel": channel,
            "split": split_label,
            "error": error,
            "removed_outputs": removed,
            "outputs_not_removed": survived,
        }

    # Resume ([INV-21]): a manifest INSIDE this job's lineage/ directory, validated
    # against disk, this stage's params and a fingerprint of the tracking tables;
    # written last, so a mid-write kill re-runs. Checked in the WORKER: stat-ing
    # every table over SMB on the driver is minutes of serial time.
    job_inputs, job_params, legacy_record = _lineage_resume_args(
        config,
        pos_name,
        tracking_dir,
        output_dir,
        seg_channel_dir=seg_channel_dir,
        tiff_channel_dir=tiff_channel_dir,
        split_label=split_label,
    )
    # owns_dir=False: `lineage/` is SHARED with growth_analysis (its CSV + sidecar),
    # so a whole-directory count would never resume on a real experiment while every
    # fixture passes. Check instead that every recorded output is still present.
    decision = job_is_complete(
        output_dir,
        inputs=job_inputs,
        params=job_params,
        check_inputs=True,
        owns_dir=False,
        force=force_recompute(config or {}),
    )
    log_resume_decision(f"{pos_name}/{channel}/{split_tag}", decision)
    if decision.complete:
        recorded = _recorded_job_extra(output_dir)
        note = (
            " (record predates the mask/TIFF fingerprint — re-run with --force "
            "to validate against them)"
            if legacy_record
            else ""
        )
        _emit(
            progress_callback,
            f"{pos_name}/{channel}/{split_tag}: already built, skipping{note}",
        )
        return {
            "ok": True,
            "skipped": True,
            "pos": pos_name,
            "channel": channel,
            "split": split_label,
            # Reported from the manifest rather than as 0, so a resumed run's
            # totals still describe the data on disk instead of understating it.
            "n_frames": int(recorded.get("n_frames", 0) or 0),
            "n_tracks": int(recorded.get("n_tracks", 0) or 0),
            "output_dir": str(output_dir),
            "resume_reason": decision.reason,
        }
    # A previous run's manifest must not survive this one: if THIS attempt is
    # killed part-way the stale record would describe a mixture of two runs.
    job_manifest_path(output_dir).unlink(missing_ok=True)

    _emit(
        progress_callback, f"{pos_name}/{channel}/{split_tag}: reading tracking tables"
    )

    lineage_dicts, n_frames = _read_lineage_dicts_from_tables(
        tracking_dir, max_frames=max_frames
    )
    if n_frames == 0:
        return {"ok": False, "error": f"No tracking tables in {tracking_dir}"}

    effective_n = min(n_frames, max_frames) if max_frames else n_frames

    _emit(
        progress_callback,
        f"{pos_name}/{channel}/{split_tag}: loading segmentation masks",
    )
    # Masks are selected from the flat Segmentation_masks/ dir via the tracking
    # manifest (files_processed), NOT by frame-index truncation — otherwise a group
    # that does not start at the first mask mis-registers against its tracking
    # tables and every track collapses to a single frame. That holds for the ROOT
    # group as much as a named split: the tracked frames need not start at the first
    # mask (`tracking.frame_range` is retired). First-N
    # survives only as the legacy fallback for a tracking run that wrote no
    # manifest, which tracked every mask from the first.
    expected_names = _manifest_mask_names(tracking_dir)
    allowed_names = set(expected_names) if expected_names is not None else None
    # The channel's one tracking over the declared split span: its
    # record names the masks it tracked, and nothing else may stand in for them.
    layout = (
        tracked_layout(tracking_dir.parent, of="tracking")
        if split_label is None
        else None
    )
    whole_movie = layout is not None and layout.whole_movie
    if whole_movie and expected_names is None:
        return {
            "ok": False,
            "error": (
                "the whole-movie tracking record lists no tracked masks (tracking "
                "unfinished or interrupted); re-run tracking"
            ),
        }
    mask_files = _collect_seg_masks(
        seg_channel_dir,
        split_label,
        allowed_names=allowed_names,
    )
    if expected_names is None:
        refusal = _first_n_fallback_refusal(config, pos_name, split_label, mask_files)
        if refusal is not None:
            return {"ok": False, "error": refusal}
    if expected_names is not None:
        # Every tracked timepoint needs ITS mask. A missing one cannot be skipped:
        # the tables name labels per timepoint, so compacting the stack pairs every
        # later table with the wrong frame. Refuse before writing.
        wanted = expected_names[:effective_n]
        present = {p.name for p in mask_files}
        missing = [n for n in wanted if n not in present]
        if missing:
            return {
                "ok": False,
                "error": (
                    f"{len(missing)} tracked mask(s) missing on disk "
                    f"(frames {', '.join(str(_frame_number_from_name(Path(n))) for n in missing)})"
                    " — cannot align masks with the tracking tables"
                ),
            }
        by_name = {p.name: p for p in mask_files}
        mask_files = [by_name[n] for n in wanted]
    else:
        mask_files = mask_files[:effective_n]
    if not mask_files:
        logger.warning(
            "No segmentation masks for %s/%s/%s — images in HDF5 will be zero",
            pos_name,
            channel,
            split_tag,
        )

    try:
        seg_stack = (
            _load_seg_stack(mask_files)
            if mask_files
            else np.zeros((effective_n, 1, 1), dtype=np.int32)
        )
    except _UnalignedFramesError as exc:
        return {
            "ok": False,
            "error": f"{exc} — cannot align masks with the tracking tables",
        }

    _emit(progress_callback, f"{pos_name}/{channel}/{split_tag}: loading raw TIFFs")
    tiff_root = tiff_channel_dir.parent.parent
    crop_roi = _crop_roi_from_config(config, pos_name) if config is not None else None
    # A hand-edited angle that is no angle was refused by name above.
    rotation = _rotation_from_config(config, pos_name)
    stab_shifts = (
        _load_stab_shifts(config, pos_name, tiff_root) if config is not None else None
    )
    # shifts[0] aligns to the first frame of the channel's full Tiff listing
    # (the ECC reference); _load_raw_slots keys each raw frame's shift on its
    # absolute frame number via _shift_for_frame, so a split / sub-range export
    # indexes correctly regardless of where it starts.
    first_fn = _first_listed_frame(tiff_channel_dir)
    raw_files: list[Path | None]
    if mask_files:
        # Use mask stems to find the exact TIFFs for this group's frames, one slot
        # per mask (None where the raw file is absent).
        raw_files = _collect_raw_tiffs_by_stems(tiff_channel_dir, mask_files)
    else:
        raw_files = list(_collect_raw_tiffs(tiff_channel_dir, effective_n))
    raw_images, raw_invalid = _load_raw_slots(
        raw_files,
        crop_roi,
        stab_shifts,
        effective_n,
        first_fn=first_fn,
        rotation_deg=rotation,
    )
    # The masks were cut from the crop as it was at segmentation; a crop redrawn
    # since then gives frames of another size, which the cell properties would
    # meet as an opaque shape error. Refuse the job by name.
    if mask_files and raw_images.ndim == 3 and raw_images.shape[0]:
        refusal = crop_mask_shape_refusal(raw_images.shape[1:], seg_stack.shape[1:])
        if refusal:
            return {"ok": False, "error": refusal}

    # Align raw_images frame count to seg_stack. With masks the raw stack is
    # slot-aligned already, so this only pads the TAIL of the legacy no-mask path
    # (fewer raw files than tracked frames) — and those padded slots are invalid.
    n_seg = seg_stack.shape[0]
    n_raw = raw_images.shape[0]
    if n_raw < n_seg and n_raw > 0:
        seg_h, seg_w = seg_stack.shape[1], seg_stack.shape[2]
        pad = np.zeros((n_seg - n_raw, seg_h, seg_w), dtype=np.float32)
        raw_images = np.concatenate([raw_images, pad])
        raw_invalid = sorted(set(raw_invalid) | set(range(n_raw, n_seg)))
    elif n_raw > n_seg:
        raw_images = raw_images[:n_seg]
        raw_invalid = [i for i in raw_invalid if i < n_seg]
    raw_invalid_frames = [
        _frame_number_from_name(mask_files[i]) if i < len(mask_files) else i
        for i in raw_invalid
    ]
    # Loops the microscope did not take this channel on (a mixed-cadence export
    # whose identity segmentation carried) are not lost images.
    skipped_loops = not_acquired_frames(
        tiff_channel_dir.parent.parent,
        tiff_channel_dir.parent.name,
        tiff_channel_dir.name,
    )
    lost_frames = [f for f in raw_invalid_frames if f not in skipped_loops]
    n_not_acquired = len(raw_invalid_frames) - len(lost_frames)
    if n_not_acquired:
        logger.info(
            "%s/%s/%s: %d frame(s) have no %s image (loops it was not acquired on; "
            "the strain was carried along Phase) — intensity left empty there",
            pos_name,
            channel,
            split_tag,
            len(raw_invalid_frames) - len(lost_frames),
            channel,
        )
    if lost_frames and n_raw > 0:
        logger.warning(
            "%s/%s/%s: no readable raw image for %d frame(s) %s — kept as blank "
            "slots, intensity left empty",
            pos_name,
            channel,
            split_tag,
            len(lost_frames),
            lost_frames,
        )

    _emit(
        progress_callback, f"{pos_name}/{channel}/{split_tag}: building lineage (DFS)"
    )
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        track_df = _assign_tracks_dfs(lineage_dicts, seg_stack, effective_n)

    _emit(progress_callback, f"{pos_name}/{channel}/{split_tag}: relabelling masks")
    label_stack = _relabel_stack_by_track(seg_stack, track_df)

    # Absolute (1-based) frame number per stack index, straight off the mask
    # filenames the stack was built from. Only when the tracking tables and the
    # mask stack agree on length — a mismatch means the two are not aligned, and
    # writing a mapping we cannot stand behind is worse than staying positional.
    frame_numbers: list[int] | None = None
    if mask_files and len(mask_files) == label_stack.shape[0]:
        frame_numbers = [_frame_number_from_name(p) for p in mask_files]
        if sorted(frame_numbers) != frame_numbers or len(set(frame_numbers)) != len(
            frame_numbers
        ):
            logger.warning(
                "%s/%s/%s: mask frame numbers are not strictly increasing — "
                "keeping positional numbering",
                pos_name,
                channel,
                split_tag,
            )
            frame_numbers = None
    elif mask_files:
        logger.warning(
            "%s/%s/%s: %d mask(s) but a %d-frame stack — keeping positional numbering",
            pos_name,
            channel,
            split_tag,
            len(mask_files),
            label_stack.shape[0],
        )

    _emit(progress_callback, f"{pos_name}/{channel}/{split_tag}: writing HDF5 + CSV")
    _write_hdf5_files(
        output_dir,
        raw_images,
        label_stack,
        seg_stack,
        np.asarray(frame_numbers, dtype=np.int32) if frame_numbers else None,
    )
    # The table is post-processed in memory and written ONCE (see _HeldTable).
    output_dir.mkdir(parents=True, exist_ok=True)
    # lineage-door-exempt: the writer spells what it writes
    csv_file = output_dir / RAW_LINEAGE_CSV_NAME
    csv_buf = _HeldTable(_table_csv_text(track_df, index=True, index_label="globalID"))

    if not skip_cell_props:
        _emit(
            progress_callback,
            f"{pos_name}/{channel}/{split_tag}: computing cell properties",
        )
        # Feed the resident stacks (same float32 images / int32 labels just
        # written to tracking_strack.h5) rather than re-reading that HDF5
        # frame-by-frame over SMB — the lineage stage's dominant cost.
        # Not best-effort: a table with no area fails every later stage, so a
        # failure here fails the job (no manifest, retried on the next run). The
        # device route's own failure already falls back to the CPU inside.
        _add_cell_props(raw_images, label_stack, csv_file, use_gpu=use_gpu, buf=csv_buf)
        if raw_invalid and raw_images.shape[0]:
            # A blank slot's intensity is not a measurement of that cell.
            _blank_intensity(csv_file, raw_invalid, buf=csv_buf)

    # Like the props above, not best-effort: these columns are why the experiment
    # was run this way, so a failure fails the job. BEFORE _apply_absolute_frames,
    # for the props' reason: `frame` is still the stack index.
    for reporter_dir in _reporter_dirs(config, tiff_channel_dir):
        _emit(
            progress_callback,
            f"{pos_name}/{channel}/{split_tag}: measuring {reporter_dir.name}",
        )
        unmeasured = _add_reporter_columns(
            csv_file,
            reporter_dir,
            mask_files=mask_files,
            label_stack=label_stack,
            seg_stack=seg_stack,
            crop_roi=crop_roi,
            stab_shifts=stab_shifts,
            first_fn=first_fn,
            rotation_deg=rotation,
            local_box_px=_local_box_px(_resolve_pixel_size_um(config or {})),
            band_px=_band_px(_resolve_pixel_size_um(config or {})),
            buf=csv_buf,
        )
        # Loops the microscope did not take the reporter on (a mixed-cadence
        # export) are said as such, not as frames without signal.
        skipped_loops = not_acquired_frames(
            reporter_dir.parent.parent, reporter_dir.parent.name, reporter_dir.name
        )
        n_skipped = sum(
            1 for m in mask_files if _frame_number_from_name(m) in skipped_loops
        )
        if n_skipped:
            logger.info(
                "%s/%s/%s: %s was not acquired on %d of %d frame(s) (mixed cadence); "
                "their cells read NaN",
                pos_name,
                channel,
                split_tag,
                reporter_dir.name,
                n_skipped,
                len(mask_files),
            )
        if unmeasured - n_skipped > 0:
            logger.warning(
                "%s/%s/%s: %s has no signal on %d of %d frame(s); their cells read NaN",
                pos_name,
                channel,
                split_tag,
                reporter_dir.name,
                unmeasured - n_skipped,
                len(mask_files),
            )

    # BEFORE the absolute conversion: the sidecar lookup is keyed by the stack
    # index of each mask, which is the CSV's positional frame only until
    # _apply_absolute_frames rewrites it.
    if _carries_identity_confidence(channel, config) and mask_files:
        _add_identity_confidence(
            csv_file,
            _confidence_sidecar_dir(seg_channel_dir, split_label),
            mask_files,
            buf=csv_buf,
            red_only=partial(_is_red_only_position, channel, pos_name, config),
        )

    # The images' own steps, when tracking followed them: division validation looks
    # for a moving mother's daughters where she went.
    _add_pack_steps(csv_file, tracking_dir, effective_n, buf=csv_buf)

    # Last, so the props merge and the confidence join above still see the
    # positional frame.
    marked = bool(frame_numbers) and _apply_absolute_frames(
        csv_file,
        output_dir,
        frame_numbers or [],
        buf=csv_buf,
        layout=layout,
    )
    if whole_movie and not marked:
        # Unmarked, the root would read as the stale unsplit run to every reader,
        # and positional frames cannot be cut into splits.
        return {
            "ok": False,
            "error": (
                "the whole-movie lineage table could not be given absolute frame "
                "numbers (masks and tracking tables disagree); re-run tracking"
            ),
        }

    save_text_atomic(csv_file, csv_buf.text)
    n_tracks = int(track_df["trackID"].nunique()) if not track_df.empty else 0

    # LAST, and atomically. Read back off disk, not predicted (lineage_manifest.json
    # is conditional — a predicted list would name a legitimately-absent file and
    # never resume), filtered to this stage's own names so growth_analysis's outputs
    # in the same directory are not adopted and their deletion forces no rebuild.
    written = sorted(
        q
        for q in output_dir.iterdir()
        # lineage-door-exempt: the record of what this stage wrote
        if q.is_file() and q.name in _LINEAGE_OUTPUT_NAMES
    )
    record_inputs = (
        job_inputs
        if not legacy_record
        else _lineage_inputs(
            tracking_dir,
            seg_channel_dir=seg_channel_dir,
            tiff_channel_dir=tiff_channel_dir,
            split_label=split_label,
        )
    )
    record_params = (
        job_params if not legacy_record else _lineage_job_params(config, pos_name)
    )
    write_job_manifest(
        output_dir,
        stage="lineage",
        job=f"{pos_name}/{channel}/{split_tag}",
        outputs=written,
        # Always the CURRENT schema's inputs and params, never the ones the
        # comparison used: a legacy record is compared narrowly for
        # compatibility, but what replaces it must describe the full list or the
        # next run reads its own fresh record as a mismatch.
        inputs=record_inputs,
        params=record_params,
        extra={
            # Which input list this fingerprint was computed over, so a later run
            # compares a record against the inputs it was actually written from
            # (see `_lineage_resume_args`).
            "input_schema": _LINEAGE_INPUT_SCHEMA,
            "position": pos_name,
            "channel": channel,
            "split": split_label,
            "n_frames": effective_n,
            "n_tracks": n_tracks,
            # Frames kept as blank slots for want of a raw image;
            # loops the channel was not acquired on are counted apart.
            "raw_invalid_frames": lost_frames,
            **({"raw_not_acquired": n_not_acquired} if n_not_acquired else {}),
        },
    )

    gc.collect()

    _emit(
        progress_callback,
        f"{pos_name}/{channel}/{split_tag}: done — {n_tracks} tracks, {effective_n} frames",
    )
    return {
        "ok": True,
        "pos": pos_name,
        "channel": channel,
        "split": split_label,
        "n_frames": effective_n,
        "n_tracks": n_tracks,
        "raw_invalid_frames": lost_frames,
        "raw_not_acquired": n_not_acquired,
        "output_dir": str(output_dir),
        "resume_reason": decision.reason,
    }


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

# pos, ch, tracking_dir, split_label, seg_dir, tiff_dir, out_dir
_LineageJob = tuple[str, str, Path, "str | None", Path, Path, Path]


def _run_lineage_job(
    job: _LineageJob,
    *,
    skip_cell_props: bool,
    max_frames: int | None,
    config: Mapping[str, Any],
    plan: GpuExecutionPlan | None = None,
) -> dict[str, Any]:
    """Single-arg adapter so ``run_jobs_parallel`` can drive ``_process_lineage_task``.

    Module-level (picklable by reference) for the process backend; pure (no
    shared state) and pyplot-free. ``progress_callback`` is ``None`` inside the
    worker (it can't cross a process boundary); ``_emit`` falls back to logging.
    The GPU cell-props path relies on the module-level ``_cp``; a spawned worker
    sets it up itself (below) before capping its share of the card.
    """
    (
        pos_name,
        channel,
        tracking_dir,
        split_label,
        seg_channel_dir,
        tiff_channel_dir,
        output_dir,
    ) = job
    if plan is not None and plan.on_gpu and _ensure_gpu_cell_props():
        # A spawned worker has no `_cp`: initialise CuPy/cuCIM here, then cap this
        # worker's VRAM and CPU threads ([INV-14]/[INV-17]) before any kernel runs.
        _apply_worker_caps(plan)
    return _process_lineage_task(
        pos_name=pos_name,
        channel=channel,
        tracking_dir=tracking_dir,
        split_label=split_label,
        seg_channel_dir=seg_channel_dir,
        tiff_channel_dir=tiff_channel_dir,
        output_dir=output_dir,
        skip_cell_props=skip_cell_props,
        max_frames=max_frames,
        progress_callback=None,
        config=config,
        # The driver's plan decides the device: a CPU plan never tries CUDA here,
        # where each worker used to fail once on a device-less box.
        use_gpu=plan.on_gpu if plan is not None else True,
    )


def _resolve_lineage_scope(
    config: Mapping[str, Any], *, test: bool
) -> tuple[list[tuple[str, str, Path, str | None, Path]], list[str]]:
    """``(jobs, unresolved)`` of `_resolve_lineage_scope_full`, without the left-out folders."""
    jobs, unresolved, _stale, _superseded = _resolve_lineage_scope_full(
        config, test=test
    )
    return jobs, unresolved


def _skip_cell_props(config: Mapping[str, Any]) -> bool:
    """``lineage.skip_cell_props``, through `config_switch`.

    A quoted ``"false"`` raises `ValueError` naming the key, where `bool()` built
    every table without its area and centroid. `_resolve_lineage_scope_full`
    resolves it too, so verify and the preview refuse what the run refuses.
    """
    return config_switch(
        config,
        "lineage.skip_cell_props",
        default=bool(_LINEAGE_DEFAULTS["skip_cell_props"]),
    )


def _resolve_lineage_scope_full(
    config: Mapping[str, Any], *, test: bool
) -> tuple[
    list[tuple[str, str, Path, str | None, Path]], list[str], list[str], list[str]
]:
    """The jobs run and verify share, and what is left out ([INV-11]).

    Returns ``(jobs, unresolved, stale, superseded)``. A job is
    ``(pos, channel, tracking_dir, split_label, lineage_output_dir)``. Channels are
    found on disk when none is configured. Test mode keeps the first split, under
    ``Verifications/``.

    * ``unresolved``: each requested position or channel with no job, and why. A channel
      that does not apply there and a test-mode reduction are not losses.
    * ``stale``: tracking folders of no declared split, the pre-split root included, and a folder an older tracking wrote without the split's ``+``. With nothing else on disk the channel is also unresolved.
    * ``superseded``: per-split folders beside a whole-movie tracking. Its
      root is the channel's one job, unresolved when tracked over another span than the
      splits declare.

    Raises ``ValueError`` when two splits would share a folder, or `_skip_cell_props`
    refuses.
    """
    _skip_cell_props(config)
    split_ranges = _resolve_split_ranges(config)
    declared = [name for name, _s, _e in split_ranges]
    signed_declared = any("+" in name for name in declared)
    source_dir = Path(source_directory(config))
    tracking_root = source_dir / TRACKING_DIR_NAME
    pos_names = _test_reduce_positions(_resolve_positions(config), test=test)
    channels = _resolve_channels(config, "lineage")
    # A channel tracking skipped as not applicable here (never acquired at a
    # monoculture position, or declared absent by the sheet) is not a loss: the
    # same door tracking uses, so the two stages cannot disagree.
    # A declared-two-strain position whose images are gone is NOT in this set and
    # stays a loss below.
    _jobs, not_applicable, _lost = resolve_channel_scope(
        config, list(pos_names), list(channels)
    )
    skip_channels = set(not_applicable)

    jobs: list[tuple[str, str, Path, str | None, Path]] = []
    unresolved: list[str] = []
    stale: list[str] = []
    superseded: list[str] = []
    for pos_name in pos_names:
        channel_list = [c for c in channels if f"{pos_name}/{c}" not in skip_channels]
        if channels and not channel_list:
            # Every configured channel is not applicable here: nothing to build,
            # and nothing lost.
            continue
        if not channel_list:
            pos_tracking = tracking_root / pos_name
            channel_list = tracking_channel_names(pos_tracking)
        if not channel_list:
            # Nothing to auto-discover either: the position has no tracking tree.
            unresolved.append(f"{pos_name}: no tracking output")
            continue
        for channel in channel_list:
            channel_output = tracking_root / pos_name / channel
            if not channel_output.is_dir():
                unresolved.append(f"{pos_name}/{channel}: no tracking directory")
                continue
            tracking_dirs = _discover_tracking_dirs(channel_output)
            if not tracking_dirs:
                unresolved.append(f"{pos_name}/{channel}: no tracking output dir")
                continue
            tracked = tracked_layout(channel_output, of="tracking")
            whole_movie = tracked.whole_movie
            if whole_movie:
                # Tracked once over the declared split span: the root is the
                # channel's one job, and a split folder beside it is an earlier
                # per-split tracking it superseded.
                superseded.extend(
                    f"{pos_name}/{channel}/{split_label}"
                    for _d, split_label in tracking_dirs
                    if split_label is not None
                )
                tracking_dirs = [
                    (d, split_label)
                    for d, split_label in tracking_dirs
                    if split_label is None
                ]
                if not tracking_dirs:
                    unresolved.append(
                        f"{pos_name}/{channel}: the tracking record names a "
                        "whole-movie tracking, and its tracking_output/ is gone; "
                        "re-run tracking"
                    )
                    continue
                # Tracked over another span than the splits declare now (a split
                # added outside it, or none declared): a table built from it would
                # lack frames a split asks for.
                declared_span = tracked_span(
                    split_ranges,
                    _resolve_frame_range_for_position(config, pos_name),
                )
                if tracked.span != declared_span:
                    first, last = tracked.span or (0, 0)
                    wanted = (
                        "no split is declared now"
                        if declared_span is None
                        else "the declared splits span frames "
                        f"{declared_span[0]}-{declared_span[1]}"
                    )
                    unresolved.append(
                        f"{pos_name}/{channel}: tracked over frames {first}-{last}, "
                        f"and {wanted}; re-run tracking"
                    )
                    continue
            # A folder a declared split owns by name, whose tracking manifest
            # records the `+` split an older tracking wrote into it (`CA/`
            # recording `+CA` while `CA` is declared too): the rule tracking
            # refuses on. No manifest is read unless a split holds
            # a `+`.
            misspelt = {
                old.lower()
                for old, _new in (
                    split_folders_spelt_without_sign(channel_output, declared)
                    if signed_declared and not whole_movie
                    else []
                )
            }

            def is_stale(
                split_label: str | None, misspelt: set[str] = misspelt
            ) -> bool:
                return undeclared_split_folder(split_label, declared) or (
                    split_label is not None and split_label.lower() in misspelt
                )

            # Filtered BEFORE test mode keeps the first: that is the root when
            # there is one, and a stale root is not this experiment's split.
            # A whole-movie root reached here alone, and is not stale.
            left_out = (
                []
                if whole_movie
                else [
                    split_label or STALE_ROOT_FOLDER_LABEL
                    for _d, split_label in tracking_dirs
                    if is_stale(split_label)
                ]
            )
            if left_out:
                stale.extend(f"{pos_name}/{channel}/{f}" for f in left_out)
                tracking_dirs = [
                    (d, split_label)
                    for d, split_label in tracking_dirs
                    if not is_stale(split_label)
                ]
                if not tracking_dirs:
                    unresolved.append(
                        f"{pos_name}/{channel}: only tracking output of splits "
                        "splits.split_ranges does not declare "
                        f"({', '.join(left_out)}); re-run tracking, or rename "
                        "a folder written without a split's '+'"
                    )
                    continue
            if test:
                tracking_dirs = tracking_dirs[:1]
            for tracking_dir, split_label in tracking_dirs:
                # Test mode caps the stack at 5 frames, and lineage writes a `_job.json`
                # a later real run could honour — so test outputs must never land on
                # the real ones. Redirected in the shared resolver ([INV-11]).
                lineage_base = (
                    channel_output / split_label
                    if split_label is not None
                    else channel_output
                )
                if test:
                    lineage_base = lineage_base / VERIFICATIONS_DIR_NAME
                jobs.append(
                    (
                        pos_name,
                        channel,
                        tracking_dir,
                        split_label,
                        # lineage-door-exempt: the folder this stage writes into
                        lineage_base / LINEAGE_DIR_NAME,
                    )
                )
    return jobs, unresolved, stale, superseded


def _warn_folders_spelt_without_sign(
    config: Mapping[str, Any], stale: Sequence[str]
) -> None:
    """Log the rename of each stale folder that is a ``+`` split's old spelling.

    The line the analyses' discovery door logs, per ``PosNN/<Channel>``
    (`warn_split_folder_without_sign`). Called from `run` once, not from the
    resolver, which verification asks again.

    Args:
        config: The experiment config; its declared splits and source
            directory are read.
        stale: `_resolve_lineage_scope_full`'s stale folders, as
            ``PosNN/<Channel>/<folder>``.
    """
    declared = [name for name, _s, _e in _resolve_split_ranges(config)]
    if not any("+" in name for name in declared):
        return
    tracking_root = Path(source_directory(config)) / TRACKING_DIR_NAME
    for entry in stale:
        where, _sep, folder = entry.rpartition("/")
        for old, new in split_folders_spelt_without_sign(
            tracking_root / where, declared
        ):
            if old.lower() == folder.lower():
                signed = next(
                    (n for n in declared if tracking_split_dir_name(n) == new), new
                )
                warn_split_folder_without_sign(folder, signed, where=where)


def _resolve_lineage_jobs(
    config: Mapping[str, Any], *, test: bool
) -> list[tuple[str, str, Path, str | None, Path]]:
    """The jobs alone, for callers with nothing to say about the losses."""
    return _resolve_lineage_scope(config, test=test)[0]


def run(
    config: Mapping[str, Any],
    *,
    test: bool = False,
    progress_callback: ProgressCallback | None = None,
) -> StageResult:
    """Build cell lineages from STRACK tracking tables and write MIDAP-style output.

    Reads `Tracking/PosNN/<Channel>/[<split>/]tracking_output/tracking_table_timeN.csv`,
    the masks and the TIFFs (with crop and stabilisation applied). Writes to the
    `lineage/` folder beside `tracking_output/`.

    A channel tracked once over the whole movie is built once, into the channel's root
    `lineage/`. Split folders that an earlier run left beside it are named in
    `details["superseded_split_folders"]` and not built. A tracking over another span
    than the splits now declare is reported as a loss: run tracking again.

    While `splits.split_ranges` declares splits, the folder of an undeclared split and
    the root's unsplit `tracking_output/` are an earlier run's. They are named in
    `details["stale_split_folders"]` and not built. So is a folder that an
    older tracking wrote for a `+` split without the sign (`CA/` for `+CA`); the log
    gives its new name.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`);
            `paths.source_directory`, the position selection, lineage's channel
            selection, the `lineage` section, the TIFF root and the sample sheet are
            read.
        test: Test mode (`--test`): the highest-numbered position, each channel's first
            tracking output and at most 5 frames, under
            `[<split>/]Verifications/lineage/`. Positions without tracking are not
            losses.
        progress_callback: Called with each progress message (one string) on the driver;
            `None` sends them to the log at INFO instead.
    """
    src_str = source_directory(config)
    if not src_str:
        return StageResult("lineage", 1, "source_directory not set in config")
    source_dir = Path(src_str)

    positions = _resolve_positions(config)
    if not positions:
        return StageResult(
            "lineage", 1, "No positions configured (positions.selected is empty)"
        )

    channels = _resolve_channels(config, "lineage")

    refusal = reporter_export_refusal(config, _tiff_root(config, source_dir))
    if refusal is not None:
        return StageResult("lineage", 1, f"Cannot measure reporters: {refusal}")

    try:
        skip_cell_props = _skip_cell_props(config)
    except ValueError as exc:
        return StageResult("lineage", 1, str(exc))

    tracking_root = source_dir / TRACKING_DIR_NAME

    if not tracking_root.is_dir():
        return StageResult(
            "lineage", 1, f"Tracking directory not found: {tracking_root}"
        )

    pos_names = _test_reduce_positions(
        positions, test=test
    )  # [INV-11] shared run/verify scope
    max_frames: int | None = TEST_RUN_FRAMES if test else None

    _emit(
        progress_callback,
        f"Lineage: {len(pos_names)} position(s), {len(channels) or '(all)'} channel(s)",
    )

    results: list[dict[str, Any]] = []
    failures: list[str] = []

    # Flatten pos × channel × split into an independent job list via the shared
    # resolver, so run and verify agree on scope ([INV-11]).
    jobs: list[_LineageJob] = []
    try:
        resolved, unresolved, stale_folders, superseded_folders = (
            _resolve_lineage_scope_full(config, test=test)
        )
    except ValueError as exc:
        return StageResult("lineage", 1, str(exc))
    # Folders of splits the config no longer declares (a renamed split, the
    # pre-split root): named, never built.
    stale_note = (
        f" Not built: {len(stale_folders)} tracking folder(s) of splits "
        "splits.split_ranges does not declare. Delete them or re-run tracking; "
        "rename one that lost its '+' (friendchip status lists them): "
        f"{'; '.join(stale_folders)}."
        if stale_folders
        else ""
    )
    if stale_note:
        _emit(progress_callback, stale_note.strip())
        _warn_folders_spelt_without_sign(config, stale_folders)
    # Per-split folders beside a whole-movie tracking: superseded by it, never
    # built; renaming or re-tracking them would not bring them back.
    superseded_note = (
        f" Not built: {len(superseded_folders)} per-split tracking folder(s) "
        "superseded by their channel's whole-movie tracking (an earlier run's; "
        f"delete them): {'; '.join(superseded_folders)}."
        if superseded_folders
        else ""
    )
    if superseded_note:
        _emit(progress_callback, superseded_note.strip())
    stale_note += superseded_note
    # Report the losses, not just the survivors (per-item counters). A requested
    # position with no tracking output used to be dropped with a bare `continue`,
    # so half a selection could succeed at rc=0; it was then named
    # only in the verification. Now the message and
    # `details.requested_without_job` name every one, untruncated. Test mode
    # reduces by request, so it is exempt. Not `report_positions_without_data`:
    # that compares whole positions, and a lost channel at a position whose other
    # channel built is a loss too.
    requested_without_job = [] if test else list(unresolved)
    if requested_without_job:
        warning = (
            f"WARNING: {len(requested_without_job)} requested position/channel(s) "
            "produced no lineage job (run tracking for them, or narrow "
            f"positions.selected): {'; '.join(requested_without_job)}"
        )
        if progress_callback is not None:
            progress_callback(warning)
        logger.warning(
            "Lineage: %d requested position/channel(s) produced no job — %s. "
            "Run tracking for them, or narrow positions.selected.",
            len(requested_without_job),
            "; ".join(requested_without_job[:8]),
        )
    for pos_name, channel, tracking_dir, split_label, output_dir in resolved:
        seg_channel_dir, tiff_channel_dir = _lineage_source_dirs(
            config, pos_name, channel
        )
        jobs.append(
            (
                pos_name,
                channel,
                tracking_dir,
                split_label,
                seg_channel_dir,
                tiff_channel_dir,
                output_dir,
            )
        )

    # Probe, size and cap through the shared planner ([INV-14/16/17/18]). An importable
    # CuPy is not a usable device: probe one (kernel + cuFFT) before planning GPU work.
    # Label the mode from the plan, which may still fall back to the CPU on the
    # allocation. A spawned worker initialises CuPy/cuCIM itself
    # (`_run_lineage_job`). The CPU path must ask for the configured backend (`None`):
    # the planner's default is a thread pool, and this work holds the GIL.
    gpu_active = (
        not skip_cell_props
        and _ensure_gpu_cell_props()
        and gpu_fft_module() is not None
    )
    plan = _plan_gpu_execution(
        config,
        on_gpu=gpu_active,
        n_jobs=len(jobs),
        positions=sorted({j[0] for j in jobs}),
        budget=LINEAGE_BUDGET,
        cpu_fallback_cap=4,
        cpu_fallback_backend=None,
    )
    # Both lines reach the stage log as well as the callback.
    start_lines = []
    if not skip_cell_props:
        start_lines.append(f"Cell properties mode: {'GPU' if plan.on_gpu else 'CPU'}")
    start_lines.append(
        f"Lineage dispatch: backend={plan.backend or 'native'}, "
        f"{f'GPU×{plan.cap}' if plan.on_gpu else f'{plan.cap} worker(s)'}"
    )
    for line in start_lines:
        logger.info(line)
        if progress_callback:
            progress_callback(line)

    # Collected on the main thread (run_jobs_parallel calls on_result there), so
    # the failure label can come from the job tuple — the worker's early-return
    # result dicts don't always carry pos/channel/split.
    # Each built (or resumed) job's table, by position: the reporter background
    # check reads them after the dispatch.
    built_tables: dict[str, list[Path]] = {}

    def _collect(job: _LineageJob, result: dict[str, Any]) -> None:
        results.append(result)
        if result.get("ok"):
            built_tables.setdefault(job[0], []).append(lineage_files(job[6]).raw_csv)
        # The resume decision is made in the worker, and worker log records do
        # not reach the stage log — measured on the 2026-08-04 experiment,
        # where a fully-resumed run said "10 already complete" and could not say
        # why for any one of them. Report it from the driver, where _emit works.
        reason = result.get("resume_reason")
        if reason:
            verb = "skipped" if result.get("skipped") else "rebuilt"
            _emit(
                progress_callback,
                f"  {job[0]}/{job[1]}/{job[3] or '(root)'}: {verb} — {reason}",
            )
        if not result.get("ok"):
            split_tag = job[3] or "(root)"
            # A geometry refusal names its position itself ("<pos>: ..."): the
            # line names it once, beside its channel and split.
            error = without_position_prefix(str(result.get("error", "unknown")), job[0])
            failures.append(f"{job[0]}/{job[1]}/{split_tag}: {error}")

    _, exec_failures = run_jobs_parallel(
        jobs,
        partial(
            _run_lineage_job,
            skip_cell_props=skip_cell_props,
            max_frames=max_frames,
            config=config,
            plan=plan,
        ),
        config=config,
        backend=plan.backend,
        num_gpus=plan.num_gpus,
        cap=plan.cap,
        ram_per_job_bytes=plan.ram_per_job_bytes,
        on_result=_collect,
        progress_callback=progress_callback,
        # _collect already retains every result in `results`; letting the helper
        # keep a second copy doubled the driver's peak for the pipeline's largest
        # per-job payloads. The list here is the one the caller reads.
        accumulate_results=False,
    )
    for job, exc in exec_failures:
        pos_name, channel, split_label = job[0], job[1], job[3]
        split_tag = split_label or "(root)"
        msg = f"{pos_name}/{channel}/{split_tag}: {exc}"
        logger.error("Lineage failed: %s", msg, exc_info=exc)
        failures.append(msg)
        results.append(
            {
                "ok": False,
                "pos": pos_name,
                "channel": channel,
                "split": split_label,
                "error": str(exc),
            }
        )

    gc.collect()

    ok_count = sum(1 for r in results if r.get("ok"))
    fail_count = len(results) - ok_count
    total_tracks = sum(r.get("n_tracks", 0) for r in results if r.get("ok"))
    total_frames = sum(r.get("n_frames", 0) for r in results if r.get("ok"))
    resumed = sum(1 for r in results if r.get("skipped"))
    resumed_note = f" ({resumed} already complete, skipped)" if resumed else ""

    # Report the losses, not just the survivors: a job that built with blank raw
    # slots is ok, but its intensity is missing on those frames.
    raw_gaps = {
        f"{r.get('pos')}/{r.get('channel')}/{r.get('split') or '(root)'}": r[
            "raw_invalid_frames"
        ]
        for r in results
        if r.get("ok") and r.get("raw_invalid_frames")
    }
    raw_gap_note = (
        " Raw image missing/unreadable (blank slot, no intensity): "
        + "; ".join(f"{k} frames {v}" for k, v in raw_gaps.items())
        if raw_gaps
        else ""
    )
    # Loops a mixed-cadence channel was not acquired on: no loss.
    not_acquired = {
        f"{r.get('pos')}/{r.get('channel')}/{r.get('split') or '(root)'}": r[
            "raw_not_acquired"
        ]
        for r in results
        if r.get("ok") and r.get("raw_not_acquired")
    }
    if not_acquired:
        raw_gap_note += (
            " Fluorescence not acquired on every loop (strain carried along Phase, "
            "no intensity there): "
            + "; ".join(f"{k} {v} frame(s)" for k, v in not_acquired.items())
            + "."
        )

    # A field-wide glow in a reporter channel: advisory, named.
    reporters = reporter_channels(config)
    earlier_tables, earlier_left_out = (
        _earlier_reporter_tables(config, built_tables, test=test)
        if reporters
        else ({}, [])
    )
    glow_raised, glow_check = (
        _raised_outside_backgrounds(
            built_tables,
            reporters,
            earlier=earlier_tables,
            first_frames=TEST_RUN_FRAMES if test else None,
        )
        if reporters
        else ([], {})
    )
    glow_window = GLOW_WINDOW_TEST_RUN if test else GLOW_WINDOW_WHOLE_MOVIE
    for info in glow_check.values():
        info["earlier_tables_left_out"] = earlier_left_out
        info["compared_window"] = glow_window
    for item in earlier_left_out:
        logger.info("Lineage: reporter background check leaves out %s", item)
    for reporter, info in glow_check.items():
        if "not_assessed" in info:
            logger.info(
                "Lineage: reporter %s background check not run: %s",
                reporter,
                info["not_assessed"],
            )
    for r in glow_raised:
        logger.warning(
            "Lineage: %s %s outside-chamber background %.0f is %.0f over the "
            "experiment's floor %.0f, more than the typical cell signal %.0f "
            "(x%g). The field glows, so this position's reporter readout is not "
            "usable: list it in acquisition.reporter_excluded_positions",
            r["position"],
            r["reporter"],
            r["outside_background"],
            r["excess"],
            r["floor"],
            r["typical_signal"],
            REPORTER_GLOW_SIGNAL_MULTIPLE,
        )
    glow_note = (
        " Reporter background raised (outside the chamber, over the experiment's "
        "floor by more than the typical cell signal): "
        + "; ".join(
            f"{r['position']} {r['reporter']} {r['outside_background']:.0f} vs "
            f"{r['floor']:.0f} (+{r['excess']:.0f} > {r['typical_signal']:.0f})"
            for r in glow_raised
        )
        + (f", compared over the {GLOW_WINDOW_TEST_RUN}" if test else "")
        + "."
        if glow_raised
        else ""
    )
    raw_gap_note += glow_note

    no_job_note = (
        f" {len(requested_without_job)} requested position/channel(s) produced no "
        f"job: {'; '.join(requested_without_job)}."
        if requested_without_job
        else ""
    )
    if failures:
        msg = f"Lineage finished with {fail_count} failure(s): " + "; ".join(failures)
        msg += raw_gap_note + no_job_note + stale_note
        rc = 1
    else:
        msg = (
            f"Lineage complete: {ok_count} task(s), "
            f"{total_tracks} unique tracks across {total_frames} frames"
            f"{resumed_note}.{raw_gap_note}{no_job_note}{stale_note}"
        )
        rc = 0

    verification = verify_lineage_outputs(config, test=test)
    _emit(progress_callback, msg)
    return StageResult(
        "lineage",
        rc,
        msg,
        {
            "tasks_ok": ok_count,
            "tasks_failed": fail_count,
            "tasks_resumed": resumed,
            # Reporting only ([INV-21]): a run that resumed every task changed
            # nothing a consumer reads.
            "outputs_changed": resumed < len(results),
            "total_tracks": total_tracks,
            "total_frames": total_frames,
            "raw_invalid_frames": raw_gaps,
            # Every requested position/channel that resolved to no job, with the
            # reason ([] under --test, which narrows by request).
            "requested_without_job": requested_without_job,
            # Tracking folders of undeclared splits, and the pre-split root once
            # splits are declared, as PosNN/<Channel>/<folder>.
            "stale_split_folders": stale_folders,
            "superseded_split_folders": superseded_folders,
            # Positions whose outside-chamber reporter background sits over the
            # experiment's floor by more than the typical cell signal, and per
            # reporter what the check used or why it did not run.
            "reporter_background_raised": glow_raised,
            "reporter_background_check": glow_check,
            "results": results,
            "verification": verification,
        },
    )


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------


def preview_resume(config: Mapping[str, Any], *, test: bool = False) -> ResumePreview:
    """How many lineage jobs a re-run would SKIP, and how many it would redo.

    Read by ``friendchip plan``. Jobs come from
    ``_resolve_lineage_jobs`` — the same resolver ``run()`` and
    ``verify_lineage_outputs`` share ([INV-11]) — and the verdict from the same
    ``job_is_complete`` call ``_process_lineage_task`` makes, ``owns_dir=False`` included.
    That flag is not incidental: ``lineage/`` is SHARED with ``growth_analysis``,
    so a whole-directory count reads 6 files against a manifest of 4 and refuses
    to resume on every real experiment while every fixture passes.

    **This is the expensive preview**, and deliberately so. ``run()`` makes this
    decision in the WORKER precisely because ``_lineage_inputs`` stats every
    tracking table, and 120 jobs of that over SMB is minutes of serial driver
    time. Asking here pays that on the driver, once, because the alternative —
    a cheaper approximation — is the preview that disagrees with the run.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`); the same
            keys `run()` reads, plus `--force`.
        test: Preview the test-mode run (the highest-numbered position, the first split
            of each channel, under `[<split>/]Verifications/lineage/`) instead of the
            full one.
    """
    if not source_directory(config):
        return ResumePreview("lineage", note="source_directory is not set")
    try:
        jobs = _resolve_lineage_jobs(config, test=test)
    except ValueError as exc:
        return ResumePreview("lineage", note=str(exc))
    if not jobs:
        return ResumePreview(
            "lineage", note="no tracking output to build lineage from yet"
        )

    skip = redo = legacy = 0
    reasons: list[str] = []
    for pos_name, channel, tracking_dir, split, output_dir in jobs:
        # The run refuses it before its resume check: never a skip.
        refusal = _lineage_geometry_refusal(config, pos_name)
        if refusal is not None:
            redo += 1
            if len(reasons) < _PREVIEW_REASON_SAMPLE:
                reasons.append(
                    f"{pos_name}/{channel}/{split or 'root'}: refused: "
                    f"{without_position_prefix(refusal, pos_name)}"
                )
            continue
        seg_channel_dir, tiff_channel_dir = _lineage_source_dirs(
            config, pos_name, channel
        )
        inputs, params, legacy_record = _lineage_resume_args(
            config,
            pos_name,
            tracking_dir,
            output_dir,
            seg_channel_dir=seg_channel_dir,
            tiff_channel_dir=tiff_channel_dir,
            split_label=split,
        )
        decision = job_is_complete(
            output_dir,
            inputs=inputs,
            params=params,
            check_inputs=True,
            owns_dir=False,
            force=force_recompute(config),
        )
        if decision.complete:
            skip += 1
            legacy += 1 if legacy_record else 0
            continue
        redo += 1
        if len(reasons) < _PREVIEW_REASON_SAMPLE:
            reasons.append(f"{pos_name}/{channel}/{split or 'root'}: {decision.reason}")

    # A skip resting on a pre-2026-09-19 record is still a skip — but it rests on
    # a fingerprint that never covered the masks or the raw TIFFs, and a preview
    # that does not say so is the status record this epic is about.
    caveats = (
        (
            f"{legacy} of {skip} skip(s) rest on a record predating the "
            "mask/TIFF fingerprint; re-run with --force to validate against them",
        )
        if legacy
        else ()
    )
    return ResumePreview(
        "lineage", skip=skip, redo=redo, reasons=tuple(reasons), caveats=caveats
    )


def verify_lineage_outputs(
    config: Mapping[str, Any],
    *,
    test: bool = False,
) -> dict[str, Any]:
    """Check the lineage/ dirs run() produced, and that they are THIS run's.

    Existence alone is not a tie to this run — lineage outputs are left in place,
    so the next run's verifier is satisfied by the previous one's files. Each
    job's own `_job.json` ([INV-21]) is checked alongside: `owns_dir=False`
    because `lineage/` is SHARED — `growth_analysis` writes
    `track_output_strack_updated.csv` and its jump-gate sidecar in beside
    lineage's four files, so a whole-directory count reads 6 against a manifest of
    4. That is the same trap that made lineage un-resumable on every real
    experiment until 2026-08-10, and it is invisible to a fixture directory,
    which only ever holds what the stage under test wrote.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`); the same
            keys `run()` reads.
        test: Check what a `test=True` run writes (under
            `[<split>/]Verifications/lineage/`) instead of the full run's outputs. The
            scope is `run()`'s own ([INV-11]).
    """
    src_str = source_directory(config)
    if not src_str:
        return {"ok": False, "error": "source_directory not set"}
    source_dir = Path(src_str)

    found: list[str] = []
    missing: list[str] = []
    stale_jobs: list[str] = []
    refused: list[str] = []

    # [INV-11] Enumerate exactly the lineage output dirs run() produced, via the
    # shared resolver — same channel auto-discovery and test-mode split
    # truncation. This replaces the previous independent scan, which looped zero
    # times on an empty channel list (vacuous ok) and enumerated all splits in
    # test mode (spurious missing).
    try:
        jobs, unresolved = _resolve_lineage_scope(config, test=test)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    if not jobs:
        return {
            "ok": False,
            "found": found,
            "missing": ["no lineage jobs resolved (no tracking output to build from)"],
        }

    # [INV-11] the same losses run() names. A requested position that resolved to
    # no job at all cannot be "found", and verify used to handle only a WHOLLY
    # empty job set — a partial loss verified ok=True.
    if unresolved and not test:
        missing.extend(f"{item} (no lineage job resolved)" for item in unresolved)

    geometry: dict[str, str | None] = {}
    for _pos, _channel, _tracking_dir, _split, output_dir in jobs:
        # The position run() refuses at use ([INV-06]): whatever an
        # earlier run left in its lineage/ is not this run's.
        if _pos not in geometry:
            geometry[_pos] = _lineage_geometry_refusal(config, _pos)
        why = geometry[_pos]
        if why is not None:
            # The door names the position; the line names it once.
            refused.append(
                f"{_pos}/{_channel}/{_split or 'root'}: "
                f"{without_position_prefix(why, _pos)}"
            )
            continue
        # The SAME arguments the resume path passes ([INV-11]).
        # `manifest_contradicts_disk` compares parameters only when it is given
        # them and leaves input checking off by default, so the bare call asked a
        # strictly weaker question than `job_is_complete`: after a crop-rect
        # change or a re-track, run and preview correctly said REDO while verify
        # reported ok=True over the obsolete h5 and CSV.
        _seg_dir, _tiff_dir = _lineage_source_dirs(config, _pos, _channel)
        _inputs, _params, _legacy = _lineage_resume_args(
            config,
            _pos,
            _tracking_dir,
            output_dir,
            seg_channel_dir=_seg_dir,
            tiff_channel_dir=_tiff_dir,
            split_label=_split,
        )
        stale = manifest_contradicts_disk(
            output_dir,
            inputs=_inputs,
            params=_params,
            check_inputs=True,
            owns_dir=False,
        )
        if stale:
            stale_jobs.append(f"{_pos}/{_channel}/{_split or 'root'}: {stale}")
        _lin = lineage_files(output_dir)
        for path in (_lin.raw_csv, _lin.tracks_h5):
            try:
                key = str(path.relative_to(source_dir))
            except ValueError:
                key = str(path)
            if path.exists() and path.stat().st_size > 0:
                found.append(key)
            else:
                missing.append(key)

    return {
        "ok": not missing and not stale_jobs and not refused,
        "found": found,
        "missing": missing,
        "stale_jobs": stale_jobs,
        # Jobs of a position whose crop/stab geometry run() refuses ([INV-06]).
        "refused": refused,
    }
