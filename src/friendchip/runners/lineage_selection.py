"""Selection on a phenotype, from a colony's genealogy.

After Nozoe, Kussell & Wakamoto 2017 (*PLoS Genet* 10.1371/journal.pgen.1006653). One
tree is sampled forward in time (chronological) and back from its last cells
(retrospective). The difference is selection: ``S_KL = D_KL(p_retro ‖ p_chrono)``,
``Δ⟨s⟩`` and the landscape ``h(s)``. The wiki page lists where this departs from the
paper.

The forest ends at ``T*``, before more than 1% of a frame's cells touch an edge. A
chamber full from the first frame has no such window, so its group is
``applicable = False`` with NaN scalars.

Each scalar is computed per colony and averaged over positions, ± a Student-t 95% CI. Sparse, coupled and declared-excluded colonies are left out and counted.
A level whose divisions fail validation is refused.

Writes ``Growth_rates_analysis/whole_chamber/lineage_selection/[<split>/]``. The summary
CSV and the strength figure are what verification checks.
"""

# The sparse-chamber rule was measured on a co-culture experiment, 2026-08-27,
# drug split, Pos02 mCherry.
from __future__ import annotations

import logging
import math
from collections.abc import Mapping, Sequence
from functools import partial
from pathlib import Path
from typing import Any, NamedTuple

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from friendchip.config.adapters import source_directory
from friendchip.config.store import DEFAULT_TIME_BETWEEN_IMAGES_MIN
from friendchip.io.frame_times import frame_hours, load_frame_minutes
from friendchip.io.scopes import WHOLE_CHAMBER, analysis_output_dir, scope_file_suffix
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
)
from friendchip.runners._helpers import (
    ANALYSIS_DIR_NAME,
    ANY_CHANNEL,
    BLEED_THROUGH_NOTE,
    CHANNEL_SPLIT_EXCLUDES,
    CLOCK_PARAM,
    DIVISION_COUNT_COLUMNS,
    DIVISION_LINEAGE_COLUMNS,
    PLOT_DPI,
    REPORTER_BACKGROUNDS,
    GroupAxis,
    GroupingUnavailable,
    PositionSelection,
    ProgressCallback,
    ReplicateGate,
    ResumeDecision,
    SparseChannelPairs,
    _apply_plot_style,
    _ci95_across_positions,
    _clear_stale_outputs,
    _crop_roi_from_config,
    _emit,
    _fit_title,
    _resolve_pixel_size_um,
    _resolve_split_ranges,
    _resolve_tracking_root,
    _save_figure_atomic,
    _section,
    _tiff_root,
    active_exclusions,
    active_footnote,
    active_reporter_exclusions,
    analysis_positions,
    axis_label,
    axis_slug,
    axis_vs_phrase,
    chamber_aliases,
    chamber_labels,
    channel_color_map,
    channel_colour,
    channel_legend,
    clock_record,
    config_switch,
    coupled_pairs_of,
    coverage_message,
    declared_interval_min,
    display_position_list,
    display_position_number,
    division_refusal,
    division_validation_counts,
    expression_column,
    expression_columns,
    expression_value_column,
    force_recompute,
    frame_interval_min,
    group_map_or_pooled,
    growth_channels,
    is_numeric_map,
    job_manifest_path,
    left_out_items,
    level_colours,
    level_coverage,
    level_text,
    lineage_files,
    log_declared_exclusions,
    log_reporter_exclusions,
    log_resume_decision,
    manifest_contradicts_disk,
    name_axis_columns,
    note_sparse,
    pooled_keep_fraction,
    position_numbers,
    position_selection_record,
    read_job_manifest,
    read_lineage_csv,
    replicate_gate,
    replicate_gate_record,
    report_coupled,
    report_positions_without_data,
    reporter_channels,
    reporter_columns,
    reporter_exclusion_details,
    reporter_exclusions,
    reporter_table_refusal,
    resolve_expt_config,
    restore_track_identity,
    run_jobs_parallel,
    save_csv_atomic,
    set_active_axis,
    skipped_cell_props_refusal,
    sparse_channel_pairs,
    split_input_files,
    split_lineage,
    split_rate_tables,
    split_record_decision,
    split_view_params,
    splits_preview,
    stale_cut_refusal,
    validate_divisions,
    wrap_footnote,
    write_job_manifest,
)
from friendchip.stages.base import ResumePreview, StageResult

logger = logging.getLogger("friendchip.lineage_selection")

#: A re-run skips a split whose outputs are current. Read by
#: ``friendchip plan``; the decision is `_split_decision`.
RESUMES_WORK = True

# Runner-local: single use, no cross-runner duplication to centralise.
LINEAGE_SELECTION_DIR_NAME = "lineage_selection"
#: Every name under ``whole_chamber/lineage_selection/`` carries the scope token.
_SCOPE_SUFFIX = scope_file_suffix(WHOLE_CHAMBER)

#: The marker a split's record carries: it fingerprints the files the split read
#: as well as what decided its numbers.
PROVENANCE_SCOPE = "inputs+params"

#: What a kept split cannot say without building its forests again, in its record:
#: the positions that gave one, how many summary rows it has, and its division
#: verdicts, whose refusals the run logs again.
_WITH_DATA = "positions_with_data"
_N_GROUPS = "n_groups"
_DIVISIONS = "division_status"

#: Marks a record that holds what the split's levels, looks, crops, clock and gate
#: resolved to (`_split_job`). One without it is redone by `run`, and verified
#: against the settings and tables it was written with, so an upgrade turns no
#: analysed experiment stale.
_VIEW = "view"

#: What the summary and landscape MEAN, recorded in each split's ``_job.json``
#: beside the settings, so a record from before a change of definition reads
#: stale in ``friendchip verify lineage_selection`` until the stage re-runs (the
#: `_SUBSAMPLE_METHOD` pattern of interaction_model). v2: an empty landscape bin is
#: NaN, not the smoothing floor; the ``*_ci95`` half-widths are
#: Student-t × SEM, not 1.96 × SEM; a colony coupled out by its
#: partner is counted in ``n_positions_excluded_coupled``, not in
#: ``n_positions_excluded_sparse``. v3: a (channel, level) whose
#: forest links fail division validation by single_cell_analysis's rule has its
#: scalars blank and no landscape, its colonies counted in
#: ``n_positions_excluded_divisions``. A split whose record still
#: matches is kept as it stands, so bump this with any change to what a file here
#: holds or shows, the division validation's constants (`_helpers/divisions.py`)
#: included: without it the change reaches an analysed experiment only under
#: ``--force``.
_OUTPUT_DEFINITION = "empty-bin-nan.student-t-ci95.coupled-apart.division-refusal-v3"


_COL_TRACK = "trackID"
_COL_MOTHER = "trackID_mother"
_COL_FIRST = "first_frame"
_COL_LAST = "last_frame"
_COL_FRAME = "frame"
_COL_X = "x"
_COL_Y = "y"
_COL_GROWTH = "growth_rate_sliding_window"
_COL_INTENSITY = "intensity_mean"
_COL_AREA = "area"

#: The summary columns that carry a (channel, level)'s division verdict: the
#: pooled counts the refusal judged, its reference and its status with the
#: reason. Present only when the caller judged the divisions.
_DIVISION_SUMMARY_COLUMNS: tuple[str, ...] = (
    "n_divisions",
    "n_divisions_checked",
    "n_divisions_validated",
    "division_keep_fraction",
    "reference_level",
    "reference_keep_fraction",
    "division_metrics_status",
    "division_status_reason",
)

# The phenotypes the selection contrast is computed on. Keyed by the per-track
# column produced in the worker; the label drives axes/filenames. Growth is always
# analysed; "intensity" is opt-in (lineage_selection.intensity_phenotype, default
# off) — a constitutive marker's intensity is an activity/size proxy, not a
# meaningful selected phenotype.
_PHENOTYPES: tuple[tuple[str, str], ...] = (
    ("growth", "Per-track mean growth (h⁻¹, signed)"),
    ("intensity", "Mean fluorescence intensity (a.u.)"),
)

#: What a level whose division links were refused is, as the figures' left-out
#: line names it.
_REFUSED_PHRASE = "left out (divisions unreliable)"


def _is_expression(pheno: str) -> bool:
    """Is this phenotype a reporter's expression (``expression_<ch>_minus_<bg>``)?"""
    return pheno.startswith("expression_")


def _phenotypes(
    config: Mapping[str, Any], *, intensity_phenotype: bool = False
) -> tuple[tuple[str, str], ...]:
    """The phenotypes the selection contrast is computed on, for this config.

    Growth always. Under ``acquisition.fluorescence_is_expression`` the tracked
    channel's brightness is Phase, not a measurement, so ``intensity`` is NEVER a
    phenotype there, whatever ``intensity_phenotype`` says; each reporter
    contributes its cell minus each of `REPORTER_BACKGROUNDS` (gap, outside, local, band),
    side by side, because none is established as right. Without the
    mode: growth, plus ``intensity`` when ``intensity_phenotype`` is on, as always.
    """
    reporters = reporter_channels(config)
    if not reporters:
        return tuple(
            (col, lbl)
            for col, lbl in _PHENOTYPES
            if col != "intensity" or intensity_phenotype
        )
    return (
        _PHENOTYPES[0],
        *(
            (
                expression_column(name, bg),
                f"{name} expression minus {bg} background (a.u.)",
            )
            for name in reporters
            for bg in REPORTER_BACKGROUNDS
        ),
    )


# User-facing defaults (3-step config lifecycle: store / settings_patch / webapp).
_DEFAULTS: dict[str, Any] = {
    "expt_config": None,
    # Histogram resolution for the chronological/retrospective distributions + the
    # fitness landscape.
    "n_phenotype_bins": 20,
    # Below this many in-window tracks a (channel, Cm) group is skipped.
    "min_tracks_per_group": 50,
    # Frames between images (minutes) for Λ when the frame-time record does not
    # time the window's ends. Read first; growth_analysis.time_between_images_min
    # is used only when this key is blank, so the shipped 5.0 wins over it.
    "time_between_images_min": DEFAULT_TIME_BETWEEN_IMAGES_MIN,
    # Decision 1D: a cell whose centroid is within this distance (µm) of a frame
    # edge counts as "at the boundary"; T* is the last frame before the colony
    # reaches that margin. At or below 0 the boundary cannot be tested: every
    # colony is "unchecked" and reported not applicable.
    "boundary_margin_um": 5.0,
    # Explicit override of T* (absolute frame number); None → auto-detect per 1D.
    "analysis_end_frame": None,
    # Whether to compute selection on the fluorescence-intensity phenotype as well
    # as growth. Off by default: for a constitutive reporter intensity is an
    # activity/size proxy, not a meaningful heritable phenotype under selection.
    "intensity_phenotype": False,
}

# Runner-internal (step-1-only) numerical guards.
# A single stray boundary-touching cell shouldn't truncate the window early.
_BOUNDARY_TOUCH_FRACTION_EPS = 0.01
# Boundary windowing (decision 1D) assumes an isolated microcolony with empty FOV
# borders; a FOV-filling chamber collapses the window to ~1 frame (S_KL ≡ 0).
# Below this many in-window frames windowing is disabled (T* = last frame, warning);
# ``window_mode`` records which path was taken.
_MIN_WINDOW_FRAMES = 10
# The window modes under which NKW selection is NOT a measurement, and why. A
# colony whose boundary could not be tested at all ("unchecked": no crop
# rectangle, no centroid columns, or a margin <= 0) is not known to have an
# interior period, so it is refused like a FOV-filling one, never assumed
# applicable.
_NA_REASON_BY_MODE = {
    "full_fallback": "fov_filling_geometry",
    "unchecked": "boundary_unchecked",
}
# Per-group guards on the across-position aggregation.
_MIN_POSITIONS = 2
# Probability smoothing floor for the KL divergence (avoid log 0). The landscape's
# per-bin log-ratio is NOT smoothed: an empty bin is NaN (`_fitness_h`).
_PROB_EPS = 1e-9
# Founder-sentinel mother values (besides "not a known trackID").
_FOUNDER_SENTINELS = frozenset({0, -1})

# Conservative per-position RAM budget for the lineage read (probe→size→cap):
# each worker loads one position's two CSVs (a handful of columns) and, for the
# division validation, streams each channel's label stack in blocks
# of `_helpers.divisions._DIV_READ_BLOCK` planes, never the whole stack: the
# budget single_cell_analysis gives the same read.
_LINEAGE_SELECTION_RAM_PER_JOB_BYTES = 1024 * 2**20

# --test reads only this many tracked positions, the first of the selection;
# run() and verify read this one name ([INV-11]).
_TEST_MAX_POSITIONS = 2
# --test skips a channel x level group with fewer in-window tracks than this, in
# place of `lineage_selection.min_tracks_per_group`: the few positions it reads
# rarely hold the full run's count.
_TEST_MIN_TRACKS_PER_GROUP = 4
# --test keeps a (channel, level, phenotype) row resting on this many contributing
# colonies, in place of `_MIN_POSITIONS`: it reads too few positions for two per
# level.
_TEST_MIN_POSITIONS = 1


# ---------------------------------------------------------------------------
# Forest reconstruction + lineage weights (per position, channel)
# ---------------------------------------------------------------------------


def _resolve_window_end(
    df: pd.DataFrame,
    *,
    frame_dims: tuple[int, int] | None,
    boundary_margin_px: float,
    analysis_end_frame: int | None,
) -> tuple[int, str]:
    """Resolve the last frame of the analysis window, T*, and how it was chosen.

    T* is the last observed frame before more than ``_BOUNDARY_TOUCH_FRACTION_EPS`` of
    the cells lie within ``boundary_margin_px`` of an edge. ``analysis_end_frame`` can
    only shorten it. Returns ``(t_star, window_mode)``:

    * ``"full"``: no breach; T* is the last observed frame.
    * ``"boundary"``: a breach, or an explicit end on a ``full`` window, shortened it.
    * ``"full_fallback"``: a breach would leave fewer than ``_MIN_WINDOW_FRAMES``
      frames, as in a chamber that fills the field. T* is the last frame, and the caller
      warns.
    * ``"unchecked"``: no margin or no frame size to test against. The colony is not
      applicable, because nothing showed an interior period.

    T* must be a frame the table holds. On any other frame every childless
    track would read as dead. An explicit end before the first observed frame is kept as
    given.
    """
    frames = pd.to_numeric(df[_COL_FRAME], errors="coerce").dropna()
    if frames.empty:
        return (analysis_end_frame if analysis_end_frame is not None else 0), "full"
    max_frame = int(frames.max())
    t_star = max_frame
    checkable = boundary_margin_px > 0 and frame_dims is not None
    mode = "full" if checkable else "unchecked"
    if checkable:
        w, h = frame_dims
        x = pd.to_numeric(df[_COL_X], errors="coerce")
        y = pd.to_numeric(df[_COL_Y], errors="coerce")
        touch = (
            (x < boundary_margin_px)
            | (x > w - boundary_margin_px)
            | (y < boundary_margin_px)
            | (y > h - boundary_margin_px)
        )
        frac_by_frame = (
            pd.DataFrame(
                {
                    "frame": pd.to_numeric(df[_COL_FRAME], errors="coerce"),
                    "touch": touch.astype(float),
                }
            )
            .dropna(subset=["frame"])
            .groupby("frame")["touch"]
            .mean()
            .sort_index()
        )
        breached = frac_by_frame[frac_by_frame > _BOUNDARY_TOUCH_FRACTION_EPS]
        if not breached.empty:
            before = frames[frames < breached.index[0]]
            candidate = int(before.max()) if not before.empty else None
            n_in_window = int(before.nunique())
            if candidate is None or n_in_window < _MIN_WINDOW_FRAMES:
                # No meaningful interior period: the colony spans the FOV from the
                # start. Disable windowing rather than collapse to a degenerate
                # (S_KL ≡ 0) single-frame forest.
                mode = "full_fallback"
            else:
                t_star = candidate
                mode = "boundary"
    if analysis_end_frame is not None:
        clamped = min(t_star, int(analysis_end_frame))
        # Snap an end that falls in a gap back to the observed frame before it. An
        # end before the first observed frame has nothing to snap to; it is kept,
        # and the forest over it is empty, as before.
        at_or_before = frames[frames <= clamped]
        if not at_or_before.empty:
            clamped = int(at_or_before.max())
        if clamped != t_star:
            mode = "boundary" if mode == "full" else mode
        t_star = clamped
    return max(t_star, 0), mode


def _build_forest(
    df: pd.DataFrame, *, t_star: int, phenotype_columns: Sequence[str] = ()
) -> pd.DataFrame:
    """Per-track frame with chronological + retrospective weights over frames ≤ T*.

    Aggregates each track to one node (per-track mean phenotype over its windowed
    cell-frames, decision 2A), reconstructs the parent→child forest from
    ``trackID_mother``, and computes:
      * ``retro_weight`` = ``n_leaf`` — surviving-leaf count of the track's subtree
        at T* (post-order accumulation; a childless track alive at T* is a leaf =1,
        a childless track that ended before T* genuinely died = 0);
      * ``chrono_weight`` — forward-reach probability ``(1/n_founders)·Π(1/branch)``
        (pre-order from founders);
      * ``generation`` — number of divisions on the root→track path.
    Returns an empty frame when no track is in the window.
    """
    win = df[pd.to_numeric(df[_COL_FRAME], errors="coerce") <= t_star].copy()
    if win.empty:
        return pd.DataFrame()
    win[_COL_TRACK] = pd.to_numeric(win[_COL_TRACK], errors="coerce")
    win = win.dropna(subset=[_COL_TRACK])
    if win.empty:
        return pd.DataFrame()
    win[_COL_TRACK] = win[_COL_TRACK].astype(int)

    agg: dict[str, Any] = {"frame_last": (_COL_FRAME, "max")}
    if _COL_GROWTH in win.columns:
        win["_growth"] = pd.to_numeric(win[_COL_GROWTH], errors="coerce")
        agg["growth"] = ("_growth", "mean")
    if _COL_INTENSITY in win.columns:
        win["_intensity"] = pd.to_numeric(win[_COL_INTENSITY], errors="coerce")
        agg["intensity"] = ("_intensity", "mean")
    # Reporter phenotypes: the per-track mean over the same windowed
    # cell-frames, under the column's own name.
    for col in phenotype_columns:
        if col in win.columns:
            win[f"_{col}"] = pd.to_numeric(win[col], errors="coerce")
            agg[col] = (f"_{col}", "mean")
    if _COL_MOTHER in win.columns:
        win["_mother"] = pd.to_numeric(win[_COL_MOTHER], errors="coerce")
        agg["mother"] = ("_mother", "first")
    per_track = win.groupby(_COL_TRACK).agg(**agg).reset_index()

    track_ids = set(per_track[_COL_TRACK].tolist())
    effective_last = dict(
        zip(per_track[_COL_TRACK], per_track["frame_last"], strict=True)
    )
    # NOTE there is deliberately no `first_frame` map any more. Both traversals
    # below used to order by it, and that ordering WAS the defect (see there);
    # walking the parent links needs no frame at all.

    # Parent/child forest. A mother not in the windowed track set (or a sentinel)
    # makes the track a founder; a division at frame > T* drops the daughter, so
    # the mother becomes a leaf.
    children: dict[int, list[int]] = {t: [] for t in track_ids}
    parent: dict[int, int | None] = {}
    mothers = (
        dict(zip(per_track[_COL_TRACK], per_track["mother"], strict=True))
        if "mother" in per_track.columns
        else {}
    )
    for t in track_ids:
        m = mothers.get(t)
        m_int = int(m) if m is not None and not pd.isna(m) else None
        if (
            m_int is None
            or m_int == t
            or m_int in _FOUNDER_SENTINELS
            or m_int not in track_ids
        ):
            parent[t] = None
        else:
            parent[t] = m_int
            children[m_int].append(t)
    # A CYCLE in the mother links has no founder, so nothing reaches it and every
    # member stays unvisited. `1 <- 2, 2 <- 1` is enough, and a tracking error
    # produces exactly that; the `m_int == t` test above only catches self-loops.
    # Promote the entry point to founder — the same policy an unresolvable mother
    # already gets — so the subtree is still measured instead of taking the whole
    # position down.
    for t in track_ids:
        seen: set[int] = set()
        cur: int | None = t
        while cur is not None and cur not in seen:
            seen.add(cur)
            cur = parent[cur]
        if cur is None:
            continue  # reached a founder — this chain is well formed
        logger.warning(
            "lineage_selection: mother links form a cycle through track %d; "
            "treating it as a founder (the tracking table links it to a "
            "descendant of its own).",
            cur,
        )
        children[parent[cur]].remove(cur)  # ty: ignore[invalid-argument-type]
        parent[cur] = None

    founders = [t for t in track_ids if parent[t] is None]
    n_founders = len(founders) or 1

    # Retrospective weight (n_leaf): post-order over the FOREST, walking the parent
    # links. Sorting by descending ``first_frame`` instead assumes a daughter starts
    # after her mother; a tie, an earlier start or a cycle then raises a bare
    # ``KeyError`` that drops the WHOLE position as "no usable lineage forests".
    n_leaf: dict[int, int] = {}
    for root in founders:
        stack: list[tuple[int, bool]] = [(root, False)]
        while stack:
            node, expanded = stack.pop()
            kids = children[node]
            if expanded:
                n_leaf[node] = (
                    sum(n_leaf[k] for k in kids)
                    if kids
                    else (1 if effective_last[node] >= t_star else 0)
                )
                continue
            stack.append((node, True))
            for kid in kids:
                stack.append((kid, False))

    # Chronological weight + generation: pre-order over the same forest, for the
    # same reason. The old ascending-first_frame order could process a parent
    # after its child; it did not raise, because of the orphan safety net below,
    # it just gave that child a founder's weight instead of its inherited share.
    chrono: dict[int, float] = {t: math.nan for t in track_ids}
    generation: dict[int, int] = {t: 0 for t in track_ids}
    for f in founders:
        chrono[f] = 1.0 / n_founders
    for root in founders:
        queue: list[int] = [root]
        while queue:
            t = queue.pop()
            kids = children[t]
            if not kids:
                continue
            w = chrono[t]
            if math.isnan(w):  # orphan safety net — treat as a founder
                w = 1.0 / n_founders
                chrono[t] = w
            share = w / len(kids)
            for c in kids:
                chrono[c] = share
                generation[c] = generation[t] + 1
                queue.append(c)

    per_track["retro_weight"] = per_track[_COL_TRACK].map(n_leaf).astype(float)
    per_track["chrono_weight"] = per_track[_COL_TRACK].map(chrono).astype(float)
    per_track["generation"] = per_track[_COL_TRACK].map(generation).astype(int)
    per_track["is_leaf"] = per_track[_COL_TRACK].map(
        lambda t: bool(not children[t] and effective_last[t] >= t_star)
    )
    per_track["n_founders"] = n_founders
    per_track["n_leaves"] = int(sum(n_leaf[t] for t in founders))
    return per_track


def _population_growth_rate(
    df: pd.DataFrame,
    *,
    t_star: int,
    dt_h: float,
    frame_minutes: Mapping[int, float] | None = None,
) -> float:
    """Malthusian Λ = ln(N_T*/N_0)/(window·Δt_h) from the cells-per-frame trajectory.

    The window spans the recorded acquisition times when ``frame_minutes`` times
    both of its ends, else ``dt_h`` per frame (``frame_hours``).
    """
    frames = pd.to_numeric(df[_COL_FRAME], errors="coerce").dropna().astype(int)
    win = frames[frames <= t_star]
    if win.empty:
        return math.nan
    counts = win.value_counts()
    f0 = int(win.min())
    n0 = int(counts.get(f0, 0))
    n_t = int(counts.get(t_star, 0))
    (h0, h1), _source = frame_hours((f0, t_star), frame_minutes, dt_h * 60.0)
    span = h1 - h0
    if n0 <= 0 or n_t <= 0 or span <= 0:
        return math.nan
    return float(math.log(n_t / n0) / span)


# ---------------------------------------------------------------------------
# Per-position worker
# ---------------------------------------------------------------------------


def _analyse_channel_csv(
    csv: Path,
    *,
    channel: str,
    position: int,
    cm: float,
    pixel_size_um: float,
    dt_h: float,
    frame_dims: tuple[int, int] | None,
    boundary_margin_um: float,
    analysis_end_frame: int | None,
    frame_minutes: Mapping[int, float] | None = None,
    reporters: tuple[str, ...] = (),
    position_label: str | None = None,
) -> pd.DataFrame:
    """Per-track forest + weights for one channel CSV (empty on missing columns).

    A table that cannot be read raises, so the run names its position as a
    failed read. ``position_label`` names the position in a warning
    (``PosNN-kk`` for a chamber); `None` names it ``PosNN``."""
    shown = position_label or display_position_number(None, position)
    df = read_lineage_csv(
        csv,
        wanted=(
            _COL_TRACK,
            _COL_MOTHER,
            _COL_FIRST,
            _COL_LAST,
            _COL_FRAME,
            _COL_X,
            _COL_Y,
            _COL_GROWTH,
            _COL_INTENSITY,
            # Provenance for the jump-gate split policy — see restore_track_identity.
            "source_trackID",
            "segment_index",
            # Division validation: each row's mask label, bounding box
            # and area, and the daughters each dividing track names.
            *DIVISION_LINEAGE_COLUMNS,
            _COL_AREA,
            # The reporters' columns, only under fluorescence_is_expression;
            # an off run reads exactly the columns it always did.
            *(c for name in reporters for c in reporter_columns(name)),
        ),
        required=(_COL_TRACK, _COL_FRAME),
        # A table that cannot be read fails this position, by name, never "no
        # forest".
        raise_unreadable=True,
    )
    if df is None:
        return pd.DataFrame()
    # Validated on the table AS READ, every segment, as single_cell_analysis does:
    # a daughter's persistence counts every one of its segments.
    division_verdicts = validate_divisions(df, lineage_files(csv.parent))
    # Each reporter's cell minus each background, per cell-frame, under the
    # phenotype's name; blanked on post-jump rows below like growth.
    expression_cols: list[str] = []
    for name in reporters:
        if not set(reporter_columns(name)) <= set(df.columns):
            continue
        expr = expression_columns(df, name)
        for bg in REPORTER_BACKGROUNDS:
            col = expression_column(name, bg)
            df[col] = expr[expression_value_column(bg)].to_numpy(dtype=float)
            expression_cols.append(col)

    # Key on the original lineage id: growth_analysis renumbers trackID per segment
    # while trackID_mother names the pre-split track. Needs EVERY segment — a gate-
    # dropped MOTHER turns her subtree into silent founders — but the PHENOTYPE is
    # blanked on post-jump rows (possible merged doublet). The other two jump-gate
    # consumers keep pre_jump_only=True; the difference is deliberate.
    pheno_cols = [c for c in (_COL_GROWTH, _COL_INTENSITY) if c in df.columns]
    pheno_cols += expression_cols
    if "segment_index" in df.columns and pheno_cols:
        df.loc[df["segment_index"].fillna(0) != 0, pheno_cols] = np.nan
    df = restore_track_identity(df, pre_jump_only=False)
    if df.empty:
        return pd.DataFrame()

    boundary_margin_px = (
        boundary_margin_um / pixel_size_um if pixel_size_um > 0 else 0.0
    )
    have_xy = _COL_X in df.columns and _COL_Y in df.columns
    t_star, window_mode = _resolve_window_end(
        df,
        frame_dims=frame_dims if have_xy else None,
        boundary_margin_px=boundary_margin_px,
        analysis_end_frame=analysis_end_frame,
    )
    if window_mode == "unchecked":
        logger.warning(
            "lineage_selection: %s %s boundary not tested (no crop rectangle, "
            "no centroid columns, or boundary_margin_um <= 0); the colony is "
            "reported not applicable.",
            channel,
            shown,
        )
    if window_mode == "full_fallback":
        logger.warning(
            "lineage_selection: %s %s: the colony reaches the frame edge from the "
            "first frame, so no boundary window fits and the full window is used "
            "(T*=%d). Cells lost at the edge bias these numbers.",
            channel,
            shown,
            t_star,
        )
    forest = _build_forest(df, t_star=t_star, phenotype_columns=expression_cols)
    if forest.empty:
        return pd.DataFrame()

    max_frame = int(pd.to_numeric(df[_COL_FRAME], errors="coerce").dropna().max())
    n_frames_used = int(
        pd.to_numeric(df[_COL_FRAME], errors="coerce")
        .dropna()
        .loc[lambda s: s <= t_star]
        .nunique()
    )
    # Share of this table's OWN elapsed span that the window keeps, measured from its
    # first observed frame — T*/max_frame depended on where the absolute numbering
    # starts, so a split exported as 200-600 read ~1 whatever the cut.
    # Identical to the old ratio when frames start at 0.
    first_frame = int(pd.to_numeric(df[_COL_FRAME], errors="coerce").dropna().min())
    span = max_frame - first_frame
    window_fraction = ((t_star - first_frame) / span) if span > 0 else 1.0

    forest["channel"] = channel
    forest["position"] = position
    forest["level"] = cm
    forest["analysis_end_frame"] = t_star
    forest["n_frames_used"] = n_frames_used
    forest["window_fraction"] = window_fraction
    forest["window_mode"] = window_mode
    forest["population_growth_rate"] = _population_growth_rate(
        df, t_star=t_star, dt_h=dt_h, frame_minutes=frame_minutes
    )
    # The colony's division counts, stamped on every row like `window_mode`:
    # what the per-(channel, level) refusal pools.
    for col, value in _forest_division_counts(forest, division_verdicts).items():
        forest[col] = value
    return forest


def _forest_division_counts(
    forest: pd.DataFrame, verdicts: Mapping[int, Mapping[str, Any]] | None
) -> dict[str, float]:
    """Validation counts over the divisions this forest LINKS.

    A division counts once per mother that has a daughter in the windowed forest
    (``generation`` > 0 names a track whose mother is in it), so a division after
    T*, whose daughters the window drops, is not counted: the refusal judges the
    links the selection statistics rest on. Each takes its mother's verdict from
    `validate_divisions`; ``None`` (no mask stack, or a table without the label
    columns) makes every one ``unvalidated``, and a mother missing from the
    verdicts is ``unverifiable``, as in single_cell_analysis. Returns
    ``n_divisions`` (the linked divisions) and the ``DIVISION_COUNT_COLUMNS``.
    """
    linked: list[int] = []
    if "mother" in forest.columns and "generation" in forest.columns:
        mothers = pd.to_numeric(
            forest.loc[forest["generation"] > 0, "mother"], errors="coerce"
        ).dropna()
        linked = sorted({int(m) for m in mothers})
    rows = [
        {"division_check": "unvalidated"}
        if verdicts is None
        else dict(verdicts.get(m, {"division_check": "unverifiable"}))
        for m in linked
    ]
    counts = division_validation_counts(
        pd.DataFrame(rows) if rows else pd.DataFrame({"division_check": []})
    )
    return {"n_divisions": float(len(linked)), **counts}


def _lineage_selection_job(
    job: tuple[int, Path],
    *,
    cm_map: dict[int, float],
    channels: tuple[str, ...],
    pixel_size_um: float,
    dt_h: float,
    crop_dims: dict[str, tuple[int, int]],
    boundary_margin_um: float,
    analysis_end_frame: int | None,
    split_token: str = ROOT_SPLIT_TOKEN,
    frame_minutes: Mapping[int, Mapping[int, float]] | None = None,
    reporters: tuple[str, ...] = (),
    labels: Mapping[int, str] | None = None,
) -> pd.DataFrame:
    """Module-level (picklable) worker: both channels' per-track forests, one position+split."""
    pos_num, pos_dir = job
    cm = cm_map.get(pos_num, float("nan"))
    frame_dims = crop_dims.get(pos_dir.name)
    frames: list[pd.DataFrame] = []
    for ch in channels:
        lin = split_lineage(pos_dir, ch, split_token, log=logger)
        if lin is None or not lin.updated_csv.exists():
            continue
        csv = lin.updated_csv
        forest = _analyse_channel_csv(
            csv,
            channel=ch,
            position=pos_num,
            cm=cm,
            pixel_size_um=pixel_size_um,
            dt_h=dt_h,
            frame_dims=frame_dims,
            boundary_margin_um=boundary_margin_um,
            analysis_end_frame=analysis_end_frame,
            frame_minutes=(frame_minutes or {}).get(pos_num),
            reporters=reporters,
            position_label=(labels or {}).get(pos_num),
        )
        if not forest.empty:
            frames.append(forest)
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def _load_forests(
    source_dir: Path,
    cm_map: dict[int, float],
    channels: tuple[str, ...],
    pixel_size_um: float,
    dt_h: float,
    crop_dims: dict[str, tuple[int, int]],
    boundary_margin_um: float,
    analysis_end_frame: int | None,
    config: Mapping[str, Any],
    progress_callback: ProgressCallback | None,
    *,
    max_positions: int | None = None,
    split_token: str = ROOT_SPLIT_TOKEN,
    frame_minutes: Mapping[int, Mapping[int, float]] | None = None,
    reporters: tuple[str, ...] = (),
) -> tuple[pd.DataFrame, list[int]]:
    """Gather both channels' per-track forests across positions, for one split,
    and the positions that could not be read (the run fails on one).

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
            _lineage_selection_job,
            cm_map=cm_map,
            channels=channels,
            pixel_size_um=pixel_size_um,
            dt_h=dt_h,
            crop_dims=crop_dims,
            boundary_margin_um=boundary_margin_um,
            analysis_end_frame=analysis_end_frame,
            split_token=split_token,
            frame_minutes=frame_minutes,
            reporters=reporters,
            labels=chamber_labels(config),
        ),
        config=config,
        ram_per_job_bytes=_LINEAGE_SELECTION_RAM_PER_JOB_BYTES,
        on_result=lambda job, _res: _emit(
            progress_callback,
            f"Built lineage forest: {display_position_number(config, job[0])}",
        ),
        progress_callback=progress_callback,
        dashboard_title=f"lineage_selection · {split_token}",
    )
    for job, exc in failures:
        logger.warning(
            "Lineage-selection read failed for %s: %s",
            display_position_number(config, job[0]),
            exc,
        )

    frames = [r for r in results if isinstance(r, pd.DataFrame) and not r.empty]
    forest = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    return forest, sorted({int(job[0]) for job, _exc in failures})


# ---------------------------------------------------------------------------
# Selection statistics (main thread)
# ---------------------------------------------------------------------------


def _weighted_hist(
    values: np.ndarray, weights: np.ndarray, edges: np.ndarray
) -> np.ndarray:
    """Normalised weighted histogram (sums to 1; all-zero weights → empty)."""
    finite = np.isfinite(values) & np.isfinite(weights)
    if not finite.any():
        return np.zeros(edges.size - 1, dtype=float)
    counts, _ = np.histogram(values[finite], bins=edges, weights=weights[finite])
    total = counts.sum()
    if total <= 0:
        return np.zeros(edges.size - 1, dtype=float)
    return counts / total


def _fitness_h(p_retro: float, p_chrono: float) -> float:
    """One landscape bin's ``h(s) = ln(p_retro / p_chrono)``, NaN unless both are > 0.

    A bin empty in either distribution has no measured log-ratio: smoothing it
    with ``_PROB_EPS`` (as the KL divergence does) wrote ``ln(1e-9 / p_chrono)``,
    about -16 to -21, or its mirror, or 0, which the figure drew as data. NaN survives the CSV (an empty cell) and breaks the line.

    Args:
        p_retro: The bin's retrospective probability.
        p_chrono: The bin's chronological probability.
    """
    if p_retro > 0.0 and p_chrono > 0.0:
        return math.log(p_retro / p_chrono)
    return math.nan


def _kl_divergence(p: np.ndarray, q: np.ndarray) -> float:
    """D_KL(p ‖ q) with a small smoothing floor on both distributions."""
    p = p + _PROB_EPS
    q = q + _PROB_EPS
    p = p / p.sum()
    q = q / q.sum()
    return float(np.sum(p * np.log(p / q)))


def _position_selection(
    track_df: pd.DataFrame, phenotype_col: str, edges: np.ndarray
) -> dict[str, float] | None:
    """S_KL, Δ⟨s⟩ and the two distributions for one (position, channel, phenotype).

    Weights are normalised within the position (decision 3A) so the colony
    contributes equally regardless of size. Returns None if the phenotype/weights
    are degenerate.
    """
    s = pd.to_numeric(track_df[phenotype_col], errors="coerce").to_numpy(dtype=float)
    retro = pd.to_numeric(track_df["retro_weight"], errors="coerce").to_numpy(
        dtype=float
    )
    chrono = pd.to_numeric(track_df["chrono_weight"], errors="coerce").to_numpy(
        dtype=float
    )
    finite = np.isfinite(s) & np.isfinite(retro) & np.isfinite(chrono)
    if finite.sum() < 2 or retro[finite].sum() <= 0 or chrono[finite].sum() <= 0:
        return None
    s, retro, chrono = s[finite], retro[finite], chrono[finite]
    retro_n = retro / retro.sum()
    chrono_n = chrono / chrono.sum()
    p_retro = _weighted_hist(s, retro_n, edges)
    p_chrono = _weighted_hist(s, chrono_n, edges)
    if p_retro.sum() <= 0 or p_chrono.sum() <= 0:
        return None
    return {
        "selection_strength_kl": _kl_divergence(p_retro, p_chrono),
        "selection_differential": float(np.sum(s * retro_n) - np.sum(s * chrono_n)),
        "mean_retro": float(np.sum(s * retro_n)),
        "mean_chrono": float(np.sum(s * chrono_n)),
    }


def _mean_ci95(values: list[float]) -> tuple[float, float]:
    """Mean and 95% CI half-width of a list of per-position scalars: the
    Student-t quantile with n - 1 df × SEM over the finite values (12.71 × SEM
    at two colonies), NaN at fewer than two."""
    arr = np.asarray([v for v in values if math.isfinite(v)], dtype=float)
    if arr.size == 0:
        return math.nan, math.nan
    mean = float(arr.mean())
    if arr.size < 2:
        return mean, math.nan
    return mean, float(_ci95_across_positions(arr.std(ddof=1), arr.size))


def _phenotype_edges(values: np.ndarray, n_bins: int) -> np.ndarray | None:
    """Robust bin edges over the [1, 99] percentile span of pooled phenotype values."""
    finite = values[np.isfinite(values)]
    if finite.size < 2:
        return None
    lo, hi = np.percentile(finite, [1, 99])
    if not math.isfinite(lo) or not math.isfinite(hi) or hi <= lo:
        lo, hi = float(finite.min()), float(finite.max())
    if hi <= lo:
        return None
    return np.linspace(lo, hi, n_bins + 1)


# The DECLARATION of what this runner writes, canonical spelling, cleared before a
# re-run. Keep it PRECISE and widen at the point of use (`_clear_stale_outputs`):
# the audit exempts a dose family by matching `_vs_<token>.`, which a `_vs_*`
# spelling ESCAPES; the clear needs the split suffix and the legacy `_vs_cm` token.
_OUTPUT_GLOBS: tuple[str, ...] = (
    "lineage_selection_summary.csv",
    # audit-exempt: h(s) accumulates only for an APPLICABLE group, so a wholly
    # non-applicable split (FOV-filling geometry) writes no landscape at all —
    # correct, and `run()` says so in the log rather than skipping silently.
    "lineage_selection_landscape.csv",
    # back-compat: `_vs_cm` is the pre-2026-08-18 spelling, still on disk in every
    # processed experiment, so the clearer must recognise it. It is not a WRITE:
    # run() names the figure with `axis_slug(axis)`, and `_stale_patterns` widens
    # this to `_vs_*` so today's `…_vs_antibiotic_poor.png` is cleared too. The
    # audit resolves the same difference the other way — it rewrites the token to
    # the BOUND axis and demands that name — so this stays a precise declaration.
    "lineage_selection_strength_vs_cm.png",  # back-compat: [pre-2026-08-18 spelling] superseded spelling
    "lineage_selection_differential_vs_cm.png",  # back-compat: superseded spelling
    # audit-exempt: drawn from the landscape, so absent exactly when it is —
    # see the marker above. (The marker goes on EVERY line: the maintainers'
    # output-tree audit reads it per LINE.)
    "lineage_fitness_landscape_*.png",
    "lineage_selection_distributions_*.png",  # audit-exempt: as above
)


def _non_applicable_positions(group: pd.DataFrame) -> set[Any]:
    """Positions in ``group`` whose colony geometry makes NKW selection N/A.

    ``window_mode`` is stamped once per (position, channel) forest in
    ``_analyse_channel_csv``, so applicability is a per-COLONY property and is
    read back that way. A frame without the column is legacy/synthetic input and
    every colony counts as usable.
    """
    if "window_mode" not in group.columns or "position" not in group.columns:
        return set()
    return {
        pos
        for pos, vals in group.groupby("position")["window_mode"]
        if vals.dropna().astype(str).isin(list(_NA_REASON_BY_MODE)).any()
    }


def _na_reason(group: pd.DataFrame, excluded: set[Any]) -> str:
    """Why a group with no usable colony is N/A: FOV-filling wins over unchecked."""
    modes = set(
        group.loc[group["position"].isin(excluded), "window_mode"].dropna().astype(str)
    )
    if "full_fallback" in modes or not modes:
        return _NA_REASON_BY_MODE["full_fallback"]
    return _NA_REASON_BY_MODE["unchecked"]


def _division_status(
    forest: pd.DataFrame, sparse_pairs: frozenset[tuple[int, str]] = frozenset()
) -> pd.DataFrame:
    """One split's division verdict per (channel, level), by single_cell's rule.

    Pools each colony's linked-division counts (`_forest_division_counts`) over
    the colonies the replicate gate keeps (sparse, coupled and declared out, as
    in single_cell_analysis's pooled division table; the geometry gate does not
    apply, the keep fraction being a property of the tracking, not of the
    window) and judges every level of a channel together through
    `division_refusal`, so a reference level is judged whatever its own
    selection estimate does. Empty when the forest carries no counts.
    """
    cols = ["n_divisions", *DIVISION_COUNT_COLUMNS]
    if forest.empty or not set(cols) <= set(forest.columns):
        return pd.DataFrame()
    df = forest.dropna(subset=["level"])
    per_colony = (
        df.groupby(["channel", "level", "position"], sort=False)[cols]
        .first()
        .reset_index()
    )
    kept = [
        (int(pos), str(ch)) not in sparse_pairs
        for pos, ch in zip(per_colony["position"], per_colony["channel"], strict=True)
    ]
    per_colony = per_colony[kept]
    if per_colony.empty:
        return pd.DataFrame()
    pooled = (
        per_colony.groupby(["channel", "level"])[cols]
        .sum(min_count=1)
        .reset_index()
        .sort_values(["channel", "level"])
        .reset_index(drop=True)
    )
    pooled["division_keep_fraction"] = pooled_keep_fraction(pooled)
    return division_refusal(pooled)


def _analyse_groups(
    forest: pd.DataFrame,
    channels: tuple[str, ...],
    *,
    n_bins: int,
    min_tracks: int,
    min_positions: int,
    intensity_phenotype: bool = False,
    sparse_pairs: frozenset[tuple[int, str]] = frozenset(),
    phenotypes: Sequence[tuple[str, str]] | None = None,
    reporter_excluded: Mapping[int, str] | None = None,
    axis: GroupAxis | None = None,
    division_status: pd.DataFrame | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Selection statistics per (channel, level, phenotype): ``(summary, landscape)``.

    Scalars are the mean ± 95% CI over colonies. The fitness landscape pools
    distributions normalised per position. ``intensity_phenotype`` adds the brightness
    phenotype when ``phenotypes`` is not given. ``axis`` only names levels in the log
    (`level_text`).

    Colonies leave in this order, each counted once in its ``n_positions_excluded_*``
    column:

    * ``sparse``, ``coupled`` or ``declared``: the replicate gate, ``sparse_pairs``. A level with no colony left is skipped.
    * ``geometry``: the colony is not applicable (``_non_applicable_positions``).
    * ``reporter``: in ``reporter_excluded``, for the expression phenotypes only.
    * ``divisions``: the level is ``refused`` in ``division_status``. Without
      that table the column is absent.

    A level that is refused, or has no applicable colony, keeps its row with NaN scalars
    and no landscape. The counts, ``no_weights`` included, must add up to
    ``n_positions_requested``.
    """
    # ``phenotypes`` (from ``_phenotypes(config)``) wins; without it the legacy
    # growth-plus-optional-intensity pair, so a caller that never passed it is
    # unchanged.
    active_phenotypes = (
        list(phenotypes)
        if phenotypes is not None
        else [
            (col, lbl)
            for col, lbl in _PHENOTYPES
            if col != "intensity" or intensity_phenotype
        ]
    )
    summary_rows: list[dict[str, Any]] = []
    landscape_rows: list[dict[str, Any]] = []
    judged = division_status is not None
    verdict_by_group: dict[tuple[str, Any], dict[str, Any]] = (
        {(str(r["channel"]), r["level"]): r for r in division_status.to_dict("records")}
        if division_status is not None and not division_status.empty
        else {}
    )
    df = forest.dropna(subset=["level"])
    cms = sorted(df["level"].dropna().unique())
    for ch in channels:
        ch_df = df[df["channel"] == ch]
        if ch_df.empty:
            continue
        for cm in cms:
            group = ch_df[ch_df["level"] == cm]
            n_positions_requested = int(group["position"].nunique())
            # The sparse-channel gate, before applicability: a
            # chamber holding a handful of this strain's cells is not a replicate
            # of the level, whatever its geometry.
            gated_positions = {
                pos
                for pos in group["position"].dropna().unique()
                if (int(pos), str(ch)) in sparse_pairs
            }
            # A declared position rides the same pairs as the whole
            # chamber; counted apart, so the reason stays legible.
            declared_positions = {
                pos
                for pos in gated_positions
                if (int(pos), ANY_CHANNEL) in sparse_pairs
            }
            # A colony out ONLY because its partner is below the gate (the coupled
            # gate) is not sparse: its own count may be above the
            # threshold. Counted apart, after the declared ones, so
            # the counts reconcile whatever the two sets share.
            coupled_pairs = coupled_pairs_of(sparse_pairs)
            coupled_positions = {
                pos
                for pos in gated_positions - declared_positions
                if (int(pos), str(ch)) in coupled_pairs
            }
            sparse_positions = gated_positions - declared_positions - coupled_positions
            if gated_positions:
                group = group[~group["position"].isin(gated_positions)]
                if group.empty:
                    logger.info(
                        "lineage_selection: %s %s skipped — every colony is "
                        "sparse (below growth_analysis.min_cells_per_frame), "
                        "coupled out by its partner, or declared excluded",
                        ch,
                        level_text(cm, axis),
                    )
                    continue
            if len(group) < min_tracks:
                continue
            # NKW selection applies or not per colony, and this gate must run before the
            # estimate. Never decide it from the group's track rows: the colony with the
            # most tracks would then decide for its neighbours. A
            # `full_fallback` colony is not a measurement.
            excluded_positions = _non_applicable_positions(group)
            usable = (
                group[~group["position"].isin(excluded_positions)]
                if excluded_positions
                else group
            )
            group_applicable = not usable.empty
            # When no colony is usable the group is still REPORTED — as N/A, with
            # every scalar NaN — so the absence is a statement rather than a
            # missing row. The descriptive counts then describe what was read.
            est = usable if group_applicable else group
            if excluded_positions:
                logger.info(
                    "lineage_selection: %s %s — %d of %d colony/ies excluded "
                    "(FOV-filling or boundary not tested); %s",
                    ch,
                    level_text(cm, axis),
                    len(excluded_positions),
                    n_positions_requested,
                    "estimating from the rest"
                    if group_applicable
                    else "no usable colony, reporting N/A",
                )
            group_est = est
            verdict = verdict_by_group.get((str(ch), cm), {})
            refused = verdict.get("division_metrics_status") == "refused"
            for pheno_col, _label in active_phenotypes:
                # A reporter-only exclusion takes a usable colony out of
                # the expression phenotypes and nothing else; counted apart, after
                # the gate and the geometry, so it is counted once. A non-applicable
                # group's N/A row is left as it is: it pools nothing.
                est = group_est
                reporter_positions: set[Any] = set()
                if reporter_excluded and group_applicable and _is_expression(pheno_col):
                    reporter_positions = {
                        pos
                        for pos in est["position"].dropna().unique()
                        if int(pos) in reporter_excluded
                    }
                    if reporter_positions:
                        est = est[~est["position"].isin(reporter_positions)]
                        if est.empty:
                            logger.info(
                                "lineage_selection: %s %s %s skipped — every usable "
                                "colony's reporter readout is declared out "
                                "(acquisition.reporter_excluded_positions)",
                                ch,
                                level_text(cm, axis),
                                pheno_col,
                            )
                            continue
                n_leaves = int(est["is_leaf"].sum())  # surviving leaves at T*
                if pheno_col not in est.columns:
                    continue
                edges = _phenotype_edges(
                    pd.to_numeric(est[pheno_col], errors="coerce").to_numpy(
                        dtype=float
                    ),
                    n_bins,
                )
                if edges is None:
                    continue
                per_pos: list[dict[str, float]] = []
                pooled_retro = np.zeros(n_bins, dtype=float)
                pooled_chrono = np.zeros(n_bins, dtype=float)
                pooled_positions = 0
                for _pos, pos_df in est.groupby("position"):
                    stats = _position_selection(pos_df, pheno_col, edges)
                    if stats is None:
                        continue
                    per_pos.append(stats)
                    # Per-position-normalised pooled distributions for the landscape.
                    s = pd.to_numeric(pos_df[pheno_col], errors="coerce").to_numpy(
                        dtype=float
                    )
                    retro = pd.to_numeric(
                        pos_df["retro_weight"], errors="coerce"
                    ).to_numpy(dtype=float)
                    chrono = pd.to_numeric(
                        pos_df["chrono_weight"], errors="coerce"
                    ).to_numpy(dtype=float)
                    fin = np.isfinite(s) & np.isfinite(retro) & np.isfinite(chrono)
                    if fin.sum() < 2 or retro[fin].sum() <= 0 or chrono[fin].sum() <= 0:
                        continue
                    pooled_retro += _weighted_hist(
                        s[fin], retro[fin] / retro[fin].sum(), edges
                    )
                    pooled_chrono += _weighted_hist(
                        s[fin], chrono[fin] / chrono[fin].sum(), edges
                    )
                    pooled_positions += 1
                # The minimum-position guard counts the colonies that actually
                # contributed, not the ones that were asked for. It cannot gate the
                # N/A record away, nor a division refusal's: those rows exist to
                # state the refusal.
                if group_applicable and not refused and len(per_pos) < min_positions:
                    logger.info(
                        "lineage_selection: %s %s %s skipped "
                        "(%d positions with usable weights < %d)",
                        ch,
                        level_text(cm, axis),
                        pheno_col,
                        len(per_pos),
                        min_positions,
                    )
                    continue

                def _median(col: str, est: pd.DataFrame = est) -> float:
                    """Median of an optional diagnostic column (NaN when absent)."""
                    if col not in est.columns:
                        return math.nan
                    return float(pd.to_numeric(est[col], errors="coerce").median())

                def _mode_str(col: str, est: pd.DataFrame = est) -> str:
                    """Most common value of an optional string column ("" absent)."""
                    if col not in est.columns:
                        return ""
                    vc = est[col].dropna().value_counts()
                    return str(vc.index[0]) if not vc.empty else ""

                # NKW selection assumes an isolated colony with an interior period. A
                # FOV-filling chamber falls back to the full window, where "absent at
                # T*" cannot be told from emigration — S_KL / Δ⟨s⟩ are censoring
                # artefacts, so flag non-applicable and NaN them (non-measurement
                # principle). ⟨s⟩_retro/⟨s⟩_chrono are NaN'd with them: they come from
                # the same refused colonies, and a mean of refused values is exactly
                # the status record that outlives its subject ([INV-21]).
                applicable = group_applicable
                na_reason = "" if applicable else _na_reason(group, excluded_positions)
                # The colonies with usable weights, before the division refusal,
                # so the counts reconcile whichever way a refused level goes.
                n_weighted = len(per_pos) if applicable else 0
                if applicable and refused:
                    # Refused like a non-applicable group: a lineage
                    # statistic needs every link to be real, and here validation
                    # rejects far more of the recorded divisions than at the
                    # reference, so S_KL / Δ⟨s⟩ would rest on artefact links.
                    kl_mean = kl_ci = diff_mean = diff_ci = math.nan
                    retro_mean = chrono_mean = math.nan
                    n_contributing = 0
                    logger.info(
                        "lineage_selection: %s %s %s: too many divisions failed validation (%s); "
                        "scalars set NaN.",
                        ch,
                        level_text(cm, axis),
                        pheno_col,
                        verdict.get("division_status_reason"),
                    )
                elif applicable:
                    kl_mean, kl_ci = _mean_ci95(
                        [p["selection_strength_kl"] for p in per_pos]
                    )
                    diff_mean, diff_ci = _mean_ci95(
                        [p["selection_differential"] for p in per_pos]
                    )
                    retro_mean = float(np.mean([p["mean_retro"] for p in per_pos]))
                    chrono_mean = float(np.mean([p["mean_chrono"] for p in per_pos]))
                    n_contributing = len(per_pos)
                else:
                    kl_mean = kl_ci = diff_mean = diff_ci = math.nan
                    retro_mean = chrono_mean = math.nan
                    n_contributing = 0
                    logger.info(
                        "lineage_selection: %s %s %s — selection not applicable "
                        "(%s); scalars set NaN.",
                        ch,
                        level_text(cm, axis),
                        pheno_col,
                        na_reason,
                    )

                summary_rows.append(
                    {
                        "channel": ch,
                        "phenotype": pheno_col,
                        "level": cm,
                        # The eight position counts reconcile: requested = contributing
                        # + excluded_geometry + no_weights + excluded_sparse
                        # + excluded_coupled + excluded_declared + excluded_reporter.
                        "n_positions": n_contributing,
                        "n_positions_requested": n_positions_requested,
                        "n_positions_excluded_geometry": len(excluded_positions),
                        "n_positions_excluded_no_weights": (
                            n_positions_requested
                            - len(excluded_positions)
                            - len(gated_positions)
                            - len(reporter_positions)
                            - n_weighted
                        ),
                        "n_positions_excluded_sparse": len(sparse_positions),
                        "n_positions_excluded_coupled": len(coupled_positions),
                        "n_positions_excluded_declared": len(declared_positions),
                        "n_positions_excluded_reporter": len(reporter_positions),
                        # The ninth count, only where the divisions were judged:
                        # colonies of a level refused for its division links.
                        **(
                            {
                                "n_positions_excluded_divisions": n_weighted
                                if refused
                                else 0
                            }
                            if judged
                            else {}
                        ),
                        "n_tracks": int(len(est)),
                        "n_leaves": n_leaves,
                        "n_founders": int(_median("n_founders"))
                        if "n_founders" in est.columns
                        else 0,
                        "selection_strength_kl": kl_mean,
                        "selection_strength_kl_ci95": kl_ci,
                        "selection_differential": diff_mean,
                        "selection_differential_ci95": diff_ci,
                        "mean_retro": retro_mean,
                        "mean_chrono": chrono_mean,
                        "population_growth_rate": _median("population_growth_rate"),
                        "analysis_end_frame": _median("analysis_end_frame"),
                        "n_frames_used": _median("n_frames_used"),
                        "window_fraction": _median("window_fraction"),
                        "window_mode": _mode_str("window_mode"),
                        "applicable": applicable,
                        "na_reason": na_reason,
                        # Only an expression phenotype's row carries the column, so a
                        # table without one (the mode off) keeps its columns exactly.
                        **(
                            {"bleed_through_correction": "none"}
                            if _is_expression(pheno_col)
                            else {}
                        ),
                        **(
                            {
                                col: verdict.get(
                                    col,
                                    math.nan
                                    if col
                                    in (
                                        "n_divisions",
                                        "n_divisions_checked",
                                        "n_divisions_validated",
                                        "division_keep_fraction",
                                        "reference_keep_fraction",
                                    )
                                    else None,
                                )
                                for col in _DIVISION_SUMMARY_COLUMNS
                            }
                            if judged
                            else {}
                        ),
                    }
                )
                if applicable and not refused and pooled_positions > 0:
                    pr = pooled_retro / pooled_positions
                    pc = pooled_chrono / pooled_positions
                    centres = 0.5 * (edges[:-1] + edges[1:])
                    for b in range(n_bins):
                        landscape_rows.append(
                            {
                                "channel": ch,
                                "phenotype": pheno_col,
                                "level": cm,
                                "phenotype_bin": float(centres[b]),
                                "p_chrono": float(pc[b]),
                                "p_retro": float(pr[b]),
                                "fitness_h": _fitness_h(float(pr[b]), float(pc[b])),
                            }
                        )
    summary = pd.DataFrame(summary_rows)
    if not summary.empty:
        summary = summary.sort_values(["channel", "phenotype", "level"]).reset_index(
            drop=True
        )
    landscape = pd.DataFrame(landscape_rows)
    return summary, landscape


# ---------------------------------------------------------------------------
# Plotting (main thread — [INV-12]; workers return frames only)
# ---------------------------------------------------------------------------


def _plot_scalar_vs_cm(
    axis: GroupAxis | None,
    summary: pd.DataFrame,
    value_col: str,
    ci_col: str,
    *,
    ylabel: str,
    title: str,
    fname: str,
    out: Path,
    color_map: dict[str, str],
    zero_line: bool = False,
    suffix: str = "",
    phenotypes: Sequence[tuple[str, str]] = _PHENOTYPES,
) -> list[str]:
    """One panel per phenotype: a scalar (± 95% CI) vs Cm, both channels.

    When every group is non-applicable (FOV-filling geometry → all scalars NaN),
    or refused for its division links, a placeholder figure carrying
    that explanation is written instead of nothing, so the verifiable-core output
    path stays stable ([INV-11]) and the absence is an explicit statement rather
    than a missing file.

    ``fname`` arrives undecorated and is suffixed here, once — both the
    placeholder and the real figure write it, and decorating at each write is how
    one of the two ends up bare.
    """
    if value_col not in summary.columns:
        return []
    fname = apply_suffix_to_path(Path(fname), suffix).name
    df = summary.dropna(subset=[value_col])
    phenos = [p for p, _ in phenotypes if p in set(df["phenotype"])]
    if df.empty or not phenos:
        applicable = (
            summary["applicable"].astype(bool)
            if "applicable" in summary.columns
            else pd.Series(True, index=summary.index)
        )
        refused = (
            summary["division_metrics_status"].eq("refused")
            if "division_metrics_status" in summary.columns
            else pd.Series(False, index=summary.index)
        )
        geometry_na = not summary.empty and not (applicable & ~refused).any()
        if not geometry_na:
            return []
        unchecked_only = "na_reason" in summary.columns and set(
            summary.loc[~applicable, "na_reason"].dropna().astype(str)
        ) == {_NA_REASON_BY_MODE["unchecked"]}
        # What was refused, in a line each; why the method does not apply is the
        # wiki's How to interpret.
        whys: list[str] = []
        if (~applicable).any():
            whys.append(
                "Boundary not tested: no crop rectangle, or boundary_margin_um ≤ 0."
                if unchecked_only
                else "Cells fill the field of view: a lineage leaving\n"
                "cannot be told from one dying."
            )
        if (applicable & refused).any():
            whys.append("Division links refused.")
        why = "\n".join(whys)
        columns = ", ".join(
            name
            for name, present in (
                ("applicable=False, na_reason", bool((~applicable).any())),
                (
                    "division_metrics_status, division_status_reason",
                    bool((applicable & refused).any()),
                ),
            )
            if present
        )
        fig, ax = plt.subplots(figsize=(7, 5))
        ax.axis("off")
        ax.text(
            0.5,
            0.5,
            "Not applicable for this experiment\n\n"
            + why
            + f"\nSee lineage_selection_summary.csv ({columns}).",
            ha="center",
            va="center",
            fontsize=10,
            wrap=True,
        )
        ax.set_title(_fit_title(ax, title), fontsize=13)
        fig.tight_layout()
        _save_figure_atomic(
            fig,
            out / fname,
            dpi=PLOT_DPI,
            uninformative=(
                "not applicable: FOV-filling geometry (applicable=False)"
                if not (applicable & refused).any()
                else f"not applicable: no group drawn ({columns})"
            ),
        )
        plt.close(fig)
        return [fname]
    fig, axes = plt.subplots(
        1, len(phenos), figsize=(6.5 * len(phenos), 5), squeeze=False
    )
    for ax, pheno in zip(axes[0], phenos, strict=True):
        sub_p = df[df["phenotype"] == pheno]
        if zero_line:
            ax.axhline(0.0, color="#bbbbbb", linewidth=0.6)
        for ch in sorted(sub_p["channel"].astype(str).unique()):
            sub = sub_p[sub_p["channel"].astype(str) == ch].sort_values("level")
            cms = sub["level"].to_numpy(dtype=float)
            vals = sub[value_col].to_numpy(dtype=float)
            ci = pd.to_numeric(sub[ci_col], errors="coerce").to_numpy(dtype=float)
            ci = np.where(np.isfinite(ci), ci, 0.0)
            ax.errorbar(
                cms,
                vals,
                yerr=ci,
                fmt="o-",
                capsize=3,
                label=channel_legend(color_map, ch),
                color=channel_colour(color_map, ch),
            )
        _apply_plot_style(
            ax, xlabel=axis_label(axis), ylabel=ylabel, title=f"{title} — {pheno}"
        )
        ax.legend(fontsize=9)
    fig.tight_layout()
    # The note joins the stamped foot caption, never a text of its own over it.
    with active_footnote(
        wrap_footnote(fig, BLEED_THROUGH_NOTE)
        if any(_is_expression(p) for p in phenos)
        else None
    ):
        _save_figure_atomic(fig, out / fname, dpi=PLOT_DPI)
    plt.close(fig)
    return [fname]


def _plot_fitness_landscape(
    landscape: pd.DataFrame,
    out: Path,
    suffix: str = "",
    palette: Mapping[str, str] | None = None,
    phenotypes: Sequence[tuple[str, str]] = _PHENOTYPES,
    axis: GroupAxis | None = None,
) -> list[str]:
    """Per (channel, phenotype): fitness h(s) vs phenotype, one line per level,
    each named by `axis` (`level_text`)."""
    if landscape.empty:
        return []
    written: list[str] = []
    for ch in sorted(landscape["channel"].astype(str).unique()):
        for pheno, _label in phenotypes:
            sub = landscape[
                (landscape["channel"].astype(str) == ch)
                & (landscape["phenotype"] == pheno)
            ]
            if sub.empty:
                continue
            doses = sorted(sub["level"].unique())
            # Colour by RANK through the one door (valid on any grouping axis).
            colours = level_colours(doses)
            fig, ax = plt.subplots(figsize=(7, 5))
            ax.axhline(0.0, color="#bbbbbb", linewidth=0.6)
            for cm in doses:
                d = sub[sub["level"] == cm].sort_values("phenotype_bin")
                ax.plot(
                    d["phenotype_bin"].to_numpy(dtype=float),
                    d["fitness_h"].to_numpy(dtype=float),
                    "o-",
                    markersize=3,
                    color=colours[cm],
                    label=level_text(cm, axis),
                )
            label = next((lbl for p, lbl in phenotypes if p == pheno), pheno)
            _apply_plot_style(
                ax,
                xlabel=label,
                ylabel="Fitness landscape  h(s) = ln(p_retro / p_chrono)",
                title=f"{channel_legend(palette, ch)} selection on {pheno}",
            )
            ax.legend(fontsize=8)
            fig.tight_layout()
            fname = f"lineage_fitness_landscape_{ch}_{pheno}{suffix}.png"
            with active_footnote(
                wrap_footnote(fig, BLEED_THROUGH_NOTE)
                if _is_expression(pheno)
                else None
            ):
                _save_figure_atomic(fig, out / fname, dpi=PLOT_DPI)
            plt.close(fig)
            written.append(fname)
    return written


def _plot_distributions(
    landscape: pd.DataFrame,
    out: Path,
    suffix: str = "",
    palette: Mapping[str, str] | None = None,
    phenotypes: Sequence[tuple[str, str]] = _PHENOTYPES,
    axis: GroupAxis | None = None,
) -> list[str]:
    """Per (channel, phenotype): chronological (dashed) vs retrospective (solid)
    phenotype distributions, one colour per level, each named by `axis`
    (`level_text`)."""
    if landscape.empty:
        return []
    written: list[str] = []
    for ch in sorted(landscape["channel"].astype(str).unique()):
        for pheno, _label in phenotypes:
            sub = landscape[
                (landscape["channel"].astype(str) == ch)
                & (landscape["phenotype"] == pheno)
            ]
            if sub.empty:
                continue
            doses = sorted(sub["level"].unique())
            colours = level_colours(doses)  # by rank — see _plot_fitness_landscape
            fig, ax = plt.subplots(figsize=(7, 5))
            for cm in doses:
                d = sub[sub["level"] == cm].sort_values("phenotype_bin")
                colour = colours[cm]
                x = d["phenotype_bin"].to_numpy(dtype=float)
                ax.plot(
                    x,
                    d["p_retro"].to_numpy(dtype=float),
                    "-",
                    color=colour,
                    label=f"{level_text(cm, axis)} (retro)",
                )
                ax.plot(
                    x,
                    d["p_chrono"].to_numpy(dtype=float),
                    "--",
                    color=colour,
                    alpha=0.7,
                )
            label = next((lbl for p, lbl in phenotypes if p == pheno), pheno)
            _apply_plot_style(
                ax,
                xlabel=label,
                ylabel="Probability",
                title=f"{channel_legend(palette, ch)} {pheno}: retrospective (—) vs chronological (--)",
            )
            ax.legend(fontsize=7)
            fig.tight_layout()
            fname = f"lineage_selection_distributions_{ch}_{pheno}{suffix}.png"
            with active_footnote(
                wrap_footnote(fig, BLEED_THROUGH_NOTE)
                if _is_expression(pheno)
                else None
            ):
                _save_figure_atomic(fig, out / fname, dpi=PLOT_DPI)
            plt.close(fig)
            written.append(fname)
    return written


# ---------------------------------------------------------------------------
# Cm map
# ---------------------------------------------------------------------------


def _measurement_params(
    config: Mapping[str, Any], *, quiet: bool = False
) -> dict[str, Any]:
    """Every config setting the selection analysis reads, resolved — what
    ``run()`` uses and what each split's ``_job.json`` records, so ``verify_*``
    checks the values that ran. ``quiet`` is the verifier's:
    the run printed the gate's notes on the declared exclusions, so the check does
    not repeat them."""
    ls_cfg = _section(config, "lineage_selection")
    _nb = ls_cfg.get("n_phenotype_bins")
    _mt = ls_cfg.get("min_tracks_per_group")
    _bm = ls_cfg.get("boundary_margin_um")
    _aef = ls_cfg.get("analysis_end_frame")
    params: dict[str, Any] = {
        "n_phenotype_bins": max(
            3, int(_nb if _nb is not None else _DEFAULTS["n_phenotype_bins"])
        ),
        "min_tracks_per_group": max(
            1, int(_mt if _mt is not None else _DEFAULTS["min_tracks_per_group"])
        ),
        "boundary_margin_um": float(
            _bm if _bm is not None else _DEFAULTS["boundary_margin_um"]
        ),
        "analysis_end_frame": int(_aef) if _aef is not None else None,
        # A quoted "false" raises, naming the key, where `bool()` read it as on;
        # the record keeps a plain bool under the same key.
        "intensity_phenotype": config_switch(
            config,
            "lineage_selection.intensity_phenotype",
            default=bool(_DEFAULTS["intensity_phenotype"]),
        ),
        "time_between_images_h": _resolve_dt_h(config),
        "pixel_size_um": float(_resolve_pixel_size_um(config)),
        **replicate_gate_record(replicate_gate(config, quiet=quiet)),
        # Not a setting: the outputs' definition, so a record from before it
        # changed reads stale (see `_OUTPUT_DEFINITION`).
        "output_definition": _OUTPUT_DEFINITION,
        # The positions read, only when positions.selected leaves a tracked one
        # out: a record from another selection reads stale, and an
        # all-positions selection moves no existing record.
        **position_selection_record(config),
    }
    # Recorded ONLY when the mode is on, so turning it on is what moves an
    # off-mode params_sha256. In that mode the reporters are the
    # phenotype whatever `intensity_phenotype` says.
    reporters = reporter_channels(config)
    # Read (and refused when unreadable) whatever the mode; recorded only when
    # there are reporters AND an entry, so no existing record moves.
    reporter_out = reporter_exclusion_details(reporter_exclusions(config))
    if reporters:
        params["reporter_channels"] = reporters
        if reporter_out:
            params["reporter_excluded"] = reporter_out
    return params


def _resolve_dt_h(config: Mapping[str, Any]) -> float:
    """Minutes-between-frames → hours, preferring lineage_selection then growth_analysis.

    A value of either that is not a number above zero is refused, naming its key:
    text was read as the default, and zero as a microsecond-long frame."""
    own = declared_interval_min(config, "lineage_selection")
    return (frame_interval_min(config) if own is None else own) / 60.0


def _crop_dims(
    config: Mapping[str, Any], pos_entries: list[tuple[int, Path]]
) -> dict[str, tuple[int, int]]:
    """Cropped (width, height) per position name, for the boundary-window detection."""
    dims: dict[str, tuple[int, int]] = {}
    for _num, pos_dir in pos_entries:
        roi = _crop_roi_from_config(config, pos_dir.name)
        if roi is not None:
            _x, _y, w, h = roi
            if w > 0 and h > 0:
                dims[pos_dir.name] = (w, h)
    return dims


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
        for pos_dir in pos_dirs
        for token in split_order
        for ch in channels
        if (lin := split_lineage(pos_dir, ch, token, unfinished=True)) is not None
    ]
    return skipped_cell_props_refusal(
        lin.updated_csv  # the refusal reads lineage's own table beside it first
        for lin in handles
    ) or stale_cut_refusal(config, handles)


def _division_status_rows(
    status: pd.DataFrame, axis: GroupAxis | None
) -> list[dict[str, Any]]:
    """Every (channel, level)'s division verdict and its reason, as the details
    and the split's record hold them."""
    rows: list[dict[str, Any]] = []
    for r in status.to_dict("records"):
        keep = r["division_keep_fraction"]
        rows.append(
            {
                "channel": str(r["channel"]),
                "level": level_text(r["level"], axis),
                "n_divisions_checked": int(r["n_divisions_checked"])
                if pd.notna(r["n_divisions_checked"])
                else None,
                "division_keep_fraction": float(keep) if pd.notna(keep) else None,
                "division_metrics_status": r["division_metrics_status"],
                "division_status_reason": r["division_status_reason"],
            }
        )
    return rows


def _report_division_status(
    rows: Sequence[Mapping[str, Any]],
    split: str,
    verdicts: dict[str, list[dict[str, Any]]],
    refused: dict[str, list[str]],
    unvalidated: dict[str, list[str]],
) -> None:
    """Record one split's division verdicts for the details, and log the refusals.

    ``rows`` are `_division_status_rows`, of this run or, for a kept split, of its
    record. Fills ``verdicts[split]`` with them, and ``refused`` /
    ``unvalidated`` with the levels named as ``<channel> <level>``. A
    split without counts records nothing.
    """
    if not rows:
        return
    for r in rows:
        name = f"{r['channel']} {r['level']}"
        if r["division_metrics_status"] == "refused":
            refused.setdefault(split, []).append(name)
            logger.warning(
                "Lineage selection: %s refused, %s",
                _in_split(split, name),
                r["division_status_reason"],
            )
        elif r["division_metrics_status"] == "unvalidated":
            unvalidated.setdefault(split, []).append(name)
    verdicts[split] = [dict(r) for r in rows]


def _in_split(split: str, name: str) -> str:
    """``name`` as the stage message says it: after its split, or alone for an
    unsplit run, whose verdicts the details key under ``"root"``."""
    return name if split == "root" else f"{split} {name}"


def _division_refused_entries(
    summary: pd.DataFrame, axis: GroupAxis | None
) -> list[tuple[str, None, list[str]]]:
    """The levels refused as one entry of a split's figures' left-out
    line (`active_footnote`'s ``left_out``), ``[]`` for none.

    Only a level the refusal kept off the figures: one already not applicable
    for its geometry is missing from them for that reason, and is named by the
    summary and the details, not here. Why each was refused is the summary's
    ``division_status_reason`` and the wiki's.
    """
    if "division_metrics_status" not in summary.columns or summary.empty:
        return []
    shown = summary[
        summary["applicable"].astype(bool)
        & summary["division_metrics_status"].eq("refused")
    ]
    names = list(
        dict.fromkeys(
            f"{ch} {level_text(lvl, axis)}"
            for ch, lvl in zip(shown["channel"], shown["level"], strict=True)
        )
    )
    return [(_REFUSED_PHRASE, None, names)] if names else []


def _split_order(
    config: Mapping[str, Any], tracking_root: Path | None
) -> tuple[list[str], list[str]]:
    """The splits a run analyses, and the stale tracking folders it leaves alone.

    One door for `run` and `verify_lineage_selection_outputs` ([INV-11]). The
    splits come from the tracking tree; while ``splits.split_ranges`` declares
    splits, a folder of an undeclared split (a renamed one) and the channel root
    (the unsplit run from before splits were added) are named as stale, not
    analysed. Raises ``ValueError`` on a split declaration two folders
    would share.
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


class _RunInputs(NamedTuple):
    """What one run analyses, resolved once for every split: for `run`, its
    preview and the verifier alike ([INV-11])."""

    entries: list[tuple[int, Path]]
    channels: tuple[str, ...]
    settings: Mapping[str, Any]
    axis: GroupAxis | None
    levels: Mapping[int, Any]
    palette: dict[str, str]
    gate: ReplicateGate
    clock: Mapping[str, Any]
    crop_sizes: dict[str, tuple[int, int]]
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
    entries = selection.entries[: _TEST_MAX_POSITIONS if test else None]
    return _RunInputs(
        entries=entries,
        channels=tuple(growth_channels(config)),
        settings=settings,
        axis=axis,
        levels=levels,
        palette=channel_color_map(
            resolve_expt_config(config, source_dir, "lineage_selection")
        ),
        gate=gate,
        # The population growth rate is timed on each position's recorded minutes.
        clock=clock_record(source_dir, config, [pos for pos, _ in entries]),
        crop_sizes=_crop_dims(config, entries),
        # The sparse gate reads the production table, in test mode too.
        analysis_dir=source_dir / ANALYSIS_DIR_NAME,
    )


def _split_job(
    config: Mapping[str, Any],
    run_inputs: _RunInputs,
    base_out: Path,
    split_token: str,
) -> _SplitJob:
    """One split's gate verdict and the record its outputs must match: the files
    it reads, and what its positions, levels, looks, crops and gate RESOLVE to.

    The resolved values, never the files they come from: the sample sheet, the
    config and ``growth_data.csv`` describe every split, and a change to another
    split's must not redo this one.
    """
    gate, entries, channels = run_inputs.gate, run_inputs.entries, run_inputs.channels
    sparse = sparse_channel_pairs(run_inputs.analysis_dir, split_token, gate)
    handles = split_rate_tables(entries, channels, split_token)
    params = {
        **run_inputs.settings,
        CLOCK_PARAM: dict(run_inputs.clock),
        **split_view_params(
            config,
            entries=entries,
            channels=channels,
            handles=handles,
            sparse=sparse,
            gate=gate,
            axis=run_inputs.axis,
            levels=run_inputs.levels,
            # Every view here is per channel, never per cell type.
            identity=None,
            palette=run_inputs.palette,
            more_named=reporter_exclusions(config),
        ),
        # The boundary window tests every edge of the crop, its width too.
        "crop_sizes": {
            pos: list(run_inputs.crop_sizes[pos])
            for pos in sorted(run_inputs.crop_sizes)
        },
    }
    return _SplitJob(
        split_output_dir(base_out, split_token),
        [
            # The rate tables, the mask stack the division validation reads beside
            # each, and the track stack its frame numbers come from.
            *split_input_files(entries, channels, split_token, masks=True),
            *(lin.tracks_h5 for lin in handles.values()),
        ],
        params,
        sparse,
        bool(handles),
    )


def _split_decision(job: _SplitJob, *, force: bool) -> ResumeDecision:
    """May this split be skipped? The one decision `run` and `preview_resume`
    take; the verifier asks the same of the record. A split that gave no group
    leaves no record, so it is redone every time."""
    return split_record_decision(job.output_dir, job.inputs, job.params, force=force)


def run(
    config: Mapping[str, Any],
    *,
    test: bool = False,
    progress_callback: ProgressCallback | None = None,
) -> StageResult:
    """Infer phenotypic selection from the lineage trees.

    Chronological against retrospective selection. While `splits.split_ranges`
    declares splits, a lineage folder of a split it does not declare (a renamed
    split) and the unsplit root (from before splits were added) are named in the
    message and `details["stale_split_folders"]`, not analysed.

    A split whose record matches what it would be computed from now is skipped and
    its files stay untouched; `details["splits_reused"]` names it, and
    every other entry of `details` covers it as if it had run. ``--force`` and test
    mode skip nothing.

    A position whose lineage table could not be read is named per split in
    `details["failed_positions_by_split"]` and the message, its split keeps no
    record, and the run returns rc=1.

    Args:
        config: The experiment config: the source directory, the `lineage_selection`
            section, frame interval, pixel size, crop rectangles, grouping factor and
            replicate gate.
        test: Test mode (`--test`): the first `_TEST_MAX_POSITIONS` positions, with
            smaller groups allowed, under
            `Growth_rates_analysis/Verifications/whole_chamber/lineage_selection/`. The
            sparse gate reads the real `growth_data.csv`.
        progress_callback: Called with each progress message (one string) on the driver;
            `None` sends them to the log at INFO instead.
    """
    src_str = source_directory(config)
    if not src_str:
        return StageResult("lineage_selection", 1, "source_directory not set in config")
    source_dir = Path(src_str)

    # One resolution for the run and its record.
    try:
        settings = _measurement_params(config)
        dt_h = _resolve_dt_h(config)
    except ValueError as exc:  # a DeclaredExclusionError, or a setting refused
        return StageResult("lineage_selection", 1, str(exc))
    n_bins = int(settings["n_phenotype_bins"])
    min_tracks = int(settings["min_tracks_per_group"])
    boundary_margin_um = float(settings["boundary_margin_um"])
    analysis_end_frame = settings["analysis_end_frame"]
    intensity_phenotype = bool(settings["intensity_phenotype"])
    # Empty unless acquisition.fluorescence_is_expression is on.
    reporters = tuple(settings.get("reporter_channels", ()))
    phenotypes = _phenotypes(config, intensity_phenotype=intensity_phenotype)
    # Λ's window on the recorded acquisition times where the export has them;
    # a position absent from the record falls back to dt_h.
    frame_minutes = load_frame_minutes(
        _tiff_root(config, source_dir), chamber_aliases(config)
    )
    pixel_size_um = float(settings["pixel_size_um"])

    analysis_dir = source_dir / ANALYSIS_DIR_NAME
    # A genealogy is a whole-chamber object: whole chamber only.
    base_out = analysis_output_dir(
        analysis_dir, WHOLE_CHAMBER, LINEAGE_SELECTION_DIR_NAME
    )
    if test:
        base_out = analysis_output_dir(
            analysis_dir / VERIFICATIONS_DIR_NAME,
            WHOLE_CHAMBER,
            LINEAGE_SELECTION_DIR_NAME,
        )

    tracking_root = _resolve_tracking_root(source_dir)
    if tracking_root is None:
        return StageResult(
            "lineage_selection",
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
        return StageResult("lineage_selection", 1, refusal)
    pos_entries = selection.entries
    discovered = selection.numbers
    # One door for grouped AND pooled: `group_by: "none"`, or a sheet
    # whose only varying column is a blocking factor, is ONE level over every
    # position — not "Metadata.txt is missing", which is what the empty map
    # used to be reported as. The two real errors name themselves.
    try:
        axis, cm_map = group_map_or_pooled(source_dir, dict(config), discovered)
    except (GroupingUnavailable, ValueError, OSError) as exc:
        return StageResult(
            "lineage_selection", 1, f"Cannot resolve the grouping axis: {exc}"
        )
    set_active_axis(axis)  # [INV-22] figures must not name another factor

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
            "lineage_selection",
            1,
            coverage_message(coverage, axis),
        )

    min_tracks_eff = _TEST_MIN_TRACKS_PER_GROUP if test else min_tracks
    min_positions = _TEST_MIN_POSITIONS if test else _MIN_POSITIONS
    _emit(
        progress_callback,
        f"Lineage selection: pixel={pixel_size_um} µm/px, "
        f"boundary_margin={boundary_margin_um} µm, bins={n_bins}",
    )

    # Split-aware: each timelapse split into its own subfolder
    # (lineage_selection/<split>/), flat for an unsplit experiment.
    channels = growth_channels(config)
    try:
        split_order, stale_folders = _split_order(config, tracking_root)
    except ValueError as exc:
        return StageResult("lineage_selection", 1, str(exc))
    # Folders of splits the config no longer declares (a renamed split, the
    # pre-split root): named, never analysed.
    stale_note = stale_split_note(stale_folders)
    if stale_note:
        _emit(progress_callback, stale_note.strip())

    # A table written before the reporter measurement is refused here, on the
    # driver and before any output: the loader swallows a worker's exception into
    # a warning, and falling back to Phase `intensity_mean` would be the very
    # mistake this mode exists to end.
    if reporters:
        refusal = reporter_table_refusal(
            [d for _, d in pos_entries][:max_positions],
            channels,
            split_order,
            reporters,
        )
        if refusal:
            return StageResult("lineage_selection", 1, refusal)
    # The boundary window and the phenotypes read each cell's centroid and size
    # off the lineage table: one built without its cell properties is refused by
    # name, before anything is written.
    refusal = _cell_props_refusal(config, tracking_root, split_order, test=test)
    if refusal:
        return StageResult("lineage_selection", 1, refusal)

    # The replicate gate — the sparse threshold and the declared exclusions —
    # through its one resolver.
    gate = replicate_gate(config)
    declared_excluded = log_declared_exclusions(gate, "lineage_selection")
    # The reporter-only exclusion: the expression phenotypes only.
    reporter_out = reporter_exclusions(config) if reporters else {}
    reporter_excluded = log_reporter_exclusions(reporter_out, "lineage_selection")
    #: {split: position × channel left out of every per-level statistic} and why
    #: the gate could not run where it could not.
    sparse_excluded: dict[str, list[str]] = {}
    sparse_notes: dict[str, str] = {}
    #: {split: position x channel left out ONLY because its prototroph /
    #: auxotroph partner is below the gate}.
    coupled_excluded: dict[str, list[str]] = {}
    #: {split: [each (channel, level)'s division verdict]} and the levels whose
    #: selection was refused for its division links, or whose divisions could
    #: not be validated: always present, empty when none.
    division_verdicts: dict[str, list[dict[str, Any]]] = {}
    division_refused: dict[str, list[str]] = {}
    division_unvalidated: dict[str, list[str]] = {}

    all_written: list[str] = []
    key_plots: list[str] = []
    total_groups = 0
    any_forest = False
    any_summary = False
    #: The positions whose lineage tables gave a forest in any split.
    positions_with_data: set[int] = set()
    #: {split: positions whose lineage tables could not be read}.
    failed_by_split: dict[str, list[int]] = {}
    failed_words: list[str] = []
    run_inputs = _run_inputs(
        config, source_dir, settings, selection, axis, cm_map, gate, test=test
    )
    color_map = run_inputs.palette
    redo_all = test or force_recompute(config)
    splits_reused: list[str] = []
    for split_token in split_order:
        split_label = split_label_or_none(split_token)
        split_key = split_label or "root"
        # Both halves of the one split output layout: the
        # subdirectory for globs, the filename suffix so a figure still
        # names its medium once it leaves that directory.
        suffix = _SCOPE_SUFFIX + split_file_suffix(split_token)
        if split_label:
            _emit(progress_callback, f"── lineage-selection split '{split_label}' ──")
        # Decided before any work, from what the split would be computed from now
        # ([INV-21]).
        job = _split_job(config, run_inputs, base_out, split_token)
        decision = _split_decision(job, force=redo_all)
        log_resume_decision(
            f"lineage selection, {split_log_phrase(split_label)}", decision
        )
        out_dir, sparse = job.output_dir, job.sparse
        record: Mapping[str, Any] = {}
        forest = pd.DataFrame()
        read_failures: list[int] = []
        if decision.complete:
            # What its forests gave, from the record they left; the rest of the
            # report below is worked out the same way as for a split that ran.
            record = read_job_manifest(out_dir) or {}
            splits_reused.append(split_key)
        else:
            forest, read_failures = _load_forests(
                source_dir,
                cm_map,
                channels,
                pixel_size_um,
                dt_h,
                run_inputs.crop_sizes,
                boundary_margin_um,
                analysis_end_frame,
                config,
                progress_callback,
                max_positions=max_positions,
                split_token=split_token,
                frame_minutes=frame_minutes,
                reporters=reporters,
            )
        if read_failures:
            # Missing from this split's estimates, never "no forest".
            failed_by_split[split_label or "root"] = read_failures
            failed_words.append(
                f"{split_log_phrase(split_label)}: "
                + display_position_list(config, read_failures)
            )
            logger.error(
                "Lineage selection, %s: %d position(s) could not be read: %s. "
                "They are missing from this split's estimates.",
                split_log_phrase(split_label),
                len(read_failures),
                display_position_list(config, read_failures),
            )
        if not decision.complete and forest.empty:
            continue
        any_forest = True
        with_data = (
            {int(p) for p in record.get(_WITH_DATA, ())}
            if decision.complete
            else {int(p) for p in position_numbers(forest["position"]).dropna()}
        )
        positions_with_data |= with_data

        # The sparse-channel gate for this split, decided once from
        # growth_analysis's whole-chamber count. The PRODUCTION table in test
        # mode too: the forests are built from the production lineage tables,
        # and a test-mode growth_data.csv covers growth_analysis's own test
        # positions, not necessarily these.
        # The log names the split as every stage's log does ("the unsplit run",
        # never split 'root'); the details keep the "root" key.
        gate_where = f"Lineage selection, {split_log_phrase(split_label)}"
        report_coupled(
            logger,
            gate_where,
            split_label or "root",
            sparse.verdict,
            coupled_excluded,
            sparse_notes,
        )
        if sparse.verdict.dropped:
            logger.warning(
                "%s: left %d sparse position/channel(s) "
                "out of every per-level statistic (%s): %s",
                gate_where,
                len(sparse.verdict.dropped),
                sparse.verdict.reason,
                ", ".join(sparse.verdict.dropped),
            )
            sparse_excluded[split_label or "root"] = list(sparse.verdict.dropped)
        note_sparse(
            logger,
            gate_where,
            split_label or "root",
            sparse.verdict,
            sparse_notes,
        )

        # The division verdict per (channel, level), by single_cell_analysis's
        # rule over the links these forests use, before any estimate.
        div_status = _division_status(forest, sparse.pairs)
        div_rows = (
            record.get(_DIVISIONS, ())
            if decision.complete
            else _division_status_rows(div_status, axis)
        )
        _report_division_status(
            div_rows,
            split_key,
            division_verdicts,
            division_refused,
            division_unvalidated,
        )

        if decision.complete:
            written = [str(name) for name in record["outputs"]]
            n_groups = int(record.get(_N_GROUPS, 0))
        else:
            _emit(progress_callback, "Computing per-colony selection statistics")
            summary, landscape = _analyse_groups(
                forest,
                channels,
                n_bins=n_bins,
                min_tracks=min_tracks_eff,
                min_positions=min_positions,
                intensity_phenotype=intensity_phenotype,
                sparse_pairs=sparse.pairs,
                phenotypes=phenotypes,
                reporter_excluded=reporter_out,
                axis=axis,
                division_status=div_status,
            )
            if summary.empty:
                continue

            out_dir.mkdir(parents=True, exist_ok=True)
            # Clear this runner's prior outputs before writing the new set, so a re-run that
            # produces fewer files (e.g. intensity phenotype now off, or an all-N/A verdict
            # that yields no landscape/distribution plots) never leaves stale files that
            # misrepresent the current result. Only files matching the runner's own output
            # patterns are removed — done after the summary.empty guard so a failed run never
            # wipes a prior good run. The record goes first: a run killed part-way leaves
            # a split the next run redoes.
            job_manifest_path(out_dir).unlink(missing_ok=True)
            _clear_stale_outputs(out_dir, _OUTPUT_GLOBS)
            summary_name = f"lineage_selection_summary{suffix}.csv"
            save_csv_atomic(
                out_dir / summary_name, name_axis_columns(summary, axis), index=False
            )
            written = [summary_name]
            if not landscape.empty:
                landscape_name = f"lineage_selection_landscape{suffix}.csv"
                save_csv_atomic(
                    out_dir / landscape_name,
                    name_axis_columns(landscape, axis),
                    index=False,
                )
                written.append(landscape_name)
            else:
                # h(s) = ln(p_retro/p_chrono) is accumulated only for an `applicable`
                # group, so a wholly non-applicable split writes no landscape CSV and no
                # landscape/distribution plots. That is correct — but it must not be
                # SILENT: three output families simply not appearing is exactly what
                # [INV-23] says a walk of the tree should never have to guess at.
                n_na = (
                    int((~summary["applicable"].astype(bool)).sum())
                    if ("applicable" in summary.columns)
                    else 0
                )
                reasons = {
                    str(r)
                    for r in summary.get("na_reason", pd.Series(dtype=str))
                    .dropna()
                    .unique()
                    if str(r)
                }
                if "division_metrics_status" in summary.columns:
                    n_refused = int(
                        (
                            summary["applicable"].astype(bool)
                            & summary["division_metrics_status"].eq("refused")
                        ).sum()
                    )
                    if n_refused:
                        reasons.add(f"{n_refused} refused for their division links")
                logger.info(
                    "No fitness landscape for %s — %d of %d group(s) are not applicable "
                    "(%s); skipping the landscape CSV and the landscape/distribution "
                    "plots.",
                    split_token,
                    n_na,
                    len(summary),
                    ", ".join(sorted(reasons)) or "no usable group",
                )

            # Every figure here is per level: each names the declared exclusions, and
            # (each holding an expression panel in reporter mode) the reporter-only
            # ones.
            with (
                active_exclusions(gate, left_out_items(sparse, gate)),
                active_reporter_exclusions(reporter_out, gate.labels),
                active_footnote(
                    None, left_out=_division_refused_entries(summary, axis)
                ),
            ):
                # Dose-response plots need a DOSE. With a categorical axis the x has no
                # order and no zero; the per-level CSVs above stand either way.
                if not is_numeric_map(cm_map):
                    logger.info(
                        "Categorical grouping axis — skipping the vs-dose plots"
                    )
                else:
                    _emit(progress_callback, "Selection strength vs dose")
                    written += _plot_scalar_vs_cm(
                        axis,
                        summary,
                        "selection_strength_kl",
                        "selection_strength_kl_ci95",
                        ylabel="Selection strength  D_KL(retro ‖ chrono)",
                        title=f"Selection strength{axis_vs_phrase(axis)}",
                        fname=f"lineage_selection_strength_vs_{axis_slug(axis)}.png",
                        out=out_dir,
                        color_map=color_map,
                        suffix=suffix,
                        phenotypes=phenotypes,
                    )
                    _emit(progress_callback, "Selection differential vs dose")
                    written += _plot_scalar_vs_cm(
                        axis,
                        summary,
                        "selection_differential",
                        "selection_differential_ci95",
                        ylabel="Selection differential  ⟨s⟩_retro − ⟨s⟩_chrono",
                        title=f"Selection differential{axis_vs_phrase(axis)}",
                        fname=f"lineage_selection_differential_vs_{axis_slug(axis)}.png",
                        out=out_dir,
                        color_map=color_map,
                        zero_line=True,
                        suffix=suffix,
                        phenotypes=phenotypes,
                    )
                _emit(progress_callback, "Fitness landscape")
                written += _plot_fitness_landscape(
                    landscape,
                    out_dir,
                    suffix,
                    palette=color_map,
                    phenotypes=phenotypes,
                    axis=axis,
                )
                _emit(progress_callback, "Chronological vs retrospective distributions")
                written += _plot_distributions(
                    landscape,
                    out_dir,
                    suffix,
                    palette=color_map,
                    phenotypes=phenotypes,
                    axis=axis,
                )

            n_groups = int(len(summary))
            # The record THIS run wrote, beside what it describes: the
            # verifier could only ask whether the summary exists, which an earlier
            # run with other settings answers just as well. `owns_dir=False`: the
            # landscape and distribution plots are conditional. None over a position
            # that could not be read, as it would vouch for estimates that lack
            # it.
            if not read_failures:
                write_job_manifest(
                    out_dir,
                    stage="lineage_selection",
                    job=split_token,
                    stamp_code=True,
                    outputs=[out_dir / f for f in written],
                    inputs=job.inputs,
                    params=job.params,
                    extra={
                        "provenance": PROVENANCE_SCOPE,
                        _VIEW: True,
                        # Not known without building the forests; read back when the
                        # split is kept.
                        _WITH_DATA: sorted(with_data),
                        _N_GROUPS: n_groups,
                        _DIVISIONS: div_rows,
                    },
                )
        any_summary = True
        total_groups += n_groups
        prefix = f"{split_label}/" if split_label else ""
        all_written += [prefix + f for f in written]
        key_plots += [str(out_dir / f) for f in written if f.endswith(".png")]

    # A position asked for that gave no forest in any split is named, and a
    # narrowed run says so, on every path out.
    # A position that could not be read is said as a failed read below, not
    # also as one that gave no data.
    positions_missing = report_positions_without_data(
        selection.requested(test=test, analysed=analysed),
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
            "from the estimates: " + "; ".join(failed_words) + "."
        )
        if failed_words
        else ""
    )
    if not any_forest:
        return StageResult(
            "lineage_selection",
            1,
            (
                failed_note.lstrip()
                if failed_words
                else "No usable lineage forests found in lineage CSVs "
                f"(looked under {tracking_root}). Run lineage first."
            )
            + selection.note()
            + stale_note,
            {"stale_split_folders": stale_folders, **selection_details},
        )
    if not any_summary:
        return StageResult(
            "lineage_selection",
            1,
            "No (channel, level, phenotype) group had enough colonies/tracks to "
            f"estimate selection. Need ≥{min_positions} positions per level with "
            "surviving lineages." + failed_note + selection.note() + stale_note,
            {"stale_split_folders": stale_folders, **selection_details},
        )

    verification = verify_lineage_selection_outputs(config, test=test)
    msg = (
        f"Lineage selection complete: {total_groups} (channel, level, phenotype) group(s), "
        f"{len(all_written)} file(s) in {base_out}."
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
            " Left out of the per-level statistics (declared): "
            + "; ".join(f"{p} ({r})" for p, r in declared_excluded.items())
            + "."
        )
    if reporter_excluded:
        msg += (
            " Reporter readout left out of the expression phenotypes (declared): "
            + "; ".join(f"{p} ({r})" for p, r in reporter_excluded.items())
            + "."
        )
    if sparse_excluded:
        msg += (
            " Left out of the per-level statistics (sparse): "
            + ", ".join(name for names in sparse_excluded.values() for name in names)
            + "."
        )
    if coupled_excluded:
        msg += (
            " Left out of the per-level statistics (partner below the gate): "
            + ", ".join(name for names in coupled_excluded.values() for name in names)
            + "."
        )
    if division_refused:
        msg += (
            " Selection refused where division validation rejects far more of the "
            "forest's recorded divisions than at the reference "
            "(details.division_refused): "
            + "; ".join(
                _in_split(split, name)
                for split, names in division_refused.items()
                for name in names
            )
            + "."
        )
    if division_unvalidated:
        msg += (
            " Divisions not validated, no mask stack beside the lineage table "
            "(details.division_unvalidated): "
            + "; ".join(
                _in_split(split, name)
                for split, names in division_unvalidated.items()
                for name in names
            )
            + "."
        )
    msg += stale_note
    _emit(progress_callback, msg)
    return StageResult(
        "lineage_selection",
        # A position whose table could not be read is missing from the estimates:
        # the run says so and fails.
        1 if failed_by_split else 0,
        msg,
        {
            "out_dir": str(base_out),
            "n_groups": total_groups,
            "boundary_margin_um": boundary_margin_um,
            "pixel_size_um": pixel_size_um,
            # Only under fluorescence_is_expression.
            **(
                {
                    "reporter_channels": list(reporters),
                    "bleed_through_correction": "none",
                }
                if reporters
                else {}
            ),
            "sparse_excluded": sparse_excluded,
            # What the partner's count left out: always present, so a
            # report from before the coupled gate is recognisable by its absence.
            "coupled_excluded": coupled_excluded,
            "sparse_gate_notes": sparse_notes,
            # Each (split, channel, level)'s division verdict by single_cell's
            # rule, and the levels refused or left unvalidated:
            # always present, so a report from before the refusal is
            # recognisable by its absence.
            "division_status": division_verdicts,
            "division_refused": division_refused,
            "division_unvalidated": division_unvalidated,
            # The user's declared exclusions, with their reasons.
            "declared_excluded": declared_excluded,
            # Reporter readouts declared out of the expression phenotypes only;
            # growth selection keeps those colonies.
            "reporter_excluded": reporter_excluded,
            # Tracking folders of undeclared splits, and the pre-split root once
            # splits are declared: named, not analysed.
            "stale_split_folders": stale_folders,
            # The positions read, when positions.selected narrowed the run, and
            # those asked for that gave no forest.
            **selection_details,
            # The splits whose outputs were current and kept.
            "splits_reused": splits_reused,
            "outputs_changed": len(splits_reused) < len(split_order),
            "outputs": all_written,
            "verification": verification,
            "key_plots": key_plots,
            "notify_params": [
                ["groups", str(total_groups)],
                ["files", str(len(all_written))],
            ],
            "notify_paths": [["Lineage selection", str(base_out)]],
        },
    )


def preview_resume(config: Mapping[str, Any], *, test: bool = False) -> ResumePreview:
    """How many splits a re-run would KEEP, and how many it would redo, for
    ``friendchip plan``: the decision `run` takes on each split. A
    split with no rate table yet is counted as unknown.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`).
        test: Preview the test-mode run, which never resumes: the answer is a note that
            every split is recomputed, not a count.
    """
    stage = "lineage_selection"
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
        reporters = tuple(settings.get("reporter_channels", ()))
        refusal = (
            selection.refusal(tracking_root)
            or (
                reporter_table_refusal(
                    [d for _, d in selection.entries],
                    growth_channels(config),
                    split_order,
                    reporters,
                )
                if reporters
                else None
            )
            or _cell_props_refusal(config, tracking_root, split_order, test=False)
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
        base_out = analysis_output_dir(
            run_inputs.analysis_dir, WHOLE_CHAMBER, LINEAGE_SELECTION_DIR_NAME
        )
        jobs = {
            token: _split_job(config, run_inputs, base_out, token)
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


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------


def verify_lineage_selection_outputs(
    config: Mapping[str, Any],
    *,
    test: bool = False,
) -> dict[str, Any]:
    """Check the lineage-selection output directory and its core files.

    [INV-11] The outputs are a fixed aggregate set (not per-position). The
    landscape/distribution plots are best-effort, but a successful run always
    writes the summary CSV + the strength-vs-Cm plot, so those are the verifiable
    core.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`); the
            channels, splits, grouping factor and `lineage_selection` settings decide
            the names checked.
        test: Check what a `test=True` run writes (under
            `Growth_rates_analysis/Verifications/whole_chamber/lineage_selection/`)
            instead of the full run's outputs ([INV-11]).
    """
    src_str = source_directory(config)
    if not src_str:
        return {"ok": False, "error": "source_directory not set"}
    try:
        _resolve_dt_h(config)
    except ValueError as exc:  # run() refuses it too
        return {"ok": False, "error": str(exc), "found": [], "missing": []}
    source_dir = Path(src_str)
    analysis_dir = source_dir / ANALYSIS_DIR_NAME
    if test:
        analysis_dir = analysis_dir / VERIFICATIONS_DIR_NAME
    base_out = analysis_output_dir(
        analysis_dir, WHOLE_CHAMBER, LINEAGE_SELECTION_DIR_NAME
    )

    tracking_root = _resolve_tracking_root(source_dir)
    # [INV-11] run()'s own splits, through its door. With no Tracking tree (an
    # analysis directory copied away from its source) the splits the config
    # declares, as run() would have taken them; the root only when none is
    # declared, so an unsplit run's flat files never verify a
    # split one.
    if tracking_root is None:
        try:
            split_order = [name for name, _s, _e in _resolve_split_ranges(config)] or [
                ROOT_SPLIT_TOKEN
            ]
        except ValueError as exc:  # two splits sharing a folder: run() refuses it
            return {"ok": False, "error": str(exc), "found": [], "missing": []}
    else:
        try:
            split_order, _stale = _split_order(config, tracking_root)
        except ValueError as exc:
            return {"ok": False, "error": str(exc), "found": [], "missing": []}
        # What run() would refuse is not verified on an earlier run's.
        refusal = _cell_props_refusal(config, tracking_root, split_order, test=test)
        if refusal:
            return {"ok": False, "error": refusal, "found": [], "missing": []}

    if not base_out.is_dir():
        return {"ok": False, "missing": [str(base_out)], "found": []}

    # [INV-11] mirror run()'s NAMES and its GATE: the dose plot is named with
    # `axis_slug(axis)` and drawn only on a NUMERIC axis, so a hardcoded `_vs_cm`
    # would report a complete categorical run as `partial`.
    core = ["lineage_selection_summary.csv"]
    try:
        # The same door run() resolved through ([INV-11]): a pooled run names
        # its files `_vs_pooled`, which the empty axis would slug as `cm`.
        axis, cm_map = group_map_or_pooled(source_dir, dict(config), ())
    except (GroupingUnavailable, ValueError, OSError):
        axis, cm_map = None, {}
    if is_numeric_map(cm_map):
        core.append(f"lineage_selection_strength_vs_{axis_slug(axis)}.png")
    found: list[str] = []
    missing: list[str] = []
    stale: list[str] = []
    # Each split's record is the one run() would write now, from the same builder
    # its resume decision reads ([INV-11]). With no Tracking tree there
    # is nothing to build it from: the record is then held to its files.
    run_inputs: _RunInputs | None = None
    settings: Mapping[str, Any] | None = None
    refused = ""
    try:
        settings = _measurement_params(config, quiet=True)
        if tracking_root is not None:
            selection = analysis_positions(config, tracking_root)
            run_axis, levels = group_map_or_pooled(
                source_dir, dict(config), selection.numbers
            )
            run_inputs = _run_inputs(
                config,
                source_dir,
                settings,
                selection,
                run_axis,
                levels,
                replicate_gate(config, quiet=True),
                test=test,
            )
    except (GroupingUnavailable, ValueError, OSError) as exc:  # run() refused it too
        refused = str(exc)
    for split_token in split_order:
        split_label = split_label_or_none(split_token)
        out_dir = split_output_dir(base_out, split_token)
        # [INV-11] mirror the FILENAME too, not just the directory: run() writes
        # `<name>_<split>.ext` here, so a verifier that keeps re-deriving the bare
        # name calls a perfectly good run `ok=False` with everything "missing".
        v_suffix = _SCOPE_SUFFIX + split_file_suffix(split_token)
        # A split with no qualifying groups produces no subfolder — skip, don't fail.
        if split_label and not out_dir.is_dir():
            continue
        for name in core:
            p = apply_suffix_to_path(out_dir / name, v_suffix)
            if p.exists() and p.stat().st_size > 0:
                found.append(str(p.relative_to(source_dir)))
            else:
                missing.append(str(p.relative_to(source_dir)))
        # Written by THIS run, from what it would read now. No record,
        # or one without a parameter fingerprint, reads stale until the stage
        # re-runs (user, 2026-10-18).
        params: Mapping[str, Any] | None = None
        inputs: list[Path] | None = None
        record = read_job_manifest(out_dir)
        if record is not None and not record.get(_VIEW):
            params = settings
            # One from before the tables joined is read as it was written.
            if run_inputs is not None and record.get("provenance") == PROVENANCE_SCOPE:
                inputs = split_input_files(
                    run_inputs.entries, run_inputs.channels, split_token, masks=True
                )
        elif run_inputs is not None:
            job = _split_job(config, run_inputs, base_out, split_token)
            params, inputs = job.params, job.inputs
        reason = refused or manifest_contradicts_disk(
            out_dir,
            owns_dir=False,
            params=params,
            inputs=inputs,
            check_inputs=inputs is not None,
            require_params=True,
            require_manifest=True,
        )
        if reason:
            stale.append(f"{split_log_phrase(split_label, capital=True)}: {reason}")
    return {
        "ok": bool(found) and not missing and not stale,
        "found": found,
        "missing": missing,
        "stale": stale,
    }
