"""Growth rate of every track, and its mean per position.

Fits ln(area) over a sliding window along each track of the strain channels
(`growth_channels`). Writes:

* ``Growth_rates_analysis/<scope>/growth_data.csv``: one row per position, channel and
  split. ``growth_rate`` is the mean of the positive windows,
  ``growth_rate_all_windows`` of all. The biomass-weighted rates are a check beside them. ``growth_rate_cell_number_all_windows`` is d ln N/dt.
* ``Growth_rates_analysis/<scope>/plots/[<split>/]``: the summary figures.
* ``Growth_rates_analysis/``: the scopes, factors, cell identity, split provenance and
  shared disturbances that the later stages read.
* ``lineage/track_output_strack_updated.csv`` beside each lineage table: the rate per
  window, with ``_jump_gate.json`` and ``_growth_fit_job.json``.

The wiki page lists every file and column.

Builds on ideas of the Image Analysis Applet (A. Vaidyanathan), written for FriendChip
from a behaviour specification; see THIRD_PARTY_NOTICES.
"""

from __future__ import annotations

import contextlib
import gc
import hashlib
import json
import logging
import math
import re
import shutil
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from dataclasses import field as dataclass_field
from functools import cache, partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

import numpy as np

if TYPE_CHECKING:  # pandas is imported lazily inside the functions that need it
    import pandas as pd

from friendchip.config.adapters import source_directory
from friendchip.config.store import (
    DEFAULT_MAX_STEP_GROWTH_RATE_PER_HOUR,
    DEFAULT_PIXEL_SIZE_UM,
    DEFAULT_TIME_BETWEEN_IMAGES_MIN,
)
from friendchip.io.frame_times import FRAME_TIMES_NAME, frame_time_axis
from friendchip.io.scopes import (
    GROWTH_DATA_NAME,
    GROWTH_DATA_SPLIT_GLOB,
    INTERFACE_PROTOTROPH_BY_POSITION_KEY,
    INTERFACE_PROTOTROPH_KEY,
    POSITIONS_NARROWED_TO_KEY,
    SCOPE_RECORD_NAME,
    WHOLE_CHAMBER,
    analysis_output_dir,
    distance_token,
    growth_data_csv,
    interface_scope,
    is_interface_scope,
    is_scope,
    scope_file_suffix,
    scope_output_dir,
)
from friendchip.io.splits import (
    LINEAGE_DIR_NAME,
    ROOT_SPLIT_TOKEN,
    VERIFICATIONS_DIR_NAME,
    _normalize_token,
    analysis_split_run_order,
    apply_suffix_to_path,
    build_split_suffix,
    normalize_selected_splits,
    sanitize_split_label,
    split_file_suffix,
    split_output_dir,
    split_title_part,
    split_title_suffix,
    stale_split_note,
    tracked_span,
)
from friendchip.runners._helpers import (
    ANALYSIS_DIR_NAME,
    BIOMASS_WEIGHTED_GAP_PER_HOUR,
    BIOMASS_WEIGHTED_METRICS,
    CELL_NUMBER_COLUMNS,
    CELL_NUMBER_METRIC,
    CHANNEL_SPLIT_EXCLUDES,
    COLOUR_PRESETS,
    DEFAULT_FLUOR_CHANNELS,  # channel-pair-exempt: the two DEFAULTS below
    LEGACY_TRACKING_DIR_NAME,
    LEVEL_COLUMN,
    MIN_CORROBORATED_CELLS,
    NOT_ASSESSED,
    OUTSIDE_CHAMBER_RULE,
    PLOT_DPI,
    PLOTS_DIR_NAME,
    POOLED,
    POOLED_LINEAGE_KEY,
    POSITION_LABEL_COLUMN,
    PROXIMITY_CSV_NAME,
    RENDERER_SLOTS,
    RETRACK_ADVICE,
    SHARED_DISTURBANCE_COLUMN,
    SHARED_DISTURBANCE_NOTE,
    SHARED_DISTURBANCE_RECORD_NAME,
    SHARED_DISTURBANCE_SHARE_COLUMN,
    SPLIT_CUT_RECORD_NAME,
    SPLIT_CUT_RULE,
    SPLIT_CUTS_DIR_NAME,
    TRACKING_DIR_NAME,
    WHOLE_CHANNEL_BIOMASS_METRIC,
    WITHOUT_SHARED_DISTURBANCE,
    GroupingUnavailable,
    ProgressCallback,
    ReplicateGate,
    ResumeDecision,
    SplitLineage,
    _apply_plot_style,
    _clear_stale_outputs,
    _discover_tracking_positions,
    _emit,
    _ensure_mpl_agg,
    _file_positions_int,
    _get_channel_metadata,
    _level_sort_key,
    _resolve_distances_microns,
    _resolve_frame_range_for_position,
    _resolve_pixel_size_um,
    _resolve_positions_int,
    _resolve_split_ranges,
    _resolve_tracking_root,
    _save_figure_atomic,
    _section,
    _tiff_root,
    active_exclusions,
    active_scope,
    axis_label,
    axis_title_suffix,
    axis_vs_phrase,
    biomass_weighted_gaps,
    blank_absent_links,
    build_group_map,
    category_figsize,
    cell_group_looks,
    cell_identity,
    cell_number_rate,
    chamber_aliases,
    chamber_frames,
    channel_colour,
    channel_display_order,
    channel_style,
    clear_active_axis,
    config_switch,
    current_shared_disturbances,
    cut_split_rows,
    default_replicate_gate,
    describe_axes,
    display_position,
    display_position_list,
    display_position_number,
    disturbance_rule,
    disturbances_held,
    drop_sparse_channels,
    experiment_cell_groups,
    find_shared_disturbances,
    fingerprint_inputs,
    fit_category_ticks,
    force_recompute,
    frame_interval_min,
    frames_inside,
    frames_text,
    group_axis,
    group_map_or_pooled,
    growth_channels,
    has_track_rows,
    inputs_fingerprint_matches,
    interface_thresholds,
    interface_verdicts,
    is_numeric_map,
    job_is_complete,
    label_stack_ids,
    label_state,
    left_out_items,
    level_coverage,
    lineage_files,
    load_factors,
    load_frame_index,
    log_declared_exclusions,
    log_resume_decision,
    measure_back_walls,
    member_cell_identity,
    metric_label,
    min_cells_per_frame,
    mixed_channels,
    name_with_metric,
    note_coupling_by_split,
    note_sparse_by_split,
    plot_growth_rate_boxplot,
    pooled_lineage_record,
    position_name,
    position_numbers,
    position_styles,
    presence_window,
    prototroph_channel,
    read_job_manifest,
    read_shared_disturbances,
    read_stack_growth_rates,
    rekey_by_source_track,
    renderer_slots,
    replicate_gate,
    report_positions_without_data,
    resolve_expt_config,
    rows_outside_chamber,
    run_jobs_parallel,
    sample_sheet_is_legacy,
    save_csv_atomic,
    save_json_atomic,
    save_text_atomic,
    set_active_axis,
    shared_disturbance_record_path,
    skipped_cell_props_refusal,
    split_cut_record,
    split_lineage,
    splits_were_removed,
    stale_cut_refusal,
    stamp_declared_exclusions,
    test_scope_positions,
    unbound_identity,
    walls_recorded,
    window_outside_span,
    with_figure_colours,
    with_position_label,
    write_cell_identity,
    write_figure_colours,
    write_job_manifest,
    write_profile,
)
from friendchip.stages.base import ResumePreview, StageResult, not_counted_note

logger = logging.getLogger("friendchip.growth_analysis")

# Conservative per-position RAM budget for the adaptive-concurrency paradigm
# (probe→size→cap): a worker loads the position's MIDAP HDF5 label stacks (dask
# .compute() materialises them). Passed to run_jobs_parallel(ram_per_job_bytes=…).
_DEFAULT_RAM_PER_JOB_BYTES = 2048 * 2**20

METADATA_FILENAME = "Metadata.txt"
CM_TABLE_FILENAME = "cm_concentrations.csv"

MIN_IMAGE_NUMBER = 5
#: The shortest window the fit accepts: a configured ``min_image_number`` below this
#: is raised to it (a slope needs two points).
MIN_IMAGE_NUMBER_FLOOR = 2
#: A window's rate, and a track's median rate, are stored rounded to this many
#: decimals (0.01 h^-1), as the reference implementation does. The number
#: follows from the measurement's own error: one window's rate is good to 0.03 h^-1
#: at best, and this step adds at most 0.6% to that (five experiments).
WINDOW_RATE_DECIMALS = 2
#: A window's R² is stored rounded to this many decimals.
R_SQUARED_DECIMALS = 4
# The sparse-chamber gate's threshold (MIN_CELLS_PER_FRAME) and its one resolver,
# `min_cells_per_frame`, live beside the gate in `_helpers.factors`, with the
# measurement behind 20.
# The config defaults, named here for the callers that import them from this
# module; the one definition of each is in `config.store`.
PIXEL_SIZE_UM = DEFAULT_PIXEL_SIZE_UM
TIME_BETWEEN_IMAGES_MIN = DEFAULT_TIME_BETWEEN_IMAGES_MIN


# Ceiling on a single frame-to-frame apparent growth rate, above which the step is a
# segmentation/tracking artefact. Per HOUR, so it means the same at any interval (the
# historic per-FRAME 0.2*ln2 tightened as dt grew). Imported from `config.store`,
# never re-derived: one formula, one owner.
MAX_STEP_GROWTH_RATE_PER_HOUR = DEFAULT_MAX_STEP_GROWTH_RATE_PER_HOUR


# ---------------------------------------------------------------------------
# Config helpers
# ---------------------------------------------------------------------------


@dataclass
class _GrowthSettings:
    source_directory: Path
    positions: list[int]

    calculate_growth: bool
    truncate_at_jump: bool
    rsquared_threshold: float
    max_step_growth_rate_per_hour: float
    selected_splits: list[str] | None
    min_image_number: int
    min_cells_per_frame: float
    pixel_size_um: float
    time_between_images_min: float
    #: The channels this experiment holds a strain in, pair-first. Carried on the
    #: settings rather than re-resolved in the worker: the worker gets no config,
    #: and it used to open the literal `pos_dir / "GFP"` / `"mCherry"`, so a
    #: Phase-only experiment resolved to no channel folder at all.
    #: The ORDER is the contract — index 0 is the pair's first channel, which is
    #: what `growth_channels` guarantees.
    # channel-pair-exempt: a DEFAULT for a settings object built
    # without a config (never in production: `_build_settings` always asks the
    # door). It discovers nothing; it is the same value the door returns for an
    # unset selection.
    channels: tuple[str, ...] = DEFAULT_FLUOR_CHANNELS  # channel-pair-exempt: above
    #: The interface scopes: one per distance (µm), a cell-frame at the interface
    #: when its partner fraction there reaches the threshold.
    distances_um: tuple[float, ...] = ()
    #: ``{distance µm: cut}`` from the one resolver (`interface_thresholds`).
    interface_threshold: Mapping[float, float] = dataclass_field(default_factory=dict)
    #: The channel the default ``interface_<R>um`` scopes keep over the WHOLE
    #: chamber (the prototroph), or None when the experiment declares
    #: no prototroph/auxotroph pair among its channels — then only the
    #: both-strains ``interface_both_<R>um`` scopes are written (user,
    #: 2026-10-05), for the reason below. A monoculture has no interface at all.
    interface_prototroph: str | None = None
    interface_prototroph_reason: str = ""
    #: Each position's prototroph for the default interface scope, from that
    #: position's identity; a position absent here has no
    #: prototroph/auxotroph pair and no default-scope rows.
    #: ``interface_prototroph`` is the channel they all share, None if they differ.
    interface_prototroph_by_position: Mapping[int, str] = dataclass_field(
        default_factory=dict
    )
    #: The positions the scopes and their record speak for: every one the config
    #: FILE selects, and any other this run was given. ``--positions`` narrows
    #: what is fitted, never what the experiment's scopes are: downstream stages
    #: read the record for every position.
    recorded_positions: tuple[int, ...] = ()
    #: ``{position number: {absolute frame: minutes}}`` from the acquisition's own
    #: timestamps (``Tiff/_frame_times.json``). Filled by `run` only — the
    #: verifier does not fit anything. A position absent here is fitted on the
    #: constant ``time_between_images_min``.
    frame_minutes: Mapping[int, Mapping[int, float]] = dataclass_field(
        default_factory=dict
    )
    #: The movie's shared disturbances (`find_shared_disturbances`), which label
    #: the windows that hold one; None where nobody could look, labelled
    #: `NOT_ASSESSED`. Filled by `run` and the preview only.
    disturbed_frames: tuple[int, ...] | None = None
    #: ``--force``: refit every table whatever its fit record says. Filled by
    #: `run` from the config's runtime key; the worker gets no config.
    force_refit: bool = False
    #: The declared splits, ``{matcher key: (name, first, last)}``: where a split's
    #: rows are cut out of a whole-movie lineage table.
    split_windows: Mapping[str, tuple[str, int, int]] = dataclass_field(
        default_factory=dict
    )
    #: ``{position number: its export range}``, which clips a split's window as
    #: it clips the span tracking ran over (`io.splits.tracked_span`).
    frame_ranges: Mapping[int, tuple[int, int] | None] = dataclass_field(
        default_factory=dict
    )
    #: The replicate gate: its declared exclusions are stamped on
    #: every growth_data.csv row (flag + reason) and leave the summary figures.
    gate: ReplicateGate = dataclass_field(default_factory=default_replicate_gate)
    #: ``{position number: (chamber bounds, frame shape)}`` for each position
    #: whose crop runs past a measured wall (`chamber_frames`); the fit leaves
    #: the rows centred past it out. A position absent here keeps
    #: every row: no wall measured, or no margin past it.
    chamber_frames: Mapping[int, tuple[tuple[int, int, int, int], tuple[int, int]]] = (
        dataclass_field(default_factory=dict)
    )

    def cut_window(
        self, pos_num: int, split: str
    ) -> tuple[str, tuple[int, int]] | None:
        """``(name, (first, last))`` a declared split is cut to at a position.

        The split's declared range within the position's export range, as the
        tracked span is clipped; ``None`` when no declared split has this name.
        """
        entry = self.split_windows.get(_normalize_token(str(split)))
        if entry is None:
            return None
        name, first, last = entry
        window = tracked_span([entry], self.frame_ranges.get(int(pos_num)))
        assert window is not None  # one declared range always gives a span
        return name, window

    def shown(self, pos_num: int) -> str:
        """A position as a reader sees it (``PosNN-kk`` for a chamber),
        from the gate's labels: the worker gets no config."""
        return (self.gate.labels or {}).get(int(pos_num)) or display_position_number(
            None, pos_num
        )


def _interface_roles(
    config: Mapping[str, Any],
    source_dir: Path,
    channels: tuple[str, ...],
    positions: Sequence[int],
) -> tuple[dict[int, str], str]:
    """``({position: prototroph channel}, reason)`` for the default interface scopes.

    The ONE resolution, shared by `run` and the verifier through `_build_settings`
    ([INV-11]); downstream stages read the result from ``growth_scopes.json``. Roles are
    resolved PER POSITION from the sample sheet (`cell_identity`), because
    a plate can swap the fluorophores. A position the sheet does not bind takes the
    binding every bound co-culture position agrees on, and none if they disagree. On a
    sheet that binds no position it takes the declared experiment type's.

    A position without one prototroph AND an auxotroph among ``channels`` gets no
    DEFAULT interface rows. Its interface is still measured, as ``interface_both_<R>um``
    (user, 2026-10-05). Never file it under the default name, or ``interface_<R>um``
    would mean two things. A monoculture has no interface at all. ``reason`` is set only
    when the map is empty.
    """
    if len(channels) < 2:
        return {}, f"a single strain channel {list(channels)} has no interface"
    identity = cell_identity(source_dir, dict(config))
    expt_config = resolve_expt_config(config, source_dir, "growth_analysis")

    def _paired_prototroph(cells: Mapping[str, Mapping[str, Any]]) -> str | None:
        protos = [
            ch
            for ch, c in cells.items()
            if c.get("role") == "prototroph" and ch in channels
        ]
        auxos = [
            ch
            for ch, c in cells.items()
            if c.get("role") == "auxotroph" and ch in channels
        ]
        return protos[0] if len(protos) == 1 and auxos else None

    # An unbound position takes the binding every bound co-culture position
    # agrees on — any fluorophore — and only on a sheet that binds
    # none, the declared preset's (`prototroph_channel`: GFP/mCherry by name).
    agreed = {p for cells in identity.values() if (p := _paired_prototroph(cells))}
    if identity:
        declared = next(iter(agreed)) if len(agreed) == 1 else None
    else:
        declared = prototroph_channel(expt_config)
    out: dict[int, str] = {}
    for pos in positions:
        cells = identity.get(int(pos))
        if cells:
            proto = _paired_prototroph(cells)
            if proto is not None:
                out[int(pos)] = proto
        elif declared is not None and declared in channels:
            out[int(pos)] = declared
    if out:
        return out, ""
    if identity:
        return {}, (
            "no position's sample-sheet row pairs a prototroph with an auxotroph "
            f"among this experiment's strain channels {list(channels)}"
        )
    if declared is None:
        return {}, (
            f"experiment type {expt_config!r} declares no prototroph/auxotroph pair"
        )
    return {}, (
        f"the prototroph channel {declared!r} ({expt_config}) is not one of this "
        f"experiment's strain channels {list(channels)}"
    )


def _wanted_scopes(settings: _GrowthSettings) -> list[str]:
    """The scopes this run is asked for, in the order every table, figure and the
    scope record lists them: whole chamber, the default interface scopes (only
    when the experiment has a prototroph and an auxotroph), then the
    both-strains ones."""
    default = (
        [interface_scope(d) for d in settings.distances_um]
        if settings.interface_prototroph_by_position
        else []
    )
    both = [interface_scope(d, both=True) for d in settings.distances_um]
    return [WHOLE_CHAMBER, *default, *both]


def _unwanted_scope_dirs(analysis_dir: Path, wanted: Sequence[str]) -> list[Path]:
    """Scope directories under ``analysis_dir`` that a run asking for ``wanted``
    does not produce. Only direct children whose name parses as a scope
    (``io.scopes.parse_scope``) — never an experiment-level table or a legacy
    analysis directory — and never ``whole_chamber``, which every run wants."""
    if not analysis_dir.is_dir():
        return []
    keep = set(wanted) | {WHOLE_CHAMBER}
    return [
        child
        for child in sorted(analysis_dir.iterdir())
        if child.is_dir()
        and not child.is_symlink()
        and is_scope(child.name)
        and child.name not in keep
    ]


def _remove_unwanted_scope_dirs(analysis_dir: Path, wanted: Sequence[str]) -> list[str]:
    """Delete the stale scope directories ``_unwanted_scope_dirs`` names."""
    removed: list[str] = []
    for child in _unwanted_scope_dirs(analysis_dir, wanted):
        logger.info("Removing scope directory %s: not a scope this run produces", child)
        shutil.rmtree(child)
        removed.append(child.name)
    return removed


def _frame_time_dirs(
    config: Mapping[str, Any], settings: _GrowthSettings
) -> tuple[Path, Path]:
    """``(Tiff root, raw acquisition dir)``: where the frame-times record is read."""
    from friendchip.config.adapters import image_source_directory

    tiff_root = _tiff_root(config, settings.source_directory)
    image_dir = Path(image_source_directory(config) or settings.source_directory)
    return tiff_root, image_dir.expanduser()


def _frame_times_in_memory(
    tiff_root: Path, image_dir: Path, *, read_raw: bool = True
) -> tuple[dict[str, Any] | None, bool]:
    """``(record, raw left unread)``: the record on disk, else built, never written.

    Without a record on disk the record is built from the raw files, each one
    opened for its timestamps. With ``read_raw`` false and raw files present the
    record is left unbuilt and the flag says so: the preview's gate.
    """
    from friendchip.io.discovery import iter_microscopy_files
    from friendchip.io.frame_times import build_frame_times, read_frame_times

    record = read_frame_times(tiff_root)
    if record is not None or not image_dir.is_dir():
        return record, False
    files = list(iter_microscopy_files(image_dir))
    if files and not read_raw:
        return None, True
    return build_frame_times(files), False


def _load_frame_times(
    config: Mapping[str, Any], settings: _GrowthSettings, *, test: bool
) -> list[str]:
    """Fill ``settings.frame_minutes`` from the acquisition's recorded times.

    Backfills ``Tiff/_frame_times.json`` from the raw files when an export made
    before the record existed has none — except in test mode, which writes
    nothing into the production tree ([INV-24]) and builds it in memory instead.
    Returns the guard's lines: the analysis windows holding an irregular interval.
    """
    from friendchip.io.frame_times import ensure_frame_times

    tiff_root, image_dir = _frame_time_dirs(config, settings)
    if test:
        record, _unread = _frame_times_in_memory(tiff_root, image_dir)
    else:
        record = ensure_frame_times(tiff_root, image_dir)
    return _apply_frame_times(config, settings, record)


def _apply_frame_times(
    config: Mapping[str, Any],
    settings: _GrowthSettings,
    record: dict[str, Any] | None,
) -> list[str]:
    """Fill ``settings.frame_minutes`` from ``record``; the guard's lines.

    The lines name the analysis windows holding an irregular interval, or say
    that, with no record, the constant interval is used.
    """
    from friendchip.io.frame_times import (
        frame_minutes_by_position,
        irregular_interval_warnings,
    )

    # A chamber keeps its source image's clock.
    settings.frame_minutes = frame_minutes_by_position(record, chamber_aliases(config))
    if not settings.frame_minutes:
        return [
            "no recorded acquisition times — growth uses the constant "
            f"{settings.time_between_images_min:g}-min interval"
        ]
    try:
        windows = {name: (lo, hi) for name, lo, hi in _resolve_split_ranges(config)}
    except ValueError:
        windows = {}
    return irregular_interval_warnings(
        record, windows, settings.time_between_images_min
    )


def _build_settings(
    config: Mapping[str, Any], *, quiet: bool = False
) -> _GrowthSettings:
    # ``quiet`` is the verifier's and the preview's: the run prints the gate's notes on the
    # declared exclusions, so the check does not repeat them.
    src = source_directory(config)
    ga = _section(config, "growth_analysis")

    splits_raw = normalize_selected_splits(
        ga.get("selected_splits"), key="growth_analysis.selected_splits"
    )
    selected_splits: list[str] | None = None
    if splits_raw:
        tokens: list[str] = []
        for entry in splits_raw:
            text = str(entry).strip()
            if text and text not in tokens:
                tokens.append(text)
        selected_splits = tokens or None

    t_between = frame_interval_min(config)

    channels = growth_channels(config)
    positions = _resolve_positions_int(config)
    recorded_positions = tuple(sorted({*positions, *_file_positions_int(config)}))
    by_position, interface_prototroph_reason = _interface_roles(
        config, Path(src).expanduser(), channels, recorded_positions
    )
    shared = set(by_position.values())
    interface_prototroph = next(iter(shared)) if len(shared) == 1 else None
    if len(shared) > 1:
        # Null with a reason, so the record tells "positions differ" from "no
        # pair anywhere".
        interface_prototroph_reason = (
            f"positions keep different channels whole ({', '.join(sorted(shared))}); "
            "see interface_prototroph_by_position"
        )
    return _GrowthSettings(
        source_directory=Path(src).expanduser().resolve(),
        positions=positions,
        # The one door: a quoted "false" is refused, never read as on.
        calculate_growth=config_switch(config, "growth_analysis.calculate_growth"),
        truncate_at_jump=config_switch(config, "growth_analysis.truncate_at_jump"),
        rsquared_threshold=float(ga.get("rsquared_threshold", 0.0)),
        # `is None`, not `or`: 0.0 is a legitimate (gate-everything) setting.
        max_step_growth_rate_per_hour=(
            float(rate)
            if (rate := ga.get("max_step_growth_rate_per_hour")) is not None
            else MAX_STEP_GROWTH_RATE_PER_HOUR
        ),
        selected_splits=selected_splits,
        min_image_number=max(
            MIN_IMAGE_NUMBER_FLOOR,
            int(ga.get("min_image_number", MIN_IMAGE_NUMBER)),
        ),
        min_cells_per_frame=min_cells_per_frame(config),
        pixel_size_um=_resolve_pixel_size_um(config, default=PIXEL_SIZE_UM),
        time_between_images_min=t_between,
        channels=channels,
        distances_um=(
            distances := tuple(
                _resolve_distances_microns(_section(config, "growth_radius_analysis"))
            )
        ),
        interface_threshold=interface_thresholds(config, distances),
        interface_prototroph=interface_prototroph,
        interface_prototroph_reason=interface_prototroph_reason,
        interface_prototroph_by_position=by_position,
        recorded_positions=recorded_positions,
        # Raises on an unreadable declaration (a blank reason, an unknown
        # position): `run` turns it into rc=1 before anything is written.
        gate=replicate_gate(config, quiet=quiet),
        split_windows={
            _normalize_token(name): (name, start, end)
            for name, start, end in _resolve_split_ranges(config)
        },
        frame_ranges={
            pos: _resolve_frame_range_for_position(config, position_name(pos))
            for pos in positions
        },
        chamber_frames=chamber_frames(config, recorded_positions),
    )


# ---------------------------------------------------------------------------
# Growth rate computation (sliding-window OLS)
# ---------------------------------------------------------------------------

GATE_RECORD_SUFFIX = "_jump_gate.json"


def _gate_record_path(updated_csv: Path) -> Path:
    """Sidecar naming the jump-gate policy that produced ``updated_csv``."""
    return updated_csv.with_name(f"{updated_csv.stem}{GATE_RECORD_SUFFIX}")


def _write_gate_record(updated_csv: Path, record: dict) -> None:
    """Record the jump-gate policy BESIDE the CSV it produced.

    ``truncate`` and ``split`` give materially different row sets (the old policy
    discarded 4-56% of tracks), and the choice lives in a config the output does
    not carry — so without this an experiment analysed under one policy is
    indistinguishable on disk from one analysed under the other, and a comparison
    silently mixes the two. Co-located rather than in ``checkpoints/`` so deleting
    the outputs deletes the claim about them (a status record must be derived
    from the artifact it describes).

    Best-effort: a missing sidecar means "written before this existed", which the
    readers must tolerate anyway for every experiment already on disk.
    """
    try:
        save_json_atomic(_gate_record_path(updated_csv), record)
    except OSError as exc:
        logger.warning(
            "Could not write jump-gate record for %s: %s", updated_csv.name, exc
        )


#: Does a re-run of this stage SKIP work that is already complete? Read by
#: ``friendchip plan``. Only the window fits, and only with
#: ``growth_analysis.calculate_growth`` off: a table whose fit record matches is
#: reused. The tables and figures under ``Growth_rates_analysis/`` are
#: always rebuilt. Kept honest by a rule in the maintainers' test suite.
RESUMES_WORK = True

#: The window fit's own record, beside the table it vouches for ([INV-21]). The
#: lineage directory is shared: `lineage` keeps its ``_job.json`` there and
#: `proximity` its own record, so this one has its own name and is read with
#: ``owns_dir=False``.
FIT_RECORD_NAME = "_growth_fit_job.json"
#: Bump when the fit itself changes what it writes for the same settings, so a
#: table fitted by the older code is refitted rather than reused.
FIT_SCHEMA = 1
#: ``growth_scopes.json``'s key naming the record of the shared disturbances the
#: run labelled its windows by.
SHARED_DISTURBANCE_RECORD_KEY = "shared_disturbance_record"
#: The record's fingerprint of the table it describes: a table changed on disk
#: after the fit (rewritten, replaced, hand-edited) is not the one the record
#: vouches for.
FIT_TABLE_FINGERPRINT_KEY = "table_fingerprint"
#: Why a table is refitted when `calculate_growth` is on: not a staleness verdict.
REFIT_ALWAYS_REASON = "growth_analysis.calculate_growth is on: refitting every table"
#: Why `friendchip plan` leaves the count to ``--count-all`` on an experiment with
#: no frame-times record: the fit key holds the frame times, and building them
#: opens every raw file, the read the export's count is gated on.
FRAME_TIMES_PREVIEW_COST = (
    f"the frame-times record ({FRAME_TIMES_NAME}) is absent, so counting this "
    "stage reads every frame's acquisition time from the raw .lif/.nd2 files"
)
#: ... and the same for the shared disturbances, in the fit's key too.
DISTURBANCES_PREVIEW_COST = (
    f"the record of the shared disturbances ({SHARED_DISTURBANCE_RECORD_NAME}) is "
    "absent or not current, so counting this stage reads every position's lineage table"
)


def _frames_to_label(record: Mapping[str, Any]) -> tuple[int, ...] | None:
    """A shared-disturbance record's frames as the fit takes them: None, never an
    empty set, when nobody could look."""
    return tuple(record["frames"]) if record["evaluated"] else None


def _label_by_shared_disturbances(
    config: Mapping[str, Any],
    settings: _GrowthSettings,
    tracking_root: Path,
    analysis_dir: Path,
    out_dir: Path,
) -> tuple[dict[str, Any], str]:
    """Find the movie's shared disturbances, record them in *out_dir* and set the
    frames the window fits label by; ``(record, the line the run says)``.

    The record in *analysis_dir*, the real one, is reused while the tables and the
    rule it names are unchanged ([INV-21]): a ``--test`` run reads it and writes its
    own copy under *out_dir* ([INV-24]). ``--force`` looks again.
    """
    record = (
        None
        if settings.force_refit
        else current_shared_disturbances(config, tracking_root, analysis_dir)
    )
    if record is None:
        record = find_shared_disturbances(config, tracking_root)
    path = shared_disturbance_record_path(out_dir)
    if read_shared_disturbances(out_dir) != record:
        save_json_atomic(path, record)
    settings.disturbed_frames = _frames_to_label(record)
    if not record["evaluated"]:
        line = f"not assessed ({record['reason']}); every window says so"
    elif record["frames"]:
        line = (
            f"{frames_text(record['frames'])}; the windows that "
            "hold one are labelled, none is dropped"
        )
    else:
        line = "none found"
    return record, f"Shared disturbances ({SHARED_DISTURBANCE_NOTE}): {line}."


def _fit_kwargs(settings: _GrowthSettings, pos_num: int) -> dict[str, Any]:
    """Everything one position's window fit reads besides its table.

    The ONE list: `_gate_and_fit_lineage_table` is called with exactly this and
    the fit record's key is built from exactly this (`_fit_params`), so a setting
    cannot reach the fit without reaching the key.
    """
    return {
        "min_image_number": settings.min_image_number,
        "pixel_size_um": settings.pixel_size_um,
        "frame_interval_min": settings.time_between_images_min,
        "truncate_at_jump": settings.truncate_at_jump,
        "rsquared_threshold": settings.rsquared_threshold,
        "max_step_growth_rate_per_hour": settings.max_step_growth_rate_per_hour,
        "frame_minutes": settings.frame_minutes.get(pos_num),
        "disturbed_frames": settings.disturbed_frames,
        "chamber_frame": settings.chamber_frames.get(int(pos_num)),
    }


def _fit_params(fit_kwargs: Mapping[str, Any]) -> dict[str, Any]:
    """The fit record's key: the fit's settings, the frame times by CONTENT.

    The recorded acquisition times enter as a hash of this position's
    ``{frame: minutes}``, not as the mtime of ``Tiff/_frame_times.json``: bio2tiff
    rewrites that file on every export, and test mode builds it in memory. No
    recorded times (``None`` or empty: the fit then uses the nominal interval for
    both) is ``None``. The disturbed frames enter with the rule that found them, so
    a changed threshold labels again even where it finds the same frames.
    """
    params = {
        k: v
        for k, v in fit_kwargs.items()
        if k not in ("frame_minutes", "disturbed_frames", "chamber_frame")
    }
    # Only where it leaves rows out: with no margin past a wall every row is
    # kept, the table the fit wrote before the rule, so its record stays
    # current.
    if (chamber := fit_kwargs.get("chamber_frame")) is not None:
        params["chamber_bounds"] = list(chamber[0])
        params["chamber_frame_shape"] = list(chamber[1])
        params["outside_chamber_rule"] = OUTSIDE_CHAMBER_RULE
    disturbed = fit_kwargs.get("disturbed_frames")
    params["disturbed_frames"] = (
        None if disturbed is None else [int(f) for f in disturbed]
    )
    params["shared_disturbance_rule"] = disturbance_rule()
    minutes = fit_kwargs.get("frame_minutes")
    if minutes:
        blob = json.dumps(sorted((int(f), float(m)) for f, m in minutes.items()))
        params["frame_minutes_sha256"] = (
            "sha256:" + hashlib.sha256(blob.encode()).hexdigest()
        )
    else:
        params["frame_minutes_sha256"] = None
    params["fit_schema"] = FIT_SCHEMA
    return params


def _fit_is_current(
    midap_dir: Path,
    raw_csv: Path,
    updated_csv: Path,
    params: Mapping[str, Any],
    *,
    force: bool,
) -> ResumeDecision:
    """May ``updated_csv`` be reused as it stands? Never on presence alone.

    Current only when the fit record is there, was written under the same
    settings (`_fit_params`), the raw table has not moved since (a re-run of
    `lineage`), and the table itself is the one the record vouches for. A table
    with no record — every one written before the record existed — is refitted.
    """
    decision = job_is_complete(
        midap_dir,
        inputs=[raw_csv],
        params=params,
        check_inputs=True,
        owns_dir=False,
        require_params=True,
        name=FIT_RECORD_NAME,
        force=force,
    )
    if not decision:
        return decision
    record = read_job_manifest(midap_dir, FIT_RECORD_NAME) or {}
    recorded = str(record.get(FIT_TABLE_FINGERPRINT_KEY) or "")
    if not recorded:
        return ResumeDecision(False, "fit record holds no table fingerprint")
    if not inputs_fingerprint_matches(recorded, [updated_csv]):
        return ResumeDecision(
            False, f"{updated_csv.name} changed on disk since it was fitted"
        )
    return decision


def _record_fit(
    midap_dir: Path,
    raw_csv: Path,
    updated_csv: Path,
    params: Mapping[str, Any],
    *,
    job: str,
) -> None:
    """Write the fit record LAST, after the table and its jump-gate sidecar.

    Best-effort: a record that could not be written costs one refit on the next
    run with `calculate_growth` off, never a stale reuse.
    """
    gate = _gate_record_path(updated_csv)
    try:
        write_job_manifest(
            midap_dir,
            stage="growth_analysis",
            job=job,
            outputs=[p for p in (updated_csv, gate) if p.is_file()],
            inputs=[raw_csv],
            params=params,
            extra={
                # Readable beside the hash: what the table was fitted with.
                "fit_settings": dict(params),
                FIT_TABLE_FINGERPRINT_KEY: fingerprint_inputs([updated_csv]),
            },
            name=FIT_RECORD_NAME,
        )
    except OSError as exc:
        logger.warning("Could not write the fit record for %s: %s", job, exc)


SPLIT_PROVENANCE_NAME = "split_provenance.json"


def _write_split_provenance(analysis_dir: Path, config: Mapping[str, Any]) -> None:
    """Record WHERE each split's analysis window starts, and why, beside the outputs.

    A split that starts later than the previous split's end + 1 skips frames, and that
    inset IS the settling cut. Nothing else on disk says whether the cut was measured or
    guessed. Per split the record holds:

    * ``frames_skipped_before``, derived from the configured ranges: 0 is contiguous,
      null is the first split;
    * ``rationale``, free text from ``splits.rationales`` (a name → text map): null
      means nobody stated one.

    This is a REPORTING artifact and never a scope input: nothing reads it back. It sits
    with the outputs, so deleting them deletes the claim about them. Best-effort: a
    failed write only warns, and a missing file means no declared splits or a run from
    before this existed.
    """
    ranges = _resolve_split_ranges(config)
    if not ranges:
        return
    rationales = _section(config, "splits").get("rationales") or {}
    if not isinstance(rationales, Mapping):
        rationales = {}
    entries: list[dict[str, Any]] = []
    prev_end: int | None = None
    for name, start, end in ranges:
        inset = None if prev_end is None else max(0, start - (prev_end + 1))
        entries.append(
            {
                "name": name,
                "range": [start, end],
                # Frames between the previous split's end and this one's start. A
                # non-zero value IS the settling cut; 0 means contiguous.
                "frames_skipped_before": inset,
                "rationale": str(rationales.get(name) or "") or None,
            }
        )
        prev_end = end
    payload = {
        "schema_version": 1,
        "note": (
            "The analysis window per split. `frames_skipped_before` is the "
            "settling cut, derived from the configured ranges. A null "
            "`rationale` means the cut was never stated — not that it was zero. "
            "Reporting only; nothing reads this back."
        ),
        "splits": entries,
    }
    try:
        save_json_atomic(analysis_dir / SPLIT_PROVENANCE_NAME, payload)
    except OSError as exc:
        logger.warning("Could not write split provenance: %s", exc)


#: Written into a test-mode scratch lineage dir: the PRODUCTION lineage dir it
#: was staged from, so the (large, read-only) tracking HDF5 is read in place.
PRODUCTION_LINEAGE_POINTER = "_production_lineage.txt"


def _lineage_h5(midap_dir: SplitLineage | Path) -> Path:
    """``tracking_strack.h5`` for a lineage dir, or for a test-mode scratch copy."""
    files = lineage_files(midap_dir)
    h5 = files.tracks_h5
    pointer = files.lineage_dir / PRODUCTION_LINEAGE_POINTER
    if not h5.exists() and pointer.is_file():
        return Path(pointer.read_text(encoding="utf-8").strip()) / h5.name
    return h5


def _warn_split_dirs_disagree(
    descriptors: Iterable[str], split_token: str | None
) -> None:
    """Say when the channels' split directories do not sanitise to the split token.

    Files are named from the token; a channel whose directory is
    spelled differently (``starved_Drug`` beside ``starvedDrug``) is still read, but the
    disagreement is reported rather than folded into a composite file name.
    """
    expected = split_file_suffix(split_token).lstrip("_")
    seen = sorted(
        {str(d) for d in descriptors if d} - ({expected} if expected else set())
    )
    if seen:
        logger.warning(
            "split %r: channel split directories read as %s — files are named for "
            "the split (%s)",
            split_token,
            ", ".join(seen),
            expected or "unsplit",
        )


def _stage_test_lineage(
    midap_dir: Path, tracking_root: Path, scratch_root: Path
) -> Path:
    """Copy a lineage dir's tables into ``scratch_root`` for a --test run.

    The growth recompute writes ``_updated.csv`` and its jump-gate sidecar BESIDE
    its input, and proximity rewrites the density columns there — so a test run
    on the real lineage dir replaced production tables ([INV-24]). The scratch
    copy mirrors the tree under ``scratch_root`` and points at the production
    HDF5 instead of copying it.
    """
    dest = scratch_root / midap_dir.relative_to(tracking_root)
    dest.mkdir(parents=True, exist_ok=True)
    # A split's cut folder may not exist before its first cut; its
    # stacks and the movie's table are read in place through its handle.
    for f in midap_dir.iterdir() if midap_dir.is_dir() else ():
        if f.is_file() and f.suffix in {".csv", ".json"}:
            shutil.copy2(f, dest / f.name)
    save_text_atomic(dest / PRODUCTION_LINEAGE_POINTER, str(midap_dir.resolve()) + "\n")
    return dest


def _per_frame_log_steps(log_area: Any, frames: Any) -> tuple[Any, Any]:
    """Adjacent-row ln(area) differences PER FRAME, and which steps have no elapsed
    time.

    The jump gate is a per-frame ceiling, so a step across a k-frame gap is divided by k. ``frames`` is ascending and may have gaps. It holds absolute frame
    numbers, or recorded acquisition times in units of the nominal interval.
    On contiguous frames the steps are bit-identical to ``np.diff(log_area)``.

    A step whose frame delta is not positive (the same frame twice in one track) has no
    rate. It is returned as ``inf``, always over the gate, so the track is cut there and
    neither same-frame mask is read as growth. The second return value flags it, so the
    caller can count it and keep it out of the noise floor.
    """
    steps = np.diff(log_area)
    # Float, not int: with recorded acquisition times `frames` is the
    # time in units of the nominal interval, so a delayed 10-min cycle at a 5-min
    # nominal divides its step by 2 instead of tripping the gate.
    dt = np.diff(np.asarray(frames, dtype=np.float64))
    bad = dt <= 0
    if not bad.any():
        # The contiguous case divides by exactly 1, which is an identity in IEEE.
        return steps / dt, bad
    out = np.full(steps.shape, np.inf)
    ok = ~bad
    out[ok] = steps[ok] / dt[ok]
    return out, bad


#: The per-window rate column of ``_updated.csv`` — a data format read by the
#: warehouse, the notebooks and the downstream runners; never rename it.
WINDOW_RATE_COLUMN = "growth_rate_sliding_window"
#: The per-track median columns (non-negative tracks; negative tracks in the
#: `_neg` column, whether or not a non-negative track exists) and the per-window fit-quality columns of ``_updated.csv``.
TRACK_RATE_COLUMN = "growth_rate_perHour"
NEGATIVE_TRACK_RATE_COLUMN = "growth_rate_perHour_neg"
WINDOW_FIT_COLUMNS = ("rmse", "r_squared")


def _leave_out_outside_chamber(
    table: Any,
    chamber_frame: tuple[tuple[int, int, int, int], tuple[int, int]] | None,
    name: str,
) -> tuple[Any, Any, dict[str, Any] | None]:
    """``(rows kept, wall gap before each kept row, record)``.

    A row whose rounded centroid lies past a measured wall (`outside_chamber`)
    is no cell of the chamber: it is left out, and the links to a track left
    with no row are blanked (`blank_absent_links`). The second value marks a
    kept row with a left-out row of its track between it and the track's
    previous kept row: the fit breaks the track there, as at a jump. The record
    is None with no ``chamber_frame``; with centroids outside the frame it is
    not applied and says why: the crop changed since the cells were measured.
    """
    import pandas as pd

    kept_all = np.zeros(len(table), dtype=bool)
    if chamber_frame is None:
        return table, kept_all, None
    bounds, shape = chamber_frame
    record: dict[str, Any] = {
        "rule": OUTSIDE_CHAMBER_RULE,
        "bounds": [int(v) for v in bounds],
        "frame_shape": [int(v) for v in shape],
    }
    outside, reason = rows_outside_chamber(table, chamber_frame)
    if reason is not None:
        logger.warning("%s: rows outside the chamber kept: %s", name, reason)
        return table, kept_all, {**record, "applied": False, "reason": reason}
    tids = table["trackID"].to_numpy()
    frames = table["frame"].to_numpy()
    # A wall gap per kept row, in each track's frame order (`_rows_by_track`'s).
    order = np.lexsort((frames, tids))
    out_sorted = outside[order]
    kept_pos = np.flatnonzero(~out_sorted)
    k_tid = tids[order][kept_pos]
    k_cum = np.cumsum(out_sorted)[kept_pos]
    gap = np.zeros(kept_pos.size, dtype=bool)
    gap[1:] = (k_tid[1:] == k_tid[:-1]) & (k_cum[1:] > k_cum[:-1])
    hole = np.zeros(len(table), dtype=bool)
    hole[order[kept_pos]] = gap
    kept = table[~outside].copy()
    linked = {"trackID_mother", "trackID_d1", "trackID_d2", "split"} <= set(
        kept.columns
    )

    def _tracks_with(frame: Any, column: str) -> set:
        return set(frame.loc[frame[column].notna(), "trackID"].tolist())

    if linked:
        mothered = _tracks_with(kept, "trackID_mother")
        dividing = _tracks_with(kept, "trackID_d1") | _tracks_with(kept, "trackID_d2")
        blank_absent_links(kept)
    gone = set(pd.unique(tids[outside]).tolist()) - set(
        pd.unique(tids[~outside]).tolist()
    )
    record.update(
        {
            "applied": True,
            "rows_left_out": int(outside.sum()),
            "tracks_left_out_whole": len(gone),
            "tracks_broken_at_wall": int(
                len(pd.unique(tids[~outside][hole[~outside]]))
            ),
            # Tracks whose mother, or whose every daughter, was left out whole.
            "founders_made": (
                len(mothered - _tracks_with(kept, "trackID_mother")) if linked else 0
            ),
            "divisions_undone": (
                len(
                    dividing
                    - _tracks_with(kept, "trackID_d1")
                    - _tracks_with(kept, "trackID_d2")
                )
                if linked
                else 0
            ),
        }
    )
    if outside.any():
        logger.info(
            "%s: %d rows centred past the chamber's walls left out (%d tracks whole, "
            "%d broken at the wall; %d founders made, %d divisions undone)",
            name,
            record["rows_left_out"],
            record["tracks_left_out_whole"],
            record["tracks_broken_at_wall"],
            record["founders_made"],
            record["divisions_undone"],
        )
    return kept.reset_index(drop=True), hole[~outside], record


def _rows_by_track(track_ids: Any, frames: Any) -> dict[int, Any]:
    """``{trackID: row positions}``, each track's rows in ascending frame order.

    ``np.lexsort`` is stable, so two rows of one track on the same frame keep
    their file order — a quicksort would order that tie arbitrarily.
    """
    order = np.lexsort((frames, track_ids))
    if order.size == 0:
        return {}
    sorted_ids = track_ids[order]
    starts = np.flatnonzero(np.r_[True, sorted_ids[1:] != sorted_ids[:-1]])
    ends = np.r_[starts[1:], order.size]
    return {
        int(sorted_ids[s]): order[s:e]
        for s, e in zip(starts.tolist(), ends.tolist(), strict=True)
    }


def _fit_one_window(
    x: Any, y: Any, frame_interval_min: float
) -> tuple[float, float, float] | None:
    """``(rate per hour, rmse, r²)`` of one window's OLS of ln(area) on x, or None.

    The operation order is fixed because the rounded rate is compared
    bit for bit downstream: numpy mean / dot / sum on the window's own arrays.
    None when x does not vary or the slope is NaN (a NaN area).
    """
    n = x.size
    x_mean = np.mean(x)
    dx = x - x_mean
    y_mean = float(np.mean(y))
    sxx = np.dot(dx, dx)
    if sxx == 0:
        return None
    slope = np.dot(dx, y - y_mean) / sxx
    if np.isnan(slope):
        return None
    rate = (slope * 60) / frame_interval_min
    fitted = y_mean + slope * dx
    resid_ss = np.sum((y - fitted) ** 2)
    total_ss = np.sum((y - y_mean) ** 2)
    r_sq = 1 - resid_ss / total_ss if total_ss > 0 else 0.0
    rmse = np.sqrt(resid_ss / (n - 2)) if n > 2 else float("nan")
    return float(rate), float(rmse), float(r_sq)


#: The window lengths the batched fit serves: for these numpy sums a window's
#: terms left to right, so `_fit_windows_batched` is bit for bit `_fit_one_window`.
#: From 8 terms numpy's pairwise sum changes the order (results ~1e-14 apart), so
#: any other length keeps the per-window loop.
_BATCHED_WINDOW_LENGTHS = range(3, 8)

#: Windows fitted per batch, which bounds the batched fit's working memory.
_BATCH_WINDOWS = 1 << 16

#: Windows of the once-per-process check that the batch equals the loop here.
_BATCH_PROBE_WINDOWS = 256


def _sum_left_to_right(terms: Any) -> Any:
    """Each row's sum, its terms added in column order."""
    total = terms[:, 0].copy()
    for j in range(1, terms.shape[1]):
        total += terms[:, j]
    return total


def _fit_windows_batched(
    x: Any, y: Any, starts: Any, window_len: int, frame_interval_min: float
) -> tuple[Any, Any, Any, Any]:
    """`_fit_one_window` for every window at once: ``(rate, rmse, r², fitted)``.

    ``x`` and ``y`` are float64 rows, a window being ``window_len`` consecutive
    ones from each of ``starts``. ``fitted`` is False where `_fit_one_window`
    returns None. Every step is that function's, in its order, with each sum taken
    left to right: bit-identical for `_BATCHED_WINDOW_LENGTHS` only.
    """
    n = window_len
    count = int(starts.size)
    rate = np.empty(count, dtype=np.float64)
    rmse = np.empty(count, dtype=np.float64)
    r_sq = np.empty(count, dtype=np.float64)
    fitted = np.empty(count, dtype=bool)
    span = np.arange(n)
    for lo in range(0, count, _BATCH_WINDOWS):
        part = slice(lo, lo + _BATCH_WINDOWS)
        idx = starts[part, None] + span
        xs, ys = x[idx], y[idx]
        # Every window is fitted here, the ones the caller then skips for an area
        # <= 0 included: their infinities are expected, and say nothing.
        with np.errstate(all="ignore"):
            y_mean = _sum_left_to_right(ys) / n
            dx = xs - (_sum_left_to_right(xs) / n)[:, None]
            dy = ys - y_mean[:, None]
            sxx = _sum_left_to_right(dx * dx)
            slope = _sum_left_to_right(dx * dy) / sxx
            rate[part] = (slope * 60) / frame_interval_min
            resid_ss = _sum_left_to_right(
                (ys - (y_mean[:, None] + slope[:, None] * dx)) ** 2
            )
            total_ss = _sum_left_to_right(dy**2)
            r_sq[part] = np.where(total_ss > 0, 1 - resid_ss / total_ss, 0.0)
            rmse[part] = np.sqrt(resid_ss / (n - 2))
        fitted[part] = ~((sxx == 0) | np.isnan(slope))
    return rate, rmse, r_sq, fitted


@cache
def _batched_fit_is_exact(window_len: int) -> bool:
    """Whether the batched fit reproduces `_fit_one_window` bit for bit here.

    The identity rests on how this numpy and its BLAS order a short sum, which a
    build may change. So once per process and window length both are run on a
    fixed set of windows, and the batch is used only when every bit agrees;
    otherwise the per-window loop stays.
    """
    rng = np.random.default_rng(window_len)
    n_rows = _BATCH_PROBE_WINDOWS + window_len - 1
    x = np.cumsum(rng.uniform(0.5, 2.0, size=n_rows))
    y = np.log(rng.uniform(0.3, 30.0, size=n_rows))
    starts = np.arange(_BATCH_PROBE_WINDOWS)
    rate, rmse, r_sq, fitted = _fit_windows_batched(x, y, starts, window_len, 3.0)
    for k in range(_BATCH_PROBE_WINDOWS):
        one = _fit_one_window(x[k : k + window_len], y[k : k + window_len], 3.0)
        if one is None or not fitted[k]:
            return False
        if one != (float(rate[k]), float(rmse[k]), float(r_sq[k])):
            return False
    return True


class _BatchedFits(NamedTuple):
    """Every kept track's window fits, flat: a track's start at ``first[trackID]``."""

    first: dict[int, int]
    usable: list[bool]
    rate: list[float]
    rmse: list[float]
    r_sq: list[float]


def _batch_track_fits(
    fit_queue: Sequence[int],
    kept_rows: Mapping[int, Any],
    *,
    window_len: int,
    x_all: Any,
    log_area: Any,
    area: Any,
    frame_interval_min: float,
    rsquared_threshold: float,
) -> _BatchedFits | None:
    """The sliding-window fits of every track in ``fit_queue``, or None for the loop.

    None when the window length is not one of `_BATCHED_WINDOW_LENGTHS`, the values
    are not float64, or this build's sums do not reproduce the loop
    (`_batched_fit_is_exact`). ``usable`` folds the loop's three skips: an area
    <= 0 in the window, no fit, and an r² under ``rsquared_threshold``.
    """
    if window_len not in _BATCHED_WINDOW_LENGTHS:
        return None
    if x_all.dtype != np.float64 or log_area.dtype != np.float64:
        return None
    if not _batched_fit_is_exact(window_len):
        return None
    tracks = [
        t
        for t in dict.fromkeys(fit_queue)
        if kept_rows.get(t) is not None and kept_rows[t].size >= window_len
    ]
    if not tracks:
        return _BatchedFits({}, [], [], [], [])
    sizes = np.array([kept_rows[t].size for t in tracks], dtype=np.int64)
    rows = np.concatenate([kept_rows[t] for t in tracks])
    row_start = np.r_[0, np.cumsum(sizes)[:-1]]
    n_windows = sizes - window_len + 1
    window_start = np.r_[0, np.cumsum(n_windows)]
    total = int(window_start[-1])
    starts = np.repeat(row_start - window_start[:-1], n_windows) + np.arange(total)
    rate, rmse, r_sq, usable = _fit_windows_batched(
        x_all[rows], log_area[rows], starts, window_len, frame_interval_min
    )
    usable &= ~(area[rows][starts[:, None] + np.arange(window_len)] <= 0).any(axis=1)
    if rsquared_threshold > 0:
        usable &= ~(r_sq < rsquared_threshold)
    return _BatchedFits(
        dict(zip(tracks, window_start[:-1].tolist(), strict=True)),
        usable.tolist(),
        rate.tolist(),
        rmse.tolist(),
        r_sq.tolist(),
    )


def _gate_and_fit_lineage_table(
    table_csv: str,
    *,
    min_image_number: int = MIN_IMAGE_NUMBER,
    pixel_size_um: float = PIXEL_SIZE_UM,
    frame_interval_min: float = TIME_BETWEEN_IMAGES_MIN,
    truncate_at_jump: bool = False,
    rsquared_threshold: float = 0.0,
    max_step_growth_rate_per_hour: float = MAX_STEP_GROWTH_RATE_PER_HOUR,
    stats: dict | None = None,
    frame_minutes: Mapping[int, float] | None = None,
    disturbed_frames: Sequence[int] | None = None,
    chamber_frame: tuple[tuple[int, int, int, int], tuple[int, int]] | None = None,
) -> tuple[dict, dict, dict, Any, float]:
    """Jump-gate one lineage table, fit every sliding window, write ``_updated.csv``.

    * With ``chamber_frame``, a row centred past a measured wall is left out
      (`_leave_out_outside_chamber`) and its track breaks there.
    * Per-frame ln(area) steps are gated at ``max_step_growth_rate_per_hour``. A jump
      splits the track into renumbered segments (``source_trackID`` /
      ``segment_index``), or truncates it.
    * Every run of ``min_image_number`` rows is an OLS window on ``frame_time_axis``.
      Its rate sits on the window's middle row; the track's median is
      ``growth_rate_perHour``, or ``growth_rate_perHour_neg`` when negative.
    * `SHARED_DISTURBANCE_COLUMN` labels the ``disturbed_frames`` each window holds
      (`NOT_ASSESSED` when None). No window is dropped for it.

    The gate record goes beside the table and into ``stats``. Returns a tuple the runner
    ignores: the non-negative medians, the unusable ids, the negative medians, the
    per-track table and the mean of the non-negative medians. A port of the Applet's
    window fit.
    """
    import pandas as pd

    table = pd.read_csv(table_csv)
    # Fresh segment ids start past every id the lineage stage wrote, kept or not.
    id_floor = int(table["trackID"].max()) + 1 if len(table) else 1
    table, wall_gap, outside_record = _leave_out_outside_chamber(
        table, chamber_frame, Path(table_csv).name
    )
    window_len = int(min_image_number)
    track_ids = table["trackID"].to_numpy()
    frames = table["frame"].to_numpy()
    to_x, time_record = frame_time_axis(frames, frame_minutes, frame_interval_min)
    # Square the pixel size first, then one multiply per row.
    area_um2 = table["area"].to_numpy(dtype=np.float64) * (
        pixel_size_um * pixel_size_um
    )
    with np.errstate(divide="ignore", invalid="ignore"):
        log_area = np.log(area_um2)

    per_frame_ceiling = (max_step_growth_rate_per_hour * frame_interval_min) / 60
    policy = "truncate" if truncate_at_jump else "split"
    counters = {
        "tracks_eligible": 0,
        "tracks_with_jump": 0,
        "tracks_discarded_whole": 0,
        "steps": 0,
        "steps_over_gate": 0,
        "steps_nonincreasing_frame": 0,
    }
    noise_parts: list[Any] = []

    new_ids = track_ids.copy()
    segment_of_row = np.zeros(len(table), dtype=np.int64)
    fresh_id = max(int(track_ids.max()) + 1 if track_ids.size else 1, id_floor)
    fit_queue: list[int] = []
    truncated_keys: set[tuple[int, int]] = set()

    original_rows = _rows_by_track(track_ids, frames)
    for tid in pd.unique(table["trackID"]).tolist():
        rows = original_rows[int(tid)]
        if rows.size < window_len:
            continue  # not eligible: never gated, never fitted, kept as read
        counters["tracks_eligible"] += 1
        steps, zero_dt = _per_frame_log_steps(
            log_area[rows], np.asarray(to_x(frames[rows]), dtype=np.float64)
        )
        # A step across rows left out at a wall is no step: never gated, never
        # noise, and the track breaks there as at a jump.
        across = wall_gap[rows[1:]]
        over = (np.abs(steps) > per_frame_ceiling) & ~across
        jumps = np.flatnonzero(over)
        breaks = np.flatnonzero(over | across)
        counters["steps"] += int(steps.size - across.sum())
        counters["steps_over_gate"] += int(jumps.size)
        counters["steps_nonincreasing_frame"] += int((zero_dt & ~across).sum())
        noise_parts.append(np.abs(steps[~zero_dt & ~across]))
        if breaks.size == 0:
            if not truncate_at_jump:
                fit_queue.append(int(tid))
            continue
        if jumps.size:
            counters["tracks_with_jump"] += 1
        if truncate_at_jump:
            cut = int(breaks[0]) + 1
            dropped = rows[cut:] if cut >= window_len else rows
            if cut < window_len:
                counters["tracks_discarded_whole"] += 1
            truncated_keys.update(
                zip(track_ids[dropped].tolist(), frames[dropped].tolist(), strict=True)
            )
            continue
        bounds = [0, *(breaks + 1).tolist(), rows.size]
        any_kept = False
        for seg_no, (lo, hi) in enumerate(zip(bounds[:-1], bounds[1:], strict=True)):
            seg_rows = rows[lo:hi]
            if seg_rows.size >= window_len:
                new_ids[seg_rows] = fresh_id
                segment_of_row[seg_rows] = seg_no
                fit_queue.append(fresh_id)
                fresh_id += 1
                any_kept = True
            else:
                segment_of_row[seg_rows] = -1
        if not any_kept:
            counters["tracks_discarded_whole"] += 1

    # Provenance BEFORE renumbering takes effect: the original id, segment 0.
    table["source_trackID"] = track_ids
    table["segment_index"] = 0
    survives = np.ones(len(table), dtype=bool)
    if truncate_at_jump:
        if truncated_keys:
            # By (trackID, frame) key: a repeated frame goes with its key.
            row_keys = zip(track_ids.tolist(), frames.tolist(), strict=True)
            survives = np.array([k not in truncated_keys for k in row_keys], dtype=bool)
            table = table[survives].copy()
        fit_queue = [int(t) for t in pd.unique(table["trackID"]).tolist()]
    else:
        table["trackID"] = new_ids
        table["segment_index"] = segment_of_row

    noise = np.concatenate(noise_parts) if noise_parts else np.empty(0)
    noise_median = float(np.median(noise)) if noise.size else None
    record: dict[str, Any] = {
        "frames_kept": int(len(table)),
        "gate_per_frame": float(per_frame_ceiling),
        "max_step_growth_rate_per_hour": float(max_step_growth_rate_per_hour),
        "policy": policy,
        "frame_times": time_record,
        "min_image_number": window_len,
        **counters,
        "outside_chamber": outside_record,
        "median_abs_dln_area": noise_median,
        "gate_to_noise": (
            per_frame_ceiling / noise_median
            if noise_median is not None
            and math.isfinite(noise_median)
            and noise_median > 0
            else None
        ),
    }
    if counters["tracks_eligible"]:
        n_eligible = counters["tracks_eligible"]
        noise_text = (
            f"gate/noise {record['gate_to_noise']:.2f}"
            if record["gate_to_noise"] is not None
            else "noise unmeasured"
        )
        logger.info(
            "Jump gate (%s): %.4f/frame (%.3f h^-1, %s); %d/%d steps over the gate "
            "(%.1f%%), %d/%d tracks with a jump (%.1f%%), %d/%d discarded whole "
            "(%.1f%%) in %s",
            policy,
            per_frame_ceiling,
            max_step_growth_rate_per_hour,
            noise_text,
            counters["steps_over_gate"],
            counters["steps"],
            100.0 * counters["steps_over_gate"] / max(counters["steps"], 1),
            counters["tracks_with_jump"],
            n_eligible,
            100.0 * counters["tracks_with_jump"] / n_eligible,
            counters["tracks_discarded_whole"],
            n_eligible,
            100.0 * counters["tracks_discarded_whole"] / n_eligible,
            Path(table_csv).name,
        )
    if stats is not None:
        stats.update(record)

    out_csv = Path(table_csv).with_name(f"{Path(table_csv).stem}_updated.csv")
    if not fit_queue:
        logger.warning(
            "No track of %s reaches %d rows — nothing to fit",
            Path(table_csv).name,
            window_len,
        )
        save_csv_atomic(out_csv, table, index=False)
        _write_gate_record(out_csv, record)
        return {}, {}, {}, pd.DataFrame(), 0

    # --- sliding-window fit over the kept tracks -----------------------------
    fit_ids = table["trackID"].to_numpy()
    fit_frames = table["frame"].to_numpy()
    fit_area = area_um2[survives]
    fit_log_area = log_area[survives]
    kept_rows = _rows_by_track(fit_ids, fit_frames)
    label_offset = window_len // 2
    window_values: dict[tuple[int, int], tuple[float, float, float]] = {}
    window_labels: dict[tuple[int, int], str] = {}
    nonneg_medians: dict[int, float] = {}
    neg_medians: dict[int, float] = {}
    unusable: dict[int, int] = {}
    summary_rows: list[dict[str, Any]] = []
    # Every window in one pass where that is bit-identical to the loop (window
    # lengths 3-7); None keeps the per-window fit below.
    batched = _batch_track_fits(
        fit_queue,
        kept_rows,
        window_len=window_len,
        x_all=np.asarray(to_x(fit_frames), dtype=np.float64),
        log_area=fit_log_area,
        area=fit_area,
        frame_interval_min=frame_interval_min,
        rsquared_threshold=rsquared_threshold,
    )
    for tid in fit_queue:
        rows = kept_rows.get(tid)
        if rows is None or rows.size < window_len:
            unusable[tid] = 0
            continue
        x = np.asarray(to_x(fit_frames[rows]), dtype=np.float64)
        y = fit_log_area[rows]
        a = fit_area[rows]
        track_frames = fit_frames[rows]
        held = (
            disturbances_held(track_frames.tolist(), window_len, disturbed_frames)
            if disturbed_frames
            else None
        )
        rates: list[float] = []
        first = batched.first[tid] if batched is not None else 0
        for k in range(rows.size - window_len + 1):
            if batched is not None:
                if not batched.usable[first + k]:
                    continue
                rate = batched.rate[first + k]
                rmse = batched.rmse[first + k]
                r_sq = batched.r_sq[first + k]
            else:
                if (a[k : k + window_len] <= 0).any():
                    continue
                fit = _fit_one_window(
                    x[k : k + window_len], y[k : k + window_len], frame_interval_min
                )
                if fit is None:
                    continue
                rate, rmse, r_sq = fit
                if rsquared_threshold > 0 and r_sq < rsquared_threshold:
                    continue
            rates.append(rate)
            label = int(track_frames[k + label_offset])
            # Rounded to 0.01 h^-1 on purpose: a stated Applet-parity behaviour,
            # not debt. Python's round is the pinned routine.
            window_values[(tid, label)] = (
                round(rate, WINDOW_RATE_DECIMALS),
                rmse,
                round(r_sq, R_SQUARED_DECIMALS),
            )
            if held is not None and held[k]:
                window_labels[(tid, label)] = ";".join(str(f) for f in held[k])
        if not rates:
            unusable[tid] = 0
            continue
        median = float(np.median(rates))
        if math.isnan(median):
            continue
        median = round(median, WINDOW_RATE_DECIMALS)
        if median >= 0:
            nonneg_medians[tid] = median
            summary_rows.append(
                {
                    "trackID": tid,
                    TRACK_RATE_COLUMN: median,
                    "n_images": int(rows.size),
                    "rate_std": float(np.std(rates)),
                }
            )
        else:
            neg_medians[tid] = median

    if window_values:
        nan = float("nan")
        if nonneg_medians:
            table[TRACK_RATE_COLUMN] = (
                table["trackID"].map(nonneg_medians).astype(np.float64)
            )
            if neg_medians:
                table[NEGATIVE_TRACK_RATE_COLUMN] = (
                    table["trackID"].map(neg_medians).astype(np.float64)
                )
        else:
            # No non-negative track: the negatives still go to the `_neg` column, as in
            # the mixed case, and the rate column stays absent as a value (
            # it used to hold the negative medians).
            table[TRACK_RATE_COLUMN] = nan
            if neg_medians:
                table[NEGATIVE_TRACK_RATE_COLUMN] = (
                    table["trackID"].map(neg_medians).astype(np.float64)
                )
        row_keys = list(zip(fit_ids.tolist(), fit_frames.tolist(), strict=True))
        empty = (nan, nan, nan)
        per_row = [window_values.get(k, empty) for k in row_keys]
        for i, column in enumerate((WINDOW_RATE_COLUMN, *WINDOW_FIT_COLUMNS)):
            table[column] = np.array([v[i] for v in per_row], dtype=np.float64)
        table[SHARED_DISTURBANCE_COLUMN] = [
            ""
            if k not in window_values
            else NOT_ASSESSED
            if disturbed_frames is None
            else window_labels.get(k, "")
            for k in row_keys
        ]
    table = table.sort_values(["trackID", "frame"], kind="mergesort")
    table = table.reset_index(drop=True)
    save_csv_atomic(out_csv, table, index=False)
    _write_gate_record(out_csv, record)

    per_track = pd.DataFrame(
        summary_rows,
        columns=["trackID", TRACK_RATE_COLUMN, "n_images", "rate_std"],
    )
    mean_rate = (
        float(pd.Series(list(nonneg_medians.values()), dtype=np.float64).mean())
        if nonneg_medians
        else 0.0
    )
    return nonneg_medians, unusable, neg_medians, per_track, mean_rate


def _presence_columns(stats: Mapping[str, Any]) -> dict[str, Any]:
    """The presence-window columns of one growth_data.csv row."""
    return {
        "present_first_frame": stats.get("present_first_frame", float("nan")),
        "present_last_frame": stats.get("present_last_frame", float("nan")),
        "present_n_frames": stats.get("present_n_frames", 0),
    }


def _put_window(by_frame: dict, frame: int, track: int, value: Any) -> None:
    """Set ``by_frame[frame][track] = value`` in a ``{frame: {trackID: rate}}`` map.

    A new frame becomes the LAST outer key and a new track the last inner key; an
    existing key keeps its position. The downstream means iterate these maps in
    insertion order, so the order is part of the output's bits.
    """
    if frame not in by_frame:
        by_frame[frame] = {}
    by_frame[frame][track] = value


def read_window_rates(
    table_csv: str,
    *,
    stats: dict | None = None,
    presence_min_cells: int = MIN_CORROBORATED_CELLS,
) -> tuple:
    """Read an ``_updated.csv`` back into per-window rate maps.

    Returns ``(positive, bad, negative, positive table, mean, counts)``:
    ``positive`` / ``negative`` are ``{frame: {trackID: rate}}`` over the windows
    with rate ≥ 0 / < 0, built in FILE order (the downstream means read them in
    that order); ``bad`` marks every row without a window rate; ``counts`` is
    ``{trackID: rows}``; ``mean`` is the positive-only window mean — NaN with no
    window at all, 0.0 when every window is negative (an arrested colony).

    ``stats`` (optional) receives the whole-channel statistics ``growth_data.csv``
    reports: cells per frame, the presence window, per-frame area and the
    area-weighted window sums behind the biomass and cell-number rates, and
    ``original_track_of`` (``{segment trackID: original trackID}`` through
    `label_stack_ids`), the cell `_agg_methods_from_nested` counts each window to;
    and ``disturbed_windows``, the ``(frame, trackID)`` of each window labelled with
    a shared disturbance, None when the table's windows were not labelled.

    Args:
        table_csv: Path of one lineage table (`track_output_strack_updated.csv`)
            carrying the sliding-window rate column.
        stats: A dict to fill in place with the whole-channel statistics, or `None`
            (default) to skip computing them.
        presence_min_cells: The smoothed cells-per-frame count a frame needs to count as
            inside the channel's presence window (default `MIN_CORROBORATED_CELLS`, 3);
            only read when `stats` is given.
    """
    import pandas as pd

    nan = float("nan")
    table = pd.read_csv(table_csv)
    if WINDOW_RATE_COLUMN not in table.columns:
        logger.warning(
            "%s has no %s column — no window rates",
            Path(table_csv).name,
            WINDOW_RATE_COLUMN,
        )
        if stats is not None:
            stats.update(
                {
                    "cells_per_frame_median": nan,
                    "present_first_frame": nan,
                    "present_last_frame": nan,
                    "present_n_frames": 0,
                    "window_area": {},
                    "frame_area": {},
                    "frame_cells": {},
                    "frame_window_sums": {},
                    "original_track_of": {},
                    "disturbed_windows": None,
                }
            )
        empty = pd.DataFrame(columns=["trackID", "frame", TRACK_RATE_COLUMN])
        return {}, {}, {}, empty, nan, {}

    table = table.dropna(subset=["trackID", "frame"])
    track_ids = table["trackID"].astype(int)
    frames = table["frame"].astype(int)
    rate = table[WINDOW_RATE_COLUMN]
    has_rate = rate.notna().to_numpy()

    if stats is not None:
        rows_on_frame = frames.value_counts().sort_index()
        frame_cells = {int(f): float(n) for f, n in rows_on_frame.items()}
        presence = presence_window(
            frame_cells, min_cells=presence_min_cells, missing_is_zero=True
        )
        stats["cells_per_frame_median"] = (
            float(np.median(list(frame_cells.values()))) if frame_cells else nan
        )
        stats["present_first_frame"] = (
            float(presence["first"]) if presence["first"] is not None else nan
        )
        stats["present_last_frame"] = (
            float(presence["last"]) if presence["last"] is not None else nan
        )
        stats["present_n_frames"] = int(presence["n_frames"])
        window_area: dict[tuple[int, int], float] = {}
        frame_area: dict[int, float] = {}
        frame_window_sums: dict[int, tuple[float, float]] = {}
        if "area" in table.columns:
            area = pd.to_numeric(table["area"], errors="coerce")
            frame_area = {
                int(f): float(v) for f, v in area.groupby(frames).sum().items()
            }
            rated_area = area[has_rate]
            rated_frames = frames[has_rate]
            rated_rate = rate[has_rate]
            for f, t, v in zip(
                rated_frames.tolist(),
                track_ids[has_rate].tolist(),
                rated_area.tolist(),
                strict=True,
            ):
                window_area[(f, t)] = float(v)
            weighable = (
                np.isfinite(rated_area) & (rated_area > 0) & np.isfinite(rated_rate)
            )
            weighted = (
                (rated_area * rated_rate)[weighable]
                .groupby(rated_frames[weighable])
                .sum()
            )
            weights = rated_area[weighable].groupby(rated_frames[weighable]).sum()
            frame_window_sums = {
                int(f): (float(weighted[f]), float(weights[f])) for f in weights.index
            }
        stats["window_area"] = window_area
        stats["frame_area"] = frame_area
        stats["frame_cells"] = frame_cells
        stats["frame_window_sums"] = frame_window_sums
        # The original track of each jump-gate segment id: the unit the
        # per-track aggregation counts, as the depth stage clusters on.
        originals = pd.to_numeric(label_stack_ids(table), errors="coerce")
        stats["original_track_of"] = {
            int(t): int(o)
            for t, o in zip(track_ids.tolist(), originals.tolist(), strict=True)
            if math.isfinite(o)
        }
        stats["disturbed_windows"] = None
        if SHARED_DISTURBANCE_COLUMN in table.columns:
            assessed, holds = label_state(table[SHARED_DISTURBANCE_COLUMN])
            if assessed[has_rate].all():
                at = has_rate & holds.to_numpy()
                stats["disturbed_windows"] = set(
                    zip(frames[at].tolist(), track_ids[at].tolist(), strict=True)
                )

    positive: dict[int, dict[int, float]] = {}
    negative: dict[int, dict[int, float]] = {}
    for f, t, r in zip(
        frames[has_rate].tolist(),
        track_ids[has_rate].tolist(),
        rate[has_rate].tolist(),
        strict=True,
    ):
        _put_window(positive if r >= 0 else negative, f, t, float(r))
    unrated: dict[int, dict[int, int]] = {}
    for f, t in zip(
        frames[~has_rate].tolist(), track_ids[~has_rate].tolist(), strict=True
    ):
        _put_window(unrated, f, t, 1)
    rows_per_track = {int(t): int(n) for t, n in track_ids.value_counts().items()}

    nonneg = has_rate & (rate.to_numpy() >= 0)
    positive_table = pd.DataFrame(
        {
            "trackID": track_ids[nonneg],
            "frame": frames[nonneg],
            TRACK_RATE_COLUMN: rate[nonneg],
        }
    )
    if nonneg.any():
        mean_rate = float(rate[nonneg].mean())
    else:
        # No window at all is absence of data; windows that are all negative are
        # an arrested colony, which the positive-only convention reports as 0.
        mean_rate = nan if not has_rate.any() else 0.0
    return positive, unrated, negative, positive_table, mean_rate, rows_per_track


# ---------------------------------------------------------------------------
# Window aggregation
# ---------------------------------------------------------------------------


def _is_real(value: Any) -> bool:
    """True for a finite numeric measurement — NaN/None/non-numeric are absences."""
    try:
        return math.isfinite(float(value))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False


def _signed_all_window_avg(*nested: dict) -> float:
    """Mean over *all* sliding-window rates (positive and negative).

    The signed ``growth_rate_all_windows`` metric: unlike the positive-only
    ``growth_rate``, this averages shrinking windows too, so it reflects net
    population growth (the headline data-science correction — keeping negatives
    in stops the dose-response biasing upward under drug). Iterates the nested
    ``{frame: {trackID: rate}}`` dicts, skipping NaNs.
    """
    vals: list[float] = []
    for src in nested:
        if not isinstance(src, dict):
            continue
        for tmap in src.values():
            if not isinstance(tmap, dict):
                continue
            for rate in tmap.values():
                try:
                    r = float(rate)
                except (TypeError, ValueError):
                    continue
                if not math.isnan(r):
                    vals.append(r)
    # Empty here means no windows at all (this metric keeps negatives, so an
    # arrested colony still contributes) — absence of data, hence NaN not 0.0.
    return float(np.mean(vals)) if vals else float("nan")


def _selected_positive_mean(selected: dict, signed_mean: float) -> float:
    """The interface ``growth_rate``: the mean of the selected non-negative windows.

    Every float value of ``selected`` (``{frame: {trackID: rate}}``) in insertion
    order — numpy's pairwise sum makes the order part of the bits. With none: NaN
    when the channel has no selected window at all (``signed_mean`` is NaN, absence
    of data), else 0.0 — selected windows exist but none grows, an arrested
    sub-population (the positive-only convention, as in ``read_window_rates``).
    """
    rates = [
        r
        for by_track in selected.values()
        for r in by_track.values()
        if isinstance(r, float)
    ]
    if rates:
        return float(np.mean(rates))
    return float("nan") if math.isnan(signed_mean) else 0.0


@dataclass(frozen=True)
class _ChannelSelection:
    """One channel's sliding windows restricted to its interface cell-frames.

    ``positive`` / ``negative`` are ``{frame: {trackID: rate}}`` over the SELECTED
    windows with rate ≥ 0 / finite rate < 0, in the reader's order (the downstream
    means read them in that order). ``positive_mean`` is the interface
    ``growth_rate`` (``_selected_positive_mean``); ``signed_mean`` the mean over
    every selected window, NaN when there is none. A rejected window is in
    neither map — named fields, so no caller can aggregate the wrong one
    (a positional slot once mixed them up).
    """

    positive: dict[int, dict[int, float]]
    negative: dict[int, dict[int, float]]
    positive_mean: float
    signed_mean: float


def _select_channel_windows(
    gfp_midap_dir: SplitLineage | Path,
    mch_midap_dir: SplitLineage | Path,
    gfp_proximal: dict,
    mch_proximal: dict,
    cell_stats: dict[str, dict] | None = None,
    pair: tuple[str, str] = (
        "GFP",
        "mCherry",
    ),  # channel-pair-exempt: test default; acquisition-level
) -> dict[str, _ChannelSelection] | None:
    """Both channels' windows restricted to the interface cell-frames.

    ``gfp_proximal`` / ``mch_proximal`` are the ``interface_verdicts`` maps,
    ``{(trackID, frame): bool}`` keyed by the ORIGINAL track id; they are re-keyed
    onto the jump gate's segment ids (``rekey_by_source_track``) before use, and a
    missing key is "not selected". ``cell_stats[channel]`` receives the reader's
    whole-channel statistics. Returns ``{channel: _ChannelSelection}`` in ``pair``
    order, or None when either channel has no ``_updated.csv``.
    """
    selections: dict[str, _ChannelSelection] = {}
    for midap_dir, verdict, channel in (
        (gfp_midap_dir, gfp_proximal, pair[0]),
        (mch_midap_dir, mch_proximal, pair[1]),
    ):
        table_csv = lineage_files(midap_dir).updated_csv
        if not table_csv.exists():
            logger.warning(
                "No %s for %s in %s", table_csv.name, channel, table_csv.parent
            )
            return None
        channel_stats: dict = {}
        positive, _unrated, negative, _table, _mean, _rows = read_window_rates(
            str(table_csv), stats=channel_stats
        )
        if cell_stats is not None:
            cell_stats[channel] = channel_stats
        chosen = rekey_by_source_track(verdict, table_csv)

        in_scope = [
            r
            for by_frame in (positive, negative)
            for f, by_track in by_frame.items()
            for t, r in by_track.items()
            if chosen.get((t, f), False) and isinstance(r, float) and not math.isnan(r)
        ]
        signed_mean = float(np.mean(in_scope)) if in_scope else float("nan")
        negatives_kept: dict[int, dict[int, float]] = {}
        for f, by_track in negative.items():
            for t, r in by_track.items():
                if chosen.get((t, f), False) and _is_real(r):
                    _put_window(negatives_kept, f, t, r)

        selected: dict[int, dict[int, float]] = {}
        for f, by_track in positive.items():
            for t, r in by_track.items():
                if chosen.get((t, f), False):
                    _put_window(selected, f, t, r)

        selections[channel] = _ChannelSelection(
            positive=selected,
            negative=negatives_kept,
            positive_mean=_selected_positive_mean(selected, signed_mean),
            signed_mean=signed_mean,
        )
    return selections


def _agg_methods_from_nested(
    pos_nested: Any,
    neg_nested: Any,
    original_track_of: Mapping[int, int] | None = None,
) -> dict[str, float | int]:
    """Per-track and length-weighted-per-track growth aggregations for one channel.

    ``pos_nested`` holds the non-negative windows and ``neg_nested`` the negative ones,
    as ``{frame: {trackID: rate}}``. For ``positive`` (>=0 windows) and ``signed`` (all
    windows) it returns ``per_track_*``, the mean of the tracks' median rates, and
    ``weighted_per_track_*``, the same medians weighted by each track's window count.
    They expose the length bias of the per-window rate; no metric or plot uses them.

    ``weighted_per_track_*`` is **not** the per-window mean: one track with rates
    ``[0, 0, 3]`` has median 0 and window mean 1.

    Only FINITE windows are counted, also in ``n_tracks``, because the caller's maps
    carry NaN as a display marker. A track is the ORIGINAL one:
    ``original_track_of`` (from ``read_window_rates``' ``stats``) maps each jump-gate
    segment id to it. An id it does not list is its own track.
    """
    track_of = original_track_of or {}
    pos_by_tid: dict[int, list[float]] = defaultdict(list)
    all_by_tid: dict[int, list[float]] = defaultdict(list)
    for nested, is_pos in ((pos_nested, True), (neg_nested, False)):
        if not isinstance(nested, dict):
            continue
        for _frame, tmap in nested.items():
            if not isinstance(tmap, dict):
                continue
            for tid, rate in tmap.items():
                try:
                    r = float(rate)
                except (TypeError, ValueError):
                    continue
                if not math.isfinite(r):
                    continue
                track = track_of.get(int(tid), int(tid))
                all_by_tid[track].append(r)
                if is_pos:
                    pos_by_tid[track].append(r)
    out: dict[str, float | int] = {}
    for metric, by_tid in (("positive", pos_by_tid), ("signed", all_by_tid)):
        meds = [float(np.median(v)) for v in by_tid.values() if v]
        lens = [len(v) for v in by_tid.values() if v]
        if meds:
            out[f"per_track_{metric}"] = float(np.mean(meds))
            out[f"weighted_per_track_{metric}"] = float(np.average(meds, weights=lens))
        else:
            out[f"per_track_{metric}"] = float("nan")
            out[f"weighted_per_track_{metric}"] = float("nan")
    out["n_tracks"] = len(all_by_tid)
    return out


def _shared_disturbance_columns(
    positive: Mapping[int, Mapping[int, float]],
    negative: Mapping[int, Mapping[int, float]],
    positive_mean: float,
    signed_mean: float,
    disturbed: Collection[tuple[int, int]] | None,
) -> dict[str, float]:
    """The shared-disturbance columns of one growth_data.csv row.

    Over the row's own windows (``positive`` / ``negative``, the selection behind
    ``positive_mean`` and ``signed_mean``): the share that hold a shared disturbance,
    and both headline rates computed without them. A sensitivity beside the headline,
    never a cut. With none held they are the headline's own values; with no window
    left NaN, never 0. All NaN when the windows were not assessed (``disturbed``
    None), or there is none.
    """
    share, twins = SHARED_DISTURBANCE_SHARE_COLUMN, WITHOUT_SHARED_DISTURBANCE
    keys = [
        (f, t)
        for nested in (positive, negative)
        for f, by_track in nested.items()
        for t in by_track
    ]
    if disturbed is None or not keys:
        return dict.fromkeys((share, *twins.values()), float("nan"))
    held = {k for k in keys if k in disturbed}
    n_held = len(held)
    if held:

        def without(nested: Mapping[int, Mapping[int, float]]) -> dict:
            return {
                f: {t: r for t, r in by_track.items() if (f, t) not in held}
                for f, by_track in nested.items()
            }

        kept = without(positive)
        signed_mean = _signed_all_window_avg(kept, without(negative))
        positive_mean = _selected_positive_mean(kept, signed_mean)
    return {
        share: n_held / len(keys),
        twins["growth_rate"]: float(positive_mean),
        twins["growth_rate_all_windows"]: float(signed_mean),
    }


def _cell_number_columns(
    stats: Mapping[str, Any], settings: _GrowthSettings, pos_num: int
) -> dict[str, float]:
    """The cell-number columns of one growth_data.csv row.

    From ``read_window_rates``' stats — the whole channel, every
    window, filtered by nothing — so in a proximity-filtered co-culture the biomass
    rate inside it is NOT ``growth_rate_biomass_weighted_all_windows``, which
    averages the proximal windows only. See ``CELL_NUMBER_METRIC``. The size
    slope runs on the position's recorded frame times, as the window fits do.
    """
    return cell_number_rate(
        stats.get("frame_area", {}),
        stats.get("frame_cells", {}),
        stats.get("frame_window_sums", {}),
        frame_interval_min=settings.time_between_images_min,
        pixel_size_um=settings.pixel_size_um,
        edge_frames=settings.min_image_number,
        frame_minutes=settings.frame_minutes.get(pos_num),
    )


def _biomass_weighted_from_nested(
    pos_nested: Any, neg_nested: Any, window_area: Mapping[tuple[int, int], float]
) -> dict[str, float]:
    """The BIOMASS-WEIGHTED twins of ``growth_rate`` / ``growth_rate_all_windows``.

    Averages the windows the headline means average, already filtered by the caller:
    ``pos_nested`` the non-negative ones, ``neg_nested`` the negative ones. Each is
    weighted by the cell's area at the window's middle frame (``window_area``, keyed
    ``(frame, trackID)``; see ``read_window_rates``). A filament then counts by its
    biomass, as a bulk measurement or optical flow sees it.

    Only the WITHIN-position mean changes: positions are weighted equally downstream.
    ``growth_significance`` tests window samples, so it keeps the per-window rate and
    never reads these.

    A window with no finite positive area is not weighable. With no weighable window
    both twins are NaN. With some but none non-negative, the positive-only twin is 0.0,
    as in the headline pair.
    """
    cols = BIOMASS_WEIGHTED_METRICS
    sums = {"pos": [0.0, 0.0], "all": [0.0, 0.0]}  # [sum w*r, sum w]
    for nested, is_pos in ((pos_nested, True), (neg_nested, False)):
        if not isinstance(nested, dict):
            continue
        for frame, tmap in nested.items():
            if not isinstance(tmap, dict):
                continue
            for tid, rate in tmap.items():
                try:
                    r = float(rate)
                    w = float(window_area.get((int(frame), int(tid)), float("nan")))
                except (TypeError, ValueError):
                    continue
                if not (math.isfinite(r) and math.isfinite(w) and w > 0):
                    continue
                sums["all"][0] += w * r
                sums["all"][1] += w
                if is_pos:
                    sums["pos"][0] += w * r
                    sums["pos"][1] += w
    all_windows = (
        sums["all"][0] / sums["all"][1] if sums["all"][1] > 0 else float("nan")
    )
    if sums["pos"][1] > 0:
        positive = sums["pos"][0] / sums["pos"][1]
    else:
        positive = float("nan") if math.isnan(all_windows) else 0.0
    return {
        cols["growth_rate"]: float(positive),
        cols["growth_rate_all_windows"]: float(all_windows),
    }


# ---------------------------------------------------------------------------
# Metadata / Cm table
# ---------------------------------------------------------------------------


def _write_factor_tables(
    source_dir: Path,
    analysis_dir: Path,
    config: Mapping[str, Any],
    progress_callback: ProgressCallback | None = None,
) -> None:
    """Write ``factors.csv`` + ``factors.json`` and warn on a degenerate axis.

    F2 of the experiment-factors plan. ``cm_concentrations.csv`` keeps being
    written by the caller as a deprecated alias — growth_database and user
    scripts read it — so this is purely additive.

    The warning is the half of this work that is not a missing feature: an
    experiment whose bound axis is constant currently collapses every
    dose-grouped analysis into one group and says nothing at all. It now names
    the factors that DO vary, so the fix is in the log rather than in a doc.
    """
    import pandas as pd

    table = load_factors(source_dir, dict(config))
    if not table:
        return
    try:
        write_profile(table, analysis_dir)
        # The identity record beside it: what the sheet says each channel IS,
        # for readers that cannot import the door.
        write_cell_identity(source_dir, dict(config), analysis_dir)
        for pos, reason in unbound_identity(source_dir, dict(config)).items():
            logger.warning(
                "growth_analysis: %s has no cell identity (colours and labels "
                "fall back to the fluorophore): %s",
                display_position_number(config, pos),
                reason,
            )
        rows = []
        positions = table.positions or sorted(
            {p for f in table.factors.values() for p in f.values}
        )
        for pos in positions:
            row: dict[str, Any] = {"Pos": pos}
            for name, factor in table.factors.items():
                row[name] = factor.values.get(pos)
            rows.append(row)
        if rows:
            save_csv_atomic(
                analysis_dir / "factors.csv", pd.DataFrame(rows), index=False
            )
    except OSError as exc:
        logger.warning("Could not write factor tables: %s", exc)
        return

    bound = table.role("group_by")
    declared = (
        str(((config.get("analysis") or {}).get("factors") or {}).get("group_by") or "")
        .strip()
        .lower()
        == POOLED
    )
    if declared:
        # `group_by: "none"` is a decision, not an omission: nothing warns.
        logger.info("group_by is 'none' — every grouped analysis pools deliberately")
    elif bound is None or not bound.varies:
        varying = [f.name for f in table.varying()]
        if varying:
            what = (
                f"'{bound.name}' is constant"
                if bound is not None
                else "no axis is bound"
            )
            _emit(
                progress_callback,
                f"WARNING: {what} — every grouped analysis will collapse to a "
                f"single group. Factors that vary: {', '.join(sorted(varying))}. "
                f"Set analysis.factors.group_by to one of them.",
            )
            logger.warning(
                "%s — analyses will pool. Candidates:\n%s", what, describe_axes(table)
            )


#: The header this function itself writes. A file carrying exactly this was
#: generated by a previous run and is ours to remove; anything else is
#: hand-authored and is left alone.
_GENERATED_CM_HEADER = "Pos,Description,Condition,Medium,Cm"


def _clear_generated_cm_table(analysis_dir: Path) -> None:
    """Remove a stale ``cm_concentrations.csv`` this function wrote earlier.

    A derived file that outlives its writer is the status-record-outliving-its-
    subject shape this repo keeps banning: the *wrong* copy (see
    :func:`_build_cm_table_from_metadata`) would sit there indefinitely, and
    ``growth_model``'s single-experiment mode auto-detects it beside
    ``growth_data.csv``. Only a file with our own generated header is removed —
    a hand-authored one (typically just ``Pos,Cm``) is somebody's input, not our
    output.
    """
    path = analysis_dir / CM_TABLE_FILENAME
    if not path.is_file():
        return
    try:
        first = path.read_text(encoding="utf-8-sig").splitlines()[:1]
    except (OSError, UnicodeDecodeError, IndexError):
        return
    if not first or first[0].strip() != _GENERATED_CM_HEADER:
        logger.info(
            "Leaving hand-authored %s alone (header is not the generated one)", path
        )
        return
    try:
        path.unlink()
    except OSError as exc:
        logger.warning("Could not remove stale %s: %s", path, exc)
        return
    logger.info(
        "Removed the derived %s: this experiment's sample sheet is the current "
        "schema, whose axis is recorded in factors.csv/factors.json instead",
        path,
    )


def _build_cm_table_from_metadata(source_dir: Path, analysis_dir: Path) -> Path | None:
    """Derive the legacy ``cm_concentrations.csv``, for a LEGACY sample sheet only.

    This is a legacy-schema parser (``Position;Sample;Treatment;Carbon``) and it
    was applied unconditionally, with no schema check — although `factors.py` has
    told the two ``Metadata.txt`` schemas apart via ``_looks_legacy`` since F1.
    Against the current schema every column it writes is empty or wrong: there is
    no ``Sample``/``Treatment``, ``Medium`` is filled from ``Carbon``, and ``Cm``
    falls through to ``Carbon`` as well — so the 2026-08-04 experiment got ``Cm = "Glucose"``
    while its real dose column (``Antibiotic_uM``) was never read. The warehouse
    then filed a sugar as a drug dose.

    A current-schema experiment gets ``factors.csv`` + ``factors.json`` instead
    (written by :func:`_write_factor_tables`), which carry every factor under its
    own name plus the resolved role bindings.
    """
    import pandas as pd

    metadata_path = source_dir / METADATA_FILENAME
    if not metadata_path.exists():
        return None
    if sample_sheet_is_legacy(source_dir) is not True:
        _clear_generated_cm_table(analysis_dir)
        return None
    try:
        raw_df = pd.read_csv(metadata_path, sep=";", engine="python", encoding="utf-8")
    except Exception as exc:  # noqa: BLE001 - besteffort
        logger.warning("Failed to parse %s: %s", metadata_path, exc)
        return None

    if "Position" not in raw_df.columns:
        logger.warning("Metadata %s missing 'Position' column", metadata_path)
        return None

    df = raw_df.copy()
    df.columns = [str(c).strip() for c in df.columns]
    df["Position"] = pd.to_numeric(df["Position"], errors="coerce")
    df = df.dropna(subset=["Position"])
    if df.empty:
        return None
    df["Position"] = df["Position"].astype(int)
    for col in ("Sample", "Treatment", "Carbon"):
        if col not in df.columns:
            df[col] = ""
        df[col] = df[col].fillna("").astype(str).str.strip()

    def _cm_val(text: str) -> float | None:
        m = re.search(r"cm\s*([0-9]+(?:\.[0-9]+)?)", text, re.IGNORECASE)
        return float(m.group(1)) if m else None

    def _condition_label(text: str) -> str:
        head, _, _ = text.partition("|")
        return head.strip() or text.strip()

    cm_from_treatment = df["Treatment"].apply(_cm_val)
    cm_from_carbon = df["Carbon"].apply(_cm_val)
    cm_numeric = cm_from_treatment.where(~cm_from_treatment.isna(), cm_from_carbon)
    cm_final = cm_numeric.astype(object)
    missing = cm_numeric.isna()
    if missing.any():
        fallback = df["Treatment"].where(df["Treatment"] != "", df["Carbon"])
        cm_final[missing] = fallback[missing]
    cm_numeric_only = pd.to_numeric(cm_final, errors="coerce")
    cm_final = cm_numeric_only.where(~cm_numeric_only.isna(), cm_final)

    rows = pd.DataFrame(
        {
            "Pos": df["Position"],
            "Description": df["Sample"],
            "Condition": df["Treatment"].apply(_condition_label),
            "Medium": df["Carbon"],
            "Cm": cm_final,
        }
    )
    cm_path = analysis_dir / CM_TABLE_FILENAME
    save_csv_atomic(cm_path, rows.sort_values("Pos"), index=False)
    logger.info("Level table written to %s", cm_path)
    return cm_path


# ---------------------------------------------------------------------------
# Per-position worker
# ---------------------------------------------------------------------------

#: Interface tables only: the share of the position × split × channel's
#: cell-frames the interface cut kept (an unmeasurable cell-frame counts as not
#: kept, as in `interface_verdicts`); 1.0 on the prototroph row of a default
#: ``interface_<R>um`` scope, which is unselected.
INTERFACE_KEPT_SHARE_COLUMN = "interface_kept_share"


def _kept_share(verdict: Mapping[tuple[int, int], bool]) -> float:
    """The share of a channel's cell-frames a verdict map keeps (NaN when empty)."""
    return float(np.mean(list(verdict.values()))) if verdict else float("nan")


def _interface_rows(
    pair: list[str],
    by_ch: Mapping[str, SplitLineage],
    gfp_verdict: dict,
    mch_verdict: dict,
    *,
    channel_split_labels: Mapping[str, str | None],
    split_descriptor: str | None,
    pos_num: int,
) -> list[dict] | None:
    """One interface scope's rows for a position × split, both channels.

    The same columns as a whole-chamber row over the SELECTED windows, except the
    ones that need a closed population: the cell-number rate and the
    whole-channel biomass rate are absent (not NaN) — an interface is not one.
    ``cells_per_frame_median`` and the presence window describe the whole
    channel, deliberately: they say whether the chamber is a replicate at all
    (``drop_sparse_channels``), which a subset of it cannot answer.
    """
    cell_stats: dict[str, dict] = {}
    selections = _select_channel_windows(
        by_ch[pair[0]],
        by_ch[pair[1]],
        gfp_verdict,
        mch_verdict,
        cell_stats=cell_stats,
        pair=(pair[0], pair[1]),
    )
    if selections is None:
        return None
    rows: list[dict] = []
    for channel, sel in selections.items():
        stats = cell_stats.get(channel, {})
        pos, neg = sel.positive, sel.negative
        rows.append(
            {
                "position": pos_num,
                "channel": channel,
                "growth_rate": float(sel.positive_mean),
                "growth_rate_all_windows": float(sel.signed_mean),
                **_biomass_weighted_from_nested(pos, neg, stats.get("window_area", {})),
                **_agg_methods_from_nested(pos, neg, stats.get("original_track_of")),
                "cells_per_frame_median": stats.get(
                    "cells_per_frame_median", float("nan")
                ),
                **_presence_columns(stats),
                "split_label": channel_split_labels.get(channel),
                "split_descriptor": split_descriptor,
                **_shared_disturbance_columns(
                    pos,
                    neg,
                    sel.positive_mean,
                    sel.signed_mean,
                    stats.get("disturbed_windows"),
                ),
            }
        )
    return rows


def _pooled_lineage_tables(
    settings: _GrowthSettings,
    pos_entries: Sequence[tuple[int, Path]],
    split_order: Sequence[str],
) -> list[Path]:
    """Lineage's own tables (`SplitLineage.movie_csv`) the run's positions and
    splits read, as the job resolves them (`_channel_lineage_dirs`)."""
    out: set[Path] = set()
    for split_token in split_order:
        for _pos, pos_dir in pos_entries:
            channel_paths = [(ch, pos_dir / ch) for ch in settings.channels]
            for _ch, files, _split in _channel_lineage_dirs(channel_paths, split_token):
                out.add(files.movie_csv)
    return sorted(out)


def _channel_lineage_dirs(
    channel_paths: list[tuple[str, Path]], split_token: str
) -> list[tuple[str, SplitLineage, str | None]]:
    """``[(channel, its lineage outputs, split label)]`` for one position and split.

    Each fluorescence channel that has a folder; a channel with no lineage for
    this split is absent (expected in a multi-split run), and a monoculture has
    only one channel folder at all. Shared by the run and `preview_resume`.
    ``split_token`` is one of `analysis_split_run_order`'s, never blank
    (`ROOT_SPLIT_TOKEN` for the unsplit layout).
    """
    resolved: list[tuple[str, SplitLineage, str | None]] = []
    for channel, path in channel_paths:
        if not path.is_dir():
            continue
        # The cut's writer: a split not cut yet, or cut from a movie table since
        # rebuilt, is resolved too, and cut again.
        files = split_lineage(
            path.parent, path.name, split_token, log=logger, unfinished=True
        )
        if files is not None:
            resolved.append((channel, files, files.split))
    return resolved


#: Marks a worker note that a split could not be cut out of a whole-movie table,
#: which the run carries into its message.
CUT_REFUSED = "not cut:"


def _split_cut_refusal(
    settings: _GrowthSettings, pos_num: int, files: SplitLineage
) -> str | None:
    """Why a split cannot be cut out of this whole-movie table, or ``None``.

    The split must be declared, and its window (within the export range) inside
    the span the movie was tracked over: a split added outside it needs the
    movie re-tracked, and a cut would silently lack its frames.
    The span rule and its advice are the readers' own (`window_outside_span`,
    `RETRACK_ADVICE`), so a reader and this writer refuse the same windows with
    the same words.
    """
    cut = settings.cut_window(pos_num, files.split or "")
    if cut is None:
        return (
            f"split {files.split!r} is not declared in splits.split_ranges, and a "
            "whole-movie table is cut only to a declared split"
        )
    name, (first, last) = cut
    span = files.layout.span
    if window_outside_span((first, last), span):
        tracked = f"{span[0]}-{span[1]}" if span else "an unrecorded span"
        return (
            f"split {name!r} (frames {first}-{last}) lies outside the frames the "
            f"movie was tracked over ({tracked}); {RETRACK_ADVICE}"
        )
    return None


def _window_fit_decision(
    settings: _GrowthSettings,
    pos_num: int,
    channel: str,
    files: SplitLineage,
    split_token: str,
) -> tuple[str, dict[str, Any], dict[str, Any], ResumeDecision]:
    """``(job, fit kwargs, record key, decision)`` for one lineage table.

    The ONE decision, which the run acts on and `preview_resume` counts.
    `calculate_growth` off is a speed switch, never a licence to reuse a table
    fitted under other settings: the record beside the table decides
    ([INV-21]).

    On a split cut out of a whole-movie table the record's input is
    the movie's table and its key holds the window and the cut rule, so a split
    moved re-cuts and refits it alone; a cut whose own record names another
    window is never reused.
    """
    fit_kwargs = _fit_kwargs(settings, pos_num)
    cut = settings.cut_window(pos_num, files.split or "") if files.is_cut else None
    if cut is not None and settings.disturbed_frames is not None:
        # A disturbance in another split is in none of this cut's windows, and must
        # not refit it.
        fit_kwargs["disturbed_frames"] = tuple(
            frames_inside(settings.disturbed_frames, cut[1])
        )
    params = _fit_params(fit_kwargs)
    if cut is not None:
        params["split_window"] = list(cut[1])
        params["split_cut_rule"] = SPLIT_CUT_RULE
    job = (
        f"growth fit {settings.shown(pos_num)} {channel}"
        f"{split_title_suffix(split_token)}"
    )
    if settings.calculate_growth:
        return job, fit_kwargs, params, ResumeDecision(False, REFIT_ALWAYS_REASON)
    if cut is not None and files.window != cut[1]:
        return (
            job,
            fit_kwargs,
            params,
            ResumeDecision(
                False,
                f"no current cut of frames {cut[1][0]}-{cut[1][1]} on disk"
                + (f" ({files.stale})" if files.stale else ""),
            ),
        )
    decision = _fit_is_current(
        files.lineage_dir,
        files.movie_csv,
        files.updated_csv,
        params,
        force=settings.force_refit,
    )
    return job, fit_kwargs, params, decision


def _clear_undeclared_cuts(
    settings: _GrowthSettings,
    pos_entries: Sequence[tuple[int, Path]],
    *,
    all_removed: bool = False,
) -> list[str]:
    """Remove each channel's cut of a split no longer declared.

    A cut folder (``lineage/splits/<split>/``) is growth_analysis's own output;
    once its split leaves ``splits.split_ranges`` it is an earlier run's, and a
    reader listing a channel's cuts would draw it. Returns each removed one as
    ``PosNN/<Channel>/<split>``. With no usable split declared, nothing is removed
    unless ``all_removed`` (`splits_were_removed`): every cut is then an earlier run's. A split's own tracking folder
    (``<Channel>/<split>/``) is no cut and is never touched.
    """
    if not settings.split_windows and not all_removed:
        return []
    removed: list[str] = []
    for _pos, pos_dir in pos_entries:
        for channel in settings.channels:
            # lineage-door-exempt: growth_analysis's own cut folders, removed whole
            cuts = pos_dir / channel / LINEAGE_DIR_NAME / SPLIT_CUTS_DIR_NAME
            for cut in sorted(cuts.iterdir()) if cuts.is_dir() else ():
                if not cut.is_dir() or (
                    _normalize_token(cut.name) in settings.split_windows
                ):
                    continue
                try:
                    shutil.rmtree(cut)
                except OSError as exc:
                    logger.warning("Could not remove %s: %s", cut, exc)
                    continue
                removed.append(f"{pos_dir.name}/{channel}/{cut.name}")
    return removed


def _cut_and_fit(
    files: SplitLineage,
    window: tuple[int, int],
    split_name: str,
    fit_kwargs: Mapping[str, Any],
) -> SplitLineage:
    """Cut one split out of the movie's table by rule P, then gate and fit it.

    Break-then-gate: the jump gate and the window fit run on the
    split's own rows, so ``segment_index`` restarts at its first frame and its
    gate record counts its own steps; ``source_trackID`` is the lineage stage's
    id. The cut's record (`SPLIT_CUT_RECORD_NAME`) is removed first and written
    last, so a reader never takes a half-written cut for a complete one.
    Returns the handle with its window.
    """
    import pandas as pd

    files.lineage_dir.mkdir(parents=True, exist_ok=True)
    record = files.lineage_dir / SPLIT_CUT_RECORD_NAME
    record.unlink(missing_ok=True)
    # The movie table's fingerprint before it is read: lineage rewriting it
    # meanwhile leaves a cut that reads stale, never one vouched for.
    source = fingerprint_inputs([files.movie_csv])
    movie = pd.read_csv(files.movie_csv)
    save_csv_atomic(files.raw_csv, cut_split_rows(movie, window), index=False)
    _gate_and_fit_lineage_table(str(files.raw_csv), **fit_kwargs)
    save_json_atomic(record, split_cut_record(window, split_name, source))
    return replace(files, window=window, stale=None)


def _process_position_split(
    settings: _GrowthSettings,
    pos_num: int,
    channel_paths: list[tuple[str, Path]],
    split_token: str,
    growth_results: dict[str, list[dict]],
    notes: list[str] | None = None,
    stage_under: tuple[Path, Path] | None = None,
    fits: list[tuple[str, bool, str]] | None = None,
) -> str:
    """Process one position×split into ``growth_results[scope]`` row lists.

    ``stage_under`` = ``(tracking_root, scratch_root)`` in test mode: every
    lineage dir is copied under the scratch root first and processed there.
    ``fits`` collects one ``(job, reused, reason)`` per table: the window fit's
    resume decision, for the driver to count and report.

    Returns a tri-state status: ``"ok"`` (results produced), ``"skip"`` (this
    position has no lineage for this split — expected in a multi-split experiment
    where splits don't cover every position; not a failure), or ``"fail"`` (a real
    processing error — missing required files, unloadable channel data).
    """
    resolved: list[tuple[str, SplitLineage, str | None]] = [
        (
            channel,
            replace(
                files, lineage_dir=_stage_test_lineage(files.lineage_dir, *stage_under)
            )
            if stage_under is not None
            else files,
            split,
        )
        for channel, files, split in _channel_lineage_dirs(channel_paths, split_token)
    ]

    if not resolved:
        # No channel has lineage for this split → this split simply doesn't cover
        # this position. Expected skip, not a stage failure.
        return "skip"

    split_suffix, split_descriptor = build_split_suffix(
        {ch: split for ch, _dir, split in resolved}
    )
    channel_split_labels = {
        ch: sanitize_split_label(split) for ch, _dir, split in resolved
    }

    # Required raw inputs per present channel, and (re)compute per-cell growth.
    for index, (channel, files, split) in enumerate(resolved):
        raw_csv = files.movie_csv
        h5 = _lineage_h5(files)
        if not raw_csv.exists() or not h5.exists():
            logger.warning(
                "Missing required lineage files for %s %s%s",
                settings.shown(pos_num),
                channel,
                split_title_suffix(split_token),
            )
            return "fail"
        if files.is_cut and (refusal := _split_cut_refusal(settings, pos_num, files)):
            if notes is not None:
                notes.append(
                    f"{settings.shown(pos_num)} {channel}"
                    f"{split_title_suffix(split_token)}: {CUT_REFUSED} {refusal}"
                )
            return "fail"
        updated = files.updated_csv
        job, fit_kwargs, params, decision = _window_fit_decision(
            settings, pos_num, channel, files, split_token
        )
        log_resume_decision(job, decision)
        if fits is not None:
            fits.append((job, decision.complete, decision.reason))
        if not decision:
            if files.is_cut:
                name, window = settings.cut_window(pos_num, files.split or "") or (
                    "",
                    (0, 0),
                )
                files = _cut_and_fit(files, window, name, fit_kwargs)
                resolved[index] = (channel, files, split)
            else:
                _gate_and_fit_lineage_table(str(raw_csv), **fit_kwargs)
            _record_fit(files.lineage_dir, raw_csv, updated, params, job=job)

    # An interface needs both strains; only build one when both are present.
    both = len(resolved) == 2
    by_ch: dict[str, SplitLineage] = {ch: d for ch, d, _s in resolved}
    # The two channels in the order `growth_channels` resolved them. Reading them
    # off `resolved` rather than naming the pair is what lets a
    # differently-labelled experiment run at all.
    pair = [ch for ch, _d, _s in resolved]
    # ...and when both actually have tracked cells: an empty channel has no
    # partner to be near, so there is no interface scope to build (see
    # has_track_rows). The whole-chamber rows below are unaffected.
    if both and not all(has_track_rows(by_ch[ch].raw_csv) for ch in pair):
        if notes is not None:
            notes.append(
                f"{settings.shown(pos_num)}{split_title_suffix(split_token)}: a channel has "
                "no tracked cells — no interface scope for this position"
            )
        both = False
    # The whole-chamber rows: every window of every cell, per present channel
    # (GFP pos=gd/neg=gi, avg=ga from the updated CSV). Monoculture and
    # co-culture alike.
    whole_rows: dict[str, dict] = {}
    for channel, files, _split in resolved:
        updated = files.updated_csv
        if not updated.exists():
            logger.warning(
                "Could not load channel data for %s %s",
                settings.shown(pos_num),
                channel,
            )
            return "fail"
        _ch_stats: dict = {}
        (gd, _gb, gi, _gdf, ga, _gfc) = read_window_rates(str(updated), stats=_ch_stats)
        avg = float(ga) if ga is not None else float("nan")
        avg_all = _signed_all_window_avg(gd, gi)
        agg = _agg_methods_from_nested(gd, gi, _ch_stats.get("original_track_of"))
        bw = _biomass_weighted_from_nested(gd, gi, _ch_stats.get("window_area", {}))
        whole_rows[channel] = {
            "position": pos_num,
            "channel": channel,
            "growth_rate": avg,
            "growth_rate_all_windows": float(avg_all) if avg_all is not None else avg,
            **bw,
            **_cell_number_columns(_ch_stats, settings, pos_num),
            **agg,
            "cells_per_frame_median": _ch_stats.get(
                "cells_per_frame_median", float("nan")
            ),
            **_presence_columns(_ch_stats),
            "split_label": channel_split_labels.get(channel),
            "split_descriptor": split_descriptor,
            **_shared_disturbance_columns(
                gd, gi, avg, avg_all, _ch_stats.get("disturbed_windows")
            ),
        }
        growth_results.setdefault(WHOLE_CHAMBER, []).append(whole_rows[channel])
    # The interface scopes: the same windows, restricted to the
    # cell-frames within R of the partner, from the `proximity` stage's table.
    # Co-culture only; a monoculture has no partner and no interface.
    # `interface_both_<R>um` selects both strains; the default `interface_<R>um` takes
    # the auxotroph's selected rows and the prototroph's WHOLE-CHAMBER row —
    # the very row above, minus the columns an interface table never has, so the two can
    # only agree.
    if both and settings.distances_um:
        verdicts = [
            interface_verdicts(
                by_ch[ch], settings.distances_um, settings.interface_threshold
            )
            for ch in pair
        ]
        if verdicts[0] is None or verdicts[1] is None:
            if notes is not None:
                notes.append(
                    f"{settings.shown(pos_num)}{split_title_suffix(split_token)}: no "
                    f"{PROXIMITY_CSV_NAME} for both channels — run `proximity` first; "
                    "no interface scope for this position"
                )
        else:
            for d in settings.distances_um:
                if d not in verdicts[0] or d not in verdicts[1]:
                    if notes is not None:
                        notes.append(
                            f"{settings.shown(pos_num)}{split_title_suffix(split_token)}: "
                            f"the proximity table has no {distance_token(d)} column — "
                            "re-run `proximity` for the configured distances"
                        )
                    continue
                rows = _interface_rows(
                    pair,
                    by_ch,
                    verdicts[0][d],
                    verdicts[1][d],
                    channel_split_labels=channel_split_labels,
                    split_descriptor=split_descriptor,
                    pos_num=pos_num,
                )
                if not rows:
                    continue
                # How much of the channel the cut kept: a fixed bar keeps
                # different shares of differently mixed chambers, so a replicate
                # comparison needs it beside the rate.
                kept = {
                    pair[0]: _kept_share(verdicts[0][d]),
                    pair[1]: _kept_share(verdicts[1][d]),
                }
                for r in rows:
                    r[INTERFACE_KEPT_SHARE_COLUMN] = kept[r["channel"]]
                growth_results.setdefault(interface_scope(d, both=True), []).extend(
                    rows
                )
                # This position's own prototroph; a position
                # without a pair writes no default-scope rows.
                proto = settings.interface_prototroph_by_position.get(pos_num)
                if proto in whole_rows:
                    chamber_row = {
                        k: v
                        for k, v in whole_rows[proto].items()
                        if k not in CELL_NUMBER_COLUMNS
                    }
                    # Unselected: the row describes every cell-frame.
                    chamber_row[INTERFACE_KEPT_SHARE_COLUMN] = 1.0
                    growth_results.setdefault(interface_scope(d), []).extend(
                        chamber_row if r["channel"] == proto else r for r in rows
                    )
    return "ok"


def _process_position(
    settings: _GrowthSettings,
    pos_num: int,
    pos_dir: Path,
    split_token: str,
    growth_results: dict[str, list[dict]],
    notes: list[str] | None = None,
    scratch_tracking: Path | None = None,
    fits: list[tuple[str, bool, str]] | None = None,
) -> str:
    """Process one position; returns the tri-state of _process_position_split.

    ``notes`` collects worker-side diagnostics for the **main thread** to log —
    this runs in a worker process, whose logger output never reaches the console.
    """
    # Co-culture ships two channels; a monoculture ships one. Process whichever
    # channel folder(s) exist; fail only if none does. The NAMES come from the
    # config through `settings.channels` — this used to open the literal
    # `pos_dir / "GFP"` and `pos_dir / "mCherry"`, so a Phase-only experiment had
    # no channel folder to process and the position failed.
    channel_paths = [(ch, pos_dir / ch) for ch in settings.channels]
    if not any(path.is_dir() for _ch, path in channel_paths):
        logger.warning(
            "No %s channel folder under %s",
            " or ".join(settings.channels) or "fluorescence",
            pos_dir,
        )
        return "fail"

    return _process_position_split(
        settings,
        pos_num,
        channel_paths,
        split_token,
        growth_results,
        notes=notes,
        stage_under=(
            (pos_dir.parent, scratch_tracking) if scratch_tracking is not None else None
        ),
        fits=fits,
    )


def _run_pos_job(
    job: tuple[int, Path],
    *,
    settings: _GrowthSettings,
    split_token: str,
    scratch_tracking: Path | None = None,
) -> tuple[int, str, dict[str, list[dict]], list[str], list[tuple[str, bool, str]]]:
    """Single-arg adapter so ``run_jobs_parallel`` can drive ``_process_position``.

    Module-level (picklable by reference) for the multi-process backends; builds
    fresh result lists per call (pure — no shared state) and returns them for the
    main thread to merge. The worker is pyplot-free. The second tuple element is
    the tri-state status ("ok" / "skip" / "fail"); the last, the window fits'
    resume decisions.
    """
    pos_num, pos_dir = job
    local_gr: dict[str, list[dict]] = {}
    local_notes: list[str] = []
    local_fits: list[tuple[str, bool, str]] = []
    try:
        status = _process_position(
            settings,
            pos_num,
            pos_dir,
            split_token,
            local_gr,
            notes=local_notes,
            scratch_tracking=scratch_tracking,
            fits=local_fits,
        )
    finally:
        gc.collect()
    return pos_num, status, local_gr, local_notes, local_fits


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def _split_run_order(
    config: Mapping[str, Any],
    settings: _GrowthSettings,
    tracking_root: Path,
    positions: Sequence[int],
) -> tuple[list[str], list[str]]:
    """The splits a run fits, and the stale tracking folders it leaves alone.

    Shared by `run` and `preview_resume`. A ``selected_splits`` selection is
    taken as it stands. Without one, the splits come from the tracking tree,
    and while ``splits.split_ranges`` declares splits a folder of an undeclared
    split (a renamed one) and the channel root (the unsplit run from before
    splits were added) are named as stale, not fitted. Raises
    ``ValueError`` on a split declaration two folders would share.
    """
    return analysis_split_run_order(
        tracking_root,
        declared=[name for name, _s, _e in _resolve_split_ranges(config)],
        selected_splits=settings.selected_splits,
        positions=positions,
        # The strain channels this experiment has, not the literal pair.
        channels=settings.channels,
        excludes=CHANNEL_SPLIT_EXCLUDES,
    )


def _cell_props_refusal(
    settings: _GrowthSettings,
    pos_entries: Sequence[tuple[int, Path]],
    split_order: Sequence[str],
) -> str | None:
    """The refusal of a lineage table built without its cell properties, over
    the scope a run fits; shared by `run` and its verifier."""
    return skipped_cell_props_refusal(
        lin.updated_csv  # the refusal reads lineage's own table beside it first
        for lin in _scope_lineages(settings, pos_entries, split_order)
    )


def _scope_lineages(
    settings: _GrowthSettings,
    pos_entries: Sequence[tuple[int, Path]],
    split_order: Sequence[str],
) -> list[SplitLineage]:
    """Every (position, split, channel) handle a run fits, a cut not yet made or
    out of date included (its writer is this stage)."""
    return [
        lin
        for _p, pos_dir in pos_entries
        for token in split_order
        for ch in settings.channels
        if (lin := split_lineage(pos_dir, ch, token, unfinished=True)) is not None
    ]


def _outside_chamber_details(
    config: Mapping[str, Any],
    settings: _GrowthSettings,
    pos_entries: Sequence[tuple[int, Path]],
    split_order: Sequence[str],
    *,
    count: bool,
) -> dict[str, Any]:
    """``details["outside_chamber"]``: where rows centred past a wall left the fit.

    ``positions`` names each fitted position whose crop runs past a measured
    wall, with its bounds and (``count``: the real run's tables) the rows each
    table left out, from the gate records. ``walls_not_recorded``
    names the fitted positions whose walls were never measured, where every row
    is kept for want of a measurement, never because the crop holds no margin.
    """
    positions: dict[str, Any] = {}
    for pos, pos_dir in pos_entries:
        chamber = settings.chamber_frames.get(int(pos))
        if chamber is None:
            continue
        entry: dict[str, Any] = {
            "bounds": list(chamber[0]),
            "frame_shape": list(chamber[1]),
        }
        if count:
            left_out: dict[str, int] = {}
            for token in split_order:
                for ch in settings.channels:
                    lin = split_lineage(pos_dir, ch, token)
                    if lin is None:
                        continue
                    try:
                        gate = json.loads(
                            _gate_record_path(lin.updated_csv).read_text("utf-8")
                        )
                    except (OSError, ValueError):
                        continue
                    rec = gate.get("outside_chamber") or {}
                    if rec.get("applied"):
                        key = ch if token == ROOT_SPLIT_TOKEN else f"{ch}/{token}"
                        left_out[key] = int(rec.get("rows_left_out", 0))
            entry["rows_left_out"] = left_out
        positions[settings.shown(pos)] = entry
    return {
        "rule": OUTSIDE_CHAMBER_RULE,
        "positions": positions,
        "walls_not_recorded": [
            settings.shown(pos)
            for pos, _d in pos_entries
            if not walls_recorded(config, position_name(pos))
        ],
    }


def _stale_split_note(stale: Sequence[str]) -> str:
    """The message's sentence naming the stale split folders, ``""`` for none."""
    return stale_split_note(stale, verb="Not fitted")


def _run_positions(
    config: Mapping[str, Any],
    settings: _GrowthSettings,
    tracking_root: Path,
    *,
    test: bool,
) -> list[tuple[int, Path]]:
    """``[(position number, Tracking/PosNN)]`` a run processes; shared with the preview.

    In test mode ([INV-11]) the one door shared with growth_time_analysis: the
    same positions, and >= 2 levels where the experiment has them, so a test
    table reaches past one level. `growth_model --test` no longer
    fits it: one position per level is still too few, so it reads the full run's
    table. Read from the sample sheet, so it needs no table that this
    run has not written yet.
    """
    pos_entries = _discover_tracking_positions(
        tracking_root, settings.positions or None, config=config
    )
    if not test or not pos_entries:
        return pos_entries
    return test_scope_positions(
        pos_entries,
        test=True,
        level_of=build_group_map(settings.source_directory, dict(config)),
        key=lambda entry: entry[0],
    )


def preview_resume(
    config: Mapping[str, Any], *, test: bool = False, count_expensive: bool = False
) -> ResumePreview:
    """How many window fits a re-run would reuse, and how many it would refit.

    Read by ``friendchip plan``. Only the window fits resume, and only with
    ``growth_analysis.calculate_growth`` off; the tables and figures under
    ``Growth_rates_analysis/`` are always rebuilt. Each table's verdict is the
    same ``_window_fit_decision`` the run makes. Its key holds the
    frame times: with no ``Tiff/_frame_times.json`` and raw files present they
    come from opening every raw file, so the count is left out, with a note
    saying so, unless ``count_expensive`` asks for it. So is it when the
    record of the shared disturbances, in the key too, is not current: finding them
    reads every position's lineage table.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`); the
            `growth_analysis` section, the positions and the tracking tree are read.
        test: Preview the test-mode run, which fits scratch copies of the same
            tables (their records copied with them) for the test positions only.
        count_expensive: Build a missing frame-times record from the raw files, and
            look for the shared disturbances again, to count (``plan
            --count-all``); nothing is written either way.
    """
    stage = "growth_analysis"
    if not source_directory(config):
        return ResumePreview(stage, note="source_directory not set in config")
    try:
        settings = _build_settings(config, quiet=True)
    except ValueError as exc:
        return ResumePreview(stage, note=str(exc))
    if settings.calculate_growth:
        return ResumePreview(stage, note=REFIT_ALWAYS_REASON)
    settings.force_refit = force_recompute(config)
    # Read the frame-times record, never backfill it; build it from the raw files
    # only when `plan --count-all` asked.
    record, raw_unread = _frame_times_in_memory(
        *_frame_time_dirs(config, settings), read_raw=count_expensive
    )
    if raw_unread:
        return ResumePreview(stage, note=not_counted_note(FRAME_TIMES_PREVIEW_COST))
    _apply_frame_times(config, settings, record)
    tracking_root = _resolve_tracking_root(settings.source_directory)
    if tracking_root is None:
        return ResumePreview(stage, note="no Tracking/ output to fit")
    pos_entries = _run_positions(config, settings, tracking_root, test=test)
    if not pos_entries:
        return ResumePreview(stage, note="no position folders matched the selection")
    try:
        split_order, _stale = _split_run_order(
            config, settings, tracking_root, [p for p, _ in pos_entries]
        )
    except ValueError as exc:
        return ResumePreview(stage, note=str(exc))
    disturbances = current_shared_disturbances(
        config, tracking_root, settings.source_directory / ANALYSIS_DIR_NAME
    )
    if disturbances is None:
        if not count_expensive:
            return ResumePreview(
                stage, note=not_counted_note(DISTURBANCES_PREVIEW_COST)
            )
        disturbances = find_shared_disturbances(config, tracking_root)
    settings.disturbed_frames = _frames_to_label(disturbances)
    skip = redo = unknown = 0
    reasons: list[str] = []
    for split_token in split_order:
        for pos_num, pos_dir in pos_entries:
            channel_paths = [(ch, pos_dir / ch) for ch in settings.channels]
            for channel, files, _split in _channel_lineage_dirs(
                channel_paths, split_token
            ):
                if not files.movie_csv.exists():
                    unknown += 1
                    continue
                job, _kw, _params, decision = _window_fit_decision(
                    settings, pos_num, channel, files, split_token
                )
                if decision:
                    skip += 1
                else:
                    redo += 1
                    if len(reasons) < 3:
                        reasons.append(f"{job}: {decision.reason}")
    return ResumePreview(
        stage, skip=skip, redo=redo, unknown=unknown, reasons=tuple(reasons)
    )


def run(
    config: Mapping[str, Any],
    *,
    test: bool = False,
    progress_callback: ProgressCallback | None = None,
) -> StageResult:
    """Compute growth rates from lineage tracking outputs.

    Reads from Tracking/PosNN/<channel>/lineage/ and writes:
      - <tracking_root>/PosNN/<ch>/lineage/track_output_strack_updated.csv
        (+ its `_jump_gate.json` sidecar and the fit record `_growth_fit_job.json`;
        with `calculate_growth` off a table is reused only when that record
        matches)
      - Growth_rates_analysis/<scope>/growth_data.csv (one per analysis scope) and
        its figures under <scope>/plots/
      - Growth_rates_analysis/growth_scopes.json, shared_disturbances.json (the
        frames the windows are labelled by), split_provenance.json,
        factors.csv + factors.json, cell_identity.json, figure_colours.json (the
        colours a study draws this experiment's channels in; a real run only)
      - Growth_rates_analysis/cm_concentrations.csv (a legacy-schema sample sheet only)

    Without `growth_analysis.selected_splits`, the splits come from the tracking
    tree; while `splits.split_ranges` declares splits, a folder of a split it does
    not declare (a renamed split) and the unsplit root (from before splits were
    added) are named in the message and `details["stale_split_folders"]`, not
    fitted.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`).
        test: Test mode (`--test`): the highest-numbered position at the lowest and at
            the highest level, under `Growth_rates_analysis/Verifications/`, on scratch
            copies of the lineage tables.
        progress_callback: Called with each progress message (one string) on the driver;
            `None` sends them to the log at INFO instead.
    """
    import pandas as pd

    src_str = source_directory(config)
    if not src_str:
        return StageResult("growth_analysis", 1, "source_directory not set in config")

    if not test:
        # The walls the fit leaves rows outside of, measured where no
        # current record exists; `_build_settings` (and the verifier) only read it.
        try:
            positions = _resolve_positions_int(config)
        except ValueError as exc:
            return StageResult("growth_analysis", 1, str(exc))
        measure_back_walls(config, [position_name(n) for n in positions])
    try:
        settings = _build_settings(config)
    except ValueError as exc:
        return StageResult("growth_analysis", 1, str(exc))
    source_dir = settings.source_directory
    settings.force_refit = force_recompute(config)
    frame_time_warnings = _load_frame_times(config, settings, test=test)
    for line in frame_time_warnings:
        logger.warning("Frame times: %s", line)
        _emit(progress_callback, f"Frame times: {line}")

    tracking_root = _resolve_tracking_root(source_dir)
    if tracking_root is None:
        return StageResult(
            "growth_analysis",
            1,
            f"Tracking directory not found under {source_dir} "
            f"(expected '{TRACKING_DIR_NAME}/' or '{LEGACY_TRACKING_DIR_NAME}/')",
        )

    pos_entries = _run_positions(config, settings, tracking_root, test=False)

    if not pos_entries:
        return StageResult(
            "growth_analysis", 1, "No position folders matched the current selection"
        )

    if test:
        pos_entries = _run_positions(config, settings, tracking_root, test=True)
        _emit(
            progress_callback,
            "Test mode: processing "
            + display_position_list(config, [p for p, *_ in pos_entries]),
        )

    position_ids = [p for p, _ in pos_entries]
    try:
        split_order, stale_folders = _split_run_order(
            config, settings, tracking_root, position_ids
        )
    except ValueError as exc:
        return StageResult("growth_analysis", 1, str(exc))
    if stale_folders:
        _emit(progress_callback, _stale_split_note(stale_folders).strip())

    # The fit reads each cell's area off the lineage table: one built without
    # its cell properties is refused by name, before anything is written.
    refusal = _cell_props_refusal(settings, pos_entries, split_order)
    if refusal:
        return StageResult("growth_analysis", 1, refusal)

    analysis_dir = source_dir / ANALYSIS_DIR_NAME
    analysis_dir.mkdir(parents=True, exist_ok=True)

    # [INV-24] A test run writes NOTHING into the production tree: every table
    # below goes to `out_dir`, and the lineage recompute runs on scratch copies
    # under `scratch_tracking`. It used to replace growth_data.csv
    # with a one-position table and rewrite the real `_updated.csv` files.
    verification_root: Path | None = None
    scratch_tracking: Path | None = None
    if test:
        # Where a --test run writes ([INV-24]): `Growth_rates_analysis/Verifications/`,
        # the real layout mirrored beneath it (was
        # `GrowthRate_verification/`). growth_analysis heads the Growth_rates_analysis
        # chain, so a test run starts the test tree afresh: every preview under it
        # derives from the table this run replaces.
        verification_root = analysis_dir / VERIFICATIONS_DIR_NAME
        if verification_root.exists():
            shutil.rmtree(verification_root)
        verification_root.mkdir(parents=True, exist_ok=True)
        scratch_tracking = verification_root / TRACKING_DIR_NAME
    out_dir = verification_root or analysis_dir
    # Experiment-level tables stay at the root; the growth tables and figures
    # describe a SCOPE. Every cell, no proximity selection, is
    # `whole_chamber`; the interface scopes follow, from the
    # proximity table.
    _build_cm_table_from_metadata(source_dir, out_dir)
    _write_factor_tables(source_dir, out_dir, config, progress_callback)
    # ONE verdict per run: the gate's roles come from the identity record, which
    # the line above has just rewritten from the sheet. The settings were built
    # from the record the run FOUND, so rebuild the gate (the stamped rows, the
    # details and the declared-exclusion log) from the one the summary figures
    # will read; after a sheet edit that moved a binding they otherwise disagreed.
    settings.gate = replicate_gate(config)
    if not test:
        # Not in `_write_factor_tables`: a label-free experiment may have no sheet.
        write_figure_colours(config, analysis_dir)
    # The record splits a channel that carries two cell types (a plate mixing
    # orientations) in every figure over positions (`experiment_cell_groups`).
    identity, _source = member_cell_identity(source_dir, dict(config), out_dir)
    _write_split_provenance(out_dir, config)
    #: whole_chamber first, then the interface scopes in distance order — the
    #: order every table, figure and the scope record lists them in.
    scopes_wanted = _wanted_scopes(settings)
    if settings.distances_um and not settings.interface_prototroph_by_position:
        _emit(
            progress_callback,
            "No default interface scopes (prototroph whole chamber + auxotroph "
            f"at the interface): {settings.interface_prototroph_reason}. "
            "Writing the both-strains interface_both_<R>um scopes only.",
        )

    total_positions_ok = 0
    total_positions_failed = 0
    splits_with_data = 0
    # A "skip" is legitimate per split (a split need not cover every position), so it
    # can't fail the stage on its own — but a position that skipped under *every*
    # split contributed no rows and would otherwise vanish without a word.
    positions_with_data: set[int] = set()
    # The CATALOGUE of tables THIS run produced: (path, rows). The canonical
    # growth_data.csv is built from this and from nothing else — see the
    # consolidation block after the loop.
    written_tables: dict[str, list[tuple[Path, Any]]] = {}
    #: The reported-vs-biomass-weighted check, one figure per split.
    agreement_figures: list[str] = []
    #: The window fits' resume decisions: how many tables were reused
    #: as they stood, and why each refitted one was.
    fits_reused = 0
    cut_refusals: list[str] = []
    fits_refitted: dict[str, int] = {}
    expt_config = resolve_expt_config(config, source_dir, "growth_analysis")

    _emit(
        progress_callback,
        f"Growth analysis: {len(pos_entries)} position(s), {len(split_order)} split(s)",
    )
    declared_excluded = log_declared_exclusions(settings.gate, "growth_analysis")
    for label, reason in declared_excluded.items():
        _emit(
            progress_callback,
            f"{label} declared excluded from the level statistics: {reason}",
        )

    disturbances, disturbance_line = _label_by_shared_disturbances(
        config, settings, tracking_root, analysis_dir, out_dir
    )
    _emit(progress_callback, disturbance_line)

    for split_token in split_order:
        split_label = split_title_part(split_token)
        split_paren = split_title_suffix(split_token)
        growth_results: dict[str, list[dict]] = {}

        # Positions are independent; each worker builds its own result lists and
        # returns them for a main-thread merge (pure — no shared mutable state).
        # The worker is pyplot-free, so the default native backend gives true
        # multi-process speedup with crash isolation.
        # CPU-only since the proximity rewrite: the counts are prefix-sum
        # gathers at the cells, so the GPU cuFFT path had nothing left
        # to do.
        result_list, exec_failures = run_jobs_parallel(
            list(pos_entries),
            partial(
                _run_pos_job,
                settings=settings,
                split_token=split_token,
                scratch_tracking=scratch_tracking,
            ),
            config=config,
            ram_per_job_bytes=_DEFAULT_RAM_PER_JOB_BYTES,
            progress_callback=progress_callback,
            on_result=lambda _job, res, split_paren=split_paren: _emit(
                progress_callback,
                f"{display_position_number(config, res[0])}{split_paren}: done",
            ),
            dashboard_title=f"growth_analysis · {split_token}",
        )
        for _pos_num, status, pos_gr, pos_notes, pos_fits in result_list:
            for _job, reused, reason in pos_fits:
                if reused:
                    fits_reused += 1
                else:
                    fits_refitted[reason] = fits_refitted.get(reason, 0) + 1
            for scope_name, scope_rows in pos_gr.items():
                growth_results.setdefault(scope_name, []).extend(scope_rows)
            # Worker-collected diagnostics, logged here on the main thread: a
            # worker's logger output never reaches the console.
            for note in pos_notes:
                logger.warning("%s", note)
            if status == "ok":
                total_positions_ok += 1
                # "ok" means the position was processed, not that it measured
                # anything: a channel with no usable windows yields an all-NaN
                # row (see read_window_rates). Only a real number
                # counts as data, or a wholly empty position would pass silently.
                if any(
                    _is_real(r.get("growth_rate_all_windows"))
                    for r in pos_gr.get(WHOLE_CHAMBER, [])
                ):
                    positions_with_data.add(_pos_num)
            elif status == "fail":
                total_positions_failed += 1
                # A split a whole-movie table cannot be cut to is named in the
                # message, not only the log.
                cut_refusals.extend(n for n in pos_notes if CUT_REFUSED in n)
            # status == "skip": this split doesn't cover this position — neither
            # a success nor a failure, so it doesn't affect the stage rc.
        for job, exc in exec_failures:
            logger.error(
                "Failed to process %s: %s",
                display_position_number(config, job[0]),
                exc,
                exc_info=exc,
            )
            total_positions_failed += 1

        if not growth_results.get(WHOLE_CHAMBER):
            _emit(
                progress_callback,
                f"{f'Split {split_label}' if split_label else 'Growth analysis'}: "
                "no growth results; skipping downstream steps",
            )
            continue

        for scope in scopes_wanted:
            rows = growth_results.get(scope)
            if not rows:
                continue
            scope_dir = scope_output_dir(out_dir, scope)
            scope_dir.mkdir(parents=True, exist_ok=True)
            # Every row carries its position's declaration, flag + reason:
            # the row stays — it is the proof of the reason — and
            # every level statistic downstream leaves it.
            df_experiment = stamp_declared_exclusions(
                pd.DataFrame(rows), settings.gate.excluded or {}
            )
            # The file suffix comes from the split TOKEN, as the split directory
            # does. It was derived from the channels' resolved
            # directory names, which agree with the token only while they sanitise
            # alike; a disagreement produced a composite name no reader parses.
            run_suffix = split_file_suffix(split_token)
            _warn_split_dirs_disagree(
                df_experiment.get("split_descriptor", pd.Series(dtype=str)).dropna(),
                split_token,
            )
            sort_cols = [
                c
                for c in ("split_label", "position", "channel")
                if c in df_experiment.columns
            ]
            if sort_cols:
                df_experiment = df_experiment.sort_values(
                    sort_cols, na_position="first"
                ).reset_index(drop=True)

            csv_path = apply_suffix_to_path(scope_dir / GROWTH_DATA_NAME, run_suffix)
            # `position_label` beside `position`: how a reader names a
            # chamber (``Pos02-02``); the integer column stays the identity.
            df_experiment = with_position_label(df_experiment, config)
            save_csv_atomic(csv_path, df_experiment, index=False)
            _emit(progress_callback, f"Growth data written to {scope}/{csv_path.name}")
            written_tables.setdefault(scope, []).append((csv_path, df_experiment))
            drawn = _write_biomass_weighted_agreement(
                df_experiment,
                scope_dir / PLOTS_DIR_NAME,
                split_token,
                scope=scope,
                config=config,
                identity=identity,
                min_cells=settings.min_cells_per_frame,
                expt_config=expt_config,
                progress_callback=progress_callback,
                whole_channel=settings.interface_prototroph,
            )
            # Key plots (what a notification carries) are the whole chamber's: one
            # set per scope multiplies a phone message past the rate limit.
            if scope == WHOLE_CHAMBER:
                agreement_figures.extend(drawn)
            # A number rate needs a closed population: whole chamber only.
            if scope == WHOLE_CHAMBER:
                agreement_figures.extend(
                    _write_cell_number_agreement(
                        df_experiment,
                        scope_dir / PLOTS_DIR_NAME,
                        split_token,
                        scope=scope,
                        identity=identity,
                        min_cells=settings.min_cells_per_frame,
                        expt_config=expt_config,
                        progress_callback=progress_callback,
                    )
                )

        splits_with_data += 1

    # This stage owns the combined growth_data.csv, which every downstream stage reads.
    # Build it from the CATALOGUE of tables this run wrote, never by globbing the
    # directory. A glob would admit a retired split's rows or an unrelated
    # CSV as current. Consolidate even when a root job has already written the
    # un-suffixed file beside named splits, or the named rows are lost. Files from an
    # earlier run are kept on disk and named below.
    retained_files: list[str] = []
    for scope, tables in written_tables.items():
        scope_dir = scope_output_dir(out_dir, scope)
        main_csv = scope_dir / GROWTH_DATA_NAME
        if len(tables) == 1 and tables[0][0] == main_csv:
            pass  # an unsplit run already wrote the canonical table itself
        else:
            combined = pd.concat([df for _p, df in tables], ignore_index=True)
            save_csv_atomic(main_csv, combined, index=False)
            _emit(
                progress_callback,
                f"Combined {len(tables)} split table(s) from this run "
                f"into {scope}/{GROWTH_DATA_NAME}",
            )
        # Provenance, not policy: files this run did not produce stay on disk and
        # out of the canonical table, and are named so their absence is legible.
        current_names = {p.name for p, _df in tables} | {main_csv.name}
        retained_files.extend(
            f"{scope}/{p.name}"
            for p in sorted(scope_dir.glob(GROWTH_DATA_SPLIT_GLOB))
            if p.name not in current_names
        )
    if retained_files:
        _emit(
            progress_callback,
            f"{len(retained_files)} growth_data file(s) from an earlier run were "
            "kept on disk but NOT included in their scope's growth_data.csv: "
            + ", ".join(retained_files),
        )
    # The run-level record of WHICH scopes this run produced, beside them: an
    # interface scope is absent legitimately (a monoculture, no proximity table)
    # and the verifier must tell that from a deleted one.
    if written_tables:
        save_json_atomic(
            out_dir / SCOPE_RECORD_NAME,
            {
                "scopes_written": [s for s in scopes_wanted if s in written_tables],
                "scopes_wanted": scopes_wanted,
                "distances_um": list(settings.distances_um),
                # One cut per distance since the per-distance calibration.
                "interface_threshold": {
                    f"{d:g}": c for d, c in sorted(settings.interface_threshold.items())
                },
                # The channel interface_<R>um keeps over the whole chamber; downstream
                # stages select by THIS, never by re-resolving roles.
                # The shared channel when every paired position agrees (null when
                # they differ), and each position's own.
                INTERFACE_PROTOTROPH_KEY: settings.interface_prototroph,
                "interface_prototroph_reason": settings.interface_prototroph_reason,
                INTERFACE_PROTOTROPH_BY_POSITION_KEY: {
                    str(p): settings.interface_prototroph_by_position.get(p)
                    for p in settings.recorded_positions
                },
                # The tables hold these positions alone; absent after a full run.
                **(
                    {POSITIONS_NARROWED_TO_KEY: list(settings.positions)}
                    if set(settings.positions) != set(settings.recorded_positions)
                    else {}
                ),
                # The record the windows were labelled by, so the verifier tells a
                # deleted one from a tree analysed before it existed.
                SHARED_DISTURBANCE_RECORD_KEY: SHARED_DISTURBANCE_RECORD_NAME,
                # Lineage's own tables the tables were pooled from: a reader refuses
                # them once one is rebuilt.
                POOLED_LINEAGE_KEY: pooled_lineage_record(
                    source_dir,
                    _pooled_lineage_tables(settings, pos_entries, split_order),
                ),
            },
        )
    # A scope this run does not WANT (the experiment type changed, a distance was
    # dropped) is stale, and so is everything the downstream stages drew under it.
    # They read the record above and would skip it, but the directory still looks
    # current to anything that walks the tree. Only after a run that
    # wrote its record; a scope wanted but empty this time is left for the
    # verifier and the message below.
    if written_tables:
        removed = _remove_unwanted_scope_dirs(out_dir, scopes_wanted)
        if removed:
            _emit(
                progress_callback,
                "Removed scope director(ies) this run no longer produces: "
                + ", ".join(removed),
            )
    if not settings.calculate_growth and (fits_reused or fits_refitted):
        # Said on the driver: a worker's log lines reach the stage log only.
        _emit(
            progress_callback,
            f"Window fits: {fits_reused} reused, {sum(fits_refitted.values())} "
            "refitted"
            + (
                " ("
                + "; ".join(f"{n}: {why}" for why, n in fits_refitted.items())
                + ")"
                if fits_refitted
                else ""
            ),
        )
    outside_details = _outside_chamber_details(
        config, settings, pos_entries, split_order, count=not test
    )
    if outside_details["positions"]:
        left = {
            pos: sum((entry.get("rows_left_out") or {}).values())
            for pos, entry in outside_details["positions"].items()
        }
        _emit(
            progress_callback,
            "Outside the chamber: rows centred past a measured wall left out of "
            "every analysis at "
            + ", ".join(f"{pos} ({n})" if not test else pos for pos, n in left.items()),
        )
    missing_scopes = [s for s in scopes_wanted if s not in written_tables]
    if written_tables and missing_scopes:
        _emit(
            progress_callback,
            "No rows for scope(s) "
            + ", ".join(missing_scopes)
            + " (a monoculture, or no proximity table — run `proximity`).",
        )

    if splits_with_data == 0 and total_positions_ok == 0:
        return StageResult(
            "growth_analysis",
            1,
            "Growth analysis finished without generating output for any position/split."
            + _stale_split_note(stale_folders),
            {
                "positions_ok": total_positions_ok,
                "positions_failed": total_positions_failed,
                "splits_with_data": splits_with_data,
                "stale_split_folders": stale_folders,
            },
        )

    summary_key_plots: list[str] = []
    if written_tables:
        summary_key_plots = _draw_summary_figures(
            config,
            source_dir=source_dir,
            out_dir=out_dir,
            scopes=[s for s in scopes_wanted if s in written_tables],
            # Test mode reads the scratch copies this run wrote, not production.
            pos_entries=[
                (p, scratch_tracking / d.relative_to(tracking_root))
                for p, d in pos_entries
            ]
            if scratch_tracking is not None
            else list(pos_entries),
            split_order=split_order,
            expt_config=expt_config,
            progress_callback=progress_callback,
            whole_channel=settings.interface_prototroph,
        )

    # A real run removes the cuts of splits no longer declared, so nothing reads
    # a removed split's rows out of the whole movie.
    cleared_cuts = (
        []
        if test
        else _clear_undeclared_cuts(
            settings, pos_entries, all_removed=splits_were_removed(config)
        )
    )
    if cleared_cuts:
        _emit(
            progress_callback,
            f"Removed {len(cleared_cuts)} cut(s) of splits splits.split_ranges no "
            f"longer declares: {', '.join(cleared_cuts)}",
        )
    verification = verify_growth_analysis_outputs(config, test=test)

    if total_positions_ok > 0 and not test:
        try:
            from friendchip.notebooks import install_notebook

            _nb = install_notebook("explore.py", source_dir)
            _emit(progress_callback, f"Explorer notebook ready: {_nb.name}")
        except Exception as _exc:  # noqa: BLE001 - besteffort
            logger.debug("Notebook install skipped: %s", _exc)

    # Compare against what the user asked for, not just what was discovered: a
    # configured position with no Tracking/PosNN/ dir at all is dropped by
    # _discover_tracking_positions with only a debug-level warning. Test mode
    # deliberately reduces the set, so there use the reduced list as the ask.
    requested_ids = (
        position_ids
        if test
        else sorted(set(position_ids) | set(settings.positions or []))
    )
    positions_missing = report_positions_without_data(
        requested_ids, positions_with_data, callback=progress_callback, config=config
    )

    msg = (
        f"Growth analysis complete: {total_positions_ok} position-split(s) succeeded, "
        f"{total_positions_failed} failed."
    )
    if positions_missing:
        msg += (
            f" {len(positions_missing)} requested position(s) produced no data: "
            + display_position_list(config, positions_missing)
        )
    if declared_excluded:
        msg += (
            " Declared excluded (rows kept, flagged; left out of the summary figures): "
            + "; ".join(f"{p} ({r})" for p, r in declared_excluded.items())
            + "."
        )
    coupled_excluded, sparse_notes = _coupled_in_whole_chamber(
        analysis_dir, settings.gate
    )
    if coupled_excluded:
        msg += (
            " Left out of the summary figures (partner below the gate): "
            + ", ".join(coupled_excluded)
            + "."
        )
    msg += _stale_split_note(stale_folders)
    if cut_refusals:
        msg += " " + "; ".join(cut_refusals) + "."
    rc = 0 if total_positions_failed == 0 else 1

    # Significance plots are produced by the separate growth_significance stage.
    key_plots: list[str] = list(agreement_figures) + summary_key_plots
    whole_plots_dir = analysis_output_dir(out_dir, WHOLE_CHAMBER, PLOTS_DIR_NAME)

    return StageResult(
        "growth_analysis",
        rc,
        msg,
        {
            "positions_ok": total_positions_ok,
            "positions_failed": total_positions_failed,
            "positions_without_data": positions_missing,
            "splits_with_data": splits_with_data,
            # Kept on disk, deliberately NOT part of growth_data.csv — the
            # distinction the wildcard rebuild used to erase.
            "growth_data_files_not_current": retained_files,
            # Tracking folders of splits splits.split_ranges no longer declares,
            # and the pre-split root once splits are declared: named, not
            # fitted.
            "stale_split_folders": stale_folders,
            "cleared_split_cuts": cleared_cuts,
            "verification": verification,
            "key_plots": key_plots,
            # What the notification attaches: the headline figure alone, one
            # per split. `key_plots` stays the full record.
            "notification_plots": _headline_notification_plots(
                key_plots, whole_plots_dir
            ),
            "scopes_written": [s for s in scopes_wanted if s in written_tables],
            # The user's declared exclusions, with their reasons:
            # flagged on the rows, left out of the summary figures.
            "declared_excluded": declared_excluded,
            # The shared disturbances the windows were labelled by;
            # ``evaluated`` false with the reason when nobody could look.
            "shared_disturbances": {
                k: disturbances[k]
                for k in (
                    "evaluated",
                    "reason",
                    "frames",
                    "disturbances",
                    "n_positions",
                )
            },
            # What the partner's count left out of the summary figures;
            # always present, so an older report is recognisable.
            "coupled_excluded": coupled_excluded,
            # Per split, the sparse gate's "could not run" reason and the coupled
            # gate's "not applied" note, said once per split
            # here and never by the figures, which gate one at a time.
            "sparse_gate_notes": sparse_notes,
            # Rows centred past a measured wall, left out.
            "outside_chamber": outside_details,
            # The window fits' resume decisions.
            "window_fits": {
                "reused": fits_reused,
                "refitted": sum(fits_refitted.values()),
                "refit_reasons": fits_refitted,
            },
            "notify_paths": [
                ["Growth rates", str(scope_output_dir(analysis_dir, WHOLE_CHAMBER))]
            ],
        },
    )


#: The one figure per split that compares the reported rate with its
#: biomass-weighted twin. It lands in the SHARED ``plots/`` beside the
#: main growth-rate figures, whose names it cannot collide with (they are
#: ``growth_rates_*`` / ``normalized_*`` / ``multi_*``); cleared per split
#: directory before it is redrawn, so an existing file is always this run's.
BIOMASS_WEIGHTED_AGREEMENT_STEM = "growth_rate_biomass_weighted_agreement"


def _agreement_png(plots_root: Path, stem: str, scope: str, split_token: str) -> Path:
    """``plots/[<split>/]<stem>_<scope>[_<split>].png`` — writer and verifier share it."""
    return split_output_dir(plots_root, split_token) / (
        f"{stem}{scope_file_suffix(scope)}{split_file_suffix(split_token)}.png"
    )


def _whole_label(label_of: Mapping[str, str], channel: str | None) -> str | None:
    """*channel* as `_group_style`'s labels name it, for the scope line's channel
    kept whole; `None` for none."""
    return label_of.get(channel.lower(), channel) if channel else None


def _group_style(
    expt_config: str | None, identity: Mapping[str, Any] | None
) -> tuple[dict[str, str], dict[str, str]]:
    """`channel_style`'s ``(label_of, colour_of)`` with a mixed plate's groups
    (`cell_group_looks`) in them, keyed by the lower-cased group."""
    label_of, colour_of = channel_style(expt_config)
    rows = {g.lower(): row for g, row in cell_group_looks(identity).items()}
    return (
        {**label_of, **{g: row["label"] for g, row in rows.items()}},
        {**colour_of, **{g: row["color"] for g, row in rows.items()}},
    )


def _write_biomass_weighted_agreement(
    df: Any,
    plots_root: Path,
    split_token: str,
    *,
    scope: str,
    min_cells: float | None,
    expt_config: str | None,
    progress_callback: ProgressCallback | None = None,
    config: Mapping[str, Any] | None = None,
    identity: Mapping[str, Any] | None = None,
    whole_channel: str | None = None,
) -> list[str]:
    """Draw ``plots/[<split>/]growth_rate_biomass_weighted_agreement_<scope>[_<split>].png``.

    ``config`` names a chamber's point ``PosNN-kk`` (`display_position_number`);
    ``identity`` is the record that splits a channel carrying two cell types;
    ``whole_channel`` the channel an ``interface_<R>um`` scope keeps over the
    whole chamber at every position (`None` when they differ), which the
    figure's scope line names as its labels do.

    Reported (x) against biomass-weighted (y), one point per position x channel,
    one panel per sign (positive-only, all windows), with the identity line and a
    +/- ``BIOMASS_WEIGHTED_GAP_PER_HOUR`` band. A point outside the band is named.
    A channel below ``min_cells`` cells/frame is drawn hollow: its mean is not a
    replicate, so its gap is shown but is not a finding. Best-effort — a figure
    that cannot be drawn never fails the stage whose numbers are fine.
    """
    dest = _agreement_png(
        plots_root, BIOMASS_WEIGHTED_AGREEMENT_STEM, scope, split_token
    )
    out_dir = dest.parent
    # Cleared FIRST, so an absence after this call is this run's answer and a
    # stale figure cannot answer for it ([INV-11] / the verification rule).
    with contextlib.suppress(OSError):
        dest.unlink()
    try:
        gaps = biomass_weighted_gaps(df, min_cells=min_cells)
        if gaps.empty:
            _emit(
                progress_callback,
                f"Biomass-weighted agreement{split_title_suffix(split_token)}: "
                "no position has both rates — figure not drawn",
            )
            return []
        from matplotlib.figure import Figure

        gaps = experiment_cell_groups(gaps, identity)
        meta = {**_get_channel_metadata(expt_config), **cell_group_looks(identity)}
        label_of, _colours = _group_style(expt_config, identity)
        # Top row: the identity view the decision asked for. Bottom row: the GAP
        # against the reported rate, where the ±band is legible — on the identity
        # panel 0.01 h^-1 is a hairline across a 0-0.6 axis, and the names of
        # the points outside it land on top of their neighbours.
        fig = Figure(figsize=(11.0, 8.4), layout="constrained")
        axes = fig.subplots(2, 2, squeeze=False, height_ratios=[3, 2])
        band = BIOMASS_WEIGHTED_GAP_PER_HOUR
        # The positions outside the band, per gap panel, named once the layout is
        # settled: where several sit together their names overprinted.
        names: list[list[tuple[float, float, str, Any]]] = [[], []]
        for col, metric in enumerate(BIOMASS_WEIGHTED_METRICS):
            ax, gax = axes[0][col], axes[1][col]
            sub = gaps[gaps["metric"] == metric]
            if sub.empty:
                ax.set_axis_off()
                gax.set_axis_off()
                continue
            lo = float(min(sub["reported"].min(), sub["biomass_weighted"].min()))
            hi = float(max(sub["reported"].max(), sub["biomass_weighted"].max()))
            pad = max(0.05 * (hi - lo), 2 * band)
            xs = np.array([lo - pad, hi + pad])
            ax.fill_between(
                xs, xs - band, xs + band, color="0.85", zorder=0, label=f"±{band:g} h⁻¹"
            )
            ax.plot(xs, xs, color="0.4", lw=0.9, ls="--", zorder=1, label="Identity")
            gax.axhspan(-band, band, color="0.85", zorder=0)
            gax.axhline(0.0, color="0.4", lw=0.9, ls="--", zorder=1)
            for ch in channel_display_order(sub["channel"].unique(), labels=label_of):
                chs = sub[sub["channel"] == ch]
                colour = channel_colour({k: m["color"] for k, m in meta.items()}, ch)
                label = meta.get(ch, {}).get("label", ch)
                for sparse, face, suffix in (
                    (False, colour, ""),
                    (True, "none", " (sparse)"),
                ):
                    pts = chs[chs["sparse"].astype(bool) == sparse]
                    if pts.empty:
                        continue
                    kw = {
                        "s": 36,
                        "facecolors": face,
                        "edgecolors": colour,
                        "linewidths": 1.2,
                        "zorder": 3,
                    }
                    ax.scatter(
                        pts["reported"],
                        pts["biomass_weighted"],
                        label=f"{label}{suffix}",
                        **kw,
                    )
                    gax.scatter(pts["reported"], pts["gap"], **kw)
                names[col].extend(
                    (
                        float(row["reported"]),
                        float(row["gap"]),
                        display_position_number(config, row["position"]),
                        colour,
                    )
                    for _, row in chs[chs["over_threshold"].astype(bool)].iterrows()
                )
            ax.set_xlim(xs[0], xs[1])
            ax.set_ylim(xs[0], xs[1])
            gax.set_xlim(xs[0], xs[1])
            glim = max(2.5 * band, 1.15 * float(sub["gap"].abs().max()))
            gax.set_ylim(-glim, glim)
            n_over = int((sub["over_threshold"] & ~sub["sparse"].astype(bool)).sum())
            # Two lines, and a y-label that leaves the metric to the title: on one
            # line the left title ran past its panel into the y-label, and the
            # full metric name ran past the top of the axis.
            _apply_plot_style(
                ax,
                xlabel="",
                ylabel="Biomass-weighted rate (h⁻¹)",
                title=(
                    f"{metric_label(metric, units=False)}\n"
                    f"{n_over} of {len(sub)} outside the band"
                ),
            )
            ax.legend(fontsize=8, loc="upper left")
            _apply_plot_style(
                gax,
                xlabel=metric_label(metric),
                ylabel="Biomass-weighted − reported (h⁻¹)",
            )
        fig.suptitle(
            "Reported vs biomass-weighted growth rate, one point per position"
            f"{split_title_suffix(split_token)}",
            fontsize="medium",
        )
        if any(names):
            fig.draw_without_rendering()  # settle the layout the names are placed in
            for col, items in enumerate(names):
                if items:
                    gax = axes[1][col]
                    _name_points_apart(
                        gax,
                        items,
                        obstacles=[
                            (float(x), float(y))
                            for c in gax.collections
                            if hasattr(c, "get_offsets")
                            for x, y in np.asarray(c.get_offsets()).reshape(-1, 2)
                        ],
                    )
        out_dir.mkdir(parents=True, exist_ok=True)
        # Drawn once per written scope: an interface figure says on its face which
        # cells it shows, not in its file name only.
        with active_scope(scope, whole=_whole_label(label_of, whole_channel)):
            _save_figure_atomic(fig, dest, dpi=PLOT_DPI)
        return [str(dest)]
    except Exception as exc:  # noqa: BLE001 - besteffort
        logger.warning("Biomass-weighted agreement figure not drawn: %s", exc)
        return []


def _name_points_apart(
    ax: Any,
    items: list[tuple[float, float, str, Any]],
    *,
    obstacles: list[tuple[float, float]],
    fontsize: float = 7.0,
) -> None:
    """Name points on ``ax`` without one name printing over another.

    Each name goes beside its point, right or left, at the nearest height where
    it overlaps no name already placed and no marker; one moved off its point's
    height gets a thin leader line. Placed in points against the axes' settled
    layout, so the figure must be laid out first (``draw_without_rendering``).
    Name widths are estimated from the character count, with a margin.

    Args:
        ax: The axes the points are drawn on, its limits final.
        items: One ``(x, y, name, colour)`` per point to name, in data units.
        obstacles: Every marker's ``(x, y)`` on the axes, in data units; a name
            is kept off them.
        fontsize: The names' font size in points.
    """
    to_pt = 72.0 / float(ax.figure.dpi)
    frame = ax.get_window_extent()
    ax0, ay0, ax1, ay1 = (
        frame.x0 * to_pt,
        frame.y0 * to_pt,
        frame.x1 * to_pt,
        frame.y1 * to_pt,
    )

    def _pt(x: float, y: float) -> tuple[float, float]:
        px, py = ax.transData.transform((x, y))
        return float(px) * to_pt, float(py) * to_pt

    marker = 3.5  # half the side of a 36 pt^2 marker
    taken = [
        (px - marker, py - marker, px + marker, py + marker)
        for px, py in (_pt(x, y) for x, y in obstacles)
    ]
    height = 1.3 * fontsize
    gap = 5.0

    def _free(box: tuple[float, float, float, float]) -> bool:
        x0, y0, x1, y1 = box
        if x0 < ax0 or x1 > ax1 or y0 < ay0 or y1 > ay1:
            return False
        return not any(
            min(x1, b[2]) > max(x0, b[0]) and min(y1, b[3]) > max(y0, b[1])
            for b in taken
        )

    placed = sorted(
        ((*_pt(x, y), x, y, name, colour) for x, y, name, colour in items),
        key=lambda r: (r[0], r[1]),
    )
    for px, py, x, y, name, colour in placed:
        width = 0.7 * fontsize * len(name) + 2.0
        choice = None
        for step in range(32):  # half a line at a time, nearest height first
            for dy in (0.0,) if step == 0 else (step * height / 2, -step * height / 2):
                for side in (1, -1):
                    x0 = px + gap if side > 0 else px - gap - width
                    box = (x0, py + dy - height / 2, x0 + width, py + dy + height / 2)
                    if _free(box):
                        choice = (side, dy, box)
                        break
                if choice:
                    break
            if choice:
                break
        if choice is None:  # nowhere free: beside the point, as before
            choice = (
                1,
                0.0,
                (px + gap, py - height / 2, px + gap + width, py + height / 2),
            )
        side, dy, box = choice
        taken.append(box)
        ax.annotate(
            name,
            (x, y),
            textcoords="offset points",
            xytext=(gap * side, dy),
            ha="left" if side > 0 else "right",
            va="center",
            fontsize=fontsize,
            color=colour,
            zorder=4,
            arrowprops=(
                {
                    "arrowstyle": "-",
                    "color": colour,
                    "lw": 0.5,
                    "shrinkA": 0.0,
                    "shrinkB": marker,
                }
                if abs(dy) >= height
                else None
            ),
        )


CELL_NUMBER_AGREEMENT_STEM = "growth_rate_cell_number_agreement"


def cell_number_gaps(df: Any, *, min_cells: float | None = None) -> Any:
    """Long table of whole-channel biomass rate vs cell-number rate.

    One row per position x channel x split where the cell-number columns are
    finite: ``biomass`` (the WHOLE-CHANNEL biomass-weighted rate, recovered as
    cell-number + slope — not the proximity-filtered column), ``cell_number``,
    ``gap`` (= -d ln(mean cell area)/dt) and ``sparse`` (below ``min_cells``
    cells/frame). The one door for the figure and its verifier. A table predating
    the columns yields an empty frame.

    Args:
        df: A `growth_data.csv` table (a DataFrame); `None`, an empty table or one
            without the cell-number columns gives an empty frame.
        min_cells: The sparse-channel threshold in cells per frame, compared with
            `cells_per_frame_median`; `None` or a value of 0 or below marks no row
            sparse.
    """
    import pandas as pd

    cols = [
        "position",
        "channel",
        "split_label",
        "biomass",
        "cell_number",
        "gap",
        "sparse",
    ]
    need = {CELL_NUMBER_METRIC, "mean_cell_area_log_slope"}
    if df is None or getattr(df, "empty", True) or not need <= set(df.columns):
        return pd.DataFrame(columns=cols)
    number = pd.to_numeric(df[CELL_NUMBER_METRIC], errors="coerce")
    slope = pd.to_numeric(df["mean_cell_area_log_slope"], errors="coerce")
    biomass = (
        pd.to_numeric(df[WHOLE_CHANNEL_BIOMASS_METRIC], errors="coerce")
        if WHOLE_CHANNEL_BIOMASS_METRIC in df.columns
        else number + slope
    )
    out = pd.DataFrame(
        {
            "position": df["position"],
            "channel": df["channel"].astype(str),
            "split_label": df["split_label"] if "split_label" in df.columns else None,
            "biomass": biomass,
            "cell_number": number,
            "gap": -slope,
        }
    ).dropna(subset=["biomass", "cell_number"])
    cells = (
        pd.to_numeric(df.loc[out.index, "cells_per_frame_median"], errors="coerce")
        if "cells_per_frame_median" in df.columns
        else pd.Series(float("nan"), index=out.index)
    )
    gate_on = min_cells is not None and float(min_cells) > 0
    out["sparse"] = cells.notna() & (cells < float(min_cells)) if gate_on else False
    return out[cols].reset_index(drop=True)


def _write_cell_number_agreement(
    df: Any,
    plots_root: Path,
    split_token: str,
    *,
    scope: str,
    min_cells: float | None,
    expt_config: str | None,
    progress_callback: ProgressCallback | None = None,
    identity: Mapping[str, Any] | None = None,
) -> list[str]:
    """Draw ``plots/[<split>/]growth_rate_cell_number_agreement_<scope>[_<split>].png``.

    Whole-channel biomass-weighted rate (x) against the cell-number rate (y), one
    point per position x channel: on the identity line the mean cell size held
    steady; above it cells divided faster than they grew (reductive division),
    below it they grew without dividing (elongation). The bottom row is the gap,
    -d ln(mean cell area)/dt, with each channel's median drawn as a line — a
    per-position slope over a short split is noisy (±0.03 h^-1 over a 2 h split),
    and its regression error is no guide because consecutive frames are strongly
    correlated, so the channel's median carries the reading. ``identity``
    is the record that splits a channel carrying two cell types, each with its own
    median. Sparse channels are hollow, as in the biomass-weighted figure. Best-effort.
    """
    dest = _agreement_png(plots_root, CELL_NUMBER_AGREEMENT_STEM, scope, split_token)
    out_dir = dest.parent
    with contextlib.suppress(OSError):
        dest.unlink()
    try:
        gaps = cell_number_gaps(df, min_cells=min_cells)
        if gaps.empty:
            _emit(
                progress_callback,
                f"Cell-number agreement{split_title_suffix(split_token)}: "
                "no position has the rate — figure not drawn",
            )
            return []
        from matplotlib.figure import Figure

        gaps = experiment_cell_groups(gaps, identity)
        meta = {**_get_channel_metadata(expt_config), **cell_group_looks(identity)}
        label_of, _colours = _group_style(expt_config, identity)
        fig = Figure(figsize=(7.5, 8.4), layout="constrained")
        ax, gax = fig.subplots(2, 1, squeeze=True, height_ratios=[3, 2])
        band = BIOMASS_WEIGHTED_GAP_PER_HOUR
        lo = float(min(gaps["biomass"].min(), gaps["cell_number"].min()))
        hi = float(max(gaps["biomass"].max(), gaps["cell_number"].max()))
        pad = max(0.05 * (hi - lo), 2 * band)
        xs = np.array([lo - pad, hi + pad])
        ax.fill_between(
            xs, xs - band, xs + band, color="0.85", zorder=0, label=f"±{band:g} h⁻¹"
        )
        ax.plot(
            xs,
            xs,
            color="0.4",
            lw=0.9,
            ls="--",
            zorder=1,
            label="Identity (mean cell size steady)",
        )
        gax.axhspan(-band, band, color="0.85", zorder=0)
        gax.axhline(0.0, color="0.4", lw=0.9, ls="--", zorder=1)
        medians: list[str] = []
        for ch in channel_display_order(gaps["channel"].unique(), labels=label_of):
            chs = gaps[gaps["channel"] == ch]
            colour = channel_colour({k: m["color"] for k, m in meta.items()}, ch)
            label = meta.get(ch, {}).get("label", ch)
            for sparse, face, suffix in (
                (False, colour, ""),
                (True, "none", " (sparse)"),
            ):
                pts = chs[chs["sparse"].astype(bool) == sparse]
                if pts.empty:
                    continue
                kw = {
                    "s": 36,
                    "facecolors": face,
                    "edgecolors": colour,
                    "linewidths": 1.2,
                    "zorder": 3,
                }
                ax.scatter(
                    pts["biomass"], pts["cell_number"], label=f"{label}{suffix}", **kw
                )
                gax.scatter(pts["biomass"], pts["gap"], **kw)
            dense = chs[~chs["sparse"].astype(bool)]
            if not dense.empty:
                med = float(dense["gap"].median())
                gax.axhline(med, color=colour, lw=1.2, zorder=2)
                medians.append(f"{label} {med:+.3f}")
        ax.set_xlim(xs[0], xs[1])
        ax.set_ylim(xs[0], xs[1])
        gax.set_xlim(xs[0], xs[1])
        glim = max(2.5 * band, 1.15 * float(gaps["gap"].abs().max()))
        gax.set_ylim(-glim, glim)
        _apply_plot_style(
            ax,
            xlabel="",
            ylabel=metric_label(CELL_NUMBER_METRIC),
            title="Median gap (h⁻¹): " + ("; ".join(medians) if medians else "none"),
        )
        ax.legend(fontsize=8, loc="upper left")
        _apply_plot_style(
            gax,
            xlabel=metric_label(WHOLE_CHANNEL_BIOMASS_METRIC),
            ylabel="Cell number − biomass-weighted (h⁻¹)",
        )
        fig.suptitle(
            "Biomass-weighted vs cell-number growth rate, one point per position"
            f"{split_title_suffix(split_token)}",
            fontsize="medium",
        )
        out_dir.mkdir(parents=True, exist_ok=True)
        _save_figure_atomic(fig, dest, dpi=PLOT_DPI)
        return [str(dest)]
    except Exception as exc:  # noqa: BLE001 - besteffort
        logger.warning("Cell-number agreement figure not drawn: %s", exc)
        return []


# ---------------------------------------------------------------------------
# Summary figures — <scope>/plots/ has ONE writer, this stage
# ---------------------------------------------------------------------------
#
# The experiment-level growth-rate figures and the per-position rate histograms draw
# what this stage has just written (growth_data.csv, the `_updated.csv` tables), so they
# are drawn here, after the tables.

#: What this stage draws into each scope's ``plots/[<split>/]`` besides the
#: agreement figures: the summary family (``growth_rates_{positive_only,
#: all_windows}``, ``growth_rates_bw_*``) and, whole chamber only, the
#: per-position histograms. Cleared before they are redrawn, so a figure on disk
#: is this run's (a refused one leaves no stale copy behind).
_SUMMARY_FIGURE_GLOBS = (
    "**/growth_rates_*.png",
    "**/Pos*_sliding_window_distribution_*.png",
    "**/sliding_window_distribution_*.csv",
)

#: The table behind the per-position histograms, one per split in
#: the whole chamber's ``plots/[<split>/]``: the figure's own bins and counts, so a
#: reader draws a position's histogram without opening a lineage table.
SLIDING_WINDOW_TABLE_STEM = "sliding_window_distribution"

#: Its columns: one row per bin of one position x channel. ``position_label`` is
#: the position's name beside its integer (``Pos04-02`` for 10402).
#: ``n_positive`` counts the rates >= 0 in the bin, ``n_negative`` the rates below
#: 0, as the figure's two colours; ``n_rates``, ``mean``, ``min`` and ``max`` are
#: the channel's rates over the whole split (the figure's dashed and dotted
#: lines), repeated per bin.
SLIDING_WINDOW_TABLE_COLUMNS: tuple[str, ...] = (
    "position",
    "position_label",
    "channel",
    "bin_left",
    "bin_right",
    "n_positive",
    "n_negative",
    "n_rates",
    "mean",
    "min",
    "max",
)


def sliding_window_table_path(plots_dir: Path, split_token: str) -> Path:
    """``plots/[<split>/]sliding_window_distribution_whole_chamber[_<split>].csv``.

    Writer and verifier share it.

    Args:
        plots_dir: The whole chamber's ``plots/`` directory.
        split_token: The split's token; the root token is the unsplit layout.
    """
    return split_output_dir(plots_dir, split_token) / (
        f"{SLIDING_WINDOW_TABLE_STEM}{scope_file_suffix(WHOLE_CHAMBER)}"
        f"{split_file_suffix(split_token)}.csv"
    )


def sliding_window_histogram(rates: Iterable[float]) -> pd.DataFrame | None:
    """One position x channel's histogram rows, binned as the figure bins them.

    The bins are `_signed_growth_bins` over every finite rate; each bin counts the
    rates >= 0 and the rates below 0 apart (`numpy.histogram`, the last bin closed),
    beside the rates' count, mean, minimum and maximum. ``None`` when no rate is
    finite.

    Args:
        rates: The sliding-window rates of one position x channel x split, one per
            cell-frame (`read_stack_growth_rates`'s values); NaN is left out.
    """
    import pandas as pd

    arr = np.asarray([float(v) for v in rates if v == v], dtype=float)
    if arr.size == 0:
        return None
    edges = _signed_growth_bins(arr)
    positive = arr >= 0
    n_pos, _ = np.histogram(arr[positive], bins=edges)
    n_neg, _ = np.histogram(arr[~positive], bins=edges)
    return pd.DataFrame(
        {
            "bin_left": edges[:-1],
            "bin_right": edges[1:],
            "n_positive": n_pos.astype(int),
            "n_negative": n_neg.astype(int),
            "n_rates": int(arr.size),
            "mean": float(arr.mean()),
            "min": float(arr.min()),
            "max": float(arr.max()),
        }
    )


def _lineage_dir_for(
    pos_dir: Path, channel: str, split_token: str
) -> SplitLineage | None:
    """One position x channel x split's lineage outputs, as `_process_position_split`
    resolves them (the root token selects the unsplit layout), or None."""
    return split_lineage(pos_dir, channel, split_token, log=logger)


def _draw_distribution_figures(
    config: Mapping[str, Any],
    pos_entries: Sequence[tuple[int, Path]],
    split_order: Sequence[str],
    plots_dir: Path,
    *,
    expt_config: str | None,
    position_look: Mapping[int, str | None] | None = None,
) -> None:
    """``PosNN_sliding_window_distribution_whole_chamber[_<split>].png``: every
    cell-frame's sliding-window rate per channel, one figure per position x split
    (a histogram over a stitched span would mix the media). Read from the table
    file through the movie renderer's own reader, so a histogram counts exactly
    the cell-frames a movie colours. ``position_look`` is each position's own style
    on a plate mixing orientations (empty otherwise): the experiment's names the
    cell type most positions hold, the other one on a swapped position."""
    slot_of = renderer_slots(config, expt_config)
    channels = [str(c) for c in growth_channels(config)]
    # The channel NAME behind each slot, for the panel text: a histogram over a
    # Phase channel must not say "GFP".
    slot_channels = {slot_of[c.lower()]: c for c in channels if c.lower() in slot_of}
    suffix_whole = scope_file_suffix(WHOLE_CHAMBER)
    for split_token in split_order:
        # The histograms' data, every position of the split in one table, from
        # the same rates the figures bin.
        table_parts: list[Any] = []
        for pos_num, pos_dir in pos_entries:
            rates: dict[str, dict[tuple[int, int], float]] = {}
            for channel in channels:
                slot = slot_of.get(channel.lower())
                files = _lineage_dir_for(pos_dir, channel, split_token)
                if slot is None or files is None:
                    continue
                rates[slot] = read_stack_growth_rates(
                    files.updated_or_raw(),
                    load_frame_index(_lineage_h5(files)),
                )
                part = sliding_window_histogram(rates[slot].values())
                if part is not None:
                    part.insert(0, "channel", channel)
                    part.insert(0, "position", int(pos_num))
                    table_parts.append(part)
            gfp_sw = rates.get(RENDERER_SLOTS[0], {})
            mch_sw = rates.get(RENDERER_SLOTS[1], {})
            if not (gfp_sw or mch_sw):
                continue
            try:
                _render_distribution_plot(
                    pos_dir.name,
                    gfp_sw,
                    mch_sw,
                    split_output_dir(plots_dir, split_token),
                    (position_look or {}).get(int(pos_num), expt_config),
                    file_suffix=suffix_whole + split_file_suffix(split_token),
                    slot_channels=slot_channels,
                    title_label=display_position(config, pos_dir.name),
                )
            except Exception as exc:  # noqa: BLE001 - besteffort
                logger.warning(
                    "%s%s: distribution plot failed: %s",
                    display_position(config, pos_dir.name),
                    split_title_suffix(split_token),
                    exc,
                )
        if table_parts:
            import pandas as pd

            dest = sliding_window_table_path(plots_dir, split_token)
            dest.parent.mkdir(parents=True, exist_ok=True)
            # The name beside the integer column, as growth_data.csv carries
            # it: the integer stays the key a join or sort reads.
            table = with_position_label(
                pd.concat(table_parts, ignore_index=True)[
                    [
                        c
                        for c in SLIDING_WINDOW_TABLE_COLUMNS
                        if c != POSITION_LABEL_COLUMN
                    ]
                ],
                config,
            )
            save_csv_atomic(
                dest, table[list(SLIDING_WINDOW_TABLE_COLUMNS)], index=False
            )


def _draw_summary_figures(
    config: Mapping[str, Any],
    *,
    source_dir: Path,
    out_dir: Path,
    scopes: Sequence[str],
    pos_entries: Sequence[tuple[int, Path]],
    split_order: Sequence[str],
    expt_config: str | None,
    progress_callback: ProgressCallback | None = None,
    whole_channel: str | None = None,
) -> list[str]:
    """Draw every scope's summary figures; return the whole chamber's key plots.

    Best-effort per figure, as the agreement figures: a figure that cannot be
    drawn never fails the stage whose tables are fine. ``whole_channel``: the
    channel ``interface_<R>um`` keeps whole at every position, for the scope line.
    """
    _emit(progress_callback, "Generating experiment-level growth rate plots")
    for scope in scopes:
        plots_dir = analysis_output_dir(out_dir, scope, PLOTS_DIR_NAME)
        if plots_dir.is_dir():
            _clear_stale_outputs(plots_dir, _SUMMARY_FIGURE_GLOBS)
    whole_plots = analysis_output_dir(out_dir, WHOLE_CHAMBER, PLOTS_DIR_NAME)
    # What each (position, channel) holds: a level statistic's group is
    # (channel, cell type), which splits a channel only on a plate mixing
    # orientations (`experiment_cell_groups`).
    identity, _source = member_cell_identity(source_dir, dict(config), out_dir)
    if WHOLE_CHAMBER in scopes:
        _draw_distribution_figures(
            config,
            pos_entries,
            split_order,
            whole_plots,
            expt_config=expt_config,
            # One position's figure is named and coloured by that position's own
            # cells, as its movie is, unless the config declares a preset.
            position_look={
                pos: with_figure_colours(style, expt_config)
                for pos, style in position_styles(source_dir, dict(config)).items()
            }
            if mixed_channels(identity) and getattr(expt_config, "table", None)
            else {},
        )
    # [INV-22] declare the axis so a Cm label on a non-Cm (or pooled) axis
    # raises here instead of shipping — it did, see `_summary_axis`.
    try:
        declared, _ = group_map_or_pooled(
            source_dir, dict(config), [p for p, _d in pos_entries]
        )
    except (GroupingUnavailable, ValueError, OSError):
        declared = None
    set_active_axis(declared)
    try:
        for scope in scopes:
            # Per-level figures: they leave a declared position out, and say so
            # on their face. The per-position histograms above keep it.
            with active_scope(
                scope,
                whole=_whole_label(
                    _group_style(expt_config, identity)[0], whole_channel
                ),
            ):
                _summary_plots_for_scope(
                    out_dir,
                    source_dir,
                    config,
                    scope,
                    analysis_output_dir(out_dir, scope, PLOTS_DIR_NAME),
                    expt_config=expt_config,
                    identity=identity,
                )
    finally:
        clear_active_axis()
    # Globbed, not listed: a split experiment writes one set per split.
    return sorted(
        str(p)
        for stem in (
            "growth_rates_positive_only",
            "growth_rates_all_windows",
            "growth_rates_bw",
        )
        for p in whole_plots.glob(f"**/{stem}*.png")
    )


def _split_frames(
    df: pd.DataFrame, base_dir: Path
) -> list[tuple[pd.DataFrame, str, Path]]:
    """Split a growth_data frame into per-split (frame, filename suffix, out dir).

    Returns ``[(df, "", base_dir)]`` only when the experiment has **no** named
    split, so a genuinely unsplit run's tree is byte-identical to before. ONE
    named split still nests: every other split-aware analysis nests on a single
    named split too (`data_quality/poor/`, `time_analysis/poor/`), and leaving
    `plots/` flat there made it the one directory whose layout depended on how
    many splits there happened to be.
    """

    labels = (
        sorted(df["split_label"].dropna().unique())
        if "split_label" in df.columns
        else []
    )
    if not labels:
        return [(df, "", base_dir)]
    out: list[tuple[pd.DataFrame, str, Path]] = []
    for label in labels:
        out.append(
            (
                df[df["split_label"] == label],
                split_file_suffix(str(label)),
                split_output_dir(base_dir, str(label)),
            )
        )
    return out


def _darken(color: str | tuple[float, float, float], factor: float = 0.55):
    """Return a darker shade of ``color`` for a histogram-bar outline."""
    import matplotlib.colors as mcolors

    r, g, b = mcolors.to_rgb(color)
    return (r * factor, g * factor, b * factor)


#: Negative windows in a neutral grey on every panel. They were "red", which IS the
#: mCherry panel's own colour, so its legend showed two identical swatches;
#: no channel colour preset is grey.
_NEGATIVE_FILL = "#8c8c8c"


_NEGATIVE_EDGE = "#4d4d4d"


def _signed_growth_bins(arr: np.ndarray, nbins: int = 120) -> np.ndarray:
    """Uniform-width bin edges over the full range, one edge exactly at 0.

    The two signs share the edges, so their bars have one width and meet at 0. A bin
    holds its left edge: a rate of 0 is in the first positive bin, as the
    positive-only mean counts it.

    The width is a whole number of the steps the rates are stored in
    (`WINDOW_RATE_DECIMALS`), about ``nbins`` of them over the range and never under
    one step. Any other width holds one stored value in some bins and two in the
    next, which draws dips or spikes the cells do not have. It also
    bounds the count for a narrow range far from 0, and gives one that
    is a single value a bin of its own.
    """
    per_unit = 10**WINDOW_RATE_DECIMALS
    lo, hi = float(arr.min()), float(arr.max())
    # Rounded first: 0.3 * 100 is a hair over 30.
    steps = max(1, math.ceil(round((hi - lo) * per_unit / nbins, 6)))
    first = min(0, math.floor(round(lo * per_unit, 6) / steps))
    last = max(0, math.floor(round(hi * per_unit, 6) / steps) + 1)
    # Whole steps, divided once: each edge is then the very float a stored rate is.
    return np.arange(first, last + 1) * steps / per_unit


def _render_distribution_plot(
    pos: str,
    gfp_sw: dict[tuple[int, int], float],
    mch_sw: dict[tuple[int, int], float],
    out_dir: Path,
    expt_config: str | None,
    file_suffix: str = "",
    *,
    out_stem: str = "sliding_window_distribution",
    variant_note: str = "",
    panel_notes: Mapping[str, str] | None = None,
    slot_channels: Mapping[str, str] | None = None,
    title_label: str | None = None,
) -> None:
    """Save a per-position histogram of sliding-window growth rates (GFP + mCherry).

    ``pos`` names the file; ``title_label`` (`display_position`, ``PosNN-kk`` for a
    chamber) the title, ``pos`` when `None`.

    ``slot_channels`` names the channel behind each renderer slot
    (`RENDERER_SLOTS`); the first histogram is slot A's. Without a preset the
    panel label is that name, so a label-free experiment's one panel reads
    "Phase", not "GFP"; a preset's role label wins. A caller that
    names none gets the style's channels in display order. ``panel_notes`` is
    keyed by channel name.

    ``out_stem`` / ``variant_note`` let `growth_radius_movies` redraw this figure
    over the interface cells of one distance condition
    (``PosNN_sliding_window_distribution_interface_<split>.png``) — the variant
    lives in the filename and the title, never in a subdirectory.
    """
    _ensure_mpl_agg()
    import matplotlib.pyplot as plt

    gfp_rates = [v for v in gfp_sw.values() if v == v]  # exclude NaN
    mch_rates = [v for v in mch_sw.values() if v == v]
    if not gfp_rates and not mch_rates:
        return

    # The colour and label of the CHANNEL behind each slot, through the one
    # door (`channel_style`): colour follows the role the sheet binds to it.
    # This read the slot's name instead, so a label-free run's
    # Phase in the first slot took the prototroph's purple, and a local preset
    # tuple that left out AuxProt labelled an mCherry-prototroph run by channel.
    names = (
        dict(slot_channels)
        if slot_channels
        else dict(
            zip(
                RENDERER_SLOTS,
                channel_display_order(
                    list(_get_channel_metadata(expt_config)), expt_config
                ),
                strict=False,
            )
        )
    )
    labels, colours = channel_style(expt_config)

    def _slot_style(slot: str) -> tuple[str, str]:
        ch = str(names.get(slot) or slot)
        label = labels.get(ch.lower(), ch)
        if (
            expt_config in COLOUR_PRESETS or getattr(expt_config, "table", None)
        ) and ch.lower() != "phase":
            label = f"{label} ({ch})"
        return channel_colour(colours, ch.lower()), label

    slot_a, slot_b = RENDERER_SLOTS
    gfp_color, gfp_label = _slot_style(slot_a)
    mch_color, mch_label = _slot_style(slot_b)

    # One row per channel that actually has rates. Building a fixed 2×1 grid and
    # hiding the empty row left a monoculture position with a blank bottom half
    # AND no x-axis at all: `sharex` suppresses the top row's tick labels in
    # favour of the bottom row's, and the xlabel was applied to axes[1] — both of
    # which vanish with the hidden axes. Measured on 20260722 (20 files),
    # 20260715 (20) and 20260701's five monoculture positions.
    shown = title_label or pos
    notes = panel_notes or {}
    panels = [
        (rates, color, label + (f" · {notes[ch]}" if notes.get(ch) else ""))
        for rates, color, label, ch in (
            (gfp_rates, gfp_color, gfp_label, str(names.get(slot_a) or slot_a)),
            (mch_rates, mch_color, mch_label, str(names.get(slot_b) or slot_b)),
        )
        if rates
    ]
    fig, axes_arr = plt.subplots(
        len(panels), 1, figsize=(8, 3 * len(panels)), sharex=True, squeeze=False
    )
    axes = list(axes_arr[:, 0])
    for ax, (rates, color, label) in zip(axes, panels, strict=True):
        arr = np.array(rates)
        pos_mask = arr >= 0
        neg_mask = ~pos_mask
        # Shared 0-anchored uniform bins: identical bar widths for both signs and
        # no gap at 0. Both signs use the low-alpha fill + darker outline look.
        edges = _signed_growth_bins(arr)
        ax.hist(
            arr[pos_mask],
            bins=edges,
            color=color,
            alpha=0.5,
            edgecolor=_darken(color),
            linewidth=0.8,
            label="positive",
        )
        if neg_mask.any():
            ax.hist(
                arr[neg_mask],
                bins=edges,
                color=_NEGATIVE_FILL,
                alpha=0.5,
                edgecolor=_NEGATIVE_EDGE,
                linewidth=0.8,
                label="negative",
            )
        for val, ls in ((arr.mean(), "--"), (arr.min(), ":"), (arr.max(), ":")):
            ax.axvline(val, color="black", linestyle=ls, linewidth=0.8)
        _apply_plot_style(ax, ylabel="Count", title=f"{shown} — {label}")
        ax.legend(fontsize=9)
    _apply_plot_style(axes[-1], xlabel="Growth rate (h⁻¹)")
    split_note = f" — {file_suffix.lstrip('_')}" if file_suffix else ""
    # The variant goes on its OWN line: appended to the first it ran off both
    # canvas edges on the real figure ([INV-23]).
    variant = f"\n{variant_note}" if variant_note else ""
    fig.suptitle(
        f"{shown} sliding-window growth rate distribution{split_note}{variant}",
        fontsize=13,
    )
    fig.tight_layout()
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = apply_suffix_to_path(out_dir / f"{pos}_{out_stem}.png", file_suffix)
    _save_figure_atomic(fig, out_path, dpi=PLOT_DPI)
    plt.close(fig)
    logger.info("Distribution plot written to %s", out_path)


def _load_aggregated_growth_data_with_cm(
    analysis_dir: Path,
    source_dir: Path,
    config: Mapping[str, Any] | None = None,
    scope: str = WHOLE_CHAMBER,
) -> pd.DataFrame | None:
    """Load one scope's growth_data.csv with its grouping level attached, or None.

    The level comes from the sample sheet through the shared resolver — never
    from the derived cm_concentrations.csv this used to be named after.
    """
    import pandas as pd

    growth_csv = growth_data_csv(analysis_dir, scope)
    if not growth_csv.exists():
        return None
    try:
        df = pd.read_csv(str(growth_csv))
    except Exception as exc:  # noqa: BLE001 - besteffort
        logger.warning("Failed to read growth_data.csv: %s", exc)
        return None
    return _attach_group_level(df, source_dir, config)


def _attach_group_level(
    df: pd.DataFrame,
    source_dir: Path,
    config: Mapping[str, Any] | None,
) -> pd.DataFrame:
    """Add a ``LEVEL_COLUMN`` (``level``) column holding the bound factor's level.

    Resolved through the shared factor resolver, so the level may be numeric OR
    categorical (a medium name). The local ``read_csv(cm_concentrations)`` this
    replaced only ever saw the ``Cm`` column, so a Medium-grouped experiment
    pooled silently into one dose.
    """
    import pandas as pd

    if "position" not in df.columns:
        return df
    out = df.copy()
    pos_num = position_numbers(out["position"])
    # Grouped OR pooled: a `group_by: "none"` experiment is one level,
    # not "no grouping level" — which is what skipped all three summary figures.
    try:
        _axis, group_map = group_map_or_pooled(
            source_dir,
            dict(config) if config else None,
            [int(p) for p in pos_num.dropna().unique()],
        )
    except (GroupingUnavailable, ValueError, OSError):
        return df
    if not group_map:
        return df
    out[LEVEL_COLUMN] = pos_num.map(
        lambda p: group_map.get(int(p)) if pd.notna(p) else None
    )
    return out


def _levels_covered_or_none(df: Any, what: str = "per-level growth summary") -> Any:
    """Rows whose grouping level is known, or ``None`` when coverage is PARTIAL.

    Level wholly absent: no level dimension, nothing to draw; wholly present: draw it;
    partly present: a data error, so the missing positions are named and ``None`` means
    refuse rather than a bare ``dropna`` summarising a quietly reduced sample. Only the
    companion summary figure is affected; the movies themselves are not.

    **EVERY per-level summary of a frame goes through here, not just the means.**
    The box-and-whisker figure did not, and it is drawn from the same
    ``split_df`` in the same loop: one split could correctly refuse its mean plot
    as a data error and publish beside it an apparently complete DISTRIBUTION
    built from the surviving positions, because the BW path reached the same
    rows through a bare ``dropna``. ``what`` names the figure so
    two refusals in one split are not read as one message repeated.
    """
    if LEVEL_COLUMN not in getattr(df, "columns", ()):
        return df
    # The three-way decision is the door's (`level_coverage`,
    # _helpers/factors.py; one door for the partial-coverage guards).
    # Indexed by ROW here rather than by position, because this caller's unit is
    # the summary frame's rows.
    coverage = level_coverage(range(len(df)), dict(enumerate(df[LEVEL_COLUMN])))
    if coverage.status == "grouped":
        return df
    if coverage.status == "ungrouped":
        logger.info(
            "No grouping level for any position — skipping the %s "
            "(the movies are unaffected).",
            what,
        )
        return None
    missing = df[LEVEL_COLUMN].isna()
    positions = (
        sorted({str(v) for v in df.loc[missing, "position"].dropna().unique()})
        if "position" in df.columns
        else []
    )
    logger.warning(
        "The factor table covers only %d of %d rows; missing position(s): %s. "
        "The %s are skipped, because a mean over a subset is not the mean of a "
        "level. The movies are not affected.",
        int((~missing).sum()),
        int(len(missing)),
        ", ".join(positions) or "unknown",
        what,
    )
    return None


#: ``DataFrame.attrs`` key on a gated frame: the chambers its verdict took out.
LEFT_OUT_ATTR = "friendchip_left_out"


def _apply_sparse_gate(
    df: pd.DataFrame, config: Mapping[str, Any], what: str
) -> pd.DataFrame:
    """Drop position × channel rows too sparse to be a replicate, and the
    positions the user declared out, and say so.

    The threshold is ``growth_analysis.min_cells_per_frame``, the declaration
    ``growth_analysis.excluded_positions``; the decision itself lives in
    `drop_sparse_channels` so this figure and the significance tables cannot
    disagree about which positions are in. A frame without the count
    column — an older growth_data.csv, or the interface subsets
    `growth_radius_movies` builds — is passed through with the reason logged.

    The chambers the verdict took out ride on the RETURNED frame
    (``.attrs[LEFT_OUT_ATTR]``, ``left_out_items``): the caller draws one split's
    frame and names them on its figure, never another split's.
    """

    gate = replicate_gate(config)
    verdict = drop_sparse_channels(df, gate)
    if verdict.declared:
        logger.warning(
            "%s: left out by declaration: %s", what, ", ".join(verdict.declared)
        )
    if verdict.dropped:
        logger.warning(
            "%s: excluded %s (%s)", what, ", ".join(verdict.dropped), verdict.reason
        )
    elif not verdict.applied and verdict.reason:
        logger.debug("%s: sparse-channel gate not applied: %s", what, verdict.reason)
    if verdict.coupled:
        logger.warning(
            "%s: excluded with a sparse partner (coupled gate): %s",
            what,
            ", ".join(verdict.coupled),
        )
    kept = verdict.kept
    if kept is not None and hasattr(kept, "attrs"):
        kept.attrs[LEFT_OUT_ATTR] = left_out_items(verdict, gate)
    return kept


def _coupled_in_whole_chamber(
    analysis_dir: Path, gate: ReplicateGate
) -> tuple[list[str], dict[str, str]]:
    """What the gates did to the summary figures, said once for the stage's
    ``details``: the rows the coupled gate takes out (``coupled_excluded``) and, per split, the sparse gate's own "could not run" reason and the coupled gate's "not applied" note (``sparse_gate_notes``,
    logged once per split here; `_apply_sparse_gate` runs once per
    figure and stays silent on them). From the whole chamber's table, which carries
    every position x channel x split count. ``([], {})`` when it cannot be read
    (the stage then reports the loss elsewhere)."""
    import pandas as pd

    try:
        table = growth_data_csv(analysis_dir, WHOLE_CHAMBER)
        frame = pd.read_csv(table) if table.is_file() else None
    except (OSError, ValueError):
        return [], {}
    if frame is None or frame.empty:
        return [], {}
    verdict = drop_sparse_channels(frame, gate)
    notes: dict[str, str] = {}
    note_sparse_by_split(
        logger, "growth_analysis summary figures", frame, verdict, notes
    )
    note_coupling_by_split(
        logger, "growth_analysis summary figures", frame, verdict, notes
    )
    return sorted(set(verdict.coupled)), notes


def _summary_axis(source_dir: Path, config: Mapping[str, Any], df: pd.DataFrame) -> Any:
    """The axis the summary figures are labelled after — grouped OR pooled.

    `group_axis` returns the EMPTY axis for a pooled run, and every label
    helper renders that as Cm: the box plot on an experiment of 2026-09-15
    (`group_by: "none"`, a bile-acid monoculture) read "by Cm" over an x-axis
    "Chloramphenicol concentration (µM)" with one tick, "all".
    [INV-22] could not catch it because this runner never declared its axis;
    `run()` now does, and the figures resolve it through the same door.
    """

    positions = (
        position_numbers(df["position"]).dropna().unique().tolist()
        if "position" in df.columns
        else []
    )
    try:
        axis, _ = group_map_or_pooled(
            source_dir, dict(config), [int(p) for p in positions]
        )
    except (GroupingUnavailable, ValueError, OSError):
        return group_axis(source_dir, dict(config))
    return axis


def _plot_level_mean_sd(
    growth_data: pd.DataFrame,
    out_dir: Path,
    expt_config: str | None = None,
    file_suffix: str = "",
    growth_rate_col: str = "growth_rate",
    out_filename: str = "growth_rates_positive_only.png",
    metric_label: str = "positive-growth windows",
    *,
    config: Mapping[str, Any],
    source_dir: Path,
    title_note: str = "",
    identity: Mapping[str, Any] | None = None,
) -> None:
    """Plot mean ± std growth rate per grouping level, per channel.

    ``identity`` is the experiment's identity record: on a plate mixing
    orientations the series are (channel, cell type), never a channel's two cell
    types in one mean (`experiment_cell_groups`).

    ``title_note`` is a second title line (a variant / condition qualifier);
    appended to the first line it runs off the canvas.

    This is a **per-level statistic**, not a dose-response fit, so it is drawn on
    a categorical axis too — mean ± std over five medium names is exactly as
    meaningful as over four Cm doses, and the box plot beside it already does
    this. (Gating it on a numeric axis was an over-application of the
    dose-response rule and silently removed this figure from every monoculture
    run.) A numeric axis keeps its true numeric spacing; a categorical one is
    plotted at evenly-spaced tick positions in the factor's order.
    """
    _ensure_mpl_agg()
    import matplotlib.pyplot as plt

    channel_label_map, channel_color_map = _group_style(expt_config, identity)

    # The caller hands over a frame with the level attached
    # (`_load_aggregated_growth_data_with_cm` → `_attach_group_level`); the
    # Applet's `[Pos, Cm]` CSV argument this used to accept is gone.
    if LEVEL_COLUMN not in growth_data.columns:
        logger.error("No grouping level column in the growth table.")
        return
    merged_df = _levels_covered_or_none(growth_data)
    if merged_df is None:
        return

    if growth_rate_col not in merged_df.columns:
        # Was a silent fallback to `growth_rate`, which drew the positive-only rate
        # into a file named for the signed one. Say so and draw nothing.
        logger.warning(
            "growth_rates figure %s skipped: the table has no %s column",
            out_filename,
            growth_rate_col,
        )
        return
    rate_col = growth_rate_col
    # Same gate as growth_significance, through the same door: a figure and the
    # ANOVA beside it must be drawn over the same positions.
    merged_df = _apply_sparse_gate(merged_df, config, "growth_rates")
    left_out = tuple(merged_df.attrs.get(LEFT_OUT_ATTR, ()))
    # After the gate, which judges a (position, channel) on its own cells.
    merged_df = experiment_cell_groups(merged_df, identity)
    grouped = (
        merged_df.groupby(["channel", LEVEL_COLUMN])
        .agg(mean_gr=(rate_col, "mean"), std_gr=(rate_col, "std"))
        .reset_index()
    )

    numeric_axis = is_numeric_map(dict(enumerate(merged_df[LEVEL_COLUMN])))
    levels = _ordered_levels(merged_df[LEVEL_COLUMN], numeric_axis)
    axis = _summary_axis(source_dir, config, merged_df)

    channels = channel_display_order(
        grouped["channel"].unique(), labels=channel_label_map
    )
    fig, ax = plt.subplots(
        figsize=((8.0, 5.0) if numeric_axis else category_figsize(levels, (7.0, 5.0)))
    )
    for ch in channels:
        color = channel_colour(channel_color_map, str(ch).lower())
        label = channel_label_map.get(str(ch).lower(), str(ch))
        ch_data = grouped[grouped["channel"] == ch]
        if numeric_axis:
            x: Any = ch_data[LEVEL_COLUMN]
        else:
            # Evenly-spaced tick positions in the factor's order — a level name
            # has no numeric coordinate to place it at.
            pos = {lvl: i for i, lvl in enumerate(levels)}
            x = [pos[v] for v in ch_data[LEVEL_COLUMN]]
        # No connecting line on a categorical axis: a segment between two
        # medium names asserts an order and an interpolation between them that
        # do not exist. The per-level means and their spread still stand.
        ax.errorbar(
            x,
            ch_data["mean_gr"],
            yerr=ch_data["std_gr"],
            fmt="o-" if numeric_axis else "o",
            label=label,
            color=color,
        )
    ax.legend(fontsize=9)
    # An untitled figure beside a titled `growth_rates_bw.png` in the same folder
    # is unreadable: the two metrics differ by ~2× and nothing on the canvas said
    # which was which.
    _apply_plot_style(
        ax,
        xlabel=axis_label(axis),
        ylabel="Growth rate (h⁻¹)",
        title=f"Mean ± SD growth rate{axis_vs_phrase(axis)} — {metric_label}"
        + (f"\n{title_note}" if title_note else ""),
        y_from_zero=True,
    )
    if not numeric_axis:
        ax.set_xticks(range(len(levels)))
        ax.set_xticklabels([str(v) for v in levels])
        fit_category_ticks(ax, levels)
    # Rotated multi-line tick labels are taller than the default margin, so
    # without this the x-axis label and the tick text fall off the canvas.
    fig.tight_layout()
    out_dir.mkdir(parents=True, exist_ok=True)
    savepath = apply_suffix_to_path(out_dir / out_filename, file_suffix)
    # A per-level figure: it names what it leaves out.
    with active_exclusions(replicate_gate(config), left_out):
        _save_figure_atomic(fig, savepath, dpi=PLOT_DPI)
    plt.close(fig)
    logger.info("Saved growth rate plot with error bars to %s", savepath)


def _ordered_levels(values: pd.Series, numeric: bool) -> list[Any]:
    """Grouping levels in plot order — by value when numeric, else alphabetical.

    Both summary figures take their order here: the box plot
    used to guess numeric-ness from the label TEXT, which sorted ``1e-05``
    alphabetically and raised on a dotted name like ``1.2.3``.
    """
    import pandas as pd

    uniq = [v for v in pd.unique(values) if pd.notna(v)]
    return sorted(uniq, key=_level_sort_key) if numeric else sorted(uniq, key=str)


def _plot_level_distribution(
    merged_df: pd.DataFrame,
    out_dir: Path,
    expt_config: str | None = None,
    file_suffix: str = "",
    growth_rate_col: str = "growth_rate",
    *,
    config: Mapping[str, Any],
    source_dir: Path,
    out_filename: str = "growth_rates_bw_positive_only.png",
    metric_label: str = "positive-growth windows",
    title_note: str = "",
    identity: Mapping[str, Any] | None = None,
) -> None:
    """Box-and-whisker of growth rate distribution per channel × grouping level,
    or per (channel, cell type) × level on a plate mixing orientations
    (``identity``, as the mean figure's).

    Works on any axis. The axis label and title follow the BOUND factor: this
    drew five medium names under the default dose axis's label,
    "Chloramphenicol concentration (µM)", titled "by Cm concentration", i.e. the figure
    contradicted its own data.

    The figure also NAMES ITS METRIC, in the filename and on the canvas. It used
    to be `growth_rates_bw.png` — drawn from the positive-only rate while its
    siblings said `positive_only` / `all_windows` in their names — and a reader
    took its flat boxes for the whole story while the signed all-windows result
    carried a significant net-growth increase (on the 2026-08-27 experiment).
    """

    if (
        LEVEL_COLUMN not in merged_df.columns
        or growth_rate_col not in merged_df.columns
    ):
        return

    label_of, colour_of = _group_style(expt_config, identity)

    # Same three-state coverage verdict, in the same ORDER, as the mean figure
    # beside it. Without it the `dropna` below silently removed
    # the rows whose level is unknown and published the distribution of what was
    # left — while the sibling mean of the very same frame refused to draw.
    covered = _levels_covered_or_none(merged_df, f"{out_filename} distribution")
    if covered is None:
        return
    merged_df = _apply_sparse_gate(covered, config, out_filename)
    left_out = tuple(merged_df.attrs.get(LEFT_OUT_ATTR, ()))
    df = merged_df.dropna(subset=[growth_rate_col, LEVEL_COLUMN]).copy()
    if df.empty:
        return
    df = experiment_cell_groups(df, identity)
    df["channel_label"] = df["channel"].map(lambda c: label_of.get(str(c).lower(), c))
    # Over the channels the TABLE holds, as growth_model does: a palette over
    # the fixed pair is missing every other hue level, and seaborn raises.
    palette = {
        label_of.get(str(c).lower(), c): channel_colour(colour_of, str(c).lower())
        for c in df["channel"].unique()
    }
    df["cm_label"] = df[LEVEL_COLUMN].astype(str)

    out_dir.mkdir(parents=True, exist_ok=True)
    savepath = apply_suffix_to_path(out_dir / out_filename, file_suffix)
    # Shared dose-response BW plot (also used by growth_model). Keep the movies
    # look: explicit "Channel" legend, dashed y=0 line, float-ordered Cm labels.
    # Numeric levels order by value; categorical ones alphabetically (the old
    # `else 0` key gave every named level the same rank, i.e. arbitrary order).
    numeric = is_numeric_map(dict(enumerate(df[LEVEL_COLUMN])))
    order = [str(v) for v in _ordered_levels(df[LEVEL_COLUMN], numeric)]
    axis = _summary_axis(source_dir, config, df)
    suffix = "" if axis_vs_phrase(axis) == "" else f" by {axis_title_suffix(axis)}"
    # A per-level figure: it names what it leaves out.
    with active_exclusions(replicate_gate(config), left_out):
        drawn = plot_growth_rate_boxplot(
            df,
            savepath,
            x_col="cm_label",
            y_col=growth_rate_col,
            hue_col="channel_label",
            palette=palette,
            order=order,
            hue_order=[
                label_of.get(str(c).lower(), c)
                for c in channel_display_order(df["channel"].unique(), labels=label_of)
            ],
            figsize=category_figsize(order, (6.0, 5.0)),
            title=f"Growth rate distribution ({metric_label}){suffix}"
            + (f"\n{title_note}" if title_note else ""),
            xlabel=axis_label(axis),
            ylabel=f"Growth rate, {metric_label} (h⁻¹)",
            zero_line=True,
            legend_title="Channel",
        )
    if not drawn:
        logger.warning("seaborn not available; skipping BW plot")
        return
    logger.info("Saved BW plot to %s", savepath)


def _summary_plots_for_scope(
    analysis_dir: Path,
    source_dir: Path,
    config: Mapping[str, Any],
    scope: str,
    plots_dir: Path,
    *,
    expt_config: str | None,
    identity: Mapping[str, Any] | None,
) -> None:
    """The experiment-level summary figures of ONE scope's growth_data.csv,
    into ``<scope>/plots/[<split>/]`` with the scope token before the split's.

    The default ``interface_<R>um`` scope's table already holds the prototroph's
    whole-chamber rows beside the auxotroph's interface rows, so its
    figures ARE the chamber-vs-interface comparison this stage used to draw as a
    separate ``growth_rates_chamber_<proto>_interface_<aux>_*`` family — same rows, same figure family. That family is retired; a
    copy an earlier run left in this scope's plots is removed here.
    """
    if is_interface_scope(scope):
        for stale in sorted(
            plots_dir.glob(f"**/growth_rates_{_RETIRED_CHAMBER_GLOB}.png")
        ):
            with contextlib.suppress(OSError):
                stale.unlink()
                logger.info(
                    "Removed retired chamber-vs-interface figure %s", stale.name
                )
    agg_df = _load_aggregated_growth_data_with_cm(
        analysis_dir, source_dir, config, scope
    )
    if agg_df is None or LEVEL_COLUMN not in agg_df.columns:
        logger.warning(
            "%s: growth_data.csv unavailable or has no grouping level; "
            "skipping the three experiment-level summary plots",
            scope,
        )
        return
    _draw_summary_family(
        agg_df,
        plots_dir,
        scope,
        stem="growth_rates",
        label_prefix="",
        source_dir=source_dir,
        config=config,
        expt_config=expt_config,
        identity=identity,
    )


#: The retired chamber-vs-interface token (``chamber_GFP_interface_mCherry`` on
#: the usual pairing), kept only to clear old copies.
_RETIRED_CHAMBER_GLOB = "chamber_*_interface_*"


def _draw_summary_family(
    df: pd.DataFrame,
    plots_dir: Path,
    scope: str,
    *,
    stem: str,
    label_prefix: str,
    source_dir: Path,
    config: Mapping[str, Any],
    expt_config: str | None,
    identity: Mapping[str, Any] | None,
) -> None:
    """``<stem>_<metric>`` mean ± SD and BW figures of ``df``, one set per split.

    ``identity`` (`member_cell_identity`) splits a channel that carries two cell
    types on a plate mixing orientations; every other plate draws its channels."""
    # One figure PER SPLIT, in `plots/<split>/` with the split in the
    # filename too (the one layout — see io/splits.py). Splits are
    # sequential media switches, so a single figure over
    # growth_data.csv averaged `rich` (supplemented) with `poor`
    # (starved) into one box — on 20260722 that reported ~0.45 h⁻¹
    # for media whose two phases measure 0.19 and 0.66. An unsplit
    # experiment gets neither subdirectory nor suffix, unchanged.

    for split_df, split_suffix, split_dir in _split_frames(df, plots_dir):
        split_suffix = scope_file_suffix(scope) + split_suffix
        # ONE metric loop for both figures, both named through
        # `name_with_metric`: the mean figure spelled its
        # tokens literally while the BW figure four lines on used the door.
        # The two titles keep their own wording (the BW label lands inside
        # "(...)", so it carries no nested parens).
        for col, mean_label, bw_label in _SUMMARY_METRICS:
            if col not in split_df.columns:
                continue
            mean_file = name_with_metric(stem, col) + ".png"
            try:
                _plot_level_mean_sd(
                    split_df,
                    split_dir,
                    expt_config=expt_config,
                    config=config,
                    source_dir=source_dir,
                    file_suffix=split_suffix,
                    growth_rate_col=col,
                    out_filename=mean_file,
                    metric_label=f"{label_prefix}{mean_label}",
                    identity=identity,
                )
            except Exception as exc:  # noqa: BLE001 - besteffort
                # An experiment-level plot failure must not reduce the
                # per-position success count or fail the stage.
                logger.warning(
                    "Summary plot %s%s failed: %s",
                    mean_file,
                    split_suffix,
                    exc,
                )
            # One BW figure per metric: the un-tokened `growth_rates_bw.png`
            # said nothing about which of the two rates it drew.
            bw_file = name_with_metric(f"{stem}_bw", col) + ".png"
            try:
                _plot_level_distribution(
                    split_df,
                    split_dir,
                    expt_config=expt_config,
                    config=config,
                    source_dir=source_dir,
                    file_suffix=split_suffix,
                    growth_rate_col=col,
                    out_filename=bw_file,
                    metric_label=f"{label_prefix}{bw_label}",
                    identity=identity,
                )
            except Exception as exc:  # noqa: BLE001 - besteffort
                logger.warning("BW plot %s%s failed: %s", bw_file, split_suffix, exc)


def _headline_notification_plots(
    key_plots: Sequence[str], whole_plots_dir: Path
) -> list[str]:
    """The figures growth_analysis attaches to its notification: one per split.

    Only the whole chamber's signed mean figure,
    ``growth_rates_all_windows_whole_chamber[_<split>].png``, from
    ``<whole_chamber>/plots/[<split>/]``; not the positive-only figure, not the
    BW pair, not the agreement checks (user: one reanalysis sent 256
    figures). Selected from `key_plots` by the exact name the summary figure is
    written under, so a sibling that merely shares the prefix never rides along.

    Args:
        key_plots: The figure paths the stage reports (`details["key_plots"]`).
        whole_plots_dir: The whole chamber's ``plots/`` directory this run drew into.
    """
    base = name_with_metric("growth_rates", _SUMMARY_METRICS[0][0]) + scope_file_suffix(
        WHOLE_CHAMBER
    )
    root = whole_plots_dir.resolve()
    chosen: list[str] = []
    for raw in key_plots:
        path = Path(raw)
        parent = path.parent.resolve()
        if parent == root:
            expected = base + ".png"
        elif parent.parent == root:
            expected = base + split_file_suffix(parent.name) + ".png"
        else:
            continue
        if path.name == expected:
            chosen.append(raw)
    return chosen


#: (column, mean-figure label, BW-figure label) for the summary family.
#: The first entry is the headline (`_headline_notification_plots`).
_SUMMARY_METRICS: tuple[tuple[str, str, str], ...] = (
    # Signed first: the headline.
    ("growth_rate_all_windows", "all windows (signed)", "all windows, signed"),
    ("growth_rate", "positive-growth windows", "positive-growth windows"),
)


def verify_growth_analysis_outputs(
    config: Mapping[str, Any], *, test: bool = False
) -> dict:
    """Check every scope's growth_data.csv (and figures) that this run wrote.

    Which scopes: the run-level ``growth_scopes.json`` run() writes beside them —
    an interface scope is absent legitimately on a monoculture or without a
    proximity table, and only that record tells absent from deleted. A record
    naming other scopes than the config now asks for (a changed distance) is
    stale. No record (a pre-scope run) checks ``whole_chamber`` alone.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`).
        test: Check what a `test=True` run writes (its reduced positions, under
            `Growth_rates_analysis/Verifications/`) instead of the production tables it
            left alone; the scope is `run()`'s own ([INV-11]).
    """
    src_str = source_directory(config)
    if not src_str:
        return {"ok": False, "error": "source_directory not set"}

    source_dir = Path(src_str)
    analysis_dir = source_dir / ANALYSIS_DIR_NAME
    if test:
        # [INV-11] test mode's products, not the production tables it left alone.
        analysis_dir = analysis_dir / VERIFICATIONS_DIR_NAME

    try:
        settings = _build_settings(config, quiet=True)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    # What run() would refuse is not verified on an earlier run's tables.
    tracking_root = _resolve_tracking_root(source_dir)
    if tracking_root is not None:
        pos_entries = _run_positions(config, settings, tracking_root, test=test)
        try:
            split_order, _stale = _split_run_order(
                config, settings, tracking_root, [p for p, _d in pos_entries]
            )
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        refusal = _cell_props_refusal(settings, pos_entries, split_order)
        if refusal:
            return {"ok": False, "error": refusal}
        # A real run leaves each split it fits cut from the current movie table
        # over the declared window; one that is not is an earlier run's.
        # A --test run writes its cuts into scratch, never the real tree.
        stale_cuts = (
            None
            if test
            else stale_cut_refusal(
                config, _scope_lineages(settings, pos_entries, split_order)
            )
        )
        if stale_cuts:
            return {"ok": False, "error": stale_cuts}

    if not analysis_dir.is_dir():
        return {"ok": False, "error": f"Analysis directory not found: {analysis_dir}"}

    wanted = _wanted_scopes(settings)
    scopes = [WHOLE_CHAMBER]
    record_path = analysis_dir / SCOPE_RECORD_NAME
    if record_path.is_file():
        try:
            record = json.loads(record_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            return {"ok": False, "error": f"Unreadable {SCOPE_RECORD_NAME}: {exc}"}
        if list(record.get("scopes_wanted") or []) != wanted:
            return {
                "ok": False,
                "error": (
                    f"{SCOPE_RECORD_NAME} records scopes {record.get('scopes_wanted')} "
                    f"but the config now asks for {wanted} (distances or the "
                    "prototroph changed since this run) — re-run growth_analysis"
                ),
                "analysis_dir": str(analysis_dir),
            }
        # The tables of a run `--positions` narrowed hold those positions alone.
        narrowed_to = record.get(POSITIONS_NARROWED_TO_KEY)
        if narrowed_to and set(narrowed_to) != set(settings.positions):
            return {
                "ok": False,
                "error": (
                    "the growth tables hold only "
                    f"{display_position_list(config, narrowed_to)}: the last "
                    "growth_analysis was narrowed with --positions — re-run it without"
                ),
                "analysis_dir": str(analysis_dir),
            }
        # Which channel each position keeps whole. A record from
        # before the map says nothing about it, which is not a contradiction.
        recorded_roles = record.get(INTERFACE_PROTOTROPH_BY_POSITION_KEY)
        current_roles = {
            str(p): settings.interface_prototroph_by_position.get(p)
            for p in settings.recorded_positions
        }
        if isinstance(recorded_roles, dict) and recorded_roles != current_roles:
            return {
                "ok": False,
                "error": (
                    f"{SCOPE_RECORD_NAME} keeps {recorded_roles} whole per position but "
                    f"the sample sheet now gives {current_roles} — re-run growth_analysis"
                ),
                "analysis_dir": str(analysis_dir),
            }
        scopes = [
            s for s in record.get("scopes_written") or [] if s in wanted
        ] or scopes
        if (
            record.get(SHARED_DISTURBANCE_RECORD_KEY)
            and read_shared_disturbances(analysis_dir) is None
        ):
            return {
                "ok": False,
                "error": (
                    f"no readable {SHARED_DISTURBANCE_RECORD_NAME}, which names the "
                    "frames the growth windows were labelled by — re-run growth_analysis"
                ),
                "analysis_dir": str(analysis_dir),
            }

    unwanted = [d.name for d in _unwanted_scope_dirs(analysis_dir, wanted)]
    if unwanted:
        return {
            "ok": False,
            "error": (
                f"scope director(ies) {unwanted} are not scopes the config asks for "
                f"({wanted}) - left by an earlier run; re-run growth_analysis"
            ),
            "analysis_dir": str(analysis_dir),
        }

    found: list[str] = []
    positions_in_csv: list[int] = []
    for scope in scopes:
        result = _verify_scope(config, analysis_dir, scope)
        if not result.get("ok"):
            return result
        found.extend(result["found"])
        if scope == WHOLE_CHAMBER:
            positions_in_csv = result["positions_in_csv"]
    return {
        "ok": True,
        # `found` is what stages/registry.py counts for "N output file(s)"; this
        # verifier only ever returned `growth_data_files`, so a passing run
        # reported "0 output file(s) present". Both are returned —
        # the original key is what the runner's own tests and callers read.
        "found": found,
        "growth_data_files": found,
        "scopes": scopes,
        "positions_in_csv": positions_in_csv,
        "analysis_dir": str(analysis_dir),
    }


def _verify_scope(config: Mapping[str, Any], analysis_dir: Path, scope: str) -> dict:
    """One scope's table, its positions and its figures — what run() wrote there."""
    # Through the scope layout, with no root fallback — a root table is an
    # EARLIER generation's, and this checks this run's.
    scope_dir = scope_output_dir(analysis_dir, scope)
    main_csv = scope_dir / GROWTH_DATA_NAME
    if not main_csv.is_file():
        rel = str(main_csv.relative_to(analysis_dir))
        return {"ok": False, "expected_outputs": [rel], "missing": [rel]}

    # [INV-11] Don't pass on a stale CSV from a prior run with a different
    # position set: assert the rows fall within the currently-configured scope.
    # (A subset is fine — splits legitimately don't cover every position, so we
    # don't require every configured position to be present.)
    expected_positions = set(_resolve_positions_int(config))
    try:
        import pandas as pd

        df = pd.read_csv(main_csv)
    except Exception as exc:  # noqa: BLE001 - besteffort
        return {"ok": False, "error": f"Could not read {scope}/{main_csv.name}: {exc}"}

    if "position" in df.columns and not df.empty:
        csv_positions = {int(v) for v in df["position"].dropna().unique()}
    else:
        csv_positions = set()

    if not csv_positions:
        return {
            "ok": False,
            "error": f"{scope}/{main_csv.name} has no position rows",
            "analysis_dir": str(analysis_dir),
        }

    if expected_positions:
        out_of_scope = sorted(csv_positions - expected_positions)
        if out_of_scope:
            return {
                "ok": False,
                "error": (
                    f"{scope}/{main_csv.name} contains positions outside the configured "
                    f"scope (likely stale): {out_of_scope}"
                ),
                "analysis_dir": str(analysis_dir),
            }

    def _split_tokens(frame: Any) -> list[str]:
        return sorted(
            {
                (str(v) if isinstance(v, str) and v.strip() else ROOT_SPLIT_TOKEN)
                for v in frame["split_label"].tolist()
            }
        )

    # The agreement figures mirror what run() draws: one per
    # split whose rows carry both rates; the cell-number one in the whole chamber
    # only. run() deletes each before redrawing, so a file present here is this
    # run's; a table predating the columns expects none.
    figures: list[tuple[str, str, list[str]]] = []
    gaps = biomass_weighted_gaps(df)
    if not gaps.empty:
        figures.append(
            (
                BIOMASS_WEIGHTED_AGREEMENT_STEM,
                "reported-vs-biomass-weighted agreement figure missing",
                _split_tokens(gaps),
            )
        )
    if scope == WHOLE_CHAMBER:
        cn = cell_number_gaps(df)
        if not cn.empty:
            figures.append(
                (
                    CELL_NUMBER_AGREEMENT_STEM,
                    "cell-number agreement figure missing",
                    _split_tokens(cn),
                )
            )
    agreement_found: list[str] = []
    for stem, error, tokens in figures:
        missing: list[str] = []
        for token in tokens:
            fig = _agreement_png(scope_dir / PLOTS_DIR_NAME, stem, scope, token)
            rel = str(fig.relative_to(analysis_dir))
            if fig.is_file() and fig.stat().st_size > 0:
                agreement_found.append(rel)
            else:
                missing.append(rel)
        if missing:
            return {
                "ok": False,
                "error": error,
                "missing": missing,
                "analysis_dir": str(analysis_dir),
            }

    # The per-position histogram tables, whole chamber only; run()
    # clears them before writing, so one present is this run's.
    histogram_tables = (
        sorted(
            (scope_dir / PLOTS_DIR_NAME).glob(f"**/{SLIDING_WINDOW_TABLE_STEM}_*.csv")
        )
        if scope == WHOLE_CHAMBER
        else []
    )
    found = [
        str(p.relative_to(analysis_dir))
        for p in [
            main_csv,
            *sorted(scope_dir.glob(GROWTH_DATA_SPLIT_GLOB)),
            *histogram_tables,
        ]
    ] + agreement_found
    return {"ok": True, "found": found, "positions_in_csv": sorted(csv_positions)}
