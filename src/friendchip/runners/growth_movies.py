"""Growth movies runner.

Reads MIDAP HDF5 files and updated tracking CSVs produced by the lineage and
growth_analysis stages, then renders two-channel false-colour growth-rate movies.
The summary figures that used to be drawn here are growth_analysis's.

Reads from:
  <source_dir>/Tracking/PosNN/<Channel>/lineage/tracking_strack.h5
  <source_dir>/Tracking/PosNN/<Channel>/lineage/track_output_strack_updated.csv

Writes to (every name ends ``_<scope>[_<split>]``, in ``<split>/`` when split):
  Growth_rates_analysis/whole_chamber/movies/  — MP4 growth movies per position
    {pos}_growth_movie_whole_chamber.mp4      — growth-rate colour-coded
    {pos}_unfiltered_whole_chamber.mp4        — fixed colours, no filtering (if enabled)

GPU is not used for drawing: movie frames are numpy + cv2 composites (no
matplotlib), rendered through run_jobs_parallel and encoded by the shared video
door (`_helpers/video.py`, which may use NVENC).

Builds on the ideas of the Image Analysis Applet (A. Vaidyanathan): the growth-movie
colour ramp, cell-edge rule and two-slot frame composite. Written for FriendChip from a
behaviour specification; see THIRD_PARTY_NOTICES.
"""
from __future__ import annotations

import bisect
import contextlib
import gc
import itertools
import json
import logging
import shutil
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np

from friendchip.config.adapters import source_directory
from friendchip.io.scopes import (
    WHOLE_CHAMBER,
    analysis_output_dir,
    find_analysis_dir,
    scope_file_suffix,
)
from friendchip.io.splits import (
    STALE_ROOT_FOLDER_LABEL,
    VERIFICATIONS_DIR_NAME,
    split_file_suffix,
    split_output_dir,
    stale_split_note,
    tracking_channel_names,
    undeclared_split_folder,
)
from friendchip.runners._helpers import (
    ANALYSIS_DIR_NAME,
    RENDERER_SLOTS,
    TRACKING_DIR_NAME,
    FrameIndex,
    ProgressCallback,
    ResumeDecision,
    SplitLineage,
    _clear_stale_outputs,
    _discover_positions,
    _emit,
    _encode_frames_to_mp4,
    _get_channel_metadata,
    _gpu_encode_setting,
    _parse_position_index,
    _resolve_positions,
    _resolve_split_ranges,
    _section,
    channel_display_order,
    channel_lineages,
    config_choice,
    config_switch,
    force_recompute,
    frame_index_inputs,
    friendchip_tempdir,
    growth_channels,
    item_fingerprint,
    item_is_complete,
    job_progress,
    lineage_files,
    load_frame_index,
    load_manifest_items,
    log_resume_decision,
    make_dashboard,
    paint_labels,
    parse_colour,
    position_styles,
    read_job_manifest,
    read_stack_growth_rates,
    read_stack_segment_breaks,
    renderer_slots,
    report_job_progress,
    resolve_expt_config,
    run_jobs_parallel,
    save_json_atomic,
    skipped_cell_props_refusal,
    slot_style,
    split_left_uncut,
    stale_cut_refusal,
    window_stack,
    with_figure_colours,
)
from friendchip.stages.base import ResumePreview, StageResult
from friendchip.stages.reports import CODE_STAMP_KEY, code_stamp

logger = logging.getLogger("friendchip.growth_movies")

# MOVIES_DIR_NAME here is the "movies" subdir under Growth_rates_analysis — NOT
# the top-level "Movies" dir (see single_track_movie.py). Distinct meanings, so
# each runner keeps its own; do not centralise.
MOVIES_DIR_NAME = "movies"
# `plots/` now has two writers — this runner's raw-rate family and
# `growth_model`'s normalised one — so its name is in `_helpers/scope.py`.

_DEFAULTS: dict[str, Any] = {
    "channels": [],
    "skip_movies": False,
    "unfiltered_movies": True,
    "movie_smoothing_window": 3,
    "movie_smoothing_min_obs": 1,
}

# ---------------------------------------------------------------------------
# Color constants
# ---------------------------------------------------------------------------

BLACK = (0.0, 0.0, 0.0)
LIGHT_GRAY = (0.75, 0.75, 0.75)
# The misreading below was on a co-culture experiment, 2026-08-27, Pos15 (lower-left).
#: Share of the channel's own colour in a NON-INTERFACE cell's tint (the rest is
#: LIGHT_GRAY). One grey for both channels made identity invisible exactly where a
#: viewer judges segmentation by channel: on one experiment the grey cells in a corner
#: of a chamber were read as "uncoloured GFP cells" and were mCherry cells beyond 15 um
#: of any partner. Greyed on purpose - the growth ramp on interface cells must
#: stay the only saturated colour in the frame.
NONINTERFACE_TINT_MIX = 0.5
#: The CIE lightness L* (0 black, 100 white) every NON-INTERFACE cell is drawn at,
#: whatever its strain's colour and the brightness scale. The tint used to keep
#: LIGHT_GRAY's lightness, so under an absolute window, where slow interface cells
#: draw dark, the cells the caption calls faint were the lightest in the frame
#: of the movie. 20 sits above `GHOST_UNMEASURED` (about 10) and below
#: the middle of a bright strain colour's growth ramp.
NONINTERFACE_LIGHTNESS = 20.0
#: A cell with NO growth measurement at this frame — distinct from both the
#: background (black) and the interface grey, and darker than any measured cell.
GHOST_UNMEASURED = (0.10, 0.10, 0.11)


# ---------------------------------------------------------------------------
# Config helpers
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
#: Does a re-run of this stage SKIP work that is already complete? Read by
#: ``friendchip plan``. Declared, not inferred by symbol grep — that mis-classified
#: ``tracking`` and ``data_quality``. Kept honest by a
#: rule in the maintainers' test suite.
RESUMES_WORK = True

#: How many redo reasons ``preview_resume`` returns — a summary line, not a log.
_PREVIEW_REASON_SAMPLE = 3


def _split_token_for_midap(
    lin: SplitLineage,
    split_ranges: list[tuple[str, int, int]] | None,
) -> str | None:
    """The split a lineage handle belongs to, or None for an unsplit experiment.

    The directory layout is the authority — ``<channel>/<split>/lineage`` for a
    split run, ``<channel>/lineage`` for an unsplit one, as `channel_lineages`
    reads it into the handle's ``split`` — so this cannot disagree
    with what tracking actually wrote. The on-disk name is then matched
    case-insensitively back to the CONFIGURED spelling where one exists, because
    the tracking tree may hold a sanitised form (``starveddrug``) while the rest of the
    analysis names the split as configured (``starvedDrug``).
    """
    name = lin.split
    if name is None:
        return None
    for cfg_name, _lo, _hi in split_ranges or []:
        if cfg_name.lower() == name.lower():
            return cfg_name
    return name


def _declared_midap_dirs(
    midap_dirs: list[SplitLineage],
    split_ranges: list[tuple[str, int, int]] | None,
    stale: set[str],
) -> list[SplitLineage]:
    """The lineage dirs of splits the config declares; the rest go into *stale*.

    With splits declared, a tracking folder no declared split matches (a removed
    or renamed split, or the unsplit run at the channel root) is an earlier
    run's leftover: it is named, never rendered (`undeclared_split_folder`). It was rendered as "still real data", so a removed split's movies
    were remade from its stale folder. With no split declared every
    dir is kept.

    Args:
        midap_dirs: The channel's lineage outputs (`channel_lineages`), each
            carrying its split folder's name (``None`` for the unsplit run).
        split_ranges: The configured ``(name, first, last)`` splits.
        stale: Receives each left-out folder's name (the root as
            `STALE_ROOT_FOLDER_LABEL`).
    """
    declared = [name for name, _lo, _hi in split_ranges or []]
    kept: list[SplitLineage] = []
    for lin in midap_dirs:
        folder = lin.split
        if undeclared_split_folder(folder, declared):
            stale.add(STALE_ROOT_FOLDER_LABEL if folder is None else folder)
        else:
            kept.append(lin)
    return kept


def _ordered_split_tokens(
    by_split: Mapping[str | None, object],
    split_ranges: list[tuple[str, int, int]] | None,
) -> list[str | None]:
    """Present tokens in acquisition order, so logs and progress read chronologically.

    Config order first (splits are SEQUENTIAL media switches, so their order is
    meaningful), then any other token, which only an experiment with no split
    declared has (`_declared_midap_dirs` leaves the rest out).
    """
    ordered: list[str | None] = []
    for name, _lo, _hi in sorted(split_ranges or [], key=lambda r: r[1]):
        if name in by_split and name not in ordered:
            ordered.append(name)
    for token in by_split:
        if token not in ordered:
            ordered.append(token)
    return ordered


#: The movies (and the per-position distribution plots beside them) describe
#: every cell: whole chamber only, so their names carry this token
#: (``<pos>_growth_movie_whole_chamber_<split>.mp4``).
_WHOLE_SUFFIX = scope_file_suffix(WHOLE_CHAMBER)


def _unfiltered_enabled(config: Mapping[str, Any]) -> bool:
    """Whether the fixed-colour unfiltered movies are on: the one reader, so
    `run`, the resume preview and `verify` cannot read the key three ways ([INV-11])."""
    return config_switch(
        config, "growth_movies.unfiltered_movies",
        default=bool(_DEFAULTS["unfiltered_movies"]),
    )


def _skip_movies(config: Mapping[str, Any]) -> bool:
    """``growth_movies.skip_movies``, the stage's off switch.

    With `_unfiltered_enabled`, through `config_switch`: `bool()`
    read a quoted ``"false"`` as on and rendered nothing. Raises `ValueError`
    naming the key; run, the preview and verify each answer it as a refusal
    before any other read. The off switch is read first, so a stage switched off
    is not refused for its other switch.
    """
    if config_switch(
        config, "growth_movies.skip_movies", default=bool(_DEFAULTS["skip_movies"])
    ):
        return True
    _unfiltered_enabled(config)
    return False


def _output_base(source_dir: Path, *, test: bool) -> Path:
    """``Growth_rates_analysis/`` — or its ``Verifications/`` in test mode ([INV-24])."""
    base = source_dir / ANALYSIS_DIR_NAME
    return base / VERIFICATIONS_DIR_NAME if test else base


def _movie_name(pos: str, kind: str, token: str | None) -> str:
    """``<pos>_<kind>_whole_chamber[_<split>].mp4`` — ``kind`` is ``growth_movie``
    or ``unfiltered``. The one spelling run(), the resume preview and the verifier
    share."""
    return f"{pos}_{kind}{_WHOLE_SUFFIX}{split_file_suffix(token)}.mp4"


def _smooth_sliding_window_dict(
    rates: dict[tuple[int, int], float],
    window: int,
    method: str,
    min_obs: int,
    *,
    split_starts: Sequence[int] = (),
    segment_breaks: Mapping[int, Sequence[int]] | None = None,
) -> dict[tuple[int, int], float]:
    """Smooth each cell's rate over its neighbouring stack indices, for the movie only.

    ``rates`` is ``{(label id, stack index): rate}``. Per label id the entries are
    ordered by stack index and each one is replaced by a statistic of the
    ``window`` entries around it — counted in LIST positions, so a gap in the
    track's frames is not a gap in its window. At a track's ends the window is
    shifted inward, never shortened (while the track is at least that long).
    NaNs are left out of a window; a window with fewer than ``min_obs`` values
    keeps the entry's own rate. ``method`` is ``median``, ``ema`` (alpha =
    2/(window+1), seeded with the window's first value) or anything else for the
    mean. ``window <= 1`` or an empty map returns ``rates`` unchanged; otherwise
    the result has exactly the input's keys, in the input's order.

    ``split_starts`` are the stack indices where each split of a stitched stack
    begins. Track ids repeat from one split to the next, so a label is smoothed
    WITHIN a split only: its window never reaches across a boundary to a cell that
    only shares the number. Empty means one split. Within a split the
    window is still counted in list positions, as above.

    ``segment_breaks`` maps a label to the stack indices where a new jump-gate
    segment of it begins (`read_stack_segment_breaks`). The gate cuts a track at a
    real area jump, yet the segments keep the label, so a window would blend the
    rates either side of the step; like a split boundary, a break ends the window. Callers hold a ChannelStack and go through `smooth_channel_rates`.
    """
    w = max(1, int(window))
    need = max(1, int(min_obs))
    if w <= 1 or not rates:
        return rates

    starts = sorted(int(x) for x in split_starts)
    # (label, split, jump-gate segment run)
    by_label: dict[tuple[int, int, int], list[tuple[int, float]]] = {}
    cuts = {int(k): sorted(int(i) for i in v) for k, v in (segment_breaks or {}).items()}
    for (label, index), value in rates.items():
        part = bisect.bisect_right(starts, index)
        seg = bisect.bisect_right(cuts.get(label, ()), index)
        by_label.setdefault((label, part, seg), []).append((index, value))

    half = w // 2
    alpha = 2.0 / (w + 1)
    smoothed: dict[tuple[int, int], float] = {}
    for (label, _part, _seg), entries in by_label.items():
        entries.sort(key=lambda e: e[0])
        values = [v for _i, v in entries]
        n = len(values)
        for i, (index, own) in enumerate(entries):
            start = max(0, i - half)
            stop = min(n, start + w)
            start = max(0, stop - w)
            segment = [v for v in values[start:stop] if not np.isnan(v)]
            if len(segment) < need:
                smoothed[(label, index)] = own
            elif method == "median":
                smoothed[(label, index)] = float(np.median(segment))
            elif method == "ema":
                running = segment[0]
                for v in segment[1:]:
                    running = alpha * v + (1 - alpha) * running
                smoothed[(label, index)] = float(running)
            else:
                smoothed[(label, index)] = float(
                    np.mean(np.asarray(segment, dtype=float))
                )
    return {key: smoothed[key] for key in rates}


# ---------------------------------------------------------------------------
# Color functions
# ---------------------------------------------------------------------------


def _slot_base_colour(slot: str, expt_config: str | None) -> tuple[float, float, float]:
    """The RGB of a renderer slot, read through the one colour door.

    ``expt_config`` is normally a `slot_style` (keyed by slot). A bare style or
    preset — a direct caller — fills the slots with its channels in display
    order (`channel_display_order`), the order `renderer_slots` uses. The
    colours are hard-coded or validated hex, so an unreadable one is a
    programming error — raised, never painted as some fallback colour.
    """
    meta = _get_channel_metadata(expt_config)
    if slot not in meta:
        order = channel_display_order(list(meta), expt_config)
        meta = slot_style(expt_config, dict(zip(RENDERER_SLOTS, order, strict=False))).table
    spec = meta[slot]["color"]
    parsed = parse_colour(spec)
    if parsed is None:
        raise ValueError(f"unreadable preset colour {spec!r} for slot {slot!r}")
    r, g, b = parsed[:3]
    return (r, g, b)


def ramp_colour(
    base: tuple[float, float, float],
    growth: float,
    lo: float = 0.0,
    hi: float = 1.0,
) -> tuple[float, float, float]:
    """``base`` dimmed by where ``growth`` falls in the window ``[lo, hi]``.

    The position in the window is clamped to [0, 1] and mapped to a brightness
    of 0.1 … 1.0, which multiplies each channel: growth at or below ``lo`` draws
    at a tenth of the base colour, at or above ``hi`` at the full base colour.
    Brightness only — the hue and saturation of ``base`` are kept. A zero-width
    window puts every cell at the floor.

    Args:
        base: The full-brightness RGB colour, each channel in [0, 1].
        growth: The cell's growth rate, in h⁻¹.
        lo: Bottom of the brightness window (h⁻¹); growth at or below it draws at the
            floor. Default 0.0.
        hi: Top of the brightness window (h⁻¹); growth at or above it draws at full
            brightness. Default 1.0.
    """
    span = hi - lo
    position = 0.0 if span == 0 else min(max((growth - lo) / span, 0.0), 1.0)
    brightness = 0.1 + 0.9 * position
    r, g, b = base
    return (brightness * r, brightness * g, brightness * b)


#: The percentile pair `growth_movies.brightness_scale.range` ships with. It is
#: percentiles in `hybrid` and `percentile`; in `absolute` the same key is an
#: h⁻¹ window, where this pair would draw every cell at the dimmest level.
SHIPPED_PERCENTILE_RANGE = (5.0, 95.0)
#: The h⁻¹ window `absolute` uses while `range` is still
#: `SHIPPED_PERCENTILE_RANGE` (a config whose mode alone was switched), or is
#: absent or unreadable.
ABSOLUTE_DEFAULT_WINDOW = (0.0, 0.7)


def _brightness_scale_raw(config: Mapping[str, Any] | None) -> Mapping[str, Any]:
    """The `growth_movies.brightness_scale` block as the config holds it, or `{}`."""
    if config is not None:
        section = config.get("growth_movies")
        if isinstance(section, Mapping):
            got = section.get("brightness_scale")
            if isinstance(got, Mapping):
                return got
    return {}


def _absolute_window(rng: Any) -> tuple[float, float]:
    """The h⁻¹ window `absolute` mode draws with, for the configured `range`.

    A range the user set is the window. The default percentile pair
    (`SHIPPED_PERCENTILE_RANGE`, compared as numbers) is what a config holds
    after only the mode was switched, so it reads as `ABSOLUTE_DEFAULT_WINDOW`,
    as an absent or unreadable range does.
    """
    if isinstance(rng, list | tuple) and len(rng) == 2:
        lo, hi = float(rng[0]), float(rng[1])
        if (lo, hi) != SHIPPED_PERCENTILE_RANGE:
            return lo, hi
    return ABSOLUTE_DEFAULT_WINDOW


def absolute_window_note(config: Mapping[str, Any] | None) -> str | None:
    """The sentence saying `absolute` mode replaced the default percentile range.

    `None` unless the mode is `absolute` and `range` is still
    `SHIPPED_PERCENTILE_RANGE`. Each movie runner logs it once per run.

    Args:
        config: The experiment config, read for `growth_movies.brightness_scale`.
    """
    if config_choice(config, "growth_movies.brightness_scale.mode") != "absolute":
        return None
    rng = _brightness_scale_raw(config).get("range")
    if not (isinstance(rng, list | tuple) and len(rng) == 2):
        return None
    if (float(rng[0]), float(rng[1])) != SHIPPED_PERCENTILE_RANGE:
        return None
    lo, hi = ABSOLUTE_DEFAULT_WINDOW
    return (
        "growth_movies.brightness_scale: mode is absolute and range is still the "
        f"default percentile pair [{rng[0]:g}, {rng[1]:g}], which is not an h^-1 "
        f"window; drawing with [{lo:g}, {hi:g}] h^-1. Set range to choose another."
    )


def _brightness_window(
    vals: Iterable[float],
    config: Mapping[str, Any] | None = None,
) -> tuple[float, float]:
    """Resolve the [min, max] growth window brightness is normalised into.

    Governed by ``growth_movies.brightness_scale`` (``growth_radius_movies``
    reads the same key — one scale per experiment, or the two movie families
    would disagree about what a brightness means):

    - ``hybrid`` (default): the ``range`` percentiles (default [5, 95]) of
      this movie's own growth distribution, per channel, CLAMPED into the
      ``clamp`` absolute bounds (default [0, 0.7] h⁻¹). Each channel keeps
      its own contrast — mCherry's small range still spans the full ramp —
      but no window can stretch noise past the physical ceiling or put zero
      growth above the floor. Chosen by the user 2026-09-01 from the frame
      598 sweep.
    - ``percentile`` (range [5, 95]): the percentiles alone, unclamped. The
      pre-hybrid scheme's ceiling was the absolute 1.0 — calibrated for the
      Applet's log2 doublings/h, so in this package's ln h⁻¹ units every
      movie rendered systematically ~1.44× too dark (measured 2026-09-01 on
      20260827 Pos19: ~28% of typical rates' brightness range unused).
    - ``absolute`` (range [lo, hi] in h⁻¹): one fixed window for every
      channel, movie and experiment — brightness is comparable across them.
      A range still at the default percentile pair reads as
      ``ABSOLUTE_DEFAULT_WINDOW`` (`_absolute_window`).
    - ``legacy``: the pre-2026-09-01 mean/sd scheme, for reproducing old
      renders exactly.
    """
    raw = _brightness_scale_raw(config)
    mode = config_choice(config, "growth_movies.brightness_scale.mode")
    rng = raw.get("range")
    arr = np.asarray([float(v) for v in vals], dtype=float)
    if mode == "absolute":
        return _absolute_window(rng)
    if arr.size == 0:
        return (0.0, 1.0)  # nothing to fit a window to; scale degrades to floor
    mean = float(np.mean(arr))
    sd = float(np.std(arr))
    if mode == "legacy":
        return (
            max(mean - 2 * sd, 0.0) if mean - sd > 0 else 0.0,
            mean + sd if mean + sd > 1 else 1.0,
        )
    lo_p, hi_p = (rng if isinstance(rng, list | tuple) and len(rng) == 2 else (5.0, 95.0))
    lo, hi = np.percentile(arr, [float(lo_p), float(hi_p)])
    if mode == "hybrid":
        cl = raw.get("clamp")
        c_lo, c_hi = (cl if isinstance(cl, list | tuple) and len(cl) == 2 else (0.0, 0.7))
        lo = min(max(float(lo), float(c_lo)), float(c_hi))
        hi = min(max(float(hi), float(c_lo)), float(c_hi))
    if hi - lo < 1e-9:
        hi = lo + 1e-9
    return float(lo), float(hi)


def slot_ramp_colour(
    slot: str,
    growth: float,
    expt_config: str | None,
    lo: float,
    hi: float,
) -> tuple[float, float, float]:
    """The growth ramp (`ramp_colour`) on ``slot``'s preset colour.

    Args:
        slot: The renderer slot (`A` or `B`) whose base colour is ramped.
        growth: The cell's growth rate, in h⁻¹.
        expt_config: The colour style: normally a `slot_style` keyed by renderer slot; a
            bare style or preset name fills the slots with its channels in display
            order.
        lo: Bottom of the brightness window (h⁻¹).
        hi: Top of the brightness window (h⁻¹).
    """
    return ramp_colour(_slot_base_colour(slot, expt_config), growth, lo, hi)


def _srgb_to_linear(v: float) -> float:
    """One sRGB-encoded channel value in [0, 1] as linear light."""
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def _linear_to_srgb(v: float) -> float:
    """One linear-light channel value in [0, 1], sRGB-encoded."""
    return 12.92 * v if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055


def noninterface_tint(slot: str, expt_config: str | None) -> tuple[float, float, float]:
    """The faint strain tint of a cell OUTSIDE the interaction radius.

    LIGHT_GRAY carrying ``NONINTERFACE_TINT_MIX`` of the slot's base colour, so
    a non-interface cell still says which strain it is without competing with
    the growth ramp drawn on the interface cells, then scaled in linear light
    to the lightness ``NONINTERFACE_LIGHTNESS`` (the hue kept). Every far cell is
    drawn equally dark whatever the strain's colour and the brightness window,
    below the middle of a bright strain colour's growth ramp.

    Args:
        slot: The renderer slot (`A` or `B`) whose base colour tints the grey.
        expt_config: The colour style: normally a `slot_style` keyed by renderer slot; a
            bare style or preset name fills the slots with its channels in display
            order.
    """
    base = _slot_base_colour(slot, expt_config)
    m = NONINTERFACE_TINT_MIX
    linear = [
        _srgb_to_linear((1 - m) * grey + m * col)
        for grey, col in zip(LIGHT_GRAY, base, strict=True)
    ]
    # Relative luminance (sRGB primaries); never 0, the grey share alone is lit.
    luminance = 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]
    target = ((NONINTERFACE_LIGHTNESS + 16.0) / 116.0) ** 3
    r, g, b = (
        float(min(1.0, _linear_to_srgb(v * target / luminance))) for v in linear
    )
    return (r, g, b)


#: Frames are rendered at the mask's own resolution and upscaled by the smallest
#: integer factor that makes the long side >= this many pixels — crisp cells,
#: no matplotlib raster (which drew a 362x440 mask onto ~2470x3000 px, 78% of
#: the stage as measured).
_FRAME_MIN_LONG_SIDE = 1400


#: A caption part narrower than this share of the frame is never split further.
_CAPTION_SEP = "  |  "


def _fit_caption(caption: str, frame_width: int, k: int) -> tuple[float, list[str]]:
    """Font scale and lines for a caption strip that stays INSIDE the frame.

    The strip used to be one line at a fixed scale, and anything wider than the
    frame was simply cut off at the right edge — which is where the newest part
    of the caption sits, so the part most likely to be lost was the one most
    recently added (the tint legend read "faint tint" and stopped).
    Shrinks the scale first (to a floor that stays readable), then wraps on the
    caption's own separators, bottom-up, so the first part stays on the last line.
    """
    import cv2  # lazy

    usable = max(1, frame_width - 10)
    scale = max(0.4, 0.35 * k)

    def width(text: str, sc: float) -> int:
        return cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, sc, 1)[0][0]

    if width(caption, scale) <= usable:
        return scale, [caption]
    scale = max(0.4, scale * usable / max(1, width(caption, scale)))
    if width(caption, scale) <= usable:
        return scale, [caption]
    lines: list[str] = []
    current = ""
    for part in caption.split(_CAPTION_SEP):
        candidate = part if not current else current + _CAPTION_SEP + part
        if current and width(candidate, scale) > usable:
            lines.append(current)
            current = part
        else:
            current = candidate
    if current:
        lines.append(current)
    return scale, lines


def _write_frame_png(
    rgb: np.ndarray, png_path: Path, caption: str | None = None
) -> None:
    """Write an RGB float [0, 1] frame as a PNG with an optional caption strip."""
    import cv2  # lazy

    h, w = rgb.shape[:2]
    k = max(1, -(-_FRAME_MIN_LONG_SIDE // max(h, w)))
    bgr = np.ascontiguousarray(
        (np.clip(rgb, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)[..., ::-1]
    )
    if k > 1:
        bgr = cv2.resize(bgr, (w * k, h * k), interpolation=cv2.INTER_NEAREST)
    if caption:
        hh, ww = bgr.shape[:2]
        scale, lines = _fit_caption(caption, ww, k)
        (_, th), base = cv2.getTextSize("Xg", cv2.FONT_HERSHEY_SIMPLEX, scale, 1)
        line_h = th + base + 4
        x0, y1 = 4, hh - 4
        tw = max(cv2.getTextSize(ln, cv2.FONT_HERSHEY_SIMPLEX, scale, 1)[0][0] for ln in lines)
        y0, x1 = max(0, y1 - line_h * len(lines)), min(ww, x0 + tw + 6)
        strip = bgr[y0:y1, x0:x1]
        strip[:] = (strip * 0.45).astype(np.uint8)
        for i, ln in enumerate(reversed(lines)):
            cv2.putText(
                bgr, ln, (x0 + 3, y1 - base - 2 - i * line_h), cv2.FONT_HERSHEY_SIMPLEX,
                scale, (255, 255, 255), 1, cv2.LINE_AA,
            )
    cv2.imwrite(  # atomic-exempt: PNG frame in a per-run temp dir, read only by the encoder
        str(png_path), bgr, [cv2.IMWRITE_PNG_COMPRESSION, 1],
    )


def cell_colour(
    label: int,
    slot: str,
    expt_config: str | None,
    *,
    t: int | None = None,
    rates: Mapping[tuple[int, int], float] | None = None,
    proximity: Mapping[tuple[int, int], bool] | None = None,
    window: tuple[float, float] = (0.0, 1.0),
    tint_far_cells: bool = False,
) -> tuple[float, float, float]:
    """The colour one labelled cell is drawn in at stack index ``t``.

    First match wins:

    1. label 0 is background → black;
    2. ``proximity`` given (interface movies) and the cell is not marked as near a partner
       at ``t`` → the slot's `noninterface_tint` when ``tint_far_cells``, else
       the ramp at zero growth;
    3. no ``rates`` mapping at all → the ramp at zero growth (a flat colouring);
    4. a rate recorded for ``(label, t)`` → the ramp at that rate;
    5. otherwise → `GHOST_UNMEASURED`.

    An EMPTY ``rates`` mapping is not "no mapping": it says the channel measured
    nothing, so every cell is a ghost. The ramp uses ``window``,
    the slot's own brightness window.

    Args:
        label: The cell's label id in the mask frame; 0 is background.
        slot: The renderer slot (`A` or `B`) the cell belongs to.
        expt_config: The colour style: normally a `slot_style` keyed by renderer slot; a
            bare style or preset name fills the slots with its channels in display
            order.
        t: The stack index of the frame; `None` (default) skips the proximity test and
            the rate lookup, so the cell draws as a ghost unless `rates` is `None`.
        rates: The slot's `{(label id, stack index): rate}` map in h⁻¹; `None` (default)
            draws every cell at zero growth, an empty map draws every cell as a ghost.
        proximity: The slot's `{(label id, stack index): near a partner}` map for
            interface movies; `None` (default) means no interface selection.
        window: The slot's `(lo, hi)` brightness window in h⁻¹ (default `(0.0, 1.0)`).
        tint_far_cells: Draw a cell away from the interface in the slot's
            `noninterface_tint` instead of the ramp at zero growth (default `False`).
    """
    k = int(label)
    if k == 0:
        return BLACK
    lo, hi = window
    if proximity is not None and t is not None and not proximity.get((k, t), False):
        if tint_far_cells:
            return noninterface_tint(slot, expt_config)
        return slot_ramp_colour(slot, 0.0, expt_config, lo, hi)
    if rates is None:
        return slot_ramp_colour(slot, 0.0, expt_config, lo, hi)
    if t is not None:
        key = (k, t)
        if key in rates:
            return slot_ramp_colour(slot, rates[key], expt_config, lo, hi)
    return GHOST_UNMEASURED


# ---------------------------------------------------------------------------
# Cell edges
# ---------------------------------------------------------------------------


def label_edges(labels: np.ndarray) -> np.ndarray:
    """Boolean mask of every cell pixel that touches something other than its cell.

    A pixel with a non-zero label is an edge when any of its four orthogonal
    neighbours carries a different label or lies outside the frame. The line is
    one pixel thick and INSIDE each cell, so two touching cells each mark their
    own side; background is never an edge.

    Args:
        labels: A 2-D integer label image (0 = background).
    """
    lab = np.asarray(labels)
    if lab.size == 0:
        return np.zeros(lab.shape, dtype=bool)
    # -1 never occurs in a label stack, so the frame border reads as "different".
    padded = np.pad(lab.astype(np.int64), 1, constant_values=-1)
    centre = padded[1:-1, 1:-1]
    differs = (
        (padded[:-2, 1:-1] != centre)
        | (padded[2:, 1:-1] != centre)
        | (padded[1:-1, :-2] != centre)
        | (padded[1:-1, 2:] != centre)
    )
    return differs & (lab > 0)


# ---------------------------------------------------------------------------
# Frame rendering (numpy + cv2 — safe on the thread backend, no pyplot)
# ---------------------------------------------------------------------------


def _frame_png_path(out_dir: str, t: int) -> Path:
    """``frame_<t>.png`` — the encoder orders a movie's frames by this number."""
    return Path(out_dir) / f"frame_{t:05d}.png"


def _two_slot_composite(
    labels_a: np.ndarray,
    labels_b: np.ndarray,
    rgb_a: np.ndarray,
    rgb_b: np.ndarray,
) -> np.ndarray:
    """Slot A's cells over slot B's over black, then both slots' edges in black.

    Precedence is by label (no blending): where slot A has a cell its colour is
    used, else slot B's where it has one, else background. Each slot's edges
    are found on its own label frame and their union is painted last, so a
    slot-B outline shows through a slot-A cell.
    """
    composite = np.where(
        (labels_a > 0)[..., None],
        rgb_a,
        np.where((labels_b > 0)[..., None], rgb_b, 0.0),
    )
    composite[label_edges(labels_a) | label_edges(labels_b)] = 0.0
    return composite


def render_growth_frame(
    t: int,
    labels_a: np.ndarray,
    labels_b: np.ndarray,
    expt_config: str | None,
    out_dir: str,
    *,
    window_a: tuple[float, float] = (0.0, 1.0),
    window_b: tuple[float, float] = (0.0, 1.0),
    rates_a: Mapping[tuple[int, int], float] | None = None,
    rates_b: Mapping[tuple[int, int], float] | None = None,
    proximity_a: Mapping[tuple[int, int], bool] | None = None,
    proximity_b: Mapping[tuple[int, int], bool] | None = None,
    tint_far_cells: bool = False,
    caption: str | None = None,
) -> None:
    """Colour one pair of label frames by growth and write it as ``frame_<t>.png``.

    Each slot's cells are coloured by `cell_colour` with that slot's rates,
    proximity map and window; the two are composited by `_two_slot_composite`
    and written by `_write_frame_png` (upscaled, optional caption strip inside
    the frame). Shared with `growth_radius_movies`, which passes the proximity
    maps, ``tint_far_cells=True`` and a caption.

    Args:
        t: The stack index of the frame; also the number in the written `frame_<t>.png`.
        labels_a: Slot A's 2-D label frame.
        labels_b: Slot B's 2-D label frame, the same shape.
        expt_config: The colour style: normally a `slot_style` keyed by renderer slot; a
            bare style or preset name fills the slots with its channels in display
            order.
        out_dir: Directory the PNG is written into.
        window_a: Slot A's `(lo, hi)` brightness window in h⁻¹ (default `(0.0, 1.0)`).
        window_b: Slot B's `(lo, hi)` brightness window in h⁻¹ (default `(0.0, 1.0)`).
        rates_a: Slot A's `{(label id, stack index): rate}` map, as `cell_colour` reads
            it (default `None`).
        rates_b: Slot B's `{(label id, stack index): rate}` map, as `cell_colour` reads
            it (default `None`).
        proximity_a: Slot A's interface map, as `cell_colour` reads it; `None` (default)
            for a whole-chamber movie.
        proximity_b: Slot B's interface map, as `cell_colour` reads it; `None` (default)
            for a whole-chamber movie.
        tint_far_cells: Passed to `cell_colour`: tint cells away from the interface
            rather than drawing them at zero growth (default `False`).
        caption: Text drawn in a strip inside the frame; `None` (default) draws none.
    """

    def _colours(slot: str, rates, proximity, window):
        return lambda label: cell_colour(
            label,
            slot,
            expt_config,
            t=t,
            rates=rates,
            proximity=proximity,
            window=window,
            tint_far_cells=tint_far_cells,
        )

    rgb_a = paint_labels(labels_a, _colours(_SLOT_A, rates_a, proximity_a, window_a), depth=3)
    rgb_b = paint_labels(labels_b, _colours(_SLOT_B, rates_b, proximity_b, window_b), depth=3)
    composite = _two_slot_composite(labels_a, labels_b, rgb_a, rgb_b)
    _write_frame_png(composite, _frame_png_path(out_dir, t), caption)


def _growth_frame_job(
    job: tuple[int, np.ndarray, np.ndarray],
    *,
    expt_config: str | None,
    out_dir: str,
    window_a: tuple[float, float],
    window_b: tuple[float, float],
    rates_a: Mapping[tuple[int, int], float],
    rates_b: Mapping[tuple[int, int], float],
) -> None:
    """Single-argument adapter for `run_jobs_parallel` (one growth frame)."""
    t, labels_a, labels_b = job
    render_growth_frame(
        t,
        labels_a,
        labels_b,
        expt_config,
        out_dir,
        window_a=window_a,
        window_b=window_b,
        rates_a=rates_a,
        rates_b=rates_b,
    )


def render_unfiltered_frame(
    t: int,
    labels_a: np.ndarray,
    labels_b: np.ndarray,
    colour_a: tuple[float, float, float],
    colour_b: tuple[float, float, float],
    out_dir: str,
) -> None:
    """One frame in fixed slot colours (no rates, tints or ghosts) as ``frame_<t>.png``.

    Args:
        t: The stack index of the frame; also the number in the written `frame_<t>.png`.
        labels_a: Slot A's 2-D label frame.
        labels_b: Slot B's 2-D label frame, the same shape.
        colour_a: The RGB (each in [0, 1]) every slot A cell is filled with.
        colour_b: The RGB (each in [0, 1]) every slot B cell is filled with.
        out_dir: Directory the PNG is written into.
    """
    rgb_a = paint_labels(labels_a, lambda label: colour_a if label else BLACK, depth=3)
    rgb_b = paint_labels(labels_b, lambda label: colour_b if label else BLACK, depth=3)
    composite = _two_slot_composite(labels_a, labels_b, rgb_a, rgb_b)
    _write_frame_png(composite, _frame_png_path(out_dir, t))


def _unfiltered_frame_job(
    job: tuple[int, np.ndarray, np.ndarray],
    *,
    colour_a: tuple[float, float, float],
    colour_b: tuple[float, float, float],
    out_dir: str,
) -> None:
    """Single-argument adapter for `run_jobs_parallel` (one unfiltered frame)."""
    t, labels_a, labels_b = job
    render_unfiltered_frame(t, labels_a, labels_b, colour_a, colour_b, out_dir)


# ---------------------------------------------------------------------------
# HDF5 + CSV loading
# ---------------------------------------------------------------------------


def _load_h5_labels(h5_path: Path) -> np.ndarray | None:
    """Load the 'labels' dataset from an HDF5 file. Returns None on failure."""
    if not h5_path.exists():
        return None
    try:
        import h5py
        with h5py.File(str(h5_path), "r") as fh:
            if "labels" not in fh:
                logger.warning("No 'labels' dataset in %s", h5_path)
                return None
            return np.asarray(fh["labels"])
    except Exception as exc:  # noqa: BLE001 - besteffort
        logger.warning("Failed to load HDF5 labels from %s: %s", h5_path, exc)
        return None


# ---------------------------------------------------------------------------
# Movie creation
# ---------------------------------------------------------------------------


#: Frame-render concurrency for both movie drivers. A bare cap, not a per-job
#: RAM estimate: each job ships one already-materialised frame pair and only
#: draws it, so the work is CPU-bound and its footprint is that pair.
_FRAME_JOB_CAP = 8


def _stacks_renderable(
    labels_a: np.ndarray | None,
    labels_b: np.ndarray | None,
    frames_a: np.ndarray | None,
    frames_b: np.ndarray | None,
    what: str,
) -> bool:
    """Whether two stacks can be drawn as one movie; raises on a frame mismatch."""
    if labels_a is None or labels_b is None:
        logger.warning("%s: a label stack is missing — nothing rendered", what)
        return False
    _check_frame_numbers(frames_a, frames_b)
    if labels_a.shape != labels_b.shape:
        logger.warning(
            "%s: label stacks differ in shape (%s vs %s) — nothing rendered",
            what,
            labels_a.shape,
            labels_b.shape,
        )
        return False
    return True


def _mean_non_negative(rates: Mapping[tuple[int, int], float]) -> float:
    """Mean of the rates that are >= 0, or 0.0 when there are none."""
    kept = [v for v in rates.values() if v >= 0]
    return float(np.mean(kept)) if kept else 0.0


class MovieNotWritten(RuntimeError):
    """A movie this call was asked to write was not written (frame or encode failure).

    Raised rather than returned: `run()` already turns a raising render into a
    named failure with no record, and a return value is what both renderers used
    to drop. An older movie on disk stays there — the encoder
    publishes atomically — but it is never recorded as this run's.
    """


def _refuse_incomplete_movie(
    out_file: str, failures: Sequence[tuple[Any, BaseException]]
) -> None:
    """Raise `MovieNotWritten` when any frame job failed: no shorter movie is encoded."""
    if not failures:
        return
    first_job, first_exc = min(failures, key=lambda f: int(f[0][0]))
    raise MovieNotWritten(
        f"{Path(out_file).name}: {len(failures)} frame(s) failed to render "
        f"(first: frame {int(first_job[0])}: {first_exc}); not encoded"
    )


def render_unfiltered_movie(
    labels_a: np.ndarray | None,
    labels_b: np.ndarray | None,
    out_file: str,
    expt_config: str | None,
    *,
    config: Mapping[str, Any] | None = None,
    frames_a: np.ndarray | None = None,
    frames_b: np.ndarray | None = None,
) -> None:
    """Every cell in its slot's fixed preset colour, one frame per stack index.

    ``frames_a``/``frames_b`` are the stacks' absolute frame numbers; two that
    disagree raise `ValueError` (`_check_frame_numbers`). A frame that fails to
    render, or an encode that writes nothing, raises `MovieNotWritten`.

    Args:
        labels_a: Slot A's label stack (frames × height × width); `None` renders
            nothing.
        labels_b: Slot B's label stack, the same shape; `None` renders nothing.
        out_file: Path of the MP4 to write.
        expt_config: The colour style: normally a `slot_style` keyed by renderer slot; a
            bare style or preset name fills the slots with its channels in display
            order.
        config: The experiment config, read for the frame-render worker sizing and
            `movies.gpu_encode`; `None` (default) uses the defaults.
        frames_a: Absolute frame number of each plane of `labels_a`; `None` when
            unknown.
        frames_b: Absolute frame number of each plane of `labels_b`; `None` when
            unknown.
    """
    if not _stacks_renderable(labels_a, labels_b, frames_a, frames_b, out_file):
        return
    assert labels_a is not None and labels_b is not None
    colour_a = _slot_base_colour(_SLOT_A, expt_config)
    colour_b = _slot_base_colour(_SLOT_B, expt_config)
    n_frames = int(labels_a.shape[0])
    temp_dir = friendchip_tempdir("frames_no_filters")
    try:
        jobs = [(t, labels_a[t], labels_b[t]) for t in range(n_frames)]
        _, failures = run_jobs_parallel(
            jobs,
            partial(
                _unfiltered_frame_job,
                colour_a=colour_a,
                colour_b=colour_b,
                out_dir=temp_dir,
            ),
            config=config,
            # Bare cap on purpose: one materialised frame pair per job, CPU-bound
            # drawing — there is no per-job footprint worth estimating.
            cap=_FRAME_JOB_CAP,
            dashboard_title=f"{Path(out_file).stem} — frames",
            accumulate_results=False,
        )
        for job, exc in failures:
            logger.warning("Unfiltered frame %d render error: %s", job[0], exc)
        _refuse_incomplete_movie(out_file, failures)
        if not _encode_frames_to_mp4(
            temp_dir,
            out_file,
            label="unfiltered",
            gpu_encode=_gpu_encode_setting(config),
        ):
            raise MovieNotWritten(f"{Path(out_file).name}: encoding failed")
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def render_growth_movie(
    labels_a: np.ndarray | None,
    labels_b: np.ndarray | None,
    out_file: str,
    expt_config: str | None,
    rates_a: dict[tuple[int, int], float] | None = None,
    rates_b: dict[tuple[int, int], float] | None = None,
    *,
    config: Mapping[str, Any] | None = None,
    frames_a: np.ndarray | None = None,
    frames_b: np.ndarray | None = None,
) -> dict[str, float]:
    """The growth-rate movie of two label stacks, one frame per stack index.

    ``rates_a``/``rates_b`` are the (smoothed) ``{(label id, stack index): rate}``
    maps; ``None`` is taken as "measured nothing", so every cell draws as a
    ghost. Each slot's brightness window comes from its own map
    (`_brightness_window`). Returns per slot the mean of the non-negative rates
    (0.0 when none, and for stacks that cannot be drawn). Two stacks whose recorded
    frame numbers disagree raise `ValueError`; a frame that fails to render, or an
    encode that writes nothing, raises `MovieNotWritten`.

    Args:
        labels_a: Slot A's label stack (frames × height × width); `None` renders
            nothing.
        labels_b: Slot B's label stack, the same shape; `None` renders nothing.
        out_file: Path of the MP4 to write.
        expt_config: The colour style: normally a `slot_style` keyed by renderer slot; a
            bare style or preset name fills the slots with its channels in display
            order.
        rates_a: Slot A's (smoothed) rate map in h⁻¹ (default `None`, measured nothing).
        rates_b: Slot B's (smoothed) rate map in h⁻¹ (default `None`, measured nothing).
        config: The experiment config, read for `growth_movies.brightness_scale`, the
            frame-render worker sizing and `movies.gpu_encode`; `None` (default) uses
            the defaults.
        frames_a: Absolute frame number of each plane of `labels_a`; `None` when
            unknown.
        frames_b: Absolute frame number of each plane of `labels_b`; `None` when
            unknown.
    """
    summary = {_SLOT_A: 0.0, _SLOT_B: 0.0}
    if not _stacks_renderable(labels_a, labels_b, frames_a, frames_b, out_file):
        return summary
    assert labels_a is not None and labels_b is not None
    rates_a = {} if rates_a is None else rates_a
    rates_b = {} if rates_b is None else rates_b

    window_a = _brightness_window(rates_a.values(), config)
    window_b = _brightness_window(rates_b.values(), config)
    logger.info(
        "growth movie brightness windows (h^-1): %s [%.3f, %.3f], %s [%.3f, %.3f]",
        _SLOT_A,
        *window_a,
        _SLOT_B,
        *window_b,
    )
    summary = {
        _SLOT_A: _mean_non_negative(rates_a),
        _SLOT_B: _mean_non_negative(rates_b),
    }

    n_frames = int(labels_a.shape[0])
    temp_dir = friendchip_tempdir("frames")
    try:
        jobs = [(t, labels_a[t], labels_b[t]) for t in range(n_frames)]
        done = itertools.count(1)
        t_render = time.monotonic()
        _, failures = run_jobs_parallel(
            jobs,
            partial(
                _growth_frame_job,
                expt_config=expt_config,
                out_dir=temp_dir,
                window_a=window_a,
                window_b=window_b,
                rates_a=rates_a,
                rates_b=rates_b,
            ),
            config=config,
            backend="thread",
            # Bare cap on purpose: one materialised frame pair per job, CPU-bound
            # drawing — there is no per-job footprint worth estimating.
            cap=_FRAME_JOB_CAP,
            # Main thread: lands in the position's dashboard row bound by run().
            on_result=lambda *_: report_job_progress(next(done), n_frames),
            dashboard_title=f"{Path(out_file).stem} — frames",
            accumulate_results=False,
        )
        render_s = time.monotonic() - t_render
        for job, exc in failures:
            logger.warning("Growth frame %d render error: %s", job[0], exc)
        _refuse_incomplete_movie(out_file, failures)
        t_encode = time.monotonic()
        if not _encode_frames_to_mp4(
            temp_dir,
            out_file,
            label="growth-rate",
            gpu_encode=_gpu_encode_setting(config),
        ):
            raise MovieNotWritten(f"{Path(out_file).name}: encoding failed")
        logger.info(
            "[timing] %s: %d frame(s), render=%.1fs (%.3fs/frame), encode=%.1fs",
            Path(out_file).name,
            n_frames,
            render_s,
            render_s / max(1, n_frames),
            time.monotonic() - t_encode,
        )
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)
    return summary


# ---------------------------------------------------------------------------
# Summary plots
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Position discovery
# ---------------------------------------------------------------------------


def _split_start_frame(
    midap_dir: Path,
    frame_index: FrameIndex,
    starts: Mapping[str, int],
) -> tuple[int, str]:
    """Where this split begins, preferring the DATA over the config (P4).

    Since absolute frame numbering (P2) each lineage output records the real
    frame number of every stack index, so a split's start is simply its first
    recorded frame — read from the same file the stack comes from, and therefore
    incapable of disagreeing with it.

    ``config.split_ranges`` remains the fallback for **legacy** outputs written
    before P2, where the recorded frames are positional and every split would
    otherwise claim to start at 0 — collapsing the ordering this function exists
    to establish. Returns the source too, so a mixed position can say so.
    """
    if frame_index.is_absolute:
        return frame_index.to_frame(0), "data"
    split_name = midap_dir.parent.name
    return int(starts.get(split_name, 1)), "config"


class StitchedLineage(tuple):
    """``(labels, sliding_window, frame_map)`` plus the frame identity behind them.

    It unpacks as the 3-tuple every caller has always received. A caller (or a
    test stub) that hands back a PLAIN 3-tuple is read by `_stitched_identity`
    as unnumbered — the legacy positional path — never as numbered.

    ``frames`` is the absolute frame number of every stack index, or ``None``
    when the retained stack is not fully numbered (a pre-absolute-numbering
    output, or a mix). ``omitted_splits`` names each lineage directory that was
    asked for and is NOT in the stack; every other field describes
    only what was retained, so the four always agree with each other.
    ``split_starts`` is the stack index at which each retained split begins
    (``(0,)`` for one split): track ids repeat per split, so a per-label
    operation along the stack must not cross them.
    ``segment_breaks`` maps a label to the stack indices where a new jump-gate
    segment of it begins, which a smoothing window must not cross either.
    """

    frames: np.ndarray | None
    omitted_splits: tuple[str, ...]
    split_starts: tuple[int, ...]
    segment_breaks: dict[int, tuple[int, ...]]

    def __new__(
        cls,
        labels: np.ndarray | None,
        sliding_window: dict[tuple[int, int], float],
        frame_map: dict[int, int],
        *,
        frames: np.ndarray | None = None,
        omitted_splits: Iterable[str] = (),
        split_starts: Iterable[int] = (),
        segment_breaks: Mapping[int, Iterable[int]] | None = None,
    ) -> StitchedLineage:
        self = super().__new__(cls, (labels, sliding_window, frame_map))
        self.frames = frames
        self.omitted_splits = tuple(omitted_splits)
        self.split_starts = tuple(int(i) for i in split_starts)
        self.segment_breaks = {
            int(k): tuple(int(i) for i in v) for k, v in (segment_breaks or {}).items()
        }
        return self


def _stitched_split_starts(loaded: Any) -> tuple[int, ...]:
    """Where each split of a `_load_stitched_lineage` result begins (empty: unknown)."""
    return loaded.split_starts if isinstance(loaded, StitchedLineage) else ()


def _stitched_segment_breaks(loaded: Any) -> dict[int, tuple[int, ...]]:
    """Where each label's jump-gate segments begin in a stitched result (empty: none)."""
    return loaded.segment_breaks if isinstance(loaded, StitchedLineage) else {}


def _stitched_identity(loaded: Any) -> tuple[np.ndarray | None, tuple[str, ...]]:
    """``(frames, omitted_splits)`` of a `_load_stitched_lineage` result.

    A plain tuple carries no frame identity, so it is unnumbered by definition.
    """
    if isinstance(loaded, StitchedLineage):
        return loaded.frames, loaded.omitted_splits
    return None, ()


def _frame_record_matches(d: Path, fi: FrameIndex, labels: np.ndarray) -> bool:
    """False (and a warning) when a split's recorded frames cannot label its stack."""
    if not fi.is_absolute or fi.frames is None:
        return True
    if int(fi.frames.size) == int(labels.shape[0]):
        return True
    logger.warning(
        "%s: records %d frame number(s) for a %d-frame stack — left out, because "
        "no plane of it can be tied to an acquisition time",
        d, int(fi.frames.size), int(labels.shape[0]),
    )
    return False


def _load_stitched_lineage(
    midap_dirs: Sequence[Path | SplitLineage],
    split_ranges: list[tuple[str, int, int]] | None = None,
) -> StitchedLineage:
    """Stitch every split's lineage into one stack, sliding-window dict and frame map.

    Each split is offset by its start frame (from its own ``tracking_strack.h5``;
    ``split_ranges`` is a legacy fallback for pre-absolute-numbering outputs) because
    per-split CSVs restart at frame 0 and trackIDs repeat across splits, so
    ``(track_id, index)`` keys would alias. Unsplit input passes through unchanged.

    **The result is always one coherent timeline**. Splits whose
    frame dimensions differ cannot share a stack; the earliest split's dimensions
    win and every other split is left out of ALL four fields and named in
    ``omitted_splits``. This used to return the first stack with every split's
    growth keys and frame map, so a later split's frames mapped past the end of
    the stack it came with — no frames drawn on a real run, an IndexError under
    ``--test``. A split whose recorded frame numbers do not match its stack
    length is left out the same way.
    """
    if not midap_dirs:
        return StitchedLineage(None, {}, {})

    starts = {name: start for name, start, _end in (split_ranges or [])}

    # Read each split's frame index ONCE, here: it is both the ordering key and
    # the offset map, and re-reading it per phase is how the two could drift.
    # A split cut out of a whole-movie stack keeps its own planes:
    # its frame index and the slice of the stack are the window's.
    entries: list[tuple[int, Path, FrameIndex]] = []
    planes: dict[Path, slice] = {}
    sources: set[str] = set()
    for lin in map(lineage_files, midap_dirs):
        d = lin.lineage_dir
        try:
            fi, planes[d] = window_stack(lin, load_frame_index(lin.tracks_h5))
        except ValueError as exc:
            logger.warning("%s — that split is absent from the movie", exc)
            continue
        start, source = _split_start_frame(d, fi, starts)
        sources.add(source)
        entries.append((start, d, fi))
    if not entries:
        return StitchedLineage(None, {}, {}, omitted_splits=[
            str(lineage_files(d).lineage_dir) for d in midap_dirs
        ])
    entries.sort(key=lambda e: e[0])
    if "config" in sources and len(entries) > 1:
        logger.info(
            "Split ordering came from %s for %s — outputs written before absolute "
            "frame numbering fall back to config split_ranges",
            "/".join(sorted(sources)),
            lineage_files(midap_dirs[0]).lineage_dir.parent.parent,
        )

    omitted: list[str] = []
    if len(entries) == 1:
        _start, d, fi = entries[0]
        lin = lineage_files(d)
        labels = _load_h5_labels(lin.tracks_h5)
        if labels is not None:
            labels = labels[planes[d]]
        if labels is not None and not _frame_record_matches(d, fi, labels):
            return StitchedLineage(None, {}, {}, omitted_splits=[str(d)])
        return StitchedLineage(
            labels,
            read_stack_growth_rates(lin.updated_or_raw(), fi),
            _absolute_to_stitched(fi, 0),
            frames=fi.frames if fi.is_absolute else None,
            split_starts=(0,),
            segment_breaks=read_stack_segment_breaks(lin.updated_or_raw(), fi),
        )

    loaded: list[tuple[int, Path, FrameIndex, np.ndarray]] = []
    for start, d, fi in entries:
        labels = _load_h5_labels(lineage_files(d).tracks_h5)
        if labels is not None:
            labels = labels[planes[d]]
        if labels is None:
            logger.warning("No labels for %s — that split is absent from the movie", d)
            omitted.append(str(d))
            continue
        if not _frame_record_matches(d, fi, labels):
            omitted.append(str(d))
            continue
        loaded.append((start, d, fi, labels))
    if not loaded:
        return StitchedLineage(None, {}, {}, omitted_splits=omitted)

    # One stack needs one frame size. Decide membership BEFORE any offset is
    # assigned, so the growth keys and the frame map are built only for the
    # splits that are actually in the stack.
    ref_shape = loaded[0][3].shape[1:]
    kept: list[tuple[int, Path, FrameIndex, np.ndarray]] = []
    for item in loaded:
        _start, d, _fi, labels = item
        if labels.shape[1:] != ref_shape:
            logger.warning(
                "%s: frame dimensions %s differ from the first split's %s — this "
                "split is left out of the stitched movie",
                d, tuple(labels.shape[1:]), tuple(ref_shape),
            )
            omitted.append(str(d))
            continue
        kept.append(item)

    origin = kept[0][0]
    stacks: list[np.ndarray] = []
    sw_all: dict[tuple[int, int], float] = {}
    frame_map: dict[int, int] = {}
    cursor = 0
    split_starts: list[int] = []
    breaks_all: dict[int, list[int]] = {}
    for start, d, fi, labels in kept:
        # Splits are PACKED end to end: `offset` is always the running cursor.
        # Non-contiguous ranges (a gap, an unexported stretch, a split left out
        # above) are not padded with blank frames. This is the NORMAL path with an
        # inset split (settling cut); `frame_map` carries absolute → stitched.
        if start - origin != cursor:
            logger.info(
                "Split at frame %d follows a gap; packing it at index %d", start, cursor
            )
        offset = cursor
        split_starts.append(offset)
        table = lineage_files(d).updated_or_raw()
        for (tid, local_f), value in read_stack_growth_rates(table, fi).items():
            sw_all[(tid, local_f + offset)] = value
        for tid, at in read_stack_segment_breaks(table, fi).items():
            breaks_all.setdefault(tid, []).extend(at_i + offset for at_i in at)
        frame_map.update(_absolute_to_stitched(fi, offset))
        stacks.append(labels)
        cursor += labels.shape[0]

    frames: np.ndarray | None = None
    if all(fi.is_absolute and fi.frames is not None for _s, _d, fi, _l in kept):
        frames = np.concatenate(
            [fi.frames for _s, _d, fi, _l in kept if fi.frames is not None]
        )
        if not bool(np.all(np.diff(frames) > 0)):
            # Two splits claiming the same acquisition: the map above is
            # last-wins and no index can be named uniquely, so report the stack
            # as unnumbered rather than assert an identity it does not have.
            logger.warning(
                "%s: splits overlap in absolute frame numbers — stitched stack "
                "treated as unnumbered",
                lineage_files(midap_dirs[0]).lineage_dir.parent.parent,
            )
            frames = None
    labels_out = stacks[0] if len(stacks) == 1 else np.concatenate(stacks, axis=0)
    return StitchedLineage(
        labels_out, sw_all, frame_map, frames=frames, omitted_splits=omitted,
        split_starts=split_starts, segment_breaks=breaks_all,
    )


def _absolute_to_stitched(frame_index: FrameIndex, offset: int) -> dict[int, int]:
    """``{absolute frame -> index in the stitched stack}`` for one split.

    Any per-frame side table built from a lineage-derived CSV (the partner
    fractions behind the interface movies, for instance) is keyed by ABSOLUTE
    frame, while the renderer addresses the stack positionally. Without this the
    table silently misses on nearly every frame — the same defect that left the
    growth movies flat for the first 61% of a non-first split.
    """
    if not frame_index.is_absolute or frame_index.frames is None:
        return {}
    return {int(f): i + offset for i, f in enumerate(frame_index.frames)}


# ---------------------------------------------------------------------------
# Channel pairing — by absolute frame, never by list position
# ---------------------------------------------------------------------------


#: Frames per movie under ``--test``. Applied AFTER the channels are paired, so the
#: two truncated stacks still depict the same acquisitions.
_TEST_FRAMES = 10

#: The movies a ``--test`` run clears from its ``Verifications/`` directories
#: before rendering. Deliberately not ``_OUTPUT_GLOBS``: a real run keeps its
#: movies for resume and clears nothing.
_TEST_MOVIE_GLOBS = ("*_growth_movie*.mp4", "*_unfiltered*.mp4")


@dataclass(frozen=True)
class ChannelStack:
    """One channel's label stack, its growth keys and its frame identity.

    ``sliding_window`` is keyed ``(trackID, index into labels)``; ``frames`` holds
    the absolute frame number of each index, or ``None`` for an output written
    before absolute numbering.
    """

    labels: np.ndarray
    sliding_window: dict[tuple[int, int], float]
    frames: np.ndarray | None = None
    #: Stack index where each stitched split begins (empty: one split).
    split_starts: tuple[int, ...] = ()
    #: Label -> stack indices where a new jump-gate segment of it begins.
    segment_breaks: Mapping[int, tuple[int, ...]] = field(default_factory=dict)

    def head(self, n: int) -> ChannelStack:
        """The first ``n`` planes, with the growth keys and frames that go with them."""
        if self.labels.shape[0] <= n:
            return self
        return ChannelStack(
            self.labels[:n],
            {k: v for k, v in self.sliding_window.items() if k[1] < n},
            None if self.frames is None else self.frames[:n],
            tuple(i for i in self.split_starts if i < n),
            {
                k: kept
                for k, v in self.segment_breaks.items()
                if (kept := tuple(i for i in v if i < n))
            },
        )


def smooth_channel_rates(
    stack: ChannelStack, window: int, method: str, min_obs: int
) -> dict[tuple[int, int], float]:
    """A channel stack's rates smoothed for the movie: the ONE call both runners make.

    Within a split and within a jump-gate segment of a label, never across either, so a runner cannot pass one boundary and forget the
    other.

    Args:
        stack: The channel's stack: its `{(label id, stack index): rate}` map, split
            starts and jump-gate segment breaks.
        window: The smoothing window, in stack entries of one label; 1 or less leaves
            the rates unchanged (`growth_movies.movie_smoothing_window`).
        method: `median`, `ema`, or anything else for the mean
            (`growth_movies.movie_smoothing_method`).
        min_obs: The fewest non-NaN values a window needs; with fewer the entry keeps
            its own rate (`growth_movies.movie_smoothing_min_obs`).
    """
    return _smooth_sliding_window_dict(
        stack.sliding_window, window, method, min_obs,
        split_starts=stack.split_starts, segment_breaks=stack.segment_breaks,
    )


@dataclass(frozen=True)
class ChannelAlignment:
    """Outcome of `_align_channel_stacks`.

    ``stacks`` share one timeline (index ``i`` is the same acquisition in each);
    ``frame_map`` is absolute frame → index on it (empty when unnumbered);
    ``dropped`` counts, per channel, the frames that were not on it. ``refused``
    is the stated reason when no shared timeline exists — ``stacks`` is then
    empty, and nothing may be rendered from these inputs.
    """

    stacks: dict[str, ChannelStack]
    frame_map: dict[int, int]
    dropped: dict[str, int]
    refused: str | None = None


def _frame_span(frames: np.ndarray) -> str:
    return f"{int(frames[0])}-{int(frames[-1])}" if frames.size else "none"


def _align_channel_stacks(
    stacks: Mapping[str, ChannelStack | None],
) -> ChannelAlignment:
    """Put two channels' stacks on ONE timeline before anything pairs them by index.

    The overlay draws ``gfp[i]`` over ``mch[i]``, and lineage numbers each
    channel's stack independently from its own mask files, so two stacks of the
    same shape can still depict different acquisitions: ``[100, 101, 103]``
    against ``[100, 102, 103]`` paired frame 101 with frame 102.

    Policy — the COMMON timeline:

    * both channels numbered → keep the frames BOTH have, in order; each channel's
      growth keys are re-indexed onto it and what was dropped is counted per
      channel (the caller logs it). No common frame → refused.
    * neither numbered (outputs from before absolute numbering) → index ``i`` is
      the only identity there is, so they are paired positionally — the one
      deliberate legacy fallback — and only when their lengths agree. Unequal
      lengths → refused: which planes line up is unknowable, and trimming the
      tail would be a guess.
    * one numbered, one not → refused; no timeline can be shared.
    * different frame dimensions → refused.

    A single channel (monoculture) is returned unchanged; its partner is the
    caller's blank stack, which takes the present channel's frames.
    """
    present = {r: s for r, s in stacks.items() if s is not None}

    def _refuse(reason: str) -> ChannelAlignment:
        return ChannelAlignment({}, {}, {}, reason)

    if len(present) < 2:
        fmap: dict[int, int] = {}
        for st in present.values():
            if st.frames is not None:
                fmap = {int(f): i for i, f in enumerate(st.frames)}
        return ChannelAlignment(dict(present), fmap, dict.fromkeys(present, 0))

    shapes = {
        r: tuple(int(x) for x in st.labels.shape[1:]) for r, st in present.items()
    }
    if len(set(shapes.values())) > 1:
        return _refuse(
            "frame dimensions differ between channels ("
            + ", ".join(f"{r} {'x'.join(map(str, sh))}" for r, sh in shapes.items())
            + ")"
        )

    numbered = [r for r, st in present.items() if st.frames is not None]
    if not numbered:
        lengths = {r: int(st.labels.shape[0]) for r, st in present.items()}
        if len(set(lengths.values())) > 1:
            return _refuse(
                "unnumbered (pre-absolute-numbering) stacks of unequal length ("
                + ", ".join(f"{r} {n}" for r, n in lengths.items())
                + ") cannot be paired frame by frame — re-run lineage to record "
                "frame numbers"
            )
        return ChannelAlignment(dict(present), {}, dict.fromkeys(present, 0))
    if len(numbered) != len(present):
        unnumbered = sorted(set(present) - set(numbered))
        return _refuse(
            f"frame numbering differs between channels ({', '.join(numbered)} "
            f"record absolute frames, {', '.join(unnumbered)} do not) — re-run "
            "lineage for the unnumbered channel"
        )

    frame_sets: dict[str, np.ndarray] = {}
    for r, st in present.items():
        fr = np.asarray(st.frames, dtype=np.int64)
        if fr.size != st.labels.shape[0] or not bool(np.all(np.diff(fr) > 0)):
            return _refuse(
                f"{r}'s frame record ({fr.size} number(s)) does not label its "
                f"{int(st.labels.shape[0])}-frame stack in order"
            )
        frame_sets[r] = fr

    common: np.ndarray | None = None
    for fr in frame_sets.values():
        common = fr if common is None else np.intersect1d(common, fr)
    assert common is not None
    if common.size == 0:
        return _refuse(
            "no acquisition frame in common ("
            + "; ".join(f"{r} {_frame_span(fr)}" for r, fr in frame_sets.items())
            + ")"
        )

    out: dict[str, ChannelStack] = {}
    dropped: dict[str, int] = {}
    for r, st in present.items():
        fr = frame_sets[r]
        keep = np.flatnonzero(np.isin(fr, common))
        dropped[r] = int(fr.size - keep.size)
        if dropped[r] == 0:
            out[r] = st
            continue
        new_of_old = {int(old): new for new, old in enumerate(keep)}
        out[r] = ChannelStack(
            st.labels[keep],
            {
                (tid, new_of_old[i]): v
                for (tid, i), v in st.sliding_window.items()
                if i in new_of_old
            },
            fr[keep],
            tuple(int(np.searchsorted(keep, i)) for i in st.split_starts),
            {
                k: tuple(int(np.searchsorted(keep, i)) for i in v)
                for k, v in st.segment_breaks.items()
            },
        )
    return ChannelAlignment(out, {int(f): i for i, f in enumerate(common)}, dropped)


def _log_alignment(note: str, alignment: ChannelAlignment) -> None:
    """Say how many frames the common timeline cost each channel, when any."""
    if not any(alignment.dropped.values()):
        return
    logger.warning(
        "%s: channels paired on %d common frame(s); dropped %s (frames only the "
        "other channel has)",
        note, len(alignment.frame_map),
        ", ".join(f"{r} {n}" for r, n in alignment.dropped.items()),
    )


def _check_frame_numbers(
    gfp_frame_numbers: np.ndarray | None, mch_frame_numbers: np.ndarray | None
) -> None:
    """Raise when both stacks carry frame numbers and they are not the same timeline.

    Equal SHAPES are not temporal alignment; callers pair first with
    `_align_channel_stacks`. This is the renderer's own guard against a caller
    that did not.
    """
    if gfp_frame_numbers is None or mch_frame_numbers is None:
        return
    if not np.array_equal(np.asarray(gfp_frame_numbers), np.asarray(mch_frame_numbers)):
        raise ValueError(
            "GFP and mCherry stacks depict different frames "
            f"({_frame_span(np.asarray(gfp_frame_numbers))} vs "
            f"{_frame_span(np.asarray(mch_frame_numbers))}); align them with "
            "_align_channel_stacks before rendering"
        )


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------


MOVIES_MANIFEST_NAME = "_movies_manifest.json"

#: What a frame of these movies SHOWS, recorded with each movie. A movie whose
#: record still matches is reused as it stands, so bump this with any change to how
#: a frame is drawn: without it the change reaches an analysed experiment only
#: under ``--force``.
_OUTPUT_DEFINITION = "per-split-resume-v1"

#: Why a movie recorded under another definition is rendered again, once.
OTHER_DEFINITION_REASON = (
    "its record was written by another version of this stage; rendered again once"
)

#: The manifest's ``schema_version``: 2 since each item names its own split's
#: inputs and what it was drawn with.
_MANIFEST_SCHEMA = 2


class MovieRecord(NamedTuple):
    """What ONE movie is drawn from, to compare with what it was drawn from before.

    ``params`` holds the resolved values its frames show, never a file that holds
    every split's rows, and an ``output_definition``.
    """

    inputs: list[Path]
    params: dict[str, Any]


class MovieRecords:
    """One movie directory's ``_movies_manifest.json``, true at every moment of a run.

    The one resume decision of both movie stages and the one writer of the record
    ([INV-21]). A movie's entry leaves the file BEFORE the movie may be replaced
    (`begin`) and returns once the new one is on disk (`finish`), so a run killed or
    failed part-way vouches for nothing it did not finish and keeps what it did.
    The directory holds every position's movie: an entry this run never asks about
    stays as it was, while its file does (`close`).

    Args:
        movies_dir: The directory holding the movies and their record.
        stage: The stage name the record carries.
        schema_version: The record's ``schema_version``.
        keep: ``False`` for a run that writes no record (``--test``).
    """

    def __init__(
        self, movies_dir: Path, *, stage: str, schema_version: int, keep: bool = True
    ) -> None:
        self.movies_dir = movies_dir
        self._keep = keep
        self._header = {"schema_version": schema_version, "stage": stage}
        #: Each movie's entry from its inputs as `item_is_complete` found them, BEFORE
        #: they were loaded: one replaced while the movie rendered is not vouched for.
        self._asked: dict[str, dict[str, Any]] = {}
        #: Everything beside the items: what a stage says of the whole directory.
        self.extra: dict[str, Any] = dict(
            read_job_manifest(movies_dir, MOVIES_MANIFEST_NAME) or {}
        )
        for key in (*self._header, "movies"):
            self.extra.pop(key, None)
        items = self.extra.pop("items", None)
        self.items: dict[str, Any] = dict(items) if isinstance(items, Mapping) else {}

    def item_is_complete(
        self, name: str, record: MovieRecord, *, force: bool
    ) -> ResumeDecision:
        """May the movie ``name`` be reused? The question run, plan and verify ask."""
        self._asked[name] = {
            **item_fingerprint(inputs=record.inputs, params=record.params),
            "output_definition": record.params["output_definition"],
        }
        decision = item_is_complete(
            self.movies_dir, name, self.items,
            inputs=record.inputs, params=record.params, force=force,
        )
        item = self.items.get(name)
        if (
            not decision.complete and not force
            and isinstance(item, Mapping) and (self.movies_dir / name).is_file()
            and item.get("output_definition") != record.params["output_definition"]
        ):
            return ResumeDecision(False, OTHER_DEFINITION_REASON)
        return decision

    def contradictions(
        self, records: Mapping[str, MovieRecord]
    ) -> dict[str, str]:
        """``{movie: reason}`` for each recorded movie of ``records`` that a re-run
        would render again: the verifier's half of `item_is_complete`."""
        out: dict[str, str] = {}
        for name, record in records.items():
            if name not in self.items or not (self.movies_dir / name).is_file():
                continue
            decision = self.item_is_complete(name, record, force=False)
            if not decision.complete:
                out[name] = decision.reason
        return out

    def begin(self, *names: str) -> None:
        """This run sets out to replace ``names``: nothing vouches for them now."""
        for name in names:
            self.items.pop(name, None)
        # Written even with nothing to remove: a movie on disk that no record names
        # is an older run's, and only a record can say so to the verifier.
        self._save()

    def finish(self, name: str) -> None:
        """``name`` was rendered from what `item_is_complete` was asked about, and is on disk.

        Its entry also names the code that drew it (`code_stamp`), outside the
        comparison: a movie kept later keeps the entry it was drawn under, and
        `friendchip status` names one another version drew.
        """
        self.items[name] = {**self._asked[name], CODE_STAMP_KEY: code_stamp()}
        self._save()

    def drop(self, *names: str) -> list[str]:
        """Remove the entries of ``names`` this run had in scope and did not draw;
        returns the ones there were. Writes nothing when there are none."""
        dropped = [name for name in names if name in self.items]
        if dropped:
            self.begin(*dropped)
        return dropped

    def describe(self, extra: Mapping[str, Any]) -> None:
        """What the stage says of the whole directory, beside the items. Written
        only when it is not what the record already says."""
        said = json.loads(json.dumps(dict(extra)))
        if said != self.extra or not (self.movies_dir / MOVIES_MANIFEST_NAME).is_file():
            self.extra = said
            self._save()

    def close(self) -> None:
        """Drop the entries whose movie is gone, whoever rendered it."""
        self.drop(*(n for n in self.items if not (self.movies_dir / n).is_file()))

    def _save(self) -> None:
        if self._keep:
            save_json_atomic(
                self.movies_dir / MOVIES_MANIFEST_NAME,
                {
                    **self._header, **self.extra,
                    "movies": sorted(self.items), "items": self.items,
                },
            )


#: The renderer's two slots. Everything below `run()` — `by_split[token][slot]`,
#: the brightness windows, `cell_colour`'s colour lookup — is keyed on these two
#: strings. They are a DRAW ORDER (A over B); which channel fills which slot is
#: decided once (`renderer_slots`) and each slot is coloured by its channel's
#: cell type (`slot_style`), never by the slot.
_SLOT_A, _SLOT_B = RENDERER_SLOTS


def _movie_positions(
    config: Mapping[str, Any], tracking_root: Path, *, test: bool = False
) -> list[str]:
    """The positions a run reads: every discovered one, the first alone under --test.

    One answer for `run()`, its job list and its verifier ([INV-11]): the verifier
    asked only the positions with a movie job, so a tree whose every split cut is
    unreadable (none left a job) was refused by the run and passed by verify.
    """
    positions = _discover_positions(
        tracking_root, _resolve_positions(config), config=config
    )
    return positions[:1] if test else positions


def _resolve_movie_jobs(
    config: Mapping[str, Any],
    *,
    test: bool = False,
    look: _MovieLook | None = None,
) -> tuple[Path | None, Path | None, list[tuple[str, str | None]], str]:
    """``(tracking_root, movies_dir, [(position, split_token), …], error)``.

    Every movie ``run()`` would consider, enumerated WITHOUT loading a lineage.
    That is possible because a movie's name and its output directory depend only
    on the position and the split token, and both come from `_drawn_lineages`, the
    enumeration ``run()`` renders from. Shared with :func:`preview_resume`
    ([INV-11]).

    The one thing this cannot see is an h5 that fails to LOAD: ``run()`` renders
    no movie for such a (position, split) after reading it, and no directory walk
    can predict that. It is rare and it makes the preview count a movie the run
    then does not make, so the preview says which way it can be wrong rather than
    implying it cannot.
    """
    src_str = source_directory(config)
    if not src_str:
        return None, None, [], "source_directory not set in config"
    source_dir = Path(src_str)
    tracking_root = source_dir / TRACKING_DIR_NAME
    if not tracking_root.is_dir():
        return None, None, [], f"Tracking directory not found: {tracking_root}"

    positions = _movie_positions(config, tracking_root, test=test)

    movies_dir = analysis_output_dir(
        _output_base(source_dir, test=test), WHOLE_CHAMBER, MOVIES_DIR_NAME
    )

    drawn = _drawn_lineages(
        config, tracking_root, positions, look or _movie_look(config, source_dir)
    )
    return tracking_root, movies_dir, list(drawn), ""


def _drawn_lineages(
    config: Mapping[str, Any],
    tracking_root: Path,
    positions: Sequence[str],
    look: _MovieLook,
    *,
    stale: set[str] | None = None,
    unfinished: bool = False,
) -> dict[tuple[str, str | None], list[SplitLineage]]:
    """``{(position, split token): [lineage outputs, one per channel drawn]}``, in
    the order a run renders them.

    A channel's lineage outputs of the declared splits (`_declared_midap_dirs`,
    which names the rest in ``stale``), for the channels that fill a renderer slot.
    One enumeration for the run, its preview and its verifier, the table check
    (`_cell_props_refusal`) included, so they cannot disagree about which files a
    movie is drawn from ([INV-11]). ``unfinished`` also lists a split cut with no
    window (unfinished or out of date), for the table check to name.
    """
    split_ranges = _resolve_split_ranges(config)
    declared = [name for name, _lo, _hi in split_ranges or []]
    found: dict[tuple[str, str | None], list[SplitLineage]] = {}
    for pos in positions:
        pos_tracking = tracking_root / pos
        if not pos_tracking.is_dir():
            continue
        by_token: dict[str | None, list[SplitLineage]] = {}
        for channel in look.channels or tracking_channel_names(pos_tracking):
            lineages = _declared_midap_dirs(
                channel_lineages(
                    pos_tracking, channel, cuts=True, unfinished=unfinished,
                    declared=declared,
                ),
                split_ranges, set() if stale is None else stale,
            )
            if channel.lower() not in look.slot_of:
                continue
            for lin in lineages:
                token = _split_token_for_midap(lin, split_ranges)
                by_token.setdefault(token, []).append(lin)
        for token in _ordered_split_tokens(by_token, split_ranges):
            found[pos, token] = by_token[token]
    return found


def _cell_props_refusal(
    config: Mapping[str, Any],
    tracking_root: Path,
    positions: Sequence[str],
    look: _MovieLook | None = None,
) -> str | None:
    """The refusal of a lineage table built without its cell properties, over the
    tables a run draws from; shared by `run`, its preview and its
    verifier.

    Such a table has no growth rate: the rate is fitted from each cell's area,
    which `growth_analysis` refuses to do without. A movie drawn beside it used to
    show every cell uncoloured, or coloured by the rates of an earlier run's table
    left beside the rebuilt one. The check reads the table lineage wrote. A split
    cut out of date is refused by name too.
    """
    drawn = _drawn_lineages(
        config, tracking_root, positions,
        look or _movie_look(config, tracking_root.parent), unfinished=True,
    )
    lineages = [lin for group in drawn.values() for lin in group]
    return skipped_cell_props_refusal(
        lin.lineage_dir for lin in lineages
    ) or stale_cut_refusal(config, lineages)


def preview_resume(
    config: Mapping[str, Any], *, test: bool = False
) -> ResumePreview:
    """How many positions x splits a re-run would KEEP, and how many it re-renders.

    Read by ``friendchip plan``. The jobs, each movie's record
    and the verdict on it are the render loop's own (`_drawn_lineages`,
    `_movie_records`, `MovieRecords.item_is_complete`). A position's split is kept
    only when each of its movies is, the unfiltered one included.

    ``skip_movies`` is reported as a note: with movies switched off this stage
    renders none, and "0 to skip" would read as "nothing already done".

    Args:
        config: The experiment config (the loaded `friendchip_config.json`); the
            `growth_movies` section and `paths.source_directory` are read.
        test: Preview the test-mode run, which never resumes: the answer is a note that
            every movie re-renders into
            `Growth_rates_analysis/Verifications/whole_chamber/movies/`, not a count.
    """
    try:
        skip = _skip_movies(config)
    except ValueError as exc:
        return ResumePreview("growth_movies", note=f"growth_movies would refuse to run: {exc}")
    if skip:
        return ResumePreview(
            "growth_movies", note="growth_movies.skip_movies is set — no movies render"
        )
    src_str = source_directory(config)
    look = _movie_look(config, Path(src_str)) if src_str else None
    if look is not None and (Path(src_str) / TRACKING_DIR_NAME).is_dir():
        # What run() would refuse is no count of movies to render, as its verifier
        # says it and over the same positions.
        tracking_root = Path(src_str) / TRACKING_DIR_NAME
        refusal = _cell_props_refusal(
            config, tracking_root, _movie_positions(config, tracking_root, test=test), look
        )
        if refusal:
            return ResumePreview("growth_movies", note=refusal)
    if test:
        # `run()` never resumes under --test (`no_resume`), so a count read against
        # the Verifications/ manifests would promise skips the run never makes; said
        # the way growth_radius_movies says it.
        return ResumePreview(
            "growth_movies",
            note="--test recomputes by construction: every movie re-renders into "
            f"{VERIFICATIONS_DIR_NAME}/",
        )

    tracking_root, movies_dir, jobs, error = _resolve_movie_jobs(config, look=look)
    if error:
        return ResumePreview("growth_movies", note=error)
    if not jobs or tracking_root is None or movies_dir is None or look is None:
        return ResumePreview("growth_movies", note="no lineage output to render from")

    force = force_recompute(config)
    records_by_dir: dict[Path, MovieRecords] = {}
    skip = redo = 0
    reasons: list[str] = []
    positions = list(dict.fromkeys(pos for pos, _token in jobs))
    for (pos, token), lineages in _drawn_lineages(
        config, tracking_root, positions, look
    ).items():
        records = _records_of(records_by_dir, split_output_dir(movies_dir, token))
        wanted = _movie_records(look, pos, token, lineages)
        decisions = {
            name: records.item_is_complete(name, record, force=force)
            for name, record in wanted.items()
        }
        due = next((d for d in decisions.values() if not d.complete), None)
        if due is None:
            skip += 1
            continue
        redo += 1
        if len(reasons) < _PREVIEW_REASON_SAMPLE:
            label = f"{pos} ({token})" if token else pos
            reasons.append(f"{label}: {due.reason}")

    return ResumePreview(
        "growth_movies", skip=skip, redo=redo, reasons=tuple(reasons)
    )


def _drop_movie_records(
    by_dir: dict[Path, MovieRecords],
    movies_dir: Path,
    pos: str,
    tokens: Iterable[str | None],
) -> list[str]:
    """Drop the records of an in-scope position's movies this run did not reach.

    A position this run had in scope but did not render in a split (its tracking
    directory gone, no lineage output) keeps no claim on the movie it rendered
    there before, so verify names the old MP4 stale instead of certifying it. A directory whose record names neither movie is not written.

    Args:
        by_dir: The run's records (`_records_of`).
        movies_dir: The whole-chamber movies directory (the split directories'
            parent).
        pos: The position name, as the movie filenames spell it.
        tokens: The split tokens to sweep (`None` for the unsplit directory).

    Returns:
        The dropped movie filenames.
    """
    return [
        name
        for token in dict.fromkeys(tokens)
        for name in _records_of(by_dir, split_output_dir(movies_dir, token)).drop(
            _movie_name(pos, "growth_movie", token),
            _movie_name(pos, "unfiltered", token),
        )
    ]


def _records_of(
    by_dir: dict[Path, MovieRecords], movies_dir: Path, *, keep: bool = True
) -> MovieRecords:
    """``movies_dir``'s record, read once per run."""
    if movies_dir not in by_dir:
        by_dir[movies_dir] = MovieRecords(
            movies_dir, stage="growth_movies", schema_version=_MANIFEST_SCHEMA, keep=keep
        )
    return by_dir[movies_dir]


def _movie_resume_inputs(
    lineages: Iterable[SplitLineage], *, rates: bool = True
) -> list[Path]:
    """The files one split's movie is drawn from — identity only.

    `fingerprint_inputs` stats these; it does not open them. ``lineages`` are the
    split's own lineage outputs, one per channel drawn (`_drawn_lineages`), never
    the position's: with every split's files here, a change to one split rendered
    the others again.

    ``rates`` adds the table each channel is coloured by
    (``SplitLineage.updated_or_raw``: the raw one when there is no current fit, so
    a fit that comes or goes changes the answer). The unfiltered movie draws no
    rate and reads none.

    ``load_frame_index`` falls back to ``lineage_manifest.json`` when the h5
    carries no ``frames`` dataset, so that file is an input too. On a
    split cut out of a whole-movie stack the h5 is the movie's, shared by every
    split; the window that picks the split's planes is in the params.
    """
    out: list[Path] = []
    for lin in lineages:
        if rates:
            out.append(lin.updated_or_raw())
        out += frame_index_inputs(lin.tracks_h5)
    return out


@dataclass(frozen=True)
class _MovieLook:
    """What the config and the sample sheet say a run's movies look like.

    Resolved once for the run, its preview and its verifier ([INV-11]).
    """

    #: ``growth_movies.channels``; empty is every channel tracked.
    channels: tuple[str, ...]
    #: Channel (lower case) -> renderer slot, and slot -> channel.
    slot_of: dict[str, str]
    slot_channels: dict[str, str]
    expt_config: str | None
    #: Each position's own colours (its sheet row), so a plate whose positions swap
    #: fluorophores draws every position by its cells. Empty when the config
    #: declares a preset, which colours every position (`resolve_expt_config`).
    position_styles: dict[int, Any]
    smoothing_window: int
    smoothing_method: str
    smoothing_min_obs: int
    brightness_scale: dict[str, Any]
    unfiltered: bool

    def style(self, pos: str) -> Any:
        """Slot A/B coloured by the cells of the channels in them, at ``pos``."""
        number = _parse_position_index(pos) or -1
        return slot_style(
            self.position_styles.get(number) or self.expt_config, self.slot_channels
        )


def _movie_look(config: Mapping[str, Any], source_dir: Path) -> _MovieLook:
    mv_cfg = _section(config, "growth_movies")
    expt_config = resolve_expt_config(config, source_dir, "growth_movies")
    # Which channel fills which renderer slot — decided once, from the config,
    # never from the spelling of a directory name.
    slot_of = renderer_slots(config, expt_config)
    return _MovieLook(
        channels=tuple(mv_cfg.get("channels") or _DEFAULTS["channels"]),
        slot_of=slot_of,
        slot_channels={
            slot_of[ch.lower()]: ch
            for ch in growth_channels(config) if ch.lower() in slot_of
        },
        expt_config=expt_config,
        position_styles={
            pos: with_figure_colours(style, expt_config)
            for pos, style in position_styles(source_dir, dict(config)).items()
        } if getattr(expt_config, "table", None) else {},
        smoothing_window=max(1, int(
            mv_cfg.get("movie_smoothing_window", _DEFAULTS["movie_smoothing_window"])
        )),
        smoothing_method=config_choice(config, "growth_movies.movie_smoothing_method"),
        smoothing_min_obs=max(1, int(
            mv_cfg.get("movie_smoothing_min_obs", _DEFAULTS["movie_smoothing_min_obs"])
        )),
        brightness_scale=_brightness_scale_setting(config),
        unfiltered=_unfiltered_enabled(config),
    )


def shown_slots(
    style: Any, slots: Mapping[str, SplitLineage]
) -> dict[str, dict[str, Any]]:
    """``{slot: the channel drawn in it, its colour, the frames it is cut to}``.

    The resolved half of a movie's record that no input file carries: which
    channel is drawn over which, the colour its cells take at this position (the
    sheet's, so a changed cell type renders again), and the window that picks a
    split's planes out of a whole-movie stack (``None`` on a stack of its own).

    Args:
        style: The position's `slot_style`.
        slots: Renderer slot -> the lineage outputs drawn in it.
    """
    return {
        slot: {
            "channel": str(lin.channel),
            "colour": [round(c, 6) for c in _slot_base_colour(slot, style)],
            "window": list(lin.window) if lin.window is not None else None,
        }
        for slot, lin in sorted(slots.items())
    }


def _movie_records(
    look: _MovieLook, pos: str, token: str | None, lineages: Sequence[SplitLineage]
) -> dict[str, MovieRecord]:
    """``{movie name: what it would be drawn from now}`` for one position's split.

    The growth movie, and the unfiltered one when it is on. The growth movie's
    smoothing and brightness scale recolour every cell and leave the filename as it
    is, so they are in its record; the unfiltered movie shows neither, nor a rate.
    """
    shown = {
        "output_definition": _OUTPUT_DEFINITION,
        "slots": shown_slots(
            look.style(pos),
            {look.slot_of[str(lin.channel).lower()]: lin for lin in lineages},
        ),
    }
    out = {
        _movie_name(pos, "growth_movie", token): MovieRecord(
            _movie_resume_inputs(lineages),
            {
                **shown,
                "movie_smoothing_window": look.smoothing_window,
                "movie_smoothing_method": look.smoothing_method,
                "movie_smoothing_min_obs": look.smoothing_min_obs,
                "brightness_scale": look.brightness_scale,
            },
        )
    }
    if look.unfiltered:
        out[_movie_name(pos, "unfiltered", token)] = MovieRecord(
            _movie_resume_inputs(lineages, rates=False), shown
        )
    return out


def _brightness_scale_setting(config: Mapping[str, Any] | None) -> dict[str, Any]:
    """The normalised ``growth_movies.brightness_scale`` value, for resume params.

    In ``absolute`` mode ``range`` is the window the movie is drawn with
    (`_absolute_window`), so a config still holding the default percentile pair
    and one naming ``ABSOLUTE_DEFAULT_WINDOW`` record the same movie.
    """
    raw = _brightness_scale_raw(config)
    rng = raw.get("range")
    cl = raw.get("clamp")
    mode = config_choice(config, "growth_movies.brightness_scale.mode")
    if mode == "absolute":
        rng = _absolute_window(rng)
    return {
        "mode": mode,
        "range": [float(v) for v in rng] if isinstance(rng, list | tuple) and len(rng) == 2 else None,
        "clamp": [float(v) for v in cl] if isinstance(cl, list | tuple) and len(cl) == 2 else None,
    }


def run(
    config: Mapping[str, Any],
    *,
    test: bool = False,
    progress_callback: ProgressCallback | None = None,
) -> StageResult:
    """Create per-position growth-rate movies.

    Reads MIDAP HDF5 files + updated CSVs from Tracking/PosNN/<Channel>/lineage/.
    Writes movies to Growth_rates_analysis/whole_chamber/movies/. The summary
    figures that used to be drawn here are growth_analysis's.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`).
        test: Test mode (`--test`): only the first position (the first in
            `positions.selected` as written, else the first `PosNN` directory), each
            split's stacks cut to their first `_TEST_FRAMES` (10) frames, each movie
            drawn and encoded from those frames into
            `Growth_rates_analysis/Verifications/whole_chamber/movies/` after the earlier
            test movies there are cleared; no resume record is read or written.
        progress_callback: Called with each progress message (one string) on the driver;
            `None` sends them to the log at INFO instead.
    """
    src_str = source_directory(config)
    if not src_str:
        return StageResult("growth_movies", 1, "source_directory not set in config")
    source_dir = Path(src_str)

    try:
        skip = _skip_movies(config)
    except ValueError as exc:
        return StageResult("growth_movies", 1, str(exc))
    if skip:
        # Movies are all this stage draws (the summary figures moved to
        # growth_analysis): switched off, there is nothing to do.
        msg = "growth_movies.skip_movies is set — no movies rendered."
        _emit(progress_callback, msg)
        return StageResult("growth_movies", 0, msg, {"skipped": True})
    window_note = absolute_window_note(config)
    if window_note:
        logger.warning(window_note)
    look = _movie_look(config, source_dir)

    # Split frame ranges come from the config metadata — they are what maps each
    # split's local frame numbering back onto one global timeline.
    split_ranges = _resolve_split_ranges(config)

    tracking_root = source_dir / TRACKING_DIR_NAME
    if not tracking_root.is_dir():
        return StageResult(
            "growth_movies",
            1,
            f"Tracking directory not found: {tracking_root}. Run tracking + lineage first.",
        )

    positions = _movie_positions(config, tracking_root, test=test)
    # A lineage table built without its cell properties has no growth rate to
    # colour a cell by: refused by name, before anything is written.
    refusal = _cell_props_refusal(config, tracking_root, positions, look)
    if refusal:
        return StageResult("growth_movies", 1, refusal)

    # Movies are whole chamber only.
    out_base = _output_base(source_dir, test=test)
    movies_dir = analysis_output_dir(out_base, WHOLE_CHAMBER, MOVIES_DIR_NAME)
    movies_dir.mkdir(parents=True, exist_ok=True)

    _emit(progress_callback, f"Growth movies: {len(positions)} position(s)")

    movies_written: list[str] = []
    failures: list[str] = []
    # Failures are per movie (a position has several); n_ok counts positions.
    failed_positions: set[str] = set()
    # Test mode renders and encodes the first `_TEST_FRAMES` frames of each movie
    # into Verifications/, so its outputs must never answer a real run's
    # question, nor be recorded as if they could.
    no_resume = bool(test or force_recompute(config))
    # What a test run encoded: kept apart from `movies_written`, the real tree's
    # bookkeeping, as growth_radius_movies does.
    test_rendered: list[str] = []
    if test:
        # Verifications/ holds no record, so its verifier reads what is on disk:
        # clear the earlier test movies first, or one could vouch for this run.
        for token in [None] + [n for n, _lo, _hi in split_ranges]:
            _clear_stale_outputs(
                split_output_dir(movies_dir, token), _TEST_MOVIE_GLOBS
            )
    # One record per movies directory, kept true while the run renders.
    records_by_dir: dict[Path, MovieRecords] = {}
    resumed: list[str] = []
    # Per item, never `total - failures`: a position counts as processed
    # only once one of its growth movies was rendered or reused. A split this run
    # passed over without a movie is named, with why, and its old record dropped.
    positions_with_movie: set[str] = set()
    movie_skips: list[str] = []
    skip_reason_by_pos: dict[str, list[str]] = {}
    records_dropped: list[str] = []
    configured_tokens: list[str | None] = [None] + [n for n, _lo, _hi in split_ranges]

    # Stage-level dashboard: this runner fans out per FRAME inside a movie, so the
    # one run_jobs_parallel builds restarts per movie; drive our own over positions.
    # Stale clear scoped to THIS runner's filenames: growth_radius_movies writes into
    # a different tree, and a directory-wide clear deletes another stage's output.
    # And scoped to THIS run's positions: a `--positions Pos01`
    # migration must not delete Pos02's full-span movie before Pos02 has its
    # per-split replacement. Out of scope means leave alone, as for the
    # interface movies, whose position-scoped run once deleted every other
    # position's movies. The movies used to live in
    # `Growth_rates_analysis/movies/` before the scopes: this
    # run's positions' copies there are superseded by the
    # `whole_chamber/movies/` ones, flat (pre-split) and per split alike.
    legacy_movies = out_base / MOVIES_DIR_NAME
    if legacy_movies.is_dir():
        legacy_tokens: list[str | None] = [None] + [n for n, _lo, _hi in split_ranges]
        for pos in positions:
            for token in legacy_tokens:
                d = split_output_dir(legacy_movies, token)
                for stale in (
                    d / f"{pos}_growth_movie{split_file_suffix(token)}.mp4",
                    d / f"{pos}_unfiltered{split_file_suffix(token)}.mp4",
                ):
                    if not stale.is_file():
                        continue
                    with contextlib.suppress(OSError):
                        stale.unlink()
                        logger.info("Removed pre-scope movie %s", stale.name)

    # Tracking folders of undeclared splits, named once at the end.
    stale_folders: set[str] = set()
    _dash = make_dashboard(
        positions, title=f"growth_movies · {len(positions)} position(s)"
    )
    _dash_paths = _dash.progress_paths() if _dash is not None else {}
    with _dash if _dash is not None else contextlib.nullcontext():
        for pos in positions:
            # Derive this position's dashboard status from what it actually
            # produced, not from reaching the end of the loop: a position whose
            # movie raised is appended to `failures` below and must show ✗, or the
            # dashboard becomes a status record that outlived its subject.
            _failures_before = len(failures)
            # Discover channels to process for this position
            pos_tracking = tracking_root / pos
            if not pos_tracking.is_dir():
                # Configured but absent on disk. Mark it rather than `continue`
                # past it, or the row sits at "pending" for the whole stage and a
                # dropped position reads as one still in flight.
                logger.warning("%s: no tracking directory — skipped", pos)
                movie_skips.append(f"{pos}: no tracking directory")
                skip_reason_by_pos.setdefault(pos, []).append("no tracking directory")
                if not test:
                    records_dropped.extend(_drop_movie_records(
                        records_by_dir, movies_dir, pos, configured_tokens,
                    ))
                if _dash is not None:
                    _dash.on_error(pos)
                continue
            # The splits are NOT stitched: a growth rate spanning a medium switch has
            # no single exponential to measure, so a full-span growth movie would
            # colour cells by a quantity not defined over its own span.
            lineages_by_split = {
                token: lineages
                for (_pos, token), lineages in _drawn_lineages(
                    config, tracking_root, [pos], look, stale=stale_folders
                ).items()
            }
            if not lineages_by_split:
                found_lineage = any(
                    _declared_midap_dirs(
                        channel_lineages(pos_tracking, channel, cuts=True),
                        split_ranges, set(),
                    )
                    for channel in look.channels or tracking_channel_names(pos_tracking)
                )
                why = (
                    "no lineage channel fills a renderer slot" if found_lineage
                    else "no lineage output"
                )
                logger.warning("%s: %s — no movie", pos, why)
                movie_skips.append(f"{pos}: {why}")
                skip_reason_by_pos.setdefault(pos, []).append(why)

            # The splits whose record this run settled: reused, rendered or refused.
            settled: set[str | None] = set()
            for token, lineages in lineages_by_split.items():
                split_note = f"{pos} ({token})" if token else pos
                # `<analysis>/<split>/<name>_<split>.ext` — the one split layout
                # (io/splits.py). An unsplit experiment gets neither, so its tree
                # is unchanged.
                split_movies_dir = split_output_dir(movies_dir, token)
                records = _records_of(records_by_dir, split_movies_dir, keep=not test)
                # Decided before anything is loaded, and per movie: one record per
                # output is what lets a half-finished run resume the half it finished.
                wanted = _movie_records(look, pos, token, lineages)
                movie_name = _movie_name(pos, "growth_movie", token)
                unfiltered_name = _movie_name(pos, "unfiltered", token)
                due: set[str] = set()
                for name, record in wanted.items():
                    note = (
                        split_note if name == movie_name
                        else f"{split_note} (unfiltered)"
                    )
                    decision = records.item_is_complete(name, record, force=no_resume)
                    log_resume_decision(note, decision)
                    if not decision.complete:
                        due.add(name)
                        continue
                    movies_written.append(str(split_movies_dir / name))
                    resumed.append(note)
                    if name == movie_name:
                        positions_with_movie.add(pos)
                if not due:
                    settled.add(token)
                    continue

                # role -> that channel's stack WITH its frame numbers: the pairing
                # below is by absolute frame, never by list position.
                roles: dict[str, ChannelStack] = {}
                # Channels with a lineage output whose stack does not load.
                unloaded: list[str] = []
                for lin in lineages:
                    _t_load = time.monotonic()
                    loaded = _load_stitched_lineage([lin], split_ranges)
                    labels, sw, _frame_map = loaded
                    frames, _omitted = _stitched_identity(loaded)
                    logger.info(
                        "[timing] %s/%s (%s): load=%.1fs (h5 %s)",
                        pos, lin.channel, token or "root", time.monotonic() - _t_load,
                        f"{labels.shape}" if labels is not None else "none",
                    )
                    if labels is None:
                        unloaded.append(
                            f"{lin.channel}'s label stack could not be loaded "
                            f"({lin.tracks_h5.relative_to(tracking_root)})"
                        )
                        continue
                    # Whole stack here: under --test the movie is cut to its first
                    # frames only AFTER the channels are paired, or the two cuts
                    # could land on different acquisitions.
                    roles[look.slot_of[str(lin.channel).lower()]] = ChannelStack(
                        labels, sw, frames, _stitched_split_starts(loaded),
                        _stitched_segment_breaks(loaded),
                    )
                # One timeline for both channels before anything pairs them by
                # index — see `_align_channel_stacks` for the policy.
                # A channel that has a lineage output and lost its stack is refused
                # too: the other strain alone is not this split's movie, and only a
                # channel with no output at all is a monoculture. So
                # are both channels' stacks lost: a split here has at least one
                # lineage output, so `roles` empty means every stack failed, and
                # that is the same refusal, never a skip. A split
                # with no lineage output never reaches this loop.
                alignment = (
                    ChannelAlignment({}, {}, {}, "; ".join(unloaded)) if unloaded
                    else _align_channel_stacks(roles)
                )
                gfp_st = alignment.stacks.get(_SLOT_A)
                mch_st = alignment.stacks.get(_SLOT_B)
                if alignment.refused is not None:
                    # A requested movie that cannot be made is a named failure,
                    # not a silent skip (the renderer used to just return).
                    msg = (
                        f"{split_note}: growth movie not rendered — "
                        f"{alignment.refused}"
                    )
                    logger.error(msg)
                    failures.append(msg)
                    # In scope and lost, like a failed render: nothing
                    # vouches for the movies this run set out to replace, so verify
                    # cannot certify the superseded MP4s. The unfiltered twin goes
                    # even with unfiltered movies off: its old record describes
                    # inputs this split no longer has. No directory means no record.
                    settled.add(token)
                    if split_movies_dir.is_dir():
                        records.begin(movie_name, unfiltered_name)
                else:
                    _log_alignment(split_note, alignment)
                    if test:
                        gfp_st = gfp_st.head(_TEST_FRAMES) if gfp_st else None
                        mch_st = mch_st.head(_TEST_FRAMES) if mch_st else None

                # A monoculture is rendered too. The renderer takes two label stacks,
                # so the absent channel is supplied as an all-zero stack with no growth
                # values — every pixel is background, nothing of it is drawn, and the
                # present channel's cells are coloured exactly as in a co-culture.
                # Requiring BOTH stacks meant a single-fluorescence-channel experiment
                # produced no Growth_rates_analysis/movies/ at all, even though
                # growth_analysis and growth_time_analysis were made monoculture-safe.
                if (gfp_st is None) != (mch_st is None):
                    present = gfp_st if gfp_st is not None else mch_st
                    assert present is not None
                    # Same frames as the present channel: the blank IS on its timeline.
                    blank = ChannelStack(
                        np.zeros_like(present.labels), {}, present.frames
                    )
                    if gfp_st is None:
                        gfp_st = blank
                    else:
                        mch_st = blank
                    logger.info(
                        "%s: monoculture — rendering the growth movie from the one "
                        "fluorescence channel present", split_note,
                    )

                if gfp_st is not None and mch_st is not None:
                    gfp_labels, mch_labels = gfp_st.labels, mch_st.labels
                    slot_colours = look.style(pos)
                    settled.add(token)
                    split_movies_dir.mkdir(parents=True, exist_ok=True)
                    for name in (n for n in wanted if n in due):
                        is_growth = name == movie_name
                        movie_path = str(split_movies_dir / name)
                        _emit(
                            progress_callback,
                            f"{split_note}: rendering "
                            f"{'growth-rate' if is_growth else 'unfiltered'} movie",
                        )
                        # A render that raises leaves no entry and is redone next run.
                        records.begin(name)
                        try:
                            # Bind this position's counter so the movie's per-frame
                            # on_result grows THIS row's k/N bar (main thread, so the
                            # thread-local binding reaches it).
                            with job_progress(_dash_paths.get(pos)):
                                if is_growth:
                                    # Rates are smoothed over time before they colour.
                                    rates_a, rates_b = (
                                        smooth_channel_rates(
                                            stack, look.smoothing_window,
                                            look.smoothing_method,
                                            look.smoothing_min_obs,
                                        )
                                        for stack in (gfp_st, mch_st)
                                    )
                                    render_growth_movie(
                                        gfp_labels, mch_labels, movie_path,
                                        slot_colours,
                                        rates_a=rates_a,
                                        rates_b=rates_b,
                                        config=config,
                                        frames_a=gfp_st.frames,
                                        frames_b=mch_st.frames,
                                    )
                                else:
                                    # Fixed colours, all cells, no growth rate.
                                    render_unfiltered_movie(
                                        gfp_labels, mch_labels, movie_path,
                                        slot_colours,
                                        config=config,
                                        frames_a=gfp_st.frames,
                                        frames_b=mch_st.frames,
                                    )
                        except Exception as exc:
                            msg = (
                                f"{split_note}: {'' if is_growth else 'unfiltered '}"
                                f"movie failed: {exc}"
                            )
                            logger.error(msg, exc_info=True)
                            failures.append(msg)
                            continue
                        if test:
                            # From disk: a renderer refusing mismatched stacks
                            # returns without raising, and a count of calls would
                            # outrun the movies (the earlier ones were cleared).
                            if not Path(movie_path).is_file():
                                continue
                            test_rendered.append(movie_path)
                        else:
                            movies_written.append(movie_path)
                            records.finish(name)
                        if is_growth:
                            positions_with_movie.add(pos)
                        logger.info("Finished movie for %s", split_note)

                elif alignment.refused is None:
                    logger.warning(
                        "%s: skipping movie (missing GFP or mCherry labels)", split_note
                    )
                    movie_skips.append(f"{split_note}: no label stack in either slot")
                    skip_reason_by_pos.setdefault(pos, []).append(
                        f"{token}: no label stack in either slot" if token
                        else "no label stack in either slot"
                    )
            # Every split this position did not render in drops its old record (a
            # skip is lost); rendered, reused and refused ones are settled.
            if not test:
                records_dropped.extend(_drop_movie_records(
                    records_by_dir, movies_dir, pos,
                    [
                        t for t in (*configured_tokens, *lineages_by_split)
                        if t not in settled
                    ],
                ))
            if len(failures) > _failures_before:
                failed_positions.add(pos)
            if _dash is not None:
                if pos in failed_positions or pos not in positions_with_movie:
                    _dash.on_error(pos)
                else:
                    _dash.on_result(pos)

            gc.collect()

    for records in records_by_dir.values():
        records.close()

    verification = verify_growth_movies_outputs(config, test=test)
    n_ok = len(positions_with_movie - failed_positions)
    # Asked for, not failed, and no movie under any split: a silent skip used to
    # count as processed while its old movie stayed certified.
    positions_without_movie = [
        p for p in positions
        if p not in positions_with_movie and p not in failed_positions
    ]
    without_note = ""
    if positions_without_movie:
        without_note = (
            f" No movie for {len(positions_without_movie)} position(s): "
            + "; ".join(
                f"{p} ({', '.join(skip_reason_by_pos.get(p) or ['nothing to render'])})"
                for p in positions_without_movie
            )
            + "."
        )
        logger.warning("Positions without a growth movie:%s", without_note)
    if failures:
        msg = (
            f"Growth movies finished with {len(failures)} failure(s) in "
            f"{len(failed_positions)} position(s): " + "; ".join(failures)
        )
        rc = 1
    elif test:
        msg = (
            f"Test mode: rendered {len(test_rendered)} movie(s) of the first "
            f"{_TEST_FRAMES} frames under {movies_dir}/ - the real tree is untouched"
        )
        rc = 0
    else:
        msg = f"Growth movies complete: {n_ok} position(s) processed."
        rc = 0
    msg += without_note

    stale_note = stale_split_note(sorted(stale_folders), verb="Not rendered")
    if stale_note:
        logger.warning(stale_note.strip())
        msg += stale_note
    if resumed:
        _emit(
            progress_callback,
            f"Reused {len(resumed)} up-to-date movie(s); "
            f"rendered {len(movies_written) - len(resumed)}",
        )
    _emit(progress_callback, msg)
    return StageResult(
        "growth_movies",
        rc,
        msg,
        {
            "movies_resumed": len(resumed),
            "positions_processed": n_ok,
            # Named, with why: in scope, not failed, no movie at all.
            "positions_without_movie": positions_without_movie,
            # Every (position, split) passed over without a movie, and the old
            # records that dropped with it (their MP4s stay; verify names them).
            "movie_skips": movie_skips,
            "movie_records_dropped": sorted(records_dropped),
            # Tracking folders of splits the config no longer declares.
            "stale_split_folders": sorted(stale_folders),
            **({"test_movies_rendered": len(test_rendered)} if test else {}),
            "movies_written": movies_written,
            "failures": failures,
            "movies_dir": str(movies_dir),
            "verification": verification,
            "notify_paths": [["Movies", str(movies_dir)]],
        },
    )


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------


def verify_growth_movies_outputs(
    config: Mapping[str, Any],
    *,
    test: bool = False,
) -> dict[str, Any]:
    """Check that output directories exist and contain expected files.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`).
        test: Check the output root a `test=True` run writes
            (`Growth_rates_analysis/Verifications/whole_chamber/movies/`) instead of the
            real one; the scope is `run()`'s own ([INV-11]).
    """
    src_str = source_directory(config)
    if not src_str:
        return {"ok": False, "error": "source_directory not set"}
    source_dir = Path(src_str)
    try:
        skip = _skip_movies(config)
    except ValueError as exc:  # run() refuses it too
        return {"ok": False, "error": str(exc), "found": [], "missing": []}
    if skip:
        # [INV-11] run() renders nothing then, so nothing is owed.
        return {"ok": True, "found": [], "missing": [], "skipped": True}
    # What run() would refuse is not verified on an earlier run's movies, and
    # it is asked over every position run() reads, not only the
    # ones left with a movie job: a tree with no readable cut leaves none of
    # those.
    tracking_root = source_dir / TRACKING_DIR_NAME
    look = _movie_look(config, source_dir)
    if tracking_root.is_dir():
        refusal = _cell_props_refusal(
            config, tracking_root,
            _movie_positions(config, tracking_root, test=test), look,
        )
        if refusal:
            return {"ok": False, "error": refusal, "found": [], "missing": []}
    out_base = _output_base(source_dir, test=test)
    # The whole chamber's (a pre-scope root `movies/` is not read).
    movies_dir = find_analysis_dir(out_base, MOVIES_DIR_NAME)

    found: list[str] = []
    missing: list[str] = []
    stale: list[str] = []

    rel = str(movies_dir.relative_to(source_dir))
    if movies_dir.is_dir():
        found.append(rel)
    else:
        missing.append(rel)

    # Mirror the scope run() produces ([INV-11]): ONE output directory per split
    # (io/splits.py layout), flat only for an unsplit experiment. Re-deriving this from
    # anything but split_ranges is how a verifier drifts from its runner. (The
    # pre-2026-08-09 flat layout no longer counts as found: no in-corpus root holds it
    # after the 2026 corpus rerun, and a flat leftover satisfying a split
    # run's verifier is exactly the verify-tied-to-this-run hazard.)
    declared = [name for name, _lo, _hi in _resolve_split_ranges(config)]
    _root, _dir, jobs, _error = _resolve_movie_jobs(config, test=test, look=look)
    # A split growth_analysis.selected_splits leaves uncut on a whole-movie
    # tree has no job: run() renders none and names it, so it owes no movie
    # here, while a split with a job is owed one whatever the selection.
    job_tokens = {token for _pos, token in jobs}
    tokens: list[str | None] = [
        name for name in declared
        if name in job_tokens or not split_left_uncut(config, name)
    ] if declared else [None]

    def _report(base: Path, label: str, pattern: str, *, required: bool) -> None:
        prefix = str(base.parent.relative_to(source_dir))
        for token in tokens:
            d = split_output_dir(base, token)
            rel = f"{prefix}/{label}"
            if token:
                rel = f"{rel}/{token}"
            files = sorted(d.glob(pattern)) if d.is_dir() else []
            # A directory's own record names the movies THIS run produced or kept
            # current; a failed re-render drops its entry and leaves the older file
            # (published atomically) in place. Where a record exists, a file it does
            # not name is last run's, not an output; an absent record
            # (an older tree, a test-mode run) is not a contradiction.
            record = d / MOVIES_MANIFEST_NAME
            if files and record.is_file():
                recorded = set(load_manifest_items(record))
                for f in [f for f in files if f.name not in recorded]:
                    stale.append(f"{rel}/{f.name} (not in {MOVIES_MANIFEST_NAME})")
                files = [f for f in files if f.name in recorded]
            if files:
                found.append(f"{rel}/{pattern} ({len(files)} file(s))")
            elif required:
                missing.append(f"{rel}/{pattern}")

    _report(movies_dir, MOVIES_DIR_NAME, "*_growth_movie*.mp4", required=True)
    # A lost unfiltered movie fails the run (`render_unfiltered_movie` raises
    # MovieNotWritten); it is a verify gap too, read through the key run()
    # reads.
    _report(
        movies_dir, MOVIES_DIR_NAME, "*_unfiltered*.mp4",
        required=_unfiltered_enabled(config),
    )

    # A recorded movie drawn from other tables, colours or settings than today's is
    # not this experiment's movie: the run's own question, asked of what it recorded
    # ([INV-11], [INV-21]). A test run records nothing.
    stale_records: list[str] = []
    if jobs and not test:
        records_by_dir: dict[Path, MovieRecords] = {}
        for (pos, token), lineages in _drawn_lineages(
            config, tracking_root, list(dict.fromkeys(p for p, _t in jobs)), look
        ).items():
            records = _records_of(records_by_dir, split_output_dir(movies_dir, token))
            stale_records += [
                f"{name}: {reason}"
                for name, reason in records.contradictions(
                    _movie_records(look, pos, token, lineages)
                ).items()
            ]

    return {
        "ok": not missing and not stale_records,
        "found": found,
        "missing": missing,
        "stale": stale,
        "stale_records": stale_records,
    }
