from __future__ import annotations

import gc
import json
import logging
import math
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np

from friendchip.config.adapters import source_dir_path, source_directory
from friendchip.io.frame_times import FRAME_TIMES_NAME, load_frame_minutes
from friendchip.io.splits import (
    VERIFICATIONS_DIR_NAME,
    split_file_suffix,
    split_output_dir,
)
from friendchip.io.tempnames import is_temp_name
from friendchip.runners._helpers import (
    _MASK_SUFFIX_MAP,
    JOB_MANIFEST_NAME,
    OPTICAL_FLOW_METHOD,
    PLOT_DPI,
    SEGMENTATION_DIR_NAME,
    ConfigRefusedError,
    GrowthOfGeometry,
    ProgressCallback,
    _apply_plot_style,
    _chamber_orientation,
    _clear_stale_outputs,
    _collect_masks,
    _emit,
    _fit_title,
    _flux_line_row,
    _generate_main_roi,
    _now_utc,
    _parse_position_index,
    _resolve_channels,
    _resolve_positions,
    _resolve_split_ranges,
    _save_figure_atomic,
    _section,
    _test_reduce_positions,
    _tiff_root,
    _validate_roi,
    chamber_aliases,
    config_switch,
    declared_interval_min,
    frame_pair_stride,
    growth_of_geometry,
    manifest_contradicts_disk,
    optical_flow_channel_dirs,
    optical_flow_job_dir,
    read_job_manifest,
    reporter_channels,
    retired_mask_type_refusal,
    run_jobs_parallel,
    save_json_atomic,
    save_text_atomic,
    write_job_manifest,
)
from friendchip.runners._helpers import (
    _frame_number_strict as _frame_number,
)
from friendchip.runners._helpers import (
    load_h5_dataset as _load_h5_dataset,
)
from friendchip.stages.base import StageResult, disabled_result

logger = logging.getLogger("friendchip.growth_of")

_NO_SOURCE_DIRECTORY = "paths.source_directory is not set"

# The output root, and — deliberately — the ONLY module-level `*_DIR_NAME` here:
# the maintainers' output-tree audit pairs a runner's
# `_OUTPUT_GLOBS` with its single directory constant and skips a module that
# declares two. `Optical_flow_analysis` is this stage's INPUT and stays a literal
# for exactly that reason.
OPTICAL_FLOW_GR_DIR_NAME = "Optical_flow_GR"

# What this runner writes into one job directory (plus the per-position summary one
# level up). Declared PRECISELY; `_stale_patterns` widens at the point of use. The
# single- and multi-ROI families share the SAME directory; only one can be present
# after any given run, which is why the non-default half carries `audit-exempt:`.
_OUTPUT_GLOBS: tuple[str, ...] = (
    "growth_rates_xROI.txt",
    "boundary_fluxes_xROI.txt",
    "column_slice_growth_rates.txt",
    "band_slice_growth_rates.txt",
    "boundary_fluxes_columns.txt",
    "boundary_fluxes_bands.txt",
    "growth_rate_plot_xROI.png",
    "position_summary_xROI.csv",
    # audit-exempt: single-ROI output. `analysis_type` defaults to "multi", so on
    # a default-configured experiment these are correctly absent — but they must
    # still be CLEARED, or a tree switched from single to multi keeps a stale
    # single-ROI rate beside the new one.
    "growth_rates.txt",
    "boundary_fluxes.txt",  # audit-exempt: single-ROI output
    "growth_rate_plot.png",  # audit-exempt: single-ROI output
    "position_summary.csv",  # audit-exempt: single-ROI output
    # Written by BOTH modes, so no exemption.
    "flux_decomposition.png",
    "roi_visualization.png",
)

# Conservative per-job RAM budget for the adaptive-concurrency paradigm
# (probe→size→cap): a worker loads the optical-flow HDF5 fields (float32) for a
# combo×split. Passed to run_jobs_parallel(ram_per_job_bytes=…) to size by RAM.
_DEFAULT_RAM_PER_JOB_BYTES = 1536 * 2**20


def _filter_by_split(
    files: list[Path],
    split_ranges: list[tuple[str, int, int]],
    split_name: str,
) -> list[Path]:
    """Keep the frames inside ``split_name``'s range; empty when it has none.

    An unresolvable name must NOT fall back to the whole experiment. A split is a
    sequential media regime, so the fallback wrote whole-experiment growth into
    the requested split's folder and labelled it with that split's name — the one
    thing "never pool the splits" forbids. Returning nothing makes the caller fail
    that named job instead. ``run()`` refuses such a name up front;
    this is the second door, for a direct caller.
    """
    if split_name == "":
        return files
    for name, fs, fe in split_ranges:
        if name == split_name:
            return [f for f in files if fs <= _try_frame_number(f, -1) <= fe]
    logger.warning(
        "Split %r has no frame range in splits.split_ranges — refusing to analyse "
        "the full experiment under that name.",
        split_name,
    )
    return []


def _resolve_split_names(
    config: Mapping[str, Any],
    split_ranges: list[tuple[str, int, int]],
    *,
    test: bool,
) -> tuple[list[str], list[str]]:
    """``(runnable split names, selected names that resolve to no range)``.

    The ONE door both ``run()`` and ``verify_outputs`` resolve splits through, so
    the two cannot drift ([INV-11]). Deliberately UNSPLIT work — an empty
    ``splits.selected`` — stays valid and is returned as the single name ``""``;
    what is refused is a NON-empty name with no bounds, which
    ``splits.split_ranges`` also drops silently when its ``range`` is not a
    two-element list (``_resolve_split_ranges``). ``test`` keeps the first name
    only, exactly as ``run()`` does, so the verifier inherits the reduction.
    """
    selected = [str(s) for s in (_section(config, "splits").get("selected") or [])]
    names = [s for s in selected if s] or [""]
    if test:
        names = names[:1]
    known = {name for name, _s, _e in split_ranges}
    unresolved = [s for s in names if s and s not in known]
    return [s for s in names if not s or s in known], unresolved


def _unresolved_splits_message(unresolved: list[str]) -> str:
    """Why an unrunnable split name is a refusal and not a full-experiment pass."""
    return (
        "splits.selected names "
        + ", ".join(repr(s) for s in unresolved)
        + ", which splits.split_ranges does not define, or not as [start, end]. "
        "Running it would write whole-experiment growth under that split's name. "
        "Fix or remove the selection."
    )


def _try_frame_number(path: Path, default: int) -> int:
    try:
        return _frame_number(path)
    except ValueError:
        return default


# ---------------------------------------------------------------------------
# HDF5 flow loading
# ---------------------------------------------------------------------------


def _load_flow_data(data_dir: Path) -> tuple[np.ndarray | None, np.ndarray | None]:
    """Return (flow_x, flow_y) arrays, loading from either cartesian or polar files."""
    fx = _load_h5_dataset(data_dir / "flow_x.h5", "flow_x")
    fy = _load_h5_dataset(data_dir / "flow_y.h5", "flow_y")
    if fx is not None and fy is not None:
        return fx, fy

    # back-compat: (2026-10-17) polar fields (magnitude + direction);
    # optical_flow has always written flow_x/flow_y.h5 since FriendChip owned it,
    # so this is removable once no tree on the share lacks them.
    mag = _load_h5_dataset(data_dir / "magnitude.h5", "magnitude")
    direction = _load_h5_dataset(data_dir / "direction.h5", "direction")
    if mag is not None and direction is not None:
        return mag * np.cos(direction), mag * np.sin(direction)

    return None, None


@dataclass
class FlowAlignment:
    """Flow fields matched to mask pairs by absolute frame identity.

    ``fx[k]``/``fy[k]`` measure the pair
    ``(mask_frame_numbers[pair_starts[k]], mask_frame_numbers[pair_starts[k] + 1])``.
    ``mask_files`` holds only masks that take part in a kept pair, in frame order;
    two neighbours in it are a pair only if listed in ``pair_starts``.
    """

    fx: np.ndarray
    fy: np.ndarray
    mask_files: list[Path]
    mask_frame_numbers: list[int]
    pair_starts: list[int]
    stride: int | None
    dropped: dict[str, list[tuple[int, int]]] = field(default_factory=dict)

    @property
    def pairs(self) -> list[tuple[int, int]]:
        fns = self.mask_frame_numbers
        return [(fns[i], fns[i + 1]) for i in self.pair_starts]

    @property
    def n_dropped(self) -> int:
        return sum(len(v) for v in self.dropped.values())


def _align_flow_to_masks(
    fx_all: np.ndarray,
    fy_all: np.ndarray,
    frame_mapping_path: Path,
    mask_files: list[Path],
    mask_frame_numbers: list[int],
) -> FlowAlignment:
    """Keep only the mask pairs that HAVE a flow field, and name those dropped by
    reason.

    A pair is identified by BOTH absolute frames, never by its ending frame or its place
    in the mask list. It is kept only when its frame step equals the flow
    set's stride (``frame_pair_stride``) and a field was computed over exactly that
    pair. Reasons:

    * ``gap``: the masks are not one stride apart (masks 1, 2, 5, 6: 2->5);
    * ``interval_mismatch``: a field ends at this frame but was computed from a
      different start;
    * ``no_flow``: optical_flow did not cover the pair.

    Never clamp to the last flow frame, which fabricates measurements. The producer
    drops such pairs too (``optical_flow._process_job``). ``pair_starts`` says which
    neighbours form each pair, so a gap costs only its own pair.

    A field without a time axis fits every pair. Without a frame mapping, fields pair by
    position.
    """
    n_pairs_wanted = max(0, len(mask_files) - 1)
    wanted = [
        (mask_frame_numbers[i], mask_frame_numbers[i + 1])
        for i in range(n_pairs_wanted)
    ]
    if fx_all.ndim != 3:
        # A single static field (no time axis) applies to every pair by design.
        return FlowAlignment(
            fx_all,
            fy_all,
            list(mask_files),
            list(mask_frame_numbers),
            list(range(n_pairs_wanted)),
            frame_pair_stride(mask_frame_numbers),
        )
    n_fields = int(fx_all.shape[0])

    flow_by_pair: dict[tuple[int, int], int] = {}
    starts_by_end: dict[int, int] = {}
    stride: int | None = None
    try:
        with frame_mapping_path.open() as fh:
            mapping = json.load(fh)
        flow_frames = [int(v) for v in mapping.get("frame_numbers", [])]
        raw_pairs = mapping.get("frame_pairs")
        declared = mapping.get("frame_stride")
    except Exception:  # noqa: BLE001 - besteffort
        # back-compat: (2026-10-17) trees from before the fix for
        # gaps in the frame numbers.
        # No mapping (an experiment processed before it was written): the flow
        # fields are genuinely unnumbered, so pair them POSITIONALLY with the mask
        # list — but TRUNCATE to what exists rather than padding, and still refuse
        # a pair across a gap in the mask numbers.
        stride = frame_pair_stride(mask_frame_numbers)
        for i, pair in enumerate(wanted[:n_fields]):
            flow_by_pair[pair] = i
    else:
        if isinstance(raw_pairs, list) and len(raw_pairs) == len(flow_frames):
            pairs = [(int(a), int(b)) for a, b in raw_pairs]
        else:
            # back-compat: (2026-10-17) mappings from before the fix
            # for gaps in the frame numbers.
            # A mapping written without frame_pairs names only the ending frame.
            # Legacy fallback: assume the field was computed from that frame's
            # predecessor in the CURRENT mask list (what the old join assumed);
            # the gap rule below still refuses a multi-step one.
            pred = {b: a for a, b in wanted}
            pairs = [(pred.get(b, b - 1), b) for b in flow_frames]
        pairs_in_range = [(k, pr) for k, pr in enumerate(pairs) if k < n_fields]
        for k, pr in pairs_in_range:
            flow_by_pair.setdefault(pr, k)
            starts_by_end.setdefault(pr[1], pr[0])
        if isinstance(declared, int) and declared > 0:
            stride = declared
        else:
            # A mapping written before the stride was recorded: the dominant step
            # of the frames the producer paired, else the mask list's own step.
            stride = frame_pair_stride([f for pr in pairs for f in pr])
            if stride is None:
                stride = frame_pair_stride(mask_frame_numbers)

    kept_starts: list[int] = []
    kept_fields: list[int] = []
    dropped: dict[str, list[tuple[int, int]]] = {}
    for i, (a, b) in enumerate(wanted):
        if stride is None or b - a != stride:
            dropped.setdefault("gap", []).append((a, b))
            continue
        k = flow_by_pair.get((a, b))
        if k is None:
            reason = "interval_mismatch" if b in starts_by_end else "no_flow"
            dropped.setdefault(reason, []).append((a, b))
            continue
        kept_starts.append(i)
        kept_fields.append(k)

    # Keep only the masks that take part in a kept pair, and re-express each
    # pair's start as an index into that shorter list.
    used = sorted({i for s in kept_starts for i in (s, s + 1)})
    new_index = {old: new for new, old in enumerate(used)}
    js = np.asarray(kept_fields, dtype=int)
    return FlowAlignment(
        fx_all[js],
        fy_all[js],
        [mask_files[i] for i in used],
        [mask_frame_numbers[i] for i in used],
        [new_index[i] for i in kept_starts],
        stride,
        dropped,
    )


# ---------------------------------------------------------------------------
# ROI helpers
# ---------------------------------------------------------------------------


def _generate_h_slice_rois(
    H: int, W: int, margin: int, n_slices: int
) -> list[list[int]]:
    """Generate 'horizontal' slices: vertical columns dividing the x-axis.
    Matches legacy generate_horizontal_slice_rois which divides width into columns."""
    m = int(margin)
    inner_w = max(1, W - 2 * m)
    slice_w = inner_w // max(1, n_slices)
    rois: list[list[int]] = []
    for i in range(n_slices):
        x_start = m + i * slice_w
        x_end = m + (i + 1) * slice_w if i < n_slices - 1 else W - m
        rois.append([x_start, m, max(1, x_end - x_start), max(1, H - 2 * m)])
    return rois


def _generate_v_slice_rois(
    H: int, W: int, margin: int, n_slices: int
) -> list[list[int]]:
    """Generate 'vertical' slices: horizontal rows dividing the y-axis.
    Matches legacy generate_vertical_slice_rois which divides height into rows."""
    m = int(margin)
    inner_h = max(1, H - 2 * m)
    slice_h = inner_h // max(1, n_slices)
    rois: list[list[int]] = []
    for i in range(n_slices):
        y_start = m + i * slice_h
        y_end = m + (i + 1) * slice_h if i < n_slices - 1 else H - m
        rois.append([m, y_start, max(1, W - 2 * m), max(1, y_end - y_start)])
    return rois


# ---------------------------------------------------------------------------
# Growth rate computation
# ---------------------------------------------------------------------------
#
# Biomass-flux continuity: mu = (dM + Phi) / M_prev * scaling_factor, in 1/h. dM is the
# change in foreground pixels between frames and M_prev the count in the previous one.
# Phi is the net outward flux (`_boundary_flux`). scaling_factor is 3600 / the frame
# interval in seconds.


def _roi_slice(mask: np.ndarray, roi: list[int]) -> np.ndarray:
    x, y, w, h = roi
    return mask[y : y + h, x : x + w]


def _flow_roi_slice(flow: np.ndarray, roi: list[int]) -> np.ndarray:
    x, y, w, h = roi
    if flow.ndim == 2:
        return flow[y : y + h, x : x + w]
    return flow[y : y + h, x : x + w]


def _boundary_flux(
    fx_roi: np.ndarray,
    fy_roi: np.ndarray,
    mask_roi: np.ndarray | None = None,
    open_sides: tuple[str, ...] | None = None,
) -> tuple[float, dict[str, float]]:
    """Net biomass flux across the OPEN boundaries of the ROI (outward-normal, +y down).

    ``mask_roi`` weights the flow by biomass so background drift is not counted as
    transport; ``open_sides`` limits the sum to edges biomass can cross (walls carry a
    spurious convergent Farneback flow), ``None`` keeps the four-sided sum for interior
    sub-ROIs. Returns ``(total, {top, bottom, left, right})``; all four always reported.

    """
    try:
        if mask_roi is not None and mask_roi.shape == fx_roi.shape:
            weight = mask_roi > 0
            fx_roi = fx_roi * weight
            fy_roi = fy_roi * weight
        parts = {
            "top": float(-np.sum(fy_roi[0, :])),
            "bottom": float(np.sum(fy_roi[-1, :])),
            "left": float(-np.sum(fx_roi[:, 0])),
            "right": float(np.sum(fx_roi[:, -1])),
        }
        sides = open_sides if open_sides else ("top", "bottom", "left", "right")
        total = float(sum(parts[side] for side in sides if side in parts))
        return total, parts
    except Exception as exc:  # noqa: BLE001 - besteffort
        # NaN, not 0.0: a zero flux is a measurement, and returning it here
        # quietly turned the rate into dM/M.
        logger.warning("Boundary flux error: %s", exc)
        nan = float("nan")
        return nan, {"top": nan, "bottom": nan, "left": nan, "right": nan}


def _chamber_growth_rate(
    prev_mask: np.ndarray,
    curr_mask: np.ndarray,
    fy: np.ndarray,
    roi: list[int],
    side: str,
    depth_frac: float,
    scaling_factor: float,
    terms: dict[str, float] | None = None,
) -> tuple[float, float]:
    """Growth rate of the biomass ENCLOSED between the closed end and a flux line.

    The control volume is bounded by the chamber's walls and by one line across it,
    ``depth_frac`` of the ROI depth in from the opening. At the closed end it runs to
    the frame edge, past the ROI's margin inset. Everything the enclosed biomass
    produces must cross the line, so

        mu = (d(enclosed mass) + flux across the line) / enclosed mass

    Keep the line interior: at the frame border Farneback's flow decays toward zero, and
    a ``depth_frac`` of 0.10 already reads low. Divide by the mass the line encloses,
    not the whole ROI's, or the estimate depends on where the line is drawn.

    Validated on real and synthetic flow. Returns
    ``(mu, enclosed_mass)``, or ``(nan, 0.0)`` when nothing is enclosed or the flow's
    shape does not match. ``terms``, when given, receives the parts.
    """
    x, y, w, h = roi
    pm = _roi_slice(prev_mask, roi) > 0
    fy_roi = _flow_roi_slice(fy, roi)
    if fy_roi.shape != pm.shape:
        return float("nan"), 0.0

    row = _flux_line_row(roi, side, depth_frac)

    # The control volume runs from the line to the FRAME edge at the closed end, not
    # to the ROI's: the ROI is inset by `margin` on all four sides, and biomass in the
    # closed-end band produces flux that crosses the line. Leaving it out of the mass
    # read +11% high on an exact outflow field (predicted
    # 1 + margin / ((1 - depth_frac)(H - 2 margin))). Only the ROI's columns: the
    # line spans those, so side-margin biomass crosses it nowhere we measure.
    rows = slice(0, y + row) if side == "bottom" else slice(y + row, prev_mask.shape[0])
    enc_prev = prev_mask[rows, x : x + w] > 0
    enc_curr = curr_mask[rows, x : x + w] > 0
    m_prev = float(enc_prev.sum())
    if m_prev == 0:
        return float("nan"), 0.0

    dm = float(enc_curr.sum()) - m_prev
    # Outward normal is +y for a chamber opening downward, -y for one opening up.
    sign = 1.0 if side == "bottom" else -1.0
    flux = sign * float(np.sum(fy_roi[row, :] * pm[row, :]))
    if terms is not None:
        # An out-parameter rather than a third return value: the two-tuple is what
        # every caller and test unpacks, and the terms are wanted by ONE consumer
        # (the decomposition figure). Same shape as growth_analysis's jump-gate
        # `stats` out-param.
        terms.update({"dm": dm, "flux": flux, "mass": m_prev, "row": float(row)})
    return (dm + flux) / m_prev * scaling_factor, m_prev


def _compute_growth_rate(
    prev_mask: np.ndarray,
    curr_mask: np.ndarray,
    fx: np.ndarray,
    fy: np.ndarray,
    roi: list[int],
    scaling_factor: float,
    open_sides: tuple[str, ...] | None = None,
) -> tuple[float, dict[str, float]]:
    pm_roi = _roi_slice(prev_mask, roi)
    cm_roi = _roi_slice(curr_mask, roi)
    fx_roi = _flow_roi_slice(fx, roi)
    fy_roi = _flow_roi_slice(fy, roi)

    # A shape mismatch has no right answer here: refuse it as the chamber path
    # does (`_process_channel` already refuses the job, so this is a guard).
    if fx_roi.shape != pm_roi.shape:
        nan = float("nan")
        return nan, {"top": nan, "bottom": nan, "left": nan, "right": nan}

    m_prev = float((pm_roi > 0).sum())
    m_curr = float((cm_roi > 0).sum())
    if m_prev == 0:
        return float("nan"), {"top": 0.0, "bottom": 0.0, "left": 0.0, "right": 0.0}

    dm = m_curr - m_prev
    # Weight by the PREVIOUS frame's biomass: the flux leaving during this interval
    # is carried by the biomass that was present when the interval started, which is
    # also the mass m_prev normalises by.
    flux, flux_parts = _boundary_flux(fx_roi, fy_roi, pm_roi, open_sides)

    # m_prev is non-zero (guarded above) and float arithmetic does not raise; the
    # old fallback to dm / m_prev was dead and would have dropped the flux term.
    mu = (dm + flux) / m_prev * scaling_factor
    return mu, flux_parts


# ---------------------------------------------------------------------------
# Output writers
# ---------------------------------------------------------------------------


def _write_txt(path: Path, header: str, rows: list[list[Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [header]
    for row in rows:
        lines.append(
            "\t".join(str(v) if not isinstance(v, float) else f"{v:.4f}" for v in row)
        )
    save_text_atomic(path, "\n".join(lines) + "\n")


def _save_roi_visualization(
    out_dir: Path,
    mask_file: Path,
    rois: list[list[int]],
    roi_labels: list[str],
    title: str,
    *,
    open_sides: tuple[str, ...] | None = None,
    depth_frac: float = 0.0,
    chamber_index: int | None = 0,
    suffix: str = "",
) -> bool:
    """Save a PNG showing the ROIs and the geometry the number was taken on.

    Returns False when the figure could not be saved (the job then names it,
    ``_figures_lost``), True otherwise.

    Draws the ROI rectangles, which edge is the opening, the flux line at ``depth_frac``
    and the shaded control volume of the ``chamber_index`` ROI; the title names the
    sides counted. The mask is a binary silhouette, not a label image: a ``viridis``
    label ramp reads as a depth field that is really segmentation's numbering order.

    """
    try:
        import matplotlib.patches as patches  # type: ignore[import-untyped]

        # OO Figure API (no pyplot): safe inside the parallel workers run()
        # dispatches via run_jobs_parallel; pyplot's global figure manager is not.
        from matplotlib.colors import ListedColormap  # type: ignore[import-untyped]
        from matplotlib.figure import Figure  # type: ignore[import-untyped]
        from skimage import io as skio  # type: ignore[import-untyped]

        mask = skio.imread(str(mask_file))
        fig = Figure(figsize=(8, 6.4))
        ax = fig.subplots()
        # Light grey biomass on white, not black-on-white: by the time this stage
        # runs the chamber is packed, so a saturated silhouette is a solid slab
        # that every annotation drawn on it disappears into — and the annotations
        # are the entire point of the figure.
        ax.imshow(
            mask > 0,
            cmap=ListedColormap(["#ffffff", "#c9c9c9"]),
            aspect="equal",
            interpolation="nearest",
            vmin=0,
            vmax=1,
        )

        # The main ROI is black and the slices cycle a 7-colour palette. Cycling
        # the main ROI in with them collides at eight rectangles — 4 columns + 3
        # bands + main is exactly one past the palette, so `band 3` came out the
        # same red as `Main`, which is the one pair a reader must not confuse.
        palette = ["red", "blue", "green", "orange", "purple", "cyan", "magenta"]
        for i, (roi, label) in enumerate(zip(rois, roi_labels, strict=False)):
            x, y, w, h = roi
            color = "black" if i == chamber_index else palette[i % len(palette)]
            rect = patches.Rectangle(
                (x, y), w, h, linewidth=2, edgecolor=color, facecolor="none"
            )
            ax.add_patch(rect)
            # Placement, not just text: the main ROI, the first column and the
            # first band all start at (margin, margin), so corner labels printed on
            # top of each other. Columns are labelled at the TOP of their column
            # (varying in x) and bands at the LEFT of their band (varying in y), so
            # no two can land on the same point — a centre-based scheme still put
            # the middle column and the middle band on the image centre together.
            low = label.lower()
            if low.startswith("col"):
                tx, ty, ha, va = x + w / 2, y + 18, "center", "top"
            elif low.startswith("band"):
                tx, ty, ha, va = x + 18, y + h / 2, "left", "center"
            else:
                tx, ty, ha, va = x + 4, y + 16, "left", "top"
            ax.text(tx, ty, label, color=color, fontsize=9, weight="bold", ha=ha, va=va)

        subtitle = "all four ROI edges counted"
        if open_sides and chamber_index is not None and chamber_index < len(rois):
            x, y, w, h = rois[chamber_index]
            side = open_sides[0]
            y_open = y if side == "top" else y + h - 1
            ax.plot(
                [x, x + w],
                [y_open, y_open],
                color="#ffcc00",
                lw=4,
                solid_capstyle="butt",
                zorder=5,
            )
            ax.text(
                x + w / 2,
                y_open + (-6 if side == "bottom" else 6),
                "opening",
                color="#b38600",
                fontsize=9,
                weight="bold",
                ha="center",
                va="bottom" if side == "bottom" else "top",
                zorder=6,
            )
            subtitle = f"flux across the {'/'.join(open_sides)} edge only"

            if depth_frac > 0.0:
                row = _flux_line_row(rois[chamber_index], side, depth_frac)
                y_line = y + row
                ax.plot(
                    [x, x + w],
                    [y_line, y_line],
                    color="#00c8ff",
                    lw=2,
                    ls="--",
                    zorder=5,
                )
                # To the frame edge at the closed end, as `_chamber_growth_rate`
                # counts it, not to the ROI's margin-inset edge.
                enc_y = 0 if side == "bottom" else y_line
                enc_h = y_line if side == "bottom" else mask.shape[0] - y_line
                ax.add_patch(
                    patches.Rectangle(
                        (x, enc_y),
                        w,
                        enc_h,
                        linewidth=0,
                        facecolor="#00c8ff",
                        alpha=0.12,
                        zorder=4,
                    )
                )
                # Offset off the line, and into the shaded side: printed ON the
                # line the text sat across the dashes and read as part of them.
                # No inline label. In multi mode the flux line lands within ~10 px
                # of a band boundary by construction (0.70h against 0.67h), so
                # wherever the text goes it prints across a rectangle — left it hit
                # `band N`, right it hit the band's edge. The subtitle already names
                # the thing the shading marks, which is enough.
                subtitle += f"; control volume (shaded) to {depth_frac:.0%} depth"

        ax.set_title(_fit_title(ax, f"{title}\n{subtitle}"), fontsize=10)
        ax.axis("off")
        fig.tight_layout()
        out_dir.mkdir(parents=True, exist_ok=True)
        _save_figure_atomic(
            fig, out_dir / f"roi_visualization{suffix}.png", dpi=PLOT_DPI
        )
    except Exception as exc:  # noqa: BLE001 - besteffort
        # WARNING, as optical_flow's figures: a figure
        # asked for that did not appear looks exactly like one never requested.
        logger.warning("Could not save ROI visualisation: %s", exc)
        return False
    return True


def _centred_rolling(values: np.ndarray, window: int) -> np.ndarray:
    """Centred rolling mean that keeps its length and tolerates NaN.

    Centred, not trailing: the old smoother used `np.convolve(..., "valid")` against
    `frames[window - 1:]`, which lags the curve by half a window and started the
    smoothed panel several frames after the raw one — two panels of the same series
    that did not line up.
    """
    n = values.size
    if n == 0 or window < 2:
        return values.astype(float)
    half = window // 2
    out = np.full(n, np.nan)
    for i in range(n):
        lo, hi = max(0, i - half), min(n, i + half + 1)
        seg = values[lo:hi]
        seg = seg[np.isfinite(seg)]
        if seg.size:
            out[i] = float(np.mean(seg))
    return out


def _save_growth_rate_plot(
    path: Path,
    frame_numbers: list[int],
    growth_rates: list[float],
    title: str,
    *,
    scaling_factor: float | None = None,
) -> bool:
    """The growth-rate time series, with the distribution that qualifies it.

    Returns False when the figure could not be saved, True otherwise.

    Replaces a two-panel figure that plotted the SAME series twice — raw on the
    left, smoothed on the right — which spends half the canvas on a comparison the
    eye makes better when the two are overlaid, and hid the one summary a reader of
    this stage actually needs: how many frames came out NEGATIVE. A dead-end
    chamber cannot shrink, so a negative per-frame rate is the estimator failing,
    and its frequency is the honest health metric for this measurement (it fell
    from up to 28% to ~1% when the control volume was fixed, and nothing plotted
    it).
    """
    try:
        from matplotlib.figure import Figure  # type: ignore[import-untyped]

        # OO Figure API (no pyplot): safe inside the parallel run_jobs_parallel workers.
        path.parent.mkdir(parents=True, exist_ok=True)
        grs = np.asarray(growth_rates, dtype=np.float64)
        fns = np.asarray(frame_numbers, dtype=float)
        valid = np.isfinite(grs)
        if scaling_factor and scaling_factor > 0:
            x, x_label = (fns - 1.0) / scaling_factor, "Time (h)"
        else:
            x, x_label = fns, "Frame"

        # Explicit margins, not tight_layout: a gridspec built with `wspace` is not
        # a layout tight_layout can adjust, and it says so on stderr for every
        # figure the stage writes ("Axes that are not compatible with
        # tight_layout"). Fixing the geometry is better than muting the warning.
        fig = Figure(figsize=(13, 4.4))
        gs = fig.add_gridspec(
            1,
            2,
            width_ratios=[3.4, 1.0],
            wspace=0.20,
            left=0.06,
            right=0.98,
            top=0.84,
            bottom=0.14,
        )
        ax = fig.add_subplot(gs[0, 0])
        ax.plot(x[valid], grs[valid], "-", color="#90CAF9", lw=0.9, alpha=0.9)
        window = max(5, int(valid.sum()) // 10)
        smoothed = _centred_rolling(grs, window)
        ax.plot(
            x,
            smoothed,
            "-",
            color="#E91E63",
            lw=2.0,
            label=f"rolling mean ({window} frames)",
        )
        mean_gr = float(np.mean(grs[valid])) if valid.any() else float("nan")
        if np.isfinite(mean_gr):
            ax.axhline(
                mean_gr,
                color="#1B5E20",
                lw=1.0,
                ls="--",
                label=f"mean {mean_gr:.3f} 1/h",
            )
        ax.axhline(0, color="gray", lw=0.7, ls=":")
        _apply_plot_style(
            ax,
            xlabel=x_label,
            ylabel="Growth rate (1/h)",
            title="Growth rate over time",
        )
        ax.legend(fontsize=8, frameon=False, loc="best")

        ax2 = fig.add_subplot(gs[0, 1], sharey=ax)
        if valid.any():
            ax2.hist(
                grs[valid],
                bins=24,
                orientation="horizontal",
                color="#90CAF9",
                edgecolor="white",
                linewidth=0.4,
            )
            neg = float((grs[valid] < 0).mean()) * 100.0
            ax2.axhline(0, color="gray", lw=0.7, ls=":")
            ax2.text(
                0.96,
                0.97,
                f"{neg:.1f}% of frames < 0",
                transform=ax2.transAxes,
                ha="right",
                va="top",
                fontsize=9,
                color="#B71C1C" if neg > 10 else "#33691E",
            )
        _apply_plot_style(ax2, xlabel="Frames", ylabel="", title="Distribution")
        ax2.tick_params(labelleft=False)

        # One shared heading: the per-panel titles used to repeat the whole
        # pos/channel/mask/method label and overran the axes, clipping the text.
        fig.suptitle(title, fontsize=11)
        _save_figure_atomic(fig, path, dpi=PLOT_DPI)
    except Exception as exc:  # noqa: BLE001 - besteffort
        # WARNING, as optical_flow's figures: a figure
        # asked for that did not appear looks exactly like one never requested.
        logger.warning("Could not save growth rate plot: %s", exc)
        return False
    return True


def _save_flux_decomposition_plot(
    path: Path,
    frame_numbers: list[int],
    fluxes: list[dict[str, float]],
    terms: list[dict[str, float]] | None,
    open_sides: tuple[str, ...] | None,
    title: str,
    *,
    scaling_factor: float | None = None,
) -> bool:
    """What the reported rate is MADE OF: the four edges, and the two terms.

    The first panel draws the flux across each ROI edge, the counted edge in colour and
    the walls in grey. Farneback puts a spurious CONVERGENT flow on a wall. Biomass
    cannot enter through two opposing walls at once, so walls with the same sign show a
    flux that is not transport.

    The second panel, drawn when ``terms`` is given, splits the reported rate into
    accumulation and flux. It distinguishes a chamber that is filling from one that is
    exporting everything it makes.

    Returns False, with a warning, when the figure could not be saved, and True
    otherwise. A series with nothing to draw is not a loss.
    """
    try:
        from matplotlib.figure import Figure  # type: ignore[import-untyped]

        if not frame_numbers or not fluxes:
            return True
        path.parent.mkdir(parents=True, exist_ok=True)
        fns = np.asarray(frame_numbers, dtype=float)
        if scaling_factor and scaling_factor > 0:
            x, x_label = (fns - 1.0) / scaling_factor, "Time (h)"
        else:
            x, x_label = fns, "Frame"

        counted = set(open_sides or ("top", "bottom", "left", "right"))
        n_panels = 2 if terms else 1
        fig = Figure(figsize=(12, 4.2 * n_panels))
        axes = fig.subplots(n_panels, 1, squeeze=False)[:, 0]

        ax = axes[0]
        colours = {
            "top": "#1f77b4",
            "bottom": "#d62728",
            "left": "#2ca02c",
            "right": "#9467bd",
        }
        for side in ("top", "bottom", "left", "right"):
            vals = np.asarray([f.get(side, np.nan) for f in fluxes], dtype=float)
            if not np.isfinite(vals).any():
                continue
            if side in counted:
                ax.plot(x, vals, lw=1.4, color=colours[side], label=f"{side} (counted)")
            else:
                ax.plot(
                    x,
                    vals,
                    lw=0.9,
                    color="#9e9e9e",
                    alpha=0.75,
                    label=f"{side} (wall, not counted)",
                )
        ax.axhline(0, color="k", lw=0.7, ls=":")
        _apply_plot_style(
            ax,
            xlabel="" if n_panels > 1 else x_label,
            ylabel="Outward flux (px²/frame)",
            title="Flux across each ROI edge",
        )
        ax.legend(fontsize=8, frameon=False, ncol=2)

        if terms:
            ax = axes[1]
            mass = np.asarray([t.get("mass", np.nan) for t in terms], dtype=float)
            dm = np.asarray([t.get("dm", np.nan) for t in terms], dtype=float)
            fl = np.asarray([t.get("flux", np.nan) for t in terms], dtype=float)
            sf = scaling_factor if (scaling_factor and scaling_factor > 0) else 1.0
            with np.errstate(divide="ignore", invalid="ignore"):
                dm_r, fl_r = dm / mass * sf, fl / mass * sf
            ax.plot(
                x[: dm_r.size],
                dm_r,
                lw=1.2,
                color="#6a3d9a",
                label="accumulation  d(mass)/mass",
            )
            ax.plot(
                x[: fl_r.size], fl_r, lw=1.2, color="#ff7f00", label="export  flux/mass"
            )
            ax.plot(
                x[: dm_r.size],
                dm_r + fl_r,
                lw=1.8,
                color="#000000",
                label="reported growth rate",
            )
            ax.axhline(0, color="gray", lw=0.7, ls=":")
            _apply_plot_style(
                ax,
                xlabel=x_label,
                ylabel="Rate (1/h)",
                title="Continuity terms for the control volume",
            )
            ax.legend(fontsize=8, frameon=False, ncol=3)

        fig.suptitle(title, fontsize=11)
        fig.tight_layout()
        _save_figure_atomic(fig, path, dpi=PLOT_DPI)
    except Exception as exc:  # noqa: BLE001 - besteffort
        # WARNING, as optical_flow's figures: a figure
        # asked for that did not appear looks exactly like one never requested.
        logger.warning("Could not save flux decomposition plot: %s", exc)
        return False
    return True


def _save_summary_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = list(rows[0].keys())
    lines = [",".join(fieldnames)]
    for row in rows:
        lines.append(",".join(str(row.get(k, "")) for k in fieldnames))
    save_text_atomic(path, "\n".join(lines) + "\n")


# ---------------------------------------------------------------------------
# Per-channel processing
# ---------------------------------------------------------------------------


def _process_channel(
    pos: str,
    channel: str,
    mask_type: str,
    pairing_label: str,
    analysis_type: str,
    roi_config: list[int] | None,
    h_slices: int,
    v_slices: int,
    margin: int,
    scaling_factor: float,
    masks_root: Path,
    of_root: Path,
    gr_root: Path,
    split_ranges: list[tuple[str, int, int]],
    split_name: str,
    open_sides: tuple[str, ...] | None = None,
    depth_frac: float = 0.0,
    frame_minutes: Mapping[int, float] | None = None,
    tiff_root: Path | None = None,
) -> dict[str, Any] | None:
    retired = retired_mask_type_refusal([mask_type])
    if retired is not None:
        logger.warning("%s/%s: %s", pos, channel, retired)
        return None
    mask_suffix = _MASK_SUFFIX_MAP.get(mask_type, f"_{mask_type}.tif")
    mask_dir = masks_root / pos / channel
    if not mask_dir.is_dir():
        logger.warning("Mask dir not found: %s", mask_dir)
        return None

    analysis_dirname = f"{mask_type}_{pairing_label}"
    # prefer_existing: this READS what optical_flow wrote, and trees written
    # before the dead <method> level was dropped are still on the share.
    # back-compat: (2026-08-23) the dead <method> level, still on the share.
    data_dir = (
        optical_flow_job_dir(
            of_root,
            pos,
            analysis_dirname,
            channel,
            prefer_existing=True,
        )
        / "data"
    )
    if not data_dir.is_dir():
        logger.warning("No OF data at %s — run optical_flow first", data_dir)
        return None

    mask_files = _collect_masks(mask_dir, mask_suffix)
    if split_name:
        # Gated on the NAME alone: an empty `split_ranges` beside a named split is
        # the same unresolvable request as a name nothing matches, and skipping the
        # filter there was the other half of the defect where a split with no
        # matching bounds analysed every frame in silence.
        mask_files = _filter_by_split(mask_files, split_ranges, split_name)
    if len(mask_files) < 2:
        logger.warning(
            "%s/%s: too few mask frames for split %r", pos, channel, split_name
        )
        return None

    mask_frame_numbers = [_try_frame_number(f, i) for i, f in enumerate(mask_files)]

    fx_all, fy_all = _load_flow_data(data_dir)
    if fx_all is None or fy_all is None:
        logger.warning("No flow data found in %s", data_dir)
        return None

    frame_mapping_path = data_dir / "frame_mapping.json"
    aligned = _align_flow_to_masks(
        fx_all, fy_all, frame_mapping_path, mask_files, mask_frame_numbers
    )
    fx_all, fy_all = aligned.fx, aligned.fy
    mask_files, mask_frame_numbers = aligned.mask_files, aligned.mask_frame_numbers
    pair_starts = aligned.pair_starts
    n_dropped = aligned.n_dropped
    if n_dropped:
        _remedy = {
            "gap": "the masks are more than one stride apart",
            "interval_mismatch": "the flow was computed over a different pair — "
            "re-run optical_flow",
            "no_flow": "optical_flow covered a narrower range — re-run it over "
            "the split's frames",
        }
        logger.warning(
            "%s/%s%s: %d of %d mask frame pair(s) are NOT measured (stride %s "
            "frame(s)): %s",
            pos,
            channel,
            f"/{split_name}" if split_name else "",
            n_dropped,
            n_dropped + len(pair_starts),
            aligned.stride,
            "; ".join(
                f"{reason} x{len(v)} ({_remedy.get(reason, reason)}) e.g. "
                + ", ".join(f"{a}->{b}" for a, b in v[:5])
                for reason, v in sorted(aligned.dropped.items())
            ),
        )
    if not pair_starts:
        logger.warning(
            "%s/%s: no mask frame pair has a matching optical-flow field", pos, channel
        )
        return None
    pair_scaling = _pair_scaling(mask_frame_numbers, pair_starts, frame_minutes)

    # Determine mask shape from first file
    from skimage import io as skio  # type: ignore[import-untyped]

    try:
        sample_mask = skio.imread(str(mask_files[0]))
        H, W = sample_mask.shape[:2]
    except Exception as exc:  # noqa: BLE001 - besteffort
        logger.warning("Cannot read sample mask: %s", exc)
        return None
    # Flow and masks must share one geometry. A mismatch is stale flow against
    # re-cropped masks (or the reverse) — the wrong-geometry class optical_flow
    # refuses. It was "repaired" per ROI by transposing (x lands on
    # y, wrong physics) or resizing (displacements not rescaled), and a number
    # reported either way. Refuse the job, by name.
    if tuple(fx_all.shape[-2:]) != (H, W):
        logger.error(
            "%s/%s: optical flow is %s but the masks are %s — re-run optical_flow "
            "for this position; not measured",
            pos,
            channel,
            tuple(fx_all.shape[-2:]),
            (H, W),
        )
        return None

    # Output directory (with optional split subdirectory)
    # back-compat: (2026-08-23) the dead <method> level, still on the share.
    base_out = optical_flow_job_dir(
        gr_root,
        pos,
        analysis_dirname,
        channel,
        prefer_existing=True,
    )
    # The one split door: the SANITISED token as directory and
    # filename suffix, as every analysis — this stage wrote `…/starvedDrug/` with bare
    # filenames where the others write `…/starveddrug/<name>_starveddrug.ext`.
    out_dir = split_output_dir(base_out, split_name)
    suffix = split_file_suffix(split_name)
    out_dir.mkdir(parents=True, exist_ok=True)
    # Whatever the last run of this job left is about to be superseded. The
    # single- and multi-ROI families share this directory, so without the clear a
    # tree switched between them keeps both rates side by side with nothing
    # saying which is current. Non-recursive by construction: when `split_name`
    # is empty `out_dir` is the parent of the split subdirectories, and
    # `_clear_stale_outputs` globs one level only, so a split's outputs are safe.
    _clear_stale_outputs(out_dir, _OUTPUT_GLOBS)

    if analysis_type == "multi":
        # Multi-ROI keeps the edge form: the h/v slice boundaries are interior
        # lines, not the chamber opening, so there is no enclosed volume to key on.
        result = _process_multi_roi(
            pos,
            channel,
            analysis_dirname,
            OPTICAL_FLOW_METHOD,
            split_name,
            mask_files,
            mask_frame_numbers,
            fx_all,
            fy_all,
            H,
            W,
            margin,
            h_slices,
            v_slices,
            scaling_factor,
            out_dir,
            open_sides,
            depth_frac,
            pair_starts=pair_starts,
            pair_scaling=pair_scaling,
            suffix=suffix,
        )
        result["frame_times"] = "acquisition" if pair_scaling else "constant"
        result.update(_drop_report(aligned))
        _job_inputs, _job_params = _job_provenance(
            masks_root=masks_root,
            of_root=of_root,
            pos=pos,
            channel=channel,
            mask_type=mask_type,
            pairing_label=pairing_label,
            split_name=split_name,
            split_ranges=split_ranges,
            analysis_type=analysis_type,
            roi_config=roi_config,
            margin=margin,
            h_slices=h_slices,
            v_slices=v_slices,
            scaling_factor=scaling_factor,
            open_sides=open_sides,
            depth_frac=depth_frac,
            tiff_root=tiff_root,
        )
        _record_job(
            out_dir,
            pos,
            channel,
            split_name,
            _job_inputs,
            _job_params,
            figures_lost=result[_FIGURES_NOT_DRAWN_KEY],
        )
        return result
    else:
        # Determine single ROI
        if roi_config and _validate_roi(roi_config, (H, W)):
            roi = roi_config
        else:
            logger.warning("ROI invalid or missing — using full frame minus margin")
            roi = _generate_main_roi(H, W, margin)

        result = _process_single_roi(
            pos,
            channel,
            analysis_dirname,
            OPTICAL_FLOW_METHOD,
            split_name,
            mask_files,
            mask_frame_numbers,
            fx_all,
            fy_all,
            roi,
            scaling_factor,
            out_dir,
            open_sides,
            depth_frac,
            pair_starts=pair_starts,
            pair_scaling=pair_scaling,
            suffix=suffix,
        )
        result["frame_times"] = "acquisition" if pair_scaling else "constant"
        result.update(_drop_report(aligned))
        _job_inputs, _job_params = _job_provenance(
            masks_root=masks_root,
            of_root=of_root,
            pos=pos,
            channel=channel,
            mask_type=mask_type,
            pairing_label=pairing_label,
            split_name=split_name,
            split_ranges=split_ranges,
            analysis_type=analysis_type,
            roi_config=roi_config,
            margin=margin,
            h_slices=h_slices,
            v_slices=v_slices,
            scaling_factor=scaling_factor,
            open_sides=open_sides,
            depth_frac=depth_frac,
            tiff_root=tiff_root,
        )
        _record_job(
            out_dir,
            pos,
            channel,
            split_name,
            _job_inputs,
            _job_params,
            figures_lost=result[_FIGURES_NOT_DRAWN_KEY],
        )
        return result


def _drop_report(aligned: FlowAlignment) -> dict[str, Any]:
    """The unmeasured pairs, by reason, for the job's summary row (JSON-safe)."""
    return {
        "frame_stride": aligned.stride,
        "n_pairs_dropped": aligned.n_dropped,
        "dropped_pairs": {
            reason: [[int(a), int(b)] for a, b in v]
            for reason, v in sorted(aligned.dropped.items())
        },
    }


def _job_provenance(
    *,
    masks_root: Path,
    of_root: Path,
    pos: str,
    channel: str,
    mask_type: str,
    pairing_label: str,
    split_name: str,
    split_ranges: list[tuple[str, int, int]],
    analysis_type: str,
    roi_config: Any,
    margin: int,
    h_slices: int,
    v_slices: int,
    scaling_factor: float | None,
    open_sides: tuple[str, ...] | None,
    depth_frac: float,
    tiff_root: Path | None = None,
) -> tuple[list[Path], dict[str, Any]]:
    """``(inputs, params)``: what one growth-of job is computed FROM.

    The ONE answer, shared by the record ``_process_channel`` writes and by
    ``verify_growth_of_outputs``, so a record cannot describe fewer dependencies than
    the check that reads it back ([INV-11]).

    The inputs are the split's masks, the flow HDF5s and ``frame_mapping.json`` under
    ``data/``, and the frame-times record where there is one. The masks alone would not
    show that optical_flow was re-run, because it keeps the same filenames. The mapping
    decides which flow plane a mask pair is measured against.

    The parameters are whatever changes the NUMBER without changing a filename: the ROI,
    the margin, the slice counts, the open sides, the flux line's depth and the frame
    interval (through ``scaling_factor``). Add any new one here.
    """
    mask_suffix = _MASK_SUFFIX_MAP.get(mask_type, f"_{mask_type}.tif")
    mask_dir = masks_root / pos / channel
    # A retired mask set has no masks: the worker skips it with the reason, and
    # an outline file an older segmentation left is never an input.
    retired = retired_mask_type_refusal([mask_type]) is not None
    mask_files = (
        _collect_masks(mask_dir, mask_suffix)
        if mask_dir.is_dir() and not retired
        else []
    )
    if split_name:
        mask_files = _filter_by_split(mask_files, split_ranges, split_name)

    analysis_dirname = f"{mask_type}_{pairing_label}"
    # prefer_existing: this READS what optical_flow wrote, and trees written
    # before the dead <method> level was dropped are still on the share.
    # back-compat: (2026-08-23) the dead <method> level, still on the share.
    data_dir = (
        optical_flow_job_dir(
            of_root,
            pos,
            analysis_dirname,
            channel,
            prefer_existing=True,
        )
        / "data"
    )
    flow_inputs = (
        sorted(
            q
            for q in data_dir.iterdir()
            if q.is_file()
            and (q.suffix.lower() == ".h5" or q.name == "frame_mapping.json")
        )
        if data_dir.is_dir()
        else []
    )

    params: dict[str, Any] = {
        "analysis_type": analysis_type,
        # Which edges were counted as open changes the NUMBER without changing
        # any filename, so it belongs in the resume fingerprint: re-running
        # after the orientation becomes resolvable must not be skipped.
        "open_sides": list(open_sides) if open_sides else "all",
        "flux_line_depth_frac": depth_frac,
        "roi": list(roi_config) if roi_config else None,
        "margin": margin,
        "h_slices": h_slices,
        "v_slices": v_slices,
        # The frame interval, in the form the rate is actually scaled by.
        "scaling_factor": round(float(scaling_factor), 6) if scaling_factor else None,
    }
    # The acquisition times each pair is scaled by: a record
    # that appears, changes or goes away changes the rates.
    times = [tiff_root / FRAME_TIMES_NAME] if tiff_root is not None else []
    return list(mask_files) + flow_inputs + [t for t in times if t.is_file()], params


def _pair_scaling(
    mask_frame_numbers: list[int],
    pair_starts: list[int],
    frame_minutes: Mapping[int, float] | None,
) -> list[float] | None:
    """Per-pair ``3600 / Δt`` from the RECORDED acquisition times, or None.

    All or nothing per job, like growth_analysis' window axis: when
    every frame of every measured pair has a recorded time, each pair is scaled by
    its own interval; otherwise None, and the job keeps the constant
    ``scaling_factor``. The rate this stage is validated against (the
    biomass-weighted segmentation rate) is fitted on these times, so the two sides
    of that comparison now run on one clock (user 2026-10-15). A
    non-increasing time is not an interval: the job falls back, with a warning.
    """
    if not frame_minutes or not pair_starts:
        return None
    pairs = [(mask_frame_numbers[i], mask_frame_numbers[i + 1]) for i in pair_starts]
    if not all(a in frame_minutes and b in frame_minutes for a, b in pairs):
        return None
    dts = [frame_minutes[b] - frame_minutes[a] for a, b in pairs]
    if any(dt <= 0 for dt in dts):
        logger.warning(
            "Recorded frame times are not increasing across a measured pair — "
            "scaling every pair by the constant interval instead"
        )
        return None
    return [60.0 / dt for dt in dts]


def _scaling_factor(config: Mapping[str, Any]) -> float | None:
    """Per-frame displacement -> per-hour rate, or ``None`` when no interval is set.

    `run()` refuses without it; the verifier needs the same number because it is
    part of the job's fingerprint, so the resolution order —
    ``growth_of.frame_interval_seconds``, else the growth family's
    ``time_between_images_min`` — lives here rather than in `run()` alone.

    Raises:
        ConfigRefusedError: when the interval it would use is not a number above zero.
    """
    raw = _section(config, "growth_of").get("frame_interval_seconds")
    if not raw:
        # The growth family's acquisition interval (minutes), so it is not declared
        # twice in two units. An explicit frame_interval_seconds still wins: needed
        # only when the flow was computed on strided or sub-ranged frames, where the
        # pair spacing differs from the raw acquisition interval.
        t_min = declared_interval_min(config)
        return None if t_min is None else 3600.0 / (t_min * 60.0)
    problem = f"growth_of.frame_interval_seconds must be a positive number, got {raw!r}"
    try:
        dt_s = float(raw)
    except (TypeError, ValueError) as exc:
        raise ConfigRefusedError(problem) from exc
    if not math.isfinite(dt_s) or dt_s <= 0:
        raise ConfigRefusedError(problem)
    return 3600.0 / dt_s


def _scaling_or_refusal(config: Mapping[str, Any]) -> float | str:
    """`_scaling_factor`, or as text why the run refuses the interval behind it.

    Run and `config_refusal` both ask here, so a plan gives the run's own words.
    """
    try:
        scaling_factor = _scaling_factor(config)
    except ConfigRefusedError as exc:
        return str(exc)
    if scaling_factor is None:
        return (
            "growth_of.frame_interval_seconds is required — set it to the acquisition "
            "interval in seconds, or set growth_analysis.time_between_images_min."
        )
    return scaling_factor


def _record_job(
    out_dir: Path,
    pos: str,
    channel: str,
    split_name: str,
    inputs: list[Path],
    params: Mapping[str, Any],
    figures_lost: list[str] | None = None,
) -> None:
    """Record what this job produced, beside the outputs it describes.

    ``figures_lost`` names the job's figures that could not be saved; the record
    then carries them as ``figures_not_drawn`` and the verifier lists them. This
    stage recomputes every job on every run, so a plain re-run draws them again.

    Without it `verify_*` asks only "is there a growth_rates.txt?", which the
    PREVIOUS run answers just as well — an existence check gets strictly more
    permissive with time, because nothing here is ever cleared. The flow field
    behind these numbers is the thing that actually changes: re-running
    `optical_flow` leaves this stage's text files sitting there, valid-looking and
    computed from flows that no longer exist.

    ``inputs``/``params`` come from ``_job_provenance``, the one door — never built
    here, which is how the inputs came to be the masks alone.
    """
    # Everything here EXCEPT the record itself and a temp file — the skip set the
    # verifier's count (`_count_outputs`) uses. A re-run found the previous
    # `_job.json` on disk, recorded it as an output, and its own verifier then
    # read every job "9 output(s) on disk, manifest says 10" (the optical_flow
    # defect of counting the old manifest as an output, still open here until
    # this runner was unified).
    written = (
        sorted(
            p
            for p in out_dir.iterdir()
            if p.is_file()
            and p.name != JOB_MANIFEST_NAME
            and not p.name.endswith(".tmp")
            and not is_temp_name(p.name)
        )
        if out_dir.is_dir()
        else []
    )
    write_job_manifest(
        out_dir,
        stage="growth_of",
        job=f"{pos}/{channel}" + (f"/{split_name}" if split_name else ""),
        outputs=written,
        inputs=inputs,
        params=dict(params),
        extra={_FIGURES_NOT_DRAWN_KEY: list(figures_lost)} if figures_lost else None,
    )


#: The key, in a job's record, its summary row and the verification, for the
#: job's figures that could not be saved (the same word optical_flow uses).
_FIGURES_NOT_DRAWN_KEY = "figures_not_drawn"


def _figures_lost(drawn: Mapping[str, bool]) -> list[str]:
    """The file names of the figures a job asked for and could not save."""
    return [name for name, ok in drawn.items() if not ok]


def _process_single_roi(
    pos: str,
    channel: str,
    analysis_dirname: str,
    method: str,
    split_name: str,
    mask_files: list[Path],
    mask_frame_numbers: list[int],
    fx_all: np.ndarray,
    fy_all: np.ndarray,
    roi: list[int],
    scaling_factor: float,
    out_dir: Path,
    open_sides: tuple[str, ...] | None = None,
    depth_frac: float = 0.0,
    *,
    pair_starts: list[int] | None = None,
    pair_scaling: list[float] | None = None,
    suffix: str = "",
) -> dict[str, Any]:
    # The chamber form needs to know which edge opens; without that there is no
    # enclosed volume to speak of and the ROI-edge form is all that is available.
    # N=1 of the multi-ROI loop: one continuity equation, one set of frames, one
    # rectangle. Keeping a second implementation here is what let the chamber
    # control volume reach single-ROI and not multi's main ROI.
    chamber_terms: list[dict[str, float]] = []
    all_grs, all_fluxes, frame_numbers = _roi_growth_series(
        [roi],
        mask_files,
        mask_frame_numbers,
        fx_all,
        fy_all,
        scaling_factor,
        chamber_index=0,
        open_sides=open_sides,
        depth_frac=depth_frac,
        terms_out=chamber_terms,
        pair_starts=pair_starts,
        pair_scaling=pair_scaling,
    )
    growth_rates = all_grs[0]
    flux_rows = [
        [fn, fp["top"], fp["bottom"], fp["left"], fp["right"]]
        for fn, fp in zip(frame_numbers, all_fluxes[0], strict=False)
    ]
    use_chamber = bool(open_sides) and depth_frac > 0.0

    _write_txt(
        out_dir / f"growth_rates{suffix}.txt",
        "Frame_Index\tGrowth_Rate",
        [[fn, gr] for fn, gr in zip(frame_numbers, growth_rates, strict=False)],
    )
    _write_txt(
        out_dir / f"boundary_fluxes{suffix}.txt",
        "Frame_Index\tTop\tBottom\tLeft\tRight",
        flux_rows,
    )
    drawn = {
        f"growth_rate_plot{suffix}.png": _save_growth_rate_plot(
            out_dir / f"growth_rate_plot{suffix}.png",
            frame_numbers,
            growth_rates,
            f"{pos}/{channel} {analysis_dirname} · {method}",
            scaling_factor=scaling_factor,
        ),
        f"flux_decomposition{suffix}.png": _save_flux_decomposition_plot(
            out_dir / f"flux_decomposition{suffix}.png",
            frame_numbers,
            all_fluxes[0],
            chamber_terms if use_chamber else None,
            open_sides,
            f"{pos}/{channel} {analysis_dirname} · {method}",
            scaling_factor=scaling_factor,
        ),
        f"roi_visualization{suffix}.png": _save_roi_visualization(
            out_dir,
            mask_files[0],
            [roi],
            ["ROI"],
            f"{pos}/{channel} — single ROI",
            open_sides=open_sides,
            depth_frac=depth_frac if use_chamber else 0.0,
            chamber_index=0,
            suffix=suffix,
        ),
    }

    valid_grs = [g for g in growth_rates if not np.isnan(g)]
    return {
        "analysis_type": "single",
        "position": pos,
        "analysis_dir": analysis_dirname,
        "channel": channel,
        "method": method,
        "split": split_name,
        "n_frames": len(frame_numbers),
        # Named in the summary because a rate computed across all four ROI edges and
        # one computed across the chamber opening are different measurements, and
        # nothing else in these files distinguishes them.
        "open_sides": "|".join(open_sides) if open_sides else "all",
        "flux_line_depth_frac": depth_frac if use_chamber else 0.0,
        _FIGURES_NOT_DRAWN_KEY: _figures_lost(drawn),
        "mean_gr": float(np.mean(valid_grs)) if valid_grs else float("nan"),
        "std_gr": float(np.std(valid_grs)) if valid_grs else float("nan"),
        "min_gr": float(np.min(valid_grs)) if valid_grs else float("nan"),
        "max_gr": float(np.max(valid_grs)) if valid_grs else float("nan"),
    }


def _roi_growth_series(
    rois: list[list[int]],
    mask_files: list[Path],
    mask_frame_numbers: list[int],
    fx_all: np.ndarray,
    fy_all: np.ndarray,
    scaling_factor: float,
    *,
    chamber_index: int | None = None,
    open_sides: tuple[str, ...] | None = None,
    depth_frac: float = 0.0,
    terms_out: list[dict[str, float]] | None = None,
    pair_starts: list[int] | None = None,
    pair_scaling: list[float] | None = None,
) -> tuple[list[list[float]], list[list[dict[str, float]]], list[int]]:
    """Growth-rate and boundary-flux series for N ROIs: the ONE measurement loop.

    Single-ROI is the N=1 case; masks are read once for all ROIs. ``chamber_index``
    names the one ROI spanning the chamber, which alone gets the enclosed control volume
    (``depth_frac``) and open-side flux; every other ROI keeps the four-sided sum.
    Returns ``(growth_rates, flux_terms, frame_numbers)``, the first two per ROI.

    ``pair_starts`` (from ``_align_flow_to_masks``) names the pairs: field ``k``
    measures masks ``pair_starts[k]`` -> ``pair_starts[k] + 1``. ``None`` is the
    legacy positional form (field ``i`` <-> masks ``i``, ``i + 1``), kept for a
    caller that already holds a contiguous, matched set.

    """
    from skimage import io as skio  # type: ignore[import-untyped]

    all_grs: list[list[float]] = [[] for _ in rois]
    all_fluxes: list[list[dict[str, float]]] = [[] for _ in rois]
    frame_numbers: list[int] = []

    if pair_starts is None:
        n_pairs = min(
            len(mask_files) - 1, fx_all.shape[0] if fx_all.ndim == 3 else 10**9
        )
        pair_starts = list(range(max(0, n_pairs)))
    carried: tuple[int, np.ndarray] | None = None  # (mask index, decoded mask)
    for j, i in enumerate(pair_starts):
        if fx_all.ndim == 3 and j >= fx_all.shape[0]:
            break
        try:
            prev_mask = (
                carried[1]
                if carried is not None and carried[0] == i
                else skio.imread(str(mask_files[i]))
            )
            curr_mask = skio.imread(str(mask_files[i + 1]))
        except Exception as exc:  # noqa: BLE001 - besteffort
            carried = None
            logger.warning("Cannot read mask pair at index %d: %s", i, exc)
            continue
        carried = (i + 1, curr_mask)
        if fx_all.ndim == 3:
            fx, fy = fx_all[j], fy_all[j]
        else:
            fx, fy = fx_all, fy_all

        frame_numbers.append(mask_frame_numbers[i + 1])
        # This pair's own interval when the job is timed (`_pair_scaling`).
        sf = pair_scaling[j] if pair_scaling is not None else scaling_factor
        for k, roi in enumerate(rois):
            is_chamber = k == chamber_index
            sides = open_sides if is_chamber else None
            mu, flux_parts = _compute_growth_rate(
                prev_mask, curr_mask, fx, fy, roi, sf, sides
            )
            if is_chamber and open_sides and depth_frac > 0.0:
                frame_terms: dict[str, float] = {}
                mu, _ = _chamber_growth_rate(
                    prev_mask,
                    curr_mask,
                    fy,
                    roi,
                    open_sides[0],
                    depth_frac,
                    sf,
                    terms=frame_terms,
                )
                if terms_out is not None:
                    terms_out.append(frame_terms)
            all_grs[k].append(mu)
            all_fluxes[k].append(flux_parts)
    return all_grs, all_fluxes, frame_numbers


def _process_multi_roi(
    pos: str,
    channel: str,
    analysis_dirname: str,
    method: str,
    split_name: str,
    mask_files: list[Path],
    mask_frame_numbers: list[int],
    fx_all: np.ndarray,
    fy_all: np.ndarray,
    H: int,
    W: int,
    margin: int,
    h_slices: int,
    v_slices: int,
    scaling_factor: float,
    out_dir: Path,
    open_sides: tuple[str, ...] | None = None,
    depth_frac: float = 0.0,
    *,
    pair_starts: list[int] | None = None,
    pair_scaling: list[float] | None = None,
    suffix: str = "",
) -> dict[str, Any]:
    main_roi = _generate_main_roi(H, W, margin)
    h_rois = _generate_h_slice_rois(H, W, margin, h_slices)
    v_rois = _generate_v_slice_rois(H, W, margin, v_slices)

    # Only the main ROI spans the chamber, so only it has walls. The h/v slice
    # boundaries are INTERIOR lines that biomass legitimately crosses on all four
    # sides, so they keep the four-sided sum.
    # One pass over the masks for every ROI. `chamber_index=0` is the main ROI —
    # the only rectangle that spans the chamber, so the only one whose boundary
    # includes walls and the opening. The slices are bounded by interior lines.
    all_rois = [main_roi, *h_rois, *v_rois]
    chamber_terms: list[dict[str, float]] = []
    all_grs, all_fluxes, frame_numbers = _roi_growth_series(
        all_rois,
        mask_files,
        mask_frame_numbers,
        fx_all,
        fy_all,
        scaling_factor,
        chamber_index=0,
        open_sides=open_sides,
        depth_frac=depth_frac,
        terms_out=chamber_terms,
        pair_starts=pair_starts,
        pair_scaling=pair_scaling,
    )
    nh = len(h_rois)
    main_grs: list[float] = all_grs[0]
    main_fluxes: list[dict[str, float]] = all_fluxes[0]
    h_all_grs, h_all_fluxes = all_grs[1 : 1 + nh], all_fluxes[1 : 1 + nh]
    v_all_grs, v_all_fluxes = all_grs[1 + nh :], all_fluxes[1 + nh :]

    n = len(frame_numbers)

    # Write main xROI growth rates
    _write_txt(
        out_dir / f"growth_rates_xROI{suffix}.txt",
        "Frame_Index\tGrowth_Rate",
        [[fn, gr] for fn, gr in zip(frame_numbers, main_grs, strict=False)],
    )

    # Write main xROI boundary fluxes
    _write_txt(
        out_dir / f"boundary_fluxes_xROI{suffix}.txt",
        "Frame_Index\tTop\tBottom\tLeft\tRight",
        [
            [fn, fp["top"], fp["bottom"], fp["left"], fp["right"]]
            for fn, fp in zip(frame_numbers, main_fluxes, strict=False)
        ],
    )

    # `h_slices` divides the WIDTH into columns and `v_slices` the HEIGHT into
    # bands — the opposite of what the key names suggest. The keys keep their
    # spelling so existing configs load, but the FILES do not have to inherit it:
    # a table called `vertical_slice_growth_rates.txt` that holds horizontal bands
    # is the one artifact a reader loads by name and cannot check.
    # Write column slice growth rates
    h_header = "Frame_Index\t" + "\t".join(f"Col_{i + 1}" for i in range(len(h_rois)))
    _write_txt(
        out_dir / f"column_slice_growth_rates{suffix}.txt",
        h_header,
        [
            [frame_numbers[i]] + [h_all_grs[k][i] for k in range(len(h_rois))]
            for i in range(n)
        ],
    )

    # Write column slice boundary fluxes
    if h_rois:
        h_flux_header = "Frame_Index\t" + "\t".join(
            f"Slice{k + 1}_Top\tSlice{k + 1}_Bottom\tSlice{k + 1}_Left\tSlice{k + 1}_Right"
            for k in range(len(h_rois))
        )
        h_flux_rows: list[list[Any]] = []
        for fi, fn in enumerate(frame_numbers):
            row: list[Any] = [fn]
            for k in range(len(h_rois)):
                fp = (
                    h_all_fluxes[k][fi]
                    if fi < len(h_all_fluxes[k])
                    else {"top": 0.0, "bottom": 0.0, "left": 0.0, "right": 0.0}
                )
                row.extend([fp["top"], fp["bottom"], fp["left"], fp["right"]])
            h_flux_rows.append(row)
        _write_txt(
            out_dir / f"boundary_fluxes_columns{suffix}.txt", h_flux_header, h_flux_rows
        )

    # Write band slice growth rates
    v_header = "Frame_Index\t" + "\t".join(f"Band_{i + 1}" for i in range(len(v_rois)))
    _write_txt(
        out_dir / f"band_slice_growth_rates{suffix}.txt",
        v_header,
        [
            [frame_numbers[i]] + [v_all_grs[k][i] for k in range(len(v_rois))]
            for i in range(n)
        ],
    )

    # Write band slice boundary fluxes
    if v_rois:
        v_flux_header = "Frame_Index\t" + "\t".join(
            f"Slice{k + 1}_Top\tSlice{k + 1}_Bottom\tSlice{k + 1}_Left\tSlice{k + 1}_Right"
            for k in range(len(v_rois))
        )
        v_flux_rows: list[list[Any]] = []
        for fi, fn in enumerate(frame_numbers):
            row2: list[Any] = [fn]
            for k in range(len(v_rois)):
                fp2 = (
                    v_all_fluxes[k][fi]
                    if fi < len(v_all_fluxes[k])
                    else {"top": 0.0, "bottom": 0.0, "left": 0.0, "right": 0.0}
                )
                row2.extend([fp2["top"], fp2["bottom"], fp2["left"], fp2["right"]])
            v_flux_rows.append(row2)
        _write_txt(
            out_dir / f"boundary_fluxes_bands{suffix}.txt", v_flux_header, v_flux_rows
        )

    drawn = {
        f"growth_rate_plot_xROI{suffix}.png": _save_growth_rate_plot(
            out_dir / f"growth_rate_plot_xROI{suffix}.png",
            frame_numbers,
            main_grs,
            f"{pos}/{channel} {analysis_dirname} · {method} (main ROI)",
            scaling_factor=scaling_factor,
        ),
    }

    all_vis_rois = [main_roi] + h_rois + v_rois
    all_vis_labels = (
        ["Main"]
        # `h_slices` divides the WIDTH into columns and `v_slices` divides the
        # HEIGHT into bands — the opposite of what the names suggest. The config
        # keys keep their spelling for compatibility; the picture does not have to
        # inherit the confusion, so it says what each rectangle actually is.
        + [f"col {i + 1}" for i in range(len(h_rois))]
        + [f"band {i + 1}" for i in range(len(v_rois))]
    )
    drawn[f"flux_decomposition{suffix}.png"] = _save_flux_decomposition_plot(
        out_dir / f"flux_decomposition{suffix}.png",
        frame_numbers,
        main_fluxes,
        chamber_terms if (open_sides and depth_frac > 0.0) else None,
        open_sides,
        f"{pos}/{channel} {analysis_dirname} · {method} — main ROI",
        scaling_factor=scaling_factor,
    )
    drawn[f"roi_visualization{suffix}.png"] = _save_roi_visualization(
        out_dir,
        mask_files[0],
        all_vis_rois,
        all_vis_labels,
        f"{pos}/{channel} — multi ROI",
        open_sides=open_sides,
        depth_frac=depth_frac if open_sides else 0.0,
        chamber_index=0,
        suffix=suffix,
    )

    valid = [g for g in main_grs if not np.isnan(g)]
    return {
        "analysis_type": "multi",
        "position": pos,
        "analysis_dir": analysis_dirname,
        "channel": channel,
        "method": method,
        "split": split_name,
        "open_sides": "|".join(open_sides) if open_sides else "all",
        _FIGURES_NOT_DRAWN_KEY: _figures_lost(drawn),
        "n_frames": n,
        "mean_gr": float(np.mean(valid)) if valid else float("nan"),
        "std_gr": float(np.std(valid)) if valid else float("nan"),
        "min_gr": float(np.min(valid)) if valid else float("nan"),
        "max_gr": float(np.max(valid)) if valid else float("nan"),
    }


# ---------------------------------------------------------------------------
# Verification contract
# ---------------------------------------------------------------------------


def verify_outputs(config: Mapping[str, Any], *, test: bool = False) -> dict[str, Any]:
    """Thin wrapper so ``registry.verify_stage`` can call verification with just config.

    Without it the registry falls back to matching ``verify_growth_of_outputs`` by
    name and calls it with ``(config)``, which takes three positional arguments — so
    `friendchip verify growth_of` raised TypeError rather than verifying anything
    (measured 2026-08-13; it had never worked). Resolves the same scope ``run()``
    produces, including the test-mode reduction, per [INV-11].

    Args:
        config: The experiment config: the `growth_of` section (a disabled stage returns
            complete with a note), the source directory and the position, channel and
            split selections.
        test: Check what a `test=True` run writes (under
            `Optical_flow_GR/Verifications/`) instead of the full run's outputs. The
            scope is `run()`'s own ([INV-11]).
    """
    # Through the door: a truthy test read a quoted "false" as on.
    try:
        enabled = config_switch(config, "growth_of.enabled")
        if enabled:
            _scaling_factor(config)  # a bad interval is refused
    except ValueError as exc:  # run() refuses it too
        return {
            "found": [],
            "missing": [],
            "stale_jobs": [],
            "complete": False,
            "figures_not_drawn": [],
            "positions_without_data": [],
            "error": str(exc),
        }
    if not enabled:
        # Deliberately complete: the stage does nothing when it is off, so
        # reporting it incomplete would make a disabled analysis look broken.
        return {
            "found": [],
            "missing": [],
            "stale_jobs": [],
            "complete": True,
            "figures_not_drawn": [],
            "positions_without_data": [],
            "note": "growth_of.enabled is false",
        }

    sc = _resolve_jobs(config, test=test)
    positions, channels, combos, jobs = sc.positions, sc.channels, sc.combos, sc.jobs
    unresolved = sc.unresolved
    result = verify_growth_of_outputs(
        sc.gr_root,
        jobs,
        sc.geometry.analysis_type,
        config=config,
        of_root=sc.of_root,
        geometry=sc.geometry,
    )
    # A requested position that contributed no job at all is a loss, not a shape:
    # `_discover_of_combos` lists only what HAS flow data, so a position whose
    # optical flow was never computed simply vanished from both the run and the
    # verification, with nothing naming it.
    covered = {j[0] for j in jobs}
    result["positions_without_data"] = [p for p in positions if p not in covered]
    # A scope the run refuses is never a pass ([INV-11]): with no channel or no
    # position there is no job, and nothing missing.
    refusal = _empty_scope_refusal(config, sc.positions, sc.channels)
    if refusal is not None:
        result["error"] = refusal
        result["complete"] = False
    elif not jobs and positions and channels:
        result["error"] = (
            f"no growth-of job applies to any of the {len(positions)} requested "
            f"position(s): {len(combos)} flow combo(s) discovered, none under the "
            f"selected channel(s) {', '.join(channels)}"
        )
        result["complete"] = False
    if unresolved:
        result["unresolved_splits"] = unresolved
        result["complete"] = False
    return result


def verify_growth_of_outputs(
    gr_root: Path,
    jobs: list[tuple[str, str, str, str]],
    analysis_type: str,
    *,
    config: Mapping[str, Any] | None = None,
    of_root: Path | None = None,
    geometry: GrowthOfGeometry | None = None,
) -> dict[str, Any]:
    """Verify one growth-rates file per job, mirroring run()'s output scope.

    ``jobs`` is the exact ``(pos, analysis_dirname, channel, split_name)``
    list run() iterates — already filtered to selected channels and (in test mode)
    the reduced position/split set — so verification never expects outputs run() did
    not attempt. The file lives in the split subdirectory when ``split_name`` is set,
    and is ``growth_rates_xROI.txt`` in multi-ROI mode (matching _process_multi_roi).
    A cross-product over flat mask/pairing/channel lists would falsely report missing
    outputs whenever splits are used or a channel lacks OF data.

    Args:
        gr_root: The growth-rates root (`Optical_flow_GR/`, or its `Verifications/` for
            a test run).
        jobs: The `(position, analysis_dirname, channel, split_name)` jobs `run()`
            iterates; `split_name` `""` is unsplit.
        analysis_type: `growth_of`'s analysis type; `"multi"` expects
            `growth_rates_xROI*.txt`, anything else `growth_rates*.txt`.
        config: The experiment config; with `of_root`, used to rebuild each job's inputs
            and parameters for the manifest check. `None` checks each manifest against
            disk without them.
        of_root: The optical-flow root the rates were computed from
            (`Optical_flow_analysis/`, or its `Verifications/`); `None` skips the inputs
            and parameters check, as for `config`.
        geometry: `growth_of`'s resolved geometry; `None` resolves it from `config`
            when `config` and `of_root` are both given.
    """
    stem = "growth_rates_xROI" if analysis_type == "multi" else "growth_rates"
    found: list[str] = []
    missing: list[str] = []
    # A job with NO manifest predates the record and is not reported, so an
    # already-processed experiment does not start failing verification.
    stale: list[str] = []
    figures_not_drawn: list[str] = []
    for pos, analysis_dirname, channel, split_name in jobs:
        # prefer_existing: a GR tree written before the dead <method> level was
        # dropped must still verify, not report every output missing.
        # back-compat: (2026-08-23) the dead <method> level.
        base = optical_flow_job_dir(
            gr_root,
            pos,
            analysis_dirname,
            channel,
            prefer_existing=True,
        )
        out_dir = split_output_dir(base, split_name)
        filename = f"{stem}{split_file_suffix(split_name)}.txt"
        if not (out_dir / filename).exists():
            # back-compat: (2026-10-17) a tree written before the
            # split door: the raw split name as directory, no filename suffix.
            legacy_dir = base / split_name if split_name else base
            if (legacy_dir / f"{stem}.txt").exists():
                out_dir, filename = legacy_dir, f"{stem}.txt"
        key = f"{pos}/{analysis_dirname}/{channel}" + (
            f"/{split_name}" if split_name else ""
        )
        # The record's OWN question, over the full dependency set. This used to
        # pass nothing at all, so a job whose flows were recomputed, whose masks
        # changed or whose ROI/interval moved still read as fresh — the manifest
        # was present and nothing was compared against it.
        job_inputs, job_params = (
            _verification_provenance(
                config,
                of_root,
                pos,
                analysis_dirname,
                channel,
                split_name,
                geometry or growth_of_geometry(config),
            )
            if config is not None and of_root is not None
            else (None, None)
        )
        reason = manifest_contradicts_disk(
            out_dir,
            inputs=job_inputs,
            params=job_params,
            check_inputs=bool(job_inputs),
        )
        if reason:
            stale.append(f"{key}: {reason}")
        else:
            lost = (read_job_manifest(out_dir) or {}).get(_FIGURES_NOT_DRAWN_KEY)
            if isinstance(lost, list) and lost:
                figures_not_drawn.append(
                    f"{key}: {', '.join(str(name) for name in lost)}"
                )
        if (out_dir / filename).exists():
            found.append(key)
        else:
            missing.append(key)
    return {
        "found": found,
        "missing": missing,
        "stale_jobs": stale,
        # Named, and NOT counted against `complete`: the numbers are whole, and
        # every run of this stage recomputes the job and draws its figures again,
        # so there is no skipped job for a re-run to miss.
        "figures_not_drawn": figures_not_drawn,
        "complete": len(missing) == 0 and not stale,
    }


def _verification_provenance(
    config: Mapping[str, Any],
    of_root: Path,
    pos: str,
    analysis_dirname: str,
    channel: str,
    split_name: str,
    geometry: GrowthOfGeometry,
) -> tuple[list[Path], dict[str, Any]]:
    """``_job_provenance`` for a job named the way the VERIFIER names it.

    The verifier has ``analysis_dirname``; the worker has ``mask_type`` and
    ``pairing_label``. Splitting it here — exactly as ``_run_of_job`` does — is what
    lets both sides reach the one door rather than two near-copies ([INV-11]). The
    geometry is the run's own (`growth_of_geometry`), never re-parsed here.
    """
    parts = analysis_dirname.rsplit("_", 1)
    mask_type = parts[0] if len(parts) == 2 else analysis_dirname
    pairing_label = parts[1] if len(parts) == 2 else "paired"
    side = _chamber_orientation(config, pos)
    return _job_provenance(
        masks_root=(source_dir_path(config) or Path("")) / SEGMENTATION_DIR_NAME,
        of_root=of_root,
        pos=pos,
        channel=channel,
        mask_type=mask_type,
        pairing_label=pairing_label,
        split_name=split_name,
        split_ranges=_resolve_split_ranges(config),
        analysis_type=geometry.analysis_type,
        roi_config=geometry.roi_config,
        margin=geometry.margin,
        h_slices=geometry.h_slices,
        v_slices=geometry.v_slices,
        scaling_factor=_scaling_factor(config),
        open_sides=(side[0],) if side else None,
        depth_frac=geometry.depth_frac,
        tiff_root=_tiff_root(config, source_dir_path(config) or Path("")),
    )


class _GofScope(NamedTuple):
    """Everything run() and verify_outputs derive before dispatch ([INV-11])."""

    source_dir: Path
    of_root: Path
    gr_root: Path
    masks_root: Path
    positions: list[str]
    channels: list[str]
    split_ranges: list[tuple[str, int, int]]
    split_names: list[str]
    unresolved: list[str]
    geometry: GrowthOfGeometry
    combos: list[tuple[str, str, str]]
    jobs: list[tuple[str, str, str, str]]


def _resolve_jobs(config: Mapping[str, Any], *, test: bool) -> _GofScope:
    """THE scope of this stage, shared by `run()` and `verify_outputs`.

    Both built the roots, the test reduction, the split names and the job list
    themselves, and parsed the geometry twice; `run()` expanded
    ``~`` and the verifier did not. Roots are on ``source_dir_path`` and the flow
    root is spelled here once (it was three times); it is optical_flow's
    ``OPTICAL_FLOW_DIR_NAME``, which a runner may not import from a sibling
    (`no-runner-to-runner-import`), so a test holds the two equal. The
    test-mode "fall back to Verifications/" branch run() carried was dead: the
    test flow root IS that directory.
    """
    src = source_dir_path(config) or Path("")
    of_root = src / "Optical_flow_analysis"
    gr_root = src / OPTICAL_FLOW_GR_DIR_NAME
    if test:
        of_root = of_root / VERIFICATIONS_DIR_NAME
        gr_root = gr_root / VERIFICATIONS_DIR_NAME
    positions = _test_reduce_positions(_resolve_positions(config), test=test)
    channels = _resolve_channels(config)
    split_ranges = _resolve_split_ranges(config)
    split_names, unresolved = _resolve_split_names(config, split_ranges, test=test)
    combos = _discover_of_combos(of_root, positions) if of_root.is_dir() else []
    jobs = [
        (pos, analysis_dirname, channel, split_name)
        for pos, analysis_dirname, channel in combos
        if channel in channels
        for split_name in split_names
    ]
    return _GofScope(
        source_dir=src,
        of_root=of_root,
        gr_root=gr_root,
        masks_root=src / SEGMENTATION_DIR_NAME,
        positions=positions,
        channels=channels,
        split_ranges=split_ranges,
        split_names=split_names,
        unresolved=unresolved,
        geometry=growth_of_geometry(config),
        combos=combos,
        jobs=jobs,
    )


def _empty_scope_refusal(
    config: Mapping[str, Any], positions: list[str], channels: list[str]
) -> str | None:
    """Why run refuses a scope with no position or no channel, or `None`.

    Run and verify both ask here ([INV-11]), so a config the run refuses never
    verifies complete over no job, and so does `config_refusal`. Under
    ``acquisition.fluorescence_is_expression`` `_resolve_channels` drops every
    reporter, so a ``channels.selected`` of reporters only leaves no channel; the
    refusal names them rather than calling the selection empty.

    Args:
        config: The experiment config; `acquisition.fluorescence_is_expression` and
            `channels.selected` are read to name the reporters.
        positions: The positions in scope (`_resolve_jobs`).
        channels: The channels in scope, the reporters already dropped.
    """
    if not positions:
        return "No positions selected (positions.selected)"
    if channels:
        return None
    reporters = reporter_channels(config)
    if not reporters:
        return "No channels selected (channels.selected)"
    return (
        "channels.selected holds only reporters under "
        f"acquisition.fluorescence_is_expression ({', '.join(reporters)}), which are "
        "measured and never a flow channel: no channel is left for growth_of. "
        "Add Phase to channels.selected."
    )


def config_refusal(config: Mapping[str, Any]) -> str | None:
    """Why the stage would refuse this config, or ``None``.

    The stage has no ``preview_resume``, so ``friendchip plan`` reads this
    instead and shows the refusal `run()` makes. It asks what
    `run()` asks of the config, in its order: the switch, the source directory,
    the positions and channels, the interval, the split names. A stage switched
    off is never refused. No output tree is read: a missing input is the plan's
    own check.

    Args:
        config: The experiment config; the `growth_of` section, the source directory,
            the acquisition interval and the position, channel and split selections
            are read.
    """
    try:
        if not config_switch(config, "growth_of.enabled"):
            return None
        if not source_directory(config):
            return _NO_SOURCE_DIRECTORY
        refusal = _empty_scope_refusal(
            config, _resolve_positions(config), _resolve_channels(config)
        )
        _names, unresolved = _resolve_split_names(
            config, _resolve_split_ranges(config), test=False
        )
    except ValueError as exc:  # run() stops on it too
        return str(exc)
    if refusal is not None:
        return refusal
    scaling_factor = _scaling_or_refusal(config)
    if isinstance(scaling_factor, str):
        return scaling_factor
    return _unresolved_splits_message(unresolved) if unresolved else None


# ---------------------------------------------------------------------------
# Config helpers
# ---------------------------------------------------------------------------


def _discover_of_combos(
    of_root: Path,
    positions: list[str],
) -> list[tuple[str, str, str]]:
    """Return (pos, analysis_dirname, channel) combos that have flow data.

    ``optical_flow_channel_dirs`` is what makes this accept both tree shapes —
    a channel directory sitting straight under ``<mask>_<pairing>/``, and the
    pre-2026-08-23 one a level down under the dead ``farneback/``.
    """
    combos: list[tuple[str, str, str]] = []
    for pos in positions:
        pos_dir = of_root / pos
        if not pos_dir.is_dir():
            continue
        for analysis_dir in sorted(pos_dir.iterdir()):
            if not analysis_dir.is_dir():
                continue
            for channel, channel_dir in optical_flow_channel_dirs(analysis_dir):
                if (channel_dir / "data").is_dir():
                    combos.append((pos, analysis_dir.name, channel))
    return combos


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def _run_of_job(
    job: tuple[str, str, str, str],
    *,
    analysis_type: str,
    roi_config: Any,
    h_slices: int,
    v_slices: int,
    margin: int,
    scaling_factor: float,
    masks_root: Path,
    of_root: Path,
    gr_root: Path,
    split_ranges: list[tuple[str, int, int]],
    orientations: dict[str, str] | None = None,
    depth_frac: float = 0.0,
    frame_minutes: Mapping[int, Mapping[int, float]] | None = None,
    tiff_root: Path | None = None,
) -> tuple[str, dict[str, Any] | None]:
    """Single-arg adapter so ``run_jobs_parallel`` can drive ``_process_channel``.

    Module-level (picklable by reference) for the multi-process backends; pure (no
    shared state) and renders plots via the OO Figure API, so it is safe on any
    backend. Returns ``(label, result)`` for the main thread to merge.
    """
    pos, analysis_dirname, channel, split_name = job
    parts = analysis_dirname.rsplit("_", 1)
    mask_type = parts[0] if len(parts) == 2 else analysis_dirname
    pairing_label = parts[1] if len(parts) == 2 else "paired"
    label = f"{pos}/{analysis_dirname}/{channel}" + (
        f"/{split_name}" if split_name else ""
    )
    side = (orientations or {}).get(pos)
    open_sides = (side,) if side else None
    result = _process_channel(
        pos=pos,
        channel=channel,
        mask_type=mask_type,
        pairing_label=pairing_label,
        analysis_type=analysis_type,
        roi_config=roi_config,
        h_slices=h_slices,
        v_slices=v_slices,
        margin=margin,
        scaling_factor=scaling_factor,
        masks_root=masks_root,
        of_root=of_root,
        gr_root=gr_root,
        split_ranges=split_ranges,
        split_name=split_name,
        open_sides=open_sides,
        depth_frac=depth_frac,
        frame_minutes=(frame_minutes or {}).get(_parse_position_index(pos) or -1),
        tiff_root=tiff_root,
    )
    return label, result


def run(
    config: Mapping[str, Any],
    *,
    test: bool = False,
    progress_callback: ProgressCallback | None = None,
) -> StageResult:
    """Growth rates from the biomass flux across each chamber's opening.

    Args:
        config: The experiment config: the `growth_of` section (a disabled stage returns
            rc=0 with a note), the source directory and the position, channel and split
            selections.
        test: Test mode (`--test`): the highest-numbered position and first split, from
            the flows `optical_flow --test` wrote, under
            `Optical_flow_GR/Verifications/`.
        progress_callback: Called with each progress message (one string) on the driver;
            `None` sends them to the log at INFO instead.
    """
    t_start = time.monotonic()

    try:
        enabled = config_switch(config, "growth_of.enabled")
    except ValueError as exc:
        return StageResult("growth_of", 1, str(exc))
    if not enabled:
        return disabled_result(
            "growth_of",
            "OF growth rate analysis is disabled (growth_of.enabled = false). "
            "Enable it in the config to run this analysis.",
        )

    if not source_directory(config):
        return StageResult("growth_of", 1, _NO_SOURCE_DIRECTORY)
    # [INV-11] one scope for run() and verify_outputs(), test reduction included.
    sc = _resolve_jobs(config, test=test)
    source_dir, of_root, masks_root = sc.source_dir, sc.of_root, sc.masks_root
    if not source_dir.is_dir():
        return StageResult("growth_of", 1, f"Source directory not found: {source_dir}")
    positions, channels = sc.positions, sc.channels
    refusal = _empty_scope_refusal(config, sc.positions, sc.channels)
    if refusal is not None:
        return StageResult("growth_of", 1, refusal)
    if not of_root.is_dir():
        return StageResult(
            "growth_of",
            1,
            f"Optical flow output not found: {of_root}. Run 'friendchip optical_flow' first.",
        )
    if not masks_root.is_dir():
        return StageResult(
            "growth_of", 1, f"Segmentation_masks not found: {masks_root}"
        )

    geo = sc.geometry
    analysis_type, roi_config = geo.analysis_type, geo.roi_config
    h_slices, v_slices, margin, depth_frac = (
        geo.h_slices,
        geo.v_slices,
        geo.margin,
        geo.depth_frac,
    )
    scaling_factor = _scaling_or_refusal(config)
    if isinstance(scaling_factor, str):
        return StageResult("growth_of", 1, scaling_factor)
    # The recorded acquisition times, read once: a job whose
    # every measured frame is timed scales each pair by its own interval; the
    # constant above is the fallback. No record -> {} -> the constant everywhere.
    tiff_root = _tiff_root(config, source_dir)
    frame_minutes = load_frame_minutes(tiff_root, chamber_aliases(config))

    split_ranges, split_names, unresolved_splits = (
        sc.split_ranges,
        sc.split_names,
        sc.unresolved,
    )
    if unresolved_splits:
        msg = _unresolved_splits_message(unresolved_splits)
        logger.error(msg)
        return StageResult("growth_of", 1, msg)

    gr_root = sc.gr_root
    gr_root.mkdir(parents=True, exist_ok=True)
    combos = sc.combos
    if not combos:
        return StageResult(
            "growth_of", 1, f"No optical flow data found under {of_root}"
        )

    logger.info(
        "OF growth rates: %d position(s), %d channel(s), analysis_type=%s, %d OF combo(s)",
        len(positions),
        len(channels),
        analysis_type,
        len(combos),
    )
    _emit(progress_callback, f"OF growth rates: {len(combos)} flow combo(s)")

    summary_rows: list[dict[str, Any]] = []
    failed: list[str] = []

    jobs = sc.jobs  # combos × splits, flattened by _resolve_jobs

    # The combo guard above fires BEFORE the selected-channel filter, so flow that
    # exists only for an unselected channel left `combos` non-empty and `jobs`
    # empty: the dispatch did nothing, wrote nothing, and returned rc=0 with
    # complete=True.
    if not jobs:
        discovered = sorted({c for _p, _a, c in combos})
        msg = (
            f"No growth-of job to run: {len(combos)} flow combo(s) found under "
            f"{', '.join(discovered) or 'no channel'}, none of which is in the "
            f"selected channel(s) {', '.join(channels)}"
        )
        logger.error(msg)
        return StageResult("growth_of", 1, msg)

    # A requested position that produced no job is a loss wearing a success
    # message — `_discover_of_combos` lists only what HAS flow data, so a position
    # whose optical flow was never computed simply disappeared from the run.
    positions_without_data = [p for p in positions if p not in {j[0] for j in jobs}]
    if positions_without_data:
        logger.warning(
            "No optical-flow data for %s — those position(s) contribute nothing "
            "to this stage. Run `friendchip optical_flow` for them first.",
            ", ".join(positions_without_data),
        )

    # A dead-end chamber has ONE opening, and which edge it is varies per position,
    # so it is read from that position's own crop/stab rects rather than assumed.
    # Where it cannot be resolved the four-sided sum is kept (unchanged behaviour)
    # and the reason is stated, because a wrong side is worse than a coarse one.
    orientations: dict[str, str] = {}
    undecided: list[str] = []
    for pos in {j[0] for j in jobs}:
        orient = _chamber_orientation(config, pos)
        if orient is None:
            undecided.append(pos)
        else:
            orientations[pos] = orient[0]
    if undecided:
        logger.warning(
            "Chamber orientation unknown for %s: flux is counted across all four "
            "edges, walls included, which biases the rate. Draw the crop and "
            "stabilisation rectangles again.",
            ", ".join(sorted(undecided)),
        )

    _emit(progress_callback, f"OF growth rates: {len(jobs)} job(s)")

    # Combos × splits are independent; each worker returns (label, result) for a
    # main-thread merge (pure — no shared state). Plots use the OO Figure API, so
    # the default native backend gives true multi-process speedup with crash isolation.
    result_list, exec_failures = run_jobs_parallel(
        jobs,
        partial(
            _run_of_job,
            analysis_type=analysis_type,
            roi_config=roi_config,
            h_slices=h_slices,
            v_slices=v_slices,
            margin=margin,
            scaling_factor=scaling_factor,
            masks_root=masks_root,
            of_root=of_root,
            gr_root=gr_root,
            split_ranges=split_ranges,
            orientations=orientations,
            depth_frac=depth_frac,
            frame_minutes=frame_minutes,
            tiff_root=tiff_root,
        ),
        config=config,
        ram_per_job_bytes=_DEFAULT_RAM_PER_JOB_BYTES,
        progress_callback=progress_callback,
    )
    for label, result in result_list:
        if result is None:
            failed.append(label)
        else:
            summary_rows.append(result)
            _emit(
                progress_callback,
                f"Done: {label} — mean GR={result.get('mean_gr', float('nan')):.4f} 1/h",
            )
    for job, exc in exec_failures:
        # A job is (pos, analysis_dirname, channel, split_name) — four fields. The
        # label indexed a fifth, so the ONE path that reports a crashed worker
        # raised IndexError itself and took the whole stage down instead of naming
        # the job. Same spelling as `_run_of_job`'s own label.
        pos_j, analysis_j, channel_j, split_j = job
        label = f"{pos_j}/{analysis_j}/{channel_j}" + (f"/{split_j}" if split_j else "")
        logger.error("Error in %s: %s", label, exc)
        failed.append(label)

    # Write position summaries
    unique_positions = list(dict.fromkeys(r["position"] for r in summary_rows))
    for pos in unique_positions:
        pos_rows = [r for r in summary_rows if r["position"] == pos]
        summary_suffix = "_xROI" if analysis_type == "multi" else ""
        # The summary sits one level ABOVE the job directories, so the per-job clear
        # cannot reach it — and its NAME carries `analysis_type`, so switching modes
        # leaves the other spelling behind as a second, disagreeing summary. Scoped to
        # the positions this run produced ("did not produce this run" is not
        # "stale"), and non-recursive, so the job directories under it are untouched.
        _clear_stale_outputs(gr_root / pos, _OUTPUT_GLOBS)
        csv_path = gr_root / pos / f"position_summary{summary_suffix}.csv"
        _save_summary_csv(
            csv_path,
            [
                {
                    "Analysis Type": r["analysis_type"],
                    "Method": r["method"],
                    # The `{mask}_{pairing}` tree the row was measured on: with
                    # two mask types a channel and split has one row per tree,
                    # and nothing else in the row tells them apart.
                    "Analysis Dir": r["analysis_dir"],
                    "Channel": r["channel"],
                    "Split": r["split"],
                    "Mean Growth Rate": r["mean_gr"],
                    "Std Growth Rate": r["std_gr"],
                    "Min Growth Rate": r["min_gr"],
                    "Max Growth Rate": r["max_gr"],
                    "Number of Frames": r["n_frames"],
                    # A rate summed across all four ROI edges and one summed across
                    # the chamber opening are different measurements; nothing else
                    # in this file tells them apart.
                    "Open Sides": r.get("open_sides", "all"),
                }
                for r in pos_rows
            ],
        )

    # Write top-level metadata
    timestamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    meta = {
        "timestamp": _now_utc(),
        "analysis_type": analysis_type,
        "roi": roi_config,
        "h_slices": h_slices if analysis_type == "multi" else None,
        "v_slices": v_slices if analysis_type == "multi" else None,
        "margin": margin,
        "frame_interval_seconds": round(3600.0 / scaling_factor, 6),
        "scaling_factor_1_per_h": scaling_factor,
        "positions": positions,
        "splits": split_names,
        # Which clock the rates are on: per job, all or nothing.
        "frame_times": {
            "record": str(tiff_root / FRAME_TIMES_NAME) if frame_minutes else None,
            "jobs_on_acquisition_times": sum(
                1 for r in summary_rows if r.get("frame_times") == "acquisition"
            ),
            "jobs_on_constant_interval": sum(
                1 for r in summary_rows if r.get("frame_times") != "acquisition"
            ),
        },
    }
    meta_suffix = "_xROI" if analysis_type == "multi" else ""
    meta_path = gr_root / f"{timestamp}_analysis_metadata{meta_suffix}.json"
    try:
        save_json_atomic(meta_path, meta)
    except Exception as exc:  # noqa: BLE001 - besteffort
        logger.warning("Could not write metadata: %s", exc)

    gc.collect()
    elapsed = time.monotonic() - t_start

    # Verify against the exact jobs run() attempted (split-aware, channel-filtered),
    # so a successful split-mode run is never reported as having missing outputs.
    verification = verify_growth_of_outputs(
        gr_root,
        jobs,
        analysis_type,
        config=config,
        of_root=of_root,
        geometry=geo,
    )
    verification["positions_without_data"] = positions_without_data

    if failed:
        msg = f"OF growth rate analysis failed for: {', '.join(failed)}"
        logger.warning(msg)
        return StageResult(
            "growth_of",
            1,
            msg,
            details={"failed": failed, "elapsed_s": round(elapsed, 1), **verification},
        )

    msg = (
        f"OF growth rate analysis complete in {elapsed:.1f}s — "
        f"{len(summary_rows)} output(s) written"
    )
    if positions_without_data:
        # Named in the message, not only in the log: "N output(s) written" is true
        # and misleading when the ask was N+k positions.
        msg += (
            f"; {len(positions_without_data)} requested position(s) had no "
            f"optical-flow data ({', '.join(positions_without_data)})"
        )
    if verification["figures_not_drawn"]:
        # A figure asked for and not saved is named in the message, as a lost
        # frame pair is; the next run draws it again.
        msg += (
            f"; {len(verification['figures_not_drawn'])} job(s) with a figure "
            "not drawn (see details; a re-run draws them again)"
        )
    n_unmeasured = sum(int(r.get("n_pairs_dropped") or 0) for r in summary_rows)
    if n_unmeasured:
        # A frame pair that could not be measured is a loss, not a detail: name it
        # in the message; the per-job reasons are in details["summary"].
        msg += (
            f"; {n_unmeasured} mask frame pair(s) not measured (gap / interval "
            "mismatch / no flow — see details)"
        )
    logger.info(msg)
    return StageResult(
        "growth_of",
        0,
        msg,
        details={
            "elapsed_s": round(elapsed, 1),
            **verification,
            "summary": summary_rows,
        },
    )
