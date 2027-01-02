from __future__ import annotations

import contextlib
import dataclasses
import functools
import gc
import json
import logging
from collections import OrderedDict
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import Any

import numpy as np

from friendchip.config.adapters import (
    experiment_identity_directory,
    image_source_directory,
    source_directory,
)
from friendchip.image.channels import is_phase_channel
from friendchip.image.contrast import is_native_uint16_plane, uint16_percentiles
from friendchip.io.splits import VERIFICATIONS_DIR_NAME
from friendchip.runners._helpers import (
    _MAX_SHIFT,
    COLOUR_PRESETS,
    CONFIG_CHOICES,
    CPU_CODEC,
    DENOISED_DIR_NAME,
    MAX_NVENC_SESSIONS,
    NVENC_CODEC,
    TRACKING_DIR_NAME,
    DenoisedSourceMissing,
    FrameIndex,
    H5Frames,
    ProgressCallback,
    _apply_shift_and_crop,
    _as_exported,
    _compute_shift_ecc,
    _compute_shift_template,
    _crop_roi_from_config,
    _emit,
    _frame_number_from_name,
    _get_channel_metadata,
    _gpu_encode_setting,
    _load_image,
    _load_stab_shifts,
    _parse_position_index,
    _phase_first_frame,
    _position_frame_shape,
    _prepare_ecc_input,
    _resolve_choice,
    _resolve_positions,
    _resolve_split_ranges,
    _rotation_from_config,
    _rotation_record,
    _section,
    _shift_for_frame,
    _stab_rect_from_config,
    _stab_sidecar_path,
    _tiff_root,
    _to_gray,
    _to_uint8_norm,
    chambered_images,
    channel_lineages,
    channel_naming_inputs,
    colour_rgba,
    condition_timeline,
    config_choice,
    config_switch,
    configured_denoised_dir,
    crop_stab_geometry_refusal,
    culture_roles,
    denoised_geometry_refusal,
    display_position,
    export_settings,
    export_was_raw,
    ffmpeg_available,
    find_denoised_root,
    fluorescence_is_expression,
    format_colour_hex,
    growth_channels,
    is_coculture,
    load_frame_index,
    merged_style,
    missing_reporter_columns,
    name_list,
    open_h5_frames,
    open_video_writer,
    paint_labels,
    parse_colour,
    position_name,
    position_strains,
    position_styles,
    raw_tiffs_refusal,
    read_stack_expression,
    report_job_progress,
    reporter_channels,
    resolve_gpu_encode,
    restore_export_contrast,
    rotate_frame,
    run_jobs_parallel,
    sheet_channel_declaration,
    source_position,
    with_chambers,
    without_position_prefix,
)
from friendchip.stages.base import StageResult

logger = logging.getLogger("friendchip.movies")

#: The helpers' `tiff_dir` default, for a direct call (the tests). `run`
#: and `preview_frame` always pass the resolved root (`_tiff_root`), so a custom
#: `paths.tiff_directory` never meets this.
_DEFAULT_TIFF_DIR = "Tiff"  # tiff-root-exempt: a default every runner call overrides

# Conservative per-position RAM budget for the adaptive-concurrency paradigm
# (probe→size→cap): a position-render worker streams one frame per channel and its
# padded RGB canvas into the encoder, so the footprint is mostly the interpreter and
# the libraries, not the frame stack. A channel painted per cell also holds
# its lineage table's readings, a few hundred bytes per cell-frame. 2 GiB is an
# unmeasured ceiling.
# Passed to run_jobs_parallel(ram_per_job_bytes=…).
_DEFAULT_RAM_PER_JOB_BYTES = 2048 * 2**20

#: CPU-encode concurrency ceiling — MEASURED, not a guess (
#: 2026-10-18; 24-core box, 20250529, 6 positions x 527 frames, crop_stab, CPU
#: encode, 3 runs each): 4 workers with libx264 uncapped 13.4 s (12.5-14.4);
#: 4 workers each held to `-threads 6` 16.6 s; RAM-admitted 6 workers at 4
#: threads 14.7 s. libx264's own threading beats an even split, so neither the
#: cap nor a per-worker `-threads` is lifted. Re-measure on a box with other core counts.
_CPU_RENDER_CAP: int | None = 4

MOVIES_OUTPUT_DIR = "Movies"
#: The one `tiff_source` mode that reads the configured denoised set. A movie's
#: source is the exported Tiff/ or the raw LIF/ND2, either +/- crop/stab; denoising is
#: asked for explicitly and for TIFFs only (user, 2026-10-18).
#: `raw` used to read the denoised set whenever one existed.
_READS_DENOISED = frozenset({"crop_stab_denoised"})
#: The `tiff_source` modes that read the raw ``.lif``/``.nd2`` directly.
_LIF_SOURCES = frozenset({"lif", "lif_no_crop_stab"})


def _tiff_source(mv_cfg: Mapping[str, Any]) -> str:
    """``movies.tiff_source``, a pre-v9 spelling read as what it now means
    (`lif_crop_stab_denoised` -> `lif`: the raw file has nothing applied but
    crop/stab).

    Resolved through `config_choice`: an unrecognised value warns once and renders
    the default ``raw`` source (it used to reach the renderer as typed, which read
    the same raw TIFFs without saying so).

    Args:
        mv_cfg: The config's ``movies`` section.
    """
    return config_choice({"movies": mv_cfg}, "movies.tiff_source")


# Sentinel: when no explicit frame end is configured, detect from TIFF count.
_FRAME_UNSET = 0


# ── Normalisation ────────────────────────────────────────────────────────────


def _central_third(img: np.ndarray) -> np.ndarray:
    """The middle ninth of the frame, bounded PER AXIS.

    Phase contrast is normalised off the centre of the field, away from the
    vignetted border. Both slices used to be built from ``img.shape[0]`` — the
    HEIGHT — so a non-square crop sampled an off-centre column band, and a tall
    narrow ROI (a 300x80 chamber crop is ordinary here) produced
    ``img[100:200, 100:200]``, an EMPTY region that `np.percentile` cannot
    reduce, failing the render. Each axis takes its own thirds, and
    a dimension too small to have a middle third keeps its whole extent so the
    sample is never empty.
    """

    def _bounds(n: int) -> tuple[int, int]:
        lo, hi = n // 3, (2 * n) // 3
        return (0, n) if hi <= lo else (lo, hi)

    r0, r1 = _bounds(img.shape[0])
    c0, c1 = _bounds(img.shape[1]) if img.ndim >= 2 else (0, 1)
    return img[r0:r1, c0:c1] if img.ndim == 2 else img[r0:r1, c0:c1, :]


def _smooth_plane(img: np.ndarray, sigma_px: float) -> np.ndarray:
    """A Gaussian blur of `sigma_px` pixels, on the full-resolution plane.

    Before any resize, so the preview (which downsizes afterwards) blurs the same
    pixels the movie does. A dim reporter's per-pixel shot noise is what the eye
    reads as speckle; a 1-2 px blur keeps cells and removes it.
    """
    import cv2

    return cv2.GaussianBlur(
        img,
        (0, 0),
        sigmaX=float(sigma_px),
        sigmaY=float(sigma_px),
        borderType=cv2.BORDER_REFLECT,
    )


def _normalise_frame(
    arr: np.ndarray,
    *,
    is_phase: bool,
    paint: ChannelPaint | str | None = None,
    cells: CellFrame | None = None,
) -> np.ndarray:
    """One channel frame scaled to 0-1 for compositing.

    By default each frame is stretched between its own 0.001 and 99.9 percentiles,
    so a frame's darkest pixel is black and its brightest white whatever the
    signal. A fluorescence channel's `paint` may instead carry a fixed display
    range in raw counts (`display_min`, `display_max`): the same mapping on every
    frame and position, so the background stays black, a dark channel stays dark,
    and brightness compares across time. `smooth_px` blurs the frame first. Phase
    keeps its own stretch and gamma; neither setting applies to it.
    The per-frame stretch of an unsmoothed uint16 plane is computed per grey level
    (`_stretch_uint16_plane`), the same plane bit for bit.

    A fluorescence channel painted per cell (`paint` mode ``cell``) draws no pixel
    of `arr`: each cell of `cells` is filled with its reporter reading mapped
    through the same fixed display range (`_paint_cells`), NaN where a cell has no
    reading, which `_compose_rgb` draws in a neutral grey.

    Args:
        arr: The channel frame, after crop/stab.
        is_phase: Whether the channel is phase contrast.
        paint: The channel's paint; its display range, smoothing and mode are read.
            None, a bare colour string, or a paint with neither set, gives the
            per-frame stretch.
        cells: The frame's cells and readings, for a channel painted per cell (and
            only then; such a channel without them raises `ValueError`).
    """
    if not is_phase and paint is not None:
        paint = ChannelPaint.coerce(paint)
        if paint.mode == "cell":
            if cells is None:
                raise ValueError("a channel painted per cell needs its frame's cells")
            return _paint_cells(cells, paint, arr.shape[:2])
    # The per-frame stretch of the plane as read (no blur, no fixed range).
    per_frame = is_phase or paint is None
    if not per_frame:
        paint = ChannelPaint.coerce(paint)
        per_frame = not paint.smooth_px > 0 and paint.display_range is None
    if per_frame and is_native_uint16_plane(arr):
        return _stretch_uint16_plane(arr, is_phase=is_phase)
    img = np.ascontiguousarray(arr, dtype=np.float32)
    if not is_phase and paint is not None:
        paint = ChannelPaint.coerce(paint)
        if paint.smooth_px > 0:
            img = _smooth_plane(img, paint.smooth_px)
        if paint.display_range is not None:
            lo, hi = paint.display_range
            img = (img - lo) / (hi - lo)
            np.clip(img, 0.0, 1.0, out=img)
            return img
    if is_phase:
        region = _central_third(img)
        if region.size == 0:  # a degenerate frame: fall back to the whole one
            region = img
        lo = float(np.percentile(region, 0.001))
        hi = float(np.percentile(region, 99.9))
    else:
        lo = float(np.percentile(img, 0.001))
        hi = float(np.percentile(img, 99.9))

    if abs(hi - lo) < 1e-6:
        return np.zeros_like(img)
    img = (img - lo) / (hi - lo)
    np.clip(img, 0.0, 1.0, out=img)
    if is_phase:
        np.power(img, 0.6, out=img)
    return img


def _stretch_uint16_plane(arr: np.ndarray, *, is_phase: bool) -> np.ndarray:
    """`_normalise_frame`'s per-frame stretch of an unsmoothed uint16 plane.

    The same result bit for bit, computed per grey level: the two percentiles come
    from one histogram (`uint16_percentiles`, numpy's own rule on the float32
    values), and the subtract, divide, clip and Phase gamma run once over the
    65,536 levels as a float32 table the plane then indexes.
    """
    region = _central_third(arr) if is_phase else arr
    if region.size == 0:  # a degenerate frame: fall back to the whole one
        region = arr
    lo, hi = uint16_percentiles(region, (0.001, 99.9))
    if abs(hi - lo) < 1e-6:
        return np.zeros(arr.shape, dtype=np.float32)
    table = np.arange(65536, dtype=np.float32)
    table = (table - lo) / (hi - lo)
    np.clip(table, 0.0, 1.0, out=table)
    if is_phase:
        np.power(table, 0.6, out=table)
    # C-contiguous whatever the input's layout, as the per-pixel plane is.
    return np.ascontiguousarray(table[arr])


# ── Colour compositing ───────────────────────────────────────────────────────


@dataclass(frozen=True)
class ChannelPaint:
    """How one channel is painted into the composite: a colour, or no tint at all.

    `natural` is not expressible as a colour, which is why this is a record and not
    a string. "Natural" means the channel's own greyscale, and that requires
    bypassing `boost_factor` — which is GLOBAL. The obvious encoding, white at
    `opacity / boost`, is lossy: `boost` may be below 1 (the setting allows 0.1),
    and the alpha it would need is then above 1 and clamps, so the channel silently
    renders dimmer than asked. It would also go stale the moment someone changed the
    boost, which is the status-record-outliving-its-subject shape this repo bans.

    The opacity is still folded into `colour`'s alpha by `_apply_opacity`, for a
    natural channel too — a natural channel at 40% is an ordinary thing to want. Only
    the RGB is discarded.
    """

    colour: str
    natural: bool = False
    # How the channel's raw counts become brightness (`_normalise_frame`), read from
    # `movies.channels.<ch>.display_min` / `display_max` / `smooth_px`. The range is
    # (min, max) in raw counts, or None for the per-frame percentile stretch; it is
    # only ever set as a valid pair (`_display_range`).
    display_range: tuple[float, float] | None = None
    smooth_px: float = 0.0
    # `movies.channels.<ch>.paint` / `paint_background`: ``image`` draws
    # the frame's pixels; ``cell`` fills each tracked cell with its reporter mean
    # minus one of `REPORTER_BACKGROUNDS` from the lineage table, through the
    # display range. A channel that cannot be painted per cell is switched back to
    # ``image`` with its reason stated (`_plan_cell_paint`), so ``cell`` here
    # always has its readings.
    mode: str = "image"
    background: str = "gap"
    # `movies.channels.<ch>.range_unit`: ``counts`` (the range above, as
    # typed) or ``percentile``: `display_min` / `display_max` are then percentiles
    # of the experiment's readings, held in `range_percentiles`, and `display_range`
    # stays None until `resolve_display_ranges` turns them into counts, once per run
    # (`_with_resolved_ranges`). `range_note` says why when it could not.
    range_unit: str = "counts"
    range_percentiles: tuple[float, float] | None = None
    range_note: str = ""

    @classmethod
    def coerce(cls, value: Any) -> ChannelPaint:
        """Accept a bare colour string, so a caller that has no opinion needs none."""
        return value if isinstance(value, cls) else cls(str(value))


def _compose_rgb(
    channel_frames: Sequence[tuple[np.ndarray, ChannelPaint | str]],
    boost_factor: float,
) -> np.ndarray:
    """Accumulate false-colour channels into a uint8 BGR frame (OpenCV order).

    A channel's colour may carry alpha (`#RRGGBBAA`, `rgba(…)`), which weights
    that channel alone — the per-channel escape from `boost_factor`, which is
    global and moves every channel at once. `_resolve_active_channels` folds the
    `movies.channels.<name>.opacity` slider into the same alpha, so opacity
    arrives here as part of the colour.

    A `ChannelPaint` with `natural=True` discards the tint AND the boost, leaving
    the channel's own greyscale at its opacity. A bare colour string is accepted
    and means the ordinary tinted, boosted case.
    """
    if not channel_frames:
        return np.zeros((64, 64, 3), dtype=np.uint8)
    h, w = channel_frames[0][0].shape[:2]
    rgb = np.zeros((h, w, 3), dtype=np.float32)
    # A cell-painted channel's unread cells (NaN), in one neutral grey: never
    # tinted or boosted, and the brightest of the channels' ghosts, not their sum,
    # so two reporters painting the same masks do not double it.
    ghost: np.ndarray | None = None
    for frame, raw in channel_frames:
        paint = ChannelPaint.coerce(raw)
        r, g, b, alpha = colour_rgba(paint.colour, where="movies")
        if alpha <= 0.0:
            continue
        if paint.mode == "cell":
            unread = np.isnan(frame)
            if unread.any():
                frame = np.where(unread, np.float32(0.0), frame)
                layer = unread.astype(np.float32) * np.float32(CELL_GHOST_GREY * alpha)
                ghost = layer if ghost is None else np.maximum(ghost, layer)
        if paint.natural:
            # No tint and NO BOOST: the channel's own greyscale, which is the whole
            # point — `boost_factor` is global, so there is no other way to leave one
            # channel alone while lifting the rest.
            r = g = b = 1.0
            gain = alpha
        else:
            gain = boost_factor * alpha
        fr = frame if frame.ndim == 2 else frame[..., 0]
        fr = np.ascontiguousarray(fr, dtype=np.float32)
        rgb[..., 2] += fr * r * gain  # R
        rgb[..., 1] += fr * g * gain  # G
        rgb[..., 0] += fr * b * gain  # B (OpenCV is BGR)
    if ghost is not None:
        rgb += ghost[..., None]
    np.clip(rgb, 0.0, 1.0, out=rgb)
    return (rgb * 255).astype(np.uint8)


# ── Per-cell reporter paint ───────────────────────────────────────
#
# In expression mode a reporter's image is mostly background and shot noise; the
# quantity lineage measured is each cell's mean minus a background. `cell` paint
# draws that quantity: each tracked cell of the lineage label stack
# (`tracking_strack.h5`, whose labels are track ids) filled with its row's reading
# from the lineage table, keyed exactly as the growth movies key a rate
# (`read_stack_expression`, `label_stack_ids`). Nothing is re-measured from pixels.

#: The grey (0-1, untinted, unboosted, times the channel's opacity) a cell-painted
#: channel draws a cell with no reading in, and every pixel of a frame no lineage
#: table holds.
CELL_GHOST_GREY = 0.22

#: The movie sources whose frames share the lineage masks' geometry (crop/stab
#: applied, as segmentation applied it). The others draw the uncropped frame.
_CELL_PAINT_SOURCES = frozenset({"crop_stab", "crop_stab_denoised", "lif"})

#: The lineage label stack's dataset (`SplitLineage.tracks_h5`): track ids, the
#: namespace the reporter means were taken in (`lineage._add_reporter_columns`).
_CELL_LABEL_KEY = "labels"


@dataclass(frozen=True)
class CellFrame:
    """One frame's cells for a channel painted per cell.

    `labels` is the lineage label plane (track ids, 0 = background), or None when
    no lineage table holds the frame; `values` maps a label to its reporter mean
    minus the background. A label with no entry has no reading.
    """

    labels: np.ndarray | None
    values: Mapping[int, float]


def _paint_cells(
    cells: CellFrame, paint: ChannelPaint, shape: tuple[int, ...]
) -> np.ndarray:
    """A cell-painted channel's plane: each cell's reading through the display range.

    Background is 0; a cell with no reading, and the whole of a frame without a
    lineage table, is NaN (drawn grey by `_compose_rgb`). The range is the
    channel's fixed `display_range`, here in counts above the background, never a
    per-frame stretch.
    """
    if cells.labels is None:
        return np.full(shape[:2], np.nan, dtype=np.float32)
    if paint.display_range is None:  # `_plan_cell_paint` refuses this; never stretch
        raise ValueError("a channel painted per cell needs a display range")
    lo, hi = paint.display_range
    values = cells.values
    # Label 0 takes `lo`, so the background maps to exactly 0 whatever the range.
    plane = paint_labels(
        cells.labels,
        lambda label: lo if label == 0 else values.get(label, np.nan),
        dtype=np.float32,
    )
    plane = (plane - np.float32(lo)) / np.float32(hi - lo)
    np.clip(plane, 0.0, 1.0, out=plane)  # NaN stays NaN
    return plane


def _file_stamp(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return 0


@functools.lru_cache(maxsize=8)
def _stack_readings(
    csv_path: str,
    csv_stamp: int,
    h5_path: str,
    h5_stamp: int,
    channel: str,
    background: str,
) -> tuple[FrameIndex, dict[int, dict[int, float]]]:
    """One lineage directory's readings, ``{stack index: {label: value}}``.

    Cached on the files' mtimes, so the preview reads a table once, not per
    redraw, and a re-run lineage is picked up. Callers must not mutate the result.
    """
    del csv_stamp, h5_stamp  # cache keys only
    fidx = load_frame_index(Path(h5_path))
    by_index: dict[int, dict[int, float]] = {}
    for (label, index), value in read_stack_expression(
        Path(csv_path), channel, background, fidx
    ).items():
        by_index.setdefault(index, {})[label] = value
    return fidx, by_index


class CellPaintSource:
    """One reporter channel's per-cell readings at one position, over every split.

    Each lineage directory (root and splits) brings its label stack and readings;
    an absolute frame number finds the stack holding it. Counts what it could not
    paint, for the log line at the end of a movie.
    """

    def __init__(
        self,
        channel: str,
        background: str,
        stacks: list[tuple[H5Frames, FrameIndex, dict[int, dict[int, float]]]],
        stamp: tuple[int, ...],
    ) -> None:
        self.channel = channel
        self.background = background
        self.stacks = stacks
        self.stamp = stamp
        self.frame_at: dict[int, tuple[int, int]] = {}
        overlap = 0
        for k, (_frames, fidx, _values) in enumerate(stacks):
            assert fidx.frames is not None  # only absolute indices are admitted
            for index, frame in enumerate(fidx.frames.tolist()):
                if int(frame) in self.frame_at:
                    overlap += 1
                    continue
                self.frame_at[int(frame)] = (k, index)
        if overlap:
            # Two lineage directories (a root lineage/ beside a split's, say) claim
            # the same acquisition: the first found is drawn, and that is said.
            logger.warning(
                "%s: %d frame(s) are in more than one lineage directory; each is "
                "painted from the first found.",
                channel,
                overlap,
            )
        self.cells = 0
        self.unread_cells = 0
        self.frames_without_table = 0

    @property
    def shape(self) -> tuple[int, ...]:
        return tuple(self.stacks[0][0].shape[1:])

    def frame(self, frame_no: int) -> CellFrame:
        """The cells and readings at absolute frame `frame_no` (counted)."""
        at = self.frame_at.get(int(frame_no))
        if at is None:
            self.frames_without_table += 1
            return CellFrame(None, {})
        k, index = at
        frames, _fidx, values = self.stacks[k]
        labels = frames[index]
        readings = values.get(index, {})
        ids = np.unique(labels)
        ids = ids[ids > 0]
        self.cells += int(ids.size)
        self.unread_cells += sum(1 for i in ids.tolist() if i not in readings)
        return CellFrame(labels, readings)


def _cell_paint_source(
    config: Mapping[str, Any],
    src_dir: Path,
    pos_name: str,
    ch: str,
    paint: ChannelPaint,
    *,
    tiff_source: str,
    frame_shape: Callable[[], tuple[int, ...]],
) -> CellPaintSource | tuple[str, str]:
    """`ch`'s per-cell readings at `pos_name`, or ``(short, full)`` reasons it has none.

    The one door for whether a channel can be painted per cell, shared by every
    render loop and the preview. Cell paint needs the reporter readout: the
    expression mode on and `ch` one of its reporters, a display range (in counts
    above the background), a movie source in the masks' crop/stab geometry, and a
    lineage table holding the reporter's columns beside an absolutely numbered
    label stack the size of the movie's frame.
    """
    if not fluorescence_is_expression(config):
        return (
            "not expression mode",
            (
                "cell paint draws the reporter readout, which exists only with "
                "acquisition.fluorescence_is_expression on"
            ),
        )
    if ch not in reporter_channels(config):
        return ("not a reporter", f"{ch} is not a reporter channel of this experiment")
    if paint.display_range is None:
        if paint.range_unit == "percentile":
            return (
                "percentile range unresolved",
                (
                    "the display range is set in percentiles of the experiment's cell "
                    "readings and could not be resolved to counts: "
                    + (paint.range_note or "no percentile pair is set")
                ),
            )
        return (
            "no display range",
            (
                "cell paint needs a display range (display_min / display_max, in counts "
                "above the background); it never stretches per frame"
            ),
        )
    if tiff_source not in _CELL_PAINT_SOURCES:
        return (
            "source not crop/stab",
            (
                f"the lineage masks are in crop/stab geometry and the movie source "
                f"{tiff_source!r} is not; use crop_stab, crop_stab_denoised or lif"
            ),
        )
    import pandas as pd

    stacks: list[tuple[H5Frames, FrameIndex, dict[int, dict[int, float]]]] = []
    stamp: list[int] = []
    why: tuple[str, str] = (
        "no reporter table",
        (
            f"no lineage table at {pos_name} holds {ch}'s reporter columns; run lineage "
            "with the expression mode on"
        ),
    )
    tracking_root = src_dir / TRACKING_DIR_NAME
    for lineage_ch in growth_channels(config):
        for lin in channel_lineages(tracking_root / pos_name, lineage_ch):
            csv = lin.updated_or_raw()
            try:
                header = pd.read_csv(csv, nrows=0).columns
            except (OSError, ValueError):
                continue
            if missing_reporter_columns(header, [ch]):
                continue
            h5 = lin.tracks_h5
            frames = open_h5_frames(h5, _CELL_LABEL_KEY, dtype=np.int32)
            if frames is None or frames.key != _CELL_LABEL_KEY:
                why = ("no label stack", f"{h5} has no {_CELL_LABEL_KEY!r} stack")
                continue
            csv_stamp, h5_stamp = _file_stamp(csv), _file_stamp(h5)
            fidx, values = _stack_readings(
                str(csv),
                csv_stamp,
                str(h5),
                h5_stamp,
                ch,
                paint.background,
            )
            if fidx.frames is None or fidx.frames.size != len(frames):
                why = (
                    "frames not absolute",
                    (
                        f"{lin.lineage_dir} records no absolute frame number for each mask "
                        "plane; re-run lineage"
                    ),
                )
                continue
            stacks.append((frames, fidx, values))
            stamp += [csv_stamp, h5_stamp]
    if not stacks:
        return why
    source = CellPaintSource(ch, paint.background, stacks, tuple(stamp))
    want = tuple(frame_shape()[:2])
    if source.shape != want:
        return (
            "mask size differs",
            (
                f"the lineage masks are {source.shape[0]}x{source.shape[1]} px and the "
                f"movie frame is {want[0]}x{want[1]}; the crop/stab rectangles changed "
                "after segmentation, or the source is not the one segmentation read"
            ),
        )
    return source


@dataclass
class _CellPaintPlan:
    """Which channels of one position are painted per cell, and with what.

    `paints` is every channel's paint as drawn: a channel whose `cell` paint was
    refused is drawn as its image, and `refused` holds the short reason that the
    frame names (the full one is logged and, in the preview, a note).
    """

    paints: dict[str, Any]  # a `ChannelPaint`, or the caller's bare colour string
    sources: dict[str, CellPaintSource]
    refused: dict[str, str]

    def cells(self, ch: str, frame_no: int) -> CellFrame | None:
        source = self.sources.get(ch)
        return source.frame(frame_no) if source is not None else None

    def note(self, frame_no: int) -> str | None:
        """What the frame says about its cell-painted channels, or None."""
        parts = [
            f"{ch}: no lineage table"
            if frame_no not in source.frame_at
            else f"{ch} cells: mean - {source.background} background"
            + _range_caption(self.paints.get(ch))
            for ch, source in self.sources.items()
        ]
        parts += [
            f"{ch}: cell paint refused ({why})" for ch, why in self.refused.items()
        ]
        return "; ".join(parts) or None

    def note_kwargs(self, frame_no: int) -> dict[str, str]:
        """``{"note": …}`` for `_make_padded_frame`, empty when there is nothing to say."""
        note = self.note(frame_no)
        return {"note": note} if note else {}

    def log_counts(self, pos_name: str) -> None:
        for ch, source in self.sources.items():
            if source.unread_cells or source.frames_without_table:
                logger.warning(
                    "%s %s cell paint: %d of %d cell-frames had no reading and %d "
                    "frame(s) no lineage table; drawn grey.",
                    pos_name,
                    ch,
                    source.unread_cells,
                    source.cells,
                    source.frames_without_table,
                )


def _plan_cell_paint(
    config: Mapping[str, Any] | None,
    src_dir: Path,
    pos_name: str,
    channels: Sequence[tuple[str, ChannelPaint | str]],
    *,
    tiff_source: str,
    frame_shape: Callable[[], tuple[int, ...]],
    notes: list[str] | None = None,
) -> _CellPaintPlan:
    """Resolve each `cell`-painted channel of a position to its readings, or refuse it.

    A refused channel is drawn as its image, and says so on every frame and in the
    log (and in `notes`, for the preview): never a silent fallback. Without a
    `cell` channel this is the identity.
    """
    # A bare colour string (a caller with no opinion) is an image paint, kept as is.
    paints: dict[str, Any] = {ch: paint for ch, paint in channels}
    sources: dict[str, CellPaintSource] = {}
    refused: dict[str, str] = {}
    for ch, raw in channels:
        paint = ChannelPaint.coerce(raw)
        if paint.mode != "cell":
            continue
        got = (
            _cell_paint_source(
                config,
                src_dir,
                pos_name,
                ch,
                paint,
                tiff_source=tiff_source,
                frame_shape=frame_shape,
            )
            if config is not None
            else ("no config", "cell paint needs the experiment config")
        )
        if isinstance(got, CellPaintSource):
            sources[ch] = got
            continue
        short, full = got
        logger.warning(
            "%s %s: cell paint refused, drawing the image: %s.", pos_name, ch, full
        )
        if notes is not None:
            notes.append(f"{ch}: cell paint refused, drawing the image: {full}.")
        refused[ch] = short
        # Drawn as its image: the per-frame stretch, never the range, which under
        # `cell` is in counts ABOVE the background and would saturate raw pixels.
        paints[ch] = dataclasses.replace(paint, mode="image", display_range=None)
    return _CellPaintPlan(paints, sources, refused)


# ── A display range in percentiles of the experiment ──────────────
#
# A range typed in counts needs the counts known first, and nothing on the page
# said what they were, or even their unit. `range_unit: percentile` takes the
# min and max as percentiles of the experiment's own readings instead, and turns
# them into counts ONCE, on the driver, over every position the run renders, so
# the mapping is still one fixed range for every frame and position. The run and
# the preview call the same `resolve_display_ranges`.

#: Frames read per position, evenly spaced over its listing, to sample an
#: image-painted channel's pixels.
IMAGE_RANGE_FRAMES = 8
#: Pixels kept from each sampled frame (a regular stride over the cropped, blurred
#: plane), so a large frame does not outweigh the others or fill the memory.
IMAGE_RANGE_PIXELS_PER_FRAME = 20_000
#: Readings kept per channel at most (a regular stride over all of them); a cell
#: paint usually holds fewer, and every one is used.
RANGE_MAX_READINGS = 2_000_000
#: Bins of the preview's histogram, log-spaced over the positive readings.
RANGE_HISTOGRAM_BINS = 48
#: Steps of the quantile table the preview sends beside the histogram:
#: the reading at every 100 / RANGE_QUANTILE_STEPS percent, so dragging a range
#: line in percentile mode sets the percentile of the experiment's own readings
#: at 0.1 % resolution, not an estimate from the histogram's bins.
RANGE_QUANTILE_STEPS = 1000
#: Readings held between preview requests: one entry per channel's settings and
#: inputs, so a new percentile re-reads nothing.
_RANGE_CACHE_MAX = 4
_RANGE_READINGS: OrderedDict[tuple[Any, ...], tuple[np.ndarray, str, str]] = (
    OrderedDict()
)


@dataclass(frozen=True)
class ResolvedRange:
    """One fluorescence channel's display range over the experiment's readings.

    `counts` is the (min, max) the movie maps to black and full colour, or None
    when a range in percentiles could not be resolved (`reason` says why). For a
    channel whose range is typed in counts it is that range, as typed. `edges` and
    `bins` are the histogram of the positive readings (log-spaced edges, counts per
    bin), filled only when asked for (the preview); `nonpositive` counts the
    readings at or below 0, which a log axis cannot show.
    """

    channel: str
    unit: str
    mode: str
    background: str | None
    percentiles: tuple[float, float] | None
    counts: tuple[float, float] | None
    readings: int
    nonpositive: int
    sampled: str
    reason: str = ""
    edges: tuple[float, ...] = ()
    bins: tuple[int, ...] = ()
    #: The reading at each of `RANGE_QUANTILE_STEPS` + 1 evenly spaced percentiles
    #: (0 to 100), the preview only: what a dragged line's percentile is read off.
    quantiles: tuple[float, ...] = ()


def _stride_sample(values: np.ndarray, most: int) -> np.ndarray:
    """At most `most` of `values`, by a regular stride (deterministic, no RNG)."""
    if values.size <= most:
        return values
    step = int(np.ceil(values.size / most))
    return values[::step]


def _sample_frames(frames: Sequence[int], n: int) -> list[int]:
    """`n` frames evenly spaced over `frames` (all of them when there are fewer)."""
    if len(frames) <= n:
        return list(frames)
    picks = np.linspace(0, len(frames) - 1, n).round().astype(int)
    return [frames[i] for i in sorted(set(picks.tolist()))]


def _image_source(tiff_source: str) -> str:
    """The TIFF source an image paint's pixels are sampled from: a LIF-direct
    movie's equivalent export, as the preview reads it."""
    if tiff_source.startswith("lif"):
        return _LIF_PREVIEW_EQUIVALENT.get(tiff_source, "raw")
    return tiff_source


def _cell_range_readings(
    config: Mapping[str, Any],
    src_dir: Path,
    ch: str,
    background: str,
    positions: Sequence[str],
) -> tuple[np.ndarray, str]:
    """Every cell reading of `ch` (mean minus `background`) in the positions' lineage
    tables, every split and frame, through `read_stack_expression`; and what that was."""
    tracking_root = src_dir / TRACKING_DIR_NAME
    chunks: list[np.ndarray] = []
    tables = 0
    for pos in positions:
        for lineage_ch in growth_channels(config):
            for lin in channel_lineages(tracking_root / pos, lineage_ch):
                values = read_stack_expression(lin.updated_or_raw(), ch, background)
                if values:
                    tables += 1
                    chunks.append(
                        np.fromiter(
                            values.values(), dtype=np.float32, count=len(values)
                        )
                    )
    readings = np.concatenate(chunks) if chunks else np.empty(0, np.float32)
    return readings, f"cell readings from {tables} lineage table(s)"


def _image_range_readings(
    config: Mapping[str, Any],
    src_dir: Path,
    ch: str,
    paint: ChannelPaint,
    positions: Sequence[str],
    *,
    tiff_source: str,
    tiff_dir: str,
    denoised_root: Path | None,
    channels: Sequence[tuple[str, Any]],
) -> tuple[np.ndarray, str]:
    """A sample of `ch`'s pixels as the movie draws them: `IMAGE_RANGE_FRAMES` frames
    per position, crop/stab and `smooth_px` applied as the renderer applies them,
    `IMAGE_RANGE_PIXELS_PER_FRAME` pixels kept of each; and what that was.

    ``channels`` are the run's (`_resolve_active_channels`): a position the render
    refuses for any channel it draws there is not sampled."""
    source = _image_source(tiff_source)
    chunks: list[np.ndarray] = []
    frames_read = 0
    for pos in positions:
        drawn = [name for name, _ in _position_channels(config, pos, list(channels))]
        if ch not in drawn:
            continue  # the sheet declares the channel absent here: not drawn
        maps = _position_frame_maps(
            src_dir,
            pos,
            [(ch, paint)],
            source,
            tiff_dir,
            denoised_root,
            config=config,
        )
        if not maps:
            continue
        _ch, _paint, ch_dir, fmap = maps[0]
        applier = None
        if source in _APPLIES_CROP_STAB:
            # A position the render refuses is never drawn, so never sampled: the
            # render's own question, its measured frame and EVERY channel it draws
            # there included ([INV-06] at use, a hand-edited angle that is no angle
            # among them; a denoised set of any of them cut under other
            # geometry than now). Asked on the driver, it
            # must not raise.
            if (
                _movie_geometry_refusal(
                    config,
                    pos,
                    src_dir=src_dir,
                    tiff_dir=tiff_dir,
                    denoised_root=denoised_root if source in _READS_DENOISED else None,
                    channels=drawn,
                )
                is not None
            ):
                continue
            if not _is_denoised_dir(ch_dir):
                applier, _warning = _build_position_crop_stab_applier(
                    pos,
                    config,
                    source_dir=src_dir,
                    tiff_dir=tiff_dir,
                )
        for frame in _sample_frames(sorted(fmap.by_frame), IMAGE_RANGE_FRAMES):
            arr = _load_tiff(fmap.by_frame[frame], fmap.restore_contrast)
            if applier is not None:
                arr = applier(arr, fmap.applier_frame(frame))
            img = np.ascontiguousarray(arr, dtype=np.float32)
            if paint.smooth_px > 0:
                img = _smooth_plane(img, paint.smooth_px)
            chunks.append(_stride_sample(img.ravel(), IMAGE_RANGE_PIXELS_PER_FRAME))
            frames_read += 1
    readings = np.concatenate(chunks) if chunks else np.empty(0, np.float32)
    return readings, f"pixels of {frames_read} frame(s)"


def _range_inputs_stamp(
    config: Mapping[str, Any],
    src_dir: Path,
    ch: str,
    paint: ChannelPaint,
    positions: Sequence[str],
    *,
    tiff_source: str,
    tiff_dir: str,
    denoised_root: Path | None,
    channels: Sequence[tuple[str, Any]],
) -> tuple[Any, ...]:
    """What would change a channel's readings, for the preview's cache: the files'
    and directories' mtimes, and the crop/stab signature, per position; and what
    would move the render's refusal of a position (`_image_range_readings`): the
    crop/stab section and, read from the denoised set, every drawn channel's set."""
    stamp: list[Any] = []
    if paint.mode == "cell":
        tracking_root = src_dir / TRACKING_DIR_NAME
        for pos in positions:
            for lineage_ch in growth_channels(config):
                for lin in channel_lineages(tracking_root / pos, lineage_ch):
                    csv = lin.updated_or_raw()
                    stamp.append((str(csv), _file_stamp(csv)))
        return tuple(stamp)
    source = _image_source(tiff_source)
    if source in _APPLIES_CROP_STAB:
        # Any rect, turn or chamber edited moves the refusal (a sibling's crop
        # among them), and a rerun denoising of a sibling channel moves its record.
        stamp.append(
            json.dumps(
                _section(config, "crop_stabilisation"),
                sort_keys=True,
                default=str,
            )
        )
    names = [name for name, _ in channels] or [ch]
    for pos in positions:
        if source in _READS_DENOISED:
            where = (denoised_root / pos / ch) if denoised_root is not None else None
            siblings = tuple(
                _file_stamp(denoised_root / pos / name)
                for name in names
                if denoised_root is not None and name != ch
            )
        else:
            # chamber-source-exempt: the stamp of the dir `_resolve_channel_dir` reads
            where = Path(src_dir) / tiff_dir / source_position(config, pos) / ch
            siblings = ()
        stamp.append(
            (
                str(where),
                _file_stamp(where) if where is not None else 0,
                _crop_signature(config, pos, src_dir) if source != "raw" else "",
                siblings,
            )
        )
    return tuple(stamp)


def _channel_range_readings(
    config: Mapping[str, Any],
    src_dir: Path,
    ch: str,
    paint: ChannelPaint,
    positions: Sequence[str],
    *,
    tiff_source: str,
    tiff_dir: str,
    denoised_root: Path | None,
    cached: bool,
    channels: Sequence[tuple[str, Any]],
) -> tuple[np.ndarray, str, str]:
    """``(readings, what they are, why there are none)`` for one channel.

    The readings are finite, at most `RANGE_MAX_READINGS`. With `cached` (the
    preview) they are kept between requests on `_range_inputs_stamp`.
    """
    key: tuple[Any, ...] | None = None
    if cached:
        key = (
            str(src_dir),
            ch,
            paint.mode,
            paint.background,
            paint.smooth_px,
            tiff_source,
            tiff_dir,
            str(denoised_root),
            tuple(positions),
            tuple(name for name, _ in channels),
            _range_inputs_stamp(
                config,
                src_dir,
                ch,
                paint,
                positions,
                tiff_source=tiff_source,
                tiff_dir=tiff_dir,
                denoised_root=denoised_root,
                channels=channels,
            ),
        )
        hit = _RANGE_READINGS.get(key)
        if hit is not None:
            _RANGE_READINGS.move_to_end(key)
            return hit
    why = ""
    if paint.mode == "cell":
        readings, sampled = _cell_range_readings(
            config, src_dir, ch, paint.background, positions
        )
        if not readings.size:
            why = (
                f"no lineage table of the experiment's positions holds {ch}'s reporter "
                "readings"
            )
    else:
        readings, sampled = _image_range_readings(
            config,
            src_dir,
            ch,
            paint,
            positions,
            tiff_source=tiff_source,
            tiff_dir=tiff_dir,
            denoised_root=denoised_root,
            channels=channels,
        )
        if not readings.size:
            why = f"no frame of {ch} was found at the experiment's positions"
    readings = _stride_sample(readings[np.isfinite(readings)], RANGE_MAX_READINGS)
    got = (readings, sampled, why)
    if key is not None:
        _RANGE_READINGS[key] = got
        while len(_RANGE_READINGS) > _RANGE_CACHE_MAX:
            _RANGE_READINGS.popitem(last=False)
    return got


def _range_histogram(readings: np.ndarray) -> tuple[tuple[float, ...], tuple[int, ...]]:
    """`RANGE_HISTOGRAM_BINS` log-spaced bins over the positive readings."""
    positive = readings[readings > 0]
    if not positive.size:
        return (), ()
    lo, hi = float(positive.min()), float(positive.max())
    if hi <= lo:
        hi = lo * 1.01 + 1e-6
    edges = np.geomspace(lo, hi, RANGE_HISTOGRAM_BINS + 1)
    bins, _ = np.histogram(positive, bins=edges)
    return tuple(float(e) for e in edges), tuple(int(b) for b in bins)


def resolve_display_ranges(
    config: Mapping[str, Any],
    channels: Sequence[tuple[str, ChannelPaint | str]],
    *,
    positions: Sequence[str],
    src_dir: Path,
    tiff_source: str,
    tiff_dir: str,
    denoised_root: Path | None = None,
    histogram: bool = False,
    cached: bool = False,
) -> dict[str, ResolvedRange]:
    """Each fluorescence channel's display range over the experiment's readings.

    The one door the run and the preview share. A channel whose range is
    in percentiles (`range_unit: percentile`) gets them resolved to counts with
    `np.nanpercentile` over its readings: for a cell paint every cell reading
    (reporter mean minus its paint background) of every lineage table at
    `positions`, every split and frame; for an image paint a sample of the pixels
    the movie draws (`IMAGE_RANGE_FRAMES` frames per position, after crop/stab and
    the blur). No readings, or a max that does not come out above the min, leaves
    it unresolved, with the reason. A LIF-direct image paint is sampled from the
    TIFF export, which holds other counts than the raw file when the export was
    rescaled; it is then left unresolved and says so.

    Args:
        config: The experiment config; the channels' paint settings are read off
            `channels`, the lineage tables and TIFFs are found through it.
        channels: The run's channels and paints (`_resolve_active_channels`); a bare
            colour string and a phase channel are skipped.
        positions: The positions to read (`range_positions`: the experiment's), all
            of them, also for a test run, a subset movie or a preview of one position.
        src_dir: The experiment's source directory (the TIFF and Tracking trees).
        tiff_source: `movies.tiff_source`, as resolved.
        tiff_dir: The resolved TIFF root (`_tiff_root`), as a string.
        denoised_root: The configured denoised set, for ``crop_stab_denoised``.
        histogram: Also resolve every channel whose range is typed in counts, and
            fill each result's histogram (the preview); the run leaves both out.
        cached: Keep the readings between calls, keyed on the inputs' mtimes (the
            preview); the run reads once.
    """
    out: dict[str, ResolvedRange] = {}
    for ch, raw in channels:
        if not isinstance(raw, ChannelPaint) or is_phase_channel(ch):
            continue
        paint = raw
        percentile = paint.range_unit == "percentile"
        if not (percentile or (histogram and paint.display_range is not None)):
            continue
        background = paint.background if paint.mode == "cell" else None
        if percentile and paint.range_percentiles is None:
            out[ch] = ResolvedRange(
                ch,
                paint.range_unit,
                paint.mode,
                background,
                None,
                None,
                0,
                0,
                "",
                reason="no valid percentile pair is set (0 <= min < max <= 100)",
            )
            continue
        if (
            percentile
            and paint.mode != "cell"
            and tiff_source.startswith("lif")
            and any(
                _export_rescaled_counts(
                    config, Path(src_dir) / tiff_dir, source_position(config, p), [ch]
                )
                for p in positions
            )
        ):
            out[ch] = ResolvedRange(
                ch,
                paint.range_unit,
                paint.mode,
                background,
                paint.range_percentiles,
                None,
                0,
                0,
                "",
                reason=(
                    "the movie reads the raw file, and the TIFF export its pixels "
                    "would be sampled from was rescaled (digitizer bits or contrast), "
                    "so its counts are not the raw file's"
                ),
            )
            continue
        readings, sampled, why = _channel_range_readings(
            config,
            src_dir,
            ch,
            paint,
            positions,
            tiff_source=tiff_source,
            tiff_dir=tiff_dir,
            denoised_root=denoised_root,
            cached=cached,
            channels=channels,
        )
        counts: tuple[float, float] | None = paint.display_range
        reason = ""
        if percentile:
            counts = None
            assert paint.range_percentiles is not None
            if readings.size:
                lo, hi = (
                    float(v)
                    for v in np.nanpercentile(readings, list(paint.range_percentiles))
                )
                if hi > lo:
                    counts = (lo, hi)
                else:
                    reason = (
                        f"the {_ordinal(paint.range_percentiles[0])} and "
                        f"{_ordinal(paint.range_percentiles[1])} percentiles are both "
                        f"{_format_count(lo)} counts; a range needs its max above its min"
                    )
            else:
                reason = why or "no readings"
        edges, bins = _range_histogram(readings) if histogram else ((), ())
        quantiles: tuple[float, ...] = ()
        if histogram and readings.size:
            quantiles = tuple(
                float(v)
                for v in np.nanpercentile(
                    readings, np.linspace(0.0, 100.0, RANGE_QUANTILE_STEPS + 1)
                )
            )
        out[ch] = ResolvedRange(
            ch,
            paint.range_unit,
            paint.mode,
            background,
            paint.range_percentiles if percentile else None,
            counts,
            int(readings.size),
            int(np.count_nonzero(readings <= 0)),
            sampled,
            reason=reason,
            edges=edges,
            bins=bins,
            quantiles=quantiles,
        )
    return out


def _with_resolved_ranges(
    channels: Sequence[tuple[str, Any]],
    resolved: Mapping[str, ResolvedRange],
) -> list[tuple[str, Any]]:
    """`channels` with each percentile range replaced by the counts it resolved to,
    or left unset with the reason (`range_note`) when it did not resolve."""
    out: list[tuple[str, Any]] = []
    for ch, paint in channels:
        if isinstance(paint, ChannelPaint) and paint.range_unit == "percentile":
            got = resolved.get(ch)
            paint = replace(
                paint,
                display_range=got.counts if got is not None else None,
                range_note=(got.reason if got is not None else "not resolved"),
            )
        out.append((ch, paint))
    return out


def _format_count(value: float) -> str:
    """A count for a caption: whole with thousands separators from 10 up, else two
    significant digits."""
    return f"{value:,.0f}" if abs(value) >= 10 else f"{value:.2g}"


def _ordinal(p: float) -> str:
    """``99`` -> ``99th``, ``1`` -> ``1st``, ``99.9`` -> ``99.9th``."""
    if float(p).is_integer():
        n = int(p)
        suffix = (
            "th"
            if n % 100 in (11, 12, 13)
            else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
        )
        return f"{n}{suffix}"
    return f"{p:g}th"


def _range_caption(paint: Any) -> str:
    """``", range 189-2,627 counts (99th-99.9th pct)"`` for a channel's fixed range,
    or ``""`` when it has none: the unit and the counts, said on the frame."""
    if not isinstance(paint, ChannelPaint) or paint.display_range is None:
        return ""
    lo, hi = paint.display_range
    joint = "-" if lo >= 0 else " to "
    text = f", range {_format_count(lo)}{joint}{_format_count(hi)} counts"
    if paint.range_unit == "percentile" and paint.range_percentiles is not None:
        a, b = paint.range_percentiles
        text += f" ({_ordinal(a)}-{_ordinal(b)} pct)"
    return text


def _range_log_line(resolved: ResolvedRange) -> str:
    """The run's line for one channel's resolved (or unresolved) range."""
    what = (
        f"counts above the {resolved.background} background"
        if resolved.mode == "cell"
        else "raw counts"
    )
    if resolved.counts is None:
        fallback = (
            "cell paint is refused and the channel drawn as its image"
            if resolved.mode == "cell"
            else "each frame is stretched on its own"
        )
        return (
            f"movies: {resolved.channel} range in percentiles could not be resolved "
            f"({resolved.reason}); {fallback}."
        )
    lo, hi = resolved.counts
    pct = resolved.percentiles or (0.0, 0.0)
    return (
        f"movies: {resolved.channel} range = {_format_count(lo)} to "
        f"{_format_count(hi)} {what} (the {_ordinal(pct[0])} and {_ordinal(pct[1])} "
        f"percentiles of {resolved.readings:,} readings: {resolved.sampled})."
    )


def _range_record(resolved: ResolvedRange) -> dict[str, Any]:
    """One channel's range as the stage report's ``details.display_ranges`` holds it."""
    return {
        "unit": resolved.unit,
        "paint": resolved.mode,
        "background": resolved.background,
        "percentiles": list(resolved.percentiles) if resolved.percentiles else None,
        "counts": list(resolved.counts) if resolved.counts else None,
        "readings": resolved.readings,
        "sampled": resolved.sampled,
        **({"reason": resolved.reason} if resolved.reason else {}),
    }


# ── Preview (the webapp Movies tab) ──────────────────────────────────────────

# The preview must match the movie. It goes through the renderer's own doors
# (`_resolve_active_channels`, `_build_position_crop_stab_applier`, `_normalise_frame`,
# `_compose_rgb`) and reimplements none of them. Do not reuse
# `webapp/server._normalize_for_png`: its stretch and colourmap are not the renderer's.
#
# Reading and normalising a frame is the slow half and does not depend on colour, alpha
# or boost. That half is cached, and only the composite runs again per edit.

#: A LIF-direct source previews from the exported TIFFs through the equivalent
#: transform chain — `_resolve_channel_dir` only ever distinguishes "apply the
#: crop/stab sidecar" from "prefer denoised", which is the same question either way.
_LIF_PREVIEW_EQUIVALENT = {
    "lif_no_crop_stab": "raw",
    "lif": "crop_stab",
}

PREVIEW_MAX_SIDE = 768
#: Normalised planes held between requests. One entry is one (position, frame,
#: channel, source, crop signature); a three-channel preview is three entries, so
#: this holds ~8 frames' worth — enough to scrub a few frames without re-reading.
_PREVIEW_CACHE_MAX = 24
_PREVIEW_PLANES: OrderedDict[
    tuple[Any, ...], tuple[np.ndarray, ChannelCounts | None]
] = OrderedDict()
#: A frame's size after crop/stab, which a cell-painted channel's masks must match.
_PREVIEW_SHAPES: OrderedDict[tuple[Any, ...], tuple[int, ...]] = OrderedDict()


@dataclass(frozen=True)
class MoviePreview:
    """One composited preview frame, plus what it took to make it.

    `channels` is what `_resolve_active_channels` actually decided, effective
    colours included — so the panel can state the phase-off default and the
    metadata-detected preset rather than leaving the user to run a movie to find
    out. `notes` carries every reason something was skipped; a preview that
    silently drops a channel is the failure this whole block is written against.
    """

    image_bgr: np.ndarray
    frame_number: int
    channels: tuple[tuple[str, ChannelPaint], ...]
    frame_numbers: tuple[int, ...]
    notes: tuple[str, ...]
    # The previewed frame's raw counts per fluorescence channel, so a display range
    # can be chosen in the units it is set in.
    counts: tuple[ChannelCounts, ...] = ()
    # Each fluorescence channel with a range: the experiment-wide readings'
    # histogram and the counts the range maps, as the run resolves them.
    ranges: tuple[ResolvedRange, ...] = ()


@dataclass(frozen=True)
class ChannelCounts:
    """One fluorescence channel's counts on the previewed frame (after crop/stab).

    Taken on the values the display range is applied to — after `smooth_px` — so
    the numbers read straight into `display_min` / `display_max`. A low percentile
    of a frame is not the background in general (it moves with how much of the
    frame the cells cover), which is why these are shown, never written.
    """

    channel: str
    p1: float
    median: float
    p99_9: float
    # For a channel painted per cell: the background its readings are above (the
    # numbers are then the frame's cell readings, in the units its range is set in
    # in that mode), and how many of the frame's cells have no reading.
    background: str | None = None
    unread: int = 0


def _cell_counts(ch: str, cells: CellFrame, background: str) -> ChannelCounts | None:
    """`ChannelCounts` of one frame's cell readings (mean minus background)."""
    if cells.labels is None:
        return None
    ids = np.unique(cells.labels)
    ids = ids[ids > 0].tolist()
    readings = [cells.values[i] for i in ids if i in cells.values]
    if not readings:
        return None
    p1, median, p99_9 = (float(v) for v in np.percentile(readings, [1.0, 50.0, 99.9]))
    return ChannelCounts(ch, p1, median, p99_9, background, len(ids) - len(readings))


def _export_rescaled_counts(
    config: Mapping[str, Any], tiff_root: Path, pos_name: str, channels: Iterable[str]
) -> bool:
    """Whether the frames read from the TIFFs of ``channels`` hold other counts
    than the raw file.

    bio2tiff converts a non-16-bit digitizer and may stretch contrast; either moves
    the counts a display range is set in. The bits through bio2tiff's own resolver,
    the stretch from the export's record of the TIFFs on disk (`export_was_raw`),
    never the setting, which does nothing to an export already written. A raw export
    outside expression mode is stretched again on read (`restore_export_contrast`),
    so its frames are not raw counts either.
    """
    bits, _apply_contrast = export_settings(config)
    return bits != "16" or not all(
        export_was_raw(tiff_root, pos_name, ch)
        and not restore_export_contrast(config, tiff_root, pos_name, ch)
        for ch in channels
    )


def _channel_counts(ch: str, arr: np.ndarray, paint: ChannelPaint) -> ChannelCounts:
    """`ChannelCounts` for one cropped frame, after the channel's blur."""
    img = np.ascontiguousarray(arr, dtype=np.float32)
    if paint.smooth_px > 0:
        img = _smooth_plane(img, paint.smooth_px)
    p1, median, p99_9 = (float(v) for v in np.percentile(img, [1.0, 50.0, 99.9]))
    return ChannelCounts(ch, p1, median, p99_9)


def _preview_plane(
    key: tuple[Any, ...],
    load: Callable[[], tuple[np.ndarray, ChannelCounts | None]],
) -> tuple[np.ndarray, ChannelCounts | None]:
    """The cached half: a normalised, preview-sized plane for one channel frame,
    with the frame's counts for a fluorescence channel (None for phase).

    A hand-rolled LRU rather than `functools.lru_cache` because the crop/stab
    applier is a closure over the config and cannot be a cache key — what goes in
    the key is the SIGNATURE of the rects and the sidecar's mtime, so editing a
    crop rectangle invalidates the plane it would change.
    """
    cached = _PREVIEW_PLANES.get(key)
    if cached is not None:
        _PREVIEW_PLANES.move_to_end(key)
        return cached
    plane = load()
    _PREVIEW_PLANES[key] = plane
    while len(_PREVIEW_PLANES) > _PREVIEW_CACHE_MAX:
        _PREVIEW_PLANES.popitem(last=False)
    return plane


def _clear_preview_cache() -> None:
    """Drop every cached plane and listing. For tests, and a source dir change."""
    _PREVIEW_PLANES.clear()
    _PREVIEW_SHAPES.clear()
    _RANGE_READINGS.clear()
    _stack_readings.cache_clear()
    _preview_listing_cached.cache_clear()
    _preview_channel_dir_cached.cache_clear()


def _crop_signature(config: Mapping[str, Any], pos_name: str, src_dir: Path) -> str:
    """What about the crop/stab settings would change a plane's pixels.

    The rects come from the config, but the stabilisation SHIFTS come from a
    sidecar the crop stage writes, so its mtime is part of the signature — without
    it, re-running stabilisation would leave the preview showing the old alignment.
    """
    roi = _crop_roi_from_config(config, pos_name)
    sidecar = _stab_sidecar_path(_tiff_root(config, src_dir), pos_name)
    try:
        stamp = sidecar.stat().st_mtime_ns
    except OSError:
        stamp = 0
    # The image's turn, only when turned so an unturned key is unchanged;
    # an angle that is no angle keys as its refusal, never raises.
    turn = _rotation_record(config, pos_name)
    rotation = turn.get("rotation_deg", turn.get("rotation_refused"))
    return f"{roi!r}|{stamp}" + (f"|rot={rotation!r}" if rotation else "")


def _preview_resize(plane: np.ndarray, max_side: int) -> np.ndarray:
    """Downscale a normalised plane so the composite stays a few milliseconds.

    Done AFTER `_normalise_frame`, never before: the percentiles it takes are the
    contrast the movie will have, and taking them on a downscaled image would make
    the preview a picture of a slightly different stretch.
    """
    h, w = plane.shape[:2]
    longest = max(h, w)
    if longest <= max_side:
        return plane
    import cv2

    scale = max_side / float(longest)
    return cv2.resize(
        plane,
        (max(1, round(w * scale)), max(1, round(h * scale))),
        interpolation=cv2.INTER_AREA,
    )


def _preview_channel_maps(
    config: Mapping[str, Any],
    pos_name: str,
    *,
    src_dir: Path,
    tiff_source: str,
    tiff_dir: str,
    active_channels: list[tuple[str, ChannelPaint]] | None = None,
) -> tuple[list[tuple[str, ChannelPaint, Path, _FrameMap, int]], list[str]]:
    """The renderer's own channel resolution, with every skip NAMED.

    LIF-direct sources are previewed from the exported TIFFs and say so: `raw` and
    `lif_no_crop_stab` are the same pixels by construction, and the crop/stab and
    denoise chains are shared, so the preview is honest — but reading the raw
    acquisition per slider drag is not, and the label is what stops the difference
    being silent.
    """
    notes: list[str] = []
    effective_source = tiff_source
    if tiff_source.startswith("lif"):
        effective_source = _LIF_PREVIEW_EQUIVALENT.get(tiff_source, "raw")
        notes.append(
            "Previewed from the exported TIFFs — the movie reads the .lif/.nd2 "
            "directly, which is the same image through the same transform chain."
        )
    maps: list[tuple[str, ChannelPaint, Path, _FrameMap, int]] = []
    # The configured denoised set, as a path (no I/O): the cache below keys on it.
    denoised_dir = (
        str(configured_denoised_dir(config, src_dir))
        if effective_source in _READS_DENOISED
        else ""
    )
    # The renderer's per-position door, styles included: the preview used to read
    # the global preset alone and showed green where the movie drew the sheet's
    # role colour.
    for ch, colour in _position_render_channels(
        config,
        pos_name,
        active_channels
        if active_channels is not None
        else _resolve_active_channels(config),
        _movie_position_styles(config, src_dir),
    ):
        ch_dir = _preview_channel_dir(
            src_dir,
            pos_name,
            ch,
            tiff_source=effective_source,
            tiff_dir=tiff_dir,
            denoised_dir=denoised_dir,
            raw_pos=source_position(config, pos_name),
        )
        if ch_dir is None:
            notes.append(f"{ch}: no images for this position under {effective_source}.")
            continue
        files, dir_stamp = _preview_listing(ch_dir)
        if not files:
            notes.append(f"{ch}: no frames in {ch_dir.name}.")
            continue
        maps.append(
            (
                ch,
                colour,
                ch_dir,
                replace(
                    _frame_map(list(files), where=f"{pos_name}/{ch}"),
                    restore_contrast=_restores_contrast(config, ch_dir),
                ),
                dir_stamp,
            )
        )
    return maps, notes


@functools.lru_cache(maxsize=64)
def _preview_channel_dir_cached(
    src_dir_str: str,
    pos_name: str,
    channel: str,
    tiff_source: str,
    tiff_dir: str,
    denoised_dir: str,
    _pos_mtime: int,
    _denoised_mtime: int,
    raw_pos: str,
) -> Path | None:
    root = Path(denoised_dir) if denoised_dir else None
    return _resolve_channel_dir(
        Path(src_dir_str),
        pos_name,
        channel,
        tiff_source=tiff_source,
        tiff_dir=tiff_dir,
        denoised_root=root if root is not None and root.is_dir() else None,
        raw_pos=raw_pos,
    )


def _preview_channel_dir(
    src_dir: Path,
    pos_name: str,
    channel: str,
    *,
    tiff_source: str,
    tiff_dir: str,
    denoised_dir: str = "",
    raw_pos: str | None = None,
) -> Path | None:
    """`_resolve_channel_dir`'s ANSWER, cached — the same function, not a second one.

    `_find_raw_channel_dir` and `_find_denoised_channel_dir` test a candidate by
    LISTING it, which over CIFS is 30 ms per channel and dominated a warm redraw
    (profiled 2026-09-18: 1.03 s of a 1.13 s ten-redraw run, all of it `iterdir`).
    Two mtimes invalidate it, between them covering every way the answer can move:
    the position directory (a channel directory appears) and the denoising output
    root (a denoised tree appears and now wins). New frames INSIDE an already-chosen
    directory do not change the answer — they change the LISTING, which
    `_preview_listing` keys on that directory's own mtime.
    """

    def _stamp(path: Path) -> int:
        try:
            return path.stat().st_mtime_ns
        except OSError:
            return 0

    # A chamber's frames are its source image's (`raw_pos`).
    raw = raw_pos or pos_name
    return _preview_channel_dir_cached(
        str(src_dir),
        pos_name,
        channel,
        tiff_source,
        tiff_dir,
        denoised_dir,
        # chamber-source-exempt: `raw` is the caller's source_position
        _stamp(src_dir / tiff_dir / raw),
        _stamp(src_dir / DENOISED_DIR_NAME),
        raw,
    )


@functools.lru_cache(maxsize=32)
def _preview_listing_cached(ch_dir_str: str, _dir_mtime: int) -> tuple[Path, ...]:
    return tuple(_sorted_tiff_files(Path(ch_dir_str)))


def _preview_listing(ch_dir: Path) -> tuple[tuple[Path, ...], int]:
    """The channel's frame listing, cached on the directory's own mtime.

    This is not an optimisation, it is what makes the panel usable: a listing costs
    0.7-2.4 s cold over CIFS and ~60 ms warm, and WITHOUT this the three listings
    dominated a redraw at 170-210 ms, so dragging a slider still went to the share
    (measured 2026-09-18). Keyed on the directory mtime, which is
    what a bio2tiff re-export bumps — the same invalidation the crop tab's
    `_find_sample_image_cached` uses. The renderer deliberately does NOT share this
    cache: it lists once per run and a cached listing could only be stale.
    """
    try:
        stamp = ch_dir.stat().st_mtime_ns
    except OSError:
        stamp = 0
    return _preview_listing_cached(str(ch_dir), stamp), stamp


def _boost_factor(mv_cfg: Mapping[str, Any]) -> float:
    """`movies.boost_factor`, 1.4 when unset — one reader for the render and the preview."""
    boost = mv_cfg.get("boost_factor")
    return float(boost) if boost is not None else 1.4


def preview_frame(
    config: Mapping[str, Any],
    pos_name: str,
    *,
    frame_number: int | None = None,
    max_side: int = PREVIEW_MAX_SIDE,
) -> MoviePreview:
    """Composite one frame exactly as `movies` would draw it, at preview size.

    `frame_number` defaults to the middle of the timeline rather than the first
    frame: frame 1 of a microfluidics acquisition is very often an empty chamber,
    which is the least useful thing a colour preview could show.

    Raises `ValueError` when there is nothing to draw — the caller turns that into
    a message, because "no preview" with a reason is the point and a blank panel
    is not.

    Args:
        config: The experiment config: the source directory, TIFF root,
            `channels.selected`, the `movies` section and the crop/stab rectangles.
        pos_name: The position to preview (`PosNN`); a chamber previews its whole
            image under a source that applies no crop, as its movie does.
        frame_number: The absolute frame number to draw. One that an enabled channel
            lacks becomes the nearest shared one, with a note. `None` takes the middle.
        max_side: The longest side of the preview in px; a larger frame is downscaled to
            it (default `PREVIEW_MAX_SIDE`, 768).
    """
    # `source_directory`, not `image_source_directory`. The Tiff tree is an output, and
    # under "Work locally" outputs lie in the working directory while the raw
    # acquisition stays at the origin. `run()` uses the image directory only for the
    # LIF-direct modes, which the preview does not take (see `_preview_channel_maps`).
    #
    # `pos_name` becomes the name the movie draws: a chamber's image under an uncropped
    # source.
    asked_name, pos_name = pos_name, _movie_names(config, [pos_name])[0]
    src_dir_str = source_directory(config)
    if not src_dir_str:
        raise ValueError("source_directory is not set.")
    src_dir = Path(src_dir_str).expanduser()
    mv_cfg = _section(config, "movies")
    tiff_source = _tiff_source(mv_cfg)
    # The resolved root (`_tiff_root`: `paths.tiff_directory`, `~` expanded, absolute
    # kept), as a string every `src_dir / tiff_dir` join below reaches unchanged.
    tiff_dir = str(_tiff_root(config, src_dir))

    active = _resolve_active_channels(config)
    if not active:
        # Distinguished from the case below deliberately: "no channel is enabled"
        # and "the enabled channels have no images" are different problems with
        # different fixes, and one message for both sends the reader to the wrong one.
        raise ValueError("No channel is enabled — tick one to preview.")

    range_denoised: Path | None = None
    if _image_source(tiff_source) in _READS_DENOISED:
        candidate = configured_denoised_dir(config, src_dir)
        range_denoised = candidate if candidate.is_dir() else None
    # The render's refusal, asked first as the render asks it: a position whose
    # crop/stab the movie refuses ([INV-06] at use: overlapping rects, a rect
    # outside the frame, a turn with no crop), or whose denoised set was cut under
    # other geometry than now, is never previewed. A
    # LIF-direct movie applies the rects too, and is previewed from the export.
    if _image_source(tiff_source) in _APPLIES_CROP_STAB:
        refusal = _movie_geometry_refusal(
            config,
            pos_name,
            src_dir=src_dir,
            tiff_dir=tiff_dir,
            denoised_root=range_denoised,
            channels=[ch for ch, _ in _position_channels(config, pos_name, active)],
        )
        if refusal is not None:
            raise ValueError(refusal)

    # The run's own resolution of each range over the experiment: every analysed
    # position (`range_positions`), not the one previewed, so the preview maps
    # the same counts the movie will. Readings are cached; a
    # new percentile re-reads nothing.
    ranges = resolve_display_ranges(
        config,
        active,
        positions=range_positions(config) or [pos_name],
        src_dir=src_dir,
        tiff_source=tiff_source,
        tiff_dir=tiff_dir,
        denoised_root=range_denoised,
        histogram=True,
        cached=True,
    )
    active = _with_resolved_ranges(active, ranges)
    unresolved = [
        f"{r.channel}: the range in percentiles could not be resolved ({r.reason}); "
        + (
            "cell paint is refused."
            if r.mode == "cell"
            else "each frame is stretched on its own."
        )
        for r in ranges.values()
        if r.unit == "percentile" and r.counts is None
    ]

    maps, notes = _preview_channel_maps(
        config,
        pos_name,
        src_dir=src_dir,
        tiff_source=tiff_source,
        tiff_dir=tiff_dir,
        active_channels=active,
    )
    if not maps:
        raise ValueError(
            f"{pos_name}: no enabled channel has images yet"
            + (f" ({notes[-1]})" if notes else ".")
        )
    # The timeline a movie would draw: frames EVERY active channel holds. A
    # composite never mixes acquisition times, so the preview must not either.
    common = set(maps[0][3].by_frame)
    for _, _, _, fmap, _ in maps[1:]:
        common &= set(fmap.by_frame)
    timeline = sorted(common)
    if not timeline:
        raise ValueError(
            f"{pos_name}: the selected channels share no frame number, so no "
            "composite exists to preview."
        )
    notes += unresolved
    if pos_name != asked_name:
        notes.append(
            f"This source applies no crop, so the movie shows the whole image: one "
            f"movie, {pos_name}, for all its chambers."
        )
    if frame_number is None or frame_number not in common:
        if frame_number is not None:
            notes.append(
                f"Frame {frame_number} is not in every channel — showing the nearest."
            )
            frame_number = min(timeline, key=lambda f: abs(f - frame_number))
        else:
            frame_number = timeline[len(timeline) // 2]

    ranged = [ch for ch, paint, _, _, _ in maps if paint.display_range is not None]
    if (
        tiff_source.startswith("lif")
        and ranged
        and _export_rescaled_counts(config, Path(tiff_dir), pos_name, ranged)
    ):
        # A display range is in raw counts. The preview reads the exported TIFFs,
        # which equal the raw file's counts only for a 16-bit export with no contrast
        # stretch, so here its counts and look are not the LIF movie's.
        notes.append(
            "The display range is in raw counts, but this preview reads the "
            "exported TIFFs, which were rescaled: its counts and look differ from "
            "the movie made from the raw file."
        )
    applier: Callable[[np.ndarray, int], np.ndarray] | None = None
    if tiff_source in {"crop_stab", "crop_stab_denoised", "lif"}:
        applier, warning = _build_position_crop_stab_applier(
            pos_name, config, source_dir=src_dir, tiff_dir=tiff_dir
        )
        if warning:
            notes.append(f"{pos_name}: {warning}")
    crop_sig = (
        _crop_signature(config, pos_name, src_dir) if applier is not None else "none"
    )

    def _applier_for(ch_dir: Path) -> Callable[[np.ndarray, int], np.ndarray] | None:
        return (
            applier if (applier is not None and not _is_denoised_dir(ch_dir)) else None
        )

    def _frame_shape(ch: str) -> tuple[int, ...]:
        _c, _p, ch_dir, fmap, dir_stamp = next(m for m in maps if m[0] == ch)
        ch_applier = _applier_for(ch_dir)
        path = fmap.by_frame[frame_number]
        # Cached like the planes, so a redraw does not re-read the frame for it.
        key = (str(path), dir_stamp, crop_sig if ch_applier else "none")
        if key not in _PREVIEW_SHAPES:
            arr = _load_tiff(path, fmap.restore_contrast)
            if ch_applier is not None:
                arr = ch_applier(arr, fmap.applier_frame(frame_number))
            _PREVIEW_SHAPES[key] = tuple(arr.shape[:2])
            while len(_PREVIEW_SHAPES) > _PREVIEW_CACHE_MAX:
                _PREVIEW_SHAPES.popitem(last=False)
        return _PREVIEW_SHAPES[key]

    # The movie's own door for which channels are painted per cell, and why not.
    # The masks are compared against the cell channel's frame, which the renderer
    # draws at the same size as every other channel.
    cell_channel = next(
        (ch for ch, p, *_ in maps if ChannelPaint.coerce(p).mode == "cell"), None
    )
    cell_plan = _plan_cell_paint(
        config,
        src_dir,
        pos_name,
        [(ch, paint) for ch, paint, *_ in maps],
        tiff_source=tiff_source,
        frame_shape=lambda: _frame_shape(cell_channel) if cell_channel else (0, 0),
        notes=notes,
    )
    maps = [
        (ch, cell_plan.paints[ch], ch_dir, fmap, dir_stamp)
        for ch, _paint, ch_dir, fmap, dir_stamp in maps
    ]

    composed: list[tuple[np.ndarray, ChannelPaint]] = []
    frame_counts: list[ChannelCounts] = []
    for ch, colour, ch_dir, fmap, dir_stamp in maps:
        path = fmap.by_frame[frame_number]
        ch_applier = _applier_for(ch_dir)
        # Keyed on the DIRECTORY's mtime rather than the file's: a re-export bumps
        # it, and it is already in hand from the listing, where a per-file stat
        # would be another CIFS round trip on every redraw.
        is_phase = is_phase_channel(ch)
        # The display range, the blur and the paint change the plane; the colour
        # does not (it is applied in the composite), so only those are in the key.
        # A cell-painted plane also depends on its lineage tables and stacks.
        source = cell_plan.sources.get(ch)
        levels_key = (
            None
            if is_phase
            else (
                colour.display_range,
                colour.smooth_px,
                colour.mode,
                colour.background,
                source.stamp if source is not None else None,
            )
        )
        key = (
            str(path),
            dir_stamp,
            is_phase,
            fmap.restore_contrast,
            crop_sig if ch_applier else "none",
            max_side,
            levels_key,
        )

        def _load(
            path: Path = path,
            ch: str = ch,
            fmap: _FrameMap = fmap,
            ch_applier: Callable[[np.ndarray, int], np.ndarray] | None = ch_applier,
            frame_number: int = frame_number,
            paint: ChannelPaint = colour,
            is_phase: bool = is_phase,
        ) -> tuple[np.ndarray, ChannelCounts | None]:
            arr = _load_tiff(path, fmap.restore_contrast)
            if ch_applier is not None:
                arr = ch_applier(arr, fmap.applier_frame(frame_number))
            cells = cell_plan.cells(ch, frame_number)
            if cells is not None:
                counts = _cell_counts(ch, cells, paint.background)
            else:
                counts = None if is_phase else _channel_counts(ch, arr, paint)
            plane = _preview_resize(
                _normalise_frame(arr, is_phase=is_phase, paint=paint, cells=cells),
                max_side,
            )
            return plane, counts

        plane, counts = _preview_plane(key, _load)
        composed.append((plane, colour))
        if counts is not None:
            frame_counts.append(counts)

    note = cell_plan.note(frame_number)
    if note and cell_plan.sources:
        notes.append(f"Frame {frame_number}: {note}.")
    bgr = _compose_rgb(composed, _boost_factor(mv_cfg))
    return MoviePreview(
        image_bgr=bgr,
        frame_number=frame_number,
        channels=tuple((ch, colour) for ch, colour, _, _, _ in maps),
        frame_numbers=tuple(timeline),
        notes=tuple(notes),
        counts=tuple(frame_counts),
        ranges=tuple(ranges.values()),
    )


# ── TIFF helpers ─────────────────────────────────────────────────────────────

_TIFF_SUFFIXES = (".tif", ".tiff")

# Test mode renders the first this-many frames of the RESOLVED timeline — never
# `start + 19` arithmetic, which on a 200-600 export asked for frames 1-20.
_TEST_FRAMES = 20


def _sorted_tiff_files(channel_dir: Path) -> list[Path]:
    """One directory listing, ordered by absolute frame number.

    ``.tif`` and ``.tiff`` are ONE sequence: sorting the two globs separately and
    concatenating them put ``_003.tif`` before ``_002.tiff``. A
    listing in which any file carries no frame number is ordered by name — that
    is the legacy unnumbered case, where position is the only identity. The
    suffix test is case-insensitive, as in ``_phase_first_frame`` (the listing
    the stabilisation shifts are keyed to).
    """
    files = [
        p
        for p in channel_dir.iterdir()
        if p.is_file()
        and not p.name.startswith(".")
        and p.suffix.lower()
        in _TIFF_SUFFIXES  # listing-exempt: its own order rule (name order once any file is unnumbered); dot-files skipped
    ]
    numbers = [_frame_number_from_path(p) for p in files]
    if files and all(n is not None for n in numbers):
        return [
            p
            for _, p in sorted(
                zip(numbers, files, strict=True), key=lambda t: (t[0], t[1].name)
            )
        ]
    return sorted(files, key=lambda p: p.name)


def _load_tiff(path: Path, restore_contrast: bool = False) -> np.ndarray:
    """One frame through the shared reader (`_load_image`, tifffile).

    Was PIL, a third TIFF decoder; measured identical on uint16 exports from both
    microscopes (60/60 and 9/9 frames) before the switch.
    A frame the reader cannot read is a render error, not a blank frame. With
    ``restore_contrast`` (the frame map's), a raw export's stretch is applied to the
    full frame first, before any crop or shift (`_as_exported`).
    """
    img = _as_exported(
        _load_image(path), path.parent.name, restore_contrast=restore_contrast
    )
    if img is None:
        raise RuntimeError(f"unreadable frame: {path}")
    return img


def _restores_contrast(config: Mapping[str, Any] | None, ch_dir: Path) -> bool:
    """Whether ``ch_dir``'s frames are a raw export to stretch on read, by its
    export record (`restore_export_contrast`). A denoised or legacy
    cropped directory holds no record, so it never is."""
    return config is not None and restore_export_contrast(
        config, ch_dir.parent.parent, ch_dir.parent.name, ch_dir.name
    )


def _frame_number_from_path(path: Path) -> int | None:
    """The frame number in a TIFF name, or None when it carries none.

    The shared parser's answer (`_frame_number_from_name`, the one the stab shifts
    are keyed with), with its ``-1`` read as "unnumbered". This module parsed only a
    ``_<digits>`` suffix, so on a name like ``img0007.tif`` it saw an unnumbered
    listing while the shifts saw frame 7, and every frame rendered unstabilised. They agree on every bio2tiff name.
    """
    n = _frame_number_from_name(path)
    return n if n >= 0 else None


@dataclass(frozen=True)
class _FrameMap:
    """One channel directory's TIFFs keyed by frame identity.

    ``numbered``: every filename carries an absolute frame number, which is the
    key. Otherwise the listing is genuinely unnumbered and the key is the 1-based
    position — the only identity such a listing has (legacy fallback; it is
    never applied to one absent frame of a numbered listing).
    """

    by_frame: dict[int, Path]
    numbered: bool
    #: The directory is a raw export whose stretch every frame gets back on read
    #: (`_restores_contrast`), so a movie looks as it did.
    restore_contrast: bool = False

    def applier_frame(self, frame: int) -> int:
        """Frame number handed to a crop/stab applier.

        Unnumbered listings keep the legacy ``0`` they were always given, since a
        list position is not a frame number the shifts can be keyed by.
        """
        return frame if self.numbered else 0


def _frame_map(files: list[Path], *, where: object = "") -> _FrameMap:
    """Key an ordered listing (``_sorted_tiff_files``) by frame. Pure; no I/O."""
    numbers = [_frame_number_from_path(f) for f in files]
    if files and all(n is not None for n in numbers):
        by_frame: dict[int, Path] = {}
        for n, f in zip(numbers, files, strict=True):
            assert n is not None
            if n in by_frame:
                logger.warning(
                    "%s: frame %d has two files (%s, %s) — using the first.",
                    where,
                    n,
                    by_frame[n].name,
                    f.name,
                )
                continue
            by_frame[n] = f
        return _FrameMap(by_frame, True)
    if any(n is not None for n in numbers):
        logger.warning(
            "%s: only some TIFF names carry a frame number — ordering by name "
            "and numbering by position.",
            where,
        )
    return _FrameMap({i + 1: f for i, f in enumerate(files)}, False)


def _select_frames(frames: Iterable[int], start: int, end: int) -> list[int]:
    """Frames in the inclusive range ``[start, end]`` (``end <= 0``: open-ended).

    Plain inequalities on the frame identity: an absent bound is not snapped to a
    file index, and a range that misses the acquisition selects nothing.
    """
    return sorted(f for f in frames if f >= start and (end <= 0 or f <= end))


def _position_frame_maps(
    src_dir: Path,
    pos_name: str,
    active_channels: list[tuple[str, ChannelPaint]],
    tiff_source: str,
    tiff_dir: str = _DEFAULT_TIFF_DIR,
    denoised_root: Path | None = None,
    *,
    config: Mapping[str, Any] | None,
) -> list[tuple[str, ChannelPaint, Path, _FrameMap]]:
    """``(channel, colour, dir, frame map)`` per channel present — ONE listing each.

    ``config`` is required: a chamber's frames are its source image's
    (`source_position`), and a call without it found no frames for a chamber, so
    its movie was skipped as an empty range.

    Over a network share (CIFS/SMB) a directory listing is a metadata round-trip,
    so a render lists each channel once here and never inside its frame loop.
    """
    out: list[tuple[str, ChannelPaint, Path, _FrameMap]] = []
    for ch, colour in active_channels:
        ch_dir = _resolve_channel_dir(
            src_dir,
            pos_name,
            ch,
            tiff_source=tiff_source,
            tiff_dir=tiff_dir,
            denoised_root=denoised_root,
            raw_pos=source_position(config, pos_name),
        )
        if ch_dir is None:
            continue
        fmap = replace(
            _frame_map(_sorted_tiff_files(ch_dir), where=f"{pos_name}/{ch}"),
            restore_contrast=_restores_contrast(config, ch_dir),
        )
        out.append((ch, colour, ch_dir, fmap))
    if len({m.numbered for *_, m in out}) > 1:
        logger.warning(
            "%s: some channels have numbered TIFFs and some do not — frames are "
            "joined on file number vs list position, which may not correspond.",
            pos_name,
        )
    return out


def _position_timeline(
    maps: list[tuple[str, ChannelPaint, Path, _FrameMap]],
    start: int,
    end: int,
    *,
    test: bool,
) -> tuple[list[int], int]:
    """The frames a composite of these channels draws, plus how many were dropped.

    Missing-frame policy: a frame is drawn only where EVERY channel has it, so a
    composite never shows two acquisition times as one image (and never shows a
    co-culture as a monoculture because one channel's file is absent). Frames
    that only some channels have are dropped and counted. Test mode keeps the
    first ``_TEST_FRAMES`` of the result, so naming and rendering agree.
    """
    if not maps:
        return [], 0
    sets = [set(m.by_frame) for *_, m in maps]
    union = _select_frames(set().union(*sets), start, end)
    common = set.intersection(*sets)
    timeline = [f for f in union if f in common]
    dropped = len(union) - len(timeline)
    if test:
        timeline = timeline[:_TEST_FRAMES]
    return timeline, dropped


def _available_span(maps: list[tuple[str, ChannelPaint, Path, _FrameMap]]) -> str:
    frames = [f for *_, m in maps for f in m.by_frame]
    return f"{min(frames)}-{max(frames)}" if frames else "none"


# ── LIF/ND2 on-the-fly stabiliser ────────────────────────────────────────────


class _LIFStabilizer:
    """Per-frame stabilisation shifts read from the Phase channel of a BioImage.

    The on-the-fly fallback for a LIF/ND2 with NO Tiff export to take cached shifts
    from (`_lif_shift_source`). ECC, falling back to template matching, no EMA —
    the sidecar path's algorithm — referenced to ACQUISITION frame 0 as the
    sidecar is to the export's first Phase frame. It used to reference the start of
    `lif_frame_range`, so a range starting past frame 1 registered the same crop
    rect onto different pixels than every other consumer. The warp
    and the crop are `_apply_shift_and_crop`'s, not this class's.

    stab_rect: [x0, y0, x1, y1].
    """

    def __init__(
        self,
        img: Any,
        phase_ch_idx: int,
        stab_rect: list[int],
        max_shift: int = _MAX_SHIFT,
        *,
        rotation_deg: float = 0.0,
    ) -> None:
        self._img = img
        self._phase_ch = phase_ch_idx
        # The stab rect is drawn on the turned frame.
        self._rotation = float(rotation_deg)
        self._first = 0
        self.stab_rect = [int(v) for v in stab_rect]
        self.max_shift = max_shift
        self._shift_cache: dict[int, tuple[float, float]] = {}
        self._ref_ecc: np.ndarray | None = None
        self._ref_u8: np.ndarray | None = None
        self._build_reference()

    def _build_reference(self) -> None:
        gray = self._read_phase_gray(self._first)
        if gray is None:
            return
        sx0, sy0, sx1, sy1 = self.stab_rect
        region = gray[sy0:sy1, sx0:sx1]
        self._ref_ecc = _prepare_ecc_input(region)
        self._ref_u8 = _to_uint8_norm(region)

    def _read_phase_gray(self, frame_idx: int) -> np.ndarray | None:
        try:
            gray = _to_gray(_lif_read_frame(self._img, frame_idx, self._phase_ch))
        except Exception:  # noqa: BLE001 - besteffort
            return None
        return rotate_frame(gray, self._rotation)

    def shift(self, frame_idx: int) -> tuple[float, float]:
        if frame_idx in self._shift_cache:
            return self._shift_cache[frame_idx]
        if frame_idx == self._first or (self._ref_ecc is None and self._ref_u8 is None):
            self._shift_cache[frame_idx] = (0.0, 0.0)
            return (0.0, 0.0)
        gray = self._read_phase_gray(frame_idx)
        if gray is None:
            self._shift_cache[frame_idx] = (0.0, 0.0)
            return (0.0, 0.0)
        sx0, sy0, sx1, sy1 = self.stab_rect
        roi = gray[sy0:sy1, sx0:sx1]
        shift = _compute_shift_ecc(self._ref_ecc, roi)
        if shift is None:
            if self._ref_u8 is None:
                shift = (0.0, 0.0)
            else:
                shift = _compute_shift_template(
                    self._ref_u8, gray, sx0, sy0, sx1, sy1, self.max_shift
                )
        self._shift_cache[frame_idx] = shift
        return shift


def _lif_shift_source(
    img: Any,
    pos_name: str,
    label_lower: Mapping[str, int],
    *,
    roi: tuple[int, int, int, int] | None,
    stab_rect: list[int] | None,
    config: Mapping[str, Any] | None,
    src_dir: Path,
) -> Callable[[int], tuple[float, float]] | None:
    """``frame_0based -> (tx, ty)`` for a LIF/ND2 render, or None to only crop.

    With a Tiff export of this position, its CACHED shifts (`_load_stab_shifts`,
    keyed by absolute frame number: bio2tiff names acquisition frame T as T + 1) —
    the shifts the `crop_stab` TIFF movie, segmentation and every analysis use, so
    the LIF movie lands on the same registered pixels. Without one, the on-the-fly
    `_LIFStabilizer`. Stabilisation needs a crop rect, a stab rect and (on the fly)
    a Phase channel in the file; each missing piece leaves the crop standing.
    """
    if roi is None or stab_rect is None:
        if roi is not None:
            logger.info(
                "%s: crop rectangle only (no stabilisation rectangle) — "
                "cropping without stabilisation.",
                pos_name,
            )
        return None
    tiff_root = _tiff_root(config, src_dir) if config is not None else None
    if (
        tiff_root is not None
        and _phase_first_frame(tiff_root / source_position(config, pos_name)) > 0
    ):
        shifts = _load_stab_shifts(config or {}, pos_name, tiff_root)
        if shifts is not None:
            first_fn = _phase_first_frame(tiff_root / source_position(config, pos_name))
            logger.info(
                "%s: stabilised with the Tiff export's cached shifts.", pos_name
            )
            return lambda f0: _shift_for_frame(shifts, f0 + 1, first_fn)
    phase_ch_idx = next(
        (i for lbl, i in label_lower.items() if is_phase_channel(lbl)), None
    )
    if phase_ch_idx is None:
        logger.warning(
            "%s: no Phase channel in LIF — crop applied, stabilisation skipped.",
            pos_name,
        )
        return None
    return _LIFStabilizer(
        img,
        phase_ch_idx,
        stab_rect,
        rotation_deg=_rotation_from_config(config, pos_name),
    ).shift


#: The `tiff_source` modes that apply the crop/stab rectangles (and the turn) to
#: the exported TIFFs, so the [INV-06] refusal at use applies.
_APPLIES_CROP_STAB = frozenset({"crop_stab", "crop_stab_denoised"})


def _movie_geometry_refusal(
    config: Mapping[str, Any],
    pos_name: str,
    *,
    src_dir: Path,
    tiff_dir: str,
    raw_shape: Callable[[], tuple[int, int] | None] | None = None,
    denoised_root: Path | None = None,
    channels: Iterable[str] = (),
) -> str | None:
    """Why a movie refuses to draw ``pos_name`` under its crop/stab, else ``None``.

    [INV-06] at use, the one question every render path asks once per position
    before it applies the rects and the turn (`crop_stab_geometry_refusal`; a turn
    with no crop, whose corners would be drawn as mirrored image, among them). The frame measured is the exported one the rects were drawn on,
    read lazily; with no export, ``raw_shape()`` (the raw file's frame, which the
    export copies pixel for pixel) where the caller reads one, so a raw-file
    movie's rects are bounds-checked without a Tiff export too.
    With ``denoised_root`` (``crop_stab_denoised``), the denoised set of each of
    ``channels`` drawn at the position is asked too (`_denoised_set_refusal`).
    """

    def _shape() -> tuple[int, int] | None:
        exported = _position_frame_shape(
            src_dir / tiff_dir, source_position(config, pos_name)
        )
        if exported is None and raw_shape is not None:
            return raw_shape()
        return exported

    channels = list(channels)
    refusal = crop_stab_geometry_refusal(
        config, pos_name, frame_shape=_shape
    ) or raw_tiffs_refusal(config, pos_name, src_dir / tiff_dir, channels)
    if refusal is not None:
        return refusal
    return _denoised_set_refusal(config, pos_name, channels, denoised_root)


def _denoised_set_refusal(
    config: Mapping[str, Any],
    pos_name: str,
    channels: Iterable[str],
    denoised_root: Path | None,
) -> str | None:
    """Why a channel's denoised frames at ``pos_name`` were cut under other
    crop/stab geometry than the config holds now, else ``None``.

    Denoising cuts every frame it writes and records the geometry; a movie draws
    those frames as they are (`_is_denoised_dir`: no applier), so rectangles
    edited since drew the old crop until denoising was rerun. Asked of the
    record the set's own run wrote (`_helpers.denoised_geometry_refusal`, the
    door segmentation asks); silent with no set, no
    record, or a record from before the geometry joined it.
    """
    if denoised_root is None:
        return None
    for ch in channels:
        ch_dir = _find_denoised_channel_dir(denoised_root, pos_name, ch)
        if ch_dir is None:
            continue
        refusal = denoised_geometry_refusal(config, pos_name, ch_dir)
        if refusal is not None:
            return refusal
    return None


def _build_position_crop_stab_applier(
    pos_name: str,
    config: Mapping[str, Any] | None,
    *,
    source_dir: Path,
    tiff_dir: str = _DEFAULT_TIFF_DIR,
) -> tuple[Callable[[np.ndarray, int], np.ndarray] | None, str | None]:
    """Build a crop/stab applier for a single position from config-based precomputed shifts.

    Shifts are loaded from the stabilisation_shifts.json sidecar written by the crop
    stage; if the sidecar is absent or stale they are recomputed from Phase TIFFs and
    cached — exactly the same path used by segmentation and denoising.

    Returns (applier_fn, warning_msg). applier_fn signature: (arr, frame_number) —
    each frame's shift is resolved by **absolute frame number** via the canonical
    ``_shift_for_frame`` (``index = frame_number - first_fn``, where ``first_fn`` is
    the first frame of the Phase listing that ``shifts[0]`` aligns to). This keys the
    same way segmentation/denoising/lineage do, so a split / sub-range export indexes
    correctly rather than relying on the channel listing happening to start at the
    shifts' reference frame. Returns (None, None) when no crop/stab is configured.
    """
    if config is None:
        return None, None

    tiff_root = source_dir / tiff_dir
    shifts = _load_stab_shifts(config, pos_name, tiff_root)
    roi = _crop_roi_from_config(config, pos_name)
    rotation = _rotation_from_config(config, pos_name)

    if shifts is None and roi is None and not rotation:
        return None, None

    # max(0, …): movies' own parser reads an unnumbered name as 0, the shared one
    # as -1; on every numbered name they agree.
    first_fn = (
        max(0, _phase_first_frame(tiff_root / source_position(config, pos_name)))
        if shifts is not None
        else 0
    )

    def _apply(arr: np.ndarray, frame_number: int) -> np.ndarray:
        tx, ty = _shift_for_frame(shifts, frame_number, first_fn)
        return _apply_shift_and_crop(arr, tx, ty, roi, rotation_deg=rotation)

    return _apply, None


# ── Channel directory resolution ──────────────────────────────────────────────


def _is_denoised_dir(ch_dir: Path) -> bool:
    """True if ch_dir resolves to a Denoised_images output (crop/stab already baked in).

    The denoising stage applies crop/stab before writing, so a crop_stab applier
    must NOT be re-applied to these frames (it would double-crop). Raw Tiff dirs
    return False and still get the applier.
    """
    return DENOISED_DIR_NAME in ch_dir.parts


def _find_denoised_channel_dir(
    denoised_root: Path | None, pos_name: str, channel: str
) -> Path | None:
    """This channel's frames in the CONFIGURED denoised set (`find_denoised_root`).

    It used to take the alphabetically first ``Denoised_images/<method>/`` holding
    the channel, whatever ``denoising.method``/``params`` said.
    """
    if denoised_root is None:
        return None
    candidate = denoised_root / pos_name / channel
    if candidate.is_dir() and _sorted_tiff_files(candidate):
        return candidate
    return None


def _find_raw_channel_dir(
    source_dir: Path, pos_name: str, channel: str, tiff_dir: str = _DEFAULT_TIFF_DIR
) -> Path | None:
    # chamber-source-exempt: an ACQUIRED name; `_resolve_channel_dir` is handed it
    candidate = source_dir / tiff_dir / pos_name / channel
    if candidate.is_dir() and _sorted_tiff_files(candidate):
        return candidate
    return None


def _resolve_channel_dir(
    source_dir: Path,
    pos_name: str,
    channel: str,
    *,
    tiff_source: str = "raw",
    tiff_dir: str = _DEFAULT_TIFF_DIR,
    denoised_root: Path | None = None,
    raw_pos: str | None = None,
) -> Path | None:
    if tiff_source in _READS_DENOISED:
        # Asked for explicitly: the configured set or nothing, never the raw frames
        # in its place (run() refuses a missing set before rendering).
        return _find_denoised_channel_dir(denoised_root, pos_name, channel)
    # `raw` and `crop_stab`: the exported TIFFs (crop/stab applied at load time).
    # A chamber's exported frames are its source image's.
    return _find_raw_channel_dir(source_dir, raw_pos or pos_name, channel, tiff_dir)


def _detect_position_frame_count(
    src_dir: Path,
    pos_name: str,
    active_channels: list[tuple[str, ChannelPaint]],
    tiff_source: str,
    tiff_dir: str = _DEFAULT_TIFF_DIR,
    denoised_root: Path | None = None,
    raw_pos: str | None = None,
) -> int:
    """Return the last frame number for this position (0 if no TIFFs found).

    Returns the frame number encoded in the last TIFF filename rather than the
    file count, so it is an absolute bound even when files are not 1-indexed
    (e.g. a 200–600 sub-range export). Falls back to the file count when the last
    file carries no frame number (an unnumbered listing is keyed by position).
    """
    for ch, _ in active_channels:
        ch_dir = _resolve_channel_dir(
            src_dir,
            pos_name,
            ch,
            tiff_source=tiff_source,
            tiff_dir=tiff_dir,
            denoised_root=denoised_root,
            raw_pos=raw_pos,
        )
        if ch_dir is not None:
            files = _sorted_tiff_files(ch_dir)
            if not files:
                continue
            last_frame = _frame_number_from_path(files[-1])
            return last_frame if last_frame is not None else len(files)
    return 0


def _filename_frame_numbers(
    src_dir: Path,
    pos_name: str,
    active_channels: list[tuple[str, ChannelPaint]],
    tiff_source: str,
    file_start: int,  # absolute frame number (list position on unnumbered TIFFs)
    file_end: int,  # inclusive; <= 0 means open-ended
    tiff_dir: str = _DEFAULT_TIFF_DIR,
    *,
    test: bool = False,
    denoised_root: Path | None = None,
    config: Mapping[str, Any] | None,
) -> tuple[int, int] | None:
    """First and last frame a single-position render of this range DRAWS.

    Resolved by the same ``_position_timeline`` the renderer uses, so the name
    cannot describe a span the movie does not hold. ``None`` when the range
    selects nothing — never the requested bounds, which would name
    a movie after frames it does not contain.
    """
    maps = _position_frame_maps(
        src_dir,
        pos_name,
        active_channels,
        tiff_source,
        tiff_dir,
        denoised_root,
        config=config,
    )
    timeline, _ = _position_timeline(maps, file_start, file_end, test=test)
    return (timeline[0], timeline[-1]) if timeline else None


def _multipanel_timeline(
    pos_maps: dict[str, list[tuple[str, ChannelPaint, Path, _FrameMap]]],
    start: int,
    end: int,
    *,
    test: bool,
) -> tuple[list[int], dict[str, set[int]]]:
    """The multipanel's shared timeline and each position's drawable frames.

    Missing-frame policy across positions: the movie runs over the UNION of the
    positions' drawable frames (each one per ``_position_timeline``), every panel
    shows that same absolute frame, and a panel with no image at it is drawn
    blank and labelled — positions exported over different sub-ranges are never
    shown side by side at different acquisition times.
    """
    drawable = {
        pos: set(_position_timeline(maps, start, end, test=False)[0])
        for pos, maps in pos_maps.items()
    }
    timeline = sorted(set().union(*drawable.values())) if drawable else []
    if test:
        timeline = timeline[:_TEST_FRAMES]
    return timeline, drawable


# ── Colour presets and Metadata.txt reader ─────────────────────────────────────


def _preset_colours(preset: str) -> dict[str, str]:
    """A preset's movie colours: Phase white, the fluorescence from the ONE table.

    The fluorescence colours are `_helpers.scope._get_channel_metadata`'s, the table
    every growth figure draws (purple = the prototroph, yellow = the auxotroph,
    whichever fluorophore carries it); this module kept its own copy. Its unknown-preset fallback is the neutral GFP-green / mCherry-red.
    """
    return {
        "Phase": "#FFFFFF",
        **{ch: meta["color"] for ch, meta in _get_channel_metadata(preset).items()},
    }


_COLOUR_PRESETS: dict[str, dict[str, str]] = {
    name: _preset_colours(name) for name in (*COLOUR_PRESETS, "default")
}


def _preset_colour(colours: Mapping[str, str], channel: str) -> str:
    """A channel's colour in a preset, matched case-insensitively: a channel
    spelled "gfp" was drawn white because the lookup was exact-case."""
    by_lower = {str(k).lower(): v for k, v in colours.items()}
    # A raw-movie tint, not a figure colour: an unnamed channel draws white.
    return by_lower.get(  # colour-fallback-exempt: raw-movie tint
        str(channel).lower(), "#FFFFFF"
    )


# Since schema v8 the Movies tab spells presets as this module does; a config
# `migrate` has not rewritten yet may still hold the tab's old "P+A" / "A+A" /
# "custom". Read through the migration's own table, so the set
# forgiven here and the set rewritten there cannot drift.
def _canonical_colour_preset(
    name: Any, *, setting: str = "a position's colour preset"
) -> str:
    """A preset name in this module's own spelling, through the enumerated-key door.

    The case-insensitive match, the silent pre-v8 spellings and the one warning
    for an unknown name are `config_choice`'s, over the same valid set; an unknown
    name draws ``"default"``.

    Args:
        name: A preset name as typed, for example ``"protaux"`` or ``"P+A"``.
        setting: The config path named in the warning for an unknown name.
    """
    from friendchip.config.store import LEGACY_SCALAR_VALUES

    renames = LEGACY_SCALAR_VALUES[("movies", "colour_preset")]
    return _resolve_choice(
        name,
        CONFIG_CHOICES["movies.colour_preset"],
        "default",
        setting=setting,
        aliases={old: new.lower() for old, new in renames.items()},
    )


def _opacity_value(opacity: Any, *, where: str = "movies") -> float:
    """`movies.channels.<name>.opacity` as a 0-1 weight; 1.0 when unset.

    `0.0` is a legitimate value (a channel deliberately rendered invisible), so
    an absent key is separated from a falsy one explicitly — `opacity or 1.0`
    would silently rewrite a user's 0 back to fully opaque.
    """
    if opacity is None:
        return 1.0
    try:
        return min(1.0, max(0.0, float(opacity)))
    except (TypeError, ValueError):
        logger.warning(
            "%s: opacity %r is not a number — rendering the channel fully opaque.",
            where,
            opacity,
        )
        return 1.0


def _apply_opacity(colour: str, opacity: Any, *, where: str = "movies") -> str:
    """The colour a channel actually renders at, with its opacity folded in.

    The slider multiplies whatever alpha the colour string itself carries,
    exactly as a layer opacity multiplies a semi-transparent fill in every
    compositor — so `rgba(255,0,0,0.5)` at 50% renders at 25%.

    The colour is returned UNCHANGED when the result is fully opaque. That is
    what keeps every config written before this key existed rendering
    byte-identically, and it keeps the user's own spelling of the colour rather
    than normalising `red` into `#FF0000FF` behind their back. Folding the
    weight into the colour is also why nothing downstream changed: a colour
    string already travels through all four render loops, so there is no second
    value that a loop could forget to carry.
    """
    weight = _opacity_value(opacity, where=where)
    parsed = parse_colour(colour)
    if parsed is None:
        return colour  # unreadable — `colour_rgba` says so once, at render time
    r, g, b, alpha = parsed
    effective = alpha * weight
    if effective >= 1.0:
        return colour
    return format_colour_hex(r, g, b, effective)


def _read_metadata_txt(
    source_dir: Path, config: Mapping[str, Any] | None = None
) -> dict[str, str]:
    """``{PosNN: colour_preset}`` from the experiment's own metadata sheet.

    Delegates to the shared culture reader (`_helpers.culture_roles`), which goes
    through `load_factors` and therefore understands **both** Metadata.txt
    schemas. This function used to require a `Treatment` column and hand-roll the
    parse, so on the current schema (Position;Species;Culture;Medium;…) it
    returned ``{}`` — every per-position colour preset silently vanished and
    every position fell back to the experiment-wide default.
    """
    # Each position's identity from the sheet (`position_styles`, the one door):
    # a str carrying its own colour table, so a mixed plate and any vocabulary
    # are drawn as declared.
    by_number = position_styles(Path(source_dir), dict(config) if config else None)
    out = {position_name(pos): style for pos, style in by_number.items()}
    # An image drawn whole takes its chambers' styles together; where they
    # disagree on a channel none is claimed and `movies.colour_preset` colours it
    # (`merged_style`).
    for image in chambered_images(config) if config else {}:
        out.pop(image, None)
        style = merged_style(by_number.get(n) for n in _strain_numbers(config, image))
        if style is not None:
            out[image] = style
    return out


def _movie_position_styles(
    config: Mapping[str, Any], source_dir: Path
) -> dict[str, str]:
    """``{PosNN: style}``: each position's colour preset, for run AND preview.

    The one resolver both paths call, so the preview cannot draw a colour the
    movie will not. The sample sheet is the one source: the retired
    ``movies.treatment_by_position`` is not read.
    Under ``acquisition.fluorescence_is_expression`` the sheet's ROLE colours do
    not apply: one strain's reporters are measurements, so each channel keeps its
    fluorophore colour from ``movies.colour_preset`` unless the user colours it.

    Args:
        config: The experiment config; ``acquisition.fluorescence_is_expression``
            is read.
        source_dir: The experiment's source directory, holding ``Metadata.txt``.
    """
    if fluorescence_is_expression(config):
        return {}
    return _read_metadata_txt(source_dir, config)


def _warn_retired_position_presets(config: Mapping[str, Any]) -> None:
    """Say so when a config still holds the retired ``movies.treatment_by_position``.

    The map replaced the sample sheet's colours for every position; a run that now
    colours each position from the sheet says that, instead of changing the
    colours in silence. Called by ``run()`` only: the preview
    resolves the colours on every redraw.

    Args:
        config: The experiment config.
    """
    mv_cfg = config.get("movies", {})
    held = mv_cfg.get("treatment_by_position") if isinstance(mv_cfg, Mapping) else None
    if held:
        logger.warning(
            "movies.treatment_by_position is retired and ignored: colours come "
            "from the sample sheet, else movies.colour_preset. Type a channel's "
            "colour in the Movies tab to override it; `friendchip migrate` drops "
            "the key."
        )


def _position_is_coculture(
    source_dir: Path, pos_name: str, config: Mapping[str, Any] | None = None
) -> bool | None:
    """Does this position hold two strains? ``None`` when metadata cannot say.

    ``config`` carries the channel list, without which a PACKED culture column
    ("Prototroph + Auxotroph") cannot be split per channel — so this returned
    ``None`` for every position on the current schema and the caller silently
    fell through to its channel-presence guess.
    """
    roles_by_pos = culture_roles(Path(source_dir), dict(config) if config else None)
    number = _parse_position_index(pos_name)
    if number is None:
        return None
    roles = roles_by_pos.get(number)
    return is_coculture(roles) if roles else None


# Human wording for a colour preset. The preset key is an internal colour-table
# name; printing it raw told a viewer "ProtAux" — and said it over a MONOCULTURE,
# because a single-strain prototroph is deliberately assigned the ProtAux colour
# table (purple GFP, "Prototroph" label; the generic table drew it neon green).
# The colour choice stays; the claim of a *pairing* is now answered by the
# metadata itself rather than inferred from the preset.
_PRESET_WORDING = {
    "ProtAux": "Prototroph + Auxotroph",
    "AuxProt": "Prototroph-mCherry + Auxotroph-GFP",
    "AuxAux": "Auxotroph + Auxotroph",
    "AuxAuxSwapped": "Auxotroph + Auxotroph",
}


def _position_overlay_label(
    pos_name: str,
    preset: str | None,
    active_channels: Any,
    source_dir: Path | None = None,
    config: Mapping[str, Any] | None = None,
) -> str:
    """``"Pos01\nE. coli TA194-GFP-R + E. coli ΔgenC-mCherry"``: the position,
    then the strains it holds as the sheet's Species column names them.

    A sheet without Species falls back to the role wording for a real pairing
    (``"Pos01\nPrototroph + Auxotroph"``), else the bare position. The pairing
    claim comes from the culture column when the sheet has one — the only
    source that actually knows. Channel presence is the fallback for a sheet
    with no culture information: two fluorescence channels are necessary for a
    pairing, if not sufficient. A chamber is named ``PosNN-kk``. An
    image whose chambers hold different strains is named alone: no one line is
    true of the whole frame.
    """
    shown = display_position(config, pos_name) if config else pos_name
    if source_dir is not None:
        strains = position_strains(Path(source_dir), dict(config) if config else None)
        held = {tuple(strains.get(n) or ()) for n in _strain_numbers(config, pos_name)}
        if len(held) > 1:
            return shown
        if held and (only := held.pop()):
            return f"{shown}\n{' + '.join(only)}"
    wording = _PRESET_WORDING.get(str(preset)) if preset else None
    if not wording:
        return shown
    declared = (
        _position_is_coculture(source_dir, pos_name, config)
        if source_dir is not None
        else None
    )
    if declared is None:
        # A label, never a gate: two fluorescence channels of any name.
        from friendchip.runners._helpers import _is_fluor_channel

        declared = sum(_is_fluor_channel(str(c)) for c in (active_channels or [])) >= 2
    return f"{shown}\n{wording}" if declared else shown


# Overlay text is drawn in DejaVu Sans (shipped with matplotlib), not OpenCV's
# Hershey fonts: those draw ASCII only, so a sheet's ΔgenC came out "?genC".
# Pixel size per Hershey scale unit, so a line keeps the height it had.
_OVERLAY_PX_PER_SCALE = 30


@functools.lru_cache(maxsize=16)
def _overlay_font(size: int) -> Any:
    from matplotlib import font_manager
    from PIL import ImageFont

    path = font_manager.findfont(
        font_manager.FontProperties(family="DejaVu Sans", weight="bold")
    )
    return ImageFont.truetype(path, size)


@functools.lru_cache(maxsize=256)
def _text_mask(text: str, size: int) -> tuple[np.ndarray, int]:
    """``(coverage, ascent)``: *text* at *size* px as a 0–255 mask, any Unicode
    (Greek included), and the baseline's row in it. Cached: a header line is
    the same on every frame."""
    from PIL import Image, ImageDraw

    font = _overlay_font(size)
    ascent, descent = font.getmetrics()
    left, _, right, _ = font.getbbox(text)
    img = Image.new("L", (max(1, right - left), ascent + descent))
    ImageDraw.Draw(img).text((-left, 0), text, font=font, fill=255)
    return np.asarray(img), ascent


def _draw_text(
    out: np.ndarray,
    text: str,
    x: int,
    baseline: int,
    size: int,
    color: tuple[int, int, int],
) -> None:
    """Blend *text* into *out* (BGR) with its baseline at row *baseline*,
    clipped to the frame."""
    mask, ascent = _text_mask(text, size)
    y0, x0 = baseline - ascent, x
    h, w = mask.shape
    fy0, fx0 = max(0, y0), max(0, x0)
    fy1, fx1 = min(out.shape[0], y0 + h), min(out.shape[1], x0 + w)
    if fy1 <= fy0 or fx1 <= fx0:
        return
    alpha = (
        mask[fy0 - y0 : fy1 - y0, fx0 - x0 : fx1 - x0, None].astype(np.float32) / 255.0
    )
    region = out[fy0:fy1, fx0:fx1].astype(np.float32)
    out[fy0:fy1, fx0:fx1] = (
        region * (1.0 - alpha) + np.asarray(color, np.float32) * alpha
    ).astype(np.uint8)


# ── Config resolution helpers ──────────────────────────────────────────────────


def range_positions(config: Mapping[str, Any]) -> list[str]:
    """The positions a range in percentiles is resolved over: the experiment's.

    Every analysed position (`_resolve_positions`), plus any the movie's own
    selection adds, never just the movie's: a movie of the no-drug positions and
    one of the drug positions, rendered apart, must map the same counts, or one
    cell reads bright in one and dim in the other (on a reporter
    experiment two chambers alone gave 120-680 counts where the whole experiment
    gives about 189-2,627).

    Args:
        config: The experiment config.
    """
    out = _movie_names(config, _resolve_positions(config))
    for pos in _resolve_movie_positions(config):
        if pos not in out:
            out.append(pos)
    return out


def _movie_names(config: Mapping[str, Any], positions: Iterable[str]) -> list[str]:
    """What a movie of ``positions`` is drawn and named as, under its source.

    A chamber is a crop of its image, so only a source that applies the crop
    (`_CELL_PAINT_SOURCES`) shows one. Every other source draws the whole
    uncropped frame, which is the image's, not a chamber's: its chambers give one
    movie, under the image's name. They used to give the same movie once each,
    under names that said one chamber. Order kept, no duplicates.

    Args:
        config: The experiment's config; `movies.tiff_source` and the chambers
            (`source_position`) are read.
        positions: The positions as selected, images already expanded.
    """
    if _tiff_source(_section(config, "movies")) in _CELL_PAINT_SOURCES:
        return list(positions)
    return list(dict.fromkeys(source_position(config, pos) for pos in positions))


def _chamber_named_movies(
    config: Mapping[str, Any], positions: Iterable[str], output_base: Path
) -> list[str]:
    """Movies in ``output_base`` named for a chamber of an image just drawn whole.

    An earlier version drew the whole image once per chamber under an uncropped
    source, and a run under a cropped source writes real chamber movies under the
    same names. Nothing in a movie file says which it is, so they are named for
    the reader, never deleted.

    Args:
        config: The experiment's config, read for the images cut into chambers.
        positions: The names this run drew.
        output_base: The folder the run wrote to.
    """
    cut = chambered_images(config)
    chambers = [c for name in positions for c in cut.get(name, [])]
    return sorted(
        p.name
        for c in chambers
        for p in output_base.glob(f"{c}_*.mp4")
        if not p.name.endswith(".tmp.mp4")
    )


def _movie_slots(config: Mapping[str, Any]) -> tuple[list[str] | None, list[str]]:
    """``movies.multipanel_assignments`` as the source draws it, and what to say.

    Under an uncropped source a slot naming a chamber draws its image
    (`_movie_names`); a later slot whose chamber's image is already in the grid is
    left empty, or the same frame would be drawn twice. The slots keep their
    places. `None` when no grid is assigned.

    Args:
        config: The experiment's config.
    """
    raw = _section(config, "movies").get("multipanel_assignments")
    if not isinstance(raw, list):
        return None, []
    slots: list[str] = []
    notes: list[str] = []
    asked = [str(name) if name else "" for name in raw]
    for index, name in enumerate(asked, start=1):
        image = _movie_names(config, [name])[0] if name else ""
        if image != name:
            if image in slots or image in asked:
                notes.append(
                    f"multipanel: slot {index} names {name}, but this source draws "
                    f"the whole image and {image} is already in the grid: left empty"
                )
                image = ""
            else:
                notes.append(
                    f"multipanel: slot {index} names {name}, but this source draws "
                    f"the whole image: drawn as {image}"
                )
        slots.append(image)
    return slots, notes


def _strain_numbers(config: Mapping[str, Any] | None, pos_name: str) -> list[int]:
    """The position numbers whose sheet rows say what ``pos_name``'s movie shows.

    Its own; for an image cut into chambers, its chambers' (each reads the image's
    row unless it has one of its own).

    Args:
        config: The experiment's config, or `None`.
        pos_name: The name the movie draws.
    """
    names = chambered_images(config).get(pos_name, [pos_name]) if config else [pos_name]
    return [n for n in (_parse_position_index(name) for name in names) if n is not None]


def _resolve_movie_positions(config: Mapping[str, Any]) -> list[str]:
    """Positions for the movies side tool: its OWN selection, else the pipeline's.

    An uncropped source names each image once, whatever chambers it holds
    (`_movie_names`).

    Movies is a side tool with its own position checkboxes in its own tab,
    because wanting a movie of two positions is routine and should not mean
    editing the pipeline-wide `positions.selected` that every stage reads. Those
    checkboxes were written to `movies.positions` and read by NOTHING: `run()`
    called the shared `_resolve_positions`, i.e. `positions.selected`, so the
    selection was silently ignored and every position was rendered. The channel
    half of the same panel worked (`_resolve_active_channels` does read
    `movies.channels`), which is what made the asymmetry visible.

    Empty means "whatever the pipeline is set to" — the historical behaviour, and
    the right reading of an untouched Movies tab.
    """
    # An image cut into chambers is rendered as its chambers, from either list
    # (`with_chambers`; `_resolve_positions` already expands): "Pos04" in the
    # movie's own selection drew the whole uncut field.
    own = name_list(_section(config, "movies").get("positions"))
    return _movie_names(
        config, with_chambers(config, own) if own else _resolve_positions(config)
    )


def _position_channels(
    config: Mapping[str, Any],
    pos_name: str,
    channels: list[tuple[str, ChannelPaint]],
) -> list[tuple[str, ChannelPaint]]:
    """``channels`` minus those the sample sheet declares hold no strain at ``pos_name``.

    A monoculture position rendered with the co-culture's channel set gets a panel
    of bleed-through for a strain that is not in the chamber (user, 2026-09-08:
    "makes them look crap"). bio2tiff no longer exports such a channel, but trees
    exported before that gate still hold the frames, so the movie asks the sheet
    too. No declaration → unchanged. An image drawn whole shows every chamber cut
    from it, so a channel any of them holds is drawn.
    """
    from friendchip.runners._helpers import _is_fluor_channel

    declared = sheet_channel_declaration(
        config
    )  # never raises: metadata never fails a render
    numbers = _strain_numbers(config, pos_name)
    if not declared or not numbers or any(n not in declared for n in numbers):
        return channels
    held = {name.lower() for n in numbers for name in declared[n]}
    kept = [
        (name, colour)
        for name, colour in channels
        if not _is_fluor_channel(name) or name.strip().lower() in held
    ]
    dropped = [name for name, _c in channels if (name, _c) not in kept]
    if dropped:
        logger.info(
            "%s: %s declared absent by the sample sheet — not rendered",
            pos_name,
            ", ".join(dropped),
        )
    return kept


def _position_render_channels(
    config: Mapping[str, Any],
    pos_name: str,
    active_channels: list[tuple[str, ChannelPaint]],
    treatment_by_position: Mapping[str, str] | None,
) -> list[tuple[str, ChannelPaint]]:
    """The channels to RENDER at one position: its preset's colours, its declaration.

    The one door for "what does this position look like". Two questions are
    per-position and both were being answered per-RUN by the multipanel path:
    which colour preset applies (a heterogeneous experiment has different
    channel-role presets per position) and which fluorescence channels the
    sample sheet says actually hold a strain there. The single-TIFF and LIF
    paths each spelled this out inline and the multipanel path did neither, so
    changing the layout from single to multipanel reintroduced the
    bleed-through channel `_position_channels` exists to suppress and repainted
    every panel in the global colours. A fresh export omits the
    absent channel's TIFFs and hides the first half, but the legacy trees
    `_position_channels` was written for still hold them.
    """
    preset = treatment_by_position.get(pos_name) if treatment_by_position else None
    if not preset:
        return _position_channels(config, pos_name, active_channels)
    # A preset changes the COLOURS only: the levels stay those `active_channels`
    # carries, where a range set in percentiles was resolved to counts once for the
    # run; re-reading them from the config would drop that.
    carried = {ch: p for ch, p in active_channels if isinstance(p, ChannelPaint)}
    return _position_channels(
        config,
        pos_name,
        [
            (
                ch,
                replace(
                    p,
                    display_range=carried[ch].display_range,
                    range_note=carried[ch].range_note,
                ),
            )
            if ch in carried and isinstance(p, ChannelPaint)
            else (ch, p)
            for ch, p in _resolve_active_channels(config, colour_preset=preset)
        ],
    )


def _finite_number(value: Any) -> float | None:
    """`value` as a finite float, or None (absent, not a number, NaN or infinite)."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if np.isfinite(number) else None


def _display_range(entry: Mapping[str, Any], ch: str) -> tuple[float, float] | None:
    """`movies.channels.<ch>.display_min` / `display_max` as a usable pair, or None.

    Both blank is the per-frame stretch, silently. One of the two, or a max not
    above the min, cannot be drawn: it warns and falls back to the stretch rather
    than inventing the missing end.
    """
    lo = _finite_number(entry.get("display_min"))
    hi = _finite_number(entry.get("display_max"))
    if lo is None and hi is None:
        return None
    if lo is None or hi is None or hi <= lo:
        logger.warning(
            "movies.channels.%s: display range needs both a min and a max, the max "
            "above the min (got %r, %r); using the per-frame stretch.",
            ch,
            entry.get("display_min"),
            entry.get("display_max"),
        )
        return None
    return (lo, hi)


def _percentile_pair(entry: Mapping[str, Any], ch: str) -> tuple[float, float] | None:
    """`display_min` / `display_max` as a pair of percentiles, or None.

    Both blank is no range, silently. One of the two, a value outside 0-100, or a
    max not above the min warns, and the channel is drawn as with no range.
    """
    lo = _finite_number(entry.get("display_min"))
    hi = _finite_number(entry.get("display_max"))
    if lo is None and hi is None:
        return None
    if lo is None or hi is None or not 0.0 <= lo < hi <= 100.0:
        logger.warning(
            "movies.channels.%s: a range in percentiles needs a min and a max with "
            "0 <= min < max <= 100 (got %r, %r); drawn as with no range.",
            ch,
            entry.get("display_min"),
            entry.get("display_max"),
        )
        return None
    return (lo, hi)


def _smooth_px(entry: Mapping[str, Any]) -> float:
    """`movies.channels.<ch>.smooth_px`: a blur in pixels; absent, 0 or negative = none."""
    sigma = _finite_number(entry.get("smooth_px"))
    return sigma if sigma is not None and sigma > 0 else 0.0


def _channel_levels(config: Mapping[str, Any], ch: str, entry: Any) -> dict[str, Any]:
    """`ChannelPaint`'s level and paint fields from ``movies.channels.<ch>``.

    `paint`, `paint_background` and `range_unit` go through `config_choice`: blank
    is ``image`` / ``gap`` / ``counts``, a typo warns and gives the default.
    """
    levels = entry if isinstance(entry, Mapping) else {}
    unit = config_choice(config, "movies.channels.*.range_unit", name=ch)
    # A range in percentiles is never a range in counts: `display_range` waits for
    # `resolve_display_ranges`.
    percentile = unit == "percentile"
    return {
        "display_range": None if percentile else _display_range(levels, ch),
        "range_unit": unit,
        "range_percentiles": _percentile_pair(levels, ch) if percentile else None,
        "smooth_px": _smooth_px(levels),
        "mode": config_choice(config, "movies.channels.*.paint", name=ch),
        "background": config_choice(
            config, "movies.channels.*.paint_background", name=ch
        ),
    }


def _resolve_active_channels(
    config: Mapping[str, Any],
    *,
    colour_preset: str | None = None,
) -> list[tuple[str, ChannelPaint]]:
    """Return list of (channel_name, paint) for enabled channels.

    `ChannelPaint` compares equal to nothing but itself, so a caller that only
    wants the colour reads `.colour`; the second field says whether the tint and
    the boost are bypassed (`movies.channels.{ch}.natural`).

    colour_preset overrides the per-channel default colour when set.
    Falls back to movies.colour_preset in config, then 'default'.
    Per-channel colour in movies.channels.{ch}.colour takes priority over preset.

    A channel with NO ``movies.channels`` entry defaults to the Movies tab's own
    default — fluorescence on, phase OFF. It used to default everything on, so a
    config saved with an untouched Movies tab rendered a white phase underlay
    the UI never claimed (additive compositing then clipped ~28% of pixels to
    pure white on 20250529, found 2026-09-01). A phase-only selection still
    renders: the phase-off default is skipped when it would leave no channels.
    """
    ch_cfg = config.get("movies", {}).get("channels", {})
    selected = name_list(_section(config, "channels").get("selected"))
    # An unknown name warns once and draws "default": `movies.colour_preset` once
    # read "P+A" on a co-culture experiment of 2026-04-23 and quietly drew the
    # generic neon table,
    # masked by per-channel colours and the per-position preset. A case variant
    # ("protaux") is the same preset, as the webapp's save reads it.
    effective_preset: str
    if colour_preset is not None and getattr(colour_preset, "table", None):
        # The position's own identity (`position_styles`): colours straight from
        # its sheet — any fluorophores, any Culture words.
        effective_preset = colour_preset
    elif colour_preset:
        # A per-position name (a sheet style whose table is empty).
        effective_preset = _canonical_colour_preset(colour_preset)
    else:
        effective_preset = config_choice(config, "movies.colour_preset")
    preset_colours = (
        _preset_colours(effective_preset)
        if getattr(effective_preset, "table", None)
        else _COLOUR_PRESETS.get(effective_preset, _COLOUR_PRESETS["default"])
    )
    result: list[tuple[str, ChannelPaint]] = []
    for ch in selected:
        entry = ch_cfg.get(ch, {})
        # No entry at all → the Movies tab default (phase off). A present entry
        # without "enabled" keeps the legacy default (on): an old webapp could
        # save a colour-only entry, and that channel was deliberately shown.
        default_enabled = ch in ch_cfg or not is_phase_channel(ch)
        # Through the door: `entry.get` read a quoted "false" as on.
        enabled = config_switch(
            config, "movies.channels.*.enabled", name=ch, default=default_enabled
        )
        default_colour = _preset_colour(preset_colours, ch)
        # A null/absent colour is "the preset's" — the Movies tab saves a colour only
        # for a channel the user coloured.
        colour = (
            entry.get("colour") if isinstance(entry, Mapping) else None
        ) or default_colour
        opacity = entry.get("opacity") if isinstance(entry, Mapping) else None
        natural = config_switch(
            config, "movies.channels.*.natural", name=ch, default=False
        )
        if enabled:
            result.append(
                (
                    ch,
                    ChannelPaint(
                        _apply_opacity(colour, opacity, where=f"movies/{ch}"),
                        natural,
                        **_channel_levels(config, ch, entry),
                    ),
                )
            )
    if not result:
        # Only the phase-off DEFAULT may be walked back — an explicit
        # enabled:false stays off. Without this, a phase-only selection with an
        # empty movies.channels would render no movie at all.
        for ch in selected:
            if ch not in ch_cfg and is_phase_channel(ch):
                result.append((ch, ChannelPaint(_preset_colour(preset_colours, ch))))
    if not result and ch_cfg:
        for ch, entry in ch_cfg.items():
            enabled = config_switch(
                config, "movies.channels.*.enabled", name=str(ch), default=True
            )
            default_colour = _preset_colour(preset_colours, ch)
            colour = (
                entry.get("colour") if isinstance(entry, Mapping) else None
            ) or default_colour
            opacity = entry.get("opacity") if isinstance(entry, Mapping) else None
            natural = config_switch(
                config, "movies.channels.*.natural", name=str(ch), default=False
            )
            if enabled:
                result.append(
                    (
                        ch,
                        ChannelPaint(
                            _apply_opacity(colour, opacity, where=f"movies/{ch}"),
                            natural,
                            **_channel_levels(config, ch, entry),
                        ),
                    )
                )
    return result


# ── Video writing ─────────────────────────────────────────────────────────────
# Encoding goes through `_helpers/video.py` (NVENC -> libx264 -> mp4v; probe -> cap).
# cv2's CUDA VideoWriter is not an option: conda-forge opencv has no CUDA backend.
# Compositing stays on NumPy: every frame must land on the host for the encoder pipe.

# Encoding moved to `_helpers/video.py` (2026-08-13) — three runners had grown their
# own encoder and disagreed on the fallback: this one fell back to cv2 `mp4v`,
# `growth_movies` to `libx264`, and `optical_flow` had no GPU path at all. The shared
# door does NVENC -> libx264 -> mp4v. These aliases are the seams tests patch.
_MAX_NVENC_SESSIONS = MAX_NVENC_SESSIONS
_NVENC_CODEC = NVENC_CODEC
_resolve_gpu_encode = resolve_gpu_encode
_open_video_writer = open_video_writer


def _padded_frame_dims(h: int, w: int) -> tuple[int, int, int]:
    """Return (sq, pad_y, pad_x) for a 1.6× square black-border frame (matches Lif2Movies)."""
    sq = max(int(max(h, w) * 1.6), h + 1, w + 1)
    return sq, (sq - h) // 2, (sq - w) // 2


def _band_value(dark_background: bool) -> int:
    """The grey level of the band around the image: 0 (black) or 255 (white)."""
    return 0 if dark_background else 255


def _make_padded_frame(
    content_bgr: np.ndarray,
    sq: int,
    pad_y: int,
    pad_x: int,
    *,
    experiment_name: str,
    pos_label: str,
    frame_no: int,
    split_label: str | None,
    dark_background: bool = True,
    note: str | None = None,
) -> np.ndarray:
    """Lif2Movies-style: content centred in a padded square with text at top and bottom.

    dark_background=True (default): black padding, white text — standard for fluorescence.
    dark_background=False: white padding, dark text — print-friendly alternative.
    """
    ch, cw = content_bgr.shape[:2]
    bg_value = _band_value(dark_background)
    out = np.full((sq, sq, 3), bg_value, dtype=np.uint8)
    out[pad_y : pad_y + ch, pad_x : pad_x + cw] = content_bgr

    font_scale = max(0.5, min(1.2, sq / 700))
    color = (220, 220, 220) if dark_background else (30, 30, 30)

    def _put(text: str, y: int, max_h: int | None = None) -> None:
        # Shrink a line that would not fit rather than let it run off the frame:
        # an experiment name or a position's strains are wider than a small frame.
        size = int(font_scale * _OVERLAY_PX_PER_SCALE)
        mask, ascent = _text_mask(text, size)
        while (
            mask.shape[1] > sq - 12 or (max_h is not None and ascent > max_h)
        ) and size > 9:
            size = int(size * 0.9)
            mask, ascent = _text_mask(text, size)
        x = max(4, (sq - mask.shape[1]) // 2)
        _draw_text(out, text, x, max(ascent + 2, min(sq - 2, y)), size, color)

    # The top band holds the experiment, then each line of the position label
    # (``"Pos01\nPrototroph + Auxotroph"``), evenly spaced; two lines sit where
    # they always did. A third line is drawn no taller than 70% of the pitch.
    header = [experiment_name, *pos_label.split("\n")]
    pitch = pad_y // (len(header) + 1)
    max_h = int(pitch * 0.7) if len(header) > 2 else None
    for k, line in enumerate(header, start=1):
        _put(line, k * pitch + int(font_scale * 14), max_h)
    _put(f"Frame {frame_no}" + (f" - {note}" if note else ""), sq - pad_y // 2)
    if split_label:
        _put(f"Condition: {split_label}", sq - pad_y // 4)

    return out


# ── Per-position rendering ────────────────────────────────────────────────────


def _label_for_frame(
    frame_no: int,
    split_label_ranges: list[tuple[str | None, int, int]] | None,
    default: str | None = None,
) -> str | None:
    """Condition label for one frame from the split ranges (open-ended fe ≤ 0).

    Split ranges are per-frame condition labels within ONE movie, not file
    separators — so every render path resolves the overlay label the same way.
    """
    if split_label_ranges:
        for s_label, s_fs, s_fe in split_label_ranges:
            if s_fs <= frame_no and (s_fe <= 0 or frame_no <= s_fe):
                return s_label
    return default


def _movie_is_empty(path: Path) -> bool:
    """A missing or ~0-byte output — the signature of a failed encode."""
    try:
        return (not path.exists()) or path.stat().st_size < 1024
    except OSError:
        return True


def _render_position(
    src_dir: Path,
    pos_name: str,
    active_channels: list[tuple[str, ChannelPaint]],
    start_frame: int,
    end_frame: int,
    output_path: Path,
    *,
    fps: int,
    quality: int,
    boost_factor: float,
    tiff_source: str,
    tiff_dir: str = _DEFAULT_TIFF_DIR,
    config: Mapping[str, Any] | None = None,
    split_label: str | None,
    split_label_ranges: list[tuple[str | None, int, int]] | None = None,
    progress_callback: ProgressCallback | None,
    test: bool,
    pos_label: str | None = None,
    dark_background: bool = True,
    gpu_encode: str = "auto",
    denoised_root: Path | None = None,
    painted: list[str] | None = None,
) -> bool:
    """Render one position to an MP4 file. Returns True on success.

    ``start_frame``/``end_frame`` are inclusive absolute frame numbers
    (``end_frame <= 0``: open-ended); see ``_position_timeline`` for which
    frames are drawn when channels disagree. ``painted``, when given, is set to
    the channels the published movie painted per cell, after the refusals
    (`_plan_cell_paint`); replaced, so a CPU retry lists them once.
    """
    # List each channel's frames + resolve its crop/stab applicability ONCE, not
    # per frame: over a network share (CIFS/SMB) `_sorted_tiff_files` (a glob) and
    # `_is_denoised_dir` are metadata round-trips, so calling them inside the
    # 100s-of-frames loop turned rendering into a per-frame readdir storm (cheap
    # on a local disk, pathological over SMB). See PLAN Known issues / movies perf.
    maps = _position_frame_maps(
        src_dir,
        pos_name,
        active_channels,
        tiff_source,
        tiff_dir,
        denoised_root,
        config=config,
    )
    if not maps:
        logger.warning("%s: no TIFF channels found, skipping.", pos_name)
        return False

    timeline, dropped = _position_timeline(maps, start_frame, end_frame, test=test)
    if not timeline:
        logger.warning(
            "%s: no frame in the requested range %d-%s (available %s), skipping.",
            pos_name,
            start_frame,
            end_frame if end_frame > 0 else "end",
            _available_span(maps),
        )
        return False
    if dropped:
        logger.warning(
            "%s: %d frame(s) in range are missing from at least one channel — "
            "not drawn (a composite never mixes acquisition times).",
            pos_name,
            dropped,
        )

    crop_stab_applier: Callable[[np.ndarray, int], np.ndarray] | None = None
    if tiff_source in {"crop_stab", "crop_stab_denoised"}:
        crop_stab_applier, warning = _build_position_crop_stab_applier(
            pos_name,
            config,
            source_dir=src_dir,
            tiff_dir=tiff_dir,
        )
        if warning:
            _emit(progress_callback, f"[warning] {pos_name}: {warning}")

    channel_frames = [
        (
            ch,
            colour,
            fmap,
            crop_stab_applier
            if (crop_stab_applier is not None and not _is_denoised_dir(ch_dir))
            else None,
        )
        for ch, colour, ch_dir, fmap in maps
    ]

    _, _, ref_map, ref_applier = channel_frames[0]
    ref_arr = _load_tiff(ref_map.by_frame[timeline[0]], ref_map.restore_contrast)
    if ref_applier is not None:
        ref_arr = ref_applier(ref_arr, ref_map.applier_frame(timeline[0]))
    h, w = ref_arr.shape[:2]
    del ref_arr

    cell_plan = _plan_cell_paint(
        config,
        src_dir,
        pos_name,
        [(ch, colour) for ch, colour, _, _ in channel_frames],
        tiff_source=tiff_source,
        frame_shape=lambda: (h, w),
    )
    channel_frames = [
        (ch, cell_plan.paints[ch], fmap, applier)
        for ch, _colour, fmap, applier in channel_frames
    ]

    sq, pad_y, pad_x = _padded_frame_dims(h, w)
    experiment_name = _experiment_name(config, src_dir)
    effective_pos_label = (
        pos_label
        if pos_label
        else (display_position(config, pos_name) if config else pos_name)
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    writer = _open_video_writer(
        output_path, fps, sq, sq, quality, gpu_encode=gpu_encode
    )
    try:
        for i, frame_no in enumerate(timeline):
            report_job_progress(i, len(timeline))
            composed_channels: list[tuple[np.ndarray, ChannelPaint]] = []
            # Every channel holds `frame_no` — the timeline is their intersection.
            for ch, colour, fmap, applier in channel_frames:
                arr = _load_tiff(fmap.by_frame[frame_no], fmap.restore_contrast)
                if applier is not None:
                    arr = applier(arr, fmap.applier_frame(frame_no))
                normed = _normalise_frame(
                    arr,
                    is_phase=is_phase_channel(ch),
                    paint=colour,
                    cells=cell_plan.cells(ch, frame_no),
                )
                composed_channels.append((normed, colour))

            bgr = _compose_rgb(composed_channels, boost_factor)
            bgr = _make_padded_frame(
                bgr,
                sq,
                pad_y,
                pad_x,
                experiment_name=experiment_name,
                pos_label=effective_pos_label,
                frame_no=frame_no,
                split_label=_label_for_frame(frame_no, split_label_ranges, split_label),
                dark_background=dark_background,
                **cell_plan.note_kwargs(frame_no),
            )
            writer.write(bgr)
            del composed_channels, bgr
    except BaseException:
        writer.abort()  # a render that raised publishes nothing
        raise
    finally:
        gc.collect()
    writer.release()  # publishes the movie; raises if the encode wrote nothing
    cell_plan.log_counts(pos_name)
    if painted is not None:
        painted[:] = sorted(cell_plan.sources)
    _emit(
        progress_callback,
        f"{pos_name}: wrote {output_path.name} ({len(timeline)} frames)",
    )
    return True


def _multipanel_layout(
    n: int,
    rows_override: int | None = None,
    cols_override: int | None = None,
) -> tuple[int, int]:
    import math

    if rows_override and cols_override:
        return rows_override, cols_override
    if cols_override:
        return math.ceil(n / cols_override), cols_override
    if rows_override:
        return rows_override, math.ceil(n / rows_override)
    cols = math.ceil(math.sqrt(n))
    rows = math.ceil(n / cols)
    return rows, cols


def _blank_slots(
    config: Mapping[str, Any] | None,
    slots: Sequence[str | None],
    drawn: Collection[str],
    positions: Collection[str],
    *,
    test: bool,
    refused: Mapping[str, str] | None = None,
    out_of_range: Collection[str] = (),
) -> list[dict[str, Any]]:
    """Each named multipanel slot the render leaves blank, and why.

    A slot naming a position with no frames, or one outside the movie's
    positions, was drawn in the band colour and the run said nothing. An empty slot is a choice and is not listed; neither, under
    `test`, is a slot whose position the test reduction left out. A slot naming
    an image since cut into chambers is drawn uncut (`_uncut_slot_images`), so
    it is not blank; one whose chambers the movie does not render is outside
    its positions, as any other.

    Args:
        config: The experiment's config, read for the images cut into chambers;
            `None` knows of none.
        slots: The grid's slots in row-major order, `None` or `""` for an empty one.
        drawn: The positions the render has frames for.
        positions: The positions the movie renders (test-reduced under `test`).
        test: Whether this is a `--test` render.
        refused: The names whose crop/stab geometry the render refuses ([INV-06]
            at use), each with the refusal; their slot says it.
        out_of_range: The drawn positions none of whose frames falls in the
            movie's range: their slot is blank for the whole movie.
    """
    chambers = chambered_images(config) if config is not None else {}
    out: list[dict[str, Any]] = []
    for index, name in enumerate(slots, start=1):
        if not name or (name in drawn and name not in out_of_range):
            continue
        cut = chambers.get(name, [])
        if name in out_of_range:
            why = "which has no frame in the movie's range: drawn blank"
        elif refused and name in refused:
            why = f"refused ({refused[name]}): drawn blank"
        elif cut and any(c in positions for c in cut):
            # Drawn uncut (`_uncut_slot_images`) had it any frames.
            why = (
                f"an image cut into chambers ({', '.join(cut)}) with no frames "
                "to draw: drawn blank"
            )
        elif name in positions:
            why = "which has no frames to draw: drawn blank"
        elif not test:
            why = "which is not among the positions the movie renders: drawn blank"
        else:
            continue
        out.append(
            {
                "slot": index,
                "position": name,
                "chambers": list(cut),
                "message": f"multipanel: slot {index} names {name}, {why}",
            }
        )
    return out


def _uncut_slot_images(
    config: Mapping[str, Any] | None,
    slot_assignments: Sequence[str] | None,
    positions: Collection[str],
) -> list[str]:
    """The images cut into chambers that a multipanel slot still names, drawn uncut.

    A slot that names an image since cut into chambers keeps drawing that image
    whole, as before the cut, until the user names chambers in the slots (user,
    2026-12-01): never blank, never one of its chambers, and no
    panel is added for the chambers no slot names. Only while the movie renders
    one of its chambers (`positions`, test-reduced under `--test`): an image none
    of whose chambers is rendered is outside the movie, as any position is.

    Args:
        config: The experiment's config, read for the images cut into chambers;
            `None` knows of none.
        slot_assignments: The grid's slots as configured, `None` for no grid.
        positions: The positions the movie renders.
    """
    if config is None or not slot_assignments:
        return []
    chambers = chambered_images(config)
    out: list[str] = []
    for name in slot_assignments:
        cut = chambers.get(name or "", [])
        if cut and name not in out and any(c in positions for c in cut):
            out.append(name)
    return out


def _grid_names(
    slot_assignments: Sequence[str] | None,
    positions: Sequence[str],
    uncut: Sequence[str],
) -> list[str]:
    """The names a multipanel grid has a panel for, in order.

    With no slots every position is a panel; with slots, only a name a slot holds
    (a position, or an image drawn uncut, `_uncut_slot_images`). A refusal of a
    name outside these fails nothing: the grid never draws it.

    Args:
        slot_assignments: The grid's slots as configured, `None` for no grid.
        positions: The positions the movie renders (test-reduced under `--test`).
        uncut: The images a slot draws uncut.
    """
    if slot_assignments is None:
        return list(positions)
    known = {*positions, *uncut}
    return [n for n in dict.fromkeys(slot_assignments) if n and n in known]


def _render_multipanel(
    src_dir: Path,
    positions: list[str],
    active_channels: list[tuple[str, ChannelPaint]],
    start_frame: int,
    end_frame: int,
    output_path: Path,
    *,
    fps: int,
    quality: int,
    boost_factor: float,
    tiff_source: str,
    tiff_dir: str = _DEFAULT_TIFF_DIR,
    config: Mapping[str, Any] | None = None,
    split_label: str | None,
    split_label_ranges: list[tuple[str | None, int, int]] | None = None,
    progress_callback: ProgressCallback | None,
    test: bool,
    dark_background: bool = True,
    gpu_encode: str = "auto",
    rows_override: int | None = None,
    cols_override: int | None = None,
    slot_assignments: list[str] | None = None,
    treatment_by_position: Mapping[str, str] | None = None,
    denoised_root: Path | None = None,
    blank_slots: list[dict[str, Any]] | None = None,
    refused: Mapping[str, str] | None = None,
    painted: list[str] | None = None,
) -> bool:
    """Render all positions into a single multipanel MP4.

    When slot_assignments is provided it is a flat list of position names (one
    per grid slot, row-major order).  Empty strings produce panels in the band
    colour (black, or white with ``dark_background`` off).  The
    grid dimensions come from rows_override/cols_override; if omitted they are
    derived from len(slot_assignments) via _multipanel_layout. Each named slot
    the written movie draws blank is listed in ``blank_slots`` when given
    (replaced, so a retried render lists it once; `_blank_slots`).
    A slot naming an image since cut into chambers draws that image uncut
    (`_uncut_slot_images`). A name in ``refused`` (its crop/stab
    geometry refused at use, asked once by `run()`) is never drawn.
    ``painted``, when given, is set to the channels painted per cell in any
    panel the published movie draws (replaced, as ``blank_slots`` is).
    """
    uncut = _uncut_slot_images(config, slot_assignments, positions)
    drawn_names = [
        n
        for n in [*positions, *(n for n in uncut if n not in positions)]
        if not (refused and n in refused)
    ]
    # List each panel's channel frames ONCE (same network-share readdir-storm
    # fix as _render_position): the frame loop is nested frames × panels ×
    # channels, so a per-frame listing here would be N× worse.
    pos_maps: dict[str, list[tuple[str, ChannelPaint, Path, _FrameMap]]] = {}
    for pos_name in drawn_names:
        # Per position, through the same door the single-TIFF and LIF paths use.
        # The frame loop below reads `pos_maps[pos]`, so resolving here is all it takes
        # for each panel to carry its own declaration and its own preset's colours.
        maps = _position_frame_maps(
            src_dir,
            pos_name,
            _position_render_channels(
                config,
                pos_name,
                active_channels,
                treatment_by_position,
            )
            if config is not None
            else active_channels,
            tiff_source,
            tiff_dir,
            denoised_root,
            config=config,
        )
        if maps:
            pos_maps[pos_name] = maps

    kept = [p for p in drawn_names if p in pos_maps]
    if not kept:
        logger.warning("multipanel: no valid positions found, skipping.")
        return False

    # Build per-position crop/stab appliers
    pos_appliers: dict[str, Callable[[np.ndarray, int], np.ndarray] | None] = {}
    if tiff_source in {"crop_stab", "crop_stab_denoised"}:
        for pos_name in kept:
            applier, warning = _build_position_crop_stab_applier(
                pos_name,
                config,
                source_dir=src_dir,
                tiff_dir=tiff_dir,
            )
            if warning:
                _emit(progress_callback, f"[warning] {pos_name}: {warning}")
            pos_appliers[pos_name] = applier

    timeline, drawable = _multipanel_timeline(
        pos_maps, start_frame, end_frame, test=test
    )
    if not timeline:
        logger.warning(
            "multipanel: no frame in the requested range %d-%s drawable at any "
            "position, skipping.",
            start_frame,
            end_frame if end_frame > 0 else "end",
        )
        return False
    # A panel with frames, none of them in range, is drawn blank for the whole
    # movie: listed with the blank slots below, which `run()` says once after the
    # encoder retry (it was a log line here, said twice on a retry).
    out_of_range = [p for p in kept if not drawable[p]]

    pos_channel_frames = {
        pos_name: [
            (
                ch,
                colour,
                fmap,
                pos_appliers.get(pos_name)
                if (
                    pos_appliers.get(pos_name) is not None
                    and not _is_denoised_dir(ch_dir)
                )
                else None,
            )
            for ch, colour, ch_dir, fmap in maps
        ]
        for pos_name, maps in pos_maps.items()
    }

    def _panel_shape(pos_name: str) -> tuple[int, ...]:
        # The position's own first drawable frame: a panel is resized to the grid's
        # size only after it is drawn, so its masks must match its OWN frames.
        _ch, _colour, fmap, applier = pos_channel_frames[pos_name][0]
        frame_no = min(drawable[pos_name]) if drawable[pos_name] else min(fmap.by_frame)
        arr = _load_tiff(fmap.by_frame[frame_no], fmap.restore_contrast)
        if applier is not None:
            arr = applier(arr, fmap.applier_frame(frame_no))
        return arr.shape[:2]

    cell_plans: dict[str, _CellPaintPlan] = {}
    for pos_name, frames in pos_channel_frames.items():
        plan = _plan_cell_paint(
            config,
            src_dir,
            pos_name,
            [(ch, colour) for ch, colour, _, _ in frames],
            tiff_source=tiff_source,
            frame_shape=lambda pos_name=pos_name: _panel_shape(pos_name),
        )
        cell_plans[pos_name] = plan
        pos_channel_frames[pos_name] = [
            (ch, plan.paints[ch], fmap, applier) for ch, _c, fmap, applier in frames
        ]

    # Panel size from the first frame any position draws, a slot's position
    # first: an image drawn uncut in a grid of its own is sized as itself, never
    # squashed to one of its chambers' crops.
    first_frame = timeline[0]
    slotted = [s for s in (slot_assignments or []) if s and s in pos_maps]
    ref_pos = next(p for p in [*slotted, *kept] if first_frame in drawable[p])
    _, _, ref_map, ref_applier = pos_channel_frames[ref_pos][0]
    ref_arr = _load_tiff(ref_map.by_frame[first_frame], ref_map.restore_contrast)
    if ref_applier is not None:
        ref_arr = ref_applier(ref_arr, ref_map.applier_frame(first_frame))
    panel_h, panel_w = ref_arr.shape[:2]
    del ref_arr

    panel_sq, panel_pad_y, panel_pad_x = _padded_frame_dims(panel_h, panel_w)
    experiment_name = _experiment_name(config, src_dir)

    # Determine grid dimensions and per-slot position mapping
    if slot_assignments is not None:
        # User-defined grid: use assignments as the authoritative slot list
        n_slots = len(slot_assignments)
        rows, cols = _multipanel_layout(n_slots, rows_override, cols_override)
        grid_slots: list[str | None] = [a if a else None for a in slot_assignments]
    else:
        rows, cols = _multipanel_layout(len(kept), rows_override, cols_override)
        grid_slots = list(kept)  # type: ignore[assignment]

    canvas_w = panel_sq * cols
    canvas_h = panel_sq * rows

    output_path.parent.mkdir(parents=True, exist_ok=True)
    writer = _open_video_writer(
        output_path, fps, canvas_w, canvas_h, quality, gpu_encode=gpu_encode
    )
    try:
        for i, mp_frame_no in enumerate(timeline):
            report_job_progress(i, len(timeline))
            # An empty slot, and a grid cell past the last slot, take the band
            # colour; a panel with no image at this frame stays black.
            canvas = np.full(
                (canvas_h, canvas_w, 3),
                _band_value(dark_background),
                dtype=np.uint8,
            )

            for panel_idx, pos_name_or_none in enumerate(grid_slots):
                r = panel_idx // cols
                c = panel_idx % cols
                y0, x0 = r * panel_sq, c * panel_sq

                # Empty slot or position not in available TIFFs → leave the band colour
                if not pos_name_or_none or pos_name_or_none not in pos_maps:
                    continue
                pos_name = pos_name_or_none

                composed: list[tuple[np.ndarray, ChannelPaint]] = []
                present = mp_frame_no in drawable[pos_name]
                if present:
                    for ch, colour, fmap, applier in pos_channel_frames[pos_name]:
                        arr = _load_tiff(
                            fmap.by_frame[mp_frame_no], fmap.restore_contrast
                        )
                        if applier is not None:
                            arr = applier(arr, fmap.applier_frame(mp_frame_no))
                        normed = _normalise_frame(
                            arr,
                            is_phase=is_phase_channel(ch),
                            paint=colour,
                            cells=cell_plans[pos_name].cells(ch, mp_frame_no),
                        )
                        composed.append((normed, colour))
                    panel_bgr = _compose_rgb(composed, boost_factor)
                    ph, pw = panel_bgr.shape[:2]
                    if ph != panel_h or pw != panel_w:
                        import cv2

                        panel_bgr = cv2.resize(panel_bgr, (panel_w, panel_h))
                else:
                    # This position has no image at this frame: draw it blank and
                    # say so, rather than borrow another acquisition time.
                    panel_bgr = np.zeros((panel_h, panel_w, 3), dtype=np.uint8)
                padded_kwargs: dict[str, Any] = {}
                if not present:
                    padded_kwargs["note"] = "no image at this frame"
                else:
                    padded_kwargs.update(cell_plans[pos_name].note_kwargs(mp_frame_no))
                panel_bgr = _make_padded_frame(
                    panel_bgr,
                    panel_sq,
                    panel_pad_y,
                    panel_pad_x,
                    experiment_name=experiment_name,
                    pos_label=display_position(config, pos_name)
                    if config
                    else pos_name,
                    frame_no=mp_frame_no,
                    split_label=_label_for_frame(
                        mp_frame_no, split_label_ranges, split_label
                    ),
                    dark_background=dark_background,
                    **padded_kwargs,
                )
                canvas[y0 : y0 + panel_sq, x0 : x0 + panel_sq] = panel_bgr
                del composed, panel_bgr

            writer.write(canvas)
            del canvas
    except BaseException:
        writer.abort()  # a render that raised publishes nothing
        raise
    finally:
        gc.collect()
    writer.release()  # publishes the movie; raises if the encode wrote nothing
    for pos_name, plan in cell_plans.items():
        plan.log_counts(pos_name)
    if painted is not None:
        painted[:] = sorted(
            {
                ch
                for name in grid_slots
                if name and name in cell_plans
                for ch in cell_plans[name].sources
            }
        )
    n_filled = sum(1 for s in grid_slots if s and s in pos_maps)
    msg = f"multipanel: wrote {output_path.name} ({len(timeline)} frames, {n_filled}/{len(grid_slots)} slots filled)"
    _emit(progress_callback, msg)
    # Listed once the movie is published, and replaced: a GPU encode retried on
    # the CPU runs this function twice. `run()` says them once the retry is over.
    if blank_slots is not None:
        blank_slots[:] = _blank_slots(
            config,
            grid_slots,
            pos_maps,
            positions,
            test=test,
            refused=refused,
            out_of_range=out_of_range,
        )
        if slot_assignments is None:
            # The grid is the positions with frames: one with none is left out of
            # it, named as a blank slot is, never dropped unsaid.
            blank_slots.extend(
                {
                    "slot": None,
                    "position": name,
                    "chambers": [],
                    "message": (
                        f"multipanel: {name} has no frames to draw: left out of "
                        "the grid"
                    ),
                }
                for name in drawn_names
                if name not in pos_maps
            )
    return True


# ── LIF / ND2 direct-read helpers ─────────────────────────────────────────────


def _lif_open(path: Path) -> Any:
    from friendchip.io.tiff_set import open_raw_image

    return open_raw_image(path)


def _lif_close(img: Any) -> None:
    with contextlib.suppress(Exception):
        img.reader.close()


def _lif_scene_count(img: Any) -> int:
    try:
        scenes = img.scenes
        return len(scenes) if isinstance(scenes, (list, tuple)) else int(scenes)
    except Exception:  # noqa: BLE001 - besteffort
        return 1


def _lif_frame_count(img: Any) -> int:
    try:
        dims = img.dims
        if hasattr(dims, "T"):
            return int(dims.T)
        return int(img.shape[list(img.dims.order).index("T")])
    except Exception:  # noqa: BLE001 - besteffort
        return 0


def _lif_channel_labels(img: Any, naming: Any = None) -> list[str | None]:
    """Each raw channel's stored name — the same rule bio2tiff exports under
    (`image.channels.name_channels`), so a LIF-direct movie finds
    the channels the Tiff tree calls by those names; None where nobody named it."""
    from friendchip.image.channels import NamingInputs, get_scene_channel_names

    return list((naming or NamingInputs()).name(get_scene_channel_names(img)).labels)


def _lif_frame_shape(
    lif_src: tuple[Path, int, list[str | None], int] | None,
) -> tuple[int, int] | None:
    """``(height, width)`` of a raw file's frames at its scene, from the file's
    metadata (no frame read), or None when it cannot be told."""
    if lif_src is None:
        return None
    img = None
    try:
        img = _lif_open(lif_src[0])
        img.set_scene(lif_src[1])
        return int(img.dims.Y), int(img.dims.X)
    except Exception:
        logger.debug("could not size the frames of %s", lif_src[0], exc_info=True)
        return None
    finally:
        if img is not None:
            _lif_close(img)


def _lif_read_frame(img: Any, frame_idx: int, channel_idx: int) -> np.ndarray:
    data = img.get_image_data("YX", T=frame_idx, C=channel_idx)
    return np.asarray(data)


def _experiment_name(config: Mapping[str, Any] | None, src_dir: Path) -> str:
    """The name burned into a movie's overlay.

    Not the source directory's basename: under "Work locally" staging that is
    the scratch directory (`run1`), so every frame of every movie would be
    captioned with it instead of the experiment. Reads the identity directory,
    which is the origin when staged and `src_dir` otherwise.
    """
    identity = experiment_identity_directory(config or {})
    # staging-exempt: this IS the door; the fallback is the unconfigured case.
    return Path(identity).name if identity else src_dir.name


def _lif_scene_index(image_dir: Path) -> list[tuple[Path, int]]:
    """``(file, scene count)`` for every LIF/ND2 in `image_dir`, each opened ONCE.

    `_find_lif_position` used to open every file per POSITION just to count its
    scenes — N positions x M files opens of a raw acquisition over CIFS. A file that cannot be opened counts 0 scenes, as it skipped.
    """
    from friendchip.io.discovery import iter_microscopy_files

    index: list[tuple[Path, int]] = []
    for fpath in sorted(iter_microscopy_files(image_dir)):
        img = None
        try:
            img = _lif_open(fpath)
            index.append((fpath, _lif_scene_count(img)))
        except Exception:  # noqa: BLE001 - besteffort: an unreadable file has no scenes
            index.append((fpath, 0))
        finally:
            if img is not None:
                _lif_close(img)
    return index


def _find_lif_position(
    image_dir: Path,
    pos_name: str,
    scene_index: list[tuple[Path, int]] | None = None,
    naming: Any = None,
) -> tuple[Path, int, list[str | None], int] | None:
    """Return (file, scene_idx_0based, normalised_channel_labels, n_frames) or None.

    Iterates every LIF/ND2 file in `image_dir` — the directory holding the RAW
    acquisition, which under staging is the origin, not `source_directory`.
    Position name is mapped to a scene index as Pos01→0, Pos02→1, etc.
    ``scene_index`` (`_lif_scene_index`, built once per run) spares the opens of
    files that do not hold that scene.
    """
    number = _parse_position_index(pos_name)
    if number is None:
        return None
    scene_idx = number - 1  # "Pos01" → 0
    for fpath, n_scenes in (
        scene_index if scene_index is not None else _lif_scene_index(image_dir)
    ):
        if scene_idx >= n_scenes:
            continue
        img = None
        try:
            img = _lif_open(fpath)
            img.set_scene(scene_idx)
            labels = _lif_channel_labels(img, naming)
            n_frames = _lif_frame_count(img)
            if n_frames > 0:
                return fpath, scene_idx, labels, n_frames
        except Exception:  # noqa: BLE001 - besteffort
            pass
        finally:
            if img is not None:
                _lif_close(img)
    return None


def _lif_frame_bounds(
    start_frame: int, end_frame: int, n_frames_total: int, *, test: bool
) -> tuple[int, int]:
    """The 1-based inclusive span a LIF/ND2 render DRAWS: the request clamped to the
    file, then the first `_TEST_FRAMES` in test mode. One resolver for the render and
    the file name, so the name never states frames the movie does not hold — the
    TIFF path's rule, which this path broke with `Pos01_1-end.mp4`."""
    fs = max(1, start_frame)
    fe = min(end_frame, n_frames_total) if end_frame > 0 else n_frames_total
    if test:
        fe = min(fe, fs + _TEST_FRAMES - 1)
    return fs, fe


def _declined(skipped: list[str] | None, reason: str) -> bool:
    """Record a benign LIF skip reason and return False."""
    if skipped is not None:
        skipped.append(reason)
    return False


def _render_lif_position(
    src_dir: Path,
    pos_name: str,
    active_channels: list[tuple[str, ChannelPaint]],
    start_frame: int,  # 1-based, inclusive
    end_frame: int,  # 1-based, inclusive; 0 = all frames
    output_path: Path,
    *,
    fps: int,
    quality: int,
    boost_factor: float,
    pos_crop_stab_config: Mapping[str, Any] | None,
    split_label: str | None,
    progress_callback: ProgressCallback | None,
    test: bool,
    pos_label: str | None = None,
    dark_background: bool = True,
    gpu_encode: str = "auto",
    split_label_ranges: list[tuple[str | None, int, int]] | None = None,
    image_dir: Path | None = None,
    experiment_name: str | None = None,
    skipped: list[str] | None = None,
    scene_index: list[tuple[Path, int]] | None = None,
    config: Mapping[str, Any] | None = None,
    lif_src: tuple[Path, int, list[str | None], int] | None = None,
    apply_crop_stab: bool = True,
    painted: list[str] | None = None,
    not_drawn: list[str] | None = None,
) -> bool:
    """Render one position directly from the source LIF/ND2 file.

    Returns False for a skip and raises on a render failure. A missing
    source file, no matching channel and an empty frame range are skips. Never turn a
    render error into False: the stage would pass, and the CPU retry would not run.

    With ``apply_crop_stab`` off (`lif_no_crop_stab`) the frames are drawn as acquired,
    with no crop, shift or turn. With it on, the caller must already have
    asked the [INV-06] door.

    Under "Work locally" the raw file stays on the share. ``image_dir`` is the directory
    that holds it, and ``experiment_name`` goes in the overlay. Both fall back to
    ``src_dir``.

    Two lists are replaced when given. ``painted`` gets the channels the published movie
    painted per cell. ``not_drawn`` gets the asked-for channels the file does not hold.
    """
    if lif_src is None:
        lif_src = _find_lif_position(
            image_dir or src_dir,
            source_position(config, pos_name),
            scene_index=scene_index,
            naming=channel_naming_inputs(config, src_dir)
            if config is not None
            else None,
        )
    if lif_src is None:
        logger.warning(
            "%s: no source LIF/ND2 file found for LIF mode, skipping.", pos_name
        )
        return _declined(skipped, "no source LIF/ND2 file")

    fpath, scene_idx, labels, n_frames_total = lif_src
    if n_frames_total == 0:
        logger.warning("%s: source file reports 0 frames, skipping.", pos_name)
        return _declined(skipped, "source file reports 0 frames")

    # Map active channel names → file channel indices
    label_lower = {lbl.lower(): i for i, lbl in enumerate(labels) if lbl}
    channel_indices: list[tuple[str, ChannelPaint, int]] = []
    for ch, colour in active_channels:
        idx = label_lower.get(ch.lower())
        if idx is not None:
            channel_indices.append((ch, colour, idx))
        else:
            logger.warning(
                "%s: channel %r absent in LIF (available: %s), skipping channel.",
                pos_name,
                ch,
                labels,
            )
    if not_drawn is not None:
        drawn = {ch for ch, _c, _i in channel_indices}
        not_drawn[:] = [ch for ch, _c in active_channels if ch not in drawn]
    if not channel_indices:
        logger.warning("%s: no matching channels in LIF, skipping.", pos_name)
        return _declined(skipped, "no matching channels in the file")

    fs, fe = _lif_frame_bounds(start_frame, end_frame, n_frames_total, test=test)
    if fs > fe:
        logger.warning(
            "%s: LIF frame range %d-%d is empty, skipping.", pos_name, fs, fe
        )
        return _declined(skipped, f"frame range {fs}-{fe} is empty")

    # staging-exempt: the caller resolved it via _experiment_name; this is the
    # fallback for a direct call in a test or an unstaged render.
    experiment_name = experiment_name or src_dir.name
    effective_pos_label = pos_label if pos_label else pos_name

    img = None
    try:
        img = _lif_open(fpath)
        img.set_scene(scene_idx)

        # Crop and stabilisation through the doors every other consumer uses
        # (`_crop_roi_from_config`, `_stab_rect_from_config`,
        # `_apply_shift_and_crop`). CROP IS RESOLVED ON ITS OWN: a
        # crop-only position is cropped; stabilisation also needs a
        # stab rect.
        pos_cfg = {
            "crop_stabilisation": {
                "positions": {pos_name: dict(pos_crop_stab_config or {})}
            }
        }
        roi = _crop_roi_from_config(pos_cfg, pos_name)
        stab_rect = _stab_rect_from_config(pos_cfg, pos_name)
        # The turn is the image's, from the experiment config.
        rotation = _rotation_from_config(config, pos_name) if apply_crop_stab else 0.0
        shift_of = (
            _lif_shift_source(
                img,
                pos_name,
                label_lower,
                roi=roi,
                stab_rect=stab_rect,
                config=config,
                src_dir=src_dir,
            )
            if apply_crop_stab
            else None
        )

        def _register(arr: np.ndarray, frame_0based: int) -> np.ndarray:
            if not apply_crop_stab:
                return arr
            if shift_of is not None:
                tx, ty = shift_of(frame_0based)
                return _apply_shift_and_crop(arr, tx, ty, roi, rotation_deg=rotation)
            if roi is None and not rotation:
                return arr
            return _apply_shift_and_crop(arr, 0.0, 0.0, roi, rotation_deg=rotation)

        # Reference frame to get image dimensions after crop
        ref_raw = _register(_lif_read_frame(img, fs - 1, channel_indices[0][2]), fs - 1)
        h, w = ref_raw.shape[:2]
        del ref_raw

        # The lineage tables number frames 1-based, as the exported TIFFs do.
        cell_plan = _plan_cell_paint(
            config,
            src_dir,
            pos_name,
            [(ch, colour) for ch, colour, _ in channel_indices],
            tiff_source=_tiff_source(_section(config, "movies")) if config else "lif",
            frame_shape=lambda: (h, w),
        )
        channel_indices = [
            (ch, cell_plan.paints[ch], idx) for ch, _colour, idx in channel_indices
        ]

        sq, pad_y, pad_x = _padded_frame_dims(h, w)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        writer = _open_video_writer(
            output_path, fps, sq, sq, quality, gpu_encode=gpu_encode
        )
        try:
            for frame_0based in range(fs - 1, fe):
                composed: list[tuple[np.ndarray, ChannelPaint]] = []
                for ch, colour, ch_file_idx in channel_indices:
                    # The raw acquisition, crop/stab at most: never
                    # denoised.
                    arr = _register(
                        _lif_read_frame(img, frame_0based, ch_file_idx), frame_0based
                    )
                    normed = _normalise_frame(
                        arr,
                        is_phase=is_phase_channel(ch),
                        paint=colour,
                        cells=cell_plan.cells(ch, frame_0based + 1),
                    )
                    composed.append((normed, colour))

                bgr = _compose_rgb(composed, boost_factor)
                frame_no = frame_0based + 1  # display as 1-based
                bgr = _make_padded_frame(
                    bgr,
                    sq,
                    pad_y,
                    pad_x,
                    experiment_name=experiment_name,
                    pos_label=effective_pos_label,
                    frame_no=frame_no,
                    split_label=_label_for_frame(
                        frame_no, split_label_ranges, split_label
                    ),
                    dark_background=dark_background,
                    **cell_plan.note_kwargs(frame_no),
                )
                writer.write(bgr)
                del composed, bgr
        except BaseException:
            writer.abort()  # a render that raised publishes nothing
            raise
        finally:
            gc.collect()
        writer.release()  # publishes the movie; raises if the encode wrote nothing
        cell_plan.log_counts(pos_name)
        if painted is not None:
            painted[:] = sorted(cell_plan.sources)
        msg = f"{pos_name}: wrote {output_path.name} ({fe - fs + 1} frames from LIF)"
        _emit(progress_callback, msg)
        return True
    finally:
        if img is not None:
            _lif_close(img)


def _contiguous_label_ranges(
    entries: list[tuple[str | None, int]],
) -> list[tuple[str | None, int, int]]:
    """[(label, start), ...] -> contiguous [(label, start, end), ...].

    The condition timeline must cover EVERY acquired frame, so ends are derived
    from the next label's start rather than declared: each label runs to one frame
    before the next begins and the last runs to _FRAME_UNSET (all remaining). The
    first label is pulled back to frame 1 — a frame before the first declared start
    is still in some condition, and a blank `Condition:` overlay inside the
    acquisition reads as a missing medium rather than an undeclared one.
    """
    if not entries:
        return []
    entries = sorted(entries, key=lambda x: x[1])
    result: list[tuple[str | None, int, int]] = []
    for i, (name, sf) in enumerate(entries):
        start = 1 if i == 0 else sf
        end = entries[i + 1][1] - 1 if i + 1 < len(entries) else _FRAME_UNSET
        result.append((name, start, end))
    return result


def _condition_label_ranges(
    config: Mapping[str, Any], mv_cfg: Mapping[str, Any]
) -> list[tuple[str | None, int, int]] | None:
    """The per-frame condition overlay for every render path.

    ``movies.timelapse_labels`` when set; otherwise a contiguous reading of the
    analysis splits — their STARTS only, with ends re-derived, so an inset or
    gapped analysis window still yields an unbroken overlay. That fallback names
    the switch at the analysis start, which is later than the bench switch when the
    ranges are inset; set ``timelapse_labels`` explicitly to record the real time.
    """
    # `movies.timelapse_labels` is the DISPLAY timeline, not the analysis window
    # (the split refactor plan); entries carry only a start, so ends are
    # derived and the overlay is contiguous by construction (`condition_timeline`).
    labels = _contiguous_label_ranges(condition_timeline(config))
    if labels:
        return labels
    splits = _resolve_split_ranges(config)
    if not splits:
        return None
    return _contiguous_label_ranges([(name, fs) for name, fs, _ in splits]) or None


def _channels_without_frames(
    config: Mapping[str, Any],
    names: Iterable[str],
    active_channels: list[tuple[str, ChannelPaint]],
    treatment_by_position: Mapping[str, str] | None,
    *,
    src_dir: Path,
    tiff_source: str,
    tiff_dir: str,
    denoised_root: Path | None,
) -> dict[str, list[str]]:
    """Per position, the channels its movie asks for that hold no frames to draw.

    Asked on the driver of each name a TIFF movie draws, through the door the
    renderer lists its frames by (`_position_render_channels`, then
    `_resolve_channel_dir`), so a channel the sample sheet declares absent is
    never named and a channel the renderer finds is never named either. Only a
    position with at least one channel to draw is listed: with none, its movie is
    a named skip already.
    """
    out: dict[str, list[str]] = {}
    for name in names:
        missing: list[str] = []
        found = False
        for ch, _paint in _position_render_channels(
            config,
            name,
            active_channels,
            treatment_by_position,
        ):
            ch_dir = _resolve_channel_dir(
                src_dir,
                name,
                ch,
                tiff_source=tiff_source,
                tiff_dir=tiff_dir,
                denoised_root=denoised_root,
                raw_pos=source_position(config, name),
            )
            if ch_dir is None:
                missing.append(ch)
            else:
                found = True
        if found and missing:
            out[name] = missing
    return out


def _not_drawn_note(
    config: Mapping[str, Any],
    not_drawn: Mapping[str, list[str]],
    *,
    tiff_source: str,
    tiff_dir: str,
    denoised_root: Path | None,
) -> str:
    """One clause per channel a written movie left out, naming its positions and
    why, or ``""``.

    Under ``crop_stab_denoised``, a reporter of
    ``acquisition.fluorescence_is_expression`` is one denoising never reaches,
    and the note says that ``crop_stab`` draws it from the exported TIFFs.
    """
    by_channel: dict[str, list[str]] = {}
    for pos, channels in not_drawn.items():
        for ch in channels:
            by_channel.setdefault(ch, []).append(pos)
    if not by_channel:
        return ""
    reporters = (
        {c.lower() for c in reporter_channels(config)}
        if tiff_source in _READS_DENOISED
        else set()
    )
    clauses: list[str] = []
    for ch, positions in by_channel.items():
        if tiff_source in _READS_DENOISED:
            why = f"the denoised set {denoised_root} holds no frames for it"
            if ch.lower() in reporters:
                why += (
                    " (denoising leaves a reporter out under "
                    "acquisition.fluorescence_is_expression; tiff_source crop_stab "
                    "draws its exported frames)"
                )
        elif tiff_source in _LIF_SOURCES:
            why = "the raw file holds no channel of that name"
        else:
            why = f"{tiff_dir} holds no frames for it"
        clauses.append(f"{ch} not drawn at {', '.join(positions)}: {why}")
    return "; ".join(clauses)


def _say_not_drawn(note: str, progress_callback: ProgressCallback | None) -> None:
    """Warn once with the not-drawn note, in the log and the progress messages."""
    if not note:
        return
    logger.warning("movies: %s", note)
    if progress_callback is not None:  # else the log line already said it
        progress_callback(f"[warning] movies: {note}")


def _render_one_position_job(
    pos_name: str,
    *,
    config: Mapping[str, Any],
    treatment_by_position: dict[str, str] | None,
    active_channels: list[tuple[str, ChannelPaint]],
    src_dir: Path,
    tiff_source: str,
    tiff_dir: str,
    split_fs: int,
    split_fe: int,
    split_label_ranges: list[tuple[str | None, int, int]] | None,
    output_base: Path,
    fps: int,
    quality: int,
    boost_factor: float,
    dark_background: bool,
    test: bool,
    denoised_root: Path | None = None,
) -> tuple[bool, str, list[str]]:
    """Single-arg adapter so ``run_jobs_parallel`` can drive ``_render_position``.

    Module-level (picklable by reference) for the multi-process backends; pure (no
    shared state) and pyplot-free (cv2/imageio frame writes). ``progress_callback``
    is ``None`` inside the worker (it can't cross a process boundary); ``_emit``
    falls back to logging. Returns ``(ok, output_path_or_error, painted)`` for
    the main thread to merge, ``painted`` the channels the movie painted per cell. The multipanel layout stays serial in ``run()`` (strict
    frame-order write) and never reaches this adapter.

    Renders ONE movie per position over the full frame span; split ranges become
    per-frame condition-label overlays (``split_label_ranges``), not separate
    files (mirrors the LIF path).
    """
    pos_preset = treatment_by_position.get(pos_name) if treatment_by_position else None
    pos_active_channels = _position_render_channels(
        config,
        pos_name,
        active_channels,
        treatment_by_position,
    )
    # [INV-06] at use, once per position (never per frame): the rects are applied
    # to every frame this movie draws. A real failure, so it RAISES and lands in
    # `exec_failures` (rc=1), unlike a benign `(False, why)` skip; siblings proceed.
    # The multipanel layout and the LIF-direct path ask the same door on the
    # driver in `run()`; the preview's `_crop_signature` only keys a
    # cache. Under `crop_stab_denoised` the door also asks each drawn channel's
    # denoised set whether it was cut under the rects of now.
    if tiff_source in _APPLIES_CROP_STAB:
        refusal = _movie_geometry_refusal(
            config,
            pos_name,
            src_dir=src_dir,
            tiff_dir=tiff_dir,
            denoised_root=denoised_root,
            channels=[ch for ch, _ in pos_active_channels],
        )
        if refusal is not None:
            raise RuntimeError(refusal)
    actual_fe = split_fe
    if split_fe == _FRAME_UNSET:
        actual_fe = _detect_position_frame_count(
            src_dir,
            pos_name,
            pos_active_channels,
            tiff_source,
            tiff_dir,
            denoised_root,
            raw_pos=source_position(config, pos_name),
        )
        if actual_fe == 0:
            return False, f"{pos_name}: no TIFFs found", []

    # One movie per position → filename carries only the frame span, no split token.
    # The span is the one the render draws (same resolver, same test reduction);
    # a range that selects nothing is a stated skip, not a render.
    span = _filename_frame_numbers(
        src_dir,
        pos_name,
        pos_active_channels,
        tiff_source,
        split_fs,
        actual_fe,
        tiff_dir,
        test=test,
        denoised_root=denoised_root,
        config=config,
    )
    if span is None:
        return (
            False,
            (f"{pos_name}: no frame in the requested range {split_fs}-{actual_fe}"),
            [],
        )
    fn_fs, fn_fe = span
    output_path = output_base / f"{pos_name}_{fn_fs}-{fn_fe}.mp4"
    treatment_label = _position_overlay_label(
        pos_name, pos_preset, pos_active_channels, src_dir, config
    )
    gpu_encode = _gpu_encode_setting(config)
    painted: list[str] = []

    def _do(encoder: str) -> bool:
        return _render_position(
            src_dir,
            pos_name,
            pos_active_channels,
            split_fs,
            actual_fe,
            output_path,
            fps=fps,
            quality=quality,
            boost_factor=boost_factor,
            tiff_source=tiff_source,
            tiff_dir=tiff_dir,
            config=config,
            split_label=None,
            split_label_ranges=split_label_ranges,
            progress_callback=None,
            test=test,
            pos_label=treatment_label,
            dark_background=dark_background,
            gpu_encode=encoder,
            denoised_root=denoised_root,
            painted=painted,
        )

    # Harden against a busy-GPU 0-byte movie: if the GPU (NVENC) encode fails or
    # yields an empty file — e.g. NVENC session contention when several positions
    # hit the encode step at once — retry once on the CPU encoder so a
    # transient GPU hiccup never leaves a 0-byte output. A genuine double-failure
    # (both encoders) is a real error → raise so it fails the stage (exec_failures),
    # not counted as a benign skip.
    ok, err = _render_with_cpu_fallback(_do, output_path, pos_name, gpu_encode)
    if not ok:
        raise RuntimeError(err)
    return True, str(output_path), painted


def _render_with_cpu_fallback(
    render: Callable[[str], bool],
    output_path: Path,
    label: str,
    gpu_encode: str,
) -> tuple[bool, str]:
    """Run ``render(encoder)`` on the GPU, retrying once on CPU if it fails/empties.

    A GPU (NVENC) encode can fail under session contention — ffmpeg dies and
    leaves a 0-byte file, and ``FfmpegVideoWriter.release()`` raises. When the GPU
    path was in play, fall back to ``gpu_encode="cpu"`` (libx264, mp4v without
    ffmpeg) so the movie is always produced. CPU-only runs propagate the failure
    unchanged. ``render`` returns True only after the writer PUBLISHED the movie
    (the door is atomic), so a True is this attempt's file.
    """
    gpu_in_play = _resolve_gpu_encode(gpu_encode)
    try:
        if render(gpu_encode) and not _movie_is_empty(output_path):
            return True, ""
        if not gpu_in_play:
            return False, f"{label}: encode produced no/empty output"
    except Exception as exc:  # noqa: BLE001 - boundary: fall back to CPU on any GPU-encode error
        if not gpu_in_play:
            return False, f"{label}: render failed: {exc}"
        logger.warning(
            "%s: GPU encode failed (%s); retrying on the CPU encoder", label, exc
        )
    else:
        logger.warning(
            "%s: GPU encode left an empty file; retrying on the CPU encoder", label
        )
    try:
        if render("cpu") and not _movie_is_empty(output_path):
            return True, ""
        return False, f"{label}: CPU fallback produced no/empty output"
    except Exception as exc:  # noqa: BLE001 - boundary: report the fallback failure
        return False, f"{label}: CPU fallback also failed: {exc}"


# ── Public entry point ────────────────────────────────────────────────────────


def run(
    config: Mapping[str, Any],
    *,
    test: bool = False,
    progress_callback: ProgressCallback | None = None,
) -> StageResult:
    """Render one timelapse movie per position from the TIFFs or the raw file.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`);
            `paths.source_directory`, the `movies` section, the position and channel
            selections, the frame ranges and the crop/stab rectangles are read.
        test: Test mode (`--test`): the first position and the first 20 frames of its
            timeline, under `Movies/Verifications/`.
        progress_callback: Called with each progress message (one string) on the driver;
            `None` sends them to the log at INFO instead.
    """
    src_dir_str = source_directory(config)
    if not src_dir_str:
        return StageResult("movies", 1, "movies: source_directory is not set.")
    src_dir = Path(src_dir_str).expanduser()
    if not src_dir.exists():
        return StageResult(
            "movies", 1, f"movies: source directory not found: {src_dir}"
        )
    # The LIF-direct tiff_source modes read the raw acquisition, which staging
    # leaves at the origin; the TIFF modes read src_dir as before. Equal when
    # unstaged.
    image_dir = Path(image_source_directory(config)).expanduser()

    positions = _resolve_movie_positions(config)
    if not positions:
        return StageResult(
            "movies",
            1,
            "movies: no positions selected (movies.positions and positions.selected are both empty).",
        )

    # Every switch the run reads, refused by name before anything is rendered;
    # the webapp preview answers the same refusal with HTTP 409.
    try:
        active_channels = _resolve_active_channels(config)
        use_splits = config_switch(config, "movies.use_split_ranges")
        dark_background = config_switch(config, "movies.dark_background")
        export_settings(config)  # `acquisition.contrast_adjustment`, read per channel
    except ValueError as exc:
        return StageResult("movies", 1, f"movies: {exc}")
    if not active_channels:
        return StageResult(
            "movies", 1, "movies: no channels enabled in movies.channels."
        )

    # The resolved root (`_tiff_root`: `paths.tiff_directory`, `~` expanded, absolute
    # kept), as a string every `src_dir / tiff_dir` join below reaches unchanged.
    tiff_dir = str(_tiff_root(config, src_dir))

    mv_cfg = config.get("movies", {})

    _warn_retired_position_presets(config)
    treatment_by_position = _movie_position_styles(config, src_dir)
    fps = int(mv_cfg.get("fps") or 30)
    # `is None`, not `or`: 0 is a legitimate quality (the UI's 0-100 range, CQ 51),
    # and `or` rewrote it to 100. The boost reads through the same door the preview
    # uses, so a hand-set 0 renders what the preview shows.
    raw_quality = mv_cfg.get("quality")
    quality = max(0, min(100, int(100 if raw_quality is None else raw_quality)))
    boost_factor = _boost_factor(mv_cfg)
    layout = config_choice(config, "movies.layout")
    tiff_source = _tiff_source(mv_cfg)
    gpu_encode = _gpu_encode_setting(config)
    # The configured denoised set, resolved once and only for the
    # mode that asks for it (#5b). Asked for and absent is a refusal, not the raw
    # frames under a "+ Denoising" name; never another method's set.
    denoised_root: Path | None = None
    if tiff_source in _READS_DENOISED:
        try:
            denoised_root = find_denoised_root(config, src_dir, strict=True)
        except DenoisedSourceMissing as exc:
            return StageResult("movies", 1, f"movies: {exc}")
        if denoised_root is None:
            return StageResult(
                "movies",
                1,
                f"movies: tiff_source {tiff_source!r} reads the denoised frames, and "
                f"{src_dir / DENOISED_DIR_NAME} holds none. Run denoising, or choose "
                "'+ Crop/Stab' for the exported TIFFs.",
            )

    # Log the resolved encoder up front (paradigm: log device + concurrency so runs
    # are reproducible/diagnosable). The probe is cached, so workers reuse it.
    _gpu_active = _resolve_gpu_encode(gpu_encode)
    cpu_codec = CPU_CODEC if ffmpeg_available() else "mp4v"
    # It reaches the stage log as well as the callback.
    encoder_line = (
        f"movies: encoder = {'GPU (NVENC ' + _NVENC_CODEC + ')' if _gpu_active else f'CPU ({cpu_codec})'}"
        f" [gpu_encode={gpu_encode}]"
    )
    logger.info(encoder_line)
    if progress_callback:
        progress_callback(encoder_line)

    # A range set in percentiles is resolved to counts HERE, once, on the driver,
    # over the experiment's positions (`range_positions`, whatever subset this
    # movie renders), so every frame, position, worker and movie batch maps the
    # same counts. Its counts are said in the log and kept in
    # the report's details; movies writes no manifest.
    display_ranges = resolve_display_ranges(
        config,
        active_channels,
        positions=range_positions(config) or positions,
        src_dir=src_dir,
        tiff_source=tiff_source,
        tiff_dir=tiff_dir,
        denoised_root=denoised_root,
    )
    for resolved in display_ranges.values():
        range_line = _range_log_line(resolved)
        if resolved.counts is None:
            logger.warning(range_line)
        else:
            logger.info(range_line)
        if progress_callback:
            progress_callback(range_line)
    active_channels = _with_resolved_ranges(active_channels, display_ranges)
    range_details: dict[str, Any] = (
        {"display_ranges": {ch: _range_record(r) for ch, r in display_ranges.items()}}
        if display_ranges
        else {}
    )

    # Multipanel grid overrides (optional; falls back to auto-layout when absent)
    _mp_rows = mv_cfg.get("multipanel_rows")
    _mp_cols = mv_cfg.get("multipanel_cols")
    multipanel_rows: int | None = int(_mp_rows) if _mp_rows else None
    multipanel_cols: int | None = int(_mp_cols) if _mp_cols else None
    multipanel_assignments, slot_notes = _movie_slots(config)

    crop_stab_positions: dict[str, Any] = (
        config.get("crop_stabilisation", {}).get("positions") or {}
    )

    output_base = src_dir / MOVIES_OUTPUT_DIR
    if test:
        output_base = output_base / VERIFICATIONS_DIR_NAME
    output_base.mkdir(parents=True, exist_ok=True)

    # ── LIF / ND2 direct-read path ─────────────────────────────────────────────
    if tiff_source in _LIF_SOURCES:
        # One file per position covering the full frame range.
        # Split ranges are used as per-frame condition label overlays — not for file separation.
        lif_fr = mv_cfg.get("lif_frame_range")
        if isinstance(lif_fr, list) and len(lif_fr) == 2:
            lif_fs, lif_fe = int(lif_fr[0]), int(lif_fr[1])
        else:
            lif_fs, lif_fe = 1, _FRAME_UNSET

        # One door for the condition overlay on every render path
        # (movies.timelapse_labels, else a contiguous reading of the analysis splits).
        # Suppress labels entirely when use_splits is off (same as TIFF path behaviour).
        lif_split_label_ranges: list[tuple[str | None, int, int]] | None = (
            _condition_label_ranges(config, mv_cfg) if use_splits else None
        )

        if test:
            positions = positions[:1]

        written: list[str] = []
        errors: list[str] = []
        # Real failures (both encoders tried) — these fail the stage. A benign
        # skip does not.
        lif_render_failures = 0
        # Which positions failed, for the summary: a count alone named none of
        # them.
        lif_failed: list[str] = []
        # The channels any written movie painted per cell, after the renderer's
        # refusals: what `friendchip status` judges its reads by.
        lif_painted: set[str] = set()
        # Per written movie, the channels the file held none of.
        lif_not_drawn: dict[str, list[str]] = {}
        lif_scene_index = _lif_scene_index(image_dir)
        # How each raw channel is named, once for the run.
        lif_naming = channel_naming_inputs(config, src_dir)

        # SERIAL on purpose, unlike the TIFF path: each render opens the raw
        # acquisition and reads every frame of every channel from it, on the share
        # that holds it, so position-level workers would contend on one file's reads
        # — an unmeasured trade with no fixture big enough to measure it on (only two
        # archived configs use this path).
        for pos_name in positions:
            pos_preset = (
                treatment_by_position.get(pos_name) if treatment_by_position else None
            )
            pos_active_channels = _position_render_channels(
                config,
                pos_name,
                active_channels,
                treatment_by_position,
            )
            # Named from the span the render DRAWS (the same resolver), never from
            # the request: `Pos01_1-end.mp4`, or 1-841 for a 20-frame test movie.
            pos_lif_src = _find_lif_position(
                image_dir,
                source_position(config, pos_name),
                scene_index=lif_scene_index,
                naming=lif_naming,
            )
            if pos_lif_src is not None:
                name_fs, name_fe = _lif_frame_bounds(
                    lif_fs, lif_fe, pos_lif_src[3], test=test
                )
            else:  # the render declines it; the name only labels the skip
                name_fs, name_fe = lif_fs, lif_fe
            output_path = output_base / f"{pos_name}_{name_fs}-{name_fe}.mp4"
            # [INV-06] at use, once per position on the driver, before the raw file
            # is opened: the rects drawn on the export are applied to its frames.
            # A real failure, as in the TIFF render; siblings proceed.
            if tiff_source == "lif":
                refusal = _movie_geometry_refusal(
                    config,
                    pos_name,
                    src_dir=src_dir,
                    tiff_dir=tiff_dir,
                    raw_shape=lambda _src=pos_lif_src: _lif_frame_shape(_src),
                )
                if refusal is not None:
                    # The door names the position, so the line names it
                    # once.
                    refusal = without_position_prefix(refusal, pos_name)
                    logger.error("%s (LIF): %s", pos_name, refusal)
                    errors.append(f"{pos_name} (LIF): {refusal}")
                    lif_render_failures += 1
                    lif_failed.append(pos_name)
                    continue
            _emit(progress_callback, f"Rendering {pos_name} (LIF): {output_path.name}")

            lif_skips: list[str] = []
            pos_painted: list[str] = []
            pos_not_drawn: list[str] = []

            def _do_lif(
                encoder: str,
                *,
                _pos=pos_name,
                _chans=pos_active_channels,
                _preset=pos_preset,
                _out=output_path,
                _skipped=lif_skips,
                _src=pos_lif_src,
                _painted=pos_painted,
                _not_drawn=pos_not_drawn,
            ) -> bool:
                return _render_lif_position(
                    src_dir,
                    _pos,
                    _chans,
                    lif_fs,
                    lif_fe,
                    _out,
                    fps=fps,
                    quality=quality,
                    boost_factor=boost_factor,
                    pos_crop_stab_config=(
                        None
                        if tiff_source == "lif_no_crop_stab"
                        else crop_stab_positions.get(_pos)
                    ),
                    split_label=None,
                    split_label_ranges=lif_split_label_ranges,
                    progress_callback=progress_callback,
                    test=test,
                    pos_label=_position_overlay_label(
                        _pos, _preset, _chans, src_dir, config
                    ),
                    dark_background=dark_background,
                    gpu_encode=encoder,
                    image_dir=image_dir,
                    experiment_name=_experiment_name(config, src_dir),
                    skipped=_skipped,
                    scene_index=lif_scene_index,
                    config=config,
                    lif_src=_src,
                    apply_crop_stab=tiff_source != "lif_no_crop_stab",
                    painted=_painted,
                    not_drawn=_not_drawn,
                )

            # Same retry/completion policy as the TIFF and multipanel paths: a
            # GPU encode that dies under contention gets its CPU retry, and an
            # empty output file is a failure rather than a silent success. This
            # branch used to call the renderer directly, so it had neither.
            ok, err = _render_with_cpu_fallback(
                _do_lif,
                output_path,
                f"{pos_name} (LIF)",
                gpu_encode,
            )
            if ok:
                written.append(str(output_path))
                lif_painted.update(pos_painted)
                if pos_not_drawn:
                    lif_not_drawn[pos_name] = list(pos_not_drawn)
            elif lif_skips:
                # The renderer DECLINED the position — missing source file, no
                # matching channels, an empty frame range. A side tool over
                # whatever inputs exist; not a stage failure.
                errors.append(f"{pos_name} (LIF): skipped — {lif_skips[0]}")
            else:
                # A real render/encode failure that survived the CPU retry.
                logger.error("%s", err)
                errors.append(err or f"{pos_name} (LIF): no output written")
                lif_render_failures += 1
                lif_failed.append(pos_name)

        verification = verify_movies_outputs(config, test=test, written=written)
        if not written:
            msg = "movies: no LIF videos written."
            if errors:
                msg += " Errors: " + "; ".join(errors)
            return StageResult(
                "movies",
                1,
                msg,
                {
                    "written": written,
                    "errors": errors,
                    "verification": verification,
                    **range_details,
                },
            )
        summary = f"movies: wrote {len(written)} LIF video(s) to {output_base}"
        if errors:
            summary += f" ({len(errors)} position(s) skipped)"
        if lif_render_failures:
            summary += (
                f" — {lif_render_failures} failed with errors "
                f"({', '.join(lif_failed)}; see details.errors)"
            )
        lif_note = _not_drawn_note(
            config,
            lif_not_drawn,
            tiff_source=tiff_source,
            tiff_dir=tiff_dir,
            denoised_root=None,
        )
        _say_not_drawn(lif_note, progress_callback)
        if lif_note:
            summary += f"; {lif_note}"
        return StageResult(
            "movies",
            1 if lif_render_failures else 0,
            summary,
            details={
                "written": written,
                "errors": errors,
                "render_failures": lif_render_failures,
                "verification": verification,
                "cell_painted_channels": sorted(lif_painted),
                "tiff_source": tiff_source,
                **range_details,
                **({"channels_not_drawn": lif_not_drawn} if lif_not_drawn else {}),
            },
        )

    # ── TIFF-based path ─────────────────────────────────────────────────────────
    # ONE movie per position over the full span; with use_splits the ranges become
    # per-frame condition-label overlays, not separate files. Same door as the LIF
    # path: analysis splits are the FALLBACK source, or an inset `poor` blanks the overlay.
    split_label_ranges: list[tuple[str | None, int, int]] | None = (
        _condition_label_ranges(config, mv_cfg) if use_splits else None
    )

    # Full frame span for the single movie (min start → max end; unbounded end
    # stays _FRAME_UNSET so the runner resolves it per position).
    fr = mv_cfg.get("frame_range")
    if not use_splits and isinstance(fr, list) and len(fr) == 2:
        full_fs, full_fe = int(fr[0]), int(fr[1])
    elif split_label_ranges:
        full_fs = min(s_fs for _, s_fs, _ in split_label_ranges)
        full_fe = (
            _FRAME_UNSET
            if any(
                s_fe == _FRAME_UNSET or s_fe <= 0 for _, _, s_fe in split_label_ranges
            )
            else max(s_fe for _, _, s_fe in split_label_ranges)
        )
    else:
        full_fs, full_fe = 1, _FRAME_UNSET

    if test:
        # The 20-frame reduction is applied to each RESOLVED timeline by the
        # renderers (and their naming), not as `full_fs + 19` here: on a 200-600
        # export that arithmetic asked for frames 1-20.
        positions = positions[:1]

    written: list[str] = []
    errors: list[str] = []
    render_failures = 0  # real failures (both encoders) — fail the stage
    failed: list[str] = []  # what failed, named in the summary
    # Named multipanel slots the written movie draws blank: a warning, not a
    # skipped position, so never in `errors`.
    multipanel_blank: list[dict[str, Any]] = []
    # The channels any written movie painted per cell, after the renderer's
    # refusals: what `friendchip status` judges the movie's reads by.
    cell_painted: set[str] = set()
    # The names a written movie drew, asked which channels they had no frames
    # for: set per layout below.
    not_drawn_names: list[str] = []

    if layout == "multipanel":
        for note in slot_notes:
            logger.info("%s", note)
            if progress_callback is not None:  # else `logger.info` said it
                progress_callback(note)
        uncut_images = _uncut_slot_images(config, multipanel_assignments, positions)
        # [INV-06] at use, once per drawn name on the driver (the renderer runs
        # twice on a CPU retry): a refused one is left out of the grid, a real
        # failure as in the single-position layout, and its siblings are drawn
        # (the turn with no crop).
        mp_refused: dict[str, str] = {}
        if tiff_source in _APPLIES_CROP_STAB:
            for name in [*positions, *(n for n in uncut_images if n not in positions)]:
                why = _movie_geometry_refusal(
                    config,
                    name,
                    src_dir=src_dir,
                    tiff_dir=tiff_dir,
                    denoised_root=denoised_root,
                    channels=[
                        ch
                        for ch, _ in _position_render_channels(
                            config,
                            name,
                            active_channels,
                            treatment_by_position,
                        )
                    ],
                )
                if why is not None:
                    mp_refused[name] = why
        # Every refused name stays out of the render; only one the grid has a panel
        # for fails the run. A position no slot holds is never drawn, so its refusal
        # is said and fails nothing.
        in_grid_names = _grid_names(multipanel_assignments, positions, uncut_images)
        for name, why in mp_refused.items():
            if name in in_grid_names:
                logger.error("multipanel: not drawn: %s", why)
                errors.append(f"multipanel: not drawn: {why}")
                render_failures += 1
                failed.append(name)
                continue
            note = (
                f"multipanel: {why}; it is in no slot, so the movie is drawn without it"
            )
            logger.info("%s", note)
            if progress_callback is not None:  # else `logger.info` said it
                progress_callback(note)
        # One listing per position: its frame maps name the movie by the span the
        # render draws (the union timeline, see _multipanel_timeline). Only a name the
        # grid has a panel for: another position's frames set the movie's length and
        # file name, though it is never drawn.
        mp_maps = {
            p: m
            for p in in_grid_names
            if p not in mp_refused
            and (
                m := _position_frame_maps(
                    src_dir,
                    p,
                    active_channels,
                    tiff_source,
                    tiff_dir,
                    denoised_root,
                    config=config,
                )
            )
        }
        mp_timeline, _ = _multipanel_timeline(mp_maps, full_fs, full_fe, test=test)
        if not mp_maps:
            errors.append(
                "multipanel: no position left to draw"
                if mp_refused
                else "multipanel: no TIFFs found for any position"
            )
        elif not mp_timeline:
            errors.append(
                f"multipanel: no frame in the requested range {full_fs}-"
                f"{full_fe if full_fe > 0 else 'end'} at any position"
            )
        else:
            actual_fe = full_fe
            fn_fs, fn_fe = mp_timeline[0], mp_timeline[-1]
            output_path = output_base / f"multipanel_{fn_fs}-{fn_fe}.mp4"
            _emit(progress_callback, f"Rendering multipanel: {output_path.name}")

            blank_slots: list[dict[str, Any]] = []
            mp_painted: list[str] = []
            # Said once here, not by the renderer, which a CPU retry runs twice.
            for name in (n for n in uncut_images if n not in mp_refused):
                note = (
                    f"multipanel: {name} is cut into chambers "
                    f"({', '.join(chambered_images(config).get(name, []))}); its "
                    "slot draws the whole image, uncut: name its chambers in the "
                    "slots to draw them"
                )
                logger.info("%s", note)
                if progress_callback is not None:  # else `logger.info` said it
                    progress_callback(note)

            def _mp(encoder: str) -> bool:
                return _render_multipanel(
                    src_dir,
                    # An uncut image's chambers stay: they are what says the
                    # movie renders it (`_uncut_slot_images`).
                    [
                        p
                        for p in positions
                        if p in in_grid_names
                        or source_position(config, p) in uncut_images
                    ],
                    active_channels,
                    full_fs,
                    actual_fe,
                    output_path,
                    fps=fps,
                    quality=quality,
                    boost_factor=boost_factor,
                    tiff_source=tiff_source,
                    tiff_dir=tiff_dir,
                    config=config,
                    split_label=None,
                    split_label_ranges=split_label_ranges,
                    progress_callback=progress_callback,
                    test=test,
                    dark_background=dark_background,
                    gpu_encode=encoder,
                    rows_override=multipanel_rows,
                    cols_override=multipanel_cols,
                    slot_assignments=multipanel_assignments,
                    treatment_by_position=treatment_by_position,
                    denoised_root=denoised_root,
                    blank_slots=blank_slots,
                    refused=mp_refused,
                    painted=mp_painted,
                )

            ok, err = _render_with_cpu_fallback(
                _mp, output_path, "multipanel", gpu_encode
            )
            if ok:
                written.append(str(output_path))
                # The panels this grid drew: a selected position no slot holds is
                # not in the movie, and a blank one is named by
                # `multipanel_blank_slots` instead.
                # An image a slot draws uncut is asked too: it is no position, so
                # `mp_maps` never held it.
                blank_names = {entry["position"] for entry in blank_slots}
                not_drawn_names = [
                    n
                    for n in in_grid_names
                    if (n in mp_maps or n in uncut_images)
                    and n not in mp_refused
                    and n not in blank_names
                ]
                cell_painted.update(mp_painted)
                multipanel_blank = blank_slots
                for entry in multipanel_blank:
                    logger.warning("%s", entry["message"])
                    if progress_callback is not None:  # else `_emit` logs it twice
                        progress_callback(f"[warning] {entry['message']}")
            else:
                errors.append(err)
                render_failures += 1
                failed.append("multipanel")
    else:
        # Positions are independent; each renders its own MP4 with cv2/imageio
        # (no pyplot), so the default native backend gives true multi-process speedup
        # with crash isolation. The worker returns (ok, path) or raises on a real
        # failure; per-position progress is emitted at the run level (via
        # on_result) — the worker's own progress_callback can't cross a process boundary.
        _emit(progress_callback, f"Rendering {len(positions)} position movie(s) …")
        result_list, exec_failures = run_jobs_parallel(
            positions,
            partial(
                _render_one_position_job,
                config=config,
                treatment_by_position=treatment_by_position,
                active_channels=active_channels,
                src_dir=src_dir,
                tiff_source=tiff_source,
                tiff_dir=tiff_dir,
                split_fs=full_fs,
                split_fe=full_fe,
                split_label_ranges=split_label_ranges,
                output_base=output_base,
                fps=fps,
                quality=quality,
                boost_factor=boost_factor,
                dark_background=dark_background,
                test=test,
                denoised_root=denoised_root,
            ),
            config=config,
            ram_per_job_bytes=_DEFAULT_RAM_PER_JOB_BYTES,
            # cap: one ceiling per device. GPU: the safe
            # NVENC-session ceiling — each worker
            # opens one ffmpeg/NVENC session (the per-job CPU fallback guards any that
            # slips through under contention). CPU: `_CPU_RENDER_CAP`, NOT the
            # RAM-sized count — measured: more workers, or a per-worker `-threads`,
            # were slower than 4 uncapped libx264 encoders.
            cap=_MAX_NVENC_SESSIONS if _gpu_active else _CPU_RENDER_CAP,
            on_result=(
                (lambda pos, res: _emit(progress_callback, f"Rendering {pos} — done"))
                if progress_callback
                else None
            ),
            progress_callback=progress_callback,
        )
        for ok, path_or_err, painted in result_list:
            if ok:
                written.append(path_or_err)
                cell_painted.update(painted)
            else:
                # Benign skip (no TIFFs / empty range) — best-effort, doesn't fail,
                # but named: a chamber skipped this way left no trace.
                logger.warning("movies: skipped %s", path_or_err)
                errors.append(path_or_err)
        for pos_name, exc in exec_failures:
            # A real render failure (both encoders) → fails the stage. A geometry
            # refusal names its position itself ("<pos>: ..." or a denoised set's
            # "<pos>/<channel>: ..."), so the line names it
            # once.
            why = without_position_prefix(str(exc), pos_name)
            logger.error("Error rendering %s: %s", pos_name, why)
            errors.append(f"{pos_name}: {why}")
            render_failures += 1
            failed.append(pos_name)
        # A position's movie is named `<pos>_<first>-<last>.mp4`: only a position
        # with a written movie is asked which channels it drew without.
        written_names = {Path(w).name for w in written}
        not_drawn_names = [
            p for p in positions if any(n.startswith(f"{p}_") for n in written_names)
        ]

    verification = verify_movies_outputs(config, test=test, written=written)

    not_drawn = (
        _channels_without_frames(
            config,
            not_drawn_names,
            active_channels,
            treatment_by_position,
            src_dir=src_dir,
            tiff_source=tiff_source,
            tiff_dir=tiff_dir,
            denoised_root=denoised_root,
        )
        if written
        else {}
    )
    not_drawn_note = _not_drawn_note(
        config,
        not_drawn,
        tiff_source=tiff_source,
        tiff_dir=tiff_dir,
        denoised_root=denoised_root,
    )
    _say_not_drawn(not_drawn_note, progress_callback)

    if not written:
        msg = "movies: no videos written."
        if errors:
            msg += " Errors: " + "; ".join(errors)
        return StageResult(
            "movies",
            1,
            msg,
            {
                "written": written,
                "errors": errors,
                "verification": verification,
                **range_details,
            },
        )

    rc = 1 if render_failures else 0
    summary = f"movies: wrote {len(written)} video(s) to {output_base}"
    if errors:
        summary += f" ({len(errors)} position(s) skipped)"
    if render_failures:
        summary += (
            f" — {render_failures} failed with errors "
            f"({', '.join(failed)}; see details.errors)"
        )
    if multipanel_blank:
        summary += "; " + "; ".join(b["message"] for b in multipanel_blank)
    if not_drawn_note:
        summary += f"; {not_drawn_note}"
    chamber_named = (
        [] if test else _chamber_named_movies(config, positions, output_base)
    )
    if chamber_named:
        shown = ", ".join(chamber_named[:3])
        if len(chamber_named) > 3:
            shown += f" and {len(chamber_named) - 3} more"
        note = (
            f"{len(chamber_named)} movie(s) from an earlier run are named for one "
            f"chamber ({shown}) and were left: one drawn from an uncropped source "
            "shows the whole image and can be deleted"
        )
        logger.warning("movies: %s", note)
        summary += f"; {note}"
    return StageResult(
        "movies",
        rc,
        summary,
        details={
            "written": written,
            "errors": errors,
            "render_failures": render_failures,
            "verification": verification,
            "cell_painted_channels": sorted(cell_painted),
            "tiff_source": tiff_source,
            **range_details,
            **(
                {"multipanel_blank_slots": multipanel_blank} if multipanel_blank else {}
            ),
            **({"channels_not_drawn": not_drawn} if not_drawn else {}),
            **({"chamber_named_movies": chamber_named} if chamber_named else {}),
        },
    )


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------


def _verify_refusals(
    config: Mapping[str, Any],
    positions: list[str],
    *,
    layout: str,
    test: bool,
) -> list[str]:
    """The refusals `run()` gives over the scope it renders ([INV-11]): each
    position (and, in a multipanel grid, each uncut image a slot names) that
    `_movie_geometry_refusal` refuses under a crop/stab source; never raises."""
    tiff_source = _tiff_source(_section(config, "movies"))
    if tiff_source not in _APPLIES_CROP_STAB:
        return []
    src_dir = Path(source_directory(config)).expanduser()
    tiff_dir = str(_tiff_root(config, src_dir))
    denoised_root: Path | None = None
    if tiff_source in _READS_DENOISED:
        try:
            denoised_root = find_denoised_root(config, src_dir, strict=True)
        except DenoisedSourceMissing:
            denoised_root = None  # the run refuses it whole, before any position
    try:
        active = _resolve_active_channels(config)
    except ValueError:
        active = []  # the run refuses the switch first; the rects are still asked
    styles = _movie_position_styles(config, src_dir)
    names = positions[:1] if test else list(positions)
    if layout == "multipanel":
        # Only the names the grid has a panel for: `run()` fails
        # only those.
        slots = _movie_slots(config)[0]
        names = _grid_names(slots, names, _uncut_slot_images(config, slots, names))
    refused: list[str] = []
    for name in names:
        why = _movie_geometry_refusal(
            config,
            name,
            src_dir=src_dir,
            tiff_dir=tiff_dir,
            denoised_root=denoised_root,
            channels=[
                ch
                for ch, _ in _position_render_channels(
                    config,
                    name,
                    active,
                    styles,
                )
            ],
        )
        if why is not None:
            refused.append(why)
    return refused


def verify_movies_outputs(
    config: Mapping[str, Any],
    *,
    test: bool = False,
    written: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Return a dict with 'ok' bool and 'movies_found' count.

    verify-record-exempt: `movies` is a side tool and not a pipeline stage, and no stage
    reads `Movies/`. One configured position with a movie is enough, because a skipped
    position is a normal outcome here.

    A position that the run would refuse (`_movie_geometry_refusal`: unusable crop/stab
    geometry [INV-06], refused raw TIFFs, or a denoised set cut under another crop) is named in ``refused`` and fails the check, whatever movie of it is on
    disk.

    `run()` passes ``written``, the movies it published, and each must be present and
    not empty. Without it, the check looks at the top level of ``Movies/`` only. Movies
    of ``single_track_movie``, test movies and the ``*.tmp.mp4`` of a killed render do
    not count.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`);
            `paths.source_directory`, `movies.layout` and the movie position selection
            are read. Not read when `written` is given.
        test: Look in `Movies/Verifications/` (where a `test=True` run writes) instead
            of `Movies/`; ignored when `written` is given.
        written: The movie paths this run published, and all that is then checked; an
            empty list fails. `None` looks at the output directory's top level.
    """
    if written is not None:
        bad = [w for w in written if _movie_is_empty(Path(w))]
        return {
            "ok": bool(written) and not bad,
            "movies_found": len(written) - len(bad),
            **({"missing_or_empty": bad} if bad else {}),
            **({} if written else {"error": "this run wrote no movie"}),
        }
    src_dir_str = source_directory(config)
    if not src_dir_str:
        return {"ok": False, "error": "source_directory not set", "movies_found": 0}
    output_base = Path(src_dir_str).expanduser() / MOVIES_OUTPUT_DIR
    if test:
        output_base = output_base / VERIFICATIONS_DIR_NAME
    if not output_base.exists():
        return {"ok": False, "movies_found": 0, "missing_dir": str(output_base)}
    mp4s = [p for p in output_base.glob("*.mp4") if not p.name.endswith(".tmp.mp4")]
    if not mp4s:
        return {"ok": False, "movies_found": 0, "missing_dir": str(output_base)}

    # [INV-11] side-tool best-effort scoping: for a per-position layout, require
    # at least one of the configured positions to have a movie (filenames start
    # with the position name), so verify doesn't pass on a tree that holds only
    # stale/unrelated movies for positions outside the current scope. Multipanel
    # renders a single composite (not per-position), so keep the existence check
    # there. Movies is a side tool; this stays intentionally lenient (it doesn't
    # enforce every position, to tolerate test mode and per-position skips).
    layout = config_choice(config, "movies.layout")
    positions = _resolve_movie_positions(config)  # [INV-11]: same scope run() renders
    refused = _verify_refusals(config, positions, layout=layout, test=test)
    if refused:
        return {
            "ok": False,
            "movies_found": len(mp4s),
            "refused": refused,
            "error": "the run refuses: " + "; ".join(refused),
        }
    if layout != "multipanel" and positions:
        names = [p.name for p in mp4s]
        covered = any(
            n == f"{pos}.mp4" or n.startswith(f"{pos}_")
            for pos in positions
            for n in names
        )
        if not covered:
            return {
                "ok": False,
                "movies_found": len(mp4s),
                "error": (
                    "no movie matches any configured position "
                    "(output may be stale / from a different position set)"
                ),
            }
    return {"ok": True, "movies_found": len(mp4s)}
