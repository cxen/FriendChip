"""Mean growth rate per frame across positions, over time.

Reads the ``track_output_strack_updated.csv`` files of growth_analysis. Writes to
``Growth_rates_analysis/<scope>/time_analysis/[<split>/]``, per channel: one figure per
position, ``all_positions_<channel>_<tok>.csv``, ``pooled_<tok>.png`` and one pooled
figure per level. Every name ends ``_<scope>[_<split>]``.

Three metrics (TIME_METRICS): positive windows only, all windows, and the cell-number
rate d ln N/dt, for the whole chamber only. The last is the channel's
biomass-weighted rate minus the slope of ln(mean cell area).

The figures per level need a level for every position. A sheet that covers only some
stops the stage (rc=1) before it writes anything. With none, only the pooled
figure is drawn. A channel with too few cells at a position is left out of them, by name.

Builds on ideas of the Image Analysis Applet (A. Vaidyanathan), written for FriendChip
from a behaviour specification; see THIRD_PARTY_NOTICES.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from functools import partial
from pathlib import Path
from typing import Any, NamedTuple

import matplotlib

from friendchip.runners._helpers import _parse_position_index, position_name

matplotlib.use("Agg")
import numpy as np
import pandas as pd
from matplotlib.figure import Figure

from friendchip.io.frame_times import load_frame_minutes
from friendchip.io.scopes import (
    NOT_IN_SCOPE,
    WHOLE_CHAMBER,
    interface_distance,
    is_interface_scope,
    resolve_unselected,
    scope_file_suffix,
    scope_output_dir,
    scopes_available,
    selects_both_channels,
    unselected_by_position,
    unselected_channel_record,
)
from friendchip.io.splits import (
    ROOT_SPLIT_TOKEN,
    VERIFICATIONS_DIR_NAME,
    analysis_split_run_order,
    apply_suffix_to_path,
    build_split_suffix,
    describe_split_token,
    normalize_selected_splits,
    split_file_suffix,
    split_log_phrase,
    split_output_dir,
    stale_split_note,
)
from friendchip.runners._helpers import (
    ANALYSIS_DIR_NAME,
    CELL_NUMBER_METRIC,
    CHANNEL_SPLIT_EXCLUDES,
    CLOCK_PARAM,
    PLOT_DPI,
    POOLED_LINEAGE_KEY,
    PROXIMITY_FINGERPRINTED,
    FigureQueue,
    GroupAxis,
    GroupingUnavailable,
    PartialLevelCoverage,
    ProgressCallback,
    ReplicateGate,
    ResumeDecision,
    SparseChannelPairs,
    SplitLineage,
    _apply_plot_style,
    _clear_stale_outputs,
    _discover_tracking_positions,
    _emit,
    _resolve_distances_microns,
    _resolve_pixel_size_um,
    _resolve_positions_int,
    _resolve_split_ranges,
    _resolve_tracking_root,
    _save_figure_atomic,
    _section,
    _tiff_root,
    active_exclusions,
    active_footnote,
    active_scope,
    axis_slug,
    build_group_map,
    cell_number_series,
    chamber_aliases,
    channel_colour,
    channel_style,
    clock_record,
    default_replicate_gate,
    display_position_list,
    display_position_number,
    disturbance_rule,
    experiment_cell_group,
    factor_token,
    force_recompute,
    frame_interval_min,
    frames_inside,
    group_axis,
    group_map_or_pooled,
    growth_channels,
    has_track_rows,
    interface_scope_gaps,
    interface_thresholds,
    interface_verdicts,
    job_manifest_path,
    left_out_items,
    level_coverage,
    level_label,
    log_declared_exclusions,
    log_resume_decision,
    manifest_contradicts_disk,
    member_cell_identity,
    metric_label,
    mixed_channels,
    name_with_metric,
    note_sparse,
    pooled_lineage_record,
    read_job_manifest,
    recorded_disturbed_frames,
    rekey_by_source_track,
    replicate_gate,
    replicate_gate_record,
    report_coupled,
    report_positions_without_data,
    resolve_expt_config,
    run_jobs_parallel,
    save_csv_atomic,
    shown_names,
    skipped_cell_props_refusal,
    sparse_channel_pairs,
    split_input_files,
    split_lineage,
    split_range_for_token,
    split_record_decision,
    splits_preview,
    stale_cut_refusal,
    style_or_blank,
    test_frame_window,
    test_scope_positions,
    wrap_footnote,
    write_job_manifest,
)
from friendchip.runners.growth_analysis import (
    MIN_IMAGE_NUMBER,
    MIN_IMAGE_NUMBER_FLOOR,
    PIXEL_SIZE_UM,
    TIME_BETWEEN_IMAGES_MIN,
    read_window_rates,
)
from friendchip.stages.base import ResumePreview, StageResult

logger = logging.getLogger("friendchip.growth_time_analysis")

#: A re-run skips a split whose outputs are current. Read by
#: ``friendchip plan``; the decision is `_split_decision`.
RESUMES_WORK = True

# This runner's own output files, cleared before a write (see _combine_results).
_OUTPUT_GLOBS: tuple[str, ...] = (
    # Current spelling: `all_positions_<ch>_<token>[_prox][_split].csv` — the
    # metric qualifier follows the descriptor (2026-08-03 naming sweep).
    "all_positions_*.csv",
    "pooled*.png",
    # Per-position plots. A per-position NAME can change between runs, and without the
    # clear the old plot would sit beside the new one. ONE glob covers every channel, a
    # label-free experiment's `Pos*_Phase*.png` included. `time_analysis/` is
    # this runner's own directory, so nothing else's `Pos*` lives here.
    "Pos*_*.png",
    # Legacy spelling, still on disk for every experiment analysed before it.
    # audit-exempt: retired names — cleared, never written, so a current tree
    # legitimately has none and the maintainers' output-tree audit must not
    # demand them.
    "growth_rate*_all_positions_*.csv",
    "growth_rate*_pooled*.png",  # audit-exempt: retired name
    "growth_rate*_growth_rate_over_time*",  # audit-exempt: retired name
    "growth_rate*_all_positions_combined*",  # audit-exempt: retired name
)

# Conservative per-position RAM budget for the adaptive-concurrency paradigm
# (probe→size→cap): a worker loads the position's lineage CSV/HDF5 and builds its
# growth-rate time series. Passed to run_jobs_parallel(ram_per_job_bytes=…).
_DEFAULT_RAM_PER_JOB_BYTES = 1024 * 2**20

# How many frames of EACH split a --test run analyses. There is deliberately no
# TEST_MAX_POSITIONS any more: the position count is whatever
# `test_scope_positions` needs to carry the bound axis.
TEST_MAX_FRAMES = 60
TIME_ANALYSIS_DIR_NAME = "time_analysis"


def _time_root(source_dir: Path, scope: str, *, test: bool) -> Path:
    """Where one scope's curves go: ``Growth_rates_analysis/<scope>/time_analysis/``,
    or the same layout under ``Growth_rates_analysis/Verifications/`` ([INV-24])."""
    analysis_dir = source_dir / ANALYSIS_DIR_NAME
    if test:
        analysis_dir = analysis_dir / VERIFICATIONS_DIR_NAME
    return scope_output_dir(analysis_dir, scope) / TIME_ANALYSIS_DIR_NAME


# Metric tokens (mirror growth_significance): positive-only (`growth_rate`,
# pos_nested, the ≥0 filter) and signed (`growth_rate_all_windows`, includes
# shrinking windows — lag/dying dynamics). Both valid for a temporal curve.
POSITIVE_METRIC = "growth_rate"
SIGNED_METRIC = "growth_rate_all_windows"
#: The cell-number rate over time: d ln N/dt frame by frame, the
#: whole channel's biomass-weighted rate minus the local slope of ln(mean cell
#: area). A population quantity, so it is NEVER interface-selected — it is written
#: for the whole chamber only, never under an interface scope — and
#: its frame table holds one value per frame, not a mean over windows (no spread).
#: The whole-channel biomass rate travels with it (`biomass_rate`) and is drawn
#: dashed, because the pair is the reading: above the dashed line the cells divide
#: faster than they grow (reductive division), below it they elongate.
CELL_NUMBER_TIME_METRIC = CELL_NUMBER_METRIC
# Signed first: the headline.
TIME_METRICS = (SIGNED_METRIC, POSITIVE_METRIC, CELL_NUMBER_TIME_METRIC)

#: The marker a record carries so a later run knows WHICH contract it was written
#: under. Before 2026-09-19 this stage wrote no record at all and the verifier
#: globbed every combined CSV one level down: selecting a split
#: whose outputs did not exist passed on another split's files, and a narrowed
#: run failed because a preserved out-of-scope split's CSV named other positions.
PROVENANCE_SCOPE = "inputs+params"

#: What a reused split cannot say without its workers, in its whole-chamber
#: record: the positions that produced curves, and why any got no interface ones.
_WITH_DATA = "positions_with_data"
_NO_INTERFACE = "interface_skipped"

#: What the tables and figures MEAN, recorded in each split's ``_job.json``. A
#: split whose record still matches is reused as it stands, so bump this with any
#: change to what a file here holds or shows: without it the change reaches an
#: analysed experiment only under ``--force``.
_OUTPUT_DEFINITION = "per-split-resume-v1"

#: The run-level record beside the split directories: which of the requested
#: splits produced output, and which legitimately produced none. Without it a
#: DELETED split directory reads exactly like a split that had no data.
RUN_RECORD_NAME = "_growth_time_run.json"


def _cell_props_refusal(
    config: Mapping[str, Any],
    positions: list[tuple[int, Path]],
    split_order: Sequence[str],
) -> str | None:
    """The refusal of a lineage table built without its cell properties, over
    the tables a run reads; shared with the verifier."""
    channels = list(growth_channels(config))
    pos_dirs = [d for _p, d in positions]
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


def _unselected(settings: _TimeSettings, scope: str) -> str | dict[int, str] | None:
    """The channel ``scope`` keeps over the whole chamber, from growth_analysis's
    record: the prototroph of a default ``interface_<R>um`` — per position since
    the per-position identity fix (``resolve_unselected`` picks one
    position's, ``NOT_IN_SCOPE`` for a position with no pair) — None for the other
    scopes."""
    return unselected_by_position(settings.source_directory / ANALYSIS_DIR_NAME, scope)


def _measurement_params(
    settings: _TimeSettings,
    *,
    start_frame: int,
    end_frame: int,
    scope: str,
    positions: Sequence[int],
) -> dict[str, Any]:
    """The settings that change a curve, as one dict. With what the split's
    positions resolve to (`_figure_params`) it is the parameter half of a
    split's record, for the writer, the resume decision and the verifier.

    The frame window and, for an interface scope, the threshold and the channel
    it leaves unselected are in here, because each changes the numbers without
    changing a filename.
    """
    return {
        "provenance": PROVENANCE_SCOPE,
        "output_definition": _OUTPUT_DEFINITION,
        "start_frame": int(start_frame),
        "end_frame": int(end_frame),
        "min_frames": int(settings.min_frames),
        # The cell-number rate's window length and the areas' unit; its clock is
        # the caller's (`clock_record`).
        "min_image_number": int(settings.min_image_number),
        "pixel_size_um": float(settings.pixel_size_um),
        "scope": scope,
        "interface_threshold": (
            _scope_cut(settings, interface_distance(scope))
            if is_interface_scope(scope)
            else None
        ),
        "unselected_channel": unselected_channel_record(
            settings.source_directory / ANALYSIS_DIR_NAME, scope, positions
        )
        if is_interface_scope(scope)
        else None,
        "channels": list(settings.channels),
        "metrics": list(TIME_METRICS),
        # The per-level curves leave out sparse position × channel
        # and declared positions, so the threshold and the
        # declaration change them without changing a filename.
        **replicate_gate_record(settings.gate),
    }


class _RunInputs(NamedTuple):
    """What one run analyses, resolved once for every split: for `run`, its
    preview and the verifier alike ([INV-11])."""

    positions: list[tuple[int, Path]]
    #: ``{position: level}``, None when the experiment is ungrouped.
    levels: Mapping[int, Any] | None
    #: Grouped or POOLED: the empty axis `group_axis` returns for a pooled run
    #: labels every figure after Cm.
    axis: Any
    identity: Mapping[str, Any] | None
    clock: Mapping[str, Any]
    scopes: list[str]
    #: The shared disturbances growth_analysis labelled the windows by, from its
    #: record, never searched for here; empty without one.
    disturbed_frames: list[int]


class _SplitRecord(NamedTuple):
    """One (scope, split) directory and what its ``_job.json`` must match."""

    output_dir: Path
    inputs: list[Path]
    params: dict[str, Any]


class _SplitJob(NamedTuple):
    """One split: its frame window, what the gate says of it, and its records."""

    start_frame: int
    end_frame: int
    sparse: SparseChannelPairs
    records: dict[str, _SplitRecord]
    #: False when no analysed position holds tracking output for the split.
    has_tables: bool
    #: The shared disturbances inside the split, shaded on its figures.
    disturbed_frames: tuple[int, ...]
    #: Lineage's own tables (`SplitLineage.movie_csv`) the split's curves come from.
    lineage_tables: tuple[Path, ...]


def _run_inputs(
    config: Mapping[str, Any],
    settings: _TimeSettings,
    positions: list[tuple[int, Path]],
    levels: Mapping[int, Any] | None,
) -> _RunInputs:
    source_dir = settings.source_directory
    analysis_dir = source_dir / ANALYSIS_DIR_NAME
    numbers = [p for p, _ in positions]
    identity, _source = member_cell_identity(source_dir, dict(config), analysis_dir)
    return _RunInputs(
        positions=positions,
        levels=levels,
        axis=_combine_axis(source_dir, config, numbers),
        identity=identity,
        clock=clock_record(source_dir, config, numbers),
        # The scopes growth_analysis wrote (its record, never the config): an
        # interface scope is absent legitimately on a monoculture or without a
        # proximity table, and this stage must not invent one.
        scopes=scopes_available(analysis_dir),
        disturbed_frames=recorded_disturbed_frames(analysis_dir),
    )


def _figure_params(
    settings: _TimeSettings,
    run_inputs: _RunInputs,
    handles: Mapping[tuple[int, str], SplitLineage],
    sparse: SparseChannelPairs,
) -> dict[str, Any]:
    """What one split's positions, levels, colours and gate RESOLVE to.

    The resolved values, never the files they come from: the sample sheet and
    ``growth_data.csv`` hold every split's rows, and a change to another split's
    must not redo this one. ``handles`` are the lineage outputs the split reads,
    by (position, channel): the folder's own label names the per-position files.
    """
    mixed = mixed_channels(run_inputs.identity)
    read = {
        f"{position_name(number)}/{ch}": [
            lin.split or "",
            experiment_cell_group(run_inputs.identity, number, ch, mixed),
        ]
        for (number, ch), lin in handles.items()
    }
    groups = {*settings.channels, *(group for _split, group in read.values())}
    numbers = [number for number, _ in run_inputs.positions]
    levels, axis = run_inputs.levels, run_inputs.axis
    return {
        "positions": [position_name(number) for number in numbers],
        "shown_as": shown_names(settings.gate, numbers),
        "read": read,
        "styles": {
            group: list(_channel_look(settings.expt_config, group))
            for group in sorted(groups)
        },
        "axis": None if levels is None else [axis_slug(axis), _axis_text(axis)],
        "levels": None
        if levels is None
        else {
            position_name(number): [
                level_label(levels[number], prefix=_axis_text(axis)),
                factor_token(levels[number]),
            ]
            for number in numbers
        },
        "left_out_of_levels": sorted([int(p), str(ch)] for p, ch in sparse.pairs),
        "left_out_reasons": [
            list(item) for item in left_out_items(sparse, settings.gate)
        ],
        CLOCK_PARAM: dict(run_inputs.clock),
    }


def _split_job(
    config: Mapping[str, Any],
    settings: _TimeSettings,
    run_inputs: _RunInputs,
    split_token: str,
    *,
    test: bool,
) -> _SplitJob:
    """One split's window, gate verdict and the record each scope must match.

    Raises ``ValueError`` for an interface scope the config names no cut for.
    """
    # The test window is clamped INTO this split, never computed once for the
    # whole run: a single `start_frame + TEST_MAX_FRAMES` is frames 0-60, which lies
    # outside every split but the first, so `starvedDrug` — the only split the dose
    # conclusions live in — reported "No valid results" on every test
    # run.
    start_frame, end_frame = (
        test_frame_window(
            settings.start_frame,
            settings.end_frame,
            split_range_for_token(config, split_token),
            max_frames=TEST_MAX_FRAMES,
        )
        if test
        else (settings.start_frame, settings.end_frame)
    )
    # The sparse-channel gate for this split's per-level curves, decided once
    # from growth_analysis's whole-chamber count (it serves every scope). The
    # PRODUCTION table in test mode too: this stage's inputs are the
    # production lineage tables, and the count is theirs — a test-mode
    # growth_data.csv covers growth_analysis's own test positions, not
    # necessarily these, and a position it lacks would pass ungated.
    sparse = sparse_channel_pairs(
        settings.source_directory / ANALYSIS_DIR_NAME, split_token, settings.gate
    )
    handles = {
        (number, ch): lin
        for number, pos_dir in run_inputs.positions
        for ch in settings.channels
        if (lin := _channel_resources(pos_dir, ch, split_token, log=None)) is not None
    }
    figure_params = _figure_params(settings, run_inputs, handles, sparse)
    window = split_range_for_token(config, split_token)
    disturbed = tuple(
        run_inputs.disturbed_frames
        if window is None
        else frames_inside(run_inputs.disturbed_frames, window)
    )
    if disturbed:
        # Only where there is one to draw: a split without stays as it is recorded.
        figure_params["shared_disturbance_frames"] = list(disturbed)
    records = {}
    for scope in run_inputs.scopes:
        interface = is_interface_scope(scope)
        # An interface scope's cells are cut by the proximity tables,
        # fingerprinted beside the lineage tables, and lineage's own
        # table says whether a partner was tracked at all.
        inputs = split_input_files(
            run_inputs.positions, settings.channels, split_token, proximity=interface
        )
        if interface:
            inputs += [lin.raw_csv for lin in handles.values()]
        records[scope] = _SplitRecord(
            # `<scope>/time_analysis/<split>/` — the scope layout above the one split
            # layout (io/scopes.py, io/splits.py); a test run's root stays outermost.
            split_output_dir(
                _time_root(settings.source_directory, scope, test=test), split_token
            ),
            inputs,
            {
                **_measurement_params(
                    settings,
                    start_frame=start_frame,
                    end_frame=end_frame,
                    scope=scope,
                    positions=[number for number, _ in run_inputs.positions],
                ),
                **figure_params,
            },
        )
    return _SplitJob(
        start_frame,
        end_frame,
        sparse,
        records,
        bool(handles),
        disturbed,
        tuple(lin.movie_csv for lin in handles.values()),
    )


def _split_decision(job: _SplitJob, *, force: bool) -> ResumeDecision:
    """May this split be skipped? Only when every scope's record is current.

    One pass over the positions fills every scope, so one stale scope redoes the
    split; so does a scope that got no curves in it, which leaves no record to
    trust. The one decision `run` and `preview_resume` take; the verifier asks
    the same of each scope's record (`_verify_scope_root`).
    """
    for scope, record in job.records.items():
        decision = split_record_decision(
            record.output_dir, record.inputs, record.params, force=force
        )
        if not decision.complete:
            return (
                decision
                if scope == WHOLE_CHAMBER
                else ResumeDecision(False, f"{scope}: {decision.reason}")
            )
    return ResumeDecision(True, "complete")


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


@dataclass
class _TimeSettings:
    source_directory: Path
    positions: list[int]
    expt_config: str
    min_frames: int
    start_frame: int
    end_frame: int
    selected_splits: list[str] | None
    #: The channels this experiment holds a strain in, pair-first — carried here
    #: because the per-position worker gets no config. An interface needs the
    #: first two.
    channels: tuple[str, ...] = ()
    #: ``{distance µm: cut}`` — the same cuts growth_analysis selects its
    #: interface scopes by, from the one resolver; one per
    #: distance since the per-distance calibration.
    interface_threshold: Mapping[float, float] = dataclass_field(default_factory=dict)
    #: growth_analysis' own acquisition settings — the cell-number time course
    #: converts frames to hours and fits over the growth windows' length.
    time_between_images_min: float = TIME_BETWEEN_IMAGES_MIN
    min_image_number: int = MIN_IMAGE_NUMBER
    pixel_size_um: float = PIXEL_SIZE_UM
    #: ``{position number: {absolute frame: minutes}}`` from
    #: ``Tiff/_frame_times.json`` — the cell-number slope runs on the recorded
    #: times as growth_analysis' window fits do. A position absent
    #: here uses ``time_between_images_min``. The x axis stays the frame number.
    frame_minutes: Mapping[int, Mapping[int, float]] = dataclass_field(
        default_factory=dict
    )
    #: The replicate gate: ``growth_analysis.min_cells_per_frame`` (a position ×
    #: channel below it is left out of the per-level curves; 0 =
    #: off) and the declared ``excluded_positions``, through their
    #: one resolver.
    gate: ReplicateGate = dataclass_field(default_factory=default_replicate_gate)


def _shown(settings: _TimeSettings, pos_num: int) -> str:
    """A position as a reader sees it (``PosNN-kk`` for a chamber), from
    the gate's labels: the worker gets no config."""
    return (settings.gate.labels or {}).get(int(pos_num)) or display_position_number(
        None, pos_num
    )


def _scope_cut(settings: _TimeSettings, distance_um: float) -> float:
    """The interface cut at one scope's distance — a scope the config names no cut
    for (its distance was dropped from ``distances_microns`` after growth_analysis
    wrote it) is an error naming it, never another distance's cut."""
    key = next(
        (k for k in settings.interface_threshold if abs(k - distance_um) < 1e-6), None
    )
    if key is None:
        raise ValueError(
            f"no interface_threshold for {distance_um:g} µm, which growth_analysis "
            "wrote a scope for — add it to growth_radius_analysis.distances_microns "
            "(and its cut), or re-run growth_analysis"
        )
    return float(settings.interface_threshold[key])


def _build_settings(config: Mapping[str, Any], *, quiet: bool = False) -> _TimeSettings:
    # ``quiet`` is the verifier's: the run printed the gate's notes on the
    # declared exclusions, so the check does not repeat them.
    from friendchip.config.adapters import source_directory as get_source_dir

    src = Path(get_source_dir(config)).expanduser().resolve()
    section = _section(config, "growth_time_analysis")
    positions = _resolve_positions_int(config)

    # No per-stage frame window: the split is the window. The
    # fields stay, unset, because they are in this stage's records and the
    # plumbing reads them; `growth_time_analysis.frame_range` is retired.
    start_frame, end_frame = 0, -1

    selected_splits_raw = normalize_selected_splits(
        section.get("selected_splits"), key="growth_time_analysis.selected_splits"
    )
    ga = _section(config, "growth_analysis")

    return _TimeSettings(
        source_directory=src,
        positions=positions,
        # The style itself, never ``str()`` of it: that drops the sheet's identity
        # table and every figure falls to the generic GFP/mCherry one.
        # `""`, never None, when nothing resolves: the field is recorded, and a
        # falsy style keeps its figure colours.
        expt_config=style_or_blank(
            resolve_expt_config(config, src, "growth_time_analysis")
        ),
        min_frames=int(section.get("min_frames", 3)),
        start_frame=start_frame,
        end_frame=end_frame,
        selected_splits=selected_splits_raw or None,
        channels=growth_channels(config),
        interface_threshold=interface_thresholds(
            config,
            _resolve_distances_microns(_section(config, "growth_radius_analysis")),
        ),
        time_between_images_min=frame_interval_min(config),
        min_image_number=max(
            MIN_IMAGE_NUMBER_FLOOR,
            int(ga.get("min_image_number", MIN_IMAGE_NUMBER)),
        ),
        pixel_size_um=_resolve_pixel_size_um(config, default=PIXEL_SIZE_UM),
        frame_minutes=load_frame_minutes(
            _tiff_root(config, src), chamber_aliases(config)
        ),
        gate=replicate_gate(config, quiet=quiet),
    )


# ---------------------------------------------------------------------------
# Frame-level statistics
# ---------------------------------------------------------------------------


def _within_frame_window(
    nested: Mapping[Any, Mapping[Any, float]],
    start_frame: int,
    end_frame: int,
) -> dict[int, dict[int, float]]:
    """The frames of ``nested`` inside ``[start_frame, end_frame]``.

    ``end_frame < 0`` leaves the window open at the top. Keys become ints and
    rates floats; the order of both levels is kept, because the per-frame sums
    are taken in the reader's order (§1.1 of the frame-stats rewrite's spec).
    """
    return {
        int(frame): {int(track): float(rate) for track, rate in per_track.items()}
        for frame, per_track in nested.items()
        if start_frame <= int(frame) and (end_frame < 0 or int(frame) <= end_frame)
    }


def _drop_short_tracks(
    nested: Mapping[int, Mapping[int, float]],
    min_frames: int,
) -> dict[int, dict[int, float]]:
    """``nested`` without the tracks that hold a window on fewer than
    ``min_frames`` of its frames; frames left empty are dropped.

    A track's frames are counted in THIS map — after the frame window and any
    interface selection — so the signed metric counts its positive and negative
    windows together. ``min_frames <= 1`` keeps everything.
    """
    if min_frames <= 1:
        return {frame: dict(per_track) for frame, per_track in nested.items()}
    frames_held = Counter(track for per_track in nested.values() for track in per_track)
    long_enough = {track for track, n in frames_held.items() if n >= min_frames}
    kept: dict[int, dict[int, float]] = {}
    for frame, per_track in nested.items():
        survivors = {t: r for t, r in per_track.items() if t in long_enough}
        if survivors:
            kept[frame] = survivors
    return kept


def _merge_nested(
    a: dict[int, dict[int, float]],
    b: dict[int, dict[int, float]],
) -> dict[int, dict[int, float]]:
    """Union of two {frame: {track: rate}} dicts (signed = positive ∪ negative)."""
    out: dict[int, dict[int, float]] = {int(f): dict(m) for f, m in a.items()}
    for f, m in b.items():
        out.setdefault(int(f), {}).update({int(t): float(v) for t, v in m.items()})
    return out


def _filter_proximal(
    nested: dict[int, dict[int, float]],
    proximal: Mapping[tuple[int, int], bool],
) -> dict[int, dict[int, float]]:
    """Keep only (track, frame) entries flagged proximal — sign-independent."""
    return {
        fi: {tid: v for tid, v in tmap.items() if proximal.get((tid, fi), False)}
        for fi, tmap in nested.items()
    }


#: The window-metric frame table's columns, in the order they are written.
_FRAME_TABLE_COLUMNS = (
    "frame",
    "mean_growth_rate",
    "std_growth_rate",
    "count",
    "se_growth_rate",
)


def window_frame_table(
    nested: Mapping[Any, Mapping[Any, float]],
    channel: str,
    *,
    min_frames: int,
    start_frame: int,
    end_frame: int,
) -> pd.DataFrame | None:
    """One row per frame: the mean, SD, count and SE of that frame's window rates.

    ``nested`` is ``{frame: {trackID: rate}}``. The frame window is applied
    first, then the ``min_frames`` track-length rule. Each window counts once,
    unweighted; the SD of a frame holding a single window is 0.0, not NaN, and
    the SE is that SD over the square root of the count. None when nothing is
    left to tabulate.

    Args:
        nested: The window rates as `{frame: {trackID: rate}}`, in h⁻¹.
        channel: The channel's name, used only in the log lines.
        min_frames: The fewest frames a track must hold a window on, inside the frame
            window, to be kept; 1 or less keeps every track.
        start_frame: First absolute frame number kept (inclusive).
        end_frame: Last absolute frame number kept (inclusive); a negative value leaves
            the window open at the top.
    """
    windowed = _within_frame_window(nested, start_frame, end_frame)
    if windowed:
        windowed = _drop_short_tracks(windowed, min_frames)
    if not windowed:
        logger.warning(
            "%s: no windows left in the frame window with min_frames=%d",
            channel,
            min_frames,
        )
        return None

    frame_col: list[int] = []
    mean_col: list[float] = []
    sd_col: list[float] = []
    n_col: list[int] = []
    se_col: list[float] = []
    for frame in sorted(windowed):
        values = np.asarray(list(windowed[frame].values()), dtype=np.float64)
        n = int(values.size)
        if n == 0:
            continue
        spread = float(np.std(values, ddof=1)) if n >= 2 else 0.0
        frame_col.append(frame)
        mean_col.append(float(np.mean(values)))
        sd_col.append(spread)
        n_col.append(n)
        se_col.append(float(spread / np.sqrt(n)))
    if not frame_col:
        return None
    logger.info("%s: %d windows over %d frames", channel, sum(n_col), len(frame_col))
    return pd.DataFrame(
        {
            "frame": np.asarray(frame_col, dtype=np.int64),
            "mean_growth_rate": np.asarray(mean_col, dtype=np.float64),
            "std_growth_rate": np.asarray(sd_col, dtype=np.float64),
            "count": np.asarray(n_col, dtype=np.int64),
            "se_growth_rate": np.asarray(se_col, dtype=np.float64),
        },
        columns=list(_FRAME_TABLE_COLUMNS),
    )


def cell_number_frame_table(
    stats: Mapping[str, Any],
    settings: _TimeSettings,
    *,
    start_frame: int,
    end_frame: int,
    pos_num: int | None = None,
) -> pd.DataFrame | None:
    """The cell-number rate per frame, as a frame table the curves can draw.

    Same columns as :func:`window_frame_table` so the combine/plot path is shared:
    ``mean_growth_rate`` is the cell-number rate on that frame, ``count`` the cells
    on it, and ``std_growth_rate`` / ``se_growth_rate`` NaN — one population value
    per frame has no spread across windows. Plus ``biomass_rate`` (the whole
    channel's, drawn dashed beside it) and ``mean_cell_area_um2``.

    Args:
        stats: One channel's whole-channel statistics, as `read_window_rates` fills them
            (`frame_area`, `frame_cells`, `frame_window_sums`); missing keys read as
            empty.
        settings: The stage settings; its frame interval (`time_between_images_min`),
            window length (`min_image_number`), pixel size (µm) and recorded acquisition
            times are read.
        start_frame: First absolute frame number kept (inclusive).
        end_frame: Last absolute frame number kept (inclusive); a negative value leaves
            the window open at the top.
        pos_num: The position number whose recorded acquisition times are used; `None`
            (default) uses the nominal interval.
    """
    records = cell_number_series(
        stats.get("frame_area", {}),
        stats.get("frame_cells", {}),
        stats.get("frame_window_sums", {}),
        frame_interval_min=settings.time_between_images_min,
        window_frames=settings.min_image_number,
        frame_minutes=(
            settings.frame_minutes.get(pos_num) if pos_num is not None else None
        ),
    )
    records = [
        r
        for r in records
        if r["frame"] >= start_frame and (end_frame < 0 or r["frame"] <= end_frame)
    ]
    if not records:
        return None
    df = pd.DataFrame(records)
    px2 = float(settings.pixel_size_um) ** 2
    return pd.DataFrame(
        {
            "frame": df["frame"].astype(int),
            "mean_growth_rate": df["cell_number_rate"],
            "std_growth_rate": float("nan"),
            "count": df["n_cells"].astype(int),
            "se_growth_rate": float("nan"),
            "biomass_rate": df["biomass_rate"],
            "mean_cell_area_um2": df["mean_cell_area_px"] * px2,
        }
    )


# ---------------------------------------------------------------------------
# Channel resource lookup
# ---------------------------------------------------------------------------


def _channel_resources(
    pos_dir: Path,
    channel: str,
    split_token: str,
    *,
    log: logging.Logger | None = logger,
) -> SplitLineage | None:
    """The channel's lineage outputs for the split, or None if any is missing.

    Through the door (`split_lineage`); the handle's ``split`` is the folder's
    label as tracking wrote it. An empty *split_token* asks for the unsplit
    ``lineage/``. ``log=None`` looks without saying what is missing: the worker
    that reads the folder says it.
    """
    lin = split_lineage(pos_dir, channel, split_token or ROOT_SPLIT_TOKEN, log=log)
    if lin is None:
        if log is not None:
            log.warning("Missing lineage directory for %s in %s", channel, pos_dir)
        return None
    updated_csv, h5 = lin.updated_csv, lin.tracks_h5
    if not updated_csv.exists() or not h5.exists():
        if log is not None:
            log.warning(
                "Missing tracking outputs for %s in %s (updated_csv: %s, h5: %s)",
                channel,
                pos_dir,
                updated_csv.exists(),
                h5.exists(),
            )
        return None
    return lin


# ---------------------------------------------------------------------------
# Per-position processing
# ---------------------------------------------------------------------------


def _process_position_job(
    job: tuple[int, Path],
    settings: _TimeSettings,
    split_token: str,
    interface_scopes: tuple[str, ...],
    start_frame: int,
    end_frame: int,
    unselected: Mapping[str, str | Mapping[int, str] | None] | None = None,
) -> tuple[int, dict[str, Any] | None]:
    """Single-arg adapter so ``run_jobs_parallel`` can drive ``_process_position``.

    Module-level (picklable by reference) so the multi-process backends can ship it
    to a worker; returns ``(pos_num, result)`` for main-thread merge.
    """
    pos_num, pos_dir = job
    result = _process_position(
        pos_num,
        pos_dir,
        settings,
        split_token,
        interface_scopes=interface_scopes,
        start_frame=start_frame,
        end_frame=end_frame,
        unselected=unselected,
    )
    return pos_num, result


def _scope_metrics(
    pos_by_ch: Mapping[str, dict],
    neg_by_ch: Mapping[str, dict],
    channels: list[str],
    settings: _TimeSettings,
    *,
    pos_num: int,
    split_descriptor: str | None,
    start_frame: int,
    end_frame: int,
    stats_by_ch: Mapping[str, dict] | None,
) -> dict[str, dict[str, Any]]:
    """``{metric: {channel: frame table}}`` for one scope's windows.

    ``stats_by_ch`` (the whole channel's per-frame stats) adds the cell-number
    rate; an interface scope passes None — d ln N/dt needs a closed population.
    """
    channel_nested = {
        POSITIVE_METRIC: {ch: pos_by_ch.get(ch, {}) for ch in channels},
        SIGNED_METRIC: {
            ch: _merge_nested(pos_by_ch.get(ch, {}), neg_by_ch.get(ch, {}))
            for ch in channels
        },
    }
    # Keyed by the CHANNEL'S OWN NAME, never fixed slot keys.
    metrics_out: dict[str, dict[str, Any]] = {}
    for metric, chmap in channel_nested.items():  # the window-built metrics
        per_channel: dict[str, Any] = {}
        for ch_name in channels:
            df = window_frame_table(
                chmap.get(ch_name, {}),
                ch_name,
                min_frames=settings.min_frames,
                start_frame=start_frame,
                end_frame=end_frame,
            )
            if df is not None:
                df["position"] = pos_num
                if split_descriptor:
                    df["split_descriptor"] = split_descriptor
            per_channel[ch_name] = df
        metrics_out[metric] = per_channel
    if stats_by_ch is not None:
        cn_per_channel: dict[str, Any] = {}
        for ch_name in channels:
            df = cell_number_frame_table(
                stats_by_ch.get(ch_name, {}),
                settings,
                start_frame=start_frame,
                end_frame=end_frame,
                pos_num=pos_num,
            )
            if df is not None:
                df["position"] = pos_num
                if split_descriptor:
                    df["split_descriptor"] = split_descriptor
            cn_per_channel[ch_name] = df
        metrics_out[CELL_NUMBER_TIME_METRIC] = cn_per_channel
    return metrics_out


def _process_position(
    pos_num: int,
    pos_dir: Path,
    settings: _TimeSettings,
    split_token: str,
    *,
    interface_scopes: tuple[str, ...] = (),
    start_frame: int,
    end_frame: int,
    unselected: Mapping[str, str | Mapping[int, str] | None] | None = None,
) -> dict[str, Any] | None:
    """One position × split: per-frame curves for every scope.

    ``whole_chamber`` holds every window (and the cell-number rate); each scope
    in ``interface_scopes`` the windows of the cell-frames at the interface at
    its distance, from the ``proximity`` table through the shared door
    (``interface_verdicts`` — the one interface definition growth_analysis uses
    too). ``unselected`` names, per scope, the channel kept over
    the whole chamber, per position — the prototroph of a default
    ``interface_<R>um``, this position's own; a
    position it does not cover gets no rows in that scope. Returns
    ``{"scopes": {scope: metrics}, …}``.
    """
    unselected = unselected or {}

    # Process whichever channels are present and fail only if none is — a
    # monoculture is a design, not an error (2026-07-24). The NAMES come from the
    # config (`settings.channels`), never the literal pair.
    resources: dict[str, SplitLineage | None] = {
        ch: _channel_resources(pos_dir, ch, split_token) for ch in settings.channels
    }
    present = [ch for ch, res in resources.items() if res is not None]
    if not present:
        return None
    present_res = {ch: res for ch, res in resources.items() if res is not None}
    split_suffix, split_descriptor = build_split_suffix(
        {ch: res.split for ch, res in present_res.items()}
    )

    try:
        # read_window_rates returns (pos_nested, bad, neg_nested, …):
        # pos_nested is the ≥0 sliding-window filter, neg_nested the <0 windows.
        pos_by_ch: dict[str, dict] = {}
        neg_by_ch: dict[str, dict] = {}
        stats_by_ch: dict[str, dict] = {}
        for ch, res in present_res.items():
            _stats: dict = {}
            p_nested, _bad, n_nested, *_ = read_window_rates(
                str(res.updated_csv), stats=_stats
            )
            pos_by_ch[ch] = p_nested
            neg_by_ch[ch] = n_nested
            stats_by_ch[ch] = _stats

        scope_metrics = partial(
            _scope_metrics,
            settings=settings,
            pos_num=pos_num,
            split_descriptor=split_descriptor,
            start_frame=start_frame,
            end_frame=end_frame,
        )
        scopes_out: dict[str, dict[str, dict[str, Any]]] = {
            WHOLE_CHAMBER: scope_metrics(
                pos_by_ch,
                neg_by_ch,
                present,
                stats_by_ch=stats_by_ch,
            )
        }

        # Why no interface scope, if there is none. Reported by run() on the MAIN
        # thread: this runs in a worker, whose log lines never reach the console.
        interface_skipped: str | None = None
        if interface_scopes:
            pair = present[:2]
            if len(pair) < 2:
                interface_skipped = "single_channel"
            elif not all(has_track_rows(present_res[ch].raw_csv) for ch in pair):
                interface_skipped = "no_partner_tracks"
            else:
                distances = [interface_distance(s) for s in interface_scopes]
                unique = sorted(set(distances))
                verdicts = {
                    ch: interface_verdicts(
                        present_res[ch],
                        unique,
                        {d: _scope_cut(settings, d) for d in unique},
                    )
                    for ch in pair
                }
                if any(v is None for v in verdicts.values()):
                    interface_skipped = "no_proximity_table"
                else:
                    for scope, d in zip(interface_scopes, distances, strict=True):
                        kept_whole = resolve_unselected(unselected.get(scope), pos_num)
                        if kept_whole == NOT_IN_SCOPE:
                            continue  # no prototroph/auxotroph pair here
                        maps = {ch: (verdicts[ch] or {}).get(d) for ch in pair}
                        if any(m is None for m in maps.values()):
                            continue  # the table predates this distance
                        sel_pos: dict[str, dict] = {}
                        sel_neg: dict[str, dict] = {}
                        for ch in pair:
                            if ch == kept_whole:
                                # The default scope's prototroph: every window.
                                sel_pos[ch] = pos_by_ch.get(ch, {})
                                sel_neg[ch] = neg_by_ch.get(ch, {})
                                continue
                            # Verdicts are keyed by the ORIGINAL ids, windows by the
                            # jump gate's renumbered ones: translate for
                            # lookup.
                            vmap = rekey_by_source_track(
                                maps[ch] or {}, present_res[ch].updated_csv
                            )
                            sel_pos[ch] = _filter_proximal(pos_by_ch.get(ch, {}), vmap)
                            sel_neg[ch] = _filter_proximal(neg_by_ch.get(ch, {}), vmap)
                        scopes_out[scope] = scope_metrics(
                            sel_pos,
                            sel_neg,
                            pair,
                            stats_by_ch=None,
                        )

        whole = scopes_out[WHOLE_CHAMBER]
        logger.info(
            "%s: positive-only %s frames; signed %s; scopes %s",
            _shown(settings, pos_num),
            ", ".join(
                f"{ch}={_n_frames(whole[POSITIVE_METRIC].get(ch))}" for ch in present
            ),
            ", ".join(
                f"{ch}={_n_frames(whole[SIGNED_METRIC].get(ch))}" for ch in present
            ),
            ", ".join(scopes_out),
        )
        return {
            "scopes": scopes_out,
            "split_suffix": split_suffix,
            "split_descriptor": split_descriptor,
            "interface_skipped": interface_skipped,
        }
    except Exception:
        # RE-RAISE. Returning None here made a real failure indistinguishable from
        # a position with nothing to measure: the dispatcher already
        # classifies and reports per-job failures ([INV-25]).
        logger.exception("%s failed in growth_time_analysis", _shown(settings, pos_num))
        raise


def _n_frames(df: pd.DataFrame | None) -> int:
    return len(df) if df is not None else 0


def _result_has_data(result: dict[str, Any]) -> bool:
    """True if any whole-chamber metric produced a non-empty channel DataFrame."""
    whole = result.get("scopes", {}).get(WHOLE_CHAMBER, {})
    for per_channel in whole.values():
        if any(v is not None for v in per_channel.values()):
            return True
    return False


def _load_cm_map_for_positions(
    source_dir: Path, pos_nums: list[int], config: dict | None = None
) -> dict[int, Any] | None:
    """Position → Cm for the per-Cm curves, or None to skip them.

    Follows the fail-fast-on-partial-metadata contract, decided at
    the one door (``level_coverage``, ``_helpers/factors.py``). Dose
    dimension *wholly* absent → return None, skip per-Cm and
    emit only the pooled curve. Partly covered → raise
    ``PartialLevelCoverage``, which ``run()`` turns into ``rc=1``.

    That last part CHANGED 2026-08-23 (user decision): this
    runner used to warn and fall back to the pooled curve where the other six
    consumers returned rc=1. A pooled view computed over a partly-covered sheet
    is exactly the silent pooling of an unbound ``group_by``, so the
    variation was drift, not design.
    """
    # `build_group_map` reads the sample sheet, never the derived
    # cm_concentrations.csv: gating on that file's existence once skipped every
    # per-level curve on an experiment with a perfectly good axis.
    try:
        full = build_group_map(source_dir, config)
    except Exception as exc:  # noqa: BLE001 - besteffort
        logger.warning(
            "Could not resolve the grouping axis (%s); skipping the per-level curves",
            exc,
        )
        return None
    analysed = set(pos_nums)
    coverage = level_coverage(pos_nums, full)
    if coverage.status == "ungrouped":
        logger.info(
            "No level mapping for analysed positions; skipping per-level curves"
        )
        return None
    if coverage.status == "partial":
        raise PartialLevelCoverage(
            coverage.missing,
            group_axis(source_dir, config),
            extra="A dose-pooled curve over a partly-covered sheet would "
            "silently drop them.",
        )
    return {p: full[p] for p in analysed}


def _resolve_positions(
    settings: _TimeSettings,
    config: Mapping[str, Any],
    tracking_root: Path,
    *,
    test: bool,
) -> tuple[list[tuple[int, Path]], dict[int, Any] | None]:
    """The positions a run analyses and their levels — ONE door for `run` and
    `verify` ([INV-11]). The level map is resolved BEFORE the test reduction,
    because it is what tells test mode which positions to keep.
    Raises ``PartialLevelCoverage`` like ``_load_cm_map_for_positions``.

    The verifier used to fingerprint every configured position's tables while
    a test run recorded only the ones it kept, so every test-mode record read
    "inputs changed".
    """
    positions = _discover_tracking_positions(
        tracking_root, settings.positions or None, config=config
    )
    cm_map = _load_cm_map_for_positions(
        settings.source_directory, [p for p, _ in positions], dict(config)
    )
    if test:
        # The one door, shared with growth_analysis: the same positions, and
        # ≥ 2 levels where the experiment has them, so the dose stages that
        # read a test-mode table have a control to compare against.
        positions = test_scope_positions(
            positions, test=True, level_of=cm_map, key=lambda entry: entry[0]
        )
        kept = {p for p, _ in positions}
        if cm_map:
            cm_map = {p: lvl for p, lvl in cm_map.items() if p in kept}
    return positions, cm_map


# ---------------------------------------------------------------------------
# Plotting
# ---------------------------------------------------------------------------


#: Legend text of the dashed whole-channel biomass-weighted curve.
_BIOMASS_LEGEND = "biomass-weighted, whole channel (dashed)"


def _channel_look(expt_config: str, channel: str) -> tuple[str, str]:
    """``(colour, display label)`` of ``channel`` under ``expt_config``, both
    from the one door (`channel_style`, `channel_colour`): a channel the table
    does not name takes the door's fallback, not a local blue."""
    labels, colours = channel_style(expt_config)
    return channel_colour(colours, channel), labels.get(str(channel).lower(), channel)


class _Shading(NamedTuple):
    """The shared disturbances a split's figures shade, and the fit's window length."""

    frames: tuple[int, ...]
    window_len: int


_DISTURBANCE_LEGEND = "Shared disturbance"


def _shade_disturbances(ax: Any, frames: Any, shading: _Shading | None) -> str | None:
    """Shade each shared disturbance behind the curves drawn over *frames*, and give
    the note that says what it is; None when none is shaded.

    A point sits on its window's middle frame, so the windows drawn over *frames*
    reach half a window past them: a disturbance is shaded when one of them can hold
    it, which is when the split does.
    """
    if shading is None or not len(frames):
        return None
    before, after = (
        shading.window_len - 1 - shading.window_len // 2,
        (shading.window_len // 2 - 1),
    )
    lo, hi = min(frames) - after, max(frames) + before
    shaded = [f for f in shading.frames if lo <= f <= hi]
    for i, f in enumerate(shaded):
        ax.axvspan(
            f - 0.5,
            f + 0.5,
            color="#ff5a1f",
            alpha=0.18,
            linewidth=0,
            zorder=0,
            label=_DISTURBANCE_LEGEND if i == 0 else None,
            gid="shared-disturbance",
        )
    if not shaded:
        return None
    # The share that defines the mark, in a few words. The frames are where the
    # band sits on the frame axis: listed, they pushed an interface figure's foot,
    # which also names the scope's cells, past the budget. What a point near the
    # band can hold is the wiki's How to interpret.
    share = disturbance_rule()["disturbance_share"]
    return f"Shaded: cell size or background jumped, ≥ {share:.0%} of positions"


def _style_and_save(
    fig: Figure,
    ax: Any,
    out_path: Path,
    *,
    metric: str,
    title: str,
    note: str | None = None,
) -> None:
    """The finishing shared by both curve figures: style, y = 0, legend, foot note,
    save."""
    ax.axhline(0.0, color="grey", linestyle="--", alpha=0.7)
    _apply_plot_style(ax, xlabel="Frame", ylabel=metric_label(metric), title=title)
    if ax.get_legend_handles_labels()[0]:
        ax.legend(fontsize=9)
    fig.tight_layout()
    with active_footnote(wrap_footnote(fig, note)):
        _save_figure_atomic(fig, out_path, dpi=PLOT_DPI, bbox_inches="tight")


def _draw_position_curve(
    table: pd.DataFrame | None,
    output_path: Path,
    *,
    channel: str,
    expt_config: str,
    position: int | None,
    scope_text: str = "",
    metric: str = SIGNED_METRIC,
    position_label: str | None = None,
    shading: _Shading | None = None,
) -> None:
    """One position's curve for one channel: the per-frame mean, with ±1 SD of
    that frame's windows as a band, named in the legend — or, for
    the cell-number rate, the whole channel's biomass-weighted rate dashed
    beside it and no band."""
    if table is None or table.empty:
        logger.warning(
            "No frames to draw for %s at %s", channel, position_label or position
        )
        return
    colour, label = _channel_look(expt_config, channel)
    fig = Figure(figsize=(12, 8))
    ax = fig.add_subplot(1, 1, 1)
    frames = table["frame"]
    mean = table["mean_growth_rate"]
    ax.plot(
        frames,
        mean,
        color=colour,
        linewidth=2.5,
        label=f"{label} (n={int(table['count'].sum())})",
    )
    if metric == CELL_NUMBER_TIME_METRIC and "biomass_rate" in table.columns:
        ax.plot(
            frames,
            table["biomass_rate"],
            "--",
            color=colour,
            linewidth=1.5,
            label=f"{label}, {_BIOMASS_LEGEND}",
        )
    else:
        spread = table["std_growth_rate"]
        ax.fill_between(
            frames,
            mean - spread,
            mean + spread,
            color=colour,
            alpha=0.2,
            label="± SD of the frame's windows",
        )
    where = (
        f" — {position_label or display_position_number(None, position)}"
        if position is not None
        else ""
    )
    _style_and_save(
        fig,
        ax,
        output_path,
        metric=metric,
        title=(
            f"{metric_label(metric, units=False)} over time{scope_text}"
            f"{where} — {label}"
        ),
        note=_shade_disturbances(ax, frames, shading),
    )


# ---------------------------------------------------------------------------
# Combine / aggregate results
# ---------------------------------------------------------------------------

#: A per-position file's name: ``PosNN_…`` or a chamber's ``PosNN-kk_…``.
_POS_IN_NAME = re.compile(r"^(Pos\d+(?:-\d+)?)_")


def _is_out_of_scope_position(path: Path, *, in_scope: set[int] | None) -> bool:
    """True when *path* is a per-position file for a position this run did not run.

    The out-of-scope guard for :func:`_clear_stale_outputs`.
    A file that names no position — the aggregates and pooled curves — is this
    run's to rewrite and is never kept back. ``in_scope=None`` means the caller
    did not narrow anything, so nothing is out of scope.
    """
    if in_scope is None:
        return False
    m = _POS_IN_NAME.match(path.name)
    if m is None:
        return False
    return _parse_position_index(m.group(1)) not in in_scope


def _combine_axis(source_dir: Path, config: Mapping[str, Any], positions: list) -> Any:
    """The axis the combined figures are labelled after, pooled runs included."""
    try:
        axis, _ = group_map_or_pooled(source_dir, dict(config), positions)
    except (GroupingUnavailable, ValueError, OSError):
        return group_axis(source_dir, dict(config))
    return axis


def _axis_text(axis: Any) -> str:
    """The axis as a level's label names it."""
    return axis.label if axis is not None and axis.label else "Cm"


def _scope_title(scope: str) -> str:
    """The scope in a title: nothing for the whole chamber, else the distance.
    Which cells each channel keeps is the foot's scope caption, stamped by the
    `active_scope` block `_write_scope_outputs` draws in."""
    if not is_interface_scope(scope):
        return ""
    d = f"{interface_distance(scope):g} µm"
    if selects_both_channels(scope):
        return f" (interface, both strains, {d})"
    return f" (interface {d})"


def _write_scope_outputs(
    results: dict[int, dict[str, Any]],
    out_dir: Path,
    expt_config: str,
    scope: str,
    level_map: Mapping[int, Any] | None = None,
    axis: GroupAxis | None = None,
    in_scope_positions: set[int] | None = None,
    sparse_pairs: frozenset[tuple[int, str]] = frozenset(),
    *,
    split_token: str | None = None,
    declared: Mapping[int, str] | None = None,
    identity: Mapping[str, Any] | None = None,
    left_out: tuple[tuple[str, str], ...] = (),
    labels: Mapping[int, str] | None = None,
    shading: _Shading | None = None,
    record_dir: Path | None = None,
    figures: FigureQueue,
) -> None:
    """Every table of one (scope, split) directory, its figures queued on *figures*.

    The tables are written here; each figure is added to ``figures`` under this
    scope's context and exists once the caller has drawn the queue
    (`FigureQueue.draw_all`), which it does before anything lists the directory.

    ``labels`` (`chamber_labels`) names a chamber ``PosNN-kk`` on its figures.
    Every figure is drawn under `active_scope`, so an interface figure's foot
    names the cells it shows, and for ``interface_<R>um`` the channel kept over
    the whole chamber, by its legend label; ``record_dir`` is the
    ``Growth_rates_analysis/`` directory whose ``growth_scopes.json`` names that
    channel (`None`: the caption says "partner").

    Clears this runner's previous outputs there first — sparing the per-position
    files of positions this run did not attempt — then writes each metric in
    ``TIME_METRICS`` order. ``sparse_pairs`` (the declared positions among
    them) are left out of the per-level curves only (see
    ``_write_metric_outputs``); ``declared`` footnotes those curves. ``shading`` is
    drawn on every figure (`_shade_disturbances`).
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    _clear_stale_outputs(
        out_dir,
        _OUTPUT_GLOBS,
        keep=partial(_is_out_of_scope_position, in_scope=in_scope_positions),
    )
    scope_suffix = scope_file_suffix(scope)
    # From the split TOKEN, as the directory is.
    aggregate_suffix = scope_suffix + split_file_suffix(split_token)
    scope_text = _scope_title(scope)
    with active_scope(
        scope,
        record_dir=record_dir,
        legend=lambda ch: _channel_look(expt_config, ch)[1],
    ):
        for metric in TIME_METRICS:
            _write_metric_outputs(
                results,
                metric,
                out_dir,
                expt_config,
                scope_text,
                scope_suffix,
                aggregate_suffix,
                level_map,
                axis,
                sparse_pairs,
                declared,
                identity=identity,
                left_out=left_out,
                labels=labels,
                shading=shading,
                figures=figures,
            )


def _levels_present(level_map: Mapping[int, Any], positions: Any) -> list[Any]:
    """The distinct levels of the positions that produced results — sorted, or
    in the map's own order when the levels do not sort (mixed types)."""
    produced = set(positions)
    distinct = list(
        dict.fromkeys(level for pos, level in level_map.items() if pos in produced)
    )
    try:
        return sorted(distinct)
    except TypeError:
        return distinct


def _write_metric_outputs(
    results: dict[int, dict[str, Any]],
    metric: str,
    out_dir: Path,
    expt_config: str,
    scope_text: str,
    scope_suffix: str,
    aggregate_suffix: str,
    level_map: Mapping[int, Any] | None = None,
    axis: GroupAxis | None = None,
    sparse_pairs: frozenset[tuple[int, str]] = frozenset(),
    declared: Mapping[int, str] | None = None,
    *,
    identity: Mapping[str, Any] | None = None,
    left_out: tuple[tuple[str, str], ...] = (),
    labels: Mapping[int, str] | None = None,
    shading: _Shading | None = None,
    figures: FigureQueue | None = None,
) -> None:
    """One metric's files: per position × channel, per channel, pooled and per level.

    With ``figures``, the tables are written and each figure is queued there for the
    caller to draw; without, the figures are drawn before this returns, and the first
    one that cannot be drawn raises.
    """
    queue = FigureQueue() if figures is None else figures
    _queue_metric_outputs(
        results,
        metric,
        out_dir,
        expt_config,
        scope_text,
        scope_suffix,
        aggregate_suffix,
        level_map,
        axis,
        sparse_pairs,
        declared,
        identity=identity,
        left_out=left_out,
        labels=labels,
        shading=shading,
        figures=queue,
    )
    if figures is None:
        queue.draw_all()
        queue.raise_first_failure()


def _queue_metric_outputs(
    results: dict[int, dict[str, Any]],
    metric: str,
    out_dir: Path,
    expt_config: str,
    scope_text: str,
    scope_suffix: str,
    aggregate_suffix: str,
    level_map: Mapping[int, Any] | None,
    axis: GroupAxis | None,
    sparse_pairs: frozenset[tuple[int, str]],
    declared: Mapping[int, str] | None,
    *,
    identity: Mapping[str, Any] | None,
    left_out: tuple[tuple[str, str], ...],
    labels: Mapping[int, str] | None,
    shading: _Shading | None,
    figures: FigureQueue,
) -> None:
    """`_write_metric_outputs`' body: one metric's tables, its figures queued.

    A figure job carries the rows it draws and nothing else: one position's
    per-frame table for a position curve, the per-frame tables of the positions
    pooled for a pooled curve.

    Each position × channel gets a curve and each channel a combined table. One curve
    pools every position, and one is drawn per level. ``labels`` (`chamber_labels`)
    names a chamber's curve ``PosNN-kk``. The pooled group is (channel, cell type)
    (`experiment_cell_group`), which is the channel itself except on a plate
    mixing orientations.

    A ``(position, channel)`` in ``sparse_pairs`` is not a replicate of its level and is
    left out of the PER-LEVEL curves only. ``drop_sparse_channels``
    decides it by ``growth_analysis.min_cells_per_frame``. Its own curve, the combined
    table and the curve over every position keep it, because none of them is a level
    statistic. A position the user DECLARED excluded is in ``sparse_pairs``
    too, and each per-level figure names it (``declared``).
    """
    # {channel: [(position, table)]}, channels first-seen, positions ascending —
    # keyed by the channel's own name, never a fixed pair.
    by_channel: dict[str, list[tuple[int, pd.DataFrame, str]]] = {}
    mixed = mixed_channels(identity)
    for position in sorted(results):
        entry = results[position]
        position_suffix = scope_suffix + (entry.get("split_suffix") or "")
        for channel, table in (entry.get("metrics", {}).get(metric) or {}).items():
            if table is None or table.empty:
                continue
            group = experiment_cell_group(identity, position, channel, mixed)
            by_channel.setdefault(group, []).append((position, table, str(channel)))
            figures.add(
                _draw_position_curve,
                table,
                apply_suffix_to_path(
                    out_dir
                    / (
                        name_with_metric(f"{position_name(position)}_{channel}", metric)
                        + ".png"
                    ),
                    position_suffix,
                ),
                channel=channel,
                expt_config=expt_config,
                position=position,
                scope_text=scope_text,
                metric=metric,
                position_label=(labels or {}).get(int(position)),
                shading=shading,
            )
    if not by_channel:
        return

    for channel, entries in by_channel.items():
        table = pd.concat([t for _, t, _c in entries]).reset_index(drop=True)
        table = table.sort_values(["position", "frame"], kind="stable")
        save_csv_atomic(
            out_dir
            / (
                name_with_metric(f"all_positions_{channel}", metric)
                + aggregate_suffix
                + ".csv"
            ),
            table,
            index=False,
        )

    draw = partial(
        figures.add,
        _draw_pooled_curve,
        expt_config=expt_config,
        scope_text=scope_text,
        metric=metric,
        shading=shading,
    )
    draw(
        {ch: [t for _, t, _c in entries] for ch, entries in by_channel.items()},
        out_dir / (name_with_metric("pooled", metric) + aggregate_suffix + ".png"),
        subtitle="all positions",
    )

    if level_map is None:
        return
    axis_text = _axis_text(axis)
    for level in _levels_present(level_map, results):
        members = {pos for pos, lvl in level_map.items() if lvl == level}
        at_level = {
            ch: [
                t
                for pos, t, fluor in entries
                if pos in members and (pos, fluor) not in sparse_pairs
            ]
            for ch, entries in by_channel.items()
        }
        at_level = {ch: tables for ch, tables in at_level.items() if tables}
        if not at_level:
            continue
        stem = f"pooled_{axis_slug(axis)}_{factor_token(level)}"
        with active_exclusions(declared, left_out):
            draw(
                at_level,
                out_dir / (name_with_metric(stem, metric) + aggregate_suffix + ".png"),
                subtitle=level_label(level, prefix=axis_text),
            )


def _draw_pooled_curve(
    tables_by_channel: Mapping[str, list[pd.DataFrame]],
    out_path: Path,
    *,
    expt_config: str,
    scope_text: str,
    metric: str,
    subtitle: str,
    shading: _Shading | None = None,
) -> None:
    """The curve over a set of positions, per channel, each position weighted
    equally on every frame.

    The band is ±1 SD ACROSS POSITIONS (the spread of the per-position means),
    one definition for every metric, and the legend says so with the number of
    positions. It is not a confidence interval: positions are media-coupled
    technical replicates and single-experiment statistics are descriptive. The
    window metrics used to draw the mean of each position's within-frame SD (a
    spread of single windows, far wider) under the same unlabelled band
    (user decision 2026-10-15). One position draws no band. Writes a
    figure even with no tables — whether to call it is the caller's decision.
    """
    fig = Figure(figsize=(14, 8))
    ax = fig.add_subplot(1, 1, 1)
    cell_number = metric == CELL_NUMBER_TIME_METRIC
    for channel, tables in tables_by_channel.items():
        if not tables:
            continue
        per_frame = pd.concat(tables).groupby("frame", sort=True)
        curve = per_frame["mean_growth_rate"].mean()
        half_width = per_frame["mean_growth_rate"].std()
        colour, label = _channel_look(expt_config, channel)
        if cell_number and "biomass_rate" in tables[0].columns:
            biomass = per_frame["biomass_rate"].mean()
            ax.plot(
                biomass.index,
                biomass.to_numpy(),
                "--",
                color=colour,
                linewidth=1.5,
                label=f"{label}, {_BIOMASS_LEGEND}",
            )
        ax.plot(curve.index, curve.to_numpy(), color=colour, linewidth=2.5, label=label)
        if len(tables) >= 2:
            ax.fill_between(
                curve.index,
                (curve - half_width).to_numpy(),
                (curve + half_width).to_numpy(),
                color=colour,
                alpha=0.2,
                label=f"{label}: ± SD across positions (n = {len(tables)})",
            )
    _style_and_save(
        fig,
        ax,
        out_path,
        metric=metric,
        title=f"{metric_label(metric, units=False)} over time{scope_text} — {subtitle}",
        note=_shade_disturbances(
            ax,
            [
                f
                for tables in tables_by_channel.values()
                for t in tables
                for f in t["frame"]
            ],
            shading,
        ),
    )


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------


def _split_order(
    config: Mapping[str, Any], settings: _TimeSettings, tracking_root: Path
) -> tuple[list[str], list[str]]:
    """The splits a run analyses, and the stale tracking folders it leaves alone.

    One door for `run` and `verify_growth_time_analysis_outputs` ([INV-11]). A
    ``growth_time_analysis.selected_splits`` selection is taken as it stands.
    Without one, the splits come from the tracking tree, and while
    ``splits.split_ranges`` declares splits a folder of an undeclared split (a
    renamed one) and the channel root (the unsplit run from before splits were
    added) are named as stale, not analysed. Raises ``ValueError`` on
    a split declaration two folders would share.
    """
    return analysis_split_run_order(
        tracking_root,
        declared=[name for name, _s, _e in _resolve_split_ranges(config)],
        selected_splits=settings.selected_splits,
        positions=settings.positions or None,
        # The channels this experiment holds a strain in, never the
        # literal pair — which discovered nothing on a Phase-only experiment.
        channels=growth_channels(config),
        excludes=CHANNEL_SPLIT_EXCLUDES,
    )


def run(
    config: Mapping[str, Any],
    *,
    test: bool = False,
    progress_callback: ProgressCallback | None = None,
) -> StageResult:
    """Growth-rate time series per analysis scope, split by split.

    Without `growth_time_analysis.selected_splits`, while `splits.split_ranges` declares
    splits, a lineage folder of a split it does not declare (a renamed split) and
    the unsplit root (from before splits were added) are named in the message and
    `details["stale_split_folders"]`, not analysed.

    A split whose records match what it would be computed from now is skipped and its
    files stay untouched; `details["splits_reused"]` names it, and every
    other entry of `details` covers it as if it had run. ``--force`` and test mode
    skip nothing.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`);
            `paths.source_directory`, the `growth_time_analysis` and `growth_analysis`
            sections, the factors and the replicate gate are read.
        test: Test mode (`--test`): the positions `growth_analysis --test` takes and at
            most `TEST_MAX_FRAMES` frames after each split's first, under
            `Growth_rates_analysis/Verifications/<scope>/time_analysis/`.
        progress_callback: Called with each progress message (one string) on the driver;
            `None` sends them to the log at INFO instead.
    """
    try:
        settings = _build_settings(config)
    except Exception as exc:  # noqa: BLE001 - besteffort
        return StageResult("growth_time_analysis", 1, f"Config error: {exc}", {})

    tracking_root = _resolve_tracking_root(settings.source_directory)
    if tracking_root is None:
        return StageResult(
            "growth_time_analysis",
            1,
            f"Could not locate Tracking outputs under {settings.source_directory}",
            {},
        )

    positions = _discover_tracking_positions(
        tracking_root, settings.positions or None, config=config
    )
    if not positions:
        return StageResult(
            "growth_time_analysis", 1, "No positions available for processing", {}
        )

    try:
        split_order, stale_folders = _split_order(config, settings, tracking_root)
    except ValueError as exc:
        return StageResult("growth_time_analysis", 1, str(exc))
    # Folders of splits the config no longer declares (a renamed split, the
    # pre-split root): named, never analysed.
    stale_note = stale_split_note(stale_folders)
    if stale_note:
        _emit(progress_callback, stale_note.strip())

    # Position → level for the per-level curves; None (skip per-level) when the
    # dimension is wholly absent; partial coverage raises, and the stage returns rc=1
    # before writing anything. Resolved BEFORE the test reduction, because it
    # is what tells test mode which positions to keep — it used to be
    # skipped outright under `test`, on the premise that one position carries no
    # per-level signal, which made the premise true. [INV-11] One door for run and
    # verify (`_resolve_positions`), the test reduction included.
    try:
        positions, cm_map = _resolve_positions(
            settings, config, tracking_root, test=test
        )
    except PartialLevelCoverage as exc:
        return StageResult("growth_time_analysis", 1, str(exc))
    # The biomass and cell-number rates read each cell's area off the lineage
    # table: one built without its cell properties is refused by name, before
    # anything is written.
    refusal = _cell_props_refusal(config, list(positions), split_order)
    if refusal:
        return StageResult("growth_time_analysis", 1, refusal)

    if test:
        _emit(
            progress_callback,
            f"Test mode: processing {len(positions)} position(s) "
            f"({display_position_list(config, [p for p, *_ in positions])}), "
            f"at most each split's first frame and the {TEST_MAX_FRAMES} frames "
            "after it",
        )
    run_inputs = _run_inputs(config, settings, positions, cm_map)
    scopes = run_inputs.scopes
    interface_scopes = tuple(s for s in scopes if is_interface_scope(s))
    unselected = {s: _unselected(settings, s) for s in interface_scopes}
    scope_gaps = interface_scope_gaps(
        config, settings.source_directory / ANALYSIS_DIR_NAME, [p for p, _ in positions]
    )
    if scope_gaps:
        _emit(progress_callback, scope_gaps)
    redo_all = test or force_recompute(config)
    splits_reused: list[str] = []
    declared_excluded = log_declared_exclusions(settings.gate, "growth_time_analysis")
    any_success = False
    splits_with_data = 0
    positions_ok = 0
    positions_failed = 0
    # positions_ok/failed count position×split pairs, so "3 failed" in a 3-split run
    # can mean one position missing from every split — useless for telling the user
    # what was lost. Track which positions produced data at least once instead.
    positions_with_data: set[int] = set()
    # Real worker exceptions (run_jobs_parallel failures) — distinct from a
    # position that simply produced no data for a split. Per the growth-cluster
    # contract (mirrors GA1): real exceptions fail the stage; "no data" does not.
    exec_failures = 0
    key_plots: list[str] = []
    #: {scope: splits that produced output}, against the ones asked for — the
    #: run-level record the verifier needs to tell a DELETED split directory from
    #: a split that legitimately had no data.
    splits_written: dict[str, list[str]] = {s: [] for s in scopes}
    #: {split: position × channel left out of the per-level curves} and why the
    #: gate could not run where it could not — named in `details`.
    sparse_excluded: dict[str, list[str]] = {}
    sparse_notes: dict[str, str] = {}
    #: {split: position x channel left out ONLY because its prototroph /
    #: auxotroph partner is below the gate}.
    coupled_excluded: dict[str, list[str]] = {}

    for split_token in split_order:
        split_label = describe_split_token(split_token)  # a dict key, not log text
        split_text = split_log_phrase(split_token)
        split_cap = split_log_phrase(split_token, capital=True)
        # Decided before any work, from what the split would be computed from now
        # ([INV-21]); a cut the config no longer names stops the stage here.
        try:
            job = _split_job(config, settings, run_inputs, split_token, test=test)
        except ValueError as exc:
            return StageResult("growth_time_analysis", 1, str(exc))
        decision = _split_decision(job, force=redo_all)
        log_resume_decision(f"growth rate over time, {split_text}", decision)
        results: dict[int, dict[str, Any]] = {}
        failures: list = []
        if decision.complete:
            # What its workers found, from the record they left: the rest of the
            # report below is worked out the same way as for a split that ran.
            record = read_job_manifest(job.records[WHOLE_CHAMBER].output_dir) or {}
            with_data = {int(p) for p in record.get(_WITH_DATA, ())}
            interface_skipped = dict(record.get(_NO_INTERFACE, {}))
            splits_reused.append(split_label)
        else:
            _emit(
                progress_callback,
                f"Growth rate over time: {split_text}, {len(positions)} position(s)",
            )

            # Positions are independent (each reads its own lineage CSVs/HDF5 and
            # returns a result dict). The heavy work is GIL-bound pandas density/stats,
            # so the default native backend gives true multi-process speedup with RAM
            # admission; the worker (_process_position) draws nothing. The figures
            # are queued by _write_scope_outputs and drawn below, one dispatch a split.
            result_list, failures = run_jobs_parallel(
                list(positions),
                partial(
                    _process_position_job,
                    settings=settings,
                    split_token=split_token,
                    interface_scopes=interface_scopes,
                    start_frame=job.start_frame,
                    end_frame=job.end_frame,
                    unselected=unselected,
                ),
                config=config,
                ram_per_job_bytes=_DEFAULT_RAM_PER_JOB_BYTES,
                progress_callback=progress_callback,
                dashboard_title=f"growth_time_analysis · {split_token}",
            )
            results = {p: r for p, r in result_list if r and _result_has_data(r)}
            for failed, exc in failures:
                logger.error(
                    "%s failed in growth_time_analysis: %s",
                    display_position_number(config, failed[0]),
                    exc,
                )
            exec_failures += len(failures)
            with_data = set(results)
            interface_skipped = {}
            for p, r in sorted(results.items()):
                if r.get("interface_skipped"):
                    interface_skipped.setdefault(
                        str(r["interface_skipped"]), []
                    ).append(p)
        positions_ok += len(with_data)
        positions_failed += len(positions) - len(with_data)
        positions_with_data |= with_data

        if not with_data:
            logger.warning("No valid results for %s", split_text)
            continue

        # Reported here, on the main thread: the worker's log lines never reach
        # the console, so a worker-side note would be invisible.
        for reason, pos_list in sorted(interface_skipped.items()):
            logger.warning(
                "%s: no interface curves for %s (%s)",
                split_cap,
                display_position_list(config, sorted(pos_list)),
                reason,
            )

        sparse = job.sparse
        report_coupled(
            logger,
            f"Growth-time analysis, {split_text}",
            split_label,
            sparse.verdict,
            coupled_excluded,
            sparse_notes,
        )
        if sparse.verdict.dropped:
            logger.warning(
                "%s: left %d sparse position/channel(s) out of the "
                "per-level curves (%s): %s",
                split_cap,
                len(sparse.verdict.dropped),
                sparse.verdict.reason,
                ", ".join(sparse.verdict.dropped),
            )
            sparse_excluded[split_label] = list(sparse.verdict.dropped)
        note_sparse(logger, split_cap, split_label, sparse.verdict, sparse_notes)

        by_scope = {
            scope: {
                p: {
                    "metrics": r["scopes"][scope],
                    "split_suffix": r.get("split_suffix"),
                    "split_descriptor": r.get("split_descriptor"),
                }
                for p, r in results.items()
                if scope in r.get("scopes", {})
            }
            for scope in scopes
        }
        # Every record goes before the first file it vouches for is replaced: a
        # run killed part-way leaves a split the next run redoes.
        for scope, scope_results in by_scope.items():
            if scope_results:
                job_manifest_path(job.records[scope].output_dir).unlink(missing_ok=True)
        # The tables are written scope by scope and every figure of the split is
        # queued, then drawn in one dispatch: a worker process imports this module
        # before its first figure, so a dispatch per scope would pay that per scope.
        figures = FigureQueue()
        for scope, scope_results in by_scope.items():
            output_root = job.records[scope].output_dir
            if scope_results:
                output_root.mkdir(parents=True, exist_ok=True)
                _write_scope_outputs(
                    scope_results,
                    output_root,
                    settings.expt_config,
                    scope,
                    cm_map,
                    run_inputs.axis,
                    in_scope_positions={p for p, _ in positions},
                    sparse_pairs=sparse.pairs,
                    split_token=split_token,
                    declared=settings.gate.excluded,
                    identity=run_inputs.identity,
                    left_out=left_out_items(sparse, settings.gate),
                    labels=settings.gate.labels,
                    shading=_Shading(job.disturbed_frames, settings.min_image_number),
                    # The real tree's record, under --test too (as `scopes`).
                    record_dir=settings.source_directory / ANALYSIS_DIR_NAME,
                    figures=figures,
                )
        # Every figure is in place before a file list or a record is made below. A
        # figure that cannot be drawn raises here, as it did when the driver drew
        # it, with no record written for the split.
        figures.draw_all(
            config=config,
            progress_callback=progress_callback,
            title=f"growth_time_analysis figures · {split_token}",
        )
        figures.raise_first_failure()
        for scope, scope_results in by_scope.items():
            output_root, inputs, params = job.records[scope]
            if not scope_results and not decision.complete:
                continue
            # What this split holds — the combine cleared the stale ones first.
            # The whole chamber's only: the notification carries key plots, and one
            # set per scope quadrupled it past Telegram's rate limit (measured).
            if scope == WHOLE_CHAMBER:
                key_plots.extend(
                    str(p) for p in sorted(output_root.glob("pooled*.png"))
                )
            splits_written[scope].append(split_token)
            # No record over a position that failed: the next run redoes the split
            # rather than reuse curves that lack it.
            if decision.complete or failures:
                continue
            # The record THIS run wrote, beside the outputs it describes:
            # inputs, frame window and scope, fingerprinted.
            write_job_manifest(
                output_root,
                stage="growth_time_analysis",
                job=f"{scope}/{split_token}",
                stamp_code=True,
                outputs=sorted(
                    pth
                    for pattern in ("all_positions_*.csv", "*pooled*.png", "Pos*.png")
                    for pth in output_root.glob(pattern)
                ),
                inputs=inputs,
                params=params,
                extra={
                    "provenance": PROVENANCE_SCOPE,
                    "start_frame": int(job.start_frame),
                    "end_frame": int(job.end_frame),
                    # Lineage's own tables under the curves: a study reader leaves
                    # them out once one is rebuilt.
                    POOLED_LINEAGE_KEY: pooled_lineage_record(
                        settings.source_directory, job.lineage_tables
                    ),
                    **(
                        {PROXIMITY_FINGERPRINTED: True}
                        if is_interface_scope(scope)
                        else {}
                    ),
                    # Not recomputable without the workers; read back when the
                    # split is reused.
                    **(
                        {
                            _WITH_DATA: sorted(with_data),
                            _NO_INTERFACE: interface_skipped,
                        }
                        if scope == WHOLE_CHAMBER
                        else {}
                    ),
                },
            )
        splits_with_data += 1
        any_success = True
        if not decision.complete:
            logger.info(
                "Completed growth rate over time for %s (%s positions)",
                split_text,
                len(results),
            )

    # The run-level record per scope, written last: which requested splits
    # produced output there.
    for scope in scopes:
        write_job_manifest(
            _time_root(settings.source_directory, scope, test=test),
            stage="growth_time_analysis",
            job="__run__",
            outputs=[],
            inputs=[],
            params=None,
            extra={
                "provenance": PROVENANCE_SCOPE,
                "splits_written": splits_written[scope],
                "splits_empty": [
                    t for t in split_order if t not in splits_written[scope]
                ],
            },
            name=RUN_RECORD_NAME,
        )

    verification = verify_growth_time_analysis_outputs(config, test=test)

    if not any_success:
        return StageResult(
            "growth_time_analysis",
            1,
            "Growth rate over time analysis produced no output for any "
            "position/split." + stale_note,
            {
                "positions_ok": positions_ok,
                "positions_failed": positions_failed,
                "splits_with_data": splits_with_data,
                "stale_split_folders": stale_folders,
                "verification": verification,
            },
        )

    # A real worker exception fails the stage even when other positions
    # succeeded (growth-cluster contract; "no data" positions don't).
    rc = 1 if exec_failures else 0
    # As in growth_analysis: the ask is the configured set (a position with no
    # Tracking/PosNN/ dir never even reaches `positions`), except in test mode
    # where the reduction is deliberate.
    discovered_ids = [p for p, _ in positions]
    requested_ids = (
        discovered_ids
        if test
        else sorted(set(discovered_ids) | set(settings.positions or []))
    )
    positions_missing = report_positions_without_data(
        requested_ids, positions_with_data, callback=progress_callback, config=config
    )
    msg = (
        f"Growth rate over time complete: {splits_with_data} split(s), "
        f"{positions_ok} position(s) OK"
    )
    if splits_reused:
        msg += (
            f"; {len(splits_reused)} of {len(split_order)} split(s) unchanged since "
            "the last run, outputs kept"
        )
    if positions_missing:
        msg += (
            f"; {len(positions_missing)} position(s) produced no data: "
            + display_position_list(config, positions_missing)
        )
    if exec_failures:
        msg += f"; {exec_failures} position(s) failed with errors"
    if declared_excluded:
        msg += "; left out of the per-level curves (declared): " + "; ".join(
            f"{p} ({r})" for p, r in declared_excluded.items()
        )
    if sparse_excluded:
        msg += "; left out of the per-level curves (sparse): " + ", ".join(
            name for names in sparse_excluded.values() for name in names
        )
    if coupled_excluded:
        msg += (
            "; left out of the per-level curves (partner below the gate): "
            + ", ".join(name for names in coupled_excluded.values() for name in names)
        )
    if stale_note:
        msg += "." + stale_note
    if scope_gaps:
        msg = f"{msg.rstrip('.')}. {scope_gaps}"
    return StageResult(
        "growth_time_analysis",
        rc,
        msg,
        {
            "positions_ok": positions_ok,
            "positions_failed": positions_failed,
            "positions_without_data": positions_missing,
            "exec_failures": exec_failures,
            "splits_with_data": splits_with_data,
            # The splits whose outputs were current and kept.
            "splits_reused": splits_reused,
            "outputs_changed": len(splits_reused) < len(split_order),
            "verification": verification,
            "key_plots": key_plots,
            "sparse_excluded": sparse_excluded,
            # What the partner's count left out: always present, so a
            # report from before the coupled gate is recognisable by its absence.
            "coupled_excluded": coupled_excluded,
            "sparse_gate_notes": sparse_notes,
            # The user's declared exclusions, with their reasons.
            "declared_excluded": declared_excluded,
            # Tracking folders of undeclared splits, and the pre-split root once
            # splits are declared: named, not analysed.
            "stale_split_folders": stale_folders,
        },
    )


def preview_resume(config: Mapping[str, Any], *, test: bool = False) -> ResumePreview:
    """How many splits a re-run would KEEP, and how many it would redo, for
    ``friendchip plan``: the decision `run` takes on each split. A
    split with no tracking output yet is counted as unknown.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`).
        test: Preview the test-mode run, which never resumes: the answer is a note that
            every split is recomputed, not a count.
    """
    stage = "growth_time_analysis"
    if test or force_recompute(config):
        return ResumePreview(
            stage, note="test/force runs recompute by construction, never resuming"
        )
    try:
        settings = _build_settings(config, quiet=True)
        tracking_root = _resolve_tracking_root(settings.source_directory)
        if tracking_root is None:
            return ResumePreview(stage, note="no tracking output to analyse yet")
        split_order, _stale = _split_order(config, settings, tracking_root)
        positions, levels = _resolve_positions(
            settings, config, tracking_root, test=False
        )
        if not positions:
            return ResumePreview(stage, note="no positions available")
        refusal = _cell_props_refusal(config, positions, split_order)
        if refusal:
            return ResumePreview(stage, note=refusal)
        run_inputs = _run_inputs(config, settings, positions, levels)
        jobs = {
            token: _split_job(config, settings, run_inputs, token, test=False)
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


def _csv_columns(path: Path) -> set[str] | None:
    """The column names of a CSV, or None when it cannot be read."""
    try:
        with path.open(encoding="utf-8") as fh:
            header = fh.readline().strip()
    except OSError:
        return None
    return {c.strip() for c in header.split(",")} if header else set()


def verify_growth_time_analysis_outputs(
    config: Mapping[str, Any],
    *,
    test: bool = False,
) -> dict[str, Any]:
    """Return a dict with 'ok' bool and 'missing' / 'found' file lists.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`).
        test: Check what a `test=True` run writes (under
            `Growth_rates_analysis/Verifications/`) instead of the full run's outputs.
            The scope is `run()`'s own ([INV-11]).
    """
    try:
        settings = _build_settings(config, quiet=True)
    except Exception as exc:  # noqa: BLE001 - besteffort
        return {"ok": False, "error": str(exc), "found": [], "missing": []}

    # [INV-11] Mirror run()'s scope: the SELECTED splits, resolved the same way,
    # and each split's own directory — not a glob one level down over everything
    # on disk. The glob passed a selected split whose outputs never existed (any
    # other split's CSV satisfied it) and failed a narrowed run because a
    # preserved out-of-scope split's CSV named other positions.
    tracking_root = _resolve_tracking_root(settings.source_directory)
    from friendchip.io.splits import ROOT_SPLIT_TOKEN

    split_order: list[str] = []
    positions, levels = _verified_positions(settings, config, tracking_root, test=test)
    if tracking_root is not None:
        try:
            split_order, _stale = _split_order(config, settings, tracking_root)
        except ValueError as exc:
            return {"ok": False, "error": str(exc), "found": [], "missing": []}
        if not split_order:
            # run() analysed nothing: what is on disk is an earlier run's.
            return {
                "ok": False,
                "error": "no declared split has tracking output to check (every folder is stale)",
                "found": [],
                "missing": [],
            }
        # What run() would refuse is not verified on an earlier run's.
        refusal = _cell_props_refusal(config, positions, split_order)
        if refusal:
            return {"ok": False, "error": refusal, "found": [], "missing": []}
    # With no Tracking tree the requested split set is UNKNOWABLE — an analysis
    # directory copied away from its source is the ordinary case — so scoping to
    # it would report a complete tree as missing. Fall back to what is on disk.
    if tracking_root is None:
        whole = _time_root(settings.source_directory, WHOLE_CHAMBER, test=test)
        split_order = sorted(
            {
                d.name
                for d in whole.iterdir()
                if d.is_dir() and any(d.glob("*all_positions*.csv"))
            }
            if whole.is_dir()
            else set()
        ) or [ROOT_SPLIT_TOKEN]

    # [INV-11] the scopes run() looped: growth_analysis's record, never config.
    # Each split's records are the ones run() would write now, from the same
    # builder its resume decision reads.
    run_inputs = _run_inputs(config, settings, positions, levels)
    try:
        jobs = {
            token: _split_job(config, settings, run_inputs, token, test=test)
            for token in split_order
        }
    except ValueError as exc:
        return {"ok": False, "error": str(exc), "found": [], "missing": []}
    found_all: list[str] = []
    for scope in run_inputs.scopes:
        result = _verify_scope_root(
            config,
            _time_root(settings.source_directory, scope, test=test),
            {token: job.records[scope] for token, job in jobs.items()},
            test=test,
        )
        if not result.get("ok"):
            return result
        found_all.extend(result["found"])
    return {"ok": True, "found": found_all, "missing": [], "stale_records": []}


def _verified_positions(
    settings: _TimeSettings,
    config: Mapping[str, Any],
    tracking_root: Path | None,
    *,
    test: bool,
) -> tuple[list[tuple[int, Path]], Mapping[int, Any] | None]:
    """The positions `run` analysed and their levels, for the record check —
    through the same door (`_resolve_positions`). A partly-covered sheet stops
    `run` before it writes anything, so there the configured set, without levels,
    is what is left to compare."""
    if tracking_root is None:
        return [], None
    try:
        return _resolve_positions(settings, config, tracking_root, test=test)
    except PartialLevelCoverage:
        return _discover_tracking_positions(
            tracking_root, settings.positions or None, config=config
        ), None


def _verify_scope_root(
    config: Mapping[str, Any],
    analysis_dir: Path,
    records: Mapping[str, _SplitRecord],
    *,
    test: bool,
) -> dict[str, Any]:
    """One scope's ``time_analysis/`` tree: what run() wrote there, this run."""
    # Which splits did the last run write? An experiment analysed before this
    # record existed has none, and keeps the old "any combined CSV will do"
    # behaviour rather than starting to fail.
    run_record = read_job_manifest(analysis_dir, RUN_RECORD_NAME)
    splits_written: set[str] | None = None
    if run_record is not None and isinstance(run_record.get("splits_written"), list):
        splits_written = {str(t) for t in run_record["splits_written"]}

    csv_found: list[Path] = []
    png_found: list[Path] = []
    missing: list[str] = []
    stale: list[str] = []
    for split_token, expected in records.items():
        out_dir = expected.output_dir
        if not out_dir.is_dir():
            # (The flat pre-split layout is no longer accepted: 0 in-corpus roots
            # hold it after the 2026 corpus rerun.) A split with
            # no data produces no directory — that is legitimate, unless the last run
            # says it wrote one.
            if splits_written is not None and split_token in splits_written:
                missing.append(str(out_dir))
            continue
        split_csvs = sorted(out_dir.glob("*all_positions*.csv"))
        split_pngs = sorted(out_dir.glob("*pooled*.png"))
        if (
            not split_csvs
            and splits_written is not None
            and split_token in splits_written
        ):
            missing.append(str(out_dir / "*all_positions*.csv"))
        # The pooled curve is the figure family this stage exists to produce; it
        # was collected and never required, so a split could verify on its CSV
        # alone. Only demanded where a table was written, so a split with no data
        # is still not a failure.
        if split_csvs and not split_pngs:
            missing.append(str(out_dir / "*pooled*.png"))
        csv_found.extend(split_csvs)
        png_found.extend(split_pngs)
        # A combined table without `position` cannot be checked against the
        # configured scope below, so it used to pass every check by carrying
        # LESS than it should.
        for csv in split_csvs:
            cols = _csv_columns(csv)
            if cols is not None and not {"position", "frame"} <= cols:
                missing.append(f"{csv}: combined table has no position/frame column")

        # Was this written by THIS run? A record with no provenance marker
        # predates the fingerprints and is read against the contract it was
        # written under.
        record = read_job_manifest(out_dir)
        current = record is not None and record.get("provenance") == PROVENANCE_SCOPE
        if current:
            reason = manifest_contradicts_disk(
                out_dir,
                inputs=expected.inputs,
                params=expected.params,
                check_inputs=True,
                owns_dir=False,
            )
            if reason:
                stale.append(f"{split_log_phrase(split_token, capital=True)}: {reason}")

    found = csv_found + png_found
    if not csv_found or missing or stale:
        return {
            "ok": False,
            "found": [str(p) for p in found],
            # The pattern stands for "no table at all"; a stale record with every
            # file present lists nothing missing.
            "missing": missing
            or ([] if csv_found else [str(analysis_dir / "*all_positions*.csv")]),
            "stale_records": stale,
        }

    # [INV-11] Don't pass on stale combined CSVs from a prior run with a different
    # position set: the rows must fall within the configured scope. (A subset is
    # fine — test mode reduces to one position, splits skip positions.)
    expected_positions = set(_resolve_positions_int(config))
    if expected_positions and not test:
        import pandas as pd

        csv_positions: set[int] = set()
        for csv in csv_found:
            try:
                df = pd.read_csv(csv)
            except Exception as exc:  # noqa: BLE001 - besteffort
                return {
                    "ok": False,
                    "error": f"Could not read {csv.name}: {exc}",
                    "found": [str(p) for p in found],
                    "missing": [],
                }
            if "position" in df.columns:
                csv_positions |= {int(v) for v in df["position"].dropna().unique()}
        out_of_scope = sorted(csv_positions - expected_positions)
        if out_of_scope:
            return {
                "ok": False,
                "error": (
                    "combined CSV contains positions outside the configured scope "
                    f"(likely stale): {out_of_scope}"
                ),
                "found": [str(p) for p in found],
                "missing": [],
            }
    return {
        "ok": True,
        "found": [str(p) for p in found],
        "missing": [],
        "stale_records": [],
    }
