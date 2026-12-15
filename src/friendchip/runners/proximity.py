"""Partner proximity per cell-frame, measured from masks and tracks alone.

The upstream half of the interface-scope design (decision 2): every
cell-frame's partner fraction and own-channel fraction at each
``growth_radius_analysis.distances_microns`` distance, computed BEFORE any growth
rate exists. Consumers select or bin cells
by it; nothing here filters anything. The measurement is the one density
implementation (`_helpers/density.py`): rint centroid, in-frame disk, own
fraction with the focal cell left out, partner fraction on the other channel.

Reads, per position × split, both channels' ``lineage/track_output_strack.csv``
(pre-gate ids — the label stack's own) and ``tracking_strack.h5`` (absolute
frame numbers through ``load_frame_index``). Writes, beside each channel's
lineage outputs::

    Tracking/PosNN/<Channel>/[<split>/]lineage/proximity_strack.csv
    Tracking/PosNN/<Channel>/[<split>/]lineage/_proximity_job.json

``proximity_strack.csv`` holds one row per row of ``track_output_strack.csv``
(``trackID``, ``frame``) and, per distance token ``<R>um``,
``partner_fraction_<R>um`` and ``own_fraction_<R>um``. NaN = not measurable (a
centroid outside the frame, or a frame either channel's stack does not hold) —
never 0.0, which is a real density. Joined from a post-gate table through
``label_stack_ids`` (``source_trackID`` where the jump gate renumbered).

The manifest records the distances, pixel size, radii and
``DENSITY_DEFINITION``, and fingerprints both channels' inputs: the geometry
travels with the values (the lesson of ``density_provenance.json``). It is a
verification record; the stage always recomputes (it is cheap beside the label
stacks it must read anyway). ``lineage/`` is shared with ``lineage`` and
``growth_analysis``, hence ``owns_dir=False`` and its own manifest name.
"""
from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from friendchip.config.adapters import source_directory
from friendchip.io.splits import (
    ROOT_SPLIT_TOKEN,
    VERIFICATIONS_DIR_NAME,
    analysis_split_run_order,
    normalize_selected_splits,
    split_label_or_none,
    split_log_phrase,
    stale_split_note,
    tracked_layout,
)
from friendchip.runners._helpers import (
    CHANNEL_SPLIT_EXCLUDES,
    DENSITY_DEFINITION,
    PROXIMITY_CSV_NAME,
    DiskSampler,
    ProgressCallback,
    _discover_tracking_positions,
    _emit,
    _resolve_distances_microns,
    _resolve_pixel_size_um,
    _resolve_positions_int,
    _resolve_split_ranges,
    _resolve_tracking_root,
    _section,
    chamber_window,
    channel_pair,
    density_fractions,
    display_position_list,
    display_position_number,
    distance_radius_px,
    distance_token,
    experiment_fluor_channels,
    frame_index_inputs,
    lineage_files,
    load_frame_index,
    manifest_contradicts_disk,
    measure_back_walls,
    neighbourhood_counts,
    own_fraction_column,
    partner_fraction_column,
    position_name,
    report_positions_without_data,
    run_jobs_parallel,
    save_csv_atomic,
    skipped_cell_props_refusal,
    split_lineage,
    test_scope_positions,
    write_job_manifest,
)
from friendchip.stages.base import StageResult

logger = logging.getLogger("friendchip.proximity")

STAGE = "proximity"
PROXIMITY_MANIFEST_NAME = "_proximity_job.json"
#: What this stage writes into each output directory (the maintainers' output-tree
#: audit reads it).
# lineage-door-exempt: the declaration of the table this stage writes
_OUTPUT_GLOBS: tuple[str, ...] = (PROXIMITY_CSV_NAME,)
#: Fixed overhead per job beyond the two label stacks (tables, per-frame arrays).
_JOB_OVERHEAD_BYTES = 256 * 2**20


@dataclass(frozen=True)
class _ProximityJob:
    """One position × split: both channels' inputs and where each result goes."""

    position: int
    split_token: str
    lineage_dirs: tuple[Path, Path]
    out_dirs: tuple[Path, Path]
    #: Pixels of the crop past the chamber's walls (`chamber_window`).
    window: tuple[int, int, int, int] = (0, 0, 0, 0)


@dataclass(frozen=True)
class _ProximityScope:
    """The one scope ``run()`` and ``verify_*`` both work from ([INV-11])."""

    tracking_root: Path | None
    pair: tuple[str, str]
    positions: list[int]
    split_order: list[str]
    jobs: list[_ProximityJob]
    distances_um: tuple[float, ...]
    pixel_size_um: float
    #: Tracking folders of splits ``splits.split_ranges`` no longer declares, and
    #: the pre-split root once splits are declared: named, not measured.
    stale_split_folders: tuple[str, ...] = ()
    #: Positions whose two channels are tracked in different layouts (one over the
    #: whole movie, one per split): named, not measured.
    mixed_layout_positions: tuple[str, ...] = ()

    @property
    def radii_px(self) -> tuple[float, ...]:
        return tuple(distance_radius_px(d, self.pixel_size_um) for d in self.distances_um)

    def params(self, job: _ProximityJob) -> dict[str, Any]:
        """Everything that moves a value in *job*'s tables. The chamber's window
        is named only where it clips, so a table measured before the walls were
        read still matches while its chamber has no measured margin."""
        params: dict[str, Any] = {
            "distances_um": list(self.distances_um),
            "pixel_size_um": self.pixel_size_um,
            "radii_px": list(self.radii_px),
            "density_definition": DENSITY_DEFINITION,
        }
        if any(job.window):
            params["chamber_window"] = list(job.window)
        return params


def _job_inputs(job: _ProximityJob) -> list[Path]:
    """Both channels' table + label stack (+ frame-index sidecars): the partner's
    mask moves this channel's partner fraction as surely as its own table does."""
    paths: list[Path] = []
    for lineage_dir in job.lineage_dirs:
        lin = lineage_files(lineage_dir)
        paths.append(lin.raw_csv)
        paths.extend(frame_index_inputs(lin.tracks_h5))
    return paths


def _job_lineage_dirs(scope: _ProximityScope) -> list[Path]:
    """Every lineage directory the scope's jobs read, both channels."""
    return [d for job in scope.jobs for d in job.lineage_dirs]


def _has_inputs(lineage_dir: Path) -> bool:
    lin = lineage_files(lineage_dir)
    return lin.raw_csv.is_file() and lin.tracks_h5.is_file()


def _lineage_dir(pos_dir: Path, channel: str, token: str) -> Path | None:
    """The split's ON-DISK lineage directory, through the lineage-output door
    (`split_lineage`), which matches the folder tracking named by the typed label.

    Never ``split_output_dir``: that builds an OUTPUT path from the sanitised
    token (``starveddrug``), which names the real ``starvedDrug/`` only on a
    case-insensitive share. On a local copy it silently skipped the split.
    """
    lin = split_lineage(pos_dir, channel, token, log=logger)
    return None if lin is None else lin.lineage_dir


def _resolve_jobs(
    config: Mapping[str, Any], *, test: bool = False, measure: bool = False
) -> _ProximityScope:
    """Configured positions × the splits growth_analysis will read, both channels.

    Splits come from ``growth_analysis.selected_splits``: the proximity table is
    read against that stage's windows, so it is measured for exactly those
    splits. Without a selection they are the ones growth_analysis fits: the
    folders on disk, less those of splits ``splits.split_ranges`` does not
    declare (``stale_split_folders``). A position × split missing
    either channel's lineage outputs (a channel the sheet declares absent there,
    or lineage not yet run) is not a job; a position with no job under ANY split
    is named by ``run()``. Raises ``ValueError`` on a split declaration two
    folders would share.

    Each job carries its chamber's window (`chamber_window`, read from the
    walls' record). *measure* (``run()``'s real path only, never ``--test`` or
    the verifier) first measures the walls where no current record exists.
    """
    source_dir = Path(source_directory(config) or ".")
    tracking_root = _resolve_tracking_root(source_dir)
    pair = channel_pair(config)
    distances = tuple(_resolve_distances_microns(_section(config, "growth_radius_analysis")))
    pixel_size_um = _resolve_pixel_size_um(config)
    if tracking_root is None:
        return _ProximityScope(None, pair, [], [], [], distances, pixel_size_um)

    requested = _resolve_positions_int(config)
    discovered = _discover_tracking_positions(tracking_root, requested or None, config=config)
    discovered = test_scope_positions(discovered, test=test)
    positions = [number for number, _ in discovered]
    selected = normalize_selected_splits(
        _section(config, "growth_analysis").get("selected_splits"),
        key="growth_analysis.selected_splits",
    ) or None
    # No root fallback here: with splits declared, an empty order means every
    # folder on disk is stale, and the root is one of them.
    split_order, stale = analysis_split_run_order(
        tracking_root,
        declared=[name for name, _s, _e in _resolve_split_ranges(config)],
        selected_splits=selected,
        positions=positions or None,
        channels=pair,
        excludes=CHANNEL_SPLIT_EXCLUDES,
    )

    if measure:
        measure_back_walls(config, [position_name(n) for n in positions])
    jobs: list[_ProximityJob] = []
    mixed: list[str] = []
    for number, pos_dir in discovered:
        window = chamber_window(config, position_name(number))
        # A position tracked over the whole movie is measured once, at its root
        # lineage/, whatever its splits: the table is keyed by the
        # lineage stage's ids, which every split's cut keeps.
        whole = [tracked_layout(pos_dir / channel).whole_movie for channel in pair]
        if any(whole) and not all(whole):
            mixed.append(pos_dir.name)
            continue
        for token in [ROOT_SPLIT_TOKEN] if all(whole) else split_order:
            dir_a, dir_b = (_lineage_dir(pos_dir, channel, token) for channel in pair)
            if dir_a is None or dir_b is None:
                continue
            if not (_has_inputs(dir_a) and _has_inputs(dir_b)):
                continue
            # [INV-24] a --test run never replaces a real table.
            out_a, out_b = (
                (d / VERIFICATIONS_DIR_NAME if test else d) for d in (dir_a, dir_b)
            )
            jobs.append(_ProximityJob(
                number, token, (dir_a, dir_b), (out_a, out_b), window
            ))
    return _ProximityScope(
        tracking_root, pair, positions, split_order, jobs, distances, pixel_size_um,
        tuple(stale), tuple(mixed),
    )


def _load_labels(h5_path: Path) -> np.ndarray:
    import h5py

    with h5py.File(h5_path, "r") as fh:
        return np.asarray(fh["labels"])


def _read_cells(csv_path: Path) -> pd.DataFrame:
    df = pd.read_csv(csv_path, usecols=["trackID", "frame", "x", "y"])
    df = df.dropna(subset=["trackID", "frame"])
    df["trackID"] = df["trackID"].astype(np.int64)
    df["frame"] = df["frame"].astype(np.int64)
    return df


def measure_pair(
    cells: tuple[pd.DataFrame, pd.DataFrame],
    labels: tuple[np.ndarray, np.ndarray],
    frame_indices: tuple[Any, Any],
    distances_um: Sequence[float],
    pixel_size_um: float,
    window: tuple[int, int, int, int] = (0, 0, 0, 0),
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Each channel's proximity table: one row per input cell-frame, keyed by
    (`trackID`, `frame`) and sorted by frame then trackID.

    A row is measured when BOTH stacks hold its frame; otherwise every fraction
    is NaN. Pure: no I/O, so the stage worker and the tests share it.

    Args:
        cells: The two channels' lineage rows (`trackID`, `frame`, `x`, `y`, centroids
            in px), one table per channel in the pair's order. Each output has one
            row per input row, keyed by `trackID` and `frame`, but sorted by frame
            then trackID rather than kept in input order.
        labels: The two channels' label stacks (frames x height x width), in the same
            order.
        frame_indices: Each stack's `FrameIndex`, mapping an absolute frame number to
            its stack index.
        distances_um: The distances to measure at, in µm; one partner and one own
            fraction column each.
        pixel_size_um: The image's pixel size in µm/px, which turns each distance into a
            disk radius in px.
        window: Pixels of the crop past the chamber's walls, ``(top, bottom,
            left, right)``, which every disk leaves out (`chamber_window`); all
            0 is the whole frame.
    """
    radii = [distance_radius_px(d, pixel_size_um) for d in distances_um]
    sampler = DiskSampler(radii)
    outs: list[dict[str, np.ndarray]] = []
    for side in (0, 1):
        n = len(cells[side])
        cols: dict[str, np.ndarray] = {}
        for d in distances_um:
            cols[partner_fraction_column(d)] = np.full(n, np.nan)
            cols[own_fraction_column(d)] = np.full(n, np.nan)
        outs.append(cols)

    positions_by_frame: list[dict[int, np.ndarray]] = []
    for c in cells:
        frame_values = c["frame"].to_numpy(dtype=np.int64)
        if frame_values.size == 0:
            positions_by_frame.append({})
            continue
        order = np.argsort(frame_values, kind="stable")
        uniq, starts = np.unique(frame_values[order], return_index=True)
        positions_by_frame.append({
            int(f): rows
            for f, rows in zip(uniq, np.split(order, starts[1:]), strict=True)
        })
    frames = sorted(set(positions_by_frame[0]) | set(positions_by_frame[1]))
    for frame in frames:
        planes = [frame_indices[s].to_index(frame) for s in (0, 1)]
        if not all(0 <= planes[s] < len(labels[s]) for s in (0, 1)):
            continue
        masks = [labels[s][planes[s]] for s in (0, 1)]
        handles = [sampler.frame(m, window=window) for m in masks]
        for side in (0, 1):
            rows = positions_by_frame[side].get(frame)
            if rows is None or rows.size == 0:
                continue
            sub = cells[side].iloc[rows]
            counts = neighbourhood_counts(
                masks[side], handles[side], handles[1 - side],
                sub["trackID"].to_numpy(dtype=np.int64),
                sub["x"].to_numpy(dtype=float), sub["y"].to_numpy(dtype=float),
                radii,
            )
            for d, r in zip(distances_um, radii, strict=True):
                own, partner = density_fractions(counts, r)
                outs[side][partner_fraction_column(d)][rows] = partner
                outs[side][own_fraction_column(d)][rows] = own

    tables = []
    for side in (0, 1):
        df = cells[side][["trackID", "frame"]].reset_index(drop=True).copy()
        for name, values in outs[side].items():
            df[name] = values
        tables.append(df.sort_values(["frame", "trackID"], kind="stable"))
    return tables[0], tables[1]


def _measure_job(
    job: _ProximityJob,
    *,
    pair: tuple[str, str],
    distances_um: tuple[float, ...],
    pixel_size_um: float,
    scope_params: Any,
) -> dict[str, Any]:
    """Worker: measure one position × split and write both channels' tables.

    Idempotent — each job owns its two output files, written atomically, and
    the manifest is written last.
    """
    a, b = (lineage_files(d) for d in job.lineage_dirs)
    tables = measure_pair(
        (_read_cells(a.raw_csv), _read_cells(b.raw_csv)),
        (_load_labels(a.tracks_h5), _load_labels(b.tracks_h5)),
        (load_frame_index(a.tracks_h5), load_frame_index(b.tracks_h5)),
        distances_um,
        pixel_size_um,
        job.window,
    )
    params = scope_params(job)
    inputs = _job_inputs(job)
    rows: dict[str, int] = {}
    unmeasured: dict[str, int] = {}
    for channel, table, out_dir in zip(pair, tables, job.out_dirs, strict=True):
        out_dir.mkdir(parents=True, exist_ok=True)
        # lineage-door-exempt: the writer spells the table it writes
        out = out_dir / PROXIMITY_CSV_NAME
        save_csv_atomic(out, table, index=False)
        n_nan = (
            int(table[partner_fraction_column(distances_um[0])].isna().sum())
            if distances_um else 0
        )
        write_job_manifest(
            out_dir,
            stage=STAGE,
            job=f"{position_name(job.position)}/{channel}/{split_label_or_none(job.split_token) or 'root'}",
            outputs=[out],
            inputs=inputs,
            params=params,
            # The geometry travels with the values in READABLE form: `params` is
            # only hashed, and a reader must be able to tell which R and µm/px
            # the columns mean without recomputing one.
            extra={
                "measured_under": params,
                "channel": channel,
                "n_rows": int(len(table)),
                "n_unmeasured": n_nan,
            },
            name=PROXIMITY_MANIFEST_NAME,
        )
        rows[channel] = int(len(table))
        unmeasured[channel] = n_nan
    return {"rows": rows, "unmeasured": unmeasured}


def _ram_per_job(jobs: Sequence[_ProximityJob]) -> int:
    """The largest job's two label stacks (int32) plus a fixed overhead."""
    import h5py

    worst = 0
    for job in jobs:
        total = 0
        for d in job.lineage_dirs:
            try:
                with h5py.File(lineage_files(d).tracks_h5, "r") as fh:
                    ds = fh["labels"]
                    total += int(np.prod(ds.shape)) * ds.dtype.itemsize
            except (OSError, KeyError):
                continue
        worst = max(worst, total)
    return worst + _JOB_OVERHEAD_BYTES


def run(
    config: Mapping[str, Any],
    *,
    test: bool = False,
    progress_callback: ProgressCallback | None = None,
) -> StageResult:
    """Measure partner and own fractions per cell-frame at every configured distance.

    Without `growth_analysis.selected_splits`, while `splits.split_ranges` declares
    splits, a lineage folder of a split it does not declare (a renamed split) and
    the unsplit root (from before splits were added) are named in the message and
    `details["stale_split_folders"]`, not measured.

    A position tracked once over the declared split span (both channels'
    whole-movie layout) is measured once, into its root `lineage/`, for every
    split: each split's cut keeps the lineage stage's ids the table is keyed by.
    A position whose two channels are in different layouts is named in
    `details["mixed_layout_positions"]`, not measured.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`);
            `paths.source_directory`, the position selection,
            `growth_analysis.selected_splits`,
            `growth_radius_analysis.distances_microns`, the pixel size and the channel
            pair are read.
        test: Test mode (`--test`): only the highest-numbered position (every split
            there); writes each table under `lineage/Verifications/` instead of beside
            the real lineage outputs, and a position without data is not reported as a
            loss.
        progress_callback: Called with each progress message (one string) on the driver;
            `None` sends them to the log at INFO instead.
    """
    src_str = source_directory(config)
    if not src_str:
        return StageResult(STAGE, 1, "source_directory not set in config")
    source_dir = Path(src_str)

    # A declared monoculture has no partner: "does not apply", not "failed".
    channels_present = experiment_fluor_channels(source_dir, dict(config))
    if 0 < len(channels_present) < 2:
        msg = (
            "Skipped: partner proximity needs two fluorescence channels, this "
            f"experiment declares {sorted(channels_present)}"
        )
        _emit(progress_callback, msg)
        return StageResult(STAGE, 0, msg)

    try:
        scope = _resolve_jobs(config, test=test, measure=not test)
    except ValueError as exc:
        return StageResult(STAGE, 1, str(exc))
    if scope.tracking_root is None:
        return StageResult(STAGE, 1, "No tracking output found. Run tracking + lineage first.")
    stale_folders = list(scope.stale_split_folders)
    stale_note = stale_split_note(stale_folders, verb="Not measured")
    mixed = list(scope.mixed_layout_positions)
    if mixed:
        # One channel re-tracked over the whole movie, the other still per split:
        # their ids and frames do not pair.
        stale_note += (
            f" Not measured: {len(mixed)} position(s) whose two channels are tracked "
            "in different layouts (one over the whole movie, one per split); re-run "
            f"tracking and lineage for both: {', '.join(mixed)}."
        )
    if stale_note:
        _emit(progress_callback, stale_note.strip())
    if not scope.distances_um:
        # An explicit `[]` is the documented "none wanted": does not apply, not failed.
        msg = (
            "Skipped: growth_radius_analysis.distances_microns is empty, so there is "
            "no distance to measure."
        )
        _emit(progress_callback, msg)
        return StageResult(STAGE, 0, msg)
    # The centroids come off the lineage table: one built without its cell
    # properties is refused by name, before anything is written.
    refusal = skipped_cell_props_refusal(_job_lineage_dirs(scope))
    if refusal:
        return StageResult(STAGE, 1, refusal)
    if not scope.jobs:
        return StageResult(
            STAGE, 1,
            f"No position × split has lineage outputs for both {scope.pair[0]} and "
            f"{scope.pair[1]} under {scope.tracking_root}. Run lineage first."
            + stale_note,
            {"stale_split_folders": stale_folders},
        )

    tokens = ", ".join(distance_token(d) for d in scope.distances_um)
    _emit(
        progress_callback,
        f"Proximity: {len(scope.jobs)} position×split job(s), distances {tokens} "
        f"at {scope.pixel_size_um} µm/px ({DENSITY_DEFINITION})",
    )
    worker = partial(
        _measure_job,
        pair=scope.pair,
        distances_um=scope.distances_um,
        pixel_size_um=scope.pixel_size_um,
        scope_params=scope.params,
    )
    done: dict[tuple[int, str], dict[str, Any]] = {}

    def _on_result(job: _ProximityJob, res: dict[str, Any]) -> None:
        done[(job.position, job.split_token)] = res
        _emit(
            progress_callback,
            f"{display_position_number(config, job.position)}, "
            f"{split_log_phrase(job.split_token)}: "
            + ", ".join(f"{ch} {n} rows" for ch, n in res["rows"].items()),
        )

    _results, failures = run_jobs_parallel(
        scope.jobs,
        worker,
        config=config,
        ram_per_job_bytes=_ram_per_job(scope.jobs),
        on_result=_on_result,
        progress_callback=progress_callback,
        dashboard_title="Proximity",
    )
    failed = []
    for job, exc in failures:
        where = split_label_or_none(job.split_token) or "root"
        logger.error(
            "Proximity job %s/%s failed: %s",
            display_position_number(config, job.position), where, exc,
        )
        failed.append(f"{position_name(job.position)}/{where}")

    produced = sorted({pos for pos, _split in done})
    missing = report_positions_without_data(
        scope.positions, produced, callback=progress_callback, config=config
    )
    if test:
        missing = []  # test mode reduces positions on purpose
    unmeasured = sum(
        sum(res["unmeasured"].values()) for res in done.values()
    )
    rows = sum(sum(res["rows"].values()) for res in done.values())
    verification = verify_proximity_outputs(config, test=test)
    msg = (
        f"Proximity: {len(done)}/{len(scope.jobs)} job(s), {rows} cell-frame rows "
        f"({unmeasured} unmeasurable at {distance_token(scope.distances_um[0])})."
    )
    if failed:
        msg += f" FAILED: {', '.join(failed)}."
    if missing:
        msg += " No data under any split: " + display_position_list(config, missing) + "."
    msg += stale_note
    _emit(progress_callback, msg)
    return StageResult(
        STAGE,
        1 if failed else 0,
        msg,
        {
            "distances_um": list(scope.distances_um),
            "pixel_size_um": scope.pixel_size_um,
            "density_definition": DENSITY_DEFINITION,
            "n_jobs": len(scope.jobs),
            "n_ok": len(done),
            "failed_jobs": failed,
            "positions_without_data": missing,
            # Tracking folders of undeclared splits, and the pre-split root once
            # splits are declared: named, not measured.
            "stale_split_folders": stale_folders,
            "mixed_layout_positions": mixed,
            "verification": verification,
            "notify_params": [["distances", tokens], ["jobs", f"{len(done)}/{len(scope.jobs)}"]],
        },
    )


def verify_proximity_outputs(
    config: Mapping[str, Any], *, test: bool = False
) -> dict[str, Any]:
    """Every job ``run()`` resolves has both tables, and their records agree with disk.

    The same scope as ``run()`` ([INV-11]). A table is tied to THIS run by its
    manifest: its inputs (both channels) and its parameters (distances, pixel
    size, density definition) must still be the ones it records.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`); the same
            keys `run()` reads.
        test: Check what a `test=True` run writes (the highest-numbered position, each
            table under `lineage/Verifications/`) instead of the full run's outputs; the
            scope is `run()`'s own ([INV-11]).
    """
    try:
        scope = _resolve_jobs(config, test=test)
    except ValueError as exc:
        return {"ok": False, "error": str(exc), "found": [], "missing": []}
    refusal = skipped_cell_props_refusal(_job_lineage_dirs(scope))
    if refusal:
        return {"ok": False, "error": refusal, "found": [], "missing": []}
    found: list[str] = []
    missing: list[str] = []
    stale: list[str] = []
    for job in scope.jobs:
        inputs = _job_inputs(job)
        for out_dir in job.out_dirs:
            table = lineage_files(out_dir).proximity_csv
            if not (table.is_file() and table.stat().st_size > 0):
                missing.append(str(table))
                continue
            found.append(str(table))
            reason = manifest_contradicts_disk(
                out_dir,
                inputs=inputs,
                params=scope.params(job),
                check_inputs=True,
                owns_dir=False,
                name=PROXIMITY_MANIFEST_NAME,
            )
            if reason:
                stale.append(f"{table}: {reason}")
    return {
        "ok": bool(found) and not missing and not stale,
        "found": found,
        "missing": missing,
        "stale_records": stale,
    }
