"""Growth against the partner's share of a disk around each cell, over many radii.

Writes ``Growth_rates_analysis/whole_chamber/radius_analysis/[<split>/]``:

* the correlation of growth with the partner fraction at each radius, for the disk, the
  ring at that radius (annulus) and within frames;
* the interaction range: the ring's peak radius. It describes the arrangement and does
  not confirm `interaction_model`'s ℓ_s;
* growth against the distance to the nearest donor;
* ``distance/manual_<R>um/`` for each of ``distances_microns``: density figures and
  partner-fraction bins.

``partner_effect_<R>um_whole_chamber.csv``, at the root, has growth on partner density,
adjusted for own density and depth. The wiki lists every file.

A channel with too few cells at a position leaves every statistic per level, by name.

A split whose sweep is current is not measured again, and keeps its donor tables.

Builds on ideas of the Image Analysis Applet (A. Vaidyanathan), written for FriendChip
from a behaviour specification; see THIRD_PARTY_NOTICES.
"""
# Every structure here is keyed on the RESOLVED pair (`channel_pair(config)`,
# `_helpers/scope.py`), never on literal channel names.
# `pair[0]`/`pair[1]` are `growth_channels`' order and nothing else, and
# `chan_a_*`/`chan_b_*` name that position, not a fluorophore. ROLES come from the sheet
# (`channel_roles`): which strain is the donor is a fact about the experiment. On one
# strain channel the stage skips at rc=0 with a stated reason. The sparse gate was
# measured on a co-culture experiment, 2026-08-27.

from __future__ import annotations

import contextlib
import gc
import json
import logging
import math
import shutil
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, fields
from functools import partial
from pathlib import Path
from typing import Any, cast

import matplotlib

from friendchip.runners._helpers import position_name

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib import colors as mcolors
from matplotlib.lines import Line2D

from friendchip.config.store import (
    DEFAULT_MIN_PEAK_CORRELATION,
    DEFAULT_PIXEL_SIZE_UM,
    legacy_min_peak_correlation,
)
from friendchip.io.scopes import WHOLE_CHAMBER, scope_file_suffix, scope_output_dir

# The bundle-name rule and its collision wording are shared with `friendchip
# status` and the webapp's save, so they live in the numpy-free scope module.
from friendchip.io.scopes import radius_bundle_collision_note as _name_collision_note
from friendchip.io.scopes import radius_bundle_collisions as _manual_name_collisions
from friendchip.io.scopes import radius_bundle_name as _manual_condition_name
from friendchip.io.splits import (
    LINEAGE_MANIFEST_NAME,
    VERIFICATIONS_DIR_NAME,
    analysis_split_run_order,
    apply_suffix_to_path,
    build_split_suffix,
    describe_split_token,
    in_declared_order,
    normalize_selected_splits,
    sanitize_split_label,
    selected_split_dirs,
    split_file_suffix,
    split_log_phrase,
    split_output_dir,
    split_title_part,
    stale_split_note,
    stale_split_output_dirs,
)
from friendchip.runners._helpers import (
    _VIF_UNRELIABLE,
    ANALYSIS_DIR_NAME,
    AXIS_FACTOR_COLUMN,
    CHANNEL_SPLIT_EXCLUDES,
    DENSITY_DEFINITION,
    DISTANCE_DIR,
    JOB_MANIFEST_NAME,
    PERIMETER_DEFINITION,
    PLOT_DPI,
    POOLED_AXIS,
    PROXIMITY_CSV_NAME,
    RADIUS_ANALYSIS_DIR,
    DiskSampler,
    FrameDiskSampler,
    FrameIndex,
    GroupAxis,
    GroupingUnavailable,
    ProgressCallback,
    ReplicateGate,
    ResumeDecision,
    SparseChannelPairs,
    SplitLineage,
    _apply_plot_style,
    _ci95_across_positions,
    _clear_stale_outputs,
    _depth_um,
    _discover_tracking_positions,
    _emit,
    _get_channel_metadata,
    _level_sort_key,
    _parse_position_index,
    _resolve_distances_microns,
    _resolve_pixel_size_um,
    _resolve_positions_int,
    _resolve_split_ranges,
    _resolve_tracking_root,
    _save_figure_atomic,
    _section,
    active_exclusions,
    axis_label,
    axis_slug,
    build_group_map,
    chamber_anchors_record,
    chamber_bounds,
    chamber_labels,
    chamber_window,
    channel_color_map,
    channel_pair,
    channel_style,
    coverage_message,
    default_replicate_gate,
    display_position_list,
    display_position_names,
    display_position_number,
    distance_token,
    dose_splits,
    experiment_cell_group,
    experiment_fluor_channels,
    factor_token,
    fingerprint_params,
    fit_category_ticks,
    force_recompute,
    frame_index_inputs,
    group_axis,
    group_map_or_pooled,
    growth_channels,
    job_is_complete,
    job_manifest_path,
    label_stack_ids,
    left_out_items,
    level_colours,
    level_coverage,
    level_key,
    level_label,
    level_text,
    load_frame_index,
    log_declared_exclusions,
    log_resume_decision,
    manifest_contradicts_disk,
    measure_back_walls,
    member_cell_identity,
    mixed_channels,
    name_axis_columns,
    neighbourhood_counts,
    note_coupling,
    note_sparse,
    own_fraction_column,
    partner_effect_adjusted,
    partner_fraction_column,
    perimeter_profile,
    read_job_manifest,
    replicate_gate,
    replicate_gate_record,
    report_coupled,
    resolve_expt_config,
    run_jobs_parallel,
    save_csv_atomic,
    save_json_atomic,
    set_active_axis,
    skipped_cell_props_refusal,
    sort_for_output,
    sparse_channel_pairs,
    split_lineage,
    split_rate_tables,
    split_view_params,
    stale_cut_refusal,
    stream_csv_atomic,
    style_or_blank,
    without_sparse_pairs,
    wrap_level,
    write_job_manifest,
)
from friendchip.stages.base import ResumePreview, StageResult

logger = logging.getLogger("friendchip.growth_radius_analysis")

# Per-position RAM budget (probe→size→cap), estimated from real inputs rather than a
# flat 2 GiB, which was ~2x low on a long split and swapped a shared box. Calibration:
# 197 MiB of lineage CSV -> 3.9-4.4 GB RSS, so ~20x the CSV bytes on top of a fixed
# interpreter + libs floor; 24x carries headroom.
_RAM_BASE_BYTES = 512 * 2**20  # interpreter + libs, measured floor
_RAM_BYTES_PER_CSV_BYTE = 24
# Same calibration expressed per ROW, for the exact path: 979,207 rows against
# ~3.9 GB of data-dependent RSS is ~4.0 KiB/row; 5 KiB carries the same headroom
# as the 24x above (197 MiB / 979,207 rows = 211 B/row, x24 = 5.1 KiB).
_RAM_BYTES_PER_ROW = 5000
_RAM_FALLBACK_PER_JOB_BYTES = 2048 * 2**20  # unstatable inputs: the old constant


#: Does a re-run of this stage SKIP work that is already complete? Read by
#: ``friendchip plan``. Declared, not inferred by symbol grep — that mis-classified
#: ``tracking``'s local ``_split_is_complete``. Kept honest by a
#: rule in the maintainers' test suite.
RESUMES_WORK = True

#: The record of everything a split holds beside its sweep: the radius profiles,
#: the range and nearest-donor tables, the distance bundles and the index, for a
#: split a re-run may keep. Its own file: the sweep's record and the
#: per-level views' decide whether the sweep, the slow part, is measured again, and widening either would
#: measure every analysed experiment again. Without it the split is redrawn from
#: its sweep, never measured.
SPLIT_OUTPUTS_RECORD = "_split_outputs_job.json"

#: Its key for the files in each ``distance/<condition>/`` folder.
_BUNDLES = "bundles"

#: What those outputs MEAN. A split whose record still matches is kept as it stands,
#: so bump this with any change to what one of them holds or shows: without it the
#: change reaches an analysed experiment only under ``--force``.
_OUTPUT_DEFINITION = "per-split-resume-v1"

#: How many redo reasons ``preview_resume`` returns — a summary line, not a log.
_PREVIEW_REASON_SAMPLE = 3


def _rows_from_lineage_manifest(csv_path: Path) -> int:
    """Row count lineage recorded beside the table, or 0 if it did not.

    Absent from every manifest written before 2026-08-06, so the caller must have
    a fallback — this returns 0 rather than raising or guessing.
    """
    manifest = csv_path.parent / LINEAGE_MANIFEST_NAME
    try:
        data = json.loads(manifest.read_text())
    except (OSError, json.JSONDecodeError):
        return 0
    try:
        return max(0, int(data.get("n_rows", 0) or 0))
    except (TypeError, ValueError):
        return 0


def _clear_spill_dir(spill_dir: Path) -> None:
    """Remove the per-position measurement parts once the raw CSV supersedes them.

    Best-effort: the parts are a transient detail of how the split was assembled,
    so failing to delete them must never fail the split that just succeeded.
    """
    try:
        for part in spill_dir.glob("pos*.parquet"):
            part.unlink(missing_ok=True)
        spill_dir.rmdir()
    except OSError as exc:
        logger.debug("Could not clear measurement spill dir %s: %s", spill_dir, exc)


def _clear_radius_parts_dir(parts_dir: Path) -> None:
    """Remove the per-RADIUS projections once every condition has read them.

    A different directory and a different pattern from ``_clear_spill_dir``,
    which only ever knew about ``pos*.parquet`` under ``.measure_parts_*`` — so
    these were written on every run and never removed. Two costs,
    both silent: the projections of a multi-gigabyte ``raw.csv`` stay on disk
    after nothing can use them, and a later change to ``distances_microns`` (or
    an ``auto`` radius that moves) leaves the OLD radii sitting beside the new
    files forever, since nothing resumes from or reuses them.

    Scoped to this run's own directory and its own ``r<R>.parquet`` files, never
    a recursive delete: ``base_dir`` and the ``distance/`` directories beside it
    are real outputs. Best-effort, and it runs only after the split has
    succeeded — a failed split keeps its parts, which is the one case where they
    are evidence worth having.
    """
    try:
        for part in parts_dir.glob("r*.parquet"):
            part.unlink(missing_ok=True)
        parts_dir.rmdir()
    except OSError as exc:
        logger.debug("Could not clear radius parts dir %s: %s", parts_dir, exc)


def _stream_spilled_to_csv(
    spill_paths: list[Path],
    raw_path: Path,
    level_map: dict[str, Any],
    pixel_size_um: float,
) -> pd.DataFrame:
    """Write the raw measurement CSV a position at a time; return the correlations.

    The combined table is never held in memory, because its row count grows with the
    frames and a long split does not fit in RAM. The per-part pass gives
    EXACTLY the whole table's result, and it depends on two properties:

    * Each part holds one position and ``_OUTPUT_SORT_PRIORITY`` leads with position.
      Applying ``sort_for_output`` per part and writing the parts in position order
      therefore equals one global sort.
    * ``_correlation_profile`` groups by ``(position, channel, circle_radius)``, so a
      per-position summary is the same summary. Only those small rows are accumulated
      here.

    ``_annotate_radius_table`` is row-wise, so it runs per part too. Returns an empty
    frame when no part holds a row.
    """
    corr_parts: list[pd.DataFrame] = []
    with stream_csv_atomic(raw_path) as tmp_path:
        header_written = _append_parts(
            spill_paths, tmp_path, corr_parts, level_map, pixel_size_um
        )
    if not header_written:
        return pd.DataFrame()
    return pd.concat(corr_parts, ignore_index=True) if corr_parts else pd.DataFrame()


def _append_parts(
    spill_paths: list[Path],
    out_path: Path,
    corr_parts: list[pd.DataFrame],
    level_map: dict[str, Any],
    pixel_size_um: float,
) -> bool:
    """Append every part to ``out_path`` (the stream's temp); True if any was written."""
    header_written = False
    # Position order, so the file is globally sorted by the leading key. Parts are
    # zero-padded (pos001…), so a plain sort is positional.
    for part_path in sorted(spill_paths):
        part = pd.read_parquet(part_path)
        if part.empty:
            del part
            continue
        corr = _correlation_profile(part, pixel_size_um)
        if not corr.empty:
            corr_parts.append(corr)
        part = _annotate_radius_table(part, level_map, pixel_size_um)
        # The SAME sort every write site uses, applied per part. _OUTPUT_SORT_PRIORITY
        # leads with position and each part holds exactly one, so sorting parts
        # individually and writing them in position order reproduces the global
        # ordering byte-for-byte. Using ad-hoc keys here instead silently reordered
        # the file (content identical, every row moved) — caught by diffing the two
        # paths on real data rather than by any test.
        part = sort_for_output(part)
        # The multi-GB table (16.5 GB on the 2025-05-29 experiment) is streamed out one
        # position at a time so the driver never holds it, into ONE temp that
        # `stream_csv_atomic` renames once after the last part: same
        # peak disk, and a kill leaves the previous raw.csv, never a truncated one.
        part.to_csv(  # atomic-exempt: appends to stream_csv_atomic's temp
            out_path,
            mode="w" if not header_written else "a",
            header=not header_written,
            index=False,
        )
        header_written = True
        del part, corr
    return header_written


def _estimate_ram_per_job(
    resources_by_pos: Mapping[int, dict[str, _ChannelResources]],
) -> int:
    """Per-worker RAM budget derived from the largest position's real inputs.

    Prefers the row count lineage measured (``lineage_manifest.json``) over a
    file-size proxy: this stage is cell-bound, so rows are what its memory
    actually tracks, and the manifest is exact where CSV bytes are an inference.
    Falls back per position, because a re-run experiment and a legacy one can sit
    side by side in the same tree.

    The *largest* position, not the mean: admission has to hold for the worst
    worker running concurrently, and positions within a split vary several-fold.
    Falls back to the historical constant when nothing can be measured at all, so
    a missing file degrades to the old behaviour rather than admitting infinitely.
    """
    largest = 0
    for channels in resources_by_pos.values():
        total = 0
        for res in channels.values():
            rows = _rows_from_lineage_manifest(res.csv_path)
            if rows:
                total += rows * _RAM_BYTES_PER_ROW
                continue
            try:
                total += res.csv_path.stat().st_size * _RAM_BYTES_PER_CSV_BYTE
            except OSError:
                continue
        largest = max(largest, total)
    if largest <= 0:
        return _RAM_FALLBACK_PER_JOB_BYTES
    return _RAM_BASE_BYTES + largest


_DEFAULT_PIXEL_TO_MICRON = DEFAULT_PIXEL_SIZE_UM
MARKER_STYLE_CYCLE = ["o", "s", "D", "^", "v", "P", "X", "+", "x"]
#: The sweep in MICRONS (`radius_range_um` / `radius_step_um`).
DEFAULT_RADIUS_RANGE_UM = (1.3, 26.0)
DEFAULT_RADIUS_STEP_UM = 2.6
DEFAULT_DENSITY_TOLERANCE = 1.0
DEFAULT_OUTPUT_PREFIX = "partner_fraction_radius"
#: Every Nth frame the centroid (point-pattern) analytics sample: a constant since
#: `growth_radius_analysis.mixing_frame_stride` was retired with the mixing index,
#: whose default it is, so a sweep measured under that default is reused.
NEIGHBOURHOOD_FRAME_STRIDE = 15
# DEFAULT_MIN_PEAK_CORRELATION (the 0.05 noise floor) is the store's: the
# peak annulus correlation a group must EXCEED for its peak radius to be a measurement.
#: Positions that must contribute at a radius for its mean annulus correlation to be
#: the peak: one position is one chamber, not a replicate.
MIN_PEAK_POSITIONS = 2

# --- The interaction range, after Dal Co et al. (2020) ---------
# Their estimator, and now the one this stage REPORTS as the interaction range:
# growth against the partner's share of the biomass WITHIN a distance of the
# cell's own outline, one point per cell. The ring profile above answers a
# different question and keeps its own columns (on seven
# acquisitions the ring peaks at 0.57 of this one, in 19 of 19 dosed groups).
#: The distance ladder, in µm: fine, because the profile's top is flat and the
#: 2.6 µm sweep rounds the peak by ~1.6 µm. Dal Co stepped 0.41 µm.
PERIMETER_STEP_UM = 0.52
PERIMETER_MAX_UM = 26.0
#: Every Nth frame of the split enters this profile. Each cell is still one
#: point: its frames are averaged first, as the authors' per-cell data is.
#: Measured: against every frame the peak moves ≤ 2 µm and the
#: profile by ≤ 0.03, while the cost falls fivefold.
PERIMETER_FRAME_STRIDE = 5
#: Cells a (position, channel, level) needs before its profile is measured.
PERIMETER_MIN_CELLS = 20
#: The key the per-position profiles travel under, with the A2 base extras.
PERIMETER_EXTRAS_KEY = "perimeter_profile"
#: The range table's columns for this estimator, beside the ring's.
INTERACTION_RANGE_COLUMN = "interaction_range_microns"
TEST_MAX_RADII = 5

INTERACTION_INDEX_STEM = "interaction_index"

# Phase A neighbourhood analytics (A2 nearest-donor). Centroid/point-pattern
# based and best-effort,
# computed over every `NEIGHBOURHOOD_FRAME_STRIDE`-th frame so cost stays bounded.
# Internal constants (not config knobs).
#: FIXED physical-distance bins for the A2 growth-vs-nearest-donor curve. Fixed,
#: not quantile: the edges used to be each POSITION's own octiles, so every
#: position put its bin centres somewhere else and `_plot_nearest_donor`, which
#: averages rows that share a centre, was usually connecting single-position
#: means (n=1, no CI) and occasionally averaging two unrelated intervals whose
#: midpoints happened to coincide. Same reasoning as PARTNER_FRACTION_BIN_EDGES.
#: The grid spans the swept radius range, which is the physical scale this whole
#: analysis probes; distances beyond it get one open `[max, ∞)` bin, counted but
#: with no defined centre, so they are neither dropped nor drawn at a made-up x.
_A2_DISTANCE_BINS = 8  # fixed bins for the growth-vs-donor-distance curve


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


@dataclass
class _RadiusSettings:
    source_directory: Path
    positions: list[int]
    expt_config: str
    radius_range: tuple[float, float]
    radius_step: float
    start_frame: int | None
    end_frame: int | None
    output_prefix: str
    density_radius_tolerance: float
    min_peak_correlation: float
    distances_microns: list[float]
    selected_splits: list[str] | None
    pixel_size_um: float
    #: The replicate gate (sparse threshold + declared exclusions).
    #: Not in the sweep's reuse fingerprint (`_measurement_params`): the CSVs
    #: keep every position; the per-level views carry it in their own records.
    gate: ReplicateGate = field(default_factory=default_replicate_gate)

    def radii(self) -> list[float]:
        return _radius_ladder_px(
            self.radius_range[0], self.radius_range[1], self.radius_step
        )

    @property
    def step_um(self) -> float:
        return self.radius_step * self.pixel_size_um


def _build_settings(
    config: Mapping[str, Any], *, quiet: bool = False
) -> _RadiusSettings:
    # ``quiet`` is the verifier's and the preview's: the run prints the gate's notes on the
    # declared exclusions, so the check does not repeat them.
    from friendchip.config.adapters import source_directory as get_source_dir

    src = Path(get_source_dir(config)).expanduser().resolve()
    section = _section(config, "growth_radius_analysis")
    positions = _resolve_positions_int(config)

    # The sweep is configured in µm and run in px (the masks' unit). A config
    # still naming it in px (pre-schema-6 `radius_range` / `radius_step`) is
    # converted by `config.store.load_stage_config`, not here.
    pixel_um = _resolve_pixel_size_um(config, default=_DEFAULT_PIXEL_TO_MICRON)
    if section.get("radius_range_um") is not None:
        rrange = [float(v) / pixel_um for v in section["radius_range_um"]]
    else:
        rrange = [v / pixel_um for v in DEFAULT_RADIUS_RANGE_UM]
    if not isinstance(rrange, (list, tuple)) or len(rrange) != 2:
        rrange = [v / pixel_um for v in DEFAULT_RADIUS_RANGE_UM]
    r_min, r_max = round(float(rrange[0]), 6), round(float(rrange[1]), 6)
    if section.get("radius_step_um") is not None:
        r_step = float(section["radius_step_um"]) / pixel_um
    else:
        r_step = DEFAULT_RADIUS_STEP_UM / pixel_um
    if r_min > r_max:
        r_min, r_max = r_max, r_min

    # No per-stage frame window: the split is the window, and
    # `_resolve_frame_window` takes the channels' overlap within it. The fields
    # stay, unset, because they are in the sweep's reuse fingerprint: dropping
    # them would make every experiment's sweep read stale and recompute.
    start_frame: int | None = None
    end_frame: int | None = None

    selected_splits_raw = normalize_selected_splits(
        section.get("selected_splits"),
        key="growth_radius_analysis.selected_splits",
    )

    return _RadiusSettings(
        source_directory=src,
        positions=positions,
        # The style itself, never ``str()`` of it: that drops the sheet's identity
        # table and every figure falls to the generic GFP/mCherry one.
        # `""`, never None, when nothing resolves: the field is recorded, and a
        # falsy style keeps its figure colours.
        expt_config=style_or_blank(
            resolve_expt_config(config, src, "growth_radius_analysis")
        ),
        radius_range=(r_min, r_max),
        radius_step=max(round(r_step, 6), 0.1),
        start_frame=start_frame,
        end_frame=end_frame,
        output_prefix=str(section.get("output_prefix", DEFAULT_OUTPUT_PREFIX)),
        density_radius_tolerance=float(
            section.get("density_radius_tolerance", DEFAULT_DENSITY_TOLERANCE)
        ),
        # `is None`, not `or`: 0.0 ("must be positive") is a meaningful value. An
        # unmigrated config's back-filled 0.0 means the schema-11 floor.
        min_peak_correlation=float(
            legacy_min_peak_correlation(config)
            or (
                section["min_peak_correlation"]
                if section.get("min_peak_correlation") is not None
                else DEFAULT_MIN_PEAK_CORRELATION
            )
        ),
        distances_microns=_resolve_distances_microns(section),
        selected_splits=selected_splits_raw or None,
        pixel_size_um=_resolve_pixel_size_um(config, default=_DEFAULT_PIXEL_TO_MICRON),
        # Raises on an unreadable declaration: every caller reports it.
        gate=replicate_gate(config, quiet=quiet),
    )


# ---------------------------------------------------------------------------
# Path helpers
# ---------------------------------------------------------------------------


@dataclass
class _ChannelResources:
    csv_path: Path
    h5_path: Path
    split_label: str | None = None


@dataclass
class _PositionEntry:
    number: int
    path: Path

    @property
    def label(self) -> str:
        return position_name(self.number)


def _measurement_inputs(
    valid_positions: list[_PositionEntry],
    resources_by_pos: Mapping[int, dict[str, _ChannelResources]],
) -> list[Path]:
    """The lineage files the reused CSVs were measured from.

    Re-running lineage rewrites these, which is exactly the staleness the old
    ``raw_path.exists()`` test could not see.

    The h5 goes through ``frame_index_inputs`` rather than being listed alone:
    the worker resolves each observation's absolute frame with
    ``load_frame_index``, which falls back to ``lineage_manifest.json`` when the
    h5 carries no ``frames`` dataset. A sidecar-only backfill therefore changes
    WHICH mask plane a row belongs to while every recorded byte stays put.
    """
    paths: list[Path] = []
    for entry in valid_positions:
        for res in resources_by_pos.get(entry.number, {}).values():
            paths.append(res.csv_path)
            paths.extend(frame_index_inputs(res.h5_path))
    return paths


def _measurement_radii(settings: _RadiusSettings, *, test: bool = False) -> list[float]:
    """The radius ladder the sweep actually measures, in PIXELS.

    The configured grid, then — after any test-mode truncation, which is the
    order ``run()`` applies — unioned with every MANUAL condition radius, because
    a manual radius is measured exactly rather than snapped (an auto radius is
    not known until after the sweep, so it snaps within a step-wide tolerance).

    ONE door, because ``run()`` sweeps this and ``_measurement_params``
    fingerprints it. While only ``run()`` knew about the augmentation, adding a
    ``distances_microns`` entry left the fingerprint untouched and the cached
    sweep — which had never measured that radius — was reused: on the default
    grid, asking for 5 µm got the cached 3.9 µm, which the step-wide tolerance
    accepts, and the bundle was labelled ``manual_5um`` anyway.
    """
    radii = settings.radii()
    if test and len(radii) > TEST_MAX_RADII:
        radii = radii[:TEST_MAX_RADII]
    manual_um = _manual_condition_radii(settings.distances_microns)
    if settings.pixel_size_um > 0 and manual_um:
        radii = sorted(
            set(radii)
            | {
                round(float(r_um) / settings.pixel_size_um, 6)
                for r_um in manual_um
                if r_um > 0
            }
        )
    return radii


def _measurement_params(
    settings: _RadiusSettings,
    valid_positions: list[_PositionEntry],
    config: Mapping[str, Any],
    *,
    test: bool = False,
) -> dict[str, Any]:
    """Only the settings that change the measurement itself.

    Plot styling and the peak gate are deliberately absent: those outputs are
    recomputed on every run, so making them invalidate the expensive per-position
    measurement would defeat the reuse. The grouping map is absent too, but a
    moved level is not reused: `_sweep_reuse_decision` reads it from the tables
    themselves, so an unchanged map never pays. The manual condition
    radii are NOT in that category and used to be treated as if they were — they are measured
    *inside* the sweep, so `radii` is the augmented ladder (`_measurement_radii`),
    not the bare grid.
    """
    params: dict[str, Any] = {
        "radii": _measurement_radii(settings, test=test),
        "start_frame": settings.start_frame,
        "end_frame": settings.end_frame,
        "pixel_size_um": settings.pixel_size_um,
        # The key keeps its name, so a sweep measured before the stride became a
        # constant is reused (its default was this value).
        "mixing_frame_stride": NEIGHBOURHOOD_FRAME_STRIDE,
        "positions": sorted(pe.number for pe in valid_positions),
        # A cached sweep measured under another density rule (the focal cell
        # counted in `self_fraction` before the shared density helper) is not
        # this one.
        "density_definition": DENSITY_DEFINITION,
        # The reported interaction range is measured in the same pass,
        # so a sweep cached before it, or under another ladder, is not this one.
        "perimeter_definition": PERIMETER_DEFINITION,
        "perimeter_profile": [
            PERIMETER_STEP_UM,
            PERIMETER_MAX_UM,
            PERIMETER_FRAME_STRIDE,
            PERIMETER_MIN_CELLS,
        ],
        # The frames a position is read at: every frame EITHER channel holds
        # (a frame without a partner is a partner share of 0), not
        # only the frames both hold. A sweep cached under the old set is stale.
        "frame_set": "union",
        # The retired mark-correlation table's definition,
        # kept as it was so a sweep measured before its retirement is reused.
        "mark_correlation_g": "mean_mark_at_least_1_sd_above_zero",
    }
    # The disks leave out a crop's margin past the chamber's walls:
    # named only for a chamber where it clips, so a sweep measured before the
    # walls were read is reused while none does.
    windows = _chamber_windows(config, valid_positions)
    if windows:
        params["chamber_windows"] = {
            position_name(n): list(w) for n, w in sorted(windows.items())
        }
    return params


def _chamber_windows(
    config: Mapping[str, Any], valid_positions: Sequence[_PositionEntry]
) -> dict[int, tuple[int, int, int, int]]:
    """Each position's chamber window (`chamber_window`) where it clips."""
    out: dict[int, tuple[int, int, int, int]] = {}
    for pe in valid_positions:
        window = chamber_window(config, position_name(pe.number))
        if window.clips():
            out[pe.number] = tuple(window)  # type: ignore[assignment]
    return out


@dataclass(frozen=True)
class _SplitScope:
    """One split's position set, channel resources and split suffix.

    Extracted from ``run()`` so ``preview_resume`` can ask the same question
    ``run()`` asks, from the same inputs ([INV-11]). Everything the resume
    decision hashes — the positions that actually have data for this split, their
    channel resources, and the suffix their outputs carry — is derived here once.

    ``skipped_labels`` are positions with no lineage resources for this split.
    That is a data absence, not a failure, and the caller counts it its own way;
    returning it rather than logging-and-forgetting is what lets both callers
    agree on the scope without one of them re-deriving it.
    """

    valid_positions: list[_PositionEntry]
    resources_by_pos: dict[int, dict[str, _ChannelResources]]
    descriptor_by_pos: dict[int, str | None]
    run_suffix: str
    skipped_labels: set[str]


def _resolve_split_scope(
    positions: Sequence[_PositionEntry],
    split_filter: list[str] | None,
    *,
    split_text: str,
    pair: tuple[str, str],
    split_token: str | None = None,
    quiet: bool = False,
) -> _SplitScope:
    # ``quiet`` is the verifier's: the run named the positions it skipped.
    resources_by_pos: dict[int, dict[str, _ChannelResources]] = {}
    descriptor_by_pos: dict[int, str | None] = {}
    split_descriptors: list[str] = []
    valid_positions: list[_PositionEntry] = []
    skipped: set[str] = set()

    for pos_entry in positions:
        try:
            resources = _build_channel_resources(
                pos_entry,
                split_token=split_filter[0] if split_filter else "",
                pair=pair,
            )
        except FileNotFoundError as exc:
            # No lineage resources for this position/split → no data, a skip
            # (not a failure), analogous to GA1's resolve_midap_like_dir None.
            logger.log(
                logging.DEBUG if quiet else logging.WARNING,
                "Skipping %s for %s: %s",
                pos_entry.label,
                split_text,
                exc,
            )
            skipped.add(str(pos_entry.label))
            continue
        resources_by_pos[pos_entry.number] = resources
        _, descriptor = build_split_suffix(
            {name: resources[name].split_label for name in pair}
        )
        descriptor_by_pos[pos_entry.number] = descriptor
        if descriptor:
            split_descriptors.append(descriptor)
        valid_positions.append(pos_entry)

    return _SplitScope(
        valid_positions=valid_positions,
        resources_by_pos=resources_by_pos,
        descriptor_by_pos=descriptor_by_pos,
        # The analysis defines distance over every cell: whole chamber only, so
        # every name carries `_whole_chamber` before the split.
        # From the split TOKEN, as the directory is.
        run_suffix=_SCOPE_SUFFIX + split_file_suffix(split_token),
        skipped_labels=skipped,
    )


#: See `_resolve_split_scope`: the token every radius output carries.
_SCOPE_SUFFIX = scope_file_suffix(WHOLE_CHAMBER)


def _scope_root(analysis_dir: Path) -> Path:
    """``<analysis_dir>/whole_chamber/`` — the radius tree's parent.

    ``analysis_dir`` is ``Growth_rates_analysis/`` or its ``Verifications/``."""
    return scope_output_dir(analysis_dir, WHOLE_CHAMBER)


@dataclass(frozen=True)
class _SweepReuse:
    """One split's reuse verdict, asked by run() and ``preview_resume`` alike ([INV-11]).

    The questions in order, each asked only when the one before it passed: the
    measurement record ([INV-21]), both CSVs on disk, the per-level views record, and whether any position's grouping level moved since the
    sweep was measured. A moved level re-measures the split, so the
    sweep CSVs, the neighbourhood tables and every per-level figure are rewritten
    under one map; the cost falls only on an experiment whose map changed.
    """

    measurement: ResumeDecision
    csvs_present: bool
    views: ResumeDecision | None = None
    moved: tuple[str, ...] = ()

    @property
    def reusable(self) -> bool:
        return (
            self.measurement.complete
            and self.csvs_present
            and self.views is not None
            and self.views.complete
            and not self.moved
        )

    @property
    def reason(self) -> str:
        """Why not, in the words the run log and ``plan`` both use ('' if reusable)."""
        if not self.measurement.complete:
            return self.measurement.reason
        if not self.csvs_present:
            return "the reused CSVs are not both present"
        if self.views is not None and not self.views.complete:
            return self.views.reason
        if self.moved:
            return _moved_levels_reason(self.moved)
        return ""


def _sweep_reuse_decision(
    base_dir: Path,
    raw_path: Path,
    corr_path: Path,
    *,
    inputs: Sequence[Path],
    params: Mapping[str, Any],
    config: Mapping[str, Any],
    level_map: dict[str, Any],
    force: bool,
    quiet: bool = False,
) -> _SweepReuse:
    """May this split's sweep be reused? See `_SweepReuse` for the questions.
    ``quiet`` is the preview's: the run prints the gate's notes."""
    measurement = job_is_complete(
        base_dir,
        inputs=inputs,
        params=dict(params),
        check_inputs=True,
        owns_dir=False,
        force=force,
    )
    csvs_present = raw_path.exists() and corr_path.exists()
    if not (measurement.complete and csvs_present):
        return _SweepReuse(measurement, csvs_present)
    views = job_is_complete(
        base_dir,
        params=_level_views_params(config, quiet=quiet),
        owns_dir=False,
        name=LEVEL_VIEWS_RECORD,
        require_params=True,
        force=force,
    )
    if not views.complete:
        return _SweepReuse(measurement, csvs_present, views)
    moved = tuple(_levels_moved_since_measured(corr_path, level_map))
    return _SweepReuse(measurement, csvs_present, views, moved)


def _split_outputs_params(
    config: Mapping[str, Any],
    settings: _RadiusSettings,
    valid_positions: Sequence[_PositionEntry],
    split_token: str,
    *,
    level_map: dict[str, Any],
    sparse: SparseChannelPairs,
) -> dict[str, Any]:
    """What a split's outputs are drawn from beside its sweep's two tables: every
    setting `_measurement_params` leaves out because it moves no measurement, and
    what the split's levels, colours and gate RESOLVE to. One builder for run and
    verify ([INV-11])."""
    pair = channel_pair(config)
    entries = [(pe.number, pe.path) for pe in valid_positions]
    meta = _get_channel_metadata(settings.expt_config)
    return {
        "output_definition": _OUTPUT_DEFINITION,
        "output_prefix": settings.output_prefix,
        "density_radius_tolerance": settings.density_radius_tolerance,
        "radius_step_um": settings.step_um,
        "min_peak_correlation": settings.min_peak_correlation,
        "distances_microns": list(settings.distances_microns),
        "pixel_size_um": settings.pixel_size_um,
        "channel_meta": {ch: meta.get(ch) for ch in pair},
        **replicate_gate_record(settings.gate),
        **split_view_params(
            config,
            entries=entries,
            channels=pair,
            handles=split_rate_tables(entries, pair, split_token),
            sparse=sparse,
            gate=settings.gate,
            axis=group_axis(settings.source_directory, dict(config)),
            levels={
                number: _level_at_position_or_none(number, level_map)
                for number, _ in entries
            },
            # Every view here is per channel, never per cell type.
            identity=None,
            palette=channel_color_map(settings.expt_config),
        ),
    }


def _split_outputs_decision(
    base_dir: Path,
    sweep_tables: Sequence[Path],
    params: Mapping[str, Any],
    *,
    force: bool,
) -> ResumeDecision:
    """Is everything a split holds beside its sweep what a run would write now?

    Asked only of a split whose sweep is reusable (`_sweep_reuse_decision`). The
    sweep's two tables are its inputs, by name, size and time. Verify asks the same
    ([INV-11]).
    """
    decision = job_is_complete(
        base_dir,
        inputs=sweep_tables,
        params=params,
        check_inputs=True,
        owns_dir=False,
        name=SPLIT_OUTPUTS_RECORD,
        require_params=True,
        force=force,
    )
    if not decision.complete:
        return decision
    if not fingerprint_params(params):
        # Their empty fingerprint compares with nothing, so every later change
        # would pass unseen.
        return ResumeDecision(False, "settings could not be fingerprinted")
    # The record lists names, so a bundle's files are held apart, by their folder.
    bundles = (read_job_manifest(base_dir, SPLIT_OUTPUTS_RECORD) or {}).get(_BUNDLES)
    if not isinstance(bundles, Mapping):
        return ResumeDecision(False, "record names no distance bundles")
    gone = [
        f"{name}/{file}"
        for name, files in bundles.items()
        for file in files
        if not (base_dir / DISTANCE_DIR / name / file).is_file()
    ]
    if gone:
        return ResumeDecision(
            False, f"{len(gone)} recorded output(s) missing (e.g. {gone[0]})"
        )
    return decision


def _clear_other_prefix_tables(
    base_dir: Path,
    prefix: str,
    run_suffix: str,
    *,
    raw_path: Path,
    corr_path: Path,
    range_path: Path,
    perimeter_path: Path,
) -> None:
    """Remove a split's tables under another ``output_prefix``, on a kept split too:
    a reader globs them under any prefix, and one could be read first."""
    # A range table under another `output_prefix` (or an older unsuffixed
    # spelling) is a superseded one that interaction_model's glob could still
    # read first: removed after the resume decision. This run's own table is
    # written or dropped by the caller (user, 2026-12-10).
    _clear_stale_outputs(
        base_dir,
        _RANGE_TABLE_GLOBS,
        keep=lambda path: path in (range_path, perimeter_path),
    )
    # The sweep's raw and correlations tables under another prefix go the
    # same way (the warehouse globs them under any prefix), in this split's
    # spelling or in none; this prefix's own, in any spelling, are never
    # touched (user, 2026-12-11).
    if raw_path.is_file() and corr_path.is_file():
        _clear_stale_outputs(
            base_dir,
            _SWEEP_TABLE_GLOBS,
            keep=partial(
                _not_an_old_prefix_sweep_table,
                prefix=prefix,
                run_suffix=run_suffix,
            ),
        )


def _files_in(folder: Path) -> list[Path]:
    """The outputs in one folder: its files but the records and hidden ones."""
    records = {JOB_MANIFEST_NAME, LEVEL_VIEWS_RECORD, SPLIT_OUTPUTS_RECORD}
    return sorted(
        f
        for f in folder.iterdir()
        if f.is_file() and f.name not in records and not f.name.startswith(".")
    )


def _split_order(
    config: Mapping[str, Any],
    tracking_root: Path,
    *,
    selected_splits: Sequence[str] | None,
    positions: Sequence[int] | None,
) -> tuple[list[str], list[str]]:
    """The splits swept, and the stale tracking folders left alone.

    One door for the sweep, its preview and ``partner_effect``. A
    ``selected_splits`` selection is taken as it stands. Without one, the splits
    come from the tracking tree, and while ``splits.split_ranges`` declares
    splits a folder of an undeclared split (a renamed one) and the channel root
    (the unsplit run from before splits were added) are named as stale, not
    analysed. Raises ``ValueError`` on a split declaration two folders
    would share.
    """
    return analysis_split_run_order(
        tracking_root,
        declared=[name for name, _s, _e in _resolve_split_ranges(config)],
        selected_splits=list(selected_splits) if selected_splits else None,
        positions=list(positions) if positions else None,
        # The strain channels this experiment has, not the literal pair.
        channels=growth_channels(config),
        excludes=CHANNEL_SPLIT_EXCLUDES,
    )


def preview_resume(config: Mapping[str, Any], *, test: bool = False) -> ResumePreview:
    """How many splits a re-run would REUSE, and how many it would recompute.

    Read by ``friendchip plan``. The unit here is the SPLIT,
    not the position: this stage's only reused outputs are the per-split raw and
    correlations CSVs, and the measurement that produces them is all-or-nothing
    across the split's positions. Counting positions would imply a granularity
    the resume does not have.

    Scope comes from ``_resolve_split_scope`` — shared with ``run()`` — and the
    verdict from the same ``job_is_complete`` with the same ``owns_dir=False``,
    the same ``_measurement_inputs``/``_measurement_params``, through the one
    ``_sweep_reuse_decision`` ``run()`` asks (both CSVs there, the per-level views
    record, no moved grouping level).

    Test mode and ``--force`` both make the answer "recompute everything" by
    construction, and are reported as a note rather than as a redo count: neither
    is a statement about what is on disk.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`).
        test: Preview the test-mode run, which never resumes: the answer is a note that
            every split is recomputed, not a count.
    """
    try:
        settings = _build_settings(config, quiet=True)
    except Exception as exc:  # noqa: BLE001 - besteffort: plan must not raise
        return ResumePreview("growth_radius_analysis", note=f"config error: {exc}")
    if test or force_recompute(config):
        return ResumePreview(
            "growth_radius_analysis",
            note="test/force runs recompute by construction, never resuming",
        )

    tracking_root = _resolve_tracking_root(settings.source_directory)
    if tracking_root is None:
        return ResumePreview(
            "growth_radius_analysis", note="no tracking output to analyse yet"
        )
    positions = _discover_positions(
        tracking_root, settings.positions or None, config=config
    )
    if not positions:
        return ResumePreview("growth_radius_analysis", note="no positions available")

    analysis_root = _scope_root(settings.source_directory / ANALYSIS_DIR_NAME)
    try:
        level_map = _position_level_map(settings.source_directory, config)
    except Exception as exc:  # noqa: BLE001 - besteffort: plan must not raise
        return ResumePreview("growth_radius_analysis", note=f"grouping error: {exc}")
    # The SAME filters `_run_single` applies. Passing None for both enumerated
    # every split in the tree and every position under it, so `plan` counted
    # splits a selected-split run never touches, and splits that exist only on
    # unselected positions. `_resolve_split_scope` was already
    # shared; the enumeration feeding it was not.
    try:
        split_order, _stale = _split_order(
            config,
            tracking_root,
            selected_splits=settings.selected_splits,
            positions=settings.positions,
        )
    except ValueError as exc:
        return ResumePreview("growth_radius_analysis", note=str(exc))
    # What run() would refuse is not counted as work it would skip.
    refusal = _cell_props_refusal(config, positions, channel_pair(config), split_order)
    if refusal:
        return ResumePreview("growth_radius_analysis", note=refusal)

    skip = redo = unknown = 0
    reasons: list[str] = []
    for split_token in split_order:
        split_text = split_log_phrase(split_token)
        scope = _resolve_split_scope(
            positions,
            [split_token] if split_token else None,
            split_text=split_text,
            pair=channel_pair(config),
            split_token=split_token,
        )
        if not scope.valid_positions:
            unknown += 1
            continue
        base_dir = split_output_dir(analysis_root / RADIUS_ANALYSIS_DIR, split_token)
        raw_path = apply_suffix_to_path(
            base_dir / f"{settings.output_prefix}_raw.csv", scope.run_suffix
        )
        corr_path = apply_suffix_to_path(
            base_dir / f"{settings.output_prefix}_correlations.csv", scope.run_suffix
        )
        # The SAME decision run() takes, through the same function: the records,
        # both CSVs, the per-level views and a moved grouping map.
        try:
            reuse = _sweep_reuse_decision(
                base_dir,
                raw_path,
                corr_path,
                inputs=_measurement_inputs(
                    scope.valid_positions, scope.resources_by_pos
                ),
                params=_measurement_params(settings, scope.valid_positions, config),
                config=config,
                level_map=level_map,
                force=force_recompute(config),
                quiet=True,
            )
        except (OSError, ValueError) as exc:
            # An unreadable correlations table: run() cannot reuse it either.
            redo += 1
            if len(reasons) < _PREVIEW_REASON_SAMPLE:
                reasons.append(f"{split_text}: unreadable correlations table: {exc}")
            continue
        if reuse.reusable:
            skip += 1
            continue
        redo += 1
        if len(reasons) < _PREVIEW_REASON_SAMPLE:
            reasons.append(f"{split_text}: {reuse.reason}")

    return ResumePreview(
        "growth_radius_analysis",
        skip=skip,
        redo=redo,
        unknown=unknown,
        reasons=tuple(reasons),
    )


def _discover_positions(
    tracking_root: Path,
    requested: list[int] | None,
    *,
    config: Mapping[str, Any] | None,
) -> list[_PositionEntry]:
    return [
        _PositionEntry(number=number, path=path)
        for number, path in _discover_tracking_positions(
            tracking_root, requested, config=config
        )
    ]


def _cell_props_refusal(
    config: Mapping[str, Any],
    positions: Sequence[_PositionEntry],
    pair: Sequence[str],
    split_order: Sequence[str],
) -> str | None:
    """The refusal of a lineage table built without its cell properties, over
    the tables a run sweeps; shared with the verifier."""
    pos_dirs = [p.path for p in positions]
    # A stale split cut is among them, to be named.
    handles = [
        lin
        for pos_dir in pos_dirs
        for token in split_order
        for ch in pair
        if (lin := split_lineage(pos_dir, ch, token, unfinished=True)) is not None
    ]
    return skipped_cell_props_refusal(
        lin.updated_csv  # the refusal reads lineage's own table beside it first
        for lin in handles
    ) or stale_cut_refusal(config, handles)


def _build_channel_resources(
    pos_entry: _PositionEntry,
    *,
    split_token: str,
    pair: tuple[str, str],
) -> dict[str, _ChannelResources]:
    """Keyed on the RESOLVED channel names, so every consumer indexes by `pair`.

    ``split_token`` is one of the run order's, never blank (`ROOT_SPLIT_TOKEN`
    for the unsplit layout).
    """
    resources: dict[str, _ChannelResources] = {}
    for channel in pair:
        channel_dir = pos_entry.path / channel
        if not channel_dir.is_dir():
            raise FileNotFoundError(
                f"Missing {channel} directory under {pos_entry.path}"
            )
        files = split_lineage(pos_entry.path, channel, split_token, log=logger)
        if files is None:
            raise FileNotFoundError(
                f"No lineage directory for {channel} under {channel_dir}"
            )
        # The table with rates when there is one, else the one lineage wrote.
        csv_path = files.updated_or_raw()
        if not csv_path.is_file():
            raise FileNotFoundError(
                f"No tracking CSV found under {files.lineage_dir} for {channel}"
            )
        h5_path = files.tracks_h5
        if not h5_path.is_file():
            raise FileNotFoundError(f"Missing {h5_path.name} under {files.lineage_dir}")
        resources[channel] = _ChannelResources(
            csv_path=csv_path,
            h5_path=h5_path,
            split_label=files.split,
        )
    return resources


# ---------------------------------------------------------------------------
# Data loading
# ---------------------------------------------------------------------------


def _running_sums(start: float, step: float, ceiling: float):
    """``start, start+step, start+2·step, …`` while ≤ ``ceiling``, ACCUMULATED.

    A running float sum, not ``start + k·step``: the two differ in the last bit
    and the ladder's rungs are written into every output table.
    """
    rung = start
    while rung <= ceiling:
        yield rung
        rung += step


def _radius_ladder_px(lo: float, hi: float, step: float) -> list[float]:
    """The swept disc radii in PIXELS, ascending, from ``lo`` up to ``hi``.

    The caller has already converted the µm config to px. Each rung of a running
    sum is rounded to 6 decimals; the ceiling carries a ``step·1e-6`` tolerance so
    accumulated error cannot drop the last rung. ``hi`` is always the final rung —
    appended unrounded when the ladder does not land on it (``math.isclose``).
    """
    if step <= 0:
        raise ValueError(f"radius step must be positive, got {step!r}")
    if lo > hi:
        raise ValueError(f"radius range is inverted: {lo!r} > {hi!r}")
    ladder = [round(rung, 6) for rung in _running_sums(lo, step, hi + step * 1e-6)]
    if not ladder or not math.isclose(ladder[-1], hi):
        ladder.append(hi)
    return ladder


def _read_label_stack(h5_path: Path) -> np.ndarray:
    """The lineage ``labels`` stack (frames × H × W), in its STORED integer dtype.

    Raises rather than returning ``None``: the worker classes a position
    ``"failed"`` on exactly ``FileNotFoundError`` (h5py's error for a missing
    file) or ``KeyError`` (no ``labels`` dataset). Frame-number → plane mapping
    is ``load_frame_index``'s job, not this one's.
    """
    import h5py

    with h5py.File(h5_path, "r") as stack_file:
        if "labels" not in stack_file:
            raise KeyError(f"no 'labels' dataset in {h5_path}")
        return np.asarray(stack_file["labels"][()])


def _table_is_empty(csv_path: Path) -> bool:
    """True when the lineage CSV holds no cell rows (or is unreadable/absent).

    Distinguishes "this channel produced no cells" — a real experimental outcome
    when a strain fails to establish in a chamber — from "this table is
    malformed", which must still fail loudly. Only the ROW COUNT is consulted:
    a header-only file gives pandas nothing to infer columns from, so checking
    columns instead would conflate the two.
    """
    try:
        return len(pd.read_csv(csv_path, usecols=[0])) == 0
    except FileNotFoundError:
        return True
    except (ValueError, pd.errors.EmptyDataError):
        # No parseable columns at all — a zero-byte or header-less file.
        return True


_CELL_TABLE_KEYS = ("trackID", "frame", "x", "y")
_GROWTH_COLUMN = "growth_rate_sliding_window"
# back-compat: (2026-10-16) growth-column spellings of pre-rename lineage
# tables, read only.
_LEGACY_GROWTH_COLUMNS = ("growth_rate_perHour_sliding_window", "growth_rate_perHour")
#: Written by growth_analysis on every table it processes, fitted or not: the
#: column that tells a nothing-to-fit table from one growth_analysis never read.
_GROWTH_PROVENANCE = "segment_index"


def _read_cell_table(csv_path: Path) -> pd.DataFrame:
    """One channel's lineage table, every column kept, keys typed.

    Rows missing any of ``trackID``/``frame``/``x``/``y`` are dropped, but never for a
    missing growth value. Those four are cast to int64/int64/float64/float64, and the
    index pandas left is kept. ``trackID`` stays the jump gate's per-SEGMENT id;
    ``source_trackID`` is only for what leaves the runner.

    Raises ``KeyError``, the worker's failure path, when a key column or every growth
    spelling is missing. A legacy growth column is read with a warning. An EMPTY table
    never gets here (``_table_is_empty``).

    One exception: ``growth_analysis`` writes no growth column BY DESIGN when no track
    reached the fit window; its provenance column ``segment_index`` marks such a
    table. Those cells are real, so they are read with no growth rate and still count
    as partners and own-strain neighbours.
    """
    table = pd.read_csv(csv_path)
    absent = sorted(set(_CELL_TABLE_KEYS).difference(table.columns))
    if absent:
        raise KeyError(f"{csv_path}: missing required column(s) {', '.join(absent)}")
    if (
        _GROWTH_COLUMN not in table.columns
        and _GROWTH_PROVENANCE in table.columns
        and not any(c in table.columns for c in _LEGACY_GROWTH_COLUMNS)
    ):
        logger.warning(
            "%s: no track reached the growth-fit window, so its %d cell-frame(s) "
            "carry no growth rate; they are read as partners only",
            csv_path,
            len(table),
        )
        table[_GROWTH_COLUMN] = np.nan
    if _GROWTH_COLUMN not in table.columns:
        legacy = next((c for c in _LEGACY_GROWTH_COLUMNS if c in table.columns), None)
        if legacy is None:
            names = ", ".join((_GROWTH_COLUMN, *_LEGACY_GROWTH_COLUMNS))
            raise KeyError(f"{csv_path}: no growth-rate column (looked for {names})")
        logger.warning(
            "%s: no %s column; reading the legacy %s in its place",
            csv_path,
            _GROWTH_COLUMN,
            legacy,
        )
        table = table.rename(columns={legacy: _GROWTH_COLUMN})
    table = table.dropna(subset=list(_CELL_TABLE_KEYS))
    return table.astype(
        {"trackID": np.int64, "frame": np.int64, "x": np.float64, "y": np.float64}
    )


def _position_level_map(
    source_dir: Path, config: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """Position -> the bound grouping LEVEL: a numeric dose OR a categorical name.

    Keys every per-level output here (sweep, A1 table, peak radius, density
    panels, interface movies), so it resolves via ``build_group_map`` on any axis;
    ``dose_axis`` returns None on a categorical or constant axis and would silently pool
    every level into one. Dose-response views gate on :func:`is_numeric_map` instead.

    """
    cfg = dict(config) if config else None
    group = build_group_map(source_dir, cfg)
    if group:
        return {str(int(pos)): value for pos, value in group.items()}
    return _position_level_map_from_legacy_csv(source_dir)


def _position_level_map_from_legacy_csv(source_dir: Path) -> dict[str, Any]:
    """The pre-F2 `cm_concentrations.csv`, read WITHOUT assuming the level is a dose.

    Only reached when `build_group_map` resolved nothing, which is the
    experiment that has no sample sheet at all. It used to wrap the whole row in
    one `try: float(...)` — so a categorical level (a medium name, a strain
    pairing) raised, hit `continue`, and the position vanished from the map;
    a whole file of them returned `{}` and the analysis silently ran ungrouped.
    That is the categorical-axis coercion class, in the one place a grep for
    `.round(`/`astype(float)` would never look.

    The POSITION must still be an integer — it keys the map — but the level is
    taken as it comes: numeric when it parses, the trimmed text otherwise, and
    a blank or NaN is skipped, which is "this position has no level", not zero.
    """
    candidates = [
        source_dir / "cm_concentrations.csv",
        source_dir / ANALYSIS_DIR_NAME / "cm_concentrations.csv",
    ]
    cm_path: Path | None = None
    for candidate in candidates:
        if candidate.is_file():
            cm_path = candidate
            break
    if cm_path is None:
        return {}
    df = pd.read_csv(cm_path)
    if not {"Pos", "Cm"}.issubset(df.columns):
        return {}
    mapping: dict[str, Any] = {}
    for row in df.itertuples(index=False):
        try:
            pos = str(int(getattr(row, "Pos")))
        except (ValueError, TypeError):
            continue
        raw = getattr(row, "Cm")
        if raw is None or (isinstance(raw, float) and math.isnan(raw)):
            continue
        try:
            mapping[pos] = float(raw)  # level-coercion-ok: falls back to the text
        except (ValueError, TypeError):
            text = str(raw).strip()
            if text:
                mapping[pos] = text
    return mapping


def _level_at_position(position: int | None, level_map: dict[str, Any]) -> Any:
    """The grouping level of one position, untouched (a number OR a text level).

    ``level_map`` is ``_position_level_map``' map, keyed by the UN-padded
    decimal string of the position number (``"1"``, ``"16"``). Missing — a
    ``None``/NaN position or one the map does not hold — is the float NaN
    sentinel the ``level`` columns carry. No coercion of the value: a text level
    passes through as text.
    """
    if position is None or (isinstance(position, float) and math.isnan(position)):
        return math.nan
    return level_map.get(str(int(position)), math.nan)


def _level_at_position_or_none(
    position: int | None, level_map: dict[str, Any]
) -> Any | None:
    v = _level_at_position(position, level_map)
    # `math.isnan` raises TypeError on a categorical level (a medium name, a
    # strain pairing), so test for missingness in a way that survives any type.
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return None
    return v


# ---------------------------------------------------------------------------
# Core computation
# ---------------------------------------------------------------------------


@dataclass
class _CellMeasurement:
    position: str
    position_numeric: int | None
    channel: str
    track_id: int
    frame: int
    circle_radius: float
    circle_radius_microns: float
    partner_fraction: float
    self_fraction: float
    local_density: float
    growth_rate: float
    cm_concentration: float | None
    split_descriptor: str | None = None
    # Annulus (ring) partner occupancy at this radius: partners in the shell
    # [r_prev, r] ÷ the shell's in-frame area (Phase A1). The cumulative
    # ``partner_fraction`` answers "how many partners within r"; the annulus
    # answers "how many partners *at* distance r" — its growth-correlation vs r
    # is the model-free interaction profile whose peak radius the A1 table reads.
    # Trailing default so existing positional constructions are unaffected and an
    # older raw CSV (no annulus column) degrades the annulus stats to NaN.
    annulus_partner_fraction: float = math.nan


_MEASUREMENT_COLUMNS = [f.name for f in fields(_CellMeasurement)]


def _measurements_to_df(measurements: list[Any]) -> pd.DataFrame:
    """Pack per-cell measurements into a columnar DataFrame.

    Workers return this (not the ``list[dict[str, Any]]``) so the per-position
    payload pickles back as a few numpy columns instead of millions of individual
    dataclass objects (the pickle cost that capped the speedup at ~2×).
    Always carries the full column set so an empty position concatenates cleanly.
    """
    if not measurements:
        return pd.DataFrame(columns=_MEASUREMENT_COLUMNS)
    if not isinstance(measurements[0], dict):  # per-row dataclasses (tests, callers)
        return pd.DataFrame([m.__dict__ for m in measurements])
    cols: dict[str, Any] = {}
    for name in _MEASUREMENT_COLUMNS:
        parts = [m[name] for m in measurements]
        cols[name] = (
            np.concatenate(parts)
            if isinstance(parts[0], np.ndarray)
            else [v for part in parts for v in part]
        )
    return pd.DataFrame(cols, columns=_MEASUREMENT_COLUMNS)


def _measurable_cells_by_frame(
    table: pd.DataFrame, frames: Sequence[int]
) -> dict[int, pd.DataFrame]:
    """One channel's measurable cells, keyed by frame number (a Python ``int``).

    A row is measurable when its ``frame`` equals one of ``frames`` (``3.0`` matches
    ``3``), its ``growth_rate_sliding_window`` reads as a finite number, and
    ``trackID``, ``frame``, ``x`` and ``y`` are present. Nothing else filters: negative
    and zero rates stay, and rows are never deduplicated or clipped.

    Each frame's table carries every input column (``label_stack_ids`` reads
    ``source_trackID`` downstream), ``trackID`` and ``frame`` as int64, and a float64
    ``growth_rate``. The centroid stays a float, because only the density helper rounds
    it (``_helpers/density.py``). Rows keep the table's order, because the correlation
    profile reduces in it. A frame with no measurable row gets no entry. The input is
    not modified.

    Builds on the ideas of the Image Analysis Applet (A. Vaidyanathan); rewritten from a
    behaviour spec.
    """
    by_frame: dict[int, pd.DataFrame] = {}
    if len(table.columns) == 0 or len(table) == 0:
        return by_frame
    rate = pd.to_numeric(table[_GROWTH_COLUMN], errors="coerce").astype(np.float64)
    measurable = (
        table["frame"].isin(list(frames))
        & np.isfinite(rate)
        & table[list(_CELL_TABLE_KEYS)].notna().all(axis=1)
    )
    kept = (
        table.loc[measurable]
        .assign(growth_rate=rate[measurable])
        .astype({"trackID": np.int64, "frame": np.int64})
    )
    # A stable argsort on the frame numbers groups the rows by frame while keeping
    # the table's order inside each group; each run of one frame is one entry.
    frame_numbers = kept["frame"].to_numpy()
    by_position = np.argsort(frame_numbers, kind="stable")
    run_starts = np.flatnonzero(np.diff(frame_numbers[by_position])) + 1
    for rows in np.split(by_position, run_starts):
        if rows.size:
            by_frame[int(frame_numbers[rows[0]])] = kept.iloc[rows]
    return by_frame


def _measurement_chunk(
    frame_df: pd.DataFrame | None,
    inside_rows: np.ndarray,
    partner_px: np.ndarray,
    own_px: np.ndarray,
    disc_px: np.ndarray,
    *,
    position_id: str,
    position_numeric: int | None,
    channel: str,
    radius: float,
    radius_microns: float,
    level: Any,
    split_descriptor: str | None,
    ring_partner_px: np.ndarray | None = None,
    ring_area_px: np.ndarray | None = None,
) -> dict[str, Any] | None:
    """One frame × channel × radius of raw rows, as a columnar chunk (or None).

    ``inside_rows`` are the ascending positional rows of ``frame_df`` whose rounded
    centroid lies in the frame. The count vectors align with them and arrive as float32:
    partner pixels, own-channel pixels without the focal cell's label
    (``_helpers/density.py``), and the disc's in-frame area. That area includes the
    focal cell's own pixels (Applet parity). The optional ring vectors are
    the annulus between the previous ladder radius and this one.

    Two rules decide the raw CSV's bytes. Every quotient is taken in float32 and only
    then widened. ``local_density`` divides the float32 SUM of the counts, not the sum
    of the two fractions.

    Cells keep their table order, because the correlation summary reduces in it.
    Per-cell columns are numpy arrays and per-call constants are plain lists;
    ``_measurements_to_df`` tells them apart by type.
    """
    if frame_df is None or frame_df.empty or len(inside_rows) == 0:
        return None
    covered = disc_px > 0
    if not covered.any():
        return None
    rows = np.asarray(inside_rows)[covered]
    area = disc_px[covered]
    p_px = partner_px[covered]
    o_px = own_px[covered]
    n = int(rows.size)

    if ring_partner_px is None or ring_area_px is None:
        ring_share = np.full(n, np.nan)
    else:
        ring_area = ring_area_px[covered]
        open_ring = ring_area > 0
        safe_area = np.where(open_ring, ring_area, np.float32(1.0))
        ring_share = np.where(
            open_ring, ring_partner_px[covered] / safe_area, np.nan
        ).astype(np.float64)

    def repeated(value: Any) -> list[Any]:
        return [value] * n

    # Positional against `_MEASUREMENT_COLUMNS` (the `_CellMeasurement` field
    # order), so the chunk carries exactly those 14 names; `strict` catches drift.
    # The level travels in the public, Cm-named `cm_concentration` output column.
    values = (
        repeated(position_id),  # position
        repeated(position_numeric),  # position_numeric
        repeated(channel),  # channel
        label_stack_ids(frame_df).to_numpy(dtype=np.int64)[rows],  # track_id
        frame_df["frame"].to_numpy(dtype=np.int64)[rows],  # frame
        np.full(n, radius, dtype=np.float64),  # circle_radius
        np.full(n, radius_microns, dtype=np.float64),  # …_microns
        (p_px / area).astype(np.float64),  # partner_fraction
        (o_px / area).astype(np.float64),  # self_fraction
        ((o_px + p_px) / area).astype(np.float64),  # local_density
        frame_df["growth_rate"].to_numpy(dtype=np.float64)[rows],  # growth_rate
        repeated(level),  # the level
        repeated(split_descriptor),  # split_descriptor
        ring_share,  # annulus share
    )
    return dict(zip(_MEASUREMENT_COLUMNS, values, strict=True))


def _resolve_frame_window(
    chan_a_df: pd.DataFrame,
    chan_b_df: pd.DataFrame,
    start_frame: int | None,
    end_frame: int | None,
) -> tuple[int, int]:
    """The analysis frame window, resolved ONCE for every consumer.

    ``growth_radius_analysis.frame_range`` used to reach
    ``_measure_partner_occupancy`` alone, so a request for frames 100-200
    constrained the raw/correlation sweep while the A2 analytics
    were still computed over every frame in the lineage tables — two populations
    under one output bundle, with nothing on disk saying so. This is the one door: the
    worker resolves the window here and restricts BOTH channel tables to it
    before any consumer sees them.

    An unset bound falls back to the overlap of the two channels' own spans (the
    default this function has always applied), so an unconfigured range behaves
    as before.
    """
    if start_frame is None:
        start_frame = max(
            int(chan_a_df["frame"].min()) if not chan_a_df.empty else 0,
            int(chan_b_df["frame"].min()) if not chan_b_df.empty else 0,
        )
    if end_frame is None:
        end_frame = min(
            int(chan_a_df["frame"].max()) if not chan_a_df.empty else 0,
            int(chan_b_df["frame"].max()) if not chan_b_df.empty else 0,
        )
    return int(start_frame), int(end_frame)


def _restrict_to_frame_window(
    df: pd.DataFrame, start_frame: int, end_frame: int
) -> pd.DataFrame:
    """Rows whose frame lies inside ``[start_frame, end_frame]`` (inclusive)."""
    if df is None or df.empty or "frame" not in df.columns:
        return df
    frames = pd.to_numeric(df["frame"], errors="coerce")
    return df[(frames >= start_frame) & (frames <= end_frame)]


def _measure_partner_occupancy(
    chan_a_df: pd.DataFrame,
    chan_b_df: pd.DataFrame,
    chan_a_masks: np.ndarray,
    chan_b_masks: np.ndarray,
    radii: Sequence[float],
    pair: tuple[str, str],
    position_id: str,
    position_numeric: int | None,
    level: float | None,
    start_frame: int | None,
    end_frame: int | None,
    split_descriptor: str | None,
    pixel_size_um: float = _DEFAULT_PIXEL_TO_MICRON,
    chan_a_index: FrameIndex | None = None,
    chan_b_index: FrameIndex | None = None,
    window: tuple[int, int, int, int] = (0, 0, 0, 0),
) -> list[dict[str, Any]]:
    """Partner/own occupancy of every measurable cell of one position, per radius.

    Returns the ``_measurement_chunk`` pieces by ascending frame, then ascending radius
    (duplicates kept), then ``pair`` order, cells in table order. Keep it:
    ``_correlation_profile`` reduces each group as the rows arrive.

    A frame in the resolved window is visited when at least one channel has a measurable
    cell there. A channel with none is still the other's partner, a real share of 0; a channel with no rows at all measures nothing. A frame either stack
    lacks yields nothing.

    Every count comes from ``neighbourhood_counts``. The vectors must reach the chunk as
    float32: the raw CSV's bytes depend on it. A rung's ring is its disc minus the rung
    below, floored at 0; the smallest rung's ring is its disc. Inputs are not modified.

    Builds on the ideas of the Image Analysis Applet (A. Vaidyanathan); rewritten from a
    behaviour spec.
    """
    lo, hi = _resolve_frame_window(chan_a_df, chan_b_df, start_frame, end_frame)
    shared_frames = _frames_held_by_either(chan_a_df, chan_b_df, lo, hi)
    if not shared_frames:
        return []
    cells_by_side = (
        _measurable_cells_by_frame(chan_a_df, shared_frames),
        _measurable_cells_by_frame(chan_b_df, shared_frames),
    )
    visited = sorted(set(cells_by_side[0]) | set(cells_by_side[1]))
    if not visited:
        return []

    stacks = (chan_a_masks, chan_b_masks)
    lookups = (chan_a_index or FrameIndex(), chan_b_index or FrameIndex())
    ladder = sorted(float(r) for r in radii)
    disc_sampler = DiskSampler(ladder)
    emitted: list[dict[str, Any]] = []

    for frame_number in visited:
        planes = [lookup.to_index(frame_number) for lookup in lookups]
        if any(
            plane < 0 or plane >= stack.shape[0]
            for plane, stack in zip(planes, stacks, strict=True)
        ):
            continue
        label_images = [
            stack[plane] for stack, plane in zip(stacks, planes, strict=True)
        ]
        handles: list[FrameDiskSampler] = [
            disc_sampler.frame(image, window=window) for image in label_images
        ]

        # (side, that side's cells here, the in-frame row positions, its tallies)
        sides: list[tuple[int, pd.DataFrame, np.ndarray, Any]] = []
        for side in (0, 1):
            here = cells_by_side[side].get(frame_number)
            if here is None:
                continue
            tally = neighbourhood_counts(
                label_images[side],
                handles[side],
                handles[1 - side],
                label_stack_ids(here).to_numpy(dtype=np.int64),
                here["x"].to_numpy(dtype=np.float64),
                here["y"].to_numpy(dtype=np.float64),
                ladder,
            )
            sides.append((side, here, np.flatnonzero(tally.inside), tally))

        # The rung below, per side: (partner, area) as float32 at the same rows.
        below: dict[int, tuple[np.ndarray, np.ndarray]] = {}
        for radius in ladder:
            for side, here, rows_in, tally in sides:
                partner_px = tally.partner[radius][rows_in].astype(np.float32)
                own_px = tally.own[radius][rows_in].astype(np.float32)
                disc_px = tally.area[radius][rows_in].astype(np.float32)
                if side in below:
                    under_partner, under_area = below[side]
                    zero = np.float32(0.0)
                    ring_partner = np.maximum(partner_px - under_partner, zero)
                    ring_area = np.maximum(disc_px - under_area, zero)
                else:
                    ring_partner, ring_area = partner_px, disc_px
                below[side] = (partner_px, disc_px)
                piece = _measurement_chunk(
                    here,
                    rows_in,
                    partner_px,
                    own_px,
                    disc_px,
                    position_id=position_id,
                    position_numeric=position_numeric,
                    channel=pair[side],
                    radius=radius,
                    radius_microns=radius * pixel_size_um,
                    level=level,
                    split_descriptor=split_descriptor,
                    ring_partner_px=ring_partner,
                    ring_area_px=ring_area,
                )
                if piece is not None:
                    emitted.append(piece)
    return emitted


@dataclass
class _CellSums:
    """One cell's sums over the frames the perimeter profile read it in."""

    partner: np.ndarray
    both: np.ndarray
    frames: int = 0
    growth: float = 0.0


def _perimeter_profile_rows(
    chan_a_df: pd.DataFrame,
    chan_b_df: pd.DataFrame,
    chan_a_masks: np.ndarray,
    chan_b_masks: np.ndarray,
    pair: tuple[str, str],
    position_id: str,
    position_numeric: int | None,
    level: float | None,
    split_descriptor: str | None,
    pixel_size_um: float,
    *,
    chan_a_index: FrameIndex | None = None,
    chan_b_index: FrameIndex | None = None,
    window: tuple[int, int, int, int] = (0, 0, 0, 0),
    frames: Sequence[int] = (),
) -> pd.DataFrame:
    """One position's Spearman profile for the reported interaction range.

    Dal Co et al.'s estimator: for each cell, the partner's share of the biomass within
    a distance of its own outline (`_helpers.perimeter_profile`), averaged over the
    frames read, against its mean growth rate; then Spearman over the cells of this
    (channel, level) at each distance. One row per (channel, distance), so a position
    costs a few hundred rows rather than one per cell-frame — the driver averages the
    positions, as it does the ring profile.

    Every ``PERIMETER_FRAME_STRIDE``-th frame of ``frames`` is read. A cell whose share
    could not be measured at a distance is left out of that distance alone. A channel
    with fewer than `PERIMETER_MIN_CELLS` cells writes no row.
    """
    step_px = PERIMETER_STEP_UM / pixel_size_um if pixel_size_um > 0 else 0.0
    n_steps = int(round(PERIMETER_MAX_UM / PERIMETER_STEP_UM))
    if step_px <= 0 or not len(frames):
        return pd.DataFrame()
    read = list(frames)[:: max(1, PERIMETER_FRAME_STRIDE)]
    cells_by_side = (
        _measurable_cells_by_frame(chan_a_df, read),
        _measurable_cells_by_frame(chan_b_df, read),
    )
    stacks = (chan_a_masks, chan_b_masks)
    lookups = (chan_a_index or FrameIndex(), chan_b_index or FrameIndex())
    # Per side: the cell's sums over the frames it was read in.
    totals: list[dict[int, _CellSums]] = [{}, {}]
    for frame_number in read:
        planes = [lookup.to_index(frame_number) for lookup in lookups]
        if any(
            plane < 0 or plane >= stack.shape[0]
            for plane, stack in zip(planes, stacks, strict=True)
        ):
            continue
        images = [stack[plane] for stack, plane in zip(stacks, planes, strict=True)]
        bounds = chamber_bounds(window, images[0].shape)
        for side in (0, 1):
            here = cells_by_side[side].get(frame_number)
            if here is None or here.empty:
                continue
            ids = label_stack_ids(here).to_numpy(dtype=np.int64)
            partner, both = perimeter_profile(
                images[side],
                images[1 - side],
                ids,
                step_px=step_px,
                n_steps=n_steps,
                bounds=bounds,
            )
            rates = here["growth_rate"].to_numpy(dtype=np.float64)
            for row, cell in enumerate(ids):
                entry = totals[side].get(int(cell))
                if entry is None:
                    entry = _CellSums(
                        np.zeros(n_steps, dtype=np.int64),
                        np.zeros(n_steps, dtype=np.int64),
                    )
                    totals[side][int(cell)] = entry
                entry.partner += partner[row]
                entry.both += both[row]
                entry.frames += 1
                entry.growth += float(rates[row])
    radii_um = (np.arange(n_steps) + 1) * PERIMETER_STEP_UM
    out: list[dict[str, Any]] = []
    for side in (0, 1):
        if len(totals[side]) < PERIMETER_MIN_CELLS:
            continue
        shares = np.array(
            [
                np.where(e.both > 0, e.partner / np.maximum(e.both, 1), np.nan)
                for e in totals[side].values()
            ],
            dtype=np.float64,
        )
        growth = np.array(
            [e.growth / e.frames for e in totals[side].values()], dtype=np.float64
        )
        for k, radius in enumerate(radii_um):
            column = shares[:, k]
            usable = np.isfinite(column) & np.isfinite(growth)
            n_cells = int(usable.sum())
            rho = math.nan
            if n_cells >= PERIMETER_MIN_CELLS:
                rho = _corr(_ranks(column[usable]), _ranks(growth[usable]))
            out.append(
                {
                    "position": position_id,
                    "position_numeric": position_numeric,
                    "channel": pair[side],
                    "distance_microns": float(radius),
                    "spearman_perimeter": rho,
                    "n_cells": n_cells,
                    "level": level,
                    "split_descriptor": split_descriptor,
                }
            )
    return pd.DataFrame(out)


def _frames_held_by_either(
    first: pd.DataFrame, second: pd.DataFrame, lo: int, hi: int
) -> list[int]:
    """Frame numbers present in EITHER table within ``[lo, hi]``, ascending; none
    when one of the tables holds no frame at all.

    A frame where one channel has no rows is a real partner share of 0 for the
    other channel's cells (its mask plane is there to say so), and the proximity
    stage already measures it (``proximity.measure_pair()`` takes the union, with
    the plane check below), so the radius sweep reads the same frames
    (it intersected, a rule decided for the retired density filter). A channel with NO rows in the split is an absent channel, not a
    partner share of 0: nothing is measured, as before. A frame whose mask plane
    either stack lacks is still skipped by ``_measure_partner_occupancy``.

    Every row counts (measurable or not); a missing frame value is ignored, and
    a float ``3.0`` is the frame ``3``.
    """

    def held(table: pd.DataFrame) -> set[Any]:
        if "frame" not in table.columns or table.empty:
            return set()
        return set(pd.to_numeric(table["frame"], errors="coerce").dropna())

    a, b = held(first), held(second)
    if not a or not b:
        return []
    return sorted(int(f) for f in a | b if lo <= int(f) <= hi)


def _measure_position_job(
    pos_number: int,
    *,
    entries: dict[int, _PositionEntry],
    resources_by_pos: dict[int, dict[str, _ChannelResources]],
    level_map: dict[str, Any],
    descriptor_by_pos: dict[int, str | None],
    radii: Sequence[float],
    pair: tuple[str, str],
    start_frame: int | None,
    end_frame: int | None,
    pixel_size_um: float,
    split_text: str,
    spill_dir: Path | None = None,
    windows_by_pos: Mapping[int, tuple[int, int, int, int]] | None = None,
) -> tuple[int, str, Any, dict[str, pd.DataFrame]]:
    """Single-arg (by position number) adapter for ``run_jobs_parallel``.

    Keyed by int position (hashable, unlike ``_PositionEntry``); HDF5 masks load in the
    worker. Returns ``(pos_number, outcome, measurement_df, base_extras)``: partner
    measurements (columnar) and the A2 extras.

    """
    pos_entry = entries[pos_number]
    outcome, measurements, base_extras = _measure_position_worker(
        pos_entry,
        resources_by_pos.get(pos_number),
        radii,
        pair,
        _level_at_position_or_none(pos_number, level_map),
        start_frame,
        end_frame,
        descriptor_by_pos.get(pos_number),
        pixel_size_um,
        split_text,
        (windows_by_pos or {}).get(pos_number, (0, 0, 0, 0)),
    )
    measurement_df = _measurements_to_df(measurements)
    if spill_dir is not None:
        # Spill rather than return the frame: every result is held in the driver's
        # result list and `pd.concat` copies again, so returning the per-cell table
        # put the whole split in RAM 2-3x before aggregation (driver OOM-killed).
        # Concurrency limits cannot help — all positions reach the driver.
        spill_path = Path(spill_dir) / f"pos{pos_number:03d}.parquet"
        measurement_df.to_parquet(spill_path, index=False)
        return (pos_number, outcome, spill_path, base_extras)
    return (pos_number, outcome, measurement_df, base_extras)


def _measure_position_worker(
    pos_entry: _PositionEntry,
    ch_res: dict[str, _ChannelResources] | None,
    radii: Sequence[float],
    pair: tuple[str, str],
    level: float | None,
    start_frame: int | None,
    end_frame: int | None,
    split_descriptor: str | None,
    pixel_size_um: float,
    split_text: str,
    window: tuple[int, int, int, int] = (0, 0, 0, 0),
) -> tuple[str, list[dict[str, Any]], dict[str, pd.DataFrame]]:
    """Load one position's masks/CSVs and compute the distance-independent outputs.

    Module-level (not a closure) so it is picklable for ``ProcessPoolExecutor``.
    All inputs are picklable (dataclasses of Path/int/str + scalars); the heavy
    HDF5 mask stacks are loaded *inside* the worker from ``ch_res`` paths rather
    than passed across the process boundary. Returns an outcome tag
    (``"ok"`` / ``"failed"`` / ``"skip"``), the partner-measurement list and the
    distance-INDEPENDENT A2 base extras.
    """
    if ch_res is None:
        return "skip", [], {}
    # A channel with NO CELLS is an experimental outcome, not an error: a header-only
    # lineage CSV made `_read_cell_table` raise KeyError, rc=1, and `set -e` skipped
    # every downstream stage. Same bucket as "without partner data". Rows, not columns,
    # discriminate: an EMPTY table is no cells; a populated table missing a column still fails.
    empty = [ch for ch in pair if _table_is_empty(ch_res[ch].csv_path)]
    if empty:
        logger.info(
            "%s: %s has no tracked cells — treating as no partner data, not a failure",
            pos_entry.label,
            "/".join(empty),
        )
        return "skip", [], {}
    try:
        chan_a_df = _read_cell_table(ch_res[pair[0]].csv_path)
        chan_b_df = _read_cell_table(ch_res[pair[1]].csv_path)
        chan_a_masks = _read_label_stack(ch_res[pair[0]].h5_path)
        chan_b_masks = _read_label_stack(ch_res[pair[1]].h5_path)
    except (FileNotFoundError, KeyError) as exc:
        logger.error("Skipping %s: %s", pos_entry.label, exc)
        return "failed", [], {}

    # ONE frame population for every consumer below. The configured
    # range used to reach the partner sweep alone, so the A2 analytics were
    # computed over frames the run had excluded — a second scope inside
    # the same output bundle. Resolve it once and restrict both tables here; the
    # sweep then re-resolves the same (now no-op) bounds.
    window_start, window_end = _resolve_frame_window(
        chan_a_df, chan_b_df, start_frame, end_frame
    )
    chan_a_df = _restrict_to_frame_window(chan_a_df, window_start, window_end)
    chan_b_df = _restrict_to_frame_window(chan_b_df, window_start, window_end)

    position_id = str(pos_entry.number).zfill(2)
    measurements = _measure_partner_occupancy(
        chan_a_df=chan_a_df,
        chan_b_df=chan_b_df,
        chan_a_masks=chan_a_masks,
        chan_b_masks=chan_b_masks,
        chan_a_index=load_frame_index(ch_res[pair[0]].h5_path),
        chan_b_index=load_frame_index(ch_res[pair[1]].h5_path),
        radii=radii,
        pair=pair,
        position_id=position_id,
        position_numeric=pos_entry.number,
        level=level,
        start_frame=window_start,
        end_frame=window_end,
        split_descriptor=split_descriptor,
        pixel_size_um=pixel_size_um,
        window=window,
    )
    # The reported interaction range's profile: per position, so the
    # driver averages positions as it does the ring's. Travels with the A2 extras.
    perimeter = _perimeter_profile_rows(
        chan_a_df,
        chan_b_df,
        chan_a_masks,
        chan_b_masks,
        pair,
        position_id,
        pos_entry.number,
        level,
        split_descriptor,
        pixel_size_um,
        chan_a_index=load_frame_index(ch_res[pair[0]].h5_path),
        chan_b_index=load_frame_index(ch_res[pair[1]].h5_path),
        window=window,
        frames=_frames_held_by_either(chan_a_df, chan_b_df, window_start, window_end),
    )
    # Distance-INDEPENDENT A2 (nearest-donor) — computed once here at the base. Its
    # distance grid spans the widest swept radius
    # (the same scale the cumulative/annulus profiles probe). Best-effort.
    max_distance_px = float(max(radii)) if len(radii) else 1.0
    base_extras = _compute_neighbourhood_extras(
        chan_a_df,
        chan_b_df,
        pair=pair,
        position_id=position_id,
        position_numeric=pos_entry.number,
        level=level,
        pixel_size_um=pixel_size_um,
        max_distance_px=max_distance_px,
        frame_stride=NEIGHBOURHOOD_FRAME_STRIDE,
        split_descriptor=split_descriptor,
    )
    if not perimeter.empty:
        base_extras[PERIMETER_EXTRAS_KEY] = perimeter
    if not measurements:
        logger.warning("No measurements for %s in %s", pos_entry.label, split_text)
    return "ok", measurements, base_extras


# ---------------------------------------------------------------------------
# Statistics
# ---------------------------------------------------------------------------


def _degenerate(*arrays: np.ndarray) -> bool:
    """True when any array is too short or constant to correlate."""
    return any(a.size < 2 or np.allclose(a, a[0]) for a in arrays)


def _corr(a: np.ndarray, b: np.ndarray) -> float:
    if _degenerate(a, b):
        return math.nan
    return float(np.corrcoef(a, b)[0, 1])


def _ranks(a: np.ndarray) -> np.ndarray:
    return pd.Series(a).rank(method="average").to_numpy(dtype=float)


def _spearman_pearson(a: np.ndarray, b: np.ndarray) -> tuple[float, float, int]:
    """(spearman, pearson, n) over the finite, non-degenerate paired subset.

    Used by the A2 nearest-donor analytics, which correlate the donor distance
    against growth. NaN correlations when <3 finite pairs or either side constant.
    """
    a = np.asarray(a, dtype=float)
    b = np.asarray(b, dtype=float)
    mask = np.isfinite(a) & np.isfinite(b)
    a, b = a[mask], b[mask]
    if a.size < 3 or np.allclose(a, a[0]) or np.allclose(b, b[0]):
        return math.nan, math.nan, int(a.size)
    return _corr(_ranks(a), _ranks(b)), _corr(a, b), int(a.size)


def _partial_corr(a: np.ndarray, b: np.ndarray, z: np.ndarray) -> float:
    """Correlation of a and b after linearly regressing out the covariate z.

    Used on ranks (→ partial Spearman) to report the partner↔growth correlation
    controlling for a crowding covariate: total local density (review §1.3) and
    same-channel occupancy (the one with the variance — see _PROFILE_STATISTICS).
    """
    if _degenerate(a, b) or _degenerate(z):
        return math.nan

    def _resid(y: np.ndarray) -> np.ndarray:
        slope, intercept = np.polyfit(z, y, 1)
        return y - (slope * z + intercept)

    return _corr(_resid(a), _resid(b))


def _within_frame_residuals(values: np.ndarray, frames: np.ndarray) -> np.ndarray:
    """Subtract the per-frame mean from each value (time-control demeaning)."""
    ser = pd.Series(values)
    return (ser - ser.groupby(frames).transform("mean")).to_numpy(dtype=float)


@dataclass(frozen=True)
class _ProfileSample:
    """One (position, channel, radius) group, restricted to its usable rows.

    ``x``/``y`` are partner fraction and growth over the rows where BOTH are
    present; the covariates are those same rows (their own NaNs are not a
    filter), ``None`` when the table does not carry the column. The ring pair
    has its own mask, independent of the main one.
    """

    x: np.ndarray
    y: np.ndarray
    total_density: np.ndarray | None
    own_share: np.ndarray | None
    frame_ids: np.ndarray | None
    ring_x: np.ndarray | None
    ring_y: np.ndarray | None

    @classmethod
    def of(cls, block: pd.DataFrame) -> _ProfileSample:
        def column(name: str) -> np.ndarray | None:
            if name not in block.columns:
                return None
            return block[name].to_numpy(dtype=float)

        x_all = block["partner_fraction"].to_numpy(dtype=float)
        y_all = block["growth_rate"].to_numpy(dtype=float)
        usable = ~(np.isnan(x_all) | np.isnan(y_all))

        def restricted(name: str) -> np.ndarray | None:
            values = column(name)
            return None if values is None else values[usable]

        ring_x = ring_y = None
        ring_all = column("annulus_partner_fraction")
        if ring_all is not None:
            ring_ok = ~(np.isnan(ring_all) | np.isnan(y_all))
            ring_x, ring_y = ring_all[ring_ok], y_all[ring_ok]
        return cls(
            x=x_all[usable],
            y=y_all[usable],
            total_density=restricted("local_density"),
            own_share=restricted("self_fraction"),
            frame_ids=(
                block["frame"].to_numpy()[usable] if "frame" in block.columns else None
            ),
            ring_x=ring_x,
            ring_y=ring_y,
        )


def _main_pair(sample: _ProfileSample, ranked: bool) -> float:
    """Partner↔growth correlation (Spearman on average ranks, or Pearson), or NaN."""
    if _degenerate(sample.x, sample.y):
        return math.nan
    if ranked:
        return _corr(_ranks(sample.x), _ranks(sample.y))
    return _corr(sample.x, sample.y)


def _rank_partial(
    sample: _ProfileSample, covariate: np.ndarray | None, column: str
) -> float:
    """Partial Spearman of partner↔growth given a crowding covariate, or NaN.

    An absent or all-missing covariate is NaN. A covariate missing on only some
    of the usable rows cannot be regressed out and raises a ``ValueError`` naming
    ``column`` (``_correlation_profile`` adds the group); unreachable on disc
    shares, whose area is never zero.
    """
    if covariate is None or np.isnan(covariate).all():
        return math.nan
    x, y, z = _ranks(sample.x), _ranks(sample.y), _ranks(covariate)
    if not (_degenerate(x, y) or _degenerate(z)) and np.isnan(z).any():
        raise ValueError(
            f"{column} is missing on {int(np.isnan(z).sum())} of {z.size} usable rows"
        )
    return _partial_corr(x, y, z)


def _within_frame(sample: _ProfileSample, ranked: bool) -> float:
    """Correlation after removing each frame's mean from both sides, or NaN."""
    if sample.frame_ids is None or sample.x.size < 2:
        return math.nan
    xd = _within_frame_residuals(sample.x, sample.frame_ids)
    yd = _within_frame_residuals(sample.y, sample.frame_ids)
    return _corr(_ranks(xd), _ranks(yd)) if ranked else _corr(xd, yd)


def _ring(sample: _ProfileSample, ranked: bool) -> float:
    """Correlation of ring (annulus) partner share with growth, or NaN."""
    if sample.ring_x is None or sample.ring_y is None or sample.ring_x.size < 2:
        return math.nan
    if ranked:
        return _corr(_ranks(sample.ring_x), _ranks(sample.ring_y))
    return _corr(sample.ring_x, sample.ring_y)


#: The per-group statistics, in output order. Why the controls exist: in a packed
#: chamber partner ≈ total − own, so the raw partner↔growth correlation is largely
#: a self-crowding one — ``spearman_partial_self`` is the control that bites, and
#: ``spearman_partial_density`` stays near the raw value (kept for continuity,
#: measured by the applicability review). Within-frame removes shared
#: time trends;
#: the annulus profile asks how far out a partner still matters. The main pair is
#: also guarded on the RAW values (`_main_pair`): a partner share constant under
#: numpy's `allclose` is NaN for Spearman too, though its ranks might not tie —
#: the shape `_spearman_pearson` uses. Unreachable on count/area shares.
_PROFILE_STATISTICS: tuple[tuple[str, Any], ...] = (
    ("spearman_corr", lambda s: _main_pair(s, ranked=True)),
    ("pearson_corr", lambda s: _main_pair(s, ranked=False)),
    (
        "spearman_partial_density",
        lambda s: _rank_partial(s, s.total_density, "local_density"),
    ),
    ("spearman_partial_self", lambda s: _rank_partial(s, s.own_share, "self_fraction")),
    ("spearman_within_frame", lambda s: _within_frame(s, ranked=True)),
    ("pearson_within_frame", lambda s: _within_frame(s, ranked=False)),
    ("spearman_annulus", lambda s: _ring(s, ranked=True)),
    ("pearson_annulus", lambda s: _ring(s, ranked=False)),
)

_PROFILE_COLUMNS = [
    "position",
    "position_numeric",
    "channel",
    "circle_radius",
    "circle_radius_microns",
    *(name for name, _ in _PROFILE_STATISTICS),
    "n_cells",
    "level",
    "split_descriptor",
]


def _first_level(block: pd.DataFrame) -> Any:
    """The group's first ``level`` as given (never coerced: a level may be text),
    or NaN. Production summarises before ``_annotate_radius_table`` adds
    ``level``, and that door overwrites it."""
    if "level" not in block.columns or block["level"].isna().all():
        return math.nan
    return block["level"].iloc[0]


def _first_descriptor(block: pd.DataFrame) -> str | None:
    if "split_descriptor" not in block.columns:
        return None
    present = block["split_descriptor"].dropna()
    return str(present.iloc[0]) if len(present) else None


def _correlation_profile(
    table: pd.DataFrame, pixel_size_um: float = _DEFAULT_PIXEL_TO_MICRON
) -> pd.DataFrame:
    """Partner↔growth correlation per (position, channel, radius): the sweep's table.

    Rows within a group are reduced in the order received (the worker's emission
    order), which is what makes the value-based columns reproducible bit for bit;
    the rank-based ones are order-independent. A statistic whose input column is
    absent from an older table degrades to NaN, and a constant or under-2-element
    input (numpy ``allclose`` at default tolerances) is NaN. ``n_cells`` counts the
    rows with both partner fraction and growth present. Position leads the group
    key, so summarising one position at a time is exact
    (``_stream_spilled_to_csv``). A row missing a group key raises rather than
    vanishing from ``n_cells`` (no ``groupby(dropna=True)`` row loss).
    """
    if table.empty:
        return pd.DataFrame()
    group_keys = ["position", "channel", "circle_radius"]
    for column in group_keys:
        n_missing = int(table[column].isna().sum())
        if n_missing:
            raise ValueError(
                f"correlation profile: {n_missing} row(s) have no {column}"
            )

    def statistics(sample: _ProfileSample, key: tuple[Any, Any, Any]) -> list[float]:
        try:
            return [stat(sample) for _, stat in _PROFILE_STATISTICS]
        except ValueError as exc:
            position, channel, radius = key
            raise ValueError(
                f"{exc} (position {position}, channel {channel}, radius {radius} px)"
            ) from exc

    def profile_rows():
        for key, block in table.groupby(group_keys):
            position, channel, radius = cast("tuple[Any, Any, Any]", key)
            sample = _ProfileSample.of(block)
            yield (
                position,
                _position_number_or_none(position),
                channel,
                float(radius),
                float(radius) * pixel_size_um,
                *statistics(sample, (position, channel, radius)),
                int(sample.x.size),
                _first_level(block),
                _first_descriptor(block),
            )

    return pd.DataFrame(list(profile_rows()), columns=_PROFILE_COLUMNS)


def _position_number_or_none(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, str):
        s = value.strip()
        return _parse_position_index(s) if s else None
    try:
        v = float(value)  # ty: ignore[invalid-argument-type]
        return None if math.isnan(v) else int(v)
    except (TypeError, ValueError):
        return None


_NAN_KEY = object()


def _map_unique(series: pd.Series, fn: Any) -> pd.Series:
    """``series.apply(fn)`` evaluated once per distinct value (NaN included)."""
    lut: dict[Any, Any] = {}
    out = []
    for v in series.tolist():
        key = _NAN_KEY if v != v else v
        if key not in lut:
            lut[key] = fn(v)
        out.append(lut[key])
    return pd.Series(out, index=series.index)


def _resolved_positions(table: pd.DataFrame) -> pd.Series | None:
    """Each row's position NUMBER, from ``position_numeric`` if present else ``position``.

    Evaluated once per distinct value (a raw table runs to ~10⁸ rows). int64 when
    every row resolves — so the CSV says ``1``, never ``1.0`` — and an object
    column keeping ``None`` otherwise. ``None`` when the table names no position.
    """
    name = next(
        (c for c in ("position_numeric", "position") if c in table.columns), None
    )
    if name is None:
        return None
    resolved = _map_unique(table[name], _position_number_or_none)
    unresolved = resolved.isna()
    if unresolved.any():
        # pandas turns [1, None] into float [1.0, NaN]; keep the ints and the None.
        return pd.Series(
            [
                None if gap else int(v)
                for v, gap in zip(resolved, unresolved, strict=True)
            ],
            index=table.index,
            dtype=object,
        )
    return resolved.astype(np.int64)


def _levels_from_positions(
    positions: pd.Series | None, level_map: dict[str, Any]
) -> pd.Series | float:
    """The CURRENT level of each row — the one level door for both tables.

    The scalar NaN when the map is empty (an ungrouped experiment) or no position
    is known; otherwise each row's ``_level_at_position``, with the dtype pandas
    infers from the values (float64 on a numeric axis, text kept as text).
    """
    if not level_map or positions is None:
        return math.nan
    return _map_unique(positions, lambda p: _level_at_position(p, level_map))


def _annotate_radius_table(
    table: pd.DataFrame,
    level_map: dict[str, Any],
    pixel_size_um: float = _DEFAULT_PIXEL_TO_MICRON,
) -> pd.DataFrame:
    """Normalise a raw OR correlations table for writing and reading: one door.

    On a copy, sets ``circle_radius`` (px, float64; from ``circle_radius_microns``
    on a pre-px table), ``circle_radius_microns`` = ``circle_radius ×
    pixel_size_um`` (always recomputed, in that operand order — the CSV's last
    bit depends on it), ``position_numeric`` and ``level``. ``level`` always comes
    from the CURRENT map, never from what the table was measured with — on the
    reuse path that is the fix for old raw levels mixed with newly resolved ones. Existing columns keep their places;
    new ones are appended. An empty table is returned as is; a non-positive pixel
    size raises (``_build_settings`` has already divided by it, so it never does).
    """
    if table.empty:
        return table
    if pixel_size_um <= 0:
        raise ValueError(f"pixel size must be positive, got {pixel_size_um!r} µm/px")
    out = table.copy()
    if "circle_radius" in out.columns:
        out["circle_radius"] = out["circle_radius"].astype(np.float64)
    elif (
        "circle_radius_microns" in out.columns
    ):  # back-compat: (2026-10-16) pre-px table
        out["circle_radius"] = (
            out["circle_radius_microns"].astype(np.float64) / pixel_size_um
        )
    else:  # back-compat: (2026-10-16) no radius recorded at all
        out["circle_radius"] = math.nan
    out["circle_radius_microns"] = out["circle_radius"] * pixel_size_um
    positions = _resolved_positions(out)
    if positions is not None:
        out["position_numeric"] = positions
    out["level"] = _levels_from_positions(positions, level_map)
    return out


def _apply_current_levels(df: pd.DataFrame, level_map: dict[str, Any]) -> None:
    """Overwrite ``level`` IN PLACE from each row's position under ``level_map``.

    The same derivation ``_annotate_radius_table`` applies (one door,
    ``_levels_from_positions``), so the REUSE path can apply it to a raw CSV that
    was measured under a different map.
    A raw table persists the levels it was measured with. Without this the
    conditions were built from OLD groups while the correlation rows and every
    row actually loaded carried NEW ones, and a manual lookup matched nothing. A moved level no longer reaches a reuse at all: the split
    re-measures (`_moved_level_positions`), so on every path the
    table was written from this same map and this is a no-op kept as a guard.
    """
    positions = _resolved_positions(df)
    if positions is None:
        return
    df["level"] = _levels_from_positions(positions, level_map)


def _moved_level_positions(table: pd.DataFrame, level_map: dict[str, Any]) -> list[str]:
    """The positions (``PosNN``) whose persisted ``level`` is not ``level_map``'s now.

    The one detector of a grouping map that changed since a sweep was measured: the reuse decision (`_sweep_reuse_decision`, so run and
    ``preview_resume`` alike), the verifier and `_scan_measurement_index` all ask
    it. Levels compare through ``_cm_key``, so ``12`` / ``12.0`` / ``"12"`` are one
    level and a text level is its own. A map added or removed is a move (NaN
    against a level). A table naming no position has nothing to re-derive from
    and moves nothing (a pre-provenance CSV).
    """
    positions = _resolved_positions(table)
    if positions is None or table.empty:
        return []
    unknown = pd.Series([None] * len(table), index=table.index, dtype=object)
    before = table["level"].map(_cm_key) if "level" in table.columns else unknown
    current = _levels_from_positions(positions, level_map)
    after = current.map(_cm_key) if isinstance(current, pd.Series) else unknown
    moved = {
        int(pos)
        for pos, old, new in zip(positions, before, after, strict=True)
        if pos is not None and old != new
    }
    return [position_name(pos) for pos in sorted(moved)]


def _levels_moved_since_measured(
    corr_path: Path, level_map: dict[str, Any]
) -> list[str]:
    """`_moved_level_positions` over a split's correlations CSV.

    The correlations table, not the raw one: it is written in the same recompute
    block as the raw CSV from the same map, both are the outputs one record
    certifies, and it is a row per (position, channel, radius) where the raw
    table runs to 16 GB, so ``friendchip plan`` and the verifier can ask too.
    Reads three columns, ``level`` as the text written: pandas' own inference
    turns a level named ``NA``, ``None`` or ``True`` into NaN or a bool, which
    then never equals the map's text and re-measured every run (``_cm_key`` does
    the numeric normalisation). An unreadable table raises, as the reuse read did.
    """
    wanted = {"position", "position_numeric", "level"}
    table = pd.read_csv(
        corr_path,
        usecols=lambda c: c in wanted,
        dtype={"level": str},
        keep_default_na=False,
    )
    return _moved_level_positions(table, level_map)


def _moved_levels_reason(moved: Sequence[str]) -> str:
    """The one sentence run, plan and verify give for a moved grouping map."""
    shown = ", ".join(moved[:10]) + (", ..." if len(moved) > 10 else "")
    return (
        "the grouping map changed since the sweep was measured, for "
        f"{len(moved)} position(s): {shown}"
    )


# ---------------------------------------------------------------------------
# Plotting
# ---------------------------------------------------------------------------


def _other_channel(channel_meta: Mapping[str, Any], channel: Any) -> str:
    """The OTHER channel in a two-channel meta mapping, or a generic word.

    Only a fallback: `channel_meta` normally carries an explicit
    `partner_label`. It used to read `"mCherry" if channel == "GFP" else "GFP"`,
    which names a strain this experiment may not have — and a
    legend is not [INV-22]-checked, so nothing would catch it.
    """
    others = [name for name in channel_meta if str(name) != str(channel)]
    return str(others[0]) if len(others) == 1 else "partner"


def _sparse_gate_for_split(
    cache: dict[str, SparseChannelPairs],
    analysis_dir: Path,
    split_token: str,
    gate: ReplicateGate,
) -> SparseChannelPairs:
    """The sparse-channel verdict for one split, decided ONCE —
    the declared exclusions ride in its pairs.

    The sweep and partner_effect both ask; ``cache`` makes it one answer, logged
    once. ``analysis_dir`` is the PRODUCTION ``Growth_rates_analysis/`` in test
    mode too: the inputs here are the production lineage tables, and a test-mode
    ``growth_data.csv`` covers growth_analysis's own test positions, not
    necessarily these (decided with the lineage-table sparse gate).
    """
    if split_token not in cache:
        sparse = sparse_channel_pairs(analysis_dir, split_token, gate)
        if sparse.verdict.dropped:
            logger.warning(
                "Radius, %s: left %d sparse position/channel(s) out of the "
                "per-level statistics (%s): %s",
                split_log_phrase(split_token),
                len(sparse.verdict.dropped),
                sparse.verdict.reason,
                ", ".join(sparse.verdict.dropped),
            )
        # The count that could not run and the partner's count:
        # logged here once, reported by `_sparse_report` from the same cached verdict.
        note_sparse(
            logger,
            f"Radius, {split_log_phrase(split_token)}",
            split_token,
            sparse.verdict,
            {},
        )
        report_coupled(
            logger,
            f"Radius, {split_log_phrase(split_token)}",
            split_token,
            sparse.verdict,
            {},
            {},
        )
        cache[split_token] = sparse
    return cache[split_token]


def _sparse_report(
    cache: Mapping[str, SparseChannelPairs],
) -> tuple[dict[str, list[str]], dict[str, str], dict[str, list[str]]]:
    """``(details["sparse_excluded"], details["sparse_gate_notes"],
    details["coupled_excluded"])`` by split."""
    excluded: dict[str, list[str]] = {}
    notes: dict[str, str] = {}
    coupled: dict[str, list[str]] = {}
    for token, sparse in cache.items():
        label = describe_split_token(token) or "root"
        if sparse.verdict.dropped:
            excluded[label] = list(sparse.verdict.dropped)
        if sparse.verdict.coupled:
            coupled[label] = list(sparse.verdict.coupled)
        # Logged once per split when the cache filled (`note_sparse`,
        # `report_coupled`).
        note_sparse(None, "", label, sparse.verdict, notes)
        note_coupling(None, "", label, sparse.verdict, notes)
    return excluded, notes, coupled


def _log_emptied_levels(full: pd.DataFrame, gated: pd.DataFrame, what: str) -> None:
    """Name each (channel, level) the gate left with NO position — it then has no
    curve or row, which must be said rather than look like missing data."""
    if full is None or full.empty or not {"channel", "level"} <= set(full.columns):
        return

    def _groups(frame: pd.DataFrame) -> set[tuple[str, str]]:
        if frame is None or frame.empty:
            return set()
        return {
            (str(c), level_label(lv, prefix=""))
            for c, lv in zip(frame["channel"], frame["level"], strict=True)
            if lv == lv  # NaN check
        }

    emptied = sorted(_groups(full) - _groups(gated))
    if emptied:
        logger.warning(
            "%s: no non-sparse position left for %s — no level curve/row drawn there.",
            what,
            ", ".join(f"{c} {lv}" for c, lv in emptied),
        )


@dataclass(frozen=True)
class _CurveStyle:
    """How one profile curve is drawn: a level's curve, or the ungrouped one."""

    line_width: float
    alpha: float
    edge_width: float
    mark_peak: bool


_LEVEL_CURVE = _CurveStyle(line_width=1.6, alpha=0.9, edge_width=0.6, mark_peak=True)
_UNGROUPED_CURVE = _CurveStyle(
    line_width=1.4, alpha=0.6, edge_width=0.5, mark_peak=False
)


def _draw_profile_curve(
    ax: Any,
    rows: pd.DataFrame,
    metric: str,
    colour: Any,
    marker: str,
    style: _CurveStyle,
) -> bool:
    """Mean ± 95% CI of ``metric`` across positions vs radius; True if drawn.

    Positions are the replicates: per radius, the mean, sample SD and count of
    the positions' values give ``_ci95_across_positions``' half-width. A level
    curve also re-draws its FIRST maximum larger.
    """
    by_radius = (
        rows.groupby(["circle_radius", "circle_radius_microns"])
        .agg(
            mean=(metric, "mean"),
            sd=(metric, "std"),
            positions=(metric, "count"),
            cells=("n_cells", "sum"),
        )
        .reset_index()
        .sort_values("circle_radius_microns")
    )
    means = by_radius["mean"].to_numpy(dtype=float)
    if not np.isfinite(means).any():
        return False
    radii_um = by_radius["circle_radius_microns"].to_numpy(dtype=float)
    ax.plot(
        radii_um, means, color=colour, linewidth=style.line_width, alpha=style.alpha
    )
    half_width = _ci95_across_positions(by_radius["sd"], by_radius["positions"])
    if np.isfinite(half_width).any():
        ax.errorbar(
            radii_um,
            means,
            yerr=half_width,
            fmt="none",
            ecolor=colour,
            elinewidth=1.0,
            capsize=3,
            alpha=style.alpha,
            zorder=2,
        )
    # Default collection z-order (1): the line and bars pass OVER the small markers.
    ax.scatter(
        radii_um,
        means,
        marker=marker,
        color=colour,
        edgecolors="black",
        linewidths=style.edge_width,
        alpha=style.alpha,
    )
    if style.mark_peak:
        # A separate, fully opaque 70 pt² collection on top (default edge width),
        # at the first maximum (NaN skipped; a tie goes to the smallest radius).
        top = int(np.nanargmax(means))
        ax.scatter(
            [radii_um[top]],
            [means[top]],
            s=70,
            marker=marker,
            color=colour,
            edgecolors="black",
            zorder=6,
        )
    return True


def _sorted_levels(rows: pd.DataFrame) -> list[Any]:
    """Distinct non-missing levels, sorted; first-seen order if they cannot be."""
    if "level" not in rows.columns:
        return []
    seen = list(dict.fromkeys(rows["level"].dropna().tolist()))
    try:
        return sorted(seen)
    except TypeError:  # a mixed text/number set (refused upstream by coverage)
        return seen


#: The profiles `_plot_radius_profile` writes over the whole disk, for `key_plots` and the
#: verifier. A name ends in the scope and the split, not in ``_radius``.
_RADIUS_PROFILE_GLOB = "*_correlation_radius*.png"


def _plot_radius_profile(
    corr_df: pd.DataFrame,
    output_dir: Path,
    prefix: str,
    channel_meta: dict[str, dict[str, str]],
    corr_col: str = "spearman_corr",
    y_label: str = "Spearman correlation",
    out_suffix: str = "spearman_correlation_radius",
    *,
    run_suffix: str = "",
    xlabel: str = "Neighbourhood radius (µm)",
) -> None:
    """One figure per channel: ``corr_col`` vs neighbourhood radius, per level.

    Levels are coloured by rank (``level_colours``) and also told apart by
    marker; the channel is named in the title. The legend names each level by its
    bare text, never with a factor prefix — these views do not bind the axis. An
    experiment with no level gets one unlabelled curve in the channel's colour. A
    channel with nothing drawable writes no file.
    """
    if corr_df.empty or corr_col not in corr_df.columns:
        return
    for channel in sorted(corr_df["channel"].dropna().unique()):
        rows = corr_df[corr_df["channel"] == channel]
        if str(channel) in channel_meta:
            meta: Mapping[str, Any] = channel_meta[str(channel)]
            partner_name = meta.get("partner_label") or _other_channel(
                channel_meta, channel
            )
        else:
            meta, partner_name = {}, "partner"
        display = meta.get("label") or str(channel)
        own_colour = meta.get("color")

        levels = _sorted_levels(rows)
        fig, ax = plt.subplots(figsize=(8, 6))
        handles: list[Line2D] = []
        drew = False
        if levels:
            colours = level_colours(levels)
            for i, lvl in enumerate(levels):
                colour = colours[lvl]
                marker = MARKER_STYLE_CYCLE[i % len(MARKER_STYLE_CYCLE)]
                if _draw_profile_curve(
                    ax,
                    rows[rows["level"] == lvl],
                    corr_col,
                    colour,
                    marker,
                    _LEVEL_CURVE,
                ):
                    drew = True
                    handles.append(
                        Line2D(
                            [0],
                            [0],
                            color=colour,
                            marker=marker,
                            linewidth=1.6,
                            markersize=6,
                            label=level_label(lvl, prefix=""),
                        )
                    )
        elif not rows.empty:
            drew = _draw_profile_curve(
                ax,
                rows,
                corr_col,
                own_colour if own_colour else "gray",
                "o",
                _UNGROUPED_CURVE,
            )
        if not drew:
            plt.close(fig)
            continue
        ax.axhline(0.0, color="black", linewidth=0.8, linestyle="--", alpha=0.6)
        _apply_plot_style(
            ax,
            xlabel=xlabel,
            ylabel=f"{y_label} (mean ± 95% CI)",
            title=f"{display} growth vs {partner_name} fraction",
        )
        if handles:
            ax.legend(handles=handles, loc="best", fontsize=9, ncol=2)
        fig.tight_layout()
        out_path = apply_suffix_to_path(
            output_dir / f"{prefix}_{channel}_{out_suffix}.png", run_suffix
        )
        _save_figure_atomic(fig, out_path, dpi=PLOT_DPI)
        plt.close(fig)
        logger.info("Saved %s radius profile to %s", corr_col, out_path)


# ---------------------------------------------------------------------------
# Phase A1 — annulus-resolved interaction range (the peak radius)
# ---------------------------------------------------------------------------


def _perimeter_range_table(
    profiles: pd.DataFrame,
    *,
    min_peak_correlation: float = DEFAULT_MIN_PEAK_CORRELATION,
) -> pd.DataFrame:
    """The REPORTED interaction range per (channel, level), from the perimeter profile.

    Dal Co et al.'s estimator (`_perimeter_profile_rows`): the mean Spearman over the
    positions at each distance, and the distance where that mean is highest, read
    exactly as the ring's peak is (`_interaction_range_table`) so the two are read the
    same way — at least `MIN_PEAK_POSITIONS` positions, and above
    ``min_peak_correlation``, or the range is NaN and the status says why.

    The range describes how far the partner's share still goes with growth. It is not a
    diffusion length: `interaction_model`'s screening length answers that.
    A single experiment's range is loose — its 95% interval is about 0.8 of its own
    value — so quote a mean over acquisitions.

    Args:
        profiles: The per-position profiles, with ``spearman_perimeter`` and
            ``distance_microns``; without them the table is empty.
        min_peak_correlation: The mean correlation a group's range must exceed.
    """
    if profiles.empty or "spearman_perimeter" not in profiles.columns:
        return pd.DataFrame()
    has_level = "level" in profiles.columns and not profiles["level"].isna().all()
    records: list[dict[str, Any]] = []
    for channel in sorted(profiles["channel"].dropna().unique()):
        ch_df = profiles[profiles["channel"] == channel]
        groups = (
            [
                (c, ch_df[ch_df["level"] == c])
                for c in sorted(ch_df["level"].dropna().unique())
            ]
            if has_level
            else [(math.nan, ch_df)]
        )
        for level, grp in groups:
            prof = (
                grp.dropna(subset=["spearman_perimeter"])
                .groupby("distance_microns", as_index=False)
                .agg(
                    corr=("spearman_perimeter", "mean"),
                    n_positions=("position_numeric", "nunique"),
                    cells=("n_cells", "sum"),
                )
                .sort_values("distance_microns")
            )
            if prof.empty:
                continue
            distances = prof["distance_microns"].to_numpy(dtype=float)
            signed = prof["corr"].to_numpy(dtype=float)
            n_pos = prof["n_positions"].to_numpy(dtype=int)
            eligible = (n_pos >= MIN_PEAK_POSITIONS) & np.isfinite(signed)
            best = math.nan
            best_rho = math.nan
            n_at = 0
            if not eligible.any():
                status = "too_few_positions"
            else:
                top = int(np.argmax(np.where(eligible, signed, -np.inf)))
                if signed[top] > min_peak_correlation:
                    status = "ok"
                    best = float(distances[top])
                    best_rho = float(signed[top])
                    n_at = int(n_pos[top])
                else:
                    status = "no_positive_peak"
            records.append(
                {
                    "channel": channel,
                    "level": level,
                    INTERACTION_RANGE_COLUMN: best,
                    "interaction_range_spearman": best_rho,
                    "interaction_range_status": status,
                    "interaction_range_n_positions": n_at,
                    "interaction_range_n_cells": int(prof["cells"].max()),
                }
            )
    return pd.DataFrame(records)


def _merge_range_tables(ring: pd.DataFrame, perimeter: pd.DataFrame) -> pd.DataFrame:
    """One table: the reported interaction range and the ring's peak, side by side.

    Outer on (channel, level), so a group only one estimator produced stays visible.
    """
    if perimeter.empty:
        return ring
    if ring.empty:
        return perimeter
    keys = [
        k for k in ("channel", "level") if k in ring.columns and k in perimeter.columns
    ]
    if not keys:
        return ring
    left, right = ring.copy(), perimeter.copy()
    for frame in (left, right):
        if "level" in frame.columns:
            frame["_key"] = frame["level"].map(_cm_key)
    on = ["channel", "_key"] if "_key" in left.columns else ["channel"]
    # The right's own level label is kept through the join, so a group only the
    # reported estimator measured still names its level, the rule the ℓ_s
    # cross-check follows. Where both sides have one they denote
    # the same level, matched on `_cm_key`, and the ring's spelling wins.
    right = right.rename(columns={"level": "_level_right"})
    merged = left.merge(right, on=on, how="outer")
    if "_level_right" in merged.columns:
        merged["level"] = (
            merged["level"].where(merged["level"].notna(), merged["_level_right"])
            if "level" in merged.columns
            else merged["_level_right"]
        )
    return merged.drop(columns=["_key", "_level_right"], errors="ignore")


def _interaction_range_table(
    corr_df: pd.DataFrame,
    *,
    min_peak_correlation: float = DEFAULT_MIN_PEAK_CORRELATION,
) -> pd.DataFrame:
    """Interaction-range summary per (channel, level) from the annulus profile (A1).

    The profile is the mean ``spearman_annulus`` over positions, the replicates, at each
    shell radius. It is summarised in two ways:

    * ``peak_radius_microns``: the radius of the most POSITIVE mean correlation, over
      the radii that at least ``MIN_PEAK_POSITIONS`` positions measured. The correlation
      must exceed ``min_peak_correlation``; otherwise the radius is NaN and
      ``peak_status`` names why.
    * ``weighted_mean_radius_microns``: Σ r|corr| / Σ|corr|, over every radius.

    The peak describes the arrangement of the cells. It is not a measurement of
    ``interaction_model``'s ℓ_s. The exponential decay length ξ is retired
    and is not fitted here.

    Args:
        corr_df: The correlations table, one row per (position, channel, level,
            radius), with ``spearman_annulus``; without that column the table is
            empty.
        min_peak_correlation: The mean annulus correlation a group's peak must
            exceed, or the group has no peak.
    """
    if corr_df.empty or "spearman_annulus" not in corr_df.columns:
        return pd.DataFrame()
    has_cm = "level" in corr_df.columns and not corr_df["level"].isna().all()
    records: list[dict[str, Any]] = []
    for channel in sorted(corr_df["channel"].dropna().unique()):
        ch_df = corr_df[corr_df["channel"] == channel]
        if has_cm:
            groups = [
                (c, ch_df[ch_df["level"] == c])
                for c in sorted(ch_df["level"].dropna().unique())
            ]
        else:
            groups = [(math.nan, ch_df)]
        for cm_value, grp in groups:
            prof = (
                grp.dropna(subset=["spearman_annulus"])
                .groupby("circle_radius_microns", as_index=False)
                .agg(
                    corr=("spearman_annulus", "mean"),
                    n_positions=("position_numeric", "nunique"),
                )
                .sort_values("circle_radius_microns")
            )
            if prof.empty:
                continue
            radii_um = prof["circle_radius_microns"].to_numpy(dtype=float)
            signed = prof["corr"].to_numpy(dtype=float)
            n_pos = prof["n_positions"].to_numpy(dtype=int)
            magnitude = np.abs(signed)
            eligible = (n_pos >= MIN_PEAK_POSITIONS) & np.isfinite(signed)
            peak_radius = peak_rho = math.nan
            n_at_peak = 0
            if not eligible.any():
                peak_status = "too_few_positions"
            else:
                peak_idx = int(np.argmax(np.where(eligible, signed, -np.inf)))
                if signed[peak_idx] > min_peak_correlation:
                    peak_status = "ok"
                    peak_radius = float(radii_um[peak_idx])
                    peak_rho = float(signed[peak_idx])
                    n_at_peak = int(n_pos[peak_idx])
                else:
                    peak_status = "no_positive_peak"
            mag_sum = float(np.sum(magnitude))
            weighted_mean = (
                float(np.sum(radii_um * magnitude) / mag_sum)
                if mag_sum > 0
                else math.nan
            )
            records.append(
                {
                    "channel": channel,
                    "level": cm_value,
                    "n_radii": int(prof.shape[0]),
                    "n_positions": int(prof["n_positions"].max()),
                    "peak_radius_microns": peak_radius,
                    "peak_spearman_annulus": peak_rho,
                    "peak_status": peak_status,
                    "n_positions_at_peak": n_at_peak,
                    "weighted_mean_radius_microns": weighted_mean,
                }
            )
    return pd.DataFrame(records)


# ---------------------------------------------------------------------------
# Interaction-distance restructure — per (channel, Cm) radius resolution
# ---------------------------------------------------------------------------

# radius_source tokens recorded in every manifest + the aggregated index, so each
# movie / density panel self-documents how its interaction radius was chosen.
# back-compat: (2026-10-16) the VALUE stays "lambda" though the quantity
# is now named ξ — it is written into every manifest.json on disk, and the constant
# carries the real name.
RADIUS_SOURCE_CORR_LENGTH = "lambda"
RADIUS_SOURCE_PEAK = "peak"
RADIUS_SOURCE_MANUAL = "manual"
#: No radius could be measured for this group. A row is still written so the
#: refusal is *stated* — an omitted row is indistinguishable from a group that was
#: never present, and in `growth_radius_movies` it would silently borrow another
#: level's radius via the any-level fallback.
RADIUS_SOURCE_REFUSED = "refused"
#: The derived distance condition, RETIRED (decision 1): distances
#: are the configured `distances_microns` only. A bundle an earlier run wrote
#: under this name is removed by `_retire_auto_condition`.
AUTO_CONDITION = "auto"


@dataclass
class _ResolvedRadius:
    """One group's interaction radius, or a stated refusal.

    A refusal carries ``radius_microns == 0.0`` and ``radius_source ==
    RADIUS_SOURCE_REFUSED``. Zero rather than NaN is deliberate: every consumer
    already skips a non-positive radius (``rr.radius_microns <= 0``), while
    ``nan <= 0`` is False and would sail straight through those guards.
    """

    channel: str
    cm_concentration: float | None
    radius_microns: float
    radius_source: str
    fit_r_squared: float
    refusal_reason: str = ""

    @property
    def is_refused(self) -> bool:
        return self.radius_source == RADIUS_SOURCE_REFUSED or self.radius_microns <= 0.0


#: The level→dict-key normaliser now lives in `_helpers.factors` (`level_key`).
#: It was defined here AND in growth_radius_movies, and only this copy was fixed
#: for categorical levels — so the movies collapsed every level into one bucket
#: while the manifest beside them listed six. One door, no second copy.
_cm_key = level_key


def _plot_partner_growth_hexbin(
    df: pd.DataFrame,
    density_dir: Path,
    channel: str,
    channel_label: str,
    level: Any,
    target_radius_microns: float,
    line_color: Any,
    axis: GroupAxis | None = None,
    *,
    run_suffix: str = _SCOPE_SUFFIX,
) -> None:
    """Partner fraction × growth hexbin for one (channel, level) at its radius.

    With an OLS line and the Spearman coefficient (Pearson of average ranks).
    Nothing is drawn for an empty group or a constant axis. The channel name goes
    into the filename as given; the level token comes from ``axis_slug`` /
    ``factor_token``, never a hard-coded factor name.
    """
    if df.empty:
        return
    xs = df["partner_fraction"].to_numpy(dtype=float)
    ys = df["growth_rate"].to_numpy(dtype=float)
    if _degenerate(xs) or _degenerate(ys):
        return
    # The level part of the title and filename, decided by `level_key`: missing →
    # no title line and `ungrouped` (no axis slug); numeric → `<axis> <v>` and
    # `<slug>_<v>` with "." → "_"; text → the bare level and `<slug>_<token>`.
    title = f"{channel_label} at {target_radius_microns:g} µm"
    key = _cm_key(level)
    if key is None:
        level_token = "ungrouped"
    else:
        # A level as its own axis names it (`level_text`), a numeric one under
        # the axis's label: the factor's column name ("Antibiotic_uM 12") is not
        # a title. Cm: "Cm 12"; a text level: itself; no bound axis:
        # the bare level, never a guessed "Cm".
        named = (
            level_text(level, axis)
            if axis is not None
            else level_label(level, prefix="")
        )
        if axis is not None and not isinstance(key, str) and axis_slug(axis) != "cm":
            named = f"{axis_label(axis)}: {named}"
        title += "\n" + named  # newline: a strain pairing does not fit on one line
        level_part = (
            factor_token(level)
            if isinstance(key, str)
            else level_label(level, prefix="").replace(".", "_")
        )
        level_token = f"{axis_slug(axis)}_{level_part}"

    fig, ax = plt.subplots(figsize=(6, 5))
    bins = ax.hexbin(xs, ys, gridsize=60, cmap="viridis", mincnt=1)
    fig.colorbar(bins, ax=ax).set_label("Counts")
    slope, intercept = np.polyfit(xs, ys, 1)
    fit_x = np.linspace(float(xs.min()), float(xs.max()), 200)
    ax.plot(
        fit_x,
        slope * fit_x + intercept,
        color=line_color,
        linewidth=2,
        label="Linear fit",
    )
    rho = (
        pd.Series(xs).rank(method="average").corr(pd.Series(ys).rank(method="average"))
    )
    ax.text(
        0.02,
        0.98,
        f"Spearman r = {rho:.2f}",
        transform=ax.transAxes,
        ha="left",
        va="top",
        fontsize=9,
        bbox={
            "boxstyle": "round",
            "facecolor": "white",
            "alpha": 0.7,
            "linewidth": 0.5,
        },
    )
    _apply_plot_style(
        ax,
        xlabel="Partner fraction",
        ylabel="Growth rate (h⁻¹)",
        y_from_zero=True,
        title=title,
    )
    # Opaque and on top: through the default translucent frame a hexagon behind
    # it read as an unlabelled legend handle.
    ax.legend(loc="upper right", fontsize=9, framealpha=1.0).set_zorder(5)
    fig.tight_layout()
    out_path = density_dir / (
        f"partner_growth_density_{channel}_{level_token}"
        f"_radius{int(round(target_radius_microns))}{run_suffix}.png"
    )
    _save_figure_atomic(fig, out_path, dpi=PLOT_DPI)
    plt.close(fig)
    logger.info("Saved partner-growth hexbin (n=%d) to %s", len(xs), out_path)


def _snap_to_measured_radius(
    measurement_df: pd.DataFrame, target_radius_microns: float, tolerance: float
) -> float | None:
    """Nearest measured radius (µm) to the target, or None if none within tolerance."""
    if "circle_radius_microns" not in measurement_df.columns:
        return None
    radii = measurement_df["circle_radius_microns"].dropna().to_numpy(dtype=float)
    if radii.size == 0:
        return None
    unique = np.unique(radii)
    nearest = float(unique[np.argmin(np.abs(unique - target_radius_microns))])
    return nearest if abs(nearest - target_radius_microns) <= tolerance else None


# ---------------------------------------------------------------------------
# Phase A2 — point-pattern neighbourhood analytics (centroid based)
# ---------------------------------------------------------------------------

# Distance-INDEPENDENT neighbour outputs (computed once in the worker, emitted at
# the radius_analysis/ base): A2 nearest-donor (radius-free).
_BASE_NEIGHBOUR_KEYS = ("nearest_donor_corr", "nearest_donor_curve")


def _clean_channel_points(df: pd.DataFrame) -> pd.DataFrame:
    """frame, trackID, x, y, growth (signed sliding window) — finite rows only."""
    cols = ["frame", "trackID", "x", "y", "growth"]
    if df.empty:
        return pd.DataFrame(columns=cols)
    out = df.copy()
    out["growth"] = pd.to_numeric(
        out["growth_rate_sliding_window"], errors="coerce"
    ).replace([np.inf, -np.inf], np.nan)
    out = out.dropna(subset=["frame", "trackID", "x", "y", "growth"])
    if out.empty:
        return pd.DataFrame(columns=cols)
    out["frame"] = out["frame"].astype(int)
    out["trackID"] = out["trackID"].astype(int)
    return out[cols]


def _compute_neighbourhood_extras(
    chan_a_df: pd.DataFrame,
    chan_b_df: pd.DataFrame,
    *,
    pair: tuple[str, str],
    position_id: str,
    position_numeric: int | None,
    level: float | None,
    pixel_size_um: float,
    max_distance_px: float,
    frame_stride: int,
    split_descriptor: str | None,
) -> dict[str, pd.DataFrame]:
    """Distance-INDEPENDENT point-pattern analytics (A2), computed once.

    Returns a dict of compact per-position DataFrames (each may be empty), merged
    across positions in the main thread and emitted at the ``radius_analysis/`` base:

      nearest_donor_corr  — A2: corr(nearest opposite-channel distance, growth)
      nearest_donor_curve — A2: binned growth vs donor distance (the profile), on
                            a grid from 0 to ``max_distance_px``

    Radius-free (distance-to-nearest), so it does not change with the selected
    interaction radius → base, not per condition. Computed over every
    ``frame_stride``-th frame so the cost stays bounded. Best-effort — empty frames
    on a missing channel.
    """
    from scipy.spatial import KDTree

    cg = _clean_channel_points(chan_a_df)
    cm = _clean_channel_points(chan_b_df)
    if cg.empty and cm.empty:
        return {}
    chans: dict[str, pd.DataFrame] = {pair[0]: cg, pair[1]: cm}
    frames = sorted(set(cg["frame"]).union(set(cm["frame"])))
    stride = max(1, int(frame_stride))
    sampled = frames[::stride]
    px = pixel_size_um if pixel_size_um > 0 else 1.0

    a2_dist: dict[str, list[np.ndarray]] = {name: [] for name in pair}
    a2_growth: dict[str, list[np.ndarray]] = {name: [] for name in pair}
    # A2's distance grid, in MICRONS, to the widest swept radius.
    a2_edges = np.linspace(0.0, max(max_distance_px * px, 1.0), _A2_DISTANCE_BINS + 1)
    for frame in sampled:
        pts = {name: df[df["frame"] == frame] for name, df in chans.items()}
        coords = {name: p[["x", "y"]].to_numpy(dtype=float) for name, p in pts.items()}
        growth = {name: p["growth"].to_numpy(dtype=float) for name, p in pts.items()}
        trees = {
            name: (KDTree(coords[name]) if len(coords[name]) else None)
            for name in chans
        }

        for focal, partner in ((pair[0], pair[1]), (pair[1], pair[0])):
            fc = coords[focal]
            fg = growth[focal]
            if len(fc) == 0:
                continue
            partner_tree = trees[partner]
            # A2 — nearest opposite-channel (donor) distance, in microns.
            if partner_tree is not None:
                d, _ = partner_tree.query(fc, k=1)
                a2_dist[focal].append(np.asarray(d, dtype=float) * px)
                a2_growth[focal].append(fg)

    base = {
        "position": position_id,
        "position_numeric": position_numeric,
        "level": level,
        "split_descriptor": split_descriptor,
    }

    # ---- A2 assembly ----
    a2_corr_rows: list[dict[str, Any]] = []
    a2_curve_rows: list[dict[str, Any]] = []
    for ch in pair:
        if not a2_dist[ch]:
            continue
        dist = np.concatenate(a2_dist[ch])
        gro = np.concatenate(a2_growth[ch])
        sp, pe, n = _spearman_pearson(dist, gro)
        a2_corr_rows.append(
            {**base, "channel": ch, "spearman": sp, "pearson": pe, "n_cells": n}
        )
        valid = np.isfinite(dist) & np.isfinite(gro)
        dv, gv = dist[valid], gro[valid]
        if dv.size:
            # Shared FIXED edges (see _A2_DISTANCE_BINS) so a bin means the same
            # physical interval in every position — which is what lets the plot
            # treat positions as replicates within it. Index `_A2_DISTANCE_BINS`
            # is the open `[max, ∞)` tail.
            edges = a2_edges
            idx = np.digitize(dv, edges) - 1
            idx = np.clip(idx, 0, _A2_DISTANCE_BINS)
            for b in range(_A2_DISTANCE_BINS + 1):
                m = idx == b
                if not m.any():
                    continue
                open_tail = b >= _A2_DISTANCE_BINS
                lo = float(edges[b] if not open_tail else edges[-1])
                hi = math.inf if open_tail else float(edges[b + 1])
                a2_curve_rows.append(
                    {
                        **base,
                        "channel": ch,
                        # The bin's provenance travels with its value: an open bin has
                        # no centre, and inventing one would put a "> 26 µm" mean on
                        # the curve at a distance nothing was measured at.
                        "distance_bin_lo_microns": lo,
                        "distance_bin_hi_microns": hi,
                        "distance_bin_microns": (
                            math.nan if open_tail else float((lo + hi) / 2)
                        ),
                        "mean_growth": float(gv[m].mean()),
                        "n": int(m.sum()),
                    }
                )

    return {
        "nearest_donor_corr": pd.DataFrame(a2_corr_rows),
        "nearest_donor_curve": pd.DataFrame(a2_curve_rows),
    }


def _ci_from_std(std: pd.Series, n: pd.Series) -> np.ndarray:
    """95% CI half-width from per-group std + count (positions as replicates)."""
    return _ci95_across_positions(std, n)


def _plot_nearest_donor(
    curve_df: pd.DataFrame,
    output_dir: Path,
    prefix: str,
    channel_meta: dict[str, dict[str, str]],
    *,
    run_suffix: str = "",
) -> None:
    """A2: growth vs nearest-donor distance (binned, mean ± 95% CI per dose).

    The error bar is across POSITIONS — the repo's agreed replicate unit — so
    each position contributes one value per bin before the mean is taken. That is only meaningful because the bins are now a FIXED
    physical grid shared by every position (``_A2_DISTANCE_BINS``): while each
    position quantile-binned its own distances, a "shared" bin was a coincidence
    of two midpoints agreeing, and the usual outcome was a curve of n=1 points
    with no CI at all.

    Rows from the open ``[max, ∞)`` tail bin have no centre and are not drawn;
    their counts stay in ``nearest_donor_curve.csv``.
    """
    if curve_df.empty:
        return
    curve_df = curve_df[
        np.isfinite(pd.to_numeric(curve_df["distance_bin_microns"], errors="coerce"))
    ]
    if curve_df.empty:
        return
    has_cm = "level" in curve_df.columns and not curve_df["level"].isna().all()
    # The bin identity is its INTERVAL where the producer states one; a table
    # written before the edges were emitted (or a hand-built fixture) falls back
    # to the centre, which is what it used to key on.
    bin_cols = [
        c
        for c in ("distance_bin_lo_microns", "distance_bin_hi_microns")
        if c in curve_df.columns
    ] or ["distance_bin_microns"]
    for channel in sorted(curve_df["channel"].dropna().unique()):
        ch_df = curve_df[curve_df["channel"] == channel]
        if ch_df.empty:
            continue
        meta = channel_meta.get(str(channel), {"label": str(channel)})
        ch_label = meta.get("label", str(channel)) or str(channel)
        fig, ax = plt.subplots(figsize=(7.5, 5.5))
        groups = sorted(ch_df["level"].dropna().unique()) if has_cm else [None]
        palette = matplotlib.colormaps["tab10"]
        colors = palette(np.linspace(0, 1, max(len(groups), 1)))
        plotted = False
        for idx, cm_value in enumerate(groups):
            sub = ch_df if cm_value is None else ch_df[ch_df["level"] == cm_value]
            if sub.empty:
                continue
            # One value per POSITION per bin first, then across positions. Without
            # this a position that contributed two rows to a bin would count twice
            # towards the replicate n.
            key = bin_cols + ["distance_bin_microns"]
            key = list(dict.fromkeys(key))
            per_pos_keys = key + (
                ["position_numeric"] if "position_numeric" in sub.columns else []
            )
            per_pos = sub.groupby(per_pos_keys, as_index=False, dropna=False)[
                "mean_growth"
            ].mean()
            agg = (
                per_pos.groupby(key, as_index=False, dropna=False)
                .agg(
                    mean=("mean_growth", "mean"),
                    std=("mean_growth", "std"),
                    n=("mean_growth", "count"),
                )
                .sort_values("distance_bin_microns")
            )
            if agg.empty:
                continue
            yerr = _ci_from_std(agg["std"], agg["n"])
            # `_level_title`, not `level_label`: the default prefix is "Cm",
            # which is wrong-looking English on a medium or strain axis, and a
            # LEGEND is not [INV-22]-checked, so nothing
            # would catch it.
            label = None if cm_value is None else _level_title(cm_value)
            # Explicit floats: a multi-key `groupby(dropna=False)` hands back the
            # key columns as object, and matplotlib then carries an object array
            # through to the artist.
            ax.errorbar(
                agg["distance_bin_microns"].to_numpy(dtype=float),
                agg["mean"].to_numpy(dtype=float),
                yerr=yerr,
                marker="o",
                markersize=4,
                linewidth=1.5,
                capsize=3,
                color=colors[idx],
                label=label,
                alpha=0.9,
            )
            plotted = True
        if not plotted:
            plt.close(fig)
            continue
        if has_cm:
            ax.legend(loc="best", fontsize=9, ncol=2)
        _apply_plot_style(
            ax,
            xlabel="Distance to nearest partner cell (µm)",
            ylabel="Growth rate (mean ± 95% CI across positions)",
            y_from_zero=True,
            title=f"{ch_label} growth vs nearest-donor distance",
        )
        fig.tight_layout()
        _save_figure_atomic(
            fig,
            apply_suffix_to_path(
                output_dir / f"{prefix}_{channel}_nearest_donor.png", run_suffix
            ),
            dpi=PLOT_DPI,
        )
        plt.close(fig)


def _level_title(level: Any) -> str:
    """Display text for one level, with NO factor prefix.

    ``level_label``'s default prefix is ``"Cm"``, which names the drug —
    correct-looking English on a medium or strain-pairing axis and refused by
    [INV-22] the moment it reaches ``_apply_plot_style``. These views do not
    carry the axis, so the bare level is the only text that is right on every
    axis.
    """
    if isinstance(level, float) and math.isnan(level):
        return "ungrouped"
    return level_label(level, prefix="")


def _perimeter_profile_table(
    extras_by_key: Mapping[str, list[pd.DataFrame]],
    path: Path,
    reuse_existing: bool,
    sparse_pairs: frozenset[tuple[int, str]] = frozenset(),
) -> pd.DataFrame:
    """The split's per-position profiles for the reported interaction range.

    Written per position, every row kept; the range table and the figure leave out the
    sparse (position, channel) pairs, as every other per-level view does. On a REUSE run
    the workers did not measure, so the table on disk is read back instead of being
    treated as one this run superseded.

    Args:
        extras_by_key: The workers' base extras, keyed by `PERIMETER_EXTRAS_KEY`.
        path: Where the profile table is written (and read back from on a reuse).
        reuse_existing: Whether this split reused its cached sweep.
        sparse_pairs: The (position, channel) pairs the gate leaves out.
    """
    frames = [
        f
        for f in extras_by_key.get(PERIMETER_EXTRAS_KEY, [])
        if f is not None and not f.empty
    ]
    if frames:
        table = pd.concat(frames, ignore_index=True)
        sort = [
            c for c in ("position_numeric", "channel", "distance_microns") if c in table
        ]
        if sort:
            table = table.sort_values(sort, ignore_index=True)
        save_csv_atomic(path, sort_for_output(table), index=False)
        logger.info("Saved the interaction-range profile to %s", path)
    elif reuse_existing and path.is_file():
        try:
            table = pd.read_csv(path)
        except (OSError, ValueError):
            return pd.DataFrame()
    else:
        _drop_superseded_table(path, "interaction-range profile")
        return pd.DataFrame()
    return without_sparse_pairs(table, sparse_pairs)


def _plot_perimeter_profile(
    profiles: pd.DataFrame,
    output_dir: Path,
    prefix: str,
    channel_meta: dict[str, dict[str, str]],
    *,
    run_suffix: str = "",
    min_peak_correlation: float = DEFAULT_MIN_PEAK_CORRELATION,
) -> None:
    """One figure per channel: the reported interaction range's profile, per level.

    Mean over positions with the 95% CI across them, the reported range marked. Drawn
    like the ring's profiles (`_plot_radius_profile`) so the two are read side by side.
    """
    if profiles.empty or "spearman_perimeter" not in profiles.columns:
        return
    frame = profiles.rename(
        columns={
            "distance_microns": "circle_radius_microns",
            "spearman_perimeter": "spearman_perimeter_profile",
        }
    )
    frame["circle_radius"] = frame["circle_radius_microns"]
    _plot_radius_profile(
        frame,
        output_dir,
        prefix,
        channel_meta,
        corr_col="spearman_perimeter_profile",
        y_label="Spearman correlation",
        # NOT `*_interaction_range*`: the retired ξ figure's clear-out glob
        # (`RETIRED_ANALYSES`) matches that and would delete this one.
        out_suffix="interaction_profile",
        run_suffix=run_suffix,
        xlabel="Distance from the cell (µm)",
    )


def _emit_base_neighbourhood_outputs(
    extras_by_key: dict[str, list[pd.DataFrame]],
    output_dir: Path,
    output_prefix: str,
    plot_prefix: str,
    run_suffix: str,
    channel_meta: dict[str, dict[str, str]],
    *,
    sparse_pairs: frozenset[tuple[int, str]] = frozenset(),
) -> dict[str, pd.DataFrame]:
    """A2 nearest-donor — distance-INDEPENDENT base.

    Merges the per-position frames from the workers, writes the CSVs, and draws the
    plots at ``radius_analysis/`` base. Returns the merged frames (for the index).
    The CSVs are per position and keep every row; the per-level figures leave out
    ``sparse_pairs``.
    """
    merged: dict[str, pd.DataFrame] = {}
    for key in _BASE_NEIGHBOUR_KEYS:
        frames = [
            f for f in extras_by_key.get(key, []) if f is not None and not f.empty
        ]
        merged[key] = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()

    csv_names = {
        "nearest_donor_corr": "nearest_donor",
        "nearest_donor_curve": "nearest_donor_curve",
    }
    for key, stem in csv_names.items():
        path = apply_suffix_to_path(
            output_dir / f"{output_prefix}_{stem}.csv", run_suffix
        )
        if not merged[key].empty:
            save_csv_atomic(path, sort_for_output(merged[key]), index=False)
            logger.info("Saved %s to %s", key, path)
        else:
            # The points WERE available (the caller only gets here on the
            # recompute path) and produced nothing, so any previous table here is
            # superseded, not merely unrefreshed.
            _drop_superseded_table(path, key)

    _plot_nearest_donor(
        without_sparse_pairs(merged["nearest_donor_curve"], sparse_pairs),
        output_dir,
        plot_prefix,
        channel_meta,
        run_suffix=run_suffix,
    )
    return merged


# ---------------------------------------------------------------------------
# Interaction-distance restructure — conditions (auto + manual) and the bundle
# ---------------------------------------------------------------------------


@dataclass
class _Condition:
    """One interaction-distance condition: a full distance-dependent bundle.

    ``lookup`` maps (channel, level) → the resolved radius for that group: under
    ``manual_<R>um``, the only condition built, the fixed R for every group. (The
    retired ``auto`` condition held a per-group radius, possibly a refusal of 0.0.)
    Each position carries exactly one level, so the per-(channel,
    level) radius maps cleanly to per-position-per-focal-channel.
    """

    name: str
    lookup: dict[tuple[str, float | None], _ResolvedRadius]


def _manual_condition_radii(distances_microns: Sequence[float] = ()) -> list[float]:
    """Fixed condition radii (µm): the configured ``distances_microns``.

    Deduplicated by CONDITION NAME rather than by value, because the name rounds to
    whole µm: 15.08 µm names `manual_15um` — the same directory 15.0 µm names. Two
    radii collapsing to one directory would have the second bundle overwrite the
    first; the first one listed wins. The superseded per-pixel ``configs`` list is
    converted into ``distances_microns`` by ``config.store.load_stage_config``, so it is not read here.
    """
    by_name: dict[str, float] = {}
    for um in distances_microns or ():
        try:
            value = float(um)
        except (TypeError, ValueError):
            continue
        if value > 0.0:
            by_name.setdefault(_manual_condition_name(value), round(value, 6))
    return sorted(by_name.values())


def _channel_cm_groups(raw_df: pd.DataFrame) -> list[tuple[str, float | None]]:
    """Distinct (channel, Cm) groups present in the raw measurement frame."""
    if raw_df.empty or "channel" not in raw_df.columns:
        return []
    has_cm = "level" in raw_df.columns
    groups: set[tuple[str, float | None]] = set()
    for _, row in (
        raw_df[["channel"] + (["level"] if has_cm else [])].drop_duplicates().iterrows()
    ):
        cm = _cm_key(row["level"]) if has_cm else None
        groups.add((str(row["channel"]), cm))
    return sorted(groups, key=lambda g: (g[0], -1.0 if g[1] is None else g[1]))


def _build_conditions(
    raw_df: pd.DataFrame,
    settings: _RadiusSettings,
) -> list[_Condition]:
    """One ``manual_<R>um`` per configured distance, every group at R.

    These are the question this analysis exists for — growth at R µm from the
    interface. The derived ``auto`` condition (a per-group radius from the
    ξ → peak ladder) is retired (decision 1); the peak table it
    read stays, as a RESULT (``interaction_range``).
    """
    groups = _channel_cm_groups(raw_df)
    return [
        _Condition(
            _manual_condition_name(r_um),
            {
                (ch, cm): _ResolvedRadius(
                    channel=ch,
                    cm_concentration=cm,
                    radius_microns=round(float(r_um), 6),
                    radius_source=RADIUS_SOURCE_MANUAL,
                    fit_r_squared=math.nan,
                )
                for ch, cm in groups
            },
        )
        for r_um in _manual_condition_radii(settings.distances_microns)
    ]


def _retire_auto_condition(distance_dir: Path) -> None:
    """Remove ``distance/auto/`` — this stage's own bundle for a retired condition.

    Scoped to that one directory name, which only this stage ever created: left
    in place, its manifest reads as a current condition to `growth_radius_movies`
    and its tables to `growth_database`.
    """
    auto_dir = distance_dir / AUTO_CONDITION
    if not auto_dir.is_dir():
        return
    with contextlib.suppress(OSError):
        shutil.rmtree(auto_dir)
        logger.info("Removed the retired `auto` condition bundle: %s", auto_dir)


_RAW_SCAN_CHUNK_ROWS = 2_000_000


def _scan_measurement_index(
    raw_path: Path, level_map: dict[str, Any] | None = None
) -> pd.DataFrame:
    """Distinct ``(channel, level, circle_radius_microns)`` in the raw table.

    Scans a few columns in chunks, because the whole CSV can be too large for RAM. The
    result is all the caller needs to decide WHICH rows to load. Its (channel, level)
    pairs feed ``_channel_cm_groups``, and each group's radii are what
    ``_snap_to_measured_radius`` inspects.

    With ``level_map``, ``level`` is re-derived from each row's POSITION, so the
    conditions are built from the CURRENT groups (``_apply_current_levels``). One
    warning names the positions whose level moved, because a reused table must not be
    relabelled silently ([INV-21]). This guards other callers: run() never reuses such a
    table. ``None`` keeps the persisted column, and so does a table
    without a position column.
    """
    out_cols = ["channel", "level", "circle_radius_microns"]
    cols = [*out_cols, "position", "position_numeric"]
    seen: list[pd.DataFrame] = []
    for chunk in pd.read_csv(
        raw_path, usecols=lambda c: c in cols, chunksize=_RAW_SCAN_CHUNK_ROWS
    ):
        seen.append(chunk.drop_duplicates())
    if not seen:
        return pd.DataFrame(columns=out_cols)
    index = pd.concat(seen, ignore_index=True).drop_duplicates(ignore_index=True)
    # No position column = nothing to re-derive the level FROM, so the persisted
    # one stands (a pre-provenance CSV). Naming prefers the padded label.
    label_col = next(
        (c for c in ("position", "position_numeric") if c in index.columns), None
    )
    if level_map is not None and label_col is not None:
        # run() re-measures a split whose map moved, so on its
        # paths this never fires; it stays as the guard for any other caller.
        moved = _moved_level_positions(index, level_map)
        _apply_current_levels(index, level_map)
        if moved:
            logger.warning(
                "Reused raw measurements were recorded under a different grouping "
                "map; levels are re-derived from the current one for %d "
                "position(s): %s",
                len(moved),
                ", ".join(moved[:10]),
            )
    return index[[c for c in out_cols if c in index.columns]].drop_duplicates(
        ignore_index=True
    )


def _snapped_radii_for_conditions(
    index_df: pd.DataFrame, conditions: list, snap_tol: float
) -> dict[str, dict[float, set[tuple[str, Any]]]]:
    """The ``(channel, level, radius)`` triples any condition will actually select.

    Snapping is computed against the FULL measured radius set, exactly as it would
    be on the whole table — which is why loading only these rows is equivalent
    rather than approximate. A subset that contains a group's snapped radius makes
    the later re-snap inside ``_build_condition_measurement_df`` a no-op: that
    radius is nearest to the target among the full set, so it is still nearest
    among any subset containing it.
    """
    if index_df.empty:
        return {}
    has_cm = "level" in index_df.columns
    group_cols = ["channel", "level"] if has_cm else ["channel"]
    # condition -> radius -> the (channel, cm_key) groups that resolve to it.
    # Keeping the GROUP matters: `auto` resolves a different radius per group, so
    # loading a radius wholesale pulls in every group's rows at that radius when
    # only one group wants them. Measured on starvedDrug: 60,981,132 rows loaded where
    # ~10M are used.
    wanted: dict[str, dict[float, set[tuple[str, Any]]]] = {
        c.name: {} for c in conditions
    }
    for key, grp in index_df.groupby(group_cols, dropna=False, sort=True):
        if has_cm:
            channel, conc = key if isinstance(key, tuple) else (key, math.nan)
        else:
            channel, conc = (key, math.nan)
        for cond in conditions:
            rr = cond.lookup.get((str(channel), _cm_key(conc)))
            if rr is None or rr.radius_microns <= 0:
                continue
            nearest = _snap_to_measured_radius(grp, rr.radius_microns, snap_tol)
            if nearest is not None:
                wanted[cond.name].setdefault(nearest, set()).add(
                    (str(channel), _cm_key(conc))
                )
    return wanted


def _partition_measurements_by_radius(
    raw_path: Path,
    radii: set[float],
    out_dir: Path,
    level_map: dict[str, Any] | None = None,
) -> dict[float, Path]:
    """One chunked pass; each wanted radius lands in its own parquet.

    Loading every wanted radius at once does not work: on the 2026-04-23 experiment's drug split
    that reached 28.8 GB and was still climbing, because accumulating the filtered
    chunks and ``pd.concat``-ing them reintroduces the 2x doubling this stage was
    already fixed for once. Each condition uses ONE radius, so partitioning here
    means a condition costs one radius (~10M rows) instead of seven.

    Written row-group-at-a-time via ParquetWriter, so a chunk is the only frame
    resident during the pass.

    ``level_map`` re-levels each chunk in place, so the parts a condition later
    loads carry the CURRENT groups — the same normalisation
    ``_scan_measurement_index`` applies to the index the conditions were built
    from. Both must happen, or the row selection filters on one map's keys while
    the lookup was keyed on the other's.
    """
    import pyarrow as pa
    import pyarrow.parquet as pq

    if not radii:
        return {}
    out_dir.mkdir(parents=True, exist_ok=True)
    # Nothing resumes from or reuses a partition — this pass writes every radius
    # it was asked for. So anything already here is from a PREVIOUS radius set
    # (a changed `distances_microns`, or an `auto` radius that moved), and
    # leaving it makes the directory grow without bound while never being read.
    # Clearing the whole owned directory is the honest scope, since a stale part
    # is indistinguishable from a current one by name alone.
    for stale in out_dir.glob("r*.parquet"):
        with contextlib.suppress(OSError):
            stale.unlink()
    writers: dict[float, Any] = {}
    paths: dict[float, Path] = {}
    try:
        for chunk in pd.read_csv(raw_path, chunksize=_RAW_SCAN_CHUNK_ROWS):
            if "circle_radius_microns" not in chunk.columns:
                return {}
            if level_map is not None:
                _apply_current_levels(chunk, level_map)
            for radius in radii:
                sel = chunk[chunk["circle_radius_microns"] == radius]
                if sel.empty:
                    continue
                table = pa.Table.from_pandas(sel, preserve_index=False)
                if radius not in writers:
                    paths[radius] = out_dir / f"r{radius:.4f}.parquet"
                    writers[radius] = pq.ParquetWriter(paths[radius], table.schema)
                writers[radius].write_table(table)
                del table, sel
    finally:
        for w in writers.values():
            w.close()
    return paths


def _read_condition_rows(
    paths: dict[float, Path], by_radius: dict[float, set[tuple[str, Any]]]
) -> pd.DataFrame:
    """Rows for ONE condition: each radius filtered to the groups that want it.

    Filtering by radius alone loads every group's rows at that radius, and `auto`
    resolves a different radius per group — so the union is ~n_groups times bigger
    than what the condition actually uses (61M rows vs ~10M on starvedDrug).
    """
    frames: list[pd.DataFrame] = []
    for radius in sorted(by_radius):
        path = paths.get(radius)
        if path is None:
            continue
        part = pd.read_parquet(path)
        if part.empty:
            continue
        groups = by_radius[radius]
        if "channel" in part.columns:
            has_cm = "level" in part.columns
            keys = pd.Series(
                list(
                    zip(
                        part["channel"].astype(str),
                        part["level"].map(_cm_key) if has_cm else [None] * len(part),
                        strict=False,
                    )
                ),
                index=part.index,
            )
            part = part[keys.isin(groups)]
        if not part.empty:
            frames.append(part)
    if not frames:
        return pd.DataFrame()
    return frames[0] if len(frames) == 1 else pd.concat(frames, ignore_index=True)


def _build_condition_measurement_df(
    raw_df: pd.DataFrame, cond: _Condition, snap_tol: float
) -> pd.DataFrame:
    """Slice raw_df so each (channel, Cm) group sits at its condition radius.

    The per-group radius is snapped to the nearest *measured* sweep radius (tolerance
    ``snap_tol`` ≥ one sweep step, so an auto ξ between grid steps still resolves).
    Adds ``condition_radius_microns`` + ``radius_source`` columns. Drives the
    per-condition density panels.
    """
    if (
        raw_df.empty
        or "circle_radius_microns" not in raw_df.columns
        or "channel" not in raw_df.columns
    ):
        return pd.DataFrame()
    has_cm = "level" in raw_df.columns
    group_cols = ["channel", "level"] if has_cm else ["channel"]
    parts: list[pd.DataFrame] = []
    for key, grp in raw_df.groupby(group_cols, dropna=False, sort=True):
        if has_cm:
            channel, conc = key if isinstance(key, tuple) else (key, math.nan)
        else:
            channel, conc = (key, math.nan)
        rr = cond.lookup.get((str(channel), _cm_key(conc)))
        if rr is None or rr.radius_microns <= 0:
            continue
        nearest = _snap_to_measured_radius(grp, rr.radius_microns, snap_tol)
        if nearest is None:
            continue
        sel = grp[grp["circle_radius_microns"] == nearest].copy()
        if sel.empty:
            continue
        sel["condition_radius_microns"] = rr.radius_microns
        sel["radius_source"] = rr.radius_source
        parts.append(sel)
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()


def _emit_condition_density(
    condition_df: pd.DataFrame,
    cond_dir: Path,
    channel_meta: dict[str, dict[str, str]],
    axis: GroupAxis | None = None,
    *,
    run_suffix: str = _SCOPE_SUFFIX,
) -> None:
    """Density panels per (channel, Cm), each at that group's condition radius."""
    if condition_df.empty or "condition_radius_microns" not in condition_df.columns:
        return
    cond_dir.mkdir(parents=True, exist_ok=True)
    for channel, ch_df in condition_df.groupby("channel"):
        ch_df = ch_df.dropna(subset=["partner_fraction", "growth_rate"]).copy()
        if ch_df.empty:
            continue
        meta = channel_meta.get(str(channel), {})
        fallback_color: Any = matplotlib.colormaps["tab10"](0)
        meta_color = meta.get("color")
        try:
            line_color: Any = (
                mcolors.to_rgba(meta_color) if meta_color else fallback_color
            )
        except (TypeError, ValueError):
            line_color = fallback_color
        ch_label = meta.get("label", str(channel))
        has_conc = "level" in ch_df.columns and not ch_df["level"].isna().all()
        if has_conc:
            for conc in sorted(ch_df["level"].dropna().unique()):
                sub = ch_df[ch_df["level"] == conc]
                r_um = float(sub["condition_radius_microns"].iloc[0])
                _plot_partner_growth_hexbin(
                    sub,
                    cond_dir,
                    str(channel),
                    ch_label,
                    conc,
                    r_um,
                    line_color,
                    axis,
                    run_suffix=run_suffix,
                )
        else:
            r_um = float(ch_df["condition_radius_microns"].iloc[0])
            _plot_partner_growth_hexbin(
                ch_df,
                cond_dir,
                str(channel),
                ch_label,
                math.nan,
                r_um,
                line_color,
                axis,
                run_suffix=run_suffix,
            )


#: FIXED partner-fraction bin edges for the per-condition table below. Fixed, not
#: quantile: quantile bins per (channel, level) are useless across replicates —
#: each experiment would put its bin centres somewhere else, and a study cannot
#: average curves whose x differs. Equal bins over [0, 1]; a cell whose neighbourhood is
#: all partner sits in the last one (the right edge is closed).
PARTNER_FRACTION_N_BINS = 10
PARTNER_FRACTION_BIN_EDGES: tuple[float, ...] = tuple(
    float(x) for x in np.linspace(0.0, 1.0, PARTNER_FRACTION_N_BINS + 1)
)
PARTNER_FRACTION_BINS_STEM = "partner_fraction_bins"


def _partner_fraction_bins(condition_df: pd.DataFrame) -> pd.DataFrame:
    """Growth per FIXED partner-fraction bin, per (position, channel, level).

    The compact form of the per-condition density panels: the raw table those
    are drawn from is one row per cell per frame per radius (5.7 GB for one
    split of the 2025-05-29 experiment), so nothing downstream can read it — not the
    per-experiment explorer, not the warehouse. One row per (position, channel,
    level, bin) is a few hundred rows, carries the n / mean / SD a reader needs
    to draw growth against partner fraction with a CI, and is keyed by POSITION
    so a study can collapse chambers to replicates the way every other view does.
    """
    needed = {"partner_fraction", "growth_rate", "channel", "position"}
    if condition_df.empty or not needed <= set(condition_df.columns):
        return pd.DataFrame()
    df = condition_df.dropna(subset=["partner_fraction", "growth_rate"]).copy()
    if df.empty:
        return pd.DataFrame()
    edges = np.asarray(PARTNER_FRACTION_BIN_EDGES, dtype=float)
    pf = df["partner_fraction"].to_numpy(dtype=float)
    idx = np.clip(np.searchsorted(edges, pf, side="right") - 1, 0, len(edges) - 2)
    df["partner_fraction_bin"] = idx
    keys = ["position", "channel"]
    if "level" in df.columns:
        keys.append("level")
    for extra in ("condition_radius_microns", "radius_source"):
        if extra in df.columns:
            keys.append(extra)
    keys.append("partner_fraction_bin")
    aggs: dict[str, tuple[str, str]] = {
        "n": ("growth_rate", "size"),
        "partner_fraction_mean": ("partner_fraction", "mean"),
        "growth_rate_mean": ("growth_rate", "mean"),
        "growth_rate_sd": ("growth_rate", "std"),
    }
    if "local_density" in df.columns:
        aggs["local_density_mean"] = ("local_density", "mean")
    out = df.groupby(keys, dropna=False, observed=True).agg(**aggs).reset_index()
    out.insert(
        out.columns.tolist().index("partner_fraction_bin") + 1,
        "partner_fraction_lo",
        edges[out["partner_fraction_bin"].to_numpy()],
    )
    out.insert(
        out.columns.tolist().index("partner_fraction_lo") + 1,
        "partner_fraction_hi",
        edges[out["partner_fraction_bin"].to_numpy() + 1],
    )
    return out


def _condition_manifest(cond: _Condition) -> dict[str, Any]:
    """Self-documenting per-condition manifest (radius + how it was chosen)."""
    rows: list[dict[str, Any]] = []
    for (ch, cm), rr in sorted(
        cond.lookup.items(),
        key=lambda kv: (kv[0][0], -1.0 if kv[0][1] is None else kv[0][1]),
    ):
        row: dict[str, Any] = {
            "channel": ch,
            "level": cm,
            "radius_microns": rr.radius_microns,
            "radius_source": rr.radius_source,
            "fit_r_squared": (
                None if math.isnan(rr.fit_r_squared) else rr.fit_r_squared
            ),
        }
        # A refused group keeps its row (radius 0.0) so readers can tell "measured
        # nothing here" from "this group does not exist" — growth_radius_movies
        # falls back to any-level entry for a channel on a MISSING key, so omitting
        # the row would have a refused level silently borrow another level's radius.
        if rr.is_refused:
            row["refusal_reason"] = rr.refusal_reason
        rows.append(row)
    return {"condition": cond.name, "radii": rows}


def _drop_superseded_table(path: Path, what: str) -> None:
    """Remove one of THIS runner's fixed-name tables that the current run measured
    nothing for.

    The optional tables are written only when non-empty, and the figure cleanup
    deliberately preserves every CSV on the grounds that a fixed name "overwrites
    cleanly". That is true right up to the run that legitimately has nothing to
    write — `auto` refusing every group, two doses becoming one, a numeric axis
    becoming categorical — and then a fresh manifest sits beside a superseded
    measurement that reads as current.

    Scoped to one named file this runner owns, in its own output directory, and
    only ever called when the input WAS available and produced nothing. An
    interrupted run, or one that could not recompute, leaves the old evidence
    alone, which is the deliberate behaviour it must not undo.
    """
    if not path.is_file():
        return
    with contextlib.suppress(OSError):
        path.unlink()
        logger.info(
            "Removed superseded %s (%s): this run measured none", what, path.name
        )


def _clear_stale_condition_figures(cond_dir: Path, plot_prefix: str) -> list[str]:
    """Remove this runner's own prior figures from one ``distance/<condition>/``.

    Figure names here carry the grouping level and the resolved radius. When either
    changes, the old file is not overwritten and would stay beside the new one, with
    nothing on disk saying which run wrote which. Returns the names removed.

    Match only PNGs with this runner's prefixes:

    * The table here (`…_partner_fraction_bins.csv`) has a fixed name and overwrites
      cleanly. Clearing it would only risk losing a good table when a run fails
      part-way.
    * A tree not yet migrated still holds growth_radius_movies' output here,
      so never clear the whole directory. Nothing matched below can be a movie
      (`growth_radius_movies.LEGACY_MOVIE_GLOB`).

    The base directory's figures have fixed names too. It also holds the resume inputs
    `…_raw.csv` and `…_correlations.csv`, which are not reachable from here.
    """
    removed: list[str] = []
    for pattern in (f"{plot_prefix}_*.png", "partner_growth_density_*.png"):
        for stale in sorted(cond_dir.glob(pattern)):
            with contextlib.suppress(OSError):
                stale.unlink()
                removed.append(stale.name)
    return removed


@dataclass(frozen=True)
class _RetiredAnalysis:
    """One retired analysis of this stage and the file names it left on disk.

    A retired analysis whose files stay beside a fresh manifest reads as a
    current result, so every run removes them, a reuse run included: nothing
    writes these names any more, so there is no input to wait for.
    Each glob matches every spelling an earlier run wrote, whatever prefix, scope
    or split token it carried.
    """

    #: The analysis, as the run log names it.
    name: str
    #: Matched in each ``distance/<condition>/`` bundle.
    bundle_globs: tuple[str, ...] = ()
    #: Matched in each split's base directory: ``radius_analysis/`` itself when
    #: unsplit, else ``radius_analysis/<split>/``.
    base_globs: tuple[str, ...] = ()


#: This stage's retired analyses (user, 2026-11-22). Nothing a current
#: run writes is matched; a test sweeps a real run's whole tree to hold that.
RETIRED_ANALYSES: tuple[_RetiredAnalysis, ...] = (
    # An OLS over pooled cell-frames with iid standard errors; partner_effect asks the
    # same question with chamber fixed effects and track-clustered ones: the
    # table with and without its scope/split token, and the per-channel figure.
    _RetiredAnalysis(
        "dose x proximity",
        bundle_globs=("*_dose_proximity_interaction*.csv", "*_dose_proximity_r*.png"),
    ),
    # The exponential correlation length fitted to |annulus correlation|(r): its
    # per-channel figure. The range table stays, for the peak radius; its ξ
    # columns are simply no longer written.
    _RetiredAnalysis(
        "correlation length (xi)", base_globs=("*_interaction_range*.png",)
    ),
    # The strain assortment index per bundle: its table and its two figures.
    _RetiredAnalysis(
        "strain mixing",
        bundle_globs=("*_mixing*.csv", "*_mixing_vs_*.png"),
    ),
    # The A3 directional matrix (a figure per level) and the A5 time lag per
    # bundle: their tables and figures.
    _RetiredAnalysis(
        "interaction matrix and time lag",
        bundle_globs=(
            "*_interaction_matrix*.csv",
            "*_interaction_matrix*.png",
            "*_time_lag*.csv",
            "*_time_lag*.png",
        ),
    ),
    # The A4 growth mark correlation g(r) at each base directory: its table and
    # its per-channel figure.
    _RetiredAnalysis(
        "mark correlation",
        base_globs=("*_mark_correlation*.csv", "*_mark_correlation*.png"),
    ),
)


def _clear_retired_outputs(directory: Path, *, bundle: bool, where: str) -> list[str]:
    """Remove the retired analyses' files from one bundle or base directory.

    Says what it removed in the run log, one line per analysis.

    Args:
        directory: One ``distance/<condition>/`` bundle, or one split's base
            directory.
        bundle: True for a bundle (its globs are `bundle_globs`), False for a
            base directory (`base_globs`).
        where: The directory as the log line names it.

    Returns:
        The names of the files removed.
    """
    removed: list[str] = []
    for retired in RETIRED_ANALYSES:
        names: list[str] = []
        for pattern in retired.bundle_globs if bundle else retired.base_globs:
            for stale in sorted(directory.glob(pattern)):
                if not stale.is_file():
                    continue
                with contextlib.suppress(OSError):
                    stale.unlink()
                    names.append(stale.name)
        if names:
            logger.info(
                "%s: removed %d file(s) of the retired %s analysis: %s",
                where,
                len(names),
                retired.name,
                ", ".join(names),
            )
        removed += names
    return removed


def _sweep_retired_outputs(radius_root: Path) -> list[str]:
    """Remove the retired analyses' files from every bundle and base dir on disk.

    A run clears the directories it writes; this reaches the ones it does not, a
    split left out of the selection and a distance no longer configured, which
    would otherwise keep them until that split or distance is run again. Only the stage's own layouts are read: the base directories
    ``radius_analysis/`` and ``radius_analysis/<split>/``, the bundles
    ``distance/<condition>/`` and ``<split>/distance/<condition>/``, and only the
    names `RETIRED_ANALYSES` matches there are removed.

    Args:
        radius_root: The scope's ``radius_analysis/`` directory.

    Returns:
        Each removed file's path relative to `radius_root`, sorted.
    """
    if not radius_root.is_dir():
        return []
    removed: list[str] = []
    bases = [radius_root] + [
        d
        for d in sorted(radius_root.iterdir())
        if d.is_dir()
        and not d.is_symlink()
        and d.name != DISTANCE_DIR
        and not d.name.startswith(".")
    ]
    bundles = (
        *radius_root.glob(f"{DISTANCE_DIR}/*"),
        *radius_root.glob(f"*/{DISTANCE_DIR}/*"),
    )
    targets = [(d, False) for d in bases] + [
        (d, True) for d in sorted(bundles) if d.is_dir() and not d.is_symlink()
    ]
    for directory, bundle in targets:
        where = directory.relative_to(radius_root).as_posix()
        names = _clear_retired_outputs(directory, bundle=bundle, where=where)
        prefix = "" if where == "." else f"{where}/"
        removed += [f"{prefix}{name}" for name in names]
    return sorted(removed)


def _emit_condition_bundle(
    cond: _Condition,
    distance_dir: Path,
    raw_df: pd.DataFrame,
    settings: _RadiusSettings,
    channel_meta: dict[str, dict[str, str]],
    plot_prefix: str,
    run_suffix: str,
    axis: GroupAxis | None,
    *,
    sparse_pairs: frozenset[tuple[int, str]] = frozenset(),
    declared: Mapping[int, str] | None = None,
    left_out: tuple[tuple[str, str], ...] = (),
) -> None:
    """Emit one full distance-dependent bundle into ``distance/<condition>/``.

    ``declared``: the declared exclusions among ``sparse_pairs``,
    named on each per-level figure; ``left_out`` the chambers this
    split's sparse / coupled verdict removed, named beside them.

    ``sparse_pairs`` leave the per-level views (the density panels);
    the per-position partner-fraction bins keep every row.

    Writes the density panels and the partner-fraction bins (from the snapped
    raw_df) and the manifest. Every one is drawn from the raw table, which a
    reuse run has too, so a split drawn again from its sweep redraws the whole bundle.
    """
    cond_dir = distance_dir / cond.name
    cond_dir.mkdir(parents=True, exist_ok=True)
    # First, so its figures are named as retired, not as superseded ones.
    _clear_retired_outputs(cond_dir, bundle=True, where=cond.name)
    dropped = _clear_stale_condition_figures(cond_dir, plot_prefix)
    if dropped:
        # Say so: "where did my figure go" must have an answer in the log, the
        # way growth_radius_movies reports the movies it removes.
        logger.info(
            "%s: removed %d superseded figure(s) from a previous run: %s",
            cond.name,
            len(dropped),
            ", ".join(dropped[:6]),
        )
    snap_tol = max(settings.density_radius_tolerance, settings.step_um)
    condition_df = _build_condition_measurement_df(raw_df, cond, snap_tol)
    level_df = without_sparse_pairs(condition_df, sparse_pairs)
    with active_exclusions(declared, left_out):
        _emit_condition_density(
            level_df, cond_dir, channel_meta, axis, run_suffix=run_suffix
        )
    bins_df = _partner_fraction_bins(condition_df)
    bins_path = apply_suffix_to_path(
        cond_dir / f"{settings.output_prefix}_{PARTNER_FRACTION_BINS_STEM}.csv",
        run_suffix,
    )
    if not bins_df.empty:
        save_csv_atomic(
            bins_path, name_axis_columns(sort_for_output(bins_df), axis), index=False
        )
        logger.info(
            "Saved partner-fraction bins to %s (%d rows)", bins_path, len(bins_df)
        )
    else:
        # `condition_df` comes from the raw CSV, which a reuse run HAS — so an
        # empty result here is a measurement, not an absence of input.
        _drop_superseded_table(bins_path, "partner-fraction bins")
    # Every consumer of `condition_df` has now run, and it is the largest object in this
    # function — a per-cell slice whose rows scale with positions × frames × cells.
    # Dropping the local reference HERE keeps the per-condition memory bound real
    # while the manifest is written.
    del condition_df, level_df
    save_json_atomic(cond_dir / "manifest.json", _condition_manifest(cond))


def _interaction_index_records(
    conditions: Sequence[_Condition],
    range_df: pd.DataFrame,
    corr_df: pd.DataFrame,
    settings: _RadiusSettings,
) -> list[dict[str, Any]]:
    """Tidy long-format index rows: (condition, channel, cm, position, radius,
    measured radius, source, metric, value) covering resolved radii, A1 range params
    and per-condition correlation summaries (at the resolved radius).

    A group the ladder REFUSED contributes its ``resolved_radius`` row and nothing
    else: the refusal is the result, and a correlation row beside it would read as
    a measurement at a radius the ladder declined to name.
    """
    records: list[dict[str, Any]] = []

    def _add(**kw: Any) -> None:
        row = {
            "condition": kw.get("condition"),
            "channel": kw.get("channel"),
            "level": kw.get("cm"),
            "position": kw.get("position"),
            "radius_microns": kw.get("radius"),
            # The radius the value was actually MEASURED at, when that differs
            # from the requested one. `auto` radii are fitted, so they land
            # between sweep-grid steps and snap; recording only the request made
            # the row say a measurement exists at a radius nothing was measured
            # at. Blank where there is nothing to distinguish.
            "measured_radius_microns": kw.get("measured_radius"),
            "radius_source": kw.get("source"),
            "metric": kw.get("metric"),
            "value": kw.get("value"),
        }
        records.append(row)

    # 1. A1 range params (distance-independent → condition="base").
    if range_df is not None and not range_df.empty:
        for _, r in range_df.iterrows():
            cm = _cm_key(r.get("level"))
            for metric in ("peak_radius_microns", "weighted_mean_radius_microns"):
                val = r.get(metric)
                if val is None or (isinstance(val, float) and math.isnan(val)):
                    continue
                _add(
                    condition="base",
                    channel=str(r["channel"]),
                    cm=cm,
                    metric=metric,
                    value=float(val),
                )

    snap_tol = max(settings.density_radius_tolerance, settings.step_um)
    have_corr = (
        corr_df is not None
        and not corr_df.empty
        and {"channel", "circle_radius_microns"}.issubset(corr_df.columns)
    )
    for cond in conditions:
        # 2. Resolved radii (the conditions manifest, in long form).
        for (ch, cm), rr in cond.lookup.items():
            _add(
                condition=cond.name,
                channel=ch,
                cm=cm,
                radius=rr.radius_microns,
                source=rr.radius_source,
                metric="resolved_radius",
                value=rr.radius_microns,
            )
        # 3. Per-condition partner–growth correlation at the resolved radius.
        if have_corr:
            for (ch, cm), rr in cond.lookup.items():
                # A REFUSAL is a verdict, not a radius. It carries radius 0.0, which
                # `_snap_to_measured_radius` can match to the smallest grid radius. The
                # refused group would then get correlation rows beside its own refusal
                # row. Skip it here, as every other consumer skips a
                # non-positive radius. The `resolved_radius` row above still states the
                # refusal.
                if rr.is_refused:
                    continue
                grp = corr_df[corr_df["channel"] == ch]
                if "level" in corr_df.columns and cm is not None:
                    # `.round(6)` here raised on a categorical level (a medium
                    # name, a strain pairing). `_cm_key` is the one door and is
                    # what built `cm` in the first place.
                    grp = grp[grp["level"].map(_cm_key) == cm]
                nearest = _snap_to_measured_radius(grp, rr.radius_microns, snap_tol)
                if nearest is None:
                    continue
                at_r = grp[grp["circle_radius_microns"] == nearest]
                for _, row in at_r.iterrows():
                    pos = row.get("position_numeric")
                    for col, metric in (
                        ("spearman_corr", "spearman"),
                        ("pearson_corr", "pearson"),
                    ):
                        val = row.get(col)
                        if val is None or (isinstance(val, float) and math.isnan(val)):
                            continue
                        _add(
                            condition=cond.name,
                            channel=ch,
                            cm=cm,
                            position=(
                                None
                                if pos is None
                                or (isinstance(pos, float) and math.isnan(pos))
                                else int(pos)
                            ),
                            radius=rr.radius_microns,
                            measured_radius=float(nearest),
                            source=rr.radius_source,
                            metric=metric,
                            value=float(val),
                        )
    return records


def _write_interaction_index(
    base_dir: Path,
    records: Sequence[dict[str, Any]],
    run_suffix: str,
) -> None:
    """Write the aggregated long-format index as Parquet — the one every reader reads.

    The CSV twin was a bring-up mirror nothing read. It is now
    only the fallback when Parquet cannot be written, and a previous run's copy
    is removed once Parquet lands, so the two can never disagree on disk.
    """
    if not records:
        return
    df = pd.DataFrame(list(records))
    cols = [
        "condition",
        "channel",
        "level",
        "position",
        "radius_microns",
        "measured_radius_microns",
        "radius_source",
        "metric",
        "value",
    ]
    df = df[[c for c in cols if c in df.columns]]
    csv_path = apply_suffix_to_path(
        base_dir / f"{INTERACTION_INDEX_STEM}.csv", run_suffix
    )
    pq_path = apply_suffix_to_path(
        base_dir / f"{INTERACTION_INDEX_STEM}.parquet", run_suffix
    )
    try:
        df.to_parquet(pq_path, index=False)
    except (ImportError, ValueError, OSError) as exc:
        save_csv_atomic(csv_path, sort_for_output(df), index=False)
        logger.warning(
            "Parquet index write failed (%s); wrote the CSV fallback %s", exc, csv_path
        )
        return
    csv_path.unlink(missing_ok=True)
    logger.info("Saved interaction index to %s", pq_path)


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

#: ``details["reason"]`` of the run on a declared monoculture, which has no
#: partner and so nothing for this stage to measure.
MONOCULTURE_SKIP_REASON = "monoculture"


def _declared_monoculture(
    settings: Any, config: Mapping[str, Any], *, quiet: bool = False
) -> list[str] | None:
    """The one strain channel of a declared monoculture, or None.

    The one test the run's skip and the verifier ask ([INV-11]): a monoculture
    has no partner, so this stage does not apply and writes nothing; an empty
    or unset selection declares nothing and is None.
    """
    channels = experiment_fluor_channels(
        settings.source_directory, dict(config), quiet=quiet
    )
    return sorted(channels) if 0 < len(channels) < 2 else None


def _monoculture_skip(
    channels_present: Iterable[str], progress_callback: ProgressCallback | None
) -> StageResult:
    """The rc=0 skip of a declared monoculture, said in its details.

    The skip is marked (``skipped``, its reason and the declared channels) so a
    reader of the stage report tells it apart from a run whose details were lost:
    a report with none read as holding only a verification, and status asked for
    a re-run that changed nothing.
    """
    channels = sorted(channels_present)
    msg = (
        "Skipped: partner-proximity analysis needs two fluorescence "
        f"channels, this experiment declares {channels or 'none'}"
    )
    _emit(progress_callback, msg)
    return StageResult(
        "growth_radius_analysis",
        0,
        msg,
        {"skipped": True, "reason": MONOCULTURE_SKIP_REASON, "channels": channels},
    )


def _run_single(
    config: Mapping[str, Any],
    *,
    test: bool = False,
    progress_callback: ProgressCallback | None = None,
) -> StageResult:
    """Run the interaction-distance analysis (distance-restructured layout).

    Writes a ``Growth_rates_analysis/whole_chamber/radius_analysis/[<split>/]`` tree:

      * **base** (distance-INDEPENDENT) — the correlation-vs-radius sweep (raw +
        correlations CSVs + plots), the A1 interaction-range table and the A2
        nearest-donor profile. These span every
        radius on their X-axis (or are radius-free) → they don't change with the
        selected interaction distance.
      * **distance/<condition>/** (distance-DEPENDENT) — one full bundle per
        condition: density panels and partner-fraction bins, each computed at the
        condition's interaction radius.
        ``manual_<R>um`` (one per ``distances_microns`` entry, default 5/10/15 µm)
        pins every group to R — the fixed question this analysis exists for. The
        derived ``auto`` condition is retired and an earlier
        run's ``distance/auto/`` is removed; the peak radius stays in the
        A1 interaction-range table as a result.
      * **interaction_index.parquet** (a CSV only when Parquet cannot be written)
        — the aggregated long-format entry point so consumers never walk the tree.
    """
    try:
        settings = _build_settings(config)
    except Exception as exc:  # noqa: BLE001 - besteffort
        return StageResult("growth_radius_analysis", 1, f"Config error: {exc}", {})
    # Resolved ONCE and threaded everywhere, so run() and its workers key their
    # structures on the same two names in the same order.
    pair = channel_pair(config)

    # Decide a declared monoculture HERE, from the declaration, before the tracking tree
    # or any position is opened. Later, every position and split would first warn of a
    # missing channel. Below the tracking-root test, a monoculture with no
    # Tracking/ folder would fail where its verifier passes it as a skip (
    # [INV-11]). Skip ONLY when the experiment positively declares one strain channel:
    # an empty or unset selection tells us nothing and keeps the rc=1 paths below.
    monoculture = _declared_monoculture(settings, config)
    if monoculture is not None:
        return _monoculture_skip(monoculture, progress_callback)

    tracking_root = _resolve_tracking_root(settings.source_directory)
    if tracking_root is None:
        return StageResult(
            "growth_radius_analysis",
            1,
            f"Could not locate Tracking outputs under {settings.source_directory}",
            {},
        )

    positions = _discover_positions(
        tracking_root, settings.positions or None, config=config
    )
    if not positions:
        return StageResult("growth_radius_analysis", 1, "No positions available", {})

    # The grid plus every manual condition radius, through the one door the
    # resume fingerprint reads — see `_measurement_radii` for why that matters.
    if test:
        positions = [positions[-1]]
    radii = _measurement_radii(settings, test=test)
    if test:
        _emit(progress_callback, f"Test mode: {positions[0].label}, {len(radii)} radii")
    # Distances rounding to one `manual_<R>um` name are said, and
    # nothing is renamed.
    name_collisions = _manual_name_collisions(settings.distances_microns)
    collision_note = _name_collision_note(name_collisions)
    if collision_note:
        logger.warning("%s", collision_note)

    # Pass the config: without it the factor loader has no channel list, so a
    # PACKED value ("TA204-GFP + ΔgenC-mCherry") cannot be split per channel and
    # every co-culture position logs 'N packed values but 0 channel(s)' — 30 such
    # warnings on the 2026-07-01 experiment, drowning any real one.
    level_map = _position_level_map(settings.source_directory, config)
    # Level metadata, when present, must cover every position: partial coverage is a
    # data error decided at the one door (`level_coverage`); an absent file runs
    # ungrouped. Keyed by label so the message names positions as before;
    # `_level_at_position_or_none` tolerates a CATEGORICAL level (`math.isnan`
    # raises on a medium name).
    if level_map:
        coverage = level_coverage(
            [p.label for p in positions],
            {
                p.label: _level_at_position_or_none(p.number, level_map)
                for p in positions
            },
        )
        if coverage.status == "partial":
            missing_cm = list(coverage.missing)
            # The SHARED wording, not a local copy: every copy named Cm and
            # pointed at a DERIVED file the resolver ignores.
            msg = coverage_message(
                coverage, group_axis(settings.source_directory, dict(config))
            )
            _emit(progress_callback, f"Error: {msg}")
            return StageResult(
                "growth_radius_analysis", 1, msg, {"missing_cm": missing_cm}
            )
    channel_meta = _get_channel_metadata(settings.expt_config)
    # Test mode reduces to one position and a truncated radius ladder, so its
    # tables and plots must never land on top of a real sweep — they are the right
    # filenames holding a different measurement. Same idiom as interaction_model;
    # every output below derives from `analysis_root`, so this is the one door
    # (from the audit of --test writing into the real tree).
    analysis_dir = settings.source_directory / ANALYSIS_DIR_NAME
    legacy_root = analysis_dir / VERIFICATIONS_DIR_NAME if test else analysis_dir
    analysis_root = _scope_root(legacy_root)
    # The replicate gate: one threshold and one
    # declaration through their one resolver, one verdict per split shared by
    # the sweep and partner_effect.
    gate = settings.gate
    declared_excluded = log_declared_exclusions(gate, "growth_radius_analysis")
    sparse_by_split: dict[str, SparseChannelPairs] = {}

    try:
        split_order, stale_folders = _split_order(
            config,
            tracking_root,
            selected_splits=settings.selected_splits,
            positions=settings.positions,
        )
    except ValueError as exc:
        return StageResult("growth_radius_analysis", 1, str(exc))
    # The sweep reads each cell's centroid and area off the lineage table: one
    # built without its cell properties is refused by name, before anything is
    # written.
    refusal = _cell_props_refusal(config, positions, pair, split_order)
    if refusal:
        return StageResult("growth_radius_analysis", 1, refusal)
    # Folders of splits the config no longer declares (a renamed split, the
    # pre-split root): named, never swept.
    stale_note = stale_split_note(stale_folders)
    if stale_note:
        _emit(progress_callback, stale_note.strip())

    any_success = False
    splits_with_data = 0
    positions_ok = 0
    positions_failed = 0
    # Real failures (worker "failed" + run_jobs_parallel exceptions) vs benign
    # "no data for this split" skips. Growth-cluster contract (mirrors GA1/GA2):
    # real failures fail the stage; skips don't.
    exec_failures = 0
    positions_skipped = 0
    # Which positions produced nothing, not just how many. "15 position(s) OK"
    # against 20 configured is true and misleading: the reader cannot tell a
    # legitimate monoculture skip from a silent data loss. tracking names its
    # skips; this stage must too.
    skipped_labels: set[str] = set()
    # ...and which produced output in SOME split. The skip lists are per split, so
    # their union alone names a position that had no lineage in one split and
    # full partner data in the others as partnerless — the arithmetic that made
    # growth_radius_movies report every position as a loss. The loss
    # report is the union MINUS these.
    positions_with_output: set[int] = set()
    all_output_dirs: list[Path] = []
    # Each chamber's walls, measured before any disk is drawn; a --test run reads
    # what is recorded and writes none.
    if not test:
        measure_back_walls(config, [pe.label for pe in positions])

    #: The splits kept whole: a reusable sweep and current outputs.
    splits_reused: list[str] = []
    for split_token in split_order:
        split_label = describe_split_token(split_token)  # a key, not log text
        split_text = split_log_phrase(split_token)
        split_cap = split_log_phrase(split_token, capital=True)
        _emit(
            progress_callback,
            f"Radius correlation: {split_text}, {len(positions)} position(s)",
        )
        split_filter: list[str] | None = [split_token] if split_token else None

        scope = _resolve_split_scope(
            positions,
            split_filter,
            split_text=split_text,
            pair=pair,
            split_token=split_token,
        )
        resources_by_pos = scope.resources_by_pos
        descriptor_by_pos = scope.descriptor_by_pos
        valid_positions = scope.valid_positions
        positions_skipped += len(scope.skipped_labels)
        skipped_labels.update(scope.skipped_labels)

        if not valid_positions:
            logger.warning("No valid positions for %s", split_text)
            continue
        sparse = _sparse_gate_for_split(
            sparse_by_split, analysis_dir, split_token, gate
        )

        run_suffix = scope.run_suffix
        # Plain prefix: the split is applied as a TERMINAL suffix at each write
        # site via apply_suffix_to_path, so PNGs read `<name>_<split>.png` like
        # the CSVs beside them instead of infixing the token after the prefix.
        plot_prefix = settings.output_prefix
        # `radius_analysis/<split>/`, the one split layout (see io/splits.py).
        # This was `radius_analysis_<split>/` — an affixed *directory*, unlike
        # every other split-aware analysis, which forced consumers to glob
        # `radius_analysis*/` and made the analysis dir name unnameable.
        base_dir = split_output_dir(analysis_root / RADIUS_ANALYSIS_DIR, split_token)
        base_dir.mkdir(parents=True, exist_ok=True)
        _clear_retired_outputs(
            base_dir, bundle=False, where=split_log_phrase(split_token, capital=True)
        )
        distance_dir = base_dir / DISTANCE_DIR
        all_output_dirs.append(base_dir)

        raw_path = apply_suffix_to_path(
            base_dir / f"{settings.output_prefix}_raw.csv", run_suffix
        )
        corr_path = apply_suffix_to_path(
            base_dir / f"{settings.output_prefix}_correlations.csv", run_suffix
        )

        range_path = apply_suffix_to_path(
            base_dir / f"{settings.output_prefix}_interaction_range.csv", run_suffix
        )
        perimeter_path = apply_suffix_to_path(
            base_dir / f"{settings.output_prefix}_interaction_profile.csv", run_suffix
        )

        # Distance-INDEPENDENT A2 base extras (per key from the workers),
        # populated only on the recompute path (a reuse run leaves them untouched).
        base_extras_by_key: dict[str, list[pd.DataFrame]] = {}

        # [INV-21]: the two CSVs below are the reused measurement, so the skip
        # must be validated against them — presence alone reused a stale raw CSV,
        # returned rc=0 and left the derived files inconsistent with it. The
        # manifest sits in base_dir beside them and names only those two, hence
        # owns_dir=False. The neighbourhood tables (A2) are drawn
        # only when measuring and kept on a reuse, so both records are written
        # after them, at the end of the split.
        resume_inputs = _measurement_inputs(valid_positions, resources_by_pos)
        resume_params = _measurement_params(
            settings, valid_positions, config, test=test
        )
        # `exec_failures` accumulates across splits, so THIS split's tally is the
        # difference. Needed because the manifest below fingerprints every
        # position in `valid_positions`, failed workers included.
        failures_before_split = exec_failures
        # One decision, shared with `preview_resume` ([INV-11]); everything is
        # decided before anything is logged, so the log never says "Skipping"
        # and then re-measures.
        reuse = _sweep_reuse_decision(
            base_dir,
            raw_path,
            corr_path,
            inputs=resume_inputs,
            params=resume_params,
            config=config,
            level_map=level_map,
            force=test or force_recompute(config),
        )
        decision = reuse.measurement
        if not decision.complete:
            log_resume_decision(f"radius measurement, {split_text}", decision)
        elif not reuse.csvs_present:
            logger.info(
                "Running radius measurement, %s — the record says complete "
                "but the raw or correlation CSV is missing",
                split_text,
            )
        elif reuse.views is not None and not reuse.views.complete:
            log_resume_decision(f"radius per-level views, {split_text}", reuse.views)
            logger.info(
                "Running radius measurement, %s — the measurement is "
                "complete but the per-level views (%s) are drawn only when "
                "measuring, so the raw and correlation CSVs are rewritten",
                split_text,
                reuse.views.reason,
            )
        elif reuse.moved:
            # A moved level re-measures: the sweep CSVs, the neighbourhood
            # tables and every per-level figure carry the level, and a reuse
            # rewrote none of them.
            logger.warning(
                "Running radius measurement, %s — %s; re-measuring so every "
                "table and figure carries the current levels",
                split_text,
                reuse.reason,
            )
        else:
            if reuse.views is not None:
                log_resume_decision(
                    f"radius per-level views, {split_text}", reuse.views
                )
            log_resume_decision(f"radius measurement, {split_text}", decision)
        reuse_existing = reuse.reusable
        outputs_params = _split_outputs_params(
            config,
            settings,
            valid_positions,
            split_token,
            level_map=level_map,
            sparse=sparse,
        )
        if reuse_existing:
            logger.info("Reusing existing CSVs for %s", split_text)
            # Everything else the split holds is drawn from its two sweep tables,
            # and reading the raw one is minutes on a long split.
            drawn = _split_outputs_decision(
                base_dir,
                [raw_path, corr_path],
                outputs_params,
                force=test or force_recompute(config),
            )
            log_resume_decision(f"radius figures and tables, {split_text}", drawn)
            if drawn.complete:
                kept_corr = _annotate_radius_table(
                    pd.read_csv(corr_path), level_map, settings.pixel_size_um
                )
                _log_emptied_levels(
                    kept_corr,
                    without_sparse_pairs(kept_corr, sparse.pairs),
                    f"Radius profile, {split_text}",
                )
                _clear_other_prefix_tables(
                    base_dir,
                    settings.output_prefix,
                    run_suffix,
                    raw_path=raw_path,
                    corr_path=corr_path,
                    range_path=range_path,
                    perimeter_path=perimeter_path,
                )
                positions_ok += len(valid_positions)
                positions_with_output.update(pe.number for pe in valid_positions)
                splits_reused.append(split_label)
                splits_with_data += 1
                any_success = True
                continue
        # It goes before the first file it vouches for is replaced: a run killed
        # part-way leaves a split the next run redraws.
        job_manifest_path(base_dir, SPLIT_OUTPUTS_RECORD).unlink(missing_ok=True)
        # Set on the recompute path, written at the end of the split.
        record_measurement = record_views = False
        if reuse_existing:
            measure_index = _scan_measurement_index(raw_path, level_map)
            corr_df = _annotate_radius_table(
                pd.read_csv(corr_path), level_map, settings.pixel_size_um
            )
            positions_ok += len(valid_positions)
            positions_with_output.update(pe.number for pe in valid_positions)
        else:
            # The previous measurement record must not outlive this attempt: a
            # moved grouping map re-measures while that record still matches, so
            # a worker failure here (no new record written) left it certifying
            # the partial CSVs this run rewrites, and the next run reused them at
            # rc=0 (same discipline as lineage). The per-level views
            # record goes with it: the views it certifies are redrawn below, and
            # neither may stand until they are. Both are rewritten at
            # the end of the split once every position succeeded.
            job_manifest_path(base_dir).unlink(missing_ok=True)
            job_manifest_path(base_dir, LEVEL_VIEWS_RECORD).unlink(missing_ok=True)
            # Positions are independent (own HDF5 masks/CSVs, GIL-bound per-cell
            # accumulation), so a multi-process backend with RAM admission pays off.
            # Masks load inside the worker; results merge here and are sorted by
            # position_numeric, so completion order never changes output.
            per_position_dfs: list[pd.DataFrame] = []
            spill_paths: list[Path] = []
            entries_by_number = {pe.number: pe for pe in valid_positions}
            # Workers spill their measurement tables here instead of returning
            # them (see _measure_position_job). Inside the split's own output dir
            # so a crash leaves the parts next to the outputs they belong to, and
            # they are removed once the raw CSV is written.
            spill_dir = raw_path.parent / f".measure_parts_{split_token}"
            spill_dir.mkdir(parents=True, exist_ok=True)
            # CPU-only since the dense disk field was replaced: the disk
            # counts are prefix-sum gathers at
            # the cells (~4 ms per frame and radius ladder), so the GPU FFT path
            # this stage carried had nothing left to accelerate.
            ram_per_job = _estimate_ram_per_job(resources_by_pos)
            result_list, failures = run_jobs_parallel(
                [pe.number for pe in valid_positions],
                partial(
                    _measure_position_job,
                    entries=entries_by_number,
                    resources_by_pos=resources_by_pos,
                    level_map=level_map,
                    descriptor_by_pos=descriptor_by_pos,
                    radii=list(radii),
                    pair=pair,
                    start_frame=settings.start_frame,
                    end_frame=settings.end_frame,
                    pixel_size_um=settings.pixel_size_um,
                    split_text=split_text,
                    spill_dir=spill_dir,
                    windows_by_pos=_chamber_windows(config, valid_positions),
                ),
                config=config,
                ram_per_job_bytes=ram_per_job,
                progress_callback=progress_callback,
                dashboard_title=f"growth_radius_analysis · {split_token}",
            )
            for pos_number, outcome, pos_df, pos_extras in result_list:
                if outcome == "ok":
                    # pos_df is a spilled parquet PATH (bytes, not the table).
                    if isinstance(pos_df, Path):
                        spill_paths.append(pos_df)
                    elif not pos_df.empty:
                        per_position_dfs.append(pos_df)
                    for key, frame in (pos_extras or {}).items():
                        if frame is not None and not frame.empty:
                            base_extras_by_key.setdefault(key, []).append(frame)
                    positions_ok += 1
                    positions_with_output.add(pos_number)
                elif outcome == "failed":
                    # Worker hit a real error (missing lineage CSV/H5) → fail.
                    positions_failed += 1
                    exec_failures += 1
                else:  # "skip" — no resources/data for this position
                    positions_skipped += 1
                    skipped_labels.add(position_name(pos_number))
            for pos_number, exc in failures:
                logger.error(
                    "Failed to measure %s: %s",
                    display_position_number(config, pos_number),
                    exc,
                )
                positions_failed += 1
                exec_failures += 1

            if not per_position_dfs and not spill_paths:
                logger.warning("No measurements for %s", split_text)
                _clear_spill_dir(spill_dir)
                continue

            if spill_paths:
                # Writes raw_path a position at a time and never builds the
                # combined table — see _stream_spilled_to_csv for why that is
                # exact, and for the measurement that made it necessary.
                corr_df = _stream_spilled_to_csv(
                    spill_paths, raw_path, level_map, settings.pixel_size_um
                )
            else:
                raw_df = pd.concat(per_position_dfs, ignore_index=True)
                corr_df = _correlation_profile(raw_df, settings.pixel_size_um)
                raw_df = _annotate_radius_table(
                    raw_df, level_map, settings.pixel_size_um
                )
                raw_sort = [
                    c
                    for c in ("position_numeric", "channel", "frame", "circle_radius")
                    if c in raw_df.columns
                ]
                if raw_sort:
                    raw_df = raw_df.sort_values(raw_sort, ignore_index=True)
                save_csv_atomic(raw_path, sort_for_output(raw_df), index=False)
                del raw_df
            per_position_dfs.clear()
            corr_df = _annotate_radius_table(corr_df, level_map, settings.pixel_size_um)
            corr_sort = [
                c
                for c in ("position_numeric", "channel", "circle_radius")
                if c in corr_df.columns
            ]
            if corr_sort:
                corr_df = corr_df.sort_values(corr_sort, ignore_index=True)
            save_csv_atomic(corr_path, sort_for_output(corr_df), index=False)
            # NOT the whole table. Scanning three columns is enough to decide
            # which rows the conditions will use; the rows themselves are loaded
            # after the conditions are known (see below).
            measure_index = _scan_measurement_index(raw_path, level_map)
            logger.info("Saved raw measurements to %s", raw_path)
            logger.info("Saved correlations to %s", corr_path)
            _clear_spill_dir(spill_dir)
            # Write the measurement record only outside test mode, whose reduced set a
            # later full run must not honour, and only when every measurement job for
            # this split SUCCEEDED. It fingerprints all of `valid_positions`, so after a
            # partial run an unchanged retry would skip the failed position and return
            # rc=0 over an incomplete CSV. A declared no-data "skip" is
            # not a failure and still records, or a monoculture would never resume.
            split_failures = exec_failures - failures_before_split
            if split_failures:
                logger.warning(
                    "%s: %d position(s) failed, so no resume record was "
                    "written — an unchanged re-run will recompute this split "
                    "rather than certify it from a partial result.",
                    split_cap,
                    split_failures,
                )
            # Both records are written at the END of the split, after the
            # neighbourhood tables, the condition bundles and the index are
            # (re)drawn: those are drawn only on this path, and a reuse keeps
            # them, so a run killed between the records and that redraw left
            # the next run reusing tables drawn under the previous map or
            # threshold.
            record_measurement = not test and not split_failures
            # Every per-level view of this split is (re)drawn below under this
            # threshold — in test mode too, so its verifier can ask.
            record_views = not split_failures

        # ---- BASE (distance-independent) outputs ----
        # The per-level curves and the range table pool positions; the
        # correlations CSV above and the index below keep every position.
        level_corr_df = without_sparse_pairs(corr_df, sparse.pairs)
        _log_emptied_levels(corr_df, level_corr_df, f"Radius profile, {split_text}")
        # Per-level views: each names the declared exclusions it leaves out.
        with active_exclusions(gate, left_out_items(sparse, gate)):
            for corr_col, y_label, out_suffix in (
                (
                    "spearman_corr",
                    "Spearman correlation",
                    "spearman_correlation_radius",
                ),
                ("pearson_corr", "Pearson correlation", "pearson_correlation_radius"),
                # Within-frame (time-controlled) robustness panels (Part c).
                (
                    "spearman_within_frame",
                    "Within-frame Spearman correlation",
                    "spearman_within_frame_radius",
                ),
                (
                    "pearson_within_frame",
                    "Within-frame Pearson correlation",
                    "pearson_within_frame_radius",
                ),
                # Phase A1 annulus-resolved interaction profile (signed).
                (
                    "spearman_annulus",
                    "Annulus Spearman correlation",
                    "spearman_annulus_radius",
                ),
                (
                    "pearson_annulus",
                    "Annulus Pearson correlation",
                    "pearson_annulus_radius",
                ),
            ):
                _plot_radius_profile(
                    level_corr_df,
                    base_dir,
                    plot_prefix,
                    channel_meta,
                    run_suffix=run_suffix,
                    corr_col=corr_col,
                    y_label=y_label,
                    out_suffix=out_suffix,
                )
            # Phase A1 — the peak radius of the annulus profile, per (channel,
            # level). Best-effort: empty when the annulus column is absent.
            # The REPORTED interaction range: Dal Co's estimator,
            # from the per-position profiles the workers measured. On a reuse run
            # the workers did not run, so the previous profile table is read back
            # rather than treated as superseded (as the A2 tables are).
            perimeter_df = _perimeter_profile_table(
                base_extras_by_key, perimeter_path, reuse_existing, sparse.pairs
            )
            range_df = _merge_range_tables(
                _interaction_range_table(
                    level_corr_df,
                    min_peak_correlation=settings.min_peak_correlation,
                ),
                _perimeter_range_table(
                    perimeter_df,
                    min_peak_correlation=settings.min_peak_correlation,
                ),
            )
            _plot_perimeter_profile(
                perimeter_df,
                base_dir,
                plot_prefix,
                channel_meta,
                run_suffix=run_suffix,
                min_peak_correlation=settings.min_peak_correlation,
            )
            _clear_other_prefix_tables(
                base_dir,
                settings.output_prefix,
                run_suffix,
                raw_path=raw_path,
                corr_path=corr_path,
                range_path=range_path,
                perimeter_path=perimeter_path,
            )
            if not range_df.empty:
                save_csv_atomic(range_path, sort_for_output(range_df), index=False)
                logger.info("Saved interaction-range summary to %s", range_path)
            else:
                # `corr_df` is present on both paths, so an empty range table is a fit
                # that found nothing NOW — the previous one is superseded, not merely
                # unrefreshed.
                _drop_superseded_table(range_path, "interaction-range summary")
            # A2 nearest-donor (radius-free) — base.
            # Only on the recompute path: `base_extras_by_key` is populated by the
            # workers, so on a reuse run the emitter would see empty frames and
            # treat a table it simply could not rebuild as one this run
            # superseded. The previous tables are read
            # back instead.
            if not reuse_existing:
                _emit_base_neighbourhood_outputs(
                    base_extras_by_key,
                    base_dir,
                    settings.output_prefix,
                    plot_prefix,
                    run_suffix,
                    channel_meta,
                    sparse_pairs=sparse.pairs,
                )

        # ---- CONDITIONS (distance-dependent bundles) ----
        # _build_conditions only needs the distinct (channel, level) groups, which
        # the index carries — so conditions are decided before a single
        # measurement row is loaded.
        conditions = _build_conditions(measure_index, settings)
        _retire_auto_condition(distance_dir)
        # Same tolerance the bundle uses, so the radii chosen here are the radii it
        # will select. Snapping against the index = snapping against the full table.
        snap_tol = max(settings.density_radius_tolerance, settings.step_um)
        wanted_by_cond = _snapped_radii_for_conditions(
            measure_index, conditions, snap_tol
        )
        all_radii = {r for by_r in wanted_by_cond.values() for r in by_r}
        n_swept = (
            int(measure_index["circle_radius_microns"].nunique())
            if "circle_radius_microns" in measure_index.columns
            else 0
        )
        radius_parts_dir = base_dir / f".radius_parts_{split_token}"
        radius_parts = _partition_measurements_by_radius(
            raw_path, all_radii, radius_parts_dir, level_map
        )
        logger.info(
            "Conditions need %d of %d swept radius/radii; partitioned for "
            "per-condition loading",
            len(all_radii),
            n_swept,
        )
        for cond in conditions:
            # [INV-22]: the density panels name the bound grouping factor.
            group_ax = group_axis(settings.source_directory, dict(config))
            set_active_axis(group_ax)  # [INV-22]
            _emit(progress_callback, f"Condition '{cond.name}': distance bundle")
            # Load ONLY this condition's radius/radii, then free them. Holding
            # every condition's rows at once reached 28.8 GB on starvedDrug and was
            # still climbing; one condition is ~10M rows.
            raw_df = _annotate_radius_table(
                _read_condition_rows(radius_parts, wanted_by_cond.get(cond.name, {})),
                level_map,
                settings.pixel_size_um,
            )
            logger.info(
                "Condition '%s': loaded %s row(s) at %d radius/radii",
                cond.name,
                f"{len(raw_df):,}",
                len(wanted_by_cond.get(cond.name, {})),
            )
            _emit_condition_bundle(
                cond,
                distance_dir,
                raw_df,
                settings,
                channel_meta,
                plot_prefix,
                run_suffix,
                group_ax,
                sparse_pairs=sparse.pairs,
                declared=gate.excluded,
                left_out=left_out_items(sparse, gate),
            )
            del raw_df
            gc.collect()

        # ---- Aggregated index (Parquet; a CSV only as the write fallback) ----
        index_records = _interaction_index_records(
            conditions, range_df, corr_df, settings
        )
        _write_interaction_index(base_dir, index_records, run_suffix)

        # Every condition has read its radii and the index is written, so the
        # partitions have no remaining consumer. Cleared HERE rather than in a
        # `finally`: a split that failed keeps them, which is the only case in
        # which they are useful evidence.
        _clear_radius_parts_dir(radius_parts_dir)

        # LAST: every output this split's records stand for is on disk, so a run
        # killed anywhere above leaves no record and the next run re-measures
        # ([INV-21]). A reuse wrote neither and keeps the old ones.
        if record_measurement:
            write_job_manifest(
                base_dir,
                stage="growth_radius_analysis",
                job=f"split '{split_label}'",
                stamp_code=True,
                outputs=[raw_path, corr_path],
                inputs=resume_inputs,
                params=resume_params,
            )
        if record_views:
            write_job_manifest(
                base_dir,
                stage="growth_radius_analysis",
                job=f"per-level views, split '{split_label}'",
                outputs=[],
                params=_level_views_params(config),
                name=LEVEL_VIEWS_RECORD,
            )
        # Not over a sweep that lacks a position: that one has no record either.
        if not test and (reuse_existing or record_measurement):
            write_job_manifest(
                base_dir,
                stage="growth_radius_analysis",
                job=f"figures and tables, split '{split_label}'",
                stamp_code=True,
                outputs=_files_in(base_dir),
                inputs=[raw_path, corr_path],
                params=outputs_params,
                extra={
                    _BUNDLES: {
                        cond.name: [f.name for f in _files_in(distance_dir / cond.name)]
                        for cond in conditions
                    }
                },
                name=SPLIT_OUTPUTS_RECORD,
            )

        splits_with_data += 1
        any_success = True
        logger.info(
            "Interaction-distance analysis complete for %s "
            "(%s position(s), %s condition(s))",
            split_text,
            len(valid_positions),
            len(conditions),
        )

    import re as _re

    if legacy_root.is_dir():
        # Old flat pre-restructure dirs (<prefix>_r10-200s20[/]) are no longer
        # produced; warn so a reused experiment is detected, not silently half-read.
        legacy = sorted(
            d.name
            for d in legacy_root.iterdir()
            if d.is_dir() and _re.search(r"_r\d", d.name) and d not in all_output_dirs
        )
        if legacy:
            logger.warning(
                "Pre-restructure radius directories present (now superseded by "
                "radius_analysis/); they are NOT read by the new layout: %s",
                ", ".join(legacy),
            )
        # `radius_analysis/` is now the CONTAINER of the per-split output dirs, so it is
        # never itself stale even though it isn't in `all_output_dirs`. What is stale is
        # a leftover affixed sibling (`radius_analysis_poor/`) from before the layout
        # moved. Since radius_analysis moved under the scopes the
        # whole tree lives under `whole_chamber/`, so a root `radius_analysis/` is
        # itself the pre-scope copy.
        stale = sorted(
            d.name
            for d in legacy_root.iterdir()
            if d.is_dir() and d.name.startswith(RADIUS_ANALYSIS_DIR)
        )
        if stale:
            logger.warning(
                "Stale radius_analysis directories from previous runs (the layout "
                "moved to whole_chamber/radius_analysis/<split>/; these are not "
                "produced or read by the current code and are safe to delete): %s",
                ", ".join(stale),
            )

    partner_effect_plots = _write_partner_effect(
        config,
        source_dir=settings.source_directory,
        scope_root=analysis_root,
        tracking_root=tracking_root,
        positions=settings.positions,
        selected_splits=settings.selected_splits,
        distances=settings.distances_microns,
        test=test,
        progress_callback=progress_callback,
        sparse_by_split=sparse_by_split,
    )
    sparse_excluded, sparse_notes, coupled_excluded = _sparse_report(sparse_by_split)

    verification = verify_growth_radius_analysis_outputs(config, test=test)

    if not any_success:
        # A monoculture cannot have partners. Skipping is the correct outcome and
        # must return rc=0, or `reanalyse` treats a valid single-channel
        # experiment as a failed chain (measured on the 2026-07-22 experiment: the run aborted
        # here after data_quality/growth_analysis/growth_time all succeeded).
        # Skip ONLY when the experiment positively declares a monoculture. An
        # empty/unset channel selection tells us nothing, so it must keep the
        # rc=1 failure rather than be read as "single-channel".
        monoculture = _declared_monoculture(settings, config)
        if monoculture is not None:
            return _monoculture_skip(monoculture, progress_callback)
        return StageResult(
            "growth_radius_analysis",
            1,
            "Interaction-distance analysis produced no output for any "
            "position/split."
            + stale_note
            + (f" {collision_note}" if collision_note else ""),
            {
                "distance_name_collisions": name_collisions,
                "positions_ok": positions_ok,
                "positions_failed": positions_failed,
                "splits_with_data": splits_with_data,
                "stale_split_folders": stale_folders,
                "verification": verification,
            },
        )

    key_plots = (
        sorted(
            str(p)
            for d in all_output_dirs
            if d.exists()
            for p in d.glob(_RADIUS_PROFILE_GLOB)
        )
        + partner_effect_plots
    )

    # A real failure fails the stage even when other positions succeeded
    # (growth-cluster contract); "no data" skips don't.
    rc = 1 if exec_failures else 0
    # The directories this run did not write still hold the retired analyses'
    # files: swept after a clean real run only, since a --test run writes under
    # Verifications/ and must not touch the real tree.
    retired_removed: list[str] = []
    if not test and rc == 0:
        retired_removed = _sweep_retired_outputs(analysis_root / RADIUS_ANALYSIS_DIR)
    without_partner_data = sorted(
        label for label in skipped_labels if int(label[3:]) not in positions_with_output
    )
    # `positions_ok` counts position-SPLITS (30 = 10 positions x 3 splits), so the
    # message names both and a reader compares the loss list with the positions.
    msg = (
        f"Interaction-distance analysis complete: {splits_with_data} split(s), "
        f"{len(positions_with_output)} position(s) OK "
        f"({positions_ok} position-split(s))"
    )
    if splits_reused:
        msg += (
            f"; {len(splits_reused)} of {len(split_order)} split(s) unchanged since "
            "the last run, outputs kept"
        )
    if without_partner_data:
        msg += (
            f", {len(without_partner_data)} without partner data in any split "
            f"({display_position_names(', '.join(without_partner_data), chamber_labels(config))})"
        )
    if exec_failures:
        msg += f"; {exec_failures} position(s) failed with errors"
    if declared_excluded:
        msg += ". Left out of the per-level statistics (declared): " + "; ".join(
            f"{p} ({r})" for p, r in declared_excluded.items()
        )
    if sparse_excluded:
        msg += ". Left out of the per-level statistics (sparse): " + ", ".join(
            name for names in sparse_excluded.values() for name in names
        )
    if coupled_excluded:
        msg += (
            ". Left out of the per-level statistics (partner below the gate): "
            + ", ".join(name for names in coupled_excluded.values() for name in names)
        )
    if stale_note:
        msg += "." + stale_note
    if collision_note:
        msg += ". " + collision_note
    return StageResult(
        "growth_radius_analysis",
        rc,
        msg,
        {
            # position-SPLITS; `positions_with_output` is the per-position count.
            "positions_ok": positions_ok,
            "positions_with_output": len(positions_with_output),
            "positions_failed": positions_failed,
            "positions_skipped": positions_skipped,
            "positions_without_partner_data": without_partner_data,
            "exec_failures": exec_failures,
            "splits_with_data": splits_with_data,
            # The splits kept whole, neither measured nor drawn.
            "splits_reused": splits_reused,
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
            # splits are declared: named, not swept.
            "stale_split_folders": stale_folders,
            # Bundle names that configured distances share, the one
            # measured listed first.
            "distance_name_collisions": name_collisions,
            # Retired analyses' files removed from directories this run did not
            # write, relative to radius_analysis/.
            "retired_files_removed": retired_removed,
        },
    )


# ---------------------------------------------------------------------------
# partner_effect — the density/depth-adjusted partner slope
# ---------------------------------------------------------------------------
#
# `growth ~ chamber + partner + own + depth` per (split, channel, level, distance) over
# every window of every cell: distance as a COVARIATE, like everything else in
# `radius_analysis/`. This stage writes the files and the record
# (`PARTNER_EFFECT_RECORD`) the verifier checks against disk.

#: This stage's record of the partner_effect files it wrote, at the
#: `radius_analysis/` root beside them ([INV-21]: co-located, two writers' worth
#: of naming — the per-split sweep records live in the split dirs).
PARTNER_EFFECT_RECORD = "_partner_effect_job.json"
#: The fit and its interval, as the record fingerprints them; the
#: same token the table writes in ``se_method``.
PARTNER_EFFECT_FIT_MODEL = "chamber_fixed_effects_cr1_track"

#: Beside each split's sweep CSVs: the sparse-channel threshold its PER-LEVEL views
#: were drawn with. The reuse record leaves the threshold out on
#: purpose (the CSVs keep every position), but the A2 neighbourhood view is
#: drawn only when the sweep recomputes — so without this a changed threshold
#: reused the CSVs and left those figures drawn under the old one.
LEVEL_VIEWS_RECORD = "_level_views_job.json"


def _level_views_params(
    config: Mapping[str, Any], *, quiet: bool = False
) -> dict[str, Any]:
    """What ``LEVEL_VIEWS_RECORD`` fingerprints — run, plan and verifier: the
    sparse threshold AND the declared exclusions. ``quiet`` is the
    verifier's and the preview's: the run prints the gate's notes."""
    return replicate_gate_record(replicate_gate(config, quiet=quiet))


def _level_applies_splits(
    config: Mapping[str, Any], axis: GroupAxis
) -> tuple[bool, set[str]]:
    """``(pooled, splits)``: whether ``axis`` is the pooled one, and the dose
    splits ``level_applies`` is read from — none on a pooled axis, which has no
    treatment level to place (user 2026-11-22), else
    ``analysis.factors.dose_splits`` (empty = unknown). The one rule the fit and
    its record share."""
    pooled = axis.slug == POOLED_AXIS.slug
    return pooled, (set() if pooled else set(dose_splits(config)))


def _partner_effect_params(
    config: Mapping[str, Any], *, axis: GroupAxis | None, quiet: bool = False
) -> dict[str, Any]:
    """What the partner_effect record fingerprints, for writer and verifier ([INV-11]).

    * The sparse-channel gate and the declared exclusions,
      which decide what enters each fit.
    * ``fit_model``: the model and its interval.
    * ``chambers``: the analysed positions' measured back walls, which the depth term
      reads.
    * ``axis``: the slug of a grouped axis other than Cm, because ``level`` is a level
      of that factor. A record without the key is read as Cm's.
    * ``dose_splits`` when a grouped axis has splits declared, or ``axis_pooled`` on a
      pooled axis, because ``level_applies`` is read from them (`_level_applies_splits`).

    The last three are present only when they apply, so an older record still matches
    where they change nothing. ``axis`` is the one the fit grouped by; ``None`` means
    none resolved, and then no table is written. ``quiet`` is the verifier's: the run
    printed the gate's notes.
    """
    params: dict[str, Any] = {
        **replicate_gate_record(replicate_gate(config, quiet=quiet)),
        "fit_model": PARTNER_EFFECT_FIT_MODEL,
    }
    # The depth term reads each chamber's measured back-wall buffer;
    # a record from before any was measured still matches while none is. Only the
    # analysed positions': another's wall, whichever stage measured it, is not
    # read here and must not read these tables as stale.
    if measured := chamber_anchors_record(config):
        settings = _build_settings(config, quiet=True)
        root = _resolve_tracking_root(settings.source_directory)
        analysed = (
            set()
            if root is None
            else {
                pe.label
                for pe in _discover_positions(
                    root, settings.positions or None, config=config
                )
            }
        )
        if chambers := {p: a for p, a in measured.items() if p in analysed}:
            params["chambers"] = chambers
    if axis is not None:
        pooled, splits = _level_applies_splits(config, axis)
        if pooled:
            params["axis_pooled"] = True
        elif axis_slug(axis) != axis_slug(None):
            params["axis"] = axis_slug(axis)
        if splits:
            params["dose_splits"] = sorted(splits)  # dose-splits-exempt: a record key
    return params


def _write_partner_effect(
    config: Mapping[str, Any],
    *,
    source_dir: Path,
    scope_root: Path,
    tracking_root: Path,
    positions: Sequence[int] | None,
    selected_splits: Sequence[str] | None,
    distances: Sequence[float],
    test: bool,
    progress_callback: ProgressCallback | None,
    sparse_by_split: dict[str, SparseChannelPairs] | None = None,
) -> list[str]:
    """Fit and write ``partner_effect_<R>um_whole_chamber.csv`` + one figure per
    channel into ``<scope_root>/radius_analysis/``; return the figures.

    ``sparse_by_split`` is the run's per-split sparse-channel verdicts (shared
    with the sweep, so each split is decided once); absent, it is decided here.

    Best-effort — the sweep beside it must not fail because one adjusted fit
    could not be drawn, and every refusal is a row in the table rather than
    silence. Scope is this stage's own (`positions.selected`, its
    `selected_splits`), over the tables growth_analysis wrote; test mode keeps
    the one position the sweep keeps.
    """
    import pandas as pd

    adjusted_dir = scope_root / RADIUS_ANALYSIS_DIR
    key_plots: list[str] = []
    try:
        pos_entries = _discover_tracking_positions(
            tracking_root, list(positions) if positions else None, config=config
        )
        # The depth term's anchors, each back wall measured and recorded first so
        # the fit and its record read the same buffers; never a position
        # the selection leaves out.
        if not test:
            measure_back_walls(config, [position_name(p) for p, _d in pos_entries])
        if test:
            pos_entries = pos_entries[-1:]
        channels = list(growth_channels(config))
        # The sweep's door: the folders of undeclared splits stay out.
        split_order, _stale = _split_order(
            config,
            tracking_root,
            selected_splits=selected_splits,
            positions=[p for p, _d in pos_entries],
        )
        # Earlier homes are superseded output: the pre-scope root
        # `density_adjusted/` and the `whole_chamber/density_adjusted/` of the first
        # interface scopes.
        for legacy_adjusted in (
            scope_root.parent / DENSITY_ADJUSTED_DIR_NAME,
            scope_root / DENSITY_ADJUSTED_DIR_NAME,
        ):
            if legacy_adjusted.is_dir():
                _clear_stale_outputs(legacy_adjusted, _DENSITY_ADJUSTED_GLOBS)
                with contextlib.suppress(OSError):
                    legacy_adjusted.rmdir()  # only if now empty
        # Grouped OR pooled: an experiment with no grouping factor is
        # ONE level, `all`, like every other per-level analysis — the
        # model needs no level. Only the door's two real errors (no sample sheet,
        # an unresolved `auto`) leave it unfitted, and they name themselves.
        try:
            axis, level_map = group_map_or_pooled(
                source_dir, dict(config), [p for p, _d in pos_entries]
            )
        except (GroupingUnavailable, ValueError, OSError) as exc:
            _emit(
                progress_callback,
                f"Density-adjusted partner effect: {exc} — not fitted.",
            )
            axis, level_map = None, {}
        if sparse_by_split is None:
            # One cache for the fit and the captions: each split decided once.
            sparse_by_split = {}
        rows = (
            _density_adjusted_rows(
                config,
                distances,
                channels,
                source_dir,
                split_order,
                pos_entries,
                progress_callback,
                axis=axis,
                level_map=level_map,
                sparse_by_split=sparse_by_split,
            )
            if axis is not None
            else []
        )
        if adjusted_dir.is_dir():
            _clear_stale_outputs(adjusted_dir, _DENSITY_ADJUSTED_GLOBS)
            (adjusted_dir / PARTNER_EFFECT_RECORD).unlink(missing_ok=True)
        written: list[Path] = []
        if rows:
            adjusted_dir.mkdir(parents=True, exist_ok=True)
            scope_sfx = scope_file_suffix(WHOLE_CHAMBER)
            frame = pd.DataFrame(rows)
            # The axis the rows were grouped by: on a pooled experiment
            # `group_axis` is unbound, and `axis_label` answers an unbound axis
            # with the Cm wording.
            label = axis_label(axis)
            set_active_axis(axis)  # [INV-22]
            for d in dict.fromkeys(r["distance_um"] for r in rows):
                # One table per distance; `split` stays a COLUMN — see
                # _DENSITY_ADJUSTED_GLOBS for why it is not split-partitioned.
                token = f"_{distance_token(d)}{scope_sfx}"
                table = adjusted_dir / f"partner_effect{token}.csv"
                save_csv_atomic(table, frame[frame["distance_um"] == d], index=False)
                written.append(table)
                d_rows = [r for r in rows if r["distance_um"] == d]
                gate = replicate_gate(config)
                with active_exclusions(
                    gate,
                    _partner_effect_left_out(
                        list(dict.fromkeys(r["split"] for r in d_rows)),
                        sparse_by_split,
                        gate,
                    ),
                ):
                    figs = _plot_density_adjusted(
                        d_rows,
                        adjusted_dir,
                        label,
                        suffix=token,
                        distance=f"{d:g} µm",
                        channel_labels=channel_style(
                            resolve_expt_config(
                                config, source_dir, "growth_radius_analysis"
                            )
                        )[0],
                        declared_splits=[
                            name for name, _s, _e in _resolve_split_ranges(config)
                        ],
                    )
                written.extend(Path(f) for f in figs)
                key_plots.extend(figs)
            _emit(
                progress_callback,
                f"Density-adjusted partner effect: {len(rows)} group(s) -> "
                f"{adjusted_dir}/partner_effect_<R>um{scope_sfx}.csv",
            )
            write_job_manifest(
                adjusted_dir,
                stage="growth_radius_analysis",
                job="partner_effect",
                outputs=written,
                params=_partner_effect_params(config, axis=axis),
                name=PARTNER_EFFECT_RECORD,
            )
        else:
            # [INV-21] No fit ran, so nothing may stand as this run's answer: the
            # clear above removed any earlier table and record.
            _emit(
                progress_callback,
                "Density-adjusted partner effect: no group had usable rows — skipped.",
            )
    except Exception:
        logger.warning(
            "Density-adjusted partner effect failed; the radius sweep is unaffected.",
            exc_info=True,
        )
    return key_plots


def _partner_effect_left_out(
    splits: Sequence[str],
    sparse_by_split: Mapping[str, SparseChannelPairs],
    gate: ReplicateGate,
) -> tuple[tuple[str, str], ...]:
    """The chambers each drawn split's verdict took out. The
    partner-effect figure holds ONE PANEL PER SPLIT, so a figure of several
    splits names the split in the reason ("... in starveddrug"): a chamber left out of
    one panel is not left out of its neighbour. A single split needs no name."""
    items: list[tuple[str, str]] = []
    for split in splits:
        verdict = sparse_by_split.get(split)
        if verdict is None:
            continue
        for label, reason in left_out_items(verdict, gate):
            items.append((label, f"{reason} in {split}" if len(splits) > 1 else reason))
    return tuple(items)


#: The former home of the partner-effect tables, now in
#: `whole_chamber/radius_analysis/`, kept to clear what it left.
DENSITY_ADJUSTED_DIR_NAME = "density_adjusted"


#: The one artifact of this stage that is NOT split-partitioned, and it is
#: deliberate: a reader compares one channel's partner effect across the splits
#: (a supplemented, a starved and a drug split, say). Splitting the table into
#: one file per split would put the numbers a reader must compare in three files.
#: `split` is therefore a COLUMN and part of the key. Precedent: data_quality's
#: aggregate `data_quality_verdict.json`.
#: What `density_adjusted/` holds: this run's table + figures, and the
#: pre-scope `partner_effect.csv` a legacy run left at the analysis root.
_DENSITY_ADJUSTED_GLOBS = ("partner_effect*.csv", "partner_effect_*.png")

#: The A1 interaction-range table under ANY `output_prefix`, cleared from each
#: split's radius directory before this run's own is written:
#: interaction_model finds the table by this glob, so one left under an old
#: prefix could be read in place of the current one. Nothing else this stage or
#: another writes into that directory ends in `_interaction_range[_…].csv` (the
#: retired xi figure is a PNG, the condition bundles are in `distance/`). Not
#: named `_OUTPUT_GLOBS`: that name declares the stage's whole output family to
#: the output-tree audit and the wiki rules, which this one table is not.
_RANGE_TABLE_GLOBS: tuple[str, ...] = (
    "*_interaction_range.csv",
    "*_interaction_profile.csv",
)

#: The sweep's raw and correlations tables under ANY `output_prefix`, cleared
#: from each split's radius directory once this run's own two are on disk. The
#: warehouse ingests `*_correlations*.csv` under the radius tree, so a table an
#: old prefix left would be read beside the current one.
#: The clear widens these to `*_raw*.csv` / `*_correlations*.csv`, which can
#: reach this prefix's other tables (a split named `raw`) or a user's file, so
#: `_not_an_old_prefix_sweep_table` narrows it to the exact shape. Not named
#: `_OUTPUT_GLOBS`, for the reason `_RANGE_TABLE_GLOBS` gives.
_SWEEP_TABLE_GLOBS: tuple[str, ...] = ("*_raw.csv", "*_correlations.csv")
_SWEEP_TABLE_STEMS: tuple[str, ...] = ("raw", "correlations")


def _names_a_sweep_table(body: str) -> bool:
    """True when ``body`` (a file name less its suffix and ``.csv``) is
    ``<other>_<stem>`` for a stem of `_SWEEP_TABLE_STEMS`, ``<other>`` not empty."""
    return any(
        body.endswith(f"_{stem}") and len(body) > len(stem) + 1
        for stem in _SWEEP_TABLE_STEMS
    )


def _reads_as_a_sweep_table(path: Path) -> bool:
    """True when ``path``'s header carries a sweep table's columns.

    Both tables, raw and correlations, in every version the readers accept carry
    ``channel`` and a radius (``circle_radius`` or ``circle_radius_microns``). A
    file that cannot be read, or holds no header, is not one.

    Args:
        path: A CSV in a split's radius folder.
    """
    try:
        columns = set(pd.read_csv(path, nrows=0).columns)
    except (OSError, ValueError):
        return False
    return "channel" in columns and bool(
        {"circle_radius", "circle_radius_microns"} & columns
    )


def _not_an_old_prefix_sweep_table(path: Path, *, prefix: str, run_suffix: str) -> bool:
    """True (keep) unless ``path`` is a sweep table written under another prefix.

    A stale table is named ``<other>_<stem><run_suffix>.csv`` exactly, for a stem
    of `_SWEEP_TABLE_STEMS` and the split's own suffix, or ``<other>_<stem>.csv``,
    the spelling without the run suffix, whose header is a sweep table's too
    (`_reads_as_a_sweep_table`: a user's ``notes_raw.csv`` has that shape). A
    name in this split's own spelling is judged by the first rule alone, so in a
    split named ``raw`` this run's other tables, which all end in ``_raw.csv``,
    are kept. Anything else the widened glob reaches is kept, and so is every
    name that starts with this prefix's own ``<prefix>_raw`` /
    ``<prefix>_correlations``: an older spelling of the current tables is the
    current prefix's, which the readers still accept, never removed here.

    Args:
        path: A file the clear's widened glob matched in the split's radius folder.
        prefix: The run's `growth_radius_analysis.output_prefix`.
        run_suffix: The split's file suffix, scope and split token included.
    """
    name = path.name
    if name.startswith(tuple(f"{prefix}_{stem}" for stem in _SWEEP_TABLE_STEMS)):
        return True
    own_spelling = f"{run_suffix}.csv"
    if run_suffix and name.endswith(own_spelling):
        return not _names_a_sweep_table(name[: -len(own_spelling)])
    if not name.endswith(".csv") or not _names_a_sweep_table(name[: -len(".csv")]):
        return True
    return not _reads_as_a_sweep_table(path)


def _level_applies_for(split_token: str, declared_splits: set[str]) -> int | None:
    """1 / 0 / None — the last meaning "cannot tell", which is not "no".

    Deliberately does NOT look at the split's name. Inferring this from the name
    carrying the axis token marked every row "does not apply" on 20260813, whose
    axis is `Antibiotic_uM` and whose treated split is `starvedDrug` — a dead guard
    that reads as a real answer. When `analysis.factors.dose_splits` is unset the
    honest output is unknown.
    """
    if not declared_splits:
        return None
    # Both sides as every analysis spells a split (`starvedDrug` and `starveddrug` meet).
    declared = {sanitize_split_label(str(v)) for v in declared_splits}
    return int(sanitize_split_label(str(split_token)) in declared)


def _depth_um_for_position(
    config: Mapping[str, Any], pos_name: str, y_px: np.ndarray, pixel_size_um: float
) -> np.ndarray:
    """Chamber depth in µm from the OPENING for one position's centroids.

    Through the shared door ``_helpers._depth_um``: within-crop depth from the
    opening edge plus ``depth_offset_um = chamber_depth_microns − crop_height_um``,
    the convention ``growth_depth_analysis`` reports. The offset
    differs between positions, and this fit POOLS positions, so it is not a
    constant shift here. A position whose orientation cannot be resolved yields
    NaN, which the estimator then drops: a wrong depth is worse than a missing
    one, because the depth term's slope is reported as a result (``b_depth``),
    not only used as an adjustment.
    """
    return np.asarray(_depth_um(config, pos_name, y_px, pixel_size_um), dtype=float)


def _density_adjusted_rows(
    config: Mapping[str, Any],
    distances: Sequence[float],
    channels: Sequence[str],
    source_dir: Path,
    split_order: list[str],
    pos_entries: list[tuple[int, Path]],
    progress_callback: ProgressCallback | None,
    *,
    axis: GroupAxis,
    level_map: Mapping[int, Any],
    sparse_by_split: dict[str, SparseChannelPairs] | None = None,
) -> list[dict]:
    """One adjusted fit per (split, channel, level, distance). Read-only.

    ``axis`` / ``level_map`` are ``group_map_or_pooled``'s answer. With no grouping
    factor every position is the one level `all` of the `Pooled` axis, and each (split,
    channel, distance) gets one fit. A sheet that gives only some positions
    a level yields no rows, and the message says so.

    A ``(position, channel)`` below ``growth_analysis.min_cells_per_frame`` does not
    enter a fit. There is one verdict per split
    (``_sparse_gate_for_split``).

    Runs AFTER the split loop, over the ``_updated.csv`` files growth_analysis wrote.
    Each is joined to the ``proximity_strack.csv`` beside it through
    ``label_stack_ids``, because that table is keyed by the label stack's ids. A table
    with no proximity file is named and not fitted. Every window of every cell enters:
    distance here is a COVARIATE, never a selection.
    """
    import pandas as pd

    # The ONE door for partial coverage. This table drops a position with no
    # level, which is exactly the silent loss the contract bans: wholly absent is
    # "run ungrouped", wholly present is "group", PARTLY present is a data error.
    # Judged against the positions this pass will actually read.
    coverage = level_coverage([p for p, _d in pos_entries], level_map)
    if coverage.status == "partial":
        _emit(
            progress_callback,
            "Density-adjusted estimator: sample sheet covers only some positions "
            f"({display_position_list(config, coverage.missing)}) — skipping "
            "rather than reporting a table built from a subset.",
        )
        return []
    pixel_size_um = _resolve_pixel_size_um(config)
    # WHICH factor `level` is a level of, on every row. `level` holds display
    # labels, so `name_axis_columns` would put strings under the factor's value
    # column; this is instead the pair `growth_aggregate` writes (`level` +
    # `axis_factor`), which a mixed-corpus reader can key on.
    axis_factor = str(axis.name)
    # A pooled experiment has no treatment, so there is no split to name and
    # none to place: `level_applies` is blank there whatever `dose_splits`
    # says (user 2026-11-22).
    pooled, declared_dose_splits = _level_applies_splits(config, axis)
    if not declared_dose_splits and not pooled:
        _emit(
            progress_callback,
            "Density-adjusted estimator: analysis.factors.dose_splits is unset, so "
            "`level_applies` is UNKNOWN (blank) rather than 0 — set it to the "
            "split(s) that actually received the treatment.",
        )

    rows: list[dict] = []
    #: (pos, channel, split) with growth rows but no proximity table to join.
    unmeasured: list[str] = []
    if sparse_by_split is None:
        sparse_by_split = {}
    gate = replicate_gate(config)
    for split_token in split_order:
        sparse = _sparse_gate_for_split(
            sparse_by_split, source_dir / ANALYSIS_DIR_NAME, split_token, gate
        )
        #: (channel, level) groups a sparse pair was dropped from, to name any
        #: the gate left with no position at all.
        gated_groups: set[tuple[str, Any]] = set()
        # Is the dose actually APPLIED in this split? Grouping by level across splits
        # compares LABELS, not doses. NOT INFERRED from the split name (a split need not
        # carry the axis token; that guard marked every row "does not apply"): read from
        # `analysis.factors.dose_splits`, and UNKNOWN (empty) when unset or when the
        # axis is the pooled one (no level to apply), never 0.
        level_applies = _level_applies_for(split_token, declared_dose_splits)
        by_group: dict[tuple[str, Any, float], list[dict]] = {}
        # The group is (channel, cell type): a channel carrying two cell types
        # (a plate mixing orientations) is fitted as two.
        identity, _source = member_cell_identity(
            source_dir, dict(config), source_dir / ANALYSIS_DIR_NAME
        )
        mixed = mixed_channels(identity)
        for pos_num, pos_dir in pos_entries:
            level = level_map.get(pos_num)
            if level is None:
                continue
            for channel in channels:  # the strain channels
                if (int(pos_num), str(channel)) in sparse.pairs:
                    gated_groups.add((str(channel), level))
                    continue
                files = _lineage_with_rates(pos_dir, channel, split_token)
                if files is None:
                    continue
                updated = files.updated_csv
                table = files.proximity_csv
                if not table.is_file():
                    unmeasured.append(
                        f"{display_position_number(config, pos_num)}/{channel}"
                        + (
                            f"/{split_title_part(split_token)}"
                            if split_title_part(split_token)
                            else ""
                        )
                    )
                    continue
                try:
                    df = pd.read_csv(
                        updated,
                        usecols=lambda c: (
                            c
                            in {
                                "trackID",
                                "source_trackID",
                                "frame",
                                "growth_rate_sliding_window",
                                "y",
                            }
                        ),
                    )
                    prox = pd.read_csv(table)
                except (OSError, ValueError) as exc:
                    logger.warning(
                        "Density-adjusted read failed for %s: %s", updated, exc
                    )
                    continue
                needed = {"trackID", "frame", "growth_rate_sliding_window", "y"}
                if not needed.issubset(df.columns) or df.empty:
                    continue
                df = df.assign(
                    _label=label_stack_ids(df).astype(int),
                    frame=df["frame"].astype(int),
                )
                joined = df.merge(
                    prox.rename(columns={"trackID": "_label"}),
                    on=["_label", "frame"],
                    how="left",
                )
                depth = _depth_um_for_position(
                    config,
                    pos_dir.name,
                    joined["y"].to_numpy(dtype=float),
                    pixel_size_um,
                )
                # Cluster keys for the fit's standard errors: rows are
                # overlapping windows of one track, many tracks to a chamber. The
                # ORIGINAL track (a jump-gate segment is still the same cell), and
                # keyed with the position, because track ids restart per chamber.
                track_col = (
                    "source_trackID"
                    if "source_trackID" in joined.columns
                    else "trackID"
                )
                track_key = int(pos_num) * _TRACK_KEY_STRIDE + joined[
                    track_col
                ].to_numpy(dtype=np.int64)
                pos_key = np.full(len(joined), int(pos_num), dtype=np.int64)
                for d in distances:
                    own_col, par_col = (
                        own_fraction_column(d),
                        partner_fraction_column(d),
                    )
                    if own_col not in joined.columns or par_col not in joined.columns:
                        continue
                    group = experiment_cell_group(identity, pos_num, channel, mixed)
                    by_group.setdefault((group, level, d), []).append(
                        {
                            "growth": joined["growth_rate_sliding_window"].to_numpy(
                                dtype=float
                            ),
                            "own": joined[own_col].to_numpy(dtype=float),
                            "partner": joined[par_col].to_numpy(dtype=float),
                            "depth": depth,
                            "position": pos_key,
                            "track": track_key,
                        }
                    )

        emptied = [
            f"{c} {level_text(lv, axis)}"
            for c, lv in sorted(
                gated_groups, key=lambda g: (g[0], _level_sort_key(g[1]))
            )
            if not any(k[0] == c and k[1] == lv for k in by_group)
        ]
        if emptied:
            logger.warning(
                "partner_effect, %s: no non-sparse position left for %s — "
                "no fit there.",
                split_log_phrase(split_token),
                ", ".join(emptied),
            )
        # A numeric level sorts as a number (4 before 20; `str` put 20 first),
        # a text level after them, lexically; the figure keeps this order.
        for (channel, level, d), parts in sorted(
            by_group.items(),
            key=lambda kv: (kv[0][0], _level_sort_key(kv[0][1]), kv[0][2]),
        ):
            growth = np.concatenate([p["growth"] for p in parts])
            own = np.concatenate([p["own"] for p in parts])
            partner = np.concatenate([p["partner"] for p in parts])
            depth = np.concatenate([p["depth"] for p in parts])
            fit = partner_effect_adjusted(
                growth,
                partner,
                own,
                depth,
                position=np.concatenate([p["position"] for p in parts]),
                track=np.concatenate([p["track"] for p in parts]),
            )
            rows.append(
                {
                    "split": split_token,
                    "channel": channel,
                    "level": level_text(level, axis),
                    AXIS_FACTOR_COLUMN: axis_factor,
                    # Blank, not 0, when unknown — see level_applies above.
                    "level_applies": "" if level_applies is None else level_applies,
                    "distance_um": float(d),
                    "n_rows": int(growth.size),
                    **fit,
                    "vif_unreliable": int(
                        np.isfinite(fit["vif"]) and fit["vif"] >= _VIF_UNRELIABLE
                    )
                    if np.isfinite(fit["vif"])
                    else 1,
                }
            )

    if unmeasured:
        _emit(
            progress_callback,
            f"Density-adjusted estimator: {len(unmeasured)} table(s) have no "
            f"{PROXIMITY_CSV_NAME} — run `proximity` first; not fitted: "
            + ", ".join(unmeasured[:10])
            + (" …" if len(unmeasured) > 10 else ""),
        )
    return rows


#: position × stride + track id = one cell's cluster key across a pooled fit;
#: STRACK track ids stay far below it.
_TRACK_KEY_STRIDE = 10_000_000


def _lineage_with_rates(
    pos_dir: Path, channel: str, split_token: str
) -> SplitLineage | None:
    """One position/channel/split's lineage outputs when its ``_updated.csv``
    exists, else None.

    Through the lineage-output door, as the sweep reads it (`_build_channel_resources`):
    `ROOT_SPLIT_TOKEN` finds only the unsplit ``lineage/``, never a split folder
    standing in for a position that has none.
    """
    files = split_lineage(pos_dir, channel, split_token, log=logger)
    if files is None:
        return None
    return files if files.updated_csv.exists() else None


def _plot_density_adjusted(
    rows: list[dict],
    out_dir: Path,
    axis_label: str,
    *,
    suffix: str = "",
    distance: str = "",
    channel_labels: Mapping[str, str] | None = None,
    declared_splits: Sequence[str] = (),
) -> list[str]:
    """β_partner with 95% CI, per channel, one panel per split, the panels in
    the order ``declared_splits`` (``splits.split_ranges``) gives them.

    A bar/point plot rather than a line: the axis may be CATEGORICAL (a medium
    name, a strain pairing), so joining levels with a line would assert an order
    the data does not have. Levels are ordered by first appearance.
    """
    from matplotlib.figure import Figure

    written: list[str] = []
    channels = sorted({r["channel"] for r in rows})
    splits = in_declared_order((r["split"] for r in rows), declared_splits)
    for channel in channels:
        chan_rows = [r for r in rows if r["channel"] == channel]
        if not chan_rows:
            continue
        # constrained layout, not the default: with rotated tick labels and one
        # panel per split the default box let a panel's y-label sit on top of its
        # neighbour's data, and ran the tick labels off the bottom edge.
        # Long categorical levels (a Species pairing is ~45 characters) take
        # height from the axes; at a fixed 4 in the axes shrank below the
        # y-label, which then ran off the top edge. Wrapped labels
        # through the shared door, and the figure grows with their line count.
        tick_lines = max(
            (wrap_level(str(r["level"])).count("\n") + 1 for r in chan_rows),
            default=1,
        )
        fig = Figure(
            figsize=(4.0 * max(1, len(splits)), 4.0 + 0.25 * (tick_lines - 1)),
            layout="constrained",
        )
        axes = fig.subplots(1, len(splits), squeeze=False)[0]
        for idx, (ax, split) in enumerate(zip(axes, splits, strict=False)):
            sub = [r for r in chan_rows if r["split"] == split]
            levels = [r["level"] for r in sub]
            beta = [r["b_partner"] for r in sub]
            lo = [r["b_partner"] - r["ci95_lo"] for r in sub]
            hi = [r["ci95_hi"] - r["b_partner"] for r in sub]
            xs = list(range(len(levels)))
            ax.axhline(0.0, color="0.6", linewidth=0.8, zorder=1)
            ax.errorbar(xs, beta, yerr=[lo, hi], fmt="o", capsize=3, zorder=2)
            ax.set_xticks(xs)
            ax.set_xticklabels(levels)
            _apply_plot_style(
                ax,
                xlabel=axis_label,
                # Only the leftmost panel is labelled: repeating it put the text
                # of one panel on top of the data of the one before it.
                ylabel="Partner effect per 0.1 density" if idx == 0 else "",
                title=" — ".join(
                    x
                    for x in (
                        (channel_labels or {}).get(str(channel).lower(), channel),
                        split_title_part(split),
                        distance,
                    )
                    if x
                ),
            )
            fit_category_ticks(ax, levels)
        # Panels autoscale INDEPENDENTLY (a shared axis collapses a treated split's
        # trend to a dot), so say so on the figure: sign and trend compare across
        # panels, height does not. At the TOP: constrained layout reserves suptitle
        # space there; at the bottom it ran through the middle panel's x-label.
        # One panel has nothing to compare against, so no caption.
        if len(splits) > 1:
            fig.suptitle(
                "y-scales differ per panel — compare sign and trend, not height",
                fontsize="small",
            )
        # Channel casing is preserved, not lower-cased: "one channel casing
        # throughout" is the naming contract, and the maintainers' output-tree
        # audit flags `_gfp` / `_mcherry` as a contract problem.
        dest = out_dir / f"partner_effect_{channel}{suffix}.png"
        _save_figure_atomic(fig, dest, dpi=PLOT_DPI)
        written.append(str(dest))
    return written


def run(
    config: Mapping[str, Any],
    *,
    test: bool = False,
    progress_callback: ProgressCallback | None = None,
) -> StageResult:
    """Run the interaction-distance analysis.

    Writes the sweep over radii, its peak table and the nearest-donor tables per
    split at the ``radius_analysis/`` base, and one ``distance/manual_<R>um/``
    bundle per ``growth_radius_analysis.distances_microns`` entry.

    A split whose sweep and other outputs are current is kept, and
    `details["splits_reused"]` names it; one whose sweep alone is current is drawn
    again from it. ``partner_effect`` reads every split, so it is fitted on every
    run. ``--force`` and test mode keep nothing.

    Without `growth_radius_analysis.selected_splits`, a lineage folder of an
    undeclared split, and the unsplit root once splits are declared, are named in
    `details["stale_split_folders"]`, not swept. A successful real run
    removes the retired analyses' files (`RETIRED_ANALYSES`) and lists them in
    `details["retired_files_removed"]`.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`).
        test: Test mode (`--test`): the highest-numbered position and the first
            `TEST_MAX_RADII` radii plus the configured distances, under
            `Growth_rates_analysis/Verifications/`. Never reuses a measurement.
        progress_callback: Called with each progress message (one string) on the driver;
            `None` sends them to the log at INFO instead.
    """
    return _run_single(config, test=test, progress_callback=progress_callback)


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------


def _base_dir_glob(radius_dir: Path, pattern: str) -> list[Path]:
    """``pattern``'s matches in every base directory under ``radius_dir``.

    A base directory is ``radius_dir`` itself (unsplit) or one split folder
    below it, and every file the verifier reads sits directly in one. ``*/``
    enters a split folder that is a link, where ``**`` never does, so a linked
    split read as missing. Paths stay as found, never resolved,
    so a split is named, and scoped, by its folder.
    """
    return [*radius_dir.glob(pattern), *radius_dir.glob(f"*/{pattern}")]


def verify_growth_radius_analysis_outputs(
    config: Mapping[str, Any],
    *,
    test: bool = False,
) -> dict[str, Any]:
    """Check that the radius analysis wrote every output the current config asks for.

    It covers the positions, splits and settings the run covers, and refuses outputs
    left by a run with others. An experiment with one strain is a skip, never a
    failure.

    Args:
        config: The experiment config.
        test: Check the outputs of a ``--test`` run instead.

    Returns:
        ``ok``, the files ``found`` and ``missing``, and an ``error`` where there is
        one.
    """
    try:
        settings = _build_settings(config, quiet=True)
    except Exception as exc:  # noqa: BLE001 - besteffort
        return {"ok": False, "error": str(exc), "found": [], "missing": []}

    # A declared monoculture is the run's rc=0 skip, which writes nothing: there
    # is nothing to verify, never a failure ([INV-11]).
    monoculture = _declared_monoculture(settings, config, quiet=True)
    if monoculture is not None:
        return {
            "ok": True,
            "skipped": True,
            "reason": MONOCULTURE_SKIP_REASON,
            "channels": monoculture,
            "found": [],
            "missing": [],
        }

    # Mirror run()'s output root, including the test-mode redirect ([INV-11]) —
    # a verifier left on the production tree would pass a test run against the
    # PREVIOUS real run's outputs, which is the defect VerificationIsTiedToThisRun
    # exists to prevent.
    analysis_dir = settings.source_directory / ANALYSIS_DIR_NAME
    if test:
        analysis_dir = analysis_dir / VERIFICATIONS_DIR_NAME
    analysis_dir = _scope_root(analysis_dir)
    prefix = settings.output_prefix
    # The splits run() swept, through the resolver it asks: a restricted run
    # leaves an earlier run's bundles for the other splits in place, and those are
    # not this run's output to pass or fail ([INV-11]). Every file this
    # verifier reads sits directly in a split's base directory.
    in_scope_dirs = selected_split_dirs(
        analysis_dir / RADIUS_ANALYSIS_DIR, settings.selected_splits
    )
    # Nor an earlier run's bundles for a split the config no longer declares (or
    # the pre-split flat one): run() left those folders alone.
    left_out: set[Path] = set()
    order: list[str] = []
    positions: list[_PositionEntry] = []
    tracking_root = _resolve_tracking_root(settings.source_directory)
    if tracking_root is not None:
        try:
            order, stale_folders = _split_order(
                config,
                tracking_root,
                selected_splits=settings.selected_splits,
                positions=settings.positions,
            )
        except ValueError as exc:
            return {"ok": False, "error": str(exc), "found": [], "missing": []}
        # What run() would refuse is not verified on an earlier run's.
        positions = _discover_positions(
            tracking_root, settings.positions or None, config=config
        )
        refusal = _cell_props_refusal(
            config, positions[-1:] if test else positions, channel_pair(config), order
        )
        if refusal:
            return {"ok": False, "error": refusal, "found": [], "missing": []}
        left_out = stale_split_output_dirs(
            analysis_dir / RADIUS_ANALYSIS_DIR, order, stale_folders
        )

    def _in_scope(paths: Iterable[Path]) -> list[Path]:
        return sorted(
            p
            for p in paths
            if (in_scope_dirs is None or p.parent in in_scope_dirs)
            and p.parent not in left_out
        )

    radius_dir = analysis_dir / RADIUS_ANALYSIS_DIR
    patterns = [
        f"{prefix}_correlations*.csv",
        f"{prefix}{_RADIUS_PROFILE_GLOB}",
    ]
    found = []
    for pattern in patterns:
        found.extend(_in_scope(_base_dir_glob(radius_dir, pattern)))

    if not found:
        return {
            "ok": False,
            "found": [],
            "missing": [str(analysis_dir / RADIUS_ANALYSIS_DIR)],
        }

    # [INV-11] The fixed distances are what the analysis is FOR, so verify checks
    # them by name. This is the check whose absence let the regression it now
    # guards stand: `configs` shipped empty, the 2026-08-04 experiment produced no manual bundle
    # at all, and verification passed on the `auto` manifest alone. Every base
    # directory holds a correlations table; each must carry every configured one.
    base_dirs = sorted(
        {
            p.parent
            for p in _in_scope(
                _base_dir_glob(radius_dir, f"{prefix}_correlations*.csv")
            )
        }
    )
    expected_conditions = [
        _manual_condition_name(r_um)
        for r_um in _manual_condition_radii(settings.distances_microns)
    ]
    missing_conditions = [
        str(base / DISTANCE_DIR / name)
        for base in base_dirs
        for name in expected_conditions
        if not (base / DISTANCE_DIR / name / "manifest.json").is_file()
    ]
    if missing_conditions:
        return {
            "ok": False,
            "error": (
                "configured interface distance(s) produced no bundle: "
                + ", ".join(sorted({Path(p).name for p in missing_conditions}))
            ),
            "found": [str(p) for p in found],
            "missing": missing_conditions,
        }
    found.extend(
        base / DISTANCE_DIR / name / "manifest.json"
        for base in base_dirs
        for name in expected_conditions
    )

    # The per-level views: drawn under THIS sparse-channel threshold.
    # No record, or one without a fingerprint, predates it and reads stale until
    # the stage re-runs (user, 2026-10-18).
    views_stale = [
        f"{base.name}: {reason}"
        for base in base_dirs
        if (
            reason := manifest_contradicts_disk(
                base,
                owns_dir=False,
                name=LEVEL_VIEWS_RECORD,
                params=_level_views_params(config, quiet=True),
                require_params=True,
                require_manifest=True,
            )
        )
    ]
    if views_stale:
        return {
            "ok": False,
            "error": "per-level views: " + "; ".join(views_stale),
            "found": [str(p) for p in found],
            "missing": [str(base / LEVEL_VIEWS_RECORD) for base in base_dirs],
        }

    # The levels the tables carry are the CURRENT map's: the same detector the
    # reuse decision asks, so a sheet changed since the last run reads stale here
    # exactly when run() would re-measure ([INV-11]).
    try:
        level_map = _position_level_map(settings.source_directory, config)
    except Exception:  # noqa: BLE001 - besteffort: the run reports a bad sheet
        level_map = None
    levels_stale: list[str] = []
    if level_map is not None:
        for corr_csv in found:
            if corr_csv.suffix != ".csv" or not corr_csv.name.startswith(
                f"{prefix}_correlations"
            ):
                continue
            try:
                moved = _levels_moved_since_measured(corr_csv, level_map)
            except (OSError, ValueError):
                continue  # unreadable is not this check's to report, as below
            if moved:
                levels_stale.append(
                    f"{corr_csv.parent.name}: {_moved_levels_reason(moved)}"
                )
    if levels_stale:
        return {
            "ok": False,
            "error": "levels: " + "; ".join(levels_stale),
            "found": [str(p) for p in found],
            "missing": [],
        }

    # Everything beside the sweep, against the record of the run that drew it, as
    # run() decides. A split without one was drawn before the record existed and is
    # judged by the checks around this one.
    drawn_current: set[Path] = set()
    drawn_stale: list[str] = []
    for base, split_token in (
        [(split_output_dir(radius_dir, t), t) for t in order]
        if level_map is not None
        else []
    ):
        if (
            base not in base_dirs
            or not job_manifest_path(base, SPLIT_OUTPUTS_RECORD).is_file()
        ):
            continue
        scope = _resolve_split_scope(
            positions,
            [split_token] if split_token else None,
            split_text=split_log_phrase(split_token),
            pair=channel_pair(config),
            split_token=split_token,
            quiet=True,
        )
        decision = _split_outputs_decision(
            base,
            [
                apply_suffix_to_path(base / f"{prefix}_{table}.csv", scope.run_suffix)
                for table in ("raw", "correlations")
            ],
            _split_outputs_params(
                config,
                settings,
                scope.valid_positions,
                split_token,
                level_map=level_map or {},
                sparse=sparse_channel_pairs(
                    settings.source_directory / ANALYSIS_DIR_NAME,
                    split_token,
                    settings.gate,
                ),
            ),
            force=False,
        )
        if decision.complete:
            drawn_current.add(base)
        else:
            drawn_stale.append(f"{split_log_phrase(split_token)}: {decision.reason}")
    if drawn_stale:
        return {
            "ok": False,
            "error": "figures and tables: " + "; ".join(drawn_stale),
            "found": [str(p) for p in found],
            "missing": [],
        }

    # [INV-11] Don't pass on stale output from a prior run with a different
    # position set: the per-position raw CSVs must fall within the configured
    # scope (a subset is fine — splits/skips legitimately drop positions).
    expected_positions = set(_resolve_positions_int(config))
    if expected_positions:
        import pandas as pd

        csv_positions: set[int] = set()
        for raw_csv in _in_scope(_base_dir_glob(radius_dir, f"{prefix}_raw*.csv")):
            if raw_csv.parent in drawn_current:
                # Its record names this very table and the positions in it.
                continue
            # ONE COLUMN, IN BOUNDED CHUNKS. This read is only ever asking which
            # position numbers appear, and `pd.read_csv(raw_csv)` materialised the
            # whole multi-gigabyte table to answer it. The analysis itself moved
            # `_scan_measurement_index` and `_partition_measurements_by_radius` to
            # bounded chunks precisely because that allocation exceeds driver RAM —
            # so verification, which runs at the END of every successful run, put
            # the whole table back. A streamed analysis could therefore be killed
            # by its own automatic verification.
            try:
                header = pd.read_csv(raw_csv, nrows=0)
            except Exception:  # noqa: BLE001 - besteffort
                # Unreadable or malformed: not this check's business to report, as
                # before. A file that cannot be parsed is not evidence of an
                # out-of-scope position.
                continue
            col = next(
                (c for c in ("position_numeric", "position") if c in header.columns),
                None,
            )
            if not col:
                continue
            try:
                for chunk in pd.read_csv(
                    raw_csv, usecols=[col], chunksize=_RAW_SCAN_CHUNK_ROWS
                ):
                    nums = pd.to_numeric(chunk[col], errors="coerce").dropna()
                    csv_positions |= {int(v) for v in nums.unique()}
            except Exception:  # noqa: BLE001 - besteffort
                continue
        out_of_scope = sorted(csv_positions - expected_positions)
        if out_of_scope:
            return {
                "ok": False,
                "error": (
                    "raw measurement CSV contains positions outside the configured "
                    f"scope (likely stale): {out_of_scope}"
                ),
                "found": [str(p) for p in found],
                "missing": [],
            }
    # partner_effect: answered by the record run() wrote beside the
    # tables, never by their presence — a stale table must not verify a run that
    # wrote none. An absent record is not a contradiction (no fit had rows, or a
    # tree written before this stage owned the fit).
    adjusted_dir = analysis_dir / RADIUS_ANALYSIS_DIR
    # The axis the writer grouped by, through its door: `level_applies` is read
    # from it, and so is the record. The axis does not depend on the
    # positions (they only fill a pooled level map), so none are passed. Where
    # it no longer resolves, a record holding either axis key still reads stale.
    try:
        axis: GroupAxis | None = group_map_or_pooled(
            settings.source_directory, dict(config), []
        )[0]
    except (GroupingUnavailable, ValueError, OSError):
        axis = None
    reason = manifest_contradicts_disk(
        adjusted_dir,
        owns_dir=False,
        name=PARTNER_EFFECT_RECORD,
        params=_partner_effect_params(config, axis=axis, quiet=True),
    )
    if reason:
        return {
            "ok": False,
            "error": f"partner_effect: {reason}",
            "found": [str(p) for p in found],
            "missing": [str(adjusted_dir / PARTNER_EFFECT_RECORD)],
        }
    found.extend(sorted(adjusted_dir.glob("partner_effect_*.csv")))
    return {"ok": True, "found": [str(p) for p in found], "missing": []}
