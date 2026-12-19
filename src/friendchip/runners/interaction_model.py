"""Interaction-model runner (Phase B of the interaction-analytics expansion).

A *mechanistic* counterpart to ``growth_radius_analysis``'s model-free A1
interaction range. Where A1 reads the peak radius off the empirical
growth-vs-annulus-occupancy correlation profile, this stage posits an explicit
biophysical mechanism — a diffusible cross-feeding metabolite that is produced by
donor cells, diffuses, and is consumed — and fits its parameters directly.

Model
-----
A metabolite that diffuses with constant D and is consumed at first-order rate k
obeys the screened-diffusion (Helmholtz) equation ``∇²c − c/ℓ_s² = −source`` whose
2-D steady-state Green's function from a point source is the modified Bessel
function ``K0(r/ℓ_s)`` (``scipy.special.k0``), with screening length
``ℓ_s = sqrt(D/k)``. The predicted metabolite field at a receiver cell *i* is the
superposition over all donor cells *j* (the *other* channel) in the same frame::

    field_i(ℓ_s) = Σ_j K0(d_ij / ℓ_s)

Growth responds to the local field through Monod (Michaelis–Menten) saturation::

    growth_i = g0 + A · field_i / (K_m + field_i)

so the four fitted parameters per (focal channel, dose) are the **interaction
length ℓ_s** (µm — the mechanistic counterpart to A1's range), the **baseline
growth** g0 (growth with no donors nearby), the **cross-feeding amplitude** A
(maximum growth boost at saturating field), and the **half-saturation field**
K_m. ℓ_s is recovered by a grid scan (an inner 3-parameter Monod fit at each ℓ_s)
seeding a final joint 4-parameter least-squares refinement that yields ℓ_s's
standard error.

This is purely *analytic* — no PDE is solved; the Green's function is evaluated
in closed form, so the cost is a per-frame neighbour query plus a small fit.

Reads (position-parallel, both channels)
  <source_dir>/Tracking/PosNN/<ch>/[split/]lineage/track_output_strack_updated.csv
      (columns: trackID, frame, x, y, growth_rate_sliding_window)
  <source_dir>/Growth_rates_analysis/cm_concentrations.csv   (dose grouping)

Writes to <source_dir>/Growth_rates_analysis/interaction_model/:
  NOTE: ``<axis>`` is the bound grouping factor's slug (``axis_slug``) — the literal
  ``cm`` on a Cm axis, ``antibiotic`` / ``medium`` / … otherwise. These files are
  written only when the axis is NUMERIC; a categorical axis skips them with a
  stated reason and the per-level tables above are written either way.
  interaction_model_summary.csv          — per (channel, dose): ℓ_s (+SE), g0, A, K_m, R², n
  interaction_model_screening_length_vs_<axis>.png — fitted interaction length ℓ_s vs the axis (both channels)
  interaction_model_monod_<channel>.png  — binned growth-vs-field + fitted Monod curve, per dose
  interaction_model_params_vs_<axis>.png — uptake kinetics (g0 / A / K_m) vs the axis
  interaction_model_emission_scaling.csv — the JOINT across-dose fit: one ℓ_s, A
      and K_m shared by every dose, one donor-emission scale E_c per dose
      (reference dose pinned to 1) and a free baseline g0_c. A per-dose fit
      cannot see a change in emission at all — a global emission scale is exactly
      degenerate with K_m within one dose — so this is the only view that
      answers "does donor emission change with dose?". Reports the nested uniform-
      emission null's R² beside it. Valid on a categorical axis (E is then read
      per level against the reference level).
  interaction_model_emission_scaling_vs_<axis>.png — E_c vs dose, log y, ±SE
      (numeric dose axis only)
  interaction_model_length_cross_check.{csv,png}
      — this ℓ_s beside growth_radius_analysis's model-free A1 length (the
        annulus peak radius), per (channel, level), with a 1:1 line. It
        describes the data; it does not validate ℓ_s: on planted chambers the
        peak rises only sublinearly with ℓ_s and shifts with the patch scale. Written only when the A1 range table exists for the split
        (best-effort skip otherwise).

Every view is best-effort: a (channel, dose) group with too few receiver
cell-frames, no donor cells, or a non-converging fit is skipped with a log line,
never fatal. The summary CSV + the ℓ_s-vs-axis plot are the verifiable core ([INV-11]).

A position × channel below ``growth_analysis.min_cells_per_frame`` tracked cells
per frame (the whole chamber's ``growth_data.csv``, ``sparse_channel_pairs``) does
not enter as RECEIVERS of its channel's per-level or joint fits; its cells stay
DONORS to the other channel at that position, because the field is physics in that
chamber, while the sparse population is not a replicate of its level. Named in
the log and ``details["sparse_excluded"]``. Measured on one experiment's drug split: a 2-cell mCherry chamber was 147 of 72,194 dose-0 receiver
cell-frames (0.2%) at mean growth 0.354 h⁻¹ against 0.0045, and on the same
20,000-cell draw with and without its rows (4 seeds) it carried half to three
quarters of the fit's R² (0.0061/0.0028, 0.0037/0.0022, 0.0019/0.0008,
0.0026/0.0007); ℓ_s moved within the subsample noise.

A position the user DECLARED excluded (``growth_analysis.excluded_positions``) rides the same door as the whole position: both channels leave as
receivers AND as donors: the whole chamber is removed before any fit. Not "stays a
donor" as a sparse pair does — a donor's field reaches only receivers in its own
chamber, but its growth enters the within-group standardisation of every donor's
suppression score, so a chamber kept as a donor would still move the emission fit
everywhere. Named with its reason in the log, ``details["declared_excluded"]`` and
on each figure.
"""
# The sparse-receiver measurement above: a co-culture experiment, 2026-08-27,
# drug split, Pos02 mCherry.
from __future__ import annotations

import logging
import math
import zlib
from collections.abc import Mapping, Sequence
from functools import lru_cache, partial
from pathlib import Path
from typing import Any, NamedTuple

import matplotlib

from friendchip.runners._helpers import position_name

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from friendchip.config.adapters import source_directory
from friendchip.io.scopes import (
    WHOLE_CHAMBER,
    analysis_output_dir,
    find_analysis_dir,
    scope_file_suffix,
)
from friendchip.io.splits import (
    ROOT_SPLIT_TOKEN,
    VERIFICATIONS_DIR_NAME,
    analysis_split_run_order,
    apply_suffix_to_path,
    split_file_suffix,
    split_label_or_none,
    split_log_phrase,
    split_output_dir,
    stale_split_note,
    stale_split_output_dirs,
)
from friendchip.runners._helpers import (
    ANALYSIS_DIR_NAME,
    ANY_CHANNEL,
    CHANNEL_SPLIT_EXCLUDES,
    LEGACY_LEVEL_COLUMNS,
    LEVEL_COLUMN,
    PLOT_DPI,
    RADIUS_ANALYSIS_DIR,
    DeclaredExclusionError,
    GroupAxis,
    GroupingUnavailable,
    PositionSelection,
    ProgressCallback,
    ReplicateGate,
    ResumeDecision,
    SparseChannelPairs,
    _apply_plot_style,
    _clear_stale_outputs,
    _depth_um,
    _emit,
    _resolve_pixel_size_um,
    _resolve_split_ranges,
    _resolve_tracking_root,
    _save_figure_atomic,
    _section,
    active_exclusions,
    active_footnote,
    analysis_positions,
    axis_label,
    axis_slug,
    axis_title_suffix,
    axis_vs_phrase,
    channel_color_map,
    channel_colour,
    channel_groups,
    channel_legend,
    coverage_message,
    declared_pair_mask,
    display_position_list,
    display_position_number,
    experiment_cell_groups,
    find_level_column,
    force_recompute,
    frame_on_values,
    gpu_fft_module,
    group_map_or_pooled,
    growth_channels,
    is_numeric_map,
    job_manifest_path,
    left_out_items,
    level_colours,
    level_coverage,
    level_label,
    level_text,
    log_declared_exclusions,
    log_resume_decision,
    manifest_contradicts_disk,
    measure_back_walls,
    member_cell_identity,
    name_axis_columns,
    note_sparse,
    position_numbers,
    position_selection_record,
    read_csv_keeping_text,
    read_job_manifest,
    read_lineage_csv,
    replicate_gate,
    replicate_gate_record,
    report_coupled,
    report_positions_without_data,
    resolve_expt_config,
    run_jobs_parallel,
    save_csv_atomic,
    set_active_axis,
    skipped_cell_props_refusal,
    sort_for_output,
    sparse_channel_pairs,
    split_input_files,
    split_lineage,
    split_rate_tables,
    split_record_decision,
    split_view_params,
    splits_preview,
    stale_cut_refusal,
    without_sparse_pairs,
    write_job_manifest,
)
from friendchip.runners.growth_radius_analysis import _cm_key
from friendchip.stages.base import ResumePreview, StageResult

logger = logging.getLogger("friendchip.interaction_model")

#: A re-run skips a split whose outputs are current. Read by
#: ``friendchip plan``; the decision is `_split_decision`.
RESUMES_WORK = True

# Runner-local: single use, no cross-runner duplication to centralise.
INTERACTION_MODEL_DIR_NAME = "interaction_model"
#: Every name under ``whole_chamber/interaction_model/`` carries the scope token.
_SCOPE_SUFFIX = scope_file_suffix(WHOLE_CHAMBER)

#: The marker a split's record carries: it fingerprints the files the split read,
#: the lineage tables and the range table of growth_radius_analysis
#: that the length cross-check reads (`_a1_range_table_path`; none there
#: fingerprints as none), as well as what decided its fits.
PROVENANCE_SCOPE = "inputs+params"

#: What a reused split cannot say without reading its tables again, in its record:
#: the positions that gave points.
_WITH_DATA = "positions_with_data"
#: The record's count of fitted (channel, level) groups, which the message adds up.
_N_FITS = "n_group_fits"

#: What the tables and figures MEAN, recorded in each split's ``_job.json``. A
#: split whose record still matches is reused as it stands, so bump this with any
#: change to the fit, its constants or what a file here shows: without it the
#: change reaches an analysed experiment only under ``--force``.
_OUTPUT_DEFINITION = "per-split-resume-v1"


# The DECLARATION of what this runner writes, canonical spelling, cleared before each
# split's writes. Keep PRECISE; `_stale_patterns` widens at the point of
# use. The maintainers' output-tree audit reads it as "what may appear" and would otherwise
# demand exactly the file a correctly-gated run skips — hence the `audit-exempt:`
# markers below, each naming its gate.
_OUTPUT_GLOBS: tuple[str, ...] = (
    # The one unconditional output: reaching the clear means `summary` is
    # non-empty, and this is written from it immediately afterwards.
    "interaction_model_summary.csv",
    "interaction_model_emission_scaling.csv",  # audit-exempt: needs a joint fit
    # The three dose-response figures. `_vs_cm` here is a CLEAR pattern and
    # never a write — `_stale_patterns` widens it to `_vs_*`, and the writers
    # build the real name with `axis_slug(axis)`.
    # back-compat: the pre-2026-08-18 spelling is what is on disk to clear.
    # audit-exempt: dose-gated — written only when the grouping axis is numeric
    # (`is_numeric_map`), with a stated reason in the log otherwise.
    "interaction_model_screening_length_vs_cm.png",
    "interaction_model_emission_scaling_vs_cm.png",  # back-compat: [pre-2026-08-18 spelling] clear; audit-exempt
    "interaction_model_params_vs_cm.png",  # back-compat: clear pattern; audit-exempt
    # audit-exempt: one per channel that produced a fit — a split whose groups
    # all failed the cell-count floor legitimately writes none.
    "interaction_model_monod_*.png",
    # audit-exempt: the cross-check needs growth_radius_analysis's A1 range table,
    # which is a different stage's output and may not have been produced.
    "interaction_model_length_cross_check.png",
    # audit-exempt: the same gate as the figure above; the marker is per line.
    "interaction_model_length_cross_check.csv",
)



_COL_TRACK = "trackID"
_COL_FRAME = "frame"
_COL_X = "x"
_COL_Y = "y"
_COL_GROWTH = "growth_rate_sliding_window"

# User-facing defaults (3-step config lifecycle: store / settings_patch / webapp).
_DEFAULTS: dict[str, Any] = {
    "expt_config": None,
    # Sample every Nth frame when pairing donors to receivers — bounds the
    # per-frame neighbour-query cost (the binding resource here). 1 = every frame.
    "frame_stride": 10,
    # ℓ_s grid-scan bounds (µm). The screening length is searched in this window;
    # the joint refine can move slightly outside it but is seeded from the grid.
    "screening_length_min_um": 1.0,
    "screening_length_max_um": 50.0,
}

# Runner-internal (step-1-only) tuning constants — auto-sizing / numerical guards
# users should not need to touch. Documented here rather than exposed in the UI.
# Number of log-spaced ℓ_s grid points scanned to seed the joint fit.
_SCREENING_GRID_POINTS = 24
# A (channel, Cm) group needs at least this many receiver cell-frames to fit.
_MIN_CELLS_FOR_FIT = 60
# The same minimum under --test, whose reduced input holds far fewer cells.
_TEST_MIN_CELLS_FOR_FIT = 4
# --test analyses only this many positions (the first ones discovered).
_TEST_MAX_POSITIONS = 2
# Keep, per receiver cell, only donors within this multiple of screening_length_max — K0
# decays exponentially, so farther donors contribute ~0 to the field.
_NEIGHBOUR_DISTANCE_FACTOR = 3.0
# The nearest-donor cap the fits used until it was found biased. NOT applied
# any more: on planted
# chambers it biased ℓ_s UP when donors were dense and ℓ_s long (fitted / planted x1.42 /
# 3.4 / 6.3 at ℓ_s 8 / 12 / 16 µm, donor fraction 0.8; x1.01 / 0.96 / 1.09 with every
# donor). Kept to REPORT the field share it would have dropped at the fitted ℓ_s
# (`field_share_beyond_256_donors`), so the corpus rerun says where it mattered.
_MAX_DONORS_PER_CELL = 256
# Subsample receiver cell-frames per (channel, Cm) group to bound fit memory/time.
_MAX_FIT_CELLS = 20000
# Subsample method, recorded in each split's `_job.json`: every
# (channel, level) group draws from its OWN generator, seeded from the base seed
# plus the group's identity, so a group's cells do not depend on which other
# groups ran. The draw is also made over the group's cells in one canonical order,
# `_CELL_ORDER`, never the order the lineage tables were read in:
# those follow the track ids, so re-tracking the same masks redrew the subsample. A
# record written under an older method reads stale once.
_SUBSAMPLE_METHOD = "per-group-crc32-cell-order-v2"
_SUBSAMPLE_SEED = 0
_JOINT_SUBSAMPLE_SEED = 20260804
# The canonical order of the cell table before any group is formed or drawn from
#: a cell-frame is identified by where and when it is, not by its row. The
# lineage tables list cells by track, and a re-track renumbers the tracks, so a draw
# by row position picked other cells from the same masks. The growth column breaks a
# tie between two cell-frames of one channel at one centroid; a stable sort keeps
# any full duplicate where it was.
_CELL_ORDER = ("position", "channel", "frame", "x_um", "y_um", "growth")


def _in_cell_order(points: pd.DataFrame) -> pd.DataFrame:
    """``points`` sorted by ``_CELL_ORDER``, index reset, so every later step
    (grouping, receiver order, the subsample, the joint fit's blocks) sees the same
    rows in the same order whatever order the lineage tables were read in."""
    return points.sort_values(list(_CELL_ORDER), kind="mergesort").reset_index(drop=True)


def _group_rng(seed: int, stream: str, channel: Any, level: Any) -> np.random.Generator:
    """A generator fixed by (base seed, stream, channel name, level label).

    zlib.crc32 of the UTF-8 text, never ``hash()`` (salted per process). The level
    goes through ``level_label`` (the text the code logs), so a categorical level
    works and 12 / 12.0 are one group. ``stream`` keeps the per-dose draw and the
    joint fit's extra draw independent.

    The key keeps ``level_label``'s default ``Cm`` prefix on EVERY axis, unlike
    the displayed level (`level_text`): its text fixes which cells are
    drawn, so naming a temperature without the prefix would move every
    non-Cm numeric group's subsample. It is a seed, never shown.
    """
    # level-prefix-exempt: a seed key; its bytes fix the subsample.
    key = f"{stream}|{channel}|{level_label(level)}".encode()
    return np.random.default_rng([int(seed), zlib.crc32(key)])
# Floor receiver→donor distance (µm) so a near-coincident donor can't blow up
# K0(d/ℓ_s) (which diverges logarithmically as d → 0); about one cell width
# (a rod is ~1 µm wide).
_MIN_DISTANCE_UM = 1.0
# Lower bound on the half-saturation K_m in every Monod fit, so f / (K_m + f)
# stays defined; the upper bound is open.
_HALF_SATURATION_FLOOR = 1e-9
# The refine box around the ℓ_s grid: ℓ_s may move from this multiple of the
# grid's lower end to this multiple of its upper end; ``fit_status`` reads an ℓ_s
# at either edge of that box as pinned.
_REFINE_LOWER_MULT = 0.5
_REFINE_UPPER_MULT = 2.0
# The ℓ_s search window as read from the config: a lower end below this floor
# (µm; zero and negative values included) is read as the floor, and an upper end
# not above the lower one as this multiple of it.
_SCREENING_LENGTH_FLOOR_UM = 1e-3
_SCREENING_LENGTH_MAX_FALLBACK_MULT = 10.0

# A converged fit is only an *identifiable* measurement of ℓ_s when the model
# actually explains some growth variance, ℓ_s is not pinned to a grid bound (an
# unconstrained optimum, not extrapolation), and ℓ_s's relative SE is finite and
# below 1 (the estimate is bigger than its own uncertainty). A flat or absent
# field signal rails ℓ_s to a bound with R²≈0; flagging it keeps a non-measurement from being
# read as one. Reported as the ``identifiable`` (0/1) + ``fit_status`` columns.
_MIN_FIT_R2 = 0.05
_LAMBDA_BOUND_TOL = 0.02  # within 2% of the bound range (log scale at lam_lo) ⇒ pinned

# Where the Monod saturation is not constrained: the half-saturation K_m sits far
# above the field the fit's receivers actually see (K_m / the fit's field p95), so
# the term is in its linear regime and only A/K_m is identified, not A or K_m
# alone. ℓ_s stays identified there, so this is a status BESIDE ``fit_status``,
# never part of it. The measured ratios are gapped (36 status-ok
# starvedDrug fits: 25 at <= 10, one at 10.3, ten at >= 1.4e4), so any cut from 100 to
# 1000 picks the same ten fits; the exact value does not matter.
_SATURATION_UNCONSTRAINED_RATIO = 100.0
# The mirror image (the low-side K_m check): K_m at or below this fraction
# of the 5th percentile of the same field means the Monod term is already saturated for
# every receiver, so f / (K_m + f) is a constant to within 1% (the same 1% the upper cut
# tolerates, seen from the other side) and A is collinear with g0; a negative amplitude
# is no uptake response at all. Either reads ``saturation_degenerate``, beside
# ``fit_status`` like the upper one.
_SATURATION_DEGENERATE_RATIO = 0.01

# Weakly identified ℓ_s (user 2026-11-03): the R² drop from the fitted
# ℓ_s to ℓ_s = 100 µm (the top of the search window, a field that is flat across
# the 60 µm chamber) on the fit's own receivers. A fit whose profile loses less
# than this when the length is sent to 100 µm has a nearly flat likelihood in ℓ_s,
# so the printed length is not a measured screening length even when the iid
# interval is bounded. Measured on 11 starvedDrug fits: the five printing
# 39-64 µm lose 0.0002-0.0020, the six under ~15 µm lose 0.009-0.154, so 0.005
# separates them. A verdict BESIDE ``fit_status``, never part of it; it says
# nothing about cross-feeding itself.
_ELL_S_WEAK_DELTA_R2 = 0.005
_ELL_S_REFERENCE_UM = 100.0

# Bound on the emission-sensitivity coefficient beta (w_j = max(0, 1 + beta*supp_j),
# supp_j a z-score). |beta| = 1 already means a donor one sd slower than average
# emits double; 3 is generous headroom, and bounding it keeps the optimiser from
# wandering into the region where the max(0, ...) floor makes the field piecewise
# flat and the gradient uninformative.
_EMISSION_BETA_BOUND = 3.0

# --- Joint across-dose emission fit -----------------------------------------
# The joint fit holds every level's distance matrix at once and curve_fit's
# numerical Jacobian re-evaluates the model once per free parameter, so cost
# scales with cells x levels x parameters. A few thousand receiver cell-frames
# per level is already far more than the ~2·n_levels+2 parameters need, so the
# joint fit subsamples harder than the per-dose fits do.
_JOINT_MAX_CELLS_PER_LEVEL = 4000
# Fewer than two levels means the reference is the only level, and an emission
# scalar measured relative to itself is 1 by construction.
_JOINT_MIN_LEVELS = 2
# Bounds on the per-level emission scale E_c (a ratio against the reference
# level, so 1.0 = "emits the same"). Two orders of magnitude either way is
# generous — the per-dose K_m spread on the 2025-05-29 experiment implies ratios up to ~34× —
# and bounding it keeps a level with no field variation from running away.
_EMISSION_SCALE_MIN = 1e-2
_EMISSION_SCALE_MAX = 1e2
# A level's emission scale "differs from the reference" when |E_c - 1| exceeds
# this many standard errors of E_c.
_EMISSION_DIFFERS_SE = 2.0
# How much of the emission model's own improvement the free-amplitude rival may
# explain before the two readings count as indistinguishable. Both models add
# the same n-1 parameters to the same null, so their gains over it compare
# directly, and "emission" is only the preferred reading if it wins by a margin.
# A strict `rival > model` test is far too sharp: on the 2025-05-29 experiment's drug split the two
# agreed to five decimal places, which is the *definition* of not discriminating,
# and would have been reported as a clean emission measurement.
_EMISSION_RIVAL_TOL = 0.5

# Conservative per-position RAM budget for the lineage read (probe→size→cap):
# each worker loads one position's two CSVs (a handful of columns, strided).
_INTERACTION_MODEL_RAM_PER_JOB_BYTES = 768 * 2**20


# ---------------------------------------------------------------------------
# Per-position worker
# ---------------------------------------------------------------------------


def _read_channel_points(
    csv: Path,
    *,
    channel: str,
    position: int,
    cm: float,
    pixel_size_um: float,
    frame_stride: int,
) -> pd.DataFrame:
    """Read one channel's strided per-cell-frame points (centroid µm + growth).

    Reads only the needed columns (intersection with the header) so an older CSV
    missing one degrades to empty rather than raising. Returns an empty frame
    when the required centroid/growth columns are absent. A table that cannot be
    read raises, so the run names its position as a failed read.
    """
    needed = (_COL_FRAME, _COL_X, _COL_Y, _COL_GROWTH)
    # A table that cannot be read fails this position, by name, never "no
    # cell-frames".
    df = read_lineage_csv(csv, wanted=needed, required=needed, raise_unreadable=True)
    if df is None:
        return pd.DataFrame()
    frame = pd.to_numeric(df[_COL_FRAME], errors="coerce")
    x = pd.to_numeric(df[_COL_X], errors="coerce")
    y = pd.to_numeric(df[_COL_Y], errors="coerce")
    growth = pd.to_numeric(df[_COL_GROWTH], errors="coerce")
    out = pd.DataFrame({
        "channel": channel,
        "position": position,
        "level": cm,
        "frame": frame,
        "x_um": x * pixel_size_um,
        "y_um": y * pixel_size_um,
        "growth": growth,
    }).dropna(subset=["frame", "x_um", "y_um"])
    if out.empty:
        return out
    out["frame"] = out["frame"].astype(int)
    if frame_stride > 1:
        out = out[out["frame"] % frame_stride == 0]
    return out


def _with_depth(
    points: pd.DataFrame, config: Mapping[str, Any], pixel_size_um: float
) -> pd.DataFrame:
    """``points`` plus ``depth_um``: µm from the true chamber opening, through the
    one depth door (``_depth_um``); NaN at a position whose orientation cannot be
    resolved. Read only by the advisory ``delta_r2_field_beyond_depth``."""
    out = points.copy()
    depth = np.full(len(out), np.nan, dtype=float)
    positions = out["position"].to_numpy()
    y_px = out["y_um"].to_numpy(dtype=float) / pixel_size_um
    for pos in np.unique(positions):
        m = positions == pos
        depth[m] = _depth_um(config, position_name(int(pos)), y_px[m], pixel_size_um)
    out["depth_um"] = depth
    return out


def _interaction_model_job(
    job: tuple[int, Path],
    *,
    cm_map: dict[int, float],
    channels: tuple[str, ...],
    pixel_size_um: float,
    frame_stride: int,
    split_token: str = ROOT_SPLIT_TOKEN,
) -> pd.DataFrame:
    """Module-level (picklable) worker: both channels' strided points for one position.

    ``split_token`` restricts each channel's lineage to a single split. Splits are
    sequential **media switches** (never pooled), so pooling them
    would fit one interaction length across different media — and, measured, that
    is what made ℓ_s look unidentifiable (PROXIMITY_FRAME_SET_TEST_PLAN §20 vs §22).
    """
    pos_num, pos_dir = job
    cm = cm_map.get(pos_num, float("nan"))
    frames: list[pd.DataFrame] = []
    for ch in channels:
        lin = split_lineage(pos_dir, ch, split_token, log=logger)
        if lin is None or not lin.updated_csv.exists():
            continue
        csv = lin.updated_csv
        pts = _read_channel_points(
            csv, channel=ch, position=pos_num, cm=cm,
            pixel_size_um=pixel_size_um, frame_stride=frame_stride,
        )
        if not pts.empty:
            frames.append(pts)
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def _load_points(
    source_dir: Path,
    cm_map: dict[int, float],
    channels: tuple[str, ...],
    pixel_size_um: float,
    frame_stride: int,
    config: Mapping[str, Any],
    progress_callback: ProgressCallback | None,
    *,
    max_positions: int | None = None,
    split_token: str = ROOT_SPLIT_TOKEN,
) -> tuple[pd.DataFrame, list[int]]:
    """Gather both channels' strided per-cell-frame points across positions, and
    the positions that could not be read: a split that lost one leaves no record
    to resume from, and the run fails.

    The positions are `analysis_positions`': ``positions.selected`` narrows the
    tracked tree."""
    tracking_root = _resolve_tracking_root(source_dir)
    if tracking_root is None:
        return pd.DataFrame(), []
    pos_entries = analysis_positions(config, tracking_root).entries
    if max_positions is not None:
        pos_entries = pos_entries[:max_positions]
    if not pos_entries:
        return pd.DataFrame(), []

    results, failures = run_jobs_parallel(
        pos_entries,
        partial(
            _interaction_model_job,
            cm_map=cm_map, channels=channels,
            pixel_size_um=pixel_size_um, frame_stride=frame_stride,
            split_token=split_token,
        ),
        config=config,
        ram_per_job_bytes=_INTERACTION_MODEL_RAM_PER_JOB_BYTES,
        on_result=lambda job, _res: _emit(
            progress_callback, f"Read interaction points: {display_position_number(config, job[0])}"
        ),
        progress_callback=progress_callback,
        dashboard_title=f"interaction_model · {split_token}",
    )
    for job, exc in failures:
        logger.warning("Interaction-model read failed for %s: %s", display_position_number(config, job[0]), exc)

    frames = [
        r for r in results
        if isinstance(r, pd.DataFrame) and not r.empty
    ]
    points = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    return points, sorted({int(job[0]) for job, _exc in failures})


# ---------------------------------------------------------------------------
# Screened-diffusion field + Monod fit
# ---------------------------------------------------------------------------


def _retained_receivers(
    group: pd.DataFrame, focal_channel: str, *, r_max_um: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The receivers ``_collect_donor_distances`` keeps, in its order, without distances.

    Returns ``(growth, positions, keys)``; ``keys`` are the receivers' ``group``
    index labels. Same rule and order as the collector (a receiver needs a finite
    growth and a donor within ``r_max_um`` in its position and frame), so a
    subsample drawn over these rows picks exactly the cells it picked when the
    collector ran first (distances are now collected, uncapped, for the
    subsample only, which is what makes every donor affordable).
    """
    from scipy.spatial import KDTree

    growth: list[float] = []
    positions: list[Any] = []
    keys: list[Any] = []
    for _key, sub in group.groupby(["position", "frame"], sort=False):
        donors = sub[sub["channel"] != focal_channel]
        receivers = sub[sub["channel"] == focal_channel]
        if donors.empty or receivers.empty:
            continue
        tree = KDTree(donors[["x_um", "y_um"]].to_numpy(dtype=float))
        counts = tree.query_ball_point(
            receivers[["x_um", "y_um"]].to_numpy(dtype=float),
            r=r_max_um, return_length=True,
        )
        recv_growth = receivers["growth"].to_numpy(dtype=float)
        ok = (np.asarray(counts) > 0) & np.isfinite(recv_growth)
        growth.extend(recv_growth[ok].tolist())
        positions.extend(receivers["position"].to_numpy()[ok].tolist())
        keys.extend(receivers.index.to_numpy()[ok].tolist())
    return np.asarray(growth, dtype=float), np.asarray(positions), np.asarray(keys)


def _collect_donor_distances(
    group: pd.DataFrame,
    focal_channel: str,
    *,
    r_max_um: float,
    max_donors: int | None,
    receiver_keys: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """For every focal (receiver) cell-frame, the distances (µm) to nearby donors.

    Donors are the *other*-channel cells in the **same position and frame**. Uses
    a per-(position, frame) KD-tree to query receivers' donor neighbours within
    ``r_max_um`` (K0 decays exponentially, so farther donors are negligible),
    keeps the nearest ``max_donors`` per receiver (``None``: every donor, which
    the fits use since the cap was found biased), and floors each distance at
    ``_MIN_DISTANCE_UM`` so a near-coincident donor can't blow up K0.
    ``receiver_keys`` (``group`` index labels, from ``_retained_receivers``)
    restricts the receivers to those and returns their rows in that order.

    Returns ``(growth, dist_padded, supp_padded, positions)``. ``growth`` is
    (n_cells,); ``positions`` is (n_cells,) — the chamber each RETAINED receiver
    cell-frame came from, so the caller can report the fit's actual chamber
    support instead of the number of positions it started with (a
    position whose receivers all lost their donors here contributed nothing, and
    the identity was discarded, so nothing downstream could correct the count).
    ``dist_padded`` is (n_cells, max_donors) padded with ``np.inf`` (K0(inf)=0, so
    padding contributes nothing to the field); ``supp_padded`` carries each donor's
    **suppression score** — its growth rate standardised within the group and
    negated, so a slow (suppressed) donor scores positive. Padding is 0
    (= group-average emission), as is a donor with unusable growth.

    The suppression score exists because a slower-growing donor may emit more
    or less than a fast one, and a uniform-emission field assumes that away; ``_fit_screened_diffusion`` uses this
    to fit an emission sensitivity instead. Receiver cells with no donor within
    range, or with a NaN growth, are dropped.
    """
    from scipy.spatial import KDTree

    growth_rows: list[float] = []
    dist_rows: list[np.ndarray] = []
    supp_rows: list[np.ndarray] = []
    pos_rows: list[Any] = []

    # Standardise donor growth across the whole group so the score is comparable
    # between frames and positions (a per-frame z-score would erase the very
    # dose-level suppression this is meant to capture).
    donor_growth_all = group.loc[group["channel"] != focal_channel, "growth"].to_numpy(dtype=float)
    finite_dg = donor_growth_all[np.isfinite(donor_growth_all)]
    dg_mean = float(np.mean(finite_dg)) if finite_dg.size else 0.0
    dg_sd = float(np.std(finite_dg)) if finite_dg.size else 0.0

    def _suppression(vals: np.ndarray) -> np.ndarray:
        if dg_sd <= 0:
            return np.zeros_like(vals)
        s = (dg_mean - vals) / dg_sd      # slow donor → positive
        return np.nan_to_num(s, nan=0.0, posinf=0.0, neginf=0.0)

    wanted = None if receiver_keys is None else set(np.asarray(receiver_keys).tolist())
    row_keys: list[Any] = []
    for _key, sub in group.groupby(["position", "frame"], sort=False):
        donors = sub[sub["channel"] != focal_channel]
        receivers = sub[sub["channel"] == focal_channel]
        if wanted is not None:
            receivers = receivers[receivers.index.isin(wanted)]
        if donors.empty or receivers.empty:
            continue
        recv_keys = receivers.index.to_numpy()
        donor_xy = donors[["x_um", "y_um"]].to_numpy(dtype=float)
        donor_supp = _suppression(donors["growth"].to_numpy(dtype=float))
        recv_xy = receivers[["x_um", "y_um"]].to_numpy(dtype=float)
        recv_growth = receivers["growth"].to_numpy(dtype=float)
        recv_pos = receivers["position"].to_numpy()
        tree = KDTree(donor_xy)
        neighbour_lists = tree.query_ball_point(recv_xy, r=r_max_um)
        for ri, idx in enumerate(neighbour_lists):
            gi = recv_growth[ri]
            if not idx or not math.isfinite(gi):
                continue
            idx_arr = np.asarray(idx, dtype=int)
            dists = np.linalg.norm(donor_xy[idx_arr] - recv_xy[ri], axis=1)
            dists = np.maximum(dists, _MIN_DISTANCE_UM)
            supp = donor_supp[idx_arr]
            if max_donors is not None and dists.size > max_donors:
                keep = np.argsort(dists)[:max_donors]   # nearest, keeping supp aligned
                dists, supp = dists[keep], supp[keep]
            growth_rows.append(float(gi))
            dist_rows.append(dists.astype(float))
            supp_rows.append(supp.astype(float))
            pos_rows.append(recv_pos[ri])
            row_keys.append(recv_keys[ri])

    if not dist_rows:
        empty = np.empty((0, max_donors or 0), dtype=float)
        return np.empty(0, dtype=float), empty, empty.copy(), np.empty(0)
    if receiver_keys is not None:
        # The caller's order (a subsample's draw order), not the groupby order.
        at = {k: i for i, k in enumerate(row_keys)}
        order = [at[k] for k in np.asarray(receiver_keys).tolist() if k in at]
        growth_rows = [growth_rows[i] for i in order]
        dist_rows = [dist_rows[i] for i in order]
        supp_rows = [supp_rows[i] for i in order]
        pos_rows = [pos_rows[i] for i in order]

    # Pad to the widest REAL row, not `max_donors`: every K0(inf)=0 column costs a
    # Bessel evaluation per cell per fit iteration and contributes exactly nothing.
    width = max(d.size for d in dist_rows)
    padded = np.full((len(dist_rows), width), np.inf, dtype=float)
    supp_padded = np.zeros((len(dist_rows), width), dtype=float)
    for i, (dists, supp) in enumerate(zip(dist_rows, supp_rows, strict=True)):
        padded[i, : dists.size] = dists
        supp_padded[i, : supp.size] = supp
    return (
        np.asarray(growth_rows, dtype=float),
        padded,
        supp_padded,
        np.asarray(pos_rows),
    )


def _field_share_beyond(dist_padded: np.ndarray, lam: float, k: int) -> float:
    """Share of the uniform-emission field at ℓ_s that donors beyond the nearest
    ``k`` carry, pooled over receivers: what the retired nearest-donor cap dropped. NaN
    without a finite ℓ_s; 0.0 when no receiver has more than ``k`` donors."""
    if not math.isfinite(lam) or lam <= 0 or dist_padded.size == 0:
        return math.nan
    if dist_padded.shape[1] <= k:
        return 0.0
    from scipy.special import k0

    nearest = np.sort(dist_padded, axis=1)
    kern = np.asarray(k0(nearest / lam), dtype=float)
    total = float(kern.sum())
    return float(kern[:, k:].sum()) / total if total > 0 else math.nan


def _field_for_lambda(
    dist_padded: np.ndarray,
    lam: float,
    supp_padded: np.ndarray | None = None,
    beta: float = 0.0,
) -> np.ndarray:
    """Screened-diffusion field per receiver cell: Σ_j w_j · K0(d_ij / ℓ_s).

    ``dist_padded`` is (n_cells, max_donors) with ``np.inf`` padding; K0(inf)=0
    so padding contributes nothing. ℓ_s must be positive.

    The donor weight is ``w_j = max(0, 1 + beta · suppression_j)``. With the
    default ``beta = 0`` every donor emits identically and this is exactly the
    original uniform-emission field — so existing behaviour is unchanged unless a
    caller opts in. ``beta > 0`` means a suppressed (slow) donor emits more,
    ``beta < 0`` less. The weight is floored at 0 because a negative
    emitter is unphysical and would let the optimiser fit a sink.
    """
    if lam <= 0:
        return np.zeros(dist_padded.shape[0], dtype=float)
    return _field_from_kernel(_kernel_for_lambda(dist_padded, lam), supp_padded, beta)


def _kernel_for_lambda(dist_padded: np.ndarray, lam: float) -> Any:
    """``K0(d_ij / ℓ_s)`` per (receiver, donor) — the whole cost of the field.

    Split out of ``_field_for_lambda`` so a fit whose optimiser perturbs
    parameters *other* than ℓ_s can hold this matrix and only redo the cheap
    weighted row sum (``_field_from_kernel``). Lives on the device when one is
    available (a cupy array, one download per field); ℓ_s must be
    positive.
    """
    cp = gpu_fft_module()
    if cp is not None:
        from cupyx.scipy.special import k0 as _k0_dev  # ty: ignore[import-not-found]

        return _k0_dev(cp.asarray(dist_padded, dtype=cp.float64) / lam)
    from scipy.special import k0

    return np.asarray(k0(dist_padded / lam), dtype=float)


def _field_from_kernel(
    kern: Any, supp_padded: np.ndarray | None = None, beta: float = 0.0
) -> np.ndarray:
    """Weighted row sum of a ``_kernel_for_lambda`` matrix, as a host array.

    Same arithmetic in the same order as the pre-split ``_field_for_lambda``,
    so a cached kernel gives a bit-identical field.
    """
    cp = gpu_fft_module()
    if cp is not None and isinstance(kern, cp.ndarray):
        if supp_padded is None or beta == 0.0:
            return cp.asnumpy(kern.sum(axis=1))
        w_d = cp.maximum(0.0, 1.0 + beta * cp.asarray(supp_padded, dtype=cp.float64))
        return cp.asnumpy((w_d * kern).sum(axis=1))
    if supp_padded is None or beta == 0.0:
        return kern.sum(axis=1)
    weights = np.maximum(0.0, 1.0 + beta * supp_padded)
    return (weights * kern).sum(axis=1)


def _monod(field: np.ndarray, g0: float, amp: float, k_m: float) -> np.ndarray:
    """Monod growth response to the metabolite field: g0 + A·f/(K_m + f)."""
    return g0 + amp * field / (k_m + field)


def _fit_monod_at_lambda(
    growth: np.ndarray, field: np.ndarray
) -> tuple[tuple[float, float, float], float]:
    """Inner fit: Monod (g0, A, K_m) at a fixed field; returns (params, r_squared).

    NaN params / NaN R² on a degenerate field or optimiser failure.
    """
    from scipy.optimize import curve_fit

    finite = np.isfinite(growth) & np.isfinite(field)
    g = growth[finite]
    f = field[finite]
    if g.size < 4 or float(np.ptp(f)) <= 0:
        return (math.nan, math.nan, math.nan), math.nan
    pos = f[f > 0]
    km0 = float(np.median(pos)) if pos.size else 1.0
    g0_seed = float(np.percentile(g, 10))
    amp_seed = float(np.percentile(g, 90) - np.percentile(g, 10)) or 1.0
    try:
        popt, _ = curve_fit(
            _monod, f, g,
            p0=[g0_seed, amp_seed, max(km0, 1e-6)],
            bounds=((-np.inf, -np.inf, _HALF_SATURATION_FLOOR), (np.inf, np.inf, np.inf)),
            maxfev=10000,
        )
    except (RuntimeError, ValueError, TypeError):
        return (math.nan, math.nan, math.nan), math.nan
    resid = g - _monod(f, *popt)
    ss_res = float(np.sum(resid ** 2))
    ss_tot = float(np.sum((g - np.mean(g)) ** 2))
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else math.nan
    return (float(popt[0]), float(popt[1]), float(popt[2])), r2


def _assess_saturation(k_m: float, amp: float, field: np.ndarray) -> dict[str, float | str]:
    """The saturation verdict beside ``fit_status``.

    ``saturation_status`` is, first match wins:

    - ``saturation_degenerate`` when the amplitude is negative (growth falls with
      the field: not an uptake response) or ``k_m`` is at or below
      ``_SATURATION_DEGENERATE_RATIO`` times the 5th percentile of ``field`` (the
      Monod term is saturated for every receiver, so A is collinear with g0);
    - ``saturation_unconstrained`` when ``k_m`` exceeds
      ``_SATURATION_UNCONSTRAINED_RATIO`` times the 95th percentile of ``field``
      (the field the fit's own receivers see: the linear regime);
    - ``ok`` otherwise, and ``no_fit`` when there is no finite ``k_m`` or a
      positive field to compare it with.

    The ratios and A/K_m, the quantity the fit does identify in the linear
    regime, are written beside it; A and K_m themselves stay in the table.
    """
    out: dict[str, float | str] = {
        "saturation_status": "no_fit",
        "half_saturation_over_field_p95": math.nan,
        "half_saturation_over_field_p5": math.nan,
        "amplitude_over_half_saturation": math.nan,
    }
    if not (math.isfinite(k_m) and k_m > 0):
        return out
    if math.isfinite(amp):
        out["amplitude_over_half_saturation"] = float(amp) / float(k_m)
    f = np.asarray(field, dtype=float)
    f = f[np.isfinite(f)]
    p95 = float(np.percentile(f, 95)) if f.size else math.nan
    if not (math.isfinite(p95) and p95 > 0):
        return out
    p5 = float(np.percentile(f, 5))
    ratio = float(k_m) / p95
    out["half_saturation_over_field_p95"] = ratio
    if p5 > 0:
        out["half_saturation_over_field_p5"] = float(k_m) / p5
    degenerate = (math.isfinite(amp) and amp < 0) or (
        p5 > 0 and float(k_m) <= _SATURATION_DEGENERATE_RATIO * p5
    )
    if degenerate:
        out["saturation_status"] = "saturation_degenerate"
    elif ratio > _SATURATION_UNCONSTRAINED_RATIO:
        out["saturation_status"] = "saturation_unconstrained"
    else:
        out["saturation_status"] = "ok"
    return out


def _assess_ell_s_support(
    growth: np.ndarray, dist_padded: np.ndarray, lam: float,
    field: np.ndarray | None = None,
) -> dict[str, float | str]:
    """How much the fit's R² depends on ℓ_s itself, beside ``fit_status``.

    Evaluates the runner's own inner Monod fit (``_fit_monod_at_lambda``) on the
    fit's own receivers at ℓ_s and at ``_ELL_S_REFERENCE_UM``; the field comes
    from ``_field_for_lambda``. ``delta_r2_ell_s_vs_100um`` is R²(ℓ_s) − R²(100 µm).

    ``ell_s_support`` is ``weak`` when that drop is below ``_ELL_S_WEAK_DELTA_R2``
    (a near-flat profile: the length is weakly identified), ``ok`` otherwise, and
    ``no_fit`` (delta NaN) when ℓ_s is not finite or either evaluation fails.
    ``field`` is the field already built at ℓ_s, when the caller holds it.
    """
    out: dict[str, float | str] = {
        "ell_s_support": "no_fit",
        "delta_r2_ell_s_vs_100um": math.nan,
    }
    if not (math.isfinite(lam) and lam > 0):
        return out
    if field is None:
        field = _field_for_lambda(dist_padded, lam)
    _, r2_fit = _fit_monod_at_lambda(growth, field)
    _, r2_ref = _fit_monod_at_lambda(
        growth, _field_for_lambda(dist_padded, _ELL_S_REFERENCE_UM)
    )
    if not (math.isfinite(r2_fit) and math.isfinite(r2_ref)):
        return out
    delta = float(r2_fit - r2_ref)
    out["delta_r2_ell_s_vs_100um"] = delta
    out["ell_s_support"] = "weak" if delta < _ELL_S_WEAK_DELTA_R2 else "ok"
    return out


def _delta_r2_field_beyond_depth(
    growth: np.ndarray, field: np.ndarray, depth_um: np.ndarray | None
) -> float:
    """R² of growth ~ field + depth minus growth ~ depth (linear), the fit's receivers.

    ADVISORY: how much the field explains beyond the chamber depth,
    which the model has no term for. It gates nothing and changes no status. NaN
    when depth is unknown (``depth_um`` None or an unresolved orientation), too few
    finite rows, or no variance in growth or in the field.
    """
    if depth_um is None:
        return math.nan
    g = np.asarray(growth, dtype=float)
    f = np.asarray(field, dtype=float)
    d = np.asarray(depth_um, dtype=float)
    if not (g.shape == f.shape == d.shape):
        return math.nan
    ok = np.isfinite(g) & np.isfinite(f) & np.isfinite(d)
    if int(ok.sum()) < 4:
        return math.nan
    g, f, d = g[ok], f[ok], d[ok]
    ss_tot = float(((g - g.mean()) ** 2).sum())
    if ss_tot <= 0 or float(np.ptp(f)) <= 0:
        return math.nan
    one = np.ones_like(g)

    def _r2(x: np.ndarray) -> float:
        b, *_ = np.linalg.lstsq(x, g, rcond=None)
        r = g - x @ b
        return 1.0 - float(r @ r) / ss_tot

    return _r2(np.column_stack([one, d, f])) - _r2(np.column_stack([one, d]))


def _assess_identifiability(
    lam: float, lam_se: float, r2: float, *, lam_lo: float, lam_hi: float
) -> tuple[float, str]:
    """Classify a fit as an identifiable ℓ_s measurement or flag why it is not.

    Returns ``(identifiable, fit_status)`` where ``identifiable`` is 1.0/0.0 and
    ``fit_status`` ∈ {"ok", "low_r2", "screening_length_pinned_low", "screening_length_pinned_high",
    "unidentified_se", "no_fit"}. The first failing check wins.
    """
    if not math.isfinite(lam) or not math.isfinite(r2):
        return 0.0, "no_fit"
    if r2 < _MIN_FIT_R2:
        return 0.0, "low_r2"
    span = lam_hi - lam_lo
    if span > 0:
        # The low bound is tested on a log scale: ℓ_s spans 2.3 decades, and 2% of the
        # linear span (~2 µm) refused every ℓ_s ≤ 2.49 µm, which the fit recovers on
        # planted data down to 0.75 µm (median within 2%). 0.5–100 µm →
        # 0.556 µm. A non-positive lam_lo has no log scale: the linear test stays.
        low_edge = (
            lam_lo * (lam_hi / lam_lo) ** _LAMBDA_BOUND_TOL
            if lam_lo > 0
            else lam_lo + _LAMBDA_BOUND_TOL * span
        )
        if lam <= low_edge:
            return 0.0, "screening_length_pinned_low"
        if lam >= lam_hi - _LAMBDA_BOUND_TOL * span:
            return 0.0, "screening_length_pinned_high"
    if not math.isfinite(lam_se) or (lam > 0 and lam_se >= lam):
        return 0.0, "unidentified_se"
    return 1.0, "ok"


def _fit_emission_sensitivity(
    growth: np.ndarray,
    dist_padded: np.ndarray,
    supp_padded: np.ndarray,
    *,
    seed: tuple[float, float, float, float],
    lam_lo: float,
    lam_hi: float,
) -> dict[str, float | str]:
    """Refit with a per-donor emission weight and return the extra parameters.

    Extends the uniform model by one parameter, ``beta`` in
    ``w_j = max(0, 1 + beta·suppression_j)``: does a **suppressed donor emit more,
    or less**? The uniform-emission field assumes it does neither — the amplitude silently absorbs it, so ``A`` is not comparable across
    doses. Nested at ``beta = 0``, so ``r_squared_weighted`` vs the uniform
    ``r_squared`` is a like-for-like comparison.

    This is a *reweighting*, not a rescaling: a global emission scalar would be
    exactly degenerate with ``K_m`` (``A·Ef/(K_m+Ef) ≡ A·f/(K_m/E+f)``), so only a
    per-donor weight — which changes the field's spatial pattern — is identifiable
    within a single (channel, Cm) fit.

    Best-effort: any failure leaves the uniform fit untouched and reports why.
    """
    from scipy.optimize import curve_fit

    if supp_padded.shape != dist_padded.shape or not np.any(supp_padded):
        return {"emission_status": "no_variation"}

    # Five parameters and only ℓ_s moves K0: curve_fit's numerical Jacobian
    # perturbs one at a time, so most evaluations reuse a cached kernel and redo
    # only the weighted row sum. TWO entries, not one: the Jacobian's
    # first column perturbs ℓ_s and the second restores it, so a one-entry cache
    # misses on both and reuses only 2 of 6 evaluations per iteration; two
    # entries reuse 4 of 6 (measured in the regression test). The matrix was
    # allocated per call anyway, so holding two is no extra memory.
    @lru_cache(maxsize=2)
    def _kern(lam: float) -> Any:
        return _kernel_for_lambda(dist_padded, lam)

    def _joint_w(
        _idx: np.ndarray, lam: float, g0: float, amp: float, k_m: float, beta: float
    ) -> np.ndarray:
        if lam <= 0:
            return _monod(_field_for_lambda(dist_padded, lam, supp_padded, beta), g0, amp, k_m)
        return _monod(_field_from_kernel(_kern(float(lam)), supp_padded, beta), g0, amp, k_m)

    try:
        popt, pcov = curve_fit(
            _joint_w, np.arange(growth.size, dtype=float), growth,
            p0=[*seed, 0.0],
            bounds=((lam_lo, -np.inf, -np.inf, _HALF_SATURATION_FLOOR, -_EMISSION_BETA_BOUND),
                    (lam_hi, np.inf, np.inf, np.inf, _EMISSION_BETA_BOUND)),
            maxfev=20000,
        )
        perr = np.sqrt(np.diag(pcov))
        field = _field_for_lambda(dist_padded, float(popt[0]), supp_padded, float(popt[4]))
        resid = growth - _monod(field, popt[1], popt[2], popt[3])
        ss_tot = float(np.sum((growth - np.mean(growth)) ** 2))
        r2 = 1.0 - float(np.sum(resid ** 2)) / ss_tot if ss_tot > 0 else math.nan
    except (RuntimeError, ValueError, TypeError) as exc:
        logger.debug("Emission-sensitivity refine failed: %s", exc)
        return {"emission_status": "refine_failed"}

    beta, beta_se = float(popt[4]), float(perr[4])
    # A beta whose standard error swallows it is not evidence of anything; say so
    # rather than letting a reader treat a noise-level number as a measurement.
    if not math.isfinite(beta_se) or beta_se >= abs(beta):
        status = "beta_unresolved"
    elif abs(beta) >= _EMISSION_BETA_BOUND * (1 - _LAMBDA_BOUND_TOL):
        status = "beta_pinned"
    else:
        status = "ok"
    return {
        "emission_beta": beta,
        "emission_beta_se": beta_se,
        "screening_length_weighted": float(popt[0]),
        "r_squared_weighted": float(r2),
        "emission_status": status,
    }


def _fit_screened_diffusion(
    growth: np.ndarray,
    dist_padded: np.ndarray,
    screening_grid: np.ndarray,
    supp_padded: np.ndarray | None = None,
) -> dict[str, float | str]:
    """Fit the screened-diffusion + Monod model: ℓ_s, g0, A, K_m, R².

    Grid-scans ℓ_s (inner Monod fit at each), picks the best-R² ℓ_s to seed a final
    joint 4-parameter least-squares refinement that recomputes the field for the
    fitted ℓ_s (giving ℓ_s a standard error). Falls back to the grid best if the
    joint refine fails. Returns a dict of NaNs when no ℓ_s yields a usable fit.
    """
    nan_result = {
        "screening_length_um": math.nan, "screening_length_se": math.nan,
        "baseline_growth": math.nan, "amplitude": math.nan,
        "half_saturation": math.nan, "r_squared": math.nan,
        "converged": 0.0, "identifiable": 0.0, "fit_status": "no_fit",
        "saturation_status": "no_fit", "half_saturation_over_field_p95": math.nan,
        "half_saturation_over_field_p5": math.nan,
        "amplitude_over_half_saturation": math.nan,
        "delta_r2_field_beyond_depth": math.nan,
        "ell_s_support": "no_fit", "delta_r2_ell_s_vs_100um": math.nan,
        # Emission-sensitivity extension (all NaN unless the weighted refine runs).
        "emission_beta": math.nan, "emission_beta_se": math.nan,
        "screening_length_weighted": math.nan, "r_squared_weighted": math.nan,
        "emission_status": "not_fitted",
    }
    best_r2 = -np.inf
    best_lam = math.nan
    best_params = (math.nan, math.nan, math.nan)
    for lam in screening_grid:
        field = _field_for_lambda(dist_padded, float(lam))
        params, r2 = _fit_monod_at_lambda(growth, field)
        if math.isfinite(r2) and r2 > best_r2:
            best_r2 = r2
            best_lam = float(lam)
            best_params = params
    if not math.isfinite(best_lam):
        return nan_result

    # Joint 4-parameter refinement seeded from the grid best. The model closes
    # over dist_padded and recomputes the field for the candidate ℓ_s; xdata is a
    # dummy index vector (curve_fit requires one).
    from scipy.optimize import curve_fit

    finite = np.isfinite(growth)
    g = growth[finite]
    dpad = dist_padded[finite]

    # K0 is the whole cost and only changes with ℓ_s; curve_fit's numerical
    # Jacobian perturbs one parameter at a time, so most evaluations reuse it
    # (the same cache the joint across-dose fit carries). Two entries:
    # the Jacobian perturbs ℓ_s first and restores it second, so a one-entry
    # cache misses on both (see _fit_emission_sensitivity).
    @lru_cache(maxsize=2)
    def _field(lam: float) -> np.ndarray:
        return _field_for_lambda(dpad, lam)

    def _joint(_idx: np.ndarray, lam: float, g0: float, amp: float, k_m: float) -> np.ndarray:
        return _monod(_field(float(lam)), g0, amp, k_m)

    lam_lo = float(screening_grid.min()) * _REFINE_LOWER_MULT
    lam_hi = float(screening_grid.max()) * _REFINE_UPPER_MULT
    g0, amp, k_m = best_params
    result = dict(nan_result)
    try:
        popt, pcov = curve_fit(
            _joint, np.arange(g.size, dtype=float), g,
            p0=[best_lam, g0, amp, max(k_m, 1e-6)],
            bounds=((lam_lo, -np.inf, -np.inf, _HALF_SATURATION_FLOOR),
                    (lam_hi, np.inf, np.inf, np.inf)),
            maxfev=20000,
        )
        perr = np.sqrt(np.diag(pcov))
        field = _field_for_lambda(dpad, float(popt[0]))
        resid = g - _monod(field, popt[1], popt[2], popt[3])
        ss_res = float(np.sum(resid ** 2))
        ss_tot = float(np.sum((g - np.mean(g)) ** 2))
        r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else math.nan
        identifiable, status = _assess_identifiability(
            float(popt[0]), float(perr[0]), float(r2), lam_lo=lam_lo, lam_hi=lam_hi
        )
        result.update({
            "screening_length_um": float(popt[0]),
            "screening_length_se": float(perr[0]),
            "baseline_growth": float(popt[1]),
            "amplitude": float(popt[2]),
            "half_saturation": float(popt[3]),
            "r_squared": float(r2),
            "converged": 1.0,
            "identifiable": identifiable,
            "fit_status": status,
        })
        result.update(_assess_saturation(
            float(popt[3]), float(popt[2]), field
        ))
        # Emission sensitivity, seeded from the converged uniform fit. Additive:
        # it never alters the uniform parameters above, so the headline ℓ_s is
        # unchanged and the two are directly comparable.
        if supp_padded is not None:
            result.update(_fit_emission_sensitivity(
                g, dpad, supp_padded[finite],
                seed=(float(popt[0]), float(popt[1]), float(popt[2]), float(popt[3])),
                lam_lo=lam_lo, lam_hi=lam_hi,
            ))
        return result
    except (RuntimeError, ValueError, TypeError) as exc:
        logger.debug("Joint interaction-model refine failed (using grid best): %s", exc)

    # Grid fallback (no ℓ_s standard error available → not identifiable).
    _, status = _assess_identifiability(
        best_lam, math.nan, float(best_r2), lam_lo=lam_lo, lam_hi=lam_hi
    )
    result.update({
        "screening_length_um": best_lam,
        "screening_length_se": math.nan,
        "baseline_growth": best_params[0],
        "amplitude": best_params[1],
        "half_saturation": best_params[2],
        "r_squared": float(best_r2),
        "converged": 0.0,
        "identifiable": 0.0,
        "fit_status": status if status != "ok" else "unidentified_se",
    })
    result.update(_assess_saturation(
        best_params[2], best_params[1], _field_for_lambda(dpad, best_lam)
    ))
    return result


# ---------------------------------------------------------------------------
# Joint across-dose emission fit
# ---------------------------------------------------------------------------


def _fit_joint_across_doses(
    blocks: list[tuple[Any, np.ndarray, np.ndarray]],
    screening_grid: np.ndarray,
) -> dict[str, Any]:
    """Fit every dose at once with ℓ_s shared and one emission scale per dose.

    **Why the per-dose fit cannot answer this.** ``_fit_emission_sensitivity``
    reweights donors *within* a dose because a global emission scale is exactly
    degenerate with ``K_m`` inside a single fit — ``A·E·f/(K_m + E·f)`` is the
    same curve as ``A·f/(K_m/E + f)``, so no per-dose fit can see that donors at
    one dose emit twice as much as donors at another. Where the per-donor
    reweighting leaves β unresolved or of either sign, that is a limit of the
    parameterisation, not a measurement of emission.

    The degeneracy breaks the moment the saturation curve is **shared**. Fitting

        growth_i = g0_c + A · (E_c · f_i(ℓ_s)) / (K_m + E_c · f_i(ℓ_s))

    with ``ℓ_s``, ``A`` and ``K_m`` common to every dose *c* and only ``E_c`` and
    the baseline ``g0_c`` free per dose leaves one global scale un-anchored, so
    the lowest level's ``E`` is pinned to 1 and every other ``E_c`` is read as
    **emission relative to that reference dose**: ``E_c > 1`` means donors at
    that dose emit more than at the reference, ``E_c < 1`` less, read in the
    receiver's fit.

    ``g0_c`` must stay free — the receiver's donor-free baseline can itself
    change with dose (a drug-sensitive receiver slows on its own); a shared
    baseline would force that change into ``E_c`` and *invert* the result.
    ``A`` is shared **by assumption**: it and ``E_c`` both scale the response
    (``A`` the plateau, ``E_c`` the onset), so freeing both would reintroduce
    the confound this fit exists to remove.

    Three fits are therefore reported, not one:

    * the model itself (``r_squared``);
    * the nested **uniform-emission null**, every ``E_c`` = 1
      (``r_squared_uniform_emission``) — "does letting emission vary explain
      anything at all?";
    * the **free-amplitude rival**, emission uniform but the receiver's ceiling
      ``A_c`` free per level (``r_squared_free_amplitude``). It has exactly as
      many parameters as the model, so the two R² compare directly, and if the
      rival wins, ``E_c`` is describing the receiver's dose response rather than
      the donor's emission — reported as
      ``emission_confounded_by_amplitude``. That is not hypothetical: on
      the 2025-05-29 experiment's drug split the receiver's independent per-dose amplitude spans
      56×, and the emission reading comes out with the sign *reversed*.

    Note both R² and the standard errors treat cell-frames as independent, which
    they are not (cells share a chamber); read them as relative, not as
    inference.

    ``blocks`` is ``[(level, growth, dist_padded), ...]`` **already ordered**,
    lowest level first — the reference is ``blocks[0]``. Best-effort: any
    failure returns a ``joint_status`` saying why and no numbers.
    """
    from scipy.optimize import curve_fit

    n_lv = len(blocks)
    if n_lv < _JOINT_MIN_LEVELS:
        return {"joint_status": "single_level"}
    growth_all = np.concatenate([g for _, g, _ in blocks])
    if not np.any(np.isfinite(growth_all)):
        return {"joint_status": "no_fit"}

    # K0 is the whole cost and it only changes when ℓ_s does. curve_fit's
    # numerical Jacobian perturbs one parameter at a time, so most evaluations
    # per iteration reuse the cached fields. Two entries: the Jacobian perturbs
    # ℓ_s first and restores it second, so a one-entry cache misses on both
    # (see _fit_emission_sensitivity).
    @lru_cache(maxsize=2)
    def _fields(lam: float) -> list[np.ndarray]:
        return [_field_for_lambda(d, lam) for _, _, d in blocks]

    def _predict(lam: float, amp: float, k_m: float,
                 g0s: Any, scales: Any) -> np.ndarray:
        fields = _fields(float(lam))
        return np.concatenate([
            _monod(float(scales[i]) * fields[i], float(g0s[i]), amp, k_m)
            for i in range(n_lv)
        ])

    ones = [1.0] * n_lv

    def _r2(pred: np.ndarray) -> float:
        ss_tot = float(np.sum((growth_all - np.mean(growth_all)) ** 2))
        if ss_tot <= 0:
            return math.nan
        return 1.0 - float(np.sum((growth_all - pred) ** 2)) / ss_tot

    # 1. Grid-scan the shared ℓ_s under uniform emission — a well-conditioned
    #    seed for both models (the free-E fit starts from E_c = 1, its own null).
    best = (-np.inf, math.nan, None)
    for lam in screening_grid:
        fields = _fields(float(lam))

        def _uniform_at_lam(_x: np.ndarray, *p: float,
                            _f: list[np.ndarray] = fields) -> np.ndarray:
            return np.concatenate([
                _monod(_f[i], p[2 + i], p[0], p[1]) for i in range(n_lv)
            ])

        seed_g0 = [float(np.percentile(g[np.isfinite(g)], 10))
                   if np.any(np.isfinite(g)) else 0.0 for _, g, _ in blocks]
        pos = np.concatenate([f[f > 0] for f in fields]) if fields else np.empty(0)
        km0 = float(np.median(pos)) if pos.size else 1.0
        amp0 = float(np.percentile(growth_all, 90) - np.percentile(growth_all, 10)) or 1.0
        try:
            popt, _ = curve_fit(
                _uniform_at_lam, np.arange(growth_all.size, dtype=float), growth_all,
                p0=[amp0, max(km0, 1e-6), *seed_g0],
                bounds=((-np.inf, _HALF_SATURATION_FLOOR, *([-np.inf] * n_lv)),
                        (np.inf, np.inf, *([np.inf] * n_lv))),
                maxfev=10000,
            )
        except (RuntimeError, ValueError, TypeError):
            continue
        r2 = _r2(_predict(float(lam), popt[0], popt[1], popt[2:], ones))
        if math.isfinite(r2) and r2 > best[0]:
            best = (r2, float(lam), popt)
    if best[2] is None:
        return {"joint_status": "no_fit"}
    _, best_lam, best_p = best
    seed = [best_lam, float(best_p[0]), float(best_p[1]), *(float(v) for v in best_p[2:])]

    lam_lo = float(screening_grid.min()) * _REFINE_LOWER_MULT
    lam_hi = float(screening_grid.max()) * _REFINE_UPPER_MULT
    shared_lo = (lam_lo, -np.inf, _HALF_SATURATION_FLOOR, *([-np.inf] * n_lv))
    shared_hi = (lam_hi, np.inf, np.inf, *([np.inf] * n_lv))

    def _null(_x: np.ndarray, *p: float) -> np.ndarray:
        return _predict(p[0], p[1], p[2], p[3:], ones)

    def _free(_x: np.ndarray, *p: float) -> np.ndarray:
        return _predict(p[0], p[1], p[2], p[3:3 + n_lv], (1.0, *p[3 + n_lv:]))

    def _amp_free(_x: np.ndarray, *p: float) -> np.ndarray:
        """Rival reading: emission uniform, the RECEIVER's ceiling varies instead.

        Exactly as many free parameters as ``_free`` (n-1 extra amplitudes against
        n-1 extra emission scales), so their R² compare directly.
        """
        fields = _fields(float(p[0]))
        return np.concatenate([
            _monod(fields[i], float(p[2 + i]), float(p[2 + n_lv + i]), p[1])
            for i in range(n_lv)
        ])

    xdata = np.arange(growth_all.size, dtype=float)
    try:
        null_p, _ = curve_fit(
            _null, xdata, growth_all, p0=seed,
            bounds=(shared_lo, shared_hi), maxfev=20000,
        )
        r2_uniform = _r2(_predict(null_p[0], null_p[1], null_p[2], null_p[3:], ones))
    except (RuntimeError, ValueError, TypeError) as exc:
        logger.debug("Joint uniform-emission fit failed: %s", exc)
        null_p, r2_uniform = np.asarray(seed, dtype=float), math.nan

    try:
        popt, pcov = curve_fit(
            _free, xdata, growth_all,
            p0=[*(float(v) for v in null_p), *([1.0] * (n_lv - 1))],
            bounds=((*shared_lo, *([_EMISSION_SCALE_MIN] * (n_lv - 1))),
                    (*shared_hi, *([_EMISSION_SCALE_MAX] * (n_lv - 1)))),
            maxfev=40000,
        )
        perr = np.sqrt(np.diag(pcov))
        r2 = _r2(_predict(popt[0], popt[1], popt[2], popt[3:3 + n_lv],
                          (1.0, *popt[3 + n_lv:])))
    except (RuntimeError, ValueError, TypeError) as exc:
        logger.debug("Joint across-dose emission fit failed: %s", exc)
        return {"joint_status": "refine_failed"}

    # The rival reading, fitted at equal cost. A shared A is the one assumption
    # E_c rests on, and it is the assumption most likely to be false: if the drug
    # also moves the RECEIVER's growth ceiling, that lands in E_c and can invert
    # its sign. Measured on the 2025-05-29 experiment's drug split the receiver's per-dose amplitude
    # spans 56x, and the emission reading came out backwards — so this is not a
    # hypothetical. Same parameter count ⇒ the two R² compare directly, and if
    # the amplitude reading is at least as good, E_c is not evidence of emission.
    try:
        amp_p, _ = curve_fit(
            _amp_free, xdata, growth_all,
            p0=[float(null_p[0]), float(null_p[2]),
                *(float(v) for v in null_p[3:]), *([float(null_p[1])] * n_lv)],
            bounds=((lam_lo, _HALF_SATURATION_FLOOR, *([-np.inf] * 2 * n_lv)),
                    (lam_hi, np.inf, *([np.inf] * 2 * n_lv))),
            maxfev=40000,
        )
        fields_a = _fields(float(amp_p[0]))
        r2_free_amp = _r2(np.concatenate([
            _monod(fields_a[i], float(amp_p[2 + i]),
                   float(amp_p[2 + n_lv + i]), amp_p[1])
            for i in range(n_lv)
        ]))
    except (RuntimeError, ValueError, TypeError) as exc:
        logger.debug("Joint free-amplitude control fit failed: %s", exc)
        r2_free_amp = math.nan
    # Both models add the same n-1 parameters to the same uniform-emission null,
    # so score them by how much of that null's residual each one buys back.
    gain = r2 - r2_uniform if math.isfinite(r2_uniform) else math.nan
    rival_gain = r2_free_amp - r2_uniform if math.isfinite(r2_uniform) else math.nan
    confounded = float(
        not math.isfinite(gain) or not math.isfinite(rival_gain)
        or gain <= 0
        or rival_gain >= _EMISSION_RIVAL_TOL * gain
    )

    identifiable, status = _assess_identifiability(
        float(popt[0]), float(perr[0]), float(r2), lam_lo=lam_lo, lam_hi=lam_hi
    )
    # A NEGATIVE shared amplitude means more field goes with LESS growth. Whatever
    # that is, it is not cross-feeding, so E_c scaling it is not an emission
    # measurement. Observed on real data at R² = 0.052 — narrowly ABOVE the R²
    # gate — so the existing checks do not always catch it. Refuse a fit outside
    # the model's domain, don't rank it by R².
    if math.isfinite(float(popt[1])) and float(popt[1]) < 0:
        identifiable, status = 0.0, "amplitude_negative"
    scales = [1.0, *(float(v) for v in popt[3 + n_lv:])]
    scale_ses = [math.nan, *(float(v) for v in perr[3 + n_lv:])]
    levels: list[dict[str, Any]] = []
    for i, (level, growth, _dist) in enumerate(blocks):
        se = scale_ses[i]
        pinned = i > 0 and (
            scales[i] <= _EMISSION_SCALE_MIN * (1 + _LAMBDA_BOUND_TOL)
            or scales[i] >= _EMISSION_SCALE_MAX * (1 - _LAMBDA_BOUND_TOL)
        )
        # "Differs from the reference" needs the interval around E_c to clear 1.
        # The reference itself is pinned, not measured, so it is neither.
        differs = (
            0.0 if i == 0 or not math.isfinite(se) or pinned
            else float(abs(scales[i] - 1.0) > _EMISSION_DIFFERS_SE * se)
        )
        levels.append({
            "level": level,
            "n_cells": int(growth.size),
            "is_reference": float(i == 0),
            "emission_scale": scales[i],
            "emission_scale_se": se,
            "emission_scale_pinned": float(pinned),
            "emission_differs_from_reference": differs,
            "baseline_growth": float(popt[3 + i]),
        })
    return {
        "joint_status": status,
        "joint_identifiable": identifiable,
        "reference_level": blocks[0][0],
        "screening_length_um": float(popt[0]),
        "screening_length_se": float(perr[0]),
        "amplitude": float(popt[1]),
        "half_saturation": float(popt[2]),
        "r_squared": float(r2),
        "r_squared_uniform_emission": float(r2_uniform),
        "r_squared_free_amplitude": float(r2_free_amp),
        "emission_confounded_by_amplitude": confounded,
        "delta_r_squared": (
            float(r2 - r2_uniform) if math.isfinite(r2_uniform) else math.nan
        ),
        "n_levels": n_lv,
        "levels": levels,
    }


def _analyse_joint_emission(
    blocks_by_channel: Mapping[str, list[tuple[Any, np.ndarray, np.ndarray]]],
    screening_grid: np.ndarray,
) -> pd.DataFrame:
    """One joint across-dose fit per focal channel → a per-(channel, level) frame.

    Best-effort per channel: a channel with a single usable level, or whose fit
    does not converge, contributes a status row with no numbers rather than
    disappearing — a refused fit is a result (see ``_assess_identifiability``).
    """
    rows: list[dict[str, Any]] = []
    for channel, blocks in blocks_by_channel.items():
        fit = _fit_joint_across_doses(blocks, screening_grid)
        shared = {k: v for k, v in fit.items() if k != "levels"}
        levels = fit.get("levels")
        if not levels:
            logger.info(
                "interaction_model: joint across-dose fit for %s not usable (%s)",
                channel, fit.get("joint_status"),
            )
            rows.append({
                "channel": channel,
                "level": blocks[0][0] if blocks else None,
                **shared,
            })
            continue
        for lv in levels:
            rows.append({"channel": channel, **lv, **shared})
    frame = pd.DataFrame(rows)
    if not frame.empty and "level" in frame.columns:
        frame = frame.sort_values(["channel", "level"]).reset_index(drop=True)
    return frame


# ---------------------------------------------------------------------------
# Per-(channel, Cm) orchestration
# ---------------------------------------------------------------------------




def _analyse_groups(
    points: pd.DataFrame,
    channels: tuple[str, ...],
    screening_grid: np.ndarray,
    *,
    min_cells: int,
    r_max_um: float,
    max_donors: int | None,
    max_fit_cells: int,
    seed: int = _SUBSAMPLE_SEED,
    sparse_pairs: frozenset[tuple[int, str]] = frozenset(),
    coupled_pairs: frozenset[tuple[int, str]] = frozenset(),
    axis: GroupAxis | None = None,
) -> tuple[
    pd.DataFrame,
    dict[tuple[str, Any], tuple[np.ndarray, np.ndarray]],
    dict[str, list[tuple[Any, np.ndarray, np.ndarray]]],
]:
    """Fit the screened-diffusion model per (focal channel, Cm dose).

    ``sparse_pairs``: ``(position, channel)`` below
    ``growth_analysis.min_cells_per_frame``. Their cells are dropped as RECEIVERS
    of that channel — from its per-level fit and the joint fit's blocks, before
    the subsample, so a run with none draws exactly what it drew before — and
    stay DONORS to the other channel at the same position. A DECLARED position
    (``(pos, ANY_CHANNEL)``) leaves whole, donors included.

    ``axis`` names a level in the log lines (`level_text`); it changes
    no number, and the subsample's seed key keeps its own text (`_group_rng`).

    Returns the per-group summary frame, a ``{(channel, cm): (growth, field)}``
    map (field evaluated at the fitted ℓ_s) for the Monod-fit overlay plot, and
    ``{channel: [(level, growth, dist_padded), ...]}`` ordered by level — the raw
    distances the joint across-dose fit needs, which cannot be replaced by the
    field because the joint fit refits ℓ_s.

    ``n_positions`` in the summary is the chamber support of the FIT — the
    positions the fitted cells came from — with ``n_positions_requested`` and the
    two ``n_positions_excluded_*`` columns accounting for the difference.
    """
    rows: list[dict[str, Any]] = []
    fit_data: dict[tuple[str, Any], tuple[np.ndarray, np.ndarray]] = {}
    blocks: dict[str, list[tuple[Any, np.ndarray, np.ndarray]]] = {}
    # Every group draws from its OWN generators, seeded from `seed`
    # plus the (channel, level) identity: the per-dose subsample ("dose" stream)
    # and the joint fit's extra subsample ("joint" stream) never share a stream,
    # so adding the joint fit moves no per-dose draw, and removing a chamber from
    # one group cannot move any OTHER group's draw (a shared sequential stream
    # moved GFP Cm 16's screening length 8.13 -> 6.18 um when two other groups
    # lost a chamber). The joint stream's base is its own constant.
    # One canonical row order first: the draw below is by row position.
    df = _in_cell_order(points.dropna(subset=["level"]))
    # A DECLARED position leaves whole — donors too, not only as a
    # receiver: a donor's growth enters the within-group standardisation of
    # every donor's suppression score, so a chamber kept as a donor would still
    # move the emission fit of every other chamber.
    if sparse_pairs:
        df = df[~declared_pair_mask(df, sparse_pairs)]
    # A COUPLED position (a prototroph + auxotroph pair in a dose
    # split with one strain below the gate) leaves whole, donors included, like a
    # declared one. That differs from a lone sparse channel, which stays a donor
    # to its partner: there the partner is a sound receiver and the sparse
    # strain's few cells are still real neighbours. Here the user's decision is
    # that the chamber is not a replicate of the co-culture at all, and a donor's
    # growth enters the within-group standardisation of every donor's score.
    if coupled_pairs:
        df = df[~declared_pair_mask(
            df, frozenset((p, ANY_CHANNEL) for p, _ in coupled_pairs)
        )]
    cms = sorted(df["level"].dropna().unique())
    for focal in channel_groups(df, channels):
        for cm in cms:
            group = df[df["level"] == cm]
            n_recv_before = int((group["channel"] == focal).sum())
            if sparse_pairs:
                group = without_sparse_pairs(group, sparse_pairs, only_channel=focal)
            recv = group[group["channel"] == focal]
            if recv.empty:
                if n_recv_before:
                    logger.info(
                        "interaction_model: %s %s skipped (every receiver position "
                        "is below growth_analysis.min_cells_per_frame)",
                        focal, level_text(cm, axis),
                    )
                continue
            # The chamber support is counted from the cells the fit actually
            # used, not from the receivers this group started with.
            # `_collect_donor_distances` drops every receiver with no donor in
            # range or no finite growth, and the subsample below drops more, so
            # the prefilter count overstates how many chambers the estimate
            # rests on. Both are reported, with the losses split by cause —
            # same shape as `lineage_selection`'s n_positions_requested.
            candidates = set(recv["position"].dropna().unique().tolist())
            growth, recv_positions, recv_keys = _retained_receivers(
                group, focal, r_max_um=r_max_um
            )
            collected = set(np.unique(recv_positions).tolist()) if recv_positions.size else set()
            if growth.size < min_cells:
                logger.info(
                    "interaction_model: %s %s skipped "
                    "(%d receiver cell-frames < %d)",
                    focal, level_text(cm, axis), growth.size, min_cells,
                )
                continue
            if growth.size > max_fit_cells:
                sel = _group_rng(seed, "dose", focal, cm).choice(growth.size, size=max_fit_cells, replace=False)
                recv_keys = recv_keys[sel]
            # Distances for the fitted receivers only, so `max_donors=None` (every
            # donor in range) costs the subsample, not the whole group.
            growth, dist_padded, supp_padded, recv_positions = _collect_donor_distances(
                group, focal, r_max_um=r_max_um, max_donors=max_donors,
                receiver_keys=recv_keys,
            )
            fitted = set(np.unique(recv_positions).tolist()) if recv_positions.size else set()
            fit = _fit_screened_diffusion(
                growth, dist_padded, screening_grid, supp_padded
            )
            fit["field_share_beyond_256_donors"] = _field_share_beyond(
                dist_padded, float(fit["screening_length_um"]), _MAX_DONORS_PER_CELL
            )
            lam_fit = float(fit["screening_length_um"])
            field = (
                _field_for_lambda(dist_padded, lam_fit)
                if math.isfinite(lam_fit) else None
            )
            # Advisory only: the receivers' depth, in the fit's order
            # (the collector keeps exactly the retained receivers, in `recv_keys`
            # order); a length mismatch means they diverged, so say nothing.
            depth = None
            if field is not None and "depth_um" in group.columns:
                depth = group.loc[recv_keys, "depth_um"].to_numpy(dtype=float)
                if depth.size != growth.size:
                    depth = None
            fit["delta_r2_field_beyond_depth"] = (
                _delta_r2_field_beyond_depth(growth, field, depth)
                if field is not None else math.nan
            )
            # Advisory, like the depth check: the profile drop to
            # 100 µm on the same rows; changes no fitted value and no status.
            fit.update(
                _assess_ell_s_support(growth, dist_padded, lam_fit, field)
                if field is not None else _assess_ell_s_support(
                    growth, dist_padded, math.nan)
            )
            rows.append({
                "channel": focal,
                "level": cm,
                "n_cells": int(growth.size),
                "n_positions": len(fitted),
                "n_positions_requested": len(candidates),
                "n_positions_excluded_no_donors": len(candidates - collected),
                "n_positions_excluded_subsample": len(collected - fitted),
                **fit,
            })
            if field is not None:
                fit_data[(focal, cm)] = (growth, field)
            # Stash for the joint across-dose fit, subsampled again and trimmed
            # to the donor columns actually used (distances are left-packed per
            # row, the rest is +inf padding) — this is what keeps every level's
            # matrix in memory at once affordable.
            jg, jd = growth, dist_padded
            if jg.size > _JOINT_MAX_CELLS_PER_LEVEL:
                jsel = _group_rng(
                    _JOINT_SUBSAMPLE_SEED, "joint", focal, cm).choice(
                    jg.size, size=_JOINT_MAX_CELLS_PER_LEVEL, replace=False)
                jg, jd = jg[jsel], jd[jsel]
            n_used = int(np.isfinite(jd).sum(axis=1).max()) if jd.size else 0
            blocks.setdefault(focal, []).append(
                (cm, jg.copy(), jd[:, : max(n_used, 1)].copy())
            )
    summary = pd.DataFrame(rows)
    if not summary.empty:
        summary = summary.sort_values(
            ["channel", "level"]
        ).reset_index(drop=True)
    return summary, fit_data, blocks


# ---------------------------------------------------------------------------
# Plotting (main thread — [INV-12]; workers return frames only)
# ---------------------------------------------------------------------------


#: The foot note of every figure that draws ``screening_length_se`` as an error
#: bar. The SE is the fit's precision with the cell-frames taken as
#: independent; leaving one chamber out moved ℓ_s about 10 times further (median
#: 9.6), so the bar is not the error between chambers. Says what the bar covers
#: and calculates nothing new.
ELL_S_BAR_NOTE = "Error bars: fit precision only, not chamber-to-chamber spread."


def _plot_screening_length_vs_cm(
    summary: pd.DataFrame, out: Path, color_map: dict[str, str],
    axis: GroupAxis | None, suffix: str = "",
) -> list[str]:
    """Fitted mechanistic interaction length ℓ_s vs Cm (both channels, ±SE)."""
    df = summary.dropna(subset=["screening_length_um"])
    if df.empty:
        return []
    fig, ax = plt.subplots(figsize=(7, 5))
    has_ident = "identifiable" in df.columns
    any_ident = False
    bars_drawn = False
    for ch in sorted(df["channel"].astype(str).unique()):
        sub = df[df["channel"].astype(str) == ch].sort_values("level")
        colour = channel_colour(color_map, ch)
        if has_ident:
            ident = sub[pd.to_numeric(sub["identifiable"], errors="coerce") > 0]
            other = sub[~(pd.to_numeric(sub["identifiable"], errors="coerce") > 0)]
        else:
            ident, other = sub, sub.iloc[0:0]
        # A flat profile: the fit is accepted but its length is
        # weakly identified, so it is drawn as a refused point is, not a value.
        weak = ident.iloc[0:0]
        if "ell_s_support" in ident.columns:
            weak_mask = ident["ell_s_support"].astype(str) == "weak"
            weak, ident = ident[weak_mask], ident[~weak_mask]
        # Identifiable fits: solid line + error bars (the real measurements).
        if not ident.empty:
            any_ident = True
            bars_drawn = True
            se = pd.to_numeric(ident["screening_length_se"], errors="coerce").to_numpy(dtype=float)
            ax.errorbar(
                ident["level"].to_numpy(dtype=float),
                ident["screening_length_um"].to_numpy(dtype=float),
                yerr=np.where(np.isfinite(se), se, 0.0),
                fmt="o-", capsize=3, label=channel_legend(color_map, ch), color=colour,
            )
        # Non-identifiable fits: faded hollow markers, no line — shown for
        # transparency (flat/absent signal railed ℓ_s to a bound), not as a value.
        if not other.empty:
            ax.scatter(
                other["level"].to_numpy(dtype=float),
                other["screening_length_um"].to_numpy(dtype=float),
                facecolors="none", edgecolors=colour, alpha=0.4, marker="o",
                label=f"{channel_legend(color_map, ch)}, not identifiable",
            )
        if not weak.empty:
            any_ident = True
            ax.scatter(
                weak["level"].to_numpy(dtype=float),
                weak["screening_length_um"].to_numpy(dtype=float),
                facecolors="none", edgecolors=colour, alpha=0.4, marker="o",
                label=f"{channel_legend(color_map, ch)} (flat profile: length weakly identified)",
            )
    # The axis is framed on the identifiable fits alone: a refused one railed at
    # its bound (100 µm beside real 4-10 µm) squashed every real value against
    # the floor. Refused points beyond it are counted, not dropped.
    ident_mask = (
        pd.to_numeric(df["identifiable"], errors="coerce").fillna(0) > 0
        if has_ident else pd.Series(True, index=df.index)
    )
    ell = pd.to_numeric(df["screening_length_um"], errors="coerce")
    if any_ident:
        frame_on_values(ax, ell[ident_mask], ell, noun="not-identifiable point(s)")
    else:
        ax.text(
            0.5, 0.97, "no identifiable fit: every point is a refused fit, not a value",
            transform=ax.transAxes, ha="center", va="top", fontsize=9, color="#888888",
        )
    _apply_plot_style(
        ax, xlabel=axis_label(axis), ylabel="Interaction length ℓ_s (µm)",
        title=f"Mechanistic interaction length (screened diffusion){axis_vs_phrase(axis)}",
    )
    ax.legend(fontsize=9)
    fig.tight_layout()
    name = f"interaction_model_screening_length_vs_{axis_slug(axis)}{suffix}.png"
    # Every fit refused: the hollow markers are a statement that ℓ_s could not be
    # measured, not a measurement — written for the record, not for the phone.
    with active_footnote(ELL_S_BAR_NOTE if bars_drawn else None):
        _save_figure_atomic(
            fig, out / name, dpi=PLOT_DPI,
            uninformative=None if any_ident else "no identifiable fit in any group",
        )
    plt.close(fig)
    return [name]


def _plot_emission_scaling_vs_cm(
    joint: pd.DataFrame, out: Path, color_map: dict[str, str],
    axis: GroupAxis | None, suffix: str = "",
) -> list[str]:
    """Per-dose donor emission E_c (relative to the reference dose) vs Cm, ±SE.

    Log y, because E is a ratio and 0.5× must read as far from 1 as 2×. The
    reference level sits on the E = 1 guide by construction and is drawn hollow
    so it is not mistaken for a measurement.

    A channel whose free-amplitude rival fits at least as well is drawn **dashed
    and faded** and labelled, because there E_c is not evidence about emission.
    The runner computing a quality flag that its own figure then ignores is the
    defect this suite keeps rediscovering — see the identifiability treatment on
    the sibling plots.
    """
    if joint.empty or "emission_scale" not in joint.columns:
        return []
    df = joint.dropna(subset=["emission_scale"])
    df = df[pd.to_numeric(df["level"], errors="coerce").notna()]
    if df.empty:
        return []
    fig, ax = plt.subplots(figsize=(7, 5))
    # Keyed in the legend: with every fit refused the panel has no y ticks, and
    # the dashed line would otherwise read as nothing.
    ax.axhline(
        1.0, color="#5A5A5A", linestyle="--", linewidth=1, zorder=0,
        label="E = 1 (reference level)",
    )
    ref_labelled = False
    framing: list[np.ndarray] = []
    shown_all: list[np.ndarray] = []

    def _is_evidence(frame: pd.DataFrame) -> bool:
        confounded = pd.to_numeric(
            frame.get("emission_confounded_by_amplitude", 0), errors="coerce"
        ).fillna(0).gt(0).any()
        usable = pd.to_numeric(
            frame.get("joint_identifiable", 1), errors="coerce"
        ).fillna(0).gt(0).all()
        return bool(usable and not confounded)

    # No channel is evidence: the refused series are not drawn at their scale
    # (they would own the axis and read as values); the figure says so, as the
    # screening-length figure does.
    none_usable = not any(
        _is_evidence(df[df["channel"].astype(str) == c].sort_values("level"))
        for c in df["channel"].astype(str).unique()
    )
    for ch in sorted(df["channel"].astype(str).unique()):
        sub = df[df["channel"].astype(str) == ch].sort_values("level")
        if none_usable:
            continue
        colour = channel_colour(color_map, ch)
        x = sub["level"].to_numpy(dtype=float)
        y = sub["emission_scale"].to_numpy(dtype=float)
        se = pd.to_numeric(sub["emission_scale_se"], errors="coerce").to_numpy(dtype=float)
        confounded = bool(
            pd.to_numeric(
                sub.get("emission_confounded_by_amplitude", 0), errors="coerce"
            ).fillna(0).gt(0).any()
        )
        usable = bool(
            pd.to_numeric(
                sub.get("joint_identifiable", 1), errors="coerce"
            ).fillna(0).gt(0).all()
        )
        shown_all.append(y)
        if usable and not confounded:
            framing.append(y)
        note = (
            " (confounded with amplitude)" if confounded
            else "" if usable else " (fit not usable)"
        )
        ax.errorbar(
            x, y, yerr=np.where(np.isfinite(se), se, 0.0),
            fmt="o-" if (usable and not confounded) else "o--",
            capsize=3, color=colour,
            alpha=1.0 if (usable and not confounded) else 0.4,
            # The row is the RECEIVER's fit: the emission is its partner's, so
            # the legend names who receives it.
            label=f"Received by {channel_legend(color_map, ch)}{note}",
        )
        ref = sub[pd.to_numeric(sub["is_reference"], errors="coerce") > 0]
        if not ref.empty:
            # One legend entry for the pinned reference, not one per channel —
            # every channel shares the same reference level by construction.
            ax.scatter(
                ref["level"].to_numpy(dtype=float),
                ref["emission_scale"].to_numpy(dtype=float),
                facecolors="white", edgecolors=colour, zorder=3,
                label=None if ref_labelled else "Reference level (pinned)",
            )
            ref_labelled = True
    ax.set_yscale("log")
    if none_usable:
        _state_no_usable(
            ax,
            f"no usable emission fit: all {len(df)} fits\nare refused or "
            "confounded, not values",
            df["level"], y=0.97,
        )
    # Framed on the fits that are evidence (usable, not confounded with the
    # amplitude) and the E = 1 reference; a refused series stays drawn but
    # cannot own the scale, and what falls off it is counted.
    if framing:
        frame_on_values(
            ax, np.concatenate([np.ones(1), *framing]), np.concatenate(shown_all),
            noun="refused/confounded point(s)",
        )
    _apply_plot_style(
        ax, xlabel=axis_label(axis),
        ylabel="Partner emission relative to reference",
        title=f"Partner emission per {axis_title_suffix(axis)} level (joint fit)",
    )
    # Outside the axes: a confounded/unresolved fit has error bars spanning the
    # whole panel, and an inset legend lands on top of them.
    # One column: "Received by <cell type> (confounded with amplitude)" is too
    # wide for two, which ran off both canvas edges ([INV-23]).
    if ax.get_legend_handles_labels()[0]:
        ax.legend(fontsize=8, loc="upper center", bbox_to_anchor=(0.5, -0.14), ncol=1)
    fig.tight_layout()
    name = f"interaction_model_emission_scaling_vs_{axis_slug(axis)}{suffix}.png"
    _save_figure_atomic(fig, out / name, dpi=PLOT_DPI)
    plt.close(fig)
    return [name]


def _a1_range_table_path(analysis_root: Path, split_token: str) -> Path | None:
    """The A1 model-free interaction-range table this split reads, or None.

    Globbed rather than named: the file's stem carries the configurable
    ``growth_radius_analysis.output_prefix``, and the split suffix is present on
    new runs and absent on every experiment processed before it shipped (readers
    accept both names). The one door for the reader and the split's record, so
    the record fingerprints the file the cross-check read.

    Args:
        analysis_root: The experiment's ``Growth_rates_analysis/`` directory.
        split_token: The sanitised split token; empty for an unsplit run.
    """
    # The whole chamber's radius tree; never a pre-scope root one.
    base = split_output_dir(
        find_analysis_dir(analysis_root, RADIUS_ANALYSIS_DIR), split_token
    )
    matches = sorted(base.glob("*_interaction_range*.csv"))
    return matches[0] if matches else None


def _split_record_inputs(
    entries: Sequence[tuple[int, Path]],
    channels: Sequence[str],
    split_token: str,
    analysis_root: Path,
) -> list[Path]:
    """What a split's record fingerprints, for `run` and `verify` alike: the
    lineage tables it read and the range table the length cross-check reads, when
    there is one (none there fingerprints as none, so one written later reads
    stale)."""
    range_table = _a1_range_table_path(analysis_root, split_token)
    return split_input_files(entries, channels, split_token) + (
        [range_table] if range_table is not None else []
    )


def _read_a1_range_table(analysis_root: Path, split_token: str) -> pd.DataFrame | None:
    """The A1 model-free interaction-range table for this split, or None.

    Found by `_a1_range_table_path`. The level is read as the text written: the cross-check joins on (channel, level), and pandas' defaults
    turned a level spelt ``NA`` or ``None`` into a blank and ``TRUE``/``FALSE``
    into a bool, so no level matched this stage's and every group came out as two
    half-empty rows.

    Args:
        analysis_root: The experiment's ``Growth_rates_analysis/`` directory.
        split_token: The sanitised split token; empty for an unsplit run.
    """
    path = _a1_range_table_path(analysis_root, split_token)
    if path is None:
        return None
    try:
        return read_csv_keeping_text(path, (LEVEL_COLUMN, *LEGACY_LEVEL_COLUMNS))
    except (OSError, ValueError, pd.errors.ParserError) as exc:
        logger.warning("Could not read A1 range table %s: %s", path, exc)
        return None


def _length_cross_check_table(
    summary: pd.DataFrame, a1: pd.DataFrame
) -> pd.DataFrame:
    """Join A1's model-free peak radius to this stage's ℓ_s on (channel, level).

    A1 reads the peak radius of the empirical growth-vs-annulus correlation
    profile; this stage fits a screened-diffusion Green's function to the cell
    positions. They were once taken as two routes to the same length. They are
    not the same quantity: on planted chambers the peak rises only sublinearly
    with ℓ_s and shifts with the patch scale, and within-2× agreement does not
    discriminate at the real ℓ_s range. The table describes the
    data side by side; it does not validate ℓ_s. A1's exponential correlation
    length ξ, once compared here too, is retired; a range table an
    earlier run wrote with its columns is read for the peak alone.

    ``agree_with_peak_within_2x`` is only meaningful where the model passed its
    own gate and the group has a peak (``peak_comparable``); rows failing either
    are kept and flagged, never dropped — a refused fit is a result.

    Every surviving row names its level, whichever side supplied it: the labels
    are coalesced after the join, so a group A1 measured and this stage skipped
    still says which level it is.

    Args:
        summary: This stage's per-(channel, level) fits.
        a1: The radius stage's interaction-range table for the same split.
    """
    a1_level = find_level_column(a1)
    if "channel" not in a1.columns or "peak_radius_microns" not in a1.columns:
        return pd.DataFrame()
    # The PEAK radius needs no fit, only a positive peak measured by >= 2
    # positions, and is not a validation of ℓ_s.
    keep = ["channel", "peak_radius_microns"]
    if a1_level:
        keep.append(a1_level)
    right = a1[[c for c in keep if c in a1.columns]].rename(
        columns={a1_level: "level"} if a1_level else {}
    )
    left = summary.rename(
        columns={
            "r_squared": "model_r_squared",
            "identifiable": "model_identifiable",
            "fit_status": "model_fit_status",
        }
    )
    cols = [c for c in (
        "channel", "level", "screening_length_um", "screening_length_se",
        "model_r_squared", "model_identifiable", "model_fit_status",
    ) if c in left.columns]
    left = left[cols].copy()
    # Levels are text on a categorical axis and floats on a dose axis; _cm_key is
    # the one normaliser both sides already use, so the join can't silently miss.
    left["_key"] = left["level"].map(_cm_key) if "level" in left.columns else None
    right = right.copy()
    right["_key"] = right["level"].map(_cm_key) if "level" in right.columns else None
    # Keep A1's level LABEL through the join instead of dropping it with the key.
    # The join is deliberately OUTER so a group only one side produced stays visible —
    # and a right-only row with `level` NaN is exactly the row the reader needs to
    # identify, because it is the one explaining why the comparison is missing. Several
    # such levels in one channel were otherwise indistinguishable.
    right = right.rename(columns={"level": "_level_a1"})
    merged = left.merge(right, on=["channel", "_key"], how="outer", suffixes=("", "_a1"))
    if "_level_a1" in merged.columns:
        # Normalised-key policy: the two sides matched on `_cm_key`, so where both
        # are present their labels denote the same level and the MECHANISTIC
        # (left) spelling wins; an A1-only row keeps A1's own label.
        merged["level"] = (
            merged["level"].where(merged["level"].notna(), merged["_level_a1"])
            if "level" in merged.columns
            else merged["_level_a1"]
        )
        merged = merged.drop(columns=["_level_a1"])
    merged = merged.drop(columns=["_key"])
    if merged.empty:
        return merged
    model = pd.to_numeric(merged.get("screening_length_um"), errors="coerce")
    model_ok = (
        pd.to_numeric(merged["model_identifiable"], errors="coerce").fillna(0) > 0
        if "model_identifiable" in merged.columns
        else model.notna() & (model > 0)
    )
    # Gated on the MODEL's flag alone — the peak carries no fit and so no fit
    # quality. Within a factor of two is the bar: order-of-magnitude length
    # scales through different routes, not the same estimator twice.
    peak = pd.to_numeric(merged["peak_radius_microns"], errors="coerce")
    merged["length_ratio_screening_over_peak"] = model / peak
    merged["peak_comparable"] = (model_ok & peak.notna() & (peak > 0)).astype(int)
    peak_ratio = merged["length_ratio_screening_over_peak"]
    merged["agree_with_peak_within_2x"] = np.where(
        merged["peak_comparable"] > 0,
        ((peak_ratio >= 0.5) & (peak_ratio <= 2.0)).astype(float),
        np.nan,
    )
    return merged


def _scatter_against(
    ax, df: pd.DataFrame, x_col: str, gate_col: str, color_map: dict[str, str],
) -> bool:
    """One 1:1 panel: mechanistic ℓ_s (y) against a model-free length (x).

    Points whose ``gate_col`` is 0 are drawn hollow — one side refused its own
    fit, so the point is a plotted number and not a comparison.
    """
    bars = False
    for ch in sorted(df["channel"].astype(str).unique()):
        sub = df[df["channel"].astype(str) == ch]
        colour = channel_colour(color_map, ch)
        gate = pd.to_numeric(sub.get(gate_col, 0), errors="coerce").fillna(0)
        usable, other = sub[gate > 0], sub[gate <= 0]
        if not usable.empty:
            bars = True
            se = pd.to_numeric(
                usable.get("screening_length_se"), errors="coerce"
            ).to_numpy(dtype=float)
            ax.errorbar(
                usable[x_col].to_numpy(dtype=float),
                usable["screening_length_um"].to_numpy(dtype=float),
                yerr=np.where(np.isfinite(se), se, 0.0),
                fmt="o", capsize=3, color=colour, label=channel_legend(color_map, ch),
            )
        if not other.empty:
            ax.scatter(
                other[x_col].to_numpy(dtype=float),
                other["screening_length_um"].to_numpy(dtype=float),
                facecolors="none", edgecolors=colour, alpha=0.4,
                # The cell type, as the filled points say it.
                label=f"{channel_legend(color_map, ch)}, not comparable",
            )
    # Frame on physically meaningful values only: a length whose gate failed may
    # sit far off any real point and squash them onto the origin. ℓ_s (bounded by
    # its grid) anchors the scale; the x quantity joins only where its gate
    # passed. Off-scale points are counted, never cropped.
    anchors = [pd.to_numeric(df["screening_length_um"], errors="coerce")]
    gated_x = pd.to_numeric(
        df.loc[pd.to_numeric(df.get(gate_col, 0), errors="coerce").fillna(0) > 0, x_col],
        errors="coerce",
    )
    if not gated_x.dropna().empty:
        anchors.append(gated_x)
    scale = pd.concat(anchors).dropna()
    if scale.empty:
        return bars
    lo, hi = float(scale.min()), float(scale.max())
    pad = max((hi - lo) * 0.1, 1.0)
    lo, hi = lo - pad, hi + pad
    ax.plot([lo, hi], [lo, hi], ls="--", color="#888888", lw=1, label="1:1")
    ax.set_xlim(lo, hi)
    ax.set_ylim(lo, hi)
    x_vals = pd.to_numeric(df[x_col], errors="coerce")
    y_vals = pd.to_numeric(df["screening_length_um"], errors="coerce")
    n_off = int(
        (
            (x_vals > hi) | (x_vals < lo) | (y_vals > hi) | (y_vals < lo)
        ).sum()
    )
    if n_off:
        ax.text(
            0.98, 0.02, f"{n_off} point(s) off scale", transform=ax.transAxes,
            ha="right", va="bottom", fontsize=8, color="#888888",
        )
    return bars


#: A level label's font size (pt), and the room one character and one line take.
_LEVEL_LABEL_PT = 7.0
_LEVEL_LABEL_CHAR_PT = 4.4
_LEVEL_LABEL_LINE_PT = 8.5


def _annotate_levels(ax: Any, df: pd.DataFrame, x_col: str) -> None:
    """Name each point's level beside it, stacking a label that would land on
    one already placed instead of printing over it.

    Called once the layout is final, since the gaps are measured on the page:
    two levels whose lengths nearly coincide (ℓ_s pinned at its grid bound,
    say) printed "20", "16" and "12" on top of one another.
    """
    to_pt = 72.0 / ax.figure.dpi
    xlo, xhi = sorted(ax.get_xlim())
    ylo, yhi = sorted(ax.get_ylim())
    points = []
    for _, row in df.iterrows():
        x, y = row.get(x_col), row.get("screening_length_um")
        if pd.isna(x) or pd.isna(y):
            continue
        if not (xlo <= float(x) <= xhi and ylo <= float(y) <= yhi):
            continue  # off scale: counted by the panel's note, not labelled
        px, py = (ax.transData.transform((float(x), float(y))) * to_pt).tolist()
        points.append((py, px, float(x), float(y), level_label(row.get("level"), prefix="")))
    placed: list[tuple[float, float, float]] = []  # (left, bottom, width) in pt
    for py, px, x, y, text in sorted(points):
        width = _LEVEL_LABEL_CHAR_PT * max(len(text), 1)
        left, dy = px + 5.0, 4.0
        while any(
            left < q_left + q_width and q_left < left + width
            and abs((py + dy) - q_bottom) < _LEVEL_LABEL_LINE_PT
            for q_left, q_bottom, q_width in placed
        ):
            dy += _LEVEL_LABEL_LINE_PT
        placed.append((left, py + dy, width))
        ax.annotate(
            text, (x, y), textcoords="offset points", xytext=(5, dy),
            fontsize=_LEVEL_LABEL_PT, alpha=0.7,
        )


def _legends_clear_of_notes(fig: Any) -> None:
    """Move a legend off the "off scale" note it landed on.

    ``loc="best"`` steers clear of drawn data but not of text, so on a panel
    whose data leave the note's corner free the legend can pick that corner.
    Called after the layout is final. Only a legend that overlaps a note moves:
    to the candidate corner that clears every note and covers the fewest drawn
    points. Everything else is left where matplotlib put it.
    """
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    renderer = None
    for ax in fig.axes:
        legend = ax.get_legend()
        notes = [t for t in ax.texts if "off scale" in t.get_text()]
        if legend is None or not notes or not ax.get_visible():
            continue
        if renderer is None:
            canvas = FigureCanvasAgg(fig)
            canvas.draw()
            renderer = canvas.get_renderer()
        note_boxes = [t.get_window_extent(renderer) for t in notes]
        if not any(legend.get_window_extent(renderer).overlaps(b) for b in note_boxes):
            continue
        points = [
            ax.transData.transform(np.column_stack([ln.get_xdata(), ln.get_ydata()]))
            for ln in ax.lines if len(ln.get_xdata())
        ]
        points = np.concatenate(points) if points else np.empty((0, 2))
        best: tuple[int, str] | None = None
        for loc in ("upper left", "lower left", "lower right", "center left",
                    "center right", "upper center", "lower center", "upper right"):
            legend.set_loc(loc)  # re-seat in place: keeps entries and style
            box = legend.get_window_extent(renderer)
            if any(box.overlaps(b) for b in note_boxes):
                continue
            under = int(
                ((points[:, 0] >= box.x0) & (points[:, 0] <= box.x1)
                 & (points[:, 1] >= box.y0) & (points[:, 1] <= box.y1)).sum()
            )
            if best is None or under < best[0]:
                best = (under, loc)
        if best is not None:
            legend.set_loc(best[1])


def _plot_length_cross_check(
    cross: pd.DataFrame, out: Path, color_map: dict[str, str], suffix: str = "",
) -> list[str]:
    """Mechanistic ℓ_s against the model-free peak radius, one point per (channel, level).

    The peak radius needs no fit, only a positive peak measured by >= 2 positions; it describes the arrangement and is not a validation of ℓ_s. The panel of A1's exponential correlation length ξ beside it is
    retired with ξ.

    Deliberately NOT a dose-response view — both axes are lengths in µm — so it
    works on a categorical grouping axis and carries no dose gate.

    Args:
        cross: The cross-check table (`_length_cross_check_table`).
        out: The directory the figure is written to.
        color_map: Channel name to colour.
        suffix: The scope/split suffix of the file name.

    Returns:
        The file name written, or none when no group has both lengths.
    """
    df = cross.dropna(subset=["screening_length_um", "peak_radius_microns"])
    if df.empty:
        return []
    fig, ax = plt.subplots(figsize=(6, 6))
    bars_drawn = _scatter_against(
        ax, df, "peak_radius_microns", "peak_comparable", color_map
    )
    _apply_plot_style(
        ax,
        xlabel="Peak-correlation radius (µm)",
        ylabel="Screening length ℓ_s (screened diffusion, µm)",
        title="ℓ_s vs peak-correlation radius",
    )
    ax.legend(fontsize=8)
    fig.tight_layout()
    _annotate_levels(ax, df, "peak_radius_microns")
    _legends_clear_of_notes(fig)
    name = f"interaction_model_length_cross_check{suffix}.png"
    with active_footnote(ELL_S_BAR_NOTE if bars_drawn else None):
        _save_figure_atomic(fig, out / name, dpi=PLOT_DPI)
    plt.close(fig)
    return [name]


def _emit_length_cross_check(
    summary: pd.DataFrame, analysis_root: Path, out: Path, split_token: str,
    color_map: dict[str, str], axis: GroupAxis | None, suffix: str = "",
) -> list[str]:
    """Write the ℓ_s cross-check CSV + plot; best-effort, never fatal.

    Absent when ``growth_radius_analysis`` has not run for this split — the two
    stages are independently runnable, and a missing counterpart is a skip with a
    log line, not a failure.
    """
    a1 = _read_a1_range_table(analysis_root, split_token)
    if a1 is None or a1.empty:
        logger.info(
            "No A1 interaction-range table for this split — skipping the ℓ_s "
            "cross-check (run growth_radius_analysis to enable it)."
        )
        return []
    cross = _length_cross_check_table(summary, a1)
    if cross.empty:
        return []
    name = f"interaction_model_length_cross_check{suffix}.csv"
    save_csv_atomic(out / name, name_axis_columns(sort_for_output(cross), axis), index=False)
    n_pairs = int((cross["peak_comparable"] > 0).sum())
    n_agree = int(
        pd.to_numeric(cross["agree_with_peak_within_2x"], errors="coerce").fillna(0).sum()
    )
    logger.info(
        "ℓ_s cross-check: %d (channel, level) pair(s) comparable with the peak "
        "radius, %d agreeing within 2×", n_pairs, n_agree,
    )
    return [name] + _plot_length_cross_check(cross, out, color_map, suffix)


_SATURATION_PANEL_COLUMNS = ("amplitude", "half_saturation")
_SATURATION_REFUSED = ("saturation_unconstrained", "saturation_degenerate")


def _saturation_unconstrained(frame: pd.DataFrame) -> pd.Series:
    """Rows whose A and K_m are not measurements (``saturation_unconstrained`` or
    ``saturation_degenerate``); all False for a table written before the column
    existed."""
    if "saturation_status" not in frame.columns:
        return pd.Series(False, index=frame.index)
    return frame["saturation_status"].astype(str).isin(_SATURATION_REFUSED)


def _saturation_reason(frame: pd.DataFrame) -> str:
    """The words for a refused A and K_m: ``degenerate Monod`` if any row is
    ``saturation_degenerate``, else ``linear regime``."""
    status = frame["saturation_status"].astype(str)
    return "degenerate Monod" if (status == "saturation_degenerate").any() else "linear regime"


def _state_no_usable(ax: Any, text: str, levels: Any, *, y: float = 0.5) -> None:
    """An empty panel keeps the dose axis its siblings show and no invented
    y scale: x limits from ``levels``, y ticks hidden (the label stays)."""
    lv = pd.to_numeric(pd.Series(levels), errors="coerce").dropna().to_numpy(dtype=float)
    if lv.size:
        lo, hi = float(lv.min()), float(lv.max())
        pad = max((hi - lo) * 0.05, 0.5 if hi == lo else 0.0)
        ax.set_xlim(lo - pad, hi + pad)
    ax.set_yticks([])
    ax.minorticks_off()
    ax.text(
        0.5, y, text, transform=ax.transAxes, ha="center",
        va="center" if y == 0.5 else "top", fontsize=9, color="#888888",
        wrap=True,
    )


def _plot_params_vs_cm(
    summary: pd.DataFrame, out: Path, color_map: dict[str, str],
    axis: GroupAxis | None, suffix: str = "",
) -> list[str]:
    """Uptake kinetics — baseline g0, amplitude A, half-saturation K_m — vs Cm.

    **Scaled to the identifiable fits only.** A non-identifiable fit's g0/A/K_m
    are whatever the optimiser wandered to, and they can be orders of magnitude
    off (an amplitude in the thousands of h⁻¹, a K_m in the millions), so letting
    them set the y-axis flattens every identifiable series onto zero. Same defect
    class as a runner computing a quality flag and its own figure ignoring it.
    Unidentifiable series stay drawn, dashed and faded, so a reader still sees
    they exist; they just no longer own the axis.
    """
    df = summary.dropna(subset=["screening_length_um"])
    if df.empty:
        return []
    ident_all = pd.to_numeric(
        df.get("identifiable", 1), errors="coerce"
    ).fillna(0) if "identifiable" in df.columns else None
    panels = [
        ("baseline_growth", "Baseline growth g₀ (h⁻¹)", "Baseline (no donors)"),
        ("amplitude", "Amplitude A (h⁻¹)", "Amplitude A"),
        ("half_saturation", "Half-saturation field K_m (a.u.)", "Monod K_m"),
    ]
    fig, axes = plt.subplots(1, 3, figsize=(15, 4.4))
    drew_any = False
    any_ok = False
    for ax, (col, ylabel, title) in zip(axes, panels, strict=True):
        drew = False
        # A panel where no fit is usable states that, instead of drawing the refused
        # values at their scale (A to 6e5, K_m to 1e8 on a real starvedDrug): a refused value
        # neither owns the axis nor looks like one. The stored values stay
        # in the table.
        identified = (
            pd.to_numeric(df["identifiable"], errors="coerce").fillna(0) > 0
            if "identifiable" in df.columns
            else pd.Series(True, index=df.index)
        )
        separable = (
            ~_saturation_unconstrained(df) if col in _SATURATION_PANEL_COLUMNS
            else pd.Series(True, index=df.index)
        )
        panel_ok = identified & separable
        panel_has = pd.to_numeric(df[col], errors="coerce").notna()
        if panel_has.any() and not (panel_ok & panel_has).any():
            n_refused = int(panel_has.sum())
            # Each cause the refused points have, in the words their labels use;
            # what a cause means is the wiki's.
            why = "; ".join(text for text, hit in (
                ("not identifiable", bool((panel_has & ~identified).any())),
                ("A, K_m not separable", bool((panel_has & ~separable).any())),
            ) if hit)
            _state_no_usable(
                ax, f"no usable value:\nall {n_refused} fits refused\n({why})",
                df["level"],
            )
            _apply_plot_style(ax, xlabel=axis_label(axis), ylabel=ylabel, title=title)
            drew = True
            drew_any = True
            continue
        for ch in sorted(df["channel"].astype(str).unique()):
            sub = df[df["channel"].astype(str) == ch].sort_values("level")
            vals = pd.to_numeric(sub[col], errors="coerce")
            if not vals.notna().any():
                continue
            ok = (
                pd.to_numeric(sub["identifiable"], errors="coerce").fillna(0) > 0
                if "identifiable" in sub.columns
                else pd.Series(True, index=sub.index)
            )
            # A and K_m are not measurements where the saturation is unconstrained:
            # refused on those two panels only; g0 stays.
            if col in _SATURATION_PANEL_COLUMNS:
                ok = ok & ~_saturation_unconstrained(sub)
            colour = channel_colour(color_map, ch)
            levels = sub["level"].to_numpy(dtype=float)
            # Mark per POINT, not per series. A channel whose dose response is
            # real at 3 of 4 doses must not be drawn wholly dashed — that reads
            # as "unreliable" and understates the finding exactly as the old
            # unscaled axis overstated the noise.
            ax.plot(
                levels, vals.to_numpy(dtype=float),
                "-" if ok.any() else "--", color=colour,
                alpha=1.0 if ok.any() else 0.35,
                label=(channel_legend(color_map, ch) if ok.any()
                       else f"{channel_legend(color_map, ch)} "
                       + (f"(not separable: {_saturation_reason(sub)})"
                          if col in _SATURATION_PANEL_COLUMNS
                          and _saturation_unconstrained(sub).any()
                          else "(not identifiable)")),
            )
            if ok.any():
                any_ok = True
                ax.plot(levels[ok.to_numpy()], vals.to_numpy(dtype=float)[ok.to_numpy()],
                        "o", color=colour)
            if (~ok).any():
                bad = (~ok).to_numpy()
                ax.plot(levels[bad], vals.to_numpy(dtype=float)[bad], "o",
                        markerfacecolor="none", markeredgecolor=colour, alpha=0.5)
            drew = True
            drew_any = True
        if drew:
            # Limits from the identifiable fits alone; unidentifiable series stay
            # visible but cannot dictate the scale. No gate ⇒ unchanged behaviour.
            if ident_all is not None:
                usable_all = ident_all > 0
                if col in _SATURATION_PANEL_COLUMNS:
                    usable_all = usable_all & ~_saturation_unconstrained(df)
                frame_on_values(
                    ax, pd.to_numeric(df.loc[usable_all, col], errors="coerce"),
                    pd.to_numeric(df[col], errors="coerce"),
                    noun="not-identifiable point(s)", note_top=True,
                )
            _apply_plot_style(ax, xlabel=axis_label(axis), ylabel=ylabel, title=title)
            # The off-scale note sits top right, the legend bottom left: they
            # cannot meet.
            # "best" also steers clear of the off-scale note; a fixed corner sat on
            # the Cm 0 point of a rising series.
            ax.legend(fontsize=8, loc="best")
        else:
            ax.set_visible(False)
    if not drew_any:
        plt.close(fig)
        return []
    fig.tight_layout()
    _legends_clear_of_notes(fig)
    name = f"interaction_model_params_vs_{axis_slug(axis)}{suffix}.png"
    _save_figure_atomic(
        fig, out / name, dpi=PLOT_DPI,
        uninformative=None if any_ok else "no identifiable fit in any group",
    )
    plt.close(fig)
    return [name]


def _plot_monod_fits(
    summary: pd.DataFrame,
    fit_data: dict[tuple[str, Any], tuple[np.ndarray, np.ndarray]],
    out: Path,
    suffix: str = "",
    palette: Mapping[str, str] | None = None,
    axis: GroupAxis | None = None,
) -> list[str]:
    """Per channel: binned growth-vs-field points + fitted Monod curve, by dose.

    Each level's points are labelled by `axis` (`level_text`: ``Cm 12`` only on
    the Cm axis).

    The field (Σ K0(d/ℓ_s)) is evaluated at each group's fitted ℓ_s. Points are the
    per-quantile-bin mean growth; the smooth curve is the fitted Monod response.
    Doses are coloured along viridis (low → high Cm).
    """
    if not fit_data:
        return []
    written: list[str] = []
    params_by_key = {
        (str(r["channel"]), r["level"]): r
        for _, r in summary.iterrows()
    }
    channels = sorted({ch for ch, _cm in fit_data})
    for ch in channels:
        doses = sorted(cm for c, cm in fit_data if c == ch)
        if not doses:
            continue
        # Colour by RANK through the one door (valid on any grouping axis).
        colours = level_colours(doses)
        fig, ax = plt.subplots(figsize=(7, 5))
        any_usable = False
        framing: list[float] = [0.0]  # the y = 0 guide
        refused_curves: list[np.ndarray] = []
        for cm in doses:
            growth, field = fit_data[(ch, cm)]
            colour = colours[cm]
            finite = np.isfinite(field) & np.isfinite(growth)
            f, g = field[finite], growth[finite]
            if f.size < 4 or float(np.ptp(f)) <= 0:
                continue
            # Quantile-binned mean growth vs field (≤10 bins).
            n_bins = int(min(10, max(3, f.size // 50)))
            try:
                edges = np.unique(np.quantile(f, np.linspace(0, 1, n_bins + 1)))
            except (ValueError, FloatingPointError):
                continue
            if edges.size < 3:
                continue
            idx = np.clip(np.digitize(f, edges[1:-1]), 0, edges.size - 2)
            centres, means = [], []
            for b in range(edges.size - 1):
                m = idx == b
                if m.any():
                    centres.append(float(f[m].mean()))
                    means.append(float(g[m].mean()))
            row = params_by_key.get((ch, cm))
            # The runner already classifies each fit (`identifiable` / `fit_status`)
            # and _plot_screening_length_vs_cm fades the non-identifiable ones — but this
            # figure drew every curve as a solid line. On the 2026-07-01 experiment all three GFP
            # groups were `identifiable=0` (low_r2 / screening_length_pinned_low) and were
            # still shown as confident Monod fits. Same convention as the ℓ_s plot:
            # dashed + faded + named, so the points stay readable and the fit does
            # not read as a measurement.
            usable = row is None or pd.to_numeric(
                pd.Series([row.get("identifiable")]), errors="coerce"
            ).fillna(0).iloc[0] > 0
            any_usable = any_usable or bool(usable)
            framing.extend(means)
            # ℓ_s is still identified in the linear regime; A and K_m are not,
            # so the curve stays and the label says what is not read.
            saturated = row is not None and bool(
                _saturation_unconstrained(pd.DataFrame([row])).iloc[0]
            )
            sat_reason = _saturation_reason(pd.DataFrame([row])) if saturated else ""
            if not usable:
                point_label = f"{level_text(cm, axis)} (fit not identifiable)"
            elif saturated:
                point_label = (
                    f"{level_text(cm, axis)} (A, K_m not separable: {sat_reason})"
                )
            else:
                point_label = level_text(cm, axis)
            ax.scatter(
                centres, means, s=24, color=colour, edgecolors="none",
                label=point_label,
            )
            if row is not None and math.isfinite(float(row["screening_length_um"])):
                fgrid = np.linspace(float(f.min()), float(f.max()), 100)
                curve = _monod(
                    fgrid, float(row["baseline_growth"]),
                    float(row["amplitude"]), float(row["half_saturation"]),
                )
                # A refused fit's curve (A in the thousands) must not own the
                # y-axis; it stays drawn and what leaves the frame is counted.
                if usable:
                    framing.extend(np.asarray(curve, dtype=float).tolist())
                else:
                    refused_curves.append(np.asarray(curve, dtype=float))
                ax.plot(
                    fgrid, curve, "-" if usable else "--", color=colour,
                    linewidth=1.6 if usable else 1.0, alpha=0.9 if usable else 0.35,
                )
        ax.axhline(0.0, color="#bbbbbb", linewidth=0.6)
        if refused_curves:
            frame_on_values(
                ax, framing, np.concatenate(refused_curves),
                noun="refused-fit curve point(s)",
            )
        _apply_plot_style(
            ax,
            xlabel="Field Σ K₀(d/ℓ_s) (a.u.)",
            ylabel="Per-window growth (h⁻¹, signed)",
            title=f"{channel_legend(palette, ch)} growth vs metabolite field (Monod fit)",
        )
        ax.legend(fontsize=8)
        fig.tight_layout()
        fname = f"interaction_model_monod_{ch}{suffix}.png"
        _save_figure_atomic(
            fig, out / fname, dpi=PLOT_DPI,
            uninformative=None if any_usable else f"no identifiable fit for {ch}",
        )
        plt.close(fig)
        written.append(fname)
    return written


# ---------------------------------------------------------------------------
# Cm map
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Runner entry point
# ---------------------------------------------------------------------------


def _cell_props_refusal(
    config: Mapping[str, Any],
    tracking_root: Path,
    split_order: Sequence[str],
    *,
    test: bool,
) -> str | None:
    """The refusal of a lineage table built without its cell properties, over
    the tables a run reads; shared with the verifier."""
    entries = analysis_positions(config, tracking_root).entries
    pos_dirs = [d for _p, d in entries[: _TEST_MAX_POSITIONS if test else None]]
    channels = list(growth_channels(config))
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
    """The splits a run fits, and the stale tracking folders it leaves alone.

    The splits come from the tracking tree; while ``splits.split_ranges``
    declares splits, a folder of an undeclared split (a renamed one) and the
    channel root (the unsplit run from before splits were added) are named as
    stale, not fitted, and the root is never a fallback. Raises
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
    """Fit the analytic screened-diffusion cross-feeding model from the lineage tables.

    While `splits.split_ranges` declares splits, a lineage folder of a split it does
    not declare (a renamed split) and the unsplit root (from before splits were
    added) are named in the message and `details["stale_split_folders"]`, not
    fitted.

    A split whose record matches what it would be fitted from now is skipped and its
    files stay untouched; `details["splits_reused"]` names it, and every
    other entry of `details` covers it as if it had run. ``--force`` and test mode skip
    nothing, and a split with nothing to fit leaves no record, so it is read every time.

    A position whose lineage table could not be read is named per split in
    `details["failed_positions_by_split"]` and the message, its split keeps no
    record, and the run returns rc=1, never the not-applicable skip.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`); reads the
            source directory, the `interaction_model` section, the grouping factor and
            the replicate gate.
        test: Test mode (`--test`): only the first `_TEST_MAX_POSITIONS` positions
            read, and a group is fitted from `_TEST_MIN_CELLS_FOR_FIT` cells instead
            of `_MIN_CELLS_FOR_FIT`; writes under
            `Growth_rates_analysis/Verifications/whole_chamber/interaction_model/`
            instead of the real tree, and reads the radius analysis's range table from
            that same `Verifications/` tree (its test output). The sparse-channel gate
            still reads the real whole-chamber `growth_data.csv`.
        progress_callback: Called with each progress message (one string) on the driver;
            `None` sends them to the log at INFO instead.
    """
    src_str = source_directory(config)
    if not src_str:
        return StageResult("interaction_model", 1, "source_directory not set in config")
    source_dir = Path(src_str)

    # One resolution for the run and its record.
    try:
        settings = _measurement_params(config)
    except DeclaredExclusionError as exc:
        return StageResult("interaction_model", 1, str(exc))
    frame_stride = int(settings["frame_stride"])
    lam_min = float(settings["screening_length_min_um"])
    lam_max = float(settings["screening_length_max_um"])
    pixel_size_um = float(settings["pixel_size_um"])

    analysis_dir = source_dir / ANALYSIS_DIR_NAME
    # Root the sibling-analysis lookups (the ℓ_s cross-check reads A1's range
    # table) at the same level as this stage's own output, so a test run reads
    # the test tree rather than the production one.
    analysis_root = analysis_dir / VERIFICATIONS_DIR_NAME if test else analysis_dir
    # Every donor counts: whole chamber only.
    out_dir = analysis_output_dir(analysis_root, WHOLE_CHAMBER, INTERACTION_MODEL_DIR_NAME)

    tracking_root = _resolve_tracking_root(source_dir)
    if tracking_root is None:
        return StageResult(
            "interaction_model", 1,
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
        return StageResult("interaction_model", 1, refusal)
    discovered = selection.numbers
    # One door for grouped AND pooled: `group_by: "none"`, or a sheet
    # whose only varying column is a blocking factor, is ONE level over every
    # position — not "Metadata.txt is missing", which is what the empty map
    # used to be reported as. The two real errors name themselves.
    try:
        axis, cm_map = group_map_or_pooled(source_dir, dict(config), discovered)
    except (GroupingUnavailable, ValueError, OSError) as exc:
        return StageResult("interaction_model", 1, f"Cannot resolve the grouping axis: {exc}")
    set_active_axis(axis)  # [INV-22] figures must not name another factor
    # Each chamber's back wall, measured and recorded before any depth is read,
    # so the depth term and the split records read the record.
    if not test:
        measure_back_walls(config)

    # Fail-fast on partial dose metadata, decided at the one door (`level_coverage`,
    # _helpers/factors.py; one door for the partial-coverage guards) rather
    # than re-spelled here. Judge the set this run will ANALYSE, not everything on disk:
    # test mode opens only the first `max_positions`, so failing over a position it
    # never touches is what made this check unusable under --test.
    max_positions = _TEST_MAX_POSITIONS if test else None
    analysed = discovered[:max_positions]
    coverage = level_coverage(analysed, cm_map)
    if coverage.status == "partial":
        return StageResult(
            "interaction_model", 1,
            coverage_message(coverage, axis),
        )
    _emit(
        progress_callback,
        f"Interaction model: pixel={pixel_size_um} µm/px, frame_stride={frame_stride}, "
        f"ℓ_s∈[{lam_min:g}, {lam_max:g}] µm",
    )
    # Splits are sequential MEDIA SWITCHES, so each is fitted separately into its
    # own subfolder (flat when the experiment is unsplit). Pooling them fits one
    # interaction length across different media and different drug states, which
    # is what made ℓ_s look unidentifiable before this was split-aware
    # (PROXIMITY_FRAME_SET_TEST_PLAN §20 vs §22): splits are sequential media switches.
    # The channels this experiment actually holds a strain in — never the
    # literal pair, which found nothing at all on a Phase-only experiment.
    # A GFP+mCherry config resolves to exactly the pair.
    channels = growth_channels(config)
    try:
        split_order, stale_folders = _split_order(config, tracking_root)
    except ValueError as exc:
        return StageResult("interaction_model", 1, str(exc))
    # The field reads each cell's centroid off the lineage table: one built
    # without its cell properties is refused by name, before anything is
    # written.
    refusal = _cell_props_refusal(config, tracking_root, split_order, test=test)
    if refusal:
        return StageResult("interaction_model", 1, refusal)
    stale_note = stale_split_note(stale_folders, verb="Not fitted")
    if stale_note:
        _emit(progress_callback, stale_note.strip())

    base_out = out_dir
    all_written: list[str] = []
    key_plots: list[str] = []
    total_fits = 0
    any_data = False
    # Per-split VERDICT, not a single counter. "Is the cross-feeding model applicable
    # here" is a question about co-cultured POSITIONS, and the old `nunique()` over the
    # whole split answered a different one: two separate monocultures, one GFP-only and
    # one mCherry-only, count two channels while no position holds both, so every group
    # was skipped for want of donor pairs and the stage returned rc=1 instead of the
    # rc=0 skip it has for exactly this case. Counting splits also broke
    # on any split that produced no rows, which is neither evidence of co-culture nor of
    # its absence.
    _NOT_APPLICABLE = "not_applicable"   # no position holds two channels
    _NO_DATA = "no_data"                 # nothing sampled for this split
    _INSUFFICIENT = "insufficient"       # co-cultured, but too little to fit
    split_status: dict[str, str] = {}
    split_reasons: dict[str, str] = {}
    gate = replicate_gate(config)
    declared_excluded = log_declared_exclusions(gate, "interaction_model")
    #: {split: position × channel left out as receivers} and why the gate could
    #: not run where it could not.
    sparse_excluded: dict[str, list[str]] = {}
    sparse_notes: dict[str, str] = {}
    #: {split: position x channel left out ONLY because its prototroph /
    #: auxotroph partner is below the gate}.
    coupled_excluded: dict[str, list[str]] = {}
    run_inputs = _run_inputs(
        config, source_dir, settings, selection, axis, cm_map, gate, test=test
    )
    color_map = run_inputs.palette
    redo_all = test or force_recompute(config)
    splits_reused: list[str] = []
    n_splits_with_outputs = 0
    #: The positions whose lineage tables gave points in any split.
    positions_with_data: set[int] = set()
    #: {split: positions whose lineage tables could not be read}.
    failed_by_split: dict[str, list[int]] = {}
    failed_words: list[str] = []

    for split_token in split_order:
        split_label = (
            split_label_or_none(split_token)
        )
        split_key = split_label or "root"
        split_text = split_log_phrase(split_label)
        # Decided before any work, from what the split would be fitted from now
        # ([INV-21]).
        job = _split_job(config, run_inputs, base_out, split_token)
        decision = _split_decision(job, force=redo_all)
        log_resume_decision(f"interaction model, {split_text}", decision)
        out_dir, sparse = job.output_dir, job.sparse
        # Both halves of the one split output layout: the subdirectory keeps
        # the analysis dir name constant for globs, the filename suffix keeps
        # a file self-describing once it leaves that directory.
        suffix = _SCOPE_SUFFIX + split_file_suffix(split_token)
        if split_label:
            _emit(progress_callback, f"── interaction model split '{split_label}' ──")

        record: Mapping[str, Any] = {}
        with_data: set[int] = set()
        points, read_failures = pd.DataFrame(), []
        co_cultured: list[str] = []
        if decision.complete:
            # What its tables gave, from the record they left; the gates' report
            # below is worked out the same way as for a split that ran.
            record = read_job_manifest(out_dir) or {}
            positions_with_data.update(int(n) for n in record.get(_WITH_DATA, ()))
            splits_reused.append(split_key)
        else:
            points, read_failures = _load_points(
                source_dir, cm_map, channels, pixel_size_um, frame_stride,
                config, progress_callback, max_positions=max_positions,
                split_token=split_token,
            )
            if read_failures:
                # Missing from this split's fits, never "no data".
                failed_by_split[split_key] = read_failures
                failed_words.append(
                    f"{split_text}: {display_position_list(config, read_failures)}")
                logger.error(
                    "Interaction model, %s: %d position(s) could not be read: %s. "
                    "They are missing from this split's fits.", split_text,
                    len(read_failures), display_position_list(config, read_failures),
                )
            # A fit's receiver group is (channel, cell type): a channel carrying two
            # cell types (a plate mixing orientations) is fitted as two.
            points = experiment_cell_groups(points, run_inputs.identity)
            if "position" in points.columns:
                with_data.update(
                    int(p) for p in position_numbers(points["position"]).dropna()
                )
                positions_with_data |= with_data
            if not points.empty:
                points = _with_depth(points, config, pixel_size_um)
            if points.empty:
                split_status[split_token] = _NO_DATA
                split_reasons[split_token] = "no cell-frames were sampled"
                continue

            # The screened-diffusion cross-feeding model is intrinsically two-channel:
            # a receiver's metabolite field is summed over the *other* channel's donor
            # cells, restricted to the SAME position and frame (`_collect_donor_distances`).
            # So applicability is a per-position question, asked here at the scope the
            # pairing actually happens in: an experiment mixing a GFP-only and an
            # mCherry-only monoculture has two channels and no donors anywhere, and
            # judging it by the split's channel count called it applicable and then
            # failed. If NO split has a co-cultured position, run() returns rc=0
            # (skip, not failure) so `reanalyse` stays single-channel-safe.
            per_position = (
                points.groupby("position")["channel"].nunique()
                if "position" in points.columns
                else None
            )
            co_cultured = (
                [] if per_position is None
                else [str(pos) for pos, n in per_position.items() if n >= 2]
            )
            if not co_cultured:
                seen = sorted(points["channel"].astype(str).unique().tolist())
                n_positions = 0 if per_position is None else int(len(per_position))
                split_status[split_token] = _NOT_APPLICABLE
                split_reasons[split_token] = (
                    f"no position holds two co-cultured channels (channels present "
                    f"across {n_positions} position(s): {', '.join(seen) or 'none'})"
                )
                continue

        # The sparse-channel gate for this split's fits, decided once from
        # growth_analysis's whole-chamber count. The PRODUCTION table in test
        # mode too: the inputs here are the production lineage tables, and a
        # test-mode growth_data.csv covers growth_analysis's own test positions.
        # The log names the split as every stage's log does ("the unsplit run",
        # never split 'root'); the details keep the "root" key.
        gate_where = f"Interaction model, {split_text}"
        report_coupled(
            logger, gate_where, split_key, sparse.verdict,
            coupled_excluded, sparse_notes,
        )
        if sparse.verdict.dropped:
            logger.warning(
                "%s: left %d sparse position/channel(s) "
                "out as receivers (%s): %s",
                gate_where, len(sparse.verdict.dropped),
                sparse.verdict.reason, ", ".join(sparse.verdict.dropped),
            )
            sparse_excluded[split_key] = list(sparse.verdict.dropped)
        note_sparse(
            logger, gate_where, split_key, sparse.verdict, sparse_notes,
        )

        if decision.complete:
            any_data = True
            written = [str(name) for name in record["outputs"]]
            n_fits = int(record.get(_N_FITS, 0))
        else:
            screening_grid = np.geomspace(lam_min, lam_max, _SCREENING_GRID_POINTS)
            r_max_um = lam_max * _NEIGHBOUR_DISTANCE_FACTOR
            min_cells = _TEST_MIN_CELLS_FOR_FIT if test else _MIN_CELLS_FOR_FIT

            _emit(progress_callback,
                  "Fitting screened-diffusion + Monod model per (channel, level)")
            summary, fit_data, blocks = _analyse_groups(
                points, channels, screening_grid,
                min_cells=min_cells, r_max_um=r_max_um,
                max_donors=None, max_fit_cells=_MAX_FIT_CELLS,
                sparse_pairs=sparse.pairs,
                coupled_pairs=sparse.coupled_pairs, axis=axis,
            )
            if summary.empty:
                # Co-cultured positions ARE present, so this is a data shortfall and
                # must not be reported as inapplicability.
                split_status[split_token] = _INSUFFICIENT
                split_reasons[split_token] = (
                    f"{len(co_cultured)} co-cultured position(s), but no (channel, "
                    "level) group had enough both-channel cell-frames to fit"
                )
                continue
            any_data = True

            out_dir.mkdir(parents=True, exist_ok=True)
            # Clear this split's prior outputs after the `summary.empty` guard (an empty
            # split never wipes a good run), once per split directory. The record goes
            # first: a run killed part-way leaves a split the next run redoes.
            job_manifest_path(out_dir).unlink(missing_ok=True)
            _clear_stale_outputs(out_dir, _OUTPUT_GLOBS)
            summary_name = f"interaction_model_summary{suffix}.csv"
            save_csv_atomic(out_dir / summary_name, name_axis_columns(sort_for_output(summary), axis), index=False)
            written = [summary_name]
            # Every figure here is per level: each names the declared exclusions.
            with active_exclusions(gate, left_out_items(sparse, gate)):
                _emit(progress_callback, "Interaction length ℓ_s vs dose")
                # A dose-response plot needs a DOSE. With a categorical grouping axis
                # (five medium names, four strain pairings) the x-axis has no order and
                # no zero; the per-level tables above still carry the numbers. Refuse
                # the plot rather than draw a meaningless one.
                if is_numeric_map(cm_map):
                    written += _plot_screening_length_vs_cm(summary, out_dir, color_map, axis, suffix)
                else:
                    logger.info("Categorical grouping axis — skipping lambda-vs-dose plot")
                # Joint across-level fit: ℓ_s/A/K_m shared, one emission scale per level.
                # This is the ONLY place a change in donor emission with dose is
                # identifiable — inside a single-level fit it is exactly degenerate with
                # K_m (see _fit_joint_across_doses). Per-level statistics on any axis, so
                # no dose gate on the TABLE; only the vs-dose plot below is gated.
                _emit(progress_callback, "Joint across-level donor-emission fit")
                joint = _analyse_joint_emission(blocks, screening_grid)
                if not joint.empty:
                    joint_name = f"interaction_model_emission_scaling{suffix}.csv"
                    save_csv_atomic(out_dir / joint_name, name_axis_columns(sort_for_output(joint), axis), index=False)
                    written.append(joint_name)
                    if is_numeric_map(cm_map):
                        written += _plot_emission_scaling_vs_cm(
                            joint, out_dir, color_map, axis, suffix)
                    else:
                        logger.info(
                            "Categorical grouping axis — skipping emission-vs-dose plot "
                            "(the per-level emission table above is unaffected)"
                        )

                _emit(progress_callback, "Monod growth-vs-field fits")
                written += _plot_monod_fits(
                    summary, fit_data, out_dir, suffix, palette=color_map, axis=axis
                )
                _emit(progress_callback, "Uptake kinetics vs dose")
                if is_numeric_map(cm_map):
                    written += _plot_params_vs_cm(summary, out_dir, color_map, axis, suffix)
                # This stage's ℓ_s beside growth_radius_analysis's A1 peak radius: a
                # description, not a validation of ℓ_s. Both
                # axes are µm, so the view is valid on a categorical grouping axis
                # too — no dose gate.
                _emit(progress_callback, "ℓ_s cross-check vs the model-free A1 range")
                written += _emit_length_cross_check(
                    summary, analysis_root, out_dir, split_token, color_map, axis, suffix,
                )

            n_fits = int(summary["screening_length_um"].notna().sum())
            # The record THIS run wrote, beside the outputs it describes. Without it
            # the verifier asks only "is there a summary CSV?", which last week's run
            # answers just as well — the shape that let `growth_radius_movies` report
            # `verified` while its own message read "Wrote 0 movie(s)". Per SPLIT, not
            # one at the root: `write_job_manifest` records basenames, so a root
            # manifest cannot describe files that live in `<split>/`. No record over a
            # position or a range table that could not be read: the next run redoes
            # the split rather than reuse fits that lack it.
            range_table_lost = (
                _a1_range_table_path(analysis_root, split_token) is not None
                and _read_a1_range_table(analysis_root, split_token) is None
            )
            if not read_failures and not range_table_lost:
                write_job_manifest(
                    out_dir,
                    stage="interaction_model",
                    job=split_label or ROOT_SPLIT_TOKEN,
                    stamp_code=True,
                    outputs=[out_dir / f for f in written],
                    inputs=job.inputs,
                    params=job.params,
                    extra={
                        _N_FITS: n_fits,
                        "provenance": PROVENANCE_SCOPE,
                        # Not known without reading the tables; read back when the
                        # split is reused.
                        _WITH_DATA: sorted(with_data),
                    },
                )

        total_fits += n_fits
        n_splits_with_outputs += 1
        prefix = f"{split_label}/" if split_label else ""
        all_written += [prefix + f for f in written]
        key_plots += [str(out_dir / f) for f in written if f.endswith(".png")]

    # A position asked for that gave no point in any split is named, and a
    # narrowed run says so, on every path out.
    # A position that could not be read is said as a failed read below, not
    # also as one that gave no data.
    positions_missing = report_positions_without_data(
        selection.requested(test=test, analysed=analysed),
        positions_with_data | {p for ps in failed_by_split.values() for p in ps},
        callback=progress_callback, config=config,
    )
    selection_details = {
        **selection.record(), "positions_without_data": positions_missing,
        # Always present; empty when every table read.
        "failed_positions_by_split": failed_by_split,
    }
    failed_note = (
        " Lineage tables that could not be read, so these positions are missing "
        "from the fits: " + "; ".join(failed_words) + "."
    ) if failed_words else ""
    if not any_data:
        def _named(status: str) -> list[str]:
            return [
                f"{t if t != ROOT_SPLIT_TOKEN else 'the experiment'}: "
                f"{split_reasons.get(t, status)}"
                for t in split_order
                if split_status.get(t) == status
            ]

        insufficient = _named(_INSUFFICIENT)
        inapplicable = _named(_NOT_APPLICABLE)
        # A shortfall where the model DOES apply stays a failure, whatever the
        # other splits did: turning "too little co-culture data" into a success
        # is the opposite error to the one being fixed here.
        if insufficient:
            return StageResult(
                "interaction_model", 1,
                "No (channel, level) group in any split had enough both-channel "
                "cell-frames to fit the interaction model. "
                + "; ".join(insufficient) + failed_note + selection.note() + stale_note,
                {"stale_split_folders": stale_folders, **selection_details},
            )
        # A table that could not be read may be what left no position
        # co-cultured: never the rc=0 skip below.
        if failed_words:
            return StageResult(
                "interaction_model", 1,
                "No interaction model fitted." + failed_note
                + selection.note() + stale_note,
                {"stale_split_folders": stale_folders, **selection_details},
            )
        if inapplicable:
            msg = (
                "Interaction model skipped: no co-cultured position (the "
                "cross-feeding model sums donors within one position and frame, "
                "so two separate monocultures provide none). No output written. "
                + "; ".join(inapplicable) + selection.note() + stale_note
            )
            _emit(progress_callback, msg)
            return StageResult(
                "interaction_model", 0, msg,
                {"skipped": True, "splits_not_applicable": inapplicable,
                 "stale_split_folders": stale_folders, **selection_details},
            )
        return StageResult(
            "interaction_model", 1,
            "No interaction-model input in any split: "
            + ("; ".join(_named(_NO_DATA)) or "no tracking rows were read.")
            + selection.note() + stale_note,
            {"stale_split_folders": stale_folders, **selection_details},
        )

    out_dir = base_out
    written = all_written
    n_fits = total_fits
    verification = verify_interaction_model_outputs(config, test=test)
    msg = (
        f"Interaction model complete: {n_fits} group fit(s), "
        f"{len(written)} file(s) in {out_dir}."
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
            + display_position_list(config, positions_missing) + "."
        )
    if declared_excluded:
        msg += " Left out of every fit (declared): " + "; ".join(
            f"{p} ({r})" for p, r in declared_excluded.items()
        ) + "."
    if sparse_excluded:
        msg += " Left out as receivers (sparse): " + ", ".join(
            name for names in sparse_excluded.values() for name in names
        ) + "."
    if coupled_excluded:
        msg += " Left out of the per-level fits (partner below the gate): " + ", ".join(
            name for names in coupled_excluded.values() for name in names
        ) + "."
    msg += stale_note
    _emit(progress_callback, msg)
    return StageResult(
        "interaction_model",
        # A position whose table could not be read is missing from the fits: the
        # run says so and fails.
        1 if failed_by_split else 0,
        msg,
        {
            "out_dir": str(out_dir),
            "frame_stride": frame_stride,
            "screening_length_window_um": [lam_min, lam_max],
            "pixel_size_um": pixel_size_um,
            "n_group_fits": n_fits,
            "sparse_excluded": sparse_excluded,
            # What the partner's count left out: always present, so a
            # report from before the coupled gate is recognisable by its absence.
            "coupled_excluded": coupled_excluded,
            "sparse_gate_notes": sparse_notes,
            # The user's declared exclusions, with their reasons:
            # the whole chamber leaves every fit.
            "declared_excluded": declared_excluded,
            # Tracking folders of undeclared splits, and the pre-split root once
            # splits are declared: named, not fitted.
            "stale_split_folders": stale_folders,
            # The positions read, when positions.selected narrowed the run, and
            # those asked for that gave no point.
            **selection_details,
            # The splits whose outputs were current and kept.
            "splits_reused": splits_reused,
            "outputs_changed": len(splits_reused) < n_splits_with_outputs,
            "outputs": written,
            "verification": verification,
            "key_plots": key_plots,
            "notify_params": [
                ["group_fits", str(n_fits)],
                ["files", str(len(written))],
            ],
            "notify_paths": [["Interaction model", str(out_dir)]],
        },
    )


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------


def _measurement_params(
    config: Mapping[str, Any], *, quiet: bool = False
) -> dict[str, Any]:
    """Every setting the fit reads, resolved — what ``run()`` uses AND what each
    split's ``_job.json`` records, so the verifier checks the values that ran.

    The replicate gate (``min_cells_per_frame`` and the declared
    ``excluded_positions``) decides which position × channel leaves
    the fits as receivers; the frame stride, the ℓ_s search window and the
    pixel size change every fit. A record without a fingerprint
    (written before this) reads stale, by the user's decision (2026-10-18).
    ``quiet`` is the verifier's: the run printed the gate's notes on the declared
    exclusions, so the check does not repeat them.
    """
    im_cfg = _section(config, "interaction_model")
    _fs = im_cfg.get("frame_stride")
    frame_stride = max(1, int(_fs if _fs is not None else _DEFAULTS["frame_stride"]))
    # Pre-split `lambda_{min,max}_microns` are carried by
    # `config.store.load_stage_config`.
    _lmin = im_cfg.get("screening_length_min_um")
    lam_min = float(_lmin if _lmin is not None else _DEFAULTS["screening_length_min_um"])
    _lmax = im_cfg.get("screening_length_max_um")
    lam_max = float(_lmax if _lmax is not None else _DEFAULTS["screening_length_max_um"])
    lam_min = max(lam_min, _SCREENING_LENGTH_FLOOR_UM)
    if lam_max <= lam_min:
        lam_max = lam_min * _SCREENING_LENGTH_MAX_FALLBACK_MULT
    return {
        **replicate_gate_record(replicate_gate(config, quiet=quiet)),
        "frame_stride": frame_stride,
        "screening_length_min_um": lam_min,
        "screening_length_max_um": lam_max,
        "pixel_size_um": float(_resolve_pixel_size_um(config)),
        # Decides a column of the summary: a record from before it
        # reads stale, which is intended, since its table lacks the columns.
        "saturation_unconstrained_ratio": _SATURATION_UNCONSTRAINED_RATIO,
        "saturation_degenerate_ratio": _SATURATION_DEGENERATE_RATIO,
        # Decides the ell_s_support column: older records read stale.
        "ell_s_weak_delta_r2": _ELL_S_WEAK_DELTA_R2,
        # How the over-size groups are subsampled: an older record
        # drew from one stream shared across groups and reads stale once.
        "subsample_method": _SUBSAMPLE_METHOD,
        # The positions read, only when positions.selected leaves a tracked one
        # out: a record from another selection reads stale, and an
        # all-positions selection moves no existing record.
        **position_selection_record(config),
    }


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
    analysis_dir: Path
    #: Where the sibling analyses are read from: the test tree under ``test``.
    analysis_root: Path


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
        settings={
            **settings,
            "min_cells_for_fit":
                _TEST_MIN_CELLS_FOR_FIT if test else _MIN_CELLS_FOR_FIT,
        },
        axis=axis,
        levels=levels,
        identity=identity,
        palette=channel_color_map(
            resolve_expt_config(config, source_dir, "interaction_model")
        ),
        gate=gate,
        analysis_dir=analysis_dir,
        analysis_root=analysis_dir / VERIFICATIONS_DIR_NAME if test else analysis_dir,
    )


def _split_job(
    config: Mapping[str, Any],
    run_inputs: _RunInputs,
    base_out: Path,
    split_token: str,
) -> _SplitJob:
    """One split's gate verdict and the record its outputs must match: the files
    it reads, and what its positions, levels, looks, chambers and gate RESOLVE to.

    The resolved values, never the files they come from: the sample sheet, the
    config and ``growth_data.csv`` describe every split, and a change to another
    split's must not redo this one. No clock: the rates are read from the tables,
    and the fit pairs cells within one frame.
    """
    axis, gate = run_inputs.axis, run_inputs.gate
    entries, channels = run_inputs.entries, run_inputs.channels
    sparse = sparse_channel_pairs(run_inputs.analysis_dir, split_token, gate)
    handles = split_rate_tables(entries, channels, split_token)
    params = {
        **run_inputs.settings,
        "output_definition": _OUTPUT_DEFINITION,
        # The vs-dose figures are drawn on a numeric axis only.
        "dose_figures": is_numeric_map(dict(run_inputs.levels)),
        **split_view_params(
            config, entries=entries, channels=channels, handles=handles,
            sparse=sparse, gate=gate, axis=axis, levels=run_inputs.levels,
            identity=run_inputs.identity, palette=run_inputs.palette,
        ),
    }
    return _SplitJob(
        split_output_dir(base_out, split_token),
        _split_record_inputs(
            entries, channels, split_token, run_inputs.analysis_root
        ),
        params,
        sparse,
        bool(handles),
    )


def _split_decision(job: _SplitJob, *, force: bool) -> ResumeDecision:
    """May this split be skipped? The one decision `run` and `preview_resume`
    take; the verifier asks the same of the record."""
    return split_record_decision(job.output_dir, job.inputs, job.params, force=force)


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
    stage = "interaction_model"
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
        refusal = selection.refusal(tracking_root) or _cell_props_refusal(
            config, tracking_root, split_order, test=False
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
        base_out = analysis_output_dir(
            run_inputs.analysis_root, WHOLE_CHAMBER, INTERACTION_MODEL_DIR_NAME
        )
        jobs = {
            token: _split_job(config, run_inputs, base_out, token)
            for token in split_order
        }
    except Exception as exc:  # noqa: BLE001 - besteffort: plan must not raise
        return ResumePreview(stage, note=f"cannot be previewed: {exc}")
    decisions = [
        (split_log_phrase(token), _split_decision(job, force=force_recompute(config)))
        for token, job in jobs.items() if job.has_tables
    ]
    return splits_preview(stage, decisions, unknown=len(jobs) - len(decisions))


def verify_interaction_model_outputs(
    config: Mapping[str, Any],
    *,
    test: bool = False,
) -> dict[str, Any]:
    """Check the interaction-model output directory and its core files.

    [INV-11] The outputs are a fixed aggregate set (not per-position). The
    per-Monod plots are best-effort, but a successful run always writes the
    summary CSV + the ℓ_s-vs-Cm plot (any run that fits ≥1 group), so those are the
    verifiable core.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`); the
            grouping factor decides the names checked, and the settings the fit reads
            (`interaction_model`, the replicate gate) are checked against each split's
            record.
        test: Check what a `test=True` run writes (under
            `Growth_rates_analysis/Verifications/whole_chamber/interaction_model/`)
            instead of the full run's outputs ([INV-11]).
    """
    src_str = source_directory(config)
    if not src_str:
        return {"ok": False, "error": "source_directory not set"}
    source_dir = Path(src_str)
    analysis_dir = source_dir / ANALYSIS_DIR_NAME
    if test:
        analysis_dir = analysis_dir / VERIFICATIONS_DIR_NAME
    out_dir = analysis_output_dir(analysis_dir, WHOLE_CHAMBER, INTERACTION_MODEL_DIR_NAME)
    # What run() would refuse is not verified on an earlier run's.
    tracking_root = _resolve_tracking_root(source_dir)
    if tracking_root is not None:
        try:
            order, _stale = _split_order(config, tracking_root)
        except ValueError as exc:
            return {"ok": False, "error": str(exc), "found": [], "missing": []}
        refusal = _cell_props_refusal(config, tracking_root, order, test=test)
        if refusal:
            return {"ok": False, "error": refusal, "found": [], "missing": []}

    if not out_dir.is_dir():
        return {"ok": False, "missing": [str(out_dir)], "found": []}

    # [INV-11] mirror run()'s NAMES and its GATE: the dose plot is named with
    # `axis_slug(axis)` and drawn only on a NUMERIC axis, so a hardcoded `_vs_cm`
    # would report a complete categorical run as `partial`.
    core = ["interaction_model_summary.csv"]
    try:
        # The same door run() resolved through ([INV-11]): a pooled run names
        # its files `_vs_pooled`, which the empty axis would slug as `cm`.
        axis, cm_map = group_map_or_pooled(source_dir, dict(config), ())
    except (GroupingUnavailable, ValueError, OSError):
        axis, cm_map = None, {}
    if is_numeric_map(cm_map):
        core.append(f"interaction_model_screening_length_vs_{axis_slug(axis)}.png")

    def _named(directory: Path, name: str, split: str | None) -> Path:
        """The name run() would have written here — suffix included.

        [INV-11] means mirroring the FILENAME too, not just the directory. When
        the split suffix shipped, a verifier that kept re-deriving the bare name
        reported a perfectly good run as `ok=False` with every file "missing"
        while all ten sat on disk beside it.
        """
        return directory / (
            apply_suffix_to_path(
                Path(name), _SCOPE_SUFFIX + split_file_suffix(split)
            ).name
        )

    # [INV-11] mirror run()'s scope: run() writes one subfolder per split (flat
    # when unsplit), and skips a split that had no fittable group — so check the
    # directories that actually exist rather than re-deriving the split list.
    split_dirs = sorted(d for d in out_dir.iterdir() if d.is_dir()) \
        if out_dir.is_dir() else []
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
        split_of = {split_output_dir(out_dir, t): t for t in order}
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
    check_dirs = [
        d for d in split_dirs
        if d not in left_out and _named(d, core[0], d.name).exists()
    ] or ([] if out_dir in left_out else [out_dir])
    if not check_dirs:
        # Every output folder is a stale split's: this run wrote none.
        return {"ok": False, "missing": [str(out_dir)], "found": []}

    found: list[str] = []
    missing: list[str] = []
    # Was this output written by THIS run? The core-file check cannot say: the
    # files are never cleared, so a run that fitted nothing new is verified by the
    # previous run's summary. The manifest run() writes into each split dir
    # records exactly what it produced there. `owns_dir=False` — the dir also
    # holds best-effort per-Monod plots. A dir with NO manifest, or one that says
    # less than this version's, reads stale until the stage re-runs (user,
    # 2026-10-18).
    stale: list[str] = []
    for d in check_dirs:
        split = d.name if d != out_dir else None
        token = split_of.get(d, ROOT_SPLIT_TOKEN if d == out_dir else d.name)
        job = (
            _split_job(config, run_inputs, out_dir, token)
            if run_inputs is not None else None
        )
        reason = refused or manifest_contradicts_disk(
            d, owns_dir=False,
            params=job.params if job is not None else None,
            inputs=job.inputs if job is not None else None,
            check_inputs=job is not None,
            require_params=True, require_manifest=True,
        )
        if reason:
            stale.append(f"{split_log_phrase(split, capital=True)}: {reason}")
        for name in core:
            p = _named(d, name, split)
            if p.exists() and p.stat().st_size > 0:
                found.append(str(p.relative_to(source_dir)))
            else:
                missing.append(str(p.relative_to(source_dir)))
    return {
        "ok": not missing and not stale,
        "found": found,
        "missing": missing,
        "stale_record": stale,
    }

