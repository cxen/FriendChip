"""Single-cell views of size, division, inheritance and, in reporter mode, expression.

Reads each lineage table, with its mask stack to validate divisions. Writes
``Growth_rates_analysis/whole_chamber/single_cell/[<split>/]``; circularity and cell
length also go to each interface scope. The wiki page lists every
file.

* **Validated cycles**: heritability and size homeostasis use only cycles
  whose two divisions passed validation. Cycle completion and lag start from a validated
  birth. All are refused where validation refuses the division metrics.
* **Generation time**: the Kaplan-Meier median from a validated birth to a
  validated division. Every other track end is censored.
* **The sparse gate**: a channel with too few cells at a position leaves
  every pooled statistic, by name. The tables per position keep it, flagged.

A view whose column is missing from an older table is skipped with a warning, and its
estimate is marked unavailable, never zero.
"""

# The sparse gate was measured on a co-culture experiment, 2026-08-27,
# drug split, mCherry Cm 0; the 2-cell chamber was Pos02.
from __future__ import annotations

import contextlib
import itertools
import logging
import textwrap
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from functools import partial
from pathlib import Path
from typing import Any, NamedTuple, cast

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import statsmodels.formula.api as smf
from scipy.stats import linregress, pearsonr, spearmanr
from scipy.stats import t as student_t

from friendchip.config.adapters import source_directory
from friendchip.config.store import (
    DEFAULT_DORMANT_THRESHOLD_PER_HOUR,
    DEFAULT_TIME_BETWEEN_IMAGES_MIN,
)
from friendchip.io.frame_times import frame_hours, load_frame_minutes
from friendchip.io.scopes import (
    NOT_IN_SCOPE,
    WHOLE_CHAMBER,
    analysis_output_dir,
    interface_distance,
    is_interface_scope,
    resolve_unselected,
    scope_file_suffix,
    scopes_available,
    unselected_by_position,
)
from friendchip.io.splits import (
    ROOT_SPLIT_TOKEN,
    VERIFICATIONS_DIR_NAME,
    analysis_split_run_order,
    split_file_suffix,
    split_label_or_none,
    split_log_phrase,
    split_output_dir,
    stale_split_note,
    stale_split_output_dirs,
)
from friendchip.runners._helpers import (
    ANALYSIS_DIR_NAME,
    BLEED_THROUGH_NOTE,
    CELL_NUMBER_METRIC,
    CHANNEL_SPLIT_EXCLUDES,
    CLOCK_PARAM,
    DEFAULT_CHAMBER_DEPTH_UM,
    DIVISION_COUNT_COLUMNS,
    DIVISION_FAIL_COLUMNS,
    DIVISION_LINEAGE_COLUMNS,
    DIVISION_MASK_FILE,
    LARGE_DAUGHTER_MIN_SHARE,
    PLOT_DPI,
    REPORTER_BACKGROUNDS,
    SMALL_DAUGHTER_MAX_SHARE,
    ChamberAnchor,
    DeclaredExclusionError,
    GroupAxis,
    GroupingUnavailable,
    PositionSelection,
    ProgressCallback,
    ReplicateGate,
    ResumeDecision,
    SparseChannelPairs,
    _apply_plot_style,
    _chamber_depth_um,
    _ci95_across_positions,
    _clear_stale_outputs,
    _depth_from_y,
    _emit,
    _fit_random_intercept,
    _opening_depth_um,
    _random_intercept_variance,
    _resolve_pixel_size_um,
    _resolve_split_ranges,
    _resolve_tracking_root,
    _save_figure_atomic,
    _section,
    _tiff_root,
    active_exclusions,
    active_footnote,
    active_reporter_exclusions,
    active_scope,
    along_track_rate,
    analysis_positions,
    axis_is_numeric,
    axis_label,
    axis_slug,
    axis_title_suffix,
    axis_vs_phrase,
    cell_number_rate,
    chamber_aliases,
    chamber_anchor,
    channel_color_map,
    channel_colour,
    channel_legend,
    clock_record,
    condition_timeline,
    config_switch,
    coupled_pairs_of,
    coupled_row_mask,
    coverage_message,
    declared_pair_mask,
    display_position_list,
    display_position_number,
    division_refusal,
    division_validation_counts,
    experiment_cell_groups,
    expression_columns,
    expression_value_column,
    fit_category_ticks,
    force_recompute,
    frame_interval_min,
    group_axis,
    group_map_or_pooled,
    growth_channels,
    interface_thresholds,
    interface_verdicts,
    job_manifest_path,
    kept_warnings,
    left_out_items,
    level_colours,
    level_coverage,
    level_label,
    level_text,
    lineage_files,
    log_declared_exclusions,
    log_reporter_exclusions,
    log_resume_decision,
    manifest_contradicts_disk,
    measure_back_walls,
    member_cell_identity,
    name_axis_columns,
    note_sparse,
    pooled_keep_fraction,
    position_name,
    position_numbers,
    position_selection_record,
    read_job_manifest,
    read_lineage_csv,
    rekey_by_source_track,
    replicate_gate,
    replicate_gate_record,
    report_coupled,
    report_positions_without_data,
    reporter_background_column,
    reporter_channels,
    reporter_columns,
    reporter_exclusion_details,
    reporter_exclusions,
    reporter_row_mask,
    reporter_table_refusal,
    resolve_expt_config,
    restore_track_identity,
    run_jobs_parallel,
    save_csv_atomic,
    set_active_axis,
    skipped_cell_props_refusal,
    small_daughter_divisions,
    sparse_channel_pairs,
    sparse_row_mask,
    split_input_files,
    split_lineage,
    split_range_for_token,
    split_rate_tables,
    split_record_decision,
    split_view_params,
    splits_preview,
    stale_cut_refusal,
    validate_divisions,
    without_sparse_pairs,
    wrap_footnote,
    wrap_labels,
    write_job_manifest,
)
from friendchip.stages.base import ResumePreview, StageResult

logger = logging.getLogger("friendchip.single_cell_analysis")

#: A re-run skips a split whose outputs are current. Read by
#: ``friendchip plan``; the decision is `_split_decision`.
RESUMES_WORK = True

# Runner-local: single use, no cross-runner duplication to centralise.
SINGLE_CELL_DIR_NAME = "single_cell"
#: Every name under ``whole_chamber/single_cell/`` carries the scope token.
_SCOPE_SUFFIX = scope_file_suffix(WHOLE_CHAMBER)

#: The marker a split's record carries: it fingerprints the files the split read
#: as well as what decided its numbers.
PROVENANCE_SCOPE = "inputs+params"

#: What a reused split cannot say without reading its tables again, in its record:
#: the positions that gave rows, every warning its analysis logged (a refused
#: division metric, a level left without positions), and the views that raised.
_WITH_DATA = "positions_with_data"
_WARNINGS = "warnings"
_NOT_DRAWN = "views_not_drawn"

#: What the tables and figures MEAN, recorded in each split's ``_job.json``. A
#: split whose record still matches is reused as it stands, so bump this with any
#: change to what a file here holds or shows, the division validation's constants
#: (`_helpers/divisions.py`) included: without it the change reaches an analysed
#: experiment only under ``--force``.
_OUTPUT_DEFINITION = "per-split-resume-v1"

_DEFAULTS: dict[str, Any] = {
    "expt_config": None,
    # A cell counts as "filamented" when its long-axis length exceeds this
    # percentile of the Cm=0 length distribution (per channel) — the data-driven
    # threshold the review used (>95th pct of Cm0).
    "filament_percentile": 95.0,
    # The filamentation section's ABSOLUTE long-cell threshold (µm):
    # the 95th percentile at Cm 0 of a drug-sensitive prototroph over the
    # corpus. Absolute on purpose — it
    # works on a monoculture or an Aux+Aux pair with no prototroph or no level 0,
    # and unlike `filament_percentile` it does not normalise a strain's own
    # baseline away, so strains stay comparable.
    "long_cell_threshold_um": 4.08,
    # Fluorescence-intensity physiology (intensity vs Cm, intensity↔growth). Off by
    # default — for a constitutive reporter intensity is an activity/size proxy
    # (confounded + redundant with growth), not quantitative expression.
    "intensity_analysis": False,
    # Frames between images (minutes); falls back to the growth_analysis value so
    # the per-hour division/generation rates match the growth stage.
    "time_between_images_min": DEFAULT_TIME_BETWEEN_IMAGES_MIN,
}

# Default per-position time-between-frames when growth_analysis is unset too.
_DEFAULT_TIME_BETWEEN_MIN = DEFAULT_TIME_BETWEEN_IMAGES_MIN

# Channels analysed (mirrors growth_significance's fixed co-culture pair).

# Channel sub-dirs that are not split folders (mirrors growth_analysis) — passed
# to resolve_midap_like_dir when locating each channel's lineage CSV.


# The buckets every read returns (any may be empty when a column/CSV is absent).
_DATA_KEYS: tuple[str, ...] = (
    "cells",
    "tracks",
    "pairs",
    "intensity",
    "autocorr",
    "population",
    "tree_areas",
    "reporter",
    "size_frames",
    "reporter_total",
    "circularity_frames",
    "circularity_interface_frames",
    "length_frames",
    "length_interface_frames",
    "interface_skips",
)
#: Divisions per tracked cell-hour ÷ the cell-number growth rate: both
#: estimate d ln N/dt, one by counting divisions and one without a single division
#: call (biomass rate − d ln(mean cell area)/dt, over the WHOLE lineage table). 1
#: = the division count agrees with how fast the number of cells actually grew. The
#: calibration measured validated ≈ 1 at dose 0 and 1.1-1.6 under the drug.
#: Blank where the cell-number rate is below ``_LAG_GROWTH_THRESHOLD``: a ratio
#: over a population that is not growing is noise.
DIVISION_CALIBRATION_COLUMNS: tuple[str, ...] = (
    "k_div_over_cell_number",
    "k_div_validated_over_cell_number",
)

# Phase D physiology tunables. Kept as module constants rather than config keys,
# mirroring the other best-effort physiology views (Phase 6/7/§1.4): they are not
# user-facing knobs and the views are skipped silently when the data can't support
# them, so exposing them through the 3-step config lifecycle would be churn.
# D1 within-track growth autocorrelation: max lag (frames) to report.
_AUTOCORR_MAX_LAG = 10
# D1 heritability decay: deepest ancestor→descendant generation gap to correlate.
_HERITABILITY_MAX_GENERATIONS = 4
# D3 growth-resumption lag: a window counts as "growing" at/above this signed rate
# (h⁻¹); matches growth_significance's dormant default so the two stages agree.
_LAG_GROWTH_THRESHOLD = DEFAULT_DORMANT_THRESHOLD_PER_HOUR
#: k_div (divisions per tracked cell-hour), its validation counts and the λ of
#: growth per division are counted from this many frames AFTER the lineage
#: table's first frame (PA-1). Each split is tracked separately, so
#: every cell starts a new track at the split start; growth_analysis's jump gate
#: never evaluates a track shorter than its window (min_image_number, 5), while a
#: longer track whose first jump comes within 4 steps is dropped whole by the
#: pre-jump restriction. In the split's first 4 frames 100% of the counted
#: divisions therefore came from short ungated tracks while the cell-hours
#: covered only 0.62-0.64 of the cells (0.85 starvedDrug GFP), so k_div read 1/coverage
#: high there: runner / all-segment k at frame 0 = 1.56 rich, 1.59 poor, 1.18
#: starvedDrug GFP, exactly 1/coverage (11 dates of 2025 on one microscope,
#: ~/split_start_20261005).
#: The keep fraction is cut the same way because the validated rate is k_div x
#: keep: it must describe the divisions k_div counts (half of poor's checkable
#: divisions sat in those frames). Moving a split start does not remove the
#: artefact — re-tracking moves it to the new start.
_KDIV_SPLIT_START_FRAMES = 4


def _empty_data() -> dict[str, pd.DataFrame]:
    return {k: pd.DataFrame() for k in _DATA_KEYS}


#: The sparse-channel gate's verdict, as ``(position number, channel)`` pairs
#: (``sparse_channel_pairs``).
SparsePairs = frozenset[tuple[int, str]]


def _flag_excluded_rows(per_pos: pd.DataFrame, pairs: SparsePairs) -> None:
    """Flag a per-position table's rows in place: ``sparse_excluded`` (an
    automatic count) and ``declared_excluded`` (the user's call) —
    two columns, so a declared chamber is never mislabelled sparse. Both rows
    stay: they are the evidence; only the pooled numbers leave them."""
    declared = declared_pair_mask(per_pos, pairs)
    # A third column, for a chamber left out only because its prototroph /
    # auxotroph partner is below the gate: never labelled sparse.
    coupled = coupled_row_mask(per_pos, coupled_pairs_of(pairs))
    per_pos["sparse_excluded"] = (
        sparse_row_mask(per_pos, pairs) & ~declared & ~coupled
    ).to_numpy()
    per_pos["declared_excluded"] = declared.to_numpy()
    per_pos["coupled_excluded"] = coupled.to_numpy()


def _levels_left_without_positions(
    tracks: pd.DataFrame, pairs: SparsePairs
) -> list[str]:
    """The ``(channel, level)`` groups whose every position is sparse, named —
    the gate leaves them no pooled row, which the log must say."""
    if (
        tracks.empty
        or not pairs
        or not {"channel", "level", "position"} <= set(tracks.columns)
    ):
        return []
    sparse = sparse_row_mask(tracks, pairs)
    t = tracks.assign(_sparse=sparse.to_numpy(), channel=tracks["channel"].astype(str))
    out: list[str] = []
    for key, g in t.groupby(["channel", "level"], sort=True):
        ch, lvl = cast(tuple[Any, Any], key)
        if bool(g["_sparse"].all()):
            out.append(f"{ch} at {level_label(lvl, prefix='')}")
    return out


_NAN = float("nan")

# Conservative per-position RAM budget for the lineage read (probe→size→cap):
# each worker loads one position's two updated CSVs (a handful of columns) and,
# for division validation, streams each channel's label stack in
# blocks of `_helpers.divisions._DIV_READ_BLOCK` planes — ~20-40 int32 planes (~15-30 MB on a
# 370×444 crop) plus their per-label areas, never the whole stack.
_SINGLE_CELL_RAM_PER_JOB_BYTES = 1024 * 2**20

# --test reads only this many tracked positions, the first of the selection;
# run() and verify read this one name ([INV-11]).
_TEST_MAX_POSITIONS = 2

# Column names in track_output_strack_updated.csv.
_COL_TRACK = "trackID"
_COL_FRAME = "frame"
_COL_LENGTH = "major_axis_length"
_COL_WIDTH = "minor_axis_length"
_COL_SPLIT = "split"
_COL_MOTHER = "trackID_mother"
_COL_GROWTH = "growth_rate_sliding_window"
_COL_INTENSITY = "intensity_mean"
_COL_AREA = "area"
_COL_PERIMETER = "perimeter"
_COL_SOLIDITY = "solidity"
_COL_Y = "y"
# Written by growth_analysis: 0 = the segment before the first area jump, and the
# pre-split trackID the genealogy columns still name. Both are needed — the
# restoration keys on source_trackID and refuses to act without it.
_COL_SEGMENT = "segment_index"
_COL_SOURCE = "source_trackID"


# ---------------------------------------------------------------------------
# Per-position worker
# ---------------------------------------------------------------------------


class _TrackRows:
    """One track's rows of a table whose columns were read as numbers once.

    The per-track helpers below take a track as its own table or as this: the
    rows' positions into columns coerced once for the whole table, where a table
    and a coercion per track and helper was most of the stage's time (73.6 s to
    4.7 s over 12 tables for six of them, every value the same).
    """

    __slots__ = ("_columns", "_keys", "_rows")

    def __init__(
        self,
        columns: Mapping[str, np.ndarray],
        keys: Mapping[str, np.ndarray],
        rows: np.ndarray,
    ) -> None:
        self._columns = columns
        self._keys = keys
        self._rows = rows

    def __len__(self) -> int:
        return int(self._rows.size)

    @property
    def first_row(self) -> int:
        """The table position of the track's first row."""
        return int(self._rows[0])

    def has(self, column: str) -> bool:
        return column in self._columns

    def numbers(self, column: str) -> np.ndarray:
        return self._columns[column][self._rows]

    def keys(self, column: str) -> np.ndarray:
        return self._keys[column][self._rows]


_Track = pd.DataFrame | _TrackRows


def _numeric_columns(
    table: pd.DataFrame, columns: Iterable[str]
) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray]]:
    """Each of ``columns`` the table holds, as numbers: ``(float64, as coerced)``.

    The second keeps the dtype the coercion gave (integers stay integers): rows
    are ordered on it, as a sort of the coerced column ordered them.
    """
    numbers: dict[str, np.ndarray] = {}
    keys: dict[str, np.ndarray] = {}
    for column in columns:
        if column not in table.columns or column in numbers:
            continue
        coerced = pd.to_numeric(table[column], errors="coerce")
        numbers[column] = coerced.to_numpy(dtype=float, na_value=np.nan)
        keys[column] = (
            coerced.to_numpy()
            if isinstance(coerced.dtype, np.dtype)
            else numbers[column]
        )
    return numbers, keys


def _has(track: _Track, column: str) -> bool:
    if isinstance(track, _TrackRows):
        return track.has(column)
    return column in track.columns


def _numbers(track: _Track, column: str) -> np.ndarray:
    """A track's column as float64 in row order, what is not a number as NaN."""
    if isinstance(track, _TrackRows):
        return track.numbers(column)
    return pd.to_numeric(track[column], errors="coerce").to_numpy(
        dtype=float, na_value=np.nan
    )


def _order_by(track: _Track, column: str, kept: np.ndarray) -> np.ndarray:
    """The order that sorts the ``kept`` rows by ``column``, on its coerced dtype
    and with pandas' default sort, so rows sharing a value fall as they did."""
    if isinstance(track, _TrackRows):
        keys = track.keys(column)
    else:
        coerced = pd.to_numeric(track[column], errors="coerce")
        keys = (
            coerced.to_numpy()
            if isinstance(coerced.dtype, np.dtype)
            else coerced.to_numpy(dtype=float, na_value=np.nan)
        )
    return np.argsort(keys[kept], kind="quicksort")


def _per_track_growth(track: _Track) -> float:
    """Mean signed per-window growth over a track's frames (NaN if none)."""
    vals = _numbers(track, _COL_GROWTH)
    vals = vals[~np.isnan(vals)]
    return float(vals.mean()) if vals.size else float("nan")


def _growth_window_sum(
    track: _Track, has_growth: bool, *, counted_from: float | None = None
) -> dict[str, float]:
    """Sum and count of a track's signed per-window growth values.

    ``counted_from`` keeps only the rows at or after that frame — the cell-frames
    k_div counts (``_KDIV_SPLIT_START_FRAMES``), so growth per division divides
    like by like.
    """
    if not has_growth:
        return {"growth_window_sum": _NAN, "n_growth_windows": 0}
    vals = _numbers(track, _COL_GROWTH)
    if counted_from is not None:
        vals = vals[_numbers(track, _COL_FRAME) >= counted_from]
    vals = vals[~np.isnan(vals)]
    return {"growth_window_sum": float(vals.sum()), "n_growth_windows": int(vals.size)}


def _frames_and_log_area(track: _Track) -> tuple[np.ndarray, np.ndarray] | None:
    """A track's frames and log(area) over its valid positive-area rows, in row
    order; None when fewer than 3 are left."""
    frames = _numbers(track, _COL_FRAME)
    area = _numbers(track, _COL_AREA)
    kept = ~(np.isnan(frames) | np.isnan(area))
    frames, area = frames[kept], area[kept]
    positive = area > 0
    frames, area = frames[positive], area[positive]
    if frames.size < 3:
        return None
    return frames, np.log(area)


def _track_log_area_r2(track: _Track) -> float:
    """R² of the per-track log(area)-vs-frame linear fit (growth-fit quality).

    Track-QC metric (review Part 3 viz-gap 4): a measure of how clean the
    exponential-growth assumption is for each track. R² = (Pearson r between
    frame and log area)². NaN when <3 valid positive-area frames or no variance.
    """
    series = _frames_and_log_area(track)
    if series is None:
        return float("nan")
    frames, log_area = series
    if frames.std() == 0 or log_area.std() == 0:
        return float("nan")
    try:
        r, _ = pearsonr(frames, log_area)
    except (ValueError, FloatingPointError):
        return float("nan")
    return float(r * r)


def _log_area_r2_by_track(tracks: Sequence[_Track]) -> np.ndarray:
    """``_track_log_area_r2`` of each of ``tracks``, in their order.

    The tracks of one length are correlated in one call, a row each, where a
    call per track was most of the per-track loop: 4.0 s to 0.19 s over 22k
    tracks, every value the same bit for bit. A length whose call
    raises is answered track by track, as each was before.
    """
    out = np.full(len(tracks), np.nan)
    by_length: dict[int, list[tuple[int, np.ndarray, np.ndarray]]] = {}
    for i, track in enumerate(tracks):
        series = _frames_and_log_area(track)
        if series is not None:
            by_length.setdefault(series[0].size, []).append((i, *series))
    for same_length in by_length.values():
        where = np.array([i for i, _, _ in same_length])
        frames = np.stack([f for _, f, _ in same_length])
        log_area = np.stack([a for _, _, a in same_length])
        varies = (frames.std(axis=1) != 0) & (log_area.std(axis=1) != 0)
        if not varies.any():
            continue
        try:
            r = np.asarray(
                pearsonr(frames[varies], log_area[varies], axis=-1).statistic,
                dtype=float,
            )
        except (ValueError, FloatingPointError):
            for i in where[varies].tolist():
                out[i] = _track_log_area_r2(tracks[i])
            continue
        out[where[varies]] = r * r
    return out


def _negative_window_fraction(track: _Track) -> float:
    """Fraction of a track's signed growth windows that are negative.

    Track-QC metric (review Part 3 viz-gap 4): the share of data the positive-only
    growth filter (§1.1) discards. NaN when the track has no valid growth windows.
    """
    vals = _numbers(track, _COL_GROWTH)
    vals = vals[~np.isnan(vals)]
    if vals.size == 0:
        return float("nan")
    return float((vals < 0).mean())


def _ordered_growth(track: _Track) -> tuple[np.ndarray, np.ndarray]:
    """Frame-ordered (frame, signed-growth) arrays for a track, NaNs dropped."""
    frames = _numbers(track, _COL_FRAME)
    growth = _numbers(track, _COL_GROWTH)
    kept = ~(np.isnan(frames) | np.isnan(growth))
    order = _order_by(track, _COL_FRAME, kept)
    return frames[kept][order], growth[kept][order]


def _track_growth_autocorr(track: _Track, max_lag: int) -> list[tuple[int, float]]:
    """Within-track autocorrelation of signed growth at lags 1 to `max_lag` (D1).

    Returns ``[(lag, acf), ...]``. The estimate is the biased one: every lag is divided
    by the lag-0 sum of squares. It therefore decays to 0 and compares across tracks of
    different length.

    A lag is a difference of absolute frame numbers, never an array offset, because a
    track has frames without a growth value. Lag k sums only the pairs
    exactly k frames apart. A lag with no such pair is omitted, never reported as 0. The
    mean and the denominator use every finite value.

    Returns ``[]`` for fewer than four growth values, for zero variance, and for frame
    numbers that repeat or are not integers.
    """
    frames, g = _ordered_growth(track)
    n = g.size
    if n < 4:
        return []
    if not np.all(frames == np.round(frames)) or np.any(np.diff(frames) <= 0):
        return []
    g = g - g.mean()
    denom = float(np.dot(g, g))
    if denom <= 0:
        return []
    offsets = (frames - frames[0]).astype(np.int64)
    span = int(offsets[-1])
    grid = np.zeros(span + 1, dtype=float)
    grid[offsets] = g
    present = np.zeros(span + 1, dtype=bool)
    present[offsets] = True
    out: list[tuple[int, float]] = []
    for lag in range(1, min(max_lag, span) + 1):
        if not np.any(present[:-lag] & present[lag:]):
            continue
        num = float(np.dot(grid[:-lag], grid[lag:]))
        out.append((lag, num / denom))
    return out


def _first_observed_frame(track: _Track) -> float:
    """The track's first observed frame — independent of any growth estimate."""
    fr = _numbers(track, _COL_FRAME)
    fr = fr[~np.isnan(fr)]
    return float(fr.min()) if fr.size else _NAN


def _last_observed_frame(track: _Track) -> float:
    """The track's last observed frame; frames it is missing from do not move it."""
    fr = _numbers(track, _COL_FRAME)
    fr = fr[~np.isnan(fr)]
    return float(fr.max()) if fr.size else _NAN


def _track_lag_time(
    track: _Track, *, threshold: float, dt_h: float
) -> tuple[float, str]:
    """Growth-resumption lag (h), from track birth to the first growing window (D3).

    The lag is the first frame with signed growth at or above `threshold`, minus the
    track's first observed frame, times `dt_h`. Read the birth from the track's frames,
    never from its growth series. A growth rate exists only at window
    midpoints; a track's leading frames have none.

    Returns ``(lag_h, status)``:

    * ``measured``: the first estimable window was below the threshold, or it was
      already growing on the birth frame (a lag of 0).
    * ``left_censored``: the first estimable window was already growing but lies after
      birth. The lag is NaN because the onset was not observed.
    * ``right_censored``: no window reaches the threshold; NaN.
    * ``unobservable``: the track has no growth estimate; NaN.
    """
    frames, g = _ordered_growth(track)
    if g.size == 0:
        return (_NAN, "unobservable")
    birth = _first_observed_frame(track)
    if not np.isfinite(birth):
        birth = float(frames[0])
    resumed = np.flatnonzero(g >= threshold)
    if resumed.size == 0:
        return (_NAN, "right_censored")
    onset = float(frames[resumed[0]])
    if resumed[0] == 0 and onset > birth:
        # Growing at the first window we could estimate, and that window is not
        # the birth frame: whether it resumed at birth or partway is unobserved.
        return (_NAN, "left_censored")
    return ((onset - birth) * dt_h, "measured")


def _track_size_homeostasis(
    track: _Track, *, split_frame: float | None, px2: float
) -> tuple[float, float, float]:
    """Birth / division / added cell size (µm²) for a fully-observed cell cycle (D2).

    Only meaningful for a track that was born from a division and divides itself
    (the caller passes ``split_frame`` only then). Birth size is the area at the
    first observed frame; division size is the area at the division (split) frame;
    added size is their difference. Returns ``(nan, nan, nan)`` when areas or the
    split frame can't be resolved.
    """
    if split_frame is None:
        return (_NAN, _NAN, _NAN)
    frames = _numbers(track, _COL_FRAME)
    area = _numbers(track, _COL_AREA)
    kept = ~(np.isnan(frames) | np.isnan(area))
    kept[kept] = area[kept] > 0
    if not kept.any():
        return (_NAN, _NAN, _NAN)
    order = _order_by(track, _COL_FRAME, kept)
    frames, area = frames[kept][order], area[kept][order]
    at_split = area[frames == split_frame]
    if at_split.size == 0:
        return (_NAN, _NAN, _NAN)
    birth = float(area[0]) * px2
    division = float(at_split[-1]) * px2
    return (birth, division, division - birth)


def _track_depth_um(
    track: _Track,
    orientation: ChamberAnchor | None,
    pixel_size_um: float,
    chamber_depth_um: float = DEFAULT_CHAMBER_DEPTH_UM,
) -> float:
    """Mean chamber depth (µm from the opening) of a track, or NaN when unknown.

    Through ``_helpers._opening_depth_um``, so "depth" means what
    ``growth_depth_analysis`` reports: within-crop depth plus the crop's offset
    ``chamber_depth_um − crop_height_um``. The offset differs
    between positions, and the ``*_bias`` context pools a level's positions, so
    it is not a no-op there. The EXIT rule (``_track_end_fate``) stays relative
    to the imaged edge and does not use this.
    """
    if orientation is None or not _has(track, _COL_Y):
        return _NAN
    side, crop_h_px, buffer_px, _measured = orientation
    y = _numbers(track, _COL_Y)
    y = y[~np.isnan(y)]
    if y.size == 0:
        return _NAN
    return float(
        np.mean(
            _opening_depth_um(
                y,
                side,
                crop_h_px,
                pixel_size_um,
                chamber_depth_um,
                back_buffer_px=buffer_px,
            )
        )
    )


#: A track that ends (without dividing) with its centroid this close to the chamber
#: opening is counted as having EXITED; one that ends deeper was LOST by tracking inside
#: the chamber. Most tracks end the second way: over 11 starvedDrug experiments, 42-58% of
#: tracks were lost inside and 4-9% exited. Inferred from where a
#: track vanishes, and the crop excludes the true entrance, so "exited" means "vanished
#: at the imaged opening": the test is on the depth INSIDE the crop, while the reported
#: `end_depth_um` is measured from the true opening like every other
#: depth.
_EXIT_DEPTH_UM = 3.0
#: `end_fate` values. `window_end` = still tracked at the analysis window's last
#: frame; `unknown` = did not divide, and the chamber orientation is unresolved.
_END_FATES: tuple[str, ...] = ("divided", "exited", "lost", "window_end", "unknown")


def _track_end_fate(
    track: _Track,
    *,
    divided: bool,
    window_last: float | None,
    orientation: ChamberAnchor | None,
    pixel_size_um: float,
    chamber_depth_um: float = DEFAULT_CHAMBER_DEPTH_UM,
) -> tuple[str, float]:
    """How a track ended, and its centroid depth (µm from the opening) at its
    last frame. The exit test reads the depth inside the crop instead."""
    frames = _numbers(track, _COL_FRAME)
    observed = bool((~np.isnan(frames)).any())
    end_depth = _NAN
    in_crop = _NAN
    if orientation is not None and _has(track, _COL_Y) and observed:
        # The row of the last frame; the first such row when a frame repeats.
        last_y = _numbers(track, _COL_Y)[int(np.nanargmax(frames))]
        if np.isfinite(last_y):
            side, crop_h_px, buffer_px, _measured = orientation
            in_crop = float(
                _depth_from_y(float(last_y), side, crop_h_px) * pixel_size_um
            )
            end_depth = float(
                _opening_depth_um(
                    float(last_y),
                    side,
                    crop_h_px,
                    pixel_size_um,
                    chamber_depth_um,
                    back_buffer_px=buffer_px,
                )
            )
    if divided:
        return "divided", end_depth
    if window_last is not None and observed and np.nanmax(frames) >= window_last:
        return "window_end", end_depth
    if not np.isfinite(in_crop):
        return "unknown", end_depth
    return ("exited" if in_crop < _EXIT_DEPTH_UM else "lost"), end_depth


# ---------------------------------------------------------------------------
# Division validation: is a recorded division a real one?
# ---------------------------------------------------------------------------
#
# `_helpers.validate_divisions` checks each recorded division against the mask stack and
# documents the criteria, thresholds and blind spots. Below is what this
# runner does with the verdicts.

#: Growth per recorded division, λ / (ln2 · k_div), in balanced growth. k_div is
#: counted per TRACKED cell-hour, and each division adds exactly one cell, so in an
#: asynchronous population (growing exponentially, or held at steady state by
#: outflow) divisions per cell-hour equal λ: λ / k_div = 1 and λ / (ln2 · k_div) =
#: 1/ln2 ≈ 1.44 — not 1. A ratio below it means more divisions were
#: counted than the growth accounts for, i.e. EXTRA divisions.
BALANCED_GROWTH_PER_DIVISION = 1.0 / float(np.log(2.0))

# Where a division is refused, and why at those thresholds: the one rule,
# `_helpers.division_refusal` (`_DIV_KEEP_FLOOR`, `_DIV_KEEP_RELATIVE_MIN`,
# `_DIV_MIN_CHECKED`). What a refusal blanks here stays here.

#: The division metrics blanked where a level is refused. The counts, the keep
#: fraction and the elongation rate stay: they are the evidence for the refusal.
_DIV_REFUSED_METRICS: tuple[str, ...] = (
    "rate_split",
    "rate_interdiv",
    "median_generation_time_h",
    "rate_split_validated",
    "elong_div_balance",
    "elong_div_balance_validated",
    "k_div_pooled",
    "k_div_validated_pooled",
)
#: The division-coupling figure's key to its coloured marks. Why they are a lower
#: bound (a merged mother passes validation; the tuning sweep; the
#: crop-border deletion) is on the wiki page's How to interpret, not
#: on the figure.
DIVISION_VALIDATION_CAVEAT = (
    "validated divisions are a lower bound on artefact removal, not a calibrated rate"
)


def _analyse_channel_csv(
    csv: Path,
    *,
    channel: str,
    position: int,
    cm: float,
    pixel_size_um: float,
    dt_h: float,
    orientation: ChamberAnchor | None = None,
    frame_minutes: Mapping[int, float] | None = None,
    chamber_depth_um: float = DEFAULT_CHAMBER_DEPTH_UM,
    reporters: tuple[str, ...] = (),
    long_cell_threshold_um: float = _DEFAULTS["long_cell_threshold_um"],
    interface_maps: Mapping[float, Mapping[tuple[int, int], bool]] | None = None,
) -> dict[str, pd.DataFrame]:
    """Compute the per-cell / per-track / per-division frames for one CSV.

    ``interface_maps`` is ``{distance µm: {(trackID, frame): at the interface}}``,
    keyed by THIS table's ids (`rekey_by_source_track`); each distance adds the
    circularity and the length of the cell-frames at the interface. An empty one is a channel with no proximity table in an experiment
    with interface scopes: its whole-chamber lengths are still read, for a scope
    that keeps it whole. ``None``: no interface scope, no lengths to set beside one.

    Reads only the columns each view needs (intersection with the file header),
    so an older CSV missing a column degrades that view to empty rather than
    raising. A table that cannot be read raises, so the run names its position
    as a failed read. Returns ``{"cells", "tracks", "pairs",
    "intensity"}`` (any may be empty).
    """
    empty = _empty_data()
    df = read_lineage_csv(
        csv,
        wanted=(
            _COL_TRACK,
            _COL_FRAME,
            _COL_LENGTH,
            _COL_WIDTH,
            _COL_SPLIT,
            _COL_MOTHER,
            _COL_GROWTH,
            _COL_INTENSITY,
            _COL_AREA,
            # The outline: absent from a table lineage built before it.
            _COL_PERIMETER,
            _COL_SOLIDITY,
            # Both provenance columns, or the restoration below is a NO-OP: the
            # reader hands this list to pandas as `usecols`, and
            # restore_track_identity returns the frame unchanged when
            # source_trackID is absent.
            _COL_Y,
            _COL_SEGMENT,
            _COL_SOURCE,
            # Division validation: the mask label and bounding box of
            # each row, and the daughters each dividing track names.
            *DIVISION_LINEAGE_COLUMNS,
            # The reporters' three columns, only under fluorescence_is_expression;
            # an off run reads exactly the columns it always did.
            *(c for name in reporters for c in reporter_columns(name)),
        ),
        required=(_COL_TRACK,),
        # A table that cannot be read fails this position, by name, never "no
        # rows".
        raise_unreadable=True,
    )
    if df is None:
        return empty

    # Validated on the table AS READ: a daughter's persistence counts every one
    # of its jump-gate segments (the sweep's definition), while the divisions it
    # is applied to are the pre-jump ones counted below.
    division_verdicts = (
        validate_divisions(df, lineage_files(csv.parent))
        if _COL_SPLIT in df.columns
        else None
    )
    # The small-daughter shape of each recorded division: counted
    # beside the verdicts, never part of them.
    small_daughter = small_daughter_divisions(df)
    # This runner measures single-cell IDENTITY — size homeostasis, division and
    # generation times, mother->daughter heritability — so it takes only the segment
    # before the first area jump, re-keyed to the original lineage trackID (the split
    # policy renumbers trackID, which would break every trackID_mother link).
    # The cell-number rate over the WHOLE table as read — every cell, every
    # segment — before the pre-jump restriction below.
    population = _population_row(
        df,
        channel=channel,
        position=position,
        cm=cm,
        pixel_size_um=pixel_size_um,
        dt_h=dt_h,
        frame_minutes=frame_minutes,
    )
    # The split's first frame, from the table AS READ (every segment): k_div is
    # counted from `_KDIV_SPLIT_START_FRAMES` after it.
    _all_frames = pd.to_numeric(df[_COL_FRAME], errors="coerce")
    kdiv_from = (
        float(_all_frames.min()) + _KDIV_SPLIT_START_FRAMES
        if _all_frames.notna().any()
        else None
    )
    # The cohort / complete-tree view needs each cell's area at fixed times on
    # the table AS READ, with its segment, because a post-jump leaf is
    # incomplete.
    tree_areas = _tree_area_rows(
        df, channel=channel, position=position, cm=cm, dt_h=dt_h
    )
    # The reporters' cell-frames, on the table AS READ like the two above:
    # expression is a per-cell-frame measurement, and the pre-jump restriction
    # below would drop the cell-frames of every post-jump segment.
    reporter_rows = _reporter_rows(
        df, reporters=reporters, channel=channel, position=position, cm=cm
    )
    # Their totals, summed through divisions per lineage and differenced along
    # each track, on the table as read for the same reason.
    reporter_total = _reporter_total_rows(
        df,
        reporters=reporters,
        channel=channel,
        position=position,
        cm=cm,
        pixel_size_um=pixel_size_um,
        dt_h=dt_h,
        frame_minutes=frame_minutes,
    )
    # Size per frame, on the table AS READ for the same reason.
    size_frames = _size_frame_rows(
        df,
        channel=channel,
        position=position,
        cm=cm,
        pixel_size_um=pixel_size_um,
        long_cell_threshold_um=long_cell_threshold_um,
    )
    # Circularity per frame, on the table AS READ for the same reason.
    circularity_frames = _circularity_frame_rows(
        df, channel=channel, position=position, cm=cm
    )
    # The same per frame for the cell-frames at the interface at each distance,
    # every frame of the chamber kept, so a frame with none there counts as such.
    interface_frames = (
        _interface_frame_rows(
            df,
            interface_maps,
            _circularity_frame_rows,
            channel=channel,
            position=position,
            cm=cm,
        )
        if interface_maps and circularity_frames is not None
        else None
    )
    # Cell length the same way, only where a scope will read it: the
    # whole chamber has its own length views.
    length_rows = partial(
        _length_frame_rows,
        pixel_size_um=pixel_size_um,
        long_cell_threshold_um=long_cell_threshold_um,
    )
    length_frames = (
        length_rows(df, channel=channel, position=position, cm=cm)
        if interface_maps is not None
        else None
    )
    length_interface = (
        _interface_frame_rows(
            df, interface_maps, length_rows, channel=channel, position=position, cm=cm
        )
        if interface_maps and length_frames is not None
        else None
    )
    df = restore_track_identity(df, pre_jump_only=True)
    if df.empty:
        return empty

    out = dict(empty)
    if population is not None:
        out["population"] = population
    out["tree_areas"] = tree_areas
    if reporter_rows is not None:
        out["reporter"] = reporter_rows
    if reporter_total is not None:
        out["reporter_total"] = reporter_total
    if size_frames is not None:
        out["size_frames"] = size_frames
    if circularity_frames is not None:
        out["circularity_frames"] = circularity_frames
    if interface_frames is not None:
        out["circularity_interface_frames"] = interface_frames
    if length_frames is not None:
        out["length_frames"] = length_frames
    if length_interface is not None:
        out["length_interface_frames"] = length_interface

    # (1) Per-cell length (filamentation / shape), paired with the signed
    # per-window growth at the cell-frame level so growth-vs-length can be
    # hexbinned (review Part 3 viz-gap 2). growth is optional (older CSV).
    if _COL_LENGTH in df.columns:
        cell_df = pd.DataFrame(
            {
                "channel": channel,
                "position": position,
                "level": cm,
                "length_um": pd.to_numeric(df[_COL_LENGTH], errors="coerce")
                * pixel_size_um,
            }
        )
        if _COL_GROWTH in df.columns:
            cell_df["growth"] = pd.to_numeric(
                df[_COL_GROWTH], errors="coerce"
            ).to_numpy(dtype=float)
        # Biomass per cell-frame, for the filamentation section's biomass
        # fractions and weighted length distribution. Optional.
        if _COL_AREA in df.columns:
            cell_df["area_um2"] = (
                pd.to_numeric(df[_COL_AREA], errors="coerce").to_numpy(dtype=float)
                * pixel_size_um
                * pixel_size_um
            )
        cell_df = cell_df[cell_df["length_um"] > 0].dropna(subset=["length_um"])
        if not cell_df.empty:
            out["cells"] = cell_df

    # (1b) Per-cell-frame fluorescence intensity + its signed per-window growth
    # (physiology). The last measured-but-unused per-cell column family; paired
    # with growth at the cell-frame level so the intensity↔growth relationship
    # can be correlated. growth is optional (an older CSV may lack it).
    if _COL_INTENSITY in df.columns:
        intensity = pd.to_numeric(df[_COL_INTENSITY], errors="coerce")
        idata: dict[str, Any] = {
            "channel": channel,
            "position": position,
            "level": cm,
            "intensity_mean": intensity.to_numpy(dtype=float),
        }
        if _COL_GROWTH in df.columns:
            idata["growth"] = pd.to_numeric(df[_COL_GROWTH], errors="coerce").to_numpy(
                dtype=float
            )
        idf = pd.DataFrame(idata).dropna(subset=["intensity_mean"])
        if not idf.empty:
            out["intensity"] = idf

    # (2) Per-track aggregates (division, generation time, elongation).
    track_rows: list[dict[str, Any]] = []
    autocorr_rows: list[dict[str, Any]] = []
    growth_by_track: dict[int, float] = {}
    mother_by_track: dict[int, int] = {}
    px2 = pixel_size_um * pixel_size_um
    has_split = _COL_SPLIT in df.columns
    has_mother = _COL_MOTHER in df.columns
    has_growth = _COL_GROWTH in df.columns
    has_area = _COL_AREA in df.columns
    frame_no = pd.to_numeric(df[_COL_FRAME], errors="coerce")
    window_last = float(frame_no.max()) if frame_no.notna().any() else None
    # Every column the track loop reads, as numbers once for the table; a track
    # is then its rows' positions (`_TrackRows`). Tracks in the order a
    # groupby yields them, rows in table order; a row with no track id is in none.
    numbers, sort_keys = _numeric_columns(
        df,
        (
            _COL_FRAME,
            _COL_AREA,
            _COL_GROWTH,
            _COL_SPLIT,
            _COL_MOTHER,
            _COL_Y,
            "trackID_d1",
            "trackID_d2",
        ),
    )
    track_ids = df[_COL_TRACK].to_numpy()
    group_no = (
        pd.to_numeric(df.groupby(_COL_TRACK).ngroup(), errors="coerce")
        .fillna(-1)
        .to_numpy(dtype=np.int64)
    )
    by_group = np.argsort(group_no, kind="stable")
    by_group = by_group[group_no[by_group] >= 0]
    starts = np.flatnonzero(np.diff(group_no[by_group], prepend=-1))
    tracks = [
        _TrackRows(numbers, sort_keys, rows)
        for rows in (np.split(by_group, starts[1:]) if by_group.size else [])
    ]
    # Every track's R² at once, by its place in ``tracks``.
    r2_by_track = _log_area_r2_by_track(tracks) if has_area else None
    for k, track in enumerate(tracks):
        try:
            tid_int = int(track_ids[track.first_row])
        except (TypeError, ValueError):
            continue
        n_frames = int(len(track))
        gr = _per_track_growth(track) if has_growth else float("nan")
        growth_by_track[tid_int] = gr
        # Track-QC metrics (review Part 3 viz-gap 4: how much data each estimate
        # rests on). R² of the per-track log(area)-vs-frame fit (the growth fit
        # quality) and the negative-window fraction (the data the positive-only
        # filter of §1.1 discards).
        r_squared = float(r2_by_track[k]) if r2_by_track is not None else float("nan")
        neg_window_frac = (
            _negative_window_fraction(track) if has_growth else float("nan")
        )
        divided = False
        split_frame_no: float | None = None
        # The daughters this track's division names (original trackIDs), so a
        # daughter's birth verdict is taken only from the division that named it.
        named: dict[str, float] = {"trackID_d1": _NAN, "trackID_d2": _NAN}
        if has_split:
            split_rows = track.numbers(_COL_SPLIT) == 1
            divided = bool(split_rows.any())
            if divided:
                split_f = track.numbers(_COL_FRAME)[split_rows]
                split_f = split_f[~np.isnan(split_f)]
                if split_f.size:
                    split_frame_no = float(split_f.max())
                for col in named:
                    if track.has(col):
                        d = track.numbers(col)[split_rows]
                        d = d[~np.isnan(d)]
                        if d.size:
                            named[col] = float(d[-1])
        mother_id = 0
        if has_mother:
            m = track.numbers(_COL_MOTHER)
            m = m[~np.isnan(m)]
            if m.size:
                mother_id = int(m[0])
                mother_by_track[tid_int] = mother_id
        # (D2) Size homeostasis needs a fully observed cycle: born from a division and
        # dividing. Only then are birth and division size real and not the movie's
        # boundary. Founders and tracks that never divide get NaN.
        #
        # A cycle spans at least _CYCLE_MIN_FRAMES frames. A track born and
        # dividing on one frame is no cell cycle: a filament shedding a pole fragment, a
        # merged cluster resolving, or a long cell's second septum. It is
        # counted, never used as a cycle.
        birth_frame = _first_observed_frame(track)
        recorded_cycle = bool(divided and mother_id and split_frame_no is not None)
        one_frame_cycle = bool(
            recorded_cycle
            and np.isfinite(birth_frame)
            and split_frame_no is not None
            and split_frame_no - birth_frame + 1 < _CYCLE_MIN_FRAMES
        )
        full_cycle = recorded_cycle and not one_frame_cycle
        if has_area and full_cycle:
            birth_um2, division_um2, added_um2 = _track_size_homeostasis(
                track, split_frame=split_frame_no, px2=px2
            )
        else:
            birth_um2 = division_um2 = added_um2 = float("nan")
        # (D3) Growth-resumption lag, with why it is NaN when it is: a lag that
        # cannot be measured (birth unobserved, or the cell never resumes) must
        # not be readable as a lag of zero.
        lag_time_h, lag_status = (
            _track_lag_time(track, threshold=_LAG_GROWTH_THRESHOLD, dt_h=dt_h)
            if has_growth
            else (float("nan"), "unobservable")
        )
        # (D1) Within-track growth autocorrelation (one row per lag).
        if has_growth:
            for lag, acf in _track_growth_autocorr(track, _AUTOCORR_MAX_LAG):
                autocorr_rows.append(
                    {
                        "channel": channel,
                        "position": position,
                        "level": cm,
                        "trackID": tid_int,
                        "lag": lag,
                        "acf": acf,
                    }
                )
        end_fate, end_depth_um = (
            _track_end_fate(
                track,
                divided=bool(divided),
                window_last=window_last,
                orientation=orientation,
                pixel_size_um=pixel_size_um,
                chamber_depth_um=chamber_depth_um,
            )
            if has_split
            else ("unknown", _NAN)
        )
        # Division validation verdict: None for a track that did not
        # divide; NaN fail flags wherever the criteria were not evaluated.
        div_verdict: dict[str, Any] = {}
        if divided:
            div_verdict = (
                {"division_check": "unvalidated"}
                if division_verdicts is None
                else division_verdicts.get(tid_int, {"division_check": "unverifiable"})
            )
        track_rows.append(
            {
                "channel": channel,
                "position": position,
                "level": cm,
                "trackID": tid_int,
                "mother_id": mother_id,
                "growth_rate": gr,
                # The λ of growth per division, as the tuning sweep defined
                # it: summed over tracks, the mean per-window growth over
                # the same cell-frames whose hours k_div divides by — not the mean of
                # per-track means, which weights a 3-frame track like a 300-frame one.
                **_growth_window_sum(track, has_growth, counted_from=kdiv_from),
                "n_frames": n_frames,
                "divided": bool(divided),
                # What k_div counts: this track's cell-frames from the
                # split's frame f0 + _KDIV_SPLIT_START_FRAMES on, and its division
                # only when it happens there. `n_frames` / `divided` stay whole: the
                # cycle views and the track QC read them.
                "n_frames_kdiv": (
                    int((track.numbers(_COL_FRAME) >= kdiv_from).sum())
                    if kdiv_from is not None
                    else n_frames
                ),
                "divided_kdiv": bool(
                    divided
                    and (
                        kdiv_from is None
                        or (split_frame_no is not None and split_frame_no >= kdiv_from)
                    )
                ),
                # Availability, carried per track so the aggregations below can tell "no
                # division happened" from "division could not be observed". An
                # older lineage CSV without `split` makes every `divided` False, and without
                # `split`/`trackID_mother`/`area` every `birth_size_um2` NaN — both of which
                # read downstream as a measured zero. Per ROW, not per run: a re-processed
                # experiment can hold old and current CSVs at different positions.
                "division_observable": bool(has_split),
                "cycle_observable": bool(has_split and has_mother and has_area),
                # The cycle's frames and whether it is a RECORDED full cycle (born
                # from a recorded division and dividing itself); `_add_cycle_validity`
                # then asks whether both of its divisions are VALID.
                "birth_frame": birth_frame,
                "division_frame": split_frame_no
                if split_frame_no is not None
                else _NAN,
                # Where a track that did not divide is censored (`_generation_time`).
                "last_frame": _last_observed_frame(track),
                "full_cycle": full_cycle,
                "one_frame_cycle": one_frame_cycle,
                **named,
                "r_squared": r_squared,
                "neg_window_frac": neg_window_frac,
                "birth_size_um2": birth_um2,
                "division_size_um2": division_um2,
                "added_size_um2": added_um2,
                "lag_time_h": lag_time_h,
                "lag_status": lag_status,
                # Sampling-bias context. Any estimate restricted to fully-observed
                # tracks (D2 size homeostasis, D1 heritability) is drawn from the
                # tracks that did not end early, and a track ends early mostly by
                # TRACKING LOSS inside the chamber, not by leaving through the one
                # exit (42-58% vs 4-9% of tracks) — and loss hits short
                # cells 2-4x more often per frame. Carrying depth, residence and how
                # the track ended lets that skew be measured instead of assumed away.
                "depth_um": _track_depth_um(
                    track, orientation, pixel_size_um, chamber_depth_um
                ),
                "residence_frames": int(n_frames),
                "end_fate": end_fate,
                "end_depth_um": end_depth_um,
                "division_check": div_verdict.get("division_check"),
                "division_small_daughter": (
                    float(tid_int in small_daughter) if divided else _NAN
                ),
                **{
                    col: (float(div_verdict[col]) if col in div_verdict else _NAN)
                    for col in (
                        "division_fail_containment",
                        "division_fail_persistence",
                        "division_fail_remerge",
                    )
                },
            }
        )
    cycle_ok: dict[int, bool] = {}
    cycle_full: dict[int, bool] = {}
    cycle_chk: dict[int, bool] = {}
    desc_ok: dict[int, bool] = {}
    desc_rec: dict[int, bool] = {}
    desc_chk: dict[int, bool] = {}
    if track_rows:
        tracks_df = _add_cycle_validity(pd.DataFrame(track_rows))
        out["tracks"] = tracks_df
        ids = tracks_df["trackID"].astype(int).tolist()
        cycle_ok = dict(
            zip(ids, tracks_df["cycle_validated"].astype(bool), strict=True)
        )
        cycle_full = dict(zip(ids, tracks_df["full_cycle"].astype(bool), strict=True))
        cycle_chk = dict(
            zip(ids, tracks_df["cycle_checkable"].astype(bool), strict=True)
        )
        desc_ok = dict(
            zip(ids, tracks_df["descendant_validated"].astype(bool), strict=True)
        )
        desc_rec = dict(
            zip(ids, tracks_df["descendant_recorded"].astype(bool), strict=True)
        )
        desc_chk = dict(
            zip(ids, tracks_df["descendant_checkable"].astype(bool), strict=True)
        )
    if autocorr_rows:
        out["autocorr"] = pd.DataFrame(autocorr_rows)

    # (3) Mother→daughter growth pairs (heritability). trackIDs are unique within
    # a (position, channel), so pairing is resolved locally here. Every pair is
    # kept, with whether it counts: RECORDED when the mother is a
    # recorded full cycle and the daughter was born from her recorded division,
    # CHECKABLE when all their divisions were checked, VALIDATED when the mother's
    # cycle and the daughter's birth are validated, and the daughter's own
    # division too IF she divides. The daughter need not complete a cycle: that
    # selection inflated r (see `_add_cycle_validity`).
    if mother_by_track and growth_by_track:
        pair_rows: list[dict[str, Any]] = []
        for tid_int, mom in mother_by_track.items():
            if mom not in growth_by_track:
                continue
            d_gr = growth_by_track.get(tid_int, float("nan"))
            m_gr = growth_by_track.get(mom, float("nan"))
            if np.isnan(d_gr) or np.isnan(m_gr):
                continue
            pair_rows.append(
                {
                    "channel": channel,
                    "position": position,
                    "level": cm,
                    "mother_id": mom,
                    "daughter_id": tid_int,
                    "mother_gr": m_gr,
                    "daughter_gr": d_gr,
                    "pair_recorded": bool(
                        cycle_full.get(mom) and desc_rec.get(tid_int)
                    ),
                    "pair_checkable": bool(
                        cycle_chk.get(mom) and desc_chk.get(tid_int)
                    ),
                    "pair_validated": bool(cycle_ok.get(mom) and desc_ok.get(tid_int)),
                }
            )
        if pair_rows:
            out["pairs"] = pd.DataFrame(pair_rows)

    return out


def _as_frame_map(series: Any) -> dict[int, float]:
    """``{frame: value}`` from a frame-indexed Series."""
    return dict(
        zip(
            series.index.to_numpy().astype(int).tolist(),
            series.to_numpy().astype(float).tolist(),
            strict=True,
        )
    )


def _reporter_rows(
    df: pd.DataFrame,
    *,
    reporters: tuple[str, ...],
    channel: str,
    position: int,
    cm: Any,
) -> pd.DataFrame | None:
    """The reporters' cell-frames, long: one row per (cell-frame, reporter), or None.

    ``channel`` is the TRACKED channel (Phase), so the sparse-channel gate and the
    cell-type grouping keep matching the table's own rows; ``reporter`` names the
    fluorescence channel. Each row carries the cell's raw mean, every background
    (``background_<bg>``, one per `REPORTER_BACKGROUNDS` entry) and the cell minus
    each (``expression_minus_<bg>``), plus the signed per-window growth for the
    expression-vs-growth view. A frame the export could not measure (NaN) is left
    out, never read as zero. There is no bleed-through correction in any column. A reporter whose
    columns the table lacks is skipped here; the driver refused such a table
    before any worker ran.
    """
    if not reporters or _COL_FRAME not in df.columns:
        return None
    frame = pd.to_numeric(df[_COL_FRAME], errors="coerce")
    growth = (
        pd.to_numeric(df[_COL_GROWTH], errors="coerce")
        if _COL_GROWTH in df.columns
        else pd.Series(np.nan, index=df.index)
    )
    parts: list[pd.DataFrame] = []
    for name in reporters:
        if not set(reporter_columns(name)) <= set(df.columns):
            continue
        expr = expression_columns(df, name)
        raw = pd.to_numeric(df[reporter_columns(name)[0]], errors="coerce")
        keep = (raw.notna() & frame.notna()).to_numpy()
        if not keep.any():
            continue
        parts.append(
            pd.DataFrame(
                {
                    "channel": channel,
                    "reporter": name,
                    "position": position,
                    "level": cm,
                    "frame": frame[keep].to_numpy(dtype=float).astype(np.int64),
                    "raw": raw[keep].to_numpy(dtype=float),
                    **{
                        _background_value_column(bg): pd.to_numeric(
                            df[reporter_background_column(name, bg)],
                            errors="coerce",
                        )[keep].to_numpy(dtype=float)
                        for bg in REPORTER_BACKGROUNDS
                    },
                    **{
                        expression_value_column(bg): expr[expression_value_column(bg)][
                            keep
                        ].to_numpy(dtype=float)
                        for bg in REPORTER_BACKGROUNDS
                    },
                    "growth": growth[keep].to_numpy(dtype=float),
                }
            )
        )
    return pd.concat(parts, ignore_index=True) if parts else None


def _untracked_share(n_untracked: Any, n_tracked: Any) -> float:
    """``lineage_untracked_share``: the untracked branches over the
    tracked cells plus the untracked branches, NaN with neither."""
    n = float(n_untracked) + float(n_tracked)
    return float(n_untracked) / n if n > 0 else _NAN


def _reporter_total_rows(
    df: pd.DataFrame,
    *,
    reporters: tuple[str, ...],
    channel: str,
    position: int,
    cm: Any,
    pixel_size_um: float,
    dt_h: float,
    frame_minutes: Mapping[int, float] | None = None,
) -> pd.DataFrame | None:
    """One row per (reporter, frame): total fluorescence per lineage, and its rate.

    A cell's total is its mean minus each background (`expression_columns`) times its
    mask area in µm², on every jump-gate segment. There is no
    bleed-through correction.

    Lineage: a founder is a track on the table's first frame with no mother in the
    table. ``lineage_total_minus_<bg>`` is the median over founders of the sum over
    their tracked descendants (user 2026-11-22). A branch is tracked while on
    its pre-jump segment, or once divided into two daughters in the table. Any other
    branch leaves the sum and is never readmitted. An unmeasured tracked cell blanks its
    founder there. ``lineage_untracked_share`` counts a lost branch once, a lower bound
    on the missing cells.

    Rate: ``rate_minus_<bg>`` is the median of d(total)/dt along each track segment
    (`along_track_rate`), never across a division, on the `frame_hours` clock. Returns
    None without the needed columns.
    """
    if not reporters or not {_COL_FRAME, _COL_AREA, _COL_TRACK} <= set(df.columns):
        return None
    present = [r for r in reporters if set(reporter_columns(r)) <= set(df.columns)]
    if not present:
        return None
    frame = pd.to_numeric(df[_COL_FRAME], errors="coerce")
    known_frames = sorted(int(f) for f in frame.dropna().unique())
    if not known_frames:
        return None
    hs, _src = frame_hours(known_frames, frame_minutes, float(dt_h) * 60.0)
    hour_of = dict(zip(known_frames, hs, strict=True))
    hours = frame.map(hour_of).to_numpy(dtype=float)
    area = (
        pd.to_numeric(df[_COL_AREA], errors="coerce").to_numpy(dtype=float)
        * pixel_size_um
        * pixel_size_um
    )
    # [(reporter, background, total per row, rate per row)]
    totals: list[tuple[str, str, np.ndarray, np.ndarray]] = []
    for name in present:
        both = expression_columns(df, name)
        for bg in REPORTER_BACKGROUNDS:
            total = both[expression_value_column(bg)].to_numpy(dtype=float) * area
            totals.append((name, bg, total, along_track_rate(df, total, hours=hours)))

    # The genealogy, on the original ids (every segment kept, index unchanged).
    restored = restore_track_identity(df, pre_jump_only=False)
    ids = pd.to_numeric(restored[_COL_TRACK], errors="coerce")
    seg = (
        pd.to_numeric(df[_COL_SEGMENT], errors="coerce").fillna(0)
        if _COL_SEGMENT in df.columns
        else pd.Series(0.0, index=df.index)
    )
    mothers = (
        pd.to_numeric(df[_COL_MOTHER], errors="coerce")
        if _COL_MOTHER in df.columns
        else pd.Series(_NAN, index=df.index)
    )
    keyed = (ids.notna() & frame.notna()).to_numpy()
    id_arr = ids.to_numpy(dtype=float)
    fr_arr = frame.to_numpy(dtype=float)
    seg_arr = seg.to_numpy(dtype=float)
    known = {int(i) for i in id_arr[keyed]}
    values = np.column_stack([t[2] for t in totals])
    at: dict[tuple[int, int], tuple[float, np.ndarray]] = {}
    for i in np.flatnonzero(keyed):
        at.setdefault((int(id_arr[i]), int(fr_arr[i])), (seg_arr[i], values[i]))
    # Each division: its frame and its two named daughters (original ids).
    division: dict[int, tuple[float, tuple[int, int] | None]] = {}
    if _COL_SPLIT in df.columns:
        split = pd.to_numeric(df[_COL_SPLIT], errors="coerce").to_numpy()
        d1 = (
            pd.to_numeric(df["trackID_d1"], errors="coerce").to_numpy(dtype=float)
            if "trackID_d1" in df.columns
            else np.full(len(df), _NAN)
        )
        d2 = (
            pd.to_numeric(df["trackID_d2"], errors="coerce").to_numpy(dtype=float)
            if "trackID_d2" in df.columns
            else np.full(len(df), _NAN)
        )
        for i in np.flatnonzero(keyed & (split == 1)):
            tid, f = int(id_arr[i]), float(fr_arr[i])
            if tid in division and division[tid][0] >= f:
                continue
            pair = (
                (int(d1[i]), int(d2[i]))
                if np.isfinite(d1[i]) and np.isfinite(d2[i])
                else None
            )
            division[tid] = (f, pair)
    # The founders are the roots on the table's first frame, as in the lineage-tree
    # view: a root appearing later is a track whose mother link was lost, or a
    # cell come into view, not the start of a lineage.
    mother_of: dict[int, float] = {}
    for tid, mother in zip(
        id_arr[keyed], mothers.to_numpy(dtype=float)[keyed], strict=True
    ):
        mother_of.setdefault(int(tid), mother)
    start = known_frames[0]
    roots = sorted(
        tid
        for (tid, f) in at
        if f == start
        and not (
            np.isfinite(m := mother_of.get(tid, _NAN)) and m != 0 and int(m) in known
        )
    )

    # Per founder, the branches found untracked at an earlier frame: they stay
    # out, so a track back after a gap, or what it divides into, is never
    # readmitted (a jump-gated mother's division may be a merged mask resolving).
    untracked: dict[int, set[int]] = {root: set() for root in roots}

    def lineage_sum(root: int, t: int) -> tuple[np.ndarray, int, int]:
        """The tree's summed totals over its tracked cells at frame *t*, with the
        number of tracked cells and of untracked branches there."""
        gone = untracked[root]
        stack, acc = [root], np.zeros(values.shape[1])
        n_tracked = n_untracked = 0
        while stack:
            node = stack.pop()
            if node in gone:
                n_untracked += 1
                continue
            hit = at.get((node, t))
            if hit is not None:
                # Only segment 0 is pre-jump, as `restore_track_identity` keeps it:
                # a later segment may be a merged mask, and a -1 fragment (too short
                # to fit) may lie on either side of a jump.
                if hit[0] == 0:
                    acc = acc + hit[1]  # a NaN member stays NaN
                    n_tracked += 1
                else:
                    gone.add(node)
                    n_untracked += 1
                continue
            div_frame, pair = division.get(node, (_NAN, None))
            if div_frame < t and pair is not None and all(d in known for d in pair):
                stack.extend(pair)
            else:
                gone.add(node)
                n_untracked += 1
        return acc, n_tracked, n_untracked

    rows: list[dict[str, Any]] = []
    for t in known_frames:
        sums = []
        n_cells = n_branches = 0
        for root in roots:
            got, n_tracked, n_gone = lineage_sum(root, t)
            if n_tracked:
                sums.append(got)
                n_cells += n_tracked
                n_branches += n_gone
        stacked = np.vstack(sums) if sums else np.empty((0, values.shape[1]))
        this = fr_arr == t
        per_reporter: dict[str, dict[str, Any]] = {}
        for col, (name, bg, _total, rate) in enumerate(totals):
            row = per_reporter.setdefault(
                name,
                {
                    "channel": channel,
                    "reporter": name,
                    "position": position,
                    "level": cm,
                    "frame": t,
                    "hours": hour_of[t],
                    "n_lineages": len(roots),
                    "n_lineages_tracked": len(sums),
                    "n_lineage_cells_tracked": n_cells,
                    "n_lineage_branches_untracked": n_branches,
                    "lineage_untracked_share": _untracked_share(n_branches, n_cells),
                },
            )
            lin = stacked[:, col]
            lin = lin[np.isfinite(lin)]
            cell = rate[this]
            cell = cell[np.isfinite(cell)]
            row[f"n_lineages_tracked_minus_{bg}"] = int(lin.size)
            row[f"lineage_total_minus_{bg}"] = (
                float(np.median(lin)) if lin.size else _NAN
            )
            row[f"n_rate_minus_{bg}"] = int(cell.size)
            row[f"rate_minus_{bg}"] = float(np.median(cell)) if cell.size else _NAN
        rows.extend(per_reporter.values())
    return pd.DataFrame(rows) if rows else None


def _size_frame_rows(
    df: pd.DataFrame,
    *,
    channel: str,
    position: int,
    cm: Any,
    pixel_size_um: float,
    long_cell_threshold_um: float,
) -> pd.DataFrame | None:
    """Cell size per frame of one position × channel, or None.

    Length (major axis, µm) always; area (µm²) and width (minor axis, µm) where
    the table carries them, NaN otherwise. Width beside length says whether an
    area change is cells lengthening or widening. Read from the table AS READ, every jump-gate segment: a time course is the
    population present at each frame, and the pre-jump restriction the shape
    summary uses drops a growing share of it as the split goes on (measured on
    20250911 `starvedDrug`: 42-96% of cell-frames kept per quarter, the median 0.1-0.16
    µm shorter, the p95 up to 0.8 µm shorter). So these numbers need not match
    ``singlecell_shape_summary``. Aggregated here, in the worker, so the driver
    holds one row per frame, not one per cell-frame.
    """
    if _COL_LENGTH not in df.columns or _COL_FRAME not in df.columns:
        return None
    frame = pd.to_numeric(df[_COL_FRAME], errors="coerce")
    length = pd.to_numeric(df[_COL_LENGTH], errors="coerce") * pixel_size_um
    keep = (frame.notna() & length.notna() & (length > 0)).to_numpy()
    if not keep.any():
        return None

    def _column(name: str, scale: float) -> np.ndarray:
        if name not in df.columns:
            return np.full(int(keep.sum()), np.nan)
        return (
            pd.to_numeric(df[name], errors="coerce")[keep].to_numpy(dtype=float) * scale
        )

    cells = pd.DataFrame(
        {
            "frame": frame[keep].to_numpy(dtype=float).astype(np.int64),
            "length_um": length[keep].to_numpy(dtype=float),
            "area_um2": _column(_COL_AREA, pixel_size_um * pixel_size_um),
            "width_um": _column(_COL_WIDTH, pixel_size_um),
        }
    )
    cells["long"] = cells["length_um"] > float(long_cell_threshold_um)
    # Before the track's first jump: the rows `restore_track_identity` keeps
    # (segment 0, or a table the gate never segmented). A post-jump segment can be
    # two cells merged, so the pre-jump twins below sit beside every-cell values
    # as the check on them, never in their place.
    seg = (
        pd.to_numeric(df[_COL_SEGMENT], errors="coerce")[keep].fillna(0)
        if _COL_SEGMENT in df.columns
        else pd.Series(0, index=df.index[keep])
    )
    cells["pre_jump"] = seg.to_numpy() == 0
    by_frame = cells.groupby("frame")
    g = by_frame["length_um"]
    a = by_frame["area_um2"]
    out = pd.DataFrame(
        {
            "n_cells": g.size(),
            "mean_length_um": g.mean(),
            "median_length_um": g.median(),
            "q25_length_um": g.quantile(0.25),
            "q75_length_um": g.quantile(0.75),
            "p95_length_um": g.quantile(0.95),
            "long_cell_fraction": by_frame["long"].mean(),
            "mean_area_um2": a.mean(),
            "median_area_um2": a.median(),
            "q25_area_um2": a.quantile(0.25),
            "q75_area_um2": a.quantile(0.75),
            "p95_area_um2": a.quantile(0.95),
            "median_width_um": by_frame["width_um"].median(),
        }
    )
    pre = cells[cells["pre_jump"]].groupby("frame")
    out["post_jump_fraction"] = 1.0 - by_frame["pre_jump"].mean()
    out["n_cells_pre_jump"] = pre.size().reindex(out.index).fillna(0).astype(np.int64)
    for col, stat in (
        ("median_length_um", "median"),
        ("p95_length_um", 0.95),
        ("median_area_um2", "median"),
        ("p95_area_um2", 0.95),
    ):
        src = "length_um" if "length" in col else "area_um2"
        values = pre[src].median() if stat == "median" else pre[src].quantile(stat)
        out[f"{col}_pre_jump"] = values.reindex(out.index)
    out["long_cell_fraction_pre_jump"] = pre["long"].mean().reindex(out.index)
    out = out.reset_index()
    out.insert(0, "level", cm)
    out.insert(0, "position", position)
    out.insert(0, "channel", channel)
    return out


#: Circularity is 4 pi area / perimeter^2 of a cell's mask outline: 1 is a
#: disc and it falls toward 0 as a cell lengthens (about 0.69 for a capped rod three
#: times as long as wide, 0.28 at ten). Both are lineage's columns, in pixels, so
#: the ratio needs no pixel size. A worker bins each frame's values at this width,
#: so the driver holds one histogram per (channel, position, frame), not a row per
#: cell-frame; the table's quantiles are read off it, good to this width.
CIRCULARITY_BIN_WIDTH = 0.005
#: The binned range. A pixel outline measures a small cell's perimeter short, so a
#: few values pass 1; those above the top are counted apart (``n_above_range``).
CIRCULARITY_MAX = 1.2
#: The ridges' smoothing: a Gaussian of this standard deviation, in circularity.
CIRCULARITY_RIDGE_BANDWIDTH = 0.025
#: The fewest cell-frames a ridge is drawn from. Each ridge is scaled to its own
#: area, so a few dozen cell-frames would draw as tall as a few hundred thousand;
#: a chamber below it is named on its baseline instead.
RIDGE_MIN_CELL_FRAMES = 100
#: The over-time figure cuts a split's frames into this many equal windows,
#: because shape can drift through a split and a ridge pooled over it mixes
#: early and late cells; on a co-culture experiment of 2026-12-16 one chamber's
#: median moved by about a quarter of the range within one split.
RIDGE_TIME_WINDOWS = 3
_CIRC_BINS = np.linspace(
    0.0, CIRCULARITY_MAX, round(CIRCULARITY_MAX / CIRCULARITY_BIN_WIDTH) + 1
)
_SOLIDITY_BINS = np.linspace(0.0, 1.0, round(1.0 / CIRCULARITY_BIN_WIDTH) + 1)
#: The per-(channel, position, window) table's window names, whole split first.
_RIDGE_WINDOW_NAMES = ("whole_split", "first_third", "middle_third", "last_third")
#: Cell length at the interface is binned per frame the same way: the
#: major axis in µm, at this width, up to this length. Longer cells are counted
#: apart (``n_above_range``) and still ranked, so a quantile past the top is blank,
#: never too short.
LENGTH_BIN_WIDTH_UM = 0.05
LENGTH_MAX_UM = 30.0
#: The length ridges' smoothing: a Gaussian of this standard deviation, in µm.
LENGTH_RIDGE_BANDWIDTH_UM = 0.15
#: The length axis ends at the longest drawn distribution's quantile at this share,
#: so one chamber's filaments do not flatten every ridge.
LENGTH_AXIS_SHARE = 0.98
_LENGTH_BINS = np.linspace(
    0.0, LENGTH_MAX_UM, round(LENGTH_MAX_UM / LENGTH_BIN_WIDTH_UM) + 1
)


def _circularity_frame_rows(
    df: pd.DataFrame,
    *,
    channel: str,
    position: int,
    cm: Any,
    selected: pd.Series | None = None,
) -> pd.DataFrame | None:
    """One position x channel's circularity and solidity, binned per frame.

    ``selected`` (a boolean Series on ``df``'s index) counts and bins only its
    True cell-frames while keeping a row for every frame the table holds, with
    zero counts where none is selected (an interface subset).

    ``None`` when the table carries no ``perimeter`` (lineage built it before the
    outline was measured). Every cell-frame of the table as read, every jump-gate
    segment, like the size time course: a distribution of the cells present. A
    cell-frame with no positive perimeter (a one-pixel object) is counted in
    ``n_unmeasured`` and binned nowhere. Each row carries ``circularity_counts``
    and ``solidity_counts``, integer histograms over ``_CIRC_BINS`` and
    ``_SOLIDITY_BINS``.
    """
    if _COL_PERIMETER not in df.columns or _COL_FRAME not in df.columns:
        return None
    if _COL_AREA not in df.columns:
        return None
    frame = pd.to_numeric(df[_COL_FRAME], errors="coerce")
    area = pd.to_numeric(df[_COL_AREA], errors="coerce")
    perimeter = pd.to_numeric(df[_COL_PERIMETER], errors="coerce")
    solidity = (
        pd.to_numeric(df[_COL_SOLIDITY], errors="coerce")
        if _COL_SOLIDITY in df.columns
        else pd.Series(np.nan, index=df.index)
    )
    present = frame.notna() & area.notna() & (area > 0)
    if not present.any():
        return None
    measured = present & perimeter.notna() & (perimeter > 0)
    circ = 4.0 * np.pi * area / perimeter.where(measured) ** 2
    chosen = (
        pd.Series(True, index=df.index)
        if selected is None
        else selected.reindex(df.index, fill_value=False).astype(bool)
    )
    rows = []
    for fr, idx in frame[present].groupby(frame[present]).groups.items():
        pick = chosen.loc[idx]
        sel = measured.loc[idx] & pick
        c = circ.loc[idx][sel].to_numpy(dtype=float)
        sol = solidity.loc[idx][sel].to_numpy(dtype=float)
        sol = sol[np.isfinite(sol)]
        rows.append(
            {
                "frame": int(fr),
                "n_cells": int(pick.sum()),
                "n_unmeasured": int((pick & ~measured.loc[idx]).sum()),
                "n_above_range": int((c > CIRCULARITY_MAX).sum()),
                "circularity_counts": np.histogram(
                    c[c <= CIRCULARITY_MAX], bins=_CIRC_BINS
                )[0].astype(np.int32),
                "solidity_counts": np.histogram(
                    np.clip(sol, 0.0, 1.0), bins=_SOLIDITY_BINS
                )[0].astype(np.int32),
            }
        )
    out = pd.DataFrame(rows)
    out.insert(0, "level", cm)
    out.insert(0, "position", position)
    out.insert(0, "channel", channel)
    return out


def _length_frame_rows(
    df: pd.DataFrame,
    *,
    channel: str,
    position: int,
    cm: Any,
    pixel_size_um: float,
    long_cell_threshold_um: float,
    selected: pd.Series | None = None,
) -> pd.DataFrame | None:
    """One position x channel's cell length (µm, major axis), binned per frame; ``selected`` as in `_circularity_frame_rows`.

    ``None`` when the table carries no length. The cell-frames of
    `_size_frame_rows`: every jump-gate segment of the table as read, those with a
    positive length. ``length_counts`` is an integer histogram over
    ``_LENGTH_BINS`` and ``n_long`` counts the cells above
    ``long_cell_threshold_um``.
    """
    if _COL_LENGTH not in df.columns or _COL_FRAME not in df.columns:
        return None
    frame = pd.to_numeric(df[_COL_FRAME], errors="coerce")
    length = pd.to_numeric(df[_COL_LENGTH], errors="coerce") * pixel_size_um
    present = frame.notna() & length.notna() & (length > 0)
    if not present.any():
        return None
    chosen = (
        pd.Series(True, index=df.index)
        if selected is None
        else selected.reindex(df.index, fill_value=False).astype(bool)
    )
    rows = []
    for fr, idx in frame[present].groupby(frame[present]).groups.items():
        um = length.loc[idx][chosen.loc[idx]].to_numpy(dtype=float)
        rows.append(
            {
                "frame": int(fr),
                "n_cells": int(um.size),
                "n_long": int((um > long_cell_threshold_um).sum()),
                "n_above_range": int((um > LENGTH_MAX_UM).sum()),
                # One frame's cells never fill 16 bits, and there are more bins here
                # than circularity has.
                "length_counts": np.histogram(
                    um[um <= LENGTH_MAX_UM], bins=_LENGTH_BINS
                )[0].astype(np.uint16),
            }
        )
    out = pd.DataFrame(rows)
    out["long_cell_threshold_um"] = float(long_cell_threshold_um)
    out.insert(0, "level", cm)
    out.insert(0, "position", position)
    out.insert(0, "channel", channel)
    return out


def _interface_frame_rows(
    df: pd.DataFrame,
    interface_maps: Mapping[float, Mapping[tuple[int, int], bool]],
    frame_rows: Callable[..., pd.DataFrame | None],
    *,
    channel: str,
    position: int,
    cm: Any,
) -> pd.DataFrame | None:
    """``frame_rows`` (`_circularity_frame_rows` or `_length_frame_rows`) of the
    cell-frames at the interface, one block per distance with its ``distance_um``.

    A cell-frame is selected when its ``(trackID, frame)`` is True in that
    distance's map; one the proximity table never measured is not, as in
    `interface_verdicts`. The keys must be this table's own ids: the caller
    passes the verdicts through `rekey_by_source_track`.
    """
    if _COL_TRACK not in df.columns or _COL_FRAME not in df.columns:
        return None
    track = pd.to_numeric(df[_COL_TRACK], errors="coerce")
    frame = pd.to_numeric(df[_COL_FRAME], errors="coerce")
    ok = track.notna() & frame.notna()
    keys = list(
        zip(track[ok].astype(int).tolist(), frame[ok].astype(int).tolist(), strict=True)
    )
    blocks = []
    for distance in sorted(interface_maps):
        verdict = interface_maps[distance]
        selected = pd.Series(False, index=df.index)
        selected.loc[ok] = [bool(verdict.get(k, False)) for k in keys]
        rows = frame_rows(
            df, channel=channel, position=position, cm=cm, selected=selected
        )
        if rows is None:
            continue
        rows.insert(3, "distance_um", float(distance))
        blocks.append(rows)
    return pd.concat(blocks, ignore_index=True) if blocks else None


def _binned_quantiles(
    counts: np.ndarray, edges: np.ndarray, qs: Sequence[float]
) -> list[float]:
    """Quantiles of binned values, by linear interpolation within the bin."""
    total = float(counts.sum())
    if total <= 0:
        return [float("nan")] * len(qs)
    cum = np.concatenate([[0.0], np.cumsum(counts, dtype=float)]) / total
    out = []
    for q in qs:
        # The first edge the cumulative share reaches q at; the bin before it
        # holds the q-th value (a run of empty bins never does).
        side = "left" if q > 0 else "right"  # q = 0: the first non-empty bin
        i = int(np.clip(np.searchsorted(cum, q, side=side), 1, len(cum) - 1))
        lo, hi = cum[i - 1], cum[i]
        frac = 0.0 if hi <= lo else (q - lo) / (hi - lo)
        out.append(float(edges[i - 1] + frac * (edges[i] - edges[i - 1])))
    return out


def _window_counts(rows: pd.DataFrame, column: str, edges: np.ndarray) -> np.ndarray:
    """The per-frame histograms of ``column`` summed over ``rows``."""
    if rows.empty:
        return np.zeros(len(edges) - 1, dtype=np.int64)
    return np.sum(np.stack(rows[column].to_numpy()), axis=0)


def _circularity_summary(rows: pd.DataFrame) -> dict[str, Any]:
    """The circularity and solidity columns of one window's row."""
    circ = _window_counts(rows, "circularity_counts", _CIRC_BINS)
    sol = _window_counts(rows, "solidity_counts", _SOLIDITY_BINS)
    n_above = int(rows["n_above_range"].sum())
    n = int(circ.sum()) + n_above
    q05, q25, q50, q75, q95 = _binned_quantiles(
        circ, _CIRC_BINS, (0.05, 0.25, 0.5, 0.75, 0.95)
    )
    s05, s50 = _binned_quantiles(sol, _SOLIDITY_BINS, (0.05, 0.5))
    above_one = circ[_CIRC_BINS[1:] > 1.0 + 1e-9].sum() + n_above
    return {
        "n_unmeasured": int(rows["n_unmeasured"].sum()),
        "circularity_median": q50,
        "circularity_q25": q25,
        "circularity_q75": q75,
        "circularity_p05": q05,
        "circularity_p95": q95,
        "share_above_1": float(above_one) / n if n else float("nan"),
        "solidity_median": s50,
        "solidity_p05": s05,
    }


def _length_quantiles(
    counts: np.ndarray, n_above: int, qs: Sequence[float]
) -> list[float]:
    """Length quantiles with the ``n_above`` cell-frames past the binned range
    ranked above it: one that falls among them is NaN."""
    return _binned_quantiles(
        np.append(counts, n_above), np.append(_LENGTH_BINS, np.nan), qs
    )


def _length_summary(rows: pd.DataFrame) -> dict[str, Any]:
    """The length columns of one window's row."""
    counts = _window_counts(rows, "length_counts", _LENGTH_BINS)
    n_above = int(rows["n_above_range"].sum())
    n = int(counts.sum()) + n_above
    q05, q25, q50, q75, q95 = _length_quantiles(
        counts, n_above, (0.05, 0.25, 0.5, 0.75, 0.95)
    )
    return {
        "n_above_range": n_above,
        "length_median_um": q50,
        "length_q25_um": q25,
        "length_q75_um": q75,
        "length_p05_um": q05,
        "length_p95_um": q95,
        "long_cell_fraction": float(rows["n_long"].sum()) / n if n else float("nan"),
        "long_cell_threshold_um": (
            float(rows["long_cell_threshold_um"].iloc[0]) if len(rows) else float("nan")
        ),
    }


#: ``{interface scope: True | why none}`` in the whole chamber's split record, one
#: key per measurement: which scope's files the split owes.
_CIRCULARITY_SCOPES_KEY = "circularity_scopes"
_LENGTH_SCOPES_KEY = "length_scopes"


@dataclass(frozen=True)
class _RidgeMetric:
    """One per-cell-frame measurement drawn as a ridge per chamber: what
    `_plot_ridges` and the interface scopes need to know of it."""

    #: The stem of its files (``singlecell_<name>_ridges``), its histogram column
    #: (``<name>_counts``) and its buckets (``<name>[_interface]_frames``).
    name: str
    #: How a log line and a stale reason name it.
    noun: str
    xlabel: str
    edges: np.ndarray
    bin_width: float
    bandwidth: float
    #: The unit after a bandwidth on the figure, with its space.
    unit: str
    #: One window's table columns from its per-frame rows.
    summary: Callable[[pd.DataFrame], dict[str, Any]]
    median_column: str
    bin_column: str
    #: Why a table without its column gives nothing, for the record.
    unmeasured: str
    scopes_key: str
    #: The x axis' top; None fits it to the drawn distributions.
    x_max: float | None = None
    #: Table the whole chamber's median beside an interface one: for a measurement
    #: the whole chamber has no such table of.
    whole_median: bool = False

    @property
    def files(self) -> tuple[str, ...]:
        return (
            f"singlecell_{self.name}_positions.csv",
            f"singlecell_{self.name}_ridges.png",
            f"singlecell_{self.name}_ridges_over_time.png",
        )


_CIRCULARITY = _RidgeMetric(
    name="circularity",
    noun="circularity",
    xlabel="Circularity (0 = elongated, 1 = circle)",
    edges=_CIRC_BINS,
    bin_width=CIRCULARITY_BIN_WIDTH,
    bandwidth=CIRCULARITY_RIDGE_BANDWIDTH,
    unit="",
    summary=_circularity_summary,
    median_column="circularity_median",
    bin_column="circularity_bin_width",
    unmeasured="no perimeter in the lineage tables",
    scopes_key=_CIRCULARITY_SCOPES_KEY,
    x_max=1.1,
)
_LENGTH = _RidgeMetric(
    name="length",
    noun="cell length",
    xlabel="Cell length (µm)",
    edges=_LENGTH_BINS,
    bin_width=LENGTH_BIN_WIDTH_UM,
    bandwidth=LENGTH_RIDGE_BANDWIDTH_UM,
    unit=" µm",
    summary=_length_summary,
    median_column="length_median_um",
    bin_column="length_bin_width_um",
    unmeasured="no cell length in the lineage tables",
    scopes_key=_LENGTH_SCOPES_KEY,
    whole_median=True,
)
#: What each interface scope's ``single_cell/`` holds, in the order it is drawn.
_INTERFACE_METRICS: tuple[_RidgeMetric, ...] = (_CIRCULARITY, _LENGTH)


def _population_row(
    df: pd.DataFrame,
    *,
    channel: str,
    position: int,
    cm: Any,
    pixel_size_um: float,
    dt_h: float,
    frame_minutes: Mapping[int, float] | None = None,
) -> pd.DataFrame | None:
    """One row: this table's cell-number growth rate, or None.

    Built with the same door growth_analysis uses (``cell_number_rate``) from the
    table as read: summed area and cell count per frame, and the area-weighted
    per-window rates summed per middle frame. None when the table has no frame,
    area or growth column. On the position's recorded frame times where the
    export has them, like growth_analysis' column.
    """
    if not {_COL_FRAME, _COL_AREA, _COL_GROWTH} <= set(df.columns):
        return None
    frame = pd.to_numeric(df[_COL_FRAME], errors="coerce")
    area = pd.to_numeric(df[_COL_AREA], errors="coerce")
    rate = pd.to_numeric(df[_COL_GROWTH], errors="coerce")
    ok = frame.notna() & area.gt(0)
    if not ok.any():
        return None
    by_frame = pd.DataFrame({"f": frame[ok].astype(int), "a": area[ok]}).groupby("f")[
        "a"
    ]
    w = ok & rate.notna() & np.isfinite(rate)
    sums = (
        pd.DataFrame(
            {
                "f": frame[w].astype(int),
                "wr": (area * rate)[w],
                "w": area[w],
            }
        )
        .groupby("f")[["wr", "w"]]
        .sum()
    )
    cols = cell_number_rate(
        _as_frame_map(by_frame.sum()),
        _as_frame_map(by_frame.size()),
        {
            int(k): (float(wr), float(w))
            for k, wr, w in zip(
                sums.index.to_numpy(),
                sums["wr"].to_numpy(dtype=float),
                sums["w"].to_numpy(dtype=float),
                strict=True,
            )
        },
        frame_interval_min=float(dt_h) * 60.0,
        pixel_size_um=pixel_size_um,
        frame_minutes=frame_minutes,
    )
    return pd.DataFrame(
        [
            {
                "channel": channel,
                "position": position,
                "level": cm,
                CELL_NUMBER_METRIC: cols[CELL_NUMBER_METRIC],
                "mean_cell_area_log_slope": cols["mean_cell_area_log_slope"],
            }
        ]
    )


def _single_cell_analysis_job(
    job: tuple[int, Path],
    *,
    cm_map: dict[int, float],
    channels: tuple[str, ...],
    pixel_size_um: float,
    dt_h: float,
    split_token: str = ROOT_SPLIT_TOKEN,
    orientations: dict[int, ChamberAnchor] | None = None,
    frame_minutes: Mapping[int, Mapping[int, float]] | None = None,
    chamber_depth_um: float = DEFAULT_CHAMBER_DEPTH_UM,
    reporters: tuple[str, ...] = (),
    long_cell_threshold_um: float = _DEFAULTS["long_cell_threshold_um"],
    interface_cuts: Mapping[float, float] | None = None,
) -> dict[str, pd.DataFrame]:
    """Module-level (picklable) worker: analyse one position×split.

    ``interface_cuts`` (``{distance µm: partner-fraction cut}``, the scopes
    growth_analysis wrote) judges each channel's cell-frames through
    `interface_verdicts` for the interface circularity and length; a channel with no proximity table is named in ``interface_skips``.

    ``split_token`` restricts each channel's lineage to a single split (``rich`` /
    ``poor`` / … or ``ROOT_SPLIT_TOKEN`` for an unsplit experiment) so a multi-split
    timelapse is analysed one split at a time, not collapsed to whichever split
    ``resolve_midap_like_dir`` happens to pick.
    """
    pos_num, pos_dir = job
    cm = cm_map.get(pos_num, float("nan"))
    cells: list[pd.DataFrame] = []
    tracks: list[pd.DataFrame] = []
    pairs: list[pd.DataFrame] = []
    intensity: list[pd.DataFrame] = []
    autocorr: list[pd.DataFrame] = []
    population: list[pd.DataFrame] = []
    tree_areas: list[pd.DataFrame] = []
    reporter_rows: list[pd.DataFrame] = []
    reporter_total: list[pd.DataFrame] = []
    size_frames: list[pd.DataFrame] = []
    circularity_frames: list[pd.DataFrame] = []
    interface_frames: list[pd.DataFrame] = []
    length_frames: list[pd.DataFrame] = []
    length_interface: list[pd.DataFrame] = []
    interface_skips: list[dict[str, Any]] = []
    for ch in channels:
        lin = split_lineage(pos_dir, ch, split_token, log=logger)
        if lin is None or not lin.updated_csv.exists():
            continue
        maps: dict[float, Mapping[tuple[int, int], bool]] | None = None
        if interface_cuts:
            # The one interface rule, judged on this split's cell-frames (a cut
            # of a whole movie: its window only), keyed by the label stack's ids;
            # re-keyed onto the rate table's segments for lookup.
            verdicts = interface_verdicts(
                lin, sorted(interface_cuts), dict(interface_cuts)
            )
            if verdicts is None:
                maps = {}
                interface_skips.append(
                    {"channel": ch, "position": pos_num, "reason": "no_proximity_table"}
                )
            else:
                maps = {
                    d: rekey_by_source_track(m, lin.updated_csv)
                    for d, m in verdicts.items()
                }
        parts = _analyse_channel_csv(
            lin.updated_csv,
            channel=ch,
            position=pos_num,
            cm=cm,
            pixel_size_um=pixel_size_um,
            dt_h=dt_h,
            orientation=(orientations or {}).get(pos_num),
            frame_minutes=(frame_minutes or {}).get(pos_num),
            chamber_depth_um=chamber_depth_um,
            reporters=reporters,
            long_cell_threshold_um=long_cell_threshold_um,
            interface_maps=maps,
        )
        for bucket, frame in (
            (cells, "cells"),
            (tracks, "tracks"),
            (pairs, "pairs"),
            (intensity, "intensity"),
            (autocorr, "autocorr"),
            (population, "population"),
            (tree_areas, "tree_areas"),
            (reporter_rows, "reporter"),
            (size_frames, "size_frames"),
            (reporter_total, "reporter_total"),
            (circularity_frames, "circularity_frames"),
            (interface_frames, "circularity_interface_frames"),
            (length_frames, "length_frames"),
            (length_interface, "length_interface_frames"),
        ):
            if not parts[frame].empty:
                bucket.append(parts[frame])

    def _cat(frames: list[pd.DataFrame]) -> pd.DataFrame:
        return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()

    return {
        "cells": _cat(cells),
        "tracks": _cat(tracks),
        "pairs": _cat(pairs),
        "intensity": _cat(intensity),
        "autocorr": _cat(autocorr),
        "population": _cat(population),
        "tree_areas": _cat(tree_areas),
        "reporter": _cat(reporter_rows),
        "size_frames": _cat(size_frames),
        "reporter_total": _cat(reporter_total),
        "circularity_frames": _cat(circularity_frames),
        "circularity_interface_frames": _cat(interface_frames),
        "length_frames": _cat(length_frames),
        "length_interface_frames": _cat(length_interface),
        "interface_skips": pd.DataFrame(interface_skips),
    }


def _load_single_cell_data(
    source_dir: Path,
    cm_map: dict[int, float],
    channels: tuple[str, ...],
    pixel_size_um: float,
    dt_h: float,
    config: Mapping[str, Any],
    progress_callback: ProgressCallback | None,
    *,
    max_positions: int | None = None,
    split_token: str = ROOT_SPLIT_TOKEN,
    frame_minutes: Mapping[int, Mapping[int, float]] | None = None,
    reporters: tuple[str, ...] = (),
    long_cell_threshold_um: float = _DEFAULTS["long_cell_threshold_um"],
    interface_cuts: Mapping[float, float] | None = None,
) -> tuple[dict[str, pd.DataFrame], list[int]]:
    """Gather per-cell / per-track / per-division data across positions.

    Position-parallel via ``run_jobs_parallel``. Returns merged frames keyed
    ``cells`` / ``tracks`` / ``pairs`` (any may be empty when no lineage CSVs or
    no relevant columns are present), and the positions that could not be read:
    a split that lost one leaves no record to resume from, and the run fails. The positions are
    `analysis_positions`': ``positions.selected`` narrows the tracked tree.
    """
    tracking_root = _resolve_tracking_root(source_dir)
    if tracking_root is None:
        return _empty_data(), []
    pos_entries = analysis_positions(config, tracking_root).entries
    if max_positions is not None:
        pos_entries = pos_entries[:max_positions]
    if not pos_entries:
        return _empty_data(), []

    results, failures = run_jobs_parallel(
        pos_entries,
        partial(
            _single_cell_analysis_job,
            cm_map=cm_map,
            channels=channels,
            pixel_size_um=pixel_size_um,
            dt_h=dt_h,
            split_token=split_token,
            frame_minutes=frame_minutes,
            reporters=reporters,
            long_cell_threshold_um=long_cell_threshold_um,
            interface_cuts=dict(interface_cuts or {}),
            # Resolved once on the main thread: it needs the config's crop/stab
            # rects, which the workers don't carry.
            chamber_depth_um=_chamber_depth_um(config),
            orientations={
                pos_num: orient
                for pos_num, pos_dir in pos_entries
                if (orient := chamber_anchor(config, pos_dir.name)) is not None
            },
        ),
        config=config,
        ram_per_job_bytes=_SINGLE_CELL_RAM_PER_JOB_BYTES,
        on_result=lambda job, _res: _emit(
            progress_callback,
            f"Read single-cell data: {display_position_number(config, job[0])}",
        ),
        progress_callback=progress_callback,
        dashboard_title=f"single_cell_analysis · {split_token}",
    )
    for job, exc in failures:
        logger.warning(
            "Single-cell read failed for %s: %s",
            display_position_number(config, job[0]),
            exc,
        )

    merged: dict[str, pd.DataFrame] = {}
    for key in _DATA_KEYS:
        frames = [
            r[key]
            for r in results
            if isinstance(r, dict)
            and isinstance(r.get(key), pd.DataFrame)
            and not r[key].empty
        ]
        merged[key] = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    return merged, sorted({int(job[0]) for job, _exc in failures})


# ---------------------------------------------------------------------------
# Plotting helpers
# ---------------------------------------------------------------------------


# This runner's own output files. Used to clear a previous run's leftovers before
# writing, so a RENAMED output (the filename follows the bound factor's slug) does
# not leave the old name sitting beside the new one. Measured on the 2026-07-22 experiment after
# the vs-cm -> vs-medium rename: 10 stale PNGs remained, and the stale ones were
# the BLANK "vs Cm" figures — a reader saw both and could not tell which was
# current. Only this runner's own patterns are removed; anything a user dropped in
# the directory is untouched.
_OUTPUT_GLOBS: tuple[str, ...] = (
    "singlecell_*.png",
    "singlecell_*.csv",
)


def _save_if_drawn(
    fig: plt.Figure,
    ax: plt.Axes,
    path: Path,
    written: list[str],
    *,
    uninformative: str | None = None,
) -> None:
    """Save a figure only if something was actually plotted on it.

    Every vs-dose view here builds a figure, calls ``_ci_line`` per channel, then
    saves. ``_ci_line`` skips on a categorical axis — so on a Medium-grouped
    experiment this wrote **10 empty figures titled "vs Cm" with an x-axis
    labelled "Chloramphenicol concentration (µM)"** (measured on the 2026-07-22 experiment,
    which has no Cm at all). An empty plot asserting a dose axis reads as "we
    measured Cm and found nothing", which is worse than no plot: it is a
    statement about an experiment that was never run. A figure that cannot be
    drawn is not written.
    """
    if not (ax.lines or ax.collections or ax.patches or ax.images):
        logger.info("Nothing drawn — not writing %s", path.name)
        plt.close(fig)
        return
    _save_figure_atomic(fig, path, dpi=PLOT_DPI, uninformative=uninformative)
    plt.close(fig)
    written.append(path.name)


def _ci_line(
    ax: plt.Axes,
    per_pos: pd.DataFrame,
    value_col: str,
    channel: str,
    colour: str,
    levels: list[Any],
) -> None:
    """Plot mean ± 95% CI (positions as replicates) of ``value_col`` per level.

    A **per-level statistic**, so it is drawn on a categorical axis too — the
    mean over five medium names is as meaningful as over four Cm doses. Skipping
    it there (an over-application of the dose-response rule) left this runner
    writing blank figures. A numeric axis keeps true numeric spacing; a
    categorical one is drawn at evenly-spaced tick positions.
    """
    numeric = axis_is_numeric(per_pos)
    grp = per_pos.groupby("level")[value_col]
    # `levels` is required and must be shared by every channel of the figure
    # (`_shared_levels`). An order taken from one channel's own rows would draw its
    # points at another channel's levels when the channels do not hold the same ones. Do
    # not give it a default: a caller that forgot it would do that
    # silently.
    if not levels:
        return
    keys: Any = np.array(levels, dtype=float) if numeric else levels
    means = grp.mean().reindex(keys).to_numpy(dtype=float)
    stds = grp.std(ddof=1).reindex(keys).to_numpy(dtype=float)
    ns = grp.count().reindex(keys).to_numpy(dtype=float)
    ci = _ci95_across_positions(stds, ns)
    x: Any = keys if numeric else range(len(levels))
    # Markers only on a categorical axis — see growth_movies: joining named
    # levels with a line claims an ordering the axis does not have.
    ax.errorbar(
        x,
        means,
        yerr=ci,
        fmt="o-" if numeric else "o",
        capsize=3,
        label=str(channel),  # legend-label-exempt: callers pass channel_legend(...)
        color=colour,
    )
    if not numeric:
        ax.set_xticks(range(len(levels)))
        ax.set_xticklabels([str(v) for v in levels])
        fit_category_ticks(ax, levels)


def _shared_levels(df: pd.DataFrame) -> list[Any]:
    """Level ordering shared by every channel in a figure.

    Must be derived from the WHOLE frame, never one channel's rows: a mixed
    experiment has levels one channel does not appear in, and a per-channel
    ordering silently shifts that channel's points onto the wrong level.
    """
    if "level" not in df.columns:
        return []
    numeric = axis_is_numeric(df)
    return sorted(df["level"].dropna().unique(), key=(float if numeric else str))


def _plot_filamentation(
    axis: GroupAxis | None,
    cells: pd.DataFrame,
    out: Path,
    filament_percentile: float,
    color_map: dict[str, str],
    *,
    suffix: str = "",
) -> list[str]:
    """Cell length and filamented fraction against the grouping axis.

    A cell is filamented when it is longer than the ``filament_percentile`` of its
    channel's lengths at level 0. Figures show the mean ± 95% CI over positions.
    ``singlecell_shape_summary`` holds the statistics pooled per (channel, level). A
    growth-against-length figure per channel is added when the cells carry a growth
    rate.

    The threshold needs a numeric axis with a level 0, and rows of that channel there.
    Without them the threshold and the fraction are NaN, and ``filament_basis`` gives
    the reason. Never write a fraction of 0 there: it would read as "none were
    filamented". The length views and length statistics do not need the
    threshold and are still written.

    Returns the written file names.
    """
    if cells.empty or "length_um" not in cells.columns:
        return []
    written: list[str] = []
    df = cells.dropna(subset=["level", "length_um"]).copy()
    if df.empty:
        return []

    # Does this experiment supply a legitimate control level at all? The level-0
    # reading is stated in `filament_basis` rather than assumed silently, because
    # "0" is a zero level only on a numeric axis.
    numeric_axis = axis_is_numeric(df)
    level_num = pd.to_numeric(df["level"], errors="coerce") if numeric_axis else None
    has_control = bool(
        numeric_axis and level_num is not None and (level_num == 0).any()
    )
    if not numeric_axis:
        no_control_reason = "no control level: the grouping axis is categorical"
    elif not has_control:
        no_control_reason = "no control level: the axis has no level 0"
    else:
        no_control_reason = "no control rows for this channel at level 0"

    # Per-channel zero-level filament threshold (data-driven).
    thresholds: dict[str, float] = {}
    if has_control and level_num is not None:
        for ch, cdf in df.assign(_lvl=level_num).groupby(df["channel"].astype(str)):
            ctrl = cdf[cdf["_lvl"] == 0]["length_um"]
            if not ctrl.empty:
                thresholds[str(ch)] = float(np.percentile(ctrl, filament_percentile))
    if not thresholds:
        logger.info(
            "Filamentation not measurable (%s) — writing the length views and the "
            "shape summary without it",
            no_control_reason,
        )
    # NaN, not False, where there is no threshold: a mean over these must come out
    # unavailable rather than zero.
    # `.astype(float)`: an empty threshold map yields an all-NaN OBJECT column,
    # which will not compare against the float lengths.
    thr = df["channel"].astype(str).map(thresholds).astype(float)
    df["is_filament"] = np.where(
        thr.notna(), (df["length_um"] > thr).to_numpy(dtype=float), np.nan
    )

    # Per-position values for CI line plots.
    per_pos = (
        df.groupby(["channel", "level", "position"])
        .agg(
            median_length_um=("length_um", "median"),
            filament_fraction=("is_filament", "mean"),
        )
        .reset_index()
    )

    fig, ax = plt.subplots(figsize=(7, 5))
    levels = _shared_levels(per_pos)
    for ch in sorted(per_pos["channel"].astype(str).unique()):
        sub = per_pos[per_pos["channel"].astype(str) == ch]
        _ci_line(
            ax,
            sub,
            "median_length_um",
            channel_legend(color_map, ch),
            channel_colour(color_map, ch),
            levels,
        )
    _apply_plot_style(
        ax,
        xlabel=axis_label(axis),
        ylabel="Median cell length (µm)",
        title=f"Cell length (filamentation){axis_vs_phrase(axis)}",
    )
    ax.legend(fontsize=9)
    fig.tight_layout()
    _save_if_drawn(
        fig, ax, out / f"singlecell_length_vs_{axis_slug(axis)}{suffix}.png", written
    )

    # Only channels that HAVE a baseline are drawn. A channel without one has an
    # all-NaN fraction, and `errorbar` still creates a line and a legend entry for
    # it — a curve at nothing, indistinguishable from a measured nothing.
    if thresholds:
        fig, ax = plt.subplots(figsize=(7, 5))
        levels = _shared_levels(per_pos)
        for ch in sorted(per_pos["channel"].astype(str).unique()):
            if ch not in thresholds:
                logger.info(
                    "Filamentation for %s omitted from the figure (%s)",
                    ch,
                    no_control_reason,
                )
                continue
            sub = per_pos[per_pos["channel"].astype(str) == ch]
            _ci_line(
                ax,
                sub,
                "filament_fraction",
                channel_legend(color_map, ch),
                channel_colour(color_map, ch),
                levels,
            )
        _apply_plot_style(
            ax,
            xlabel=axis_label(axis),
            ylabel=(
                f"Filamented fraction (length > {filament_percentile:g}th pct "
                "of the axis's zero level)"
            ),
            title=f"Filamentation{axis_vs_phrase(axis)}",
        )
        ax.legend(fontsize=9)
        fig.tight_layout()
        _save_if_drawn(
            fig,
            ax,
            out / f"singlecell_filament_fraction_vs_{axis_slug(axis)}{suffix}.png",
            written,
        )

    # Growth-vs-length hexbin (review Part 3 viz-gap 2): the cell-frame density of
    # signed per-window growth against cell length, per channel. Best-effort —
    # only when the per-cell growth was paired (an older CSV without growth skips
    # it). Shows whether long (filamenting) cells still grow or are arrested.
    if "growth" in df.columns:
        for ch in sorted(df["channel"].astype(str).unique()):
            gdf = df[df["channel"].astype(str) == ch].dropna(subset=["growth"])
            x = gdf["length_um"].to_numpy(dtype=float)
            y = gdf["growth"].to_numpy(dtype=float)
            if x.size < 3:
                continue
            try:
                pr, _ = pearsonr(x, y)
            except (ValueError, FloatingPointError):
                pr = float("nan")
            fig, ax = plt.subplots(figsize=(6.5, 5))
            hb = ax.hexbin(x, y, gridsize=40, cmap="viridis", mincnt=1, bins="log")
            fig.colorbar(hb, ax=ax, label="Cell-frames (log scale)")
            ax.axhline(0.0, color="#bbbbbb", linewidth=0.6)
            _apply_plot_style(
                ax,
                xlabel="Cell length (µm)",
                ylabel="Per-window growth (h⁻¹, signed)",
                y_from_zero=True,
                title=f"{channel_legend(color_map, ch)} growth vs length\n{_pearson_caption(pr, x.size)}",
            )
            fig.tight_layout()
            fname = f"singlecell_growth_vs_length_{ch}{suffix}.png"
            _save_figure_atomic(fig, out / fname, dpi=PLOT_DPI)
            plt.close(fig)
            written.append(fname)

    # Pooled per (channel, Cm) summary.
    rows: list[dict[str, Any]] = []
    # Grouped once (first-appearance order, NaN levels kept as empty groups exactly
    # as the previous per-pair scans produced them) instead of K full-table scans.
    for key, grp in df.groupby(
        [df["channel"].astype(str), df["level"]], sort=False, dropna=False
    ):
        ch, cm = cast(tuple[Any, Any], key)
        if pd.isna(cm):
            grp = grp.iloc[0:0]
        lengths = grp["length_um"].to_numpy(dtype=float)
        rows.append(
            {
                "channel": ch,
                "level": cm,
                "n": int(lengths.size),
                "median_length_um": float(np.median(lengths)),
                "mean_length_um": float(np.mean(lengths)),
                "filament_threshold_um": thresholds.get(ch, float("nan")),
                "filament_fraction": float(grp["is_filament"].mean()),
                # What the fraction was measured against, or why it could not be.
                # A blank threshold with a 0 fraction is unreadable; a stated reason
                # is the difference between "none were filamented" and "we could not
                # tell".
                "filament_basis": (
                    f"{filament_percentile:g}th pct of this channel at level 0"
                    if ch in thresholds
                    else no_control_reason
                ),
            }
        )
    if rows:
        summary = pd.DataFrame(rows).sort_values(["channel", "level"])
        save_csv_atomic(
            out / f"singlecell_shape_summary{suffix}.csv",
            name_axis_columns(summary, axis),
            index=False,
        )
        written.append(f"singlecell_shape_summary{suffix}.csv")
    return written


# ---------------------------------------------------------------------------
# Filamentation section: is filamentation affecting my numbers?
# ---------------------------------------------------------------------------

#: The Cm 0 MEDIAN cell length (µm) of a drug-sensitive prototroph over the
#: corpus, the reference of the two sensitivity thresholds. Fixed rather than
#: derived from the configured threshold so the rows reproduce the filamentation study's
#: T5, 5.36 / 8.04 µm, whatever the primary threshold is set to; a
#: runner-internal reference, not a knob.
_LONG_CELL_REFERENCE_MEDIAN_UM = 2.68
_LONG_CELL_SENSITIVITY_MULTIPLES: tuple[float, ...] = (2.0, 3.0)
#: Length bins (µm) for growth-by-length, the filamentation study's;
#: the last is open.
_FILAMENT_LENGTH_BINS: tuple[float, ...] = (0, 2, 3, 4, 5, 6, 8, 10, 15, 25, np.inf)
#: A (channel, level, bin) cell with fewer windows is tabulated but not drawn.
_FILAMENT_MIN_BIN_WINDOWS = 20
# In the long-mask check the pair was a drug-sensitive prototroph
# and an auxotroph, under Cm.
#: Measured on masks an AI agent scored blind, by eye: under the drug
#: 8 of 28 scorable long masks of one prototroph were two cells merged, against 2
#: of 45 of its auxotroph partner's. Travels with
#: every summary row of the section, because it changes how a fraction is read; the
#: text names no strain or drug, because every user's outputs carry it.
#: The figures leave it to the wiki's How to interpret.
FILAMENT_MERGE_CAVEAT = (
    "a long mask may be two cells merged (in one scored two-strain experiment, ~30% "
    "of one strain's long masks and ~4% of the other's), so a long-cell fraction can "
    "be overstated; check the long masks in the montage"
)


def _long_cell_thresholds(configured_um: float) -> list[tuple[str, float]]:
    """(basis, µm): the configured threshold, then the sensitivity rows."""
    return [
        ("configured", float(configured_um)),
        *(
            (f"{m:g}x_reference_median", m * _LONG_CELL_REFERENCE_MEDIAN_UM)
            for m in _LONG_CELL_SENSITIVITY_MULTIPLES
        ),
    ]


def _weighted_median(values: np.ndarray, weights: np.ndarray) -> float:
    ok = np.isfinite(values) & np.isfinite(weights) & (weights > 0)
    if not ok.any():
        return float("nan")
    v, w = values[ok], weights[ok]
    order = np.argsort(v)
    cum = np.cumsum(w[order])
    return float(v[order][np.searchsorted(cum, 0.5 * cum[-1])])


def _plot_filamentation_section(
    axis: GroupAxis | None,
    cells: pd.DataFrame,
    out: Path,
    long_cell_threshold_um: float,
    color_map: dict[str, str],
    *,
    suffix: str = "",
    tracks: pd.DataFrame | None = None,
    dt_h: float | None = None,
    population: pd.DataFrame | None = None,
    switch: _SwitchWindow | None = None,
) -> list[str]:
    """The filamentation section: is filamentation affecting the growth numbers?

    Beside the biomass-weighted growth rate growth_analysis reports,
    this is the EXPLANATION: how long the cells are, how much of the biomass
    sits in long cells, and how fast cells of each length grow. On an ABSOLUTE
    threshold (``long_cell_threshold_um``, default 4.08 µm), unlike the
    per-channel level-0 percentile of ``_plot_filamentation``, which reads ~5%
    for every strain by construction. Every fraction is also given at 2x and 3x
    the reference median (the sensitivity rows). Per-level statistics, so they
    are written on any grouping axis; a categorical level is never coerced.

    Rows are the pre-jump cell-frames this runner reads for every view (the
    split policy's post-jump segments may be merged masks). Given ``tracks`` and
    ``dt_h``, the section ends with the division-coupling view
    (``_plot_division_coupling``): growth per division, recorded vs validated.
    """
    need = {"level", "length_um", "area_um2", "channel", "position"}
    if cells.empty or not need <= set(cells.columns):
        logger.info(
            "Filamentation section skipped: the lineage tables carry no "
            "area column (older CSV)"
        )
        return []
    df = cells.dropna(subset=["level", "length_um", "area_um2"])
    df = df[df["area_um2"] > 0].copy()
    if df.empty:
        return []
    df["channel"] = df["channel"].astype(str)
    written: list[str] = []
    levels = _shared_levels(df)
    thresholds = _long_cell_thresholds(long_cell_threshold_um)

    # ---- Summary: lengths + long-cell fractions, per (channel, level, threshold)
    rows: list[dict[str, Any]] = []
    for (ch, lvl), grp in df.groupby(["channel", "level"], sort=False):
        lengths = grp["length_um"].to_numpy(dtype=float)
        area = grp["area_um2"].to_numpy(dtype=float)
        for basis, thr in thresholds:
            long = lengths > thr
            per_pos = (
                grp.assign(_long_area=np.where(long, area, 0.0))
                .groupby("position")[["_long_area", "area_um2"]]
                .sum()
            )
            rows.append(
                {
                    "channel": ch,
                    "level": lvl,
                    "threshold_basis": basis,
                    "threshold_um": round(thr, 4),
                    "n_cell_frames": int(lengths.size),
                    "n_positions": int(grp["position"].nunique()),
                    "median_length_um": float(np.median(lengths)),
                    "biomass_weighted_median_length_um": _weighted_median(
                        lengths, area
                    ),
                    "p95_length_um": float(np.percentile(lengths, 95)),
                    "long_cell_fraction_cells": float(long.mean()),
                    "long_cell_fraction_biomass": float(area[long].sum() / area.sum()),
                    # Positions weighted equally, the replication rule every level
                    # statistic here follows; the pooled column above weights by size.
                    "long_cell_fraction_biomass_position_mean": float(
                        (per_pos["_long_area"] / per_pos["area_um2"]).mean()
                    ),
                    "caveat": FILAMENT_MERGE_CAVEAT,
                }
            )
    if rows:
        summary = pd.DataFrame(rows).sort_values(["channel", "level", "threshold_um"])
        name = f"singlecell_filamentation_summary{suffix}.csv"
        save_csv_atomic(out / name, name_axis_columns(summary, axis), index=False)
        written.append(name)

    # ---- Long-cell biomass fraction vs level (configured threshold)
    thr = float(long_cell_threshold_um)
    per_pos = (
        df.assign(_long_area=np.where(df["length_um"] > thr, df["area_um2"], 0.0))
        .groupby(["channel", "level", "position"])[["_long_area", "area_um2"]]
        .sum()
        .reset_index()
    )
    per_pos["long_cell_biomass_fraction"] = per_pos["_long_area"] / per_pos["area_um2"]
    fig, ax = plt.subplots(figsize=(7, 5))
    for ch in sorted(per_pos["channel"].unique()):
        sub = per_pos[per_pos["channel"] == ch]
        _ci_line(
            ax,
            sub,
            "long_cell_biomass_fraction",
            channel_legend(color_map, ch),
            channel_colour(color_map, ch),
            levels,
        )
    _apply_plot_style(
        ax,
        xlabel=axis_label(axis),
        ylabel=f"Biomass in cells longer than {thr:g} µm (fraction)",
        title=f"Long-cell biomass fraction{axis_vs_phrase(axis)}",
    )
    ax.legend(fontsize=9)
    # No note under the figure-note rule: the merge caveat rides the
    # summary's `caveat` column and the wiki, and the threshold is on the y label.
    fig.tight_layout()
    _save_if_drawn(
        fig,
        ax,
        out
        / f"singlecell_filamentation_long_cell_biomass_vs_{axis_slug(axis)}{suffix}.png",
        written,
    )

    # ---- Biomass-weighted length distribution, one panel per channel
    channels = sorted(df["channel"].unique())
    colours = level_colours(levels)
    upper = float(min(max(np.percentile(df["length_um"], 99.5), thr * 2), 40.0))
    edges = np.linspace(0.0, upper, 60)
    fig, axes = plt.subplots(
        1, len(channels), figsize=(6.5 * len(channels), 4.8), squeeze=False
    )
    for ax, ch in zip(axes[0], channels, strict=True):
        chd = df[df["channel"] == ch]
        off_scale: list[str] = []
        for lvl in levels:
            g = chd[chd["level"] == lvl]
            if g.empty:
                continue
            # The tail beyond the axis is left OFF, and its biomass share is
            # stated: clipping it into the last bin drew a spike there that
            # reads as a population of cells of exactly that length.
            on = g["length_um"] <= upper
            share = float(g.loc[~on, "area_um2"].sum() / g["area_um2"].sum())
            if share >= 0.005:
                off_scale.append(f"{level_label(lvl, prefix='')}: {share:.0%}")
            # `density=True` over the on-scale cells alone would renormalise
            # the tail away; weight by the level's TOTAL biomass instead.
            ax.hist(
                g.loc[on, "length_um"],
                bins=edges,
                weights=g.loc[on, "area_um2"]
                / g["area_um2"].sum()
                / float(edges[1] - edges[0]),
                histtype="step",
                lw=1.4,
                color=colours[lvl],
                label=level_label(lvl, prefix=""),
            )
        ax.axvline(thr, color="0.3", ls="--", lw=1.0, label=f"{thr:g} µm threshold")
        if off_scale:
            ax.text(
                0.98,
                0.55,
                f"biomass beyond {upper:.1f} µm:\n" + "\n".join(off_scale),
                transform=ax.transAxes,
                ha="right",
                va="top",
                fontsize=7.5,
                color="0.35",
            )
        _apply_plot_style(
            ax,
            xlabel="Cell length (µm)",
            ylabel="Biomass density (area-weighted)",
            title=f"{channel_legend(color_map, ch)} — biomass-weighted length distribution",
        )
        ax.legend(fontsize=8, title=axis_title_suffix(axis), title_fontsize=8)
    fig.tight_layout()
    fname = f"singlecell_filamentation_length_distribution{suffix}.png"
    _save_figure_atomic(fig, out / fname, dpi=PLOT_DPI)
    plt.close(fig)
    written.append(fname)

    # ---- Growth by length bin (signed + positive-only per-window growth)
    if "growth" in df.columns:
        w = df.dropna(subset=["growth"]).copy()
        if not w.empty:
            labels = [
                f"{lo:g}-{hi:g}" if np.isfinite(hi) else f"≥{lo:g}"
                for lo, hi in zip(
                    _FILAMENT_LENGTH_BINS[:-1], _FILAMENT_LENGTH_BINS[1:], strict=True
                )
            ]
            w["length_bin"] = pd.cut(
                w["length_um"], list(_FILAMENT_LENGTH_BINS), right=False, labels=labels
            )
            w["_neg"] = (w["growth"] < 0).astype(float)
            w["_pos"] = w["growth"].where(w["growth"] >= 0)
            pp = (
                w.groupby(["channel", "level", "length_bin", "position"], observed=True)
                .agg(
                    n=("growth", "size"),
                    g_all=("growth", "mean"),
                    g_pos=("_pos", "mean"),
                    neg=("_neg", "mean"),
                    biomass=("area_um2", "sum"),
                )
                .reset_index()
            )
            total = w.groupby(["channel", "level"])["area_um2"].sum()
            gb = (
                pp.groupby(["channel", "level", "length_bin"], observed=True)
                .agg(
                    n_windows=("n", "sum"),
                    n_positions=("position", "nunique"),
                    growth_all_windows=("g_all", "mean"),
                    growth_positive_only=("g_pos", "mean"),
                    negative_window_fraction=("neg", "mean"),
                    biomass=("biomass", "sum"),
                )
                .reset_index()
            )
            gb["biomass_fraction"] = [
                b / total.get((c, lv), np.nan)
                for c, lv, b in zip(
                    gb["channel"], gb["level"], gb["biomass"], strict=True
                )
            ]
            gb = gb.drop(columns="biomass")
            gb["length_bin"] = gb["length_bin"].astype(str)
            name = f"singlecell_filamentation_growth_by_length_summary{suffix}.csv"
            save_csv_atomic(out / name, name_axis_columns(gb, axis), index=False)
            written.append(name)

            fig, axes = plt.subplots(
                1, len(channels), figsize=(6.5 * len(channels), 4.8), squeeze=False
            )
            drawn = False
            for ax, ch in zip(axes[0], channels, strict=True):
                for lvl in levels:
                    g = gb[
                        (gb["channel"] == ch)
                        & (gb["level"] == lvl)
                        & (gb["n_windows"] >= _FILAMENT_MIN_BIN_WINDOWS)
                    ]
                    if g.empty:
                        continue
                    x = [labels.index(b) for b in g["length_bin"]]
                    ax.plot(
                        x,
                        g["growth_all_windows"],
                        "o-",
                        color=colours[lvl],
                        label=level_label(lvl, prefix=""),
                    )
                    drawn = True
                ax.axhline(0.0, color="0.7", lw=0.6)
                ax.set_xticks(range(len(labels)))
                ax.set_xticklabels(labels, rotation=45, ha="right")
                _apply_plot_style(
                    ax,
                    xlabel="Cell length bin (µm)",
                    ylabel="Per-window growth, all windows (h⁻¹)",
                    title=f"{channel_legend(color_map, ch)} — growth by cell length",
                )
                ax.legend(fontsize=8, title=axis_title_suffix(axis), title_fontsize=8)
            fig.tight_layout()
            fname = f"singlecell_filamentation_growth_by_length{suffix}.png"
            if drawn:
                _save_figure_atomic(fig, out / fname, dpi=PLOT_DPI)
                written.append(fname)
            plt.close(fig)

    # The division-coupling view: elongating cells must
    # show MORE growth per division, and under Cm the recorded divisions said the
    # opposite because most extra ones are tracker artefacts.
    if tracks is not None and dt_h is not None:
        written += _plot_division_coupling(
            axis,
            tracks,
            out,
            dt_h,
            color_map,
            suffix=suffix,
            population=population,
            switch=switch,
        )
    return written


#: The two coupling-ratio rows' y-axis (view 1b): 0 to the largest pooled value
#: × `_RATIO_AXIS_HEADROOM`, kept between `_RATIO_AXIS_MIN_TOP` and
#: `_RATIO_AXIS_MAX_TOP` (× 1/ln2 on the growth-per-division row, as they are on
#: the division-count row).
_RATIO_AXIS_HEADROOM = 1.15
_RATIO_AXIS_MIN_TOP = 2.0
_RATIO_AXIS_MAX_TOP = 4.0


def _ratio_axis_top(values: np.ndarray) -> float:
    """The y-limit of a growth-per-division panel.

    0 to `_RATIO_AXIS_MIN_TOP`-`_RATIO_AXIS_MAX_TOP` × 1/ln2.

    A barely-growing channel's ratio can reach 10+, and an autoscaled axis then
    hides the one comparison the view exists for (a series against 1/ln2); a
    value beyond the limit is drawn as a triangle at the edge and named.
    """
    finite = values[np.isfinite(values)]
    return max(
        _RATIO_AXIS_MIN_TOP * BALANCED_GROWTH_PER_DIVISION,
        min(
            _RATIO_AXIS_HEADROOM * float(finite.max()) if finite.size else 0.0,
            _RATIO_AXIS_MAX_TOP * BALANCED_GROWTH_PER_DIVISION,
        ),
    )


def _draw_growth_per_division(
    ax: plt.Axes,
    pooled_ch: pd.DataFrame,
    per_pos_ch: pd.DataFrame,
    col: str,
    label: str,
    colour: Any,
    levels: list[Any],
    top: float,
    *,
    hollow_levels: frozenset[Any] = frozenset(),
    marker: str = "o",
    linestyle: str = "-",
    alpha: float = 1.0,
) -> list[str]:
    """One pooled series (growth per division, the generation time, the interdivision
    rate): the POOLED value per level, positions as dots.

    The pooled value (``_division_tables``) is the level's own; each position's
    value is a small dot beside it — the spread, shown rather than summarised,
    because a t-based CI over two or three position ratios is ~9× their SD. A
    level in ``hollow_levels`` (refused) is an open marker with no dots and no
    line through it, so it cannot read as a measurement; a line joins only
    neighbouring filled levels, and only on a numeric axis (a line between named
    levels claims an order they do not have). A value above ``top`` is a triangle
    at the edge (``top=inf``: no edge). ``marker``, ``linestyle`` and ``alpha`` style
    the pooled series, for a figure that overlays two. Returns "level: label value"
    for each pooled value off the axis.
    """
    numeric = axis_is_numeric(pooled_ch) if not pooled_ch.empty else False
    pooled_by = dict(zip(pooled_ch["level"], pooled_ch[col], strict=True))

    def _x(lvl: Any) -> float:
        return float(lvl) if numeric else float(levels.index(lvl))

    # The position dots sit just left of their level so the pooled marker does
    # not hide them.
    span = (
        (float(levels[-1]) - float(levels[0])) if numeric and len(levels) > 1 else 0.0
    )
    nudge = 0.02 * span if numeric else 0.12
    for _, row in per_pos_ch.iterrows():
        lvl, v = row["level"], float(row[col])
        if lvl in hollow_levels or not np.isfinite(float(pooled_by.get(lvl, _NAN))):
            continue
        if np.isfinite(v):
            ax.scatter(
                [_x(lvl) - nudge],
                [min(v, top)],
                s=12,
                marker="o" if v <= top else "^",
                color=colour,
                alpha=0.45,
                linewidths=0,
                zorder=2,
                clip_on=False,
            )
    off: list[str] = []
    filled: list[tuple[float, float] | None] = []
    for lvl in levels:
        v = float(pooled_by.get(lvl, _NAN))
        if not np.isfinite(v):
            filled.append(None)
            continue
        hollow = lvl in hollow_levels
        over = v > top
        if over:
            off.append(f"{level_label(lvl, prefix='')}: {label} {v:.1f}")
        ax.plot(
            [_x(lvl)],
            [min(v, top)],
            marker="^" if over else marker,
            ms=7,
            color=colour,
            mfc="none" if hollow else colour,
            mew=1.4,
            ls="none",
            alpha=alpha,
            zorder=3,
            clip_on=False,
        )
        filled.append(None if (hollow or over) else (_x(lvl), v))
    if numeric:
        for a, b in zip(filled, filled[1:], strict=False):
            if a is not None and b is not None:
                ax.plot(
                    [a[0], b[0]],
                    [a[1], b[1]],
                    linestyle,
                    color=colour,
                    lw=1.4,
                    alpha=alpha,
                    zorder=2,
                )
    ax.plot([], [], marker=marker, ls=linestyle, color=colour, alpha=alpha, label=label)
    if not numeric:
        ax.set_xticks(range(len(levels)))
        ax.set_xticklabels([str(v) for v in levels])
        fit_category_ticks(ax, levels)
    return off


def _mark_levels(
    ax: plt.Axes,
    levels: list[Any],
    marked: list[Any],
    text: str,
    *,
    at_top: bool,
    colour: str,
    numeric: bool,
    row: int = 0,
    stagger: bool = False,
) -> None:
    """Label each level in ``marked`` at the top (or foot) of the axes; ``row``
    stacks several labels at one level instead of overprinting them.
    ``stagger`` puts every second label of ``marked`` one label-height higher,
    so the labels of neighbouring levels do not overprint (two
    "not interpretable" labels at adjacent levels of the coupling figure)."""
    line_h = 9 * (str(text).count("\n") + 1)
    for i, lvl in enumerate(marked):
        step = 9 * row + (line_h * (i % 2) if stagger else 0)
        x = float(lvl) if numeric else float(levels.index(lvl))
        # Kept inside the axes at the first and last level.
        first, last = lvl == levels[0], lvl == levels[-1]
        ha = "left" if first else ("right" if last else "center")
        ax.annotate(
            text,
            xy=(x, 1.0 if at_top else 0.0),
            xycoords=("data", "axes fraction"),
            xytext=(
                -2 if last else (2 if first else 0),
                -4 - step if at_top else 4 + step,
            ),
            textcoords="offset points",
            ha=ha,
            va="top" if at_top else "bottom",
            fontsize=7,
            color=colour,
        )


def _plot_division_coupling(
    axis: GroupAxis | None,
    tracks: pd.DataFrame,
    out: Path,
    dt_h: float,
    color_map: dict[str, str],
    *,
    suffix: str = "",
    population: pd.DataFrame | None = None,
    switch: _SwitchWindow | None = None,
) -> list[str]:
    """Growth per division, λ / (ln2 · k_div), recorded beside validated, per level.

    One panel per channel shows the ratio on every recorded division (grey) and on the
    validated ones (the channel's colour). Both are pooled per level, with each
    position's ratio as a dot. The reference line is balanced growth,
    ``BALANCED_GROWTH_PER_DIVISION``.

    This figure draws a refused level, because it is the evidence for the refusal: an
    open marker labelled "refused", with no dots and no line. A level whose λ is below
    ``_LAG_GROWTH_THRESHOLD`` has no ratio and is marked "no growth".

    With ``population``, a second row shows divisions per cell-hour ÷ the cell-number
    growth rate, against 1. Every level is drawn filled there, refused ones
    included.

    The foot note carries ``DIVISION_VALIDATION_CAVEAT`` and, after a media switch, the
    transient the ratio includes. Returns ``[]`` when no position has a validated ratio.
    """
    per_pos, pooled = _division_tables(
        tracks, dt_h, quiet=True, blank=False, population=population
    )
    if per_pos.empty or not per_pos["elong_div_balance_validated"].notna().any():
        logger.info(
            "Division-coupling view skipped: no validated division "
            "(no mask stack beside the lineage tables, or no division)"
        )
        return []
    numeric = axis_is_numeric(per_pos)
    levels = _shared_levels(per_pos)
    channels = sorted(per_pos["channel"].astype(str).unique())
    calibrate = (
        "k_div_validated_over_cell_number" in pooled.columns
        and pooled["k_div_validated_over_cell_number"].notna().any()
    )
    n_rows = 2 if calibrate else 1
    fig, axes = plt.subplots(
        n_rows,
        len(channels),
        figsize=(6.5 * len(channels), 5.0 * n_rows),
        squeeze=False,
    )
    for ax, ch in zip(axes[0], channels, strict=True):
        sub = per_pos[per_pos["channel"].astype(str) == ch]
        pch = pooled[pooled["channel"].astype(str) == ch]
        refused = frozenset(
            pch.loc[pch["division_metrics_status"] == "refused", "level"]
        )
        top = _ratio_axis_top(
            pch[["elong_div_balance", "elong_div_balance_validated"]].to_numpy(
                dtype=float
            )
        )
        off: list[str] = []
        for col, label, colour in (
            ("elong_div_balance", "all recorded divisions", "#9A9A9A"),
            (
                "elong_div_balance_validated",
                "validated divisions",
                channel_colour(color_map, ch),
            ),
        ):
            off += _draw_growth_per_division(
                ax, pch, sub, col, label, colour, levels, top, hollow_levels=refused
            )
        ax.set_ylim(0.0, top)
        if numeric and len(levels) > 1:
            lo, hi = float(levels[0]), float(levels[-1])
            ax.set_xlim(lo - 0.05 * (hi - lo), hi + 0.05 * (hi - lo))
        ax.axhline(
            BALANCED_GROWTH_PER_DIVISION,
            color="0.3",
            ls="--",
            lw=1.0,
            label="balanced growth (1/ln2 ≈ 1.44)",
        )
        ax.scatter(
            [], [], s=12, color="0.45", alpha=0.45, linewidths=0, label="one position"
        )
        if refused:
            ax.plot(
                [],
                [],
                "o",
                ms=7,
                color="0.3",
                mfc="none",
                label="refused (open: no spread, no line)",
            )
        if off:
            ax.text(
                0.98,
                0.80,
                "beyond the axis (▲):\n" + "\n".join(off),
                transform=ax.transAxes,
                ha="right",
                va="top",
                fontsize=7.5,
                color="0.35",
            )
        # A level that does not grow has no ratio to be refused: it says so once,
        # at the foot, rather than "refused" over an empty column.
        no_growth = pch.loc[pch["growth_per_division_note"].notna(), "level"].tolist()
        _mark_levels(
            ax,
            levels,
            [lvl for lvl in levels if lvl in refused and lvl not in no_growth],
            "refused",
            at_top=True,
            colour="#B03A2E",
            numeric=numeric,
        )
        _mark_levels(
            ax,
            levels,
            no_growth,
            "not interpretable\n(no growth)",
            at_top=False,
            colour="0.35",
            numeric=numeric,
            stagger=True,
        )
        _apply_plot_style(
            ax,
            xlabel=axis_label(axis),
            ylabel="Growth per division, λ ÷ (ln2 · k_div)",
            title=f"{channel_legend(color_map, ch)} — growth per division",
        )
        ax.legend(fontsize=7.5, loc="best")
    if calibrate:
        for ax, ch in zip(axes[1], channels, strict=True):
            _draw_division_calibration(
                ax,
                pooled,
                per_pos,
                ch,
                levels,
                numeric,
                channel_colour(color_map, ch),
                axis,
                title_label=channel_legend(color_map, ch),
            )
    span = switch.transient_span() if switch is not None else None
    note = " ".join(
        t
        for t in (
            _sentence(DIVISION_VALIDATION_CAVEAT),
            f"Ratios include {span}." if span else None,
        )
        if t
    )
    fname = (
        f"singlecell_filamentation_division_coupling_vs_{axis_slug(axis)}{suffix}.png"
    )
    with _foot_note(fig, note):
        _save_figure_atomic(fig, out / fname, dpi=PLOT_DPI)
    plt.close(fig)
    return [fname]


def _draw_division_calibration(
    ax: plt.Axes,
    pooled: pd.DataFrame,
    per_pos: pd.DataFrame,
    ch: str,
    levels: list[Any],
    numeric: bool,
    colour: str,
    axis: GroupAxis | None,
    title_label: str | None = None,
) -> None:
    """Divisions per cell-hour ÷ the cell-number growth rate, one channel."""
    pch = pooled[pooled["channel"].astype(str) == ch]
    sub = per_pos[per_pos["channel"].astype(str) == ch]
    vals = pch[list(DIVISION_CALIBRATION_COLUMNS)].to_numpy(dtype=float)
    finite = vals[np.isfinite(vals)]
    top = max(
        _RATIO_AXIS_MIN_TOP,
        min(
            _RATIO_AXIS_HEADROOM * float(finite.max()) if finite.size else 0.0,
            _RATIO_AXIS_MAX_TOP,
        ),
    )
    off: list[str] = []
    for col, label, c in (
        ("k_div_over_cell_number", "all recorded divisions", "#9A9A9A"),
        ("k_div_validated_over_cell_number", "validated divisions", colour),
    ):
        off += _draw_growth_per_division(ax, pch, sub, col, label, c, levels, top)
    ax.set_ylim(0.0, top)
    if numeric and len(levels) > 1:
        lo, hi = float(levels[0]), float(levels[-1])
        ax.set_xlim(lo - 0.05 * (hi - lo), hi + 0.05 * (hi - lo))
    ax.axhline(
        1.0,
        color="0.3",
        ls="--",
        lw=1.0,
        label="division count = cell-number growth rate",
    )
    if off:
        ax.text(
            0.98,
            0.80,
            "beyond the axis (▲):\n" + "\n".join(off),
            transform=ax.transAxes,
            ha="right",
            va="top",
            fontsize=7.5,
            color="0.35",
        )
    not_growing = pch.loc[
        pch[CELL_NUMBER_METRIC] < _LAG_GROWTH_THRESHOLD, "level"
    ].tolist()
    _mark_levels(
        ax,
        levels,
        not_growing,
        "not interpretable\n(no growth)",
        at_top=False,
        colour="0.35",
        numeric=numeric,
        stagger=True,
    )
    _apply_plot_style(
        ax,
        xlabel=axis_label(axis),
        ylabel="Divisions per cell-hour ÷ cell-number growth rate",
        title=f"{title_label or ch} — divisions vs cell-number growth",
    )
    ax.legend(fontsize=7.5, loc="best")


def _small_daughter_shares(frame: pd.DataFrame) -> pd.DataFrame:
    """``small_daughter_share`` (of the recorded divisions) and
    ``small_daughter_share_validated`` (of the validated ones), from the counts."""
    out = frame.copy()
    n_rec = pd.to_numeric(out["n_divisions"], errors="coerce")
    n_val = pd.to_numeric(out["n_divisions_validated"], errors="coerce")
    out["small_daughter_share"] = pd.to_numeric(
        out["n_divisions_small_daughter"], errors="coerce"
    ) / n_rec.where(n_rec > 0)
    out["small_daughter_share_validated"] = pd.to_numeric(
        out["n_divisions_small_daughter_validated"], errors="coerce"
    ) / n_val.where(n_val > 0)
    return out


def _small_daughter_note(pooled: pd.DataFrame) -> str | None:
    """The plain sentence a division figure carries about the small-daughter shape."""
    cols = (
        "n_divisions",
        "n_divisions_small_daughter",
        "n_divisions_validated",
        "n_divisions_small_daughter_validated",
    )
    if pooled.empty or not set(cols) <= set(pooled.columns):
        return None
    n_rec, n_small, n_val, n_small_val = (
        pd.to_numeric(pooled[c], errors="coerce").sum(min_count=1) for c in cols
    )
    if pd.isna(n_rec) or n_rec <= 0 or pd.isna(n_small):
        return None
    # The other daughter's share (LARGE_DAUGHTER_MIN_SHARE) and the percentages
    # are the tables'.
    text = (
        f"Divisions with a daughter <{SMALL_DAUGHTER_MAX_SHARE:.0%} of mother, "
        f"counted: {int(n_small)}/{int(n_rec)}"
    )
    if pd.notna(n_val) and n_val > 0 and pd.notna(n_small_val):
        text += f" ({int(n_small_val)}/{int(n_val)} validated)"
    return text + "."


#: How the generation time is estimated. Recorded in ``_job.json``: a table built by
#: another rule (the median over recorded divisions) reads stale.
GENERATION_TIME_METHOD = "kaplan_meier_validated_cycles_pooled_per_level"

#: What `_generation_time` reads of a track; without them nothing is estimated.
_GENERATION_TIME_COLUMNS = (
    "birth_division_valid",
    "cycle_validated",
    "division_check",
    "divided",
    "birth_frame",
    "division_frame",
    "last_frame",
)

#: Why a level has no generation time, as a figure's left-out line says it, by
#: ``generation_time_status`` (``refused`` has its own entry, `_refused_entries`).
_NO_GENERATION_TIME_WHY = {
    "median_not_reached": "median not reached",
    "insufficient": "too few validated cycles",
    "unvalidated": "divisions not validated",
}


def _km_median(durations: np.ndarray, events: np.ndarray) -> float:
    """The Kaplan-Meier median: the first event time at which the estimated share
    still undivided is 0.5 or less; NaN where it never falls that far.

    A track censored at an event's time is still at risk there. The running
    product is an exact fraction: in floats a share of exactly one half can read
    just above 0.5 and move the median on to the next event.
    """
    surviving = Fraction(1)
    for t in np.unique(durations[events]):
        at_risk = int((durations >= t).sum())
        divided = int((events & (durations == t)).sum())
        surviving *= Fraction(at_risk - divided, at_risk)
        if 2 * surviving <= 1:
            return float(t)
    return _NAN


def _generation_time(tracks: pd.DataFrame, dt_h: float) -> dict[str, Any]:
    """The generation time of one group of tracks, with what it rests on.

    The Kaplan-Meier median time from birth to division. At risk: every track
    born from a validated division. Event: its own validated division
    (``cycle_validated``). Every other end is censored: at the division's frame
    where the track ends in one that failed validation or could not be checked,
    else at its last observed frame. Nothing is cut on span, size or rate.

    Returns the two estimates, the validated births followed, the validated
    cycles completed among them, and a status with its reason: ``ok``,
    ``median_not_reached``, ``insufficient`` (fewer than ``_CYCLE_MIN_UNITS``
    cycles) or ``unvalidated`` (no division could be checked, or the frame does
    not say). A blank never falls back to the recorded divisions.
    """

    def row(
        status: str,
        reason: str,
        median_h: float = _NAN,
        births: float = _NAN,
        cycles: float = _NAN,
    ) -> dict[str, Any]:
        return {
            "rate_interdiv": 1.0 / median_h if median_h > 0 else _NAN,
            "median_generation_time_h": median_h,
            "n_validated_births_followed": births,
            "n_validated_cycles_completed": cycles,
            "generation_time_status": status,
            "generation_time_reason": reason,
        }

    if not set(_GENERATION_TIME_COLUMNS) <= set(tracks.columns):
        return row(
            "unvalidated",
            "the track table does not say which births and divisions were validated",
        )
    if (
        "division_observable" in tracks.columns
        and not tracks["division_observable"].astype(bool).any()
    ):
        return row(
            "unvalidated",
            "no division could be observed (the lineage table has no split column)",
        )
    born = tracks[tracks["birth_division_valid"].astype(bool)]
    event = born["cycle_validated"].astype(bool).to_numpy()
    end = born["division_frame"].where(born["divided"].astype(bool), born["last_frame"])
    duration = (end - born["birth_frame"]).to_numpy(dtype=float)
    known = np.isfinite(duration)
    duration, event = duration[known], event[known]
    births, cycles = len(duration), int(event.sum())
    checks = tracks["division_check"]
    if not (checks == "checked").any() and (checks == "unvalidated").any():
        return row(
            "unvalidated",
            (
                f"divisions could not be validated: no {DIVISION_MASK_FILE} mask stack, "
                "or no labelID/bounding-box columns, beside the lineage table"
            ),
            births=births,
            cycles=cycles,
        )
    counts = (
        f"{cycles} validated cycles completed of {births} validated births followed"
    )
    if cycles < _CYCLE_MIN_UNITS:
        return row(
            "insufficient",
            f"fewer than {_CYCLE_MIN_UNITS} validated cycles: {counts}",
            births=births,
            cycles=cycles,
        )
    median = _km_median(duration, event)
    if not np.isfinite(median):
        return row(
            "median_not_reached",
            (
                "the estimated share of cells still undivided stays above one half as "
                f"long as they were followed: {counts}"
            ),
            births=births,
            cycles=cycles,
        )
    return row("ok", counts, median * dt_h, births, cycles)


def _no_tracks_generation_time() -> dict[str, Any]:
    """`_generation_time`'s columns, for a pooled table with no row."""
    return _generation_time(pd.DataFrame(), 1.0)


def _pooled_generation_times(
    tracks: pd.DataFrame,
    poolable: pd.DataFrame,
    dt_h: float,
) -> pd.DataFrame:
    """One `_generation_time` per (channel, level) over the cells of ``poolable``'s
    positions together. Never a mean of the positions' medians: a
    position whose median is not reached has none, so the mean would keep the fast
    ones."""
    keep = set(zip(poolable["channel"], poolable["position"], strict=True))
    channel = tracks["channel"].astype(str)
    sel = [
        (c, int(p)) in keep for c, p in zip(channel, tracks["position"], strict=True)
    ]
    rows = []
    for key, grp in tracks[sel].groupby([channel[sel], "level"], sort=False):
        ch, level = cast(tuple[Any, Any], key)
        rows.append({"channel": ch, "level": level, **_generation_time(grp, dt_h)})
    return pd.DataFrame(rows)


def _division_summary(tracks: pd.DataFrame, dt_h: float) -> pd.DataFrame:
    """Division rates, generation time and growth per (channel, level, position).

    ``rate_split`` is divisions ÷ observed cell-hours. ``rate_interdiv`` is 1 ÷ the
    median generation time (`_generation_time`, over the whole of each track).
    ``elongation_rate`` is the mean signed growth per track.

    Divisions, cell-hours and validation counts start ``_KDIV_SPLIT_START_FRAMES``
    frames into the split: in the first frames only short, ungated tracks divide.

    Only tracks whose division could be observed count (``division_observable``: the
    lineage CSV has a ``split`` column). A group with none gets NaN for ``n_divisions``
    and ``rate_split``, never 0.

    ``division_keep_fraction`` is the validated divisions ÷ those whose three criteria
    were all evaluated. ``rate_split_validated`` is ``rate_split`` times that fraction;
    divisions censored at the window's end therefore do not dilute it.
    """
    if tracks.empty:
        return pd.DataFrame()
    df = tracks.dropna(subset=["level"]).copy()
    if "division_observable" not in df.columns:
        # A frame built before the flag existed (or by a test): the column set is
        # whatever it is, so fall back to the previous behaviour for it.
        df["division_observable"] = True
    # Counted from the split's frame f0 + _KDIV_SPLIT_START_FRAMES;
    # a frame built before those columns existed (or by a test) counts whole.
    div_col = "divided_kdiv" if "divided_kdiv" in df.columns else "divided"
    frames_col = "n_frames_kdiv" if "n_frames_kdiv" in df.columns else "n_frames"
    rows: list[dict[str, Any]] = []
    for key, grp in df.groupby(
        [df["channel"].astype(str), df["level"], df["position"]], sort=False
    ):
        ch, cm, pos = cast(tuple[Any, Any, Any], key)
        pos = int(pos)
        obs = grp[grp["division_observable"].astype(bool)]
        n_obs = int(len(obs))
        n_div = int(obs[div_col].sum()) if n_obs else _NAN
        cell_hours = float(obs[frames_col].sum()) * dt_h if n_obs else 0.0
        rate_split = n_div / cell_hours if (n_obs and cell_hours > 0) else float("nan")
        elong = pd.to_numeric(grp["growth_rate"], errors="coerce").dropna()
        g_sum, g_n = _cell_frame_growth(obs if n_obs else grp)
        if n_obs:
            counts = division_validation_counts(obs[obs[div_col].astype(bool)])
        else:
            counts = dict.fromkeys(DIVISION_COUNT_COLUMNS, _NAN)
        n_chk = counts["n_divisions_checked"]
        keep = counts["n_divisions_validated"] / n_chk if n_chk and n_chk > 0 else _NAN
        rows.append(
            {
                "channel": ch,
                "level": cm,
                "position": pos,
                "n_tracks": int(len(grp)),
                # The denominator `n_divisions` was actually counted over, so a
                # reader can see a rate resting on a subset of the tracks.
                "n_tracks_division_observed": n_obs,
                "n_divisions": n_div,
                **counts,
                "division_keep_fraction": keep,
                "rate_split": rate_split,
                "rate_split_validated": rate_split * keep,
                **_generation_time(grp, dt_h),
                "elongation_rate": float(elong.mean())
                if not elong.empty
                else float("nan"),
                "growth_rate_cell_frames": g_sum / g_n if g_n > 0 else _NAN,
                # The pooling terms of growth per division (`_division_tables`): a
                # level's ratio is pooled from these, never averaged over positions.
                "growth_window_sum": g_sum,
                "n_growth_windows": g_n,
                "cell_hours": cell_hours if n_obs else _NAN,
            }
        )
    return _small_daughter_shares(pd.DataFrame(rows)) if rows else pd.DataFrame(rows)


def _cell_frame_growth(tracks: pd.DataFrame) -> tuple[float, float]:
    """(sum, count) of the per-window growth over the cell-frames: λ = sum / count.

    Weighted like k_div's cell-hours, so λ / (ln2 · k_div) reads 1/ln2 in balanced
    growth (``BALANCED_GROWTH_PER_DIVISION``). A frame without the window sums
    (built before they existed, or by a test) falls back to the per-track mean,
    counted once.
    """
    if {"growth_window_sum", "n_growth_windows"} <= set(tracks.columns):
        n = float(pd.to_numeric(tracks["n_growth_windows"], errors="coerce").sum())
        total = float(pd.to_numeric(tracks["growth_window_sum"], errors="coerce").sum())
        return (total, n) if n > 0 else (_NAN, 0.0)
    elong = pd.to_numeric(tracks["growth_rate"], errors="coerce").dropna()
    return (float(elong.mean()), 1.0) if not elong.empty else (_NAN, 0.0)


def _division_tables(
    tracks: pd.DataFrame,
    dt_h: float,
    *,
    quiet: bool = False,
    blank: bool = True,
    population: pd.DataFrame | None = None,
    sparse_pairs: SparsePairs = frozenset(),
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The per-position and the pooled division tables, with the refusal applied.

    ``per_pos`` keeps every position and value, with its level's status. Positions in
    ``sparse_pairs`` are flagged there and left out of every pooled number, the
    refusal's reference level included. ``pooled`` blanks
    ``_DIV_REFUSED_METRICS`` where the status is ``refused``, unless ``blank=False``.

    Two quantities are pooled per level, never averaged over positions:

    * Generation time: one Kaplan-Meier fit over the level's cells
      (`_pooled_generation_times`).
    * Growth per division: summed growth ÷ windows, over summed divisions ÷ cell-hours.
      A mean of per-position ratios lets a position with few divisions dominate. It is blank below ``_LAG_GROWTH_THRESHOLD``, with the reason in
      ``growth_per_division_note``.

    ``population`` adds the cell-number growth rate and
    ``DIVISION_CALIBRATION_COLUMNS``. A refusal never blanks those.
    """
    per_pos = _division_summary(tracks, dt_h)
    if per_pos.empty:
        return per_pos, per_pos
    per_pos = _merge_population(per_pos, population)
    per_pos["elong_div_balance"] = _elong_div_balance(
        per_pos["growth_rate_cell_frames"], per_pos["rate_split"]
    )
    per_pos["elong_div_balance_validated"] = _elong_div_balance(
        per_pos["growth_rate_cell_frames"], per_pos["rate_split_validated"]
    )
    _flag_excluded_rows(per_pos, sparse_pairs)
    #: What the pooled numbers are made of: every position but the sparse and
    #: the declared ones.
    poolable = per_pos[
        ~(
            per_pos["sparse_excluded"]
            | per_pos["declared_excluded"]
            | per_pos["coupled_excluded"]
        )
    ]

    def _sum(s: pd.Series) -> float:
        # `min_count=1`: a plain sum over an all-NaN group returns 0.0, which
        # would put the fabricated zero straight back.
        return s.sum(min_count=1)

    pooled = (
        poolable.groupby(["channel", "level"])
        .agg(
            n_positions=("position", "nunique"),
            n_tracks=("n_tracks", "sum"),
            n_tracks_division_observed=("n_tracks_division_observed", "sum"),
            n_divisions=("n_divisions", _sum),
            **{c: (c, _sum) for c in DIVISION_COUNT_COLUMNS},
            rate_split=("rate_split", "mean"),
            rate_split_validated=("rate_split_validated", "mean"),
            elongation_rate=("elongation_rate", "mean"),
        )
        .reset_index()
        .sort_values(["channel", "level"])
        .reset_index(drop=True)
    )
    if pooled.empty:  # every position left out: the columns, no row
        pooled = pooled.assign(**_no_tracks_generation_time())
    else:
        pooled = pooled.merge(
            _pooled_generation_times(tracks, poolable, dt_h),
            on=["channel", "level"],
            how="left",
        )
    terms = (
        poolable.assign(
            _val_div=poolable["n_divisions"] * poolable["division_keep_fraction"],
            _val_hours=poolable["cell_hours"].where(
                poolable["division_keep_fraction"].notna()
            ),
        )
        .groupby(["channel", "level"])[
            [
                "growth_window_sum",
                "n_growth_windows",
                "n_divisions",
                "cell_hours",
                "_val_div",
                "_val_hours",
            ]
        ]
        .sum(min_count=1)
        .reset_index()
    )
    pooled = pooled.merge(
        terms.rename(columns={"n_divisions": "_div"}),
        on=["channel", "level"],
        how="left",
    )
    pooled["growth_rate_cell_frames"] = pooled["growth_window_sum"] / pooled[
        "n_growth_windows"
    ].where(pooled["n_growth_windows"] > 0)
    pooled["k_div_pooled"] = pooled["_div"] / pooled["cell_hours"].where(
        pooled["cell_hours"] > 0
    )
    pooled["k_div_validated_pooled"] = pooled["_val_div"] / pooled["_val_hours"].where(
        pooled["_val_hours"] > 0
    )
    pooled = pooled.drop(
        columns=[
            "growth_window_sum",
            "n_growth_windows",
            "_div",
            "cell_hours",
            "_val_div",
            "_val_hours",
        ]
    )
    if CELL_NUMBER_METRIC in per_pos.columns:
        cn = (
            poolable.groupby(["channel", "level"])[CELL_NUMBER_METRIC]
            .mean()
            .rename(CELL_NUMBER_METRIC)
            .reset_index()
        )
        pooled = pooled.merge(cn, on=["channel", "level"], how="left")
        pooled["k_div_over_cell_number"] = _over_cell_number(
            pooled["k_div_pooled"], pooled[CELL_NUMBER_METRIC]
        )
        pooled["k_div_validated_over_cell_number"] = _over_cell_number(
            pooled["k_div_validated_pooled"], pooled[CELL_NUMBER_METRIC]
        )
    pooled["division_keep_fraction"] = pooled_keep_fraction(pooled)
    pooled = _small_daughter_shares(pooled)
    pooled["elong_div_balance"] = _elong_div_balance(
        pooled["growth_rate_cell_frames"], pooled["k_div_pooled"]
    )
    pooled["elong_div_balance_validated"] = _elong_div_balance(
        pooled["growth_rate_cell_frames"], pooled["k_div_validated_pooled"]
    )
    # No growth, no growth per division: at λ ≈ 0 the ratio is noise over a
    # handful of divisions (the auxotroph at Cm 0 in starvedDrug reads 5-16 on 20-250
    # divisions). The floor is this runner's own "growing" threshold.
    no_growth = pooled["growth_rate_cell_frames"] < _LAG_GROWTH_THRESHOLD
    pooled["growth_per_division_note"] = [
        (
            f"not interpretable (no growth): λ {lam:.3f} h⁻¹ is below "
            f"{_LAG_GROWTH_THRESHOLD:g} h⁻¹"
        )
        if ng
        else None
        for lam, ng in zip(pooled["growth_rate_cell_frames"], no_growth, strict=True)
    ]
    pooled.loc[no_growth, ["elong_div_balance", "elong_div_balance_validated"]] = _NAN
    pooled = division_refusal(pooled)
    status_cols = [
        "reference_level",
        "reference_keep_fraction",
        "division_metrics_status",
        "division_status_reason",
    ]
    per_pos = per_pos.merge(
        pooled[["channel", "level", *status_cols, "growth_per_division_note"]],
        on=["channel", "level"],
        how="left",
    )
    refused = pooled["division_metrics_status"] == "refused"
    if blank:
        for col in _DIV_REFUSED_METRICS:
            pooled.loc[refused, col] = _NAN
        # Its births and cycles stay, with the other counts, as the evidence.
        pooled.loc[refused, "generation_time_status"] = "refused"
        pooled.loc[refused, "generation_time_reason"] = pooled.loc[
            refused, "division_status_reason"
        ]
    if not quiet:
        for _, row in pooled[refused].iterrows():
            logger.warning(
                "Division metrics refused for %s at level %s: %s",
                row["channel"],
                level_label(row["level"], prefix=""),
                row["division_status_reason"],
            )
    return per_pos, pooled


def _over_cell_number(rate: pd.Series, cell_number: pd.Series) -> pd.Series:
    """``rate`` ÷ the cell-number rate; NaN where that rate is not growing."""
    cn = pd.to_numeric(cell_number, errors="coerce")
    return pd.to_numeric(rate, errors="coerce") / cn.where(cn >= _LAG_GROWTH_THRESHOLD)


def _merge_population(
    per_pos: pd.DataFrame, population: pd.DataFrame | None
) -> pd.DataFrame:
    """Per-position cell-number rate and the division counts over it."""
    if population is None or population.empty or CELL_NUMBER_METRIC not in population:
        return per_pos
    pop = population[["channel", "position", CELL_NUMBER_METRIC]].copy()
    pop["channel"] = pop["channel"].astype(str)
    out = per_pos.assign(channel=per_pos["channel"].astype(str)).merge(
        pop, on=["channel", "position"], how="left"
    )
    out["k_div_over_cell_number"] = _over_cell_number(
        out["rate_split"], out[CELL_NUMBER_METRIC]
    )
    out["k_div_validated_over_cell_number"] = _over_cell_number(
        out["rate_split_validated"], out[CELL_NUMBER_METRIC]
    )
    return out


def _refused_levels_left_out(
    per_pos: pd.DataFrame,
    palette: Mapping[str, str] | None = None,
) -> list[_LeftOut]:
    """The (channel, level) pairs a division figure leaves out as refused, each
    channel named as *palette*'s legend names it; the reason is each row's
    ``division_status_reason``."""
    if "division_metrics_status" not in per_pos.columns:
        return []
    ref = per_pos[per_pos["division_metrics_status"] == "refused"]
    return _refused_entries(
        {ch: _shared_levels(g) for ch, g in ref.groupby(ref["channel"].astype(str))},
        palette,
    )


#: The division-rate figure's note where both lines are drawn: what each line
#: is (a note, no rescale of either rate). It used to say the split
#: rate is ln2 x the interdivision one "by construction", which holds only in
#: balanced growth with every cycle completed: a level whose few completed
#: cycles were short read far from it (a co-culture experiment's real-data walk).
#: How the two relate is the wiki's.
_DIVISION_RATE_NOTE = (
    "Split: divisions ÷ tracked cell-hours; "
    "interdivision: 1 ÷ Kaplan-Meier median generation time."
)

#: The generation-time figure's note.
_GENERATION_TIME_NOTE = (
    "Kaplan-Meier median from validated birth to validated division; "
    "cells pooled per level."
)

#: The same figure's note on a categorical axis, where only the split rate is drawn.
_INTERDIV_NOT_DRAWN_NOTE = "Interdivision rate not drawn: the axis is categorical."


def _plot_division_and_decoupling(
    axis: GroupAxis | None,
    tracks: pd.DataFrame,
    out: Path,
    dt_h: float,
    color_map: dict[str, str],
    *,
    suffix: str = "",
    population: pd.DataFrame | None = None,
    switch: _SwitchWindow | None = None,
    sparse_pairs: SparsePairs = frozenset(),
) -> list[str]:
    """Write the division tables, and the rate, generation-time and ratio figures.

    Pass every position in ``tracks``. ``singlecell_division_validation.csv`` is per
    position and keeps every value beside its status. The summaries and figures leave
    out the ``sparse_pairs`` (``_division_tables``).

    The split rate is drawn as mean ± 95% CI across positions. The interdivision rate,
    the generation time and growth per division are pooled per level, with the positions
    as dots. A refused (channel, level) is blank in the summaries and named in the
    figures' left-out line (``division_refusal``). A level without a
    generation time is named there too, with the reason.

    After a media switch, ``switch_transient_note`` and a footnote say that growth per
    division includes the first ``_SWITCH_TRANSIENT_H`` hours. Do not
    recompute the ratio over later frames: that would move the keep fractions and the
    refusal.
    """
    switch_note = switch.growth_per_division_note() if switch is not None else None
    per_pos, pooled = _division_tables(
        tracks, dt_h, population=population, sparse_pairs=sparse_pairs
    )
    if per_pos.empty:
        return []
    written: list[str] = []
    name = f"singlecell_division_validation{suffix}.csv"
    save_csv_atomic(
        out / name,
        name_axis_columns(per_pos.sort_values(["channel", "level", "position"]), axis),
        index=False,
    )
    written.append(name)
    refused = _refused_levels_left_out(per_pos, color_map)
    drawable = per_pos[
        (per_pos["division_metrics_status"] != "refused")
        & ~per_pos["sparse_excluded"].astype(bool)
        & ~per_pos["declared_excluded"].astype(bool)
        & ~per_pos["coupled_excluded"].astype(bool)
    ]
    no_growth = pooled[
        pooled["growth_per_division_note"].notna()
        & (pooled["division_metrics_status"] != "refused")
    ]
    no_growth_out: list[_LeftOut] = (
        [
            (
                f"left out (no growth, λ below {_LAG_GROWTH_THRESHOLD:g} h⁻¹)",
                None,
                [
                    _level_name(ch, lv, color_map)
                    for ch, lv in zip(
                        no_growth["channel"], no_growth["level"], strict=True
                    )
                ],
            )
        ]
        if len(no_growth)
        else []
    )

    all_levels = _shared_levels(per_pos)
    numeric_axis = axis_is_numeric(per_pos)
    small_note = _small_daughter_note(pooled)

    def _footer(
        fig: plt.Figure, extra: str | None = None, more: Sequence[_LeftOut] = ()
    ) -> contextlib.AbstractContextManager:
        # A refused level is left out, but the axis still spans every level: an
        # autoscaled axis around the one level left (say level 0 alone) reads as
        # an experiment that had no other levels.
        if numeric_axis and len(all_levels) > 1:
            lo, hi = float(all_levels[0]), float(all_levels[-1])
            pad = 0.05 * (hi - lo)
            for ax_ in fig.axes:
                ax_.set_xlim(lo - pad, hi + pad)
        return _foot_note(
            fig,
            " ".join(t for t in (extra, small_note) if t),
            left_out=[*refused, *more],
        )

    # Division rate: split vs interdivision, overlaid (validation).
    fig, ax = plt.subplots(figsize=(7, 5))
    levels = _shared_levels(drawable)
    interdiv_drawn = interdiv_skipped = False
    for ch in sorted(drawable["channel"].astype(str).unique()):
        sub = drawable[drawable["channel"].astype(str) == ch]
        colour = channel_colour(color_map, ch)
        _ci_line(
            ax,
            sub,
            "rate_split",
            f"{channel_legend(color_map, ch)} (split)",
            colour,
            levels,
        )
        if not axis_is_numeric(sub):
            interdiv_skipped = True
            continue
        pch = pooled[pooled["channel"].astype(str) == ch]
        # No generation time at any level draws no point: no note about the line.
        if not pch["rate_interdiv"].notna().any():
            continue
        interdiv_drawn = True
        # Dashed squares in a lighter tone to distinguish the two methods.
        _draw_growth_per_division(
            ax,
            pch,
            sub,
            "rate_interdiv",
            f"{channel_legend(color_map, ch)} (interdivision)",
            colour,
            levels,
            float("inf"),
            marker="s",
            linestyle="--",
            alpha=0.55,
        )
    if interdiv_drawn:
        ax.scatter(
            [],
            [],
            s=12,
            color="0.45",
            alpha=0.45,
            linewidths=0,
            label="one position (interdivision)",
        )
    _apply_plot_style(
        ax,
        xlabel=axis_label(axis),
        ylabel="Division rate (h⁻¹)",
        y_from_zero=True,
        title=f"Division rate{axis_vs_phrase(axis)} — split vs interdivision",
    )
    ax.legend(fontsize=8)
    rate_note = (
        " ".join(
            t
            for t in (
                _DIVISION_RATE_NOTE if interdiv_drawn else None,
                _INTERDIV_NOT_DRAWN_NOTE if interdiv_skipped else None,
            )
            if t
        )
        or None
    )
    # On a categorical axis no level has the line, which the note already says.
    with _footer(
        fig,
        rate_note,
        more=()
        if interdiv_skipped
        else _no_generation_time_entries(pooled, color_map, "interdivision: "),
    ):
        _save_if_drawn(
            fig,
            ax,
            out / f"singlecell_division_rate_vs_{axis_slug(axis)}{suffix}.png",
            written,
        )

    # Generation time vs Cm.
    gen_eligible = pooled.dropna(subset=["median_generation_time_h"])
    if not gen_eligible.empty:
        fig, ax = plt.subplots(figsize=(7, 5))
        # Union over the levels THIS figure can draw: a channel can lack a
        # generation time at a level the other has one at.
        gen_levels = _shared_levels(gen_eligible)
        for ch in sorted(gen_eligible["channel"].astype(str).unique()):
            _draw_growth_per_division(
                ax,
                gen_eligible[gen_eligible["channel"].astype(str) == ch],
                drawable[drawable["channel"].astype(str) == ch],
                "median_generation_time_h",
                channel_legend(color_map, ch),
                channel_colour(color_map, ch),
                gen_levels,
                float("inf"),
            )
        ax.scatter(
            [], [], s=12, color="0.45", alpha=0.45, linewidths=0, label="one position"
        )
        _apply_plot_style(
            ax,
            xlabel=axis_label(axis),
            ylabel="Median generation time (h)",
            title=f"Generation time{axis_vs_phrase(axis)}",
        )
        ax.legend(fontsize=9)
        with _footer(
            fig,
            _GENERATION_TIME_NOTE,
            more=_no_generation_time_entries(pooled, color_map),
        ):
            _save_if_drawn(
                fig,
                ax,
                out / f"singlecell_generation_time_vs_{axis_slug(axis)}{suffix}.png",
                written,
            )

    # Growth per recorded division, λ / (ln2 · k_div). λ is `growth_rate_cell_frames`,
    # over the same cell-frames whose hours `rate_split` counts. In balanced
    # growth each division adds one cell: divisions per cell-hour equal λ, and the ratio
    # reads 1/ln2 ≈ 1.44, not 1. Above it, cells elongate without dividing.
    # Do not reuse the old column name `elong_div_ratio`: it meant λ / k_div.
    # Refused and no-growth levels are blank in `pooled` and not drawn.
    if pooled["elong_div_balance"].notna().any():
        fig, ax = plt.subplots(figsize=(7, 5))
        top = _ratio_axis_top(pooled["elong_div_balance"].to_numpy(dtype=float))
        off: list[str] = []
        for ch in sorted(pooled["channel"].astype(str).unique()):
            pch = pooled[pooled["channel"].astype(str) == ch]
            if not pch["elong_div_balance"].notna().any():
                continue
            off += _draw_growth_per_division(
                ax,
                pch,
                drawable[drawable["channel"].astype(str) == ch],
                "elong_div_balance",
                channel_legend(color_map, ch),
                channel_colour(color_map, ch),
                all_levels,
                top,
            )
        ax.set_ylim(0.0, top)
        if off:
            ax.text(
                0.98,
                0.80,
                "beyond the axis (▲):\n" + "\n".join(off),
                transform=ax.transAxes,
                ha="right",
                va="top",
                fontsize=7.5,
                color="0.35",
            )
        ax.axhline(
            BALANCED_GROWTH_PER_DIVISION,
            color="#5A5A5A",
            linestyle="--",
            linewidth=1,
            label="balanced growth, every division recorded (1/ln2 ≈ 1.44)",
        )
        ax.scatter(
            [], [], s=12, color="0.45", alpha=0.45, linewidths=0, label="one position"
        )
        _apply_plot_style(
            ax,
            xlabel=axis_label(axis),
            ylabel="Growth per recorded division, λ ÷ (ln2 · k_div)",
            title=f"Elongation–division decoupling{axis_vs_phrase(axis)}",
        )
        ax.legend(fontsize=8)
        span = switch.transient_span() if switch is not None else None
        with _footer(
            fig, f"Ratio includes {span}." if span else None, more=no_growth_out
        ):
            _save_figure_atomic(
                fig,
                out / f"singlecell_elongation_division_decoupling{suffix}.png",
                dpi=PLOT_DPI,
            )
        plt.close(fig)
        written.append(f"singlecell_elongation_division_decoupling{suffix}.png")

    # Pooled summary CSVs (division + decoupling), raw and validated side by side.
    division_cols = [
        "channel",
        "level",
        "n_positions",
        "n_tracks",
        "n_tracks_division_observed",
        "n_divisions",
        *DIVISION_COUNT_COLUMNS,
        "division_keep_fraction",
        "small_daughter_share",
        "small_daughter_share_validated",
        "rate_split",
        "rate_split_validated",
        "rate_interdiv",
        "median_generation_time_h",
        "n_validated_births_followed",
        "n_validated_cycles_completed",
        "generation_time_status",
        "generation_time_reason",
        "elongation_rate",
        "growth_rate_cell_frames",
        "k_div_pooled",
        "k_div_validated_pooled",
        *[
            c
            for c in (CELL_NUMBER_METRIC, *DIVISION_CALIBRATION_COLUMNS)
            if c in pooled.columns
        ],
        "division_metrics_status",
        "division_status_reason",
        "reference_level",
        "reference_keep_fraction",
    ]
    save_csv_atomic(
        out / f"singlecell_division_summary{suffix}.csv",
        name_axis_columns(pooled[division_cols], axis),
        index=False,
    )
    written.append(f"singlecell_division_summary{suffix}.csv")

    decoupling_summary = pooled[
        [
            "channel",
            "level",
            "elongation_rate",
            "growth_rate_cell_frames",
            "rate_split",
            "rate_split_validated",
            "k_div_pooled",
            "k_div_validated_pooled",
            "elong_div_balance",
            "elong_div_balance_validated",
            "growth_per_division_note",
            "division_metrics_status",
            "division_status_reason",
        ]
    ].copy()
    decoupling_summary["switch_transient_note"] = switch_note
    save_csv_atomic(
        out / f"singlecell_decoupling_summary{suffix}.csv",
        name_axis_columns(decoupling_summary, axis),
        index=False,
    )
    written.append(f"singlecell_decoupling_summary{suffix}.csv")
    return written


def _elong_div_balance(growth_rate: pd.Series, rate_split: pd.Series) -> pd.Series:
    """λ / (ln2 · k_div): 1/ln2 ≈ 1.44 in balanced growth, higher when cells elongate unseparated.

    ``BALANCED_GROWTH_PER_DIVISION`` says why the balanced value is 1/ln2 and not
    1. NaN, not ±inf, where no division was recorded.
    """
    ratio = growth_rate / (np.log(2.0) * rate_split)
    return ratio.where(np.isfinite(ratio))


# ---------------------------------------------------------------------------
# Validated cell cycles
# ---------------------------------------------------------------------------
#
# The views of division events below (user, 2026-09-30) restrict to validated divisions
# (`_add_cycle_validity`), write the keep fraction (validated ÷
# checkable) beside each estimate, and refuse a level whose division metrics are
# refused. Tracking and lineage are unchanged.

#: The first hours after a media switch are not steady state: after the
#: amino-acid withdrawal that opens `poor`, cells keep dividing while growing less
#: than a doubling (reductive division), so validated birth size falls below `rich`'s
#: and recovers only later; the window is fixed and meant to span that fall and its
#: recovery (the measurement is recorded in the bead). D2's adder/sizer slope assumes
#: a steady state, so a cycle born inside this window is left out of it; growth per
#: division (a split-level ratio) is flagged rather than recomputed, because
#: recomputing it over later frames would move the division validation's keep
#: fractions and its refusal. The window is anchored on the MEDIUM SWITCH
#: in the condition timeline (`movies.timelapse_labels`), not on the analysis
#: window's start (`_switch_window`): a split whose analysis starts at its switch
#: gets the window, and one whose analysis starts hours after its switch does not,
#: without anyone having to say which split is which medium. Anchored on the split
#: start instead, it would drop the later split's first cycles, which were born long
#: after its switch, past the transient.
#: Without a timeline every split after the first is treated as following a switch
#: at its analysis start (the conservative fallback).
_SWITCH_TRANSIENT_H = 3.0

#: Travels with D2's sizes. They are means over COMPLETED cycles — born and
#: dividing inside the window — which over-represents short cycles: the naive
#: mother→daughter birth-size ratio can read a fall in size where the cohort birth
#: size is flat. A cohort / complete-tree design is the
#: unbiased estimator; it is not this view.
SIZE_COMPLETION_CAVEAT = (
    "sizes are means over completed cycles, which over-represents short cycles "
    "(cycle-completion selection): not cohort sizes"
)
#: The basis every restricted view states.
CYCLE_VALIDATION_NOTE = (
    "validated cycles only: birth and end divisions both pass division validation"
)
#: Fewer validated units than this and a correlation / regression is not reported.
_CYCLE_MIN_UNITS = 3
#: Frames a cycle spans at least, birth and division frames included: a track
#: born and dividing on one frame is counted as ``one_frame_cycle``, never as a
#: cycle.
_CYCLE_MIN_FRAMES = 2

#: The size-homeostasis summary's survivor-bias column: the cycles its slope is
#: fit on (validated, the post-switch transient left out) over the tracks whose
#: cycle could be observed at the levels kept. Not the cycle-completion table's
#: ``completion_fraction_validated`` (validated cycles over validated births),
#: whose name it carried until 2026-11-23. Recorded in ``_job.json``.
HOMEOSTASIS_COMPLETION_COLUMN = "validated_cycle_share_of_observable_tracks"
#: The heritability mixed-effects fit needs this many validated pairs (and
#: `_MIXED_MIN_POSITIONS` positions) for a stable random intercept — the
#: threshold it always had.
_MIXED_MIN_PAIRS = 20
#: Positions the mixed-effects fit needs: a random intercept per position is not
#: estimable from one.
_MIXED_MIN_POSITIONS = 2


class _SwitchWindow:
    """This split's post-switch transient (``_SWITCH_TRANSIENT_H``), or that it has none.

    ``switch_frame`` is the absolute frame the medium switched at (the split's
    first frame) and ``end_frame`` the first frame after the transient; both
    ``None`` when no switch precedes the split. ``basis`` says which, and why.
    """

    __slots__ = ("basis", "end_frame", "switch_frame")

    def __init__(
        self, switch_frame: int | None, end_frame: int | None, basis: str
    ) -> None:
        self.switch_frame = switch_frame
        self.end_frame = end_frame
        self.basis = basis

    def in_transient(self, frames: pd.Series) -> pd.Series:
        """Rows whose frame lies inside the transient (all False without a switch)."""
        if self.end_frame is None:
            return pd.Series(False, index=frames.index)
        f = pd.to_numeric(frames, errors="coerce")
        return f.notna() & (f < self.end_frame)

    def growth_per_division_note(self) -> str | None:
        if self.switch_frame is None:
            return None
        return (
            f"this split follows a media switch at frame {self.switch_frame}, and its "
            f"first {_SWITCH_TRANSIENT_H:g} h (to frame {self.end_frame}) need not be "
            "steady: cells can divide while shrinking. Read this ratio as a mixed "
            "value, or the split as a trajectory"
        )

    def transient_span(self) -> str | None:
        """The transient as a figure note names it, ``the 3 h transient (frames
        30-65)``, or ``None`` without a switch. The figures say which frames, the
        wiki's How to interpret why; the table keeps the full
        sentence (``growth_per_division_note``)."""
        if self.switch_frame is None or self.end_frame is None:
            return None
        return (
            f"the {_SWITCH_TRANSIENT_H:g} h transient "
            f"(frames {self.switch_frame}-{self.end_frame - 1})"
        )


_NO_SWITCH = _SwitchWindow(None, None, "unsplit timelapse: no media switch")


def _condition_switch_frames(config: Mapping[str, Any]) -> list[int]:
    """The frames the condition timeline switches medium at (after its first entry).

    Read through `condition_timeline`, the one reader movies draws its overlay from;
    ``[]`` when the timeline is absent or has a single condition.
    """
    starts = sorted({start for _label, start in condition_timeline(config)})
    return starts[1:]


def _switch_window(
    config: Mapping[str, Any],
    split_token: str | None,
    dt_h: float,
    *,
    first_recorded_frame: float | None = None,
) -> _SwitchWindow:
    """The post-switch transient of one split.

    With a condition timeline (``movies.timelapse_labels``) the window starts at
    the last medium switch at or before the split's analysis start and runs
    ``_SWITCH_TRANSIENT_H``; a split whose analysis window starts after that
    (every corpus ``starvedDrug``) has none. Without a timeline, the fallback below:
    the earliest-starting configured split follows no switch. Every later one is
    treated as following one, at its configured start frame: whether it is the
    amino-acid withdrawal (`starved`) or only the drug's arrival (`starvedDrug`) is not
    recorded anywhere a runner can read, so the rule cannot single `poor` out and
    says so in ``basis``. A split the config does not range is anchored on its
    first recorded frame and treated as post-switch (the conservative side).
    An experiment whose first split is already the withdrawal (20250911: `poor`
    from frame 1, no `rich`) escapes the window — its switch time is unknown.
    """
    if not split_token or split_token == ROOT_SPLIT_TOKEN:
        return _NO_SWITCH
    # Rounded before the ceiling: 3 h / (5 min) is 36.000000000000004 in floats.
    n_frames = int(np.ceil(round(_SWITCH_TRANSIENT_H / dt_h, 6))) if dt_h > 0 else 0
    switches = _condition_switch_frames(config)
    if switches:
        try:
            ranges_t = _resolve_split_ranges(config)
        except ValueError:
            ranges_t = []
        this_t = split_range_for_token(config, split_token) if ranges_t else None
        if this_t is not None:
            start_t: float | None = float(this_t[0])
        elif first_recorded_frame is not None and np.isfinite(first_recorded_frame):
            start_t = float(first_recorded_frame)
        else:
            start_t = None
        if start_t is not None:
            prior = [f for f in switches if f <= start_t]
            if not prior:
                return _SwitchWindow(
                    None,
                    None,
                    ("no medium switch in movies.timelapse_labels precedes this split"),
                )
            sw = max(prior)
            end = sw + n_frames
            if end <= start_t:
                return _SwitchWindow(
                    None,
                    None,
                    (
                        f"medium switch at frame {sw} (movies.timelapse_labels); its "
                        f"{_SWITCH_TRANSIENT_H:g} h transient ends at frame {end}, before "
                        f"this split's analysis window starts at frame {int(start_t)}: "
                        "nothing left out"
                    ),
                )
            return _SwitchWindow(
                sw,
                end,
                (
                    f"media switch at frame {sw} (movies.timelapse_labels): the first "
                    f"{_SWITCH_TRANSIENT_H:g} h after it (to frame {end}) are a transient"
                ),
            )
    try:
        ranges = _resolve_split_ranges(config)
    except ValueError:
        ranges = []
    this = split_range_for_token(config, split_token) if ranges else None
    if this is None:
        if first_recorded_frame is None or not np.isfinite(first_recorded_frame):
            return _SwitchWindow(
                None,
                None,
                (
                    f"split '{split_token}' has no range in splits.split_ranges and no "
                    "recorded frame: no transient window applied"
                ),
            )
        start = int(first_recorded_frame)
        return _SwitchWindow(
            start,
            start + n_frames,
            (
                f"split '{split_token}' has no range in splits.split_ranges, so its "
                f"first recorded frame ({start}) is taken as a media switch"
            ),
        )
    start = int(this[0])
    if start <= min(lo for _name, lo, _hi in ranges):
        return _SwitchWindow(None, None, "first split: no media switch precedes it")
    return _SwitchWindow(
        start,
        start + n_frames,
        (
            f"media switch at frame {start} (this split's start in splits.split_ranges; "
            "no movies.timelapse_labels to say where the medium switched), so every "
            "split after the first is treated as following a switch, and its first "
            f"{_SWITCH_TRANSIENT_H:g} h "
            f"(to frame {start + n_frames}) as a transient"
        ),
    )


def _end_division_valid(tracks: pd.DataFrame) -> pd.Series:
    """True where a track ENDS in a division that passed every validation criterion."""
    if "division_check" not in tracks.columns or "divided" not in tracks.columns:
        return pd.Series(False, index=tracks.index)
    ok = tracks["divided"].astype(bool) & (tracks["division_check"] == "checked")
    for col, _count in DIVISION_FAIL_COLUMNS:
        if col in tracks.columns:
            # A checked division always carries its three flags; a missing one is
            # not evidence that the criterion passed.
            ok &= pd.to_numeric(tracks[col], errors="coerce").fillna(1.0) <= 0
    return ok


def _add_cycle_validity(tracks: pd.DataFrame) -> pd.DataFrame:
    """Add each track's birth, end and cycle verdicts.

    Tracks and mothers are matched within a (channel, position). The added columns:

    * ``end_division_valid``: the track's own division passed validation.
    * ``birth_division_recorded``: its mother is in the table, divided, and named this
      track where the table names daughters.
    * ``birth_division_checked`` / ``birth_division_valid``: the mother's division was
      evaluated on all three criteria / passed them.
    * ``cycle_checkable`` / ``cycle_validated``: a recorded full cycle whose two
      divisions were both checked / both passed.
    * ``descendant_*``: the same for the last track of a pair or chain. Its birth must
      pass, and its own division only if it divides.

    Keep fractions are validated ÷ checkable: a division censored by the window's end is
    not a failed one. A founder has no birth division. Neither has the
    daughter of a mother whose pre-jump segment is missing from the table
    (``restore_track_identity`` dropped it).
    """
    t = tracks.copy()
    t["end_division_valid"] = _end_division_valid(t)
    end_checked = (
        t["divided"].astype(bool) & (t["division_check"] == "checked")
        if {"divided", "division_check"} <= set(t.columns)
        else pd.Series(False, index=t.index)
    )
    if t.empty or "mother_id" not in t.columns:
        for col in (
            "birth_division_recorded",
            "birth_division_checked",
            "birth_division_valid",
            "cycle_checkable",
            "cycle_validated",
            "descendant_recorded",
            "descendant_checkable",
            "descendant_validated",
        ):
            t[col] = False
        return t
    keys = [c for c in ("channel", "position") if c in t.columns]
    named_cols = [c for c in ("trackID_d1", "trackID_d2") if c in t.columns]
    mothers = t[
        [*keys, "trackID", "divided", "end_division_valid", *named_cols]
    ].rename(
        columns={
            "trackID": "mother_id",
            "divided": "_m_divided",
            "end_division_valid": "_m_valid",
            **{c: f"_m_{c}" for c in named_cols},
        }
    )
    mothers["_m_checked"] = end_checked.to_numpy()
    left = t[[*keys, "mother_id", "trackID"]].reset_index(drop=True)
    left["mother_id"] = pd.to_numeric(left["mother_id"], errors="coerce")
    mothers["mother_id"] = pd.to_numeric(mothers["mother_id"], errors="coerce")
    for k in keys:
        left[k] = left[k].astype(str)
        mothers[k] = mothers[k].astype(str)
    m = left.merge(mothers, on=[*keys, "mother_id"], how="left")
    named = pd.Series(True, index=m.index)
    if len(named_cols) == 2:
        d1 = pd.to_numeric(m["_m_trackID_d1"], errors="coerce")
        d2 = pd.to_numeric(m["_m_trackID_d2"], errors="coerce")
        stated = d1.notna() | d2.notna()
        named = ~stated | (m["trackID"] == d1) | (m["trackID"] == d2)
    has_mother = m["mother_id"].fillna(0) != 0
    recorded = (
        has_mother
        & m["_m_divided"].astype("boolean").fillna(False).astype(bool)
        & named
    )
    valid = recorded & m["_m_valid"].astype("boolean").fillna(False).astype(bool)
    checked = recorded & m["_m_checked"].astype("boolean").fillna(False).astype(bool)
    t["birth_division_recorded"] = recorded.to_numpy()
    t["birth_division_checked"] = checked.to_numpy()
    t["birth_division_valid"] = valid.to_numpy()
    full = (
        t["full_cycle"].astype(bool)
        if "full_cycle" in t.columns
        else pd.Series(False, index=t.index)
    )
    t["cycle_checkable"] = full & t["birth_division_checked"] & end_checked
    t["cycle_validated"] = full & t["birth_division_valid"] & t["end_division_valid"]
    # A DESCENDANT (the daughter of a heritability pair, the last track of a decay
    # chain) needs a validated birth, and its own division validated only if it divides:
    # requiring it to complete a cycle selected daughters that outlived loss, exit and
    # the window end, and inflated heritability r by 0.06-0.23 in starvedDrug on 20250612 /
    # 20250529 while leaving rich and poor 0-60 pairs (the validated-cycles follow-up,
    # 2026-10-06). A daughter that never divides carries no division to be an
    # artefact.
    divided = (
        t["divided"].astype(bool)
        if "divided" in t.columns
        else pd.Series(False, index=t.index)
    )
    t["descendant_recorded"] = t["birth_division_recorded"]
    t["descendant_checkable"] = t["birth_division_checked"] & (~divided | end_checked)
    t["descendant_validated"] = t["birth_division_valid"] & (
        ~divided | t["end_division_valid"]
    )
    return t


def _division_status(tracks: pd.DataFrame, dt_h: float) -> pd.DataFrame:
    """The division validation's verdict per (channel, level) in this split — what every cycle view inherits.

    ``channel`` (str), ``level``, ``division_metrics_status`` and
    ``division_status_reason``, from the same ``_division_tables`` the division
    rates are refused by. Empty when the tracks cannot express a division at all.
    """
    cols = ["channel", "level", "division_metrics_status", "division_status_reason"]
    need = {"channel", "level", "position", "divided", "n_frames", "growth_rate"}
    if tracks.empty or not need <= set(tracks.columns):
        return pd.DataFrame(columns=cols)
    _per_pos, pooled = _division_tables(tracks, dt_h, quiet=True, blank=False)
    if pooled.empty:
        return pd.DataFrame(columns=cols)
    out = pooled[cols].copy()
    out["channel"] = out["channel"].astype(str)
    return out


def _refused_levels(status: pd.DataFrame | None, channel: str) -> list[Any]:
    """The levels whose division metrics are refused for ``channel``."""
    if status is None or status.empty:
        return []
    sel = status[
        (status["channel"].astype(str) == channel)
        & (status["division_metrics_status"] == "refused")
    ]
    return list(sel["level"])


def _level_mask(df: pd.DataFrame, levels: list[Any]) -> pd.Series:
    """Rows whose level is one of ``levels`` — by equality, never by coercion."""
    if not levels or "level" not in df.columns:
        return pd.Series(False, index=df.index)
    return df["level"].isin(levels)


def _refused_rows(
    df: pd.DataFrame, refused_by_channel: dict[str, list[Any]]
) -> pd.Series:
    """Rows of ``df`` at a (channel, level) whose division metrics are refused."""
    out = pd.Series(False, index=df.index)
    for ch, levels in refused_by_channel.items():
        out |= (df["channel"].astype(str) == ch) & _level_mask(df, levels)
    return out


def _levels_text(levels: list[Any]) -> str:
    return ", ".join(level_label(v, prefix="") for v in levels)


def _channel_validation_ran(tracks: pd.DataFrame | None, channel: str) -> bool:
    """Was any division of ``channel`` actually checked against its mask stack?"""
    if tracks is None or tracks.empty or "division_check" not in tracks.columns:
        return False
    sel = tracks[tracks["channel"].astype(str) == channel]
    return bool((sel["division_check"] == "checked").any())


def _pooled_view_status(
    *,
    unit: str,
    n_used: int,
    n_checkable: int,
    n_recorded: int,
    n_min: int,
    refused: list[Any],
    all_levels: list[Any],
    validation_ran: bool,
) -> tuple[str, str]:
    """``(status, reason)`` of a per-channel estimate pooled over the levels kept.

    ``refused`` when division validation refuses every level of the
    channel; ``unvalidated``
    when no division of it could be checked (no mask stack); ``insufficient``
    when too few validated units remain; else ``ok`` (naming any refused level
    left out of the pool).
    """
    if all_levels and refused and all(lvl in refused for lvl in all_levels):
        return "refused", (
            f"division metrics refused at every level ({_levels_text(refused)}) "
            "by division validation; the reasons are in singlecell_division_summary"
        )
    if not validation_ran and n_used == 0:
        return "unvalidated", (
            f"divisions could not be validated (no {DIVISION_MASK_FILE} mask stack, or "
            "no labelID/bounding-box columns, beside the lineage table): this view "
            "reads validated cycles only"
        )
    left_out = (
        f"; levels refused by division validation left out: {_levels_text(refused)}"
        if refused
        else ""
    )
    counts = (
        f"{n_used} validated of {n_checkable} checkable ({n_recorded} recorded) {unit}"
    )
    if n_used < n_min:
        return (
            "insufficient",
            f"fewer than {n_min} validated {unit}: {counts}" + left_out,
        )
    return "ok", counts + left_out


def _keep(n_valid: float, n_recorded: float) -> float:
    return float(n_valid) / float(n_recorded) if n_recorded and n_recorded > 0 else _NAN


# The share of the level span one character of a "refused" block needs between
# two labelled levels for the blocks to sit side by side on one tier. At 7 pt type
# a character is ~3.8 pt wide and an edge block, aligned inward, needs 1.5 widths
# of room; the 7-inch figure has ~400 pt of axes, so one character needs ~1.5% of
# the span, and the constant leaves room above that. A legend name of 19 characters
# ("Auxotroph (mCherry)") so needs almost half the span, and closer levels take tiers.
_REFUSED_LABEL_SPAN_PER_CHAR = 0.025
_REFUSED_LABEL_MAX_TIERS = 4


def _mark_refused(
    ax: plt.Axes,
    levels: list[Any],
    refused_by_channel: dict[str, list[Any]],
    *,
    numeric: bool,
    palette: Mapping[str, str] | None,
) -> None:
    """Label each level whose division metrics are refused.

    One block per level: "refused:" over the names of the channels refused
    there, as the figure's legend names them, one per line, so a level
    is labelled once however many channels it refuses. Where labelled levels sit closer than the widest block needs
    (``_REFUSED_LABEL_SPAN_PER_CHAR`` of the span per character), neighbouring
    blocks drop to alternate tiers, a whole block apart, so they do not
    overprint. The rule reads the levels and names only, never the
    drawn geometry, which the callers' layout changes afterwards.

    Args:
        ax: The axes to label.
        levels: Every level on the axis, in axis order.
        refused_by_channel: Each channel's refused levels, keyed by the channel.
        numeric: Whether the axis is numeric (a level's x is its value) or
            categorical (a level's x is its index in ``levels``).
        palette: The figure's palette, whose legend names the label shows
            (`channel_legend`); a plain mapping or ``None`` shows the channel.
    """
    marked = [
        lvl
        for lvl in levels
        if any(lvl in refused for refused in refused_by_channel.values())
    ]
    if not marked:
        return
    blocks = {
        lvl: "\n".join(
            ["refused:"]
            + [
                channel_legend(palette, ch)
                for ch, refused in refused_by_channel.items()
                if lvl in refused
            ]
        )
        for lvl in marked
    }
    tiers = 1

    def _x(lvl: Any) -> float:
        return float(lvl) if numeric else float(levels.index(lvl))

    span = _x(levels[-1]) - _x(levels[0])
    if len(marked) > 1 and span > 0:
        min_gap = min(_x(b) - _x(a) for a, b in itertools.pairwise(marked)) / span
        widest = max(len(line) for text in blocks.values() for line in text.split("\n"))
        needed = _REFUSED_LABEL_SPAN_PER_CHAR * widest
        while tiers < _REFUSED_LABEL_MAX_TIERS and tiers * min_gap < needed:
            tiers += 1
    block_lines = max(text.count("\n") + 1 for text in blocks.values())
    for i, lvl in enumerate(marked):
        _mark_levels(
            ax,
            levels,
            [lvl],
            blocks[lvl],
            at_top=True,
            colour="#B03A2E",
            numeric=numeric,
            row=(i % tiers) * block_lines,
        )


#: What a refused level is, as a figure's left-out line names it.
_REFUSED_PHRASE = "left out (refused by division validation)"

#: One entry of a figure's left-out line, for `active_footnote`'s ``left_out``:
#: (phrase, reason or None, the names it lists, as shown).
_LeftOut = tuple[str, str | None, list[str]]


def _level_name(
    channel: Any,
    level: Any,
    palette: Mapping[str, str] | None = None,
) -> str:
    """A (channel, level) pair as a left-out line names it, the channel as the
    figure's legend does (`channel_legend` of *palette*): ``Prototroph (GFP) at
    5``; a plain mapping or none gives ``GFP at 5``."""
    return f"{channel_legend(palette, channel)} at {level_label(level, prefix='')}"


def _refused_entries(
    refused_by_channel: Mapping[str, Sequence[Any]],
    palette: Mapping[str, str] | None = None,
) -> list[_LeftOut]:
    """The refused (channel, level) pairs as one left-out entry, in order."""
    names = [
        _level_name(ch, v, palette)
        for ch, levels in refused_by_channel.items()
        for v in levels
    ]
    return [(_REFUSED_PHRASE, None, names)] if names else []


def _no_generation_time_entries(
    pooled: pd.DataFrame,
    palette: Mapping[str, str] | None,
    series: str = "",
) -> list[_LeftOut]:
    """The levels without a pooled generation time, one left-out entry per reason. ``series`` goes in front of the reason where the figure draws
    another series at those levels. A refused level is `_refused_entries`'."""
    out: list[_LeftOut] = []
    for status, why in _NO_GENERATION_TIME_WHY.items():
        rows = pooled[
            (pooled["generation_time_status"] == status)
            & (pooled["division_metrics_status"] != "refused")
        ]
        if len(rows):
            out.append(
                (
                    f"left out ({series}{why})",
                    None,
                    [
                        _level_name(ch, lv, palette)
                        for ch, lv in zip(rows["channel"], rows["level"], strict=True)
                    ],
                )
            )
    return out


def _cycle_footnote(
    refused_by_channel: dict[str, list[Any]],
    *extra: str | None,
    basis: bool = True,
    palette: Mapping[str, str] | None = None,
) -> tuple[str, list[_LeftOut]]:
    """One footnote's prose (the basis, then any extra note) and the refused
    levels it leaves out, for `_foot_note`, named as *palette*'s legend names
    them. ``basis=False`` leaves the validated-cycle basis out, for a view
    resting on something else."""
    parts = [_sentence(CYCLE_VALIDATION_NOTE)] if basis else []
    parts += [e for e in extra if e]
    return " ".join(parts), _refused_entries(refused_by_channel, palette)


def _sentence(text: str) -> str:
    """*text* as a sentence: its first letter upper case, a full stop at its end."""
    text = text.strip()
    return f"{text[:1].upper()}{text[1:]}" + ("" if text.endswith(".") else ".")


@contextlib.contextmanager
def _foot_note(
    fig: plt.Figure,
    text: str | None,
    left_out: Sequence[_LeftOut] = (),
):
    """Lay *fig* out and, around the save, add *text* broken into lines that fit
    its width to the stamped caption, and what the figure leaves out to the
    caption's ONE left-out line (`active_footnote`'s ``left_out``, beside the
    chambers a gate or the user left out). The stamped caption is
    the one text at the figure's foot, so nothing prints over anything; it takes its own room below the axes when the figure is saved."""
    fig.tight_layout()
    with active_footnote(wrap_footnote(fig, text), left_out=left_out):
        yield


def _write_cycle_validation(
    axis: GroupAxis | None,
    tracks: pd.DataFrame,
    pairs: pd.DataFrame,
    out: Path,
    *,
    status: pd.DataFrame | None = None,
    switch: _SwitchWindow = _NO_SWITCH,
    suffix: str = "",
) -> list[str]:
    """``singlecell_cycle_validation``: the per-(channel, level) evidence.

    For each unit the restricted views count — full cycles (D2, cycle completion),
    births (the lag), mother→daughter pairs (heritability) — how many were
    recorded, how many checkable (every division's criteria evaluated) and how
    many validated, and the keep fraction validated ÷ checkable; the recorded
    cycles born inside the post-switch
    transient (``_SWITCH_TRANSIENT_H``, left out of D2); the one-frame "cycles"
    (born and dividing on the same frame) that were never counted as cycles
    (``n_one_frame_cycles_excluded``); and the division validation's
    status and reason for the level. Mirrors ``singlecell_division_validation``.
    """
    if tracks.empty or "cycle_validated" not in tracks.columns:
        return []
    t = tracks.assign(channel=tracks["channel"].astype(str))
    t["_transient_cycle"] = t["full_cycle"].astype(bool) & switch.in_transient(
        t["birth_frame"]
    )
    if "one_frame_cycle" not in t.columns:
        t["one_frame_cycle"] = False
    grouped = (
        t.groupby(["channel", "level"], dropna=False)
        .agg(
            n_full_cycles_recorded=("full_cycle", "sum"),
            n_cycles_checkable=("cycle_checkable", "sum"),
            n_cycles_validated=("cycle_validated", "sum"),
            n_births_recorded=("birth_division_recorded", "sum"),
            n_births_checkable=("birth_division_checked", "sum"),
            n_births_validated=("birth_division_valid", "sum"),
            n_full_cycles_in_switch_transient=("_transient_cycle", "sum"),
            n_one_frame_cycles_excluded=("one_frame_cycle", "sum"),
        )
        .reset_index()
    )
    pair_cols = ["n_pairs_recorded", "n_pairs_checkable", "n_pairs_validated"]
    if not pairs.empty and "pair_validated" in pairs.columns:
        pc = (
            pairs.assign(channel=pairs["channel"].astype(str))
            .groupby(["channel", "level"], dropna=False)
            .agg(
                n_pairs_recorded=("pair_recorded", "sum"),
                n_pairs_checkable=("pair_checkable", "sum"),
                n_pairs_validated=("pair_validated", "sum"),
            )
            .reset_index()
        )
        grouped = grouped.merge(pc, on=["channel", "level"], how="left")
    else:
        for col in pair_cols:
            grouped[col] = 0
    grouped[pair_cols] = grouped[pair_cols].fillna(0).astype(int)
    for unit, n_valid, n_chk in (
        ("cycle", "n_cycles_validated", "n_cycles_checkable"),
        ("birth", "n_births_validated", "n_births_checkable"),
        ("pair", "n_pairs_validated", "n_pairs_checkable"),
    ):
        grouped[f"{unit}_keep_fraction"] = [
            _keep(v, c) for v, c in zip(grouped[n_valid], grouped[n_chk], strict=True)
        ]
    grouped["switch_frame"] = switch.switch_frame
    grouped["switch_transient_end_frame"] = switch.end_frame
    grouped["switch_transient_basis"] = switch.basis
    if status is not None and not status.empty:
        grouped = grouped.merge(status, on=["channel", "level"], how="left")
    else:
        grouped["division_metrics_status"] = None
        grouped["division_status_reason"] = None
    name = f"singlecell_cycle_validation{suffix}.csv"
    save_csv_atomic(
        out / name,
        name_axis_columns(grouped.sort_values(["channel", "level"]), axis),
        index=False,
    )
    return [name]


def _pair_gate(
    pairs: pd.DataFrame,
    channel: str,
    *,
    status: pd.DataFrame | None,
    tracks: pd.DataFrame | None,
    n_min: int,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """One channel's validated mother→daughter pairs and the columns that qualify them.

    Pairs at a level whose division metrics are refused are left out;
    of the rest, a pair counts
    when mother and daughter are both validated cycles (``pair_validated``), and
    the keep fraction is over the pairs whose divisions were all CHECKED
    (``pair_checkable``). A frame without those columns (built before validated
    cycles, or by a test) holds no validated pair.
    """
    sub = pairs[pairs["channel"].astype(str) == channel]
    refused = _refused_levels(status, channel)
    all_levels = list(pd.unique(sub["level"])) if "level" in sub.columns else []
    kept = sub[~_level_mask(sub, refused)]
    recorded = (
        kept["pair_recorded"].astype(bool)
        if "pair_recorded" in kept.columns
        else pd.Series(False, index=kept.index)
    )
    valid = (
        kept["pair_validated"].astype(bool)
        if "pair_validated" in kept.columns
        else pd.Series(False, index=kept.index)
    )
    checkable = (
        kept["pair_checkable"].astype(bool)
        if "pair_checkable" in kept.columns
        else pd.Series(False, index=kept.index)
    )
    used = kept[valid]
    n_rec, n_chk = int(recorded.sum()), int(checkable.sum())
    view_status, reason = _pooled_view_status(
        unit="mother→daughter pairs",
        n_used=len(used),
        n_checkable=n_chk,
        n_recorded=n_rec,
        n_min=n_min,
        refused=refused,
        all_levels=all_levels,
        validation_ran=_channel_validation_ran(tracks, channel),
    )
    return used, {
        "n_pairs_recorded": n_rec,
        "n_pairs_checkable": n_chk,
        "pair_keep_fraction": _keep(len(used), n_chk),
        "levels_refused": _levels_text(refused),
        "status": view_status,
        "status_reason": reason,
        "_refused": refused,
    }


def _plot_heritability(
    pairs: pd.DataFrame,
    out: Path,
    color_map: dict[str, str],
    *,
    suffix: str = "",
    status: pd.DataFrame | None = None,
    tracks: pd.DataFrame | None = None,
) -> list[str]:
    """Mother→daughter per-track growth scatter + Pearson/Spearman r per channel.

    **Validated cycles only.** A pair counts when mother AND daughter
    are both validated cycles: born from a validated division and ending in one.
    That covers the link (the daughter's birth is the mother's end division) and
    is the user's "both cycles" reading — it is also a definitional change from
    the earlier "any mother→daughter pair with a growth value": founder mothers
    and daughters that never divide are no longer pairs, so the estimate carries
    cycle-completion selection. Levels whose division metrics are refused are left out of the channel's pool; ``n_pairs_recorded`` / ``pair_keep_fraction``
    say how much validation removed. A channel with too few validated pairs gets
    a row with blank statistics and ``status_reason``, never a missing row.
    """
    if pairs.empty:
        return []
    df = pairs.dropna(subset=["mother_gr", "daughter_gr"]).copy()
    if df.empty:
        return []
    written: list[str] = []
    rows: list[dict[str, Any]] = []
    for ch in sorted(df["channel"].astype(str).unique()):
        sub, gate = _pair_gate(
            df, ch, status=status, tracks=tracks, n_min=_CYCLE_MIN_UNITS
        )
        x = sub["mother_gr"].to_numpy(dtype=float)
        y = sub["daughter_gr"].to_numpy(dtype=float)
        refused = gate.pop("_refused")
        pr = pp = sr = sp = _NAN
        if gate["status"] == "ok":
            # Symmetric stat tokens (Pearson + Spearman) per the output-naming rule.
            try:
                pr, pp = pearsonr(x, y)
            except (ValueError, FloatingPointError):
                pr, pp = _NAN, _NAN
            try:
                sr, sp = spearmanr(x, y)
            except (ValueError, FloatingPointError):
                sr, sp = _NAN, _NAN
        rows.append(
            {
                "channel": ch,
                "n_pairs": int(x.size),
                "pearson_r": float(pr),
                "pearson_p": float(pp),
                "spearman_r": float(sr),
                "spearman_p": float(sp),
                **gate,
            }
        )
        if gate["status"] != "ok":
            logger.info(
                "Heritability for %s not estimated: %s", ch, gate["status_reason"]
            )
            continue

        colour = channel_colour(color_map, ch)
        fig, ax = plt.subplots(figsize=(6, 6.5))
        ax.scatter(x, y, s=6, alpha=0.25, color=colour, edgecolors="none")
        lim_lo = float(np.nanmin([x.min(), y.min()]))
        lim_hi = float(np.nanmax([x.max(), y.max()]))
        ax.plot([lim_lo, lim_hi], [lim_lo, lim_hi], "k--", linewidth=0.8, alpha=0.6)
        ax.axhline(0.0, color="#999", linewidth=0.6)
        ax.axvline(0.0, color="#999", linewidth=0.6)
        _apply_plot_style(
            ax,
            xlabel="Mother per-track growth (h⁻¹, signed)",
            ylabel="Daughter per-track growth (h⁻¹, signed)",
            y_from_zero=True,
            title=(
                f"{channel_legend(color_map, ch)} growth heritability\n"
                f"{_pearson_caption(pr, x.size)}; keep {gate['pair_keep_fraction']:.2f}"
            ),
        )
        fname = f"singlecell_heritability_{ch}{suffix}.png"
        with _foot_note(fig, *_cycle_footnote({ch: refused}, palette=color_map)):
            _save_figure_atomic(fig, out / fname, dpi=PLOT_DPI)
        plt.close(fig)
        written.append(fname)

    if rows:
        save_csv_atomic(
            out / f"singlecell_heritability_summary{suffix}.csv",
            pd.DataFrame(rows).sort_values("channel"),
            index=False,
        )
        written.append(f"singlecell_heritability_summary{suffix}.csv")
    return written


# `_random_intercept_variance` / `_fit_random_intercept` moved to
# `_helpers/stats.py`: growth_significance needed the same fit and,
# with the helper private to this module, it kept a hand-pinned `lbfgs` for a
# week after the defect was fixed here. Imported from the package above.


def _heritability_degenerate_note(*, boundary: bool, at_start: bool) -> str:
    """The heritability figure title's note on a degenerate random intercept.

    A boundary fit (variance 0) has collapsed to OLS, so its CI is the OLS one;
    a fit left at its start never estimated the variance, so its SE/CI are not
    MLEs and are not OLS either. The title says the same as the row's
    ``read_instead``.

    Args:
        boundary: The between-position variance landed on zero.
        at_start: Every optimiser returned its starting variance.
    """
    if at_start:
        return "\nintercept variance not estimated: SE/CI not MLEs"
    if boundary:
        return "\nrandom intercept degenerate: CI is OLS"
    return ""


def _fit_heritability_mixed_effects(
    pairs: pd.DataFrame,
    out: Path,
    color_map: dict[str, str],
    *,
    suffix: str = "",
    status: pd.DataFrame | None = None,
    tracks: pd.DataFrame | None = None,
) -> list[str]:
    """Mother-to-daughter growth heritability with a random intercept per position.

    Fits ``daughter_gr ~ mother_gr + (1 | position)`` per channel. Pairs of one position
    share a microenvironment and one dose, and the pooled correlation in
    ``_plot_heritability`` treats them as independent. Here the position is the
    replicate. Each position has one level: a random intercept is identifiable, a random
    slope is not.

    The pairs are the validated ones of ``_plot_heritability``, refused levels left out. A channel needs ``_MIXED_MIN_PAIRS`` pairs at ``_MIXED_MIN_POSITIONS``
    positions.

    Writes a summary CSV and, per fitted channel, the scatter with the fixed-effect line
    and its 95% CI band. A channel that cannot be fitted keeps a row with blank
    estimates and the reason. ``random_intercept_degenerate`` flags a fit whose
    intercept variance is 0 or was never estimated. Returns the written file names.
    """
    if pairs.empty:
        return []
    df = pairs.dropna(subset=["mother_gr", "daughter_gr", "position"]).copy()
    if df.empty:
        return []
    written: list[str] = []
    rows: list[dict[str, Any]] = []
    for ch in sorted(df["channel"].astype(str).unique()):
        sub, gate = _pair_gate(
            df, ch, status=status, tracks=tracks, n_min=_MIXED_MIN_PAIRS
        )
        refused = gate.pop("_refused")
        # Need _MIXED_MIN_POSITIONS positions and enough pairs for a stable
        # random-intercept fit.
        if gate["status"] == "ok" and sub["position"].nunique() < _MIXED_MIN_POSITIONS:
            gate["status"], gate["status_reason"] = (
                "insufficient",
                (
                    f"validated pairs at {sub['position'].nunique()} position(s): a "
                    f"random intercept per position needs at least {_MIXED_MIN_POSITIONS}"
                ),
            )
        if gate["status"] != "ok":
            logger.info(
                "Heritability mixed-effects skipped for %s: %s",
                ch,
                gate["status_reason"],
            )
            rows.append(
                {
                    "channel": ch,
                    "n_pairs": int(len(sub)),
                    "n_positions": int(sub["position"].nunique()),
                    **gate,
                }
            )
            continue
        data = sub[["daughter_gr", "mother_gr", "position"]].copy()
        try:
            model = smf.mixedlm(
                "daughter_gr ~ mother_gr", data, groups=data["position"]
            )
            result, optimiser = _fit_random_intercept(model)
        except Exception as exc:  # noqa: BLE001 - besteffort
            logger.warning("Heritability mixed-effects fit failed for %s: %s", ch, exc)
            # Keep the channel's row, as every other cannot-fit path does: its
            # counts stand, the estimates stay blank and the error is the
            # reason.
            detail = " ".join(str(exc).split())
            gate["status"] = "failed"
            gate["status_reason"] = (
                f"the mixed-effects fit raised {type(exc).__name__}"
                + (f": {detail}" if detail else "")
            )
            rows.append(
                {
                    "channel": ch,
                    "n_pairs": int(len(data)),
                    "n_positions": int(data["position"].nunique()),
                    **gate,
                }
            )
            continue
        slope = float(result.params.get("mother_gr", float("nan")))
        slope_se = float(result.bse.get("mother_gr", float("nan")))
        try:
            ci = result.conf_int().loc["mother_gr"]
            ci_low, ci_high = float(ci.iloc[0]), float(ci.iloc[1])
        except Exception:  # noqa: BLE001 - besteffort
            ci_low = ci_high = float("nan")
        group_var = _random_intercept_variance(result)
        try:
            resid_var = float(result.scale)
        except Exception:  # noqa: BLE001 - besteffort
            resid_var = float("nan")
        # A variance is unreadable without its scale, which is why the bare
        # `position_intercept_var` column could sit at 0.0 for months beside a
        # `converged=True` and mean nothing to a reader. The ICC says how much of
        # the total variance is between positions — the quantity the model exists
        # to estimate — and the degenerate flag says when there is none to report.
        # A variance the optimiser never moved from its start is not an estimate
        # (ICC exactly 0.5): blank it rather than print it.
        at_start = optimiser == "start"
        if at_start:
            group_var = float("nan")
        total_var = group_var + resid_var
        icc = group_var / total_var if total_var > 0 else float("nan")
        boundary = bool(np.isfinite(group_var) and group_var <= 0.0)
        degenerate = boundary or at_start
        rows.append(
            {
                "channel": ch,
                "n_pairs": int(len(data)),
                "n_positions": int(data["position"].nunique()),
                "intercept": float(result.params.get("Intercept", float("nan"))),
                "heritability_slope": slope,
                "heritability_slope_se": slope_se,
                "heritability_slope_ci_low": ci_low,
                "heritability_slope_ci_high": ci_high,
                "heritability_slope_p": float(
                    result.pvalues.get("mother_gr", float("nan"))
                ),
                "position_intercept_var": group_var,
                "residual_var": resid_var,
                "position_icc": icc,
                # Keep the row and FLAG it, never drop it — the same rule the five
                # other non-identifiable-fit sites follow. `converged` is NOT the
                # gate: it reads True on every degenerate fit measured.
                "random_intercept_degenerate": int(degenerate),
                "fit_optimiser": optimiser,
                "read_instead": (
                    "slope is the OLS slope; SE/CI/p pool pairs as independent"
                    if boundary
                    else "the random-intercept variance was not estimated (every "
                    "optimiser stayed at its start); the slope is a point estimate "
                    "only, its SE/CI/p are not MLEs"
                    if at_start
                    else ""
                ),
                "converged": bool(getattr(result, "converged", False)),
                **gate,
            }
        )
        if at_start:
            logger.warning(
                "Heritability mixed-effects for %s: every optimiser returned its "
                "starting random-effect variance, so it is not an estimate; read "
                "the slope as a point estimate only.",
                ch,
            )
        elif degenerate:
            logger.warning(
                "Heritability mixed-effects for %s: the between-position variance "
                "is 0 with every optimiser, so the slope stands but its SE, CI and "
                "p treat %d pairs across %d positions as independent.",
                ch,
                len(data),
                data["position"].nunique(),
            )

        # Fitted overlay: the mother→daughter scatter + the mixed-model fixed-effect
        # line with a proper 95% CI band (from the fixed-effect covariance).
        colour = channel_colour(color_map, ch)
        x = data["mother_gr"].to_numpy(dtype=float)
        y = data["daughter_gr"].to_numpy(dtype=float)
        fig, ax = plt.subplots(figsize=(6, 6))
        ax.scatter(x, y, s=6, alpha=0.25, color=colour, edgecolors="none")
        grid = np.linspace(float(x.min()), float(x.max()), 50)
        design = np.column_stack([np.ones_like(grid), grid])
        beta = np.array(
            [
                float(result.params.get("Intercept", 0.0)),
                float(result.params.get("mother_gr", 0.0)),
            ]
        )
        pred = design @ beta
        ax.plot(grid, pred, color=colour, linewidth=2)
        try:
            cov = result.cov_params()
            cov_fe = cov.loc[
                ["Intercept", "mother_gr"], ["Intercept", "mother_gr"]
            ].to_numpy(dtype=float)
            # A boundary fit (singular random-effects covariance — common when
            # between-position variance collapses to ~0) can leave cov_fe non-PSD,
            # so the per-point quadratic form goes slightly negative → sqrt NaN →
            # gappy CI band. Clip at 0 before sqrt.
            quad = np.einsum("ij,jk,ik->i", design, cov_fe, design)
            se_pred = np.sqrt(np.clip(quad, 0.0, None))
            band = 1.96 * se_pred
            ax.fill_between(grid, pred - band, pred + band, color=colour, alpha=0.15)
        except Exception as exc:  # noqa: BLE001 - besteffort
            logger.debug("Heritability CI band failed for %s: %s", ch, exc)
        ax.axhline(0.0, color="#999", linewidth=0.6)
        ax.axvline(0.0, color="#999", linewidth=0.6)
        _apply_plot_style(
            ax,
            xlabel="Mother per-track growth (h⁻¹, signed)",
            ylabel="Daughter per-track growth (h⁻¹, signed)",
            y_from_zero=True,
            title=(
                f"{channel_legend(color_map, ch)} heritability "
                f"(mixed-effects slope = {slope:.2f}, "
                f"n = {len(data)}; keep {gate['pair_keep_fraction']:.2f})"
                + _heritability_degenerate_note(boundary=boundary, at_start=at_start)
            ),
        )
        fname = f"singlecell_heritability_mixed_effects_{ch}{suffix}.png"
        with _foot_note(fig, *_cycle_footnote({ch: refused}, palette=color_map)):
            _save_figure_atomic(fig, out / fname, dpi=PLOT_DPI)
        plt.close(fig)
        written.append(fname)

    if rows:
        save_csv_atomic(
            out / f"singlecell_heritability_mixed_effects_summary{suffix}.csv",
            pd.DataFrame(rows).sort_values("channel"),
            index=False,
        )
        written.append(f"singlecell_heritability_mixed_effects_summary{suffix}.csv")
    return written


def _plot_intensity_physiology(
    axis: GroupAxis | None,
    intensity: pd.DataFrame,
    out: Path,
    color_map: dict[str, str],
    *,
    suffix: str = "",
) -> list[str]:
    """Fluorescence-intensity physiology: intensity vs dose, and intensity↔growth.

    Turns the last measured-but-unused per-cell column family (``intensity_mean``)
    into (a) a per-position median-intensity-vs-Cm line (mean ± 95% CI, positions
    as replicates) and (b) a per-channel intensity-vs-growth hexbin (the review's
    "growth-vs-intensity hexbins") with the cell-frame Pearson r in the title.
    Per (channel, Cm) statistics — n, median/mean intensity, and the symmetric
    Pearson/Spearman intensity↔growth correlation — go to
    ``singlecell_intensity_summary.csv``. Best-effort: an older CSV without
    ``intensity_mean`` skips the whole family; without ``growth`` only the
    intensity-vs-Cm line + the descriptive summary columns are produced.
    """
    if intensity.empty or "intensity_mean" not in intensity.columns:
        return []
    df = intensity.dropna(subset=["level", "intensity_mean"]).copy()
    if df.empty:
        return []
    written: list[str] = []
    has_growth = "growth" in df.columns

    # (a) Median intensity vs Cm (per-position medians → mean ± 95% CI).
    per_pos = (
        df.groupby(["channel", "level", "position"])
        .agg(median_intensity=("intensity_mean", "median"))
        .reset_index()
    )
    fig, ax = plt.subplots(figsize=(7, 5))
    levels = _shared_levels(per_pos)
    for ch in sorted(per_pos["channel"].astype(str).unique()):
        sub = per_pos[per_pos["channel"].astype(str) == ch]
        _ci_line(
            ax,
            sub,
            "median_intensity",
            channel_legend(color_map, ch),
            channel_colour(color_map, ch),
            levels,
        )
    _apply_plot_style(
        ax,
        xlabel=axis_label(axis),
        ylabel="Median fluorescence intensity (a.u.)",
        title=f"Fluorescence intensity{axis_vs_phrase(axis)}",
    )
    ax.legend(fontsize=9)
    fig.tight_layout()
    _save_if_drawn(
        fig, ax, out / f"singlecell_intensity_vs_{axis_slug(axis)}{suffix}.png", written
    )

    # (b) Intensity vs growth hexbin + per (channel, Cm) correlation summary.
    rows: list[dict[str, Any]] = []
    for ch in sorted(df["channel"].astype(str).unique()):
        cdf = df[df["channel"].astype(str) == ch]
        if has_growth:
            gdf = cdf.dropna(subset=["growth"])
            x = gdf["intensity_mean"].to_numpy(dtype=float)
            y = gdf["growth"].to_numpy(dtype=float)
            if x.size >= 3:
                try:
                    pr, _ = pearsonr(x, y)
                except (ValueError, FloatingPointError):
                    pr = float("nan")
                fig, ax = plt.subplots(figsize=(6.5, 5))
                hb = ax.hexbin(x, y, gridsize=40, cmap="viridis", mincnt=1, bins="log")
                fig.colorbar(hb, ax=ax, label="Cell-frames (log scale)")
                ax.axhline(0.0, color="#bbbbbb", linewidth=0.6)
                _apply_plot_style(
                    ax,
                    xlabel="Fluorescence intensity (a.u.)",
                    ylabel="Per-window growth (h⁻¹, signed)",
                    y_from_zero=True,
                    title=f"{channel_legend(color_map, ch)} intensity vs growth\n{_pearson_caption(pr, x.size)}",
                )
                fig.tight_layout()
                fname = f"singlecell_intensity_vs_growth_{ch}{suffix}.png"
                _save_figure_atomic(fig, out / fname, dpi=PLOT_DPI)
                plt.close(fig)
                written.append(fname)

        for cm in sorted(cdf["level"].unique()):
            grp = cdf[cdf["level"] == cm]
            inten = grp["intensity_mean"].to_numpy(dtype=float)
            row: dict[str, Any] = {
                "channel": ch,
                "level": cm,
                "n": int(inten.size),
                "median_intensity": float(np.median(inten)),
                "mean_intensity": float(np.mean(inten)),
                "pearson_r": float("nan"),
                "pearson_p": float("nan"),
                "spearman_r": float("nan"),
                "spearman_p": float("nan"),
            }
            if has_growth:
                gg = grp.dropna(subset=["growth"])
                xi = gg["intensity_mean"].to_numpy(dtype=float)
                yi = gg["growth"].to_numpy(dtype=float)
                if xi.size >= 3:
                    try:
                        pr, pp = pearsonr(xi, yi)
                        row["pearson_r"], row["pearson_p"] = float(pr), float(pp)
                    except (ValueError, FloatingPointError):
                        pass
                    try:
                        sr, sp = spearmanr(xi, yi)
                        row["spearman_r"], row["spearman_p"] = float(sr), float(sp)
                    except (ValueError, FloatingPointError):
                        pass
            rows.append(row)

    if rows:
        save_csv_atomic(
            out / f"singlecell_intensity_summary{suffix}.csv",
            name_axis_columns(
                pd.DataFrame(rows).sort_values(["channel", "level"]), axis
            ),
            index=False,
        )
        written.append(f"singlecell_intensity_summary{suffix}.csv")
    return written


_BACKGROUND_PANELS: dict[str, str] = {
    bg: f"minus the {bg} background" for bg in REPORTER_BACKGROUNDS
}


def _background_value_column(background: str) -> str:
    """The bucket column holding one background, ``background_<background>``."""
    return f"background_{background}"


#: The per-cell-frame value columns of one reporter bucket, in table order.
_EXPRESSION_VALUE_COLUMNS: tuple[str, ...] = (
    "raw",
    *(_background_value_column(bg) for bg in REPORTER_BACKGROUNDS),
    *(expression_value_column(bg) for bg in REPORTER_BACKGROUNDS),
)
#: The cell-minus-background columns of a reporter bucket, one per background.
_EXPRESSION_MINUS_COLUMNS: list[str] = [
    expression_value_column(bg) for bg in REPORTER_BACKGROUNDS
]


#: The width a reporter summary reports beside each background's centre, each
#: a column ``<stat>_minus_<background>``: the quartiles, the
#: interquartile range, the median absolute deviation from the median (MAD,
#: unscaled, in counts) and MAD over the median, a robust coefficient of
#: variation. None of them says whether the distribution has one mode or two.
_SPREAD_STATS: tuple[str, ...] = ("q25", "q75", "iqr", "mad", "mad_over_median")


def _expression_spread(values: np.ndarray) -> dict[str, float]:
    """One background's cell-minus-background readings, summarised by a centre
    and a width that a skewed distribution does not distort.

    ``n`` counts the finite readings (the local background is NaN in a packed
    neighbourhood, so it can rest on fewer cells than the other two);
    ``mad_over_median`` is NaN where the median is zero or below, because a
    ratio to a centre at or under the background is no measure of relative
    width. The IQR and MAD, in counts, are reported there all the same.
    """
    v = np.asarray(values, dtype=float)
    v = v[np.isfinite(v)]
    if not v.size:
        return {"n": 0, "median": _NAN, **dict.fromkeys(_SPREAD_STATS, _NAN)}
    q25, med, q75 = (float(q) for q in np.percentile(v, [25.0, 50.0, 75.0]))
    mad = float(np.median(np.abs(v - med)))
    return {
        "n": int(v.size),
        "median": med,
        "q25": q25,
        "q75": q75,
        "iqr": q75 - q25,
        "mad": mad,
        "mad_over_median": mad / med if med > 0 else _NAN,
    }


def _expression_position_summary(
    df: pd.DataFrame,
    sparse_pairs: SparsePairs,
    reporter_excluded: Mapping[int, str] | None,
) -> pd.DataFrame:
    """``singlecell_expression_positions``: one row per (reporter,
    channel, level, position), its centre and width per background.

    Built from the UNGATED rows: every position keeps its row, flagged by the
    gate (``_flag_excluded_rows``: ``sparse_excluded``, ``declared_excluded``,
    ``coupled_excluded``) and by ``reporter_excluded``
    (``acquisition.reporter_excluded_positions``), so the position-to-position
    spread the pooled row hides can be read beside it.
    """
    rows: list[dict[str, Any]] = []
    keys = ["reporter", "channel", "level", "position"]
    for key, grp in df.groupby(keys, sort=False):
        reporter, channel, level, position = cast(tuple[Any, ...], key)
        row: dict[str, Any] = {
            "reporter": reporter,
            "channel": channel,
            "level": level,
            "position": position,
            "n": int(len(grp)),
            "median_raw": float(grp["raw"].median()),
            **{
                f"median_{_background_value_column(bg)}": float(
                    grp[_background_value_column(bg)].median()
                )
                for bg in REPORTER_BACKGROUNDS
            },
        }
        for bg in REPORTER_BACKGROUNDS:
            spread = _expression_spread(
                grp[expression_value_column(bg)].to_numpy(dtype=float)
            )
            row.update({f"{stat}_minus_{bg}": value for stat, value in spread.items()})
        rows.append(row)
    table = pd.DataFrame(rows)
    if table.empty:
        return table
    _flag_excluded_rows(table, sparse_pairs)
    table["reporter_excluded"] = reporter_row_mask(table, reporter_excluded).to_numpy()
    table["bleed_through_correction"] = "none"
    return table.sort_values(["reporter", "position"], kind="stable")


def _expression_time_course(
    df: pd.DataFrame,
    frame_minutes: Mapping[int, Mapping[int, float]] | None,
    nominal_min: float,
) -> pd.DataFrame:
    """One reporter's value per (level, frame): the pooled medians, and the
    position mean and 95% CI across positions (positions as replicates).

    ``hours`` is the mean over contributing positions of the frame's hour, on each
    position's recorded acquisition time when it times every frame, else the
    nominal interval (``frame_hours``).
    """
    keys = ["level", "frame"]
    grp = df.groupby(keys)
    pooled = grp[list(_EXPRESSION_VALUE_COLUMNS)].median()
    pooled.columns = ["median_" + c.removeprefix("expression_") for c in pooled.columns]
    out = pooled.copy()
    out.insert(0, "n_positions", grp["position"].nunique())
    out.insert(0, "n_cells", grp.size())
    per_pos = (
        df.groupby([*keys, "position"])[_EXPRESSION_MINUS_COLUMNS]
        .median()
        .reset_index()
    )
    for bg in REPORTER_BACKGROUNDS:
        col = expression_value_column(bg)
        g = per_pos.groupby(keys)[col]
        out[f"position_mean_minus_{bg}"] = g.mean()
        out[f"position_ci95_minus_{bg}"] = _ci95_across_positions(
            g.std(ddof=1).reindex(out.index).to_numpy(dtype=float),
            g.count().reindex(out.index).to_numpy(dtype=float),
        )
    hours: dict[tuple[int, int], float] = {}
    for pos, sub in (
        per_pos[["position", "frame"]].drop_duplicates().groupby("position")
    ):
        frames = sorted(int(f) for f in sub["frame"])
        hs, _src = frame_hours(frames, (frame_minutes or {}).get(int(pos)), nominal_min)
        hours.update({(int(pos), f): h for f, h in zip(frames, hs, strict=True)})
    per_pos["hours"] = [
        hours[(int(p), int(f))]
        for p, f in zip(per_pos["position"], per_pos["frame"], strict=True)
    ]
    out["hours"] = per_pos.groupby(keys)["hours"].mean()
    return out.reset_index()


def _pearson_caption(r: float, n: int) -> str:
    """``"Pearson r = 0.12, n = 249,658"``: a scatter panel's statistics, drawn on the
    title's second line so two side-by-side panel titles do not run into each other.
    """
    return f"Pearson r = {r:.2f}, n = {int(n):,}"


def _correlations(x: np.ndarray, y: np.ndarray) -> tuple[float, float, int]:
    """``(pearson, spearman, n)`` of the pairs where both are finite; NaN under 3."""
    ok = np.isfinite(x) & np.isfinite(y)
    x, y = x[ok], y[ok]
    # Fewer than 3 pairs, or a constant side, has no correlation to report.
    if x.size < 3 or np.ptp(x) == 0 or np.ptp(y) == 0:
        return float("nan"), float("nan"), int(x.size)
    out = []
    for fn in (pearsonr, spearmanr):
        try:
            out.append(float(fn(x, y)[0]))
        except (ValueError, FloatingPointError):
            out.append(float("nan"))
    return out[0], out[1], int(x.size)


def _pooled_reporter_rows(
    bucket: pd.DataFrame,
    sparse_pairs: SparsePairs,
    reporter_excluded: Mapping[int, str] | None,
) -> tuple[pd.DataFrame, pd.Series]:
    """The reporter rows every POOLED reporter view reads: those with a level,
    minus the ``sparse_pairs`` rows, minus the positions whose reporter readout
    is declared out; and beside them, per (reporter, level), how many
    positions that declaration took out. The one rule the writers draw by and
    the split's record of what it owes is taken from."""
    if bucket is None or bucket.empty or "reporter" not in bucket.columns:
        return pd.DataFrame(columns=["reporter", "level"]), pd.Series(dtype=int)
    df = without_sparse_pairs(bucket.dropna(subset=["level"]), sparse_pairs)
    if df.empty:
        return df, pd.Series(dtype=int)
    out_rows = reporter_row_mask(df, reporter_excluded)
    n_out = (
        df[out_rows].groupby(["reporter", "level"])["position"].nunique()
        if out_rows.any()
        else pd.Series(dtype=int)
    )
    return df[~out_rows], n_out


#: The split record's key for the reporter files that split owes.
_REPORTER_VIEWS_KEY = "reporter_views"
#: The split record's key saying the split owes the circularity files: its
#: lineage tables carried a perimeter. A record without it owes none.
_CIRCULARITY_VIEW_KEY = "circularity_view"


def _circularity_owed(data: Mapping[str, pd.DataFrame]) -> bool:
    """Does this split owe the circularity files: has some row with a level a
    binned outline? From the split's own rows, never from what was written."""
    rows = data.get("circularity_frames", pd.DataFrame())
    return bool(
        not rows.empty and "level" in rows.columns and rows["level"].notna().any()
    )


def _reporter_views_owed(
    data: Mapping[str, pd.DataFrame],
    sparse_pairs: SparsePairs,
    reporter_excluded: Mapping[int, str] | None,
) -> dict[str, Any]:
    """What one split's reporter view owes, decided from the split's own rows
    by `_pooled_reporter_rows`, never from what was written (a view that
    failed still owes its files): the reporters with a time course
    (``over_time``; the pooled summary is owed with any), those with a total
    (``total_over_time``, from the lineage-total rows), and whether the
    per-position table is (some row with a level whose position is not
    declared out). A split whose rows are all declared out, or all below the
    sparse gate, owes none of them; run() records this beside the outputs and
    verify reads it, because the gate is per split."""
    every = data.get("reporter", pd.DataFrame())
    pooled, _ = _pooled_reporter_rows(every, sparse_pairs, reporter_excluded)
    totals, _ = _pooled_reporter_rows(
        data.get("reporter_total", pd.DataFrame()), sparse_pairs, reporter_excluded
    )
    rows = (
        every.dropna(subset=["level"])
        if not every.empty and "reporter" in every.columns
        else pd.DataFrame()
    )
    return {
        "over_time": sorted(pooled["reporter"].astype(str).unique()),
        "total_over_time": sorted(totals["reporter"].astype(str).unique()),
        "positions_table": bool(
            not rows.empty and not reporter_row_mask(rows, reporter_excluded).all()
        ),
    }


def _plot_reporter_expression(
    axis: GroupAxis | None,
    bucket: pd.DataFrame,
    out: Path,
    color_map: dict[str, str],
    *,
    suffix: str = "",
    frame_minutes: Mapping[int, Mapping[int, float]] | None = None,
    dt_h: float = _DEFAULT_TIME_BETWEEN_MIN / 60.0,
    reporter_excluded: Mapping[int, str] | None = None,
    sparse_pairs: SparsePairs = frozenset(),
) -> list[str]:
    """The reporter readout under ``fluorescence_is_expression``.

    Writes, per reporter, a time course per level, the level medians against the axis,
    and expression against the cell's growth. One summary table covers every reporter.
    Every view shows the cell minus each of `REPORTER_BACKGROUNDS` side by side, because
    none is established as right and they rank the levels differently. There
    is no bleed-through correction; every figure and the summary say so. The views are
    drawn on a categorical axis too.

    Pass the ungated rows as ``bucket``. ``singlecell_expression_positions``
    keeps every position, flagged. The pooled views leave out the ``sparse_pairs``, and
    the positions in ``reporter_excluded``; ``n_positions_reporter_excluded`` counts the
    latter. Nothing is written when every position is in
    ``reporter_excluded``. The caller sets `active_reporter_exclusions`, which names
    them on the figures.
    """
    if bucket.empty or "reporter" not in bucket.columns:
        return []
    df = bucket.dropna(subset=["level"]).copy()
    if df.empty:
        return []
    # The bleed-through note rides the foot caption's one door, so it never
    # overprints the exclusion lines beside it. It is the shared note, said on
    # the face of every reporter figure (one text).
    with active_footnote(BLEED_THROUGH_NOTE):
        return _draw_reporter_expression(
            df,
            axis,
            out,
            color_map,
            suffix=suffix,
            frame_minutes=frame_minutes,
            dt_h=dt_h,
            reporter_excluded=reporter_excluded,
            sparse_pairs=sparse_pairs,
        )


def _draw_reporter_expression(
    df: pd.DataFrame,
    axis: GroupAxis | None,
    out: Path,
    color_map: dict[str, str],
    *,
    suffix: str,
    frame_minutes: Mapping[int, Mapping[int, float]] | None,
    dt_h: float,
    reporter_excluded: Mapping[int, str] | None,
    sparse_pairs: SparsePairs = frozenset(),
) -> list[str]:
    """`_plot_reporter_expression`'s body, its figures saved under its footnote."""
    written: list[str] = []
    # Every position, flagged, from the ungated rows; what follows pools.
    # With every position's reporter readout declared out there is no readout,
    # so nothing is written, the named skip verify expects.
    per_position = _expression_position_summary(df, sparse_pairs, reporter_excluded)
    if not per_position.empty and not per_position["reporter_excluded"].all():
        positions_name = f"singlecell_expression_positions{suffix}.csv"
        save_csv_atomic(
            out / positions_name, name_axis_columns(per_position, axis), index=False
        )
        written.append(positions_name)
    df, n_out = _pooled_reporter_rows(df, sparse_pairs, reporter_excluded)
    pooled_keys = set(zip(df["reporter"], df["level"], strict=True))
    for key in n_out.index:
        if key not in pooled_keys:
            name, lvl = key
            logger.warning(
                "Reporter %s, %s: every position's reporter readout is declared "
                "out (acquisition.reporter_excluded_positions) — no pooled row",
                name,
                level_text(lvl, axis),
            )
    if df.empty:
        return written

    def n_excluded(name: str, lvl: Any) -> int:
        return int(n_out.get((name, lvl), 0))

    levels = _shared_levels(df)
    colours = level_colours(levels)
    nominal_min = float(dt_h) * 60.0
    rows: list[dict[str, Any]] = []
    for name in sorted(df["reporter"].astype(str).unique()):
        rdf = df[df["reporter"].astype(str) == name]
        # (a) time course: one curve per level, a panel per background.
        course = _expression_time_course(rdf, frame_minutes, nominal_min)
        course["n_positions_reporter_excluded"] = [
            n_excluded(name, lvl) for lvl in course["level"]
        ]
        # Each background on its own y scale: one can sit hundreds of counts
        # off the others and would flatten them on a shared axis.
        fig, axes = plt.subplots(
            1, len(REPORTER_BACKGROUNDS), figsize=(6 * len(REPORTER_BACKGROUNDS), 5)
        )
        for panel, bg in zip(axes, REPORTER_BACKGROUNDS, strict=True):
            for lvl in levels:
                sub = course[course["level"] == lvl].sort_values("hours")
                if sub.empty:
                    continue
                x = sub["hours"].to_numpy(dtype=float)
                y = sub[f"position_mean_minus_{bg}"].to_numpy(dtype=float)
                ci = np.nan_to_num(
                    sub[f"position_ci95_minus_{bg}"].to_numpy(dtype=float)
                )
                panel.plot(x, y, "-", color=colours[lvl], label=level_text(lvl, axis))
                panel.fill_between(
                    x, y - ci, y + ci, color=colours[lvl], alpha=0.2, linewidth=0
                )
            panel.axhline(0.0, color="#bbbbbb", linewidth=0.6)
            _apply_plot_style(
                panel,
                xlabel="Time (h)",
                ylabel="Reporter expression (a.u.)" if panel is axes[0] else None,
                title=f"{name} {_BACKGROUND_PANELS[bg]}",
                y_from_zero=False,
            )
        axes[0].legend(fontsize=8)
        fig.suptitle(f"{name} reporter over time{axis_vs_phrase(axis)}", fontsize=11)
        fig.tight_layout(rect=(0, 0.03, 1, 0.96))
        _save_if_drawn(
            fig,
            axes[0],
            out / f"singlecell_expression_{name}_over_time{suffix}.png",
            written,
        )
        course_name = f"singlecell_expression_{name}_over_time{suffix}.csv"
        save_csv_atomic(out / course_name, name_axis_columns(course, axis), index=False)
        written.append(course_name)

        # (b) level medians against the axis, mean ± 95% CI across positions.
        per_pos = (
            rdf.groupby(["level", "position"])[_EXPRESSION_MINUS_COLUMNS]
            .median()
            .reset_index()
        )
        # Each background on its own y scale: one can sit hundreds of counts
        # off the others and would flatten them on a shared axis.
        fig, axes = plt.subplots(
            1, len(REPORTER_BACKGROUNDS), figsize=(6 * len(REPORTER_BACKGROUNDS), 5)
        )
        for panel, bg in zip(axes, REPORTER_BACKGROUNDS, strict=True):
            _ci_line(
                panel,
                per_pos,
                expression_value_column(bg),
                name,
                channel_colour(color_map, name),
                levels,
            )
            panel.axhline(0.0, color="#bbbbbb", linewidth=0.6)
            _apply_plot_style(
                panel,
                xlabel=axis_label(axis),
                ylabel="Median reporter expression (a.u.)"
                if panel is axes[0]
                else None,
                title=f"{name} {_BACKGROUND_PANELS[bg]}",
                y_from_zero=False,
            )
        fig.suptitle(f"{name} reporter{axis_vs_phrase(axis)}", fontsize=11)
        fig.tight_layout(rect=(0, 0.03, 1, 0.96))
        _save_if_drawn(
            fig,
            axes[0],
            out / f"singlecell_expression_{name}_vs_{axis_slug(axis)}{suffix}.png",
            written,
        )

        # (c) expression against the cell's growth, a hexbin per background.
        gdf = rdf.dropna(subset=["growth"])
        if len(gdf) >= 3:
            fig, axes = plt.subplots(
                1,
                len(REPORTER_BACKGROUNDS),
                figsize=(6 * len(REPORTER_BACKGROUNDS), 5),
                sharey=True,
            )  # growth on every panel's y
            for panel, bg in zip(axes, REPORTER_BACKGROUNDS, strict=True):
                col = expression_value_column(bg)
                ok = gdf[col].notna()
                x = gdf.loc[ok, col].to_numpy(dtype=float)
                y = gdf.loc[ok, "growth"].to_numpy(dtype=float)
                pr, _sr, n = _correlations(x, y)
                if x.size:
                    hb = panel.hexbin(
                        x, y, gridsize=40, cmap="viridis", mincnt=1, bins="log"
                    )
                    fig.colorbar(hb, ax=panel, label="Cell-frames (log scale)")
                panel.axhline(0.0, color="#bbbbbb", linewidth=0.6)
                _apply_plot_style(
                    panel,
                    xlabel="Reporter expression (a.u.)",
                    ylabel="Per-window growth (h⁻¹, signed)"
                    if panel is axes[0]
                    else None,
                    y_from_zero=True,
                    title=f"{name} {_BACKGROUND_PANELS[bg]}\n{_pearson_caption(pr, n)}",
                )
            fig.suptitle(f"{name} reporter vs growth", fontsize=11)
            fig.tight_layout(rect=(0, 0.03, 1, 0.96))
            _save_if_drawn(
                fig,
                axes[0],
                out / f"singlecell_expression_{name}_vs_growth{suffix}.png",
                written,
            )

        # (d) the summary: one row per (reporter, level).
        for lvl in levels:
            grp = rdf[rdf["level"] == lvl]
            if grp.empty:
                continue
            row: dict[str, Any] = {
                "reporter": name,
                "level": lvl,
                "n": int(len(grp)),
                "n_positions": int(grp["position"].nunique()),
                "n_positions_reporter_excluded": n_excluded(name, lvl),
                "median_raw": float(grp["raw"].median()),
                "mean_raw": float(grp["raw"].mean()),
                **{
                    f"median_{_background_value_column(bg)}": float(
                        grp[_background_value_column(bg)].median()
                    )
                    for bg in REPORTER_BACKGROUNDS
                },
            }
            level_medians = per_pos[per_pos["level"] == lvl]
            for bg in REPORTER_BACKGROUNDS:
                col = expression_value_column(bg)
                vals = grp[col].to_numpy(dtype=float)
                row[f"median_minus_{bg}"] = (
                    float(np.nanmedian(vals))
                    if np.isfinite(vals).any()
                    else float("nan")
                )
                row[f"mean_minus_{bg}"] = (
                    float(np.nanmean(vals)) if np.isfinite(vals).any() else float("nan")
                )
                # The width beside the centre, and the range of the
                # positions' medians, so a between-position spread wider than a
                # between-level difference reads off this row.
                spread = _expression_spread(vals)
                row[f"n_minus_{bg}"] = spread["n"]
                row.update(
                    {f"{stat}_minus_{bg}": spread[stat] for stat in _SPREAD_STATS}
                )
                medians = level_medians[col].to_numpy(dtype=float)
                medians = medians[np.isfinite(medians)]
                row[f"position_median_min_minus_{bg}"] = (
                    float(medians.min()) if medians.size else _NAN
                )
                row[f"position_median_max_minus_{bg}"] = (
                    float(medians.max()) if medians.size else _NAN
                )
                pr, sr, n = _correlations(vals, grp["growth"].to_numpy(dtype=float))
                row[f"pearson_r_minus_{bg}"] = pr
                row[f"spearman_r_minus_{bg}"] = sr
                row[f"n_growth_minus_{bg}"] = n
            row["bleed_through_correction"] = "none"
            rows.append(row)
    if rows:
        summary_name = f"singlecell_expression_summary{suffix}.csv"
        save_csv_atomic(
            out / summary_name,
            name_axis_columns(pd.DataFrame(rows), axis),
            index=False,
        )
        written.append(summary_name)
    return written


#: What the total-fluorescence figure shows, on its foot caption with the
#: bleed-through note. The y labels say the lineage sum and the
#: along-track rate; why a sum drops, and the maturation caveat, are the wiki's
#: How to interpret.
_TOTAL_FLUORESCENCE_NOTE = "total = (cell mean − background) × mask area"
#: Characters per line of the total-fluorescence figure's wrapped foot caption.
_TOTAL_NOTE_WIDTH = 170
#: The two rows of the total-fluorescence figure: (column stem, y label).
_TOTAL_ROWS: tuple[tuple[str, str], ...] = (
    ("lineage_total", "Lineage total, summed through divisions\n(counts µm²)"),
    ("rate", "d(total)/dt along each track\n(counts µm² h⁻¹)"),
)
#: The figure's bottom row, what the lineage totals rest on, one panel
#: each, background-free: (column, y label, title).
_TOTAL_MEMBERSHIP: tuple[tuple[str, str, str], ...] = (
    (
        "lineages_tracked_share",
        "Share of founders",
        "Founders with a tracked descendant",
    ),
    (
        "lineage_untracked_share",
        "Share of their branches",
        "Untracked share of the summed lineages",
    ),
)
#: Margin either side of the bottom row's 0..1 share axis, so a share of exactly 0
#: or 1 is drawn clear of the frame instead of on the axis line.
_SHARE_AXIS_MARGIN = 0.04


def _total_fluorescence_course(df: pd.DataFrame) -> pd.DataFrame:
    """One reporter's lineage total and along-track rate per (level, frame): the
    mean and 95% CI across positions of each position's median (positions as
    replicates) with the number of positions holding one, the counts beside them,
    and ``hours`` as the positions' mean. ``lineages_tracked_share`` and
    ``lineage_untracked_share`` pool the positions' counts.
    """
    keys = ["level", "frame"]
    grp = df.groupby(keys)
    out = pd.DataFrame(
        {
            "n_positions": grp["position"].nunique(),
            "hours": grp["hours"].mean(),
            "n_lineages": grp["n_lineages"].sum(),
            "n_lineages_tracked": grp["n_lineages_tracked"].sum(),
            "n_lineage_cells_tracked": grp["n_lineage_cells_tracked"].sum(),
            "n_lineage_branches_untracked": grp["n_lineage_branches_untracked"].sum(),
        }
    )
    # Pooled over the positions' founders, the sums behind them.
    out["lineages_tracked_share"] = [
        n / d if d > 0 else _NAN
        for n, d in zip(out["n_lineages_tracked"], out["n_lineages"], strict=True)
    ]
    out["lineage_untracked_share"] = [
        _untracked_share(u, c)
        for u, c in zip(
            out["n_lineage_branches_untracked"],
            out["n_lineage_cells_tracked"],
            strict=True,
        )
    ]
    for bg in REPORTER_BACKGROUNDS:
        out[f"n_lineages_tracked_minus_{bg}"] = grp[
            f"n_lineages_tracked_minus_{bg}"
        ].sum()
        out[f"n_rate_minus_{bg}"] = grp[f"n_rate_minus_{bg}"].sum()
        for stem, _label in _TOTAL_ROWS:
            g = grp[f"{stem}_minus_{bg}"]
            # the positions with a value there, which can be fewer than n_positions
            out[f"n_positions_{stem}_minus_{bg}"] = g.count()
            out[f"position_mean_{stem}_minus_{bg}"] = g.mean()
            out[f"position_ci95_{stem}_minus_{bg}"] = _ci95_across_positions(
                g.std(ddof=1).to_numpy(dtype=float),
                g.count().to_numpy(dtype=float),
            )
    return out.reset_index()


def _plot_reporter_total(
    axis: GroupAxis | None,
    bucket: pd.DataFrame,
    out: Path,
    *,
    suffix: str = "",
    reporter_excluded: Mapping[int, str] | None = None,
) -> list[str]:
    """Each reporter's total fluorescence over time: the lineage
    total summed through divisions, and its rate of change along each cell's
    track, a panel per background (``..._total_over_time``, figure + table), over
    a bottom row of what the totals rest on: the founders still summed and the
    untracked share of their branches.

    Both are per-level statistics over positions, so a position in
    ``reporter_excluded`` leaves them, counted per level in
    ``n_positions_reporter_excluded``. The foot caption carries what total means
    and the bleed-through note.
    """
    if bucket.empty or "reporter" not in bucket.columns:
        return []
    df, n_out = _pooled_reporter_rows(bucket, frozenset(), reporter_excluded)
    if df.empty:
        return []
    note = "\n".join(
        line
        for text in (f"{_TOTAL_FLUORESCENCE_NOTE}; {BLEED_THROUGH_NOTE.rstrip('.')}.",)
        for line in textwrap.wrap(text, _TOTAL_NOTE_WIDTH)
    )
    written: list[str] = []
    levels = _shared_levels(df)
    colours = level_colours(levels)
    with active_footnote(note):
        for name in sorted(df["reporter"].astype(str).unique()):
            course = _total_fluorescence_course(df[df["reporter"].astype(str) == name])
            course["n_positions_reporter_excluded"] = [
                int(n_out.get((name, lvl), 0)) for lvl in course["level"]
            ]
            n_rows = len(_TOTAL_ROWS) + 1
            n_cols = max(len(REPORTER_BACKGROUNDS), len(_TOTAL_MEMBERSHIP))
            fig, axes = plt.subplots(
                n_rows, n_cols, figsize=(6 * n_cols, 12), sharex=True
            )
            for r, (stem, ylabel) in enumerate(_TOTAL_ROWS):
                for c, bg in enumerate(REPORTER_BACKGROUNDS):
                    panel = axes[r, c]
                    col = f"{stem}_minus_{bg}"
                    for lvl in levels:
                        sub = course[course["level"] == lvl].sort_values("hours")
                        if sub.empty:
                            continue
                        x = sub["hours"].to_numpy(dtype=float)
                        y = sub[f"position_mean_{col}"].to_numpy(dtype=float)
                        ci = np.nan_to_num(
                            sub[f"position_ci95_{col}"].to_numpy(dtype=float)
                        )
                        panel.plot(
                            x, y, "-", color=colours[lvl], label=level_text(lvl, axis)
                        )
                        panel.fill_between(
                            x,
                            y - ci,
                            y + ci,
                            color=colours[lvl],
                            alpha=0.2,
                            linewidth=0,
                        )
                    panel.axhline(0.0, color="#bbbbbb", linewidth=0.6)
                    _apply_plot_style(
                        panel,
                        ylabel=ylabel if c == 0 else None,
                        title=f"{name} {_BACKGROUND_PANELS[bg]}",
                        y_from_zero=False,
                    )
            for c, (col, ylabel, title) in enumerate(_TOTAL_MEMBERSHIP):
                panel = axes[n_rows - 1, c]
                for lvl in levels:
                    sub = course[course["level"] == lvl].sort_values("hours")
                    if not sub.empty:
                        panel.plot(
                            sub["hours"].to_numpy(dtype=float),
                            sub[col].to_numpy(dtype=float),
                            "-o",
                            markersize=2.5,
                            color=colours[lvl],
                            label=level_text(lvl, axis),
                        )
                _apply_plot_style(panel, xlabel="Time (h)", ylabel=ylabel, title=title)
                panel.set_ylim(-_SHARE_AXIS_MARGIN, 1.0 + _SHARE_AXIS_MARGIN)
            for c in range(len(_TOTAL_MEMBERSHIP), n_cols):
                fig.delaxes(axes[n_rows - 1, c])
                # The shared time axis is numbered on the bottom row only, which
                # this column has lost: its lowest panel carries it.
                axes[n_rows - 2, c].tick_params(labelbottom=True)
                axes[n_rows - 2, c].set_xlabel("Time (h)")
            fig.suptitle(
                f"{name} reporter: total fluorescence{axis_vs_phrase(axis)}",
                fontsize=11,
            )
            fig.tight_layout(rect=(0, 0.03, 1, 0.96))
            # In the bottom row's empty cells: on a panel it covered a band, and
            # beside the last one it ran past the image's edge.
            corner = axes[n_rows - 2, len(_TOTAL_MEMBERSHIP)].get_position()
            handles, names = axes[0, 0].get_legend_handles_labels()
            fig.legend(
                handles,
                wrap_labels(names),
                loc="upper left",
                bbox_to_anchor=(corner.x0, axes[n_rows - 1, 0].get_position().y1),
                fontsize=10,
            )
            stem_name = f"singlecell_expression_{name}_total_over_time{suffix}"
            _save_if_drawn(fig, axes[0, 0], out / f"{stem_name}.png", written)
            save_csv_atomic(
                out / f"{stem_name}.csv", name_axis_columns(course, axis), index=False
            )
            written.append(f"{stem_name}.csv")
    return written


@dataclass(frozen=True)
class _SplitClock:
    """The two time origins of one split's size time course.

    ``start_frame`` is the split's analysis start (its ``splits.split_ranges``
    entry, else its first recorded frame); ``switch_frame`` is the last medium
    switch in ``movies.timelapse_labels`` at or before it, None without a
    timeline. A study pools on one of them, because frame numbers and split
    starts differ between acquisitions.
    """

    start_frame: int | None
    switch_frame: int | None


def _split_clock(
    config: Mapping[str, Any],
    split_token: str | None,
    first_recorded_frame: float | None,
) -> _SplitClock:
    """This split's ``_SplitClock``, from the same readers ``_switch_window`` uses."""
    start: int | None = None
    if split_token and split_token != ROOT_SPLIT_TOKEN:
        try:
            ranges = _resolve_split_ranges(config)
        except ValueError:
            ranges = []
        this = split_range_for_token(config, split_token) if ranges else None
        if this is not None:
            start = int(this[0])
    if (
        start is None
        and first_recorded_frame is not None
        and np.isfinite(first_recorded_frame)
    ):
        start = int(first_recorded_frame)
    prior = [
        f for f in _condition_switch_frames(config) if start is not None and f <= start
    ]
    return _SplitClock(start, max(prior) if prior else None)


#: No origin known: the figure falls back to frame numbers.
_NO_CLOCK = _SplitClock(None, None)

#: The per-frame value columns of the length time course, and their axis labels.
#: Drawn three to a row: the length row, then the area / width row.
_SIZE_TIME_VALUES: dict[str, str] = {
    "median_length_um": "Median cell length (µm)",
    "p95_length_um": "95th-percentile cell length (µm)",
    "long_cell_fraction": "Long-cell fraction of cells",
    "median_area_um2": "Median cell area (µm²)",
    "p95_area_um2": "95th-percentile cell area (µm²)",
    "median_width_um": "Median cell width (µm)",
}
_SIZE_TIME_PANELS_PER_ROW = 3
#: The panels whose pre-jump twin is drawn dashed beside them: where a merged
#: post-jump mask would push the value up, the gap between the lines shows it.
_SIZE_TIME_PRE_JUMP: tuple[str, ...] = (
    "median_length_um_pre_jump",
    "p95_length_um_pre_jump",
    "long_cell_fraction_pre_jump",
    "median_area_um2_pre_jump",
    "p95_area_um2_pre_jump",
)


def _size_time_positions(
    rows: pd.DataFrame,
    frame_minutes: Mapping[int, Mapping[int, float]] | None,
    nominal_min: float,
    clock: _SplitClock,
) -> pd.DataFrame:
    """``rows`` with each frame's hour, since the split start and since the switch.

    Per position, on its recorded acquisition times when they time every frame
    of the position AND both origins, else the nominal interval for all of them
    (``frame_hours``: all or nothing; ``time_source`` says which). Recorded times
    are only meaningful as differences, which is all this writes.
    """
    out = rows.copy()
    since_start = np.full(len(out), np.nan)
    since_switch = np.full(len(out), np.nan)
    source = np.full(len(out), "", dtype=object)
    origins = [f for f in (clock.start_frame, clock.switch_frame) if f is not None]
    for pos, idx in out.groupby("position").groups.items():
        frames = out.loc[idx, "frame"].to_numpy(dtype=np.int64).tolist()
        hs, src = frame_hours(
            [*frames, *origins],
            (frame_minutes or {}).get(int(cast(Any, pos))),
            nominal_min,
        )
        h = np.asarray(hs[: len(frames)], dtype=float)
        h_origin = dict(zip(origins, hs[len(frames) :], strict=True))
        loc = out.index.get_indexer(idx)
        if clock.start_frame is not None:
            since_start[loc] = h - h_origin[clock.start_frame]
        if clock.switch_frame is not None:
            since_switch[loc] = h - h_origin[clock.switch_frame]
        source[loc] = src
    out["hours_since_split_start"] = since_start
    out["hours_since_switch"] = since_switch
    out["split_start_frame"] = (
        clock.start_frame if clock.start_frame is not None else np.nan
    )
    out["switch_frame"] = (
        clock.switch_frame if clock.switch_frame is not None else np.nan
    )
    out["time_source"] = source
    return out


def _first_size_frame(data: Mapping[str, pd.DataFrame]) -> float | None:
    """The split's first recorded frame in the size bucket, the clock's fallback."""
    rows = data.get("size_frames")
    if rows is None or rows.empty or "frame" not in rows.columns:
        return None
    first = pd.to_numeric(rows["frame"], errors="coerce").min()
    return float(first) if pd.notna(first) else None


def _plot_size_over_time(
    axis: GroupAxis | None,
    rows: pd.DataFrame,
    out: Path,
    color_map: dict[str, str],
    *,
    suffix: str = "",
    sparse_pairs: SparsePairs = frozenset(),
    frame_minutes: Mapping[int, Mapping[int, float]] | None = None,
    dt_h: float = _DEFAULT_TIME_BETWEEN_MIN / 60.0,
    clock: _SplitClock = _NO_CLOCK,
    long_cell_threshold_um: float = _DEFAULTS["long_cell_threshold_um"],
) -> list[str]:
    """Cell size over time per level: two tables and one figure.

    ``singlecell_size_over_time_positions`` is per (channel, position, frame),
    every position, flagged by the gate (``_flag_excluded_rows``) — the evidence,
    and what the warehouse ingests for a study. ``singlecell_size_over_time``
    is per (channel, level, frame): the mean and 95% CI across positions
    (positions as replicates) of each position's median and p95 length, long-cell
    fraction, median and p95 area and median width, without the gated positions.
    The figure draws that table, two rows per channel (length; area and width), a
    curve per level. A per-level statistic, so it is drawn on a
    categorical axis too. ``rows`` is the UNGATED bucket.
    """
    if rows.empty or "frame" not in rows.columns:
        return []
    written: list[str] = []
    nominal_min = float(dt_h) * 60.0
    timed = _size_time_positions(
        rows.dropna(subset=["level"]).reset_index(drop=True),
        frame_minutes,
        nominal_min,
        clock,
    )
    if timed.empty:
        return []
    timed["long_cell_threshold_um"] = float(long_cell_threshold_um)
    timed["rows_read"] = "every_segment"
    _flag_excluded_rows(timed, sparse_pairs)
    timed = timed.sort_values(["channel", "position", "frame"])
    pos_name = f"singlecell_size_over_time_positions{suffix}.csv"
    save_csv_atomic(out / pos_name, name_axis_columns(timed, axis), index=False)
    written.append(pos_name)

    kept = without_sparse_pairs(timed, sparse_pairs)
    if kept.empty:
        return written
    kept = kept.assign(
        **{
            c: np.nan
            for c in (*_SIZE_TIME_VALUES, *_SIZE_TIME_PRE_JUMP, "post_jump_fraction")
            if c not in kept.columns
        }
    )
    keys = ["channel", "level", "frame"]
    grp = kept.groupby(keys)
    course = pd.DataFrame(
        {
            "hours_since_split_start": grp["hours_since_split_start"].mean(),
            "hours_since_switch": grp["hours_since_switch"].mean(),
            "n_positions": grp["position"].nunique(),
            "n_cells": grp["n_cells"].sum(),
        }
    )
    for col in (*_SIZE_TIME_VALUES, *_SIZE_TIME_PRE_JUMP, "post_jump_fraction"):
        g = grp[col]
        course[f"position_mean_{col}"] = g.mean()
        course[f"position_ci95_{col}"] = _ci95_across_positions(
            g.std(ddof=1).to_numpy(dtype=float), g.count().to_numpy(dtype=float)
        )
    course = course.reset_index()
    course["long_cell_threshold_um"] = float(long_cell_threshold_um)
    course["rows_read"] = "every_segment"
    course_name = f"singlecell_size_over_time{suffix}.csv"
    save_csv_atomic(out / course_name, name_axis_columns(course, axis), index=False)
    written.append(course_name)

    channels = sorted(course["channel"].astype(str).unique())
    levels = _shared_levels(course)
    colours = level_colours(levels)
    # Time in the split's medium where the timeline says when it arrived: an
    # analysis window can start hours after its switch, so the split start is not
    # the start of exposure.
    if course["hours_since_switch"].notna().all():
        x_col: str | None = "hours_since_switch"
        x_label = f"Time since the medium switch at frame {clock.switch_frame} (h)"
    elif course["hours_since_split_start"].notna().all():
        x_col = "hours_since_split_start"
        x_label = (
            f"Time since the split start at frame {clock.start_frame} (h); "
            "no medium timeline"
        )
    else:
        x_col, x_label = None, "Frame"
    per_row = _SIZE_TIME_PANELS_PER_ROW
    rows_per_channel = -(-len(_SIZE_TIME_VALUES) // per_row)
    fig, axes = plt.subplots(
        rows_per_channel * len(channels),
        per_row,
        figsize=(5.0 * per_row, 3.6 * rows_per_channel * len(channels)),
        squeeze=False,
    )
    for r, ch in enumerate(channels):
        cdf = course[course["channel"].astype(str) == ch]
        for i, (col, ylabel) in enumerate(_SIZE_TIME_VALUES.items()):
            c = i % per_row
            panel = axes[r * rows_per_channel + i // per_row][c]
            if not cdf[f"position_mean_{col}"].notna().any():
                # An older lineage table without the column: say so, draw nothing.
                panel.text(
                    0.5,
                    0.5,
                    "not in this lineage table",
                    ha="center",
                    va="center",
                    transform=panel.transAxes,
                    fontsize=8,
                    color="0.5",
                )
                panel.set_axis_off()
                continue
            for lvl in levels:
                sub = cdf[cdf["level"] == lvl].sort_values("frame")
                if sub.empty:
                    continue
                x = (sub[x_col] if x_col else sub["frame"]).to_numpy(dtype=float)
                y = sub[f"position_mean_{col}"].to_numpy(dtype=float)
                ci = np.nan_to_num(sub[f"position_ci95_{col}"].to_numpy(dtype=float))
                panel.plot(
                    x,
                    y,
                    "-",
                    color=colours[lvl],
                    linewidth=1.0,
                    label=level_text(lvl, axis),
                )
                panel.fill_between(
                    x, y - ci, y + ci, color=colours[lvl], alpha=0.2, linewidth=0
                )
                twin = f"position_mean_{col}_pre_jump"
                if twin in sub.columns and sub[twin].notna().any():
                    panel.plot(
                        x,
                        sub[twin].to_numpy(dtype=float),
                        "--",
                        color=colours[lvl],
                        linewidth=0.8,
                    )
            if col == "long_cell_fraction":
                panel.set_ylim(0, 1)
            _apply_plot_style(
                panel,
                xlabel=x_label,
                ylabel=ylabel,
                title=(f"{ch}" if i == 0 else None),
                y_from_zero=col == "long_cell_fraction",
            )
        axes[r * rows_per_channel][0].legend(fontsize=8)
    fig.suptitle(f"Cell size over time{axis_vs_phrase(axis)}", fontsize=11)
    fig.tight_layout(rect=(0, 0, 1, 0.96))
    # Through the one caption door, so the note and the left-out-chambers line
    # are one text: a fig.text of its own printed on top of that line wherever
    # the gate left a chamber out (seen on a 2026-10-22 experiment's starvedDrug, Pos13).
    # Which rows it reads (every jump-gate segment, unlike the shape summary) and
    # why a post-jump mask may be two cells are the wiki's.
    note = wrap_footnote(
        fig,
        f"Mean ± 95% CI across positions; dashed = before each track's first area "
        f"jump; long cell > {long_cell_threshold_um:g} µm.",
    )
    with active_footnote(note):
        _save_if_drawn(
            fig, axes[0][0], out / f"singlecell_size_over_time{suffix}.png", written
        )
    return written


def _scope_frame_rows(
    whole: pd.DataFrame,
    interface: pd.DataFrame,
    *,
    distance_um: float,
    unselected: str | Mapping[int, str] | None,
) -> pd.DataFrame:
    """One interface scope's per-frame rows of one measurement,
    ``subset`` naming which.

    Each (channel, position) of the whole chamber's rows: the channel the scope
    keeps whole at that position (``interface_<R>um``'s prototroph,
    `resolve_unselected`) keeps its whole-chamber rows; every other channel takes
    its interface rows at ``distance_um``; a position the scope does not cover
    (`NOT_IN_SCOPE`) gets none, as in growth_time_analysis. The channel compared
    is the fluorophore (``fluor_channel`` on a plate mixing orientations).
    """
    if whole.empty:
        return pd.DataFrame()
    at_distance = (
        interface[np.isclose(interface["distance_um"].astype(float), distance_um)]
        if not interface.empty and "distance_um" in interface.columns
        else pd.DataFrame()
    )
    parts: list[pd.DataFrame] = []
    for key, g in whole.groupby(["channel", "position"], sort=True):
        ch, pos = cast(tuple[Any, Any], key)
        kept = resolve_unselected(unselected, int(pos))
        if kept == NOT_IN_SCOPE:
            continue
        fluor = (
            str(g["fluor_channel"].iloc[0]) if "fluor_channel" in g.columns else str(ch)
        )
        if kept is not None and fluor == kept:
            parts.append(g.assign(subset=WHOLE_CHAMBER))
            continue
        if at_distance.empty:
            continue
        sub = at_distance[
            (at_distance["channel"] == ch) & (at_distance["position"] == pos)
        ]
        if not sub.empty:
            parts.append(sub.drop(columns="distance_um").assign(subset="interface"))
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()


def _ridge_windows(rows: pd.DataFrame) -> list[tuple[str, int, int]]:
    """The split's whole span and its ``RIDGE_TIME_WINDOWS`` equal windows,
    as ``(name, first frame, last frame)``, over the frames any row holds."""
    lo, hi = int(rows["frame"].min()), int(rows["frame"].max())
    edges = np.linspace(lo, hi + 1, RIDGE_TIME_WINDOWS + 1).astype(int)
    windows = [(_RIDGE_WINDOW_NAMES[0], lo, hi)]
    for k in range(RIDGE_TIME_WINDOWS):
        windows.append(
            (_RIDGE_WINDOW_NAMES[1 + k], int(edges[k]), int(edges[k + 1]) - 1)
        )
    return windows


def _ridge_density(counts: np.ndarray, metric: _RidgeMetric) -> np.ndarray:
    """A histogram smoothed by the measurement's bandwidth, as a density."""
    sigma = metric.bandwidth / metric.bin_width
    half = int(np.ceil(4 * sigma))
    x = np.arange(-half, half + 1)
    kernel = np.exp(-0.5 * (x / sigma) ** 2)
    smooth = np.convolve(counts.astype(float), kernel / kernel.sum(), mode="same")
    total = smooth.sum() * metric.bin_width
    return smooth / total if total > 0 else smooth


def _length_axis_top(drawn: Sequence[np.ndarray]) -> float:
    """The length axis' top (µm): the longest ``LENGTH_AXIS_SHARE`` quantile of the
    distributions drawn on it, up to the next half micron."""
    tops = [_binned_quantiles(c, _LENGTH_BINS, (LENGTH_AXIS_SHARE,))[0] for c in drawn]
    return max([float(np.ceil(t * 2) / 2) for t in tops if np.isfinite(t)], default=5.0)


def _plot_ridges(
    metric: _RidgeMetric,
    axis: GroupAxis | None,
    rows: pd.DataFrame,
    out: Path,
    color_map: dict[str, str],
    *,
    suffix: str = "",
    sparse_pairs: SparsePairs = frozenset(),
    scope: str = WHOLE_CHAMBER,
    reference: pd.DataFrame | None = None,
) -> list[str]:
    """One per-cell-frame measurement per chamber: a table and two ridge figures
    (``metric``: circularity; cell length at the interface).

    In an interface ``scope`` ``rows`` carry ``subset``: ``interface``
    for the cell-frames at the interface, ``whole_chamber`` for a channel the
    scope keeps whole; ``reference`` is the whole chamber's rows, drawn dashed
    behind each interface ridge, the distribution the subset is read against.

    ``singlecell_<name>_positions`` is per (channel, position, window): the
    whole split and each of its ``RIDGE_TIME_WINDOWS`` equal windows, with the
    cell-frame count and the measurement's own columns (``metric.summary``);
    every position, flagged by the gate (``_flag_excluded_rows``), as no row
    pools positions. ``singlecell_<name>_ridges`` draws each chamber's
    distribution over the whole split, one ridge per chamber coloured by its
    level, a panel per channel; ``singlecell_<name>_ridges_over_time`` draws
    the windows as outlines on the same ridges. ``rows`` is the UNGATED bucket.
    """
    counts_column = f"{metric.name}_counts"
    if rows.empty or counts_column not in rows.columns:
        logger.info(
            "Cell %s not drawn: %s; re-run lineage to measure it",
            metric.name,
            metric.unmeasured,
        )
        return []
    rows = rows.dropna(subset=["level"])
    if rows.empty:
        return []
    if "subset" not in rows.columns:
        rows = rows.assign(subset=WHOLE_CHAMBER)
    written: list[str] = []
    windows = _ridge_windows(rows)
    sums: dict[tuple[str, int, str], dict[str, Any]] = {}
    table = []
    for key, g in rows.groupby(["channel", "position"], sort=True):
        ch, pos = cast(tuple[Any, Any], key)
        level = g["level"].iloc[0]
        subset = str(g["subset"].iloc[0])
        chamber = (
            reference[(reference["channel"] == ch) & (reference["position"] == pos)]
            if metric.whole_median and reference is not None
            else None
        )
        for name, first, last in windows:
            w = g[(g["frame"] >= first) & (g["frame"] <= last)]
            counts = _window_counts(w, counts_column, metric.edges)
            table.append(
                {
                    "channel": ch,
                    "position": int(pos),
                    "level": level,
                    "subset": subset,
                    "window": name,
                    "first_frame": first,
                    "last_frame": last,
                    "n_cell_frames": int(w["n_cells"].sum()),
                    # Over the frames the position has rows in: a cell-frame count
                    # over a whole split reads as cells x frames, not as a size.
                    "mean_cells_per_frame": (
                        float(w["n_cells"].sum()) / len(w) if len(w) else float("nan")
                    ),
                    **metric.summary(w),
                }
            )
            if chamber is not None:
                table[-1][f"whole_chamber_{metric.median_column}"] = metric.summary(
                    chamber[(chamber["frame"] >= first) & (chamber["frame"] <= last)]
                )[metric.median_column]
            sums[(str(ch), int(pos), name)] = {
                "counts": counts,
                "median": table[-1][metric.median_column],
                "subset": subset,
                "n": int(counts.sum()) + int(w["n_above_range"].sum()),
                "per_frame": table[-1]["mean_cells_per_frame"],
            }
    per_pos = pd.DataFrame(table)
    per_pos[metric.bin_column] = metric.bin_width
    per_pos["rows_read"] = "every_segment"
    _flag_excluded_rows(per_pos, sparse_pairs)
    pos_name = f"singlecell_{metric.name}_positions{suffix}.csv"
    save_csv_atomic(out / pos_name, name_axis_columns(per_pos, axis), index=False)
    written.append(pos_name)

    channels = sorted(per_pos["channel"].astype(str).unique())
    levels = _shared_levels(per_pos)
    colours = level_colours(levels)
    rank = {lvl: i for i, lvl in enumerate(levels)}
    chambers = sorted(
        per_pos[["position", "level"]].drop_duplicates().itertuples(index=False),
        key=lambda r: (rank.get(r.level, len(levels)), r.position),
    )
    order = [int(r.position) for r in chambers]
    level_of = {int(r.position): r.level for r in chambers}
    # The whole chamber's split-long distribution per (channel, position), drawn
    # dashed behind an interface ridge.
    ref_counts: dict[tuple[str, int], np.ndarray] = {}
    if reference is not None and not reference.empty:
        for key, g in reference.groupby(["channel", "position"], sort=True):
            ch, pos = cast(tuple[Any, Any], key)
            ref_counts[(str(ch), int(pos))] = _window_counts(
                g, counts_column, metric.edges
            )
    kept_whole = {
        str(ch)
        for ch, sub in per_pos.groupby("channel")["subset"]
        if scope != WHOLE_CHAMBER and set(sub) == {WHOLE_CHAMBER}
    }
    density_x = (metric.edges[:-1] + metric.edges[1:]) / 2
    x_max = (
        metric.x_max
        if metric.x_max is not None
        else _length_axis_top(
            [
                c
                for c in (
                    *(got["counts"] for got in sums.values()),
                    *ref_counts.values(),
                )
                if c.sum() >= RIDGE_MIN_CELL_FRAMES
            ]
        )
    )
    # Greys, so no window reads as a level of the viridis ramp.
    window_colours = [
        plt.get_cmap("Greys")(v) for v in np.linspace(0.4, 0.95, RIDGE_TIME_WINDOWS)
    ]
    step, height = 1.0, 2.0
    # Margins in inches, so a figure of four chambers and one of sixty keep the
    # same title, legend and label room around ridges of the same height.
    top_in, bottom_in, left_in, right_in = 1.35, 0.75, 1.05, 0.3
    plot_h = max(2.4, 0.45 * (len(order) - 1 + height))
    fig_h = plot_h + top_in + bottom_in

    def _panel_frame(ax: plt.Axes, ch: str) -> None:
        ax.set_yticks([i * step for i in range(len(order))])
        ax.set_yticklabels([position_name(p) for p in order[::-1]])
        ax.tick_params(axis="y", length=0)
        ax.set_xlim(0.0, x_max)
        ax.set_ylim(-0.15, (len(order) - 1) * step + height + 0.15)
        title = channel_legend(color_map, ch)
        if ch in kept_whole:
            title += ", whole chamber"
        _apply_plot_style(
            ax,
            xlabel=metric.xlabel,
            title=title,
            y_from_zero=False,
        )
        ax.spines["left"].set_visible(False)

    def _figure(kind: str) -> None:
        fig_w = 6.0 * len(channels)
        fig, axes = plt.subplots(
            1, len(channels), figsize=(fig_w, fig_h), squeeze=False, sharey=True
        )
        fig.subplots_adjust(
            left=left_in / fig_w,
            right=1 - right_in / fig_w,
            bottom=bottom_in / fig_h,
            top=1 - top_in / fig_h,
            wspace=0.12,
        )
        for ax, ch in zip(axes[0], channels, strict=True):
            curves: dict[tuple[int, str], np.ndarray] = {}
            refs: dict[int, np.ndarray] = {}
            for pos in order:
                for name, _first, _last in windows:
                    got = sums.get((ch, pos, name))
                    if got and got["counts"].sum() >= RIDGE_MIN_CELL_FRAMES:
                        curves[(pos, name)] = _ridge_density(got["counts"], metric)
                whole_got = sums.get((ch, pos, windows[0][0]))
                ref = ref_counts.get((ch, pos))
                if (
                    kind == "whole"
                    and ref is not None
                    and whole_got
                    and whole_got["subset"] != WHOLE_CHAMBER
                    and ref.sum() >= RIDGE_MIN_CELL_FRAMES
                ):
                    refs[pos] = _ridge_density(ref, metric)
            if not curves and not any(
                sums.get((ch, pos, windows[0][0])) for pos in order
            ):
                ax.set_axis_off()
                continue
            top = max(
                [c.max() for c in curves.values()]
                + [c.max() for c in refs.values()]
                + [1e-9]
            )
            for i, pos in enumerate(order[::-1]):
                y0, z = i * step, 3 * (len(order) - i)
                colour = colours[level_of[pos]]
                whole = curves.get((pos, windows[0][0]))
                got = sums.get((ch, pos, windows[0][0]))
                if got and whole is None:
                    # Too few cell-frames for a ridge: said on its baseline.
                    ax.plot(
                        [0.0, x_max], [y0, y0], color="0.6", linewidth=0.7, zorder=z
                    )
                    ax.text(
                        x_max * 0.02 / 1.1,
                        y0 + 0.08,
                        f"{got['n']:,} cell-frames: too few to draw",
                        fontsize=6.5,
                        color="0.3",
                        ha="left",
                        va="bottom",
                        zorder=1000,
                    )
                    continue
                if kind == "whole":
                    if whole is None:
                        continue
                    if pos in refs:
                        ax.plot(
                            density_x,
                            y0 + refs[pos] / top * height,
                            color="0.25",
                            linewidth=0.9,
                            linestyle=(0, (3, 2)),
                            zorder=z - 0.5,
                        )
                    y = y0 + whole / top * height
                    ax.fill_between(
                        density_x, y0, y, color=colour, alpha=0.8, linewidth=0, zorder=z
                    )
                    ax.plot(density_x, y, color="0.1", linewidth=0.7, zorder=z + 0.5)
                    med = sums[(ch, pos, windows[0][0])]["median"]
                    ax.plot(
                        [med, med],
                        [y0, y0 + np.interp(med, density_x, whole) / top * height],
                        color="0.1",
                        linewidth=0.9,
                        zorder=z + 0.6,
                    )
                    per_frame = sums[(ch, pos, windows[0][0])]["per_frame"]
                    ax.text(
                        x_max,
                        y0 + 0.08,
                        f"{per_frame:,.0f} cells/frame",
                        fontsize=6.5,
                        color="0.3",
                        ha="right",
                        va="bottom",
                        # above every ridge: a lower chamber's ridge can reach
                        # this corner and would print over it
                        zorder=1000,
                        bbox={
                            "facecolor": "white",
                            "edgecolor": "none",
                            "alpha": 0.85,
                            "pad": 1.0,
                        },
                    )
                else:
                    ax.plot(
                        [0.0, x_max], [y0, y0], color=colour, linewidth=2.2, zorder=z
                    )
                    for k, (name, _f, _l) in enumerate(windows[1:]):
                        curve = curves.get((pos, name))
                        if curve is not None:
                            ax.plot(
                                density_x,
                                y0 + curve / top * height,
                                color=window_colours[k],
                                linewidth=1.2,
                                zorder=z + 0.1 * (k + 1),
                            )
            _panel_frame(ax, ch)
        handles: list[Any] = [
            plt.Rectangle((0, 0), 1, 1, color=colours[lvl], alpha=0.8) for lvl in levels
        ]
        names = [level_text(lvl, axis) for lvl in levels]
        where = (
            ""
            if scope == WHOLE_CHAMBER
            else f" at the interface ({interface_distance(scope):g} µm)"
        )
        if kind == "whole":
            handles.append(plt.Line2D([], [], color="0.1", linewidth=0.9))
            names.append("median")
            if any(
                sums.get((c, p, windows[0][0]), {}).get("subset") != WHOLE_CHAMBER
                and (c, p) in ref_counts
                for c in channels
                for p in order
            ):
                handles.append(
                    plt.Line2D(
                        [], [], color="0.25", linewidth=0.9, linestyle=(0, (3, 2))
                    )
                )
                names.append("whole chamber")
            title = f"Cell {metric.name} per chamber{where}"
            file = f"singlecell_{metric.name}_ridges{suffix}.png"
            # The definition (4π · area / perimeter²), that a cell counts once per
            # frame it is in view, and the floor below which a ridge is not drawn
            # are the wiki's; the legend keys the dashed whole-chamber
            # ridge and each baseline says when it had too few cell-frames.
            note = (
                f"Cell-frames per chamber, smoothed (bandwidth "
                f"{metric.bandwidth:g}{metric.unit}); right: mean cells/frame."
            )
        else:
            handles += [
                plt.Line2D([], [], color=c, linewidth=1.4) for c in window_colours
            ]
            names += [f"frames {f}-{last}" for _n, f, last in windows[1:]]
            title = f"Cell {metric.name} per chamber over time{where}"
            file = f"singlecell_{metric.name}_ridges_over_time{suffix}.png"
            note = (
                f"Cell-frames per chamber in {RIDGE_TIME_WINDOWS} equal "
                f"windows (bandwidth {metric.bandwidth:g}{metric.unit})."
            )
        fig.legend(
            handles,
            names,
            loc="upper center",
            ncol=min(len(handles), 8),
            frameon=False,
            fontsize=8,
            title=axis_title_suffix(axis),
            title_fontsize=8,
            bbox_to_anchor=(0.5, 1.0 - 0.38 / fig_h),
        )
        fig.suptitle(title, fontsize=11, y=1.0 - 0.08 / fig_h, va="top")
        with active_footnote(wrap_footnote(fig, note)):
            _save_if_drawn(fig, axes[0][0], out / file, written)

    _figure("whole")
    _figure("over_time")
    return written


def _plot_track_qc(
    tracks: pd.DataFrame,
    out: Path,
    color_map: dict[str, str],
    *,
    suffix: str = "",
) -> list[str]:
    """Track-QC panel (review Part 3 viz-gap 4): how much data each estimate rests on.

    A three-panel distribution figure per channel — track length (n_frames), the
    per-track log(area) growth-fit R², and the negative-window fraction (the data
    the positive-only §1.1 filter discards) — plus a per-channel summary CSV
    (n_tracks + medians). Best-effort: an older CSV without ``area`` leaves the R²
    panel empty; without growth, the negative-fraction panel empty.
    """
    if tracks.empty or "n_frames" not in tracks.columns:
        return []
    df = tracks.copy()
    written: list[str] = []
    channels = sorted(df["channel"].astype(str).unique())

    panels = [
        ("n_frames", "Track length (frames)", "Track length"),
        ("r_squared", "log(area) growth-fit R²", "Growth-fit quality"),
        ("neg_window_frac", "Negative-window fraction", "Shrinking-window share"),
    ]
    fig, axes = plt.subplots(1, 3, figsize=(15, 4.2))
    drew_any = False
    for ax, (col, xlabel, title) in zip(axes, panels, strict=True):
        if col not in df.columns:
            ax.set_visible(False)
            continue
        drew_col = False
        for ch in channels:
            vals = (
                pd.to_numeric(df[df["channel"].astype(str) == ch][col], errors="coerce")
                .dropna()
                .to_numpy(dtype=float)
            )
            if vals.size == 0:
                continue
            # A (near-)zero-range column (values all but identical — e.g. R²≈1 or
            # no shrinking windows) can't be split into 30 finite bins; draw one
            # bar over an explicit range so matplotlib's auto-binning can't fail.
            lo, hi = float(np.min(vals)), float(np.max(vals))
            if hi - lo <= 1e-6 * max(abs(lo), abs(hi), 1.0):
                n_bins, hist_range = 1, (lo - 0.5, hi + 0.5)
            else:
                n_bins, hist_range = 30, (lo, hi)
            ax.hist(
                vals,
                bins=n_bins,
                range=hist_range,
                alpha=0.5,
                label=channel_legend(color_map, ch),
                color=channel_colour(color_map, ch),
            )
            drew_col = True
            drew_any = True
        if drew_col:
            _apply_plot_style(ax, xlabel=xlabel, ylabel="Tracks", title=title)
            ax.legend(fontsize=9)
        else:
            ax.set_visible(False)
    if not drew_any:
        plt.close(fig)
        return []
    fig.tight_layout()
    _save_figure_atomic(fig, out / f"singlecell_track_qc{suffix}.png", dpi=PLOT_DPI)
    plt.close(fig)
    written.append(f"singlecell_track_qc{suffix}.png")

    rows: list[dict[str, Any]] = []
    for ch in channels:
        cdf = df[df["channel"].astype(str) == ch]
        rows.append(
            {
                "channel": ch,
                "n_tracks": int(len(cdf)),
                "median_n_frames": float(
                    pd.to_numeric(cdf["n_frames"], errors="coerce").median()
                ),
                "median_r_squared": (
                    float(pd.to_numeric(cdf["r_squared"], errors="coerce").median())
                    if "r_squared" in cdf.columns
                    else float("nan")
                ),
                "median_neg_window_frac": (
                    float(
                        pd.to_numeric(cdf["neg_window_frac"], errors="coerce").median()
                    )
                    if "neg_window_frac" in cdf.columns
                    else float("nan")
                ),
            }
        )
    save_csv_atomic(
        out / f"singlecell_track_qc_summary{suffix}.csv",
        pd.DataFrame(rows).sort_values("channel"),
        index=False,
    )
    written.append(f"singlecell_track_qc_summary{suffix}.csv")
    return written


# ---------------------------------------------------------------------------
# Phase D — physiology extensions
# ---------------------------------------------------------------------------

# Per-track covariates that expose *which* cells an estimate was drawn from.
# Attached by `_add_sampling_context` to any summary whose rows are computed on a
# subset of the tracks.
_CONTEXT_COLS: tuple[str, ...] = ("depth_um", "residence_frames")


def _add_sampling_context(
    summary: pd.DataFrame,
    tracks: pd.DataFrame,
    keys: list[str],
    flag: pd.Series,
    *,
    in_name: str,
    out_name: str,
) -> None:
    """Attach "who was measured" columns to ``summary``, in place.

    ``flag`` is a boolean aligned to ``tracks`` marking the rows that reached the
    estimate per ``keys`` row. Writes ``n_<in_name>``/``n_<out_name>`` and, per
    ``_CONTEXT_COLS``, ``mean_<col>_{in,out_name}`` and ``<col>_bias`` (their difference),
    which tells informative from random censoring. No-op if ``tracks`` lacks the columns.

    When ``tracks`` carries ``end_fate``, it also writes ``n_<out_name>_<fate>`` for
    each of ``_END_FATES``: HOW the excluded tracks ended. "Censored" here is mostly
    tracking loss inside the chamber, not emigration through the exit,
    and the counts say so per row instead of leaving it to be assumed.

    """
    marked = tracks.assign(_in=flag.to_numpy())
    idx = summary.set_index(keys).index
    sizes = marked.groupby([*keys, "_in"], dropna=False).size().unstack("_in")
    for is_in, which in ((True, in_name), (False, out_name)):
        summary[f"n_{which}"] = (
            idx.map(sizes[is_in]).fillna(0).astype(int)
            if not sizes.empty and is_in in sizes.columns
            else 0
        )
    for col in _CONTEXT_COLS:
        if col not in tracks.columns:
            continue
        means = marked.groupby([*keys, "_in"], dropna=False)[col].mean().unstack("_in")
        for is_in, which in ((True, in_name), (False, out_name)):
            summary[f"mean_{col}_{which}"] = (
                idx.map(means[is_in])
                if not means.empty and is_in in means.columns
                else float("nan")
            )
        summary[f"{col}_bias"] = (
            summary[f"mean_{col}_{in_name}"] - summary[f"mean_{col}_{out_name}"]
        )
    if "end_fate" in tracks.columns:
        out_rows = marked[~marked["_in"].astype(bool)]
        fates = (
            out_rows.groupby([*keys, "end_fate"], dropna=False)
            .size()
            .unstack("end_fate")
            if not out_rows.empty
            else pd.DataFrame()
        )
        for fate in _END_FATES:
            summary[f"n_{out_name}_{fate}"] = (
                idx.map(fates[fate]).fillna(0).astype(int)
                if not fates.empty and fate in fates.columns
                else 0
            )


def _plot_heritability_decay(
    tracks: pd.DataFrame,
    out: Path,
    color_map: dict[str, str],
    max_gen: int = _HERITABILITY_MAX_GENERATIONS,
    *,
    suffix: str = "",
    status: pd.DataFrame | None = None,
) -> list[str]:
    """D1: growth correlation between a track and its ancestor k generations back.

    For each gap k up to ``max_gen``, pairs are pooled over positions per channel.
    Ancestry is resolved within a position, because a trackID is unique only there.

    A pair counts when the ancestor and every track between are validated cycles, and
    the descendant has a validated birth (and a validated division if it divides). ``pair_keep_fraction`` is validated ÷ checkable. Refused levels are left
    out (``levels_refused``). The correlation needs ``_CYCLE_MIN_UNITS``
    pairs. Completed cycles carry a selection this view does not correct.

    The ``*_bias`` columns (``_add_sampling_context``) say whether the contributing
    tracks drift as k grows. Read ``depth_um_bias``, not ``residence_frames_bias``:
    founders are unpaired and long-resident, which pulls the residence bias negative.

    Returns ``[]`` without ``mother_id`` or a growth rate.
    """
    if tracks.empty or "mother_id" not in tracks.columns:
        return []
    df = tracks.dropna(subset=["growth_rate"]).copy()
    if df.empty:
        return []
    # A frame without the descendant verdicts (built before them, or by a test)
    # judges the last track like the others: as a cycle.
    for desc, cyc in (
        ("descendant_validated", "cycle_validated"),
        ("descendant_checkable", "cycle_checkable"),
        ("descendant_recorded", "full_cycle"),
    ):
        if desc not in df.columns and cyc in df.columns:
            df[desc] = df[cyc]
    for col in (
        "cycle_validated",
        "cycle_checkable",
        "full_cycle",
        "descendant_validated",
        "descendant_checkable",
        "descendant_recorded",
    ):
        if col not in df.columns:
            # Built before validated cycles (or by a test): nothing is a
            # validated cycle.
            df[col] = False
    refused_by_channel = {
        ch: _refused_levels(status, ch) for ch in df["channel"].astype(str).unique()
    }
    all_levels_by_channel = {
        ch: list(pd.unique(df.loc[df["channel"].astype(str) == ch, "level"]))
        if "level" in df.columns
        else []
        for ch in refused_by_channel
    }
    df = df[~_refused_rows(df, refused_by_channel)]
    rows: list[dict[str, Any]] = []
    # Descendant tracks that actually contributed a pair, per gap — the subset
    # `_add_sampling_context` contrasts against the rest. Keyed by channel too:
    # a trackID is unique only within a (position, channel).
    paired: dict[int, set[tuple[str, Any, int]]] = {
        k: set() for k in range(1, max_gen + 1)
    }
    fig, ax = plt.subplots(figsize=(7, 5))
    drew = False
    for ch in sorted(refused_by_channel):
        cdf = df[df["channel"].astype(str) == ch]
        gap_pairs: dict[int, list[tuple[float, float]]] = {
            k: [] for k in range(1, max_gen + 1)
        }
        n_recorded: dict[int, int] = dict.fromkeys(range(1, max_gen + 1), 0)
        n_checkable: dict[int, int] = dict.fromkeys(range(1, max_gen + 1), 0)
        for _pos, pdf in cdf.groupby("position"):
            growth = {
                int(t): float(g)
                for t, g in zip(pdf["trackID"], pdf["growth_rate"], strict=True)
            }
            mother = {
                int(t): int(m)
                for t, m in zip(pdf["trackID"], pdf["mother_id"], strict=True)
            }
            valid = dict(
                zip(
                    pdf["trackID"].astype(int),
                    pdf["cycle_validated"].astype(bool),
                    strict=True,
                )
            )
            full = dict(
                zip(
                    pdf["trackID"].astype(int),
                    pdf["full_cycle"].astype(bool),
                    strict=True,
                )
            )
            chk = dict(
                zip(
                    pdf["trackID"].astype(int),
                    pdf["cycle_checkable"].astype(bool),
                    strict=True,
                )
            )
            d_valid = dict(
                zip(
                    pdf["trackID"].astype(int),
                    pdf["descendant_validated"].astype(bool),
                    strict=True,
                )
            )
            d_rec = dict(
                zip(
                    pdf["trackID"].astype(int),
                    pdf["descendant_recorded"].astype(bool),
                    strict=True,
                )
            )
            d_chk = dict(
                zip(
                    pdf["trackID"].astype(int),
                    pdf["descendant_checkable"].astype(bool),
                    strict=True,
                )
            )
            for tid, dg in growth.items():
                if not np.isfinite(dg) or not d_rec.get(tid, False):
                    continue
                anc = tid
                chain_valid = d_valid.get(tid, False)
                chain_chk = d_chk.get(tid, False)
                for k in range(1, max_gen + 1):
                    anc = mother.get(anc, 0)
                    if not anc or anc not in growth or not full.get(anc, False):
                        break
                    chain_valid = chain_valid and valid.get(anc, False)
                    chain_chk = chain_chk and chk.get(anc, False)
                    ag = growth[anc]
                    if np.isfinite(ag):
                        n_recorded[k] += 1
                        n_checkable[k] += chain_chk
                        if chain_valid:
                            gap_pairs[k].append((ag, dg))
                            paired[k].add((ch, _pos, tid))
        gaps: list[int] = []
        rs: list[float] = []
        refused = refused_by_channel[ch]
        for k in range(1, max_gen + 1):
            prs = gap_pairs[k]
            r = float("nan")
            view_status, reason = _pooled_view_status(
                unit=f"gap-{k} pairs",
                n_used=len(prs),
                n_checkable=n_checkable[k],
                n_recorded=n_recorded[k],
                n_min=_CYCLE_MIN_UNITS,
                refused=refused,
                all_levels=all_levels_by_channel[ch],
                validation_ran=_channel_validation_ran(tracks, ch),
            )
            if view_status == "ok":
                a = np.array([p[0] for p in prs], dtype=float)
                d = np.array([p[1] for p in prs], dtype=float)
                # pearsonr warns + returns NaN on a constant input; both arrays
                # must carry ≥2 distinct values (e.g. a deepest-gap ancestor that
                # is a single shared founder is constant → skip).
                if np.unique(a).size > 1 and np.unique(d).size > 1:
                    try:
                        r, _ = pearsonr(a, d)
                    except (ValueError, FloatingPointError):
                        r = float("nan")
                gaps.append(k)
                rs.append(r)
            rows.append(
                {
                    "channel": ch,
                    "generation_gap": k,
                    "n_pairs": len(prs),
                    "pearson_r": float(r),
                    "n_pairs_recorded": n_recorded[k],
                    "n_pairs_checkable": n_checkable[k],
                    "pair_keep_fraction": _keep(len(prs), n_checkable[k]),
                    "levels_refused": _levels_text(refused),
                    "status": view_status,
                    "status_reason": reason,
                }
            )
        if gaps:
            ax.plot(
                gaps,
                rs,
                "o-",
                color=channel_colour(color_map, ch),
                label=(
                    f"{channel_legend(color_map, ch)} (gap 1 keep "
                    f"{_keep(len(gap_pairs[1]), n_checkable[1]):.2f})"
                ),
            )
            drew = True
    written: list[str] = []
    if drew:
        ax.axhline(0.0, color="#999", linewidth=0.6)
        _apply_plot_style(
            ax,
            xlabel="Generation gap (k)",
            ylabel="Growth Pearson r (ancestor → descendant)",
            title="Multi-generation growth heritability decay",
        )
        ax.legend(fontsize=9)
        with _foot_note(fig, *_cycle_footnote(refused_by_channel, palette=color_map)):
            _save_figure_atomic(
                fig, out / f"singlecell_heritability_decay{suffix}.png", dpi=PLOT_DPI
            )
        written.append(f"singlecell_heritability_decay{suffix}.png")
    plt.close(fig)
    if rows:
        summary = pd.DataFrame(rows)
        ctx_cols = [c for c in _CONTEXT_COLS if c in df.columns]
        if ctx_cols:
            slim = df[["channel", *ctx_cols]].copy()
            slim["channel"] = slim["channel"].astype(str)
            keys = list(
                zip(slim["channel"], df["position"], df["trackID"], strict=True)
            )
            ctx = pd.concat(
                [
                    slim.assign(
                        generation_gap=k,
                        _in=[key in paired[k] for key in keys],
                    )
                    for k in range(1, max_gen + 1)
                ],
                ignore_index=True,
            )
            _add_sampling_context(
                summary,
                ctx,
                ["channel", "generation_gap"],
                ctx["_in"],
                in_name="paired",
                out_name="unpaired",
            )
        save_csv_atomic(
            out / f"singlecell_heritability_decay_summary{suffix}.csv",
            summary.sort_values(["channel", "generation_gap"]),
            index=False,
        )
        written.append(f"singlecell_heritability_decay_summary{suffix}.csv")
    return written


def _plot_growth_autocorrelation(
    autocorr: pd.DataFrame,
    tracks: pd.DataFrame,
    out: Path,
    color_map: dict[str, str],
    *,
    suffix: str = "",
) -> list[str]:
    """D1: mean within-track growth autocorrelation vs lag (mean ± 95% CI).

    Averages each track's biased growth ACF across tracks per channel — the
    temporal memory of growth-rate fluctuations within a lineage track. Best-effort
    (empty when no track had a non-constant growth series).

    A track reaches lag L only if it lived ≥ L+1 frames, so the tracks averaged at
    a long lag are the ones that stayed — trivially longer-resident, and *not*
    trivially deeper. ``tracks`` supplies the non-contributing tracks so
    `_add_sampling_context` can report both (see finding 4).
    """
    if autocorr.empty or "acf" not in autocorr.columns:
        return []
    df = autocorr.dropna(subset=["acf", "lag"]).copy()
    if df.empty:
        return []
    agg = (
        df.groupby(["channel", "lag"])["acf"]
        .agg(["mean", "std", "count"])
        .reset_index()
    )
    fig, ax = plt.subplots(figsize=(7, 5))
    for ch in sorted(agg["channel"].astype(str).unique()):
        sub = agg[agg["channel"].astype(str) == ch].sort_values("lag")
        lags = sub["lag"].to_numpy(dtype=float)
        means = sub["mean"].to_numpy(dtype=float)
        ci = _ci95_across_positions(
            sub["std"].to_numpy(dtype=float), sub["count"].to_numpy(dtype=float)
        )
        ax.errorbar(
            lags,
            means,
            yerr=ci,
            fmt="o-",
            capsize=3,
            label=channel_legend(color_map, ch),
            color=channel_colour(color_map, ch),
        )
    ax.axhline(0.0, color="#999", linewidth=0.6)
    _apply_plot_style(
        ax,
        xlabel="Lag (frames)",
        ylabel="Growth autocorrelation",
        title="Within-track growth autocorrelation",
    )
    ax.legend(fontsize=9)
    fig.tight_layout()
    _save_figure_atomic(
        fig, out / f"singlecell_growth_autocorrelation{suffix}.png", dpi=PLOT_DPI
    )
    plt.close(fig)
    summary = agg.rename(
        columns={"mean": "mean_acf", "std": "std_acf", "count": "n_tracks"}
    )[["channel", "lag", "n_tracks", "mean_acf", "std_acf"]].copy()
    ctx_cols = [c for c in _CONTEXT_COLS if c in tracks.columns]
    id_cols = ("channel", "position", "trackID")
    if (
        ctx_cols
        and not tracks.empty
        and all(c in df.columns for c in id_cols)
        and all(c in tracks.columns for c in id_cols)
    ):
        slim = tracks[["channel", "position", "trackID", *ctx_cols]].copy()
        slim["channel"] = slim["channel"].astype(str)
        keys = list(
            zip(slim["channel"], slim["position"], slim["trackID"], strict=True)
        )
        reported = {
            lag: set(
                zip(
                    df.loc[df["lag"] == lag, "channel"].astype(str),
                    df.loc[df["lag"] == lag, "position"],
                    df.loc[df["lag"] == lag, "trackID"],
                    strict=True,
                )
            )
            for lag in sorted(df["lag"].unique())
        }
        ctx = pd.concat(
            [
                slim.assign(lag=lag, _in=[key in ids for key in keys])
                for lag, ids in reported.items()
            ],
            ignore_index=True,
        )
        _add_sampling_context(
            summary,
            ctx,
            ["channel", "lag"],
            ctx["_in"],
            in_name="reported",
            out_name="absent",
        )
    save_csv_atomic(
        out / f"singlecell_growth_autocorrelation_summary{suffix}.csv",
        summary.sort_values(["channel", "lag"]),
        index=False,
    )
    return [
        f"singlecell_growth_autocorrelation{suffix}.png",
        f"singlecell_growth_autocorrelation_summary{suffix}.csv",
    ]


# Size-homeostasis classification reliability guards. The adder/sizer/timer label
# is only a finding when the slope is estimated from enough cells *and* precisely
# enough to pin a bucket. The guard is on the slope's **precision** (its SE-based
# CI), not on |r|: a genuine adder has added-size independent of birth-size, i.e.
# r ≈ 0 *by definition*, so an r-threshold would mislabel real adders. A CI
# half-width wider than the bucket resolution means the slope spans multiple
# strategies → "undetermined".
_HOMEOSTASIS_MIN_CYCLES = 10
_HOMEOSTASIS_MAX_SLOPE_CI = 0.5
#: The label's cut points on the added-vs-birth-size slope: sizer at
#: or below the first, timer at or above the second, adder when |slope| is under
#: the third, intermediate in between.
_HOMEOSTASIS_SIZER_MAX_SLOPE = -0.5
_HOMEOSTASIS_TIMER_MIN_SLOPE = 0.5
_HOMEOSTASIS_ADDER_MAX_ABS_SLOPE = 0.25


def _classify_homeostasis(slope: float) -> str:
    """Adder/sizer/timer label from the added-vs-birth-size regression slope.

    Added size independent of birth size (|slope| < ``_HOMEOSTASIS_ADDER_MAX_ABS_SLOPE``)
    → *adder*; added size falling with birth size (slope ≤
    ``_HOMEOSTASIS_SIZER_MAX_SLOPE``, larger newborns add less) → *sizer*; added size
    rising with birth size (slope ≥ ``_HOMEOSTASIS_TIMER_MIN_SLOPE``) → *timer*;
    otherwise *intermediate*.

    Pure slope→bucket mapping; reliability (n + slope precision) is gated by
    ``_homeostasis_class_or_undetermined`` at the call site.
    """
    if not np.isfinite(slope):
        return "undetermined"
    if slope <= _HOMEOSTASIS_SIZER_MAX_SLOPE:
        return "sizer"
    if slope >= _HOMEOSTASIS_TIMER_MIN_SLOPE:
        return "timer"
    if abs(slope) < _HOMEOSTASIS_ADDER_MAX_ABS_SLOPE:
        return "adder"
    return "intermediate"


def _homeostasis_class_or_undetermined(slope: float, slope_se: float, n: int) -> str:
    """Classify only when the slope is a reliable estimate; else "undetermined".

    Requires ``n ≥ _HOMEOSTASIS_MIN_CYCLES`` cycles and a finite slope whose 95% CI
    half-width (t-quantile × SE, df = n−2) is within ``_HOMEOSTASIS_MAX_SLOPE_CI`` —
    a wider CI spans more than one adder/sizer/timer bucket, so the strategy is not
    determinable. Symmetric across all buckets (does not penalise a true adder's
    r ≈ 0).
    """
    if n < _HOMEOSTASIS_MIN_CYCLES or not (
        np.isfinite(slope) and np.isfinite(slope_se)
    ):
        return "undetermined"
    tcrit = float(student_t.ppf(0.975, max(n - 2, 1)))
    if tcrit * slope_se > _HOMEOSTASIS_MAX_SLOPE_CI:
        return "undetermined"
    return _classify_homeostasis(slope)


def _plot_size_homeostasis(
    tracks: pd.DataFrame,
    out: Path,
    color_map: dict[str, str],
    *,
    suffix: str = "",
    status: pd.DataFrame | None = None,
    switch: _SwitchWindow = _NO_SWITCH,
) -> list[str]:
    """D2: added size against birth size per channel, over complete cell cycles.

    The added size (division − birth area, µm²) is regressed on the birth size. The
    slope tells an adder from a sizer or a timer. Writes a scatter with the fits and a
    summary CSV.

    Three restrictions, each counted in the summary:

    * Validated cycles only. ``cycle_keep_fraction`` is validated ÷ checkable.
    * Levels whose division metrics are refused are left out (``levels_refused``). With every level refused, the channel keeps a blank ``refused`` row.
    * Cycles born in the first ``_SWITCH_TRANSIENT_H`` hours after a media switch are
      left out, as not steady state (``_switch_window``). The other cycle counts exclude
      them.

    The sizes are means over completed cycles (``SIZE_COMPLETION_CAVEAT``). Returns
    ``[]`` without the size columns.
    """
    if tracks.empty or "birth_size_um2" not in tracks.columns:
        return []
    df = tracks.dropna(subset=["birth_size_um2", "added_size_um2"]).copy()
    if df.empty:
        return []
    for col in ("cycle_validated", "cycle_checkable"):
        if col not in df.columns:
            df[col] = False
    observable = (
        tracks["cycle_observable"].astype(bool)
        if "cycle_observable" in tracks.columns
        else pd.Series(True, index=tracks.index)
    )
    birth_frame = (
        df["birth_frame"]
        if "birth_frame" in df.columns
        else pd.Series(_NAN, index=df.index)
    )
    transient = switch.in_transient(birth_frame)
    rows: list[dict[str, Any]] = []
    refused_by_channel: dict[str, list[Any]] = {}
    fig, ax = plt.subplots(figsize=(7, 6.5))
    drew = False
    for ch in sorted(df["channel"].astype(str).unique()):
        in_ch = df["channel"].astype(str) == ch
        refused = _refused_levels(status, ch)
        refused_by_channel[ch] = refused
        all_levels = (
            list(pd.unique(df.loc[in_ch, "level"])) if "level" in df.columns else []
        )
        kept = in_ch & ~_level_mask(df, refused)
        n_transient = int((kept & transient).sum())
        recorded = kept & ~transient
        sub = df[recorded & df["cycle_validated"].astype(bool)]
        n_rec = int(recorded.sum())
        n_chk = int((recorded & df["cycle_checkable"].astype(bool)).sum())
        view_status, reason = _pooled_view_status(
            unit="cycles",
            n_used=len(sub),
            n_checkable=n_chk,
            n_recorded=n_rec,
            n_min=_CYCLE_MIN_UNITS,
            refused=refused,
            all_levels=all_levels,
            validation_ran=_channel_validation_ran(tracks, ch),
        )
        if n_transient:
            reason += (
                f"; {n_transient} recorded cycles born in the first "
                f"{_SWITCH_TRANSIENT_H:g} h after the media switch left out"
            )
        x = sub["birth_size_um2"].to_numpy(dtype=float)
        y = sub["added_size_um2"].to_numpy(dtype=float)
        slope = intercept = pr = slope_se = float("nan")
        ok = view_status == "ok"
        if ok and np.unique(x).size > 1 and np.unique(y).size > 1:
            try:
                lr = linregress(x, y)
                slope, intercept = float(lr.slope), float(lr.intercept)
                pr, slope_se = float(lr.rvalue), float(lr.stderr)
            except (ValueError, FloatingPointError):
                slope = intercept = pr = slope_se = float("nan")
        keep = _keep(len(sub), n_chk)
        if ok:
            colour = channel_colour(color_map, ch)
            ax.scatter(
                x,
                y,
                s=10,
                alpha=0.4,
                color=colour,
                edgecolors="none",
                label=f"{channel_legend(color_map, ch)} (n = {x.size}, keep {keep:.2f})",
            )
            if np.isfinite(slope):
                grid = np.linspace(float(x.min()), float(x.max()), 50)
                ax.plot(grid, slope * grid + intercept, color=colour, linewidth=1.8)
            drew = True
        # Cycle-completion context (item 9): the slope is fit on fully-observed
        # cycles only — a survivor-biased subset (worst at high Cm, where cells
        # divide less within the finite timelapse). Report what fraction of this
        # channel's cells reached the fit so the slope's selectivity is visible;
        # the per-level breakdown is in singlecell_cycle_completion.csv.
        # Denominator = the tracks whose cycle could be OBSERVED, at the levels
        # kept, not every track.
        t_ch = tracks["channel"].astype(str) == ch
        t_kept = t_ch & ~_level_mask(tracks, refused)
        n_total = int((t_kept & observable).sum())
        rows.append(
            {
                "channel": ch,
                "n_cycles": int(x.size),
                "n_cycles_recorded": n_rec,
                "n_cycles_checkable": n_chk,
                "cycle_keep_fraction": keep,
                "n_cycles_switch_transient_excluded": n_transient,
                "switch_transient_basis": switch.basis,
                "levels_refused": _levels_text(refused),
                "status": view_status,
                "status_reason": reason,
                "n_total_cells": n_total,
                "n_cells_cycle_unobservable": int((t_kept & ~observable).sum()),
                HOMEOSTASIS_COMPLETION_COLUMN: (x.size / n_total) if n_total else _NAN,
                "slope": slope,
                "intercept_um2": intercept,
                "pearson_r": pr,
                "slope_se": slope_se,
                "homeostasis_class": _homeostasis_class_or_undetermined(
                    slope, slope_se, int(x.size)
                ),
                "mean_birth_size_um2": float(np.mean(x)) if x.size else _NAN,
                "mean_division_size_um2": (
                    float(np.nanmean(sub["division_size_um2"].to_numpy(dtype=float)))
                    if x.size
                    else _NAN
                ),
                "mean_added_size_um2": float(np.mean(y)) if y.size else _NAN,
                "size_caveat": SIZE_COMPLETION_CAVEAT,
            }
        )
    written: list[str] = []
    if drew:
        _apply_plot_style(
            ax,
            xlabel="Birth size (µm²)",
            ylabel="Added size (µm²)",
            title="Cell-size homeostasis (added vs birth size)",
        )
        ax.legend(fontsize=9)
        # Why the transient is left out, and that the sizes are means over
        # completed cycles (`size_caveat`), is the wiki's.
        span = switch.transient_span()
        with _foot_note(
            fig,
            *_cycle_footnote(
                refused_by_channel,
                f"Cycles born in {span} are left out." if span else None,
                palette=color_map,
            ),
        ):
            _save_figure_atomic(
                fig, out / f"singlecell_size_homeostasis{suffix}.png", dpi=PLOT_DPI
            )
        written.append(f"singlecell_size_homeostasis{suffix}.png")
    plt.close(fig)
    if rows:
        save_csv_atomic(
            out / f"singlecell_size_homeostasis_summary{suffix}.csv",
            pd.DataFrame(rows).sort_values("channel"),
            index=False,
        )
        written.append(f"singlecell_size_homeostasis_summary{suffix}.csv")
    return written


def _plot_cycle_completion(
    axis: GroupAxis | None,
    tracks: pd.DataFrame,
    out: Path,
    color_map: dict[str, str],
    *,
    suffix: str = "",
    status: pd.DataFrame | None = None,
) -> list[str]:
    """D2 companion: the fraction of cells that complete a cycle, per (channel, level).

    The size-homeostasis slope is fitted on completed cycles only. These fractions show
    how selective that subset is at each level:

    * ``completion_fraction_validated``: of the tracks born from a validated division,
      the share that end in one. It is blank where the division metrics are refused,
      with the reason in ``division_status_reason``.
    * ``completion_fraction_recorded``: recorded full cycles over the observable tracks,
      kept as evidence.

    ``cycle_keep_fraction`` is validated ÷ checkable full cycles. Only tracks whose
    cycle could be observed count (``cycle_observable``: the lineage CSV has ``split``,
    ``trackID_mother`` and ``area``). Without any, a fraction is NaN, never 0.

    The ``*_bias`` columns contrast the validated cycles with the other tracks of
    validated birth. The figure is drawn on any grouping axis.
    """
    if (
        tracks.empty
        or "birth_size_um2" not in tracks.columns
        or "level" not in tracks.columns
    ):
        return []
    df = tracks.copy()
    if "cycle_observable" not in df.columns:
        df["cycle_observable"] = True
    for col in ("cycle_validated", "cycle_checkable", "birth_division_valid"):
        if col not in df.columns:
            df[col] = False
    df["_observable"] = df["cycle_observable"].astype(bool)
    df["_full"] = df["birth_size_um2"].notna() & df["_observable"]
    df["_born_valid"] = df["birth_division_valid"].astype(bool) & df["_observable"]
    df["_cycle_valid"] = df["cycle_validated"].astype(bool) & df["_full"]
    df["_cycle_chk"] = df["cycle_checkable"].astype(bool) & df["_full"]
    df["channel"] = df["channel"].astype(str)
    grouped = (
        df.groupby(["channel", "level"], dropna=False)
        .agg(
            n_tracks=("_full", "size"),
            n_total=("_observable", "sum"),
            n_full_cycle=("_full", "sum"),
            n_born_validated=("_born_valid", "sum"),
            n_cycle_checkable=("_cycle_chk", "sum"),
            n_cycle_validated=("_cycle_valid", "sum"),
        )
        .reset_index()
    )
    if grouped.empty:
        return []
    grouped["n_tracks_cycle_unobservable"] = grouped["n_tracks"] - grouped["n_total"]
    grouped["completion_fraction_recorded"] = grouped["n_full_cycle"] / grouped[
        "n_total"
    ].where(grouped["n_total"] > 0)
    grouped["completion_fraction_validated"] = grouped["n_cycle_validated"] / grouped[
        "n_born_validated"
    ].where(grouped["n_born_validated"] > 0)
    grouped["cycle_keep_fraction"] = grouped["n_cycle_validated"] / grouped[
        "n_cycle_checkable"
    ].where(grouped["n_cycle_checkable"] > 0)
    if status is not None and not status.empty:
        grouped = grouped.merge(status, on=["channel", "level"], how="left")
    else:
        grouped["division_metrics_status"] = None
        grouped["division_status_reason"] = None
    refused_rows = grouped["division_metrics_status"] == "refused"
    grouped.loc[refused_rows, "completion_fraction_validated"] = _NAN

    # How the completing subset DIFFERS from the rest, not just how big it is: a
    # large gap means the D2 slope describes the chamber's stayers, not its
    # population. Same columns, same reasoning, as the D1 views — see
    # `_add_sampling_context`. Over the tracks born from a validated division:
    # the universe the validated completion fraction is a share of. Its own
    # prefix, never `full_cycle`: that would overwrite `n_full_cycle`, the
    # recorded fraction's numerator, with the validated count.
    born = df[df["_born_valid"]]
    _add_sampling_context(
        grouped,
        born,
        ["channel", "level"],
        born["_cycle_valid"],
        in_name="validated_cycle",
        out_name="censored",
    )

    written: list[str] = []
    save_csv_atomic(
        out / f"singlecell_cycle_completion{suffix}.csv",
        name_axis_columns(grouped.sort_values(["channel", "level"]), axis),
        index=False,
    )
    written.append(f"singlecell_cycle_completion{suffix}.csv")

    levels = _shared_levels(grouped)
    numeric = axis_is_numeric(grouped)
    fig, ax = plt.subplots(figsize=(7, 5.5))
    drew = False
    refused_by_channel: dict[str, list[Any]] = {}
    for ch in sorted(grouped["channel"].unique()):
        sub = grouped[grouped["channel"] == ch]
        refused = list(sub.loc[sub["division_metrics_status"] == "refused", "level"])
        refused_by_channel[ch] = refused
        colour = channel_colour(color_map, ch)
        for col, label, c in (
            (
                "completion_fraction_recorded",
                f"{channel_legend(color_map, ch)} — recorded cycles",
                "#9A9A9A",
            ),
            (
                "completion_fraction_validated",
                f"{channel_legend(color_map, ch)} — validated cycles",
                colour,
            ),
        ):
            if not np.isfinite(sub[col].to_numpy(dtype=float)).any():
                # Nothing observable — a line at NaN is a curve drawn at nothing,
                # which reads as a measured nothing.
                continue
            _draw_growth_per_division(
                ax, sub, sub.iloc[0:0], col, label, c, levels, 1.0
            )
            drew = True
    _mark_refused(ax, levels, refused_by_channel, numeric=numeric, palette=color_map)
    if drew:
        ax.set_ylim(0, 1)
        if numeric and len(levels) > 1:
            lo, hi = float(levels[0]), float(levels[-1])
            ax.set_xlim(lo - 0.05 * (hi - lo), hi + 0.05 * (hi - lo))
        _apply_plot_style(
            ax,
            xlabel=axis_label(axis),
            ylabel="Cycle-completion fraction",
            title="Completed cell cycles per level (D2 subset selectivity)",
        )
        ax.legend(fontsize=8)
        with _foot_note(
            fig,
            *_cycle_footnote(
                refused_by_channel,
                "Validated: of the cells born from a validated division, the share "
                "ending in one. Recorded: full cycles over observable cells.",
                basis=False,
                palette=color_map,
            ),
        ):
            _save_figure_atomic(
                fig, out / f"singlecell_cycle_completion{suffix}.png", dpi=PLOT_DPI
            )
        written.append(f"singlecell_cycle_completion{suffix}.png")
    plt.close(fig)
    return written


#: The cohort / complete-tree size view: founders present on a split's
#: first frame are followed to these hours after it. 0.5-3 h covers the
#: post-withdrawal crash and re-adaptation that the reductive-division study
#: measured it on (T = 1.5-2.5 h carried the verdict there).
_TREE_TIMES_H: tuple[float, ...] = (0.5, 1.0, 1.5, 2.0, 2.5, 3.0)
_TREE_MODES: tuple[str, ...] = ("recorded", "validated")


def _tree_area_rows(
    df: pd.DataFrame, *, channel: str, position: int, cm: Any, dt_h: float
) -> pd.DataFrame:
    """Every cell's area on the split's first frame and at each ``_TREE_TIMES_H``.

    From the table AS READ (every jump-gate segment), keyed by the original
    track id, with the segment the row belongs to: a leaf on a post-jump segment
    may be a merged mask, so the tree view treats it as incomplete. The one input
    the tracks table does not carry (it keeps one row per track).
    """
    if _COL_AREA not in df.columns or not dt_h or dt_h <= 0:
        return pd.DataFrame()
    frame = pd.to_numeric(df[_COL_FRAME], errors="coerce")
    if frame.isna().all():
        return pd.DataFrame()
    start = int(frame.min())
    wanted = {start} | {start + int(round(t / dt_h)) for t in _TREE_TIMES_H}
    sel = frame.isin(wanted)
    if not sel.any():
        return pd.DataFrame()
    ids = df[_COL_SOURCE] if _COL_SOURCE in df.columns else df[_COL_TRACK]
    seg = (
        pd.to_numeric(df.loc[sel, _COL_SEGMENT], errors="coerce").fillna(0)
        if _COL_SEGMENT in df.columns
        else 0
    )
    return pd.DataFrame(
        {
            "channel": channel,
            "position": position,
            "level": cm,
            "trackID": pd.to_numeric(ids[sel], errors="coerce"),
            "frame": frame[sel].astype(int),
            "area": pd.to_numeric(df.loc[sel, _COL_AREA], errors="coerce"),
            "segment_index": seg,
            "split_start": start,
        }
    ).dropna(subset=["trackID", "area"])


def _walk_tree(
    founder: int,
    present: Mapping[int, tuple[float, float]],
    division_frame: Mapping[int, float],
    daughters: Mapping[int, tuple[float, float]],
    valid: Mapping[int, bool],
    known: set[int],
    *,
    frame_t: int,
    validated: bool,
) -> list[float] | None:
    """The leaf areas of ``founder``'s tree at ``frame_t``, or None when incomplete.

    Complete = every branch is still tracked at ``frame_t`` on its pre-jump
    segment, through divisions whose two daughters are rows of the same table
    (and, ``validated``, every division passes division validation).
    A branch that is gone
    without having divided before ``frame_t`` was lost, exited, or jump-gated.
    """
    stack, leaves = [founder], []
    while stack:
        n = stack.pop()
        if n in present:
            area, seg = present[n]
            if seg >= 1:
                return None
            leaves.append(area)
            continue
        div = division_frame.get(n, _NAN)
        if not np.isfinite(div) or div >= frame_t:
            return None
        if validated and not valid.get(n, False):
            return None
        d1, d2 = daughters.get(n, (_NAN, _NAN))
        if not (np.isfinite(d1) and np.isfinite(d2)):
            return None
        if int(d1) not in known or int(d2) not in known:
            return None
        stack += [int(d1), int(d2)]
    return leaves


def _lineage_tree_table(
    tracks: pd.DataFrame, tree_areas: pd.DataFrame, *, dt_h: float
) -> pd.DataFrame:
    """Per (channel, level, position, mode, T): the founders' complete trees.

    ``B = ln(Σ leaf area at T ÷ founder area)`` (biomass growth), ``N = ln(n
    leaves)`` (number growth) and ``S = B − N`` (mean-size change), averaged over
    the complete trees; ``complete_fraction`` = complete ÷ founders.
    """
    need = {
        "channel",
        "position",
        "trackID",
        "mother_id",
        "birth_frame",
        "division_frame",
    }
    if tracks.empty or tree_areas.empty or not need <= set(tracks.columns):
        return pd.DataFrame()
    t = tracks.assign(channel=tracks["channel"].astype(str))
    a = tree_areas.assign(channel=tree_areas["channel"].astype(str))
    valid_col = (
        _end_division_valid(t)
        if "end_division_valid" not in t.columns
        else t["end_division_valid"].astype(bool)
    )
    t = t.assign(_valid=valid_col.to_numpy())
    rows: list[dict[str, Any]] = []
    for key, tp in t.groupby(["channel", "position"], sort=True):
        ch, pos = cast(tuple[Any, Any], key)
        ap = a[(a["channel"] == ch) & (a["position"] == pos)]
        if ap.empty:
            continue
        start = int(ap["split_start"].iloc[0])
        level = tp["level"].iloc[0] if "level" in tp.columns else _NAN
        ids = pd.to_numeric(tp["trackID"], errors="coerce").astype(int)
        known = set(ids)
        division_frame = dict(
            zip(ids, pd.to_numeric(tp["division_frame"], errors="coerce"), strict=True)
        )
        d1 = pd.to_numeric(
            tp.get("trackID_d1", pd.Series(_NAN, index=tp.index)), errors="coerce"
        )
        d2 = pd.to_numeric(
            tp.get("trackID_d2", pd.Series(_NAN, index=tp.index)), errors="coerce"
        )
        daughters = dict(zip(ids, zip(d1, d2, strict=True), strict=True))
        valid = dict(zip(ids, tp["_valid"].astype(bool), strict=True))
        founder_mask = (
            pd.to_numeric(tp["mother_id"], errors="coerce").fillna(0) == 0
        ) & (pd.to_numeric(tp["birth_frame"], errors="coerce") == start)
        at_start = (
            ap[ap["frame"] == start].drop_duplicates("trackID").set_index("trackID")
        )
        founders = [
            (int(f), float(at_start.at[f, "area"]))
            for f in ids[founder_mask.to_numpy()]
            if f in at_start.index and float(at_start.at[f, "area"]) > 0
        ]
        if not founders:
            continue
        for t_h in _TREE_TIMES_H:
            frame_t = start + int(round(t_h / dt_h))
            at_t = ap[ap["frame"] == frame_t].drop_duplicates("trackID")
            if at_t.empty:
                continue
            present = {
                int(i): (float(ar), float(sg))
                for i, ar, sg in zip(
                    at_t["trackID"], at_t["area"], at_t["segment_index"], strict=True
                )
            }
            for mode in _TREE_MODES:
                b_vals: list[float] = []
                n_vals: list[float] = []
                for fid, a0 in founders:
                    leaves = _walk_tree(
                        fid,
                        present,
                        division_frame,
                        daughters,
                        valid,
                        known,
                        frame_t=frame_t,
                        validated=mode == "validated",
                    )
                    if not leaves or sum(leaves) <= 0:
                        continue
                    b_vals.append(float(np.log(sum(leaves) / a0)))
                    n_vals.append(float(np.log(len(leaves))))
                b = np.asarray(b_vals, dtype=float)
                n = np.asarray(n_vals, dtype=float)
                rows.append(
                    {
                        "channel": ch,
                        "level": level,
                        "position": pos,
                        "mode": mode,
                        "T_h": t_h,
                        "frame": frame_t,
                        "n_founders": len(founders),
                        "n_complete": int(b.size),
                        "complete_fraction": b.size / len(founders),
                        "biomass_log_growth": float(b.mean()) if b.size else _NAN,
                        "number_log_growth": float(n.mean()) if n.size else _NAN,
                        "mean_size_log_change": float((b - n).mean())
                        if b.size
                        else _NAN,
                    }
                )
    return pd.DataFrame(rows)


def _plot_lineage_trees(
    axis: GroupAxis | None,
    tracks: pd.DataFrame,
    tree_areas: pd.DataFrame,
    out: Path,
    dt_h: float,
    *,
    suffix: str = "",
    status: pd.DataFrame | None = None,
    sparse_pairs: SparsePairs = frozenset(),
    palette: Mapping[str, str] | None = None,
) -> list[str]:
    """Mean cell size in complete lineage trees, per level and time.

    Every founder on the split's first frame is followed to each ``_TREE_TIMES_H``. A
    tree counts only when every branch is still tracked at T, before any jump.
    ``S = ln(mean leaf area ÷ founder area)`` then says whether mean size fell, free of
    the cycle-completion selection in mother-to-daughter ratios.

    ``recorded`` trees take any recorded division. ``validated`` trees need every
    division to pass; levels that are refused or unvalidated are blank, with the reason.

    Complete trees favour lineages with fewer divisions, which biases S upward. A fall
    in S is therefore conservative evidence. S gives neither the adder slope nor
    heritability.

    Pass every position in ``tracks`` and ``tree_areas``. The per-position table flags
    the ``sparse_pairs``; the summary and the figure leave them out.
    """
    per_pos = _lineage_tree_table(tracks, tree_areas, dt_h=dt_h)
    if per_pos.empty:
        return []
    written: list[str] = []
    per_pos["division_metrics_status"] = None
    per_pos["division_status_reason"] = None
    if status is not None and not status.empty:
        st = status.assign(channel=status["channel"].astype(str))
        for key, _g in per_pos.groupby(["channel", "level"], dropna=False):
            ch, lvl = cast(tuple[Any, Any], key)
            hit = st[(st["channel"] == ch) & (st["level"] == lvl)]
            if hit.empty:
                continue
            m = (per_pos["channel"] == ch) & (per_pos["level"] == lvl)
            per_pos.loc[m, "division_metrics_status"] = hit[
                "division_metrics_status"
            ].iloc[0]
            per_pos.loc[m, "division_status_reason"] = hit[
                "division_status_reason"
            ].iloc[0]
    # A validated tree of a level whose divisions are refused or were never
    # validated is not evidence: its numbers are blanked, the reason kept.
    refuse = (per_pos["mode"] == "validated") & per_pos["division_metrics_status"].isin(
        ["refused", "unvalidated"]
    )
    blank = [
        "n_complete",
        "complete_fraction",
        "biomass_log_growth",
        "number_log_growth",
        "mean_size_log_change",
    ]
    per_pos.loc[refuse, blank] = _NAN
    _flag_excluded_rows(per_pos, sparse_pairs)
    name = f"singlecell_lineage_trees{suffix}.csv"
    save_csv_atomic(
        out / name,
        name_axis_columns(
            per_pos.sort_values(["channel", "level", "mode", "T_h", "position"]), axis
        ),
        index=False,
    )
    written.append(name)

    # Pooled: positions are the replicates (equal weight), mean ± 95% CI.
    keys = ["channel", "level", "mode", "T_h"]
    poolable = per_pos[
        ~(
            per_pos["sparse_excluded"]
            | per_pos["declared_excluded"]
            | per_pos["coupled_excluded"]
        )
    ]
    if poolable.empty:
        logger.warning(
            "Lineage trees: every position is sparse or declared "
            "excluded — no summary or figure"
        )
        return written
    measured = poolable.dropna(subset=["mean_size_log_change"])
    pooled = (
        poolable.groupby(keys, dropna=False)
        .agg(
            n_founders=("n_founders", "sum"),
            n_complete=("n_complete", "sum"),
            division_metrics_status=("division_metrics_status", "first"),
            division_status_reason=("division_status_reason", "first"),
        )
        .reset_index()
    )
    stats = (
        measured.groupby(keys, dropna=False)
        .agg(
            n_positions=("mean_size_log_change", "size"),
            biomass_log_growth=("biomass_log_growth", "mean"),
            number_log_growth=("number_log_growth", "mean"),
            mean_size_log_change=("mean_size_log_change", "mean"),
            _sd=("mean_size_log_change", "std"),
        )
        .reset_index()
    )
    pooled = pooled.merge(stats, on=keys, how="left")
    pooled["n_positions"] = pooled["n_positions"].fillna(0).astype(int)
    pooled["mean_size_log_change_ci95"] = _ci95_across_positions(
        pooled["_sd"], pooled["n_positions"]
    )
    pooled["complete_fraction"] = [
        _keep(c, f)
        for c, f in zip(pooled["n_complete"], pooled["n_founders"], strict=True)
    ]
    pooled = pooled.drop(columns="_sd")
    refused_rows = (pooled["mode"] == "validated") & pooled[
        "division_metrics_status"
    ].isin(["refused", "unvalidated"])
    pooled.loc[refused_rows, ["n_complete", "complete_fraction"]] = _NAN
    name = f"singlecell_lineage_trees_summary{suffix}.csv"
    save_csv_atomic(
        out / name, name_axis_columns(pooled.sort_values(keys), axis), index=False
    )
    written.append(name)

    # One panel per channel: S vs T per level, validated solid, recorded dashed.
    channels = sorted(pooled["channel"].unique())
    levels = _shared_levels(pooled)
    colours = level_colours(levels)
    fig, axes = plt.subplots(
        1, len(channels), figsize=(6.5 * len(channels), 5.0), squeeze=False
    )
    drew = False
    left_out: list[str] = []
    for ax, ch in zip(axes[0], channels, strict=True):
        for lvl in levels:
            for mode, ls, marker in (("validated", "-", "o"), ("recorded", "--", None)):
                g = pooled[
                    (pooled["channel"] == ch)
                    & (pooled["level"] == lvl)
                    & (pooled["mode"] == mode)
                ].sort_values("T_h")
                g = g.dropna(subset=["mean_size_log_change"])
                if g.empty:
                    if (
                        mode == "validated"
                        and not pooled[
                            (pooled["channel"] == ch) & (pooled["level"] == lvl)
                        ].empty
                    ):
                        left_out.append(_level_name(ch, lvl, palette))
                    continue
                label = f"{level_label(lvl, prefix='')} ({mode})"
                ax.errorbar(
                    g["T_h"],
                    g["mean_size_log_change"],
                    yerr=g["mean_size_log_change_ci95"],
                    ls=ls,
                    marker=marker,
                    ms=4,
                    lw=1.4 if mode == "validated" else 0.9,
                    color=colours[lvl],
                    capsize=2,
                    label=label,
                )
                drew = True
        ax.axhline(0.0, color="0.5", lw=0.8)
        _apply_plot_style(
            ax,
            xlabel="Hours after the split's first frame",
            ylabel="ln(mean leaf area ÷ founder area)",
            title=f"{channel_legend(palette, ch)} — mean cell size in complete lineage trees",
        )
        ax.legend(fontsize=7, title=axis_title_suffix(axis), title_fontsize=7)
    # That complete trees favour lineages that divided less, biasing S upward, is
    # the wiki's How to interpret.
    note = _foot_note(
        fig,
        "Mean ± 95% CI across positions; founders on the split's "
        "first frame, complete trees only (every branch tracked to T).",
        left_out=[("validated trees left out (refused or unvalidated)", None, left_out)]
        if left_out
        else [],
    )
    if drew:
        with note:
            _save_figure_atomic(
                fig, out / f"singlecell_lineage_trees{suffix}.png", dpi=PLOT_DPI
            )
        written.append(f"singlecell_lineage_trees{suffix}.png")
    plt.close(fig)
    return written


def _plot_lag_time(
    axis: GroupAxis | None,
    tracks: pd.DataFrame,
    out: Path,
    color_map: dict[str, str],
    *,
    suffix: str = "",
    status: pd.DataFrame | None = None,
) -> list[str]:
    """D3: growth-resumption lags per channel, and the median lag against the axis.

    Lags come from ``_track_lag_time``. Writes a histogram, the per-position medians
    (mean ± 95% CI) and a summary per (channel, level).

    Only tracks born from a validated division count. Their own end need not
    be validated: that would select the cells that went on to divide. Founders are left
    out, and with them the cells present at a media switch. ``birth_keep_fraction`` is
    validated ÷ checkable births. A refused level keeps its row with blank lags and the
    reason, and no lag of it is drawn.

    ``fraction_with_lag`` is (lags above 0 + right-censored) ÷ the validated births of
    known lag status. ``n_left_censored`` tracks were already growing when
    first estimated, which is not a lag of zero. ``n_right_censored``
    tracks never resumed.

    Returns ``[]`` without ``lag_time_h``.
    """
    if tracks.empty or "lag_time_h" not in tracks.columns:
        return []
    t = (
        tracks.dropna(subset=["level"]).copy()
        if "level" in tracks.columns
        else tracks.copy()
    )
    t["channel"] = t["channel"].astype(str)
    for col in (
        "birth_division_valid",
        "birth_division_checked",
        "birth_division_recorded",
    ):
        if col not in t.columns:
            t[col] = False
    refused_by_channel = {
        ch: _refused_levels(status, ch) for ch in sorted(t["channel"].unique())
    }
    refused_rows = _refused_rows(t, refused_by_channel)
    born_valid = t["birth_division_valid"].astype(bool)
    df = t[born_valid & ~refused_rows].dropna(subset=["lag_time_h"])
    written: list[str] = []
    channels = sorted(refused_by_channel)
    footnote = _cycle_footnote(
        refused_by_channel,
        "Lags of cells born from a validated division only.",
        basis=False,
        palette=color_map,
    )

    # (a) Lag-time distribution histogram per channel.
    fig, ax = plt.subplots(figsize=(7, 5.5))
    drew = False
    for ch in channels:
        vals = df[df["channel"] == ch]["lag_time_h"].to_numpy(dtype=float)
        if vals.size == 0:
            continue
        lo, hi = float(np.min(vals)), float(np.max(vals))
        if hi - lo <= 1e-9:
            n_bins, hist_range = 1, (lo - 0.5, hi + 0.5)
        else:
            n_bins, hist_range = 30, (lo, hi)
        ax.hist(
            vals,
            bins=n_bins,
            range=hist_range,
            alpha=0.5,
            label=channel_legend(color_map, ch),
            color=channel_colour(color_map, ch),
        )
        drew = True
    if drew:
        _apply_plot_style(
            ax,
            xlabel="Growth-resumption lag (h)",
            ylabel="Tracks",
            title="Growth-resumption lag-time distribution",
        )
        ax.legend(fontsize=9)
        with _foot_note(fig, *footnote):
            _save_figure_atomic(
                fig, out / f"singlecell_lag_time_distribution{suffix}.png", dpi=PLOT_DPI
            )
        written.append(f"singlecell_lag_time_distribution{suffix}.png")
    plt.close(fig)

    # (b) Median lag vs the axis (per-position medians → mean ± 95% CI); the
    # axis spans every level, a refused one marked rather than silently absent.
    per_pos = (
        (
            df.groupby(["channel", "level", "position"])
            .agg(median_lag_h=("lag_time_h", "median"))
            .reset_index()
        )
        if "level" in df.columns
        else pd.DataFrame()
    )
    if not per_pos.empty:
        fig, ax = plt.subplots(figsize=(7, 5.5))
        all_levels = _shared_levels(t)
        numeric = axis_is_numeric(t)
        for ch in sorted(per_pos["channel"].unique()):
            sub = per_pos[per_pos["channel"] == ch]
            _ci_line(
                ax,
                sub,
                "median_lag_h",
                channel_legend(color_map, ch),
                channel_colour(color_map, ch),
                all_levels,
            )
        if numeric and len(all_levels) > 1:
            lo, hi = float(all_levels[0]), float(all_levels[-1])
            ax.set_xlim(lo - 0.05 * (hi - lo), hi + 0.05 * (hi - lo))
        _mark_refused(
            ax, all_levels, refused_by_channel, numeric=numeric, palette=color_map
        )
        _apply_plot_style(
            ax,
            xlabel=axis_label(axis),
            ylabel="Median growth-resumption lag (h)",
            title=f"Growth-resumption lag{axis_vs_phrase(axis)}",
        )
        ax.legend(fontsize=9)
        # A lag that is zero for every track is a line at zero: true, and nothing
        # a reader can act on — kept on disk, left out of the notification.
        no_lag = bool(
            (pd.to_numeric(df["lag_time_h"], errors="coerce").fillna(0) <= 0).all()
        )
        with _foot_note(fig, *footnote):
            _save_if_drawn(
                fig,
                ax,
                out / f"singlecell_lag_time_vs_{axis_slug(axis)}{suffix}.png",
                written,
                uninformative=(
                    "no track had a non-zero growth-resumption lag" if no_lag else None
                ),
            )

    # (c) Per (channel, level) summary over the validated births. Censoring counts
    # come from those births, not `df` — the censored tracks are exactly the ones
    # with no lag value.
    if "level" not in t.columns:
        return written
    # A frame without the status column (built before it existed, or by a test):
    # a lag on the row was measured; a blank one is of unknown status, never a
    # lag of zero.
    lag_status = (
        t["lag_status"]
        if "lag_status" in t.columns
        else pd.Series(
            np.where(t["lag_time_h"].notna(), "measured", "unobservable"), index=t.index
        )
    )
    t = t.assign(_lag_status=lag_status)
    st = status if status is not None and not status.empty else None
    rows: list[dict[str, Any]] = []
    for ch in channels:
        cdf = t[t["channel"] == ch]
        refused = refused_by_channel[ch]
        for cm in _shared_levels(cdf):
            at = cdf[cdf["level"] == cm]
            n_rec = int(at["birth_division_recorded"].astype(bool).sum())
            n_chk = int(at["birth_division_checked"].astype(bool).sum())
            born = at[at["birth_division_valid"].astype(bool)]
            if n_rec == 0 and born.empty:
                continue
            is_refused = cm in refused
            vals = (
                np.array([], dtype=float)
                if is_refused
                else born["lag_time_h"].dropna().to_numpy(dtype=float)
            )
            cens = born["_lag_status"]
            n_left = int((cens == "left_censored").sum())
            n_right = int((cens == "right_censored").sum())
            n_measured = int((cens == "measured").sum())
            # Over every validated birth whose lag status is known:
            # (measured lag > 0 + never resumed) ÷ (measured + left- + right-
            # censored). A never-resumed (right-censored) cell has the longest lag
            # of all, so it counts as lagged (user, 2026-10-06); only a cell
            # already growing when first seen counts as no observed lag. Over the
            # measured lags alone it was 1 by construction. It needs a known
            # status, not a measured lag: a level whose every newborn never
            # resumed reads 1.0, not blank; a refused one is blank.
            n_known = n_measured + n_left + n_right
            measured_lags = pd.to_numeric(
                born.loc[cens == "measured", "lag_time_h"], errors="coerce"
            ).to_numpy(dtype=float)
            fraction_with_lag = (
                float(np.sum(measured_lags > 0) + n_right) / n_known
                if not is_refused and n_known
                else _NAN
            )
            div_status = div_reason = None
            if st is not None:
                hit = st[(st["channel"] == ch) & (st["level"] == cm)]
                if not hit.empty:
                    div_status = hit["division_metrics_status"].iloc[0]
                    div_reason = hit["division_status_reason"].iloc[0]
            rows.append(
                {
                    "channel": ch,
                    "level": cm,
                    "n_tracks": int(vals.size),
                    "n_tracks_birth_recorded": n_rec,
                    "n_tracks_birth_checkable": n_chk,
                    "n_tracks_birth_validated": int(len(born)),
                    "birth_keep_fraction": _keep(len(born), n_chk),
                    "n_left_censored": n_left,
                    "n_right_censored": n_right,
                    "median_lag_h": float(np.median(vals)) if vals.size else _NAN,
                    "mean_lag_h": float(np.mean(vals)) if vals.size else _NAN,
                    "fraction_with_lag": fraction_with_lag,
                    "division_metrics_status": div_status,
                    "division_status_reason": div_reason,
                }
            )
    if rows:
        save_csv_atomic(
            out / f"singlecell_lag_time_summary{suffix}.csv",
            name_axis_columns(
                pd.DataFrame(rows).sort_values(["channel", "level"]), axis
            ),
            index=False,
        )
        written.append(f"singlecell_lag_time_summary{suffix}.csv")
    return written


# ---------------------------------------------------------------------------
# Cm map
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Runner entry point
# ---------------------------------------------------------------------------


def _safe_view(
    written: list[str],
    not_drawn: list[str],
    label: str,
    fn: Any,
    *args: Any,
    **kwargs: Any,
) -> None:
    """Render one view, best-effort; one that raised is added to ``not_drawn``.

    These are VISUALISATIONS of tables that have already been computed. A figure
    that cannot be drawn — most commonly a "vs dose" line against a categorical
    axis, where `np.array(levels, dtype=float)` raises — must not take down a
    stage whose numbers are fine. Guarding each call site individually was
    tried and kept missing one: `_ci_line`, then `_plot_filamentation`, then the
    next. This guards the class instead, and names what was skipped.
    """
    try:
        written += fn(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001 - besteffort
        logger.warning("Skipping %s: %s", label, exc)
        not_drawn.append(label)


def _render_interface_scopes(
    data: Mapping[str, pd.DataFrame],
    job: _SplitJob,
    run_inputs: _RunInputs,
    split_token: str,
    color_map: dict[str, str],
    axis: GroupAxis | None,
    *,
    sparse_pairs: SparsePairs,
    gate: ReplicateGate,
    left_out: Any,
    record: bool,
    split_where: str,
    not_drawn: list[str],
) -> dict[str, dict[str, list[str] | str]]:
    """Each interface scope's circularity and cell length for one split, into ``<scope>/single_cell/[<split>/]``: ``{measurement's record
    key: {scope: files written | why none}}``.

    The scope directory is cleared first and gets one record of what it holds
    ([INV-21]); ``record`` False (a position could not be read) writes none, so
    the next run redoes it, as for the whole chamber. A view that raised is added
    to ``not_drawn`` and its files stay owed.
    """
    skips = data.get("interface_skips", pd.DataFrame())
    if not skips.empty:
        logger.info(
            "%s: no interface circularity or cell length for %s: no proximity "
            "table (run proximity)",
            split_where,
            ", ".join(
                f"{position_name(int(pos))} {ch}"
                for pos, ch in zip(skips["position"], skips["channel"], strict=True)
            ),
        )
    status: dict[str, dict[str, list[str] | str]] = {
        metric.scopes_key: {} for metric in _INTERFACE_METRICS
    }
    for scope, distance, kept in run_inputs.interface:
        out = job.scope_dirs[scope]
        out.mkdir(parents=True, exist_ok=True)
        job_manifest_path(out).unlink(missing_ok=True)
        _clear_stale_outputs(out, _OUTPUT_GLOBS)
        suffix = scope_file_suffix(scope) + split_file_suffix(split_token)
        in_scope: list[str] = []
        for metric in _INTERFACE_METRICS:
            whole = data.get(f"{metric.name}_frames", pd.DataFrame())
            if whole.empty:
                status[metric.scopes_key][scope] = metric.unmeasured
                continue
            rows = _scope_frame_rows(
                whole,
                data.get(f"{metric.name}_interface_frames", pd.DataFrame()),
                distance_um=distance,
                unselected=kept,
            )
            # Interface rows keep every frame of the chamber, so a scope none of
            # whose cell-frames passes the cut has rows, all of them empty.
            if (
                rows.empty
                or rows.loc[rows["subset"] == "interface", "n_cells"].sum() == 0
            ):
                status[metric.scopes_key][scope] = "no interface cell-frames"
                logger.info(
                    "%s: no interface %s in %s", split_where, metric.noun, scope
                )
                continue
            written: list[str] = []
            failed: list[str] = []
            # The channel kept whole is named as the legends name it.
            with (
                active_scope(
                    scope,
                    record_dir=run_inputs.analysis_dir,
                    legend=lambda ch: channel_legend(color_map, ch),
                ),
                active_exclusions(gate, left_out),
            ):
                _safe_view(
                    written,
                    failed,
                    f"{metric.noun} in {scope}",
                    partial(_plot_ridges, metric),
                    axis,
                    rows,
                    out,
                    color_map,
                    suffix=suffix,
                    sparse_pairs=sparse_pairs,
                    scope=scope,
                    reference=whole,
                )
            not_drawn += failed
            in_scope += written
            status[metric.scopes_key][scope] = (
                written if written or failed else "nothing drawn"
            )
        if in_scope and record:
            write_job_manifest(
                out,
                stage="single_cell_analysis",
                job=split_token,
                stamp_code=True,
                outputs=[out / f for f in in_scope],
                inputs=job.inputs,
                params=job.params,
                extra={"provenance": PROVENANCE_SCOPE, "scope": scope},
            )
    return status


def _render_single_cell_outputs(
    data: dict[str, pd.DataFrame],
    out: Path,
    filament_percentile: float,
    intensity_analysis: bool,
    dt_h: float,
    color_map: dict[str, str],
    progress_callback: ProgressCallback | None,
    axis: GroupAxis | None,
    suffix: str = "",
    long_cell_threshold_um: float = _DEFAULTS["long_cell_threshold_um"],
    switch: _SwitchWindow = _NO_SWITCH,
    sparse_pairs: SparsePairs = frozenset(),
    reporters: tuple[str, ...] = (),
    frame_minutes: Mapping[int, Mapping[int, float]] | None = None,
    clock: _SplitClock = _NO_CLOCK,
    reporter_excluded: Mapping[int, str] | None = None,
    labels: Mapping[int, str] | None = None,
    not_drawn: list[str] | None = None,
) -> list[str]:
    """Render every single-cell view of one split into ``out``; return the file names.

    The names are relative to ``out``. A view that raises is skipped and added to
    ``not_drawn``, for the split's record.

    The sparse-channel gate is applied here, once: the views and the
    division verdict read ``data`` without the ``sparse_pairs`` rows. A view that also
    writes every position gets the unfiltered rows and the pairs. It must flag those
    rows in its per-position output and leave them out of what it pools.

    The division verdict per (channel, level) is also computed once, and every view of
    validated cycles takes it. They therefore refuse the same
    levels. Without a verdict those views are skipped.

    ``reporter_excluded`` reaches the reporter views only. ``switch`` is the
    split's post-switch transient (``_switch_window``). ``labels`` names a chamber
    ``PosNN-kk`` on a figure (`chamber_labels`).
    """
    written: list[str] = []
    not_drawn = [] if not_drawn is None else not_drawn
    every = data
    data = {k: without_sparse_pairs(v, sparse_pairs) for k, v in data.items()}
    tracks, pairs = data["tracks"], data["pairs"]
    try:
        status: pd.DataFrame | None = _division_status(tracks, dt_h)
    except Exception as exc:  # noqa: BLE001 - besteffort
        # Without the verdict a refused level cannot be told from a kept one, so
        # the views that inherit it are skipped rather than drawn unrefused.
        logger.warning(
            "Division verdict unavailable (%s): the validated-cycle views "
            "(heritability, D1, D2, cycle completion, lag) are skipped",
            exc,
        )
        not_drawn.append("division verdict")
        status = None
    # Both halves of the one split output layout: `out` is the split
    # subdirectory, `suffix` decorates every filename written into it. Bound once
    # here so no view helper can be added without it — the failure mode is a file
    # that silently stops saying which split it describes.
    view = partial(_safe_view, written, not_drawn, suffix=suffix)
    _emit(progress_callback, "Filamentation / shape vs dose")
    view(
        "filamentation / shape",
        _plot_filamentation,
        axis,
        data["cells"],
        out,
        filament_percentile,
        color_map,
    )
    _emit(progress_callback, "Filamentation section (absolute long-cell threshold)")
    view(
        "filamentation section",
        _plot_filamentation_section,
        axis,
        data["cells"],
        out,
        long_cell_threshold_um,
        color_map,
        tracks=data["tracks"],
        dt_h=dt_h,
        population=data.get("population"),
        switch=switch,
    )
    _emit(progress_callback, "Cell size over time")
    # The ungated bucket: the per-position table keeps every chamber, flagged;
    # the per-level table and figure leave the gated ones out.
    view(
        "size over time",
        _plot_size_over_time,
        axis,
        every.get("size_frames", pd.DataFrame()),
        out,
        color_map,
        sparse_pairs=sparse_pairs,
        frame_minutes=frame_minutes,
        dt_h=dt_h,
        clock=clock,
        long_cell_threshold_um=long_cell_threshold_um,
    )
    _emit(progress_callback, "Cell circularity")
    # The ungated bucket too: every chamber is drawn and tabled, flagged.
    view(
        "circularity",
        partial(_plot_ridges, _CIRCULARITY),
        axis,
        every.get("circularity_frames", pd.DataFrame()),
        out,
        color_map,
        sparse_pairs=sparse_pairs,
    )
    _emit(progress_callback, "Division rate + elongation/division decoupling")
    view(
        "division rate + decoupling",
        _plot_division_and_decoupling,
        axis,
        every["tracks"],
        out,
        dt_h,
        color_map,
        population=every.get("population"),
        switch=switch,
        sparse_pairs=sparse_pairs,
    )
    cycle_view = view if status is not None else (lambda *_a, **_k: None)
    _emit(progress_callback, "Validated cell cycles")
    cycle_view(
        "cycle validation",
        _write_cycle_validation,
        axis,
        tracks,
        pairs,
        out,
        status=status,
        switch=switch,
    )
    _emit(progress_callback, "Growth-rate heritability")
    cycle_view(
        "heritability",
        _plot_heritability,
        pairs,
        out,
        color_map,
        status=status,
        tracks=tracks,
    )
    _emit(progress_callback, "Growth-rate heritability (mixed-effects)")
    cycle_view(
        "heritability (mixed-effects)",
        _fit_heritability_mixed_effects,
        pairs,
        out,
        color_map,
        status=status,
        tracks=tracks,
    )
    if reporters:
        # fluorescence_is_expression: the tracked channel's brightness
        # is Phase, not a measurement, so the intensity physiology is never drawn
        # here whatever `intensity_analysis` says; the reporters are the readout.
        _emit(progress_callback, "Reporter expression (fluorescence_is_expression)")
        with active_reporter_exclusions(reporter_excluded, labels):
            # The ungated bucket: the per-position summary keeps
            # every chamber, flagged; the pooled views leave the gated ones out.
            view(
                "reporter expression",
                _plot_reporter_expression,
                axis,
                every["reporter"],
                out,
                color_map,
                frame_minutes=frame_minutes,
                dt_h=dt_h,
                reporter_excluded=reporter_excluded,
                sparse_pairs=sparse_pairs,
            )
            view(
                "reporter total fluorescence",
                _plot_reporter_total,
                axis,
                data.get("reporter_total", pd.DataFrame()),
                out,
                reporter_excluded=reporter_excluded,
            )
    elif intensity_analysis:
        _emit(progress_callback, "Fluorescence-intensity physiology")
        view(
            "intensity physiology",
            _plot_intensity_physiology,
            axis,
            data["intensity"],
            out,
            color_map,
        )
    else:
        _emit(
            progress_callback,
            "Fluorescence-intensity physiology skipped (intensity_analysis off)",
        )
    _emit(progress_callback, "Track-QC panel")
    view("track QC", _plot_track_qc, data["tracks"], out, color_map)
    # Phase D — physiology extensions (all best-effort, metric-independent).
    _emit(progress_callback, "Heritability decay + growth autocorrelation (D1)")
    cycle_view(
        "heritability decay",
        _plot_heritability_decay,
        tracks,
        out,
        color_map,
        status=status,
    )
    view(
        "growth autocorrelation",
        _plot_growth_autocorrelation,
        data["autocorr"],
        tracks,
        out,
        color_map,
    )
    _emit(progress_callback, "Cell-size homeostasis (D2)")
    cycle_view(
        "size homeostasis",
        _plot_size_homeostasis,
        tracks,
        out,
        color_map,
        status=status,
        switch=switch,
    )
    cycle_view(
        "cycle completion",
        _plot_cycle_completion,
        axis,
        tracks,
        out,
        color_map,
        status=status,
    )
    _emit(progress_callback, "Cohort / complete-tree mean cell size")
    cycle_view(
        "lineage trees",
        _plot_lineage_trees,
        axis,
        every["tracks"],
        every.get("tree_areas", pd.DataFrame()),
        out,
        dt_h,
        status=status,
        sparse_pairs=sparse_pairs,
        palette=color_map,
    )
    _emit(progress_callback, "Growth-resumption lag time (D3)")
    cycle_view("lag time", _plot_lag_time, axis, tracks, out, color_map, status=status)
    return written


def _cell_props_refusal(
    config: Mapping[str, Any],
    entries: Sequence[tuple[int, Path]],
    channels: Sequence[str],
    split_order: Sequence[str],
) -> str | None:
    """The refusal of a lineage table built without its cell properties, over
    the tables a run reads; shared with the verifier."""
    pos_dirs = [d for _p, d in entries]
    # A stale split cut is among them, to be named.
    handles = [
        lin
        for pos_dir in pos_dirs
        for token in split_order
        for ch in channels
        if (lin := split_lineage(pos_dir, ch, token, unfinished=True)) is not None
    ]
    return skipped_cell_props_refusal(
        lin.updated_csv  # the refusal reads lineage's own table beside it first
        for lin in handles
    ) or stale_cut_refusal(config, handles)


def _split_order(
    config: Mapping[str, Any], tracking_root: Path
) -> tuple[list[str], list[str]]:
    """The splits a run analyses, and the stale tracking folders it leaves alone.

    The splits come from the tracking tree; while ``splits.split_ranges``
    declares splits, a folder of an undeclared split (a renamed one) and the
    channel root (the unsplit run from before splits were added) are named as
    stale, not analysed, and the root is never a fallback. Raises
    ``ValueError`` on a split declaration two folders would share.
    """
    return analysis_split_run_order(
        tracking_root,
        declared=[name for name, _s, _e in _resolve_split_ranges(config)],
        # The channels this experiment actually holds a strain in, never the
        # literal pair, which found nothing at all on a Phase-only experiment; a
        # GFP+mCherry config resolves to exactly the pair.
        channels=growth_channels(config),
        excludes=CHANNEL_SPLIT_EXCLUDES,
    )


def run(
    config: Mapping[str, Any],
    *,
    test: bool = False,
    progress_callback: ProgressCallback | None = None,
) -> StageResult:
    """Compute single-cell dose-response views from the lineage tables.

    Fully split-aware: a multi-split timelapse (e.g. ``rich`` frames 1–26 then
    ``poor`` 27–382) is analysed one split at a time, each written to its own
    ``single_cell/<split>/`` subfolder; an unsplit experiment writes flat to
    ``single_cell/`` as before. While `splits.split_ranges` declares splits, a
    lineage folder of a split it does not declare (a renamed split) and the
    unsplit root (from before splits were added) are named in the message and
    `details["stale_split_folders"]`, not analysed.

    A split whose record matches what it would be computed from now is skipped and its
    files stay untouched; `details["splits_reused"]` names it, and every
    other entry of `details` covers it as if it had run. ``--force`` and test mode
    skip nothing.

    A position whose lineage table could not be read is named per split in
    `details["failed_positions_by_split"]` and the message, its split keeps no
    record, and the run returns rc=1.

    Args:
        config: The experiment config: the source directory, the `single_cell_analysis`
            section, frame times, grouping factor, reporter channels and replicate gate.
        test: Test mode (`--test`): the first `_TEST_MAX_POSITIONS` positions, under
            `Growth_rates_analysis/Verifications/whole_chamber/single_cell/`. The sparse
            gate reads the real `growth_data.csv`.
        progress_callback: Called with each progress message (one string) on the driver;
            `None` sends them to the log at INFO instead.
    """
    src_str = source_directory(config)
    if not src_str:
        return StageResult(
            "single_cell_analysis", 1, "source_directory not set in config"
        )
    source_dir = Path(src_str)

    # One resolution for the run and its record.
    try:
        settings = _measurement_params(config)
    except ValueError as exc:  # a DeclaredExclusionError, or a setting refused
        return StageResult("single_cell_analysis", 1, str(exc))
    filament_percentile = float(settings["filament_percentile"])
    long_cell_threshold_um = float(settings["long_cell_threshold_um"])
    intensity_analysis = bool(settings["intensity_analysis"])
    # Empty unless acquisition.fluorescence_is_expression is on.
    reporters = tuple(settings.get("reporter_channels", ()))
    time_between_min = float(settings["time_between_images_min"])
    dt_h = time_between_min / 60.0
    # The cell-number rate's size slope on the recorded acquisition times, as in
    # growth_analysis. Every other single-cell time still uses dt_h.
    frame_minutes = load_frame_minutes(
        _tiff_root(config, source_dir), chamber_aliases(config)
    )
    pixel_size_um = float(settings["pixel_size_um"])

    analysis_dir = source_dir / ANALYSIS_DIR_NAME
    # Lineages cross the interface: whole chamber only.
    sc_dir = analysis_output_dir(analysis_dir, WHOLE_CHAMBER, SINGLE_CELL_DIR_NAME)
    if test:
        sc_dir = analysis_output_dir(
            analysis_dir / VERIFICATIONS_DIR_NAME, WHOLE_CHAMBER, SINGLE_CELL_DIR_NAME
        )

    tracking_root = _resolve_tracking_root(source_dir)
    if tracking_root is None:
        return StageResult(
            "single_cell_analysis",
            1,
            "No tracking output found. Run tracking + lineage first.",
        )
    # No `cm_concentrations.csv` existence gate: that table is DERIVED by this
    # pipeline and its contents are not read here — `build_group_map` resolves the
    # axis from the sample sheet and ignores the file. Gating on it demanded a
    # file the user cannot author meaningfully, two lines before the `cm_map`
    # check below says the same thing truthfully.

    # positions.selected (which --positions sets for one run) narrows the tracked
    # positions, as in the other analyses; the test cut comes after.
    selection = analysis_positions(config, tracking_root)
    refusal = selection.refusal(tracking_root)
    if refusal:
        return StageResult("single_cell_analysis", 1, refusal)
    discovered = selection.numbers
    # One door for grouped AND pooled: `group_by: "none"`, or a sheet
    # whose only varying column is a blocking factor, is ONE level over every
    # position — not "Metadata.txt is missing", which is what the empty map
    # used to be reported as. The two real errors name themselves.
    try:
        axis, cm_map = group_map_or_pooled(source_dir, dict(config), discovered)
    except (GroupingUnavailable, ValueError, OSError) as exc:
        return StageResult(
            "single_cell_analysis", 1, f"Cannot resolve the grouping axis: {exc}"
        )
    set_active_axis(axis)  # [INV-22] figures must not name another factor

    # Fail-fast on partial dose metadata, decided at the one door
    # (`level_coverage`, _helpers/factors.py) rather than re-spelled
    # here. Judge the set this run will ANALYSE, not everything on disk:
    # test mode opens only the first `max_positions`, so failing over a position
    # it never touches is what made this check unusable under --test.
    max_positions = _TEST_MAX_POSITIONS if test else None
    coverage = level_coverage(discovered[:max_positions], cm_map)
    if coverage.status == "partial":
        return StageResult(
            "single_cell_analysis",
            1,
            coverage_message(coverage, axis),
        )
    # Each chamber's back wall, measured and recorded before any depth is read,
    # so every depth and the split records read the record.
    if not test:
        measure_back_walls(config, [position_name(n) for n in discovered])
    _emit(
        progress_callback,
        f"Single-cell analysis: pixel={pixel_size_um} µm/px, dt={time_between_min} min, "
        f"filament pct={filament_percentile}, long-cell threshold="
        f"{long_cell_threshold_um:g} µm, intensity_analysis={intensity_analysis}",
    )

    # Split-aware: analyse each timelapse split separately (rich / poor / … or the
    # single ROOT split for an unsplit experiment), one output subfolder per split.
    # The channels this experiment actually holds a strain in — never the
    # literal pair, which found nothing at all on a Phase-only experiment.
    # A GFP+mCherry config resolves to exactly the pair.
    channels = growth_channels(config)
    try:
        split_order, stale_folders = _split_order(config, tracking_root)
    except ValueError as exc:
        return StageResult("single_cell_analysis", 1, str(exc))
    stale_note = stale_split_note(stale_folders)
    if stale_note:
        _emit(progress_callback, stale_note.strip())

    # A table written before the reporter measurement is refused here, on the
    # driver and before any output: the loader swallows a worker's exception into
    # a warning, and falling back to Phase `intensity_mean` would be the very
    # mistake this mode exists to end.
    if reporters:
        refusal = reporter_table_refusal(
            [d for _, d in selection.entries][:max_positions],
            channels,
            split_order,
            reporters,
        )
        if refusal:
            return StageResult("single_cell_analysis", 1, refusal)
    # The size, shape and division views read each cell's area and length off the
    # lineage table: one built without its cell properties is refused by name,
    # before anything is written.
    refusal = _cell_props_refusal(
        config, selection.entries[:max_positions], channels, split_order
    )
    if refusal:
        return StageResult("single_cell_analysis", 1, refusal)

    sc_dir.mkdir(parents=True, exist_ok=True)
    all_written: list[str] = []
    key_plots: list[str] = []
    split_dirs: list[str] = []
    any_data = False
    # The replicate gate — the sparse threshold and the declared exclusions —
    # through its one resolver.
    gate = replicate_gate(config)
    declared_excluded = log_declared_exclusions(gate, "single_cell_analysis")
    # The reporter-only exclusion: only the reporter view reads it.
    reporter_out = reporter_exclusions(config) if reporters else {}
    reporter_excluded = log_reporter_exclusions(reporter_out, "single_cell_analysis")
    reporter_note = ""
    if reporters and not _reporter_view_positions(source_dir, config, test=test):
        # Every position this run reads is declared out: a named skip, never a
        # missing output ([INV-11]: verify asks the same question).
        reporter_note = (
            "no reporter view: every position read is in "
            "acquisition.reporter_excluded_positions"
        )
        logger.warning("single_cell_analysis: %s", reporter_note)
    #: {split: position × channel left out of every pooled statistic} and why the
    #: gate could not run where it could not.
    sparse_excluded: dict[str, list[str]] = {}
    sparse_notes: dict[str, str] = {}
    #: {split: position x channel left out ONLY because its prototroph /
    #: auxotroph partner is below the gate}.
    coupled_excluded: dict[str, list[str]] = {}
    run_inputs = _run_inputs(
        config, source_dir, settings, selection, axis, cm_map, gate, test=test
    )
    identity, color_map = run_inputs.identity, run_inputs.palette
    redo_all = test or force_recompute(config)
    splits_reused: list[str] = []
    #: The positions whose lineage tables gave single-cell rows in any split.
    positions_with_data: set[int] = set()
    #: {split: positions whose lineage tables could not be read}.
    failed_by_split: dict[str, list[int]] = {}
    failed_words: list[str] = []
    for split_token in split_order:
        split_label = split_label_or_none(split_token)
        # The split as a line names it ("the unsplit run" on an unsplit
        # experiment, never split 'root'); the details keep the "root" key.
        split_text = split_log_phrase(split_token)
        split_where = f"Single-cell analysis, {split_text}"
        _emit(progress_callback, f"── {split_text} ──")
        split_key = split_label or "root"
        # Decided before any work, from what the split would be computed from now
        # ([INV-21]).
        job = _split_job(config, run_inputs, sc_dir, split_token)
        decision = _split_decision(job, force=redo_all)
        log_resume_decision(f"single-cell analysis, {split_text}", decision)
        out, sparse = job.output_dir, job.sparse
        data: dict[str, pd.DataFrame] = {}
        read_failures: list[int] = []
        with_data: set[int] = set()
        record: Mapping[str, Any] = {}
        if decision.complete:
            # What its tables gave, from the record they left; the rest of the
            # report below is worked out the same way as for a split that ran.
            record = read_job_manifest(out) or {}
            with_data.update(int(p) for p in record.get(_WITH_DATA, ()))
            splits_reused.append(split_key)
        else:
            data, read_failures = _load_single_cell_data(
                source_dir,
                cm_map,
                channels,
                pixel_size_um,
                dt_h,
                config,
                progress_callback,
                max_positions=max_positions,
                split_token=split_token,
                frame_minutes=frame_minutes,
                reporters=reporters,
                long_cell_threshold_um=long_cell_threshold_um,
                interface_cuts=run_inputs.interface_cuts,
            )
            if read_failures:
                # Missing from this split's tables, never "no data".
                failed_by_split[split_key] = read_failures
                failed_words.append(
                    f"{split_text}: {display_position_list(config, read_failures)}"
                )
                logger.error(
                    "%s: %d position(s) could not be read: %s. They are missing "
                    "from this split's tables.",
                    split_where,
                    len(read_failures),
                    display_position_list(config, read_failures),
                )
            for df in data.values():
                if "position" in df.columns:
                    with_data.update(
                        int(p) for p in position_numbers(df["position"]).dropna()
                    )
        positions_with_data |= with_data
        if not decision.complete and all(df.empty for df in data.values()):
            logger.info("No single-cell data for %s; skipping", split_text)
            continue
        any_data = True
        # The sparse-channel gate for this split, decided once from
        # growth_analysis's whole-chamber count. The PRODUCTION table in test
        # mode too (`analysis_dir` is never the Verifications/ tree): the inputs
        # here are the production lineage tables, and a test-mode growth_data.csv
        # covers growth_analysis's own test positions, not necessarily these.
        report_coupled(
            logger,
            split_where,
            split_key,
            sparse.verdict,
            coupled_excluded,
            sparse_notes,
        )
        if sparse.verdict.dropped:
            logger.warning(
                "%s: left %d sparse position/channel(s) out of "
                "every pooled statistic (%s): %s",
                split_where,
                len(sparse.verdict.dropped),
                sparse.verdict.reason,
                ", ".join(sparse.verdict.dropped),
            )
            sparse_excluded[split_key] = list(sparse.verdict.dropped)
        note_sparse(
            logger,
            split_where,
            split_key,
            sparse.verdict,
            sparse_notes,
        )
        if decision.complete:
            for line in record.get(_WARNINGS, ()):
                logger.warning("%s", line)
            written = [str(name) for name in record["outputs"]]
        else:
            # Every pooled statistic's group is (channel, cell type): a channel that
            # carries two cell types (a plate mixing orientations) splits.
            data = {
                key: experiment_cell_groups(df, identity) for key, df in data.items()
            }
            suffix = _SCOPE_SUFFIX + split_file_suffix(split_token)
            out.mkdir(parents=True, exist_ok=True)
            # After the "this split has data" guard above, so a failed run never wipes
            # a previous good one. The record goes first: a run killed part-way
            # leaves a split the next run redoes.
            job_manifest_path(out).unlink(missing_ok=True)
            _clear_stale_outputs(out, _OUTPUT_GLOBS)
            tr = data["tracks"]
            first_frame = (
                float(pd.to_numeric(tr["birth_frame"], errors="coerce").min())
                if not tr.empty and "birth_frame" in tr.columns
                else None
            )
            switch = _switch_window(
                config, split_token, dt_h, first_recorded_frame=first_frame
            )
            _emit(progress_callback, f"Post-switch transient: {switch.basis}")
            not_drawn: list[str] = []
            # Every view here pools positions: each figure names the declared
            # exclusions it leaves out.
            with (
                kept_warnings(logger) as warned,
                active_exclusions(gate, left_out_items(sparse, gate)),
            ):
                for gone in (
                    _levels_left_without_positions(data["tracks"], sparse.pairs)
                    if sparse.verdict.dropped
                    else ()
                ):
                    logger.warning(
                        "%s: %s has only sparse positions — no pooled row for it",
                        split_where,
                        gone,
                    )
                written = _render_single_cell_outputs(
                    data,
                    out,
                    filament_percentile,
                    intensity_analysis,
                    dt_h,
                    color_map,
                    progress_callback,
                    axis,
                    suffix,
                    long_cell_threshold_um=long_cell_threshold_um,
                    switch=switch,
                    sparse_pairs=sparse.pairs,
                    reporters=reporters,
                    frame_minutes=frame_minutes,
                    clock=_split_clock(config, split_token, _first_size_frame(data)),
                    reporter_excluded=reporter_out,
                    labels=gate.labels,
                    not_drawn=not_drawn,
                )
            scope_status = _render_interface_scopes(
                data,
                job,
                run_inputs,
                split_token,
                color_map,
                axis,
                sparse_pairs=sparse.pairs,
                gate=gate,
                left_out=left_out_items(sparse, gate),
                record=not read_failures,
                split_where=split_where,
                not_drawn=not_drawn,
            )
            key_plots += [
                str(job.scope_dirs[s] / f)
                for scopes in scope_status.values()
                for s, files in scopes.items()
                if isinstance(files, list)
                for f in files
                if f.endswith(".png")
            ]
            # What this split's reporter view owes, from its own rows:
            # a split whose every row is declared out or sparse-gated draws none.
            owed = (
                _reporter_views_owed(data, sparse.pairs, reporter_out)
                if reporters
                else None
            )
            if owed is not None:
                undrawn = [r for r in reporters if r not in owed["over_time"]]
                if undrawn:
                    logger.info(
                        "%s: no reporter time course for %s — every "
                        "row is below the sparse gate or its position's reporter "
                        "readout is declared out",
                        split_where,
                        ", ".join(undrawn),
                    )
            # The record THIS run wrote, beside what it describes: the
            # verifier could only ask whether the core files exist, which an earlier
            # run with other settings answers just as well. `owns_dir=False`: most
            # views are best-effort. No record over a position that could not be
            # read: the next run redoes the split rather than reuse tables that
            # lack it.
            if not read_failures:
                write_job_manifest(
                    out,
                    stage="single_cell_analysis",
                    job=split_token,
                    stamp_code=True,
                    outputs=[out / f for f in written],
                    inputs=job.inputs,
                    params=job.params,
                    extra={
                        "provenance": PROVENANCE_SCOPE,
                        # Not known without reading the tables; read back when the
                        # split is reused.
                        _WITH_DATA: sorted(with_data),
                        _WARNINGS: warned,
                        _NOT_DRAWN: not_drawn,
                        **({_REPORTER_VIEWS_KEY: owed} if owed is not None else {}),
                        _CIRCULARITY_VIEW_KEY: _circularity_owed(data),
                        **{
                            key: {
                                s: (True if isinstance(v, list) else v)
                                for s, v in scopes.items()
                            }
                            for key, scopes in scope_status.items()
                        },
                    },
                )
        prefix = f"{split_label}/" if split_label else ""
        all_written += [prefix + f for f in written]
        key_plots += [str(out / f) for f in written if f.endswith(".png")]
        if written:
            split_dirs.append(str(out))

    # A position asked for that gave no row in any split is named, and a
    # narrowed run says so, on every path out.
    # A position that could not be read is said as a failed read below, not
    # also as one that gave no data.
    positions_missing = report_positions_without_data(
        selection.requested(test=test, analysed=discovered[:max_positions]),
        positions_with_data | {p for ps in failed_by_split.values() for p in ps},
        callback=progress_callback,
        config=config,
    )
    selection_details = {
        **selection.record(),
        "positions_without_data": positions_missing,
        # Always present; empty when every table read.
        "failed_positions_by_split": failed_by_split,
    }
    failed_note = (
        (
            " Lineage tables that could not be read, so these positions are missing "
            "from the outputs: " + "; ".join(failed_words) + "."
        )
        if failed_words
        else ""
    )
    if not any_data:
        return StageResult(
            "single_cell_analysis",
            1,
            (
                failed_note.lstrip()
                if failed_words
                else "No single-cell data found in lineage CSVs "
                f"(looked under {tracking_root}). Run lineage first."
            )
            + selection.note()
            + stale_note,
            {"stale_split_folders": stale_folders, **selection_details},
        )
    if not all_written:
        return StageResult(
            "single_cell_analysis",
            1,
            "Lineage CSVs were read but no analysable columns were present "
            "(major_axis_length / split / trackID_mother / growth_rate_sliding_window)."
            + failed_note
            + selection.note()
            + stale_note,
            {"stale_split_folders": stale_folders, **selection_details},
        )

    verification = verify_single_cell_analysis_outputs(config, test=test)
    n_splits = len(split_dirs)
    msg = (
        f"Single-cell analysis complete: {len(all_written)} file(s)"
        + (f" across {n_splits} split(s)" if n_splits > 1 else "")
        + f" in {sc_dir}."
    )
    if splits_reused:
        msg += (
            f" {len(splits_reused)} of {len(split_order)} split(s) unchanged since "
            "the last run, outputs kept."
        )
    msg += failed_note + selection.note()
    if positions_missing:
        msg += (
            f" {len(positions_missing)} position(s) produced no data: "
            + display_position_list(config, positions_missing)
            + "."
        )
    if declared_excluded:
        msg += (
            " Left out of every pooled statistic (declared): "
            + "; ".join(f"{p} ({r})" for p, r in declared_excluded.items())
            + "."
        )
    if reporter_excluded:
        msg += (
            " Reporter readout left out of every pooled reporter statistic (declared): "
            + "; ".join(f"{p} ({r})" for p, r in reporter_excluded.items())
            + "."
        )
    if sparse_excluded:
        msg += (
            " Left out of every pooled statistic (sparse): "
            + ", ".join(name for names in sparse_excluded.values() for name in names)
            + "."
        )
    if coupled_excluded:
        msg += (
            " Left out of the per-level statistics (partner below the gate): "
            + ", ".join(name for names in coupled_excluded.values() for name in names)
            + "."
        )
    msg += stale_note
    _emit(progress_callback, msg)

    return StageResult(
        "single_cell_analysis",
        # A position whose table could not be read is missing from the pooled
        # views: the run says so and fails.
        1 if failed_by_split else 0,
        msg,
        {
            "out_dir": str(sc_dir),
            "filament_percentile": filament_percentile,
            "long_cell_threshold_um": long_cell_threshold_um,
            "intensity_analysis": intensity_analysis,
            # Only under fluorescence_is_expression: the readout is then the
            # reporters', every background, no bleed-through correction.
            **(
                {
                    "reporter_channels": list(reporters),
                    "bleed_through_correction": "none",
                }
                if reporters
                else {}
            ),
            "pixel_size_um": pixel_size_um,
            "min_cells_per_frame": gate.min_cells,  # gate-record-exempt: details, not a record
            "sparse_excluded": sparse_excluded,
            # What the partner's count left out: always present, so a
            # report from before the coupled gate is recognisable by its absence.
            "coupled_excluded": coupled_excluded,
            # The user's declared exclusions, with their reasons.
            "declared_excluded": declared_excluded,
            # Reporter readouts declared out of the reporter statistics only;
            # their growth and every other view keep them.
            "reporter_excluded": reporter_excluded,
            **({"reporter_view_note": reporter_note} if reporter_note else {}),
            "sparse_gate_notes": sparse_notes,
            # Tracking folders of undeclared splits, and the pre-split root once
            # splits are declared: named, not analysed.
            "stale_split_folders": stale_folders,
            # The positions read, when positions.selected narrowed the run, and
            # those asked for that gave no row.
            **selection_details,
            # The splits whose outputs were current and kept.
            "splits_reused": splits_reused,
            "outputs_changed": len(splits_reused) < len(split_dirs),
            "outputs": all_written,
            "verification": verification,
            "key_plots": key_plots,
            "notify_params": [
                ["filament_pct", str(filament_percentile)],
                ["files", str(len(all_written))],
                ["splits", str(n_splits)],
            ],
            "notify_paths": [["Single-cell", str(sc_dir)]],
        },
    )


def _measurement_params(
    config: Mapping[str, Any], *, quiet: bool = False
) -> dict[str, Any]:
    """Every config setting the analysis reads, resolved — what ``run()`` uses and
    what each split's ``_job.json`` records, so ``verify_*`` checks the values
    that ran. The division-validation thresholds are module
    constants (`_helpers/divisions.py`), part of the code, not of the record;
    the two small-daughter cuts are the exception: they decide
    columns of the tables, so a record without them reads stale.
    ``quiet`` is the verifier's: the run printed the gate's notes on the declared
    exclusions, so the check does not repeat them.
    """
    sc_cfg = _section(config, "single_cell_analysis")
    _pct = sc_cfg.get("filament_percentile")
    _lc = sc_cfg.get("long_cell_threshold_um")
    params: dict[str, Any] = {
        "filament_percentile": float(
            _pct if _pct is not None else _DEFAULTS["filament_percentile"]
        ),
        "long_cell_threshold_um": float(
            _lc if _lc is not None else _DEFAULTS["long_cell_threshold_um"]
        ),
        # A quoted "false" raises, naming the key, where `bool()` read it as on;
        # the record keeps a plain bool under the same key.
        "intensity_analysis": config_switch(
            config,
            "single_cell_analysis.intensity_analysis",
            default=bool(_DEFAULTS["intensity_analysis"]),
        ),
        "time_between_images_min": frame_interval_min(config),
        "pixel_size_um": float(_resolve_pixel_size_um(config)),
        **replicate_gate_record(replicate_gate(config, quiet=quiet)),
        # What decides the small-daughter counts: a record from before
        # them reads stale, since its tables lack the columns.
        "small_daughter_max_share": SMALL_DAUGHTER_MAX_SHARE,
        "large_daughter_min_share": LARGE_DAUGHTER_MIN_SHARE,
        # The name of a column of the size-homeostasis summary: a record
        # from before the rename reads stale, since its table holds the old name.
        "homeostasis_completion_column": HOMEOSTASIS_COMPLETION_COLUMN,
        # How the generation time was estimated: a record from the
        # median over recorded divisions reads stale, for run and verify alike.
        "generation_time_method": GENERATION_TIME_METHOD,
        # The positions read, only when positions.selected leaves a tracked one
        # out: a record from another selection reads stale, and an
        # all-positions selection moves no existing record.
        **position_selection_record(config),
    }
    # Recorded ONLY when the mode is on, so an off-mode params_sha256 and every
    # existing _job.json stay valid. The reporters are the readout in
    # that mode whatever `intensity_analysis` says.
    reporters = reporter_channels(config)
    # Read (and refused when unreadable) whatever the mode; recorded only when
    # there are reporters AND an entry, so no existing record moves.
    reporter_out = reporter_exclusion_details(reporter_exclusions(config))
    if reporters:
        params["reporter_channels"] = reporters
        if reporter_out:
            params["reporter_excluded"] = reporter_out
    return params


class _RunInputs(NamedTuple):
    """What one run analyses, resolved once for every split: for `run`, its
    preview and the verifier alike ([INV-11])."""

    entries: list[tuple[int, Path]]
    channels: tuple[str, ...]
    settings: Mapping[str, Any]
    axis: GroupAxis | None
    levels: Mapping[int, Any]
    identity: Mapping[str, Any] | None
    palette: dict[str, str]
    gate: ReplicateGate
    clock: Mapping[str, Any]
    analysis_dir: Path
    #: The interface scopes growth_analysis wrote (its record, never the config),
    #: as ``(scope, distance µm, channel kept whole)``.
    interface: tuple[tuple[str, float, str | Mapping[int, str] | None], ...] = ()
    #: ``{distance µm: partner-fraction cut}`` for those scopes.
    interface_cuts: Mapping[float, float] = {}


class _SplitJob(NamedTuple):
    """One split: its directory, what its ``_job.json`` must match, and what the
    gate says of it."""

    output_dir: Path
    inputs: list[Path]
    params: dict[str, Any]
    sparse: SparseChannelPairs
    #: False when no analysed position holds a rate table for the split.
    has_tables: bool
    #: Each interface scope's split directory, where its circularity and length go.
    scope_dirs: Mapping[str, Path] = {}


def _run_inputs(
    config: Mapping[str, Any],
    source_dir: Path,
    settings: Mapping[str, Any],
    selection: PositionSelection,
    axis: GroupAxis | None,
    levels: Mapping[int, Any],
    gate: ReplicateGate,
    *,
    test: bool,
) -> _RunInputs:
    analysis_dir = source_dir / ANALYSIS_DIR_NAME
    identity, _source = member_cell_identity(source_dir, dict(config), analysis_dir)
    # Lineages cross the interface, so every view of a track
    # stays whole chamber. Circularity and cell length are per cell-frame, so each
    # interface scope growth_analysis wrote gets them too.
    # The REAL tree's record in test mode too: the inputs are the real lineage
    # tables.
    interface = tuple(
        (scope, interface_distance(scope), unselected_by_position(analysis_dir, scope))
        for scope in scopes_available(analysis_dir)
        if is_interface_scope(scope)
    )
    cuts = interface_thresholds(config, sorted({d for _s, d, _u in interface}))
    return _RunInputs(
        entries=selection.entries[: _TEST_MAX_POSITIONS if test else None],
        channels=tuple(growth_channels(config)),
        settings=settings,
        axis=axis,
        levels=levels,
        identity=identity,
        palette=channel_color_map(
            resolve_expt_config(config, source_dir, "single_cell_analysis")
        ),
        gate=gate,
        # The cell-number rate's size slope, the expression time courses and
        # d(total)/dt are timed on each position's recorded minutes, so a re-timed
        # export reads stale; an identical rewrite of ``Tiff/_frame_times.json``
        # does not. The lineage trees use the nominal interval.
        clock=clock_record(source_dir, config, selection.numbers),
        analysis_dir=analysis_dir,
        interface=interface,
        interface_cuts=cuts,
    )


def _scope_split_dir(sc_dir: Path, scope: str, split_token: str) -> Path:
    """An interface scope's split directory beside the whole chamber's:
    ``<analysis root>/<scope>/single_cell/[<split>/]``, the root being whatever
    ``sc_dir`` (``<root>/whole_chamber/single_cell``) sits in, the real tree or
    ``Verifications/``."""
    root = sc_dir.parent.parent
    return split_output_dir(
        analysis_output_dir(root, scope, SINGLE_CELL_DIR_NAME), split_token
    )


def _interface_params(run_inputs: _RunInputs) -> dict[str, Any]:
    """What the interface views resolve to, for the split record (under the key the
    first of them, circularity, gave it): the scopes, each distance's cut and each
    position's channel kept whole."""
    if not run_inputs.interface:
        return {}
    numbers = [pos for pos, _ in run_inputs.entries]
    return {
        "interface_circularity": {
            "scopes": [s for s, _d, _u in run_inputs.interface],
            "cuts": {f"{d:g}": c for d, c in sorted(run_inputs.interface_cuts.items())},
            "kept_whole": {
                s: {str(pos): resolve_unselected(u, pos) for pos in numbers}
                for s, _d, u in run_inputs.interface
            },
        }
    }


def _split_job(
    config: Mapping[str, Any],
    run_inputs: _RunInputs,
    sc_dir: Path,
    split_token: str,
) -> _SplitJob:
    """One split's gate verdict and the record its outputs must match: the files
    it reads, and what its positions, levels, looks, chambers, medium switch and
    gate RESOLVE to.

    The resolved values, never the files they come from: the sample sheet, the
    config and ``growth_data.csv`` describe every split, and a change to another
    split's must not redo this one.
    """
    settings, axis, gate = run_inputs.settings, run_inputs.axis, run_inputs.gate
    entries, channels = run_inputs.entries, run_inputs.channels
    sparse = sparse_channel_pairs(run_inputs.analysis_dir, split_token, gate)
    handles = split_rate_tables(entries, channels, split_token)
    # Without its own range the split's origin is its first recorded frame, in the
    # tables fingerprinted above; which switch precedes it is then any of them.
    switch = _switch_window(
        config, split_token, float(settings["time_between_images_min"]) / 60.0
    )
    clock = _split_clock(config, split_token, None)
    params = {
        **settings,
        "output_definition": _OUTPUT_DEFINITION,
        **_interface_params(run_inputs),
        CLOCK_PARAM: dict(run_inputs.clock),
        **split_view_params(
            config,
            entries=entries,
            channels=channels,
            handles=handles,
            sparse=sparse,
            gate=gate,
            axis=axis,
            levels=run_inputs.levels,
            identity=run_inputs.identity,
            palette=run_inputs.palette,
            more_groups=settings.get("reporter_channels", ()),
            more_named=reporter_exclusions(config),
        ),
        "medium_switch": {
            "transient": [switch.switch_frame, switch.end_frame, switch.basis],
            "split_start": clock.start_frame,
            "before_split": clock.switch_frame,
            "all": None
            if clock.start_frame is not None
            else _condition_switch_frames(config),
        },
    }
    return _SplitJob(
        split_output_dir(sc_dir, split_token),
        # The rate tables and, for the division validation, the mask stack beside
        # each with the track stack its frame numbers come from.
        [
            # With an interface scope, each table's proximity table too: it
            # decides which cell-frames are at the interface.
            *split_input_files(
                entries,
                channels,
                split_token,
                masks=True,
                proximity=bool(run_inputs.interface),
            ),
            *(lin.tracks_h5 for lin in handles.values()),
        ],
        params,
        sparse,
        bool(handles),
        {
            s: _scope_split_dir(sc_dir, s, split_token)
            for s, _d, _u in run_inputs.interface
        },
    )


def _split_decision(job: _SplitJob, *, force: bool) -> ResumeDecision:
    """May this split be skipped? The one decision `run` and `preview_resume`
    take; the verifier asks the same of the record. A split some view of which
    raised is redone even so: the failure may have been the machine's."""
    decision = split_record_decision(
        job.output_dir,
        job.inputs,
        job.params,
        force=force,
        unmade_key=_NOT_DRAWN,
        unmade_phrase="not drawn last time",
    )
    if not decision.complete or not job.scope_dirs:
        return decision
    reason = _scope_records_reason(job)
    return ResumeDecision(False, reason) if reason else decision


def _scopes_owed(
    record: Mapping[str, Any] | None,
) -> tuple[dict[str, list[_RidgeMetric]], list[str]]:
    """``({interface scope: the measurements it was written with}, [what the
    record predates])``, from one split's record."""
    owed: dict[str, list[_RidgeMetric]] = {}
    predates: list[str] = []
    for metric in _INTERFACE_METRICS:
        scopes = (record or {}).get(metric.scopes_key)
        if not isinstance(scopes, Mapping):
            predates.append(f"its record predates the interface {metric.noun}")
            continue
        for scope, done in scopes.items():
            owed.setdefault(str(scope), []).extend([metric] if done is True else [])
    return owed, predates


def _scope_records_reason(job: _SplitJob) -> str | None:
    """Why the interface files a split's record says it wrote are not on disk as
    written, or None: each owed scope directory must hold its own
    record, written with this split's settings, and every file it names."""
    owed, predates = _scopes_owed(read_job_manifest(job.output_dir))
    if predates:
        return predates[0]
    for scope, out in job.scope_dirs.items():
        if scope not in owed:
            return f"{scope}: not in its record"
        if not owed[scope]:
            continue
        reason = manifest_contradicts_disk(
            out,
            params=job.params,
            require_params=True,
            require_manifest=True,
        )
        if reason:
            return f"{scope}: {reason}"
    return None


def preview_resume(config: Mapping[str, Any], *, test: bool = False) -> ResumePreview:
    """How many splits a re-run would KEEP, and how many it would redo, for
    ``friendchip plan``: the decision `run` takes on each split. A
    split with no rate table yet is counted as unknown.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`).
        test: Preview the test-mode run, which never resumes: the answer is a note that
            every split is recomputed, not a count.
    """
    stage = "single_cell_analysis"
    if test or force_recompute(config):
        return ResumePreview(
            stage, note="test/force runs recompute by construction, never resuming"
        )
    try:
        src_str = source_directory(config)
        if not src_str:
            return ResumePreview(stage, note="source_directory not set in config")
        source_dir = Path(src_str)
        settings = _measurement_params(config, quiet=True)
        tracking_root = _resolve_tracking_root(source_dir)
        if tracking_root is None:
            return ResumePreview(stage, note="no tracking output to analyse yet")
        selection = analysis_positions(config, tracking_root)
        split_order, _stale = _split_order(config, tracking_root)
        channels = growth_channels(config)
        reporters = tuple(settings.get("reporter_channels", ()))
        refusal = (
            selection.refusal(tracking_root)
            or (
                reporter_table_refusal(
                    [d for _, d in selection.entries],
                    channels,
                    split_order,
                    reporters,
                )
                if reporters
                else None
            )
            or _cell_props_refusal(config, selection.entries, channels, split_order)
        )
        if refusal:
            return ResumePreview(stage, note=refusal)
        axis, levels = group_map_or_pooled(source_dir, dict(config), selection.numbers)
        coverage = level_coverage(selection.numbers, levels)
        if coverage.status == "partial":
            return ResumePreview(stage, note=coverage_message(coverage, axis))
        run_inputs = _run_inputs(
            config,
            source_dir,
            settings,
            selection,
            axis,
            levels,
            replicate_gate(config, quiet=True),
            test=False,
        )
        sc_dir = analysis_output_dir(
            run_inputs.analysis_dir, WHOLE_CHAMBER, SINGLE_CELL_DIR_NAME
        )
        jobs = {
            token: _split_job(config, run_inputs, sc_dir, token)
            for token in split_order
        }
    except Exception as exc:  # noqa: BLE001 - besteffort: plan must not raise
        return ResumePreview(stage, note=f"cannot be previewed: {exc}")
    decisions = [
        (split_log_phrase(token), _split_decision(job, force=force_recompute(config)))
        for token, job in jobs.items()
        if job.has_tables
    ]
    return splits_preview(stage, decisions, unknown=len(jobs) - len(decisions))


def _reporter_view_positions(
    source_dir: Path, config: Mapping[str, Any], *, test: bool
) -> list[int]:
    """The positions the reporter view can pool: those this run reads (the
    selection's, `analysis_positions`; the first `_TEST_MAX_POSITIONS`
    under ``test``) minus the reporter-only exclusions. Empty means the
    view has nothing to draw, which run() names and verify does not expect
    ([INV-11]: one answer for both)."""
    tracking_root = _resolve_tracking_root(source_dir)
    if tracking_root is None:
        return []
    read = analysis_positions(config, tracking_root).numbers
    read = read[: _TEST_MAX_POSITIONS if test else None]
    out = reporter_exclusions(config)
    return [int(p) for p in read if int(p) not in out]


def _recorded_reporter_views(
    record: Mapping[str, Any] | None, reporters: Sequence[str]
) -> dict[str, Any]:
    """The reporter files one split directory owes, for verify: what its record
    says the split's rows owed (`_reporter_views_owed`), held to
    the ``reporters`` verify expects; a record from before that key, or none,
    owes every one of them, the run-wide rule it was written under."""
    every = {
        "over_time": list(reporters),
        "total_over_time": list(reporters),
        "positions_table": bool(reporters),
    }
    views = (record or {}).get(_REPORTER_VIEWS_KEY)
    if not reporters or not isinstance(views, Mapping):
        return every
    return {
        "over_time": [r for r in reporters if r in (views.get("over_time") or ())],
        "total_over_time": [
            r for r in reporters if r in (views.get("total_over_time") or ())
        ],
        "positions_table": bool(views.get("positions_table")),
    }


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------


def _filament_baseline_recorded(shape_summary: Path) -> bool:
    """Did the run that wrote this shape summary find a filament baseline?

    True when at least one row carries a finite ``filament_threshold_um`` — the
    same condition under which ``_plot_filamentation`` draws the fraction figure.
    A summary without the column (from before the zero-fraction fix, none left
    after the corpus rerun) records no
    baseline.
    """
    if not shape_summary.is_file():
        return False
    try:
        df = pd.read_csv(shape_summary)
    except (OSError, ValueError, pd.errors.ParserError):
        return True  # unreadable here is the caller's problem, not a gate
    if "filament_threshold_um" not in df.columns:
        return False
    return bool(
        pd.to_numeric(df["filament_threshold_um"], errors="coerce").notna().any()
    )


def verify_single_cell_analysis_outputs(
    config: Mapping[str, Any],
    *,
    test: bool = False,
) -> dict[str, Any]:
    """Check the single-cell output directory and its guaranteed core files.

    [INV-11] The runner's outputs are a fixed aggregate set (not per-position);
    the per-view files are best-effort, but the shape views are produced whenever
    the lineage CSVs carry ``major_axis_length`` — which any current-pipeline run
    does — so the shape summary + its two plots are the verifiable core.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`); the
            grouping factor, the reporter channels and the `single_cell_analysis`
            settings decide the files checked.
        test: Check what a `test=True` run writes (under
            `Growth_rates_analysis/Verifications/whole_chamber/single_cell/`) instead of
            the full run's outputs ([INV-11]).
    """
    src_str = source_directory(config)
    if not src_str:
        return {"ok": False, "error": "source_directory not set"}
    source_dir = Path(src_str)
    analysis_dir = source_dir / ANALYSIS_DIR_NAME
    if test:
        analysis_dir = analysis_dir / VERIFICATIONS_DIR_NAME
    out_dir = analysis_output_dir(analysis_dir, WHOLE_CHAMBER, SINGLE_CELL_DIR_NAME)
    # What run() would refuse is not verified on an earlier run's.
    try:
        frame_interval_min(config)
    except ValueError as exc:
        return {"ok": False, "error": str(exc), "found": [], "missing": []}
    tracking_root = _resolve_tracking_root(source_dir)
    if tracking_root is not None:
        try:
            order, _stale = _split_order(config, tracking_root)
        except ValueError as exc:
            return {"ok": False, "error": str(exc), "found": [], "missing": []}
        limit = _TEST_MAX_POSITIONS if test else None
        refusal = _cell_props_refusal(
            config,
            analysis_positions(config, tracking_root).entries[:limit],
            growth_channels(config),
            order,
        )
        if refusal:
            return {"ok": False, "error": refusal, "found": [], "missing": []}

    if not out_dir.is_dir():
        return {"ok": False, "missing": [str(out_dir)], "found": []}

    # Same axis run() named its files after ([INV-11]) — through the same door,
    # so a pooled run's `_vs_pooled` figure is what is looked for, not `_vs_cm`
    # (the empty axis `group_axis` returns for a pooled run slugs to `cm`).
    try:
        axis, _ = group_map_or_pooled(source_dir, dict(config), ())
    except (GroupingUnavailable, ValueError, OSError):
        axis = group_axis(source_dir, dict(config))

    # [INV-11] mirrors run: these are per-level views and are drawn on ANY axis,
    # so they are required unconditionally. (They were briefly gated here while
    # `_ci_line` skipped a categorical axis and produced blank figures — the fix
    # was to draw them, not to stop expecting them.) The filamentation figure is
    # the one that genuinely does not always exist; see below.
    core = [
        "singlecell_shape_summary.csv",
        f"singlecell_length_vs_{axis_slug(axis)}.png",
        # The size time course: from the same column as the shape
        # views, so drawn whenever they are.
        "singlecell_size_over_time_positions.csv",
        "singlecell_size_over_time.csv",
        "singlecell_size_over_time.png",
    ]
    # Split-aware ([INV-11] mirrors run): core files live flat (unsplit) or in one
    # per-split subfolder each. run() only creates a subfolder for a split that had
    # data, so every existing subfolder must carry the core.
    try:
        reporter_view = bool(_reporter_view_positions(source_dir, config, test=test))
    except DeclaredExclusionError:  # run() refused it; the record check says so
        reporter_view = True
    split_subdirs = sorted(d for d in out_dir.iterdir() if d.is_dir())
    # Not an earlier run's output for a split the config no longer declares (or
    # the pre-split flat one): run() left those folders alone.
    left_out: set[Path] = set()
    #: Each output directory's split, as run() named it from the token.
    split_of: dict[Path, str] = {}
    tracking_root = _resolve_tracking_root(source_dir)
    if tracking_root is not None:
        try:
            order, stale_folders = _split_order(config, tracking_root)
        except ValueError as exc:
            return {"ok": False, "error": str(exc), "found": [], "missing": []}
        left_out = stale_split_output_dirs(out_dir, order, stale_folders)
        split_subdirs = [d for d in split_subdirs if d not in left_out]
        split_of = {split_output_dir(out_dir, t): t for t in order}
    search_dirs = split_subdirs or ([] if out_dir in left_out else [out_dir])
    # Each split's record is the one run() would write now, from the same builder
    # its resume decision reads ([INV-11]). With no Tracking tree
    # there is nothing to build it from: the record is then held to its files.
    run_inputs: _RunInputs | None = None
    refused = ""
    if tracking_root is not None:
        try:
            selection = analysis_positions(config, tracking_root)
            run_axis, levels = group_map_or_pooled(
                source_dir, dict(config), selection.numbers
            )
            run_inputs = _run_inputs(
                config,
                source_dir,
                _measurement_params(config, quiet=True),
                selection,
                run_axis,
                levels,
                replicate_gate(config, quiet=True),
                test=test,
            )
        except (
            GroupingUnavailable,
            ValueError,
            OSError,
        ) as exc:  # run() refused it too
            refused = str(exc)
    found: list[str] = []
    missing: list[str] = []
    stale: list[str] = []
    reporters = reporter_channels(config) if reporter_view else []
    for sd in search_dirs:
        record = read_job_manifest(sd)
        owed = _recorded_reporter_views(record, reporters)
        # [INV-11] mirror the FILENAME too: inside a split subfolder run() writes
        # `<name>_<split>.ext`. `sd.name` IS the sanitised split token, because
        # `split_output_dir` created it from exactly that.
        v_suffix = _SCOPE_SUFFIX + ("" if sd == out_dir else split_file_suffix(sd.name))
        # The filamentation figure is only drawn where a control baseline exists
        # — on a categorical axis, or an axis without a level 0, there is nothing to
        # threshold against. Rather than re-deriving that from the config, read it off
        # the record run() wrote beside the figure: the shape summary carries the
        # threshold it used. An artifact-validated expectation, not a second guess at
        # the data.
        names = [
            *core,
            # [INV-11] mirrors run: each reporter's time course is drawn whenever
            # it was measured; empty unless the mode is on, or when
            # every position read is a reporter-only exclusion. The
            # total view is written beside it from the same tables, so a run
            # from before that view reads incomplete.
            # Per split, what run() recorded the split owes.
            *(
                f"singlecell_expression_{name}_{view}.{ext}"
                for view in ("over_time", "total_over_time")
                for name in owed[view]
                for ext in ("png", "csv")
            ),
            # ...and beside them, one each per split, the pooled summary and
            # the per-position table. With every position read
            # declared out neither is written (user 2026-11-30);
            # with some, the per-position table keeps their rows, flagged.
            *(("singlecell_expression_summary.csv",) if owed["over_time"] else ()),
            *(
                ("singlecell_expression_positions.csv",)
                if owed["positions_table"]
                else ()
            ),
            # The outline views, where the split's tables carried a perimeter,
            # as run() recorded.
            *(
                _CIRCULARITY.files
                if (record or {}).get(_CIRCULARITY_VIEW_KEY) is True
                else ()
            ),
            *(
                [f"singlecell_filament_fraction_vs_{axis_slug(axis)}.png"]
                if _filament_baseline_recorded(
                    sd / f"singlecell_shape_summary{v_suffix}.csv"
                )
                else []
            ),
        ]
        for name in names:
            stem, _, ext = name.rpartition(".")
            p = sd / f"{stem}{v_suffix}.{ext}"
            if p.exists() and p.stat().st_size > 0:
                found.append(str(p.relative_to(source_dir)))
            else:
                missing.append(str(p.relative_to(source_dir)))
        token = split_of.get(sd, ROOT_SPLIT_TOKEN if sd == out_dir else sd.name)
        # Written by THIS run, from what it would read now. No record,
        # or one from before it said as much, reads stale until the stage re-runs.
        job = (
            _split_job(config, run_inputs, out_dir, token)
            if run_inputs is not None
            else None
        )
        reason = refused or manifest_contradicts_disk(
            sd,
            owns_dir=False,
            params=job.params if job is not None else None,
            inputs=job.inputs if job is not None else None,
            check_inputs=job is not None,
            require_params=True,
            require_manifest=True,
        )
        if reason:
            stale.append(f"{split_log_phrase(token, capital=True)}: {reason}")
        # Each interface scope's files, where the split's record says they were
        # written; its own record held to its files.
        owed_scopes, predates = _scopes_owed(record)
        for scope, metrics in owed_scopes.items():
            if not metrics:
                continue
            scope_dir = _scope_split_dir(out_dir, scope, token)
            scope_suffix = scope_file_suffix(scope) + (
                "" if sd == out_dir else split_file_suffix(sd.name)
            )
            for name in (f for metric in metrics for f in metric.files):
                stem, _, ext = name.rpartition(".")
                p = scope_dir / f"{stem}{scope_suffix}.{ext}"
                if p.exists() and p.stat().st_size > 0:
                    found.append(str(p.relative_to(source_dir)))
                else:
                    missing.append(str(p.relative_to(source_dir)))
            scope_reason = manifest_contradicts_disk(
                scope_dir,
                params=job.params if job is not None else None,
                require_params=job is not None,
                require_manifest=True,
            )
            if scope_reason:
                stale.append(
                    f"{split_log_phrase(token, capital=True)}, {scope}: {scope_reason}"
                )
        if job is not None and job.scope_dirs:
            stale += [
                f"{split_log_phrase(token, capital=True)}: {why}" for why in predates
            ]
    return {
        "ok": bool(found) and not missing and not stale,
        "found": found,
        "missing": missing,
        "stale": stale,
    }
