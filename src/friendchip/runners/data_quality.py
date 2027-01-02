"""Check the per-cell tables against the masks and images they came from.

Reads each ``lineage/`` folder's tables and ``tracking_strack.h5``, and the source TIFFs
and masks where they can be reached. Three layers:

* **L1**: value ranges, lineage links, and each growth rate recomputed from the areas.
  The segmented-cell counts are advisory.
* **L2a**: the table against the same properties recomputed from the HDF5 stack.
  **L2b**: the stack against the source TIFFs, when they can be reached.
* **L3**: tracking measures, such as track length and mass conservation, and a montage of
  tracks to look at. Advisory.

The ``trustworthy`` verdict rests on L1, L2a and L2b, and on every job having given a
result. One that did not makes it REVIEW NEEDED.

Writes ``Growth_rates_analysis/whole_chamber/data_quality/[<split>/]``. A run narrowed
by ``--positions`` writes ``data_quality_selected_positions/`` instead and leaves the
experiment's verdict as it is. The wiki page lists the files.
"""

from __future__ import annotations

import contextlib
import gzip
import itertools
import json
import logging
import math
import os
import random
import tempfile
from collections import Counter
from collections.abc import Mapping, Sequence
from functools import partial
from pathlib import Path
from typing import Any, NamedTuple, cast

import matplotlib

from friendchip.runners._helpers import position_name

matplotlib.use("Agg")
import numpy as np
import pandas as pd
from matplotlib.figure import Figure

from friendchip.config.adapters import source_directory
from friendchip.image.channels import (
    derivation_channels,
    image_folder,
    is_phase_channel,
)
from friendchip.io.discovery import is_real_data_file
from friendchip.io.frame_times import (
    FRAME_TIMES_NAME,
    frame_time_axis,
    load_frame_minutes,
)
from friendchip.io.montage_review import MONTAGE_REVIEW_RULE, REVIEW_RULE_COLUMN
from friendchip.io.scopes import (
    WHOLE_CHAMBER,
    analysis_output_dir,
    growth_data_csv,
    scope_file_suffix,
)
from friendchip.io.splits import (
    ROOT_SPLIT_TOKEN,
    TRACKING_MANIFEST_NAME,
    VERIFICATIONS_DIR_NAME,
    split_file_suffix,
    split_label_or_none,
    split_log_phrase,
    split_output_dir,
    stale_split_note,
)
from friendchip.runners._helpers import (
    ANALYSIS_DIR_NAME,
    BIOMASS_WEIGHTED_GAP_PER_HOUR,
    FILE_POSITIONS_KEY,
    LINEAGE_DIR_NAME,
    PLOT_DPI,
    PRESENCE_SMOOTHING_FRAMES,
    SEGMENTATION_DIR_NAME,
    ConfigRefusedError,
    FrameIndex,
    ProgressCallback,
    SplitLineage,
    _apply_shift_and_crop,
    _as_exported,
    _clear_stale_outputs,
    _crop_roi_from_config,
    _discover_tracking_positions,
    _emit,
    _file_positions_int,
    _first_listed_frame,
    _fit_title,
    _frame_number_from_name,
    _load_image,
    _position_frame_shape,
    _read_stab_shifts_cached,
    _resolve_channels,
    _resolve_pixel_size_um,
    _resolve_positions_int,
    _resolve_split_ranges,
    _resolve_tracking_root,
    _rotation_from_config,
    _rotation_record,
    _save_figure_atomic,
    _section,
    _shift_for_frame,
    _stab_rect_from_config,
    _stab_sidecar_path,
    _tiff_root,
    biomass_weighted_gaps,
    chamber_aliases,
    chamber_labels,
    channel_color_map,
    channel_colour,
    channel_legend,
    channel_lineages,
    crop_stab_geometry_refusal,
    display_position_list,
    display_position_names,
    display_position_number,
    disturbed_window_summaries,
    draw_switch_evidence_figure,
    draw_switch_figure,
    force_recompute,
    frame_index_inputs,
    frame_interval_min,
    growth_channels,
    item_fingerprint,
    item_is_complete,
    label_stack_ids,
    lineage_files,
    load_frame_index,
    log_declared_exclusions,
    log_reporter_exclusions,
    log_resume_decision,
    measure_timeline,
    min_cells_per_frame,
    movie_split_order,
    open_h5_frames,
    raw_tiffs_refusal,
    read_lineage_csv,
    replicate_gate,
    report_job_progress,
    reporter_channels,
    reporter_exclusions,
    resolve_expt_config,
    restore_export_contrast,
    restore_track_identity,
    run_jobs_parallel,
    save_csv_atomic,
    save_json_atomic,
    skipped_cell_props_refusal,
    sort_for_output,
    source_position,
    split_lineage,
    stale_cut_refusal,
    switch_cohort_summaries,
    switch_summary,
    unread_table_lines,
    window_planes,
    window_summaries,
    with_position_label,
)
from friendchip.runners.growth_analysis import MIN_IMAGE_NUMBER_FLOOR
from friendchip.stages.base import ResumePreview, StageResult

logger = logging.getLogger("friendchip.data_quality")

# The QC job is five sequential layers, not a frame loop, so the dashboard bar
# advances per completed layer (load → L1 → L2a → L2b → L3+montage).
_QC_STEPS = 5

# Runner-local: single use, no cross-runner duplication to centralise.
DATA_QUALITY_DIR_NAME = "data_quality"
#: Where a run ``--positions`` narrowed writes its whole tree, verdict, tables,
#: montage and ``_jobs/`` records alike, beside ``data_quality/``: the
#: experiment-wide tree, whose verdict the study readers trust, stays as the last
#: experiment run left it (user 2026-11-22).
SELECTED_POSITIONS_DIR_NAME = "data_quality_selected_positions"
MONTAGE_DIR_NAME = "data_quality_montage"

# The DECLARATION of what this runner writes into a scope directory, cleared before
# the aggregate writes. Deliberately omitted: `_jobs/` (resume records in a
# SUBdirectory — `glob` is not recursive, and clearing them makes every re-run cold)
# and `data_quality_verdict*.json` (read by `growth_database` as the canonical verdict).
_OUTPUT_GLOBS: tuple[str, ...] = (
    "data_quality_flags*.csv",
    "data_quality_invariants_summary*.csv",
    "data_quality_parity_summary*.csv",
    "data_quality_parity_l2b_summary*.csv",  # audit-exempt: needs the source Tiff/ tree (L2b re-registration)
    "data_quality_tracking_summary*.csv",
    "data_quality_suspect_tracks*.csv",
    "data_quality_montage_index*.csv",
    "data_quality_report*.csv",
    "data_quality_population_summary*.csv",  # audit-exempt: needs segmentation's identity_frames.json (L1c population)
    "data_quality_biomass_weighted_summary*.csv",
    "data_quality_parity_*.png",
    "data_quality_tracking_qc*.png",
    # The whole-movie switch figure, at the data_quality root only.
    "data_quality_medium_switch*.png",
    # Per declared switch, its curves and frames, at the same root.
    "data_quality_switch_*.png",  # audit-exempt: needs a declared switch that was tracked across
)
#: The whole-movie figures' globs, which only `_timeline_pass` writes.
_TIMELINE_GLOBS = tuple(
    g
    for g in _OUTPUT_GLOBS
    if g.startswith(("data_quality_medium_switch", "data_quality_switch_"))
)

# Channels analysed (mirrors the other growth runners' fixed co-culture pair).

# Channel sub-dirs that are not split folders (mirrors single_cell_analysis).

# Conservative per-position RAM budget (probe→size→cap): a worker loads one
# position's lineage CSV(s) + the h5 image/label stacks for the sampled frames.
_DATA_QUALITY_RAM_PER_JOB_BYTES = 2 * 2**30

_DEFAULTS: dict[str, Any] = {
    "qc_positions": 0,  # 0 = every position (the strong claim); >0 samples
    "qc_position_seed": 0,
    "parity_sample_frames": 12,
    "parity_rel_tol": 1e-3,
    "montage_n_tracks": 8,
    "min_track_frames": 5,
    "id_switch_jump_factor": 3.0,
    "area_ratio_max": 4.0,
    # Mirrors growth_analysis so the recompute matches the stored growth rate.
    "min_image_number": 5,
}

# Soft geometry tolerance: the ellipse-area identity area ≈ (π/4)·major·minor
# legitimately deviates for filaments / irregular cells, so this is a diagnostic
# flag, not a hard fail.
_ELLIPSE_REL_TOL = 0.5

# L2b (source-TIFF re-registration parity) thresholds. L2b re-derives the h5
# stacks from the on-disk source TIFFs (Tiff/ + Segmentation_masks/), re-applies
# crop/stab via the canonical _shift_for_frame, and checks they register to the
# h5 — catching the stab mis-index bug class at the data level. These are
# runner-internal QC bars (like _ELLIPSE_REL_TOL), not config keys: L2b is
# best-effort and not in verify_*, and the verdict already exposes
# parity_rel_tol for the L2a hard check.
_L2B_RAW_CORR_TOL = (
    0.95  # min Pearson r between a re-cropped raw frame and h5 image (scale-invariant)
)
_L2B_MASK_IOU_TOL = (
    0.95  # min footprint IoU between a source mask and the h5 label frame
)
_L2B_MAX_SAMPLE_FRAMES = 6  # a smaller sample than L2a (heavy per-frame TIFF reads)

#: L1 passes while the hard-rule violations, summed over every rule and job, stay
#: below this share of the cell-frame rows checked.
_L1_MAX_VIOLATION_RATE = 1e-4
#: The growth-rate recompute's tolerance (h^-1): the stored rate is rounded to two
#: decimals, so the two agree within half the last decimal plus a margin.
_GROWTH_RECOMPUTE_TOL_PER_H = 0.011
#: The flags table keeps at most this many rows per rule per position x channel;
#: the invariants summary holds the true counts.
_FLAG_ROWS_PER_RULE = 500
#: L3: a two-daughter division whose mass ratio falls outside (low, high) is a
#: suspect track.
_DIVISION_MASS_SUSPECT_BAND = (0.5, 1.6)
#: L3: the verdict's ``mass_conservation_in_band`` holds while the median mass
#: ratio lies within [low, high]. Advisory: healthy divisions here sit near 1.5.
_MASS_CONSERVATION_BAND = (0.7, 1.3)
#: A ``--test`` run QCs only this many tracked positions, the first discovered.
_TEST_MAX_POSITIONS = 2

# Column names in the lineage tables.
_COL_TRACK = "trackID"
_COL_FRAME = "frame"
_COL_AREA = "area"
_COL_X = "x"
_COL_Y = "y"
_COL_BB_MINR = "edges_min_row"
_COL_BB_MINC = "edges_min_col"
_COL_BB_MAXR = "edges_max_row"
_COL_BB_MAXC = "edges_max_col"
_COL_IMEAN = "intensity_mean"
_COL_IMIN = "intensity_min"
_COL_IMAX = "intensity_max"
_COL_MINOR = "minor_axis_length"
_COL_MAJOR = "major_axis_length"
_COL_MOTHER = "trackID_mother"
_COL_D1 = "trackID_d1"
_COL_D2 = "trackID_d2"
_COL_SPLIT = "split"
_COL_FIRST = "first_frame"
_COL_LAST = "last_frame"
_COL_GROWTH = "growth_rate_sliding_window"

# Parity columns compared between the CSV and the recomputed regionprops.
_PARITY_COLS = (_COL_AREA, _COL_X, _COL_Y, _COL_IMEAN, _COL_MINOR, _COL_MAJOR)

#: Two values this close are EQUAL, whatever their ratio. It exists for the
#: zero-reference case: dividing by the CSV value alone turned a
#: finite `0 vs 0.5` disagreement into NaN, which the verdict then dropped — so a
#: corrupted column whose authoritative reference happened to be 0 recorded a
#: positive `max_abs` and contributed no failing `max_rel` at all. The floor is
#: what keeps the fix from over-correcting in the other direction: `0 vs 1e-15`
#: is numerical noise, not a 100% error.
_PARITY_EQUAL_ATOL = 1e-9

#: The per-job L2a coverage columns carried into `data_quality_parity_summary*.csv`
#: and read back by `_build_verdict`. Declared once so the writer and the reader
#: cannot drift ([INV-21]: the record is validated against the artifact, and here
#: the verdict IS a record about the comparison).
_PARITY_COVERAGE_COLS: tuple[str, ...] = (
    "n_frames_sampled",
    "n_frames_recomputed",
    "n_frames_compared",
    "n_csv_rows_sampled",
    "n_csv_rows_comparable",
    "n_recomputed_rows",
    "n_matched",
    "n_csv_unmatched",
    "n_recomputed_unmatched",
    "n_pairs_nonfinite",
)

#: Which table L2a's authoritative side came from. The cleaned table is a
#: deliberate SUBSET (lineage drops artifact frames), so under the fallback the
#: recomputed side legitimately holds cells the CSV does not — that direction is
#: reported and never gated.
_PARITY_SOURCE_AUTH = "authoritative"
_PARITY_SOURCE_CLEANED = "cleaned_fallback"


# ---------------------------------------------------------------------------
# Job resolution (shared by run() and verify() — [INV-11])
# ---------------------------------------------------------------------------


#: Does a re-run of this stage SKIP work that is already complete? Read by
#: ``friendchip plan``. Declared, not inferred by symbol grep — that mis-classified
#: ``tracking`` and ``data_quality``. Kept honest by a
#: rule in the maintainers' test suite.
RESUMES_WORK = True

#: A crop holding two chambers: a band of columns no cell covers on
#: any frame of any channel, at least this wide, between two stretches that cells
#: do cover, each at least `CROP_CHAMBER_MIN_UM` wide. A PDMS wall holds no cells,
#: so over a whole movie it is the one interior band that stays empty. Measured
#: on a reporter experiment, 2026-11-27: the three crops spanning two
#: chambers showed bands of 20-28 um; the seven single-chamber crops none over
#: 0.3 um.
CROP_WALL_MIN_UM = 5.0
#: The narrowest occupied stretch on either side of a band `CROP_WALL_MIN_UM`
#: counts; a few cells caught in the medium channel beside a chamber do not.
CROP_CHAMBER_MIN_UM = 5.0

#: How many redo reasons ``preview_resume`` returns — a summary line, not a log.
_PREVIEW_REASON_SAMPLE = 3


def _sample_qc_positions(
    pos_entries: list[tuple[int, Path]], config: Mapping[str, Any]
) -> list[tuple[int, Path]]:
    """Reduce the positions to a seeded, repeatable sample for QC.

    Returns ``pos_entries`` unchanged when ``data_quality.qc_positions`` is 0 (the
    default: every position) or at least their number. Otherwise returns that many, in
    position order.

    A sample can answer this stage's question because the defects it looks for, such as
    a wrong stabilisation index, affect the whole pipeline. It also saves hours, because
    L2b reads each position's source TIFFs again. Sampling is uniform and not stratified
    by level: these defects have no reason to follow a factor level.

    The sample must be the same on every call. ``run()`` and ``verify_*`` have to
    resolve the same scope ([INV-11]), and a rerun has to reproduce the verdict. Change
    ``qc_position_seed`` to draw another subset.
    """
    sec = _section(config, "data_quality")
    raw_n = sec.get("qc_positions")
    n = _DEFAULTS["qc_positions"] if raw_n is None else int(raw_n)
    if n <= 0 or len(pos_entries) <= n:
        return pos_entries
    raw_seed = sec.get("qc_position_seed")
    seed = _DEFAULTS["qc_position_seed"] if raw_seed is None else int(raw_seed)
    sampled = random.Random(seed).sample(pos_entries, n)
    return sorted(sampled, key=lambda entry: entry[0])


def _qc_coverage(
    config: Mapping[str, Any],
    jobs: list[tuple[int, str, Path]],
    *,
    test: bool,
    without_result: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Describe the scope this split's verdict was computed on.

    Derived from the jobs that actually ran plus a fresh discovery count, so it
    cannot drift from the work ([INV-21]-style: the record is validated against the
    artifact, not asserted alongside it). ``positions_checked`` is the positions QC
    was asked to check; ``without_result`` (``{PosNN/Channel: reason}``) names the
    jobs that raised or found no rows, which no summary and no layer of the verdict
    includes; any one makes ``complete`` false, which fails
    ``trustworthy``. ``n_positions_available`` counts the tracked tree, never
    the selection, so a run narrowed by ``positions.selected`` reads ``sampled``;
    ``positions_selected`` names that selection, ``None`` when none is set.
    """
    lost = dict(without_result or {})
    checked = sorted({pos for pos, _ch, _d in jobs})
    n_total = 0
    src_str = source_directory(config)
    if src_str:
        tracking_root = _resolve_tracking_root(Path(src_str))
        if tracking_root is not None:
            n_total = len(
                list(_discover_tracking_positions(tracking_root, None, config=config))
            )
    return {
        "positions_checked": checked,
        "n_positions_checked": len(checked),
        "n_positions_available": n_total,
        "positions_selected": _selected_positions(config),
        "sampled": bool(n_total and len(checked) < n_total),
        "test_mode": bool(test),
        "n_jobs": len(jobs),
        "n_jobs_with_result": len(jobs) - len(lost),
        "jobs_without_result": lost,
        "complete": not lost,
    }


def _jobs_without_result(
    jobs: list[tuple[int, str, Path]],
    ok_results: list[dict[str, Any]],
    failures: list[tuple[Any, BaseException]],
) -> dict[str, str]:
    """``{PosNN/Channel: reason}`` for every job no summary includes: one that
    raised, or one whose lineage tables held no row (counted per item, never as
    ``total - failures``)."""
    raised = {
        (int(job[0]), str(job[1])): f"raised {type(exc).__name__}: {exc}"[:300]
        for job, exc in failures
    }
    answered = {(int(r.get("pos", -1)), str(r.get("channel", ""))) for r in ok_results}
    lost: dict[str, str] = {}
    for pos, channel, _d in jobs:
        key = (int(pos), str(channel))
        if key in answered:
            continue
        lost[f"{position_name(int(pos))}/{channel}"] = raised.get(
            key, "no rows in the lineage tables"
        )
    return lost


def _aggregate_coverage(
    by_split: Mapping[str, Mapping[str, Any]], *, test: bool
) -> dict[str, Any]:
    """The base verdict's ``coverage``: the per-split blocks rolled up under the
    same field names (so ``coverage.sampled`` reads the same at the base), plus
    each split's own block in ``per_split``."""
    blocks = list(by_split.values())
    checked = sorted({int(p) for b in blocks for p in b.get("positions_checked") or []})
    # One run, one selection: every split's block carries the same one.
    selected = next(
        (
            b.get("positions_selected")
            for b in blocks
            if b.get("positions_selected") is not None
        ),
        None,
    )
    return {
        "positions_checked": checked,
        "n_positions_checked": len(checked),
        "n_positions_available": max(
            (int(b.get("n_positions_available") or 0) for b in blocks), default=0
        ),
        "positions_selected": selected,
        "sampled": any(bool(b.get("sampled")) for b in blocks),
        "test_mode": bool(test),
        "n_jobs": sum(int(b.get("n_jobs") or 0) for b in blocks),
        "n_jobs_with_result": sum(
            int(b.get("n_jobs_with_result") or 0) for b in blocks
        ),
        "complete": bool(blocks) and all(bool(b.get("complete", True)) for b in blocks),
        "per_split": {k: dict(v) for k, v in by_split.items()},
    }


def _name_by_split(
    by_split: Mapping[str, Mapping[str, str]],
    limit: int = 6,
    labels: Mapping[int, str] | None = None,
) -> str:
    """``Pos03/GFP (poor), Pos04/GFP (poor) and 2 more`` for a stage message;
    ``labels`` (`chamber_labels`) shows a chamber's job ``PosNN-kk/GFP``."""
    names = [
        f"{display_position_names(job, labels)}{'' if sp == 'root' else f' ({sp})'}"
        for sp, jobs in by_split.items()
        for job in jobs
    ]
    head = ", ".join(names[:limit])
    return head + (f" and {len(names) - limit} more" if len(names) > limit else "")


def _split_order(
    config: Mapping[str, Any], tracking_root: Path
) -> tuple[list[str], list[str]]:
    """The splits QC'd, and the stale tracking folders left alone.

    One door for `run`, `verify_data_quality_outputs` and `preview_resume`
    ([INV-11]). The splits come from the tracking tree; while
    ``splits.split_ranges`` declares splits, a folder of an undeclared split (a
    renamed one) and the channel root (the unsplit run from before splits were
    added) are named as stale, not QC'd. Raises ``ValueError`` on a
    split declaration two folders would share.
    """
    return movie_split_order(config, tracking_root)


def preview_resume(config: Mapping[str, Any], *, test: bool = False) -> ResumePreview:
    """How many QC jobs a re-run would SKIP, and how many it would redo.

    Read by ``friendchip plan``. Jobs come from the shared ``_jobs_by_split``
    ([INV-11]) and the verdict from the same ``item_is_complete`` call the
    worker makes. Test mode has no record by design; reported as a note. Costly: two
    directory listings per job, serialised on the driver, hence ``plan --no-count``.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`); the same
            settings `run()` reads, so the jobs and resume fingerprints are the run's
            own.
        test: Preview a `test=True` run instead; it keeps no resume record, so the
            preview only returns a note saying it never resumes.
    """
    src_str = source_directory(config)
    if not src_str:
        return ResumePreview("data_quality", note="source_directory is not set")
    if test:
        return ResumePreview(
            "data_quality",
            note="test mode writes no resume record, so a --test run never resumes",
        )
    source_dir = Path(src_str)
    tracking_root = _resolve_tracking_root(source_dir)
    if tracking_root is None:
        return ResumePreview("data_quality", note="no tracking output to QC yet")

    base_out = _dq_base_out(config, source_dir, test=False)
    try:
        params = _params(config, test=test)
        split_order, _stale = _split_order(config, tracking_root)
    except ValueError as exc:
        return ResumePreview("data_quality", note=str(exc))

    jobs_by_split = _jobs_by_split(config, split_order, test=test)
    refusal = _cell_props_refusal(config, jobs_by_split)
    if refusal:
        return ResumePreview("data_quality", note=refusal)
    skip = redo = 0
    reasons: list[str] = []
    for split_token, jobs in jobs_by_split.items():
        cache_dir = split_output_dir(base_out, split_token) / _DQ_CACHE_DIR_NAME
        for job in jobs:
            pos_num, channel, _lineage_dir = job
            resume = _dq_resume_context(
                job,
                params=params,
                config=config,
                source_dir=str(source_dir),
                cache_dir=cache_dir,
            )
            cached = _dq_cache_load(resume.path)
            decision = item_is_complete(
                resume.path.parent,
                resume.path.name,
                {resume.path.name: cached["fingerprint"]}
                if cached and isinstance(cached.get("fingerprint"), Mapping)
                else None,
                inputs=resume.inputs,
                params=resume.params,
                force=force_recompute(config),
            )
            if decision.complete and cached is not None:
                skip += 1
                continue
            redo += 1
            if len(reasons) < _PREVIEW_REASON_SAMPLE:
                reasons.append(
                    f"{split_token}/{display_position_number(config, pos_num)}/"
                    f"{channel}: {decision.reason}"
                )

    return ResumePreview("data_quality", skip=skip, redo=redo, reasons=tuple(reasons))


def _selected_positions(config: Mapping[str, Any]) -> list[int] | None:
    """The position numbers ``positions.selected`` names, or ``None`` for the whole
    tracked tree."""
    return _resolve_positions_int(config) or None


def _jobs_by_split(
    config: Mapping[str, Any], split_order: Sequence[str], *, test: bool
) -> dict[str, list[tuple[int, str, Path]]]:
    """Each split's jobs, resolved once: ``run()`` and the verifier hand this one
    mapping to the refusal and to the QC, so the scope is resolved once per split,
    not again for each reader ([INV-11]). The positions are drawn once
    for every split, since the sample does not depend on the split, so the
    sampling line is said once."""
    if not split_order:
        return {}
    pos_entries = _qc_position_entries(config, test=test)
    return {
        token: _resolve_jobs(
            config, test=test, split_token=token, pos_entries=pos_entries
        )
        for token in split_order
    }


def _cell_props_refusal(
    config: Mapping[str, Any],
    jobs_by_split: Mapping[str, Sequence[tuple[int, str, Path]]],
) -> str | None:
    """The refusal of a lineage table built without its cell properties, or of a
    split cut or a fitted table out of date, over every job ``run()`` checks; shared with the verifier and the preview."""
    dirs = [
        lineage_dir
        for jobs in jobs_by_split.values()
        for _pos, _ch, lineage_dir in jobs
    ]
    return skipped_cell_props_refusal(dirs) or stale_cut_refusal(
        config, (lineage_files(d) for d in dirs)
    )


def _qc_position_entries(
    config: Mapping[str, Any], *, test: bool
) -> list[tuple[int, Path]]:
    """The tracked positions QC'd, as ``(number, Tracking/PosNN dir)``, for every split.

    ``positions.selected`` (which ``--positions`` sets for one run) narrows the
    tracked positions first, as in the other analyses; the test-mode cut and the
    ``qc_positions`` sample are then taken from the selection. A sample
    is said in the log here, once per call.
    """
    src_str = source_directory(config)
    if not src_str:
        return []
    tracking_root = _resolve_tracking_root(Path(src_str))
    if tracking_root is None:
        return []
    selected = _selected_positions(config)
    pos_entries = list(
        _discover_tracking_positions(tracking_root, selected, config=config)
    )
    n_discovered = len(pos_entries)
    pos_entries = (
        pos_entries[:_TEST_MAX_POSITIONS]
        if test
        else _sample_qc_positions(pos_entries, config)
    )
    if len(pos_entries) < n_discovered and not test:
        logger.info(
            "data_quality: QC sampling %d of %d %s position(s) — %s "
            "(set data_quality.qc_positions=0 for all, or change qc_position_seed)",
            len(pos_entries),
            n_discovered,
            "selected" if selected else "tracked",
            ", ".join(str(p) for p, _d in pos_entries),
        )
    return pos_entries


def _resolve_jobs(
    config: Mapping[str, Any],
    *,
    test: bool = False,
    split_token: str = ROOT_SPLIT_TOKEN,
    pos_entries: Sequence[tuple[int, Path]] | None = None,
) -> list[tuple[int, str, Path]]:
    """Resolve (position, channel, lineage_dir) jobs for one split from Tracking.

    ``split_token`` restricts each channel to a single split (``rich`` / ``poor`` /
    … or ``ROOT_SPLIT_TOKEN`` for an unsplit experiment) so a multi-split timelapse
    is QC'd one split at a time, not collapsed. Both ``run()`` and ``verify_*`` call
    this with the same split so scope can never drift ([INV-11]).

    The positions are `_qc_position_entries`' (the selection, then the test cut or
    the ``qc_positions`` sample); ``pos_entries`` passes them in when
    `_jobs_by_split` has drawn them once for every split.
    """
    if pos_entries is None:
        pos_entries = _qc_position_entries(config, test=test)
    jobs: list[tuple[int, str, Path]] = []
    for pos_num, pos_dir in pos_entries:
        # The OTHER half of the Phase-only silence: this loop never opened the
        # Phase/ directory, so the stage had zero jobs. Fixing either half alone
        # leaves the stage finding nothing.
        for ch in growth_channels(config):
            # A stale split cut, or one not cut yet, is a job too, for
            # `_cell_props_refusal` to name before any job runs.
            lin = split_lineage(pos_dir, ch, split_token, log=logger, unfinished=True)
            if lin is None:
                continue
            if (
                lin.raw_csv.exists()
                or lin.updated_csv.exists()
                or (lin.is_cut and stale_cut_refusal(config, [lin]) is not None)
            ):
                jobs.append((pos_num, ch, lin.lineage_dir))
    return jobs


# ---------------------------------------------------------------------------
# Layer 1 — self-consistency invariants (CSV-only)
# ---------------------------------------------------------------------------


def _flag(
    rows: list[dict[str, Any]],
    rule: str,
    sub: pd.DataFrame,
    *,
    observed: Any = "",
    expected: Any = "",
    **ctx: Any,
) -> None:
    """Append one violation row per offending cell (capped to avoid huge CSVs)."""
    for _, r in sub.head(_FLAG_ROWS_PER_RULE).iterrows():
        rows.append(
            {
                "rule": rule,
                _COL_TRACK: int(r[_COL_TRACK]) if _COL_TRACK in r else -1,
                _COL_FRAME: int(r[_COL_FRAME])
                if _COL_FRAME in r and pd.notna(r[_COL_FRAME])
                else -1,
                "observed": observed if observed != "" else "",
                "expected": expected,
                **ctx,
            }
        )


def _geometry_invariants(
    df: pd.DataFrame, frame_shape: tuple[int, int] | None
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Per-cell geometry self-consistency. Returns (flag rows, per-rule counts)."""
    flags: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    n = len(df)

    def _num(col: str) -> pd.Series:
        return pd.to_numeric(df[col], errors="coerce")

    # area > 0
    if _COL_AREA in df.columns:
        bad = df[~(_num(_COL_AREA) > 0)]
        counts["area_positive"] = len(bad)
        _flag(flags, "area_positive", bad)
    # intensity_min ≤ mean ≤ max
    if {_COL_IMIN, _COL_IMEAN, _COL_IMAX} <= set(df.columns):
        imin, imean, imax = _num(_COL_IMIN), _num(_COL_IMEAN), _num(_COL_IMAX)
        # A cell-frame with no intensity at all was not measured (no image that
        # frame: a lost raw image, or a loop a mixed-cadence channel skipped;
        # lineage blanks all three). Only a PARTLY blank row is broken.
        unmeasured = imin.isna() & imean.isna() & imax.isna()
        bad = df[~unmeasured & ~((imin <= imean) & (imean <= imax))]
        counts["intensity_ordering"] = len(bad)
        _flag(flags, "intensity_ordering", bad)
    # major ≥ minor
    if {_COL_MAJOR, _COL_MINOR} <= set(df.columns):
        bad = df[~(_num(_COL_MAJOR) >= _num(_COL_MINOR))]
        counts["major_ge_minor"] = len(bad)
        _flag(flags, "major_ge_minor", bad)
    # centroid ∈ bbox
    if {_COL_X, _COL_Y, _COL_BB_MINR, _COL_BB_MINC, _COL_BB_MAXR, _COL_BB_MAXC} <= set(
        df.columns
    ):
        x, y = _num(_COL_X), _num(_COL_Y)
        in_bbox = (
            (x >= _num(_COL_BB_MINC))
            & (x <= _num(_COL_BB_MAXC))
            & (y >= _num(_COL_BB_MINR))
            & (y <= _num(_COL_BB_MAXR))
        )
        bad = df[~in_bbox]
        counts["centroid_in_bbox"] = len(bad)
        _flag(flags, "centroid_in_bbox", bad)
    # bbox ∈ frame
    if frame_shape is not None and {
        _COL_BB_MINR,
        _COL_BB_MINC,
        _COL_BB_MAXR,
        _COL_BB_MAXC,
    } <= set(df.columns):
        h, w = frame_shape
        in_frame = (
            (_num(_COL_BB_MINR) >= 0)
            & (_num(_COL_BB_MINC) >= 0)
            & (_num(_COL_BB_MAXR) <= h)
            & (_num(_COL_BB_MAXC) <= w)
        )
        bad = df[~in_frame]
        counts["bbox_in_frame"] = len(bad)
        _flag(flags, "bbox_in_frame", bad)
    # ellipse-area identity (soft / diagnostic)
    if {_COL_AREA, _COL_MAJOR, _COL_MINOR} <= set(df.columns):
        ellipse = (np.pi / 4.0) * _num(_COL_MAJOR) * _num(_COL_MINOR)
        area = _num(_COL_AREA)
        with np.errstate(divide="ignore", invalid="ignore"):
            rel = np.abs(area - ellipse) / area.where(area > 0)
        bad = df[rel > _ELLIPSE_REL_TOL]
        counts["ellipse_area_identity"] = int((rel > _ELLIPSE_REL_TOL).sum())
        _flag(flags, "ellipse_area_identity", bad, expected="soft/diagnostic")

    counts["_n_cells"] = n
    return flags, counts


def _lineage_invariants(
    df: pd.DataFrame,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Lineage-structure self-consistency over the authoritative lineage table."""
    flags: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    if _COL_TRACK not in df.columns:
        return flags, counts

    # Per-track constants.
    track_ids = set(
        int(t) for t in pd.to_numeric(df[_COL_TRACK], errors="coerce").dropna().unique()
    )
    counts["_n_tracks"] = len(track_ids)

    # mother resolution: per track, the single mother value (NaN = founder).
    mother_by_track: dict[int, int] = {}
    first_by_track: dict[int, int] = {}
    last_by_track: dict[int, int] = {}
    bad_mother: list[int] = []
    bad_contig: list[int] = []
    bad_birth: list[int] = []
    n_daughters: dict[int, int] = {}

    has_mother = _COL_MOTHER in df.columns
    has_first = _COL_FIRST in df.columns and _COL_LAST in df.columns

    # One grouped pass in place of a table slice per track. Groups are
    # numbered as a groupby yields them, so every dict and list below fills in the
    # order the per-track loop filled it; a row with no track id is in no group.
    group_no = (
        pd.to_numeric(df.groupby(_COL_TRACK).ngroup(), errors="coerce")
        .fillna(-1)
        .to_numpy(dtype=np.int64)
    )
    in_group = group_no >= 0
    group_of_row, first_row = np.unique(group_no[in_group], return_index=True)
    group_key = df[_COL_TRACK].to_numpy()[in_group][first_row]
    # A track id that is no integer names no track: skipped, frames and mother.
    tid_of: dict[int, int] = {}
    for g, key in zip(group_of_row.tolist(), group_key.tolist(), strict=True):
        try:
            tid_of[g] = int(cast(Any, key))
        except (TypeError, ValueError):
            continue
    if tid_of:
        frame_no = pd.to_numeric(df[_COL_FRAME], errors="coerce")
        with_frame = (frame_no.notna() & in_group).to_numpy()
        spans = (
            frame_no[with_frame]
            .astype(int)
            .groupby(group_no[with_frame])
            .agg(["min", "max", "nunique"])
        )
        for g, lo, hi, n_distinct in zip(
            spans.index.tolist(),
            spans["min"].tolist(),
            spans["max"].tolist(),
            spans["nunique"].tolist(),
            strict=True,
        ):
            if g not in tid_of:
                continue
            tid_i = tid_of[g]
            first_by_track[tid_i] = lo
            last_by_track[tid_i] = hi
            # contiguity: every frame from the first to the last is there
            if n_distinct != hi - lo + 1:
                bad_contig.append(tid_i)
        if has_mother:
            mother_no = pd.to_numeric(df[_COL_MOTHER], errors="coerce")
            with_mother = (mother_no.notna() & in_group).to_numpy()
            mother_group, mother_row = np.unique(
                group_no[with_mother], return_index=True
            )
            # The first mother value of each track, in table order.
            first_mother = mother_no.to_numpy()[with_mother][mother_row]
            for g, value in zip(
                mother_group.tolist(), first_mother.tolist(), strict=True
            ):
                if g not in tid_of:
                    continue
                tid_i = tid_of[g]
                mom = int(value)
                mother_by_track[tid_i] = mom
                n_daughters[mom] = n_daughters.get(mom, 0) + 1
                # mother must be a known track
                if mom not in track_ids:
                    bad_mother.append(tid_i)

    # daughter.first_frame == mother.last_frame + 1
    if has_first:
        for tid_i, mom in mother_by_track.items():
            if (
                mom in last_by_track
                and tid_i in first_by_track
                and first_by_track[tid_i] != last_by_track[mom] + 1
            ):
                bad_birth.append(tid_i)

    # ≤2 daughters per mother
    too_many = [m for m, c in n_daughters.items() if c > 2]

    # acyclic ancestry walk
    cyclic: list[int] = []
    for tid_i in track_ids:
        seen: set[int] = set()
        cur: int | None = tid_i
        while cur is not None and cur in mother_by_track:
            if cur in seen:
                cyclic.append(tid_i)
                break
            seen.add(cur)
            cur = mother_by_track.get(cur)

    def _track_flags(rule: str, tids: list[int], **ctx: Any) -> None:
        for t in tids[:_FLAG_ROWS_PER_RULE]:
            flags.append(
                {
                    "rule": rule,
                    _COL_TRACK: int(t),
                    _COL_FRAME: -1,
                    "observed": "",
                    "expected": "",
                    **ctx,
                }
            )

    counts["mother_known"] = len(bad_mother)
    _track_flags("mother_known", bad_mother)
    counts["frames_contiguous"] = len(bad_contig)
    _track_flags("frames_contiguous", bad_contig)
    counts["daughter_birth_frame"] = len(bad_birth)
    _track_flags("daughter_birth_frame", bad_birth)
    counts["max_two_daughters"] = len(too_many)
    _track_flags("max_two_daughters", too_many)
    counts["acyclic"] = len(cyclic)
    _track_flags("acyclic", cyclic)
    return flags, counts


def _recompute_growth_rate(
    frames: np.ndarray,
    areas: np.ndarray,
    *,
    min_image_number: int,
    pixel_size: float,
    dt_min: float,
    to_x: Any = None,
) -> dict[int, float]:
    """Recompute the sliding-window ln(area·px²) slope, mirroring growth_analysis.

    Returns {mid_frame: round(slope, 2)} for one post-split track. The jump split
    has already happened upstream (separate trackIDs), so each track here is a
    single clean segment and needs no re-splitting.

    ``frames`` and ``areas`` are the track's rows as numbers, in table order: the
    caller coerces each column once for the whole table, not once per track
    (17.7 s to 0.93 s over 41,174 tracks, every result the same). A row
    with either missing is left out; the rest are ordered by frame, on the
    frames' own dtype, as the per-track table was.

    ``to_x`` is the table's time axis from ``io.frame_times.frame_time_axis`` (the
    acquisition time in units of the nominal interval), the same one
    ``growth_analysis`` fitted on; ``None`` is the constant interval. Without it a
    window spanning an irregular interval disagrees with the stored rate for no
    fault of the data.
    """
    areas = np.asarray(areas, dtype=float)
    present = ~(np.isnan(np.asarray(frames, dtype=float)) | np.isnan(areas))
    kept = np.asarray(frames)[present]
    order = np.argsort(kept, kind="quicksort")
    frames = kept[order].astype(float)
    times = (
        np.asarray(to_x(frames.astype(np.int64)), dtype=float)
        if to_x is not None
        else frames
    )
    areas = areas[present][order] * (pixel_size**2)
    out: dict[int, float] = {}
    w = min_image_number
    if len(times) < w:
        return out
    # One closed-form OLS slope per window over sliding views, not a polyfit per
    # window. Windows holding a non-positive area are skipped as before.
    from numpy.lib.stride_tricks import sliding_window_view

    wt = sliding_window_view(times, w)
    wa = sliding_window_view(areas, w)
    valid = ~np.any(wa <= 0, axis=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        ly = np.log(np.where(wa > 0, wa, 1.0))
        tm = wt.mean(axis=1, keepdims=True)
        ym = ly.mean(axis=1, keepdims=True)
        slope = ((wt - tm) * (ly - ym)).sum(axis=1) / ((wt - tm) ** 2).sum(axis=1)
    mids = sliding_window_view(frames, w)[:, w // 2]
    for si in np.flatnonzero(valid):
        s = slope[si]
        if not np.isfinite(s):
            continue
        out[int(mids[si])] = round(float(s) * 60.0 / dt_min, 2)
    return out


def _growth_recompute_parity(
    df_updated: pd.DataFrame,
    *,
    min_image_number: int,
    pixel_size: float,
    dt_min: float,
    frame_minutes: Mapping[int, float] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Compare the stored growth_rate_sliding_window to an independent recompute.

    On the same time axis growth_analysis fitted on: ``frame_minutes`` is this
    position's recorded acquisition minutes, and ``frame_time_axis`` makes the
    same all-or-nothing decision over the same table.

    ``df_updated`` is the cleaned table AS WRITTEN: every kept jump-gate segment is
    recomputed on its own, keyed by the gate's segment id, as growth_analysis
    fitted it. A flag names the lineage id (the h5 label, as every other
    flag does) and the ``segment_index``.
    """
    flags: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    if (
        df_updated.empty
        or _COL_GROWTH not in df_updated.columns
        or _COL_AREA not in df_updated.columns
    ):
        return flags, counts
    df_updated = _segment_view(df_updated)
    to_x, _time_source = frame_time_axis(
        pd.to_numeric(df_updated[_COL_FRAME], errors="coerce")
        .dropna()
        .astype(int)
        .to_numpy(),
        frame_minutes,
        dt_min,
    )
    if _time_source.get("source") != "acquisition":
        to_x = None
    n_checked = 0
    n_checked_post_jump = 0
    n_bad = 0
    # Each column as numbers once for the table, then a slice per segment: a
    # frame per track was most of this check's time. Segments in the
    # order a groupby yields them (the flags kept are the first found), rows in
    # table order within one; a row with no segment id belongs to none.
    frame_numbers = pd.to_numeric(df_updated[_COL_FRAME], errors="coerce")
    frame_col = (
        frame_numbers.to_numpy()
        if isinstance(frame_numbers.dtype, np.dtype)
        else frame_numbers.to_numpy(dtype=float, na_value=np.nan)
    )
    frames_all = frame_col.astype(float)
    areas_all = pd.to_numeric(df_updated[_COL_AREA], errors="coerce").to_numpy(
        dtype=float
    )
    stored_all = pd.to_numeric(df_updated[_COL_GROWTH], errors="coerce").to_numpy(
        dtype=float
    )
    track_col = df_updated[_COL_TRACK].to_numpy()
    segment_col = df_updated[_COL_SEGMENT].to_numpy()
    group_no = (
        pd.to_numeric(df_updated.groupby(_COL_SEGMENT_ID).ngroup(), errors="coerce")
        .fillna(-1)
        .to_numpy(dtype=np.int64)
    )
    by_group = np.argsort(group_no, kind="stable")
    by_group = by_group[group_no[by_group] >= 0]
    starts = np.flatnonzero(np.diff(group_no[by_group], prepend=-1))
    for rows in np.split(by_group, starts[1:]) if by_group.size else []:
        try:
            tid_i = int(cast(Any, track_col[rows[0]]))
        except (TypeError, ValueError):
            continue
        seg_i = int(segment_col[rows[0]])
        recomputed = _recompute_growth_rate(
            frame_col[rows],
            areas_all[rows],
            min_image_number=min_image_number,
            pixel_size=pixel_size,
            dt_min=dt_min,
            to_x=to_x,
        )
        if not recomputed:
            continue
        for frame_v, stored_v in zip(frames_all[rows], stored_all[rows], strict=True):
            if np.isnan(frame_v) or np.isnan(stored_v):
                continue
            f = int(frame_v)
            if f not in recomputed:
                continue
            n_checked += 1
            n_checked_post_jump += seg_i > 0
            if abs(float(stored_v) - recomputed[f]) > _GROWTH_RECOMPUTE_TOL_PER_H:
                n_bad += 1
                if n_bad <= _FLAG_ROWS_PER_RULE:
                    flags.append(
                        {
                            "rule": "growth_rate_recompute",
                            _COL_TRACK: tid_i,
                            _COL_SEGMENT: seg_i,
                            _COL_FRAME: f,
                            "observed": round(float(stored_v), 3),
                            "expected": recomputed[f],
                        }
                    )
    counts["growth_rate_recompute"] = n_bad
    counts["_n_growth_checked"] = n_checked
    counts["_n_growth_checked_post_jump"] = n_checked_post_jump
    return flags, counts


# ---------------------------------------------------------------------------
# Layer 2 — recompute-from-image parity
# ---------------------------------------------------------------------------


def _window_plane_indices(lin: SplitLineage, n_planes: int) -> list[int]:
    """The planes of ``lin``'s stacks the parity layers sample from.

    Every plane, except on a split cut out of a whole-movie stack, whose window's
    planes only: its tables hold no row elsewhere, so a plane outside would read
    as a parity failure. Raises `ValueError` on a cut with no
    recorded window, which the layers report as not evaluated.
    """
    if not lin.is_cut:
        return list(range(n_planes))
    fidx = load_frame_index(lin.tracks_h5)
    return window_planes(lin, [fidx.to_frame(i) for i in range(n_planes)])


def _sample_frame_indices(n_frames: int, n_sample: int) -> list[int]:
    if n_frames <= 0:
        return []
    if n_frames <= n_sample:
        return list(range(n_frames))
    return [int(round(i)) for i in np.linspace(0, n_frames - 1, n_sample)]


def _planes_at(stack: Any, indices: list[int]) -> Any:
    """The planes of ``stack`` at ``indices`` — one file open for a lazy
    `H5Frames`, a plain fancy index for an in-memory array."""
    read_many = getattr(stack, "read_many", None)
    if callable(read_many):
        return read_many(indices)
    return (
        stack[indices] if indices else np.empty((0, *stack.shape[1:]), dtype=np.float32)
    )


def _parity_from_h5(
    df_auth: pd.DataFrame,
    images: Any,
    labels: Any,
    sample_frames: list[int],
    frame_index: FrameIndex | None = None,
) -> tuple[dict[str, dict[str, float]], pd.DataFrame, dict[str, Any]]:
    """L2a: regionprops over the h5 stacks vs the CSV at sampled frames.

    Returns (per-column {max/median abs+rel diff}, scatter sample frame with
    csv-vs-recomputed area + intensity for the parity plot, COVERAGE).

    The coverage dict is the third return for the reason [INV-21] exists: the
    merge below is an INNER join, so a CSV row whose cell is missing from the h5
    labels — or a whole job whose h5 could not be read — simply disappears, and
    the rows that did survive are exact. Without a count of what was dropped the
    verdict cannot tell "compared and agreed" from "never compared".
    Both unmatched directions are counted; only the CSV side is gate-worthy (see
    `_PARITY_SOURCE_CLEANED`).
    """
    from skimage.measure import regionprops_table

    props_list = [
        "label",
        "area",
        "centroid",
        "intensity_mean",
        "minor_axis_length",
        "major_axis_length",
    ]
    rename = {"label": _COL_TRACK, "centroid-0": _COL_Y, "centroid-1": _COL_X}
    # BOTH sides of the merge below must be keyed by frame NUMBER. `sample_frames`
    # are indices into the h5 stack, and under absolute numbering an index is not
    # its frame number (a split starting at frame 25 has index 0 == frame 25), so
    # the conversion has to happen HERE as well as on the CSV filter — tagging the
    # recomputed rows with the raw index merges a cell against a DIFFERENT frame
    # of itself wherever the two integer sets happen to collide, and against
    # nothing at all where they don't.
    fidx = frame_index or FrameIndex()
    sample_frame_numbers = [fidx.to_frame(i) for i in sample_frames]
    csv = df_auth[df_auth[_COL_FRAME].isin(sample_frame_numbers)].copy()
    coverage: dict[str, Any] = {
        "n_frames_sampled": len(sample_frames),
        "n_frames_recomputed": 0,
        "n_frames_compared": 0,
        "n_csv_rows_sampled": int(len(csv)),
        "n_csv_rows_comparable": 0,
        "n_recomputed_rows": 0,
        "n_matched": 0,
        "n_csv_unmatched": 0,
        "n_recomputed_unmatched": 0,
        "n_pairs_nonfinite": 0,
        "evaluated": False,
    }

    recomputed_rows: list[pd.DataFrame] = []
    wanted = [fi for fi in sample_frames if fi < labels.shape[0]]
    lab_planes = _planes_at(labels, wanted)
    img_planes = _planes_at(images, wanted)
    for k, fi in enumerate(wanted):
        lab = lab_planes[k].astype(np.int32)
        if lab.max() <= 0:
            continue
        props = regionprops_table(
            lab, intensity_image=img_planes[k].astype(np.float32), properties=props_list
        )
        fdf = pd.DataFrame(props).rename(columns=rename)
        fdf = fdf[fdf[_COL_AREA] > 0]
        fdf[_COL_FRAME] = fidx.to_frame(fi)
        recomputed_rows.append(fdf)

    if not recomputed_rows:
        return {}, pd.DataFrame(), coverage
    recomputed = pd.concat(recomputed_rows, ignore_index=True)
    coverage["n_frames_recomputed"] = len(recomputed_rows)
    coverage["n_recomputed_rows"] = int(len(recomputed))
    # The CSV rows that COULD have matched: a sampled frame whose label plane was
    # empty or off the end of the stack has nothing to compare against, and
    # charging its rows as unmatched would make an absent frame look like a
    # disagreement. Frame-level absence is reported by the frame counters instead.
    recomputed_frames = set(recomputed[_COL_FRAME].tolist())
    comparable = csv[csv[_COL_FRAME].isin(recomputed_frames)]
    coverage["n_csv_rows_comparable"] = int(len(comparable))

    merged = csv.merge(
        recomputed, on=[_COL_FRAME, _COL_TRACK], how="inner", suffixes=("", "_rc")
    )
    coverage["n_matched"] = int(len(merged))
    coverage["n_frames_compared"] = (
        int(merged[_COL_FRAME].nunique()) if not merged.empty else 0
    )
    coverage["n_csv_unmatched"] = max(0, len(comparable) - len(merged))
    coverage["n_recomputed_unmatched"] = max(0, len(recomputed) - len(merged))

    diffs: dict[str, dict[str, float]] = {}
    nonfinite = np.zeros(len(merged), dtype=bool)
    for col in _PARITY_COLS:
        rc = f"{col}_rc"
        if col not in merged.columns or rc not in merged.columns:
            continue
        a = pd.to_numeric(merged[col], errors="coerce").to_numpy(dtype=float)
        b = pd.to_numeric(merged[rc], errors="coerce").to_numpy(dtype=float)
        mask = np.isfinite(a) & np.isfinite(b)
        nonfinite |= ~mask
        if mask.sum() == 0:
            continue
        a, b = a[mask], b[mask]
        abs_d = np.abs(a - b)
        # A ZERO reference is a defined comparison, not a missing one.
        # `abs_d / |a|` made `0 vs 0.5` NaN, and the verdict reads only `max_rel` —
        # so the one column whose authoritative value was 0 could disagree finitely
        # and contribute nothing to the gate. Fall back to the recomputed magnitude
        # (0 vs x therefore reads as 1.0 = 100%), and treat a pair equal to within
        # `_PARITY_EQUAL_ATOL` as equal whatever the ratio — which is what keeps
        # both-zero at 0 instead of turning it into an error.
        denom = np.where(np.abs(a) > 0, np.abs(a), np.abs(b))
        with np.errstate(divide="ignore", invalid="ignore"):
            rel_d = np.where(denom > 0, abs_d / np.where(denom > 0, denom, 1.0), 0.0)
        rel_d = np.where(abs_d <= _PARITY_EQUAL_ATOL, 0.0, rel_d)
        diffs[col] = {
            "max_abs": float(np.nanmax(abs_d)),
            "median_abs": float(np.nanmedian(abs_d)),
            "max_rel": float(np.nanmax(rel_d)),
            "median_rel": float(np.nanmedian(rel_d)),
            "n": int(mask.sum()),
        }
    coverage["n_pairs_nonfinite"] = int(nonfinite.sum())
    coverage["evaluated"] = bool(diffs) and bool(len(merged))
    # Scatter sample: csv-vs-recomputed area + intensity.
    keep = [
        c
        for c in (_COL_AREA, f"{_COL_AREA}_rc", _COL_IMEAN, f"{_COL_IMEAN}_rc")
        if c in merged.columns
    ]
    return diffs, merged[keep].copy() if keep else pd.DataFrame(), coverage


def _position_geometry_refusal(
    config: Mapping[str, Any], tiff_root: Path, pos_name: str
) -> str | None:
    """Why ``pos_name``'s crop/stab geometry cannot be re-applied, else ``None``.

    The one question L2b's re-crop and the montage's Phase row ask before they
    apply the turn, crop and shifts ([INV-06] at use, `crop_stab_geometry_refusal`): the frame measured is the raw one the rects were drawn on.
    """
    return crop_stab_geometry_refusal(
        config,
        pos_name,
        frame_shape=lambda: _position_frame_shape(
            tiff_root, source_position(config, pos_name)
        ),
    ) or raw_tiffs_refusal(config, pos_name, tiff_root, _resolve_channels(config))


def _resolve_l2b_source_dirs(
    lineage_dir: Path, channel: str, source_dir: Path, config: Mapping[str, Any]
) -> tuple[Path, Path, str] | None:
    """Map a lineage dir back to its (raw TIFF dir, seg mask dir, pos_name).

    ``lineage_dir`` is ``Tracking/PosNN/<channel>/[<split>/]lineage``. The split
    (when present) lives between the channel dir and ``lineage``; masks for a
    split still live in the channel root (``_collect_seg_masks`` is split-aware).
    Returns ``None`` when the structure isn't recognisable or the source dirs
    aren't on disk (L2b skips — best-effort).
    """
    if lineage_dir.name != LINEAGE_DIR_NAME:
        return None
    parent = lineage_dir.parent
    pos_name = (
        parent.parent.name if parent.name == channel else parent.parent.parent.name
    )
    if not pos_name:
        return None
    tiff_channel_dir = image_folder(
        _tiff_root(config, source_dir) / source_position(config, pos_name), channel
    )
    seg_channel_dir = source_dir / SEGMENTATION_DIR_NAME / pos_name / channel
    if not tiff_channel_dir.is_dir() or not seg_channel_dir.is_dir():
        return None
    return tiff_channel_dir, seg_channel_dir, pos_name


def _safe_corr(a: np.ndarray, b: np.ndarray) -> float:
    """Pearson r of two frames (scale/offset-invariant); nan if degenerate."""
    af = a.ravel().astype(float)
    bf = b.ravel().astype(float)
    if af.size != bf.size or af.std() < 1e-9 or bf.std() < 1e-9:
        return float("nan")
    return float(np.corrcoef(af, bf)[0, 1])


def _parity_from_source(
    images: Any,
    labels: Any,
    *,
    lineage_dir: Path,
    channel: str,
    source_dir: Path,
    config: Mapping[str, Any],
    n_sample: int,
    planes: Sequence[int] | None = None,
) -> dict[str, Any]:
    """L2b: compare the h5 stacks with the source TIFFs they were built from.

    Reads the TIFFs behind up to ``n_sample`` h5 frames and re-applies crop and
    stabilisation through ``_shift_for_frame`` and ``_apply_shift_and_crop``. ``planes``
    limits the sample to those stack planes (a split cut out of a whole-movie stack); ``None`` draws from every plane. Two numbers are compared:

    * Mask footprint IoU, ``source_mask > 0`` against ``h5_labels > 0``. ≈ 1 when the
      frames match (the source masks are already cropped).
    * Pearson r between the re-cropped raw frame and the h5 image: ≈ 1 when registered,
      whatever the h5's normalisation.

    Returns ``{"skipped": True, "reason": …}`` when the sources cannot be reached, the
    position's geometry is refused or no frame can be compared. When configured shifts
    cannot be read from the cache, only the raw comparison is skipped
    (``stab_unavailable_reason``). L2b must never recompute ECC or write to the
    experiment.
    """
    # Lineage's own file discovery, so L2b tracks (never drifts from) the exact
    # frames lineage assembled into the h5.
    from friendchip.runners.lineage import (
        _collect_raw_tiffs_by_stems,
        _collect_seg_masks,
        _split_mask_names_from_manifest,
    )

    dirs = _resolve_l2b_source_dirs(lineage_dir, channel, source_dir, config)
    if dirs is None:
        return {"skipped": True, "reason": "source TIFF/mask dirs not reachable"}
    tiff_channel_dir, seg_channel_dir, pos_name = dirs

    # split_label: the dir between the channel and lineage, if any.
    split_label = (
        lineage_dir.parent.name if lineage_dir.parent.name != channel else None
    )
    # Restrict to the frames this group's tracking processed, from its manifest, as
    # lineage does when it assembles the h5. The masks are one flat listing, so without
    # this a split that starts after the first mask is compared at a constant frame
    # offset, which reads as a registration failure. The helper looks in the parent of
    # the folder it is given, so pass lineage_dir. [INV: L2b mirrors run] The root group
    # reads its own manifest too. Without a manifest both sides use the
    # full listing.
    allowed_names = _split_mask_names_from_manifest(lineage_dir)
    mask_files = _collect_seg_masks(
        seg_channel_dir, split_label, allowed_names=allowed_names
    )
    if not mask_files:
        return {"skipped": True, "reason": "no source mask TIFFs"}
    # Slot-aligned with mask_files: a missing source raw is None in ITS slot, so
    # it is skipped and counted instead of shifting every later comparison onto
    # the wrong stored frame.
    raw_files = _collect_raw_tiffs_by_stems(tiff_channel_dir, mask_files)

    roi = _crop_roi_from_config(config, pos_name)
    tiff_root = _tiff_root(config, source_dir)
    # [INV-06] at use: the re-crop cannot be made on geometry the stages applying
    # the rects refuse (a hand-edited angle that is no angle; a turn
    # with no crop, whose corners are mirrored image), said by name.
    refusal = _position_geometry_refusal(config, tiff_root, pos_name)
    if refusal is not None:
        return {"skipped": True, "reason": refusal}
    rotation = _rotation_from_config(config, pos_name)
    shifts: list[tuple[float, float]] | None = None
    stab_uncached = False
    stab_reason: str | None = None
    if _stab_rect_from_config(config, pos_name) is not None:
        # Cache-only. A QC stage must neither run a fresh ECC pass nor modify an
        # upstream artifact — not even the frame-number stamp a normal read
        # repairs a legacy sidecar with. Gating on
        # ``sidecar.is_file()`` was not enough: ``_load_stab_shifts`` treats a
        # malformed, rect-mismatched or stale record as a miss too, and then
        # computes and writes. And EVERY miss must skip the raw arm, not only an
        # absent file — an unstabilised re-crop compared against a stabilised h5
        # frame reports a registration failure that is really a missing cache.
        cached = _read_stab_shifts_cached(config, pos_name, tiff_root)
        shifts, stab_reason = cached.shifts, cached.reason
        stab_uncached = shifts is None
    first_fn = _first_listed_frame(tiff_channel_dir, default=1)

    n = min(len(mask_files), images.shape[0], labels.shape[0])
    pool = [i for i in (range(n) if planes is None else planes) if i < n]
    sample = [pool[i] for i in _sample_frame_indices(len(pool), n_sample)]
    mask_ious: list[float] = []
    raw_corrs: list[float] = []
    n_raw_missing = 0
    lab_planes = _planes_at(labels, sample)
    img_planes = _planes_at(images, sample)
    for k, fi in enumerate(sample):
        lab_fi, img_fi = lab_planes[k], img_planes[k]
        seg = _load_image(mask_files[fi])
        if seg is not None and seg.shape == lab_fi.shape:
            a = seg > 0
            b = lab_fi > 0
            union = int(np.logical_or(a, b).sum())
            if union > 0:
                mask_ious.append(float(np.logical_and(a, b).sum()) / union)
        raw_path = raw_files[fi] if fi < len(raw_files) else None
        if stab_uncached:
            continue
        if raw_path is None:
            n_raw_missing += 1
        else:
            raw = _load_image(raw_path)
            if raw is None:
                n_raw_missing += 1
            else:
                fn = _frame_number_from_name(raw_path)
                tx, ty = _shift_for_frame(shifts, fn, first_fn)
                tr = _apply_shift_and_crop(
                    raw.astype(np.float32), tx, ty, roi, rotation_deg=rotation
                )
                if tr.shape == img_fi.shape:
                    raw_corrs.append(_safe_corr(tr, img_fi))

    raw_corrs = [c for c in raw_corrs if np.isfinite(c)]
    if not mask_ious and not raw_corrs:
        return {"skipped": True, "reason": "no comparable frames"}

    iou_min = float(np.min(mask_ious)) if mask_ious else float("nan")
    corr_min = float(np.min(raw_corrs)) if raw_corrs else float("nan")
    mask_pass = (not mask_ious) or iou_min >= _L2B_MASK_IOU_TOL
    corr_pass = (not raw_corrs) or corr_min >= _L2B_RAW_CORR_TOL
    return {
        "skipped": False,
        "n_frames": len(sample),
        "n_mask_compared": len(mask_ious),
        "n_raw_compared": len(raw_corrs),
        # Sampled frames whose source raw is absent/unreadable — skipped, not
        # compared against a neighbour.
        "n_raw_missing": n_raw_missing,
        "mask_iou_min": iou_min,
        "mask_iou_median": float(np.median(mask_ious)) if mask_ious else float("nan"),
        "raw_corr_min": corr_min,
        "raw_corr_median": float(np.median(raw_corrs)) if raw_corrs else float("nan"),
        "stab_uncached": stab_uncached,
        # Names WHICH miss, so "the raw arm did not run" can be told from "there
        # is no stabilisation cache at all" without re-reading the sidecar.
        "stab_unavailable_reason": stab_reason,
        "pass": bool(mask_pass and corr_pass),
    }


# ---------------------------------------------------------------------------
# Layer 3 — tracking / segmentation quality proxies
# ---------------------------------------------------------------------------


def _tracking_qc(
    df_auth: pd.DataFrame,
    *,
    min_track_frames: int,
    id_switch_jump_factor: float,
    area_ratio_max: float,
    links: pd.DataFrame | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[float], list[list[int]]]:
    """L3 tracking QC. Returns (summary row, suspect rows, mass ratios, cells/frame).

    Cells per frame is a list of ``[frame, count]`` pairs in frame order — the
    frame is the table's own (absolute on a marked lineage table), so a split
    starting at 200 or with a gap is plotted where it happened.

    ``links`` is the table the divisions are recorded in, every jump-gate segment
    kept and re-keyed onto the lineage id (``df_auth`` itself when None). Only its
    ids and mother/daughter links are read, never a measurement, so L3 still reads
    the pre-jump segment only; a two-daughter division whose mother or a daughter
    has no row in ``df_auth`` is counted as ``n_divisions_unread``.
    """
    suspects: list[dict[str, Any]] = []
    mass_ratios: list[float] = []
    if df_auth.empty or _COL_TRACK not in df_auth.columns:
        return {}, suspects, mass_ratios, []

    track_lengths: dict[int, int] = {}
    radii: list[float] = []

    has_xy = {_COL_X, _COL_Y} <= set(df_auth.columns)
    has_area = _COL_AREA in df_auth.columns
    has_major = _COL_MAJOR in df_auth.columns

    # Array pass instead of iterrows over every row: same dict semantics (a
    # duplicated (track, frame) keeps its LAST row; a NaN frame is -1).
    tid_num = pd.to_numeric(df_auth[_COL_TRACK], errors="coerce")
    ok = tid_num.notna()
    tid_arr = tid_num[ok].astype(int).to_numpy()
    if _COL_FRAME in df_auth.columns:
        fr = pd.to_numeric(df_auth.loc[ok, _COL_FRAME], errors="coerce")
        f_arr = np.where(fr.notna(), fr.fillna(-1).astype(int), -1)
    else:
        f_arr = np.full(tid_arr.shape, -1, dtype=int)
    for tid_i, n in zip(*np.unique(tid_arr, return_counts=True), strict=True):
        track_lengths[int(tid_i)] = int(n)
    if has_major:
        radii = (
            pd.to_numeric(df_auth.loc[ok, _COL_MAJOR], errors="coerce").dropna() / 2.0
        ).tolist()

    median_radius = float(np.median(radii)) if radii else 0.0

    # ID-switch proxy: per track, consecutive-frame centroid jumps / area ratios.
    # Rows ordered by (track, frame) and each neighbour compared with the next, in
    # place of a dict entry per row and a loop per track. As before: a
    # duplicated (track, frame) is read at its LAST row, so a repeated row fabricates
    # no zero-jump pair; only frames one apart are compared (a NaN frame is -1);
    # suspects are listed by track, then frame, the jump before the area.
    n_jump_switches = 0
    n_area_switches = 0
    if tid_arr.size:
        by_frame = np.lexsort((f_arr, tid_arr))  # stable: ties stay in table order
        tid_o, f_o = tid_arr[by_frame], f_arr[by_frame]
        is_last = np.ones(tid_o.size, dtype=bool)
        is_last[:-1] = (tid_o[1:] != tid_o[:-1]) | (f_o[1:] != f_o[:-1])
        by_frame, tid_o, f_o = by_frame[is_last], tid_o[is_last], f_o[is_last]
        pair = np.flatnonzero((tid_o[1:] == tid_o[:-1]) & (f_o[1:] == f_o[:-1] + 1))
        jump = np.zeros(pair.size)
        ratio = np.zeros(pair.size)
        jump_hit = np.zeros(pair.size, dtype=bool)
        area_hit = np.zeros(pair.size, dtype=bool)
        if has_xy and median_radius > 0:
            xs = df_auth.loc[ok, _COL_X].to_numpy(dtype=float)[by_frame]
            ys = df_auth.loc[ok, _COL_Y].to_numpy(dtype=float)[by_frame]
            jump = np.hypot(xs[pair + 1] - xs[pair], ys[pair + 1] - ys[pair])
            jump_hit = jump > id_switch_jump_factor * median_radius
        if has_area:
            ar = df_auth.loc[ok, _COL_AREA].to_numpy(dtype=float)[by_frame]
            a0, a1 = ar[pair], ar[pair + 1]
            both_positive = (a0 > 0) & (a1 > 0)
            with np.errstate(divide="ignore", invalid="ignore"):
                ratio = np.maximum(a1 / a0, a0 / a1)
            area_hit = both_positive & (ratio > area_ratio_max)
        n_jump_switches = int(jump_hit.sum())
        n_area_switches = int(area_hit.sum())
        for k in np.flatnonzero(jump_hit | area_hit).tolist():
            tid_i, b_f = int(tid_o[pair[k]]), int(f_o[pair[k] + 1])
            if jump_hit[k]:
                suspects.append(
                    {
                        _COL_TRACK: tid_i,
                        _COL_FRAME: b_f,
                        "reason": "centroid_jump",
                        "value": round(float(jump[k]), 2),
                    }
                )
            if area_hit[k]:
                suspects.append(
                    {
                        _COL_TRACK: tid_i,
                        _COL_FRAME: b_f,
                        "reason": "area_ratio",
                        "value": round(float(ratio[k]), 2),
                    }
                )

    # Mass conservation at division: Σ(daughter area@first) / (mother area@last).
    # A mother the jump gate cut is not checked, only counted: her rows here end
    # at her first jump, before the division her `last_frame` records, and the
    # area she divided at lies in a post-jump, possibly merged-mask segment this
    # layer does not read.
    n_mother_cut = 0
    # A recorded division L3 cannot read at all is counted, never checked: the gate
    # dropped the whole pre-jump piece of her mother or a daughter.
    n_unread = 0
    if {_COL_MOTHER, _COL_FIRST, _COL_LAST} <= set(df_auth.columns) and has_area:
        last_area: dict[int, float] = {}
        first_area: dict[int, float] = {}
        mother_of: dict[int, int] = {}
        # First/last area = the area at the FIRST file occurrence of the min/max
        # frame (what idxmin/idxmax returned); mother = the first non-NaN in file
        # order. Stable sorts reproduce both without a per-track pandas call.
        sub = pd.DataFrame(
            {
                "tid": tid_arr,
                "frame": pd.to_numeric(
                    df_auth.loc[ok, _COL_FRAME], errors="coerce"
                ).to_numpy(dtype=float),
                "area": pd.to_numeric(
                    df_auth.loc[ok, _COL_AREA], errors="coerce"
                ).to_numpy(dtype=float),
                "mother": pd.to_numeric(
                    df_auth.loc[ok, _COL_MOTHER], errors="coerce"
                ).to_numpy(dtype=float),
                "last": pd.to_numeric(
                    df_auth.loc[ok, _COL_LAST], errors="coerce"
                ).to_numpy(dtype=float),
            }
        )
        withf = sub[sub["frame"].notna()]
        asc = withf.sort_values(["tid", "frame"], kind="stable").drop_duplicates(
            "tid", keep="first"
        )
        desc = withf.sort_values(
            ["tid", "frame"], ascending=[True, False], kind="stable"
        ).drop_duplicates("tid", keep="first")
        first_area = {
            int(a): float(v) for a, v in zip(asc["tid"], asc["area"], strict=True)
        }
        last_area = {
            int(a): float(v) for a, v in zip(desc["tid"], desc["area"], strict=True)
        }
        # Cut = the last frame read lies before the track's recorded last frame.
        cut_tracks = {
            int(a)
            for a, f, rec in zip(desc["tid"], desc["frame"], desc["last"], strict=True)
            if np.isfinite(rec) and f < rec
        }
        withm = sub[sub["mother"].notna()].drop_duplicates("tid", keep="first")
        mother_of = {
            int(a): int(m) for a, m in zip(withm["tid"], withm["mother"], strict=True)
        }
        daughters_of: dict[int, list[int]] = {}
        for d, m in mother_of.items():
            daughters_of.setdefault(m, []).append(d)
        unread = _unread_divisions(df_auth if links is None else links, set(first_area))
        n_unread = len(unread)
        for m, ds in daughters_of.items():
            if m in unread:
                continue
            if len(ds) == 2 and m in last_area and last_area[m] > 0:
                if m in cut_tracks:
                    n_mother_cut += 1
                    continue
                tot = sum(first_area.get(d, 0.0) for d in ds)
                ratio = tot / last_area[m]
                mass_ratios.append(ratio)
                if (
                    ratio < _DIVISION_MASS_SUSPECT_BAND[0]
                    or ratio > _DIVISION_MASS_SUSPECT_BAND[1]
                ):
                    suspects.append(
                        {
                            _COL_TRACK: m,
                            _COL_FRAME: -1,
                            "reason": "division_mass",
                            "value": round(ratio, 2),
                        }
                    )

    # Cells-per-frame trajectory, as explicit [frame, count] pairs: a bare count
    # list loses the frame identity and plots every position from 0.
    cells_per_frame: list[list[int]] = []
    if _COL_FRAME in df_auth.columns:
        frame_num = pd.to_numeric(df_auth[_COL_FRAME], errors="coerce")
        counts = df_auth[_COL_TRACK].groupby(frame_num).count().sort_index()
        cells_per_frame = [[int(f), int(n)] for f, n in counts.items()]

    lengths = list(track_lengths.values())
    n_tracks = len(lengths)
    n_short = sum(1 for v in lengths if v < min_track_frames)
    summary = {
        "n_tracks": n_tracks,
        "median_track_length": float(np.median(lengths)) if lengths else 0.0,
        "fragmentation_rate": (n_short / n_tracks) if n_tracks else 0.0,
        "median_cell_radius_px": median_radius,
        "n_id_switch_jumps": n_jump_switches,
        "n_area_switches": n_area_switches,
        "n_divisions": len(mass_ratios),
        "n_divisions_mother_cut": n_mother_cut,
        "n_divisions_unread": n_unread,
        "mass_conservation_median": float(np.median(mass_ratios))
        if mass_ratios
        else float("nan"),
        "n_suspect_tracks": len({s[_COL_TRACK] for s in suspects}),
    }
    return summary, suspects, mass_ratios, cells_per_frame


def _unread_divisions(links: pd.DataFrame, read: set[int]) -> set[int]:
    """The mothers of recorded two-daughter divisions with a cell not in ``read``.

    A division is recorded by either link direction, a daughter's
    ``trackID_mother`` or the mother's ``trackID_d1`` / ``trackID_d2``: the jump
    gate's truncate policy deletes the rows it drops, so a dropped cell's division
    survives only in the links of the cells kept.

    Args:
        links: A lineage per-cell table keyed by the lineage track id.
        read: The lineage track ids L3 read rows of.
    """
    if _COL_TRACK not in links.columns:
        return set()
    tid = pd.to_numeric(links[_COL_TRACK], errors="coerce")
    pairs: list[pd.DataFrame] = []
    if _COL_MOTHER in links.columns:
        mom = pd.to_numeric(links[_COL_MOTHER], errors="coerce")
        ok = tid.notna() & mom.notna()
        pairs.append(
            pd.DataFrame({"m": mom[ok].astype(np.int64), "d": tid[ok].astype(np.int64)})
        )
    for col in (_COL_D1, _COL_D2):
        if col in links.columns:
            dau = pd.to_numeric(links[col], errors="coerce")
            ok = tid.notna() & dau.notna()
            pairs.append(
                pd.DataFrame(
                    {"m": tid[ok].astype(np.int64), "d": dau[ok].astype(np.int64)}
                )
            )
    if not pairs:
        return set()
    recorded = pd.concat(pairs, ignore_index=True).drop_duplicates()
    recorded = recorded[recorded.groupby("m")["d"].transform("size") == 2]
    seen = np.fromiter(read, dtype=np.int64, count=len(read))
    missing = ~recorded["m"].isin(seen) | ~recorded["d"].isin(seen)
    return {int(m) for m in recorded.loc[missing, "m"].unique()}


# ---------------------------------------------------------------------------
# Per-position worker
# ---------------------------------------------------------------------------


def _read_csv_table(path: Path, *, raise_unreadable: bool = False) -> pd.DataFrame:
    """A lineage table as written, the jump gate's segment ids untouched.

    An absent table is an empty one. With ``raise_unreadable``, one that is there
    but cannot be read raises a `ValueError` naming it: read as empty, the fitted
    table fell back to the raw one and the verdict said TRUSTWORTHY over a table
    nothing had checked.
    """
    if not path.exists():
        return pd.DataFrame()
    try:
        return pd.read_csv(path)
    except (ValueError, OSError) as exc:
        logger.warning("Could not read %s: %s", path, exc)
        if raise_unreadable:
            raise ValueError(f"could not read {path.name}: {exc}") from exc
        return pd.DataFrame()


def _read_csv_safe(path: Path, *, raise_unreadable: bool = False) -> pd.DataFrame:
    # QC checks lineage links and recomputes per-cell geometry, so it needs the
    # original lineage trackID: growth_analysis's split jump-gate policy renumbers
    # trackID per segment while trackID_mother/_d1/_d2 still name pre-split tracks.
    return restore_track_identity(
        _read_csv_table(path, raise_unreadable=raise_unreadable), pre_jump_only=True
    )


#: Which kept jump-gate segment of a lineage track a row belongs to: 0 is the track
#: up to its first jump (the whole track when it never jumped), k >= 1 the k-th
#: segment after one. Carried by the recompute's flags and the montage index.
_COL_SEGMENT = "segment_index"
#: The gate's own id for one segment (the on-disk trackID), which growth_analysis
#: fitted each segment's rates on. Internal to `_segment_view`'s callers.
_COL_SEGMENT_ID = "_segment_id"


def _segment_view(df: pd.DataFrame) -> pd.DataFrame:
    """The cleaned table with EVERY kept jump-gate segment, keyed for QC.

    ``trackID`` becomes the label-stack id (``label_stack_ids``: the lineage id, the
    h5 label), ``segment_index`` the segment (0 when the table predates the gate or
    the track never jumped) and ``_segment_id`` the gate's per-segment id. Rows of a
    segment too short to keep (``segment_index`` -1) are dropped: they keep the
    original id, so pieces on either side of a jump would otherwise join into one
    series. `_read_csv_safe`'s view is this one's segment 0.
    """
    if df.empty or _COL_TRACK not in df.columns:
        return df
    out = df.copy()
    out[_COL_SEGMENT_ID] = out[_COL_TRACK]
    seg = (
        pd.to_numeric(out[_COL_SEGMENT], errors="coerce").fillna(0).astype(int)
        if _COL_SEGMENT in out.columns
        else pd.Series(0, index=out.index)
    )
    out[_COL_SEGMENT] = seg
    out[_COL_TRACK] = label_stack_ids(out)
    if "source_trackID" in out.columns:
        out = out.drop(columns=["source_trackID"])
    return out[out[_COL_SEGMENT] >= 0]


def _montage_candidates(
    seg_qc: pd.DataFrame,
    seg_means: pd.Series | None,
    *,
    min_track_frames: int,
    pos: int,
    channel: str,
    growth_source: str,
    track_flagged: set[Any],
    segment_flagged: set[Any],
) -> list[dict[str, Any]]:
    """One montage candidate per kept jump-gate segment of ``seg_qc``.

    Ordered by (lineage id, segment), so a table with no jump lists its tracks
    in id order. One grouped pass over the table, where there was a slice per
    segment: a segment's growth is ``seg_means`` at the gate's id of
    its first row, and it divided when any of its rows records a division.
    """
    out: list[dict[str, Any]] = []
    if seg_qc.empty:
        return out
    group_no = (
        pd.to_numeric(
            seg_qc.groupby([_COL_TRACK, _COL_SEGMENT]).ngroup(), errors="coerce"
        )
        .fillna(-1)
        .to_numpy(dtype=np.int64)
    )
    in_group = group_no >= 0
    groups, first_row, n_rows = np.unique(
        group_no[in_group], return_index=True, return_counts=True
    )
    if not groups.size:
        return out
    tids = seg_qc[_COL_TRACK].to_numpy()[in_group][first_row].tolist()
    segs = seg_qc[_COL_SEGMENT].to_numpy()[in_group][first_row].tolist()
    gate_ids = seg_qc[_COL_SEGMENT_ID].to_numpy()[in_group][first_row].tolist()
    mean_of: dict[Any, float] = {}
    if seg_means is not None:
        mean_of = dict(zip(seg_means.index.tolist(), seg_means.tolist(), strict=True))
    divided = np.zeros(groups.size, dtype=bool)
    if _COL_SPLIT in seg_qc.columns:
        # A missing value under a nullable dtype is no division, as `.any()` read it.
        is_split = (
            (pd.to_numeric(seg_qc[_COL_SPLIT], errors="coerce") == 1)
            .fillna(False)
            .to_numpy(dtype=bool)
        )
        # groups is 0..n-1 without a gap: ngroup numbers only groups with a row.
        divided = np.bincount(group_no[in_group & is_split], minlength=groups.size) > 0
    for tid, seg, gate_id, n, has_division in zip(
        tids, segs, gate_ids, n_rows.tolist(), divided.tolist(), strict=True
    ):
        try:
            tid_i, seg_i = int(tid), int(seg)
        except (TypeError, ValueError):
            continue
        if n < min_track_frames:
            continue
        out.append(
            {
                "pos": pos,
                "channel": channel,
                "trackID": tid_i,
                _COL_SEGMENT: seg_i,
                "growth": float(mean_of.get(gate_id, float("nan"))),
                "growth_source": growth_source,
                "divided": has_division,
                "flagged": tid_i in track_flagged or (tid_i, seg_i) in segment_flagged,
                "n_frames": n,
            }
        )
    return out


# ---------------------------------------------------------------------------
# Resume ([INV-21]) — a per-job result cache
# The record IS the output: a job returns an in-memory dict aggregated into the
# split's summaries, so there is no per-job file to skip on; the cache is validated.
_DQ_CACHE_DIR_NAME = "_jobs"

#: data_quality validates every cell: whole chamber only. The
#: token goes into every figure and table name before the split's; the verdict
#: JSON keeps its name, which every reader of the verdict knows.
_SCOPE_SUFFIX = scope_file_suffix(WHOLE_CHAMBER)


def _narrowed_by_run(config: Mapping[str, Any], source_dir: Path) -> bool:
    """Whether ``--positions`` narrowed this run away from the experiment.

    True when the CLI's per-run override (`FILE_POSITIONS_KEY` beside it) selects
    another set of tracked positions than the config FILE does. Such a run is not
    the experiment's QC, so its outputs go to `SELECTED_POSITIONS_DIR_NAME` and
    the experiment-wide verdict the study readers trust is left alone (
    user 2026-11-22). A file-level ``positions.selected`` is the experiment's own
    scope, a deliberate choice like the ``qc_positions`` sample, and writes the
    base; so does ``--positions`` naming exactly what the file selects.
    """
    if FILE_POSITIONS_KEY not in config:
        return False
    tracking_root = _resolve_tracking_root(source_dir)
    if tracking_root is None:
        return False

    def _tracked(selected: list[int]) -> set[int]:
        return {
            p
            for p, _d in _discover_tracking_positions(
                tracking_root, selected or None, config=config
            )
        }

    return _tracked(_resolve_positions_int(config)) != _tracked(
        _file_positions_int(config)
    )


def _dq_base_out(config: Mapping[str, Any], source_dir: Path, *, test: bool) -> Path:
    """``whole_chamber/data_quality/``, the one door to this run's output root:
    under ``Verifications/`` in test mode ([INV-24]), and
    ``whole_chamber/data_quality_selected_positions/`` for a run ``--positions``
    narrowed (`_narrowed_by_run`). Run, verify and the resume preview
    all resolve it here, so each reads the tree its run wrote ([INV-11])."""
    base = source_dir / ANALYSIS_DIR_NAME
    if test:
        base = base / VERIFICATIONS_DIR_NAME
    name = (
        SELECTED_POSITIONS_DIR_NAME
        if _narrowed_by_run(config, source_dir)
        else DATA_QUALITY_DIR_NAME
    )
    return analysis_output_dir(base, WHOLE_CHAMBER, name)


# Bump this when a record's content or meaning changes. An older record is then a cache
# miss, so it can never vouch for what it did not measure ([INV-21]). 2:
# `cells_per_frame` as [frame, count] pairs. 3: `parity_coverage`,
# `parity_source`. 4: `mass_ratios`. 5: growth recompute and
# montage candidates per jump-gate segment. 6:
# `n_divisions_mother_cut`. 7: `n_divisions_unread`. 8: a job
# whose lineage table cannot be read has no result.
_DQ_CACHE_SCHEMA = 8


def _dq_cache_name(pos_num: int, channel: str) -> str:
    """One cache file per (position, channel) — the unit a job is dispatched on.

    Canonical channel casing, so the audit's lower-case-channel-token rule reads
    this the same way it reads every real output.
    """
    return f"{position_name(pos_num)}_{channel}.json.gz"


def _dq_resume_inputs(
    lineage_dir: Path, channel: str, source_dir: Path, config: Mapping[str, Any]
) -> list[Path]:
    """What one QC job is derived from — identity only; `fingerprint_inputs` stats these.

    All four layers are covered, which matters because they read different things:
    L1/L2a/L3 read the lineage dir, and L2b re-derives from the ORIGINAL TIFFs and
    masks. Omitting the latter would let a position re-segmented under an
    already-QC'd lineage table resume — and L2b exists precisely to catch source
    and h5 disagreeing, so it is the one input that must not be assumed stable.

    The mask/TIFF directories are listed rather than resolved through
    `_collect_seg_masks`: that helper reads `tracking_manifest.json` to decide
    WHICH masks belong to the split, so the manifest is itself an input and is
    included, and a whole-directory listing is a superset of any subset it would
    pick. A superset is the safe direction — it can only invalidate too eagerly.
    """
    lin = lineage_files(lineage_dir)
    out: list[Path] = [
        lin.raw_csv,
        lin.updated_csv,
        # The h5 AND the frame-index sidecar beside it: L2a resolves each CSV
        # row's absolute frame with `load_frame_index`, which reads
        # `lineage_manifest.json` when the h5 has no `frames` dataset. A
        # sidecar-only backfill changes which cells must be compared while all
        # four recorded files stay byte-identical.
        *frame_index_inputs(lin.tracks_h5),
        # `_collect_seg_masks` reads this to restrict a split to its own frames.
        lineage_dir.parent / TRACKING_MANIFEST_NAME,
    ]
    # The growth recompute fits on these recorded times: a rebuilt
    # record changes the result while every lineage file stays the same.
    tiff_root = _tiff_root(config, source_dir)
    if tiff_root is not None:
        out.append(tiff_root / FRAME_TIMES_NAME)
    dirs = _resolve_l2b_source_dirs(lineage_dir, channel, source_dir, config)
    if dirs is not None:
        tiff_channel_dir, seg_channel_dir, pos_name = dirs
        for d in (tiff_channel_dir, seg_channel_dir):
            # An unreadable dir degrades to "no inputs from here", which can only
            # invalidate — never wrongly authorise a skip.
            with contextlib.suppress(OSError):
                # Not junk or a temp: Finder must not re-run a stage.
                out += [p for p in d.iterdir() if is_real_data_file(p)]
        # Presence flips `stab_uncached`, and its CONTENT re-registers every raw
        # frame — so it is an input, not a parameter.
        out.append(_stab_sidecar_path(_tiff_root(config, source_dir), pos_name, config))
    return out


def _position_frame_minutes(
    config: Mapping[str, Any] | None, source_dir: str | Path | None, pos_num: int
) -> dict[int, float] | None:
    """This position's recorded acquisition minutes (``Tiff/_frame_times.json``),
    or ``None`` when there is no record — the constant interval then, exactly as
    ``growth_analysis`` falls back."""
    if config is None or source_dir is None:
        return None
    tiff_root = _tiff_root(config, Path(source_dir))
    if tiff_root is None:
        return None
    return load_frame_minutes(tiff_root, chamber_aliases(config)).get(int(pos_num))


def _dq_resume_params(
    params: Mapping[str, Any],
    config: Mapping[str, Any],
    lineage_dir: Path,
    channel: str,
    source_dir: Path,
) -> dict[str, Any]:
    """Everything that changes a job's RESULT without changing any input file.

    `params` is the stage's own tunable set (sample counts, tolerances, the jump
    factor, pixel size). The crop and stabilisation RECTS are added because L2b
    re-applies them to the raw frame before correlating: change a rect and the
    correlation moves while every file on disk stays exactly as it was.

    The rects are hashed, never the resolved shifts — `_load_stab_shifts`
    recomputes ECC on a cache miss, so resolving one here would turn a resume
    check into minutes of compute. Same choice `segmentation` and `lineage` made.
    """
    out: dict[str, Any] = dict(params)
    dirs = _resolve_l2b_source_dirs(lineage_dir, channel, source_dir, config)
    if dirs is not None:
        pos_name = dirs[2]
        out["crop_roi"] = _crop_roi_from_config(config, pos_name)
        out["stab_rect"] = _stab_rect_from_config(config, pos_name)
        out.update(_rotation_record(config, pos_name))
    return out


class _DqResume(NamedTuple):
    """Everything the resume check and the record-write both need, resolved once."""

    path: Path
    inputs: list[Path]
    params: dict[str, Any]


def _dq_resume_context(
    job: tuple[int, str, Path],
    *,
    params: Mapping[str, Any],
    config: Mapping[str, Any],
    source_dir: str,
    cache_dir: Path,
) -> _DqResume:
    """Resolve one job's cache path, input identity and content-affecting params."""
    pos_num, channel, lineage_dir = job
    src = Path(source_dir)
    return _DqResume(
        path=cache_dir / _dq_cache_name(pos_num, channel),
        inputs=_dq_resume_inputs(lineage_dir, channel, src, config),
        params=_dq_resume_params(params, config, lineage_dir, channel, src),
    )


def _dq_cache_load(path: Path) -> dict[str, Any] | None:
    """Return the previous run's record for one job, or None to recompute the job.

    None covers an absent record, an unreadable one and one written under another
    `_DQ_CACHE_SCHEMA`. A damaged record must never let a job be skipped.

    Keep ``EOFError`` in the handler. A gzip stream cut short raises it, and it is
    neither an `OSError` nor a `ValueError`. Without it, a record shortened by a copy, a
    network share or a restored backup would fail the job and `preview_resume` instead
    of being recomputed.

    An absent record is the ordinary first run and logs nothing. An unreadable one logs
    a warning, because a cache that can never be read looks like a stage that never
    resumes.
    """
    try:
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return None
    except (OSError, ValueError, EOFError) as exc:
        logger.warning(
            "data_quality: unreadable resume record %s (%s: %s) — recomputing",
            path.name,
            type(exc).__name__,
            exc,
        )
        return None
    if not isinstance(data, dict) or data.get("schema_version") != _DQ_CACHE_SCHEMA:
        return None
    return data


def _dq_result_to_cache(result: Mapping[str, Any]) -> dict[str, Any]:
    """JSON-safe view of a job result (the one non-JSON member is a DataFrame)."""
    out = {k: v for k, v in result.items() if k != "parity_scatter"}
    scatter = result.get("parity_scatter")
    out["parity_scatter"] = (
        {str(c): scatter[c].tolist() for c in scatter.columns}
        if isinstance(scatter, pd.DataFrame) and not scatter.empty
        else {}
    )
    return out


def _dq_result_from_cache(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Rebuild a job result from its cached form — the inverse of the above."""
    out = dict(payload)
    scatter = out.get("parity_scatter")
    out["parity_scatter"] = (
        pd.DataFrame(scatter)
        if isinstance(scatter, dict) and scatter
        else pd.DataFrame()
    )
    return out


def _dq_json_default(obj: Any) -> Any:
    """Serialise what `json` cannot, and REFUSE what neither of us understands.

    The obvious `default=str` is a silent-corruption trap: a numpy scalar is not
    JSON-serializable, so it would be written as the STRING ``"3.14"`` and read
    back as a string, changing a summary column's dtype without any error. Today
    the job result carries no numpy leaves (every layer casts through
    `float`/`int`/`bool` — verified on real data), which is exactly why the
    failure would go unnoticed if one ever appeared. Converting is correct;
    raising for anything else turns a future surprise into a skipped cache entry
    (a slow correct run) rather than a wrong number.
    """
    if isinstance(obj, np.generic):
        return obj.item()
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    raise TypeError(f"data_quality cache: refusing to serialise {type(obj)!r}")


def _dq_cache_save(
    path: Path, fingerprint: Mapping[str, str], result: Mapping[str, Any]
) -> None:
    """Write one job's record, atomically and last.

    Atomic because a job killed mid-write must leave either the previous record
    or none — never a truncated one that a later run would have to guess about.
    Best-effort: a cache that cannot be written costs the next run its resume,
    which is a slow correct run, so it must not fail the job that computed it.
    """
    payload = {
        "schema_version": _DQ_CACHE_SCHEMA,
        "stage": "data_quality",
        "fingerprint": dict(fingerprint),
        "result": _dq_result_to_cache(result),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    # A UNIQUE temp name, as `save_json_atomic` uses: the execution layer may re-execute a job
    # (a retry after a worker death), and two writers sharing one fixed
    # `<name>.tmp` could interleave into a file that `os.replace` then publishes
    # whole. Per-writer temp + atomic rename makes a duplicate run idempotent.
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        os.close(fd)
        with gzip.open(tmp, "wt", encoding="utf-8") as fh:
            json.dump(payload, fh, default=_dq_json_default)
        os.replace(tmp, path)
    except (OSError, ValueError, TypeError) as exc:
        logger.warning("data_quality: could not cache %s: %s", path.name, exc)
        with contextlib.suppress(OSError):
            os.unlink(tmp)


def _data_quality_job(
    job: tuple[int, str, Path],
    *,
    params: dict[str, Any],
    config: Mapping[str, Any] | None = None,
    source_dir: str | None = None,
    cache_dir: Path | None = None,
) -> dict[str, Any]:
    """Module-level (picklable) worker: validate one (position, channel).

    ``config`` + ``source_dir`` are bound for L2b (source-TIFF re-registration);
    they are optional so the worker degrades gracefully (L2b skipped) when not
    provided. ``cache_dir`` enables resume ([INV-21]); omit it to always compute.

    The resume check runs HERE rather than on the driver, and that is a
    measurement rather than a preference: the fingerprint's cost is two directory
    listings (~3.6 s each over cold CIFS), so 66 of them taken serially on the
    driver would add minutes to a run that resumes nothing. In the worker they
    are parallel and overlap the jobs that do re-run. Same reasoning as
    ``lineage``.
    """
    pos_num, channel, lineage_dir = job
    resume: _DqResume | None = (
        _dq_resume_context(
            job,
            params=params,
            config=config,
            source_dir=source_dir,
            cache_dir=cache_dir,
        )
        if cache_dir is not None and config is not None and source_dir is not None
        else None
    )
    if resume is not None:
        cached = _dq_cache_load(resume.path)
        decision = item_is_complete(
            resume.path.parent,
            resume.path.name,
            {resume.path.name: cached["fingerprint"]}
            if cached and isinstance(cached.get("fingerprint"), Mapping)
            else None,
            inputs=resume.inputs,
            params=resume.params,
            force=force_recompute(config or {}),
        )
        log_resume_decision(
            f"data_quality {display_position_number(config, pos_num)}/{channel}",
            decision,
        )
        if decision.complete and cached is not None:
            out = _dq_result_from_cache(cached.get("result") or {})
            # A resumed job reports the counts recorded in its record, never 0 —
            # every summary this stage writes is aggregated from these dicts, so a
            # thinned one silently shrinks a table instead of failing.
            out["resumed"] = True
            return out
    lin = lineage_files(lineage_dir)
    # Either table unreadable fails the job: it lands in `jobs_without_result` and
    # the verdict reads REVIEW NEEDED. Only an ABSENT one falls back.
    df_auth = _read_csv_safe(lin.raw_csv, raise_unreadable=True)
    # As written (every jump-gate segment, the gate's ids) for the growth recompute
    # and the montage candidates; re-keyed, pre-jump only, for everything else.
    df_updated_all = _read_csv_table(lin.updated_csv, raise_unreadable=True)
    df_updated = restore_track_identity(df_updated_all, pre_jump_only=True)
    # Fall back to the consumed file if the authoritative one is absent. Which
    # table answered is recorded, because the cleaned one is a deliberate SUBSET:
    # under the fallback the h5 legitimately holds cells the CSV dropped, so the
    # recomputed-side unmatched count must not be read as a fault.
    parity_source = _PARITY_SOURCE_AUTH
    if df_auth.empty and not df_updated.empty:
        df_auth = df_updated
        parity_source = _PARITY_SOURCE_CLEANED
    # L3 tracking QC and the L4 montage validate the CLEANED table downstream consumes
    # (track_output_strack_updated.csv): QC-ing raw STRACK over-reports faults (every
    # division flagged bad-mass). L3 reads it as a subset of the raw table with
    # trackIDs+frames preserved: `_read_csv_safe` re-keys the jump gate's fresh
    # segment ids onto source_trackID and keeps the pre-jump segment.
    # The montage draws from every segment (`_segment_view`), still keyed by
    # that lineage id, so its `flagged` (df_auth's flags) and the h5 `labels`
    # overlay name the same cell. L1 + L2 parity stay on df_auth (CSV↔h5).
    df_qc = df_updated if not df_updated.empty else df_auth

    result: dict[str, Any] = {
        "pos": pos_num,
        "channel": channel,
        "ok": False,
        "flags": [],
        "invariants": {},
        "parity": {},
        "parity_coverage": {},
        "parity_source": parity_source,
        "parity_scatter": pd.DataFrame(),
        "parity_l2b": {},
        "tracking": {},
        "suspects": [],
        "montage": [],
    }
    if df_auth.empty:
        return result

    # ---- Layer 2 (load h5 once; needed for the frame shape too) ----
    images = labels = None
    frame_shape: tuple[int, int] | None = None
    if not params["test"]:
        images = open_h5_frames(lin.tracks_h5, "images")
        labels = open_h5_frames(lin.tracks_h5, "labels")
        if images is not None and images.ndim == 3 and images.shape[0] > 0:
            frame_shape = (int(images.shape[1]), int(images.shape[2]))

    report_job_progress(1, _QC_STEPS)  # h5 loaded

    # ---- Layer 1: invariants ----
    flags: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    g_flags, g_counts = _geometry_invariants(df_auth, frame_shape)
    flags += g_flags
    counts.update(g_counts)
    l_flags, l_counts = _lineage_invariants(df_auth)
    flags += l_flags
    counts.update(l_counts)
    if not df_updated_all.empty:
        gr_flags, gr_counts = _growth_recompute_parity(
            df_updated_all,
            min_image_number=params["min_image_number"],
            pixel_size=params["pixel_size_um"],
            dt_min=params["time_between_images_min"],
            frame_minutes=_position_frame_minutes(config, source_dir, pos_num),
        )
        flags += gr_flags
        counts.update(gr_counts)
    for f in flags:
        f["pos"] = pos_num
        f["channel"] = channel
    result["flags"] = flags
    result["invariants"] = counts

    report_job_progress(2, _QC_STEPS)

    # ---- Layer 2: parity ----
    # Test mode skips L2a by design and records nothing; outside it the job ALWAYS
    # records a coverage verdict, including the unreadable-h5 case. A job that
    # quietly produced no comparison used to leave no row at all, so a split with
    # one healthy position and one unreadable h5 reported L2a evaluated and passing
    # on half the scope it claimed.
    if not params["test"]:
        stacks_ok = images is not None and labels is not None and labels.ndim == 3
        if not stacks_ok:
            result["parity_coverage"] = {
                **{k: 0 for k in _PARITY_COVERAGE_COLS},
                "evaluated": False,
                "reason": "no readable 3-D images/labels in tracking_strack.h5",
            }
        else:
            assert labels is not None
            try:
                planes = _window_plane_indices(lin, labels.shape[0])
                sample = [
                    planes[i]
                    for i in _sample_frame_indices(
                        len(planes), params["parity_sample_frames"]
                    )
                ]
                diffs, scatter, coverage = _parity_from_h5(
                    df_auth,
                    images,
                    labels,
                    sample,
                    load_frame_index(lin.tracks_h5),
                )
                result["parity"] = diffs
                result["parity_scatter"] = scatter
                result["parity_coverage"] = coverage
            except Exception as exc:  # noqa: BLE001 - besteffort
                logger.warning(
                    "Parity (L2a) failed for %s/%s: %s",
                    display_position_number(config, pos_num),
                    channel,
                    exc,
                )
                result["parity_coverage"] = {
                    **{k: 0 for k in _PARITY_COVERAGE_COLS},
                    "evaluated": False,
                    "reason": f"L2a raised: {exc}",
                }

    report_job_progress(3, _QC_STEPS)

    # ---- Layer 2b: source-TIFF re-registration parity (best-effort) ----
    if (
        not params["test"]
        and images is not None
        and labels is not None
        and labels.ndim == 3
        and config is not None
        and source_dir is not None
    ):
        try:
            result["parity_l2b"] = _parity_from_source(
                images,
                labels,
                # A cut's masks are the whole movie's, listed by the root's
                # tracking record; it samples its own planes.
                lineage_dir=lin.stacks_dir or lin.lineage_dir,
                channel=channel,
                planes=_window_plane_indices(lin, labels.shape[0]),
                source_dir=Path(source_dir),
                config=config,
                n_sample=min(params["parity_sample_frames"], _L2B_MAX_SAMPLE_FRAMES),
            )
        except Exception as exc:  # noqa: BLE001 - besteffort
            logger.warning(
                "Parity (L2b) failed for %s/%s: %s",
                display_position_number(config, pos_num),
                channel,
                exc,
            )

    report_job_progress(4, _QC_STEPS)

    # ---- Layer 3: tracking QC (on the cleaned, analysed table) ----
    # Divisions are counted against the table with every segment: the
    # pre-jump view holds no row, and often no link, of a cell the gate dropped.
    # Its ids and links only, so the copy stays small.
    link_cols = [
        c
        for c in (_COL_TRACK, "source_trackID", _COL_MOTHER, _COL_D1, _COL_D2)
        if c in df_updated_all.columns
    ]
    tqc, suspects, mass, _cpf = _tracking_qc(
        df_qc,
        min_track_frames=params["min_track_frames"],
        id_switch_jump_factor=params["id_switch_jump_factor"],
        area_ratio_max=params["area_ratio_max"],
        links=(
            restore_track_identity(df_updated_all[link_cols], pre_jump_only=False)
            if not df_updated_all.empty
            else None
        ),
    )
    result["tracking"] = tqc
    for s in suspects:
        s["pos"] = pos_num
        s["channel"] = channel
    result["suspects"] = suspects
    result["cells_per_frame"] = _cpf
    # The per-division ratios themselves, not just their count and median. They
    # were computed here and DROPPED (`_mass`), so the aggregator built an empty
    # list and the mass-conservation panel printed "No divisions detected" on
    # every experiment — beside a CSV reporting real divisions and a finite
    # median. Plain floats, so the cache needs no converter.
    result["mass_ratios"] = [float(v) for v in mass]

    # ---- Layer 4: montage candidate metadata (rendered in main thread) ----
    # One candidate per kept jump-gate segment: a post-jump segment carries
    # its own rate downstream, so it is drawn on its own frames. Geometry and lineage
    # flags name a whole lineage track, so they flag every segment of it; a recompute
    # flag names one segment and flags only that one.
    track_flagged = {
        f[_COL_TRACK]
        for f in flags
        if f.get(_COL_TRACK, -1) >= 0 and f.get("rule") != "growth_rate_recompute"
    }
    segment_flagged = {
        (f[_COL_TRACK], f.get(_COL_SEGMENT, 0))
        for f in flags
        if f.get("rule") == "growth_rate_recompute"
    }
    montage: list[dict[str, Any]] = []
    seg_qc = _segment_view(df_updated_all if not df_updated_all.empty else df_auth)
    if _COL_TRACK in seg_qc.columns and _COL_AREA in seg_qc.columns:
        # The growth column is growth_analysis's. `reanalyse` runs data_quality
        # after it, but the column is still absent when data_quality
        # runs on its own before growth_analysis has written the cleaned table
        # (the raw STRACK table stands in). Without a rank the two growth categories of the montage draw
        # never fire and the fill takes the head of the table — trackIDs 2, 3,
        # 4, 5 of Pos01, whatever the experiment. Rank by the slope of
        # ln(area) per segment instead, and SAY which source ranked the draw.
        if _COL_GROWTH in seg_qc.columns:
            seg_means: pd.Series | None = (
                pd.to_numeric(seg_qc[_COL_GROWTH], errors="coerce")
                .groupby(seg_qc[_COL_SEGMENT_ID])
                .mean()
            )
            growth_source = MONTAGE_GROWTH_SLIDING_WINDOW
        else:
            seg_means = _ln_area_slope_per_track(
                seg_qc.assign(**{_COL_TRACK: seg_qc[_COL_SEGMENT_ID]})
            )
            growth_source = MONTAGE_GROWTH_LN_AREA_PROXY
        montage = _montage_candidates(
            seg_qc,
            seg_means,
            min_track_frames=params["min_track_frames"],
            pos=pos_num,
            channel=channel,
            growth_source=growth_source,
            track_flagged=track_flagged,
            segment_flagged=segment_flagged,
        )
    result["montage"] = montage

    result["ok"] = True
    # Written LAST and only on the successful path: a job that returned early
    # (no lineage table) is cheap to redo and recording it would let an absent
    # input look like a settled answer.
    if resume is not None:
        _dq_cache_save(
            resume.path,
            item_fingerprint(inputs=resume.inputs, params=resume.params),
            result,
        )
    return result


# ---------------------------------------------------------------------------
# Plotting (main thread, OO Figure — [INV-12])
# ---------------------------------------------------------------------------


def _channel_color(channel: str, color_map: dict[str, str]) -> str:
    return channel_colour(color_map, channel)


def _plot_parity_scatter(
    scatter_by_channel: dict[str, pd.DataFrame],
    out: Path,
    color_map: dict[str, str],
    suffix: str = "",
) -> list[str]:
    """CSV-vs-recomputed scatter (area + intensity) per channel."""
    written: list[str] = []
    for ch, sc in scatter_by_channel.items():
        if sc.empty:
            continue
        fig = Figure(figsize=(10, 4.5))
        axes = fig.subplots(1, 2)
        colour = _channel_color(ch, color_map)
        panels = [
            (
                _COL_AREA,
                f"{_COL_AREA}_rc",
                "CSV area (px)",
                "Recomputed area (px)",
                "Area",
            ),
            (
                _COL_IMEAN,
                f"{_COL_IMEAN}_rc",
                "CSV intensity",
                "Recomputed intensity",
                "Intensity",
            ),
        ]
        drew = False
        for ax, (xc, yc, xl, yl, title) in zip(axes, panels, strict=True):
            if xc not in sc.columns or yc not in sc.columns:
                ax.set_visible(False)
                continue
            x = pd.to_numeric(sc[xc], errors="coerce").to_numpy(dtype=float)
            y = pd.to_numeric(sc[yc], errors="coerce").to_numpy(dtype=float)
            m = np.isfinite(x) & np.isfinite(y)
            if m.sum() == 0:
                ax.set_visible(False)
                continue
            ax.scatter(x[m], y[m], s=5, alpha=0.3, color=colour, edgecolors="none")
            lo = float(min(x[m].min(), y[m].min()))
            hi = float(max(x[m].max(), y[m].max()))
            ax.plot([lo, hi], [lo, hi], "k--", linewidth=0.8, alpha=0.6)
            ax.set_xlabel(xl)
            ax.set_ylabel(yl)
            ax.set_title(
                _fit_title(
                    ax,
                    f"{channel_legend(color_map, ch)} {title} parity (n = {int(m.sum())})",
                )
            )
            drew = True
        if not drew:
            continue
        fig.tight_layout()
        fname = f"data_quality_parity_{ch}{suffix}.png"
        _save_figure_atomic(fig, out / fname, dpi=PLOT_DPI)
        written.append(fname)
    return written


def _cells_per_frame_pairs(series: Any) -> list[list[int]]:
    """``series`` as ``[frame, count]`` pairs, or ``[]`` when it is not one.

    A bare list of counts (the shape from before absolute frame numbers were kept) is REFUSED rather than re-indexed from 0: that position would be drawn
    at invented frames.
    """
    if not isinstance(series, (list, tuple)):
        return []
    out: list[list[int]] = []
    for item in series:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            return []
        out.append([int(item[0]), int(item[1])])
    return out


def _plot_tracking_qc(
    tracking_rows: pd.DataFrame,
    mass_ratios: list[float],
    cells_per_frame: dict[str, Any],
    out: Path,
    suffix: str = "",
) -> list[str]:
    """Four-panel tracking-QC figure."""
    if tracking_rows.empty:
        return []
    fig = Figure(figsize=(14, 4.2))
    axes = fig.subplots(1, 4)

    # 1) track-length distribution
    ax = axes[0]
    lengths = pd.to_numeric(
        tracking_rows.get("median_track_length"), errors="coerce"
    ).dropna()
    if not lengths.empty:
        ax.hist(
            lengths.to_numpy(dtype=float),
            bins=min(20, max(3, len(lengths))),
            color="#4C72B0",
            alpha=0.8,
        )
    ax.set_xlabel("Median track length (frames)")
    ax.set_ylabel("Pos×channel")
    ax.set_title(_fit_title(ax, "Track length"))

    # 2) fragmentation / id-switch rate
    ax = axes[1]
    frag = pd.to_numeric(
        tracking_rows.get("fragmentation_rate"), errors="coerce"
    ).dropna()
    if not frag.empty:
        ax.hist(
            frag.to_numpy(dtype=float),
            bins=min(20, max(3, len(frag))),
            color="#C44E52",
            alpha=0.8,
        )
    ax.set_xlabel("Fragmentation rate")
    ax.set_ylabel("Pos×channel")
    ax.set_title(_fit_title(ax, "Short-track fraction"))

    # 3) mass conservation at division
    ax = axes[2]
    if mass_ratios:
        ax.hist(
            np.asarray(mass_ratios, dtype=float), bins=30, color="#55A868", alpha=0.8
        )
        ax.axvline(1.0, color="k", linewidth=0.8, linestyle="--")
    else:
        # Say why the panel is empty: matplotlib's default 0-1 axes would read as "every
        # ratio fell outside the range". When the summary counts divisions that this
        # panel could not plot, the panel must say that, and not "no
        # divisions". Do not draw a histogram of per-position medians here
        # instead: it is a different quantity under the same label.
        counted = (
            pd.to_numeric(tracking_rows.get("n_divisions"), errors="coerce")
            .fillna(0)
            .sum()
            if "n_divisions" in tracking_rows.columns
            else 0
        )
        # Divisions left unchecked because the jump gate cut the mother.
        cut = (
            pd.to_numeric(tracking_rows.get("n_divisions_mother_cut"), errors="coerce")
            .fillna(0)
            .sum()
            if "n_divisions_mother_cut" in tracking_rows.columns
            else 0
        )
        # And those it could not read: a cell's pre-jump piece was dropped.
        unread = (
            pd.to_numeric(tracking_rows.get("n_divisions_unread"), errors="coerce")
            .fillna(0)
            .sum()
            if "n_divisions_unread" in tracking_rows.columns
            else 0
        )
        unchecked = [
            text
            for n, text in (
                (
                    cut,
                    f"{int(cut)} division(s) not checked\n(mother cut by the jump gate)",
                ),
                (unread, f"{int(unread)} division(s) not read"),
            )
            if n > 0
        ]
        note = (
            "\n".join(unchecked)
            if counted <= 0 and unchecked
            else "No divisions detected\n(tracks too short to pair)"
            if counted <= 0
            else f"{int(counted)} division(s) counted\nbut no per-division ratios\n"
            "recorded for this run"
        )
        ax.text(
            0.5,
            0.5,
            note,
            transform=ax.transAxes,
            ha="center",
            va="center",
            fontsize=9,
            color="#777777",
        )
        ax.set_xticks([])
        ax.set_yticks([])
    ax.set_xlabel("Σ daughter / mother area")
    ax.set_ylabel("Divisions")
    ax.set_title(_fit_title(ax, "Mass conservation"))

    # 4) cells-per-frame trajectories
    ax = axes[3]
    drew = False
    n_series = 0
    for key, series in cells_per_frame.items():
        pairs = _cells_per_frame_pairs(series)
        if not pairs:
            continue
        # Real frame numbers on x; a missing frame breaks the line (a NaN point)
        # instead of being bridged, and nothing is invented for it.
        xs: list[float] = []
        ys: list[float] = []
        prev: int | None = None
        for frame, count in pairs:
            if prev is not None and frame != prev + 1:
                xs.append(float("nan"))
                ys.append(float("nan"))
            xs.append(float(frame))
            ys.append(float(count))
            prev = frame
        ax.plot(xs, ys, linewidth=0.8, alpha=0.6, label=key)
        drew = True
        n_series += 1
    ax.set_xlabel("Frame")
    ax.set_ylabel("Cells")
    ax.set_title(_fit_title(ax, "Cells per frame"))
    if drew and n_series <= 8:
        ax.legend(fontsize=6)

    fig.tight_layout()
    qc_name = f"data_quality_tracking_qc{suffix}.png"
    _save_figure_atomic(fig, out / qc_name, dpi=PLOT_DPI)
    return [qc_name]


# What ranked the montage's growth categories — recorded per index row so a
# reader can tell a rate-ranked draw (h⁻¹, after growth_analysis) from a
# proxy-ranked one (ln(area) per FRAME, first pass). The two are not comparable.
MONTAGE_GROWTH_SLIDING_WINDOW = "sliding_window"
MONTAGE_GROWTH_LN_AREA_PROXY = "ln_area_proxy"


def _ln_area_slope_per_track(df: pd.DataFrame) -> pd.Series | None:
    """Per-track slope of ln(area) against frame number — a growth-rate PROXY.

    Units are ln(px²) per frame, not h⁻¹: it exists to RANK tracks for the
    montage draw when `growth_analysis` has not yet written its column, never
    to be read as a rate. Closed-form least squares over the whole table (one
    groupby, no per-track fit), so a 300k-row split costs milliseconds. Tracks
    with fewer than two frames of positive area, or no spread in frame number,
    are dropped rather than given a slope of 0 — a 0 would rank them as "flat"
    against real tracks.
    """
    if not {_COL_TRACK, _COL_FRAME, _COL_AREA} <= set(df.columns):
        return None
    area = pd.to_numeric(df[_COL_AREA], errors="coerce")
    frame = pd.to_numeric(df[_COL_FRAME], errors="coerce")
    ok = (area > 0) & frame.notna()
    if not ok.any():
        return None
    x = frame[ok].astype(float)
    y = np.log(area[ok].astype(float))
    t = pd.DataFrame(
        {
            "tid": df.loc[ok, _COL_TRACK],
            "x": x,
            "y": y,
            "xy": x * y,
            "xx": x * x,
        }
    )
    g = t.groupby("tid").agg(
        n=("x", "size"),
        x=("x", "mean"),
        y=("y", "mean"),
        xy=("xy", "mean"),
        xx=("xx", "mean"),
    )
    var = g["xx"] - g["x"] ** 2
    slope = (g["xy"] - g["x"] * g["y"]) / var.where(var > 0)
    return slope[(g["n"] >= 2) & slope.notna()]


def _select_montage_tracks(cdf: pd.DataFrame, n_tracks: int) -> list[dict[str, Any]]:
    """Pick the montage's tracks, sharing the budget over channels, then categories.

    ``n_tracks`` is divided evenly over the channels present, because a draw from one
    pool would give a channel with few cells no strip. Each channel gets at least 1, so
    the total can exceed ``n_tracks``.

    Within a channel, each of the four categories (highest growth, lowest growth,
    divided, flagged) takes an equal share, at least one. Any other candidates then fill
    the budget.

    A candidate is one jump-gate segment (`segment_index`), and post-jump segments
    compete in every category. A channel that draws fewer of them than one category's
    share gets the missing ones, fastest first, beyond its budget, as far as it has them. A post-jump segment reports its own rate downstream, and a merge read as
    fast growth sits there.
    """
    if n_tracks <= 0:
        return []
    channels = sorted({str(c) for c in cdf["channel"]})
    cdf = cdf.assign(
        **{
            _COL_SEGMENT: (
                pd.to_numeric(cdf[_COL_SEGMENT], errors="coerce").fillna(0).astype(int)
                if _COL_SEGMENT in cdf.columns
                else 0
            )
        }
    )

    def _draw(pool: pd.DataFrame, budget: int) -> list[dict[str, Any]]:
        picked: list[dict[str, Any]] = []
        seen: set[tuple[int, str, int, int]] = set()

        def _take(sub: pd.DataFrame, k: int, cap: int = budget) -> None:
            for _, r in sub.head(k).iterrows():
                if len(picked) >= cap:
                    return
                key = (
                    int(r["pos"]),
                    str(r["channel"]),
                    int(r["trackID"]),
                    int(r[_COL_SEGMENT]),
                )
                if key not in seen:
                    seen.add(key)
                    picked.append(r.to_dict())

        per = max(1, budget // _MONTAGE_N_CATEGORIES)
        with_growth = pool[pool["growth"].notna()]
        if not with_growth.empty:
            _take(with_growth.sort_values("growth", ascending=False), per)  # highest
            _take(with_growth.sort_values("growth", ascending=True), per)  # lowest
        _take(pool[pool["divided"]], per)  # divisions
        _take(pool[pool["flagged"]], per)  # flagged
        _take(pool, budget)  # fill
        post_jump = pool[pool[_COL_SEGMENT] > 0]
        short = per - sum(1 for r in picked if int(r[_COL_SEGMENT]) > 0)
        if short > 0 and not post_jump.empty:  # post-jump
            ranked = post_jump.sort_values(
                "growth", ascending=False, na_position="last", kind="stable"
            )
            _take(ranked, len(ranked), cap=len(picked) + short)
        return picked

    if len(channels) <= 1:
        return _draw(cdf, n_tracks)

    base, extra = divmod(n_tracks, len(channels))
    chosen: list[dict[str, Any]] = []
    for i, ch in enumerate(channels):
        budget = max(1, base + (1 if i < extra else 0))
        chosen.extend(_draw(cdf[cdf["channel"] == ch], budget))
    return chosen


def _montage_png_name(pos: int, tid: int, segment: int = 0) -> str:
    """The ONE spelling of a montage frame strip's file name.

    Position-qualified, because a trackID is local to (position, channel): the
    lineage tables of Pos01/GFP and Pos02/GFP both start at track 1. The renderer
    and the index row used to build ``track_<tid>.png`` separately, so two
    positions drawing the same channel-local id left ONE png and two index rows
    claiming distinct evidence — the earlier row pointing at the other position's
    cell. One helper so the two cannot drift again. A post-jump
    segment adds ``_seg<k>``; segment 0 keeps the name it always had.
    """
    seg = f"_seg{segment}" if segment > 0 else ""
    return f"{position_name(pos)}_track_{tid}{seg}{_SCOPE_SUFFIX}.png"


def _montage_rel_path(pos: int, channel: str, tid: int, segment: int = 0) -> str:
    """That strip's path relative to the split output directory (index `file`)."""
    return f"{MONTAGE_DIR_NAME}/{channel}/{_montage_png_name(pos, tid, segment)}"


def _render_montage(
    candidates: list[dict[str, Any]],
    job_dirs: dict[tuple[int, str], Path],
    out: Path,
    n_tracks: int,
    color_map: dict[str, str],
    *,
    config: Mapping[str, Any] | None = None,
    source_dir: Path | None = None,
) -> tuple[list[str], list[dict[str, Any]]]:
    """Stratified per-track frame strips: a fixed window, one contrast per row,
    the channel's image and (with ``config``/``source_dir``) the registered Phase
    image, the mask outlined on both."""
    montage_root = out / MONTAGE_DIR_NAME
    # The frame strips live in a SUBdirectory, so `_run_data_quality_split`'s
    # non-recursive clear does not reach them. Clear the family here, through the
    # one door, before the draw: a strip left by a previous run is evidence about
    # a selection this run did not make, and the un-qualified `track_<id>.png`
    # spelling this stage wrote before strips were named per position
    # would otherwise sit beside the new names forever. BEFORE the early returns:
    # a run that draws nothing (montage_n_tracks 0, no candidate) removes the
    # index, so a strip it left would be evidence no index lists.
    for ch_dir in sorted(p for p in montage_root.glob("*") if p.is_dir()):
        _clear_stale_outputs(ch_dir, ("track_*.png", "Pos*_track_*.png"))
    if n_tracks <= 0:
        return [], []
    if not candidates:
        # No channel has a track long enough to draw: name each one, as the
        # per-channel loss below does, rather than writing no index at all.
        return [], [
            {
                "pos": "",
                "channel": ch,
                "trackID": "",
                _COL_SEGMENT: "",
                "growth": "",
                "growth_source": "",
                "divided": "",
                "flagged": "",
                "file": "",
                "note": "no candidate tracks (all shorter than min_track_frames)",
                REVIEW_RULE_COLUMN: MONTAGE_REVIEW_RULE,
            }
            for ch in sorted({c for (_p, c) in job_dirs})
        ]
    cdf = pd.DataFrame(candidates)
    chosen = _select_montage_tracks(cdf, n_tracks)

    written: list[str] = []
    index_rows: list[dict[str, Any]] = []
    phase_by_pos: dict[int, _MontagePhase] = {}
    for c in chosen:
        pos, ch, tid = int(c["pos"]), str(c["channel"]), int(c["trackID"])
        seg = int(c.get(_COL_SEGMENT, 0))
        lineage_dir = job_dirs.get((pos, ch))
        if lineage_dir is None:
            continue
        phase: _MontagePhase | None = None
        if config is not None and source_dir is not None and not is_phase_channel(ch):
            if pos not in phase_by_pos:
                phase_by_pos[pos] = _montage_phase_source(config, source_dir, pos)
            phase = phase_by_pos[pos]
        try:
            ok = _render_one_track(
                lineage_dir,
                pos,
                ch,
                tid,
                montage_root,
                _channel_color(ch, color_map),
                phase=phase,
                segment=seg,
                label=display_position_number(config, pos),
            )
        except Exception as exc:  # noqa: BLE001 - besteffort
            logger.warning(
                "Montage render failed for %s/%s track %d segment %d: %s",
                display_position_number(config, pos),
                ch,
                tid,
                seg,
                exc,
            )
            ok = False
        if ok:
            rel = _montage_rel_path(pos, ch, tid, seg)
            written.append(rel)
            index_rows.append(
                {
                    "pos": pos,
                    "channel": ch,
                    "trackID": tid,
                    _COL_SEGMENT: seg,
                    "growth": c.get("growth"),
                    "growth_source": c.get("growth_source", ""),
                    "divided": c.get("divided"),
                    "flagged": c.get("flagged"),
                    "file": rel,
                    "note": "",
                    # [INV-26]: this draw needs a recorded look (io/montage_review.py).
                    REVIEW_RULE_COLUMN: MONTAGE_REVIEW_RULE,
                }
            )

    # Report the losses, not just the survivors: an absent channel directory is
    # the only evidence a channel went unrendered, and an absence looks like
    # nothing at all. Name it in the index instead, against the channels the
    # split actually PROCESSED — a channel whose tracks were all too short to be
    # candidates never reaches `cdf` and would otherwise vanish silently.
    covered = {str(r["channel"]) for r in index_rows}
    pooled = {str(c) for c in cdf["channel"]}
    for ch in sorted({c for (_p, c) in job_dirs} - covered):
        reason = (
            "no candidate tracks (all shorter than min_track_frames)"
            if ch not in pooled
            else "every sampled track failed to render"
        )
        logger.warning("No QC montage for channel %s: %s", ch, reason)
        index_rows.append(
            {
                "pos": "",
                "channel": ch,
                "trackID": "",
                _COL_SEGMENT: "",
                "growth": "",
                "growth_source": "",
                "divided": "",
                "flagged": "",
                "file": "",
                "note": reason,
                REVIEW_RULE_COLUMN: MONTAGE_REVIEW_RULE,
            }
        )
    return written, index_rows


#: Frames drawn per strip, evenly spaced over the track.
_MONTAGE_FRAMES = 6
#: The montage's ranking categories (highest growth, lowest growth, divided,
#: flagged): each takes this share of a channel's budget, at least one strip, and
#: the post-jump floor is one such share.
_MONTAGE_N_CATEGORIES = 4
#: Context around the track's largest extent in the fixed window (px each side).
#: The fixed-window prototype's value, which settled 278 unsure strips
#: on sight.
_MONTAGE_WINDOW_PAD_PX = 22
#: One contrast per row: these percentiles of every window pixel in the row.
_MONTAGE_CONTRAST_PCT = (1.0, 99.5)
#: Grey, with the part of a window outside the frame drawn in a flat blue-grey
#: rather than left blank (blank reads as a smaller panel).
_MONTAGE_CMAP = matplotlib.colormaps["gray"].with_extremes(bad="#b8c4d6")


#: Positions whose frames around a declared switch are drawn: the largest, the middle
#: and the smallest step in cell size there.
_SWITCH_FRAMES_POSITIONS = 3


def _switch_figure_name(switch: int) -> str:
    return f"data_quality_switch_{switch}{_SCOPE_SUFFIX}.png"


def _switch_frames_positions(entry: Mapping[str, Any]) -> list[str]:
    """The positions of one ``switch_evidence`` entry to draw, by the size of their
    step in cell size, the mean over channels: largest, middle and smallest."""
    sizes: dict[str, list[float]] = {}
    for got in entry["channels"].values():
        for name, step in ((got.get("area_step") or {}).get("positions") or {}).items():
            sizes.setdefault(name, []).append(abs(step))
    ranked = sorted(sizes, key=lambda n: (-float(np.mean(sizes[n])), n))
    picks = np.linspace(0, len(ranked) - 1, _SWITCH_FRAMES_POSITIONS)
    return sorted({ranked[round(i)] for i in picks}) if ranked else []


def _render_switch_frames(
    pos_dir: Path,
    channels: Sequence[str],
    frames: Sequence[int],
    switch: int,
    dest: Path,
    color_map: dict[str, str],
    label: str,
) -> bool:
    """The whole chamber on each of *frames*, a row per channel, from the lineage
    root's tracking stack, every tracked cell outlined. One contrast per row, so a
    change in focus or brightness at the switch shows. False with no stack to read
    (a tree tracked per split has none that crosses the switch)."""
    from matplotlib.colors import to_rgba
    from skimage.segmentation import find_boundaries

    rows: list[tuple[str, dict[int, tuple[np.ndarray, np.ndarray]]]] = []
    for channel in channels:
        root = next(
            (h for h in channel_lineages(pos_dir, channel) if h.split is None), None
        )
        images = open_h5_frames(root.tracks_h5, "images") if root else None
        labels = open_h5_frames(root.tracks_h5, "labels") if root else None
        if root is None or images is None or labels is None or images.ndim != 3:
            continue
        index = load_frame_index(root.tracks_h5)
        planes = {f: index.to_index(f) for f in frames}
        held = {
            f: (np.asarray(images[i], np.float32), np.asarray(labels[i]))
            for f, i in planes.items()
            if 0 <= i < images.shape[0]
        }
        if held:
            rows.append((channel, held))
    if not rows:
        return False
    height, width = next(iter(rows[0][1].values()))[0].shape
    fig = Figure(figsize=(1.9 * len(frames), 1.9 * height / width * len(rows) + 0.7))
    axes = fig.subplots(len(rows), len(frames), squeeze=False)
    for r, (channel, held) in enumerate(rows):
        limits = _row_limits([image for image, _labels in held.values()])
        outline = to_rgba(_channel_color(channel, color_map), alpha=0.8)
        for ax, frame in zip(axes[r], frames, strict=True):
            ax.set_xticks([])
            ax.set_yticks([])
            if r == 0:
                name = f"f{frame}" + (" (switch)" if frame == switch else "")
                ax.set_title(_fit_title(ax, name), fontsize=8)
            if frame not in held:
                continue
            image, cells = held[frame]
            low, high = limits or (None, None)
            ax.imshow(image, cmap="gray", vmin=low, vmax=high)
            overlay = np.zeros((*cells.shape, 4))
            overlay[find_boundaries(cells, mode="inner")] = outline
            ax.imshow(overlay, interpolation="nearest")
        axes[r][0].set_ylabel(channel_legend(color_map, channel), fontsize=8)
    fig.suptitle(f"{label}: frames around the declared switch at {switch}", fontsize=9)
    fig.tight_layout()
    _save_figure_atomic(fig, dest, dpi=PLOT_DPI)
    return True


def _draw_switches(
    config: Mapping[str, Any],
    timeline: Mapping[str, Any],
    positions: Sequence[tuple[int, Path]],
    base_out: Path,
    color_map: dict[str, str],
) -> list[str]:
    """Each declared switch's evidence figure and frame strips, their names written
    into its ``switch_evidence`` entry (``figures``) and returned. A strip is never in
    the montage index, whose recorded look a new one would ask for again ([INV-26]).
    Best-effort: a figure that cannot be drawn is a warning."""
    block = timeline["medium_switch"]
    dirs = {position_name(int(p)): (int(p), d) for p, d in positions}
    written: list[str] = []
    for entry in block.get("switch_evidence") or []:
        switch = int(entry["frame"])
        entry["figures"] = []
        reach = int(block["thresholds"]["switch_agree_frames"])
        frames = [
            f
            for f in range(switch - reach, switch + reach + 1)
            if f in timeline["hours"]
        ]

        def curves(dest: Path, *, switch: int = switch) -> bool:
            return draw_switch_evidence_figure(
                timeline["signals"],
                timeline["hours"],
                block,
                switch,
                dest,
                step_h=timeline["step_h"],
                palette=color_map,
            )

        def strip(
            dest: Path,
            *,
            name: str,
            switch: int = switch,
            frames: Sequence[int] = frames,
        ) -> bool:
            pos, pos_dir = dirs[name]
            return _render_switch_frames(
                pos_dir,
                growth_channels(config),
                frames,
                switch,
                dest,
                color_map,
                display_position_number(config, pos),
            )

        draws = {_switch_figure_name(switch): curves}
        for name in _switch_frames_positions(entry):
            draws[f"data_quality_switch_frames_{switch}_{name}{_SCOPE_SUFFIX}.png"] = (
                partial(strip, name=name)
            )
        for file, draw in draws.items():
            try:
                drawn = draw(base_out / file)
            except Exception as exc:  # noqa: BLE001 - besteffort
                logger.warning("data_quality: %s not drawn: %s", file, exc)
                drawn = False
            if drawn:
                entry["figures"].append(file)
        written += entry["figures"]
    return written


class _MontagePhase(NamedTuple):
    """Where one position's registered Phase frames come from, or why they do not.

    Cache-only, like L2b: a QC stage never runs ECC and never writes the
    stabilisation sidecar. With a stabilisation rect configured and
    no readable cache the row is NOT drawn unregistered: a Phase cell a few px off
    its mask is exactly the misreading the row exists to prevent.
    """

    by_frame: dict[int, Path]
    roi: tuple[int, int, int, int] | None
    shifts: list[tuple[float, float]] | None
    first_fn: int
    reason: str | None  # why there is no Phase row; None when there is one
    #: A raw export, stretched on read as the export would have, so
    #: the row looks as it does on a stretched tree.
    restore_contrast: bool = False
    #: The image's turn, applied with the crop as the masks were made.
    rotation_deg: float = 0.0


def _montage_phase_source(
    config: Mapping[str, Any], source_dir: Path, pos: int
) -> _MontagePhase:
    pos_name = position_name(pos)
    none = _MontagePhase({}, None, None, 0, "")
    tiff_root = _tiff_root(config, source_dir)
    pos_dir = tiff_root / source_position(config, pos_name)
    # Not `_find_phase_channel_dir`: its fallback to the first channel serves
    # stabilisation; a montage row labelled Phase must BE Phase.
    phase_dir = (
        next(
            (
                d
                for d in sorted(pos_dir.iterdir())
                if d.is_dir() and is_phase_channel(d.name)
            ),
            None,
        )
        if pos_dir.is_dir()
        else None
    )
    if phase_dir is None:
        return none._replace(reason="no Phase TIFFs")
    # Asked on the driver: geometry the stages applying the rects refuse (a
    # hand-edited angle that is no angle; a turn with no crop, whose
    # corners are mirrored image) leaves this position's strips
    # without a Phase row, said, never a raise.
    refusal = _position_geometry_refusal(config, tiff_root, pos_name)
    if refusal is not None:
        return none._replace(reason=refusal)
    rotation = _rotation_from_config(config, pos_name)
    shifts: list[tuple[float, float]] | None = None
    if _stab_rect_from_config(config, pos_name) is not None:
        cached = _read_stab_shifts_cached(config, pos_name, tiff_root)
        if cached.shifts is None:
            return none._replace(
                reason=f"no stabilisation cache ({cached.reason or 'unreadable'})"
            )
        shifts = cached.shifts
    by_frame = {
        _frame_number_from_name(p): p
        for p in sorted(phase_dir.glob("*.tif*"))
        if is_real_data_file(p)
    }
    return _MontagePhase(
        by_frame,
        _crop_roi_from_config(config, pos_name),
        shifts,
        _first_listed_frame(phase_dir, default=1),
        None,
        restore_export_contrast(config, tiff_root, pos_name, phase_dir.name),
        rotation,
    )


def _registered_phase(
    phase: _MontagePhase, frame: int, shape: tuple[int, ...]
) -> np.ndarray | None:
    """Phase frame ``frame`` (absolute number) under the crop/stab the masks were
    made on, or None when it is absent or does not land on the mask grid."""
    path = phase.by_frame.get(frame)
    raw = (
        _as_exported(
            _load_image(path), path.parent.name, restore_contrast=phase.restore_contrast
        )
        if path is not None
        else None
    )
    if raw is None:
        return None
    tx, ty = _shift_for_frame(phase.shifts, frame, phase.first_fn)
    reg = _apply_shift_and_crop(
        raw.astype(np.float32), tx, ty, phase.roi, rotation_deg=phase.rotation_deg
    )
    return reg if reg.shape == tuple(shape) else None


def _montage_window(img: np.ndarray, centre: tuple[int, int], half: int) -> np.ndarray:
    """A ``2*half`` square of ``img`` centred on ``centre``; outside the frame is NaN."""
    side = 2 * half
    out = np.full((side, side), np.nan, dtype=np.float32)
    y0, x0 = centre[0] - half, centre[1] - half
    sy0, sx0 = max(0, y0), max(0, x0)
    sy1, sx1 = min(img.shape[0], y0 + side), min(img.shape[1], x0 + side)
    if sy1 > sy0 and sx1 > sx0:
        out[sy0 - y0 : sy1 - y0, sx0 - x0 : sx1 - x0] = img[sy0:sy1, sx0:sx1]
    return out


def _row_limits(windows: list[np.ndarray | None]) -> tuple[float, float] | None:
    vals = [w[np.isfinite(w)] for w in windows if w is not None]
    vals = [v for v in vals if v.size]
    if not vals:
        return None
    lo, hi = np.percentile(np.concatenate(vals), _MONTAGE_CONTRAST_PCT)
    return float(lo), float(hi) if hi > lo else float(lo) + 1.0


def _render_one_track(
    lineage_dir: Path,
    pos: int,
    channel: str,
    tid: int,
    montage_root: Path,
    colour: str,
    *,
    phase: _MontagePhase | None = None,
    segment: int = 0,
    label: str | None = None,
) -> bool:
    """Draw one track segment's frame strip from the h5, with a registered Phase row.

    ``label`` is the position as the title shows it (``PosNN-kk`` for a chamber,
    `display_position_number`); `None` shows ``PosNN``.

    Every panel is the same fixed-size window centred on the mask, and each row has one
    contrast, so that length and brightness compare across frames. The
    Phase row is what the masks were segmented on. On one microscope the fluorescence
    row is offset from it by 1-3 px. ``phase=None`` draws one row.

    Rows come from `SplitLineage.updated_csv`, which leaves out the frames lineage
    dropped, or else from `SplitLineage.raw_csv`.

    `tid` must be the source trackID, which is the h5 label: an id renumbered by
    growth_analysis matches no row. `segment` is the jump-gate segment
    (`_segment_view`), and 0 holds the frames before the first jump. Returns False, with no message, when there is nothing to draw.
    """
    lin = lineage_files(lineage_dir)
    df = _segment_view(_read_csv_table(lin.updated_csv))
    if df.empty or _COL_TRACK not in df.columns:
        df = _segment_view(_read_csv_table(lin.raw_csv))
    if df.empty or _COL_TRACK not in df.columns:
        return False
    track = df[
        (pd.to_numeric(df[_COL_TRACK], errors="coerce") == tid)
        & (df[_COL_SEGMENT] == segment)
    ]
    if track.empty:
        return False
    images = open_h5_frames(lin.tracks_h5, "images")
    labels = open_h5_frames(lin.tracks_h5, "labels")
    if images is None or labels is None or images.ndim != 3:
        return False
    track_frames = pd.to_numeric(track[_COL_FRAME], errors="coerce")
    frames = sorted(int(f) for f in track_frames.dropna())
    if not frames:
        return False
    n_pick = min(_MONTAGE_FRAMES, len(frames))
    pick = sorted(
        {frames[int(round(i))] for i in np.linspace(0, len(frames) - 1, n_pick)}
    )
    # `pick` holds CSV frame NUMBERS; the h5 stacks are indexed positionally.
    fidx = load_frame_index(lin.tracks_h5)

    # Pass 1: each frame's image, mask and centroid.
    panels: list[dict[str, Any]] = []
    extent = 0
    for f in pick:
        fi = fidx.to_index(f)
        if fi < 0 or fi >= images.shape[0]:
            panels.append({"f": f, "missing": True})
            continue
        lab = np.asarray(labels[fi]).astype(np.int32)
        mask = lab == tid
        ys, xs = np.nonzero(mask)
        centre = None
        if ys.size:
            centre = (int(round(ys.mean())), int(round(xs.mean())))
            extent = max(extent, int(ys.max() - ys.min()), int(xs.max() - xs.min()))
        row = track[track_frames == f]
        area = (
            float(pd.to_numeric(row[_COL_AREA], errors="coerce").iloc[0])
            if _COL_AREA in row.columns and not row.empty
            else float("nan")
        )
        panels.append(
            {
                "f": f,
                "missing": False,
                "img": np.asarray(images[fi], dtype=np.float32),
                "mask": mask,
                "centre": centre,
                "area": area,
                "shape": lab.shape,
            }
        )
    present = [p for p in panels if not p["missing"]]
    if not present:
        return False
    # A frame where the label is absent keeps the window of the nearest frame
    # where it is present, so the strip still shows the same place.
    known = [
        (i, p["centre"]) for i, p in enumerate(panels) if p.get("centre") is not None
    ]
    for i, p in enumerate(panels):
        if not p["missing"] and p["centre"] is None:
            p["centre"] = (
                min(known, key=lambda k: abs(k[0] - i))[1]
                if known
                else (p["shape"][0] // 2, p["shape"][1] // 2)
            )
    half = int(extent / 2 + _MONTAGE_WINDOW_PAD_PX)

    for p in present:
        p["win"] = _montage_window(p["img"], p["centre"], half)
        p["mwin"] = _montage_window(p["mask"].astype(np.float32), p["centre"], half)
        if phase is not None and phase.reason is None:
            reg = _registered_phase(phase, p["f"], p["shape"])
            p["pwin"] = (
                _montage_window(reg, p["centre"], half) if reg is not None else None
            )
    phase_row = phase is not None and phase.reason is None
    lim_ch = _row_limits([p["win"] for p in present])
    lim_ph = _row_limits([p.get("pwin") for p in present]) if phase_row else None

    n_rows = 2 if phase_row else 1
    fig = Figure(figsize=(2.0 * len(panels) + 0.4, 2.6 * n_rows + 0.5))
    axes = np.atleast_2d(fig.subplots(n_rows, len(panels), squeeze=False))
    rows = [(channel, "win", lim_ch)] + (
        [("Phase", "pwin", lim_ph)] if phase_row else []
    )
    for k, p in enumerate(panels):
        for r, (name, key, lim) in enumerate(rows):
            ax = axes[r][k]
            ax.set_xticks([])
            ax.set_yticks([])
            for spine in ax.spines.values():
                spine.set_visible(False)
            if k == 0:
                ax.set_ylabel(name, fontsize=8)
            if p["missing"] or p.get(key) is None:
                ax.set_title(_fit_title(ax, f"f{p['f']} (no {name} frame)"), fontsize=7)
                continue
            ax.imshow(
                p[key],
                cmap=_MONTAGE_CMAP,
                vmin=lim[0] if lim else None,
                vmax=lim[1] if lim else None,
            )
            if p["mwin"].any():
                ax.contour(p["mwin"], levels=[0.5], colors=[colour], linewidths=1.0)
            if r == 0:
                title = (
                    f"f{p['f']}\narea={p['area']:.0f}"
                    if p["mwin"].any()
                    else f"f{p['f']} (absent)"
                )
                ax.set_title(_fit_title(ax, title), fontsize=7)
    # The window's size; why it is fixed and each row has one contrast is the
    # wiki's.
    note = f"{2 * half} px window"
    if phase is not None and phase.reason:
        note += f"; no Phase row: {phase.reason}"
    what = f"track {tid}" + (
        f" segment {segment} (after a jump)" if segment > 0 else ""
    )
    shown = label or display_position_number(None, pos)
    fig.suptitle(f"{shown} {channel} {what}  ({note})", fontsize=8)
    fig.tight_layout()
    # One spelling, shared with the index row — the name carries the
    # position because the trackID alone does not identify the cell.
    dest = montage_root / channel / _montage_png_name(pos, tid, segment)
    dest.parent.mkdir(parents=True, exist_ok=True)
    _save_figure_atomic(fig, dest, dpi=PLOT_DPI)
    return True


# ---------------------------------------------------------------------------
# Aggregation + verdict
# ---------------------------------------------------------------------------


_INVARIANT_RULES = (
    "area_positive",
    "intensity_ordering",
    "major_ge_minor",
    "centroid_in_bbox",
    "bbox_in_frame",
    "ellipse_area_identity",
    "mother_known",
    "frames_contiguous",
    "daughter_birth_frame",
    "max_two_daughters",
    "acyclic",
    "growth_rate_recompute",
)
# Soft / diagnostic rules excluded from the hard verdict.
_SOFT_RULES = frozenset({"ellipse_area_identity"})


def _invariants_summary(results: list[dict[str, Any]]) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    for r in results:
        if not r.get("ok"):
            continue
        c = r["invariants"]
        n_cells = c.get("_n_cells", 0)
        row: dict[str, Any] = {
            "pos": r["pos"],
            "channel": r["channel"],
            "n_cells": n_cells,
            "n_tracks": c.get("_n_tracks", 0),
            "n_growth_checked": c.get("_n_growth_checked", 0),
            # Of those, the windows on a segment after a jump.
            "n_growth_checked_post_jump": c.get("_n_growth_checked_post_jump", 0),
        }
        for rule in _INVARIANT_RULES:
            v = int(c.get(rule, 0))
            row[f"n_{rule}"] = v
        rows.append(row)
    return pd.DataFrame(rows)


def _parity_summary(results: list[dict[str, Any]]) -> pd.DataFrame:
    """One row per job L2a was ATTEMPTED on — evaluated or not.

    It used to hold a row only where a comparison survived the inner join, so a
    job whose h5 was unreadable, or whose keys matched nothing, contributed no row
    and the verdict could not tell it apart from a job that was never asked. The
    unmatched counts travel with the row for the same reason: a dropped track
    leaves the surviving pairs exact, and exactness over an unknown fraction of
    the cells is not a pass. A job with neither coverage nor diffs was never
    attempted (test mode) and is still omitted.
    """
    rows: list[dict[str, Any]] = []
    for r in results:
        diffs = r.get("parity") or {}
        cov = r.get("parity_coverage") or {}
        if not diffs and not cov:
            continue
        row: dict[str, Any] = {
            "pos": r["pos"],
            "channel": r["channel"],
            "source": str(r.get("parity_source") or _PARITY_SOURCE_AUTH),
            "evaluated": bool(cov.get("evaluated", bool(diffs))),
            "reason": str(cov.get("reason", "")),
        }
        for key in _PARITY_COVERAGE_COLS:
            row[key] = cov.get(key)
        for col, d in diffs.items():
            row[f"{col}_max_abs"] = d["max_abs"]
            row[f"{col}_max_rel"] = d["max_rel"]
            row[f"{col}_n"] = d["n"]
        rows.append(row)
    return pd.DataFrame(rows)


def _l2b_skip_reasons(results: list[dict[str, Any]], *, test: bool) -> dict[str, int]:
    """``{reason: jobs}`` for every job whose L2b produced no row, so a missing
    ``data_quality_parity_l2b_summary*.csv`` has a stated reason ([INV-23]:
    a missing output needs one). The job-level reason comes from
    `_parity_from_source` ("source TIFF/mask dirs not reachable", "no source mask
    TIFFs", ...); a job that never reached it is told by the cause the worker
    gates on."""
    reasons: Counter[str] = Counter()
    for r in results:
        l2b = r.get("parity_l2b") or {}
        if l2b and not l2b.get("skipped"):
            continue
        if l2b:
            why = str(l2b.get("reason") or "skipped")
        elif test:
            why = "test mode (L2b is skipped under test)"
        else:
            why = (
                "not attempted: no stacks, config or source directory, or it raised "
                "(see that job's L2b warning)"
            )
        reasons[why] += 1
    return dict(reasons)


def _l2b_summary(results: list[dict[str, Any]]) -> pd.DataFrame:
    """Per (pos, channel) L2b source-vs-h5 registration row (skipped jobs omitted)."""
    rows: list[dict[str, Any]] = []
    for r in results:
        l2b = r.get("parity_l2b") or {}
        if not l2b or l2b.get("skipped"):
            continue
        rows.append(
            {
                "pos": r["pos"],
                "channel": r["channel"],
                "n_frames": l2b.get("n_frames", 0),
                "n_mask_compared": l2b.get("n_mask_compared", 0),
                "n_raw_compared": l2b.get("n_raw_compared", 0),
                "mask_iou_min": l2b.get("mask_iou_min"),
                "mask_iou_median": l2b.get("mask_iou_median"),
                "raw_corr_min": l2b.get("raw_corr_min"),
                "raw_corr_median": l2b.get("raw_corr_median"),
                "stab_uncached": bool(l2b.get("stab_uncached", False)),
                "stab_unavailable_reason": l2b.get("stab_unavailable_reason"),
                "n_raw_missing": l2b.get("n_raw_missing", 0),
                "pass": bool(l2b.get("pass", True)),
            }
        )
    return pd.DataFrame(rows)


def _l2b_raw_unevaluated(l2b_summary: pd.DataFrame) -> dict[str, str]:
    """``{PosNN/Channel: reason}`` for every L2b row whose raw-correlation arm
    compared no frame.

    Such a row passes on mask IoU alone (`_parity_from_source`: ``corr_pass`` is
    true when nothing was correlated), so the job reads ``pass`` without the arm
    that catches stabilisation mis-registration. Read only from keys every job
    result already carries, so a job resumed from ``_jobs/`` answers the same.
    """
    out: dict[str, str] = {}
    if l2b_summary is None or l2b_summary.empty:
        return out
    for _i, r in l2b_summary.iterrows():
        n_raw = pd.to_numeric(r.get("n_raw_compared"), errors="coerce")
        if pd.notna(n_raw) and int(n_raw) > 0:
            continue
        n_frames = pd.to_numeric(r.get("n_frames"), errors="coerce")
        n_missing = pd.to_numeric(r.get("n_raw_missing"), errors="coerce")
        if bool(r.get("stab_uncached", False)):
            why = (
                "stabilisation is configured and its shifts are not readable from cache"
            )
            detail = r.get("stab_unavailable_reason")
            if isinstance(detail, str) and detail:
                why += f" ({detail})"
        elif (
            pd.notna(n_frames)
            and pd.notna(n_missing)
            and int(n_missing) >= int(n_frames) > 0
        ):
            why = "every sampled source frame is missing or unreadable"
        else:
            why = (
                "no sampled source frame matched the h5 frame shape, or every "
                "correlation was non-finite"
            )
        out[f"{position_name(int(r['pos']))}/{r['channel']}"] = why
    return out


# ---------------------------------------------------------------------------
# L1c, population: did the segmentation keep finding the cells? (advisory)
#
# The other layers pass a chamber whose cells stop being resolvable. This one
# reads identity_frames.json and names the positions. A collapse is a fact about the
# chamber, not a pipeline fault.
# ---------------------------------------------------------------------------

#: A smoothed count below this fraction of the split's peak is a collapse.
_POP_COLLAPSE_FRAC = 0.25
#: ... sustained for at least this many frames (a single dark frame is not one),
#: CONTIGUOUSLY and within one episode. The count used to be pooled over the whole
#: split, so two separated six-frame dips summed to twelve and were
#: reported as one sustained collapse beginning at the first transient.
_POP_COLLAPSE_MIN_FRAMES = 10
#: A fluorescent channel's collapse is a STRAIN WASHOUT, not a resolution failure,
#: when Phase over the same frames stays at or above this fraction of its own
#: peak: the chamber is still full and segmented, one strain has left it. In the
#: 2026 rerun most L1c flags were one fluorescent channel collapsing with Phase at
#: 70-100% of peak; the Phase-level collapses the check exists for sat at 18% or
#: below.
_POP_CHAMBER_INTACT_FRAC = 0.5
#: Orphans exceeding the called mCherry cells in a frame is the orphan-admission
#: leak.
_POP_ORPHAN_EXCESS_RATIO = 1.0
#: The rolling-median window over a per-frame population count: the presence
#: window's own, so a population reads the same here as in growth_analysis's
#: presence window.
_POP_SMOOTH_FRAMES = PRESENCE_SMOOTHING_FRAMES


class PopulationChannels(NamedTuple):
    """The channel names the L1c rows carry for the identity record's three counts
    (``phase`` / ``gfp`` / ``mcherry`` — the record's role keys, never names). The
    target's directory holds the record. A role with no channel is None."""

    phase: str
    target: str | None
    source: str | None


def _population_channels(
    config: Mapping[str, Any], source_dir: Path
) -> tuple[PopulationChannels, str | None]:
    """The derivation's channels, through segmentation's door: the
    green-family target and red-family source of `derivation_channels`, over
    ``channels.selected`` or, with nothing selected, the exported channel
    directories — the set segmentation resolved its pair over. Returns the names
    and, when no target resolves, why (the record lives in the target's directory,
    so there is nothing to read)."""
    candidates = _resolve_channels(config)
    if not candidates:
        tiff_root = _tiff_root(config, source_dir)
        candidates = (
            sorted(
                {
                    d.name
                    for d in tiff_root.glob("*/*")
                    if d.is_dir() and d.name != "meta"
                }
            )
            if tiff_root.is_dir()
            else []
        )
    pair = derivation_channels(config, candidates)
    phase = next((c for c in candidates if is_phase_channel(c)), "Phase")
    reason = (
        None
        if pair.target is not None
        else "no derivation target channel, so no identity record to read: "
        + "; ".join(pair.problems)
    )
    return PopulationChannels(phase, pair.target, pair.source), reason


def _identity_frames_for(
    seg_masks_dir: Path, pos_num: int, target: str
) -> list[dict[str, Any]]:
    """The derivation's per-frame identity record for one position, read from the
    derivation target's directory (``target``, the user's name for it), every split
    subdirectory merged, sorted by frame. Empty when the position has none (an
    experiment derived before 2026-09-06, or a channel never derived)."""
    pos_dir = seg_masks_dir / position_name(pos_num)
    frames: dict[int, dict[str, Any]] = {}
    for rec_path in sorted((pos_dir / target).glob("**/identity_frames.json")):
        try:
            rec = json.loads(rec_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        for r in (rec.get("frames") or {}).values():
            try:
                frames[int(r["frame"])] = dict(r)
            except (KeyError, TypeError, ValueError):
                continue
    return [frames[f] for f in sorted(frames)]


def _rolling_median(values: list[float], window: int) -> list[float]:
    half = max(0, window // 2)
    out: list[float] = []
    for i in range(len(values)):
        w = sorted(values[max(0, i - half) : i + half + 1])
        n = len(w)
        out.append(w[n // 2] if n % 2 else 0.5 * (w[n // 2 - 1] + w[n // 2]))
    return out


def _record_cadence(fnums: list[int]) -> int:
    """The record's own frame step — the median positive gap, floored at 1.

    "Contiguous" has to be defined against the cadence the record was written at,
    not against 1: a run whose identity record is every 2nd frame would otherwise
    have no contiguous episode at all, and a run at every frame must not treat a
    MISSING frame as continuous.
    """
    gaps = [b - a for a, b in zip(fnums, fnums[1:], strict=False) if b > a]
    return max(1, int(np.median(gaps))) if gaps else 1


def _collapse_episodes(
    fnums: list[int], below: list[bool], step: int
) -> list[tuple[int, int]]:
    """Maximal contiguous runs of below-threshold frames as (first_frame, length).

    A run breaks on a frame that is not below threshold AND on a hole in the
    record — two observed frames further apart than ``step`` are not consecutive,
    however adjacent their list positions are.
    """
    episodes: list[tuple[int, int]] = []
    start: int | None = None
    length = 0
    prev: int | None = None
    for f, is_low in zip(fnums, below, strict=True):
        contiguous = prev is not None and (f - prev) <= step
        if is_low and start is not None and contiguous:
            length += 1
        elif is_low:
            if start is not None:
                episodes.append((start, length))
            start, length = f, 1
        elif start is not None:
            episodes.append((start, length))
            start, length = None, 0
        prev = f
    if start is not None:
        episodes.append((start, length))
    return episodes


def _population_summary(
    seg_masks_dir: Path,
    positions: list[int],
    frame_range: tuple[int, int] | None,
    *,
    channels: PopulationChannels,
) -> pd.DataFrame:
    """One row per position x channel: peak count, the first frame of a sustained
    collapse below ``_POP_COLLAPSE_FRAC`` of the peak, the length of that episode,
    the total frames spent below the line (a separate diagnostic, since it pools
    transients), and (when the record carries ``orphans``) the frames where
    admitted orphans exceeded the called mCherry cells. "Sustained" is one
    CONTIGUOUS episode on the record's own frame cadence — see
    ``_collapse_episodes``. Positions without a record produce no row.

    A collapsed row is classified by what Phase did over the same frames
    (``collapse_kind``): ``phase_collapse`` when Phase itself collapsed or fell
    below ``_POP_CHAMBER_INTACT_FRAC`` of its peak — the chamber stopped being
    resolvable — and ``strain_washout`` when Phase held, i.e. one strain left an
    intact chamber. ``phase_frac_of_peak`` is Phase's median over the
    episode as a fraction of its peak."""
    rows: list[dict[str, Any]] = []
    if channels.target is None:
        return pd.DataFrame(rows)
    # Each record key labelled by the channel that holds it: the
    # record's keys are roles, the rows name the user's channels.
    labelled = [
        (ch, key)
        for ch, key in (
            (channels.phase, "phase"),
            (
                channels.target,
                "gfp",
            ),  # acquisition-level: identity_frames.json role keys
            (
                channels.source,
                "mcherry",
            ),  # acquisition-level: identity_frames.json role key
        )
        if ch is not None
    ]
    for pos_num in positions:
        frames = _identity_frames_for(seg_masks_dir, pos_num, channels.target)
        if frame_range is not None:
            lo, hi = frame_range
            frames = [r for r in frames if lo <= int(r["frame"]) <= hi]
        if not frames:
            continue
        fnums = [int(r["frame"]) for r in frames]
        has_orphans = all("orphans" in r for r in frames)
        # Phase first: every channel's collapse is classified against it.
        phase_smooth = _rolling_median(
            [float(r.get("phase", 0) or 0) for r in frames], _POP_SMOOTH_FRAMES
        )
        phase_peak = max(phase_smooth) if phase_smooth else 0.0
        for ch, key in labelled:
            counts = [float(r.get(key, 0) or 0) for r in frames]
            smooth = _rolling_median(counts, _POP_SMOOTH_FRAMES)
            peak = max(smooth) if smooth else 0.0
            peak_at = fnums[smooth.index(peak)] if smooth else None
            collapse_frame = None
            n_collapsed = 0
            episode_frames = 0
            if peak > 0:
                # A SUSTAINED fall means one unbroken episode of at least
                # `_POP_COLLAPSE_MIN_FRAMES` — separated short dips
                # are transients however many of them a split holds, and pooling
                # them named the first transient as the onset of a collapse.
                low = [
                    f > (peak_at or 0) and v < _POP_COLLAPSE_FRAC * peak
                    for f, v in zip(fnums, smooth, strict=True)
                ]
                n_collapsed = sum(low)  # kept as a separate diagnostic
                episodes = _collapse_episodes(fnums, low, _record_cadence(fnums))
                qualifying = [e for e in episodes if e[1] >= _POP_COLLAPSE_MIN_FRAMES]
                if qualifying:
                    collapse_frame, episode_frames = qualifying[0]
            collapse_kind = ""
            phase_frac = float("nan")
            if collapse_frame is not None:
                start = fnums.index(collapse_frame)
                episode = phase_smooth[start : start + episode_frames]
                if phase_peak > 0 and episode:
                    phase_frac = float(np.median(episode)) / phase_peak
                # Judged over THIS episode's frames, so a Phase dip elsewhere
                # in the split does not reclassify a washout.
                intact = (
                    key != "phase"
                    and np.isfinite(phase_frac)
                    and phase_frac >= _POP_CHAMBER_INTACT_FRAC
                )
                collapse_kind = "strain_washout" if intact else "phase_collapse"
            row: dict[str, Any] = {
                "position": pos_num,
                "channel": ch,
                "n_frames": len(frames),
                "peak": int(round(peak)),
                "peak_frame": peak_at,
                "min_after_peak": int(
                    round(
                        min(
                            [
                                v
                                for f, v in zip(fnums, smooth, strict=True)
                                if f >= (peak_at or 0)
                            ]
                            or [peak]
                        )
                    )
                ),
                "collapse_frame": collapse_frame,
                "n_collapsed_frames": n_collapsed,
                "n_collapse_episode_frames": episode_frames,
                "collapsed": collapse_frame is not None,
                "collapse_kind": collapse_kind,
                "phase_frac_of_peak": (
                    round(phase_frac, 3) if np.isfinite(phase_frac) else None
                ),
            }
            if key == "mcherry":  # acquisition-level: the derivation source's role key
                if has_orphans:
                    excess = [
                        f
                        for f, r in zip(fnums, frames, strict=True)
                        if float(r.get("orphans", 0) or 0)
                        > _POP_ORPHAN_EXCESS_RATIO
                        * max(float(r.get("mcherry", 0) or 0), 0.0)
                        and float(r.get("orphans", 0) or 0) > 0
                    ]
                    row["n_frames_orphans_exceed_called"] = len(excess)
                    row["orphan_excess_first_frame"] = excess[0] if excess else None
                    row["orphan_max"] = int(
                        max(float(r.get("orphans", 0) or 0) for r in frames)
                    )
                else:
                    row["n_frames_orphans_exceed_called"] = None
                    row["orphan_excess_first_frame"] = None
                    row["orphan_max"] = None
            rows.append(row)
    return pd.DataFrame(rows)


def _population_verdict(
    summary: pd.DataFrame, reason: str | None = None
) -> dict[str, Any]:
    """The advisory ``population`` block of the verdict: named positions, never a gate.
    ``reason`` says why nothing was read when the derivation's channels did not
    resolve (`_population_channels`)."""
    if summary.empty:
        return {
            "evaluated": False,
            "positions_collapsed": [],
            "positions_strain_washout": [],
            "positions_orphan_excess": [],
            "advisory": True,
            "gates_verdict": False,
            "reason": reason
            or "no identity_frames.json under Segmentation_masks (derived before 2026-09-06?)",
        }
    # `positions_collapsed` names only chambers that stopped being resolvable; a
    # strain that washed out of an intact chamber is named apart, because calling
    # biology a resolution failure invites dropping good chambers.
    kind = summary.get("collapse_kind")
    if kind is None:
        kind = pd.Series(["phase_collapse"] * len(summary), index=summary.index)
    is_collapse = summary["collapsed"].astype(bool) & (kind == "phase_collapse")
    is_washout = summary["collapsed"].astype(bool) & (kind == "strain_washout")
    collapsed = sorted(
        {position_name(int(p)) for p in summary.loc[is_collapse, "position"]}
    )
    washout = sorted(
        {
            f"{position_name(int(p))} {c}"
            for p, c in summary.loc[is_washout, ["position", "channel"]].itertuples(
                index=False
            )
        }
    )
    exc_col = summary.get("n_frames_orphans_exceed_called")
    excess: list[str] = []
    if exc_col is not None:
        n_exc = pd.to_numeric(exc_col, errors="coerce").fillna(0)
        excess = sorted(
            {position_name(int(p)) for p in summary.loc[n_exc > 0, "position"]}
        )
    return {
        "evaluated": True,
        "positions_collapsed": collapsed,
        "positions_strain_washout": washout,
        "positions_orphan_excess": excess,
        "collapse_frac_of_peak": _POP_COLLAPSE_FRAC,
        "collapse_min_frames": _POP_COLLAPSE_MIN_FRAMES,
        "chamber_intact_frac": _POP_CHAMBER_INTACT_FRAC,
        "advisory": True,
        "gates_verdict": False,
    }


# ---------------------------------------------------------------------------
# Biomass-weighted gap: is cell size steering the reported rate? (advisory)
#
# Names a position whose rate and its area-weighted twin part by more than
# `BIOMASS_WEIGHTED_GAP_PER_HOUR`: a fact about its cells, not a pipeline fault. Reads
# growth_analysis's table.
# ---------------------------------------------------------------------------


def _growth_table_for(source_dir: Path, *, test: bool) -> Path:
    """The growth_data.csv this run's advisory reads — the test chain's under --test."""
    analysis = source_dir / ANALYSIS_DIR_NAME
    # sparse-gate-exempt: per-row parity checks, no level statistic; the
    # biomass-weighted advisory FLAGS sparse rows (`biomass_weighted_gaps`).
    return growth_data_csv(analysis / VERIFICATIONS_DIR_NAME if test else analysis)


def _biomass_weighted_summary(
    source_dir: Path,
    config: Mapping[str, Any],
    split_token: str,
    jobs: list[tuple[int, str, Any]],
    *,
    test: bool,
) -> pd.DataFrame:
    """One row per (position, channel, metric) of THIS split's scope: reported,
    biomass-weighted, gap, over_threshold, sparse. Empty when growth_analysis has
    not run, or ran before the columns existed."""
    table = _growth_table_for(source_dir, test=test)
    if not table.is_file():
        return pd.DataFrame()
    try:
        gd = pd.read_csv(table)
    except (OSError, ValueError, pd.errors.ParserError) as exc:
        logger.warning("Biomass-weighted advisory: cannot read %s: %s", table, exc)
        return pd.DataFrame()
    # The sparse-channel rule's one threshold.
    gaps = biomass_weighted_gaps(gd, min_cells=min_cells_per_frame(config))
    if gaps.empty:
        return gaps
    label = split_label_or_none(split_token)
    split_col = gaps["split_label"].astype("string").str.strip()
    in_split = (
        split_col.isna() | (split_col == "") if label is None else split_col == label
    )
    scope = {(int(p), str(c)) for p, c, _d in jobs}
    in_scope = [
        (int(p), str(c)) in scope
        for p, c in zip(gaps["position"], gaps["channel"], strict=True)
    ]
    out = gaps[in_split.fillna(False).to_numpy() & np.asarray(in_scope, dtype=bool)]
    return out.drop(columns="split_label").rename(columns={"position": "pos"})


def _biomass_weighted_verdict(summary: pd.DataFrame) -> dict[str, Any]:
    """The advisory ``biomass_weighted`` block of the verdict: named, never a gate."""
    base = {
        "advisory": True,
        "gates_verdict": False,
        "gap_threshold_per_hour": BIOMASS_WEIGHTED_GAP_PER_HOUR,
    }
    if summary.empty:
        return {
            **base,
            "evaluated": False,
            "positions_over_gap": [],
            "reason": "growth_data.csv has no biomass-weighted columns for this "
            "split (growth_analysis not run, or run by a version that did not "
            "write them)",
        }
    over = summary[
        summary["over_threshold"].astype(bool) & ~summary["sparse"].astype(bool)
    ]
    named = sorted(
        {
            f"{position_name(int(r.pos))} {r.channel} "
            f"{'all_windows' if r.metric == 'growth_rate_all_windows' else 'positive_only'}"
            f" {r.gap:+.3f}"
            for r in over.itertuples(index=False)
        }
    )
    return {
        **base,
        "evaluated": True,
        "positions_over_gap": named,
        "max_abs_gap": float(
            summary.loc[~summary["sparse"].astype(bool), "gap"].abs().max()
        )
        if (~summary["sparse"].astype(bool)).any()
        else None,
    }


def _build_verdict(
    inv_summary: pd.DataFrame,
    parity_summary: pd.DataFrame,
    tracking_summary: pd.DataFrame,
    n_suspects: int,
    parity_rel_tol: float,
    l2b_summary: pd.DataFrame | None = None,
    coverage: dict[str, Any] | None = None,
    parity_expected: bool = True,
    population: dict[str, Any] | None = None,
    biomass_weighted: dict[str, Any] | None = None,
    l2b_skipped: dict[str, int] | None = None,
) -> dict[str, Any]:
    verdict: dict[str, Any] = {}
    if population is not None:
        # L1c — advisory, like L3: read it, act on it per position, never a gate.
        verdict["population"] = dict(population)
    if biomass_weighted is not None:
        # The biomass-weighted gap is advisory too: a gap is a fact about
        # the cells, not a fault.
        verdict["biomass_weighted"] = dict(biomass_weighted)

    # What this verdict was actually computed ON. `trustworthy` over a SAMPLE of
    # positions is a weaker claim than over all of them, and a reader cannot tell
    # the two apart from the flags alone — so the scope travels with the verdict
    # rather than living only in a log line that has scrolled away.
    if coverage is not None:
        verdict["coverage"] = coverage

    # Invariants: hard-rule violation rate over total checks.
    total_cells = int(inv_summary["n_cells"].sum()) if not inv_summary.empty else 0
    hard_rules = [r for r in _INVARIANT_RULES if r not in _SOFT_RULES]
    total_viol = 0
    if not inv_summary.empty:
        for rule in hard_rules:
            col = f"n_{rule}"
            if col in inv_summary.columns:
                total_viol += int(inv_summary[col].sum())
    inv_rate = (total_viol / total_cells) if total_cells else 0.0
    verdict["invariants"] = {
        "n_cells_checked": total_cells,
        "n_hard_violations": total_viol,
        "violation_rate": inv_rate,
        "pass": bool(inv_rate < _L1_MAX_VIOLATION_RATE),
    }

    # Parity: worst max-rel-diff vs tol.
    max_rel = 0.0
    if not parity_summary.empty:
        rel_cols = [c for c in parity_summary.columns if c.endswith("_max_rel")]
        for c in rel_cols:
            vals = pd.to_numeric(parity_summary[c], errors="coerce").dropna()
            if not vals.empty:
                max_rel = max(max_rel, float(vals.max()))
    # A check that did not run is not a pass. L2a is one of the layers `trustworthy`
    # rests on, so an empty summary fails it, except in test mode, which skips L2a on
    # purpose (`parity_expected`). A partly evaluated check is not a pass either: the
    # verdict requires L2a to be complete over every job as well as clean.
    n_jobs = int(len(parity_summary))
    if parity_summary.empty:
        ev = pd.Series(dtype=bool)
    elif "evaluated" in parity_summary.columns:
        ev = parity_summary["evaluated"].astype(bool)
    else:
        # A summary without the column predates it (2026-09-18); none is
        # left after the 2026 corpus rerun. Nothing in it can
        # be shown to have been evaluated, so nothing counts as evaluated.
        ev = pd.Series(False, index=parity_summary.index)
    n_evaluated = int(ev.sum()) if n_jobs else 0
    unevaluated = (
        [
            f"{position_name(int(r['pos']))}/{r['channel']}"
            for _i, r in parity_summary.loc[~ev].iterrows()
        ]
        if n_jobs
        else []
    )

    def _total(col: str) -> int | None:
        """Sum one coverage column, or None when the summary predates it."""
        if parity_summary.empty or col not in parity_summary.columns:
            return None
        return int(pd.to_numeric(parity_summary[col], errors="coerce").fillna(0).sum())

    csv_unmatched = _total("n_csv_unmatched")
    parity_evaluated = n_evaluated > 0
    # Only the CSV direction gates. The recomputed side legitimately exceeds the
    # CSV under the cleaned-table fallback (lineage drops artifact frames on
    # purpose), so requiring those cells back would fail a healthy experiment.
    parity_complete = bool(
        parity_evaluated
        and n_evaluated == n_jobs
        and (csv_unmatched is None or csv_unmatched == 0)
    )
    parity: dict[str, Any] = {
        "max_rel_diff": max_rel,
        "rel_tol": parity_rel_tol,
        "evaluated": parity_evaluated,
        "complete": parity_complete,
        "n_jobs": n_jobs,
        "n_jobs_evaluated": n_evaluated,
        "jobs_unevaluated": unevaluated,
        "n_csv_rows_unmatched": csv_unmatched,
        # Diagnostics — reported, never gated (see the cleaned-table note above).
        "n_recomputed_rows_unmatched": _total("n_recomputed_unmatched"),
        "n_pairs_nonfinite": _total("n_pairs_nonfinite"),
        "n_cells_compared": _total("n_matched"),
        "pass": bool(parity_complete and max_rel <= parity_rel_tol)
        if parity_evaluated
        else (not parity_expected),
    }
    if not parity_evaluated:
        parity["reason"] = (
            "skipped (test mode)"
            if not parity_expected
            else "no (frame, trackID) rows matched between the CSV and the h5 stacks"
        )
    elif not parity_complete:
        bits: list[str] = []
        if unevaluated:
            bits.append(
                f"{n_jobs - n_evaluated} of {n_jobs} job(s) produced no CSV↔h5 "
                f"comparison ({', '.join(unevaluated[:5])})"
            )
        if csv_unmatched:
            bits.append(
                f"{csv_unmatched} CSV row(s) at compared frames had no cell in the "
                "h5 labels"
            )
        parity["reason"] = "; ".join(bits) or "L2a coverage incomplete"
    verdict["parity"] = parity

    # L2b: source-vs-h5 registration faithfulness (best-effort). A skipped L2b
    # (no source TIFFs) is "not evaluated" and never fails the verdict.
    l2b_eval = l2b_summary is not None and not l2b_summary.empty
    # Its raw-correlation arm can be absent while the job still passes on mask IoU
    # (an unreadable stabilisation cache, every source raw missing): said here,
    # never gated (whether it should gate is the user's call).
    raw_unevaluated = _l2b_raw_unevaluated(l2b_summary) if l2b_eval else {}
    n_l2b_jobs = int(len(l2b_summary)) if l2b_eval and l2b_summary is not None else 0
    l2b_pass = True
    min_iou = float("nan")
    min_corr = float("nan")
    if l2b_eval:
        assert l2b_summary is not None
        if "mask_iou_min" in l2b_summary.columns:
            vals = pd.to_numeric(l2b_summary["mask_iou_min"], errors="coerce").dropna()
            if not vals.empty:
                min_iou = float(vals.min())
        if "raw_corr_min" in l2b_summary.columns:
            vals = pd.to_numeric(l2b_summary["raw_corr_min"], errors="coerce").dropna()
            if not vals.empty:
                min_corr = float(vals.min())
        l2b_pass = bool(l2b_summary["pass"].all())
    verdict["parity_l2b"] = {
        "min_mask_iou": min_iou,
        "min_raw_corr": min_corr,
        "raw_corr_tol": _L2B_RAW_CORR_TOL,
        "mask_iou_tol": _L2B_MASK_IOU_TOL,
        "evaluated": l2b_eval,
        "pass": l2b_pass,
        # Why jobs have no L2b row, {reason: jobs}; empty when every job has one.
        "skipped": dict(l2b_skipped or {}),
        # The raw-correlation arm, apart from the mask arm: how many L2b jobs
        # correlated at least one raw frame, and which did not, with why.
        "n_jobs": n_l2b_jobs,
        "n_jobs_raw_compared": n_l2b_jobs - len(raw_unevaluated),
        "raw_evaluated": bool(n_l2b_jobs and len(raw_unevaluated) < n_l2b_jobs),
        "raw_complete": bool(n_l2b_jobs and not raw_unevaluated),
        "jobs_raw_unevaluated": raw_unevaluated,
    }

    # Tracking: mass-conservation median + suspects — ADVISORY ONLY.
    # These are heuristic, tracker-dependent proxies (e.g. this STRACK pipeline's
    # genuine divisions carry a mass-conservation ratio ~1.5, not ~1, so the
    # ~[0.7,1.3] band flags normal divisions), so they are reported as diagnostics
    # and do NOT gate `trustworthy`. The headline verdict rests only on the exact
    # ground-truth layers: L1 invariants, L2a CSV↔h5 parity, L2b re-registration.
    mass_med = float("nan")
    if (
        not tracking_summary.empty
        and "mass_conservation_median" in tracking_summary.columns
    ):
        vals = pd.to_numeric(
            tracking_summary["mass_conservation_median"], errors="coerce"
        ).dropna()
        if not vals.empty:
            mass_med = float(vals.median())
    verdict["tracking"] = {
        "mass_conservation_median": mass_med,
        "n_suspect_tracks": n_suspects,
        # At-a-glance band signal — NOT a trustworthy gate (see above).
        "mass_conservation_in_band": bool(
            np.isnan(mass_med)
            or (_MASS_CONSERVATION_BAND[0] <= mass_med <= _MASS_CONSERVATION_BAND[1])
        ),
        "advisory": True,
        "gates_verdict": False,
    }

    # `trustworthy` rests only on the exact ground-truth layers; the L3 tracking
    # proxies are advisory and intentionally excluded. Those layers must also have
    # seen every job: one that raised or found no rows is in none of them, so an
    # incomplete coverage is REVIEW NEEDED (user 2026-11-16). A
    # sampled or narrowed run is a smaller claim, not a gap, and does not gate;
    # nor does L2b's absent raw arm (`parity_l2b.raw_complete`), reported only.
    coverage_complete = (
        True if coverage is None else bool(coverage.get("complete", True))
    )
    verdict["trustworthy"] = bool(
        verdict["invariants"]["pass"]
        and verdict["parity"]["pass"]
        and verdict["parity_l2b"]["pass"]
        and coverage_complete
    )
    return verdict


# ---------------------------------------------------------------------------
# Runner entry point
# ---------------------------------------------------------------------------


def _params(config: Mapping[str, Any], *, test: bool) -> dict[str, Any]:
    cfg = _section(config, "data_quality")
    ga = _section(config, "growth_analysis")

    def _g(key: str) -> Any:
        v = cfg.get(key)
        return v if v is not None else _DEFAULTS[key]

    _min_img = ga.get("min_image_number")
    return {
        "test": test,
        "parity_sample_frames": int(_g("parity_sample_frames")),
        "parity_rel_tol": float(_g("parity_rel_tol")),
        "montage_n_tracks": int(_g("montage_n_tracks")),
        "min_track_frames": int(_g("min_track_frames")),
        "id_switch_jump_factor": float(_g("id_switch_jump_factor")),
        "area_ratio_max": float(_g("area_ratio_max")),
        # Raised to the fit's floor, as growth_analysis reads it, so a configured
        # window below it recomputes the window the stored rates used.
        "min_image_number": max(
            MIN_IMAGE_NUMBER_FLOOR,
            int(_min_img if _min_img is not None else _DEFAULTS["min_image_number"]),
        ),
        "time_between_images_min": frame_interval_min(config),
        "pixel_size_um": _resolve_pixel_size_um(config),
    }


#: Why a verdict written by a run that QC'd nothing reads false.
NO_RESULT_REASON = (
    "every data-quality job failed or found no rows, so nothing was checked"
)


def _base_verdict(
    *,
    trustworthy: bool,
    per_split: Mapping[str, bool],
    population: Mapping[str, Any],
    biomass_weighted: Mapping[str, Any],
    coverage: Mapping[str, Any],
    splits_without_result: list[str],
    jobs_without_result: Mapping[str, Mapping[str, str]],
    l2b_raw_unevaluated: Mapping[str, Mapping[str, str]],
    any_written: bool,
    root_verdict: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The base ``data_quality_verdict.json`` of a split experiment, the one the
    study readers read; the advisory ``medium_switch`` and ``steady_state`` blocks
    are added to it afterwards. The channel root's tree QC'd beside named splits
    (no split declared) is one split here, ``root``, and its own full verdict is
    kept whole under ``root_verdict``.

    Args:
        trustworthy: Every split passed and none lacks a result.
        per_split: Each split's own ``trustworthy``, keyed by split label.
        population: Each split's L1c ``population`` block, keyed by split label.
        biomass_weighted: Each split's ``biomass_weighted`` block, keyed by split.
        coverage: The rolled-up coverage (`_aggregate_coverage`).
        splits_without_result: The splits whose every job was lost.
        jobs_without_result: ``{split: {"PosNN/Channel": reason}}`` for the jobs
            that raised or found no rows.
        l2b_raw_unevaluated: ``{split: {"PosNN/Channel": reason}}`` for the jobs
            whose L2b compared masks only (reported, never gated).
        any_written: Whether any split wrote a result; when none did the verdict
            also carries a ``reason``.
        root_verdict: The root split's own verdict, when the root reached a
            result beside named splits; ``None`` leaves the key out.
    """
    # What `trustworthy` covers and what it does not: the rolled-up
    # coverage, the jobs whose L2b compared masks only, and the splits and jobs
    # with no result, either of which makes it false.
    return {
        "trustworthy": trustworthy,
        "per_split": dict(per_split),
        "population": dict(population),
        "biomass_weighted": dict(biomass_weighted),
        "coverage": dict(coverage),
        "splits_without_result": list(splits_without_result),
        "jobs_without_result": dict(jobs_without_result),
        "l2b_raw_unevaluated": dict(l2b_raw_unevaluated),
        **({} if any_written else {"reason": NO_RESULT_REASON}),
        **({} if root_verdict is None else {"root_verdict": dict(root_verdict)}),
    }


class _SplitOutcome(NamedTuple):
    """What one split's QC produced: the files, the verdict (None when no job
    reached a result: ``written`` is then empty, though a named split's verdict
    file is still written reading false), the job count, and the
    coverage block, present whenever the split had jobs, so a split whose every
    job was lost is still described. The root split's verdict file is the base one, which
    ``run()`` writes once every split has run: the root's own verdict on an
    unsplit tree, the aggregate beside named splits."""

    written: list[str]
    verdict: dict[str, Any] | None
    n_jobs: int
    coverage: dict[str, Any] | None


def _run_data_quality_split(
    config: Mapping[str, Any],
    source_dir: Path,
    split_token: str,
    jobs: list[tuple[int, str, Path]],
    out: Path,
    params: dict[str, Any],
    color_map: dict[str, str],
    test: bool,
    progress_callback: ProgressCallback | None,
) -> _SplitOutcome:
    """QC one timelapse split's ``jobs`` (``run()``'s `_jobs_by_split`) into
    ``out``."""
    # Both halves of the one split output layout: `out` is the split
    # subdirectory, `suffix` decorates every filename written into it.
    suffix = _SCOPE_SUFFIX + split_file_suffix(split_token)
    verdict_suffix = split_file_suffix(split_token)
    if not jobs:
        return _SplitOutcome([], None, 0, None)

    _emit(
        progress_callback,
        f"Data-quality QC: {len(jobs)} job(s), pixel={params['pixel_size_um']} µm/px, "
        f"parity_frames={params['parity_sample_frames']} (test={test})",
    )
    # [INV-21] The record lives INSIDE the output directory, so `rm -rf` of the
    # split's outputs forces a full recompute by construction. Never in test mode:
    # those runs skip L2a, L2b and the montage and write under `Verifications/`, so a record
    # from one would be a different measurement wearing the same name.
    cache_dir = None if test else out / _DQ_CACHE_DIR_NAME
    results, failures = run_jobs_parallel(
        jobs,
        partial(
            _data_quality_job,
            params=params,
            config=config,
            source_dir=str(source_dir),
            cache_dir=cache_dir,
        ),
        config=config,
        ram_per_job_bytes=_DATA_QUALITY_RAM_PER_JOB_BYTES,
        on_result=lambda job, _res: _emit(
            progress_callback,
            f"Validated {display_position_number(config, job[0])}/{job[1]}",
        ),
        progress_callback=progress_callback,
        dashboard_title=f"data_quality · {split_token}",
    )
    for job, exc in failures:
        logger.warning(
            "Data-quality job %s/%s failed: %s",
            display_position_number(config, job[0]),
            job[1],
            exc,
        )

    ok_results = [r for r in results if isinstance(r, dict) and r.get("ok")]
    # Report the losses: a job that raised or found no rows is in no summary and
    # no layer of the verdict, so it is named in the coverage block instead.
    without_result = _jobs_without_result(jobs, ok_results, failures)
    if without_result:
        logger.warning(
            "data_quality%s: %d of %d job(s) produced no result and are in no layer "
            "of the verdict: %s",
            suffix,
            len(without_result),
            len(jobs),
            "; ".join(f"{j}: {why}" for j, why in without_result.items()),
        )
    coverage = _qc_coverage(config, jobs, test=test, without_result=without_result)
    if not ok_results:
        # The split's own verdict is flipped rather than left saying what the
        # previous run found; its tables stay, since a failed run never
        # wipes a prior good one. The root split's file IS the base verdict,
        # which `run()` writes.
        if verdict_suffix:
            save_json_atomic(
                out / f"data_quality_verdict{verdict_suffix}.json",
                {
                    "trustworthy": False,
                    "reason": NO_RESULT_REASON,
                    "coverage": coverage,
                },
            )
        return _SplitOutcome([], None, len(jobs), coverage)
    # Order the results: `run_jobs_parallel` returns them in completion order, and the
    # FIGURES and montage index do not go through `sort_for_output` (scatter z-order,
    # montage top-N) — two identical runs otherwise differ on disk ([INV-23]).
    ok_results.sort(key=lambda r: (int(r.get("pos", 0)), str(r.get("channel", ""))))

    # Say how many jobs were answered from the record and how many were computed.
    # The decision itself is made in the worker and its reason is logged there;
    # this is the one line that makes a resumed run legible at a glance, which is
    # the silence [INV-21] exists to remove.
    n_resumed = sum(1 for r in ok_results if r.get("resumed"))
    if n_resumed:
        _emit(
            progress_callback,
            f"Resumed {n_resumed} of {len(ok_results)} job(s) from "
            f"{_DQ_CACHE_DIR_NAME}/ — {len(ok_results) - n_resumed} recomputed",
        )

    out.mkdir(parents=True, exist_ok=True)
    # After the `ok_results` guard above, so a scope that produced nothing never wipes a
    # previous good run. No `keep` predicate: no file name here carries a position, so
    # narrowing by `positions.selected` or the `qc_positions` sample changes
    # these files' CONTENT and never leaves an out-of-scope file behind (unlike
    # growth_time_analysis, which once deleted them).
    _clear_stale_outputs(out, _OUTPUT_GLOBS)
    written: list[str] = []

    # ---- Flags ----
    all_flags = [f for r in ok_results for f in r.get("flags", [])]
    if all_flags:
        # `segment_index` is the recompute's: blank on a lineage-track flag.
        flag_cols = [
            "pos",
            "channel",
            _COL_TRACK,
            _COL_SEGMENT,
            _COL_FRAME,
            "rule",
            "observed",
            "expected",
        ]
        fdf = pd.DataFrame(all_flags)
        fdf = fdf[[c for c in flag_cols if c in fdf.columns]]
        save_csv_atomic(
            out / f"data_quality_flags{suffix}.csv", sort_for_output(fdf), index=False
        )
        written.append(f"data_quality_flags{suffix}.csv")

    # ---- Invariants summary ----
    inv_summary = _invariants_summary(ok_results)
    save_csv_atomic(
        out / f"data_quality_invariants_summary{suffix}.csv",
        sort_for_output(inv_summary),
        index=False,
    )
    written.append(f"data_quality_invariants_summary{suffix}.csv")

    # ---- Parity summary + scatter ----
    parity_summary = _parity_summary(ok_results)
    if not parity_summary.empty:
        save_csv_atomic(
            out / f"data_quality_parity_summary{suffix}.csv",
            sort_for_output(parity_summary),
            index=False,
        )
        written.append(f"data_quality_parity_summary{suffix}.csv")
        scatter_by_channel: dict[str, list[pd.DataFrame]] = {}
        for r in ok_results:
            sc = r.get("parity_scatter")
            if isinstance(sc, pd.DataFrame) and not sc.empty:
                scatter_by_channel.setdefault(r["channel"], []).append(sc)
        merged_scatter = {
            ch: pd.concat(v, ignore_index=True) for ch, v in scatter_by_channel.items()
        }
        _emit(progress_callback, "Parity scatter")
        written += _plot_parity_scatter(merged_scatter, out, color_map, suffix)

    # ---- L2b source-vs-h5 registration summary (best-effort) ----
    l2b_summary = _l2b_summary(ok_results)
    l2b_skipped = _l2b_skip_reasons(ok_results, test=test)
    if l2b_skipped and not test:
        logger.warning(
            "data_quality%s: L2b (source-TIFF re-registration) did not run for %d of "
            "%d job(s): %s%s",
            suffix,
            sum(l2b_skipped.values()),
            len(ok_results),
            "; ".join(f"{n} x {why}" for why, n in sorted(l2b_skipped.items())),
            ""
            if not l2b_summary.empty
            else " - no data_quality_parity_l2b_summary file is written",
        )
    if not l2b_summary.empty:
        save_csv_atomic(
            out / f"data_quality_parity_l2b_summary{suffix}.csv",
            sort_for_output(l2b_summary),
            index=False,
        )
        written.append(f"data_quality_parity_l2b_summary{suffix}.csv")
        raw_unevaluated = _l2b_raw_unevaluated(l2b_summary)
        if raw_unevaluated:
            logger.warning(
                "data_quality%s: L2b compared masks only, with no raw-image "
                "correlation, for %d of %d job(s); its pass there rests on mask IoU "
                "alone: %s",
                suffix,
                len(raw_unevaluated),
                len(l2b_summary),
                "; ".join(f"{j}: {why}" for j, why in raw_unevaluated.items()),
            )

    # ---- Tracking summary + QC panel + suspects ----
    tracking_rows = pd.DataFrame(
        [
            {"pos": r["pos"], "channel": r["channel"], **r["tracking"]}
            for r in ok_results
            if r.get("tracking")
        ]
    )
    if not tracking_rows.empty:
        save_csv_atomic(
            out / f"data_quality_tracking_summary{suffix}.csv",
            sort_for_output(tracking_rows),
            index=False,
        )
        written.append(f"data_quality_tracking_summary{suffix}.csv")
    all_suspects = [s for r in ok_results for s in r.get("suspects", [])]
    if all_suspects:
        save_csv_atomic(
            out / f"data_quality_suspect_tracks{suffix}.csv",
            sort_for_output(pd.DataFrame(all_suspects)),
            index=False,
        )
        written.append(f"data_quality_suspect_tracks{suffix}.csv")
    mass_ratios: list[float] = []
    cells_per_frame: dict[str, list[list[int]]] = {}
    for r in ok_results:
        cpf = _cells_per_frame_pairs(r.get("cells_per_frame"))
        if cpf:
            cells_per_frame[f"{position_name(r['pos'])}/{r['channel']}"] = cpf
        # Pooled across positions and channels, which is the unit the panel's
        # histogram is per — one bar per DIVISION, not per position. A per-
        # position median substituted here would be a different quantity under
        # the same axis label.
        mass_ratios.extend(
            float(v)
            for v in (r.get("mass_ratios") or [])
            if isinstance(v, (int, float)) and math.isfinite(float(v))
        )
    _emit(progress_callback, "Tracking-QC panel")
    written += _plot_tracking_qc(
        tracking_rows,
        mass_ratios,
        cells_per_frame,
        out,
        suffix,
    )

    # ---- Montage (best-effort) ----
    if not test:
        _emit(progress_callback, "Visual QC montage")
        candidates = [m for r in ok_results for m in r.get("montage", [])]
        job_dirs = {(p, c): d for (p, c, d) in jobs}
        montage_files, montage_index = _render_montage(
            candidates,
            job_dirs,
            out,
            params["montage_n_tracks"],
            color_map,
            config=config,
            source_dir=source_dir,
        )
        written += montage_files
        if montage_index:
            save_csv_atomic(
                out / f"data_quality_montage_index{suffix}.csv",
                pd.DataFrame(montage_index),
                index=False,
            )
            written.append(f"data_quality_montage_index{suffix}.csv")

    # ---- L1c population (advisory) ----
    split_range: tuple[int, int] | None = None
    for name, lo, hi in _resolve_split_ranges(config):
        if split_token != ROOT_SPLIT_TOKEN and name.lower() == str(split_token).lower():
            split_range = (lo, hi)
    pop_channels, pop_reason = _population_channels(config, source_dir)
    pop_summary = _population_summary(
        source_dir / SEGMENTATION_DIR_NAME,
        sorted({p for p, _c, _d in jobs}),
        split_range,
        channels=pop_channels,
    )
    if not pop_summary.empty:
        save_csv_atomic(
            out / f"data_quality_population_summary{suffix}.csv",
            sort_for_output(pop_summary),
            index=False,
        )
        written.append(f"data_quality_population_summary{suffix}.csv")
    population = _population_verdict(pop_summary, pop_reason)
    if population["positions_collapsed"] or population["positions_orphan_excess"]:
        logger.warning(
            "data_quality%s: population collapse in %s; orphans exceed called cells in %s — "
            "these positions' cells stopped being resolvable; every other layer passes them",
            suffix,
            display_position_names(
                ", ".join(population["positions_collapsed"]), chamber_labels(config)
            )
            or "none",
            display_position_names(
                ", ".join(population["positions_orphan_excess"]), chamber_labels(config)
            )
            or "none",
        )
    if population["positions_strain_washout"]:
        logger.info(
            "data_quality%s: strain washed out of an intact chamber (Phase held) in %s — "
            "not a resolution failure",
            suffix,
            display_position_names(
                ", ".join(population["positions_strain_washout"]),
                chamber_labels(config),
            ),
        )

    # ---- Biomass-weighted gap (advisory) ----
    bw_summary = _biomass_weighted_summary(
        source_dir, config, split_token, jobs, test=test
    )
    if not bw_summary.empty:
        save_csv_atomic(
            out / f"data_quality_biomass_weighted_summary{suffix}.csv",
            sort_for_output(bw_summary),
            index=False,
        )
        written.append(f"data_quality_biomass_weighted_summary{suffix}.csv")
    biomass_weighted = _biomass_weighted_verdict(bw_summary)
    if biomass_weighted["positions_over_gap"]:
        logger.warning(
            "data_quality%s: the biomass-weighted rate differs from the reported one "
            "by more than %g h^-1 in %s — cell size or filamentation is steering "
            "the reported rate there (advisory)",
            suffix,
            BIOMASS_WEIGHTED_GAP_PER_HOUR,
            display_position_names(
                "; ".join(biomass_weighted["positions_over_gap"]),
                chamber_labels(config),
            ),
        )

    # ---- Verdict + per-position report ----
    n_suspects = len({(s["pos"], s["channel"], s[_COL_TRACK]) for s in all_suspects})
    verdict = _build_verdict(
        inv_summary,
        parity_summary,
        tracking_rows,
        n_suspects,
        params["parity_rel_tol"],
        l2b_summary,
        coverage=coverage,
        parity_expected=not test,
        population=population,
        biomass_weighted=biomass_weighted,
        l2b_skipped=l2b_skipped,
    )
    # The root split's file is the base verdict, written by `run()` once every
    # split has run, so it never stands alone in the meantime while named splits
    # beside it are still being QC'd.
    if verdict_suffix:
        save_json_atomic(out / f"data_quality_verdict{verdict_suffix}.json", verdict)
    written.append(f"data_quality_verdict{verdict_suffix}.json")

    report = _per_position_report(inv_summary, tracking_rows)
    if not report.empty:
        # `position_label` beside `pos`: how a reader names a chamber.
        report = with_position_label(sort_for_output(report), config, column="pos")
        save_csv_atomic(out / f"data_quality_report{suffix}.csv", report, index=False)
        written.append(f"data_quality_report{suffix}.csv")

    return _SplitOutcome(written, verdict, len(jobs), coverage)


def run(
    config: Mapping[str, Any],
    *,
    test: bool = False,
    progress_callback: ProgressCallback | None = None,
) -> StageResult:
    """Validate the basic per-cell columns against masks/images + self-consistency.

    Split-aware: each timelapse split is QC'd separately into its own subfolder
    (``data_quality/<split>/``), flat for an unsplit experiment. An aggregate verdict
    over every split is also written at the base so ``growth_database`` + verify keep
    one top-level ``data_quality_verdict.json``; with no split declared, a channel
    root's tree beside named split folders is the ``root`` split of that aggregate,
    its own verdict kept under ``root_verdict``. While
    `splits.split_ranges` declares splits, a tracking folder of a split it does
    not declare (a renamed split) and the unsplit root (from before splits were
    added) are named in the message and `details["stale_split_folders"]`, not
    checked. A run `--positions` narrowed to other positions than the
    config file selects writes its whole tree, verdict included, to
    `whole_chamber/data_quality_selected_positions/` and leaves the experiment-wide
    `data_quality/` tree and its verdict as they were.

    Args:
        config: The experiment config: the source directory, position and channel
            selections, the `data_quality` section, pixel size, and `growth_analysis`'s
            frame interval, `min_image_number` and declared exclusions.
        test: Test mode (`--test`): the first `_TEST_MAX_POSITIONS` selected positions,
            without the L2 layers or a resume record, under
            `Growth_rates_analysis/Verifications/whole_chamber/data_quality/`.
        progress_callback: Called with each progress message (one string) on the driver;
            `None` sends them to the log at INFO instead.
    """
    src_str = source_directory(config)
    if not src_str:
        return StageResult("data_quality", 1, "source_directory not set in config")
    source_dir = Path(src_str)

    tracking_root = _resolve_tracking_root(source_dir)
    if tracking_root is None:
        return StageResult(
            "data_quality",
            1,
            "No tracking output found. Run tracking + lineage first.",
        )

    # A declared exclusion changes nothing here: this QC of the
    # excluded chamber IS the proof of its reason, so it runs on every position it
    # is asked to check (`positions.selected` narrows that).
    # It is named, so a reader of the verdict knows which chamber the level
    # statistics leave out.
    try:
        declared_excluded = log_declared_exclusions(
            replicate_gate(config), "data_quality"
        )
        # The reporter-only exclusion reaches only the steady-state
        # panels of the reporter values (`measure_timeline`); refused here, like
        # the declaration, before anything is written.
        reporter_out = reporter_exclusions(config)
        reporter_excluded = (
            log_reporter_exclusions(reporter_out, "data_quality")
            if reporter_channels(config)
            else {}
        )
        params = _params(config, test=test)
    except ConfigRefusedError as exc:
        return StageResult("data_quality", 1, str(exc))
    expt_config: str | None = resolve_expt_config(config, source_dir, "data_quality")
    # The one door (it was an inline copy of it), so the legend labels ride along.
    color_map = channel_color_map(expt_config)

    base_out = _dq_base_out(config, source_dir, test=test)
    # A run --positions narrowed is not the experiment's QC: its tree is beside
    # the experiment's, which it never touches, and the message says so.
    narrowed_note = ""
    if base_out.name == SELECTED_POSITIONS_DIR_NAME:
        names = display_position_list(config, _resolve_positions_int(config))
        narrowed_note = (
            f" Narrowed by --positions to {names}: written to {base_out}, beside the "
            "experiment-wide verdict, which this run left as it was; run without "
            "--positions to update that one."
        )

    try:
        split_order, stale_folders = _split_order(config, tracking_root)
    except ValueError as exc:
        return StageResult("data_quality", 1, str(exc))
    # Folders of splits the config no longer declares (a renamed split, the
    # pre-split root): named, never QC'd.
    # The checks read the cells' area, centroid and shape off the lineage tables:
    # one built without its cell properties is refused by name, before anything is
    # written.
    jobs_by_split = _jobs_by_split(config, split_order, test=test)
    refusal = _cell_props_refusal(config, jobs_by_split)
    if refusal:
        return StageResult("data_quality", 1, refusal)
    stale_note = stale_split_note(stale_folders, verb="Not checked")
    if stale_note:
        _emit(progress_callback, stale_note.strip())

    all_written: list[str] = []
    key_plots: list[str] = []
    verdicts: dict[str, bool] = {}
    l2b_skipped_by_split: dict[str, dict[str, int]] = {}
    #: {split: the advisory L1c population block} — named positions travel to the
    #: message and the details, because a collapsed chamber is exactly the finding
    #: every gating layer passes ([INV-23]: report the losses, not just the survivors).
    population: dict[str, dict[str, Any]] = {}
    #: {split: the advisory biomass-weighted block}, named the same way.
    biomass_weighted: dict[str, dict[str, Any]] = {}
    #: {split: coverage block}, kept for a split whose every job was lost too, so
    #: the base verdict says what it covered.
    coverage_by_split: dict[str, dict[str, Any]] = {}
    #: Splits that had jobs and wrote nothing: absent from `per_split`, named here.
    splits_without_result: list[str] = []
    #: The root split's own full verdict, when it reached a result.
    root_verdict: dict[str, Any] | None = None
    #: {split: {PosNN/Channel: reason}} for jobs in no layer of the verdict.
    jobs_without_result: dict[str, dict[str, str]] = {}
    #: {split: {PosNN/Channel: reason}} where L2b compared masks only.
    l2b_raw_unevaluated: dict[str, dict[str, str]] = {}
    total_jobs = 0
    any_jobs = False
    for split_token in split_order:
        split_label = split_label_or_none(split_token)
        out = split_output_dir(base_out, split_token)
        if split_label:
            _emit(progress_callback, f"── data-quality split '{split_label}' ──")
        outcome = _run_data_quality_split(
            config,
            source_dir,
            split_token,
            jobs_by_split[split_token],
            out,
            params,
            color_map,
            test,
            progress_callback,
        )
        written, verdict, n_jobs = outcome.written, outcome.verdict, outcome.n_jobs
        split_name = split_label or "root"
        total_jobs += n_jobs
        if n_jobs:
            any_jobs = True
        if outcome.coverage is not None:
            coverage_by_split[split_name] = outcome.coverage
            if outcome.coverage.get("jobs_without_result"):
                jobs_without_result[split_name] = dict(
                    outcome.coverage["jobs_without_result"]
                )
        if not written:
            if n_jobs:
                splits_without_result.append(split_name)
            continue
        raw_uneval = (verdict or {}).get("parity_l2b", {}).get("jobs_raw_unevaluated")
        if raw_uneval:
            l2b_raw_unevaluated[split_name] = dict(raw_uneval)
        prefix = f"{split_label}/" if split_label else ""
        all_written += [prefix + f for f in written]
        key_plots += [str(out / f) for f in written if f.endswith(".png")]
        verdicts[split_label or "root"] = bool(verdict and verdict.get("trustworthy"))
        if split_name == "root":
            root_verdict = verdict
        l2b_skipped = (verdict or {}).get("parity_l2b", {}).get("skipped")
        if l2b_skipped:
            l2b_skipped_by_split[split_label or "root"] = l2b_skipped
        if verdict and isinstance(verdict.get("population"), Mapping):
            population[split_label or "root"] = dict(verdict["population"])
        if verdict and isinstance(verdict.get("biomass_weighted"), Mapping):
            biomass_weighted[split_label or "root"] = dict(verdict["biomass_weighted"])

    if not any_jobs:
        selected = _selected_positions(config)
        if selected:
            return StageResult(
                "data_quality",
                1,
                f"No lineage tables found under {tracking_root} for the selected "
                f"position(s) {display_position_list(config, selected)} "
                "(positions.selected, or --positions for this run)." + stale_note,
                {"stale_split_folders": stale_folders},
            )
        return StageResult(
            "data_quality",
            1,
            f"No lineage tables found under {tracking_root}. Run lineage first."
            + stale_note,
            {"stale_split_folders": stale_folders},
        )
    # A split whose every job was lost has no entry in `verdicts`, so it is gated
    # here: the verdict cannot vouch for a split it never saw.
    all_trust = bool(verdicts) and all(verdicts.values()) and not splits_without_result
    # The base verdict, the one file growth_database, the study readers, verify and
    # `friendchip status` read. On an unsplit tree it is the root's own verdict. Once
    # any named split ran, it is the aggregate over every split, with the root's own
    # verdict kept under `root_verdict`: the root's alone would read TRUSTWORTHY over a
    # split that failed. Ask whether a named split ran, not whether there is
    # more than one. A single named split's verdict lies one level down, and a stray
    # folder with no lineage table did not run.
    named_split_ran = any(sp != "root" for sp in coverage_by_split)
    collapsed_by_split = {
        sp: blk.get("positions_collapsed") or []
        for sp, blk in population.items()
        if blk.get("positions_collapsed")
    }
    excess_by_split = {
        sp: blk.get("positions_orphan_excess") or []
        for sp, blk in population.items()
        if blk.get("positions_orphan_excess")
    }
    washout_by_split = {
        sp: blk.get("positions_strain_washout") or []
        for sp, blk in population.items()
        if blk.get("positions_strain_washout")
    }
    bw_over_by_split = {
        sp: blk.get("positions_over_gap") or []
        for sp, blk in biomass_weighted.items()
        if blk.get("positions_over_gap")
    }
    coverage = _aggregate_coverage(coverage_by_split, test=test)
    if root_verdict is not None and not named_split_ran:
        save_json_atomic(base_out / "data_quality_verdict.json", root_verdict)
    else:
        save_json_atomic(
            base_out / "data_quality_verdict.json",
            _base_verdict(
                trustworthy=all_trust,
                per_split=verdicts,
                population=population,
                biomass_weighted=biomass_weighted,
                coverage=coverage,
                splits_without_result=splits_without_result,
                jobs_without_result=jobs_without_result,
                l2b_raw_unevaluated=l2b_raw_unevaluated,
                any_written=bool(all_written),
                root_verdict=root_verdict,
            ),
        )
    if not all_written:
        # Every job failed: rc=1, and the base verdict above now reads false, so
        # the study readers stop admitting the acquisition on the previous run's
        # verdict. A run --positions narrowed flips only its own side
        # verdict; the experiment's is not this run's to judge.
        return StageResult(
            "data_quality",
            1,
            "All data-quality jobs failed or produced no data; the verdict now "
            f"reads REVIEW NEEDED ({base_out / 'data_quality_verdict.json'}): "
            f"{_name_by_split(jobs_without_result, labels=chamber_labels(config))}."
            + stale_note
            + narrowed_note,
            {
                "out_dir": str(base_out),
                "stale_split_folders": stale_folders,
                "verdict": {
                    "trustworthy": False,
                    "per_split": verdicts,
                    "splits_without_result": splits_without_result,
                    "jobs_without_result": jobs_without_result,
                },
                "coverage": coverage,
                "jobs_without_result": jobs_without_result,
            },
        )
    # Where the medium switched and where each stretch is steady, over the whole
    # movie and every selected position (not the QC sample): advisory blocks
    # beside the verdict, never a gate.
    timeline_lines, timeline_details = _timeline_pass(
        config,
        source_dir,
        tracking_root,
        split_order,
        base_out,
        test=test,
        written=all_written,
        color_map=color_map,
    )
    # A crop that holds two chambers, named; advisory like the above.
    wall_lines, wall_details = _crop_wall_pass(
        config,
        tracking_root,
        split_order,
        base_out,
        test=test,
    )
    timeline_lines = [*timeline_lines, *wall_lines]
    timeline_details = {**timeline_details, **wall_details}
    verification = verify_data_quality_outputs(
        config, test=test, jobs_by_split=jobs_by_split
    )
    verdict_word = "TRUSTWORTHY" if all_trust else "REVIEW NEEDED"
    n_splits = len(verdicts)
    msg = (
        f"Data-quality QC complete: {total_jobs} job(s)"
        + (f" across {n_splits} split(s)" if n_splits > 1 else "")
        + f", verdict={verdict_word}. {len(all_written)} file(s) in {base_out}."
    )
    labels = chamber_labels(config)

    def shown(names: Sequence[str]) -> list[str]:
        """The verdict's raw names as a reader sees them (``PosNN-kk``)."""
        return [display_position_names(n, labels) for n in names]

    if collapsed_by_split or excess_by_split:
        # Advisory, but NAMED: the verdict word cannot carry it and a reader of the
        # Telegram line must not learn about a dead chamber from a growth mean.
        parts = [
            f"{'/'.join(shown(v))}{'' if sp == 'root' else f' ({sp})'}"
            for sp, v in collapsed_by_split.items()
        ]
        msg += (
            " Population collapse (cells stopped being resolvable) in: "
            + "; ".join(parts)
            + "."
            if parts
            else ""
        )
        parts = [
            f"{'/'.join(shown(v))}{'' if sp == 'root' else f' ({sp})'}"
            for sp, v in excess_by_split.items()
        ]
        msg += (
            " Orphans outnumber called mCherry cells in: " + "; ".join(parts) + "."
            if parts
            else ""
        )
    if splits_without_result:
        msg += (
            " No result in split(s) "
            + ", ".join(splits_without_result)
            + ", so the verdict reads REVIEW NEEDED."
        )
    if jobs_without_result:
        n_lost = sum(len(v) for v in jobs_without_result.values())
        msg += (
            f" {n_lost} job(s) produced no result and are in no layer of the "
            f"verdict, which reads REVIEW NEEDED: {_name_by_split(jobs_without_result)}."
        )
    if l2b_raw_unevaluated:
        msg += (
            " L2b compared masks only, with no raw-image correlation, for "
            f"{_name_by_split(l2b_raw_unevaluated, labels=labels)}."
        )
    if washout_by_split:
        parts = [
            f"{'/'.join(shown(v))}{'' if sp == 'root' else f' ({sp})'}"
            for sp, v in washout_by_split.items()
        ]
        msg += (
            " Strain washout, chamber intact (Phase held; not a "
            "resolution failure) in: " + "; ".join(parts) + "."
        )
    if bw_over_by_split:
        parts = [
            f"{'; '.join(shown(v))}{'' if sp == 'root' else f' ({sp})'}"
            for sp, v in bw_over_by_split.items()
        ]
        msg += (
            f" Biomass-weighted rate differs from the reported one by more than "
            f"{BIOMASS_WEIGHTED_GAP_PER_HOUR:g} h^-1 (advisory — cell size is steering "
            "the reported rate) in: " + " | ".join(parts) + "."
        )
    if timeline_lines:
        msg += " " + " ".join(
            line[0].upper() + line[1:] + "." for line in timeline_lines
        )
    msg += stale_note + narrowed_note
    _emit(progress_callback, msg)
    return StageResult(
        "data_quality",
        0,
        msg,
        {
            "out_dir": str(base_out),
            "verdict": {
                "trustworthy": all_trust,
                "per_split": verdicts,
                "splits_without_result": splits_without_result,
                "jobs_without_result": jobs_without_result,
            },
            "coverage": coverage,
            "jobs_without_result": jobs_without_result,
            "l2b_raw_unevaluated": l2b_raw_unevaluated,
            "population": population,
            "biomass_weighted": biomass_weighted,
            # The whole-movie switch and steady-state summary;
            # the full blocks are in the verdict.
            **timeline_details,
            # Why a split has no L2b summary file, {split: {reason: jobs}}; the
            # reason is also a warning in the log (a missing output states one).
            "l2b_skipped": l2b_skipped_by_split,
            # Declared out of the level statistics, QC'd here as every position
            # is — the evidence for the reason.
            "declared_excluded": declared_excluded,
            # Reporter readouts declared out of the reporter steady-state panels,
            # growth and QC untouched.
            "reporter_excluded": reporter_excluded,
            # Tracking folders of undeclared splits, and the pre-split root once
            # splits are declared: named, not QC'd.
            "stale_split_folders": stale_folders,
            "outputs": all_written,
            "verification": verification,
            "key_plots": key_plots,
            "notify_params": [
                ["jobs", str(total_jobs)],
                ["verdict", verdict_word],
                ["splits", str(n_splits)],
            ],
            "notify_paths": [["Data quality", str(base_out)]],
        },
    )


def _timeline_pass(
    config: Mapping[str, Any],
    source_dir: Path,
    tracking_root: Path,
    split_order: list[str],
    base_out: Path,
    *,
    test: bool,
    written: list[str],
    color_map: dict[str, str],
) -> tuple[list[str], dict[str, Any]]:
    """Measure switches and steady state and count the growth windows that hold a
    shared disturbance, add the three blocks to the base verdict and draw the
    switch figures; ``(message lines, details)``. Appends the figures'
    names to *written*. Advisory: a failure here is logged, never fatal."""
    # Before the measurement: one that fails leaves no block in the verdict, so an
    # earlier run's figures would stand beside nothing they were drawn from.
    _clear_stale_outputs(base_out, _TIMELINE_GLOBS)
    positions = list(
        _discover_tracking_positions(
            tracking_root, _selected_positions(config), config=config
        )
    )
    if test:
        positions = positions[:_TEST_MAX_POSITIONS]
    try:
        timeline = measure_timeline(config, source_dir, positions, split_order)
    except (OSError, ValueError, KeyError) as exc:
        logger.warning(
            "data_quality: switch / steady-state measurement failed: %s", exc
        )
        return [f"medium switch and steady state not measured ({exc})"], {}
    verdict_path = base_out / "data_quality_verdict.json"
    try:
        verdict = json.loads(verdict_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        verdict = {}
    switch_figures = _draw_switches(config, timeline, positions, base_out, color_map)
    verdict["medium_switch"] = timeline["medium_switch"]
    verdict["steady_state"] = timeline["steady_state"]
    verdict["shared_disturbance_windows"] = timeline["shared_disturbance_windows"]
    save_json_atomic(verdict_path, verdict)
    written += switch_figures
    name = f"data_quality_medium_switch{_SCOPE_SUFFIX}.png"
    if draw_switch_figure(
        timeline["signals"],
        timeline["hours"],
        timeline["medium_switch"],
        base_out / name,
        step_h=timeline["step_h"],
    ):
        written.append(name)
    lines = [
        switch_summary(timeline["medium_switch"]),
        *switch_cohort_summaries(timeline["medium_switch"]),
        *window_summaries(timeline["steady_state"]),
        *disturbed_window_summaries(timeline["shared_disturbance_windows"]),
        *unread_table_lines(
            config, searches=(timeline["medium_switch"], timeline["steady_state"])
        ),
    ]
    for line in lines:
        logger.info("data_quality: %s", line)
    details = {
        "medium_switch": {
            k: timeline["medium_switch"].get(k)
            for k in (
                "evaluated",
                "declared_switches",
                "declared_source",
                "candidates",
                "agrees_with_declared",
            )
        },
        "steady_state_windows": [
            {
                k: w[k]
                for k in ("split", "window", "frames_not_steady_max", "plateaus_max")
            }
            for w in timeline["steady_state"].get("windows") or []
        ],
        "shared_disturbance_windows": timeline["shared_disturbance_windows"],
    }
    return lines, details


def crop_wall_gaps(
    min_cols: Any, max_cols: Any, pixel_size_um: float
) -> list[dict[str, float]]:
    """The empty bands between occupied stretches of a crop's columns, in µm.

    The columns any cell's bounding box covers (``[min, max)``, every cell-frame
    given) are occupied; a run of unoccupied columns with an occupied stretch on
    each side is a band, and stretches split by a band narrower than
    `CROP_WALL_MIN_UM` count as one. Returned: each band at least `CROP_WALL_MIN_UM` wide
    whose two neighbouring stretches are each at least `CROP_CHAMBER_MIN_UM`
    wide, as ``{"from_um", "to_um", "width_um"}`` from the crop's left edge. An
    empty list for a crop that holds one chamber.

    Args:
        min_cols: Each cell-frame's bounding-box first column (array-like, pixels).
        max_cols: Each cell-frame's bounding-box end column, exclusive (array-like,
            as long as *min_cols*).
        pixel_size_um: The image's µm per pixel, positive.
    """
    lo = np.asarray(min_cols, dtype=float)
    hi = np.asarray(max_cols, dtype=float)
    ok = np.isfinite(lo) & np.isfinite(hi) & (hi > lo)
    if not ok.any():
        return []
    lo, hi = lo[ok].astype(np.int64), hi[ok].astype(np.int64)
    width = int(hi.max())
    cover = np.zeros(width + 1, dtype=np.int64)
    np.add.at(cover, np.clip(lo, 0, width), 1)
    np.add.at(cover, np.clip(hi, 0, width), -1)
    occupied = np.cumsum(cover)[:width] > 0
    edges = np.flatnonzero(np.diff(np.r_[0, occupied.astype(np.int8), 0]))
    px = float(pixel_size_um)
    # Stretches separated by a band narrower than a wall are one stretch: a
    # chamber's own sub-micron holes must not cut a sliver off it.
    runs: list[list[int]] = []
    for start, end in zip(edges[::2].tolist(), edges[1::2].tolist(), strict=True):
        if runs and (start - runs[-1][1]) * px < CROP_WALL_MIN_UM:
            runs[-1][1] = end
        else:
            runs.append([start, end])
    out: list[dict[str, float]] = []
    for (a0, a1), (b0, b1) in itertools.pairwise(runs):
        if (
            (b0 - a1) * px >= CROP_WALL_MIN_UM
            and (a1 - a0) * px >= CROP_CHAMBER_MIN_UM
            and (b1 - b0) * px >= CROP_CHAMBER_MIN_UM
        ):
            out.append(
                {
                    "from_um": round(a1 * px, 1),
                    "to_um": round(b0 * px, 1),
                    "width_um": round((b0 - a1) * px, 1),
                }
            )
    return out


def _crop_wall_pass(
    config: Mapping[str, Any],
    tracking_root: Path,
    split_order: list[str],
    base_out: Path,
    *,
    test: bool,
) -> tuple[list[str], dict[str, Any]]:
    """Name each selected position whose crop holds more than one chamber
    (`crop_wall_gaps` over every channel's and split's cells), as the
    ``crop_walls`` block of the base verdict; ``(message lines, details)``.
    Advisory, never a gate: depth, density and every per-frame
    reporter background mix the two chambers, which only redrawn crops fix.

    A position with a lineage table that could not be read is named in
    ``positions_not_read`` and not checked: the cells of the missing table could
    fill a band the others leave empty."""
    positions = list(
        _discover_tracking_positions(
            tracking_root, _selected_positions(config), config=config
        )
    )
    if test:
        positions = positions[:_TEST_MAX_POSITIONS]
    px = _resolve_pixel_size_um(config)
    walls: dict[str, list[dict[str, float]]] = {}
    not_read: list[str] = []
    for pos, pos_dir in positions:
        parts = []
        unreadable = False
        for ch in growth_channels(config):
            for tok in split_order:
                files = split_lineage(pos_dir, ch, tok)
                if files is None:
                    continue
                try:
                    table = read_lineage_csv(
                        files.updated_or_raw(),
                        wanted=(_COL_BB_MINC, _COL_BB_MAXC),
                        required=(_COL_BB_MINC, _COL_BB_MAXC),
                        raise_unreadable=True,
                    )
                except (OSError, ValueError):  # logged by the reader, named below
                    unreadable = True
                    continue
                if table is not None:
                    parts.append(table)
        if unreadable:
            not_read.append(position_name(int(pos)))
            continue
        if not parts:
            continue
        cells = pd.concat(parts, ignore_index=True)
        gaps = crop_wall_gaps(cells[_COL_BB_MINC], cells[_COL_BB_MAXC], px)
        if gaps:
            walls[position_name(int(pos))] = gaps
    block = {
        "advisory": True,
        "gates_verdict": False,
        "min_wall_um": CROP_WALL_MIN_UM,
        "min_chamber_um": CROP_CHAMBER_MIN_UM,
        "positions_checked": len(positions) - len(not_read),
        "positions": walls,
        "positions_not_read": not_read,
    }
    verdict_path = base_out / "data_quality_verdict.json"
    try:
        verdict = json.loads(verdict_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        verdict = {}
    verdict["crop_walls"] = block
    save_json_atomic(verdict_path, verdict)
    labels = chamber_labels(config)
    unread_lines = unread_table_lines(config, crops_not_read=not_read)
    for line in unread_lines:
        logger.warning("data_quality: %s", line)
    if not walls:
        return unread_lines, {"crop_walls": {}}

    def bands(gaps: list[dict[str, float]]) -> str:
        return ", ".join(f"{g['from_um']:g}-{g['to_um']:g} um" for g in gaps)

    named = "; ".join(
        f"{display_position_names(pos, labels)} (empty band {bands(gaps)})"
        for pos, gaps in walls.items()
    )
    line = (
        f"crop holds more than one chamber (a band no cell crossed in the "
        f"whole movie) in: {named}; cut each into chambers with Add chamber on "
        "the Crop / Stab page"
    )
    logger.warning("data_quality: %s", line)
    return [line, *unread_lines], {"crop_walls": walls}


def _per_position_report(
    inv_summary: pd.DataFrame, tracking_rows: pd.DataFrame
) -> pd.DataFrame:
    """Per (pos, channel) roll-up combining invariants + tracking metrics."""
    if inv_summary.empty:
        return pd.DataFrame()
    hard_rules = [r for r in _INVARIANT_RULES if r not in _SOFT_RULES]
    rep = inv_summary.copy()
    viol_cols = [f"n_{r}" for r in hard_rules if f"n_{r}" in rep.columns]
    rep["n_hard_violations"] = rep[viol_cols].sum(axis=1) if viol_cols else 0
    cols = ["pos", "channel", "n_cells", "n_tracks", "n_hard_violations"]
    rep = rep[[c for c in cols if c in rep.columns]]
    if not tracking_rows.empty:
        keep = [
            "pos",
            "channel",
            "fragmentation_rate",
            "n_suspect_tracks",
            "mass_conservation_median",
        ]
        keep = [c for c in keep if c in tracking_rows.columns]
        rep = rep.merge(tracking_rows[keep], on=["pos", "channel"], how="left")
    return rep.sort_values(["pos", "channel"])


# ---------------------------------------------------------------------------
# Verification ([INV-11])
# ---------------------------------------------------------------------------


def verify_data_quality_outputs(
    config: Mapping[str, Any],
    *,
    test: bool = False,
    jobs_by_split: Mapping[str, list[tuple[int, str, Path]]] | None = None,
) -> dict[str, Any]:
    """Check the verdict and the per-job summaries cover every job.

    [INV-11] The verifier resolves ``run()``'s own jobs (the shared
    ``_resolve_jobs``) and confirms the invariants summary carries a row per
    (pos, channel). Out of test mode the parity summary must carry one too: every
    job that reaches a result records an L2a coverage row, evaluated or not, so a missing row means the file is not this run's. Test mode
    skips L2a, so none is required there. Each split's own verdict must be on disk, and a split whose
    verdict says no job reached a result fails: its summaries are then a previous
    run's. The figures at each
    declared switch are the ones the verdict names. The montage / flags /
    L2b are best-effort and not verified. A config `--positions` narrowed is
    checked in the side tree its run wrote (`_dq_base_out`).

    Args:
        config: The experiment config (the loaded `friendchip_config.json`).
        test: Check what a `test=True` run writes (under
            `Growth_rates_analysis/Verifications/`) instead of the full run's outputs.
            The scope is `run()`'s own ([INV-11]).
        jobs_by_split: The jobs `run()` resolved per split, passed when it checks its
            own outputs. `None` resolves them here, in the same way.
    """
    src_str = source_directory(config)
    if not src_str:
        return {"ok": False, "error": "source_directory not set"}
    source_dir = Path(src_str)
    base_out = _dq_base_out(config, source_dir, test=test)
    try:
        frame_interval_min(config)
    except ConfigRefusedError as exc:
        return {"ok": False, "error": str(exc), "found": [], "missing": []}

    tracking_root = _resolve_tracking_root(source_dir)
    # [INV-11] run()'s own splits, through its door; with no Tracking tree, only
    # the unsplit layout can be checked.
    if tracking_root is None:
        split_order = [ROOT_SPLIT_TOKEN]
    else:
        try:
            split_order, _stale = _split_order(config, tracking_root)
        except ValueError as exc:
            return {"ok": False, "error": str(exc), "found": [], "missing": []}
        if not split_order:
            # run() checked nothing: a verdict on disk is an earlier run's.
            return {
                "ok": False,
                "error": "no declared split has tracking output to check (every folder is stale)",
                "found": [],
                "missing": [],
            }
    # What run() would refuse is not verified on an earlier run's verdict.
    if jobs_by_split is None:
        jobs_by_split = _jobs_by_split(config, split_order, test=test)
    refusal = _cell_props_refusal(config, jobs_by_split)
    if refusal:
        return {"ok": False, "error": refusal, "found": [], "missing": []}
    if not base_out.is_dir():
        return {"ok": False, "missing": [str(base_out)], "found": []}

    found: list[str] = []
    missing: list[str] = []

    # Top-level verdict (the aggregate once a named split ran, the root's own full
    # verdict on an unsplit tree).
    verdict_path = base_out / "data_quality_verdict.json"
    if verdict_path.exists() and verdict_path.stat().st_size > 0:
        found.append(str(verdict_path.relative_to(source_dir)))
    else:
        missing.append(str(verdict_path.relative_to(source_dir)))

    for split_token in split_order:
        split_label = split_label_or_none(split_token)
        out_dir = split_output_dir(base_out, split_token)
        # [INV-11] mirror the FILENAME too: run() writes `<name>_<split>.ext`.
        v_suffix = _SCOPE_SUFFIX + split_file_suffix(split_token)
        expected = {(p, c) for (p, c, _d) in jobs_by_split[split_token]}
        if not expected:
            continue

        # The split's own verdict is THIS run's record of whether any job reached a
        # result. A split whose every job failed keeps the previous run's summaries
        # on disk, since a failed run never wipes them, so they must not verify
        # it. The root split's verdict is the base one.
        split_name = split_label or "root"
        split_verdict = (
            verdict_path
            if split_token == ROOT_SPLIT_TOKEN
            else out_dir / f"data_quality_verdict{split_file_suffix(split_token)}.json"
        )
        no_result = _split_had_no_result(split_verdict, split_name)
        if no_result is None:
            # Absent or unreadable: nothing of this run's vouches for the split.
            # The base verdict's absence is already listed above.
            rel = str(split_verdict.relative_to(source_dir))
            if rel not in missing:
                missing.append(rel)
            continue
        if no_result:
            missing.append(
                f"a result for {split_log_phrase(split_token)}: every job failed this run, so "
                "its summaries on disk are a previous run's"
            )
            continue
        if split_verdict != verdict_path:
            found.append(str(split_verdict.relative_to(source_dir)))

        # Test mode skips L2a and writes no parity summary.
        summaries = ("invariants",) if test else ("invariants", "parity")
        for kind in summaries:
            path = out_dir / f"data_quality_{kind}_summary{v_suffix}.csv"
            if not (path.exists() and path.stat().st_size > 0):
                missing.append(str(path.relative_to(source_dir)))
                continue
            found.append(str(path.relative_to(source_dir)))
            present = _summary_jobs(path)
            for pc in sorted(expected - present):
                missing.append(
                    f"{kind} row for {display_position_number(config, pc[0])}/{pc[1]} "
                    f"({split_log_phrase(split_token)})"
                )

    for name in _expected_switch_figures(verdict_path):
        path = base_out / name
        rel = str(path.relative_to(source_dir))
        (found if path.is_file() else missing).append(rel)

    return {"ok": not missing, "found": found, "missing": missing}


def _expected_switch_figures(verdict_path: Path) -> list[str]:
    """The switch figures the base verdict vouches for: the ones each
    ``switch_evidence`` entry names, and the evidence figure of every entry with a
    measured channel, drawn or not."""
    try:
        verdict = json.loads(verdict_path.read_text(encoding="utf-8"))
        entries = (verdict.get("medium_switch") or {}).get("switch_evidence") or []
    except (OSError, ValueError, AttributeError):
        return []
    names: dict[str, None] = {}
    for entry in entries:
        if any("reason" not in got for got in entry["channels"].values()):
            names[_switch_figure_name(int(entry["frame"]))] = None
        names.update(dict.fromkeys(entry.get("figures") or []))
    return list(names)


def _split_had_no_result(path: Path, split_name: str) -> bool | None:
    """Whether a split's verdict says none of its jobs reached a result.

    ``None`` when the verdict is absent or unreadable. A named split's verdict
    carries ``coverage.n_jobs_with_result``; the base verdict names a lost split
    in ``splits_without_result`` (the root's, when the root ran beside named
    splits).

    Args:
        path: The split's verdict file (the base verdict for the root split).
        split_name: The split's label, ``root`` for the unsplit tree.
    """
    try:
        verdict = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(verdict, Mapping):
        return None
    if split_name in (verdict.get("splits_without_result") or []):
        return True
    coverage = verdict.get("coverage")
    return isinstance(coverage, Mapping) and coverage.get("n_jobs_with_result") == 0


def _summary_jobs(path: Path) -> set[tuple[int, str]]:
    """The (pos, channel) jobs a per-job summary CSV holds a row for; empty if unreadable."""
    try:
        df = pd.read_csv(path)
        return {(int(r["pos"]), str(r["channel"])) for _, r in df.iterrows()}
    except (ValueError, OSError, KeyError):
        return set()
