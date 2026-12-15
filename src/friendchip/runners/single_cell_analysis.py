"""Single-cell analysis runner (Phase 4 of the data-science expansion).

Reads the per-cell lineage table produced by the lineage stage and turns the
already-measured-but-unused per-cell columns (``major_axis_length``, ``split``,
``trackID_mother``, ``first/last_frame``, ``intensity_mean``, signed
``growth_rate_sliding_window``) into dose-response single-cell views. No earlier
stage consumes these columns — the aggregated ``growth_data.csv`` keeps only
per-position means (signed and positive-only).

Reads (position-parallel, both channels):
  <source_dir>/Tracking/PosNN/<ch>/[split/]lineage/track_output_strack_updated.csv
  <source_dir>/Tracking/PosNN/<ch>/[split/]lineage/segmentations_strack.h5   (division validation)
  <source_dir>/Growth_rates_analysis/whole_chamber/growth_data.csv   (the sparse gate's counts)
  the sample sheet (the grouping axis, via ``group_map_or_pooled``; ``cm_concentrations.csv``
  is never read)

Writes to <source_dir>/Growth_rates_analysis/whole_chamber/single_cell/[<split>/], every name
ending ``_whole_chamber[_<split>]`` before its extension:
  singlecell_shape_summary.csv               — per (channel, Cm): n / median+mean length µm / filament fraction
                                               + filament_basis (what the threshold was measured against, or why
                                               the fraction is NaN — a categorical axis has no untreated control)
  singlecell_length_vs_<axis>.png            — median cell length vs the axis (mean ± 95% CI across positions)
  singlecell_filament_fraction_vs_<axis>.png — filamented-cell fraction vs the axis
  singlecell_size_over_time_positions.csv    — per (channel, position, frame): n_cells + mean / median / q25 / q75 / p95
                                               length (µm) and area (µm²), median width (µm), long-cell fraction, every
                                               cell-frame of the table AS READ (all jump-gate segments, unlike the shape
                                               summary), hours since the split start and since the last medium switch,
                                               every position with the gate's flags; what the warehouse ingests
  singlecell_size_over_time.csv              — per (channel, level, frame): mean + 95% CI across positions of each
                                               position's median / p95 length, long-cell fraction, median / p95 area and
                                               median width, gated positions left out
  singlecell_size_over_time.png              — that table: two rows per channel (length; area and width), a curve per level
  singlecell_division_summary.csv            — per (channel, Cm): split- and interdivision-based division rate, generation time
                                               (n_divisions/rate_split are NaN, not 0, where the lineage CSV carried no
                                               `split` column and no division could be observed), RAW and VALIDATED
                                               division counts side by side, the keep fraction, and
                                               division_metrics_status/_reason: the division rates are blank where refused
  singlecell_division_validation.csv         — per (channel, Cm, position): every division count, raw and validated rates
                                               and growth per division, with the (channel, Cm) status — the refusal's evidence
  singlecell_division_rate_vs_<axis>.png     — both division-rate estimates overlaid (the interdivision line on a
                                               numeric axis only); in balanced growth rate_split ≈ ln2 × rate_interdiv
  singlecell_generation_time_vs_<axis>.png   — median generation time vs the axis
  singlecell_decoupling_summary.csv          — elongation rate, division rate, elongation÷division ratio per (channel, Cm)
  singlecell_elongation_division_decoupling.png
  singlecell_cycle_validation.csv            — per (channel, level): recorded vs VALIDATED full cycles, births and
                                               mother→daughter pairs, their keep fractions, the cycles born in the
                                               post-switch transient, the one-frame "cycles" excluded as tracking
                                               artefacts, and the division validation's status/reason
  singlecell_heritability_summary.csv        — per channel: n_pairs, pearson_r, spearman_r (+ p-values), on validated
                                               cycles only, with n_pairs_recorded / pair_keep_fraction / levels_refused /
                                               status / status_reason
  singlecell_heritability_<channel>.png      — mother→daughter per-track growth scatter
  singlecell_heritability_mixed_effects_summary.csv  — per channel: heritability slope (+95% CI/p), position-intercept var (review §1.4)
  singlecell_heritability_mixed_effects_<channel>.png — mother→daughter scatter + mixed-model fixed-effect line + 95% CI band
  singlecell_intensity_summary.csv           — per (channel, Cm): n / median+mean intensity / intensity↔growth pearson+spearman
  singlecell_intensity_vs_<axis>.png         — median fluorescence intensity vs the axis (mean ± 95% CI)
  singlecell_intensity_vs_growth_<channel>.png  — intensity-vs-growth hexbin (cell-frame density)
  singlecell_growth_vs_length_<channel>.png  — growth-vs-length hexbin (cell-frame density; review Part 3 viz-gap 2)
  singlecell_track_qc.png                    — track-QC panel: track-length / growth-fit R² / negative-window-fraction distributions (review Part 3 viz-gap 4)
  singlecell_track_qc_summary.csv            — per channel: n_tracks + median track-length / R² / negative-window fraction

Filamentation section — on an ABSOLUTE threshold, ``long_cell_threshold_um``
(default 4.08 µm), plus sensitivity rows at 2x/3x the 2.68 µm reference median:
  singlecell_filamentation_summary.csv       — per (channel, level, threshold): median + biomass-weighted median
                                               + p95 length, long-cell fraction of cells and of BIOMASS (pooled,
                                               and position-mean), and the merge caveat
  singlecell_filamentation_long_cell_biomass_vs_<axis>.png — long-cell biomass fraction vs the axis (mean ± 95% CI)
  singlecell_filamentation_length_distribution.png — biomass-weighted length distribution per channel, per level
  singlecell_filamentation_growth_by_length_summary.csv — per (channel, level, length bin): windows, positions,
                                               growth all-windows + positive-only, negative fraction, biomass share
  singlecell_filamentation_growth_by_length.png — per-window growth by cell-length bin, per level
  singlecell_filamentation_division_coupling_vs_<axis>.png — growth per division λ/(ln2·k_div), recorded vs
                                               validated, per channel, against the balanced-growth 1/ln2 ≈ 1.44

Phase D — physiology extensions (all best-effort, metric-independent):
  singlecell_heritability_decay_summary.csv  — D1: per (channel, generation gap k): n_pairs + ancestor→descendant growth Pearson r,
                                               plus mean depth/residence of the paired vs unpaired tracks and their
                                               difference (*_bias) — a deeper gap samples the tracks that stayed
  singlecell_heritability_decay.png          — D1: heritability (Pearson r) vs generation gap, per channel (memory decays with k)
  singlecell_growth_autocorrelation_summary.csv — D1: per (channel, lag): n_tracks + mean within-track growth autocorrelation,
                                               plus the same reported-vs-absent depth/residence context (*_bias)
  singlecell_growth_autocorrelation.png      — D1: mean within-track growth ACF vs lag (mean ± 95% CI across tracks)
  singlecell_size_homeostasis_summary.csv    — D2: per channel: n + added-vs-birth-size slope/intercept/r + adder|sizer|timer class + mean sizes
                                               + validated_cycle_share_of_observable_tracks, cycle_keep_fraction, the cycles left out
                                               as born inside the post-switch transient, levels_refused, status
  singlecell_size_homeostasis.png            — D2: added size vs birth size scatter + per-channel fit (slope ≈0 adder, ≈−1 sizer, ≈+1 timer)
  singlecell_cycle_completion.csv            — D2 (item 9): per (channel, Cm): n_total + n_full_cycle + completion_fraction_recorded,
                                               completion_fraction_validated (blank where the division validation refuses), cycle_keep_fraction,
                                               plus, over the tracks born from a validated division, n_validated_cycle /
                                               n_censored and the mean depth/residence of the completing vs censored tracks and their
                                               difference (*_bias), and n_censored_<fate> — how the censored tracks ended
                                               (divided / exited / lost inside the chamber / window_end / unknown); most
                                               are tracking losses inside the chamber, not exits
  singlecell_cycle_completion.png            — D2 (item 9): cycle-completion fraction vs Cm per channel
  singlecell_lag_time_summary.csv            — D3: per (channel, Cm): n + median/mean growth-resumption lag (h) + fraction_with_lag ((measured lag > 0 + never
                                               resumed) over all validated births with a known status),
                                               plus n_left_censored (already growing at the first estimable window, so onset is
                                               unobserved — not a lag of 0) and n_right_censored (never resumes); births
                                               from validated divisions only, with birth_keep_fraction and the division
                                               validation's status
  singlecell_lag_time_distribution.png       — D3: growth-resumption lag-time histogram per channel
  singlecell_lag_time_vs_<axis>.png          — D3: median growth-resumption lag vs the axis (mean ± 95% CI)
  NOTE: ``<axis>`` is the bound grouping factor's slug (``axis_slug``) — the literal
  ``cm`` on a Cm axis, ``antibiotic`` / ``medium`` / … otherwise. Each is a per-level
  statistic, drawn on any axis (a categorical one at evenly spaced ticks), except the
  filamented fraction, which needs a level-0 threshold on a numeric axis, and the
  division-rate figure's interdivision line, drawn on a numeric axis only.

Validated cycles: heritability (+ mixed effects), D1 decay, D2, cycle
completion and the lag read only cycles whose birth AND end divisions passed the
division validation — a daughter's birth verdict is its mother's — carry
the keep fraction beside each estimate, and refuse a (channel, level) where that
validation refuses the division metrics. D2 leaves out cycles born in the ``_SWITCH_TRANSIENT_H`` h
after a medium switch on the condition timeline (without one, every split but the
first is taken to start at a switch), and growth per division is flagged in a split
that window reaches. See the "Validated cell cycles" section below.

Filamentation, generation time and heritability are *metric-independent* (always
the signed per-window growth + raw morphology), so each is produced once. Every
view is best-effort: a channel/analysis whose required column is absent from an
older CSV is skipped with a warning, never fatal — and the *dependent* estimate is
marked unavailable rather than reported as zero. Column availability travels with
the data (``division_observable`` / ``cycle_observable`` on each track row), per
row rather than per run, so a re-processed experiment holding old CSVs at some
positions and current ones at others degrades only where it must.

THE SPARSE-CHANNEL GATE: a position × channel below
``growth_analysis.min_cells_per_frame`` tracked cells per frame (the count is the
whole chamber's ``growth_data.csv``, ``sparse_channel_pairs`` → ``drop_sparse_channels``)
is not a replicate of its level, so it leaves every per-(channel, level) POOLED
statistic: the division summary (its means over positions, the pooled k_div and the
keep fraction — which at the reference level is what every other level's refusal is
judged against), the division verdict the validated-cycle views inherit, the
validated-cycle family itself (heritability + mixed effects, D1, D2, cycle
completion, lag), the lineage-tree summary and the filamentation / shape /
autocorrelation / track-QC / intensity summaries. The cut is made once, on the loaded
data, in ``_render_single_cell_outputs``; the four PER-POSITION tables
(``singlecell_division_validation``, ``singlecell_lineage_trees``,
``singlecell_size_over_time_positions`` and, in reporter mode,
``singlecell_expression_positions``) are computed from the unfiltered rows and
keep every position, with ``sparse_excluded`` saying which left the pooled row. Named in the log, the stage message and
``details["sparse_excluded"]``. Measured on one experiment's drug-split auxotroph
at dose 0: a 2-cell chamber supplied 34 of the level's 93 validated divisions
and lifted the level keep fraction 0.058 → 0.087 (the reference for the other
levels' refusal); its lineage trees read number_log_growth 0.35 against ≤ 0.001 in
the other four chambers; ``rate_split`` and its siblings are means over positions,
so it weighed 1/5 of each.
"""
# The sparse-gate measurement above: a co-culture experiment, 2026-08-27,
# drug split, mCherry Cm 0; the 2-cell chamber was Pos02.
from __future__ import annotations

import itertools
import logging
import textwrap
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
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
from friendchip.io.scopes import WHOLE_CHAMBER, analysis_output_dir, scope_file_suffix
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
    CELL_NUMBER_METRIC,
    CHANNEL_SPLIT_EXCLUDES,
    CLOCK_PARAM,
    DEFAULT_CHAMBER_DEPTH_UM,
    DIVISION_COUNT_COLUMNS,
    DIVISION_FAIL_COLUMNS,
    DIVISION_LINEAGE_COLUMNS,
    DIVISION_MASK_FILE,
    LARGE_DAUGHTER_MIN_SHARE,
    MATURATION_NOTE,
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
    "cells", "tracks", "pairs", "intensity", "autocorr", "population",
    "tree_areas", "reporter", "size_frames", "reporter_total",
)
#: Divisions per tracked cell-hour ÷ the cell-number growth rate: both
#: estimate d ln N/dt, one by counting divisions and one without a single division
#: call (biomass rate − d ln(mean cell area)/dt, over the WHOLE lineage table). 1
#: = the division count agrees with how fast the number of cells actually grew. The
#: calibration measured validated ≈ 1 at dose 0 and 1.1-1.6 under the drug.
#: Blank where the cell-number rate is below ``_LAG_GROWTH_THRESHOLD``: a ratio
#: over a population that is not growing is noise.
DIVISION_CALIBRATION_COLUMNS: tuple[str, ...] = (
    "k_div_over_cell_number", "k_div_validated_over_cell_number",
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
    if tracks.empty or not pairs or not {"channel", "level", "position"} <= set(tracks.columns):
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
_COL_FIRST = "first_frame"
_COL_GROWTH = "growth_rate_sliding_window"
_COL_INTENSITY = "intensity_mean"
_COL_AREA = "area"
_COL_Y = "y"
# Written by growth_analysis: 0 = the segment before the first area jump, and the
# pre-split trackID the genealogy columns still name. Both are needed — the
# restoration keys on source_trackID and refuses to act without it.
_COL_SEGMENT = "segment_index"
_COL_SOURCE = "source_trackID"


# ---------------------------------------------------------------------------
# Per-position worker
# ---------------------------------------------------------------------------


def _per_track_growth(track: pd.DataFrame) -> float:
    """Mean signed per-window growth over a track's frames (NaN if none)."""
    vals = pd.to_numeric(track[_COL_GROWTH], errors="coerce").dropna()
    return float(vals.mean()) if not vals.empty else float("nan")


def _growth_window_sum(
    track: pd.DataFrame, has_growth: bool, *, counted_from: float | None = None
) -> dict[str, float]:
    """Sum and count of a track's signed per-window growth values.

    ``counted_from`` keeps only the rows at or after that frame — the cell-frames
    k_div counts (``_KDIV_SPLIT_START_FRAMES``), so growth per division divides
    like by like.
    """
    if not has_growth:
        return {"growth_window_sum": _NAN, "n_growth_windows": 0}
    rows = track
    if counted_from is not None:
        frames = pd.to_numeric(track[_COL_FRAME], errors="coerce")
        rows = track[frames >= counted_from]
    vals = pd.to_numeric(rows[_COL_GROWTH], errors="coerce").dropna()
    return {"growth_window_sum": float(vals.sum()), "n_growth_windows": int(vals.size)}


def _track_log_area_r2(track: pd.DataFrame) -> float:
    """R² of the per-track log(area)-vs-frame linear fit (growth-fit quality).

    Track-QC metric (review Part 3 viz-gap 4): a measure of how clean the
    exponential-growth assumption is for each track. R² = (Pearson r between
    frame and log area)². NaN when <3 valid positive-area frames or no variance.
    """
    sub = track[[_COL_FRAME, _COL_AREA]].copy()
    sub[_COL_FRAME] = pd.to_numeric(sub[_COL_FRAME], errors="coerce")
    sub[_COL_AREA] = pd.to_numeric(sub[_COL_AREA], errors="coerce")
    sub = sub.dropna()
    sub = sub[sub[_COL_AREA] > 0]
    if len(sub) < 3:
        return float("nan")
    frames = sub[_COL_FRAME].to_numpy(dtype=float)
    log_area = np.log(sub[_COL_AREA].to_numpy(dtype=float))
    if frames.std() == 0 or log_area.std() == 0:
        return float("nan")
    try:
        r, _ = pearsonr(frames, log_area)
    except (ValueError, FloatingPointError):
        return float("nan")
    return float(r * r)


def _negative_window_fraction(track: pd.DataFrame) -> float:
    """Fraction of a track's signed growth windows that are negative.

    Track-QC metric (review Part 3 viz-gap 4): the share of data the positive-only
    growth filter (§1.1) discards. NaN when the track has no valid growth windows.
    """
    vals = pd.to_numeric(track[_COL_GROWTH], errors="coerce").dropna()
    if vals.empty:
        return float("nan")
    return float((vals < 0).mean())


def _ordered_growth(track: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """Frame-ordered (frame, signed-growth) arrays for a track, NaNs dropped."""
    sub = track[[_COL_FRAME, _COL_GROWTH]].copy()
    sub[_COL_FRAME] = pd.to_numeric(sub[_COL_FRAME], errors="coerce")
    sub[_COL_GROWTH] = pd.to_numeric(sub[_COL_GROWTH], errors="coerce")
    sub = sub.dropna().sort_values(_COL_FRAME)
    return (
        sub[_COL_FRAME].to_numpy(dtype=float),
        sub[_COL_GROWTH].to_numpy(dtype=float),
    )


def _track_growth_autocorr(
    track: pd.DataFrame, max_lag: int
) -> list[tuple[int, float]]:
    """Within-track signed-growth autocorrelation at lags 1..max_lag (D1).

    The biased ACF (each lag normalised by the lag-0 variance), so it decays to 0
    and is comparable across tracks of different length. Returns ``[]`` when the
    track is too short or has zero growth variance (a constant series — undefined).

    A lag is a difference of ABSOLUTE frame numbers, never an array offset: ``growth_analysis`` writes a growth value only at accepted
    window midpoints, so a track's series has internal NaNs, and the rows left
    after dropping them are not one frame apart. Lag k sums only the pairs
    exactly k frames apart — the centred series is laid on a frame grid with 0 at
    the missing frames, which contribute nothing — and a lag with no such pair is
    omitted rather than reported as 0. Centring and the lag-0 denominator use every
    finite value, as before. On contiguous frames the grid IS the series, so the
    result is identical to the array-offset form. Non-integer or repeated frame
    numbers have no lag to speak of, so such a track is refused (``[]``).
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


def _first_observed_frame(track: pd.DataFrame) -> float:
    """The track's first observed frame — independent of any growth estimate."""
    fr = pd.to_numeric(track[_COL_FRAME], errors="coerce").dropna()
    return float(fr.min()) if not fr.empty else _NAN


def _track_lag_time(
    track: pd.DataFrame, *, threshold: float, dt_h: float
) -> tuple[float, str]:
    """Growth-resumption lag (h) — time from track birth to first growing window (D3).

    ``lag = (frame of first window with signed growth ≥ threshold − first observed
    frame) × dt_h``, and the birth reference is the track's **first observed
    frame**, read from its frames and never from the growth series. ``_ordered_growth`` drops every frame without a growth
    estimate, and ``growth_analysis`` reports a sliding-window rate only at the
    window's midpoint — so a clean track's leading frames carry no rate at all.
    Subtracting the first *estimable* frame therefore shortened every lag.

    Returns ``(lag_h, status)``:

    * ``measured`` — the first estimable window was BELOW threshold, so dormancy
      was observed and the lag runs from the real birth frame; or the first
      estimable window is already growing and sits ON the birth frame, a measured
      lag of 0.
    * ``left_censored`` — the first estimable window was already growing but sits
      after birth, so onset happened somewhere in an unobserved interval. NaN:
      reporting 0 would claim the cell was growing at a birth we never measured.
    * ``right_censored`` — no window ever reaches the threshold (the pre-existing
      never-resumes policy, unchanged).
    * ``unobservable`` — the track has no growth estimate at all.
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
    track: pd.DataFrame, *, split_frame: float | None, px2: float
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
    fr = pd.to_numeric(track[_COL_FRAME], errors="coerce")
    ar = pd.to_numeric(track[_COL_AREA], errors="coerce")
    sub = pd.DataFrame({"f": fr, "a": ar}).dropna()
    sub = sub[sub["a"] > 0].sort_values("f")
    if sub.empty:
        return (_NAN, _NAN, _NAN)
    at_split = sub[sub["f"] == split_frame]["a"]
    if at_split.empty:
        return (_NAN, _NAN, _NAN)
    birth = float(sub["a"].iloc[0]) * px2
    division = float(at_split.iloc[-1]) * px2
    return (birth, division, division - birth)


def _track_depth_um(
    track: pd.DataFrame,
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
    if orientation is None or _COL_Y not in track.columns:
        return _NAN
    side, crop_h_px, buffer_px, _measured = orientation
    y = pd.to_numeric(track[_COL_Y], errors="coerce").dropna().to_numpy(dtype=float)
    if y.size == 0:
        return _NAN
    return float(np.mean(_opening_depth_um(
        y, side, crop_h_px, pixel_size_um, chamber_depth_um, back_buffer_px=buffer_px
    )))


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
    track: pd.DataFrame,
    *,
    divided: bool,
    window_last: float | None,
    orientation: ChamberAnchor | None,
    pixel_size_um: float,
    chamber_depth_um: float = DEFAULT_CHAMBER_DEPTH_UM,
) -> tuple[str, float]:
    """How a track ended, and its centroid depth (µm from the opening) at its
    last frame. The exit test reads the depth inside the crop instead."""
    frames = pd.to_numeric(track[_COL_FRAME], errors="coerce")
    end_depth = _NAN
    in_crop = _NAN
    if orientation is not None and _COL_Y in track.columns and frames.notna().any():
        last_y = pd.to_numeric(track.loc[frames.idxmax(), _COL_Y], errors="coerce")
        if np.isfinite(last_y):
            side, crop_h_px, buffer_px, _measured = orientation
            in_crop = float(_depth_from_y(float(last_y), side, crop_h_px) * pixel_size_um)
            end_depth = float(_opening_depth_um(
                float(last_y), side, crop_h_px, pixel_size_um, chamber_depth_um,
                back_buffer_px=buffer_px,
            ))
    if divided:
        return "divided", end_depth
    if window_last is not None and frames.notna().any() and frames.max() >= window_last:
        return "window_end", end_depth
    if not np.isfinite(in_crop):
        return "unknown", end_depth
    return ("exited" if in_crop < _EXIT_DEPTH_UM else "lost"), end_depth


# ---------------------------------------------------------------------------
# Division validation: is a recorded division a real one?
# ---------------------------------------------------------------------------
#
# Each recorded division is checked against the mask stack by
# `_helpers.validate_divisions` (the criteria, their tuned thresholds and blind
# spots are documented there). What this runner does with the
# verdicts — validated rates, where a level's division metrics are refused, the
# caveat every validated rate carries — is below.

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
    "rate_split", "rate_interdiv", "median_generation_time_h",
    "rate_split_validated", "elong_div_balance", "elong_div_balance_validated",
    "k_div_pooled", "k_div_validated_pooled",
)
#: Travels with every output that shows a validated division rate. It cites the
#: tuning sweep (median 0.91 for the drug-treated prototroph) and the
#: border deletion without naming either, because every experiment's
#: outputs carry it.
DIVISION_VALIDATION_CAVEAT = (
    "validated division rates are a lower bound on artefact removal, not a "
    "calibrated rate: at treated levels they stayed well short of the balanced-growth "
    "1/ln2 in the tuning sweep (median 0.91), a mother that is two merged "
    "cells passes validation, and masks within 3 px of the crop border are deleted "
    "by segmentation"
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
) -> dict[str, pd.DataFrame]:
    """Compute the per-cell / per-track / per-division frames for one CSV.

    Reads only the columns each view needs (intersection with the file header),
    so an older CSV missing a column degrades that view to empty rather than
    raising. Returns ``{"cells", "tracks", "pairs", "intensity"}`` (any may be
    empty).
    """
    empty = _empty_data()
    df = read_lineage_csv(
        csv,
        wanted=(
            _COL_TRACK, _COL_FRAME, _COL_LENGTH, _COL_WIDTH, _COL_SPLIT,
            _COL_MOTHER, _COL_FIRST, _COL_GROWTH, _COL_INTENSITY, _COL_AREA,
            # Both provenance columns, or the restoration below is a NO-OP: the
            # reader hands this list to pandas as `usecols`, and
            # restore_track_identity returns the frame unchanged when
            # source_trackID is absent.
            _COL_Y, _COL_SEGMENT, _COL_SOURCE,
            # Division validation: the mask label and bounding box of
            # each row, and the daughters each dividing track names.
            *DIVISION_LINEAGE_COLUMNS,
            # The reporters' three columns, only under fluorescence_is_expression;
            # an off run reads exactly the columns it always did.
            *(c for name in reporters for c in reporter_columns(name)),
        ),
        required=(_COL_TRACK,),
    )
    if df is None:
        return empty

    # Validated on the table AS READ: a daughter's persistence counts every one
    # of its jump-gate segments (the sweep's definition), while the divisions it
    # is applied to are the pre-jump ones counted below.
    division_verdicts = (
        validate_divisions(df, lineage_files(csv.parent))
        if _COL_SPLIT in df.columns else None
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
        df, channel=channel, position=position, cm=cm,
        pixel_size_um=pixel_size_um, dt_h=dt_h, frame_minutes=frame_minutes,
    )
    # The split's first frame, from the table AS READ (every segment): k_div is
    # counted from `_KDIV_SPLIT_START_FRAMES` after it.
    _all_frames = pd.to_numeric(df[_COL_FRAME], errors="coerce")
    kdiv_from = (
        float(_all_frames.min()) + _KDIV_SPLIT_START_FRAMES
        if _all_frames.notna().any() else None
    )
    # The cohort / complete-tree view needs each cell's area at fixed times on
    # the table AS READ, with its segment, because a post-jump leaf is
    # incomplete.
    tree_areas = _tree_area_rows(
        df, channel=channel, position=position, cm=cm, dt_h=dt_h)
    # The reporters' cell-frames, on the table AS READ like the two above:
    # expression is a per-cell-frame measurement, and the pre-jump restriction
    # below would drop the cell-frames of every post-jump segment.
    reporter_rows = _reporter_rows(
        df, reporters=reporters, channel=channel, position=position, cm=cm)
    # Their totals, summed through divisions per lineage and differenced along
    # each track, on the table as read for the same reason.
    reporter_total = _reporter_total_rows(
        df, reporters=reporters, channel=channel, position=position, cm=cm,
        pixel_size_um=pixel_size_um, dt_h=dt_h, frame_minutes=frame_minutes)
    # Size per frame, on the table AS READ for the same reason.
    size_frames = _size_frame_rows(
        df, channel=channel, position=position, cm=cm,
        pixel_size_um=pixel_size_um, long_cell_threshold_um=long_cell_threshold_um)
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

    # (1) Per-cell length (filamentation / shape), paired with the signed
    # per-window growth at the cell-frame level so growth-vs-length can be
    # hexbinned (review Part 3 viz-gap 2). growth is optional (older CSV).
    if _COL_LENGTH in df.columns:
        cell_df = pd.DataFrame({
            "channel": channel,
            "position": position,
            "level": cm,
            "length_um": pd.to_numeric(df[_COL_LENGTH], errors="coerce")
            * pixel_size_um,
        })
        if _COL_GROWTH in df.columns:
            cell_df["growth"] = pd.to_numeric(
                df[_COL_GROWTH], errors="coerce"
            ).to_numpy(dtype=float)
        # Biomass per cell-frame, for the filamentation section's biomass
        # fractions and weighted length distribution. Optional.
        if _COL_AREA in df.columns:
            cell_df["area_um2"] = (
                pd.to_numeric(df[_COL_AREA], errors="coerce").to_numpy(dtype=float)
                * pixel_size_um * pixel_size_um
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
            idata["growth"] = pd.to_numeric(
                df[_COL_GROWTH], errors="coerce"
            ).to_numpy(dtype=float)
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
    has_first = _COL_FIRST in df.columns
    has_mother = _COL_MOTHER in df.columns
    has_growth = _COL_GROWTH in df.columns
    has_area = _COL_AREA in df.columns
    frame_no = pd.to_numeric(df[_COL_FRAME], errors="coerce")
    window_last = float(frame_no.max()) if frame_no.notna().any() else None
    for tid, track in df.groupby(_COL_TRACK):
        try:
            tid_int = int(tid)
        except (TypeError, ValueError):
            continue
        n_frames = int(len(track))
        gr = _per_track_growth(track) if has_growth else float("nan")
        growth_by_track[tid_int] = gr
        # Track-QC metrics (review Part 3 viz-gap 4: how much data each estimate
        # rests on). R² of the per-track log(area)-vs-frame fit (the growth fit
        # quality) and the negative-window fraction (the data the positive-only
        # filter of §1.1 discards).
        r_squared = _track_log_area_r2(track) if has_area else float("nan")
        neg_window_frac = _negative_window_fraction(track) if has_growth else float("nan")
        divided = False
        split_frame_no: float | None = None
        gen_time_h = float("nan")
        # The daughters this track's division names (original trackIDs), so a
        # daughter's birth verdict is taken only from the division that named it.
        named: dict[str, float] = {"trackID_d1": _NAN, "trackID_d2": _NAN}
        if has_split:
            split_rows = track[pd.to_numeric(track[_COL_SPLIT], errors="coerce") == 1]
            divided = not split_rows.empty
            if divided:
                split_f = pd.to_numeric(
                    split_rows[_COL_FRAME], errors="coerce"
                ).dropna()
                if not split_f.empty:
                    split_frame_no = float(split_f.max())
                for col in named:
                    if col in split_rows.columns:
                        d = pd.to_numeric(split_rows[col], errors="coerce").dropna()
                        if not d.empty:
                            named[col] = float(d.iloc[-1])
        mother_id = 0
        if has_mother:
            m = pd.to_numeric(track[_COL_MOTHER], errors="coerce").dropna()
            if not m.empty:
                mother_id = int(m.iloc[0])
                mother_by_track[tid_int] = mother_id
        # Generation time: born from a division (has a mother) AND divides itself
        # → full mother-to-division span. Founder tracks have an unknown birth
        # (movie start), so they carry no generation time.
        if divided and has_first and mother_id and split_frame_no is not None:
            first_f = pd.to_numeric(track[_COL_FIRST], errors="coerce").dropna()
            if not first_f.empty:
                span = split_frame_no - float(first_f.iloc[0])
                if span > 0:
                    gen_time_h = span * dt_h
        # (D2) Size homeostasis — only for a fully-observed cell cycle (born from a
        # division AND divides), so birth + division size are both real, not the
        # movie boundary. Founders (no mother) and never-dividing tracks → NaN.
        # A cycle spans at least _CYCLE_MIN_FRAMES frames: a track
        # born AND dividing on one frame is not a 5-min cell cycle.
        # On masks (20250612 starvedDrug) it is a filament shedding a pole
        # fragment frame after frame, an under-segmented cluster resolving into its
        # cells, or a long cell's second septum; its birth is a normal half of the
        # mother (0.57 of its area).
        # Counted, never a cycle.
        birth_frame = _first_observed_frame(track)
        recorded_cycle = bool(divided and mother_id and split_frame_no is not None)
        one_frame_cycle = bool(
            recorded_cycle and np.isfinite(birth_frame)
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
            if has_growth else (float("nan"), "unobservable")
        )
        # (D1) Within-track growth autocorrelation (one row per lag).
        if has_growth:
            for lag, acf in _track_growth_autocorr(track, _AUTOCORR_MAX_LAG):
                autocorr_rows.append({
                    "channel": channel,
                    "position": position,
                    "level": cm,
                    "trackID": tid_int,
                    "lag": lag,
                    "acf": acf,
                })
        end_fate, end_depth_um = (
            _track_end_fate(
                track, divided=bool(divided), window_last=window_last,
                orientation=orientation, pixel_size_um=pixel_size_um,
                chamber_depth_um=chamber_depth_um,
            )
            if has_split else ("unknown", _NAN)
        )
        # Division validation verdict: None for a track that did not
        # divide; NaN fail flags wherever the criteria were not evaluated.
        div_verdict: dict[str, Any] = {}
        if divided:
            div_verdict = (
                {"division_check": "unvalidated"} if division_verdicts is None
                else division_verdicts.get(tid_int, {"division_check": "unverifiable"})
            )
        track_rows.append({
            "channel": channel,
            "position": position,
            "level": cm,
            "trackID": tid_int,
            "mother_id": mother_id,
            "growth_rate": gr,
            # The λ of growth per division, as the tuning sweep defined it
            #: summed over
            # tracks, the mean per-window growth over the same cell-frames whose
            # hours k_div divides by — not the mean of per-track means, which
            # weights a 3-frame track like a 300-frame one.
            **_growth_window_sum(track, has_growth, counted_from=kdiv_from),
            "n_frames": n_frames,
            "divided": bool(divided),
            # What k_div counts: this track's cell-frames from the
            # split's frame f0 + _KDIV_SPLIT_START_FRAMES on, and its division
            # only when it happens there. `n_frames` / `divided` stay whole: the
            # cycle views and the track QC read them.
            "n_frames_kdiv": (
                int((pd.to_numeric(track[_COL_FRAME], errors="coerce") >= kdiv_from).sum())
                if kdiv_from is not None else n_frames
            ),
            "divided_kdiv": bool(
                divided and (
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
            "division_frame": split_frame_no if split_frame_no is not None else _NAN,
            "full_cycle": full_cycle,
            "one_frame_cycle": one_frame_cycle,
            **named,
            "gen_time_h": gen_time_h,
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
                for col in ("division_fail_containment", "division_fail_persistence",
                            "division_fail_remerge")
            },
        })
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
        cycle_ok = dict(zip(ids, tracks_df["cycle_validated"].astype(bool), strict=True))
        cycle_full = dict(zip(ids, tracks_df["full_cycle"].astype(bool), strict=True))
        cycle_chk = dict(zip(ids, tracks_df["cycle_checkable"].astype(bool), strict=True))
        desc_ok = dict(zip(ids, tracks_df["descendant_validated"].astype(bool), strict=True))
        desc_rec = dict(zip(ids, tracks_df["descendant_recorded"].astype(bool), strict=True))
        desc_chk = dict(zip(ids, tracks_df["descendant_checkable"].astype(bool), strict=True))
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
            pair_rows.append({
                "channel": channel,
                "position": position,
                "level": cm,
                "mother_id": mom,
                "daughter_id": tid_int,
                "mother_gr": m_gr,
                "daughter_gr": d_gr,
                "pair_recorded": bool(cycle_full.get(mom) and desc_rec.get(tid_int)),
                "pair_checkable": bool(cycle_chk.get(mom) and desc_chk.get(tid_int)),
                "pair_validated": bool(cycle_ok.get(mom) and desc_ok.get(tid_int)),
            })
        if pair_rows:
            out["pairs"] = pd.DataFrame(pair_rows)

    return out


def _as_frame_map(series: Any) -> dict[int, float]:
    """``{frame: value}`` from a frame-indexed Series."""
    return dict(zip(series.index.to_numpy().astype(int).tolist(),
                    series.to_numpy().astype(float).tolist(), strict=True))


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
        if _COL_GROWTH in df.columns else pd.Series(np.nan, index=df.index)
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
        parts.append(pd.DataFrame({
            "channel": channel,
            "reporter": name,
            "position": position,
            "level": cm,
            "frame": frame[keep].to_numpy(dtype=float).astype(np.int64),
            "raw": raw[keep].to_numpy(dtype=float),
            **{_background_value_column(bg): pd.to_numeric(
                df[reporter_background_column(name, bg)], errors="coerce",
            )[keep].to_numpy(dtype=float) for bg in REPORTER_BACKGROUNDS},
            **{expression_value_column(bg): expr[expression_value_column(bg)][
                keep].to_numpy(dtype=float) for bg in REPORTER_BACKGROUNDS},
            "growth": growth[keep].to_numpy(dtype=float),
        }))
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
    """Each reporter's total fluorescence per frame: summed through divisions per
    founder lineage, and its rate of change along each cell's track.

    One row per (reporter, frame) of this table. A cell-frame's total is the
    cell's mean minus each background (`expression_columns`) times its mask area
    in µm²: what the cell holds, which a division splits between the daughters
    and growth does not dilute. On the table AS READ, every jump-gate segment.

    *Lineage*: the genealogy is keyed on the original track id
    (`restore_track_identity`, every segment kept) and the mother links; the
    founders are the tracks on the table's first frame with no mother in it
    (``n_lineages``), as in the lineage-tree view. A founder's sum at a frame is
    the sum over its descendants still tracked there (user 2026-11-22):
    a branch is tracked while it is present on its pre-jump segment, or divided
    before the frame into two daughters that are tracks of this table, the
    lineage-tree view's rule. A branch that fails it (it left through the exit,
    was lost, or was jump-gated) is *untracked* from that frame on, never
    readmitted, and leaves the sum. ``lineage_untracked_share`` says what the
    sums miss: over the founders with a tracked descendant there
    (``n_lineages_tracked``), the untracked branches over the tracked cells plus
    the untracked branches. A lost branch counts once, whatever it has divided
    into since, so the share is a lower bound on the cells missing. An unmeasured
    tracked member blanks that founder at that frame.
    ``lineage_total_minus_<bg>`` is the median over the founders summed there
    (``n_lineages_tracked_minus_<bg>``).

    *Rate*: ``rate_minus_<bg>`` is the median over the frame's cell-frames of
    d(total)/dt along the cell's own track segment (`along_track_rate`), never
    across a division; it follows the cell as it moves toward the exit. Hours
    are this position's acquisition times (`frame_hours`, all or nothing, else
    the nominal interval). There is no bleed-through correction.
    """
    if not reporters or not {_COL_FRAME, _COL_AREA, _COL_TRACK} <= set(df.columns):
        return None
    present = [r for r in reporters
               if set(reporter_columns(r)) <= set(df.columns)]
    if not present:
        return None
    frame = pd.to_numeric(df[_COL_FRAME], errors="coerce")
    known_frames = sorted(int(f) for f in frame.dropna().unique())
    if not known_frames:
        return None
    hs, _src = frame_hours(known_frames, frame_minutes, float(dt_h) * 60.0)
    hour_of = dict(zip(known_frames, hs, strict=True))
    hours = frame.map(hour_of).to_numpy(dtype=float)
    area = (pd.to_numeric(df[_COL_AREA], errors="coerce").to_numpy(dtype=float)
            * pixel_size_um * pixel_size_um)
    # [(reporter, background, total per row, rate per row)]
    totals: list[tuple[str, str, np.ndarray, np.ndarray]] = []
    for name in present:
        both = expression_columns(df, name)
        for bg in REPORTER_BACKGROUNDS:
            total = both[expression_value_column(bg)].to_numpy(dtype=float) * area
            totals.append((name, bg, total,
                           along_track_rate(df, total, hours=hours)))

    # The genealogy, on the original ids (every segment kept, index unchanged).
    restored = restore_track_identity(df, pre_jump_only=False)
    ids = pd.to_numeric(restored[_COL_TRACK], errors="coerce")
    seg = (pd.to_numeric(df[_COL_SEGMENT], errors="coerce").fillna(0)
           if _COL_SEGMENT in df.columns else pd.Series(0.0, index=df.index))
    mothers = (pd.to_numeric(df[_COL_MOTHER], errors="coerce")
               if _COL_MOTHER in df.columns else pd.Series(_NAN, index=df.index))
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
        d1 = (pd.to_numeric(df["trackID_d1"], errors="coerce").to_numpy(dtype=float)
              if "trackID_d1" in df.columns else np.full(len(df), _NAN))
        d2 = (pd.to_numeric(df["trackID_d2"], errors="coerce").to_numpy(dtype=float)
              if "trackID_d2" in df.columns else np.full(len(df), _NAN))
        for i in np.flatnonzero(keyed & (split == 1)):
            tid, f = int(id_arr[i]), float(fr_arr[i])
            if tid in division and division[tid][0] >= f:
                continue
            pair = ((int(d1[i]), int(d2[i]))
                    if np.isfinite(d1[i]) and np.isfinite(d2[i]) else None)
            division[tid] = (f, pair)
    # The founders are the roots on the table's first frame, as in the lineage-tree
    # view: a root appearing later is a track whose mother link was lost, or a
    # cell come into view, not the start of a lineage.
    mother_of: dict[int, float] = {}
    for tid, mother in zip(id_arr[keyed], mothers.to_numpy(dtype=float)[keyed],
                           strict=True):
        mother_of.setdefault(int(tid), mother)
    start = known_frames[0]
    roots = sorted(
        tid for (tid, f) in at
        if f == start and not (np.isfinite(m := mother_of.get(tid, _NAN))
                               and m != 0 and int(m) in known)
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
        this = (fr_arr == t)
        per_reporter: dict[str, dict[str, Any]] = {}
        for col, (name, bg, _total, rate) in enumerate(totals):
            row = per_reporter.setdefault(name, {
                "channel": channel, "reporter": name, "position": position,
                "level": cm, "frame": t, "hours": hour_of[t],
                "n_lineages": len(roots),
                "n_lineages_tracked": len(sums),
                "n_lineage_cells_tracked": n_cells,
                "n_lineage_branches_untracked": n_branches,
                "lineage_untracked_share": _untracked_share(n_branches, n_cells),
            })
            lin = stacked[:, col]
            lin = lin[np.isfinite(lin)]
            cell = rate[this]
            cell = cell[np.isfinite(cell)]
            row[f"n_lineages_tracked_minus_{bg}"] = int(lin.size)
            row[f"lineage_total_minus_{bg}"] = (
                float(np.median(lin)) if lin.size else _NAN)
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
        return pd.to_numeric(df[name], errors="coerce")[keep].to_numpy(
            dtype=float) * scale

    cells = pd.DataFrame({
        "frame": frame[keep].to_numpy(dtype=float).astype(np.int64),
        "length_um": length[keep].to_numpy(dtype=float),
        "area_um2": _column(_COL_AREA, pixel_size_um * pixel_size_um),
        "width_um": _column(_COL_WIDTH, pixel_size_um),
    })
    cells["long"] = cells["length_um"] > float(long_cell_threshold_um)
    # Before the track's first jump: the rows `restore_track_identity` keeps
    # (segment 0, or a table the gate never segmented). A post-jump segment can be
    # two cells merged, so the pre-jump twins below sit beside every-cell values
    # as the check on them, never in their place.
    seg = (pd.to_numeric(df[_COL_SEGMENT], errors="coerce")[keep].fillna(0)
           if _COL_SEGMENT in df.columns else pd.Series(0, index=df.index[keep]))
    cells["pre_jump"] = (seg.to_numpy() == 0)
    by_frame = cells.groupby("frame")
    g = by_frame["length_um"]
    a = by_frame["area_um2"]
    out = pd.DataFrame({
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
    })
    pre = cells[cells["pre_jump"]].groupby("frame")
    out["post_jump_fraction"] = 1.0 - by_frame["pre_jump"].mean()
    out["n_cells_pre_jump"] = pre.size().reindex(out.index).fillna(0).astype(np.int64)
    for col, stat in (("median_length_um", "median"), ("p95_length_um", 0.95),
                      ("median_area_um2", "median"), ("p95_area_um2", 0.95)):
        src = "length_um" if "length" in col else "area_um2"
        values = (pre[src].median() if stat == "median" else pre[src].quantile(stat))
        out[f"{col}_pre_jump"] = values.reindex(out.index)
    out["long_cell_fraction_pre_jump"] = pre["long"].mean().reindex(out.index)
    out = out.reset_index()
    out.insert(0, "level", cm)
    out.insert(0, "position", position)
    out.insert(0, "channel", channel)
    return out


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
    by_frame = pd.DataFrame({"f": frame[ok].astype(int), "a": area[ok]}).groupby("f")["a"]
    w = ok & rate.notna() & np.isfinite(rate)
    sums = pd.DataFrame({
        "f": frame[w].astype(int), "wr": (area * rate)[w], "w": area[w],
    }).groupby("f")[["wr", "w"]].sum()
    cols = cell_number_rate(
        _as_frame_map(by_frame.sum()),
        _as_frame_map(by_frame.size()),
        {int(k): (float(wr), float(w)) for k, wr, w in zip(
            sums.index.to_numpy(), sums["wr"].to_numpy(dtype=float),
            sums["w"].to_numpy(dtype=float), strict=True)},
        frame_interval_min=float(dt_h) * 60.0,
        pixel_size_um=pixel_size_um,
        frame_minutes=frame_minutes,
    )
    return pd.DataFrame([{
        "channel": channel, "position": position, "level": cm,
        CELL_NUMBER_METRIC: cols[CELL_NUMBER_METRIC],
        "mean_cell_area_log_slope": cols["mean_cell_area_log_slope"],
    }])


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
) -> dict[str, pd.DataFrame]:
    """Module-level (picklable) worker: analyse one position×split.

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
    for ch in channels:
        lin = split_lineage(pos_dir, ch, split_token, log=logger)
        if lin is None or not lin.updated_csv.exists():
            continue
        parts = _analyse_channel_csv(
            lin.updated_csv, channel=ch, position=pos_num, cm=cm,
            pixel_size_um=pixel_size_um, dt_h=dt_h,
            orientation=(orientations or {}).get(pos_num),
            frame_minutes=(frame_minutes or {}).get(pos_num),
            chamber_depth_um=chamber_depth_um,
            reporters=reporters,
            long_cell_threshold_um=long_cell_threshold_um,
        )
        for bucket, frame in (
            (cells, "cells"), (tracks, "tracks"),
            (pairs, "pairs"), (intensity, "intensity"),
            (autocorr, "autocorr"), (population, "population"),
            (tree_areas, "tree_areas"), (reporter_rows, "reporter"),
            (size_frames, "size_frames"), (reporter_total, "reporter_total"),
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
) -> tuple[dict[str, pd.DataFrame], int]:
    """Gather per-cell / per-track / per-division data across positions.

    Position-parallel via ``run_jobs_parallel``. Returns merged frames keyed
    ``cells`` / ``tracks`` / ``pairs`` (any may be empty when no lineage CSVs or
    no relevant columns are present), and how many positions could not be read:
    a split that lost one leaves no record to resume from. The positions are
    `analysis_positions`': ``positions.selected`` narrows the tracked tree.
    """
    tracking_root = _resolve_tracking_root(source_dir)
    if tracking_root is None:
        return _empty_data(), 0
    pos_entries = analysis_positions(config, tracking_root).entries
    if max_positions is not None:
        pos_entries = pos_entries[:max_positions]
    if not pos_entries:
        return _empty_data(), 0

    results, failures = run_jobs_parallel(
        pos_entries,
        partial(
            _single_cell_analysis_job,
            cm_map=cm_map, channels=channels,
            pixel_size_um=pixel_size_um, dt_h=dt_h,
            split_token=split_token,
            frame_minutes=frame_minutes,
            reporters=reporters,
            long_cell_threshold_um=long_cell_threshold_um,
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
            progress_callback, f"Read single-cell data: {display_position_number(config, job[0])}"
        ),
        progress_callback=progress_callback,
        dashboard_title=f"single_cell_analysis · {split_token}",
    )
    for job, exc in failures:
        logger.warning("Single-cell read failed for %s: %s", display_position_number(config, job[0]), exc)

    merged: dict[str, pd.DataFrame] = {}
    for key in _DATA_KEYS:
        frames = [
            r[key]
            for r in results
            if isinstance(r, dict) and isinstance(r.get(key), pd.DataFrame)
            and not r[key].empty
        ]
        merged[key] = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    return merged, len(failures)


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
    # The level ordering MUST be shared across channels, which is why `levels` is
    # REQUIRED and has no per-channel fallback. Deriving it from this channel's
    # own rows put every channel on its own 0..N-1 axis, so on a mixed experiment
    # (the 2026-07-01 experiment: GFP has 4 levels, mCherry only the 3 co-culture ones)
    # mCherry's first pairing was drawn on top of GFP's MONOCULTURE and the
    # figure paired the wrong strains — while the last channel's shorter label
    # list overwrote the ticks, hiding the extra level entirely. The default used
    # to make that the SILENT behaviour of any caller who simply forgot the
    # argument, and two of the seven callers had; a required
    # parameter turns the same mistake into a TypeError at import-time review.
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
        x, means, yerr=ci, fmt="o-" if numeric else "o", capsize=3,
        label=str(channel), color=colour,  # legend-label-exempt: callers pass channel_legend(...)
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
    return sorted(df["level"].dropna().unique(),
                  key=(float if numeric else str))


def _plot_filamentation(
    axis: GroupAxis | None,
    cells: pd.DataFrame,
    out: Path,
    filament_percentile: float,
    color_map: dict[str, str],
    *,
    suffix: str = "",
) -> list[str]:
    """Filamentation / shape vs dose: median length + filamented fraction.

    The filament threshold is the ``filament_percentile`` of each channel's
    untreated-control length distribution (data-driven, per the review). Per-position
    medians and fractions feed mean ± 95% CI (positions as replicates); the summary
    CSV carries the pooled per (channel, level) statistics.

    **Filamentation needs a control baseline, and not every experiment has one.**
    The threshold is defined only against the untreated level — level ``0`` of a
    NUMERIC grouping axis. A categorical axis (a medium name, a strain pairing)
    has no zero at all, and neither does a numeric axis whose levels never reach
    0; a channel can also simply have no rows there. In each of those cases there
    is nothing to measure filamentation against, so the threshold and the fraction
    are reported as NaN with the reason in ``filament_basis`` — never as a fraction
    of 0, which is what filling the missing threshold with +inf used to produce
    (``filament_fraction`` 0 beside ``filament_threshold_um`` NaN, an
    absence of evidence written out as evidence of absence). The length views and
    the per-level length statistics are independent of the baseline and are always
    written.
    """
    if cells.empty or "length_um" not in cells.columns:
        return []
    written: list[str] = []
    df = cells.dropna(subset=["level", "length_um"]).copy()
    if df.empty:
        return []

    # Does this experiment supply a legitimate control level at all? The level-0
    # reading is stated in `filament_basis` rather than assumed silently, because
    # "0" only means "untreated" on a dose-like numeric axis.
    numeric_axis = axis_is_numeric(df)
    level_num = pd.to_numeric(df["level"], errors="coerce") if numeric_axis else None
    has_control = bool(numeric_axis and level_num is not None and (level_num == 0).any())
    if not numeric_axis:
        no_control_reason = "no control level: the grouping axis is categorical"
    elif not has_control:
        no_control_reason = "no control level: the axis has no level 0"
    else:
        no_control_reason = "no control rows for this channel at level 0"

    # Per-channel untreated-control filament threshold (data-driven).
    thresholds: dict[str, float] = {}
    if has_control and level_num is not None:
        for ch, cdf in df.assign(_lvl=level_num).groupby(df["channel"].astype(str)):
            ctrl = cdf[cdf["_lvl"] == 0]["length_um"]
            if not ctrl.empty:
                thresholds[str(ch)] = float(np.percentile(ctrl, filament_percentile))
    if not thresholds:
        logger.info(
            "Filamentation not measurable (%s) — writing the length views and the "
            "shape summary without it", no_control_reason,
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
        .agg(median_length_um=("length_um", "median"),
             filament_fraction=("is_filament", "mean"))
        .reset_index()
    )

    fig, ax = plt.subplots(figsize=(7, 5))
    levels = _shared_levels(per_pos)
    for ch in sorted(per_pos["channel"].astype(str).unique()):
        sub = per_pos[per_pos["channel"].astype(str) == ch]
        _ci_line(ax, sub, "median_length_um", channel_legend(color_map, ch), channel_colour(color_map, ch), levels)
    _apply_plot_style(
        ax, xlabel=axis_label(axis), ylabel="Median cell length (µm)",
        title=f"Cell length (filamentation){axis_vs_phrase(axis)}",
    )
    ax.legend(fontsize=9)
    fig.tight_layout()
    _save_if_drawn(fig, ax, out / f"singlecell_length_vs_{axis_slug(axis)}{suffix}.png", written)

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
                    ch, no_control_reason,
                )
                continue
            sub = per_pos[per_pos["channel"].astype(str) == ch]
            _ci_line(ax, sub, "filament_fraction", channel_legend(color_map, ch), channel_colour(color_map, ch), levels)
        _apply_plot_style(
            ax, xlabel=axis_label(axis),
            ylabel=(
                f"Filamented fraction (length > {filament_percentile:g}th pct "
                "of the untreated control)"
            ),
            title=f"Filamentation{axis_vs_phrase(axis)}",
        )
        ax.legend(fontsize=9)
        fig.tight_layout()
        _save_if_drawn(fig, ax, out / f"singlecell_filament_fraction_vs_{axis_slug(axis)}{suffix}.png", written)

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
        rows.append({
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
                if ch in thresholds else no_control_reason
            ),
        })
    if rows:
        summary = pd.DataFrame(rows).sort_values(["channel", "level"])
        save_csv_atomic(out / f"singlecell_shape_summary{suffix}.csv", name_axis_columns(summary, axis), index=False)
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
# In the long-mask hand-check the pair was a drug-sensitive prototroph
# and an auxotroph, under Cm.
#: Measured on hand-scored masks: under the drug about 30% of one
#: prototroph's long masks were two cells merged, while its auxotroph partner's
#: were single cells. Travels with
#: every output of the section, because it changes how a fraction is read; the
#: text names no strain or drug, because every user's outputs carry it.
FILAMENT_MERGE_CAVEAT = (
    "a long mask may be two cells merged: in hand-scored masks of one drug-treated "
    "prototroph/auxotroph pair, ~30% of the prototroph's long masks were merges "
    "and none of the auxotroph's, so a prototroph's long-cell fraction can be "
    "overstated; check the long masks in the montage"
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
        logger.info("Filamentation section skipped: the lineage tables carry no "
                    "area column (older CSV)")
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
            per_pos = grp.assign(_long_area=np.where(long, area, 0.0)).groupby(
                "position")[["_long_area", "area_um2"]].sum()
            rows.append({
                "channel": ch, "level": lvl,
                "threshold_basis": basis, "threshold_um": round(thr, 4),
                "n_cell_frames": int(lengths.size),
                "n_positions": int(grp["position"].nunique()),
                "median_length_um": float(np.median(lengths)),
                "biomass_weighted_median_length_um": _weighted_median(lengths, area),
                "p95_length_um": float(np.percentile(lengths, 95)),
                "long_cell_fraction_cells": float(long.mean()),
                "long_cell_fraction_biomass": float(area[long].sum() / area.sum()),
                # Positions weighted equally, the replication rule every level
                # statistic here follows; the pooled column above weights by size.
                "long_cell_fraction_biomass_position_mean": float(
                    (per_pos["_long_area"] / per_pos["area_um2"]).mean()),
                "caveat": FILAMENT_MERGE_CAVEAT,
            })
    if rows:
        summary = pd.DataFrame(rows).sort_values(["channel", "level", "threshold_um"])
        name = f"singlecell_filamentation_summary{suffix}.csv"
        save_csv_atomic(out / name, name_axis_columns(summary, axis), index=False)
        written.append(name)

    # ---- Long-cell biomass fraction vs level (configured threshold)
    thr = float(long_cell_threshold_um)
    per_pos = (
        df.assign(_long_area=np.where(df["length_um"] > thr, df["area_um2"], 0.0))
        .groupby(["channel", "level", "position"])[["_long_area", "area_um2"]].sum()
        .reset_index()
    )
    per_pos["long_cell_biomass_fraction"] = per_pos["_long_area"] / per_pos["area_um2"]
    fig, ax = plt.subplots(figsize=(7, 5))
    for ch in sorted(per_pos["channel"].unique()):
        sub = per_pos[per_pos["channel"] == ch]
        _ci_line(ax, sub, "long_cell_biomass_fraction", channel_legend(color_map, ch),
                 channel_colour(color_map, ch), levels)
    _apply_plot_style(
        ax, xlabel=axis_label(axis),
        ylabel=f"Biomass in cells longer than {thr:g} µm (fraction)",
        title=f"Long-cell biomass fraction{axis_vs_phrase(axis)}",
    )
    ax.legend(fontsize=9)
    with active_footnote(_foot_note(fig, f"Caveat: {FILAMENT_MERGE_CAVEAT}.")):
        _save_if_drawn(
            fig, ax,
            out / f"singlecell_filamentation_long_cell_biomass_vs_{axis_slug(axis)}{suffix}.png",
            written,
        )

    # ---- Biomass-weighted length distribution, one panel per channel
    channels = sorted(df["channel"].unique())
    colours = level_colours(levels)
    upper = float(min(max(np.percentile(df["length_um"], 99.5), thr * 2), 40.0))
    edges = np.linspace(0.0, upper, 60)
    fig, axes = plt.subplots(1, len(channels), figsize=(6.5 * len(channels), 4.8),
                             squeeze=False)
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
            ax.hist(g.loc[on, "length_um"], bins=edges,
                    weights=g.loc[on, "area_um2"] / g["area_um2"].sum()
                    / float(edges[1] - edges[0]),
                    histtype="step", lw=1.4, color=colours[lvl],
                    label=level_label(lvl, prefix=""))
        ax.axvline(thr, color="0.3", ls="--", lw=1.0, label=f"{thr:g} µm threshold")
        if off_scale:
            ax.text(0.98, 0.55, f"biomass beyond {upper:.1f} µm:\n"
                    + "\n".join(off_scale), transform=ax.transAxes, ha="right",
                    va="top", fontsize=7.5, color="0.35")
        _apply_plot_style(
            ax, xlabel="Cell length (µm)",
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
                for lo, hi in zip(_FILAMENT_LENGTH_BINS[:-1],
                                  _FILAMENT_LENGTH_BINS[1:], strict=True)
            ]
            w["length_bin"] = pd.cut(w["length_um"], list(_FILAMENT_LENGTH_BINS),
                                     right=False, labels=labels)
            w["_neg"] = (w["growth"] < 0).astype(float)
            w["_pos"] = w["growth"].where(w["growth"] >= 0)
            pp = (
                w.groupby(["channel", "level", "length_bin", "position"],
                          observed=True)
                .agg(n=("growth", "size"), g_all=("growth", "mean"),
                     g_pos=("_pos", "mean"), neg=("_neg", "mean"),
                     biomass=("area_um2", "sum"))
                .reset_index()
            )
            total = w.groupby(["channel", "level"])["area_um2"].sum()
            gb = (
                pp.groupby(["channel", "level", "length_bin"], observed=True)
                .agg(n_windows=("n", "sum"), n_positions=("position", "nunique"),
                     growth_all_windows=("g_all", "mean"),
                     growth_positive_only=("g_pos", "mean"),
                     negative_window_fraction=("neg", "mean"),
                     biomass=("biomass", "sum"))
                .reset_index()
            )
            gb["biomass_fraction"] = [
                b / total.get((c, lv), np.nan)
                for c, lv, b in zip(gb["channel"], gb["level"], gb["biomass"], strict=True)
            ]
            gb = gb.drop(columns="biomass")
            gb["length_bin"] = gb["length_bin"].astype(str)
            name = f"singlecell_filamentation_growth_by_length_summary{suffix}.csv"
            save_csv_atomic(out / name, name_axis_columns(gb, axis), index=False)
            written.append(name)

            fig, axes = plt.subplots(1, len(channels),
                                     figsize=(6.5 * len(channels), 4.8), squeeze=False)
            drawn = False
            for ax, ch in zip(axes[0], channels, strict=True):
                for lvl in levels:
                    g = gb[(gb["channel"] == ch) & (gb["level"] == lvl)
                           & (gb["n_windows"] >= _FILAMENT_MIN_BIN_WINDOWS)]
                    if g.empty:
                        continue
                    x = [labels.index(b) for b in g["length_bin"]]
                    ax.plot(x, g["growth_all_windows"], "o-", color=colours[lvl],
                            label=level_label(lvl, prefix=""))
                    drawn = True
                ax.axhline(0.0, color="0.7", lw=0.6)
                ax.set_xticks(range(len(labels)))
                ax.set_xticklabels(labels, rotation=45, ha="right")
                _apply_plot_style(
                    ax, xlabel="Cell length bin (µm)",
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
        written += _plot_division_coupling(axis, tracks, out, dt_h, color_map,
                                           suffix=suffix, population=population,
                                           switch=switch)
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
    return max(_RATIO_AXIS_MIN_TOP * BALANCED_GROWTH_PER_DIVISION,
               min(_RATIO_AXIS_HEADROOM * float(finite.max()) if finite.size else 0.0,
                   _RATIO_AXIS_MAX_TOP * BALANCED_GROWTH_PER_DIVISION))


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
) -> list[str]:
    """One growth-per-division series: the POOLED value per level, positions as dots.

    The pooled value (``_division_tables``) is the level's ratio; each position's
    own ratio is a small dot beside it — the spread, shown rather than summarised,
    because a t-based CI over two or three position ratios is ~9× their SD. A
    level in ``hollow_levels`` (refused) is an open marker with no dots and no
    line through it, so it cannot read as a measurement; a line joins only
    neighbouring filled levels, and only on a numeric axis (a line between named
    levels claims an order they do not have). A value above ``top`` is a triangle
    at the edge. Returns "level: label value" for each pooled value off the axis.
    """
    numeric = axis_is_numeric(pooled_ch) if not pooled_ch.empty else False
    pooled_by = dict(zip(pooled_ch["level"], pooled_ch[col], strict=True))

    def _x(lvl: Any) -> float:
        return float(lvl) if numeric else float(levels.index(lvl))

    # The position dots sit just left of their level so the pooled marker does
    # not hide them.
    span = (float(levels[-1]) - float(levels[0])) if numeric and len(levels) > 1 else 0.0
    nudge = 0.02 * span if numeric else 0.12
    for _, row in per_pos_ch.iterrows():
        lvl, v = row["level"], float(row[col])
        if lvl in hollow_levels or not np.isfinite(float(pooled_by.get(lvl, _NAN))):
            continue
        if np.isfinite(v):
            ax.scatter([_x(lvl) - nudge], [min(v, top)], s=12, marker="o" if v <= top else "^",
                       color=colour, alpha=0.45, linewidths=0, zorder=2, clip_on=False)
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
        ax.plot([_x(lvl)], [min(v, top)], marker="^" if over else "o", ms=7,
                color=colour, mfc="none" if hollow else colour, mew=1.4, ls="none",
                zorder=3, clip_on=False)
        filled.append(None if (hollow or over) else (_x(lvl), v))
    if numeric:
        for a, b in zip(filled, filled[1:], strict=False):
            if a is not None and b is not None:
                ax.plot([a[0], b[0]], [a[1], b[1]], "-", color=colour, lw=1.4, zorder=2)
    ax.plot([], [], "o-", color=colour, label=label)
    if not numeric:
        ax.set_xticks(range(len(levels)))
        ax.set_xticklabels([str(v) for v in levels])
        fit_category_ticks(ax, levels)
    return off


def _mark_levels(ax: plt.Axes, levels: list[Any], marked: list[Any], text: str,
                 *, at_top: bool, colour: str, numeric: bool, row: int = 0,
                 stagger: bool = False) -> None:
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
        ax.annotate(text, xy=(x, 1.0 if at_top else 0.0),
                    xycoords=("data", "axes fraction"),
                    xytext=(-2 if last else (2 if first else 0),
                            -4 - step if at_top else 4 + step),
                    textcoords="offset points", ha=ha,
                    va="top" if at_top else "bottom", fontsize=7, color=colour)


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
    """Growth per division, λ / (ln2 · k_div), recorded vs validated, per level.

    One panel per channel: the ratio on every recorded division (grey) and on the
    validated ones only (the channel's colour), POOLED per level with each
    position's ratio as a dot (``_draw_growth_per_division``), against the
    balanced-growth 1/ln2 ≈ 1.44 (``BALANCED_GROWTH_PER_DIVISION``).

    Unlike the division figures, which leave a refused level out, this one draws
    it — it is the evidence for the refusal — as an OPEN marker labelled
    "refused", with no per-position dots and no line through it. A level that
    does not grow (λ below ``_LAG_GROWTH_THRESHOLD``) has no ratio and is marked
    "no growth". Every validated rate carries ``DIVISION_VALIDATION_CAVEAT``: they
    are not calibrated at treated levels. Values: ``singlecell_division_summary``
    (pooled, unblanked here) and ``singlecell_division_validation`` (positions).

    With ``population`` a second row calibrates the counts: divisions
    per cell-hour ÷ the cell-number growth rate, recorded and validated, against 1
    — the division count that agrees with how fast the number of cells grew.
    Every level is drawn filled there, refused ones included: it is the check.

    In a split that follows a media switch the footnote also says the ratio
    includes the post-switch transient (``_SwitchWindow.growth_per_division_note``).
    """
    per_pos, pooled = _division_tables(tracks, dt_h, quiet=True, blank=False,
                                       population=population)
    if per_pos.empty or not per_pos["elong_div_balance_validated"].notna().any():
        logger.info("Division-coupling view skipped: no validated division "
                    "(no mask stack beside the lineage tables, or no division)")
        return []
    numeric = axis_is_numeric(per_pos)
    levels = _shared_levels(per_pos)
    channels = sorted(per_pos["channel"].astype(str).unique())
    calibrate = (
        "k_div_validated_over_cell_number" in pooled.columns
        and pooled["k_div_validated_over_cell_number"].notna().any()
    )
    n_rows = 2 if calibrate else 1
    fig, axes = plt.subplots(n_rows, len(channels),
                             figsize=(6.5 * len(channels), 5.0 * n_rows), squeeze=False)
    for ax, ch in zip(axes[0], channels, strict=True):
        sub = per_pos[per_pos["channel"].astype(str) == ch]
        pch = pooled[pooled["channel"].astype(str) == ch]
        refused = frozenset(pch.loc[pch["division_metrics_status"] == "refused", "level"])
        top = _ratio_axis_top(
            pch[["elong_div_balance", "elong_div_balance_validated"]].to_numpy(dtype=float))
        off: list[str] = []
        for col, label, colour in (
            ("elong_div_balance", "all recorded divisions", "#9A9A9A"),
            ("elong_div_balance_validated", "validated divisions",
             channel_colour(color_map, ch)),
        ):
            off += _draw_growth_per_division(ax, pch, sub, col, label, colour, levels,
                                             top, hollow_levels=refused)
        ax.set_ylim(0.0, top)
        if numeric and len(levels) > 1:
            lo, hi = float(levels[0]), float(levels[-1])
            ax.set_xlim(lo - 0.05 * (hi - lo), hi + 0.05 * (hi - lo))
        ax.axhline(BALANCED_GROWTH_PER_DIVISION, color="0.3", ls="--", lw=1.0,
                   label="balanced growth (1/ln2 ≈ 1.44)")
        ax.scatter([], [], s=12, color="0.45", alpha=0.45, linewidths=0,
                   label="one position")
        if refused:
            ax.plot([], [], "o", ms=7, color="0.3", mfc="none",
                    label="refused (open: no spread, no line)")
        if off:
            ax.text(0.98, 0.80, "beyond the axis (▲):\n" + "\n".join(off),
                    transform=ax.transAxes, ha="right", va="top", fontsize=7.5,
                    color="0.35")
        # A level that does not grow has no ratio to be refused: it says so once,
        # at the foot, rather than "refused" over an empty column.
        no_growth = pch.loc[pch["growth_per_division_note"].notna(), "level"].tolist()
        _mark_levels(ax, levels, [lvl for lvl in levels
                                  if lvl in refused and lvl not in no_growth],
                     "refused", at_top=True, colour="#B03A2E", numeric=numeric)
        _mark_levels(ax, levels, no_growth, "not interpretable\n(no growth)",
                     at_top=False, colour="0.35", numeric=numeric, stagger=True)
        _apply_plot_style(
            ax, xlabel=axis_label(axis),
            ylabel="Growth per division, λ ÷ (ln2 · k_div)",
            title=f"{channel_legend(color_map, ch)} — growth per division, recorded vs validated",
        )
        ax.legend(fontsize=7.5, loc="best")
    if calibrate:
        for ax, ch in zip(axes[1], channels, strict=True):
            _draw_division_calibration(ax, pooled, per_pos, ch, levels, numeric,
                                       channel_colour(color_map, ch), axis,
                                       title_label=channel_legend(color_map, ch))
    switch_note = switch.growth_per_division_note() if switch is not None else None
    note = _foot_note(fig, f"Caveat: {DIVISION_VALIDATION_CAVEAT}."
                      + (f" Also, {switch_note}." if switch_note else ""))
    fname = f"singlecell_filamentation_division_coupling_vs_{axis_slug(axis)}{suffix}.png"
    with active_footnote(note):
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
    top = max(_RATIO_AXIS_MIN_TOP,
              min(_RATIO_AXIS_HEADROOM * float(finite.max()) if finite.size else 0.0,
                  _RATIO_AXIS_MAX_TOP))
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
    ax.axhline(1.0, color="0.3", ls="--", lw=1.0,
               label="division count = cell-number growth rate")
    if off:
        ax.text(0.98, 0.80, "beyond the axis (▲):\n" + "\n".join(off),
                transform=ax.transAxes, ha="right", va="top", fontsize=7.5,
                color="0.35")
    not_growing = pch.loc[pch[CELL_NUMBER_METRIC] < _LAG_GROWTH_THRESHOLD, "level"].tolist()
    _mark_levels(ax, levels, not_growing, "not interpretable\n(no growth)",
                 at_top=False, colour="0.35", numeric=numeric, stagger=True)
    _apply_plot_style(
        ax, xlabel=axis_label(axis),
        ylabel="Divisions per cell-hour ÷ cell-number growth rate",
        title=f"{title_label or ch} — division counts against the cell-number growth rate",
    )
    ax.legend(fontsize=7.5, loc="best")


def _small_daughter_shares(frame: pd.DataFrame) -> pd.DataFrame:
    """``small_daughter_share`` (of the recorded divisions) and
    ``small_daughter_share_validated`` (of the validated ones), from the counts."""
    out = frame.copy()
    n_rec = pd.to_numeric(out["n_divisions"], errors="coerce")
    n_val = pd.to_numeric(out["n_divisions_validated"], errors="coerce")
    out["small_daughter_share"] = (
        pd.to_numeric(out["n_divisions_small_daughter"], errors="coerce")
        / n_rec.where(n_rec > 0)
    )
    out["small_daughter_share_validated"] = (
        pd.to_numeric(out["n_divisions_small_daughter_validated"], errors="coerce")
        / n_val.where(n_val > 0)
    )
    return out


def _small_daughter_note(pooled: pd.DataFrame) -> str | None:
    """The plain sentence a division figure carries about the small-daughter shape."""
    cols = ("n_divisions", "n_divisions_small_daughter",
            "n_divisions_validated", "n_divisions_small_daughter_validated")
    if pooled.empty or not set(cols) <= set(pooled.columns):
        return None
    n_rec, n_small, n_val, n_small_val = (
        pd.to_numeric(pooled[c], errors="coerce").sum(min_count=1) for c in cols
    )
    if pd.isna(n_rec) or n_rec <= 0 or pd.isna(n_small):
        return None
    text = (
        f"Recorded divisions with a small daughter (under {SMALL_DAUGHTER_MAX_SHARE:.0%} "
        f"of the mother's area, the other {LARGE_DAUGHTER_MIN_SHARE:.0%} or more): "
        f"{int(n_small)} of {int(n_rec)} ({n_small / n_rec:.1%})"
    )
    if pd.notna(n_val) and n_val > 0 and pd.notna(n_small_val):
        text += f"; {int(n_small_val)} of {int(n_val)} validated ({n_small_val / n_val:.1%})"
    return text + ". Counted, not removed."


def _division_summary(tracks: pd.DataFrame, dt_h: float) -> pd.DataFrame:
    """Per (channel, Cm, position) division-rate + generation-time table.

    Two division-rate estimates are computed for cross-validation (the review
    found the split-based GFP rate non-monotonic, a likely tracking-fragmentation
    artifact): ``rate_split`` = divisions ÷ observed cell-hours; ``rate_interdiv``
    = 1 ÷ median generation time. Elongation rate is the mean per-track signed
    growth.

    Divisions, cell-hours and the validation counts are taken from the split's
    frame f0 + ``_KDIV_SPLIT_START_FRAMES`` on (``divided_kdiv`` /
    ``n_frames_kdiv``): in the first frames only short, ungated tracks
    divide, while the hours cover too few cells.

    Division counts are taken over the tracks whose division could be OBSERVED
    (``division_observable`` — the lineage CSV carried a ``split`` column).
    A group with none of those reports ``n_divisions``/``rate_split`` as NaN, not
    0: an older CSV without the column is not evidence that nothing divided. Mixed old/current positions are handled per row, and the
    unknown-event tracks are counted separately rather than diluting the rate.

    Beside the raw count, the VALIDATED one: ``n_divisions_checked``
    divisions had all three criteria evaluated, ``n_divisions_validated`` passed
    them, and ``division_keep_fraction`` is their ratio. ``rate_split_validated``
    = ``rate_split`` × keep fraction — the raw rate scaled by the share of the
    checkable divisions that are real, so the censored ones at the window's end
    (whose re-merge window runs past it) neither count nor dilute.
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
        gen_times = pd.to_numeric(grp["gen_time_h"], errors="coerce").dropna()
        median_gen = float(gen_times.median()) if not gen_times.empty else float("nan")
        rate_interdiv = (
            1.0 / median_gen if median_gen and median_gen > 0 else float("nan")
        )
        elong = pd.to_numeric(grp["growth_rate"], errors="coerce").dropna()
        g_sum, g_n = _cell_frame_growth(obs if n_obs else grp)
        if n_obs:
            counts = division_validation_counts(obs[obs[div_col].astype(bool)])
        else:
            counts = dict.fromkeys(DIVISION_COUNT_COLUMNS, _NAN)
        n_chk = counts["n_divisions_checked"]
        keep = counts["n_divisions_validated"] / n_chk if n_chk and n_chk > 0 else _NAN
        rows.append({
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
            "rate_interdiv": rate_interdiv,
            "median_generation_time_h": median_gen,
            "elongation_rate": float(elong.mean()) if not elong.empty else float("nan"),
            "growth_rate_cell_frames": g_sum / g_n if g_n > 0 else _NAN,
            # The pooling terms of growth per division (`_division_tables`): a
            # level's ratio is pooled from these, never averaged over positions.
            "growth_window_sum": g_sum,
            "n_growth_windows": g_n,
            "cell_hours": cell_hours if n_obs else _NAN,
        })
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
    tracks: pd.DataFrame, dt_h: float, *, quiet: bool = False, blank: bool = True,
    population: pd.DataFrame | None = None,
    sparse_pairs: SparsePairs = frozenset(),
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The per-position and the pooled division tables, the refusal applied.

    ``sparse_pairs`` (the sparse-channel gate) stay in ``per_pos``,
    flagged ``sparse_excluded``, and are left out of every pooled number — the
    means over positions, the pooled k_div and the keep fraction the refusal
    judges, the reference level's included. A level whose only positions are
    sparse has no pooled row (its per-position rows carry no status).

    ``per_pos`` keeps every value (it is the evidence, and the coupling view's
    data) and carries the pooled status of its (channel, level); ``pooled``
    blanks ``_DIV_REFUSED_METRICS`` wherever the status is ``refused`` (unless
    ``blank=False``, for the figure that shows the refusal's evidence).

    **Growth per division is POOLED per level**, never averaged over positions:
    λ = the level's summed per-window growth ÷ its window count, k_div = its
    summed divisions ÷ its summed cell-hours (validated: each position's
    divisions × its keep fraction). A mean of per-position ratios lets one
    position with few divisions dominate, and with two or three positions a
    t-based CI of ratios is ~9× their SD (as the division-validation review
    found). Where the level's λ
    is below ``_LAG_GROWTH_THRESHOLD`` the population is not growing and the
    ratio is left blank with the reason in ``growth_per_division_note``.

    With ``population`` (``_population_row`` per position), each table also
    carries the cell-number growth rate and ``DIVISION_CALIBRATION_COLUMNS``: the
    division count ÷ that rate, per position and pooled (k_div pooled ÷ the
    positions' mean rate). Never blanked by a refusal — it is part of the evidence.
    """
    per_pos = _division_summary(tracks, dt_h)
    if per_pos.empty:
        return per_pos, per_pos
    per_pos = _merge_population(per_pos, population)
    per_pos["elong_div_balance"] = _elong_div_balance(
        per_pos["growth_rate_cell_frames"], per_pos["rate_split"])
    per_pos["elong_div_balance_validated"] = _elong_div_balance(
        per_pos["growth_rate_cell_frames"], per_pos["rate_split_validated"])
    _flag_excluded_rows(per_pos, sparse_pairs)
    #: What the pooled numbers are made of: every position but the sparse and
    #: the declared ones.
    poolable = per_pos[~(
        per_pos["sparse_excluded"] | per_pos["declared_excluded"]
        | per_pos["coupled_excluded"]
    )]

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
            rate_interdiv=("rate_interdiv", "mean"),
            median_generation_time_h=("median_generation_time_h", "mean"),
            elongation_rate=("elongation_rate", "mean"),
        )
        .reset_index()
        .sort_values(["channel", "level"])
        .reset_index(drop=True)
    )
    terms = poolable.assign(
        _val_div=poolable["n_divisions"] * poolable["division_keep_fraction"],
        _val_hours=poolable["cell_hours"].where(poolable["division_keep_fraction"].notna()),
    ).groupby(["channel", "level"])[
        ["growth_window_sum", "n_growth_windows", "n_divisions", "cell_hours",
         "_val_div", "_val_hours"]
    ].sum(min_count=1).reset_index()
    pooled = pooled.merge(terms.rename(columns={"n_divisions": "_div"}),
                          on=["channel", "level"], how="left")
    pooled["growth_rate_cell_frames"] = (
        pooled["growth_window_sum"] / pooled["n_growth_windows"].where(
            pooled["n_growth_windows"] > 0))
    pooled["k_div_pooled"] = pooled["_div"] / pooled["cell_hours"].where(
        pooled["cell_hours"] > 0)
    pooled["k_div_validated_pooled"] = pooled["_val_div"] / pooled["_val_hours"].where(
        pooled["_val_hours"] > 0)
    pooled = pooled.drop(columns=["growth_window_sum", "n_growth_windows", "_div",
                                  "cell_hours", "_val_div", "_val_hours"])
    if CELL_NUMBER_METRIC in per_pos.columns:
        cn = poolable.groupby(["channel", "level"])[CELL_NUMBER_METRIC].mean().rename(
            CELL_NUMBER_METRIC).reset_index()
        pooled = pooled.merge(cn, on=["channel", "level"], how="left")
        pooled["k_div_over_cell_number"] = _over_cell_number(
            pooled["k_div_pooled"], pooled[CELL_NUMBER_METRIC])
        pooled["k_div_validated_over_cell_number"] = _over_cell_number(
            pooled["k_div_validated_pooled"], pooled[CELL_NUMBER_METRIC])
    pooled["division_keep_fraction"] = pooled_keep_fraction(pooled)
    pooled = _small_daughter_shares(pooled)
    pooled["elong_div_balance"] = _elong_div_balance(
        pooled["growth_rate_cell_frames"], pooled["k_div_pooled"])
    pooled["elong_div_balance_validated"] = _elong_div_balance(
        pooled["growth_rate_cell_frames"], pooled["k_div_validated_pooled"])
    # No growth, no growth per division: at λ ≈ 0 the ratio is noise over a
    # handful of divisions (the auxotroph at Cm 0 in starvedDrug reads 5-16 on 20-250
    # divisions). The floor is this runner's own "growing" threshold.
    no_growth = pooled["growth_rate_cell_frames"] < _LAG_GROWTH_THRESHOLD
    pooled["growth_per_division_note"] = [
        (f"not interpretable (no growth): λ {lam:.3f} h⁻¹ is below "
         f"{_LAG_GROWTH_THRESHOLD:g} h⁻¹") if ng else None
        for lam, ng in zip(pooled["growth_rate_cell_frames"], no_growth, strict=True)
    ]
    pooled.loc[no_growth, ["elong_div_balance", "elong_div_balance_validated"]] = _NAN
    pooled = division_refusal(pooled)
    status_cols = ["reference_level", "reference_keep_fraction",
                   "division_metrics_status", "division_status_reason"]
    per_pos = per_pos.merge(
        pooled[["channel", "level", *status_cols, "growth_per_division_note"]],
        on=["channel", "level"], how="left",
    )
    refused = pooled["division_metrics_status"] == "refused"
    if blank:
        for col in _DIV_REFUSED_METRICS:
            pooled.loc[refused, col] = _NAN
    if not quiet:
        for _, row in pooled[refused].iterrows():
            logger.warning(
                "Division metrics refused for %s at level %s: %s", row["channel"],
                level_label(row["level"], prefix=""), row["division_status_reason"],
            )
    return per_pos, pooled


def _over_cell_number(rate: pd.Series, cell_number: pd.Series) -> pd.Series:
    """``rate`` ÷ the cell-number rate; NaN where that rate is not growing."""
    cn = pd.to_numeric(cell_number, errors="coerce")
    return pd.to_numeric(rate, errors="coerce") / cn.where(cn >= _LAG_GROWTH_THRESHOLD)


def _merge_population(per_pos: pd.DataFrame, population: pd.DataFrame | None) -> pd.DataFrame:
    """Per-position cell-number rate and the division counts over it."""
    if population is None or population.empty or CELL_NUMBER_METRIC not in population:
        return per_pos
    pop = population[["channel", "position", CELL_NUMBER_METRIC]].copy()
    pop["channel"] = pop["channel"].astype(str)
    out = per_pos.assign(channel=per_pos["channel"].astype(str)).merge(
        pop, on=["channel", "position"], how="left")
    out["k_div_over_cell_number"] = _over_cell_number(
        out["rate_split"], out[CELL_NUMBER_METRIC])
    out["k_div_validated_over_cell_number"] = _over_cell_number(
        out["rate_split_validated"], out[CELL_NUMBER_METRIC])
    return out


def _refused_note(per_pos: pd.DataFrame) -> str | None:
    """One line naming the (channel, level) pairs a division figure leaves out."""
    if "division_metrics_status" not in per_pos.columns:
        return None
    ref = per_pos[per_pos["division_metrics_status"] == "refused"]
    if ref.empty:
        return None
    parts = [
        f"{ch} at {', '.join(level_label(v, prefix='') for v in _shared_levels(g))}"
        for ch, g in ref.groupby(ref["channel"].astype(str))
    ]
    return ("Not drawn — division metrics refused by division validation (the "
            "reason is in division_status_reason): " + "; ".join(parts) + ".")


#: The division-rate figure's note where both lines are drawn (a note,
#: no rescale of either rate). In balanced growth divisions per
#: cell-hour equal λ and the doubling time is ln2 / λ, so the split line reads
#: ln2 x the interdivision line with no artefact; completed cycles favour short
#: ones, pulling it lower still.
_DIVISION_RATE_LN2_NOTE = (
    "The two rates differ by construction: in balanced growth the split rate "
    "(divisions ÷ tracked cell-hours) equals λ and the interdivision rate "
    "(1 ÷ median generation time) about λ/ln2, so the split line reads about "
    "ln2 ≈ 0.69 × the interdivision line, lower still since completed cycles "
    "favour short ones. Compare trends, not values."
)

#: The same figure's note on a categorical axis, where only the split rate is drawn.
_INTERDIV_NOT_DRAWN_NOTE = (
    "Interdivision rate not drawn: the axis is categorical; the split rate alone "
    "is shown."
)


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
    """Division rate (both estimates), generation time, and elongation/division.

    ``tracks`` are EVERY position's: ``singlecell_division_validation.csv`` is
    per position and keeps the ``sparse_pairs`` (flagged ``sparse_excluded``),
    while the summaries and every figure leave them out (
    ``_division_tables``).

    Writes the per (channel, Cm) summary CSVs and the vs-Cm plots (mean ± 95% CI
    across positions; growth per division is pooled per level with the positions
    as dots, see ``_division_tables``). A (channel, level) whose division metrics are REFUSED
    (``division_refusal``) is blank in the summaries and left out of
    the figures, which say so; ``singlecell_division_validation.csv`` keeps every
    per-position value beside the status, as the evidence.

    In a split that follows a media switch (``_switch_window``) growth per
    division is FLAGGED, not recomputed: ``switch_transient_note`` on the
    decoupling summary and a footnote on its figure say the split-level ratio
    includes the ``_SWITCH_TRANSIENT_H`` h after the switch, not steady state. Recomputing it over the later frames would move the division
    validation's keep fractions and refusal.
    """
    switch_note = switch.growth_per_division_note() if switch is not None else None
    per_pos, pooled = _division_tables(tracks, dt_h, population=population,
                                       sparse_pairs=sparse_pairs)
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
    note = _refused_note(per_pos)
    drawable = per_pos[(per_pos["division_metrics_status"] != "refused")
                       & ~per_pos["sparse_excluded"].astype(bool)
                       & ~per_pos["coupled_excluded"].astype(bool)]
    no_growth = pooled[pooled["growth_per_division_note"].notna()
                       & (pooled["division_metrics_status"] != "refused")]
    growth_note: str | None = None
    if not no_growth.empty:
        growth_note = "Growth per division not drawn (no growth, λ below {:g} h⁻¹): {}.".format(
            _LAG_GROWTH_THRESHOLD,
            "; ".join(f"{ch} at {level_label(lv, prefix='')}"
                      for ch, lv in zip(no_growth["channel"], no_growth["level"],
                                        strict=True)))

    all_levels = _shared_levels(per_pos)
    numeric_axis = axis_is_numeric(per_pos)
    small_note = _small_daughter_note(pooled)

    def _footer(fig: plt.Figure, extra: str | None = None) -> str | None:
        # A refused level is left out, but the axis still spans every level: an
        # autoscaled axis around the one level left (say level 0 alone) reads as
        # an experiment that had no other levels.
        if numeric_axis and len(all_levels) > 1:
            lo, hi = float(all_levels[0]), float(all_levels[-1])
            pad = 0.05 * (hi - lo)
            for ax_ in fig.axes:
                ax_.set_xlim(lo - pad, hi + pad)
        return _foot_note(fig, " ".join(t for t in (note, extra, small_note) if t))

    # Division rate: split vs interdivision, overlaid (validation).
    fig, ax = plt.subplots(figsize=(7, 5))
    levels = _shared_levels(drawable)
    interdiv_drawn = interdiv_skipped = False
    for ch in sorted(drawable["channel"].astype(str).unique()):
        sub = drawable[drawable["channel"].astype(str) == ch]
        colour = channel_colour(color_map, ch)
        _ci_line(ax, sub, "rate_split", f"{channel_legend(color_map, ch)} (split)", colour, levels)
        if not axis_is_numeric(sub):
            interdiv_skipped = True
            continue
        # Interdivision drawn dashed in a desaturated tone to distinguish methods.
        grp = sub.groupby("level")["rate_interdiv"]
        cms = np.array(sorted(sub["level"].unique()), dtype=float)
        means = grp.mean().reindex(cms).to_numpy(dtype=float)
        # No completed cycle at any level draws no point: no note about the line.
        interdiv_drawn |= bool(np.isfinite(means).any())
        ax.plot(
            cms, means, "s--", color=colour, alpha=0.55,
            label=f"{channel_legend(color_map, ch)} (interdivision)",
        )
    _apply_plot_style(
        ax, xlabel=axis_label(axis), ylabel="Division rate (h⁻¹)",
        y_from_zero=True,
        title=f"Division rate{axis_vs_phrase(axis)} — split vs interdivision",
    )
    ax.legend(fontsize=8)
    rate_note = " ".join(t for t in (
        _DIVISION_RATE_LN2_NOTE if interdiv_drawn else None,
        _INTERDIV_NOT_DRAWN_NOTE if interdiv_skipped else None,
    ) if t) or None
    with active_footnote(_footer(fig, rate_note)):
        _save_if_drawn(fig, ax, out / f"singlecell_division_rate_vs_{axis_slug(axis)}{suffix}.png", written)

    # Generation time vs Cm.
    if drawable["median_generation_time_h"].notna().any():
        fig, ax = plt.subplots(figsize=(7, 5))
        # Union over the rows THIS figure can draw, not over `per_pos`: each
        # channel drops its own NaN generation times, so equal coverage in the
        # summary can still diverge here.
        gen_eligible = drawable.dropna(subset=["median_generation_time_h"])
        gen_levels = _shared_levels(gen_eligible)
        for ch in sorted(gen_eligible["channel"].astype(str).unique()):
            sub = gen_eligible[gen_eligible["channel"].astype(str) == ch]
            if sub.empty:
                continue
            _ci_line(
                ax, sub, "median_generation_time_h", channel_legend(color_map, ch),
                channel_colour(color_map, ch), gen_levels,
            )
        _apply_plot_style(
            ax, xlabel=axis_label(axis), ylabel="Median generation time (h)",
            title=f"Generation time{axis_vs_phrase(axis)}",
        )
        ax.legend(fontsize=9)
        with active_footnote(_footer(fig)):
            _save_if_drawn(fig, ax, out / f"singlecell_generation_time_vs_{axis_slug(axis)}{suffix}.png", written)

    # Elongation ÷ division decoupling, as growth per recorded division:
    # λ / (ln2 · k_div). λ is `growth_rate_cell_frames`, the natural-log per-window
    # rate averaged over the same cell-frames `rate_split` counts hours of (it was
    # `elongation_rate`, the mean of per-track means, until division validation
    # landed), and
    # `rate_split` counts divisions per TRACKED cell-hour. In balanced growth each
    # division adds one cell, so divisions per cell-hour = λ and the ratio reads
    # 1/ln2 ≈ 1.44 (the tuning sweep corrected the earlier reference line, which
    # sat at 1);
    # above it, cells elongate without dividing. The column was renamed from the
    # old `elong_div_ratio` (λ / k_div, balanced = 1) so an old CSV cannot be read
    # as the new one.
    # Pooled per level (`_division_tables`), each position's ratio a dot; refused
    # and no-growth levels are not drawn (their pooled ratio is blank).
    if pooled["elong_div_balance"].notna().any():
        fig, ax = plt.subplots(figsize=(7, 5))
        top = _ratio_axis_top(pooled["elong_div_balance"].to_numpy(dtype=float))
        off: list[str] = []
        for ch in sorted(pooled["channel"].astype(str).unique()):
            pch = pooled[pooled["channel"].astype(str) == ch]
            if not pch["elong_div_balance"].notna().any():
                continue
            off += _draw_growth_per_division(
                ax, pch, drawable[drawable["channel"].astype(str) == ch],
                "elong_div_balance", ch, channel_colour(color_map, ch), all_levels, top,
            )
        ax.set_ylim(0.0, top)
        if off:
            ax.text(0.98, 0.80, "beyond the axis (▲):\n" + "\n".join(off),
                    transform=ax.transAxes, ha="right", va="top", fontsize=7.5,
                    color="0.35")
        ax.axhline(
            BALANCED_GROWTH_PER_DIVISION, color="#5A5A5A", linestyle="--", linewidth=1,
            label="balanced growth, every division recorded (1/ln2 ≈ 1.44)",
        )
        ax.scatter([], [], s=12, color="0.45", alpha=0.45, linewidths=0,
                   label="one position")
        _apply_plot_style(
            ax, xlabel=axis_label(axis),
            ylabel="Growth per recorded division, λ ÷ (ln2 · k_div)",
            title=f"Elongation–division decoupling{axis_vs_phrase(axis)}",
        )
        ax.legend(fontsize=8)
        with active_footnote(_footer(fig, " ".join(t for t in (
            growth_note,
            (switch_note[0].upper() + switch_note[1:] + ".") if switch_note else None,
        ) if t) or None)):
            _save_figure_atomic(
                fig, out / f"singlecell_elongation_division_decoupling{suffix}.png",
                dpi=PLOT_DPI,
            )
        plt.close(fig)
        written.append(f"singlecell_elongation_division_decoupling{suffix}.png")

    # Pooled summary CSVs (division + decoupling), raw and validated side by side.
    division_cols = [
        "channel", "level", "n_positions", "n_tracks", "n_tracks_division_observed",
        "n_divisions", *DIVISION_COUNT_COLUMNS, "division_keep_fraction",
        "small_daughter_share", "small_daughter_share_validated",
        "rate_split", "rate_split_validated", "rate_interdiv",
        "median_generation_time_h", "elongation_rate", "growth_rate_cell_frames",
        "k_div_pooled", "k_div_validated_pooled",
        *[c for c in (CELL_NUMBER_METRIC, *DIVISION_CALIBRATION_COLUMNS)
          if c in pooled.columns],
        "division_metrics_status", "division_status_reason",
        "reference_level", "reference_keep_fraction",
    ]
    save_csv_atomic(out / f"singlecell_division_summary{suffix}.csv", name_axis_columns(pooled[division_cols], axis), index=False)
    written.append(f"singlecell_division_summary{suffix}.csv")

    decoupling_summary = pooled[
        ["channel", "level", "elongation_rate", "growth_rate_cell_frames",
         "rate_split", "rate_split_validated", "k_div_pooled", "k_div_validated_pooled",
         "elong_div_balance", "elong_div_balance_validated", "growth_per_division_note",
         "division_metrics_status", "division_status_reason"]
    ].copy()
    decoupling_summary["switch_transient_note"] = switch_note
    save_csv_atomic(out / f"singlecell_decoupling_summary{suffix}.csv", name_axis_columns(decoupling_summary, axis), index=False)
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
# Every view below that rests on division EVENTS — mother→daughter heritability
# and its mixed-effects fit, heritability decay (D1), size homeostasis (D2), cycle
# completion and the growth-resumption lag (D3) — reads only cells whose cycle is
# bounded by VALIDATED divisions (the division-validation rule and its tuning
# sweep). Under Cm
# 45-60% of the sensitive prototroph's and 55-75% of the auxotroph's recorded
# divisions fail validation, so a cycle born from, or ending in, an artefact would
# otherwise enter every one of them. The user's decision (2026-09-30), "restrict +
# context + refuse":
#   RESTRICT — a cycle counts only when its birth AND end divisions are validated.
#     A track's END division is its own verdict (`division_check == "checked"`,
#     no `division_fail_*`); its BIRTH verdict is its MOTHER's end verdict, looked
#     up in the same (position, channel, split) table — a founder has none. A
#     mother whose pre-jump segment ends before its division reads as not divided
#     (the restriction every division count here uses), so its daughters' births
#     are not validated either.
#   CONTEXT — each estimate carries its keep fraction (validated ÷ recorded, over
#     the same units the view counts) beside it, and the per-(channel, level)
#     breakdown is written to `singlecell_cycle_validation`.
#   REFUSE — where division validation refuses a (channel, level)'s
#     division metrics in this split, that level's estimate is refused too, with
#     the same reason.
# Tracking and lineage are unchanged (the user's option 3).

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
    "validated cycles only: birth and end divisions both pass division "
    "validation"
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

    def __init__(self, switch_frame: int | None, end_frame: int | None, basis: str) -> None:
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
            f"this split follows a media switch at frame {self.switch_frame}, and this "
            f"split-level ratio includes its first {_SWITCH_TRANSIENT_H:g} h (to frame "
            f"{self.end_frame}), which need not be steady state (after a medium switch "
            "cells can divide while shrinking for hours): read it "
            "as a mixed value, or the split as a trajectory"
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
                return _SwitchWindow(None, None, (
                    "no medium switch in movies.timelapse_labels precedes this split"))
            sw = max(prior)
            end = sw + n_frames
            if end <= start_t:
                return _SwitchWindow(None, None, (
                    f"medium switch at frame {sw} (movies.timelapse_labels); its "
                    f"{_SWITCH_TRANSIENT_H:g} h transient ends at frame {end}, before "
                    f"this split's analysis window starts at frame {int(start_t)}: "
                    "nothing left out"))
            return _SwitchWindow(sw, end, (
                f"media switch at frame {sw} (movies.timelapse_labels): the first "
                f"{_SWITCH_TRANSIENT_H:g} h after it (to frame {end}) are a transient"))
    try:
        ranges = _resolve_split_ranges(config)
    except ValueError:
        ranges = []
    this = split_range_for_token(config, split_token) if ranges else None
    if this is None:
        if first_recorded_frame is None or not np.isfinite(first_recorded_frame):
            return _SwitchWindow(None, None, (
                f"split '{split_token}' has no range in splits.split_ranges and no "
                "recorded frame: no transient window applied"))
        start = int(first_recorded_frame)
        return _SwitchWindow(start, start + n_frames, (
            f"split '{split_token}' has no range in splits.split_ranges, so its "
            f"first recorded frame ({start}) is taken as a media switch"))
    start = int(this[0])
    if start <= min(lo for _name, lo, _hi in ranges):
        return _SwitchWindow(None, None, "first split: no media switch precedes it")
    return _SwitchWindow(start, start + n_frames, (
        f"media switch at frame {start} (this split's start in splits.split_ranges; "
        "no movies.timelapse_labels to say where the medium switched), so every "
        "split after the first is treated as following a switch, and its first "
        f"{_SWITCH_TRANSIENT_H:g} h "
        f"(to frame {start + n_frames}) as a transient"))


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
    """Each track's cycle verdict, keyed within its (channel, position).

    Adds ``end_division_valid`` (the track's own division passed validation),
    ``birth_division_recorded`` (its mother is a row of the same table, divided,
    and — where the table names daughters — named this track),
    ``birth_division_checked`` (that division's three criteria were evaluated:
    not censored at the window's end, not unverifiable, not unvalidated),
    ``birth_division_valid`` (it passed: the MOTHER's end verdict),
    ``cycle_checkable`` (a recorded full cycle whose birth and end divisions were
    both checked) and ``cycle_validated`` (both passed). A founder has no birth
    division. Keep fractions are validated ÷ CHECKABLE, as the division
    validation's is validated ÷ checked: a division censored by the window's end is a loss to
    the window, not to validation, and is counted apart.

    A mother whose pre-jump segment is missing from the table (shorter than a
    growth window after an area jump: ``segment_index`` −1, dropped by
    ``restore_track_identity``) is not a row here, so her daughters have no
    recorded birth — division validation never counts her division
    either. On
    20250612 ``poor`` that is ~25% of GFP's full cycles.
    """
    t = tracks.copy()
    t["end_division_valid"] = _end_division_valid(t)
    end_checked = (t["divided"].astype(bool) & (t["division_check"] == "checked")
                   if {"divided", "division_check"} <= set(t.columns)
                   else pd.Series(False, index=t.index))
    if t.empty or "mother_id" not in t.columns:
        for col in ("birth_division_recorded", "birth_division_checked",
                    "birth_division_valid", "cycle_checkable", "cycle_validated",
                    "descendant_recorded", "descendant_checkable",
                    "descendant_validated"):
            t[col] = False
        return t
    keys = [c for c in ("channel", "position") if c in t.columns]
    named_cols = [c for c in ("trackID_d1", "trackID_d2") if c in t.columns]
    mothers = t[[*keys, "trackID", "divided", "end_division_valid", *named_cols]].rename(
        columns={"trackID": "mother_id", "divided": "_m_divided",
                 "end_division_valid": "_m_valid",
                 **{c: f"_m_{c}" for c in named_cols}})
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
    recorded = (has_mother & m["_m_divided"].astype("boolean").fillna(False).astype(bool)
                & named)
    valid = recorded & m["_m_valid"].astype("boolean").fillna(False).astype(bool)
    checked = recorded & m["_m_checked"].astype("boolean").fillna(False).astype(bool)
    t["birth_division_recorded"] = recorded.to_numpy()
    t["birth_division_checked"] = checked.to_numpy()
    t["birth_division_valid"] = valid.to_numpy()
    full = (t["full_cycle"].astype(bool) if "full_cycle" in t.columns
            else pd.Series(False, index=t.index))
    t["cycle_checkable"] = full & t["birth_division_checked"] & end_checked
    t["cycle_validated"] = full & t["birth_division_valid"] & t["end_division_valid"]
    # A DESCENDANT (the daughter of a heritability pair, the last track of a decay
    # chain) needs a validated birth, and its own division validated only if it divides:
    # requiring it to complete a cycle selected daughters that outlived loss, exit and
    # the window end, and inflated heritability r by 0.06-0.23 in starvedDrug on 20250612 /
    # 20250529 while leaving rich and poor 0-60 pairs (the validated-cycles follow-up,
    # 2026-10-06). A daughter that never divides carries no division to be an
    # artefact.
    divided = (t["divided"].astype(bool) if "divided" in t.columns
               else pd.Series(False, index=t.index))
    t["descendant_recorded"] = t["birth_division_recorded"]
    t["descendant_checkable"] = t["birth_division_checked"] & (~divided | end_checked)
    t["descendant_validated"] = t["birth_division_valid"] & (
        ~divided | t["end_division_valid"])
    return t


def _division_status(tracks: pd.DataFrame, dt_h: float) -> pd.DataFrame:
    """The division validation's verdict per (channel, level) in this split — what every cycle view inherits.

    ``channel`` (str), ``level``, ``division_metrics_status`` and
    ``division_status_reason``, from the same ``_division_tables`` the division
    rates are refused by. Empty when the tracks cannot express a division at all.
    """
    cols = ["channel", "level", "division_metrics_status", "division_status_reason"]
    need = {"channel", "level", "position", "divided", "n_frames", "gen_time_h",
            "growth_rate"}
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
    sel = status[(status["channel"].astype(str) == channel)
                 & (status["division_metrics_status"] == "refused")]
    return list(sel["level"])


def _level_mask(df: pd.DataFrame, levels: list[Any]) -> pd.Series:
    """Rows whose level is one of ``levels`` — by equality, never by coercion."""
    if not levels or "level" not in df.columns:
        return pd.Series(False, index=df.index)
    return df["level"].isin(levels)


def _refused_rows(df: pd.DataFrame, refused_by_channel: dict[str, list[Any]]) -> pd.Series:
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
            "by division validation; the reasons are in singlecell_division_summary")
    if not validation_ran and n_used == 0:
        return "unvalidated", (
            f"divisions could not be validated (no {DIVISION_MASK_FILE} mask stack, or "
            "no labelID/bounding-box columns, beside the lineage table): this view "
            "reads validated cycles only")
    left_out = (f"; levels refused by division validation left out: {_levels_text(refused)}"
                if refused else "")
    counts = (f"{n_used} validated of {n_checkable} checkable ({n_recorded} recorded) "
              f"{unit}")
    if n_used < n_min:
        return "insufficient", f"fewer than {n_min} validated {unit}: {counts}" + left_out
    return "ok", counts + left_out


def _keep(n_valid: float, n_recorded: float) -> float:
    return float(n_valid) / float(n_recorded) if n_recorded and n_recorded > 0 else _NAN


# The share of the level span one character of a "refused" block needs between
# two labelled levels for the blocks to sit side by side on one tier: an
# 8-character block ("refused:", "mCherry") is ~30 pt at 7 pt type, an edge
# block, aligned inward, needs 1.5 widths of room, and the 7-inch figure has
# ~400 pt of axes, so 8 characters need a fifth of the span.
_REFUSED_LABEL_SPAN_PER_CHAR = 0.025
_REFUSED_LABEL_MAX_TIERS = 4


def _mark_refused(ax: plt.Axes, levels: list[Any],
                  refused_by_channel: dict[str, list[Any]], *, numeric: bool) -> None:
    """Label each level whose division metrics are refused.

    One block per level: "refused:" over the names of the channels refused
    there, one per line, so a level is labelled once however many channels it
    refuses. Where labelled levels sit closer than the widest block needs
    (``_REFUSED_LABEL_SPAN_PER_CHAR`` of the span per character), neighbouring
    blocks drop to alternate tiers, a whole block apart, so they do not
    overprint. The rule reads the levels and names only, never the
    drawn geometry, which the callers' layout changes afterwards.

    Args:
        ax: The axes to label.
        levels: Every level on the axis, in axis order.
        refused_by_channel: Each channel's refused levels.
        numeric: Whether the axis is numeric (a level's x is its value) or
            categorical (a level's x is its index in ``levels``).
    """
    marked = [lvl for lvl in levels
              if any(lvl in refused for refused in refused_by_channel.values())]
    if not marked:
        return
    blocks = {lvl: "\n".join(["refused:"] + [
        ch for ch, refused in refused_by_channel.items() if lvl in refused])
        for lvl in marked}
    tiers = 1

    def _x(lvl: Any) -> float:
        return float(lvl) if numeric else float(levels.index(lvl))

    span = _x(levels[-1]) - _x(levels[0])
    if len(marked) > 1 and span > 0:
        min_gap = min(_x(b) - _x(a) for a, b in itertools.pairwise(marked)) / span
        widest = max(len(line) for text in blocks.values()
                     for line in text.split("\n"))
        needed = _REFUSED_LABEL_SPAN_PER_CHAR * widest
        while tiers < _REFUSED_LABEL_MAX_TIERS and tiers * min_gap < needed:
            tiers += 1
    block_lines = max(text.count("\n") + 1 for text in blocks.values())
    for i, lvl in enumerate(marked):
        _mark_levels(ax, levels, [lvl], blocks[lvl], at_top=True, colour="#B03A2E",
                     numeric=numeric, row=(i % tiers) * block_lines)


def _cycle_footnote(refused_by_channel: dict[str, list[Any]], *extra: str | None) -> str:
    """One footnote: the basis, the refused levels left out, and any extra note."""
    parts = [CYCLE_VALIDATION_NOTE[0].upper() + CYCLE_VALIDATION_NOTE[1:] + "."]
    refused = [f"{ch} at {_levels_text(lv)}" for ch, lv in refused_by_channel.items() if lv]
    if refused:
        parts.append("Left out — division metrics refused by division validation: "
                     + "; ".join(refused) + ".")
    parts += [e for e in extra if e]
    return " ".join(parts)


def _foot_note(fig: plt.Figure, text: str | None) -> str | None:
    """Lay *fig* out and return *text* broken into lines that fit its width, for
    `active_footnote` around the save. The stamped caption is the one text at the
    figure's foot, so the note joins the line naming a chamber the gate left out
    instead of printing over it; the caption takes its own room below
    the axes when the figure is saved."""
    fig.tight_layout()
    return wrap_footnote(fig, text)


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
    t["_transient_cycle"] = (t["full_cycle"].astype(bool)
                             & switch.in_transient(t["birth_frame"]))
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
        pc = pairs.assign(channel=pairs["channel"].astype(str)).groupby(
            ["channel", "level"], dropna=False).agg(
            n_pairs_recorded=("pair_recorded", "sum"),
            n_pairs_checkable=("pair_checkable", "sum"),
            n_pairs_validated=("pair_validated", "sum")).reset_index()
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
            _keep(v, c) for v, c in zip(grouped[n_valid], grouped[n_chk], strict=True)]
    grouped["switch_frame"] = switch.switch_frame
    grouped["switch_transient_end_frame"] = switch.end_frame
    grouped["switch_transient_basis"] = switch.basis
    if status is not None and not status.empty:
        grouped = grouped.merge(status, on=["channel", "level"], how="left")
    else:
        grouped["division_metrics_status"] = None
        grouped["division_status_reason"] = None
    name = f"singlecell_cycle_validation{suffix}.csv"
    save_csv_atomic(out / name, name_axis_columns(
        grouped.sort_values(["channel", "level"]), axis), index=False)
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
    recorded = (kept["pair_recorded"].astype(bool) if "pair_recorded" in kept.columns
                else pd.Series(False, index=kept.index))
    valid = (kept["pair_validated"].astype(bool) if "pair_validated" in kept.columns
             else pd.Series(False, index=kept.index))
    checkable = (kept["pair_checkable"].astype(bool) if "pair_checkable" in kept.columns
                 else pd.Series(False, index=kept.index))
    used = kept[valid]
    n_rec, n_chk = int(recorded.sum()), int(checkable.sum())
    view_status, reason = _pooled_view_status(
        unit="mother→daughter pairs", n_used=len(used), n_checkable=n_chk,
        n_recorded=n_rec, n_min=n_min, refused=refused, all_levels=all_levels,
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
        sub, gate = _pair_gate(df, ch, status=status, tracks=tracks,
                               n_min=_CYCLE_MIN_UNITS)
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
        rows.append({
            "channel": ch,
            "n_pairs": int(x.size),
            "pearson_r": float(pr),
            "pearson_p": float(pp),
            "spearman_r": float(sr),
            "spearman_p": float(sp),
            **gate,
        })
        if gate["status"] != "ok":
            logger.info("Heritability for %s not estimated: %s", ch, gate["status_reason"])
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
            title=(f"{channel_legend(color_map, ch)} growth heritability\n"
                   f"{_pearson_caption(pr, x.size)}; keep {gate['pair_keep_fraction']:.2f}"),
        )
        fname = f"singlecell_heritability_{ch}{suffix}.png"
        with active_footnote(_foot_note(fig, _cycle_footnote({ch: refused}))):
            _save_figure_atomic(fig, out / fname, dpi=PLOT_DPI)
        plt.close(fig)
        written.append(fname)

    if rows:
        save_csv_atomic(out / f"singlecell_heritability_summary{suffix}.csv", pd.DataFrame(rows).sort_values("channel"), index=False)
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
        return "\nrandom-intercept variance not estimated: SE/CI not MLEs"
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
    """Hierarchical heritability (review §1.4): mother→daughter growth regression
    with a random intercept per position (pairs nested in positions nested in dose).

    The plain Pearson/Spearman heritability in ``_plot_heritability`` pools every
    mother→daughter pair as if independent, but pairs within a position share a
    microenvironment and a single Cm dose, so the pooled correlation conflates
    *heritability* with *between-position* structure. A mixed-effects model
    ``daughter_gr ~ mother_gr + (1 | position)`` estimates the fixed mother→daughter
    slope (the heritability coefficient) while crediting *position* — not the
    individual pair — as the replication unit, so the slope keeps a proper standard
    error. Each position carries exactly one dose (cm is constant within a position),
    so a random *intercept* per position is the identifiable term; a random
    mother-slope within position is not. Writes a per-channel summary CSV
    (fixed slope + 95% CI + p, random-intercept variance, n) and a per-channel
    fitted overlay (mother→daughter scatter + the fixed-effect line with a 95% CI
    band from the fixed-effect covariance). Best-effort and metric-independent
    (always the signed per-track growth); returns the written filenames.

    The pairs are ``_plot_heritability``'s: validated cycles only, refused levels
    left out, with the same ``n_pairs_recorded`` /
    ``pair_keep_fraction`` / ``status`` columns. A channel that cannot be fitted
    keeps a row with blank estimates and the reason.
    """
    if pairs.empty:
        return []
    df = pairs.dropna(subset=["mother_gr", "daughter_gr", "position"]).copy()
    if df.empty:
        return []
    written: list[str] = []
    rows: list[dict[str, Any]] = []
    for ch in sorted(df["channel"].astype(str).unique()):
        sub, gate = _pair_gate(df, ch, status=status, tracks=tracks,
                               n_min=_MIXED_MIN_PAIRS)
        refused = gate.pop("_refused")
        # Need _MIXED_MIN_POSITIONS positions and enough pairs for a stable
        # random-intercept fit.
        if gate["status"] == "ok" and sub["position"].nunique() < _MIXED_MIN_POSITIONS:
            gate["status"], gate["status_reason"] = "insufficient", (
                f"validated pairs at {sub['position'].nunique()} position(s): a "
                f"random intercept per position needs at least {_MIXED_MIN_POSITIONS}")
        if gate["status"] != "ok":
            logger.info("Heritability mixed-effects skipped for %s: %s", ch,
                        gate["status_reason"])
            rows.append({"channel": ch, "n_pairs": int(len(sub)),
                         "n_positions": int(sub["position"].nunique()), **gate})
            continue
        data = sub[["daughter_gr", "mother_gr", "position"]].copy()
        try:
            model = smf.mixedlm(
                "daughter_gr ~ mother_gr", data, groups=data["position"]
            )
            result, optimiser = _fit_random_intercept(model)
        except Exception as exc:  # noqa: BLE001 - besteffort
            logger.warning(
                "Heritability mixed-effects fit failed for %s: %s", ch, exc
            )
            # Keep the channel's row, as every other cannot-fit path does: its
            # counts stand, the estimates stay blank and the error is the
            # reason.
            detail = " ".join(str(exc).split())
            gate["status"] = "failed"
            gate["status_reason"] = (
                f"the mixed-effects fit raised {type(exc).__name__}"
                + (f": {detail}" if detail else "")
            )
            rows.append({"channel": ch, "n_pairs": int(len(data)),
                         "n_positions": int(data["position"].nunique()), **gate})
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
        rows.append({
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
                if boundary else
                "the random-intercept variance was not estimated (every "
                "optimiser stayed at its start); the slope is a point estimate "
                "only, its SE/CI/p are not MLEs"
                if at_start else ""
            ),
            "converged": bool(getattr(result, "converged", False)),
            **gate,
        })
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
                "is 0 after retrying every optimiser — the model has degenerated "
                "to OLS, so the slope stands but its SE/CI/p treat %d pairs "
                "across %d positions as independent.",
                ch, len(data), data["position"].nunique(),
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
        beta = np.array([
            float(result.params.get("Intercept", 0.0)),
            float(result.params.get("mother_gr", 0.0)),
        ])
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
                + _heritability_degenerate_note(
                    boundary=boundary, at_start=at_start
                )
            ),
        )
        fname = f"singlecell_heritability_mixed_effects_{ch}{suffix}.png"
        with active_footnote(_foot_note(fig, _cycle_footnote({ch: refused}))):
            _save_figure_atomic(fig, out / fname, dpi=PLOT_DPI)
        plt.close(fig)
        written.append(fname)

    if rows:
        save_csv_atomic(out / f"singlecell_heritability_mixed_effects_summary{suffix}.csv", pd.DataFrame(rows).sort_values("channel"), index=False)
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
        _ci_line(ax, sub, "median_intensity", channel_legend(color_map, ch), channel_colour(color_map, ch), levels)
    _apply_plot_style(
        ax, xlabel=axis_label(axis), ylabel="Median fluorescence intensity (a.u.)",
        title=f"Fluorescence intensity{axis_vs_phrase(axis)}",
    )
    ax.legend(fontsize=9)
    fig.tight_layout()
    _save_if_drawn(fig, ax, out / f"singlecell_intensity_vs_{axis_slug(axis)}{suffix}.png", written)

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
        save_csv_atomic(out / f"singlecell_intensity_summary{suffix}.csv", name_axis_columns(pd.DataFrame(rows).sort_values(["channel", "level"]), axis), index=False)
        written.append(f"singlecell_intensity_summary{suffix}.csv")
    return written


#: Said on the face of every reporter figure and in the summary's
#: ``bleed_through_correction`` column: a reporter's reading in a cell also carries
#: the other reporter's light and the chamber's, and no correction for the first
#: exists. No background is chosen, so each is drawn.
_NO_BLEED_THROUGH_NOTE = (
    "no bleed-through correction; the panels use different backgrounds, "
    "none is established as right"
)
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
        "n": int(v.size), "median": med, "q25": q25, "q75": q75,
        "iqr": q75 - q25, "mad": mad,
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
            "reporter": reporter, "channel": channel, "level": level,
            "position": position, "n": int(len(grp)),
            "median_raw": float(grp["raw"].median()),
            **{f"median_{_background_value_column(bg)}": float(
                grp[_background_value_column(bg)].median())
               for bg in REPORTER_BACKGROUNDS},
        }
        for bg in REPORTER_BACKGROUNDS:
            spread = _expression_spread(
                grp[expression_value_column(bg)].to_numpy(dtype=float))
            row.update({f"{stat}_minus_{bg}": value
                        for stat, value in spread.items()})
        rows.append(row)
    table = pd.DataFrame(rows)
    if table.empty:
        return table
    _flag_excluded_rows(table, sparse_pairs)
    table["reporter_excluded"] = reporter_row_mask(
        table, reporter_excluded).to_numpy()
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
    pooled.columns = [
        "median_" + c.removeprefix("expression_") for c in pooled.columns
    ]
    out = pooled.copy()
    out.insert(0, "n_positions", grp["position"].nunique())
    out.insert(0, "n_cells", grp.size())
    per_pos = (
        df.groupby([*keys, "position"])[_EXPRESSION_MINUS_COLUMNS]
        .median().reset_index()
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
    for pos, sub in per_pos[["position", "frame"]].drop_duplicates().groupby("position"):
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
        if out_rows.any() else pd.Series(dtype=int)
    )
    return df[~out_rows], n_out


#: The split record's key for the reporter files that split owes.
_REPORTER_VIEWS_KEY = "reporter_views"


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
        if not every.empty and "reporter" in every.columns else pd.DataFrame()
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

    Per reporter channel: a time course per level (``..._over_time``), the level
    medians against the grouping axis (``..._vs_<axis>``), expression against the
    cell's growth (``..._vs_growth``), and one summary table. EVERY view carries
    every subtraction, the cell minus each of `REPORTER_BACKGROUNDS` (gap, outside,
    local), side by side, because none is established as right and each ranks the
    levels differently. There is no
    bleed-through correction, said on every figure face and recorded in the
    summary. Per-level statistics, so they are drawn on a categorical axis too.

    A position in ``reporter_excluded`` leaves every pooled one of
    these; the per-position summary keeps its row, flagged, unless every
    position is out, when nothing is written. The time course and the summary
    count, per level, how many
    positions were left out that way (``n_positions_reporter_excluded``); the
    figures name them (`active_reporter_exclusions`, set by the caller).

    ``bucket`` is the UNGATED rows: the per-position summary
    (``singlecell_expression_positions``) keeps every position, flagged,
    and every pooled view reads ``bucket`` minus the ``sparse_pairs`` rows.
    """
    if bucket.empty or "reporter" not in bucket.columns:
        return []
    df = bucket.dropna(subset=["level"]).copy()
    if df.empty:
        return []
    # The bleed-through note rides the foot caption's one door, so it never
    # overprints the exclusion lines beside it.
    with active_footnote(_NO_BLEED_THROUGH_NOTE):
        return _draw_reporter_expression(
            df, axis, out, color_map, suffix=suffix, frame_minutes=frame_minutes,
            dt_h=dt_h, reporter_excluded=reporter_excluded,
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
        save_csv_atomic(out / positions_name, name_axis_columns(per_position, axis),
                        index=False)
        written.append(positions_name)
    df, n_out = _pooled_reporter_rows(df, sparse_pairs, reporter_excluded)
    pooled_keys = set(zip(df["reporter"], df["level"], strict=True))
    for key in n_out.index:
        if key not in pooled_keys:
            name, lvl = key
            logger.warning(
                "Reporter %s, %s: every position's reporter readout is declared "
                "out (acquisition.reporter_excluded_positions) — no pooled row",
                name, level_text(lvl, axis),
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
        fig, axes = plt.subplots(1, len(REPORTER_BACKGROUNDS),
                                 figsize=(6 * len(REPORTER_BACKGROUNDS), 5))
        for panel, bg in zip(axes, REPORTER_BACKGROUNDS, strict=True):
            for lvl in levels:
                sub = course[course["level"] == lvl].sort_values("hours")
                if sub.empty:
                    continue
                x = sub["hours"].to_numpy(dtype=float)
                y = sub[f"position_mean_minus_{bg}"].to_numpy(dtype=float)
                ci = np.nan_to_num(
                    sub[f"position_ci95_minus_{bg}"].to_numpy(dtype=float))
                panel.plot(x, y, "-", color=colours[lvl], label=level_text(lvl, axis))
                panel.fill_between(x, y - ci, y + ci, color=colours[lvl], alpha=0.2,
                                   linewidth=0)
            panel.axhline(0.0, color="#bbbbbb", linewidth=0.6)
            _apply_plot_style(
                panel, xlabel="Time (h)",
                ylabel="Reporter expression (a.u.)" if panel is axes[0] else None,
                title=f"{name} {_BACKGROUND_PANELS[bg]}", y_from_zero=False,
            )
        axes[0].legend(fontsize=8)
        fig.suptitle(f"{name} reporter over time{axis_vs_phrase(axis)}", fontsize=11)
        fig.tight_layout(rect=(0, 0.03, 1, 0.96))
        _save_if_drawn(fig, axes[0], out / f"singlecell_expression_{name}_over_time{suffix}.png",
                       written)
        course_name = f"singlecell_expression_{name}_over_time{suffix}.csv"
        save_csv_atomic(out / course_name, name_axis_columns(course, axis), index=False)
        written.append(course_name)

        # (b) level medians against the axis, mean ± 95% CI across positions.
        per_pos = (
            rdf.groupby(["level", "position"])[_EXPRESSION_MINUS_COLUMNS]
            .median().reset_index()
        )
        # Each background on its own y scale: one can sit hundreds of counts
        # off the others and would flatten them on a shared axis.
        fig, axes = plt.subplots(1, len(REPORTER_BACKGROUNDS),
                                 figsize=(6 * len(REPORTER_BACKGROUNDS), 5))
        for panel, bg in zip(axes, REPORTER_BACKGROUNDS, strict=True):
            _ci_line(panel, per_pos, expression_value_column(bg), name,
                     channel_colour(color_map, name), levels)
            panel.axhline(0.0, color="#bbbbbb", linewidth=0.6)
            _apply_plot_style(
                panel, xlabel=axis_label(axis),
                ylabel="Median reporter expression (a.u.)" if panel is axes[0] else None,
                title=f"{name} {_BACKGROUND_PANELS[bg]}", y_from_zero=False,
            )
        fig.suptitle(f"{name} reporter{axis_vs_phrase(axis)}", fontsize=11)
        fig.tight_layout(rect=(0, 0.03, 1, 0.96))
        _save_if_drawn(fig, axes[0], out / f"singlecell_expression_{name}_vs_{axis_slug(axis)}{suffix}.png",
                       written)

        # (c) expression against the cell's growth, a hexbin per background.
        gdf = rdf.dropna(subset=["growth"])
        if len(gdf) >= 3:
            fig, axes = plt.subplots(1, len(REPORTER_BACKGROUNDS),
                                     figsize=(6 * len(REPORTER_BACKGROUNDS), 5),
                                     sharey=True)  # growth on every panel's y
            for panel, bg in zip(axes, REPORTER_BACKGROUNDS, strict=True):
                col = expression_value_column(bg)
                ok = gdf[col].notna()
                x = gdf.loc[ok, col].to_numpy(dtype=float)
                y = gdf.loc[ok, "growth"].to_numpy(dtype=float)
                pr, _sr, n = _correlations(x, y)
                if x.size:
                    hb = panel.hexbin(x, y, gridsize=40, cmap="viridis", mincnt=1,
                                      bins="log")
                    fig.colorbar(hb, ax=panel, label="Cell-frames (log scale)")
                panel.axhline(0.0, color="#bbbbbb", linewidth=0.6)
                _apply_plot_style(
                    panel, xlabel="Reporter expression (a.u.)",
                    ylabel="Per-window growth (h⁻¹, signed)" if panel is axes[0] else None,
                    y_from_zero=True,
                    title=f"{name} {_BACKGROUND_PANELS[bg]}\n{_pearson_caption(pr, n)}",
                )
            fig.suptitle(f"{name} reporter vs growth", fontsize=11)
            fig.tight_layout(rect=(0, 0.03, 1, 0.96))
            _save_if_drawn(fig, axes[0], out / f"singlecell_expression_{name}_vs_growth{suffix}.png",
                           written)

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
                **{f"median_{_background_value_column(bg)}": float(
                    grp[_background_value_column(bg)].median())
                   for bg in REPORTER_BACKGROUNDS},
            }
            level_medians = per_pos[per_pos["level"] == lvl]
            for bg in REPORTER_BACKGROUNDS:
                col = expression_value_column(bg)
                vals = grp[col].to_numpy(dtype=float)
                row[f"median_minus_{bg}"] = float(np.nanmedian(vals)) if np.isfinite(vals).any() else float("nan")
                row[f"mean_minus_{bg}"] = float(np.nanmean(vals)) if np.isfinite(vals).any() else float("nan")
                # The width beside the centre, and the range of the
                # positions' medians, so a between-position spread wider than a
                # between-level difference reads off this row.
                spread = _expression_spread(vals)
                row[f"n_minus_{bg}"] = spread["n"]
                row.update({f"{stat}_minus_{bg}": spread[stat]
                            for stat in _SPREAD_STATS})
                medians = level_medians[col].to_numpy(dtype=float)
                medians = medians[np.isfinite(medians)]
                row[f"position_median_min_minus_{bg}"] = (
                    float(medians.min()) if medians.size else _NAN)
                row[f"position_median_max_minus_{bg}"] = (
                    float(medians.max()) if medians.size else _NAN)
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
#: bleed-through and maturation notes.
_TOTAL_FLUORESCENCE_NOTE = (
    "total = (cell mean - background) x mask area (counts µm²); a lineage's sum is "
    "over its descendants still tracked on their pre-jump segment, so it drops when "
    "a branch leaves through the exit, is lost or is jump-gated (bottom row: the "
    "founders still summed, and the untracked share of their branches, a lost "
    "branch counted once); the rate is d(total)/dt along each cell's track, never "
    "across a division, a derivative of a noisy reading"
)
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
    ("lineages_tracked_share", "Share of founders",
     "Founders with a tracked descendant"),
    ("lineage_untracked_share", "Share of their branches",
     "Untracked share of the summed lineages"),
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
    out = pd.DataFrame({
        "n_positions": grp["position"].nunique(),
        "hours": grp["hours"].mean(),
        "n_lineages": grp["n_lineages"].sum(),
        "n_lineages_tracked": grp["n_lineages_tracked"].sum(),
        "n_lineage_cells_tracked": grp["n_lineage_cells_tracked"].sum(),
        "n_lineage_branches_untracked": grp["n_lineage_branches_untracked"].sum(),
    })
    # Pooled over the positions' founders, the sums behind them.
    out["lineages_tracked_share"] = [
        n / d if d > 0 else _NAN
        for n, d in zip(out["n_lineages_tracked"], out["n_lineages"], strict=True)
    ]
    out["lineage_untracked_share"] = [
        _untracked_share(u, c)
        for u, c in zip(out["n_lineage_branches_untracked"],
                        out["n_lineage_cells_tracked"], strict=True)
    ]
    for bg in REPORTER_BACKGROUNDS:
        out[f"n_lineages_tracked_minus_{bg}"] = grp[
            f"n_lineages_tracked_minus_{bg}"].sum()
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
    ``n_positions_reporter_excluded``. The foot caption carries what total means,
    the bleed-through note and the maturation note.
    """
    if bucket.empty or "reporter" not in bucket.columns:
        return []
    df, n_out = _pooled_reporter_rows(bucket, frozenset(), reporter_excluded)
    if df.empty:
        return []
    note = "\n".join(
        line
        for text in (_TOTAL_FLUORESCENCE_NOTE, _NO_BLEED_THROUGH_NOTE, MATURATION_NOTE)
        for line in textwrap.wrap(text, _TOTAL_NOTE_WIDTH)
    )
    written: list[str] = []
    levels = _shared_levels(df)
    colours = level_colours(levels)
    with active_footnote(note):
        for name in sorted(df["reporter"].astype(str).unique()):
            course = _total_fluorescence_course(
                df[df["reporter"].astype(str) == name])
            course["n_positions_reporter_excluded"] = [
                int(n_out.get((name, lvl), 0)) for lvl in course["level"]
            ]
            n_rows = len(_TOTAL_ROWS) + 1
            n_cols = max(len(REPORTER_BACKGROUNDS), len(_TOTAL_MEMBERSHIP))
            fig, axes = plt.subplots(n_rows, n_cols, figsize=(6 * n_cols, 12),
                                     sharex=True)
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
                            sub[f"position_ci95_{col}"].to_numpy(dtype=float))
                        panel.plot(x, y, "-", color=colours[lvl],
                                   label=level_text(lvl, axis))
                        panel.fill_between(x, y - ci, y + ci, color=colours[lvl],
                                           alpha=0.2, linewidth=0)
                    panel.axhline(0.0, color="#bbbbbb", linewidth=0.6)
                    _apply_plot_style(
                        panel, ylabel=ylabel if c == 0 else None,
                        title=f"{name} {_BACKGROUND_PANELS[bg]}", y_from_zero=False,
                    )
            for c, (col, ylabel, title) in enumerate(_TOTAL_MEMBERSHIP):
                panel = axes[n_rows - 1, c]
                for lvl in levels:
                    sub = course[course["level"] == lvl].sort_values("hours")
                    if not sub.empty:
                        panel.plot(sub["hours"].to_numpy(dtype=float),
                                   sub[col].to_numpy(dtype=float), "-o",
                                   markersize=2.5, color=colours[lvl],
                                   label=level_text(lvl, axis))
                _apply_plot_style(panel, xlabel="Time (h)", ylabel=ylabel,
                                  title=title)
                panel.set_ylim(-_SHARE_AXIS_MARGIN, 1.0 + _SHARE_AXIS_MARGIN)
            for c in range(len(_TOTAL_MEMBERSHIP), n_cols):
                fig.delaxes(axes[n_rows - 1, c])
            axes[0, 0].legend(fontsize=8)
            fig.suptitle(
                f"{name} reporter: total fluorescence{axis_vs_phrase(axis)}",
                fontsize=11)
            fig.tight_layout(rect=(0, 0.03, 1, 0.96))
            stem_name = f"singlecell_expression_{name}_total_over_time{suffix}"
            _save_if_drawn(fig, axes[0, 0], out / f"{stem_name}.png", written)
            save_csv_atomic(out / f"{stem_name}.csv",
                            name_axis_columns(course, axis), index=False)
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
    if start is None and first_recorded_frame is not None and np.isfinite(
            first_recorded_frame):
        start = int(first_recorded_frame)
    prior = [f for f in _condition_switch_frames(config)
             if start is not None and f <= start]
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
    "median_length_um_pre_jump", "p95_length_um_pre_jump",
    "long_cell_fraction_pre_jump", "median_area_um2_pre_jump",
    "p95_area_um2_pre_jump",
)
_SIZE_TIME_ROWS_NOTE = (
    "every cell-frame of the lineage table (all jump-gate segments), so a level's "
    "values can differ from singlecell_shape_summary, which reads the pre-jump "
    "segment only"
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
            [*frames, *origins], (frame_minutes or {}).get(int(cast(Any, pos))),
            nominal_min)
        h = np.asarray(hs[: len(frames)], dtype=float)
        h_origin = dict(zip(origins, hs[len(frames):], strict=True))
        loc = out.index.get_indexer(idx)
        if clock.start_frame is not None:
            since_start[loc] = h - h_origin[clock.start_frame]
        if clock.switch_frame is not None:
            since_switch[loc] = h - h_origin[clock.switch_frame]
        source[loc] = src
    out["hours_since_split_start"] = since_start
    out["hours_since_switch"] = since_switch
    out["split_start_frame"] = (
        clock.start_frame if clock.start_frame is not None else np.nan)
    out["switch_frame"] = (
        clock.switch_frame if clock.switch_frame is not None else np.nan)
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
        frame_minutes, nominal_min, clock)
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
    kept = kept.assign(**{
        c: np.nan for c in (*_SIZE_TIME_VALUES, *_SIZE_TIME_PRE_JUMP, "post_jump_fraction")
        if c not in kept.columns})
    keys = ["channel", "level", "frame"]
    grp = kept.groupby(keys)
    course = pd.DataFrame({
        "hours_since_split_start": grp["hours_since_split_start"].mean(),
        "hours_since_switch": grp["hours_since_switch"].mean(),
        "n_positions": grp["position"].nunique(),
        "n_cells": grp["n_cells"].sum(),
    })
    for col in (*_SIZE_TIME_VALUES, *_SIZE_TIME_PRE_JUMP, "post_jump_fraction"):
        g = grp[col]
        course[f"position_mean_{col}"] = g.mean()
        course[f"position_ci95_{col}"] = _ci95_across_positions(
            g.std(ddof=1).to_numpy(dtype=float), g.count().to_numpy(dtype=float))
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
        x_label = (f"Time since the split start at frame {clock.start_frame} (h); "
                   "no medium timeline")
    else:
        x_col, x_label = None, "Frame"
    per_row = _SIZE_TIME_PANELS_PER_ROW
    rows_per_channel = -(-len(_SIZE_TIME_VALUES) // per_row)
    fig, axes = plt.subplots(rows_per_channel * len(channels), per_row,
                             figsize=(5.0 * per_row, 3.6 * rows_per_channel * len(channels)),
                             squeeze=False)
    for r, ch in enumerate(channels):
        cdf = course[course["channel"].astype(str) == ch]
        for i, (col, ylabel) in enumerate(_SIZE_TIME_VALUES.items()):
            c = i % per_row
            panel = axes[r * rows_per_channel + i // per_row][c]
            if not cdf[f"position_mean_{col}"].notna().any():
                # An older lineage table without the column: say so, draw nothing.
                panel.text(0.5, 0.5, "not in this lineage table", ha="center",
                           va="center", transform=panel.transAxes, fontsize=8,
                           color="0.5")
                panel.set_axis_off()
                continue
            for lvl in levels:
                sub = cdf[cdf["level"] == lvl].sort_values("frame")
                if sub.empty:
                    continue
                x = (sub[x_col] if x_col else sub["frame"]).to_numpy(dtype=float)
                y = sub[f"position_mean_{col}"].to_numpy(dtype=float)
                ci = np.nan_to_num(sub[f"position_ci95_{col}"].to_numpy(dtype=float))
                panel.plot(x, y, "-", color=colours[lvl], linewidth=1.0,
                           label=level_text(lvl, axis))
                panel.fill_between(x, y - ci, y + ci, color=colours[lvl], alpha=0.2,
                                   linewidth=0)
                twin = f"position_mean_{col}_pre_jump"
                if twin in sub.columns and sub[twin].notna().any():
                    panel.plot(x, sub[twin].to_numpy(dtype=float), "--",
                               color=colours[lvl], linewidth=0.8)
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
    note = wrap_footnote(
        fig,
        f"Mean ± 95% CI across positions of each position's per-frame value; "
        f"dashed: the same from cell-frames before their track's first area jump "
        f"only (a post-jump mask can be two cells merged); "
        f"long cell > {long_cell_threshold_um:g} µm; {_SIZE_TIME_ROWS_NOTE}. "
        f"{FILAMENT_MERGE_CAVEAT[:1].upper()}{FILAMENT_MERGE_CAVEAT[1:]}.",
    )
    with active_footnote(note):
        _save_if_drawn(fig, axes[0][0], out / f"singlecell_size_over_time{suffix}.png",
                       written)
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
            vals = pd.to_numeric(
                df[df["channel"].astype(str) == ch][col], errors="coerce"
            ).dropna().to_numpy(dtype=float)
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
                vals, bins=n_bins, range=hist_range, alpha=0.5,
                label=channel_legend(color_map, ch), color=channel_colour(color_map, ch),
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
        rows.append({
            "channel": ch,
            "n_tracks": int(len(cdf)),
            "median_n_frames": float(
                pd.to_numeric(cdf["n_frames"], errors="coerce").median()
            ),
            "median_r_squared": (
                float(pd.to_numeric(cdf["r_squared"], errors="coerce").median())
                if "r_squared" in cdf.columns else float("nan")
            ),
            "median_neg_window_frac": (
                float(pd.to_numeric(cdf["neg_window_frac"], errors="coerce").median())
                if "neg_window_frac" in cdf.columns else float("nan")
            ),
        })
    save_csv_atomic(out / f"singlecell_track_qc_summary{suffix}.csv", pd.DataFrame(rows).sort_values("channel"), index=False)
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
        means = (
            marked.groupby([*keys, "_in"], dropna=False)[col]
            .mean()
            .unstack("_in")
        )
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
            out_rows.groupby([*keys, "end_fate"], dropna=False).size().unstack("end_fate")
            if not out_rows.empty else pd.DataFrame()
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
    """D1: multi-generation growth heritability decay.

    The plain heritability (``_plot_heritability``) correlates growth across one
    generation (mother→daughter). This walks the genealogy further: for each
    generation gap k = 1..max_gen it correlates a track's per-track growth with
    that of its k-generations-back ancestor, pooling pairs across positions per
    channel (trackIDs are only unique *within* a position, so ancestry is resolved
    per position). A heritable phenotype shows r decaying toward 0 as k grows.
    Best-effort: needs ``mother_id`` + ``growth_rate`` and ≥3 pairs at a gap.

    A deeper gap needs a longer unbroken chain of ancestors *present in the same
    position*, so the contributing subset shrinks — and shrinks toward the tracks
    that stayed. The ``mean_depth_um_*`` / ``mean_residence_frames_*`` / ``*_bias``
    columns (see ``_add_sampling_context``) say whether it also drifts, which is
    what separates decaying memory from a changing sample.

    **Read `depth_um_bias`, not `residence_frames_bias`, in THIS table.** The
    unpaired group is "every track that did not contribute at gap k", which is
    dominated by **founders** — tracks whose mother is not in the file at all,
    typically because they were present from the first frame. Those are the
    longest-resident tracks in the chamber, so they drag the unpaired residence
    mean *up* and the bias goes negative (measured on the 2025-05-29 experiment's drug split
    mCherry: −48 frames at gap 1) even though the paired subset is still the one
    that stayed. That is genealogy, not censoring. Depth carries no such
    confound — a founder is not preferentially deep — and stays positive there.

    **Validated divisions only.** A gap-k pair counts when the
    ancestor and the k−1 between are validated cycles and the descendant has a
    validated birth (and a validated division if it divides), so every link is a
    validated division without requiring the last cell to complete. ``n_pairs_recorded``
    counts the chains of RECORDED full cycles, ``n_pairs_checkable`` those whose
    every division was checked, and ``pair_keep_fraction`` is validated ÷
    checkable; levels whose division metrics are refused are
    left out of the channel's pool (``levels_refused``). The correlation needs
    ``_CYCLE_MIN_UNITS`` validated pairs at a gap. Chains of completed cycles
    carry cycle-completion selection; a cohort / complete-tree design
    would not, and is not this view.
    """
    if tracks.empty or "mother_id" not in tracks.columns:
        return []
    df = tracks.dropna(subset=["growth_rate"]).copy()
    if df.empty:
        return []
    # A frame without the descendant verdicts (built before them, or by a test)
    # judges the last track like the others: as a cycle.
    for desc, cyc in (("descendant_validated", "cycle_validated"),
                      ("descendant_checkable", "cycle_checkable"),
                      ("descendant_recorded", "full_cycle")):
        if desc not in df.columns and cyc in df.columns:
            df[desc] = df[cyc]
    for col in ("cycle_validated", "cycle_checkable", "full_cycle",
                "descendant_validated", "descendant_checkable", "descendant_recorded"):
        if col not in df.columns:
            # Built before validated cycles (or by a test): nothing is a
            # validated cycle.
            df[col] = False
    refused_by_channel = {
        ch: _refused_levels(status, ch) for ch in df["channel"].astype(str).unique()}
    all_levels_by_channel = {
        ch: list(pd.unique(df.loc[df["channel"].astype(str) == ch, "level"]))
        if "level" in df.columns else []
        for ch in refused_by_channel}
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
            valid = dict(zip(pdf["trackID"].astype(int),
                             pdf["cycle_validated"].astype(bool), strict=True))
            full = dict(zip(pdf["trackID"].astype(int),
                            pdf["full_cycle"].astype(bool), strict=True))
            chk = dict(zip(pdf["trackID"].astype(int),
                           pdf["cycle_checkable"].astype(bool), strict=True))
            d_valid = dict(zip(pdf["trackID"].astype(int),
                               pdf["descendant_validated"].astype(bool), strict=True))
            d_rec = dict(zip(pdf["trackID"].astype(int),
                             pdf["descendant_recorded"].astype(bool), strict=True))
            d_chk = dict(zip(pdf["trackID"].astype(int),
                             pdf["descendant_checkable"].astype(bool), strict=True))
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
                unit=f"gap-{k} pairs", n_used=len(prs), n_checkable=n_checkable[k],
                n_recorded=n_recorded[k],
                n_min=_CYCLE_MIN_UNITS, refused=refused,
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
            rows.append({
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
            })
        if gaps:
            ax.plot(
                gaps, rs, "o-", color=channel_colour(color_map, ch),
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
            ax, xlabel="Generation gap (k)",
            ylabel="Growth Pearson r (ancestor → descendant)",
            title="Multi-generation growth heritability decay",
        )
        ax.legend(fontsize=9)
        with active_footnote(_foot_note(fig, _cycle_footnote(refused_by_channel))):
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
                summary, ctx, ["channel", "generation_gap"], ctx["_in"],
                in_name="paired", out_name="unpaired",
            )
        save_csv_atomic(out / f"singlecell_heritability_decay_summary{suffix}.csv", summary.sort_values(["channel", "generation_gap"]), index=False)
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
            lags, means, yerr=ci, fmt="o-", capsize=3,
            label=channel_legend(color_map, ch), color=channel_colour(color_map, ch),
        )
    ax.axhline(0.0, color="#999", linewidth=0.6)
    _apply_plot_style(
        ax, xlabel="Lag (frames)", ylabel="Growth autocorrelation",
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
        keys = list(zip(slim["channel"], slim["position"], slim["trackID"], strict=True))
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
            summary, ctx, ["channel", "lag"], ctx["_in"],
            in_name="reported", out_name="absent",
        )
    save_csv_atomic(out / f"singlecell_growth_autocorrelation_summary{suffix}.csv", summary.sort_values(["channel", "lag"]), index=False)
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
    if n < _HOMEOSTASIS_MIN_CYCLES or not (np.isfinite(slope) and np.isfinite(slope_se)):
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
    """D2: cell-size homeostasis — added size vs birth size, per channel.

    For every fully-observed cell cycle (born from a division and dividing) the
    added size (division − birth area, µm²) is regressed on the birth size; the
    slope discriminates the adder/sizer/timer control strategy. Writes a scatter +
    per-channel fit and a summary CSV. Best-effort (needs the size columns).

    Three restrictions, each counted in the summary:

    * **Validated cycles only** — birth and end divisions both validated;
      ``n_cycles_recorded`` / ``n_cycles_checkable`` / ``cycle_keep_fraction``
      (validated ÷ checkable) say what the window and validation kept.
    * **Refused levels left out** — where division validation refuses the
      division metrics (``levels_refused``); every level refused → a ``refused`` row, blank.
    * **No cycle born inside a post-switch transient** — the first
      ``_SWITCH_TRANSIENT_H`` h of a split that follows a media switch are not
      steady state (``_switch_window``); those recorded cycles are
      ``n_cycles_switch_transient_excluded``, and the counts are over the cycles
      after it.

    The sizes are means over completed cycles (``SIZE_COMPLETION_CAVEAT``).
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
    birth_frame = (df["birth_frame"] if "birth_frame" in df.columns
                   else pd.Series(_NAN, index=df.index))
    transient = switch.in_transient(birth_frame)
    rows: list[dict[str, Any]] = []
    refused_by_channel: dict[str, list[Any]] = {}
    fig, ax = plt.subplots(figsize=(7, 6.5))
    drew = False
    for ch in sorted(df["channel"].astype(str).unique()):
        in_ch = df["channel"].astype(str) == ch
        refused = _refused_levels(status, ch)
        refused_by_channel[ch] = refused
        all_levels = (list(pd.unique(df.loc[in_ch, "level"])) if "level" in df.columns
                      else [])
        kept = in_ch & ~_level_mask(df, refused)
        n_transient = int((kept & transient).sum())
        recorded = kept & ~transient
        sub = df[recorded & df["cycle_validated"].astype(bool)]
        n_rec = int(recorded.sum())
        n_chk = int((recorded & df["cycle_checkable"].astype(bool)).sum())
        view_status, reason = _pooled_view_status(
            unit="cycles", n_used=len(sub), n_checkable=n_chk, n_recorded=n_rec,
            n_min=_CYCLE_MIN_UNITS,
            refused=refused, all_levels=all_levels,
            validation_ran=_channel_validation_ran(tracks, ch),
        )
        if n_transient:
            reason += (f"; {n_transient} recorded cycles born in the first "
                       f"{_SWITCH_TRANSIENT_H:g} h after the media switch left out")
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
            ax.scatter(x, y, s=10, alpha=0.4, color=colour, edgecolors="none",
                       label=f"{channel_legend(color_map, ch)} (n = {x.size}, keep {keep:.2f})")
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
        rows.append({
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
                if x.size else _NAN),
            "mean_added_size_um2": float(np.mean(y)) if y.size else _NAN,
            "size_caveat": SIZE_COMPLETION_CAVEAT,
        })
    written: list[str] = []
    if drew:
        _apply_plot_style(
            ax, xlabel="Birth size (µm²)", ylabel="Added size (µm²)",
            title="Cell-size homeostasis (added vs birth size)",
        )
        ax.legend(fontsize=9)
        transient_note = (
            f"Cycles born in the first {_SWITCH_TRANSIENT_H:g} h after the media "
            f"switch at frame {switch.switch_frame} are left out (not steady "
            "state)." if switch.switch_frame is not None else None)
        with active_footnote(_foot_note(fig, _cycle_footnote(
                refused_by_channel, transient_note,
                SIZE_COMPLETION_CAVEAT[0].upper() + SIZE_COMPLETION_CAVEAT[1:] + "."))):
            _save_figure_atomic(
                fig, out / f"singlecell_size_homeostasis{suffix}.png", dpi=PLOT_DPI
            )
        written.append(f"singlecell_size_homeostasis{suffix}.png")
    plt.close(fig)
    if rows:
        save_csv_atomic(out / f"singlecell_size_homeostasis_summary{suffix}.csv", pd.DataFrame(rows).sort_values("channel"), index=False)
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
    """D2 companion (item 9): per-(channel, level) fraction of cells completing a
    cell cycle.

    The size-homeostasis slope is fit on full cycles only — a survivor-biased
    subset, worst at high Cm where cells divide less within the finite timelapse.
    Reporting the completion fraction per level makes that selectivity visible so
    the adder/sizer/timer slope isn't over-read where few cells qualify.

    Two fractions, under names that cannot be mistaken for the
    ``completion_fraction`` from before validated cycles, which
    changed what it means:

    * ``completion_fraction_validated`` — of the tracks born from a VALIDATED
      division, the share that end in a validated division (the cycles every
      restricted view reads). Blank where the level's division metrics are
      refused, with the reason in ``division_status_reason``.
    * ``completion_fraction_recorded`` — the earlier measure: recorded full cycles
      over the observable tracks, kept as evidence.

    ``cycle_keep_fraction`` = validated ÷ checkable full cycles (both divisions'
    criteria evaluated; ``n_cycle_checkable``). A cycle is only
    counted where one could be OBSERVED (``cycle_observable`` — the lineage CSV
    carried ``split``, ``trackID_mother`` and ``area``); without those the
    fraction is NaN, never 0. The ``*_bias`` context contrasts the
    validated cycles with the other validated-birth tracks. A per-level statistic,
    so the figure is drawn on any grouping axis.
    """
    if tracks.empty or "birth_size_um2" not in tracks.columns \
            or "level" not in tracks.columns:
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
    grouped["n_tracks_cycle_unobservable"] = (
        grouped["n_tracks"] - grouped["n_total"]
    )
    grouped["completion_fraction_recorded"] = (
        grouped["n_full_cycle"] / grouped["n_total"].where(grouped["n_total"] > 0)
    )
    grouped["completion_fraction_validated"] = (
        grouped["n_cycle_validated"]
        / grouped["n_born_validated"].where(grouped["n_born_validated"] > 0)
    )
    grouped["cycle_keep_fraction"] = (
        grouped["n_cycle_validated"]
        / grouped["n_cycle_checkable"].where(grouped["n_cycle_checkable"] > 0)
    )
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
        grouped, born, ["channel", "level"], born["_cycle_valid"],
        in_name="validated_cycle", out_name="censored",
    )

    written: list[str] = []
    save_csv_atomic(out / f"singlecell_cycle_completion{suffix}.csv", name_axis_columns(grouped.sort_values(["channel", "level"]), axis), index=False)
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
            ("completion_fraction_recorded", f"{channel_legend(color_map, ch)} — recorded cycles", "#9A9A9A"),
            ("completion_fraction_validated", f"{channel_legend(color_map, ch)} — validated cycles", colour),
        ):
            if not np.isfinite(sub[col].to_numpy(dtype=float)).any():
                # Nothing observable — a line at NaN is a curve drawn at nothing,
                # which reads as a measured nothing.
                continue
            _draw_growth_per_division(ax, sub, sub.iloc[0:0], col, label, c, levels, 1.0)
            drew = True
    _mark_refused(ax, levels, refused_by_channel, numeric=numeric)
    if drew:
        ax.set_ylim(0, 1)
        if numeric and len(levels) > 1:
            lo, hi = float(levels[0]), float(levels[-1])
            ax.set_xlim(lo - 0.05 * (hi - lo), hi + 0.05 * (hi - lo))
        _apply_plot_style(
            ax, xlabel=axis_label(axis), ylabel="Cycle-completion fraction",
            title="Completed cell cycles per level (D2 subset selectivity)",
        )
        ax.legend(fontsize=8)
        with active_footnote(_foot_note(fig, _cycle_footnote(
                refused_by_channel,
                "Validated: of the cells born from a validated division, the share that "
                "end in one. Recorded: recorded full cycles over all observable cells."))):
            _save_figure_atomic(
                fig, out / f"singlecell_cycle_completion{suffix}.png", dpi=PLOT_DPI)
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
    seg = (pd.to_numeric(df.loc[sel, _COL_SEGMENT], errors="coerce").fillna(0)
           if _COL_SEGMENT in df.columns else 0)
    return pd.DataFrame({
        "channel": channel, "position": position, "level": cm,
        "trackID": pd.to_numeric(ids[sel], errors="coerce"),
        "frame": frame[sel].astype(int),
        "area": pd.to_numeric(df.loc[sel, _COL_AREA], errors="coerce"),
        "segment_index": seg,
        "split_start": start,
    }).dropna(subset=["trackID", "area"])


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
    need = {"channel", "position", "trackID", "mother_id", "birth_frame",
            "division_frame"}
    if tracks.empty or tree_areas.empty or not need <= set(tracks.columns):
        return pd.DataFrame()
    t = tracks.assign(channel=tracks["channel"].astype(str))
    a = tree_areas.assign(channel=tree_areas["channel"].astype(str))
    valid_col = (_end_division_valid(t) if "end_division_valid" not in t.columns
                 else t["end_division_valid"].astype(bool))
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
        division_frame = dict(zip(ids, pd.to_numeric(
            tp["division_frame"], errors="coerce"), strict=True))
        d1 = pd.to_numeric(tp.get("trackID_d1", pd.Series(_NAN, index=tp.index)),
                           errors="coerce")
        d2 = pd.to_numeric(tp.get("trackID_d2", pd.Series(_NAN, index=tp.index)),
                           errors="coerce")
        daughters = dict(zip(ids, zip(d1, d2, strict=True), strict=True))
        valid = dict(zip(ids, tp["_valid"].astype(bool), strict=True))
        founder_mask = (pd.to_numeric(tp["mother_id"], errors="coerce").fillna(0) == 0) \
            & (pd.to_numeric(tp["birth_frame"], errors="coerce") == start)
        at_start = ap[ap["frame"] == start].drop_duplicates("trackID").set_index("trackID")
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
            present = {int(i): (float(ar), float(sg)) for i, ar, sg in zip(
                at_t["trackID"], at_t["area"], at_t["segment_index"], strict=True)}
            for mode in _TREE_MODES:
                b_vals: list[float] = []
                n_vals: list[float] = []
                for fid, a0 in founders:
                    leaves = _walk_tree(
                        fid, present, division_frame, daughters, valid, known,
                        frame_t=frame_t, validated=mode == "validated")
                    if not leaves or sum(leaves) <= 0:
                        continue
                    b_vals.append(float(np.log(sum(leaves) / a0)))
                    n_vals.append(float(np.log(len(leaves))))
                b = np.asarray(b_vals, dtype=float)
                n = np.asarray(n_vals, dtype=float)
                rows.append({
                    "channel": ch, "level": level, "position": pos, "mode": mode,
                    "T_h": t_h, "frame": frame_t,
                    "n_founders": len(founders), "n_complete": int(b.size),
                    "complete_fraction": b.size / len(founders),
                    "biomass_log_growth": float(b.mean()) if b.size else _NAN,
                    "number_log_growth": float(n.mean()) if n.size else _NAN,
                    "mean_size_log_change": float((b - n).mean()) if b.size else _NAN,
                })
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
    """The cohort / complete-tree size view (the reductive-division study's
    per-lineage test).

    ``tracks`` / ``tree_areas`` are EVERY position's: the per-position table keeps
    the ``sparse_pairs`` (flagged ``sparse_excluded``), the summary and the figure
    leave them out (the sparse-channel gate).

    Every founder on the split's first frame is followed to each ``_TREE_TIMES_H``
    through its lineage tree. A tree counts only when COMPLETE (every branch still
    tracked at T, pre-jump), so its leaves are the founder's whole progeny and
    ``S = ln(mean leaf area ÷ founder area)`` answers whether mean cell size fell
    — without the cycle-completion selection of a mother→daughter ratio (which
    can read a fall in a flat steady state, ``size_caveat``). Two trees:
    ``recorded`` (any recorded division) and ``validated`` (every division passes
    division validation, refused or unvalidated levels left blank with the
    reason).

    Requiring complete trees favours lineages with FEWER divisions (each one is a
    chance to lose a branch), which biases S upward: conservative for detecting
    reductive division, and why the controls (``baseline``, ``starvedDrug`` at level 0)
    read above zero. Answers whether mean size falls — not the adder slope, not
    heritability.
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
                "division_metrics_status"].iloc[0]
            per_pos.loc[m, "division_status_reason"] = hit[
                "division_status_reason"].iloc[0]
    # A validated tree of a level whose divisions are refused or were never
    # validated is not evidence: its numbers are blanked, the reason kept.
    refuse = (per_pos["mode"] == "validated") & per_pos[
        "division_metrics_status"].isin(["refused", "unvalidated"])
    blank = ["n_complete", "complete_fraction", "biomass_log_growth",
             "number_log_growth", "mean_size_log_change"]
    per_pos.loc[refuse, blank] = _NAN
    _flag_excluded_rows(per_pos, sparse_pairs)
    name = f"singlecell_lineage_trees{suffix}.csv"
    save_csv_atomic(out / name, name_axis_columns(
        per_pos.sort_values(["channel", "level", "mode", "T_h", "position"]), axis),
        index=False)
    written.append(name)

    # Pooled: positions are the replicates (equal weight), mean ± 95% CI.
    keys = ["channel", "level", "mode", "T_h"]
    poolable = per_pos[~(
        per_pos["sparse_excluded"] | per_pos["declared_excluded"]
        | per_pos["coupled_excluded"]
    )]
    if poolable.empty:
        logger.warning("Lineage trees: every position is sparse or declared "
                       "excluded — no summary or figure")
        return written
    measured = poolable.dropna(subset=["mean_size_log_change"])
    pooled = poolable.groupby(keys, dropna=False).agg(
        n_founders=("n_founders", "sum"),
        n_complete=("n_complete", "sum"),
        division_metrics_status=("division_metrics_status", "first"),
        division_status_reason=("division_status_reason", "first"),
    ).reset_index()
    stats = measured.groupby(keys, dropna=False).agg(
        n_positions=("mean_size_log_change", "size"),
        biomass_log_growth=("biomass_log_growth", "mean"),
        number_log_growth=("number_log_growth", "mean"),
        mean_size_log_change=("mean_size_log_change", "mean"),
        _sd=("mean_size_log_change", "std"),
    ).reset_index()
    pooled = pooled.merge(stats, on=keys, how="left")
    pooled["n_positions"] = pooled["n_positions"].fillna(0).astype(int)
    pooled["mean_size_log_change_ci95"] = _ci95_across_positions(
        pooled["_sd"], pooled["n_positions"])
    pooled["complete_fraction"] = [
        _keep(c, f) for c, f in zip(pooled["n_complete"], pooled["n_founders"],
                                    strict=True)]
    pooled = pooled.drop(columns="_sd")
    refused_rows = (pooled["mode"] == "validated") & pooled[
        "division_metrics_status"].isin(["refused", "unvalidated"])
    pooled.loc[refused_rows, ["n_complete", "complete_fraction"]] = _NAN
    name = f"singlecell_lineage_trees_summary{suffix}.csv"
    save_csv_atomic(out / name, name_axis_columns(
        pooled.sort_values(keys), axis), index=False)
    written.append(name)

    # One panel per channel: S vs T per level, validated solid, recorded dashed.
    channels = sorted(pooled["channel"].unique())
    levels = _shared_levels(pooled)
    colours = level_colours(levels)
    fig, axes = plt.subplots(1, len(channels), figsize=(6.5 * len(channels), 5.0),
                             squeeze=False)
    drew = False
    left_out: list[str] = []
    for ax, ch in zip(axes[0], channels, strict=True):
        for lvl in levels:
            for mode, ls, marker in (("validated", "-", "o"), ("recorded", "--", None)):
                g = pooled[(pooled["channel"] == ch) & (pooled["level"] == lvl)
                           & (pooled["mode"] == mode)].sort_values("T_h")
                g = g.dropna(subset=["mean_size_log_change"])
                if g.empty:
                    if mode == "validated" and not pooled[
                            (pooled["channel"] == ch) & (pooled["level"] == lvl)].empty:
                        left_out.append(f"{ch} {level_label(lvl, prefix='')}")
                    continue
                label = (f"{level_label(lvl, prefix='')} ({mode})")
                ax.errorbar(g["T_h"], g["mean_size_log_change"],
                            yerr=g["mean_size_log_change_ci95"], ls=ls, marker=marker,
                            ms=4, lw=1.4 if mode == "validated" else 0.9,
                            color=colours[lvl], capsize=2, label=label)
                drew = True
        ax.axhline(0.0, color="0.5", lw=0.8)
        _apply_plot_style(
            ax, xlabel="Hours after the split's first frame",
            ylabel="ln(mean leaf area ÷ founder area)",
            title=f"{channel_legend(palette, ch)} — mean cell size in complete lineage trees",
        )
        ax.legend(fontsize=7, title=axis_title_suffix(axis), title_fontsize=7)
    note = ("Founders on the split's first frame; complete trees only (every branch "
            "tracked to T, pre-jump), which favours lineages with fewer divisions "
            "and biases S upward. Mean across positions ± 95% CI.")
    if left_out:
        note += (" Validated trees left out (division metrics refused or "
                 "unvalidated): " + ", ".join(left_out) + ".")
    note = _foot_note(fig, note)
    if drew:
        with active_footnote(note):
            _save_figure_atomic(fig, out / f"singlecell_lineage_trees{suffix}.png",
                                dpi=PLOT_DPI)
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
    """D3: growth-resumption lag-time distribution + median lag vs the axis.

    The per-track lag from birth to the first growing window (``_track_lag_time``)
    becomes a per-channel histogram and a per-position median-lag-vs-level line
    (mean ± 95% CI). Per (channel, level) statistics — n, median/mean lag, and
    ``fraction_with_lag``, the share of validated births seen dormant (a
    measured lag > 0, or never resumed) ÷ measured + left- + right-censored) — go to the summary CSV. Best-effort (needs the ``lag_time_h``
    column).

    **Births from a validated division only.** The lag runs from a
    birth, so what matters is that the birth was real: a track counts when its
    birth division is validated (``birth_division_valid``); its own end is not
    required, which would select the cells that went on to divide. Founders have
    no birth division and are left out — including the cells present at a media
    switch, whose resumption is the interesting one: excluded by the decision,
    not by accident, since their "birth" is the window's first frame.
    ``n_tracks_birth_recorded`` / ``n_tracks_birth_checkable`` /
    ``birth_keep_fraction`` (validated ÷ checkable) count the births validation
    kept; a level whose division metrics are refused keeps its row
    with blank lags and
    the reason (``division_metrics_status`` / ``division_status_reason``), and is
    left out of both figures.

    The summary also carries the two censoring counts, over the same validated
    births, so a small ``n_tracks`` is legible: ``n_left_censored`` tracks were
    already growing by the first window their growth could be estimated at (onset
    happened in an unobserved interval — NOT a lag of zero) and
    ``n_right_censored`` never resumed.
    """
    if tracks.empty or "lag_time_h" not in tracks.columns:
        return []
    t = tracks.dropna(subset=["level"]).copy() if "level" in tracks.columns \
        else tracks.copy()
    t["channel"] = t["channel"].astype(str)
    for col in ("birth_division_valid", "birth_division_checked",
                "birth_division_recorded"):
        if col not in t.columns:
            t[col] = False
    refused_by_channel = {ch: _refused_levels(status, ch)
                          for ch in sorted(t["channel"].unique())}
    refused_rows = _refused_rows(t, refused_by_channel)
    born_valid = t["birth_division_valid"].astype(bool)
    df = t[born_valid & ~refused_rows].dropna(subset=["lag_time_h"])
    written: list[str] = []
    channels = sorted(refused_by_channel)
    footnote = _cycle_footnote(
        refused_by_channel,
        "Lags of cells born from a validated division (founders have no birth).")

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
            vals, bins=n_bins, range=hist_range, alpha=0.5,
            label=channel_legend(color_map, ch), color=channel_colour(color_map, ch),
        )
        drew = True
    if drew:
        _apply_plot_style(
            ax, xlabel="Growth-resumption lag (h)", ylabel="Tracks",
            title="Growth-resumption lag-time distribution",
        )
        ax.legend(fontsize=9)
        with active_footnote(_foot_note(fig, footnote)):
            _save_figure_atomic(
                fig, out / f"singlecell_lag_time_distribution{suffix}.png", dpi=PLOT_DPI
            )
        written.append(f"singlecell_lag_time_distribution{suffix}.png")
    plt.close(fig)

    # (b) Median lag vs the axis (per-position medians → mean ± 95% CI); the
    # axis spans every level, a refused one marked rather than silently absent.
    per_pos = (
        df.groupby(["channel", "level", "position"])
        .agg(median_lag_h=("lag_time_h", "median"))
        .reset_index()
    ) if "level" in df.columns else pd.DataFrame()
    if not per_pos.empty:
        fig, ax = plt.subplots(figsize=(7, 5.5))
        all_levels = _shared_levels(t)
        numeric = axis_is_numeric(t)
        for ch in sorted(per_pos["channel"].unique()):
            sub = per_pos[per_pos["channel"] == ch]
            _ci_line(ax, sub, "median_lag_h", channel_legend(color_map, ch), channel_colour(color_map, ch),
                     all_levels)
        if numeric and len(all_levels) > 1:
            lo, hi = float(all_levels[0]), float(all_levels[-1])
            ax.set_xlim(lo - 0.05 * (hi - lo), hi + 0.05 * (hi - lo))
        _mark_refused(ax, all_levels, refused_by_channel, numeric=numeric)
        _apply_plot_style(
            ax, xlabel=axis_label(axis), ylabel="Median growth-resumption lag (h)",
            title=f"Growth-resumption lag{axis_vs_phrase(axis)}",
        )
        ax.legend(fontsize=9)
        # A lag that is zero for every track is a line at zero: true, and nothing
        # a reader can act on — kept on disk, left out of the notification.
        no_lag = bool((pd.to_numeric(df["lag_time_h"], errors="coerce").fillna(0) <= 0).all())
        with active_footnote(_foot_note(fig, footnote)):
            _save_if_drawn(
                fig, ax, out / f"singlecell_lag_time_vs_{axis_slug(axis)}{suffix}.png",
                written,
                uninformative=("no track had a non-zero growth-resumption lag"
                               if no_lag else None),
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
        t["lag_status"] if "lag_status" in t.columns
        else pd.Series(np.where(t["lag_time_h"].notna(), "measured", "unobservable"),
                       index=t.index)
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
            vals = (np.array([], dtype=float) if is_refused else
                    born["lag_time_h"].dropna().to_numpy(dtype=float))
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
            measured_lags = (
                pd.to_numeric(born.loc[cens == "measured", "lag_time_h"], errors="coerce")
                .to_numpy(dtype=float)
            )
            fraction_with_lag = (
                float(np.sum(measured_lags > 0) + n_right) / n_known
                if not is_refused and n_known else _NAN
            )
            div_status = div_reason = None
            if st is not None:
                hit = st[(st["channel"] == ch) & (st["level"] == cm)]
                if not hit.empty:
                    div_status = hit["division_metrics_status"].iloc[0]
                    div_reason = hit["division_status_reason"].iloc[0]
            rows.append({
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
            })
    if rows:
        save_csv_atomic(out / f"singlecell_lag_time_summary{suffix}.csv", name_axis_columns(pd.DataFrame(rows).sort_values(["channel", "level"]), axis), index=False)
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
    """Render every single-cell view for one split's data into ``out``. Returns
    the written file names (relative to ``out``). The views that raised are added
    to ``not_drawn``, so the split's record can say it lacks them.

    ``labels`` (`chamber_labels`) names a chamber ``PosNN-kk`` on a
    figure.

    ``reporter_excluded`` (``acquisition.reporter_excluded_positions``)
    reaches the reporter view only: those positions' reporter cell-frames leave
    its pooled statistics; every other view keeps them.

    THE SPARSE-CHANNEL GATE is applied here, once: every view reads
    ``data`` minus the ``sparse_pairs`` rows, the division verdict included (so
    the refusal reference is judged without them). The views that also write
    a PER-POSITION table — division validation, lineage trees, size over time and
    the reporter expression — are handed the unfiltered rows plus the pairs,
    keep them in that table and leave them out of everything they pool.

    The per-(channel, level) division verdict is computed ONCE here and
    handed to every view that rests on division events, so the
    heritability, D1, D2, cycle-completion and lag views refuse exactly the
    levels the division rates are refused at. ``switch`` is this split's
    post-switch transient (``_switch_window``).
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
        logger.warning("Division verdict unavailable (%s): the validated-cycle views "
                       "(heritability, D1, D2, cycle completion, lag) are skipped", exc)
        not_drawn.append("division verdict")
        status = None
    # Both halves of the one split output layout: `out` is the split
    # subdirectory, `suffix` decorates every filename written into it. Bound once
    # here so no view helper can be added without it — the failure mode is a file
    # that silently stops saying which split it describes.
    view = partial(_safe_view, written, not_drawn, suffix=suffix)
    _emit(progress_callback, "Filamentation / shape vs dose")
    view("filamentation / shape", _plot_filamentation, axis,
               data["cells"], out, filament_percentile, color_map)
    _emit(progress_callback, "Filamentation section (absolute long-cell threshold)")
    view("filamentation section", _plot_filamentation_section, axis,
               data["cells"], out, long_cell_threshold_um, color_map,
               tracks=data["tracks"], dt_h=dt_h, population=data.get("population"),
               switch=switch)
    _emit(progress_callback, "Cell size over time")
    # The ungated bucket: the per-position table keeps every chamber, flagged;
    # the per-level table and figure leave the gated ones out.
    view("size over time", _plot_size_over_time, axis,
               every.get("size_frames", pd.DataFrame()), out, color_map,
               sparse_pairs=sparse_pairs, frame_minutes=frame_minutes, dt_h=dt_h,
               clock=clock, long_cell_threshold_um=long_cell_threshold_um)
    _emit(progress_callback, "Division rate + elongation/division decoupling")
    view("division rate + decoupling", _plot_division_and_decoupling, axis,
               every["tracks"], out, dt_h, color_map, population=every.get("population"),
               switch=switch, sparse_pairs=sparse_pairs)
    cycle_view = view if status is not None else (lambda *_a, **_k: None)
    _emit(progress_callback, "Validated cell cycles")
    cycle_view("cycle validation", _write_cycle_validation, axis, tracks, pairs, out,
               status=status, switch=switch)
    _emit(progress_callback, "Growth-rate heritability")
    cycle_view("heritability", _plot_heritability, pairs, out, color_map,
               status=status, tracks=tracks)
    _emit(progress_callback, "Growth-rate heritability (mixed-effects)")
    cycle_view("heritability (mixed-effects)", _fit_heritability_mixed_effects,
               pairs, out, color_map, status=status, tracks=tracks)
    if reporters:
        # fluorescence_is_expression: the tracked channel's brightness
        # is Phase, not a measurement, so the intensity physiology is never drawn
        # here whatever `intensity_analysis` says; the reporters are the readout.
        _emit(progress_callback, "Reporter expression (fluorescence_is_expression)")
        with active_reporter_exclusions(reporter_excluded, labels):
            # The ungated bucket: the per-position summary keeps
            # every chamber, flagged; the pooled views leave the gated ones out.
            view("reporter expression", _plot_reporter_expression, axis,
                 every["reporter"], out, color_map,
                 frame_minutes=frame_minutes, dt_h=dt_h,
                 reporter_excluded=reporter_excluded, sparse_pairs=sparse_pairs)
            view("reporter total fluorescence", _plot_reporter_total, axis,
                 data.get("reporter_total", pd.DataFrame()), out,
                 reporter_excluded=reporter_excluded)
    elif intensity_analysis:
        _emit(progress_callback, "Fluorescence-intensity physiology")
        view("intensity physiology", _plot_intensity_physiology, axis,
                   data["intensity"], out, color_map)
    else:
        _emit(
            progress_callback,
            "Fluorescence-intensity physiology skipped (intensity_analysis off)",
        )
    _emit(progress_callback, "Track-QC panel")
    view("track QC", _plot_track_qc, data["tracks"], out, color_map)
    # Phase D — physiology extensions (all best-effort, metric-independent).
    _emit(progress_callback, "Heritability decay + growth autocorrelation (D1)")
    cycle_view("heritability decay", _plot_heritability_decay,
               tracks, out, color_map, status=status)
    view("growth autocorrelation", _plot_growth_autocorrelation,
               data["autocorr"], tracks, out, color_map)
    _emit(progress_callback, "Cell-size homeostasis (D2)")
    cycle_view("size homeostasis", _plot_size_homeostasis,
               tracks, out, color_map, status=status, switch=switch)
    cycle_view("cycle completion", _plot_cycle_completion, axis,
               tracks, out, color_map, status=status)
    _emit(progress_callback, "Cohort / complete-tree mean cell size")
    cycle_view("lineage trees", _plot_lineage_trees, axis, every["tracks"],
               every.get("tree_areas", pd.DataFrame()), out, dt_h, status=status,
               sparse_pairs=sparse_pairs, palette=color_map)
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
        for pos_dir in pos_dirs for token in split_order for ch in channels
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

    Args:
        config: The experiment config (the loaded `friendchip_config.json`); reads the
            source directory, the `single_cell_analysis` section, the frame times, the
            grouping factor, the reporter channels and the replicate gate.
        test: Test mode (`--test`): only the first `_TEST_MAX_POSITIONS` positions
            read; writes under
            `Growth_rates_analysis/Verifications/whole_chamber/single_cell/` instead
            of the real tree. The sparse-channel gate still reads the real whole-chamber
            `growth_data.csv`.
        progress_callback: Called with each progress message (one string) on the driver;
            `None` sends them to the log at INFO instead.
    """
    src_str = source_directory(config)
    if not src_str:
        return StageResult("single_cell_analysis", 1, "source_directory not set in config")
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
            "single_cell_analysis", 1,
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
        return StageResult("single_cell_analysis", 1, f"Cannot resolve the grouping axis: {exc}")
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
            "single_cell_analysis", 1,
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
            channels, split_order, reporters,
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
    for split_token in split_order:
        split_label = (
            split_label_or_none(split_token)
        )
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
        read_failures = 0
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
                source_dir, cm_map, channels, pixel_size_um, dt_h,
                config, progress_callback, max_positions=max_positions,
                split_token=split_token, frame_minutes=frame_minutes,
                reporters=reporters, long_cell_threshold_um=long_cell_threshold_um,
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
            logger, split_where, split_key, sparse.verdict,
            coupled_excluded, sparse_notes,
        )
        if sparse.verdict.dropped:
            logger.warning(
                "%s: left %d sparse position/channel(s) out of "
                "every pooled statistic (%s): %s",
                split_where, len(sparse.verdict.dropped), sparse.verdict.reason,
                ", ".join(sparse.verdict.dropped),
            )
            sparse_excluded[split_key] = list(sparse.verdict.dropped)
        note_sparse(
            logger, split_where, split_key, sparse.verdict, sparse_notes,
        )
        if decision.complete:
            for line in record.get(_WARNINGS, ()):
                logger.warning("%s", line)
            written = [str(name) for name in record["outputs"]]
        else:
            # Every pooled statistic's group is (channel, cell type): a channel that
            # carries two cell types (a plate mixing orientations) splits.
            data = {key: experiment_cell_groups(df, identity) for key, df in data.items()}
            suffix = _SCOPE_SUFFIX + split_file_suffix(split_token)
            out.mkdir(parents=True, exist_ok=True)
            # After the "this split has data" guard above, so a failed run never wipes
            # a previous good one. The record goes first: a run killed part-way
            # leaves a split the next run redoes.
            job_manifest_path(out).unlink(missing_ok=True)
            _clear_stale_outputs(out, _OUTPUT_GLOBS)
            tr = data["tracks"]
            first_frame = (float(pd.to_numeric(tr["birth_frame"], errors="coerce").min())
                           if not tr.empty and "birth_frame" in tr.columns else None)
            switch = _switch_window(config, split_token, dt_h,
                                    first_recorded_frame=first_frame)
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
                    if sparse.verdict.dropped else ()
                ):
                    logger.warning(
                        "%s: %s has only sparse positions — no "
                        "pooled row for it", split_where, gone,
                    )
                written = _render_single_cell_outputs(
                    data, out, filament_percentile, intensity_analysis, dt_h,
                    color_map, progress_callback, axis, suffix,
                    long_cell_threshold_um=long_cell_threshold_um, switch=switch,
                    sparse_pairs=sparse.pairs,
                    reporters=reporters, frame_minutes=frame_minutes,
                    clock=_split_clock(config, split_token, _first_size_frame(data)),
                    reporter_excluded=reporter_out, labels=gate.labels,
                    not_drawn=not_drawn,
                )
            # What this split's reporter view owes, from its own rows:
            # a split whose every row is declared out or sparse-gated draws none.
            owed = (
                _reporter_views_owed(data, sparse.pairs, reporter_out)
                if reporters else None
            )
            if owed is not None:
                undrawn = [r for r in reporters if r not in owed["over_time"]]
                if undrawn:
                    logger.info(
                        "%s: no reporter time course for %s — every "
                        "row is below the sparse gate or its position's reporter "
                        "readout is declared out", split_where, ", ".join(undrawn),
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
                    },
                )
        prefix = f"{split_label}/" if split_label else ""
        all_written += [prefix + f for f in written]
        key_plots += [str(out / f) for f in written if f.endswith(".png")]
        if written:
            split_dirs.append(str(out))

    # A position asked for that gave no row in any split is named, and a
    # narrowed run says so, on every path out.
    positions_missing = report_positions_without_data(
        selection.requested(test=test, analysed=discovered[:max_positions]),
        positions_with_data, callback=progress_callback, config=config,
    )
    selection_details = {
        **selection.record(), "positions_without_data": positions_missing,
    }
    if not any_data:
        return StageResult(
            "single_cell_analysis", 1,
            "No single-cell data found in lineage CSVs "
            f"(looked under {tracking_root}). Run lineage first."
            + selection.note() + stale_note,
            {"stale_split_folders": stale_folders, **selection_details},
        )
    if not all_written:
        return StageResult(
            "single_cell_analysis", 1,
            "Lineage CSVs were read but no analysable columns were present "
            "(major_axis_length / split / trackID_mother / growth_rate_sliding_window)."
            + selection.note() + stale_note,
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
    msg += selection.note()
    if positions_missing:
        msg += (
            f" {len(positions_missing)} position(s) produced no data: "
            + display_position_list(config, positions_missing) + "."
        )
    if declared_excluded:
        msg += " Left out of every pooled statistic (declared): " + "; ".join(
            f"{p} ({r})" for p, r in declared_excluded.items()
        ) + "."
    if reporter_excluded:
        msg += " Reporter readout left out of every pooled reporter statistic (declared): " + "; ".join(
            f"{p} ({r})" for p, r in reporter_excluded.items()
        ) + "."
    if sparse_excluded:
        msg += " Left out of every pooled statistic (sparse): " + ", ".join(
            name for names in sparse_excluded.values() for name in names
        ) + "."
    if coupled_excluded:
        msg += " Left out of the per-level statistics (partner below the gate): " + ", ".join(
            name for names in coupled_excluded.values() for name in names
        ) + "."
    msg += stale_note
    _emit(progress_callback, msg)

    return StageResult(
        "single_cell_analysis",
        0,
        msg,
        {
            "out_dir": str(sc_dir),
            "filament_percentile": filament_percentile,
            "long_cell_threshold_um": long_cell_threshold_um,
            "intensity_analysis": intensity_analysis,
            # Only under fluorescence_is_expression: the readout is then the
            # reporters', every background, no bleed-through correction.
            **({"reporter_channels": list(reporters),
                "bleed_through_correction": "none"} if reporters else {}),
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
            config, "single_cell_analysis.intensity_analysis", default=bool(_DEFAULTS["intensity_analysis"])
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


class _SplitJob(NamedTuple):
    """One split: its directory, what its ``_job.json`` must match, and what the
    gate says of it."""

    output_dir: Path
    inputs: list[Path]
    params: dict[str, Any]
    sparse: SparseChannelPairs
    #: False when no analysed position holds a rate table for the split.
    has_tables: bool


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
        # The cell-number rate's size slope, the expression time courses,
        # d(total)/dt and the lineage trees are timed on each position's recorded
        # minutes, so a re-timed export reads stale; an identical rewrite of
        # ``Tiff/_frame_times.json`` does not.
        clock=clock_record(source_dir, config, selection.numbers),
        analysis_dir=analysis_dir,
    )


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
        CLOCK_PARAM: dict(run_inputs.clock),
        **split_view_params(
            config, entries=entries, channels=channels, handles=handles,
            sparse=sparse, gate=gate, axis=axis, levels=run_inputs.levels,
            identity=run_inputs.identity, palette=run_inputs.palette,
            more_groups=settings.get("reporter_channels", ()),
            more_named=reporter_exclusions(config),
        ),
        "medium_switch": {
            "transient": [switch.switch_frame, switch.end_frame, switch.basis],
            "split_start": clock.start_frame,
            "before_split": clock.switch_frame,
            "all": None if clock.start_frame is not None
            else _condition_switch_frames(config),
        },
    }
    return _SplitJob(
        split_output_dir(sc_dir, split_token),
        # The rate tables and, for the division validation, the mask stack beside
        # each with the track stack its frame numbers come from.
        [
            *split_input_files(entries, channels, split_token, masks=True),
            *(lin.tracks_h5 for lin in handles.values()),
        ],
        params,
        sparse,
        bool(handles),
    )


def _split_decision(job: _SplitJob, *, force: bool) -> ResumeDecision:
    """May this split be skipped? The one decision `run` and `preview_resume`
    take; the verifier asks the same of the record. A split some view of which
    raised is redone even so: the failure may have been the machine's."""
    return split_record_decision(
        job.output_dir, job.inputs, job.params, force=force,
        unmade_key=_NOT_DRAWN, unmade_phrase="not drawn last time",
    )


def preview_resume(
    config: Mapping[str, Any], *, test: bool = False
) -> ResumePreview:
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
            or (reporter_table_refusal(
                [d for _, d in selection.entries], channels, split_order, reporters,
            ) if reporters else None)
            or _cell_props_refusal(config, selection.entries, channels, split_order)
        )
        if refusal:
            return ResumePreview(stage, note=refusal)
        axis, levels = group_map_or_pooled(source_dir, dict(config), selection.numbers)
        coverage = level_coverage(selection.numbers, levels)
        if coverage.status == "partial":
            return ResumePreview(stage, note=coverage_message(coverage, axis))
        run_inputs = _run_inputs(
            config, source_dir, settings, selection, axis, levels,
            replicate_gate(config, quiet=True), test=False,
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
        for token, job in jobs.items() if job.has_tables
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
    every = {"over_time": list(reporters), "total_over_time": list(reporters),
             "positions_table": bool(reporters)}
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
    return bool(pd.to_numeric(df["filament_threshold_um"], errors="coerce").notna().any())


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
            config, analysis_positions(config, tracking_root).entries[:limit],
            growth_channels(config), order,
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
                config, source_dir, _measurement_params(config, quiet=True), selection,
                run_axis, levels, replicate_gate(config, quiet=True), test=test,
            )
        except (GroupingUnavailable, ValueError, OSError) as exc:  # run() refused it too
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
        v_suffix = _SCOPE_SUFFIX + (
            "" if sd == out_dir else split_file_suffix(sd.name)
        )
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
                if owed["positions_table"] else ()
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
        token = split_of.get(
            sd, ROOT_SPLIT_TOKEN if sd == out_dir else sd.name
        )
        # Written by THIS run, from what it would read now. No record,
        # or one from before it said as much, reads stale until the stage re-runs.
        job = (
            _split_job(config, run_inputs, out_dir, token)
            if run_inputs is not None else None
        )
        reason = refused or manifest_contradicts_disk(
            sd, owns_dir=False,
            params=job.params if job is not None else None,
            inputs=job.inputs if job is not None else None,
            check_inputs=job is not None,
            require_params=True, require_manifest=True,
        )
        if reason:
            stale.append(f"{split_log_phrase(token, capital=True)}: {reason}")
    return {
        "ok": bool(found) and not missing and not stale,
        "found": found,
        "missing": missing,
        "stale": stale,
    }
