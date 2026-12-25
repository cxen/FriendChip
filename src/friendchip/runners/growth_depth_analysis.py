"""How growth varies with depth in the chamber.

Depth is the distance from the chamber's one opening, in µm. The opening is the crop edge that
faces away from the stabilisation rectangle (``_helpers.scope._chamber_orientation``); a
position where this cannot be decided is left out. Depth is fixed to
``chamber.chamber_depth_microns`` at the back wall. Bins start at depth 0.

Writes ``Growth_rates_analysis/<scope>/depth_analysis/[<split>/]``: the correlation of
growth with depth per position, and the binned profile. For the whole chamber it also
writes the speed toward the opening, and over the whole movie the depth x time maps and
their edges. The wiki page lists the files.

The figures per level leave out a channel with too few cells at a position, by name. The tables keep every row.

Builds on ideas of the Image Analysis Applet (A. Vaidyanathan), written for FriendChip
from a behaviour specification; see THIRD_PARTY_NOTICES.
"""

from __future__ import annotations

import contextlib
import json
import logging
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any, NamedTuple

import matplotlib

from friendchip.runners._helpers import position_name

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy.stats import pearsonr, spearmanr

from friendchip.config.adapters import source_directory
from friendchip.io.scopes import (
    NOT_IN_SCOPE,
    WHOLE_CHAMBER,
    analysis_output_dir,
    data_quality_verdict,
    interface_distance,
    is_interface_scope,
    resolve_unselected,
    scope_file_suffix,
    scopes_available,
    unselected_by_position,
    unselected_channel_record,
)
from friendchip.io.splits import (
    ROOT_SPLIT_TOKEN,
    VERIFICATIONS_DIR_NAME,
    analysis_split_run_order,
    apply_suffix_to_path,
    normalize_selected_splits,
    sanitize_split_label,
    split_file_suffix,
    split_label_or_none,
    split_log_phrase,
    split_output_dir,
    stale_split_note,
)
from friendchip.runners._helpers import (
    ACTIVITY_NOTE,
    ANALYSIS_DIR_NAME,
    BLEED_THROUGH_NOTE,
    CHANNEL_SPLIT_EXCLUDES,
    CLOCK_PARAM,
    EDGE_CENSORED,
    EDGE_NO_DATA,
    GROWTH_RATE_COLUMN,
    MAP_EXIT_SPEED,
    MAP_GROWTH,
    MATURATION_NOTE,
    MIN_CELLS_PER_BIN,
    MOUTH_BAND_UM,
    NOT_REPORTER_VALUES,
    PEAK_NO_DATA,
    PLOT_DPI,
    POOLED_AXIS,
    PROXIMITY_CSV_NAME,
    PROXIMITY_FINGERPRINTED,
    REPORTER_BACKGROUNDS,
    REPORTER_FLAG_COLUMN,
    STEADY_FOUND,
    STORED_SIGNAL_NOTE,
    ChamberAnchor,
    DeclaredExclusionError,
    GroupAxis,
    GroupingUnavailable,
    ProgressCallback,
    ReplicateGate,
    ResumeDecision,
    SparseChannelPairs,
    _apply_plot_style,
    _chamber_depth_um,
    _ci95_across_positions,
    _clear_stale_outputs,
    _discover_tracking_positions,
    _emit,
    _fit_title,
    _opening_depth_um,
    _parse_position_index,
    _resolve_pixel_size_um,
    _resolve_positions_int,
    _resolve_split_ranges,
    _resolve_tracking_root,
    _save_figure_atomic,
    _section,
    active_exclusions,
    active_footnote,
    active_reporter_exclusions,
    active_scope,
    along_track_rate,
    anchor_record,
    axis_label,
    axis_slug,
    axis_vs_phrase,
    chamber_anchor,
    channel_color_map,
    channel_colour,
    channel_legend,
    channel_lineages,
    clock_record,
    condition_timeline,
    coverage_message,
    depth_axis_label,
    depth_bin_centre,
    depth_time_bins,
    depth_time_panels,
    display_position_list,
    display_position_number,
    experiment_cell_groups,
    expression_columns,
    expression_value_column,
    fingerprint_params,
    force_recompute,
    frame_interval_min,
    group_depth_time_median,
    group_map_or_pooled,
    growth_channels,
    growth_edge_depth,
    growth_time_clock,
    interface_scope_gaps,
    interface_thresholds,
    interface_verdicts,
    is_numeric_map,
    job_is_complete,
    job_manifest_path,
    label_stack_ids,
    left_out_items,
    legend_beside_panels,
    level_colours,
    level_coverage,
    level_label,
    level_text,
    lineage_files,
    log_declared_exclusions,
    log_reporter_exclusions,
    log_resume_decision,
    manifest_contradicts_disk,
    map_activity_value,
    map_activity_values,
    map_reporter_value,
    map_reporter_values,
    measure_back_walls,
    member_cell_identity,
    name_axis_columns,
    note_sparse,
    panel_position_counts,
    partner_fraction_column,
    promoter_activity,
    read_job_manifest,
    read_lineage_csv,
    rekey_by_source_track,
    replicate_gate,
    replicate_gate_record,
    report_coupled,
    reporter_channels,
    reporter_columns,
    reporter_exclusions,
    reporter_peak_depth,
    reporter_row_mask,
    reporter_table_refusal,
    resolve_expt_config,
    run_jobs_parallel,
    save_csv_atomic,
    set_active_axis,
    skipped_cell_props_refusal,
    sort_for_output,
    sparse_channel_pairs,
    sparse_row_mask,
    split_input_files,
    split_lineage,
    split_rate_tables,
    split_record_decision,
    split_view_params,
    splits_preview,
    stale_cut_refusal,
    steady_state_depth,
    track_clustered_slope_p,
    without_sparse_pairs,
    write_job_manifest,
)
from friendchip.runners._helpers import (
    depth_offset_um as _depth_offset_um,
)
from friendchip.stages.base import ResumePreview, StageResult

logger = logging.getLogger("friendchip.growth_depth_analysis")

#: A re-run keeps a split whose outputs are current. Read by
#: ``friendchip plan``; the decision is `_split_decision`.
RESUMES_WORK = True

#: What the tables and figures MEAN, the maps included. A split whose record still
#: matches is kept as it stands, so bump this with any change to what a file here
#: holds or shows: without it the change reaches an analysed experiment only under
#: ``--force``.
_OUTPUT_DEFINITION = "per-split-resume-v1"

#: The whole chamber's run-level record's key for `_maps_view`; absent (an older
#: record, or maps that lack a position) the maps are drawn again.
_MAPS_VIEW = "maps_view_sha256"

#: The key of a split record's parameters that holds what its view resolves to
#: (`_split_job`), and of the record that says so. A record without it is redone by
#: `run`, and verified against the narrower contract it was written under.
_VIEW = "view"

#: `_gather_split_rows`' key for the interface scopes a split lacked, and its
#: record's.
_SKIPPED = "skipped"

# Runner-local output dir (single use — no cross-runner centralisation).
DEPTH_DIR_NAME = "depth_analysis"

# The DECLARATION of what this runner writes, canonical spelling, cleared before each
# split's writes: a renamed output otherwise leaves both spellings on disk, and
# `depth_{method}_correlation_vs_{slug}` carries TWO variable tokens. Keep it PRECISE;
# `_stale_patterns` widens at the point of use.
_OUTPUT_GLOBS: tuple[str, ...] = (
    "depth_correlations.csv",
    "depth_profiles.csv",
    # audit-exempt: one per channel, best-effort — a split whose profiles are all
    # empty legitimately writes none.
    "depth_profile_*.png",
    # Dose-response figures, one per correlation method. BOTH variable parts wildcarded:
    # a method token outside `_CORRELATION_METHODS` can only be a retired spelling.
    # `_vs_cm` is a CLEAR pattern, never a write — run() uses `axis_slug(axis)`.
    # back-compat: [pre-2026-08-18 spelling] clear pattern; audit-exempt
    "depth_*_correlation_vs_cm.png",
    # The whole-movie depth x time maps, at the whole chamber's root
    # only. audit-exempt: never in an interface scope or a split folder.
    "depth_time_map.csv",
    # audit-exempt: as above.
    "depth_time_map_*.png",
    # The edges of those maps, beside them. audit-exempt: as above.
    "depth_time_edges.csv",
    # audit-exempt: as above.
    "depth_time_edges_steady_state.csv",
    # audit-exempt: as above.
    "depth_time_edges_*.png",
    # The speed toward the exit per depth bin, per split.
    # audit-exempt: the whole chamber only, never in an interface scope.
    "depth_exit_speed.csv",
    # audit-exempt: as above, and one per channel, best-effort.
    "depth_exit_speed_*.png",
)

#: The maps' own globs, cleared at the whole chamber's root before they are
#: rewritten: in a split experiment no split's clear reaches that directory.
_MAP_OUTPUT_GLOBS: tuple[str, ...] = (
    "depth_time_map.csv",
    "depth_time_map_*.png",
    "depth_time_edges.csv",
    "depth_time_edges_steady_state.csv",
    "depth_time_edges_*.png",
)

#: A split's own families, the maps' left out: an emptied split's clear
#: must not reach the maps where the unsplit root and the whole
#: chamber's root are one folder, as when a root lineage sits beside split
#: folders.
_SPLIT_OUTPUT_GLOBS: tuple[str, ...] = tuple(
    g for g in _OUTPUT_GLOBS if g not in _MAP_OUTPUT_GLOBS
)

# The nominal chamber depth (`chamber.chamber_depth_microns`) is read through
# `_helpers._chamber_depth_um`, shared with every depth consumer.
_DEFAULT_DEPTH_BIN_UM = 2.0

# --test reads only this many tracked positions, the first of the selection;
# run() and verify read this one name ([INV-11]).
_TEST_MAX_POSITIONS = 2

# Channels analysed (mirrors the other growth runners' fixed co-culture pair).

# Channel sub-dirs that are not split folders (mirrors single_cell_analysis).


# Column names in track_output_strack_updated.csv (raw centroid is in pixels).
_COL_TRACK = "trackID"
_COL_FRAME = "frame"
_COL_Y = "y"
_COL_GROWTH = GROWTH_RATE_COLUMN
#: The jump gate's segment number (growth_analysis); promoter activity never
#: differences across it.
_COL_SEGMENT = "segment_index"

_CORRELATION_METHODS = ("pearson", "spearman")

# Conservative per-position RAM budget for the lineage read (probe→size→cap):
# each worker loads one position's two updated CSVs (a few columns).
_DEPTH_RAM_PER_JOB_BYTES = 512 * 2**20

_NAN = float("nan")

#: The details' key for an unsplit run's entries, kept on purpose for the
#: readers of a report; never shown in words (`_split_words`).
_UNSPLIT_KEY = "root"


def _split_words(key: str | None, *, capital: bool = False) -> str:
    """A split, or a details key, as the message names it: ``split '<token>'``,
    or "the unsplit run" for `_UNSPLIT_KEY`, never ``root``."""
    return split_log_phrase(None if key == _UNSPLIT_KEY else key, capital=capital)


# ---------------------------------------------------------------------------
# Chamber orientation (from FriendChip crop/stab config)
# ---------------------------------------------------------------------------


#: The marker a record carries so a later run can tell WHICH contract its
#: fingerprints covered. Records written before 2026-09-19 recorded `inputs=[]`
#: and `params=None` — existence of prior artifacts and nothing else — so they
#: carry no marker and are read against that narrower contract.
PROVENANCE_SCOPE = "inputs+params"

#: The run-level record beside the split directories, naming which splits this
#: run wrote and which legitimately produced nothing. Without it a DELETED split
#: directory is indistinguishable from a split that had no lineage data, and the
#: verifier skipped both — so a surviving split answered for a deleted one.
RUN_RECORD_NAME = "_depth_run.json"

#: Set in the whole chamber's run record once it fingerprints the depth x time
#: maps beside it: the measurement parameters (the clock among them)
#: and every split's lineage tables, what the maps are drawn from. A record
#: without it was written with ``params=None`` and is read as before.
MAPS_FINGERPRINTED = "maps_fingerprinted"


def _map_input_csvs(
    positions: list[tuple[int, Path]],
    channels: tuple[str, ...],
    split_order: list[str],
) -> list[Path]:
    """The lineage tables the whole-movie maps read: every split's, one door for
    `run` and `verify`."""
    return [
        csv
        for token in split_order
        for csv in split_input_files(positions, channels, token)
    ]


def _measurement_params(
    *,
    pixel_size_um: float,
    bin_um: float,
    chamber_depth_um: float,
    channels: tuple[str, ...],
    positions: list[tuple[int, Path]],
    orientations: dict[int, ChamberAnchor],
    gate: ReplicateGate,
    clock: Mapping[str, Any],
) -> dict[str, Any]:
    """Everything that changes a depth number, as one dict — writer and verifier.

    ``gate`` (``growth_analysis.min_cells_per_frame`` and the declared
    ``excluded_positions``) decides which position × channel the per-level
    figures leave out.

    `chamber_depth_microns` is in here because it is NOT presentational: it sets
    `depth_offset_um = chamber_depth − (crop_height − back-wall buffer)`, which
    shifts every datum and every bin edge. So is each position's anchor: the
    orientation, derived from the crop/stab rectangles, decides which edge of the
    image is depth 0, and the back-wall buffer measured past the crop's closed
    edge moves every depth — re-drawing a crop silently re-registers
    the whole profile.

    ``clock`` (`clock_record`, over the positions read) times the speed toward
    the exit and the promoter activity: a re-timed experiment reads stale. Only the whole chamber is timed (the speed toward the exit,
    the maps' time axis and promoter activity), so an interface scope's record
    leaves it out.
    """
    return {
        CLOCK_PARAM: dict(clock),
        "provenance": PROVENANCE_SCOPE,
        "correlation_p_method": P_METHOD_TRACK_CLUSTERED,
        "pixel_size_um": float(pixel_size_um),
        "depth_bin_microns": float(bin_um),
        "chamber_depth_microns": float(chamber_depth_um),
        "channels": list(channels),
        "positions": sorted(int(p) for p, _d in positions),
        # The measured back-wall buffer moves every depth.
        "orientations": {
            str(pos): anchor_record(anchor)
            for pos, anchor in sorted(orientations.items())
        },
        **replicate_gate_record(gate),
    }


def _oriented_positions(
    config: Mapping[str, Any],
    positions: list[tuple[int, Path]],
    *,
    measure: bool = False,
) -> dict[int, ChamberAnchor]:
    """``{position number: ChamberAnchor}`` for the positions whose chamber
    orientation the crop/stab rectangles decide.

    The anchor is hashed into the run's parameter record, so it must be the same
    value the verifier rebuilds: the run measures each back wall first
    (*measure*, `measure_back_walls`, which records it), and both sides then read
    the record (`chamber_anchor`). A position the helper cannot decide is named
    and left out.
    """
    if measure:
        measure_back_walls(config, [pos_dir.name for _n, pos_dir in positions])
    oriented: dict[int, ChamberAnchor] = {}
    for number, pos_dir in positions:
        resolved = chamber_anchor(config, pos_dir.name)
        if resolved is None:
            logger.warning(
                "%s: chamber orientation is undecidable (crop or stabilisation "
                "rectangle missing or degenerate, or the two share a y-centre); "
                "position skipped.",
                pos_dir.name,
            )
            continue
        oriented[number] = resolved
    return oriented


# ---------------------------------------------------------------------------
# Per-position worker
# ---------------------------------------------------------------------------


#: How ``correlation_p`` is computed, recorded in every row and fingerprinted in the
#: split record, so a table written before the method changed reads stale.
#: OLS of the (ranked, for spearman) growth on the (ranked) depth, SEs
#: cluster-robust (CR1) by track, p from t(n_tracks - 1): the rule the partner
#: effect uses. The track is the ORIGINAL one (``source_trackID``), as
#: there: the jump gate cuts one cell's track into segments with ids of their own,
#: and a segment is not a second cell.
#: Planted (tracks of 20-100 overlapping 5-frame windows, depth persistent per
#: track, zero true effect, 600 reps), the p over every row held the null at
#: 0.49-0.74; this held it at 0.055-0.105 (0.055-0.067 from 100 tracks).
P_METHOD_TRACK_CLUSTERED = "ols_cr1_source_track_t_ntracks_minus_1"
#: The same estimator on a table with no ``source_trackID`` (an older lineage
#: table): clustered on its ``trackID``, the only track id it has. Also the value
#: every table carried while the cluster was the ``trackID`` (before 2026-11-23).
P_METHOD_TABLE_TRACK_CLUSTERED = "ols_cr1_track_t_ntracks_minus_1"
#: The lineage table's original-track column (growth_analysis's jump gate).
_COL_SOURCE_TRACK = "source_trackID"
#: A table without a track id cannot be clustered: scipy's p over rows, which
#: treats overlapping windows as independent and is far too small. Said, not hidden.
P_METHOD_ROWS_IID = "rows_iid_scipy"
#: With fewer than three tracks the cluster interval has no degrees of freedom.
P_METHOD_UNDEFINED = "undefined_fewer_than_3_tracks"


def _depth_growth_association(
    depth_um: np.ndarray,
    growth: np.ndarray,
    method: str,
    track_ids: np.ndarray | None = None,
    clustered_method: str = P_METHOD_TRACK_CLUSTERED,
) -> tuple[float, float, str]:
    """Correlation of growth with depth: ``(statistic, two-sided p, how p was made)``.

    ``method`` is ``pearson`` or ``spearman``. The statistic is scipy's, over every
    cell-frame. The p is not: the cell-frames are overlapping windows, many to a track,
    and scipy would treat them as independent. With ``track_ids`` the p is
    clustered by track and labelled ``clustered_method`` (`_cluster_ids`). Without them
    it is scipy's, labelled ``P_METHOD_ROWS_IID``.

    Both numbers are NaN for fewer than two cell-frames, for a constant variable, and
    when scipy refuses the input. A clustered p that is undefined is labelled
    ``P_METHOD_UNDEFINED``.

    Call this in the per-position worker. The last digit of Pearson's r depends on the
    BLAS thread cap ([INV-19]), and so on where it is computed.
    """
    if (
        depth_um.size < 2
        or bool(np.all(depth_um == depth_um[0]))
        or bool(np.all(growth == growth[0]))
    ):
        return (
            _NAN,
            _NAN,
            P_METHOD_UNDEFINED if track_ids is not None else P_METHOD_ROWS_IID,
        )
    test = pearsonr if method == "pearson" else spearmanr
    try:
        result = test(depth_um, growth)
    except (ValueError, FloatingPointError):
        return (
            _NAN,
            _NAN,
            P_METHOD_UNDEFINED if track_ids is not None else P_METHOD_ROWS_IID,
        )
    statistic = float(result.statistic)
    if track_ids is None:
        return statistic, float(result.pvalue), P_METHOD_ROWS_IID
    p_value, _n = track_clustered_slope_p(
        depth_um, growth, track_ids, rank=method == "spearman"
    )
    return (
        statistic,
        p_value,
        clustered_method if np.isfinite(p_value) else P_METHOD_UNDEFINED,
    )


def _cluster_ids(table: pd.DataFrame) -> tuple[np.ndarray | None, str]:
    """``(one id per row, the method value it earns)``: the unit ``correlation_p``
    clusters on and ``n_tracks`` counts.

    The original track (``source_trackID``; a row whose value is blank keeps its
    ``trackID``, through `label_stack_ids`), so a track the jump gate split counts
    once. A table without that column falls back to its ``trackID`` and says so
    (``P_METHOD_TABLE_TRACK_CLUSTERED``); one with neither gives ``None``.
    """
    has_track = _COL_TRACK in table.columns
    if _COL_SOURCE_TRACK in table.columns:
        ids = label_stack_ids(table) if has_track else table[_COL_SOURCE_TRACK]
        method = P_METHOD_TRACK_CLUSTERED
    elif has_track:
        ids, method = table[_COL_TRACK], P_METHOD_TABLE_TRACK_CLUSTERED
    else:
        return None, P_METHOD_ROWS_IID
    return pd.to_numeric(ids, errors="coerce").to_numpy(dtype=float), method


def _distinct_tracks(track_ids: np.ndarray | None) -> int | float:
    """How many tracks *track_ids* covers (``pandas.unique``: NaN counts once);
    NaN when the table carries no track id at all."""
    if track_ids is None:
        return _NAN
    return len(pd.unique(track_ids))


def _binned_depth_profile(
    depth_um: np.ndarray,
    growth: np.ndarray,
    track_ids: np.ndarray | None,
    *,
    channel: str,
    position: int,
    level: Any,
    bin_um: float,
    opening_side: str,
    crop_height_um: float,
    depth_offset_um: float,
) -> list[dict[str, Any]]:
    """One row per occupied depth bin, shallowest first.

    Bins are anchored at depth 0 for every position, so bin *b*
    is ``[b·w, (b+1)·w)`` wherever it occurs and positions pool by bin centre.
    A quotient within 1e-9 of a whole number is taken as that number first, so
    a depth one rounding error short of an edge still lands on the edge; a
    depth on an edge belongs to the bin above it. Negative depths retain their
    own (negative) bins — nothing is clipped. Edges are computed from the
    integer bin index, never accumulated.
    """
    if depth_um.size == 0:
        return []
    quotient = depth_um / bin_um
    nearest = np.rint(quotient)
    quotient = np.where(
        np.isclose(quotient, nearest, rtol=1e-9, atol=1e-9), nearest, quotient
    )
    bin_index = np.floor(quotient).astype(int)

    rows: list[dict[str, Any]] = []
    for b in (int(v) for v in np.unique(bin_index)):
        in_bin = bin_index == b
        values = growth[in_bin]
        n = int(values.size)
        spread = float(np.std(values, ddof=1)) if n > 1 else _NAN
        rows.append(
            {
                "position": position,
                "channel": channel,
                "level": level,
                "chamber_opening_side": opening_side,
                "crop_height_um": crop_height_um,
                "depth_offset_um": depth_offset_um,
                "depth_bin_microns": float(bin_um),
                "depth_bin_start_um": float(b * bin_um),
                "depth_bin_end_um": float((b + 1) * bin_um),
                "depth_bin_center_um": float((b + 0.5) * bin_um),
                "n_observations": n,
                "n_tracks": _distinct_tracks(
                    None if track_ids is None else track_ids[in_bin]
                ),
                "mean_growth_rate": float(np.mean(values)),
                "median_growth_rate": float(np.median(values)),
                "std_growth_rate": spread,
                "sem_growth_rate": (
                    spread / math.sqrt(n) if n > 1 and not math.isnan(spread) else _NAN
                ),
            }
        )
    return rows


def _selection_tables(
    y_px: np.ndarray,
    growth: np.ndarray,
    track_ids: np.ndarray | None,
    chosen: np.ndarray,
    *,
    channel: str,
    position: int,
    level: Any,
    pixel_size_um: float,
    opening_side: str,
    crop_height_px: float,
    back_buffer_px: float,
    chamber_depth_um: float,
    bin_um: float,
    clustered_method: str = P_METHOD_TRACK_CLUSTERED,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(association rows, profile rows) over the cell-frames *chosen* selects.

    *track_ids* is the cluster and count unit (`_cluster_ids`), *clustered_method*
    the value a clustered p is labelled with.

    The depth arithmetic runs in one fixed order — the within-crop depth in px,
    times the pixel size, plus the closed-end offset — because the tables are
    compared to the last bit and an algebraically equal rearrangement is not.
    """
    if not bool(chosen.any()):
        return [], []
    crop_height_um = crop_height_px * pixel_size_um
    depth_offset_um = _depth_offset_um(
        crop_height_px, pixel_size_um, chamber_depth_um, back_buffer_px=back_buffer_px
    )
    # The one depth door, shared with partner_effect and single_cell:
    # same arithmetic, same order, so the three agree to the last bit.
    depth_um = _opening_depth_um(
        y_px[chosen],
        opening_side,
        crop_height_px,
        pixel_size_um,
        chamber_depth_um,
        back_buffer_px=back_buffer_px,
    )
    rates = growth[chosen]
    tracks = None if track_ids is None else track_ids[chosen]

    n_tracks = _distinct_tracks(tracks)
    summary = {
        "level": level,
        "chamber_opening_side": opening_side,
        "crop_height_um": crop_height_um,
        "depth_offset_um": depth_offset_um,
        "n_observations": int(depth_um.size),
        "n_tracks": n_tracks,
        "min_chamber_depth_um": float(np.min(depth_um)),
        "mean_chamber_depth_um": float(np.mean(depth_um)),
        "max_chamber_depth_um": float(np.max(depth_um)),
        "mean_growth_rate": float(np.mean(rates)),
    }
    associations: list[dict[str, Any]] = []
    for method in _CORRELATION_METHODS:
        statistic, p_value, p_method = _depth_growth_association(
            depth_um, rates, method, tracks, clustered_method
        )
        associations.append(
            {
                "position": position,
                "channel": channel,
                "correlation_method": method,
                "correlation": statistic,
                "correlation_p": p_value,
                "correlation_p_method": p_method,
                **summary,
            }
        )
    profile = _binned_depth_profile(
        depth_um,
        rates,
        tracks,
        channel=channel,
        position=position,
        level=level,
        bin_um=bin_um,
        opening_side=opening_side,
        crop_height_um=crop_height_um,
        depth_offset_um=depth_offset_um,
    )
    return associations, profile


#: The speed's value name in a table's depth bins: `depth_time_bins` names its
#: columns ``exit_speed_median`` and ``exit_speed_n``. No reporter
#: value, so a reporter-only exclusion never leaves it out (`NOT_REPORTER_VALUES`).
EXIT_SPEED = MAP_EXIT_SPEED

#: The speed table and figures, per split in the whole chamber's tree:
#: ``depth_exit_speed_<scope>[_<split>].csv`` and
#: ``depth_exit_speed_<channel>_<scope>[_<split>].png``.
SPEED_TABLE_STEM = "depth_exit_speed"

#: The speed column of the table, in µm per hour, positive toward the exit.
EXIT_SPEED_COLUMN = "exit_speed_um_per_h"

#: What a speed figure computes and what its lines mean, in two lines at most;
#: the clock and the reading are the wiki's.
EXIT_SPEED_NOTE = (
    "speed: −d(depth)/dt along each track; thin: a position's median per depth bin "
    "(dotted: left out by the gate); bold: a group's median"
)
#: The speed figure's y axis and title. The code's word for the chamber's one
#: way out is "the opening", the depth axis's zero ("Depth from the opening"),
#: never the lab's "exit"; the table's names keep ``exit``.
EXIT_SPEED_AXIS_LABEL = "Speed toward the opening (µm h⁻¹, + = toward it)"
EXIT_SPEED_TITLE = "speed toward the opening vs chamber depth"
#: A legend beside the panel: its labels' wrap width in inches. A
#: level name can run to 45 characters and more; wrapped, it makes the legend
#: taller, never the figure much wider.
LEGEND_LABEL_WIDTH_IN = 2.4


def _wrapped_legend(ax: Any, title: str | None = None) -> None:
    """*ax*'s legend, its labels wrapped to `LEGEND_LABEL_WIDTH_IN`, hung beside
    the panel by `legend_beside_panels`, whose call order and save it needs. Draws nothing when nothing is labelled.

    Args:
        ax: The panel whose labelled lines the legend keys.
        title: The legend's title (the grouping axis's name, where the lines
            are its levels).
    """
    handles, labels = ax.get_legend_handles_labels()
    if not handles:
        return
    ax.legend(
        handles,
        [_wrap(label, LEGEND_LABEL_WIDTH_IN, 8.0) for label in labels],
        fontsize=8,
        title=title,
        title_fontsize=8,
        alignment="left",
        borderaxespad=0.0,
    )
    legend_beside_panels(ax)


def _position_hours(
    table: pd.DataFrame,
    position: int,
    clock: tuple[Path, Mapping[str, Any]] | None,
) -> np.ndarray | None:
    """Each row's time in hours on *position*'s own clock (`growth_time_clock`),
    or None without a clock or without the ``trackID`` and ``frame`` an
    along-track derivative needs."""
    if (
        clock is None
        or _COL_TRACK not in table.columns
        or _COL_FRAME not in table.columns
    ):
        return None
    frames = pd.to_numeric(table[_COL_FRAME], errors="coerce").to_numpy(dtype=float)
    timed = growth_time_clock(
        pd.DataFrame({"position": int(position), "frame": frames}), *clock
    )
    return timed["hours"].to_numpy(dtype=float)


def _exit_speed_rows(
    table: pd.DataFrame,
    y_px: np.ndarray,
    hours: np.ndarray,
    *,
    channel: str,
    position: int,
    pixel_size_um: float,
    opening_side: str,
    crop_height_px: float,
    back_buffer_px: float,
    chamber_depth_um: float,
    bin_um: float,
) -> pd.DataFrame:
    """One lineage table's speed toward the exit, per depth bin.

    Per cell-frame the speed is minus d(depth)/dt along the cell's own track
    (`along_track_rate`: centred, one-sided at a run's ends, never across a
    division, a frame gap or a jump-gate segment), depth through the one door
    (`_opening_depth_um`) and time in hours, so it is positive toward the exit
    whichever image edge the exit is on. Every cell-frame with a centroid counts,
    with or without a growth window. Binned at the cell-frame's own depth
    (`depth_time_bins`, one bin set for the whole table): ``position``,
    ``channel``, ``depth_bin_center_um``, ``exit_speed_median`` (NaN under
    ``MIN_CELLS_PER_BIN`` speeds), ``exit_speed_n`` and ``n_tracks``, the
    distinct tracks among those speeds (`_cluster_ids`: the original track, as
    the depth tables count it), so a bin resting on one track says so.
    """
    depth = _opening_depth_um(
        y_px,
        opening_side,
        crop_height_px,
        pixel_size_um,
        chamber_depth_um,
        back_buffer_px=back_buffer_px,
    )
    speed = -along_track_rate(table, depth, hours=hours)
    rows = depth_time_bins(
        depth, np.zeros(len(depth)), {EXIT_SPEED: speed}, bin_um=bin_um
    ).drop(columns="frame")
    track_ids, _method = _cluster_ids(table)
    measured = np.isfinite(depth) & np.isfinite(speed)
    if track_ids is None:
        rows["n_tracks"] = np.nan
    else:
        per_bin = (
            pd.Series(track_ids[measured])
            .groupby(depth_bin_centre(depth[measured], bin_um))
            .nunique(dropna=False)
        )
        rows["n_tracks"] = (
            rows["depth_bin_center_um"].map(per_bin).fillna(0).astype(int)
        )
    rows.insert(0, "channel", channel)
    rows.insert(0, "position", int(position))
    return rows


def _depth_time_rows(
    table: pd.DataFrame,
    y_px: np.ndarray,
    growth: np.ndarray,
    *,
    reporters: tuple[str, ...],
    channel: str,
    position: int,
    pixel_size_um: float,
    opening_side: str,
    crop_height_px: float,
    back_buffer_px: float,
    chamber_depth_um: float,
    bin_um: float,
    hours: np.ndarray | None = None,
) -> pd.DataFrame:
    """One lineage table's depth x time bins, over every cell-frame with a centroid.

    Depth through the one door (`_opening_depth_um`), the same arithmetic as the
    profiles. The growth rate is the per-window rate the profiles read; a
    reporter is the cell's mean minus each background (`expression_columns`),
    measured on every cell-frame whether or not it has a growth window. A
    reporter whose columns the table lacks is left out of it. With *hours* (each
    row's time on this position's own clock, `_position_hours`), each reporter's
    promoter activity against each background (`promoter_activity`) is binned
    beside it.
    """
    depth = _opening_depth_um(
        y_px,
        opening_side,
        crop_height_px,
        pixel_size_um,
        chamber_depth_um,
        back_buffer_px=back_buffer_px,
    )
    values: dict[str, Any] = {MAP_GROWTH: growth}
    frames = pd.to_numeric(table[_COL_FRAME], errors="coerce").to_numpy(dtype=float)
    for reporter in reporters:
        if not all(c in table.columns for c in reporter_columns(reporter)):
            continue
        every = expression_columns(table, reporter)
        for bg in REPORTER_BACKGROUNDS:
            values[map_reporter_value(reporter, bg)] = every[
                expression_value_column(bg)
            ].to_numpy(dtype=float)
        if hours is not None:
            activity = promoter_activity(
                table, reporter, hours=hours, growth_column=_COL_GROWTH
            )
            for name in map_activity_values(reporter):
                values[name] = activity[name].to_numpy(dtype=float)
    rows = depth_time_bins(depth, frames, values, bin_um=bin_um)
    rows.insert(0, "channel", channel)
    rows.insert(0, "position", int(position))
    return rows


def _measure_lineage_table(
    csv: Path,
    *,
    channel: str,
    position: int,
    level: Any,
    pixel_size_um: float,
    opening_side: str,
    crop_height_px: float,
    back_buffer_px: float,
    chamber_depth_um: float,
    bin_um: float,
    interface: tuple[tuple[str, float, str | None], ...] = (),
    threshold: Mapping[float, float] | None = None,
    skipped: list[tuple[str, str]] | None = None,
    maps: list[pd.DataFrame] | None = None,
    reporters: tuple[str, ...] = (),
    clock: tuple[Path, Mapping[str, Any]] | None = None,
    speeds: list[pd.DataFrame] | None = None,
) -> dict[str, tuple[list[dict[str, Any]], list[dict[str, Any]]]]:
    """``{scope: (association rows, profile rows)}`` from one read of *csv*.

    ``whole_chamber`` takes every cell-frame with a ``y`` and a growth rate. Each
    ``(scope, R, unselected)`` of *interface* adds a scope. It holds the whole table for
    the *unselected* channel, otherwise the cell-frames at the interface at
    R, matched by source track. A scope the tables cannot give is absent, and *skipped*
    gets ``(scope, reason)``.

    ``correlation_p`` clusters, and ``n_tracks`` counts, on the original track
    (`_cluster_ids`).

    Two lists are filled when given. *maps* gets the depth x time bins of growth and
    *reporters*, and with *clock* their promoter activity.
    *speeds* gets the speed toward the exit, and needs *clock*.

    A table without ``y``, growth or rows gives ``{}``. An unreadable table raises, and
    the run then names the position and split as a failed read.
    """
    table = read_lineage_csv(
        csv,
        wanted=(
            _COL_TRACK,
            _COL_SOURCE_TRACK,
            _COL_FRAME,
            _COL_Y,
            _COL_GROWTH,
            *(c for r in reporters for c in reporter_columns(r)),
            # Promoter activity and the speed are both along-track derivatives.
            _COL_SEGMENT,
        ),
        required=(_COL_Y, _COL_GROWTH),
        # A table that cannot be read fails this position's read of the split,
        # by name, never "no rows".
        raise_unreadable=True,
    )
    if table is None:
        return {}
    y_px = pd.to_numeric(table[_COL_Y], errors="coerce").to_numpy(dtype=float)
    growth = pd.to_numeric(table[_COL_GROWTH], errors="coerce").to_numpy(dtype=float)
    usable = ~(np.isnan(y_px) | np.isnan(growth))
    hours = _position_hours(table, position, clock)
    if maps is not None and _COL_FRAME in table.columns:
        maps.append(
            _depth_time_rows(
                table,
                y_px,
                growth,
                reporters=reporters,
                channel=channel,
                position=position,
                pixel_size_um=pixel_size_um,
                opening_side=opening_side,
                crop_height_px=crop_height_px,
                back_buffer_px=back_buffer_px,
                chamber_depth_um=chamber_depth_um,
                bin_um=bin_um,
                hours=hours if reporters else None,
            )
        )
    if speeds is not None and hours is not None:
        speeds.append(
            _exit_speed_rows(
                table,
                y_px,
                hours,
                channel=channel,
                position=position,
                pixel_size_um=pixel_size_um,
                opening_side=opening_side,
                crop_height_px=crop_height_px,
                back_buffer_px=back_buffer_px,
                chamber_depth_um=chamber_depth_um,
                bin_um=bin_um,
            )
        )
    track_ids, clustered_method = _cluster_ids(table)

    chosen_by_scope: dict[str, np.ndarray] = {WHOLE_CHAMBER: usable}
    if interface and not (_COL_TRACK in table.columns and _COL_FRAME in table.columns):
        if skipped is not None:
            skipped.extend(
                (s, f"{csv.name} has no {_COL_TRACK}/{_COL_FRAME} column")
                for s, _d, _u in interface
            )
    elif interface:
        verdicts = interface_verdicts(
            lineage_files(csv.parent),
            sorted({d for _s, d, _u in interface}),
            threshold or {},
        )
        track_num = pd.to_numeric(table[_COL_TRACK], errors="coerce")
        frame_num = pd.to_numeric(table[_COL_FRAME], errors="coerce")
        has_ids = (track_num.notna() & frame_num.notna()).to_numpy()
        row_keys = list(
            zip(
                track_num.fillna(-1).astype(int).tolist(),
                frame_num.fillna(-1).astype(int).tolist(),
                strict=True,
            )
        )
        for scope_name, distance, unselected in interface:
            if channel == unselected:
                chosen_by_scope[scope_name] = usable
                continue
            if verdicts is None or float(distance) not in verdicts:
                if skipped is not None:
                    skipped.append(
                        (
                            scope_name,
                            (
                                f"no {PROXIMITY_CSV_NAME}"
                                if verdicts is None
                                else f"{PROXIMITY_CSV_NAME} has no "
                                f"{partner_fraction_column(distance)} column"
                            ),
                        )
                    )
                continue
            at_interface = rekey_by_source_track(verdicts[float(distance)], csv)
            flags = np.fromiter(
                (bool(at_interface.get(key, False)) for key in row_keys),
                dtype=bool,
                count=len(row_keys),
            )
            chosen_by_scope[scope_name] = usable & has_ids & flags

    return {
        scope_name: _selection_tables(
            y_px,
            growth,
            track_ids,
            chosen,
            channel=channel,
            position=position,
            level=level,
            pixel_size_um=pixel_size_um,
            opening_side=opening_side,
            crop_height_px=crop_height_px,
            back_buffer_px=back_buffer_px,
            chamber_depth_um=chamber_depth_um,
            bin_um=bin_um,
            clustered_method=clustered_method,
        )
        for scope_name, chosen in chosen_by_scope.items()
    }


def _depth_analysis_job(
    job: tuple[int, Path],
    *,
    cm_map: dict[int, float],
    orientations: dict[int, ChamberAnchor],
    channels: tuple[str, ...],
    pixel_size_um: float,
    chamber_depth_um: float,
    bin_um: float,
    split_token: str = ROOT_SPLIT_TOKEN,
    interface: tuple[tuple[str, float, str | Mapping[int, str] | None], ...] = (),
    threshold: Mapping[float, float] | None = None,
    reporters: tuple[str, ...] = (),
    clock: tuple[Path, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Module-level (picklable) worker: one position's two channels, one split.

    ``{"scopes": {scope: {"correlations", "profiles"}}, "skipped": [...]}`` —
    every scope from ONE read of each table, and each interface scope a channel
    could not be selected for (``{"position", "channel", "scope", "reason"}``),
    which the driver logs: a worker's own log line is not the run's report.
    ``"maps"`` holds the whole chamber's depth x time bins of every table read, with *reporters* minus each background beside the growth rate,
    and their promoter activity when *clock* (``(source_dir, config)``) is given. ``"speed"`` holds every table's speed toward the exit per
    depth bin, with *clock*."""
    pos_num, pos_dir = job
    orient = orientations.get(pos_num)
    if orient is None:
        return {
            "scopes": {},
            "skipped": [],
            "maps": pd.DataFrame(),
            "speed": pd.DataFrame(),
        }
    opening_side, crop_height_px, back_buffer_px, _measured = orient
    cm = cm_map.get(pos_num, _NAN)
    # This position's channel kept whole per scope; a default scope that does
    # not cover the position (no prototroph/auxotroph pair) is left out.
    here = tuple(
        (s, d, kept)
        for s, d, u in interface
        if (kept := resolve_unselected(u, pos_num)) != NOT_IN_SCOPE
    )

    rows: dict[str, tuple[list[dict[str, Any]], list[dict[str, Any]]]] = {}
    skipped: list[dict[str, str]] = []
    maps: list[pd.DataFrame] = []
    speeds: list[pd.DataFrame] = []
    n_tables = 0
    for ch in channels:
        lin = split_lineage(pos_dir, ch, split_token, log=logger)
        if lin is None or not lin.updated_csv.exists():
            continue
        csv = lin.updated_csv
        n_tables += 1
        lost: list[tuple[str, str]] = []
        per_scope = _measure_lineage_table(
            csv,
            channel=ch,
            position=pos_num,
            level=cm,
            pixel_size_um=pixel_size_um,
            opening_side=opening_side,
            crop_height_px=crop_height_px,
            back_buffer_px=back_buffer_px,
            chamber_depth_um=chamber_depth_um,
            bin_um=bin_um,
            interface=here,
            threshold=threshold,
            skipped=lost,
            maps=maps,
            reporters=reporters,
            clock=clock,
            speeds=speeds,
        )
        skipped += [
            {
                "position": position_name(pos_num),
                "channel": ch,
                "scope": s,
                "reason": why,
            }
            for s, why in lost
        ]
        for scope, (crows, prows) in per_scope.items():
            corr, prof = rows.setdefault(scope, ([], []))
            corr.extend(crows)
            prof.extend(prows)
    if n_tables < 2:
        # One channel's table: no partner, so no interface here at all, and
        # proximity writes no table for it. "Does not apply", not a skip.
        skipped = []

    return {
        "scopes": {
            scope: {
                "correlations": pd.DataFrame(corr),
                "profiles": pd.DataFrame(prof),
            }
            for scope, (corr, prof) in rows.items()
        },
        "skipped": skipped,
        "maps": (
            pd.concat([m for m in maps if not m.empty], ignore_index=True)
            if any(not m.empty for m in maps)
            else pd.DataFrame()
        ),
        "speed": (
            pd.concat([m for m in speeds if not m.empty], ignore_index=True)
            if any(not m.empty for m in speeds)
            else pd.DataFrame()
        ),
    }


def _gather_split_rows(
    positions: list[tuple[int, Path]],
    cm_map: dict[int, float],
    orientations: dict[int, ChamberAnchor],
    channels: tuple[str, ...],
    pixel_size_um: float,
    chamber_depth_um: float,
    bin_um: float,
    config: Mapping[str, Any],
    progress_callback: ProgressCallback | None,
    split_token: str = ROOT_SPLIT_TOKEN,
    interface: tuple[tuple[str, float, str | Mapping[int, str] | None], ...] = (),
    threshold: Mapping[float, float] | None = None,
    reporters: tuple[str, ...] = (),
    clock: tuple[Path, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Gather per-position correlation + profile rows for one split (position-parallel).

    ``{"failed": [...], "scopes": {scope: {"correlations", "profiles"}},
    "skipped": [...]}`` — every scope's rows from one pass over the tables, and
    the interface scopes a position's channel was skipped for.

    The returned dict carries a third key, ``failed`` — the position numbers whose
    worker raised. It used to log them and return only the merged successes, so
    ``run`` had no way to tell a read/worker exception from a position that
    legitimately contributed nothing: both arrived as fewer rows. It then cleared
    the split's previous aggregate, wrote the reduced subset with a resume manifest
    and returned rc=0.
    """
    results, failures = run_jobs_parallel(
        positions,
        partial(
            _depth_analysis_job,
            cm_map=cm_map,
            orientations=orientations,
            channels=channels,
            pixel_size_um=pixel_size_um,
            chamber_depth_um=chamber_depth_um,
            bin_um=bin_um,
            split_token=split_token,
            interface=interface,
            threshold=threshold,
            reporters=reporters,
            clock=clock,
        ),
        config=config,
        ram_per_job_bytes=_DEPTH_RAM_PER_JOB_BYTES,
        on_result=lambda job, _res: _emit(
            progress_callback,
            f"Read depth data: {display_position_number(config, job[0])}",
        ),
        progress_callback=progress_callback,
        dashboard_title=f"growth_depth_analysis · {split_token}",
    )
    failed_positions: list[int] = []
    for job, exc in failures:
        logger.warning(
            "Depth read failed for %s: %s", display_position_number(config, job[0]), exc
        )
        failed_positions.append(int(job[0]))

    by_job = [
        r["scopes"]
        for r in results
        if isinstance(r, dict) and isinstance(r.get("scopes"), dict)
    ]
    skipped = sorted(
        (s for r in results if isinstance(r, dict) for s in r.get("skipped") or []),
        key=lambda s: (s["scope"], s["position"], s["channel"]),
    )
    scopes: dict[str, dict[str, pd.DataFrame]] = {}
    for scope in [WHOLE_CHAMBER, *(s for s, _d, _u in interface)]:
        per: dict[str, pd.DataFrame] = {}
        for key in ("correlations", "profiles"):
            frames = [
                r[scope][key]
                for r in by_job
                if isinstance(r.get(scope), dict)
                and isinstance(r[scope].get(key), pd.DataFrame)
                and not r[scope][key].empty
            ]
            per[key] = (
                pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
            )
        scopes[scope] = per

    def parts(key: str) -> pd.DataFrame:
        found = [
            r[key]
            for r in results
            if isinstance(r, dict)
            and isinstance(r.get(key), pd.DataFrame)
            and not r[key].empty
        ]
        return pd.concat(found, ignore_index=True) if found else pd.DataFrame()

    return {
        "failed": sorted(failed_positions),
        "scopes": scopes,
        "skipped": skipped,
        # The whole chamber's depth x time bins of every table read.
        "maps": parts("maps"),
        # Its speed toward the exit per depth bin, this split's.
        "speed": parts("speed"),
    }


# ---------------------------------------------------------------------------
# Plotting
# ---------------------------------------------------------------------------


def _draw_mean_ci(
    ax: plt.Axes,
    frame: pd.DataFrame,
    value_col: str,
    x_col: str,
    label: str,
    colour: Any,  # matplotlib colour: str or an RGBA tuple from a colormap
) -> None:
    """One mean ± 95% CI line of *value_col* against *x_col*, positions as replicates.

    Each distinct non-NaN x is one point: the mean of the rows there, with a bar
    from ``_ci95_across_positions`` (no bar where a single position contributes).
    Draws nothing when *x_col* holds no value.
    """
    per_x = frame.groupby(x_col)[value_col].agg(["mean", "std", "count"])
    if per_x.empty:
        return
    x_points = per_x.index.to_numpy(dtype=float)
    half_width = _ci95_across_positions(
        per_x["std"].to_numpy(), per_x["count"].to_numpy()
    )
    ax.errorbar(
        x_points,
        per_x["mean"].to_numpy(),
        yerr=half_width,
        fmt="o-",
        capsize=3,
        label=label,
        color=colour,
    )


def _draw_association_vs_level(
    associations: pd.DataFrame,
    out: Path,
    color_map: dict[str, str],
    axis: GroupAxis | None,
    suffix: str = "",
) -> list[str]:
    """``depth_<method>_correlation_vs_<axis>`` — one figure per method.

    Each channel's depth↔growth r against the grouping level, mean ± 95% CI over
    positions. Only called on a numeric level map (the writer gates it). Both
    figures are always written, empty if nothing is drawable, because the
    verifier expects them.
    """
    usable = (
        associations.dropna(subset=["level"])
        if not associations.empty and "level" in associations.columns
        else pd.DataFrame(
            columns=["level", "channel", "correlation_method", "correlation"]
        )
    )
    names: list[str] = []
    for method in _CORRELATION_METHODS:
        fig, ax = plt.subplots(figsize=(7, 5))
        for_method = usable[usable["correlation_method"] == method]
        for channel in sorted(pd.unique(for_method["channel"]), key=str):
            lines = for_method[
                (for_method["channel"] == channel) & for_method["correlation"].notna()
            ]
            if lines.empty:
                continue
            _draw_mean_ci(
                ax,
                lines,
                "correlation",
                "level",
                # The cell type, as the depth profile beside it names it.
                channel_legend(color_map, channel),
                channel_colour(color_map, channel),
            )
        ax.axhline(0.0, color="#999", linewidth=0.6)
        _apply_plot_style(
            ax,
            xlabel=axis_label(axis),
            ylabel=f"Depth↔growth {method} r",
            title=(
                f"Chamber-depth growth correlation{axis_vs_phrase(axis)} ({method})"
            ),
        )
        fig.tight_layout()
        _wrapped_legend(ax)
        name = f"depth_{method}_correlation_vs_{axis_slug(axis)}{suffix}.png"
        _save_figure_atomic(fig, out / name, dpi=PLOT_DPI, bbox_inches="tight")
        plt.close(fig)
        names.append(name)
    return names


def _depth_axis_limits(
    data_min: float, data_max: float, nominal: float
) -> tuple[float, float]:
    """Depth-axis ``(left, right)``: the 0→nominal extent, widened to the data (O9).

    Presentational only. The axis spans the declared chamber ``[0, nominal]`` (so
    figures share an axis across positions) but auto-widens to any datum that
    falls outside it, so no real point is ever clipped — the right edge to the
    data max, and the left below 0 only if a datum lands there (a crop taller than
    the nominal chamber, which the caller also warns about).
    """
    return (min(0.0, data_min), max(nominal, data_max))


def _draw_depth_profile_figures(
    axis: GroupAxis | None,
    profiles: pd.DataFrame,
    out: Path,
    chamber_depth_um: float,
    suffix: str = "",
    palette: Mapping[str, str] | None = None,
) -> list[str]:
    """``depth_profile_<channel>`` — mean growth vs bin centre, one line per level.

    A position's bin is drawn only on `MIN_CELLS_PER_BIN` cell-frames, the
    depth-time maps' rule: a bin of one or two cells at either end of the chamber
    is one cell's rate, and with positions as replicates it would set the axis
    (the table keeps every bin; each figure counts what it left out). Every
    figure shares one depth axis: the nominal chamber ``[0, depth]``, widened to
    the bin centres drawn when any fall outside it, with a warning when a bin
    starts more than one bin past the wall or the opening — nothing drawn is
    clipped. The bin just past either is cells within a bin of it, the back
    wall's measured reach, and does not warn. Levels are coloured by rank (``level_colours``), never by
    value, so a categorical axis colours the same way.
    """
    if profiles.empty:
        return []
    measured = profiles.dropna(subset=["depth_bin_center_um", "mean_growth_rate"])
    drawable = measured[measured["n_observations"] >= MIN_CELLS_PER_BIN]
    if drawable.empty:
        return []
    lo = float(drawable["depth_bin_center_um"].min())
    hi = float(drawable["depth_bin_center_um"].max())
    left, right = _depth_axis_limits(lo, hi, chamber_depth_um)
    if (
        float(drawable["depth_bin_start_um"].max()) > chamber_depth_um
        or float(drawable["depth_bin_end_um"].min()) < 0
    ):
        logger.warning(
            "Depth range %.1f–%.1f µm falls outside the nominal chamber "
            "[0, %.1f µm]; the axis is widened and no value is left out. Check the "
            "crop rectangle and the pixel size.",
            lo,
            hi,
            chamber_depth_um,
        )

    names: list[str] = []
    for channel in sorted(pd.unique(drawable["channel"]), key=str):
        for_channel = drawable[drawable["channel"] == channel]
        ranked = sorted(pd.unique(for_channel["level"].dropna()))
        if not ranked:
            continue
        thin = int(
            (
                (measured["channel"] == channel)
                & (measured["n_observations"] < MIN_CELLS_PER_BIN)
            ).sum()
        )
        colours = level_colours(ranked)
        fig, ax = plt.subplots(figsize=(7.5, 5))
        for value in ranked:
            _draw_mean_ci(
                ax,
                for_channel[for_channel["level"] == value],
                "mean_growth_rate",
                "depth_bin_center_um",
                level_text(value, axis),
                colours[value],
            )
        ax.set_xlim(left, right)
        ax.axhline(0.0, color="#bbbbbb", linewidth=0.6)
        _apply_plot_style(
            ax,
            # Zero is the TRUE opening, which the crop leaves out: the offset that puts
            # it there assumes the nominal chamber depth, so the axis says
            # so.
            xlabel=depth_axis_label(chamber_depth_um),
            ylabel="Mean per-window growth (h⁻¹, signed)",
            title=f"{channel_legend(palette, channel)} growth vs chamber depth",
            y_from_zero=True,
        )
        if thin:
            ax.text(
                0.01,
                0.01,
                f"{thin} position-bin(s) under {MIN_CELLS_PER_BIN} cell-frames "
                "not drawn (kept in the table)",
                transform=ax.transAxes,
                fontsize=7,
                color="#666666",
            )
        fig.tight_layout()
        _wrapped_legend(ax, axis_label(axis))
        name = f"depth_profile_{channel}{suffix}.png"
        _save_figure_atomic(fig, out / name, dpi=PLOT_DPI, bbox_inches="tight")
        plt.close(fig)
        names.append(name)
    return names


def _exit_speed_table(
    rows: pd.DataFrame,
    cm_map: Mapping[int, Any],
    axis: GroupAxis | None,
) -> pd.DataFrame:
    """One split's speed table: each position's median per depth bin, and each
    group's median over its positions (`group_depth_time_median`: every position
    once, a bin on `MIN_POSITIONS_PER_GROUP_BIN` positions, a ``left_out`` row
    not counted), keyed like the edges table by ``row_kind`` and ``panel``."""
    positions = rows["position"].astype(int)
    by_position = pd.DataFrame(
        {
            "channel": rows["channel"].astype(str),
            "row_kind": "position",
            "position": positions,
            "level": positions.map(dict(cm_map)),
            "panel": [position_name(p) for p in positions],
            "depth_bin_center_um": rows["depth_bin_center_um"],
            EXIT_SPEED_COLUMN: rows[f"{EXIT_SPEED}_median"],
            "n_cell_frames": rows[f"{EXIT_SPEED}_n"],
            "n_tracks": rows["n_tracks"],
            "n_positions": np.nan,
            "left_out": rows["left_out"].astype(bool),
        }
    )
    groups = [by_position]
    framed = rows.assign(frame=0)
    for channel in sorted(pd.unique(rows["channel"]), key=str):
        medians = group_depth_time_median(
            framed, EXIT_SPEED, dict(cm_map), channel=str(channel)
        )
        if medians.empty:
            continue
        groups.append(
            pd.DataFrame(
                {
                    "channel": str(channel),
                    "row_kind": "group_median",
                    "position": np.nan,
                    "level": medians["group"],
                    "panel": [level_text(g, axis) for g in medians["group"]],
                    "depth_bin_center_um": medians["depth_bin_center_um"],
                    EXIT_SPEED_COLUMN: medians["value"],
                    "n_cell_frames": np.nan,
                    "n_tracks": np.nan,
                    "n_positions": medians["n_positions"],
                    "left_out": False,
                }
            )
        )
    table = pd.concat(groups, ignore_index=True)
    # A group-median row has no position: a nullable integer, never 1.0.
    table["position"] = table["position"].astype("Int64")
    table["n_cell_frames"] = table["n_cell_frames"].astype("Int64")
    table["n_tracks"] = table["n_tracks"].astype("Int64")
    table["n_positions"] = table["n_positions"].astype("Int64")
    return table


def _clear_emptied_split(out: Path, *, remove_dir: bool) -> list[str]:
    """Remove an emptied split folder's earlier outputs and its record; returns the
    names removed (user 2026-11-30).

    Called for a folder this run read in full and found nothing to write into: the
    tables there were written from other lineage tables or another selection, so
    their record could only ever read stale. A split's own file families
    (`_SPLIT_OUTPUT_GLOBS`) go, with the split's `_job.json`; any other file
    stays, and with it the folder. The maps and the run-level record
    (`RUN_RECORD_NAME`) are not this split's, and are not matched. ``remove_dir``
    drops the folder once it holds nothing: a split folder, never a scope's own
    root.
    """
    if not out.is_dir():
        return []
    before = {p.name for p in out.iterdir() if p.is_file()}
    _clear_stale_outputs(out, _SPLIT_OUTPUT_GLOBS)
    with contextlib.suppress(OSError):
        job_manifest_path(out).unlink(missing_ok=True)
    after = {p.name for p in out.iterdir() if p.is_file()}
    if remove_dir and not any(out.iterdir()):
        with contextlib.suppress(OSError):
            out.rmdir()
    return sorted(before - after)


def _write_exit_speed(
    rows: pd.DataFrame,
    *,
    out: Path,
    suffix: str,
    axis: GroupAxis | None,
    cm_map: Mapping[int, Any],
    palette: Mapping[str, Any] | None,
    chamber_depth_um: float,
    gate: ReplicateGate,
    left_out: tuple[tuple[str, str], ...],
) -> list[str]:
    """Write one split's speed toward the exit; returns the names.

    ``depth_exit_speed<suffix>.csv`` (`_exit_speed_table`) and, per channel,
    ``depth_exit_speed_<channel><suffix>.png``: speed against depth, each group's
    median bold, each position's thin (dotted where the replicate gate left it
    out of its group), on the depth axis of the profile figures. A group median is
    a level statistic, so the figure names what the gate left out. Nothing is
    written for a split with no speed (no tracked cell-frame with a centroid).
    """
    if rows.empty or f"{EXIT_SPEED}_median" not in rows.columns:
        return []
    table = _exit_speed_table(rows, cm_map, axis)
    names: list[str] = []
    table_name = f"{SPEED_TABLE_STEM}{suffix}.csv"
    save_csv_atomic(
        out / table_name, name_axis_columns(sort_for_output(table), axis), index=False
    )
    names.append(table_name)

    drawable = table.dropna(subset=[EXIT_SPEED_COLUMN])
    if drawable.empty:
        return names
    left, right = _depth_axis_limits(
        float(drawable["depth_bin_center_um"].min()),
        float(drawable["depth_bin_center_um"].max()),
        chamber_depth_um,
    )
    for channel in sorted(pd.unique(drawable["channel"]), key=str):
        mine = drawable[drawable["channel"] == channel]
        ranked = sorted(
            pd.unique(table.loc[table["channel"] == channel, "level"].dropna())
        )
        colours = level_colours(ranked) if ranked else {}
        fig, ax = plt.subplots(figsize=(7.5, 5))
        for _pos, part in mine[mine["row_kind"] == "position"].groupby("position"):
            # A position with no level is in no group, so it has no colour here
            # (coverage refuses a partial map, so only a hand-built table has one).
            colour = colours.get(part["level"].iloc[0])
            if colour is None:
                continue
            part = part.sort_values("depth_bin_center_um")
            ax.plot(
                part["depth_bin_center_um"],
                part[EXIT_SPEED_COLUMN],
                color=colour,
                lw=0.8,
                alpha=0.45,
                ls=":" if bool(part["left_out"].any()) else "-",
            )
        for level in ranked:
            part = mine[(mine["row_kind"] == "group_median") & (mine["level"] == level)]
            if part.empty:
                continue
            part = part.sort_values("depth_bin_center_um")
            ax.plot(
                part["depth_bin_center_um"],
                part[EXIT_SPEED_COLUMN],
                "o-",
                color=colours[level],
                lw=2.0,
                ms=4,
                label=level_text(level, axis),
            )
        ax.set_xlim(left, right)
        ax.axhline(0.0, color="#bbbbbb", linewidth=0.6)
        _apply_plot_style(
            ax,
            xlabel=depth_axis_label(chamber_depth_um),
            ylabel=EXIT_SPEED_AXIS_LABEL,
            title=f"{channel_legend(palette, channel)} {EXIT_SPEED_TITLE}",
            y_from_zero=True,
        )
        fig.tight_layout()
        _wrapped_legend(ax, axis_label(axis))
        name = f"{SPEED_TABLE_STEM}_{channel}{suffix}.png"
        with (
            active_exclusions(gate, left_out),
            active_footnote(_wrap(EXIT_SPEED_NOTE, 7.3, 8.0)),
        ):
            _save_figure_atomic(fig, out / name, dpi=PLOT_DPI, bbox_inches="tight")
        plt.close(fig)
        names.append(name)
    return names


# ---------------------------------------------------------------------------
# Depth x time maps
# ---------------------------------------------------------------------------

#: The whole-movie maps live at the whole chamber's depth_analysis ROOT, not in a
#: split folder: time is their axis, so the medium switch is drawn inside them,
#: and each split keeps its own time ticks and bracket. Nothing is pooled across
#: a split: every bin is one frame. Interface scopes draw none (a map of the cells
#: near a partner is a moving subset of the chamber, not the chamber).
MAP_TABLE_STEM = "depth_time_map"

#: Status-bar colours for steady-state intervals: steady near-black,
#: settling / transition orange, drifting / disturbance purple. Orange and purple
#: are far from both map colour scales.
_STATUS_COLOURS = {
    "steady": "#262626",
    "settling": "#ff5a1f",
    "transition": "#ff5a1f",
    "drifting": "#8e44ad",
    "disturbance": "#8e44ad",
}


#: What the bar above a panel means, a one-line key on every figure that draws
#: one. Every kind in `_STATUS_COLOURS` is named (`TheFigureKeysAreExplainedTests`);
#: where the record comes from is the wiki's.
STATUS_LEGEND = (
    "top bar: black steady, orange settling/transition, purple drifting/disturbance; "
    "dashed: a steady stretch's edge"
)


def _frame_hours_axis(
    table: pd.DataFrame,
    source_dir: Path,
    config: Mapping[str, Any],
) -> tuple[np.ndarray, np.ndarray]:
    """``(frames, hours)``: every frame from the first to the last in *table*, and
    its time on the experiment's clock (the median over positions).

    Untracked frames inside the range keep their place on the axis, so a gap
    between two splits draws blank instead of being closed up. Hours come from
    ``Tiff/_frame_times.json`` through the shared clock (`growth_time_clock`),
    the nominal interval only where a position's record is incomplete.
    """
    frames = np.arange(int(table["frame"].min()), int(table["frame"].max()) + 1)
    positions = sorted({int(p) for p in table["position"].unique()})
    grid = pd.DataFrame(
        {
            "position": np.repeat(positions, len(frames)),
            "frame": np.tile(frames, len(positions)),
        }
    )
    timed = growth_time_clock(grid, source_dir, config)
    hours = (
        timed.groupby("frame")["hours"].median().reindex(frames).to_numpy(dtype=float)
    )
    return frames, hours


def _edges(centres: np.ndarray) -> np.ndarray:
    """Cell edges around *centres* (midpoints; the ends extended by half a step)."""
    c = np.asarray(centres, dtype=float)
    if c.size == 1:
        return np.array([c[0] - 0.5, c[0] + 0.5])
    mid = (c[:-1] + c[1:]) / 2.0
    return np.concatenate([[c[0] - (mid[0] - c[0])], mid, [c[-1] + (c[-1] - mid[-1])]])


def _segments(
    frames: np.ndarray,
    split_spans: list[tuple[str, int, int]],
    switches: list[int],
) -> list[int]:
    """The frames the time ticks restart at: the first frame, then each medium
    switch (``movies.timelapse_labels``), or each split's first frame without one."""
    first = int(frames[0])
    starts = [f for f in switches if first < f <= int(frames[-1])]
    if not starts:
        starts = [s for _n, s, _e in split_spans if s > first]
    return [first, *sorted(set(starts))]


#: The depth x time maps' time axis restarts at each segment's first frame: a
#: condition's start frame in ``movies.timelapse_labels`` when it is set, each
#: split's first frame otherwise (`_segments`). The axis names which, in the
#: timeline's own word: a condition need not be a medium.
MAP_TIME_SINCE_CONDITION = "each condition began"
MAP_TIME_SINCE_SPLIT = "each split began"
#: A depth x time map's label for a stretch no lineage table holds.
GAP_NOT_TRACKED = "not tracked"
#: ... and for a stretch a whole-movie tracking holds outside every declared
#: split: tracked, but growth is fitted per split, so it has no value.
GAP_IN_NO_SPLIT = "in no split"
#: ... and for a stretch inside a position's table that holds no cell: the
#: chamber emptied and refilled, tracked throughout.
GAP_NO_CELLS = "no cells"
#: ... and for a split of a position whose table could not be read (the run
#: fails by name).
GAP_READ_FAILED = "read failed"
#: ... and, in a group panel, for a stretch only a position the replicate gate
#: left out of the group's median holds: tracked, not in the median.
GAP_GATED_OUT = "gated out"


def _whole_movie_spans(
    positions: Sequence[tuple[int, Path]], channels: Sequence[str]
) -> dict[tuple[int, str], set[int]]:
    """``{(position, channel): frames}`` each channel's tracking over the whole
    movie holds at each position (its recorded span); a position or channel
    tracked per split has no entry."""
    spans: dict[tuple[int, str], set[int]] = {}
    for pos_num, pos_dir in positions:
        for ch in channels:
            for lin in channel_lineages(pos_dir, ch):
                if lin.layout.whole_movie and lin.layout.span:
                    first, last = lin.layout.span
                    spans.setdefault((int(pos_num), str(ch)), set()).update(
                        range(int(first), int(last) + 1)
                    )
    return spans


def _panel_positions(
    table: pd.DataFrame,
    channel: str,
    built: Sequence[tuple[str, str, Any]],
    groups: Mapping[int, Any],
    axis: GroupAxis | None,
    *,
    pooled: bool,
    value: str,
) -> dict[str, set[int]]:
    """``{panel title: positions}`` each panel of *value* is drawn from.

    A pooled panel is its one position. A grouped panel (`depth_time_panels`'
    key, the level's `level_text`) is the positions its median rests on, the
    ones its title counts (`panel_position_counts`: after the replicate gate
    and, for a reporter value, the reporter-only exclusions), so a position the
    gate left out lends the panel nothing. The gate's flag is per
    row, so per split: a position counted in any split is a member.
    """
    rows = table[table["channel"].astype(str) == channel]
    members: dict[str, set[int]] = {}
    for pos, part in rows.groupby(rows["position"].astype(int), sort=True):
        pos = int(pos)
        if pooled:
            key = position_name(pos)
        elif pos in groups and panel_position_counts(
            part, value, {pos: groups[pos]}, channel=channel, axis=axis
        ):
            key = level_text(groups[pos], axis)
        else:
            continue
        members.setdefault(key, set()).add(pos)
    return {title: members[key] for key, title, _rows in built if key in members}


def _panel_tracked_frames(
    table: pd.DataFrame,
    channel: str,
    built: Sequence[tuple[str, str, Any]],
    groups: Mapping[int, Any],
    axis: GroupAxis | None,
    *,
    pooled: bool,
    value: str,
) -> dict[str, set[int]]:
    """``{panel title: frames}`` the lineage tables of that panel's own positions
    hold (their rows in the map *table*), for its `GAP_NOT_TRACKED` label: a
    position tracked over fewer frames than the others reads "not tracked" in
    its own panel, never blank.

    The positions are `_panel_positions`'. Every row of a member counts, one the
    gate left out in a split included: its table holds the frame, so it is
    never "not tracked". The map's caller takes out the frames only such rows
    hold (`_panel_gated_only_frames`), which then read their gap word.
    """
    rows = table[table["channel"].astype(str) == channel]
    frames_of = {
        int(pos): set(part["frame"].astype(int))
        for pos, part in rows.groupby(rows["position"].astype(int), sort=True)
    }
    return {
        title: set().union(*(frames_of.get(p, set()) for p in members))
        for title, members in _panel_positions(
            table, channel, built, groups, axis, pooled=pooled, value=value
        ).items()
    }


def _panel_tables(
    table: pd.DataFrame,
    channel: str,
    built: Sequence[tuple[str, str, Any]],
    groups: Mapping[int, Any],
    axis: GroupAxis | None,
    *,
    pooled: bool,
    value: str,
) -> list[tuple[str, bool, set[int], set[int]]]:
    """``[(panel title, counted, held, rows' frames)]``, one per lineage table
    of *channel* (a position's rows in one split) whose panel is drawn.

    *counted*: the panel's median of *value* rests on the table, by the same
    test as the panel's membership (`_panel_positions`), one table at a time,
    since the gate is per split; a pooled panel is its position,
    whatever the gate. *held*: its frames from its first to its last, so the
    frames between two splits stay out (no table holds them).
    """
    rows = table[table["channel"].astype(str) == channel]
    titles = {key: title for key, title, _rows in built}
    split = (
        rows["split"].astype(str)
        if "split" in rows.columns
        else pd.Series("", index=rows.index)
    )
    out: list[tuple[str, bool, set[int], set[int]]] = []
    for (pos, _split), part in rows.groupby(
        [rows["position"].astype(int), split], sort=True
    ):
        pos = int(pos)
        if pooled:
            title, counted = titles.get(position_name(pos)), True
        elif pos in groups:
            title = titles.get(level_text(groups[pos], axis))
            counted = bool(
                panel_position_counts(
                    part, value, {pos: groups[pos]}, channel=channel, axis=axis
                )
            )
        else:
            continue
        if title is None:
            continue
        frames = part["frame"].astype(int)
        out.append(
            (
                title,
                counted,
                set(range(int(frames.min()), int(frames.max()) + 1)),
                set(frames),
            )
        )
    return out


def _panel_gated_only_frames(
    table: pd.DataFrame,
    channel: str,
    built: Sequence[tuple[str, str, Any]],
    groups: Mapping[int, Any],
    axis: GroupAxis | None,
    *,
    pooled: bool,
    value: str,
) -> dict[str, set[int]]:
    """``{panel title: frames}`` only tables the panel's median does not rest on
    hold a row on (`_panel_tables`), which the map's caller takes out of the
    panel's tracked frames (`_panel_tracked_frames`): a member the gate left out
    of one split holds them, but they are not what the median rests on, so they
    read their gap word ("gated out", or "no cells" inside a counted table),
    never tracked-and-blank."""
    counted: dict[str, set[int]] = {}
    gated: dict[str, set[int]] = {}
    for title, kept, _held, frames in _panel_tables(
        table, channel, built, groups, axis, pooled=pooled, value=value
    ):
        (counted if kept else gated).setdefault(title, set()).update(frames)
    return {
        title: frames - counted.get(title, set()) for title, frames in gated.items()
    }


def _panel_gap_frames(
    table: pd.DataFrame,
    channel: str,
    built: Sequence[tuple[str, str, Any]],
    groups: Mapping[int, Any],
    axis: GroupAxis | None,
    *,
    pooled: bool,
    value: str,
    failed: Mapping[int, set[int]] | None = None,
) -> dict[str, dict[str, set[int]]]:
    """``{panel title: {gap word: frames}}``: why a panel holds no row on a frame.

    `_draw_depth_time_figure` reads the words in this order of precedence, before it
    says "not tracked":

    * `GAP_READ_FAILED`: a table of the panel's position (or of its level, when grouped)
      could not be read there; *failed* names the frames.
    * `GAP_NO_CELLS`: the frame lies between the first and last frame of a table the
      panel rests on. The chamber was tracked, and that table holds no cell
      there.
    * `GAP_GATED_OUT` (grouped only): only tables outside the panel's median span the
      frame. The replicate gate, or the reporter-only exclusions for a reporter value,
      left them out. The gate is per split.

    The caller must take the frames of gated-out tables out of the panel's tracked
    frames (`_panel_gated_only_frames`). Otherwise no word can show there.
    """
    titles = {key: title for key, title, _rows in built}
    unread: dict[str, set[int]] = {}
    for pos, lost in (failed or {}).items():
        if pooled:
            key = position_name(pos)
        elif pos in groups:
            key = level_text(groups[pos], axis)
        else:
            continue
        if key in titles:
            unread.setdefault(titles[key], set()).update(lost)
    kept: dict[str, set[int]] = {}
    gated: dict[str, set[int]] = {}
    for title, counted, held, _frames in _panel_tables(
        table, channel, built, groups, axis, pooled=pooled, value=value
    ):
        (kept if counted else gated).setdefault(title, set()).update(held)
    return {
        title: {
            GAP_READ_FAILED: unread.get(title, set()),
            GAP_NO_CELLS: kept.get(title, set()),
            GAP_GATED_OUT: gated.get(title, set()) - kept.get(title, set()),
        }
        for title in titles.values()
    }


def _panel_spans(
    table: pd.DataFrame,
    channel: str,
    built: Sequence[tuple[str, str, Any]],
    spans: Mapping[tuple[int, str], set[int]],
    groups: Mapping[int, Any],
    axis: GroupAxis | None,
    *,
    pooled: bool,
    value: str,
) -> dict[str, set[int]]:
    """``{panel title: frames}`` a tracking over the whole movie holds at that
    panel's own positions, for its gap labels.

    A pooled panel is one position; a grouped panel takes the union over the
    positions its median of *value* rests on (`_panel_positions`), so it reads
    `GAP_IN_NO_SPLIT` where any of them was tracked over the whole movie, never
    for a position the gate left out of it. *channel* is the
    figure's, which on a plate mixing orientations is a cell group
    (`experiment_cell_groups`): its rows' ``fluor_channel`` names the channel
    the cells were tracked in, which *spans* are keyed by. A panel with no such
    frames has no entry.
    """
    if not spans:
        return {}
    rows = table[table["channel"].astype(str) == channel]
    tracked_in = (
        rows["fluor_channel"] if "fluor_channel" in rows.columns else rows["channel"]
    )
    by_position: dict[int, set[int]] = {}
    for pos, ch in zip(
        rows["position"].astype(int), tracked_in.astype(str), strict=True
    ):
        by_position.setdefault(int(pos), set()).update(spans.get((int(pos), ch), ()))

    out: dict[str, set[int]] = {}
    for title, members in _panel_positions(
        table, channel, built, groups, axis, pooled=pooled, value=value
    ).items():
        frames = set().union(*(by_position.get(p, set()) for p in members))
        if frames:
            out[title] = frames
    return out


def _untracked_runs(present: np.ndarray, frames: np.ndarray) -> list[tuple[int, int]]:
    """``[(first, last)]`` frames where *present* is false, two frames or longer."""
    runs: list[tuple[int, int]] = []
    start = None
    for i, has in enumerate(present):
        if not has and start is None:
            start = i
        if (has or i == len(present) - 1) and start is not None:
            end = i - 1 if has else i
            if end - start >= 1:
                runs.append((int(frames[start]), int(frames[end])))
            start = None
    return runs


def _above(ax: Any, points: float) -> float:
    """The axes-fraction y that sits *points* above the top of *ax*.

    Whatever sits above a panel (the status bar, the split brackets) is placed
    in points, not in axes fractions: a fraction scales with the panel's height,
    and on a tall panel it lands off the figure.
    """
    height_pt = ax.get_position().height * ax.figure.get_figheight() * 72.0
    return 1.0 + points / max(height_pt, 1.0)


def _draw_status_bar(
    ax: Any,
    intervals: list[Mapping[str, Any]],
    hour_of: Mapping[int, float],
    edges: Mapping[int, tuple[float, float]] | None = None,
) -> None:
    """Steady-state intervals as a bar above *ax*, outside the data, and a dashed
    line through the data where a steady interval begins after a settling or a
    transition, or ends into a drift.

    Each interval is ``{"start_frame", "end_frame", "kind", "label"}`` with kind
    one of ``steady``, ``settling``, ``transition``, ``drifting``,
    ``disturbance``. Drawn only from a recorded detector's intervals, never from
    a rule here: a rule judged by eye mislabelled the panels it was tried on. A
    label is written only where its interval is wide enough to hold it. *edges*
    gives each frame's (left, right) on the axis; without it the frame's hour.
    """
    import matplotlib.patheffects as pe

    def span(item: Mapping[str, Any]) -> tuple[float, float] | None:
        f0, f1 = int(item["start_frame"]), int(item["end_frame"])
        if edges is not None and f0 in edges and f1 in edges:
            return edges[f0][0], edges[f1][1]
        x0, x1 = hour_of.get(f0), hour_of.get(f1)
        if x0 is None or x1 is None or not (math.isfinite(x0) and math.isfinite(x1)):
            return None
        return x0, x1

    trans = ax.get_xaxis_transform()
    x_lo, x_hi = ax.get_xlim()
    width_pt = ax.get_position().width * ax.figure.get_figwidth() * 72.0
    y0, y1 = _above(ax, 2.0), _above(ax, 12.0)
    for idx, item in enumerate(intervals):
        where = span(item)
        if where is None:
            continue
        x0, x1 = where
        kind = str(item.get("kind"))
        colour = _STATUS_COLOURS.get(kind)
        if colour is None:
            # A kind the bar has no colour for is a detector this figure does not
            # know: said and left undrawn, never drawn as some other kind.
            logger.warning("Steady-state interval of unknown kind %r not drawn.", kind)
            continue
        ax.add_patch(
            plt.Rectangle(
                (x0, y0),
                x1 - x0,
                y1 - y0,
                color=colour,
                transform=trans,
                clip_on=False,
            )
        )
        # The short name only (S1, settling, ...): the times are in the panel's
        # summary line, one computation, so the two never disagree.
        label = (
            str(item.get("label") or "").split(" ")[0]
            if kind == "steady"
            else str(item.get("label") or kind)
        )
        room_pt = (x1 - x0) / max(x_hi - x_lo, 1e-9) * width_pt
        if label and room_pt >= 0.62 * 7.0 * (len(label) + 1):
            ax.text(
                x0 + (x1 - x0) * 0.02,
                (y0 + y1) / 2,
                label,
                color="white",
                fontsize=7,
                va="center",
                weight="bold",
                transform=trans,
                clip_on=False,
            )
        if kind != "steady":
            continue
        before = intervals[idx - 1] if idx > 0 else None
        after = intervals[idx + 1] if idx + 1 < len(intervals) else None
        marks = []
        if (
            before is not None
            and before.get("kind") in ("settling", "transition")
            and int(before["end_frame"]) + 1 == int(item["start_frame"])
        ):
            marks.append(x0)
        if (
            after is not None
            and after.get("kind") == "drifting"
            and int(item["end_frame"]) + 1 == int(after["start_frame"])
        ):
            marks.append(x1)
        for x in marks:
            ax.axvline(
                x,
                color=_STATUS_COLOURS["settling"],
                lw=2.0,
                ls=(0, (5, 3)),
                path_effects=[
                    pe.Stroke(linewidth=3.6, foreground="black"),
                    pe.Normal(),
                ],
            )


#: The percentiles of the plotted values a map's colour scale spans (per split,
#: then the widest), so one bright chamber cannot set it.
COLOUR_PERCENTILES: tuple[float, float] = (2.0, 98.0)


def _colour_limits(
    values: np.ndarray,
    *,
    from_zero: bool,
    spans: list[np.ndarray] | None = None,
    centre_zero: bool = False,
) -> tuple[float, float]:
    """A robust colour scale (2nd-98th percentile), so one bright chamber or a
    handful of extreme bins cannot set it for every panel.

    With *spans* (each a boolean mask over the time axis, one per split), the
    range covers each split's own 2-98% range: one scale for the whole figure,
    which a long split would otherwise set alone, saturating a short one. With
    *centre_zero* the range is made symmetric about zero, for a diverging scale
    whose midpoint must mean zero (a promoter activity can be negative).
    """
    parts = [values] if not spans else [values[..., m] for m in spans if m.any()]
    los, his = [], []
    for part in parts:
        finite = part[np.isfinite(part)]
        if finite.size:
            lo_p, hi_p = np.percentile(finite, list(COLOUR_PERCENTILES))
            los.append(float(lo_p))
            his.append(float(hi_p))
    if not los:
        return 0.0, 1.0
    lo, hi = min(los), max(his)
    if from_zero:
        lo = min(0.0, lo)
    if centre_zero:
        reach = max(abs(lo), abs(hi)) or 1.0
        lo, hi = -reach, reach
    if hi <= lo:
        hi = lo + 1.0
    return lo, hi


def _interval_summary(
    intervals: list[Mapping[str, Any]],
    frame_edges: Mapping[int, tuple[float, float]],
    origins: list[int],
    split_spans: list[tuple[str, int, int]],
) -> str:
    """Every interval of one panel in words, with its hours since its segment
    began: ``before: S1 0.0-1.4 h, drifting 1.4-1.7 h | after: settling 0.0-0.3 h,
    S1 0.3-16.6 h``. The bar can only label an interval wide enough to hold the
    text; this line names them all, so a narrow one is never unexplained.

    Args:
        intervals: The panel's recorded intervals (``start_frame``, ``end_frame``,
            ``kind``, ``label``).
        frame_edges: Each frame's (left, right) on the time axis, in hours.
        origins: The frames the time ticks restart at (`_segments`).
        split_spans: ``(name, first, last)`` per split, for the segment's name.
    """
    words = {
        "steady": "steady",
        "settling": "settling",
        "transition": "transition",
        "drifting": "drifting",
        "disturbance": "disturbance",
    }
    groups: list[tuple[str, list[str]]] = []
    for item in intervals:
        f0, f1 = int(item["start_frame"]), int(item["end_frame"])
        if f0 not in frame_edges or f1 not in frame_edges:
            continue
        origin = max((o for o in origins if o <= f0), default=origins[0])
        h0 = frame_edges.get(origin, frame_edges[f0])[0]
        a, b = frame_edges[f0][0] - h0, frame_edges[f1][1] - h0
        kind = str(item.get("kind"))
        name = (
            str(item.get("label") or "").split(" ")[0]
            if kind == "steady"
            else words.get(kind, kind)
        )
        if kind == "drifting" and str(item.get("label")) == "not steady":
            name = "not steady"
        segment = next(
            (n for n, first, last in split_spans if first <= f0 <= last and n), ""
        )
        text = f"{name} {a:.1f}-{b:.1f} h"
        if groups and groups[-1][0] == segment:
            groups[-1][1].append(text)
        else:
            groups.append((segment, [text]))
    return " | ".join(
        (f"{seg}: " if seg else "") + ", ".join(parts) for seg, parts in groups
    )


def _wrap(text: str, width_in: float, fontsize: float) -> str:
    """*text* wrapped to *width_in* inches at *fontsize* points (each line kept)."""
    import textwrap

    chars = max(20, int(width_in * 72.0 / (0.55 * fontsize)))
    return "\n".join(textwrap.fill(line, chars) for line in text.split("\n"))


#: The size of a depth-time figure's title, in points.
_TITLE_PT = 10.0


def _wrapped_title(title: str, width_in: float) -> tuple[str, float]:
    """*title* wrapped to a figure *width_in* inches wide, and the height in inches
    its lines after the first need."""
    wrapped = _wrap(title, width_in - 0.2, _TITLE_PT)
    return wrapped, wrapped.count("\n") * 1.25 * _TITLE_PT / 72.0


def _label_the_axes_block(
    fig: Any, axes: np.ndarray, label: str, *, width: float
) -> None:
    """The depth label, centred on the block of axes and wrapped to its height.

    Placed on the top-left axes (x in figure inches, y in that axes' fraction),
    not on the figure: the foot caption adds room below the axes and moves them
    up, and a figure-anchored label (``fig.supylabel``) stayed centred on the
    taller figure, overprinting the caption on a one-row figure. The
    axes keep their size in inches when the caption moves them, so the fraction
    holds.

    Args:
        fig: The figure.
        axes: The ``(nrows, ncols)`` axes array; the first column's span is used.
        label: The y label.
        width: The figure's width in inches (the label sits 0.15 in from the edge).
    """
    from matplotlib.transforms import blended_transform_factory

    first, last = axes[0, 0], axes[-1, 0]
    top, bottom = first.get_position(), last.get_position()
    centre = ((top.y1 + bottom.y0) / 2.0 - top.y0) / top.height
    block_in = (top.y1 - bottom.y0) * fig.get_figheight()
    first.text(
        0.15 / width,
        centre,
        _wrap(label, block_in, 9.0),
        fontsize=9,
        rotation=90,
        ha="left",
        va="center",
        multialignment="center",
        transform=blended_transform_factory(fig.transFigure, first.transAxes),
        clip_on=False,
    )


def _draw_depth_time_figure(
    panels: list[tuple[str, pd.DataFrame]],
    *,
    frames: np.ndarray,
    hours: np.ndarray,
    split_spans: list[tuple[str, int, int]],
    switches: list[int],
    timeline_named: bool,
    value_label: str,
    cmap: str,
    from_zero: bool,
    chamber_depth_um: float,
    title: str,
    note: str | Sequence[str],
    grid: bool,
    out_path: Path,
    tracked_frames: Mapping[str, set[int]] | None = None,
    intervals: Mapping[str, list[Mapping[str, Any]]] | None = None,
    centre_zero: bool = False,
    span_frames: Mapping[str, set[int]] | None = None,
    declared_frames: set[int] | None = None,
    gap_frames: Mapping[str, Mapping[str, set[int]]] | None = None,
) -> bool:
    """Draw one depth x time figure; return False when no panel has a value.

    *panels* are ``(label, rows)`` with ``frame``, ``depth_bin_center_um`` and
    ``value``. They form one column, or a grid of positions with *grid*. The time ticks
    restart at each segment.

    A frame in the panel's *tracked_frames* (by default, one with any value) is never
    labelled: it can lack a value, because a growth window needs frames on both sides. Every other stretch is labelled from the panel's own frames, the first
    of:

    * *gap_frames*: the known reason (`_panel_gap_frames`).
    * *span_frames*: a whole-movie tracking covers it (`_panel_spans`). It reads
      `GAP_IN_NO_SPLIT`, or nothing inside *declared_frames*.
    * Otherwise `GAP_NOT_TRACKED`.

    *note* is the footer, a string or a sequence of parts; the parts are joined by
    ``"; "`` and wrapped. *centre_zero* centres the colour scale on zero
    (`_colour_limits`).
    """
    if not panels or all(rows["value"].notna().sum() == 0 for _l, rows in panels):
        return False
    depth_centres = np.sort(
        pd.unique(pd.concat([rows["depth_bin_center_um"] for _l, rows in panels]))
    )
    step = float(np.min(np.diff(depth_centres))) if depth_centres.size > 1 else 1.0
    depth_centres = np.arange(depth_centres.min(), depth_centres.max() + step / 2, step)
    x_edges = _edges(hours)
    y_edges = _edges(depth_centres)
    matrices = []
    for _label, rows in panels:
        m = rows.pivot_table(
            index="depth_bin_center_um",
            columns="frame",
            values="value",
            aggfunc="first",
        ).reindex(index=depth_centres, columns=frames, method=None)
        matrices.append(m.to_numpy(dtype=float))
    stacked = np.stack(matrices)
    vmin, vmax = _colour_limits(
        stacked,
        from_zero=from_zero,
        spans=[(frames >= first) & (frames <= last) for _n, first, last in split_spans],
        centre_zero=centre_zero,
    )
    declared = np.isin(frames, sorted(declared_frames or ()))
    hour_of = dict(zip(frames.tolist(), hours.tolist(), strict=True))

    n = len(panels)
    ncols = int(math.ceil(math.sqrt(n))) if grid else 1
    nrows = int(math.ceil(n / ncols))
    width = 10.0 if not grid else 3.4 * ncols + 1.6
    bracketed = any(name for name, _f, _l in split_spans)
    starts = _segments(frames, split_spans, switches)
    x_edges_all = _edges(hours)
    frame_edges = {
        int(f): (float(x_edges_all[i]), float(x_edges_all[i + 1]))
        for i, f in enumerate(frames)
    }
    # Each panel's title: its label, then every recorded interval in words (the
    # bar labels only the intervals wide enough to hold their text).
    panel_width_in = (width - 2.4) / ncols
    titles = {}
    for label, _rows in panels:
        text = label
        if intervals and label in intervals:
            summary = _interval_summary(
                intervals[label], frame_edges, starts, split_spans
            )
            if summary:
                text = f"{label}\n{summary}"
        titles[label] = _wrap(text, panel_width_in, 8.0)
    title_lines = max((t.count("\n") + 1 for t in titles.values()), default=1)
    # Room above each panel: its title, the status bar, the split brackets.
    head_pt = (
        4.0
        + 11.0 * title_lines
        + (16.0 if intervals else 0.0)
        + (22.0 if bracketed else 0.0)
    )
    # A one-panel figure is narrower than its title: wrapped, with room of its own.
    title, title_room = _wrapped_title(title, width)
    height = 2.5 * nrows + 1.6 + nrows * head_pt / 72.0 + title_room
    fig, axes = plt.subplots(
        nrows,
        ncols,
        figsize=(width, height),
        sharex=True,
        sharey=True,
        squeeze=False,
        gridspec_kw={"hspace": (head_pt / 72.0 + 0.35) / 2.5, "wspace": 0.08},
    )
    # Fixed margins in inches: the suptitle and the first panel's head above,
    # the x label and the bottom captions below, so they never collide.
    fig.subplots_adjust(
        top=1.0 - (0.55 + title_room + head_pt / 72.0) / height,
        bottom=0.75 / height,
        left=0.9 / width,
        right=1.0 - 1.5 / width,
    )
    flat = axes.ravel()
    image = None
    for ax, (label, _rows), matrix in zip(flat, panels, matrices, strict=False):
        ax.set_facecolor("#d9d9d9")  # no data: neither a low nor a high value
        image = ax.pcolormesh(
            x_edges,
            y_edges,
            np.ma.masked_invalid(matrix),
            cmap=cmap,
            vmin=vmin,
            vmax=vmax,
            shading="flat",
        )
        for f in switches:
            if f in hour_of and frames[0] < f <= frames[-1]:
                ax.axvline(x_edges[int(f - frames[0])], color="white", lw=1.8)
        # The gap words are this panel's own: its positions' tracked frames and
        # spans.
        present = (
            np.isin(frames, sorted(tracked_frames.get(label, ())))
            if tracked_frames is not None
            else np.isfinite(matrix).any(axis=0)
        )
        # A gap with a known reason reads that reason, never "not tracked".
        named = np.zeros(frames.shape, dtype=bool)
        reasons: list[tuple[np.ndarray, str]] = []
        for word, held in (gap_frames or {}).get(label, {}).items():
            mine = np.isin(frames, sorted(held)) & ~present & ~named
            named |= mine
            reasons.append((~mine, word))
        in_span = np.isin(frames, sorted((span_frames or {}).get(label, ())))
        in_no_split = in_span & ~present & ~declared & ~named
        for mask, word in (
            *reasons,
            (present | in_span | named, GAP_NOT_TRACKED),
            (~in_no_split, GAP_IN_NO_SPLIT),
        ):
            for first, last in _untracked_runs(mask, frames):
                mid = (hour_of[first] + hour_of[last]) / 2.0
                ax.text(
                    mid,
                    float(np.mean(depth_centres)),
                    word,
                    ha="center",
                    va="center",
                    fontsize=7,
                    color="#555555",
                    rotation=90,
                )
        _apply_plot_style(ax, title=None)
        ax.set_title(
            _fit_title(ax, titles[label]),
            fontsize=8,
            loc="left",
            pad=4 + (14 if intervals else 0) + (22 if bracketed else 0),
        )
    for ax in flat[n:]:
        ax.set_visible(False)
    flat[0].set_ylim(y_edges[-1], y_edges[0])  # 0 µm (the opening) at the top
    flat[0].set_xlim(x_edges[0], x_edges[-1])
    if intervals:
        for ax, (label, _rows) in zip(flat, panels, strict=False):
            if label in intervals:
                _draw_status_bar(ax, intervals[label], hour_of, frame_edges)

    # D's labels on A's continuous axis: split names in a bracket above the top
    # panel(s), time ticks restarting at each segment.
    for top in axes[0]:
        if not top.get_visible():
            continue
        for name, first, last in split_spans:
            if not name or first not in hour_of or last not in hour_of:
                continue
            x0, x1 = x_edges[first - frames[0]], x_edges[last - frames[0] + 1]
            y = _above(top, 6.0 + (14.0 if intervals else 0.0))
            top.annotate(
                "",
                xy=(x0, y),
                xytext=(x1, y),
                xycoords=("data", "axes fraction"),
                arrowprops={"arrowstyle": "|-|", "lw": 0.8, "shrinkA": 0, "shrinkB": 0},
                annotation_clip=False,
            )
            top.text(
                (x0 + x1) / 2,
                _above(top, 9.0 + (14.0 if intervals else 0.0)),
                name,
                transform=top.get_xaxis_transform(),
                ha="center",
                va="bottom",
                fontsize=8,
                clip_on=False,
            )
    ticks: list[float] = []
    labels: list[str] = []
    for i, start in enumerate(starts):
        end = starts[i + 1] - 1 if i + 1 < len(starts) else int(frames[-1])
        h0 = hour_of[start] - (hour_of[start] - x_edges[start - frames[0]])
        span = x_edges[end - frames[0] + 1] - h0
        tick_step = 1.0 if span < 4 else 2.0 if span < 16 else 5.0
        room = 0.035 * (x_edges[-1] - x_edges[0])  # keep labels from colliding
        for t in np.arange(0.0, span + 1e-9, tick_step):
            if t > 0 and span - t < room and i + 1 < len(starts):
                continue
            ticks.append(h0 + t)
            labels.append(f"{t:g}")
    for ax in axes[-1]:
        ax.set_xticks(ticks, labels)
    if len(starts) > 1:
        # A timeline whose every condition starts at or before the first frame
        # leaves `_segments` restarting at the splits: name what the ticks did.
        from_timeline = timeline_named and any(
            int(frames[0]) < f <= int(frames[-1]) for f in switches
        )
        origin = MAP_TIME_SINCE_CONDITION if from_timeline else MAP_TIME_SINCE_SPLIT
        xlabel = f"hours since {origin}"
    else:
        xlabel = "hours"
    # On the bottom axes, not the figure: the foot caption adds room below the
    # axes, and a figure-anchored label stayed put and was overprinted.
    for ax in axes[-1]:
        if ax.get_visible():
            ax.set_xlabel(xlabel, fontsize=9)
    _label_the_axes_block(fig, axes, depth_axis_label(chamber_depth_um), width=width)
    assert image is not None
    colour_bar = fig.colorbar(image, ax=flat.tolist(), shrink=0.6)
    # Wrapped to the bar's own length: a long label (the promoter activity's)
    # centred on a one-row figure's short bar ran into the suptitle and the
    # foot caption.
    bar_in = colour_bar.ax.get_position().height * fig.get_figheight()
    colour_bar.set_label(_wrap(value_label, bar_in, 9.0), fontsize=9)
    # One paragraph, its parts joined by "; " and wrapped to the width: a line
    # per part made a short note four lines tall.
    lines = (
        [part for part in note.split("; ") if part]
        if isinstance(note, str)
        else [part for part in note if part]
    )
    lines.append(STATUS_LEGEND if intervals else "steady state: not assessed")
    lines = ["; ".join(lines)]
    fig.suptitle(title, fontsize=_TITLE_PT, y=1.0 - 0.12 / height)
    # Through the shared foot caption, stacked with the scope and exclusion
    # captions and given its own room below the axes: placed by hand it was
    # overprinted by the x label and collided with the exclusion caption.
    with active_footnote(_wrap("\n".join(lines), width - 0.2, 8.0)):
        _save_figure_atomic(fig, out_path, dpi=PLOT_DPI)
    plt.close(fig)
    return True


def recorded_steady_state(source_dir: Path, *, test: bool = False) -> dict[str, Any]:
    """``{channel: {value: {panel key: [interval, ...]}}}`` from data_quality's
    verdict, read through the one verdict door; ``{}`` when there is
    no verdict or it carries no steady-state record. A test run reads its own.

    Args:
        source_dir: The experiment's source directory.
        test: Read the verdict a ``--test`` data_quality run wrote.
    """
    root = source_dir / ANALYSIS_DIR_NAME
    if test:
        root = root / VERIFICATIONS_DIR_NAME
    try:
        verdict = json.loads(data_quality_verdict(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    block = verdict.get("steady_state") if isinstance(verdict, Mapping) else None
    panels = block.get("panels") if isinstance(block, Mapping) else None
    return dict(panels) if isinstance(panels, Mapping) else {}


def _current_panel_keys(
    steady: Mapping[str, Any],
    levels: Any,
    axis: Any,
    *,
    pooled: bool,
) -> dict[str, Any]:
    """*steady* with an older verdict's group panel keys under today's names.

    A data_quality verdict written before 2026-11-21 named a grouped numeric
    level ``Cm <n>`` on every axis; the panels are now keyed by `level_text`,
    the bare level on a non-Cm axis. So that such a verdict is still
    read until data_quality is re-run, each old key absent under its
    new name is moved to it. A Cm axis, a text level and a pooled run (keyed by
    position) have nothing to move, and are returned as they are.

    Args:
        steady: The record `recorded_steady_state` read, channel -> value ->
            panel key -> intervals.
        levels: The levels of the grouping axis (each position's level).
        axis: The bound grouping axis (`group_axis`), or ``None`` (unbound).
        pooled: Whether the run is pooled (its panels are positions).
    """
    # back-compat: 2026-11-21 the "Cm <n>" key an older verdict holds.
    renamed = (
        {}
        if pooled
        else {
            old: new
            for old, new in (
                # level-prefix-exempt: the old key's spelling, with its default prefix
                (level_label(lv), level_text(lv, axis))
                for lv in set(levels)
            )
            if old != new
        }
    )
    if not renamed:
        return dict(steady)
    out: dict[str, Any] = {}
    for channel, by_value in steady.items():
        if not isinstance(by_value, Mapping):
            out[channel] = by_value
            continue
        out[channel] = {}
        for value, by_key in by_value.items():
            keys = dict(by_key) if isinstance(by_key, Mapping) else by_key
            if isinstance(keys, dict):
                for old, new in renamed.items():
                    if old in keys and new not in keys:
                        keys[new] = keys.pop(old)
            out[channel][value] = keys
    return out


#: The edge table, its steady-state table and the edge figures, beside
#: the maps at the whole chamber's root: where each depth x time panel changes.
EDGES_TABLE_STEM = "depth_time_edges"
EDGES_STEADY_STEM = "depth_time_edges_steady_state"

#: The growth edge's measure name in the steady-state table; a reporter's is
#: ``<reporter value>_peak``.
EDGE_MEASURE = "growth_edge"

#: What the edge figures draw, in a few words on each; the mouth band's
#: rule is the wiki's. A reporter peak's line style per background (`_PEAK_STYLES`)
#: is keyed in the figure's legend.
EDGES_NOTE = (
    "growth edge: where growth falls to half the first {band:g} µm's rate; "
    "triangle: never does"
)


def _edge_columns(
    growth_rows: pd.DataFrame,
    reporter_rows: Mapping[str, pd.DataFrame],
) -> pd.DataFrame:
    """One panel's per-frame edges: the growth edge and each reporter value's peak.

    A frame one value has and another lacks (a group median drops a frame no
    bin of which rests on enough positions) reads ``no_data`` for the other.
    """
    edges = growth_edge_depth(growth_rows).rename(
        columns={
            "edge_depth_um": "growth_edge_um",
            "edge_status": "growth_edge_status",
        }
    )
    for value, rows in reporter_rows.items():
        peaks = reporter_peak_depth(rows).rename(
            columns={
                "peak_depth_um": f"{value}_peak_um",
                "peak_value": f"{value}_peak",
                "peak_status": f"{value}_peak_status",
                "n_bins": f"{value}_peak_n_bins",
            }
        )
        edges = edges.merge(peaks, on="frame", how="outer")
        edges[f"{value}_peak_status"] = edges[f"{value}_peak_status"].fillna(
            PEAK_NO_DATA
        )
    edges["growth_edge_status"] = edges["growth_edge_status"].fillna(EDGE_NO_DATA)
    return edges.sort_values("frame", kind="stable").reset_index(drop=True)


#: Line styles of a reporter's peak depth, in `REPORTER_BACKGROUNDS` order: minus
#: the gap, minus the outside, minus the local, minus the band background.
_PEAK_STYLES: tuple[dict[str, Any], ...] = (
    {"lw": 2.4, "ls": "-", "alpha": 0.45},
    {"lw": 1.0, "ls": "--"},
    {"lw": 1.0, "ls": ":"},
    {"lw": 1.0, "ls": "-."},
)


@dataclass
class _EdgePanel:
    """One panel of an edge figure: its own edges and its members' growth edges."""

    title: str
    edges: pd.DataFrame
    members: list[tuple[int, pd.DataFrame]]
    steady: list[dict[str, Any]]


def _whose_cells(
    table: pd.DataFrame, channel: Any, palette: Mapping[str, str] | None
) -> str:
    """The closing words of a depth x time title: ``cells tracked in GFP``.

    On a plate mixing orientations *channel* is a (channel, cell type) group
    (``GFP-Auxotroph``, `experiment_cell_groups`), which is not a channel: the
    title names its cell type, from the group's label in *palette*
    (``Auxotroph (GFP)``), and the channel its rows were tracked in
    (``fluor_channel``): ``Auxotroph cells tracked in GFP``.
    """
    rows = table[table["channel"].astype(str) == str(channel)]
    tracked = (
        sorted(set(rows["fluor_channel"].dropna().astype(str)))
        if "fluor_channel" in rows.columns
        else []
    )
    if len(tracked) != 1 or tracked[0] == str(channel):
        return f"cells tracked in {channel_legend(None, channel)}"
    label = channel_legend(palette, channel)
    cell_type = label.removesuffix(f" ({tracked[0]})")
    if cell_type == label or not cell_type.strip():
        return f"cells tracked in {tracked[0]}"
    return f"{cell_type} cells tracked in {tracked[0]}"


def _draw_edges_figure(
    panels: list[_EdgePanel],
    *,
    hour_of: Mapping[int, float],
    split_spans: list[tuple[str, int, int]],
    switches: list[int],
    reporters: tuple[str, ...],
    chamber_depth_um: float,
    grid: bool,
    title: str,
    note: str,
    out_path: Path,
) -> bool:
    """One edge figure: per panel, the growth edge over time (bold), each member
    position's (thin; dotted where the gate left it out), each reporter's peak
    depth, and a bar at each split's steady-state depth where one was recorded.

    Depth runs down from the opening, as on the maps; time is the experiment's
    clock with each medium switch drawn. Returns False (nothing written) when no
    panel has a depth to draw.
    """
    from matplotlib.lines import Line2D

    def depth_columns(edges: pd.DataFrame) -> list[str]:
        cols = ["growth_edge_um"]
        for reporter in reporters:
            cols += [f"{v}_peak_um" for v in map_reporter_values(reporter)]
        return [c for c in cols if c in edges.columns]

    finite = [
        pd.to_numeric(frame[c], errors="coerce").to_numpy(dtype=float)
        for panel in panels
        for frame in [panel.edges, *(e for _p, e in panel.members)]
        for c in depth_columns(frame)
    ]
    finite_values = np.concatenate(finite) if finite else np.array([])
    finite_values = finite_values[np.isfinite(finite_values)]
    if finite_values.size == 0 and not any(
        (p.edges["growth_edge_status"] == EDGE_CENSORED).any() for p in panels
    ):
        return False
    deep = max(
        chamber_depth_um, float(finite_values.max()) if finite_values.size else 0.0
    )
    shallow = min(0.0, float(finite_values.min()) if finite_values.size else 0.0)

    # Every frame of the movie on the axis, so a stretch no table holds (the
    # frames between two splits) breaks a line instead of being bridged.
    all_frames = np.array(sorted(hour_of), dtype=int)
    x = np.array([hour_of[int(f)] for f in all_frames], dtype=float)

    def on_axis(edges: pd.DataFrame) -> pd.DataFrame:
        one = edges.drop_duplicates("frame")
        one.index = one["frame"].astype(int).to_numpy()
        return one.reindex(all_frames)

    n = len(panels)
    ncols = int(math.ceil(math.sqrt(n))) if grid else 1
    nrows = int(math.ceil(n / ncols))
    width = 10.0 if not grid else 3.4 * ncols + 1.6
    title, title_room = _wrapped_title(title, width)
    height = 2.4 * nrows + 2.7 + title_room
    fig, axes = plt.subplots(
        nrows,
        ncols,
        figsize=(width, height),
        sharex=True,
        sharey=True,
        squeeze=False,
    )
    # Fixed margins in inches: the title and the legend above, the tick labels and
    # x label below; the foot caption adds its own room under that.
    fig.subplots_adjust(
        top=1.0 - (1.25 + title_room) / height,
        bottom=0.75 / height,
        left=0.9 / width,
        right=1.0 - 0.3 / width,
        hspace=0.45,
    )
    flat = axes.ravel()
    any_left_out = False
    any_steady = False
    for ax, panel in zip(flat, panels, strict=False):
        for _pos, member in panel.members:
            member = on_axis(member)
            y = member["growth_edge_um"].to_numpy(dtype=float)
            out = member["left_out"].fillna(False).to_numpy(dtype=bool)
            any_left_out |= bool(out.any())
            ax.plot(x, np.where(out, np.nan, y), color="#8c8c8c", lw=0.7)
            ax.plot(x, np.where(out, y, np.nan), color="#c4c4c4", lw=0.7, ls=":")
        edges = on_axis(panel.edges)
        ax.plot(x, edges["growth_edge_um"].to_numpy(dtype=float), color="black", lw=1.8)
        censored = (edges["growth_edge_status"] == EDGE_CENSORED).to_numpy()
        if censored.any():
            ax.plot(
                x[censored],
                np.full(int(censored.sum()), deep),
                ls="none",
                marker="v",
                ms=3.5,
                color="black",
                clip_on=False,
            )
        for reporter in reporters:
            colour = channel_colour(None, reporter)
            # One line style per background (`_PEAK_STYLES`, in
            # REPORTER_BACKGROUNDS order): the gap's wide and pale under the
            # others' thin ones, so where they agree on the peak all stay visible.
            for value, style in zip(
                map_reporter_values(reporter), _PEAK_STYLES, strict=True
            ):
                col = f"{value}_peak_um"
                if col in edges.columns:
                    ax.plot(x, edges[col].to_numpy(dtype=float), color=colour, **style)
        for item in panel.steady:
            if item["steady_status"] != STEADY_FOUND:
                continue
            x0 = hour_of.get(int(item["steady_first_frame"]), np.nan)
            x1 = hour_of.get(int(item["steady_last_frame"]), np.nan)
            if not (math.isfinite(x0) and math.isfinite(x1)):
                continue
            any_steady = True
            colour = (
                "black"
                if item["measure"] == EDGE_MEASURE
                else channel_colour(None, item["reporter"])
            )
            ax.hlines(item["steady_depth_um"], x0, x1, colors=colour, lw=6, alpha=0.3)
        for f in switches:
            h = hour_of.get(int(f))
            if h is not None and math.isfinite(h):
                ax.axvline(h, color="#555555", lw=1.0)
        _apply_plot_style(ax, title=None)
        ax.set_title(_fit_title(ax, panel.title), fontsize=8, loc="left")
    for ax in flat[n:]:
        ax.set_visible(False)
    flat[0].set_ylim(deep, shallow)  # the opening at the top, as on the maps
    for top in axes[0]:
        if not top.get_visible():
            continue
        for name, first, last in split_spans:
            x0, x1 = hour_of.get(first, np.nan), hour_of.get(last, np.nan)
            if name and math.isfinite(x0) and math.isfinite(x1):
                # Inside the top of the panel (the un-imaged mouth, where no
                # depth is drawn), clear of the left-aligned panel title.
                top.text(
                    (x0 + x1) / 2,
                    0.97,
                    name,
                    ha="center",
                    va="top",
                    fontsize=8,
                    color="#555555",
                    transform=top.get_xaxis_transform(),
                )
    # On the bottom axes, so the foot caption's added room moves it with them.
    for ax in axes[-1]:
        if ax.get_visible():
            ax.set_xlabel("hours", fontsize=9)
    _label_the_axes_block(fig, axes, depth_axis_label(chamber_depth_um), width=width)

    handles = [Line2D([], [], color="black", lw=1.8, label="growth edge")]
    if any(p.members for p in panels):
        handles.append(
            Line2D([], [], color="#8c8c8c", lw=0.7, label="growth edge, each position")
        )
    if any_left_out:
        handles.append(
            Line2D(
                [],
                [],
                color="#c4c4c4",
                lw=0.7,
                ls=":",
                label="left out of the median by the gate",
            )
        )
    for reporter in reporters:
        colour = channel_colour(None, reporter)
        handles += [
            Line2D(
                [],
                [],
                color=colour,
                **style,
                label=f"{reporter} peak (minus the {bg} background)",
            )
            for bg, style in zip(REPORTER_BACKGROUNDS, _PEAK_STYLES, strict=True)
        ]
    if any_steady:
        handles.append(
            Line2D(
                [],
                [],
                color="black",
                lw=6,
                alpha=0.3,
                label="steady-state depth of a split",
            )
        )
    fig.legend(
        handles=handles,
        loc="upper center",
        fontsize=7,
        frameon=False,
        ncol=3,
        bbox_to_anchor=(0.5, 1.0 - (0.45 + title_room) / height),
    )
    fig.suptitle(title, fontsize=_TITLE_PT, y=1.0 - 0.12 / height)
    # One paragraph wrapped to the width, never a line per part.
    footer = "; ".join(part for part in note.split("; ") if part)
    # Through the shared foot caption (room added below the axes, stacked with
    # the exclusion caption), never placed by hand over the x label.
    with active_footnote(_wrap(footer, width - 0.2, 8.0) if footer else None):
        _save_figure_atomic(fig, out_path, dpi=PLOT_DPI)
    plt.close(fig)
    return True


def _edge_panel_title(key: str, title: str, n_edge: int, n_peaks: set[int]) -> str:
    """A group panel's title on the edges figure: the map title (``"<level>  (median
    of N)"``, N the growth edge's positions) unless the reporter peaks rest on a
    different number, when it names both: a reporter-only exclusion
    leaves the peaks and not the growth edge, and one count above lines drawn from
    two was wrong for half of them.

    Args:
        key: The panel's level label.
        title: The growth panel's title from `depth_time_panels`.
        n_edge: Positions the growth edge is the median of.
        n_peaks: Positions each reporter value's peaks are the median of.
    """
    if not n_peaks or n_peaks == {n_edge}:
        return title
    lo, hi = min(n_peaks), max(n_peaks)
    peaks = f"{lo}" if lo == hi else f"{lo}-{hi}"
    return f"{key}  (growth edge: median of {n_edge}; peaks: median of {peaks})"


def _write_depth_time_edges(
    table: pd.DataFrame,
    *,
    out: Path,
    suffix: str,
    frames: np.ndarray,
    hours: np.ndarray,
    pooled: bool,
    axis: GroupAxis | None,
    cm_map: Mapping[int, Any],
    reporters: tuple[str, ...],
    steady: Mapping[str, Any],
    split_spans: list[tuple[str, int, int]],
    switches: list[int],
    chamber_depth_um: float,
    gate: ReplicateGate,
    left_out: tuple[tuple[str, str], ...],
    reporter_excluded: Mapping[int, str] | None = None,
    palette: Mapping[str, str] | None = None,
) -> list[str]:
    """Write the depth-time edge tables and figures; return their names.

    Each panel of `depth_time_panels` is summarised per frame by its growth edge
    (`growth_edge_depth`) and, in expression mode, each reporter value's peak depth
    (`reporter_peak_depth`). A group's edge is read on its median map. It is not a
    median of its positions' edges.

    Per split, the steady-state depth is the median over the steady frames data_quality
    recorded for that panel (`steady_state_depth`). A position of a grouped experiment
    takes its group's steady frames. Without a record the rows say "not assessed".

    A position in *reporter_excluded* is out of every group's peaks, and its own rows
    keep theirs, flagged ``reporter_excluded``. In the per-frame table the flag is about
    the peaks only; the steady-state table flags only the peak rows.
    A group whose peaks rest on fewer positions than its growth edge gives both counts
    in its title.
    """
    if MAP_GROWTH + "_median" not in table.columns:
        return []
    reporter_out = set(reporter_excluded or {})
    hour_of = {
        int(f): float(h) for f, h in zip(frames.tolist(), hours.tolist(), strict=True)
    }
    split_of = table.groupby("frame")["split"].first()
    token_spans = [
        (str(token), int(part["frame"].min()), int(part["frame"].max()))
        for token, part in table.groupby("split", sort=False)
    ]
    has_flag = "left_out" in table.columns
    reporters = tuple(
        r
        for r in reporters
        if all(f"{v}_median" in table.columns for v in map_reporter_values(r))
    )
    # Each reporter value's peak, and each promoter activity's: the
    # activity peaks go in the two tables only; the figure draws the two
    # concentration peaks per reporter, which its two line styles key.
    reporter_values = [
        v
        for r in reporters
        for v in (*map_reporter_values(r), *map_activity_values(r))
        if f"{v}_median" in table.columns
    ]
    reporter_of = {
        v: r
        for r in reporters
        for v in (*map_reporter_values(r), *map_activity_values(r))
    }
    values = [MAP_GROWTH, *reporter_values]
    # The panel keys `depth_time_panels` gives, and data_quality recorded under.
    level_of_label = {level_text(lv, axis): lv for lv in set(cm_map.values())}
    empty = pd.DataFrame(columns=["frame", "depth_bin_center_um", "value"])

    def flags(channel: str, position: int, frame: pd.Series) -> np.ndarray:
        if not has_flag:
            return np.zeros(len(frame), dtype=bool)
        mine = table[(table["channel"] == channel) & (table["position"] == position)]
        by_frame = mine.groupby("frame")["left_out"].any()
        return frame.map(by_frame).fillna(False).to_numpy(dtype=bool)

    def steady_rows(
        channel: str,
        edges: pd.DataFrame,
        key: str | None,
        base: Mapping[str, Any],
    ) -> list[dict[str, Any]]:
        rows = []
        for value in values:
            depth_col, status_col, measure = (
                ("growth_edge_um", "growth_edge_status", EDGE_MEASURE)
                if value == MAP_GROWTH
                else (f"{value}_peak_um", f"{value}_peak_status", f"{value}_peak")
            )
            recorded = steady.get(channel, {}).get(value, {}) if key else {}
            intervals = recorded.get(key) if isinstance(recorded, Mapping) else None
            for token, first, last in token_spans:
                in_split = edges[(edges["frame"] >= first) & (edges["frame"] <= last)]
                rows.append(
                    {
                        **base,
                        "split": token,
                        "measure": measure,
                        "reporter": reporter_of.get(value, ""),
                        **steady_state_depth(
                            edges,
                            intervals,
                            first,
                            last,
                            depth_column=depth_col,
                            status_column=status_col,
                        ),
                        "left_out": bool(in_split["left_out"].any())
                        if "left_out" in in_split.columns
                        else False,
                        REPORTER_FLAG_COLUMN: bool(
                            value not in NOT_REPORTER_VALUES
                            and base.get("row_kind") == "position"
                            and base.get("position") in reporter_out
                        ),
                    }
                )
        return rows

    per_frame: list[pd.DataFrame] = []
    steady_out: list[dict[str, Any]] = []
    names: list[str] = []
    for channel in sorted(pd.unique(table["channel"]), key=str):
        ch = str(channel)
        by_position = {
            v: {
                key: rows
                for key, _t, rows in depth_time_panels(
                    table, v, dict(cm_map), pooled=True, channel=ch, axis=axis
                )
            }
            for v in values
        }
        members: dict[Any, list[tuple[int, pd.DataFrame]]] = {}
        panels: list[_EdgePanel] = []
        for key, growth_rows in by_position[MAP_GROWTH].items():
            position = _parse_position_index(key)
            if position is None:  # a panel key is always PosNN; never guessed
                continue
            edges = _edge_columns(
                growth_rows,
                {v: by_position[v].get(key, empty) for v in reporter_values},
            )
            edges["left_out"] = flags(ch, position, edges["frame"])
            # The row's reporter peaks are its own, kept; no group used them.
            edges[REPORTER_FLAG_COLUMN] = bool(reporters) and position in reporter_out
            level = cm_map.get(position)
            group_key = None if pooled or level is None else level_text(level, axis)
            base = {
                "channel": ch,
                "row_kind": "position",
                "position": position,
                "level": level,
                "panel": key,
            }
            per_frame.append(edges.assign(**base))
            interval_key = key if pooled else group_key
            rows = steady_rows(
                ch,
                edges,
                interval_key,
                {
                    **base,
                    "steady_frames_from": "position" if pooled else "group",
                },
            )
            steady_out += rows
            if pooled:
                shown = (gate.labels or {}).get(position) or key
                panels.append(_EdgePanel(shown, edges, [], rows))
            elif group_key is not None:
                members.setdefault(group_key, []).append((position, edges))
        if not pooled:
            by_group = {
                v: {
                    key: (title, rows)
                    for key, title, rows in depth_time_panels(
                        table, v, dict(cm_map), pooled=False, channel=ch, axis=axis
                    )
                }
                for v in values
            }
            edge_counts = panel_position_counts(
                table, MAP_GROWTH, dict(cm_map), channel=ch, axis=axis
            )
            peak_counts = {
                v: panel_position_counts(table, v, dict(cm_map), channel=ch, axis=axis)
                for v in reporter_values
            }
            for key, (title, growth_rows) in by_group[MAP_GROWTH].items():
                title = _edge_panel_title(
                    key,
                    title,
                    edge_counts.get(key, 0),
                    {counts.get(key, 0) for counts in peak_counts.values()},
                )
                edges = _edge_columns(
                    growth_rows,
                    {v: by_group[v].get(key, ("", empty))[1] for v in reporter_values},
                )
                edges["left_out"] = False
                edges[REPORTER_FLAG_COLUMN] = False
                base = {
                    "channel": ch,
                    "row_kind": "group_median",
                    "position": np.nan,
                    "level": level_of_label.get(key),
                    "panel": key,
                }
                per_frame.append(edges.assign(**base))
                rows = steady_rows(
                    ch, edges, key, {**base, "steady_frames_from": "group"}
                )
                steady_out += rows
                panels.append(_EdgePanel(title, edges, members.get(key, []), rows))
        name = f"{EDGES_TABLE_STEM}_{ch}{suffix}.png"
        note_parts = [EDGES_NOTE.format(band=MOUTH_BAND_UM)]
        if reporters:
            note_parts += ["peak: brightest bin", BLEED_THROUGH_NOTE]
        # The steady-state bar is keyed in the legend; without a record, say so.
        if not steady:
            note_parts.append("steady state: not assessed")
        draw = partial(
            _draw_edges_figure,
            panels,
            hour_of=hour_of,
            split_spans=split_spans,
            switches=switches,
            reporters=reporters,
            chamber_depth_um=chamber_depth_um,
            grid=pooled,
            title="Growth edge"
            + (" and reporter peak depths" if reporters else "")
            + " over time"
            + ("" if pooled else f", by {axis_label(axis)}")
            + f" ({_whose_cells(table, ch, palette)})",
            note="; ".join(note_parts),
            out_path=out / name,
        )
        if pooled:
            drawn = draw()
        else:
            # A group median is a level statistic: name what the gate left out,
            # and the reporter-only exclusions when the figure draws peaks.
            with (
                active_exclusions(gate, left_out),
                active_reporter_exclusions(
                    reporter_excluded if reporters else None, gate.labels
                ),
            ):
                drawn = draw()
        if drawn:
            names.append(name)

    if not per_frame:
        return names
    edges_table = pd.concat(per_frame, ignore_index=True)
    edges_table["split"] = edges_table["frame"].map(split_of).fillna("")
    edges_table["hours"] = edges_table["frame"].map(hour_of)
    lead = [
        "channel",
        "row_kind",
        "position",
        "level",
        "panel",
        "split",
        "frame",
        "hours",
        "left_out",
        REPORTER_FLAG_COLUMN,
    ]
    edges_table = edges_table[lead + [c for c in edges_table.columns if c not in lead]]
    # A group-median row has no position: a nullable integer, never 1.0.
    edges_table["position"] = edges_table["position"].astype("Int64")
    table_name = f"{EDGES_TABLE_STEM}{suffix}.csv"
    save_csv_atomic(
        out / table_name,
        name_axis_columns(sort_for_output(edges_table), axis),
        index=False,
    )
    steady_table = pd.DataFrame(steady_out)
    steady_table["position"] = steady_table["position"].astype("Int64")
    for col in ("steady_first_frame", "steady_last_frame"):
        steady_table[col] = steady_table[col].astype("Int64")
    steady_name = f"{EDGES_STEADY_STEM}{suffix}.csv"
    save_csv_atomic(
        out / steady_name,
        name_axis_columns(sort_for_output(steady_table), axis),
        index=False,
    )
    return [table_name, steady_name, *names]


def _write_depth_time_maps(
    table: pd.DataFrame,
    *,
    out: Path,
    suffix: str,
    source_dir: Path,
    config: Mapping[str, Any],
    axis: GroupAxis | None,
    cm_map: Mapping[int, Any],
    reporters: tuple[str, ...],
    chamber_depth_um: float,
    split_spans: list[tuple[str, int, int]],
    gate: ReplicateGate,
    left_out: tuple[tuple[str, str], ...],
    reporter_excluded: Mapping[int, str] | None = None,
    span_frames: Mapping[tuple[int, str], set[int]] | None = None,
    failed_reads: Sequence[tuple[int, str]] = (),
    palette: Mapping[str, str] | None = None,
) -> list[str]:
    """Write the whole-movie depth x time table and figures; returns their names.

    *span_frames*: ``{(position, tracked channel): frames}`` a whole-movie
    tracking holds, for each panel's gap labels beside the declared splits'
    frames (`_panel_spans`, `_draw_depth_time_figure`). *failed_reads*:
    ``(position, split token)`` whose tables could not be read; that split's
    declared frames (every frame, unsplit) read `GAP_READ_FAILED` on the
    position's panel. *palette* (`channel_color_map`) names a
    mixed plate's (channel, cell type) group in the titles (`_whose_cells`).

    ``depth_time_map<suffix>.csv`` holds every position's bins (left-out rows
    flagged, never dropped). One figure per (channel, value): the growth rate,
    and in expression mode each reporter minus each background and its promoter
    activity against each background. Grouped: one
    column of panels, each the median of its group's positions over the
    replicate gate. Ungrouped (pooled): a grid of every position, sorted by
    number. Then the edge tables and figures (`_write_depth_time_edges`).
    """
    if table.empty:
        return []
    _clear_stale_outputs(out, _MAP_OUTPUT_GLOBS)
    names: list[str] = []
    table_name = f"{MAP_TABLE_STEM}{suffix}.csv"
    save_csv_atomic(
        out / table_name,
        sort_for_output(
            table.sort_values(["position", "channel", "frame", "depth_bin_center_um"])
        ),
        index=False,
    )
    names.append(table_name)

    frames, hours = _frame_hours_axis(table, source_dir, config)
    declared_ranges = {
        sanitize_split_label(n): set(range(first, last + 1))
        for n, first, last in _resolve_split_ranges(config)
    }
    failed_frames: dict[int, set[int]] = {}
    for pos, token in failed_reads:
        failed_frames.setdefault(int(pos), set()).update(
            declared_ranges.get(sanitize_split_label(token), set(frames.tolist()))
        )
    timeline = condition_timeline(config)
    switches = sorted({f for _n, f in timeline})
    if not switches:
        switches = [s for _n, s, _e in split_spans if s > int(frames[0])]
    pooled = axis is None or axis.name == POOLED_AXIS.name
    steady = _current_panel_keys(
        recorded_steady_state(
            source_dir,
            test=out.is_relative_to(
                source_dir / ANALYSIS_DIR_NAME / VERIFICATIONS_DIR_NAME
            ),
        ),
        cm_map.values(),
        axis,
        pooled=pooled,
    )
    # (value, colour-bar label, colour map, from zero, centred on zero, footer)
    values: list[tuple[str, str, str, bool, bool, str | tuple[str, ...]]] = [
        (MAP_GROWTH, "Per-window growth rate (h⁻¹)", "viridis", True, False, ""),
    ]
    for reporter in reporters:
        values += [
            (
                map_reporter_value(reporter, bg),
                f"{reporter} minus the {bg} background (a.u.)",
                "magma",
                False,
                False,
                f"{STORED_SIGNAL_NOTE}; {BLEED_THROUGH_NOTE}",
            )
            for bg in REPORTER_BACKGROUNDS
            if f"{map_reporter_value(reporter, bg)}_median" in table.columns
        ]
        # Promoter activity: what the cells make, not what they
        # hold; it can be negative, so a diverging scale centred on zero.
        activity_note = (ACTIVITY_NOTE, MATURATION_NOTE, BLEED_THROUGH_NOTE)
        values += [
            (
                map_activity_value(reporter, bg),
                f"{reporter} promoter activity, minus the {bg} background (counts h⁻¹)",
                "RdBu_r",
                False,
                True,
                activity_note,
            )
            for bg in REPORTER_BACKGROUNDS
            if f"{map_activity_value(reporter, bg)}_median" in table.columns
        ]
    for channel in sorted(pd.unique(table["channel"]), key=str):
        for value, value_label, cmap, from_zero, centre_zero, note in values:
            col = f"{value}_median"
            if col not in table.columns:
                continue
            built = depth_time_panels(
                table,
                value,
                dict(cm_map),
                pooled=pooled,
                channel=str(channel),
                axis=axis,
                labels=gate.labels,
            )
            panels = [(title, rows) for _key, title, rows in built]
            # The steady-state intervals data_quality recorded for these panels,
            # looked up by the same keys `depth_time_panels` gave them.
            recorded = steady.get(str(channel), {}).get(value, {})
            intervals = {
                title: recorded[key] for key, title, _rows in built if key in recorded
            }
            name = f"{MAP_TABLE_STEM}_{channel}_{value}{suffix}.png"
            gap_frames = _panel_gap_frames(
                table,
                str(channel),
                built,
                cm_map,
                axis,
                pooled=pooled,
                value=value,
                failed=failed_frames,
            )
            # A member's split the gate left out is not what the median rests
            # on: its frames read their gap word, never blank.
            gated_only = _panel_gated_only_frames(
                table,
                str(channel),
                built,
                cm_map,
                axis,
                pooled=pooled,
                value=value,
            )
            tracked_frames = {
                title: frames - gated_only.get(title, set())
                for title, frames in _panel_tracked_frames(
                    table,
                    str(channel),
                    built,
                    cm_map,
                    axis,
                    pooled=pooled,
                    value=value,
                ).items()
            }
            draw = partial(
                _draw_depth_time_figure,
                panels,
                frames=frames,
                hours=hours,
                split_spans=split_spans,
                switches=switches,
                timeline_named=bool(timeline),
                value_label=value_label,
                cmap=cmap,
                from_zero=from_zero,
                chamber_depth_um=chamber_depth_um,
                # "<what> over chamber depth and time, by <factor> (cells tracked
                # in <channel>)": the value leads, never lower-cased (a reporter's
                # name is a proper name), the tracked channel says whose cells.
                title=f"{value_label.split(' (')[0]} over chamber depth and time"
                + ("" if pooled else f", by {axis_label(axis)}")
                + f" ({_whose_cells(table, channel, palette)})",
                note=note,
                grid=pooled,
                out_path=out / name,
                tracked_frames=tracked_frames,
                intervals=intervals or None,
                centre_zero=centre_zero,
                span_frames=_panel_spans(
                    table,
                    str(channel),
                    built,
                    span_frames or {},
                    cm_map,
                    axis,
                    pooled=pooled,
                    value=value,
                ),
                declared_frames={
                    f
                    for _n, first, last in _resolve_split_ranges(config)
                    for f in range(first, last + 1)
                },
                gap_frames=gap_frames,
            )
            if pooled:
                drawn = draw()
            else:
                # A group median is a level statistic: its figure names what the
                # replicate gate left out, with the reason, and a
                # reporter value's figure the reporter-only exclusions.
                with (
                    active_exclusions(gate, left_out),
                    active_reporter_exclusions(
                        reporter_excluded if value not in NOT_REPORTER_VALUES else None,
                        gate.labels,
                    ),
                ):
                    drawn = draw()
            if drawn:
                names.append(name)
    # Where each panel changes: the growth edge and the reporter peaks, per
    # frame, and each split's steady-state depth.
    names += _write_depth_time_edges(
        table,
        out=out,
        suffix=suffix,
        frames=frames,
        hours=hours,
        pooled=pooled,
        axis=axis,
        cm_map=cm_map,
        reporters=reporters,
        steady=steady,
        split_spans=split_spans,
        switches=switches,
        chamber_depth_um=chamber_depth_um,
        gate=gate,
        left_out=left_out,
        reporter_excluded=reporter_excluded,
        palette=palette,
    )
    return names


# ---------------------------------------------------------------------------
# Cm map
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Config resolution
# ---------------------------------------------------------------------------


def _resolve_bin_um(config: Mapping[str, Any]) -> float:
    """Depth bin size (µm) — ``is None`` fallback so a legitimate value survives."""
    raw = _section(config, "growth_depth_analysis").get("depth_bin_microns")
    return float(raw if raw is not None else _DEFAULT_DEPTH_BIN_UM)


@dataclass(frozen=True)
class _DepthScope:
    """The one effective scope ``run()`` and ``verify_*`` both work from."""

    tracking_root: Path | None
    positions: list[tuple[int, Path]]
    channels: tuple[str, ...]
    split_order: list[str]
    #: Tracking folders of splits ``splits.split_ranges`` no longer declares, and
    #: the pre-split root once splits are declared: named, not analysed.
    stale_split_folders: tuple[str, ...] = ()


def _cell_props_refusal(config: Mapping[str, Any], scope: _DepthScope) -> str | None:
    """The refusal of a lineage table built without its cell properties, over
    the tables a run reads; shared with the verifier."""
    pos_dirs = [d for _p, d in scope.positions]
    # A stale split cut is among them, to be named.
    handles = [
        lin
        for pos_dir in pos_dirs
        for token in scope.split_order
        for ch in scope.channels
        if (lin := split_lineage(pos_dir, ch, token, unfinished=True)) is not None
    ]
    return skipped_cell_props_refusal(
        lin.updated_csv  # the refusal reads lineage's own table beside it first
        for lin in handles
    ) or stale_cut_refusal(config, handles)


def _resolve_scope_channels(config: Mapping[str, Any]) -> tuple[str, ...]:
    """The strain channels this run reads depth profiles for.

    Delegates to ``growth_channels`` — this used to keep its own copy of the
    resolution, and that copy carried the defect the shared door exists to close:
    it intersected ``channels.selected`` with the fluorophore pair and so returned
    the PAIR for a Phase-only experiment, whose one strain channel is Phase. A
    second door means the widening has to be remembered twice.
    """
    return growth_channels(config)


def _resolve_jobs(config: Mapping[str, Any], *, test: bool = False) -> _DepthScope:
    """Shared run/verify scope resolver ([INV-11]).

    Resolves ONE effective requested scope from config — the configured
    positions, the strain channels, and the selected splits — and applies the
    test-mode reduction AFTER selection, so ``--test`` narrows what was asked
    for rather than whatever happens to sort first on disk.

    This used to discover every on-disk position and pass
    ``selected_splits=None, positions=None`` plus a fixed channel pair, so a
    narrowed ``positions.selected`` still pulled excluded positions into the
    aggregate, failed the metadata coverage check on a position the run was
    never asked about, and overwrote every split's summary when one was selected.

    Splits come from ``growth_analysis.selected_splits``: this runner has no
    split key of its own, and that is the selection under which the
    ``_updated.csv`` tables it reads were produced — the same section it already
    takes ``pixel_size_um`` from.
    """
    source_dir = Path(source_directory(config) or ".")
    tracking_root = _resolve_tracking_root(source_dir)
    channels = _resolve_scope_channels(config)

    requested = _resolve_positions_int(config)
    positions = (
        list(
            _discover_tracking_positions(
                tracking_root, requested or None, config=config
            )
        )
        if tracking_root is not None
        else []
    )
    if test:
        positions = positions[:_TEST_MAX_POSITIONS]

    selected_splits = (
        normalize_selected_splits(
            _section(config, "growth_analysis").get("selected_splits"),
            key="growth_analysis.selected_splits",
        )
        or None
    )
    # Without a selection, the folders of splits splits.split_ranges does not
    # declare are stale, and the root is never a fallback once splits are
    # declared.
    split_order, stale = analysis_split_run_order(
        tracking_root,
        declared=[name for name, _s, _e in _resolve_split_ranges(config)],
        selected_splits=selected_splits,
        positions=[p for p, _d in positions] or None,
        channels=channels,
        excludes=CHANNEL_SPLIT_EXCLUDES,
    )
    return _DepthScope(tracking_root, positions, channels, split_order, tuple(stale))


class _RunInputs(NamedTuple):
    """What one run analyses, resolved once for every split: for `run`, its
    preview and the verifier alike ([INV-11])."""

    scope: _DepthScope
    analysis_scopes: list[str]
    #: ``{distance µm: partner-fraction cut}`` of the interface scopes.
    threshold: Mapping[float, float]
    axis: GroupAxis | None
    levels: Mapping[int, Any]
    identity: Mapping[str, Any] | None
    palette: dict[str, str]
    gate: ReplicateGate
    #: Everything that changes a depth number (`_measurement_params`).
    measurement: dict[str, Any]
    source_dir: Path


class _SplitRecord(NamedTuple):
    """One (scope, split) directory and what its ``_job.json`` must match."""

    output_dir: Path
    inputs: list[Path]
    params: dict[str, Any]


class _SplitJob(NamedTuple):
    """One split: what the gate says of it, and its records by scope."""

    sparse: SparseChannelPairs
    records: dict[str, _SplitRecord]
    #: False when no analysed position holds a rate table for the split.
    has_tables: bool


def _run_inputs(
    config: Mapping[str, Any],
    source_dir: Path,
    scope: _DepthScope,
    axis: GroupAxis | None,
    levels: Mapping[int, Any],
    orientations: dict[int, ChamberAnchor],
    gate: ReplicateGate,
) -> _RunInputs:
    analysis_dir = source_dir / ANALYSIS_DIR_NAME
    analysis_scopes = scopes_available(analysis_dir)
    identity, _source = member_cell_identity(source_dir, dict(config), analysis_dir)
    return _RunInputs(
        scope=scope,
        analysis_scopes=analysis_scopes,
        # One cut per interface distance, from the one resolver.
        threshold=interface_thresholds(
            config,
            sorted(
                {
                    interface_distance(s)
                    for s in analysis_scopes
                    if is_interface_scope(s)
                }
            ),
        ),
        axis=axis,
        levels=levels,
        identity=identity,
        palette=channel_color_map(
            resolve_expt_config(config, source_dir, "growth_depth_analysis")
        ),
        gate=gate,
        measurement=_measurement_params(
            pixel_size_um=_resolve_pixel_size_um(config),
            bin_um=_resolve_bin_um(config),
            chamber_depth_um=_chamber_depth_um(config),
            channels=scope.channels,
            positions=scope.positions,
            orientations=orientations,
            gate=gate,
            clock=clock_record(source_dir, config, [p for p, _d in scope.positions]),
        ),
        source_dir=source_dir,
    )


def _split_job(
    config: Mapping[str, Any], run_inputs: _RunInputs, split_token: str, *, test: bool
) -> _SplitJob:
    """One split's gate verdict and the record each scope must match: the files it
    reads, and what its positions, levels, looks and gate RESOLVE to.

    The resolved values, never the files they come from: the sample sheet, the
    config and ``growth_data.csv`` describe every split, and a change to another
    split's must not redo this one.
    """
    scope, source_dir = run_inputs.scope, run_inputs.source_dir
    # From growth_analysis's whole-chamber count (it serves every scope). The
    # PRODUCTION table in test mode too: the inputs here are the production
    # lineage tables, and a test-mode growth_data.csv covers growth_analysis's own
    # test positions, not necessarily these.
    sparse = sparse_channel_pairs(
        source_dir / ANALYSIS_DIR_NAME, split_token, run_inputs.gate
    )
    handles = split_rate_tables(scope.positions, scope.channels, split_token)
    view = {
        "output_definition": _OUTPUT_DEFINITION,
        **split_view_params(
            config,
            entries=scope.positions,
            channels=scope.channels,
            handles=handles,
            sparse=sparse,
            gate=run_inputs.gate,
            axis=run_inputs.axis,
            levels=run_inputs.levels,
            identity=run_inputs.identity,
            palette=run_inputs.palette,
        ),
    }
    numbers = [pos for pos, _dir in scope.positions]
    records = {
        analysis_scope: _SplitRecord(
            split_output_dir(
                _scope_base_out(source_dir, analysis_scope, test=test), split_token
            ),
            # The tables this split reads, and the proximity tables that
            # cut an interface scope's cells.
            split_input_files(
                scope.positions,
                scope.channels,
                split_token,
                proximity=is_interface_scope(analysis_scope),
            ),
            {
                # What the split's positions resolve to; the measurement's own keys
                # (its ``positions`` and ``channels`` among them) win.
                _VIEW: view,
                **_scope_params(
                    run_inputs.measurement,
                    analysis_scope,
                    run_inputs.threshold,
                    source_dir,
                    numbers,
                ),
            },
        )
        for analysis_scope in run_inputs.analysis_scopes
    }
    return _SplitJob(sparse, records, bool(handles))


def _split_decision(job: _SplitJob, *, force: bool) -> ResumeDecision:
    """May this split's tables and figures be kept? Only when every scope's record
    is current: one pass over the positions fills every scope. A scope with
    nothing to write in the split leaves no record, so that split is redone every
    time. The one decision `run` and `preview_resume` take; the verifier asks the
    same of each scope's record."""
    for analysis_scope, record in job.records.items():
        decision = split_record_decision(
            record.output_dir, record.inputs, record.params, force=force
        )
        if not decision.complete:
            return (
                decision
                if analysis_scope == WHOLE_CHAMBER
                else ResumeDecision(False, f"{analysis_scope}: {decision.reason}")
            )
    return ResumeDecision(True, "complete")


def _maps_view(
    config: Mapping[str, Any],
    run_inputs: _RunInputs,
    jobs: Mapping[str, _SplitJob],
    *,
    test: bool,
) -> str:
    """The hash of what the whole-movie maps and their edges resolve to beside
    their tables and `_measurement_params`: every split's view, the
    reporters, the declared splits and medium changes they mark, the frames
    tracked, and the steady intervals data_quality recorded, by value. Empty when
    it cannot be hashed, which never matches."""
    scope = run_inputs.scope
    return fingerprint_params(
        {
            "splits": {
                token: job.records[WHOLE_CHAMBER].params[_VIEW]
                for token, job in jobs.items()
            },
            "reporters": list(reporter_channels(config)),
            "reporter_excluded": sorted(reporter_exclusions(config).items()),
            "split_ranges": [list(r) for r in _resolve_split_ranges(config)],
            "timeline": [list(t) for t in condition_timeline(config)],
            "tracked": sorted(
                [pos, ch, min(frames), max(frames), len(frames)]
                for (pos, ch), frames in _whole_movie_spans(
                    scope.positions, scope.channels
                ).items()
            ),
            "steady_state": recorded_steady_state(run_inputs.source_dir, test=test),
        }
    )


def _maps_decision(
    base_out: Path,
    inputs: Sequence[Path],
    measurement: Mapping[str, Any],
    view: str,
    *,
    force: bool,
) -> ResumeDecision:
    """May the whole-movie maps be kept? Asked only when every split
    is: they are drawn from all of them. Their record is the whole chamber's
    run-level one."""
    decision = job_is_complete(
        base_out,
        inputs=inputs,
        params=measurement,
        check_inputs=True,
        owns_dir=False,
        name=RUN_RECORD_NAME,
        require_params=True,
        force=force,
    )
    if not decision.complete:
        return decision
    record = read_job_manifest(base_out, RUN_RECORD_NAME) or {}
    if not view or record.get(_MAPS_VIEW) != view:
        return ResumeDecision(False, "what the maps show changed")
    written = record.get("maps_written")
    gone = [
        str(name)
        for name in (written if isinstance(written, list) else [])
        if not (base_out / str(name)).is_file()
    ]
    if gone:
        return ResumeDecision(
            False, f"{len(gone)} recorded output(s) missing (e.g. {gone[0]})"
        )
    return decision


# ---------------------------------------------------------------------------
# Runner entry point
# ---------------------------------------------------------------------------


def run(
    config: Mapping[str, Any],
    *,
    test: bool = False,
    progress_callback: ProgressCallback | None = None,
) -> StageResult:
    """Compute chamber-depth growth correlations + profiles from lineage tables.

    A split whose records match what it would be computed from now keeps its files, and `details["splits_reused"]` names it. The depth x time maps and
    their edges are drawn from every split, so any changed split draws them again.
    ``--force`` and test mode keep nothing.

    Without `growth_analysis.selected_splits`, a lineage folder of an undeclared
    split, and the unsplit root once splits are declared, are named in
    `details["stale_split_folders"]`, not analysed.

    Args:
        config: The experiment config: the position, channel and split selections,
            crop/stab rectangles, `growth_depth_analysis.depth_bin_microns`,
            `chamber.chamber_depth_microns`, pixel size and the replicate gate.
        test: Test mode (`--test`): the first `_TEST_MAX_POSITIONS` selected positions,
            under `Growth_rates_analysis/Verifications/<scope>/depth_analysis/`. The
            sparse gate reads the real `growth_data.csv`.
        progress_callback: Called with each progress message (one string) on the driver;
            `None` sends them to the log at INFO instead.
    """
    src_str = source_directory(config)
    if not src_str:
        return StageResult(
            "growth_depth_analysis", 1, "source_directory not set in config"
        )
    source_dir = Path(src_str)

    bin_um = _resolve_bin_um(config)
    if bin_um <= 0:
        return StageResult(
            "growth_depth_analysis",
            1,
            f"depth_bin_microns must be positive (got {bin_um}).",
        )
    chamber_depth_um = _chamber_depth_um(config)
    pixel_size_um = _resolve_pixel_size_um(config)

    # One tree per analysis scope growth_analysis wrote; the
    # whole chamber's is `base_out`, the one the run is reported against.
    scopes = scopes_available(source_dir / ANALYSIS_DIR_NAME)
    # The third element is each position's channel kept whole,
    # resolved per position in the worker (`resolve_unselected`).
    interface = tuple(
        (
            s,
            interface_distance(s),
            unselected_by_position(source_dir / ANALYSIS_DIR_NAME, s),
        )
        for s in scopes
        if is_interface_scope(s)
    )
    base_outs = {s: _scope_base_out(source_dir, s, test=test) for s in scopes}
    base_out = base_outs[WHOLE_CHAMBER]

    # [INV-11] One scope for run and verify: configured positions + channels +
    # selected splits, test reduction applied after selection.
    try:
        scope = _resolve_jobs(config, test=test)
        frame_interval_min(config)  # refused here, before the clock reads it
    except ValueError as exc:
        return StageResult("growth_depth_analysis", 1, str(exc))
    tracking_root = scope.tracking_root
    if tracking_root is None:
        return StageResult(
            "growth_depth_analysis",
            1,
            "No tracking output found. Run tracking + lineage first.",
        )
    stale_folders = list(scope.stale_split_folders)
    stale_note = stale_split_note(stale_folders)
    if stale_note:
        _emit(progress_callback, stale_note.strip())
    # No `cm_concentrations.csv` existence gate: that table is DERIVED by this
    # pipeline and its contents are not read here — `build_group_map` resolves the
    # axis from the sample sheet and ignores the file. Gating on it demanded a
    # file the user cannot author meaningfully, two lines before the `cm_map`
    # check below says the same thing truthfully.

    positions = scope.positions
    if not positions:
        return StageResult(
            "growth_depth_analysis",
            1,
            f"No tracking positions found under {tracking_root}.",
        )
    # The profile reads each cell's centroid off the lineage table: one built
    # without its cell properties is refused by name, before anything is
    # written.
    refusal = _cell_props_refusal(config, scope)
    if refusal:
        return StageResult("growth_depth_analysis", 1, refusal)

    # One door for grouped AND pooled: `group_by: "none"`, or a sheet
    # whose only varying column is a blocking factor, is ONE level over every
    # position — not "Metadata.txt is missing", which is what the empty map
    # used to be reported as. The two real errors name themselves.
    try:
        axis, cm_map = group_map_or_pooled(
            source_dir, dict(config), [p for p, _ in positions]
        )
    except (GroupingUnavailable, ValueError, OSError) as exc:
        return StageResult(
            "growth_depth_analysis", 1, f"Cannot resolve the grouping axis: {exc}"
        )
    set_active_axis(axis)  # [INV-22] figures must not name another factor

    # Fail-fast on partial dose metadata, decided at the one door (`level_coverage`,
    # _helpers/factors.py) rather than re-spelled here, the one partial-coverage guard.
    # `positions` is already the set this run will ANALYSE (`_resolve_jobs` narrows to
    # `positions.selected` and then applies the test-mode reduction), which is the set
    # the guard must judge: failing over a position the run never opens is what made
    # this check unusable under --test, and failing over an EXCLUDED one is the same
    # defect wearing config.
    coverage = level_coverage((p for p, _ in positions), cm_map)
    if coverage.status == "partial":
        return StageResult(
            "growth_depth_analysis",
            1,
            coverage_message(coverage, axis),
        )

    orientations = _oriented_positions(config, positions, measure=not test)
    if not orientations:
        return StageResult(
            "growth_depth_analysis",
            1,
            "Could not resolve chamber orientation for any position from the "
            "crop/stabilisation config. Set crop and stabilisation rectangles "
            "(Crop/Stab tab) so the chamber opening side can be derived.",
        )

    _emit(
        progress_callback,
        f"Depth analysis: pixel={pixel_size_um} µm/px, bin={bin_um} µm, "
        f"nominal depth axis={chamber_depth_um} µm, "
        f"{len(orientations)}/{len(positions)} positions oriented",
    )
    # The replicate gate — the sparse threshold and the declared exclusions —
    # through its one resolver.
    try:
        gate = replicate_gate(config)
        # The reporter-only exclusion: read, and refused, here even
        # when there are no reporters, so a bad entry never waits for the mode.
        reporter_out = reporter_exclusions(config)
    except DeclaredExclusionError as exc:
        return StageResult("growth_depth_analysis", 1, str(exc))
    declared_excluded = log_declared_exclusions(gate, "growth_depth_analysis")

    # Split-aware: each timelapse split into its own subfolder (depth_analysis/<split>/),
    # flat for an unsplit experiment. Discovered by `_resolve_jobs` over the
    # positions/channels this run was asked for, and narrowed by the selection.
    split_order = scope.split_order

    all_written: list[str] = []
    key_plots: list[str] = []
    run_inputs = _run_inputs(
        config, source_dir, scope, axis, cm_map, orientations, gate
    )
    color_map, threshold = run_inputs.palette, run_inputs.threshold
    measurement_params, identity = run_inputs.measurement, run_inputs.identity
    # Decided for every split before any is worked on ([INV-21]): the maps are
    # drawn from all of them, so they are kept only when every split is.
    redo_all = test or force_recompute(config)
    jobs = {
        token: _split_job(config, run_inputs, token, test=test) for token in split_order
    }
    decisions = {t: _split_decision(job, force=redo_all) for t, job in jobs.items()}
    for token, decision in decisions.items():
        log_resume_decision(f"depth analysis, {split_log_phrase(token)}", decision)
    splits_reused = [
        split_label_or_none(t) or _UNSPLIT_KEY
        for t, d in decisions.items()
        if d.complete
    ]
    maps_view = _maps_view(config, run_inputs, jobs, test=test)
    map_inputs = _map_input_csvs(positions, scope.channels, split_order)
    maps_kept = len(splits_reused) == len(split_order)
    if maps_kept:
        decision = _maps_decision(
            base_out, map_inputs, measurement_params, maps_view, force=redo_all
        )
        log_resume_decision("depth x time maps", decision)
        maps_kept = decision.complete
    #: {analysis scope: splits this run produced output for} against the ones it
    #: was asked for — the run-level record the verifier needs to tell a DELETED
    #: split directory from a split that legitimately had no lineage data.
    #: One per scope, beside that scope's tree.
    splits_written: dict[str, list[str]] = {s: [] for s in scopes}
    #: {split: positions whose worker raised} — the losses this stage must
    #: NAME rather than quietly leave out of its tables.
    failed_by_split: dict[str, list[int]] = {}
    #: {split: position × channel left out of the per-level figures} and why the
    #: gate could not run where it could not.
    sparse_excluded: dict[str, list[str]] = {}
    sparse_notes: dict[str, str] = {}
    #: {split: position x channel left out ONLY because its prototroph /
    #: auxotroph partner is below the gate}.
    coupled_excluded: dict[str, list[str]] = {}
    #: {split: [{position, channel, scope, reason}]}: an interface scope whose
    #: selected channel had no proximity verdict at that distance (the table
    #: deleted, or re-run with other distances, after growth_analysis).
    skipped_scopes: dict[str, list[dict[str, str]]] = {}
    # The depth x time maps: the growth rate always; each reporter
    # minus each background only in expression mode, and only from tables that
    # carry the reporter columns (refused by name otherwise, never Phase
    # intensity in their place).
    reporters = tuple(reporter_channels(config))
    map_notes: list[str] = []
    if reporters:
        refusal = reporter_table_refusal(
            [d for _p, d in positions], scope.channels, split_order, reporters
        )
        if refusal:
            logger.warning("Depth x time maps: no reporter maps: %s", refusal)
            map_notes.append(f"no reporter maps: {refusal}")
            reporters = ()
    # A position whose reporter readout is declared out leaves every group median
    # of a reporter value (expression, promoter activity, their peaks); its
    # growth stays in, and its rows stay in the table, flagged.
    if not reporters:
        reporter_out = {}
    reporter_excluded = log_reporter_exclusions(reporter_out, "growth_depth_analysis")
    map_parts: list[pd.DataFrame] = []
    map_left_out: set[tuple[str, str]] = set()
    #: (position, split token) reads that failed, for the maps' gap words.
    map_failed: list[tuple[int, str]] = []
    #: (analysis scope, split) folders this run read in full and found nothing to
    #: write into: cleared once the run is known to have data.
    emptied: list[tuple[str, str]] = []
    for split_token in split_order:
        split_label = split_label_or_none(split_token)
        if split_label:
            _emit(progress_callback, f"── depth split '{split_label}' ──")
        # The log names the split as every stage's log does ("the unsplit run",
        # never split 'root'); the details keep the "root" key.
        split_where = f"Depth analysis, {split_log_phrase(split_label)}"
        job, kept = jobs[split_token], decisions[split_token].complete
        # A kept split's tables are read again only for the maps, which are drawn
        # from every split: its own folders stay as they are.
        data: dict[str, Any] = (
            {}
            if kept and maps_kept
            else _gather_split_rows(
                positions,
                cm_map,
                orientations,
                scope.channels,
                pixel_size_um,
                chamber_depth_um,
                bin_um,
                config,
                progress_callback,
                split_token=split_token,
                interface=() if kept else interface,
                threshold=threshold,
                reporters=reporters,
                # Promoter activity's and the speed's time steps come from each
                # position's own clock, read in the worker.
                clock=(source_dir, dict(config)),
            )
        )
        # A per-level figure's group is (channel, cell type): a channel carrying
        # two cell types (a plate mixing orientations) splits.
        data["scopes"] = {
            scope: {
                key: experiment_cell_groups(frame, identity)
                for key, frame in per.items()
            }
            for scope, per in (data.get("scopes") or {}).items()
        }
        split_failed = list(data.get("failed") or [])
        if split_failed:
            label = display_position_list(config, split_failed)
            logger.error(
                "%s: %d position(s) failed to read — %s. Their rows "
                "are absent from this split's tables.",
                split_where,
                len(split_failed),
                label,
            )
            failed_by_split[split_label or _UNSPLIT_KEY] = split_failed
            # The maps name the read on these positions' panels.
            map_failed += [(int(p), split_token) for p in split_failed]
        # What a kept split's interface scopes lacked, from the run that wrote it.
        split_skipped = list(
            (
                read_job_manifest(job.records[WHOLE_CHAMBER].output_dir) or {}
                if kept
                else data
            ).get(_SKIPPED)
            or []
        )
        if split_skipped:
            by_scope: dict[tuple[str, str], list[str]] = {}
            for item in split_skipped:
                by_scope.setdefault((item["scope"], item["reason"]), []).append(
                    f"{item['position']} {item['channel']}"
                )
            for (skipped_scope, reason), where in sorted(by_scope.items()):
                logger.warning(
                    "%s: %s skipped at %s (%s).%s",
                    split_where,
                    skipped_scope,
                    ", ".join(where),
                    reason,
                    " Re-run growth_analysis after proximity, then this stage."
                    if PROXIMITY_CSV_NAME in reason
                    else "",
                )
            skipped_scopes[split_label or _UNSPLIT_KEY] = split_skipped
        # The sparse-channel gate for this split's per-level figures (`_split_job`).
        sparse = job.sparse
        report_coupled(
            logger,
            split_where,
            split_label or _UNSPLIT_KEY,
            sparse.verdict,
            coupled_excluded,
            sparse_notes,
        )
        if sparse.verdict.dropped:
            logger.warning(
                "%s: left %d sparse position/channel(s) out of the "
                "per-level figures (%s): %s",
                split_where,
                len(sparse.verdict.dropped),
                sparse.verdict.reason,
                ", ".join(sparse.verdict.dropped),
            )
            sparse_excluded[split_label or _UNSPLIT_KEY] = list(sparse.verdict.dropped)
        note_sparse(
            logger,
            split_where,
            split_label or _UNSPLIT_KEY,
            sparse.verdict,
            sparse_notes,
        )
        split_maps = data.get("maps")
        if isinstance(split_maps, pd.DataFrame) and not split_maps.empty:
            # A group median is a level statistic: one (channel, cell type) group,
            # like every per-level table here, and each split's own
            # gate decides which rows it may use.
            split_maps = experiment_cell_groups(split_maps, identity)
            split_maps = split_maps.assign(
                split=split_label or "",
                left_out=sparse_row_mask(split_maps, sparse.pairs).to_numpy(),
                **{
                    REPORTER_FLAG_COLUMN: reporter_row_mask(
                        split_maps, reporter_out
                    ).to_numpy()
                },
            )
            map_parts.append(split_maps)
            map_left_out.update(left_out_items(sparse, gate))
        # The speed toward the exit, this split's, its group medians over the same
        # gate as every per-level view here.
        split_speed = data.get("speed")
        if isinstance(split_speed, pd.DataFrame) and not split_speed.empty:
            split_speed = experiment_cell_groups(split_speed, identity)
            split_speed = split_speed.assign(
                left_out=sparse_row_mask(split_speed, sparse.pairs).to_numpy()
            )
        else:
            split_speed = pd.DataFrame()
        for analysis_scope in scopes:
            if kept:
                record = job.records[analysis_scope]
                names = (read_job_manifest(record.output_dir) or {})["outputs"]
                splits_written[analysis_scope].append(split_token)
                prefix = f"{analysis_scope}/" + (
                    f"{split_label}/" if split_label else ""
                )
                all_written += [prefix + f for f in names]
                if analysis_scope == WHOLE_CHAMBER:
                    key_plots += [
                        str(record.output_dir / f) for f in names if f.endswith(".png")
                    ]
                continue
            # Its record goes before the first file it vouches for is replaced: a
            # run killed part-way leaves a split the next run redoes.
            if (data["scopes"].get(analysis_scope) or {}) and not all(
                f.empty for f in data["scopes"][analysis_scope].values()
            ):
                job_manifest_path(job.records[analysis_scope].output_dir).unlink(
                    missing_ok=True
                )
            # Stamped on its figures, naming the channel kept whole as the
            # legends do.
            with active_scope(
                analysis_scope,
                record_dir=source_dir / ANALYSIS_DIR_NAME,
                legend=partial(channel_legend, color_map),
            ):
                written = _write_split_scope(
                    data["scopes"].get(analysis_scope) or {},
                    out=split_output_dir(base_outs[analysis_scope], split_token),
                    # Both halves of the one layout: `_<scope>_<split>`.
                    suffix=scope_file_suffix(analysis_scope)
                    + split_file_suffix(split_token),
                    axis=axis,
                    cm_map=cm_map,
                    color_map=color_map,
                    chamber_depth_um=chamber_depth_um,
                    progress_callback=progress_callback,
                    sparse_pairs=sparse.pairs,
                    declared=gate.excluded,
                    left_out=left_out_items(sparse, gate),
                )
                if (
                    written is None
                    and not test
                    and not split_failed
                    and not any(i["scope"] == analysis_scope for i in split_skipped)
                ):
                    # Read in full and nothing to write: the folder's earlier
                    # outputs answer for other tables, so they go once the run
                    # is known to have data at all (user
                    # 2026-11-30). A lost position or a missing interface
                    # verdict means this run does not know the split; a test
                    # run writes only its own tree.
                    emptied.append((analysis_scope, split_token))
                if (
                    written is None
                    and analysis_scope == WHOLE_CHAMBER
                    and not split_speed.empty
                ):
                    # A split with no depth table drops its speed, written
                    # beside that table only; the run says so
                    # in the stage log.
                    logger.info(
                        "%s: %d exit-speed row(s) from %d "
                        "position(s) not written: the split has no depth table "
                        "to write them beside.",
                        split_where,
                        len(split_speed),
                        split_speed["position"].nunique()
                        if "position" in split_speed.columns
                        else 0,
                    )
                if written is not None and analysis_scope == WHOLE_CHAMBER:
                    written += _write_exit_speed(
                        split_speed,
                        out=split_output_dir(base_outs[analysis_scope], split_token),
                        suffix=scope_file_suffix(analysis_scope)
                        + split_file_suffix(split_token),
                        axis=axis,
                        cm_map=cm_map,
                        palette=color_map,
                        chamber_depth_um=chamber_depth_um,
                        gate=gate,
                        left_out=left_out_items(sparse, gate),
                    )
            if written is None:
                continue
            # The record this run wrote, one per split because `write_job_manifest`
            # records basenames. Without it the verifier would accept an earlier run's
            # files: `_write_split_scope` clears a folder only when it has rows to write
            # (an emptied split is cleared after the loop).
            #
            # Not written when a position's worker failed: the tables are then partial,
            # and a record would say otherwise ([INV-21]).
            out = split_output_dir(base_outs[analysis_scope], split_token)
            if split_failed:
                logger.warning(
                    "%s (%s): no resume record written, because %d "
                    "position(s) failed; these tables are a partial result.",
                    split_where,
                    analysis_scope,
                    len(split_failed),
                )
            else:
                write_job_manifest(
                    out,
                    stage="growth_depth_analysis",
                    job=split_label or ROOT_SPLIT_TOKEN,
                    stamp_code=True,
                    outputs=[out / f for f in written],
                    inputs=job.records[analysis_scope].inputs,
                    params=job.records[analysis_scope].params,
                    extra={
                        "provenance": PROVENANCE_SCOPE,
                        _VIEW: True,
                        **(
                            {PROXIMITY_FINGERPRINTED: True}
                            if is_interface_scope(analysis_scope)
                            # Not known without reading the tables; read back when
                            # the split is kept.
                            else {_SKIPPED: split_skipped}
                        ),
                    },
                )
                splits_written[analysis_scope].append(split_token)
            prefix = f"{analysis_scope}/" + (f"{split_label}/" if split_label else "")
            all_written += [prefix + f for f in written]
            # What a notification carries: the whole chamber's figures only.
            if analysis_scope == WHOLE_CHAMBER:
                key_plots += [str(out / f) for f in written if f.endswith(".png")]

    any_data = any(f.startswith(f"{WHOLE_CHAMBER}/") for f in all_written)

    if not any_data:
        return StageResult(
            "growth_depth_analysis",
            1,
            "No depth data found in lineage CSVs "
            f"(looked under {tracking_root}). Run lineage first." + stale_note,
            {"stale_split_folders": stale_folders},
        )

    # Only now, with data written for some split: a run that found nothing
    # anywhere (a tracking tree not there) clears nothing.
    cleared_outputs: dict[str, list[str]] = {}
    # The same folders in the message's words: "<scope>, the unsplit run".
    cleared_words: dict[str, str] = {}
    splits_emptied: dict[str, list[str]] = {s: [] for s in scopes}
    for analysis_scope, split_token in emptied:
        names = _clear_emptied_split(
            split_output_dir(base_outs[analysis_scope], split_token),
            remove_dir=split_token != ROOT_SPLIT_TOKEN,
        )
        splits_emptied[analysis_scope].append(split_token)
        if names:
            label = split_label_or_none(split_token) or _UNSPLIT_KEY
            cleared_outputs[f"{analysis_scope}/{label}"] = names
            cleared_words[f"{analysis_scope}/{label}"] = (
                f"{analysis_scope}, {_split_words(label)}"
            )
            logger.info(
                "Depth analysis, %s (%s): nothing to write; removed its %d earlier "
                "output(s) and their record.",
                split_log_phrase(split_token),
                analysis_scope,
                len(names),
            )

    maps_written: list[str] = []
    if maps_kept:
        maps_written = [
            str(name)
            for name in (read_job_manifest(base_out, RUN_RECORD_NAME) or {}).get(
                "maps_written"
            )
            or ()
        ]
        all_written += [f"{WHOLE_CHAMBER}/{f}" for f in maps_written]
        key_plots += [str(base_out / f) for f in maps_written if f.endswith(".png")]
    else:
        # As for a split: no record over maps being replaced.
        job_manifest_path(base_out, RUN_RECORD_NAME).unlink(missing_ok=True)
    if map_parts and WHOLE_CHAMBER in scopes:
        map_table = pd.concat(map_parts, ignore_index=True)
        # The bracket shows the split's name as the user typed it (`starvedDrug`), the
        # table keeps the folder token (`starveddrug`) like every other output.
        typed = {
            sanitize_split_label(n): n for n, _s, _e in _resolve_split_ranges(config)
        }
        split_spans = [
            (
                typed.get(str(token), str(token)),
                int(part["frame"].min()),
                int(part["frame"].max()),
            )
            for token, part in map_table.groupby("split", sort=False)
        ]
        with active_scope(WHOLE_CHAMBER):
            maps_written = _write_depth_time_maps(
                map_table,
                out=base_out,
                suffix=scope_file_suffix(WHOLE_CHAMBER),
                source_dir=source_dir,
                config=config,
                axis=axis,
                cm_map=cm_map,
                reporters=reporters,
                chamber_depth_um=chamber_depth_um,
                split_spans=split_spans,
                gate=gate,
                left_out=tuple(sorted(map_left_out)),
                reporter_excluded=reporter_out,
                # The frames each (position, channel) tracked over the whole movie
                # holds, so a gap between two splits reads as in no split
                # on that position's panel only.
                span_frames=_whole_movie_spans(positions, scope.channels),
                failed_reads=tuple(map_failed),
                # A mixed plate's groups are named by cell type and channel
                # in the titles.
                palette=color_map,
            )
        all_written += [f"{WHOLE_CHAMBER}/{f}" for f in maps_written]
        key_plots += [str(base_out / f) for f in maps_written if f.endswith(".png")]

    # The run-level record, written last: which of the requested splits produced
    # output, and which produced nothing. Its absence is what left a deleted
    # split directory indistinguishable from an empty one.
    for analysis_scope in scopes if not maps_kept else ():
        written_here = splits_written[analysis_scope]
        if not written_here and not base_outs[analysis_scope].is_dir():
            continue  # this scope produced nothing at all; nothing to describe
        # The whole chamber's record is also the maps' own: what they
        # were drawn from, so a re-timed export or a re-lineaged position reads
        # stale even where no split record sits beside them.
        maps_here = analysis_scope == WHOLE_CHAMBER
        write_job_manifest(
            base_outs[analysis_scope],
            stage="growth_depth_analysis",
            job="__run__",
            outputs=[],
            inputs=map_inputs if maps_here else [],
            params=measurement_params if maps_here else None,
            extra={
                "provenance": PROVENANCE_SCOPE,
                **({MAPS_FINGERPRINTED: True} if maps_here else {}),
                # Not over a map that lacks a position.
                **({_MAPS_VIEW: maps_view} if maps_here and not map_failed else {}),
                "splits_written": written_here,
                "splits_empty": [t for t in split_order if t not in written_here],
                # Read in full with nothing to write, the folder's earlier
                # outputs removed: verify expects nothing there.
                "splits_emptied": splits_emptied[analysis_scope],
                # The whole-movie maps this run wrote at this root.
                "maps_written": maps_written if analysis_scope == WHOLE_CHAMBER else [],
            },
            name=RUN_RECORD_NAME,
        )

    verification = verify_growth_depth_analysis_outputs(config, test=test)
    msg = (
        f"Depth analysis complete: {len(all_written)} file(s) over "
        f"{len(scopes)} scope(s) ({', '.join(scopes)})."
    )
    if splits_reused:
        msg += (
            f" {len(splits_reused)} of {len(split_order)} split(s) unchanged since "
            "the last run, outputs kept."
        )
    # Report the losses, not just the survivors (per-item counters).
    # A failed read used to look exactly like a position with nothing to
    # contribute: fewer rows, rc=0, and a message counting files.
    if failed_by_split:
        n_failed = sum(len(v) for v in failed_by_split.values())
        detail = "; ".join(
            f"{_split_words(split, capital=True)}: "
            + display_position_list(config, positions_failed)
            for split, positions_failed in sorted(failed_by_split.items())
        )
        msg += (
            f" {n_failed} position-split read(s) FAILED and are missing from the"
            f" tables ({detail})."
        )
    if skipped_scopes:
        names = sorted({i["scope"] for v in skipped_scopes.values() for i in v})
        msg += (
            " Interface scope(s) skipped at some positions for want of an"
            f" interface verdict: {', '.join(names)} (see the log)."
        )
    if declared_excluded:
        msg += (
            " Left out of the per-level figures (declared): "
            + "; ".join(f"{p} ({r})" for p, r in declared_excluded.items())
            + "."
        )
    if reporter_excluded:
        msg += (
            " Reporter readout left out of the per-level reporter maps (declared): "
            + "; ".join(f"{p} ({r})" for p, r in reporter_excluded.items())
            + "."
        )
    if sparse_excluded:
        msg += (
            " Left out of the per-level figures (sparse): "
            + ", ".join(name for names in sparse_excluded.values() for name in names)
            + "."
        )
    if coupled_excluded:
        msg += (
            " Left out of the per-level figures (partner below the gate): "
            + ", ".join(name for names in coupled_excluded.values() for name in names)
            + "."
        )
    if cleared_outputs:
        msg += (
            " Split folder(s) with nothing to write this run, their earlier "
            "outputs removed: "
            + "; ".join(
                f"{cleared_words[where]} ({len(names)} file(s))"
                for where, names in cleared_outputs.items()
            )
            + "."
        )
    msg += stale_note
    scope_gaps = interface_scope_gaps(
        config, source_dir / ANALYSIS_DIR_NAME, [p for p, _d in positions]
    )
    if scope_gaps:
        msg = f"{msg.rstrip('.')}. {scope_gaps}"
    _emit(progress_callback, msg)

    return StageResult(
        "growth_depth_analysis",
        1 if failed_by_split else 0,
        msg,
        {
            "out_dir": str(base_out),
            "depth_bin_microns": bin_um,
            "chamber_depth_microns": chamber_depth_um,
            "pixel_size_um": pixel_size_um,
            "n_positions_oriented": len(orientations),
            # Geometric eligibility is NOT contribution: `n_positions_oriented`
            # counts positions that COULD be profiled, which is what made a failed
            # read invisible in the report.
            "failed_positions_by_split": failed_by_split,
            "sparse_excluded": sparse_excluded,
            # What the partner's count left out: always present, so a
            # report from before the coupled gate is recognisable by its absence.
            "coupled_excluded": coupled_excluded,
            "sparse_gate_notes": sparse_notes,
            # Interface scopes skipped for want of a proximity verdict.
            "skipped_scopes": skipped_scopes,
            # The user's declared exclusions, with their reasons.
            "declared_excluded": declared_excluded,
            # Positions whose REPORTER readout the per-level reporter maps leave
            # out, with the reasons; their growth stays in.
            "reporter_excluded": reporter_excluded,
            # Tracking folders of undeclared splits, and the pre-split root once
            # splits are declared: named, not analysed.
            "stale_split_folders": stale_folders,
            # {"<scope>/<split>": names}: the split folders this run read in full
            # and found nothing to write into, and what of theirs it removed;
            # always present.
            "cleared_split_outputs": cleared_outputs,
            # The whole-movie depth x time maps, and why any were not drawn.
            "depth_time_maps": maps_written,
            "depth_time_map_notes": map_notes,
            # The splits whose outputs were current and kept.
            "splits_reused": splits_reused,
            "outputs_changed": not maps_kept,
            "outputs": all_written,
            "scopes": list(scopes),
            "verification": verification,
            "key_plots": key_plots,
            "notify_params": [
                ["bin_um", str(bin_um)],
                ["files", str(len(all_written))],
            ],
            "notify_paths": [["Depth analysis", str(base_out)]],
        },
    )


def _scope_base_out(source_dir: Path, analysis_scope: str, *, test: bool) -> Path:
    """``<scope>/depth_analysis/`` — under ``Verifications/`` in test mode ([INV-24])."""
    base = source_dir / ANALYSIS_DIR_NAME
    if test:
        base = base / VERIFICATIONS_DIR_NAME
    return analysis_output_dir(base, analysis_scope, DEPTH_DIR_NAME)


def _scope_params(
    measurement_params: dict[str, Any],
    analysis_scope: str,
    threshold: Mapping[float, float],
    source_dir: Path,
    positions: Sequence[int],
) -> dict[str, Any]:
    """The measurement parameters, plus what selects an interface scope's rows —
    a changed threshold, or a changed unselected channel, must not
    leave the old interface tables certified."""
    if not is_interface_scope(analysis_scope):
        return measurement_params
    # The interface tables are not timed: a re-timed experiment leaves them,
    # and their records, as they were.
    untimed = {k: v for k, v in measurement_params.items() if k != CLOCK_PARAM}
    return {
        **untimed,
        "interface_distance_um": interface_distance(analysis_scope),
        "interface_threshold": float(threshold[interface_distance(analysis_scope)]),
        # The shared channel, as before the interface roles were read per
        # position, so an unchanged experiment's records stay
        # current; or the per-position map.
        "unselected_channel": unselected_channel_record(
            source_dir / ANALYSIS_DIR_NAME, analysis_scope, positions
        ),
    }


def _write_split_scope(
    data: Mapping[str, pd.DataFrame],
    *,
    out: Path,
    suffix: str,
    axis: GroupAxis | None,
    cm_map: dict[int, Any],
    color_map: dict[str, Any],
    chamber_depth_um: float,
    progress_callback: ProgressCallback | None,
    sparse_pairs: frozenset[tuple[int, str]] = frozenset(),
    declared: Mapping[int, str] | None = None,
    left_out: tuple[tuple[str, str], ...] = (),
) -> list[str] | None:
    """Write one (scope, split)'s tables and figures; None when it has no rows.

    THE SPARSE-CHANNEL GATE: the per-level figures — the depth
    profile per level and r vs the level — pool positions, so a ``(position,
    channel)`` in ``sparse_pairs`` (below ``growth_analysis.min_cells_per_frame``,
    decided by ``drop_sparse_channels``) is left out of them. Measured in the
    the drug split of a co-culture experiment, 2026-08-27: the 2-cell Pos02 mCherry put the Cm-0 profile at ~0.12 h⁻¹
    over the first 15–29 µm where the other four chambers read ~0.002, and the
    Cm-0 Pearson r at −0.16 against +0.001 without it. The two TABLES are
    per-position and keep every row. A position the user DECLARED excluded is in ``sparse_pairs`` too, whole; ``declared`` footnotes the
    figures with it and its reason, and ``left_out`` the chambers
    this split's sparse / coupled verdict removed.
    """
    corr = data.get("correlations")
    prof = data.get("profiles")
    corr = corr if isinstance(corr, pd.DataFrame) else pd.DataFrame()
    prof = prof if isinstance(prof, pd.DataFrame) else pd.DataFrame()
    if corr.empty and prof.empty:
        return None
    out.mkdir(parents=True, exist_ok=True)
    # Clear this split's prior outputs before writing the new set — after the
    # empty guard above, so a run that loaded nothing never wipes a previous
    # good one (run() clears an emptied split separately). No `keep` predicate, deliberately: no name carries a
    # position, and `depth_profile_<channel>*.png` names a channel, so a run
    # replaces the folder's set — both tables hold only this run's positions and
    # channels, and a channel it left out loses its profile figure.
    _clear_stale_outputs(out, _OUTPUT_GLOBS)
    written: list[str] = []
    if not corr.empty:
        corr_name = f"depth_correlations{suffix}.csv"
        save_csv_atomic(
            out / corr_name, name_axis_columns(sort_for_output(corr), axis), index=False
        )
        written.append(corr_name)
    if not prof.empty:
        prof_name = f"depth_profiles{suffix}.csv"
        save_csv_atomic(
            out / prof_name, name_axis_columns(sort_for_output(prof), axis), index=False
        )
        written.append(prof_name)

    if sparse_pairs:
        corr, prof = (
            without_sparse_pairs(corr, sparse_pairs),
            without_sparse_pairs(prof, sparse_pairs),
        )
    _emit(progress_callback, "Depth↔growth correlation vs dose")
    # A dose-response plot needs a DOSE. With a categorical grouping axis the
    # x-axis has no order and no zero; the per-level tables above still carry the
    # numbers. Refuse the plot rather than draw a meaningless one.
    with active_exclusions(declared, left_out):
        if is_numeric_map(cm_map):
            written += _draw_association_vs_level(corr, out, color_map, axis, suffix)
        else:
            logger.info("Categorical grouping axis — skipping correlation-vs-dose plot")
        _emit(progress_callback, "Growth vs chamber depth profiles")
        written += _draw_depth_profile_figures(
            axis, prof, out, chamber_depth_um, suffix, palette=color_map
        )
    return written


def preview_resume(config: Mapping[str, Any], *, test: bool = False) -> ResumePreview:
    """How many splits a re-run would KEEP, and how many it would redo, for
    ``friendchip plan``: the decision `run` takes on each split. A
    split with no rate table yet is counted as unknown. The whole-movie maps are
    not counted.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`).
        test: Preview the test-mode run, which never resumes: the answer is a note that
            every split is recomputed, not a count.
    """
    stage = "growth_depth_analysis"
    if test or force_recompute(config):
        return ResumePreview(
            stage, note="test/force runs recompute by construction, never resuming"
        )
    try:
        src_str = source_directory(config)
        if not src_str:
            return ResumePreview(stage, note="source_directory not set in config")
        source_dir = Path(src_str)
        scope = _resolve_jobs(config)
        if scope.tracking_root is None:
            return ResumePreview(stage, note="no tracking output to analyse yet")
        if not scope.positions:
            return ResumePreview(stage, note="no positions available")
        refusal = _cell_props_refusal(config, scope)
        if refusal:
            return ResumePreview(stage, note=refusal)
        numbers = [p for p, _d in scope.positions]
        axis, levels = group_map_or_pooled(source_dir, dict(config), numbers)
        coverage = level_coverage(numbers, levels)
        if coverage.status == "partial":
            return ResumePreview(stage, note=coverage_message(coverage, axis))
        run_inputs = _run_inputs(
            config,
            source_dir,
            scope,
            axis,
            levels,
            _oriented_positions(config, scope.positions),
            replicate_gate(config, quiet=True),
        )
        jobs = {
            token: _split_job(config, run_inputs, token, test=False)
            for token in scope.split_order
        }
    except Exception as exc:  # noqa: BLE001 - besteffort: plan must not raise
        return ResumePreview(stage, note=f"cannot be previewed: {exc}")
    decisions = [
        (split_log_phrase(token), _split_decision(job, force=force_recompute(config)))
        for token, job in jobs.items()
        if job.has_tables
    ]
    return splits_preview(stage, decisions, unknown=len(jobs) - len(decisions))


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------


def verify_growth_depth_analysis_outputs(
    config: Mapping[str, Any],
    *,
    test: bool = False,
) -> dict[str, Any]:
    """Check the depth-analysis output dir and its guaranteed core files.

    [INV-11] The outputs are a fixed aggregate set (not per-position); the
    correlation summary + the two correlation plots are produced on every run
    that finds any lineage data, so they are the verifiable core. The test-mode
    output dir mirrors ``run()``'s (Verifications/ subtree).

    Args:
        config: The experiment config (the loaded `friendchip_config.json`).
        test: Check what a `test=True` run writes (the first `_TEST_MAX_POSITIONS`
            selected positions,
            under `Growth_rates_analysis/Verifications/<scope>/depth_analysis/`) instead
            of the full run's outputs; the scope is `run()`'s own ([INV-11]).
    """
    src_str = source_directory(config)
    if not src_str:
        return {"ok": False, "error": "source_directory not set"}
    source_dir = Path(src_str)
    # What run() would refuse is not verified on an earlier run's.
    try:
        frame_interval_min(config)
        refusal = _cell_props_refusal(config, _resolve_jobs(config, test=test))
    except ValueError as exc:
        return {"ok": False, "error": str(exc), "found": [], "missing": []}
    if refusal:
        return {"ok": False, "error": refusal, "found": [], "missing": []}
    # [INV-11] what run() would analyse and record now, from its own builders
    #: the same scopes in the same order, each split's record, the
    # maps'. No measurement is repeated here (`_oriented_positions` reads the
    # crop/stab rectangles, nothing under Tracking/).
    try:
        scope = _resolve_jobs(config, test=test)
        # The same door run() resolved through: a pooled run names its files
        # `_vs_pooled`, which the empty axis would slug as `cm`.
        try:
            axis, levels = group_map_or_pooled(
                source_dir, dict(config), [p for p, _d in scope.positions]
            )
        except (GroupingUnavailable, OSError):
            axis, levels = None, {}
        run_inputs = _run_inputs(
            config,
            source_dir,
            scope,
            axis,
            levels,
            _oriented_positions(config, scope.positions),
            replicate_gate(config, quiet=True),  # run() printed the notes
        )
        jobs = {
            token: _split_job(config, run_inputs, token, test=test)
            for token in scope.split_order
        }
        parts = [
            _verify_scope(config, run_inputs, jobs, s, test=test)
            for s in run_inputs.analysis_scopes
        ]
    except ValueError as exc:  # a DeclaredExclusionError, or splits run() refused
        return {"ok": False, "error": str(exc), "found": [], "missing": []}
    found = [f for r in parts for f in r.get("found") or []]
    missing = [m for r in parts for m in r.get("missing") or []]
    stale = [s for r in parts for s in r.get("stale_records") or []]
    return {
        "ok": bool(found) and not missing and not stale,
        "found": found,
        "missing": missing,
        "stale_records": stale,
    }


def _verify_scope(
    config: Mapping[str, Any],
    run_inputs: _RunInputs,
    jobs: Mapping[str, _SplitJob],
    analysis_scope: str,
    *,
    test: bool,
) -> dict[str, Any]:
    """One scope's depth tree against the records its run wrote."""
    source_dir, scope = run_inputs.source_dir, run_inputs.scope
    base_out = _scope_base_out(source_dir, analysis_scope, test=test)
    if not base_out.is_dir():
        return {"ok": False, "missing": [str(base_out)], "found": []}

    split_order = scope.split_order
    # Which splits did the last run write? Without this a split directory that
    # was DELETED reads exactly like one that legitimately had no lineage data,
    # and both were skipped — so a surviving split satisfied the whole check.
    # An experiment with no run record predates it and keeps the old behaviour.
    run_record = read_job_manifest(base_out, RUN_RECORD_NAME)
    splits_written: set[str] | None = None
    if run_record is not None and isinstance(run_record.get("splits_written"), list):
        splits_written = {str(t) for t in run_record["splits_written"]}
    # The splits the last run read in full, found nothing to write into, and
    # cleared: nothing of the stage's is expected there. A record
    # from before lists none.
    emptied = (run_record or {}).get("splits_emptied")
    splits_emptied = {str(t) for t in emptied} if isinstance(emptied, list) else set()

    # [INV-11] mirror run()'s NAMES and its GATE, not a hardcoded Cm spelling.
    # run() names the dose plot with `axis_slug(axis)` and only draws it when the
    # axis is numeric — a categorical axis has no order and no zero, so the plot is
    # deliberately skipped with a stated reason. A verifier that hardcodes `_vs_cm_`
    # reported a COMPLETE run as partial on every experiment whose factor is not
    # literally named "Cm" (measured on the 2026-04-23 experiment, axis `Antibiotic_uM`: all six
    # `_vs_antibiotic_` figures present, all six `_vs_cm_` names reported missing).
    core = ["depth_correlations.csv"]
    axis, cm_map = run_inputs.axis, dict(run_inputs.levels)
    if is_numeric_map(cm_map):
        core += [
            f"depth_{method}_correlation_vs_{axis_slug(axis)}.png"
            for method in _CORRELATION_METHODS
        ]
    found: list[str] = []
    missing: list[str] = []
    # Was this output written by THIS run? The core-file check cannot say — the
    # files are never cleared. run() records what it produced in each split dir;
    # `owns_dir=False` because the dir also holds best-effort per-channel plots,
    # and a dir with NO manifest predates the record and is not reported, so an
    # already-processed experiment does not start failing verification.
    stale: list[str] = []
    for split_token in split_order:
        split_label = split_label_or_none(split_token)
        out_dir = split_output_dir(base_out, split_token)
        if split_token in splits_emptied:
            continue
        # [INV-11] mirror the FILENAME too: run() writes `<name>_<split>.ext`.
        v_suffix = scope_file_suffix(analysis_scope) + split_file_suffix(split_token)
        # A split with no lineage data produces no subfolder — skip it, don't
        # fail. But one the last run DID write and that is gone now is a loss.
        if split_label and not out_dir.is_dir():
            if splits_written is not None and split_token in splits_written:
                missing.append(str(out_dir.relative_to(source_dir)))
            continue
        # A record written before the provenance joined the contract fingerprints
        # neither its inputs nor its parameters; comparing it against them would
        # report every already-processed experiment as stale, so it is read
        # against the narrower contract it was written under.
        record = read_job_manifest(out_dir)
        current = record is not None and record.get("provenance") == PROVENANCE_SCOPE
        inputs: list[Path] | None = None
        params: dict[str, Any] | None = None
        if record is not None and current:
            now = jobs[split_token].records[analysis_scope]
            params = {
                k: v for k, v in now.params.items() if k != _VIEW or record.get(_VIEW)
            }
            # One from before the proximity tables joined, against the lineage
            # tables alone, so a processed experiment does not turn stale on the
            # upgrade.
            inputs = (
                now.inputs
                if record.get(PROXIMITY_FINGERPRINTED)
                else split_input_files(scope.positions, scope.channels, split_token)
            )
        reason = manifest_contradicts_disk(
            out_dir,
            inputs=inputs,
            params=params,
            check_inputs=current,
            owns_dir=False,
        )
        if reason:
            stale.append(f"{analysis_scope}, {_split_words(split_label)}: {reason}")
        for name in core:
            p = apply_suffix_to_path(out_dir / name, v_suffix)
            if p.exists() and p.stat().st_size > 0:
                found.append(str(p.relative_to(source_dir)))
            else:
                missing.append(str(p.relative_to(source_dir)))
    # The whole-movie maps the last run says it wrote at this root:
    # each must still be there. A record from before the maps lists none.
    maps_written = (run_record or {}).get("maps_written")
    for name in maps_written if isinstance(maps_written, list) else []:
        p = base_out / str(name)
        if p.exists() and p.stat().st_size > 0:
            found.append(str(p.relative_to(source_dir)))
        else:
            missing.append(str(p.relative_to(source_dir)))
    # ...and drawn from what is there now. A record from before the
    # maps had a fingerprint hashed nothing to compare, so it is read as before.
    # Asked only when no split record of this scope already reads stale: the
    # maps are drawn from the same tables and settings, so a stale split has
    # given the reason, and saying it twice reads as two problems.
    if (
        not stale
        and analysis_scope == WHOLE_CHAMBER
        and maps_written
        and (run_record or {}).get(MAPS_FINGERPRINTED)
    ):
        map_inputs = _map_input_csvs(scope.positions, scope.channels, split_order)
        reason = manifest_contradicts_disk(
            base_out,
            inputs=map_inputs,
            params=run_inputs.measurement,
            check_inputs=True,
            owns_dir=False,
            name=RUN_RECORD_NAME,
        )
        # A record from before what the maps show joined it is read as written.
        if not reason and _MAPS_VIEW in (run_record or {}):
            decision = _maps_decision(
                base_out,
                map_inputs,
                run_inputs.measurement,
                _maps_view(config, run_inputs, jobs, test=test),
                force=False,
            )
            reason = "" if decision.complete else decision.reason
        if reason:
            stale.append(f"{WHOLE_CHAMBER}, the depth x time maps: {reason}")
    return {
        "ok": bool(found) and not missing and not stale,
        "found": found,
        "missing": missing,
        "stale_records": stale,
    }
