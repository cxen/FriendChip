"""Movie of one tracked cell: log2(area) over time above the highlighted cell.

It scans the lineage tables and draws the eligible track with the highest growth score:
the median ``growth_rate_perHour``, else the median ``growth_rate_sliding_window``, else
the slope of log2(area). One score is used for the whole scan. With splits declared,
each split's own table is read. A channel that ``growth_analysis`` does not read has
none: its whole movie is scanned, and a track may cross a medium switch.

Writes ``Movies/single_track/<pos>_<channel>_track<id>_log_area_movie[_<split>].mp4``.

``--multi-track`` draws three figures and no movie. It picks three tracks
of one position, channel and split that share ``min_shared_frames`` frames, from the 20
longest of each growth tercile. Each triple is scored by how far apart its growth scores
are and by its tracks' length.

Builds on ideas of the Image Analysis Applet (A. Vaidyanathan), written for FriendChip
from a behaviour specification; see THIRD_PARTY_NOTICES.
"""

from __future__ import annotations

import logging
import re
import shutil
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

from friendchip.config.adapters import source_directory
from friendchip.config.store import DEFAULT_TIME_BETWEEN_IMAGES_MIN
from friendchip.image.channels import image_folder, is_phase_channel
from friendchip.io.discovery import is_real_data_file
from friendchip.io.names import parse_position_index
from friendchip.io.splits import (
    VERIFICATIONS_DIR_NAME,
    sanitize_split_label,
    split_file_suffix,
    undeclared_split_folder,
)
from friendchip.runners._helpers import (
    PLOT_DPI,
    TRACKING_DIR_NAME,
    ProgressCallback,
    SplitLineage,
    _apply_plot_style,
    _apply_shift_and_crop,
    _as_exported,
    _crop_roi_from_config,
    _discover_positions,
    _emit,
    _encode_frames_to_mp4,
    _first_listed_frame,
    _fit_title,
    _frame_number_from_name,
    _gpu_encode_setting,
    _load_image,
    _read_stab_shifts_cached,
    _resolve_positions,
    _resolve_split_ranges,
    _rotation_from_config,
    _save_figure_atomic,
    _shift_for_frame,
    _stab_rect_from_config,
    _tiff_root,
    channel_lineages,
    frame_interval_min,
    friendchip_tempdir,
    growth_channels,
    label_stack_ids,
    lineage_files,
    load_frame_index,
    restore_export_contrast,
    skipped_cell_props_refusal,
    source_position,
    stale_cut_refusal,
)
from friendchip.stages.base import StageResult

logger = logging.getLogger("friendchip.single_track_movie")

STAGE = "single_track_movie"
MOVIE_ROOT = "Movies"
OUTPUT_SUBDIR = "single_track"
CHANNEL_DEFAULT = "mCherry"
NOMINAL_INTERVAL_MIN = DEFAULT_TIME_BETWEEN_IMAGES_MIN
SCRATCH_KIND = "single_track_frames"

# The score ladder. The source is the first rung ANY candidate has a finite value
# for; it is chosen once for the whole scan, never per candidate. The strings are
# output text (frame title, the "Selected …" message, the threshold refusal), so
# the third one keeps its spelling although it names no column.
COLUMN_MEDIAN_SOURCES = ("growth_rate_perHour", "growth_rate_sliding_window")
SLOPE_SOURCE = "log2_area_slope_per_hour"
SCORE_LADDER = (*COLUMN_MEDIAN_SOURCES, SLOPE_SOURCE)

_REQUIRED_COLUMNS = ("frame", "trackID", "area")

# Frame styling. Movie frames are exempt from the shared figure trio, and these
# values are the movie's look — change them only in a measured pass.
_FIGSIZE_IN = (8, 10)
_FIG_DPI = 150
_HEIGHT_RATIOS = (1, 2.6)
_LINE_COLOUR = "#1f5fa8"
_MARKER_COLOUR = "#e03131"
_GRID_COLOUR = "#d0d0d0"
_FILL_ALPHA = 0.35
_FILL_RGB = np.array([1.0, 0.12, 0.04], dtype=np.float64)
_OUTLINE_RGB = np.array([1.0, 0.86, 0.0], dtype=np.float64)
_GREY_PERCENTILES = (1.0, 99.5)
# The gamma of the export's Phase stretch (`image.contrast.adjust_contrast`).
_PHASE_GAMMA = 0.6


@dataclass
class _ChosenTrack:
    position: str
    channel: str
    track: int
    n_frames: int
    score: float
    score_source: str
    table_path: Path
    stack_path: Path
    rows: pd.DataFrame
    # "" for the root (whole-run) dataset, else the split directory's name. Each
    # split is tracked independently, so a trackID only identifies a cell
    # together with this.
    split_token: str = ""
    # The id the LABEL STACK carries for this cell (`label_stack_ids`). The table's
    # `track` is the jump-gate segment's id, which differs from it for a renumbered
    # post-jump segment; None (a hand-built choice) reads as `track`.
    mask_label: int | None = None
    # Filled by `_write_track_movie`: how many of the rendered frames showed no mask.
    n_without_mask: int | None = None
    n_rendered: int | None = None

    @property
    def stack_label(self) -> int:
        """The mask value to look for in the label stack."""
        return self.track if self.mask_label is None else self.mask_label

    @property
    def label(self) -> str:
        return _dataset_label(self.position, self.split_token)


def _dataset_label(position: str, split_token: str) -> str:
    return f"{position}/{split_token}" if split_token else position


# ---------------------------------------------------------------------------
# Selection
# ---------------------------------------------------------------------------

_CHANNEL_SPELLINGS = {
    "gfp": "GFP",
    "mcherry": "mCherry",
    "mch": "mCherry",
    "phase": "Phase",
}


def _normalise_channel_name(channel: str) -> str:
    """The channel folder name for a user spelling; unknown names pass through."""
    stripped = channel.strip()
    return _CHANNEL_SPELLINGS.get(stripped.lower(), stripped)


def _position_number(name: str) -> int | None:
    """``"Pos016"`` / ``" 16 "`` → 16, ``"Pos04-02"`` → 10402; else None.

    Through the one parser, with the whole name held to a position's
    shape so ``"Pos16x"`` is no position.
    """
    text = name.strip()
    if not re.fullmatch(r"(?i)(pos)?\s*\d+(-\d+)?", text):
        return None
    return parse_position_index(text)


def _position_requested(position: str, requested: str | None) -> bool:
    """Whether ``position`` is the one asked for (blank request = every one)."""
    if requested is None or not requested.strip():
        return True
    wanted = requested.strip()
    if position.lower() == wanted.lower():
        return True
    have, want = _position_number(position), _position_number(wanted)
    return have is not None and want is not None and have == want


def _lineage_table_path(lineage_dir: Path | SplitLineage) -> Path | None:
    """The updated lineage table while it is current, else the raw one, else None."""
    table = lineage_files(lineage_dir).updated_or_raw()
    return table if table.exists() else None


def _offered_lineage_dirs(
    tracking_root: Path,
    channel: str,
    positions: list[str],
    requested_pos: str | None,
    requested_split: str | None = None,
    *,
    config: Mapping[str, Any] | None = None,
) -> Iterator[tuple[str, str, Path, Path]]:
    """Yield ``(position, split token, table, stack)`` for each complete dataset.

    Without a pinned split:

    * A root lineage folder is the only dataset of its position: its splits would offer
      the same cells twice.
    * A channel tracked over the whole movie offers each declared split's cut instead:
      its root runs across every medium switch.
    * A channel growth_analysis does not read (`growth_channels`) is never cut and keeps
      its root, logged once.
    * Otherwise every split is offered separately.

    A pinned split is compared as a token (``sanitize_split_label``) and looked for in
    the split folders only. One that matches nothing offers nothing.

    With ``config``, a cut that is not current raises ValueError before any dataset is
    offered, naming every position. Without it no split counts as declared:
    an unpinned scan offers the root, and a moved split is not caught. An incomplete
    dataset is skipped.
    """
    pinned = (requested_split or "").strip()
    pinned_token = sanitize_split_label(pinned)
    declared: list[str] = []
    never_cut = uncut_said = False
    if config is not None:
        declared = [name for name, _lo, _hi in _resolve_split_ranges(config)]
        never_cut = bool(declared) and channel not in growth_channels(config)
        # A pin that names no split at all ("--split !") matches nothing below.
        unread = pinned_token is None if pinned else never_cut
        refusal = (
            None
            if unread
            else _cut_refusal(
                config,
                tracking_root,
                channel,
                positions,
                requested_pos,
                declared,
                pinned_token,
            )
        )
        if refusal and never_cut:
            refusal = (
                f"no current cut of split {pinned} on channel {channel}: "
                "growth_analysis does not read that channel, so it never cuts it "
                "per split; leave --split out to use its whole movie"
            )
        if refusal:
            raise ValueError(refusal)
    for position in positions:
        if not _position_requested(position, requested_pos):
            continue
        # ``""`` for the root lineage dir, else the split folder's own name.
        # A split of a whole-movie tree is its cut; the cut of a
        # split no longer declared is read by no stage.
        found = [
            (lin, lin.split or "")
            for lin in channel_lineages(
                tracking_root / position,
                channel,
                cuts=bool(pinned) or (bool(declared) and not never_cut),
            )
            if pinned
            or not (lin.is_cut and undeclared_split_folder(lin.split, declared))
        ]
        if pinned:
            offered = [
                entry
                for entry in found
                if entry[1]
                and pinned_token is not None
                and sanitize_split_label(entry[1]) == pinned_token
            ]
        else:
            roots = [entry for entry in found if entry[1] == ""]
            offered = roots[:1] if roots else found
            if (
                never_cut
                and not uncut_said
                and any(lin.layout.whole_movie for lin, _token in offered)
            ):
                uncut_said = True
                logger.warning(
                    "%s is not cut per split (growth_analysis does not read that "
                    "channel): its whole movie is scanned, so a track may run across "
                    "a medium switch",
                    channel,
                )
        for lin, token in offered:
            table = _lineage_table_path(lin)
            stack = lin.tracks_h5
            missing: list[str] = []
            if table is None:
                missing.append(f"{lin.updated_csv.name}/{lin.raw_csv.name}")
            if not stack.exists():
                missing.append(stack.name)
            if table is None or missing:
                logger.warning(
                    "Skipping incomplete lineage dataset %s (missing %s)",
                    lin.lineage_dir,
                    ", ".join(missing),
                )
                continue
            yield position, token, table, stack


def _cut_refusal(
    config: Mapping[str, Any],
    tracking_root: Path,
    channel: str,
    positions: list[str],
    requested_pos: str | None,
    declared: list[str],
    pinned_token: str | None,
) -> str | None:
    """Why a split's cuts cannot be read, every position's named, or None.

    The splits' handles at each requested position, the pinned split's alone
    when ``pinned_token`` names one, listed with the cuts
    that have no window and the declared splits not cut yet (``unfinished``), so
    `stale_cut_refusal` can name a cut of an earlier window or an earlier movie
    table. A per-split tree has no cut, and passes: beside a fit of an
    earlier lineage run the table lineage wrote is read, with a warning
    (`_lineage_table_path`). It has no rate column, so its tracks are scored only
    when no table of the scan has one (`_pick_score_source`).
    """
    handles = [
        lin
        for position in positions
        if _position_requested(position, requested_pos)
        for lin in channel_lineages(
            tracking_root / position,
            channel,
            cuts=True,
            unfinished=True,
            declared=declared,
        )
        if pinned_token is None
        or (lin.split and sanitize_split_label(lin.split) == pinned_token)
    ]
    return stale_cut_refusal(config, handles, rates=False)


def _offered_datasets(
    tracking_root: Path,
    channel: str,
    positions: list[str],
    requested_pos: str | None,
    requested_split: str | None,
    *,
    config: Mapping[str, Any] | None = None,
) -> list[tuple[str, str, Path, Path]]:
    """``_offered_lineage_dirs``, listed once; ValueError naming the table when
    lineage built one of them with ``lineage.skip_cell_props`` on.

    Such a table has no area, which every track is scored and drawn by: each
    dataset used to be skipped as missing a column, and the run then said no track
    was found. The check reads the table lineage wrote, so an
    ``_updated`` table an earlier run left beside it, which this runner would
    otherwise read, does not hide it. ``config`` names the declared splits and
    reaches their stale-cut refusal (`_offered_lineage_dirs`).
    """
    offered = list(
        _offered_lineage_dirs(
            tracking_root,
            channel,
            positions,
            requested_pos,
            requested_split,
            config=config,
        )
    )
    refusal = skipped_cell_props_refusal(table for _p, _t, table, _s in offered)
    if refusal:
        raise ValueError(refusal)
    return offered


def _read_lineage_rows(table_path: Path) -> pd.DataFrame:
    """The lineage table, cleaned to rows with a frame, a track and a positive area."""
    table = pd.read_csv(table_path)
    absent = sorted(set(_REQUIRED_COLUMNS) - set(table.columns))
    if absent:
        raise ValueError(f"{table_path} missing required columns: {', '.join(absent)}")
    for column in _REQUIRED_COLUMNS:
        table[column] = pd.to_numeric(table[column], errors="coerce")
    table = table.dropna(subset=list(_REQUIRED_COLUMNS))
    area = table["area"].to_numpy(dtype=np.float64)
    table = table.loc[np.isfinite(area) & (area > 0)].copy()
    table["frame"] = table["frame"].astype(int)
    table["trackID"] = table["trackID"].astype(int)
    # The stack carries the ORIGINAL id of a jump-renumbered segment; the table's
    # trackID is the segment's, as for the other readers of the label
    # stack.
    table["label_id"] = pd.to_numeric(label_stack_ids(table), errors="coerce")
    table["label_id"] = table["label_id"].fillna(table["trackID"]).astype(int)
    return table


def _median_of_finite(rows: pd.DataFrame, column: str) -> float:
    """Median of the column's finite values; NaN when absent or none finite."""
    if column not in rows.columns:
        return float("nan")
    values = pd.to_numeric(rows[column], errors="coerce").to_numpy(dtype=np.float64)
    values = values[np.isfinite(values)]
    if values.size == 0:
        return float("nan")
    return float(np.median(values))


def _fitted_log2_slope_h(rows: pd.DataFrame, interval_min: float) -> float:
    """Least-squares slope of log2(area) on time in hours (doublings per hour).

    Absolute frame numbers set the time axis, so the intercept is meaningless and
    the slope is not. ``np.polyfit`` is the fit on purpose: algebraically equal
    forms (centred sums, lstsq) differ in the last bits, and the score is a
    ranking key.
    """
    frames = rows["frame"].to_numpy(dtype=np.float64)
    hours = (frames * interval_min) / 60.0
    log_area = np.log2(rows["area"].to_numpy(dtype=np.float64))
    keep = np.isfinite(hours) & np.isfinite(log_area)
    hours, log_area = hours[keep], log_area[keep]
    if hours.size < 2 or np.ptp(hours) <= 0:
        return float("nan")
    return float(np.polyfit(hours, log_area, 1)[0])


def _score_track(rows: pd.DataFrame, interval_min: float) -> dict[str, float]:
    """All three ladder scores for one track's rows."""
    scores = {
        source: _median_of_finite(rows, source) for source in COLUMN_MEDIAN_SOURCES
    }
    scores[SLOPE_SOURCE] = _fitted_log2_slope_h(rows, interval_min)
    return scores


def _pick_score_source(candidates: list[dict[str, Any]]) -> str | None:
    """The first ladder rung for which at least one candidate has a finite score."""
    for source in SCORE_LADDER:
        if any(np.isfinite(c["scores"][source]) for c in candidates):
            return source
    return None


def _choose_track(
    tracking_root: Path,
    *,
    channel: str,
    positions: list[str],
    requested_pos: str | None = None,
    requested_split: str | None = None,
    requested_track_id: int | None = None,
    min_frames: int = 10,
    max_frames: int = 20,
    min_growth_rate: float | None = None,
    max_growth_rate: float | None = None,
    time_between_images_min: float = NOMINAL_INTERVAL_MIN,
    config: Mapping[str, Any] | None = None,
) -> _ChosenTrack:
    """Pick the track to render; raises ValueError / RuntimeError with the reason.

    ``config`` names the declared splits and holds each one's cut to the window
    it declares (`_offered_lineage_dirs`); ``run`` always passes it.
    """
    # The messages keep the pre-rename keyword spelling: they are user-visible
    # contract text (§5.1 of the rewrite's spec); a rename is a
    # unify-pass decision.
    if min_frames < 1:
        raise ValueError("min_track_length must be >= 1")
    if max_frames < min_frames:
        raise ValueError("max_track_length must be >= min_track_length")
    if (
        min_growth_rate is not None
        and max_growth_rate is not None
        and max_growth_rate < min_growth_rate
    ):
        raise ValueError("max_growth_rate must be >= min_growth_rate")

    candidates: list[dict[str, Any]] = []
    n_scanned = 0
    split_tokens: list[str] = []
    for position, token, table_path, stack_path in _offered_datasets(
        tracking_root,
        channel,
        positions,
        requested_pos,
        requested_split,
        config=config,
    ):
        try:
            table = _read_lineage_rows(table_path)
        except Exception as exc:  # noqa: BLE001 - besteffort
            logger.warning("Skipping %s: %s", _dataset_label(position, token), exc)
            continue
        if table.empty:
            continue
        n_scanned += 1
        if token and token not in split_tokens:
            split_tokens.append(token)

        groups: list[tuple[int, pd.DataFrame]]
        if requested_track_id is not None:
            wanted = int(requested_track_id)
            groups = [(wanted, table.loc[table["trackID"] == wanted])]
        else:
            groups = [
                (int(tid), rows)  # ty: ignore[invalid-argument-type]  # int-cast column
                for tid, rows in table.groupby("trackID", sort=True)
            ]
        for track, track_rows in groups:
            n_frames = len(track_rows)
            if not (min_frames <= n_frames <= max_frames):
                continue
            ordered = track_rows.sort_values("frame")
            candidates.append(
                {
                    "position": position,
                    "split_token": token,
                    "track": int(track),
                    "n_frames": n_frames,
                    "scores": _score_track(ordered, time_between_images_min),
                    "table_path": table_path,
                    "stack_path": stack_path,
                    "rows": ordered,
                }
            )

    if not candidates:
        where = f" across split(s) {', '.join(split_tokens)}" if split_tokens else ""
        raise RuntimeError(
            f"No {channel} track with {min_frames}-{max_frames} finite-area frames "
            f"found (scanned {n_scanned} dataset(s){where})."
        )

    source = _pick_score_source(candidates)
    if source is None:
        raise RuntimeError(
            f"No usable growth score for {channel} tracks (scanned {n_scanned})."
        )
    survivors = [c for c in candidates if np.isfinite(c["scores"][source])]
    if min_growth_rate is not None:
        survivors = [c for c in survivors if c["scores"][source] >= min_growth_rate]
    if max_growth_rate is not None:
        survivors = [c for c in survivors if c["scores"][source] <= max_growth_rate]
    if not survivors:
        raise RuntimeError(
            f"No {channel} track passed the growth-rate thresholds "
            f"(source={source}, min={min_growth_rate}, max={max_growth_rate})."
        )

    # Total order: score desc, then the LONGER track (the scores are rounded
    # upstream, so ties are common), then position / split as strings, then id.
    best = min(
        survivors,
        key=lambda c: (
            -c["scores"][source],
            -c["n_frames"],
            c["position"],
            c["split_token"],
            c["track"],
        ),
    )
    label_ids = best["rows"]["label_id"].unique()
    if len(label_ids) > 1:
        logger.warning(
            "Track %d carries %d label ids in the stack (%s) — highlighting the first.",
            best["track"],
            len(label_ids),
            ", ".join(str(int(i)) for i in label_ids),
        )
    return _ChosenTrack(
        mask_label=int(label_ids[0]),
        position=best["position"],
        channel=channel,
        track=best["track"],
        n_frames=best["n_frames"],
        score=float(best["scores"][source]),
        score_source=source,
        table_path=best["table_path"],
        stack_path=best["stack_path"],
        rows=best["rows"],
        split_token=best["split_token"],
    )


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def _shown_images(
    config: Mapping[str, Any] | None,
    position: str,
    channel: str,
    frames: list[int],
    slices: list[np.ndarray],
) -> list[np.ndarray]:
    """The pictures to draw for ``slices``, the lineage stack's images at ``frames``.

    The stack holds the TIFFs as they are, so on a raw export (no contrast stretch)
    its Phase lacks the stretch's gamma and looks darker than a stretched
    experiment's. There the frames are read again from the TIFFs and
    stretched before the crop, as the other stages read them
    (`restore_export_contrast`). When they cannot be, every stored crop gets the
    gamma on its own percentiles instead: closer to that look, never a mix of the two
    in one movie. The log says which.

    Untouched otherwise: on a stretched export, in a reporter experiment, and for a
    fluorescence channel, whose stretch is linear and so is already undone by
    `_grey_level` (measured on two raw exports: under 1% of the grey range).
    """
    if config is None:
        return slices
    tiff_root = _tiff_root(config, Path(source_directory(config)))
    folder = image_folder(tiff_root / source_position(config, position), channel)
    if not is_phase_channel(folder.name) or not restore_export_contrast(
        config, tiff_root, position, folder.name
    ):
        return slices
    shown = _stretched_from_tiffs(config, tiff_root, folder, position, frames, slices)
    if not isinstance(shown, str):
        logger.info(
            "%s/%s: raw export, contrast restored from the TIFFs", position, channel
        )
        return shown
    logger.warning(
        "%s/%s: raw export, and its TIFFs cannot be used (%s): the stored crops are "
        "brightened instead, still a little darker than a stretched export's",
        position,
        channel,
        shown,
    )
    # Not the export's own stretch of the crop: that takes its percentiles from the
    # centre third, which in a chamber's crop is not the frame's, and it clipped.
    return [_grey_level(s) ** _PHASE_GAMMA for s in slices]


def _stretched_from_tiffs(
    config: Mapping[str, Any],
    tiff_root: Path,
    folder: Path,
    position: str,
    frames: list[int],
    slices: list[np.ndarray],
) -> list[np.ndarray] | str:
    """Each frame as a stretched export's stack would hold it, or why it cannot be.

    The TIFF, turned, shifted and cropped as the config says now, must be the
    picture the stack holds (which lineage divided by one number): a crop redrawn
    or a channel exported again since would put the cell's outline on another
    image. Reads the stabilisation cache only; it never computes shifts. A slice
    with no image (a loop the channel was not acquired on) stays blank.
    """
    try:
        rotation = _rotation_from_config(config, position)
    except ValueError as exc:
        return str(exc)
    shifts = None
    if _stab_rect_from_config(config, position) is not None:
        cached = _read_stab_shifts_cached(config, position, tiff_root)
        if cached.shifts is None:
            return f"no stabilisation cache: {cached.reason}"
        shifts = cached.shifts
    roi = _crop_roi_from_config(config, position)
    first = _first_listed_frame(folder)
    paths = {
        _frame_number_from_name(p): p
        for p in sorted(folder.glob("*.tif*"))
        if is_real_data_file(p)
    }
    shown: list[np.ndarray] = []
    for frame, stored in zip(frames, slices, strict=True):
        peak = float(stored.max())
        if peak <= 0:
            shown.append(stored)
            continue
        raw = _load_image(paths[frame]) if frame in paths else None
        if raw is None:
            return f"frame {frame} is not there or not readable"
        tx, ty = _shift_for_frame(shifts, frame, first)
        plain, stretched = (
            _apply_shift_and_crop(image, tx, ty, roi, rotation_deg=rotation)
            for image in (raw, _as_exported(raw, folder.name, restore_contrast=True))
        )
        if plain.shape != stored.shape or not np.allclose(
            stored * (float(plain.max()) / peak), plain, rtol=1e-4, atol=0.5
        ):
            return f"frame {frame} is no longer the image lineage read"
        shown.append(stretched)
    return shown


def _grey_level(image: np.ndarray) -> np.ndarray:
    """Per-frame grey stretch to [0, 1] between the 1st and 99.5th percentiles."""
    values = np.asarray(image).astype(np.float64)
    finite = values[np.isfinite(values)]
    if finite.size == 0:
        return np.zeros_like(values)
    low = float(np.percentile(finite, _GREY_PERCENTILES[0]))
    high = float(np.percentile(finite, _GREY_PERCENTILES[1]))
    if not (np.isfinite(low) and np.isfinite(high)) or high <= low:
        low, high = float(finite.min()), float(finite.max())
    if high <= low:
        return np.zeros_like(values)
    return np.clip((values - low) / (high - low), 0.0, 1.0)


def _mask_outline(mask: np.ndarray) -> np.ndarray:
    """Mask pixels with a 4-neighbour outside the mask (the image edge counts)."""
    padded = np.pad(mask.astype(bool), 1, mode="constant", constant_values=False)
    interior = (
        padded[1:-1, 1:-1]
        & padded[:-2, 1:-1]
        & padded[2:, 1:-1]
        & padded[1:-1, :-2]
        & padded[1:-1, 2:]
    )
    return padded[1:-1, 1:-1] & ~interior


def _overlay_cell(
    image: np.ndarray, labels: np.ndarray, track: int
) -> tuple[np.ndarray, bool]:
    """Grey RGB with the track's mask tinted and outlined; (rgb, mask found)."""
    grey = _grey_level(image)
    rgb = np.stack([grey, grey, grey], axis=-1)
    mask = np.asarray(labels) == track
    if not mask.any():
        return rgb, False
    rgb[mask] = (1.0 - _FILL_ALPHA) * rgb[mask] + _FILL_ALPHA * _FILL_RGB
    rgb[_mask_outline(mask)] = _OUTLINE_RGB
    return rgb, True


def _trajectory_series(
    rows: pd.DataFrame, interval_min: float
) -> tuple[np.ndarray, np.ndarray]:
    """(absolute time in minutes, log2 area) for the plotted rows."""
    minutes = rows["frame"].to_numpy(dtype=np.float64) * interval_min
    log_area = np.log2(rows["area"].to_numpy(dtype=np.float64))
    return minutes, log_area


def _padded_range(values: np.ndarray) -> tuple[float, float]:
    """Movie-wide y range from the finite values, padded."""
    finite = np.asarray(values, dtype=np.float64)
    finite = finite[np.isfinite(finite)]
    if finite.size == 0:
        return 0.0, 1.0
    lo, hi = float(finite.min()), float(finite.max())
    pad = max(0.1, 0.05 * abs(lo)) if hi <= lo else 0.08 * (hi - lo)
    return lo - pad, hi + pad


def _draw_frame_png(
    choice: _ChosenTrack,
    frame_number: int,
    minutes: np.ndarray,
    log_area: np.ndarray,
    current: int,
    y_range: tuple[float, float],
    image: np.ndarray,
    labels: np.ndarray,
    png_path: Path,
) -> bool:
    """Draw one output frame to ``png_path``; returns whether the cell's mask was found.

    The OO ``Figure`` API (no pyplot state): the frame loop never touches the
    global figure manager.
    """
    fig = Figure(figsize=_FIGSIZE_IN, dpi=_FIG_DPI)
    FigureCanvasAgg(fig)
    ax_plot, ax_image = fig.subplots(
        2, 1, gridspec_kw={"height_ratios": list(_HEIGHT_RATIOS)}
    )

    x_now, y_now = minutes[current], log_area[current]
    ax_plot.plot(minutes, log_area, color=_LINE_COLOUR, linewidth=2.0)
    ax_plot.axvline(x_now, color=_MARKER_COLOUR, linewidth=1.5, alpha=0.8)
    ax_plot.scatter(
        [x_now],
        [y_now],
        s=42,
        facecolors=_MARKER_COLOUR,
        edgecolors="white",
        linewidths=0.8,
        zorder=3,
    )
    ax_plot.set_xlim(float(minutes[0]), float(minutes[-1]))
    ax_plot.set_ylim(*y_range)
    ax_plot.set_xlabel("Time (min)")
    ax_plot.set_ylabel("log2(Area)")
    ax_plot.set_title(
        _fit_title(
            ax_plot,
            f"{choice.label} {choice.channel} track {choice.track} | frame {frame_number}"
            f" | n={choice.n_frames} | {choice.score_source}={choice.score:.3g}",
        )
    )
    ax_plot.grid(True, color=_GRID_COLOUR, linewidth=0.7, alpha=0.7)

    rgb, found = _overlay_cell(image, labels, choice.stack_label)
    ax_image.imshow(rgb, interpolation="nearest")
    ax_image.axis("off")
    ax_image.set_title(
        _fit_title(
            ax_image,
            "Highlighted cell"
            if found
            else "Highlighted cell | mask not found in labels",
        )
    )

    fig.tight_layout()
    fig.savefig(png_path, facecolor="white")
    return found


def _write_track_movie(
    choice: _ChosenTrack,
    out_path: Path,
    time_between_images_min: float,
    progress_callback: ProgressCallback | None = None,
    *,
    config: Mapping[str, Any] | None = None,
) -> Path:
    """Render every frame of the chosen track and encode them to ``out_path``.

    Raises unless THIS call encoded the movie: a previous movie the
    encoder preserved on failure is not this run's output.
    """
    import h5py  # type: ignore[import-untyped]

    with h5py.File(str(choice.stack_path), "r") as fh:
        if "images" not in fh or "labels" not in fh:
            raise ValueError(
                f"{choice.stack_path} must contain 'images' and 'labels' datasets."
            )
        images = np.asarray(fh["images"][()])
        labels = np.asarray(fh["labels"][()])
    if images.shape != labels.shape or images.ndim != 3:
        raise ValueError(
            "H5 images/labels must be matching (frames, H, W); "
            f"got {images.shape} / {labels.shape}"
        )

    # CSV frames are ABSOLUTE; the stack is positional. Translate, then bound-check
    # — a dropped row is gone from the plot too, never substituted.
    rows = choice.rows.sort_values("frame").reset_index(drop=True)
    frame_index = load_frame_index(choice.stack_path)
    n_slices = images.shape[0]
    slice_of = np.array(
        [frame_index.to_index(int(f)) for f in rows["frame"]], dtype=np.int64
    )
    inside = (slice_of >= 0) & (slice_of < n_slices)
    n_dropped = int((~inside).sum())
    if n_dropped:
        logger.warning(
            "%d of %d track frame(s) are not in %s — skipped.",
            n_dropped,
            len(rows),
            choice.stack_path.name,
        )
    rows = rows.loc[inside].reset_index(drop=True)
    slice_of = slice_of[inside]
    if rows.empty:
        raise RuntimeError("Selected track has no frames inside the H5 movie.")

    minutes, log_area = _trajectory_series(rows, time_between_images_min)
    y_range = _padded_range(log_area)
    shown = _shown_images(
        config,
        choice.position,
        choice.channel,
        [int(f) for f in rows["frame"]],
        [images[i] for i in slice_of],
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    scratch = friendchip_tempdir(SCRATCH_KIND)
    try:
        n_without_mask = 0
        # Serial and in frame order on purpose: one track, ≤ max_frames frames.
        for k, (frame_number, stack_slice) in enumerate(
            zip(rows["frame"].tolist(), slice_of.tolist(), strict=True)
        ):
            found = _draw_frame_png(
                choice,
                int(frame_number),
                minutes,
                log_area,
                k,
                y_range,
                shown[k],
                labels[stack_slice],
                Path(scratch) / f"frame_{k:05d}.png",
            )
            if not found:
                n_without_mask += 1
        if n_without_mask:
            logger.warning("%d frame(s) had no matching label mask.", n_without_mask)

        n_rendered = len(rows)
        choice.n_without_mask = n_without_mask
        choice.n_rendered = n_rendered
        _emit(progress_callback, f"Encoding {n_rendered} frame(s) → {out_path.name}")
        encoded = _encode_frames_to_mp4(
            str(scratch),
            str(out_path),
            label="single-track",
            gpu_encode=_gpu_encode_setting(config),
        )
        if not encoded:
            raise RuntimeError(
                f"encoding produced no movie for {out_path.name} ({n_rendered} "
                "frame(s) rendered; is ffmpeg installed?)"
            )
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    return out_path


# ---------------------------------------------------------------------------
# Three-track figure (--multi-track)
# ---------------------------------------------------------------------------
#
# No movie: one log2(area) figure of three tracks that coexist, plus the stack
# slice at the first and last frame all three are present. The three come from ONE
# dataset (position × channel × split): a trackID is only unique within one split,
# so two datasets' tracks are never mixed.

TERCILE_POOL = 20  # the longest tracks kept from each growth tercile
ROLLING_WINDOW = 5
TRACK_COLOURS = ("#2a78d6", "#eb6834", "#1baf7a")  # slowest → fastest
_RAW_LINE_WIDTH = 0.8
_MEAN_LINE_WIDTH = 2.6
_RAW_ALPHA = 0.45
_FIGURE_FILL_ALPHA = 0.85
_LOG_AREA_FIGSIZE_IN = (8, 5)
_FRAME_FIGSIZE_IN = (6, 6)
LOG_AREA_YLABEL = "log2(area)  (one unit = one doubling)"


@dataclass
class _TrackTriple:
    """The three tracks chosen from one dataset, slowest first."""

    position: str
    channel: str
    split_token: str
    table_path: Path
    stack_path: Path
    tracks: tuple[int, int, int]
    rows: tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]
    scores: tuple[float, float, float]
    score_source: str
    n_frames: tuple[int, int, int]
    n_shared: int
    combination_score: float
    spread: float
    length: float
    first_shared: int  # the latest of the three first frames
    last_shared: int  # the earliest of the three last frames
    n_eligible: int = 0
    n_pool: int = 0

    @property
    def label(self) -> str:
        return _dataset_label(self.position, self.split_token)

    def summary(self) -> str:
        parts = ", ".join(
            f"{t} ({self.score_source}={s:.3g}, n={n})"
            for t, s, n in zip(self.tracks, self.scores, self.n_frames, strict=True)
        )
        return (
            f"{self.label} {self.channel} tracks {parts}; {self.n_shared} shared "
            f"frame(s) ({self.first_shared}-{self.last_shared}); combination score "
            f"{self.combination_score:.3f} (spread {self.spread:.3f}, length "
            f"{self.length:.3f}) from {self.n_pool} pooled of {self.n_eligible} "
            "eligible track(s)"
        )


def _track_scores(
    table: pd.DataFrame, track_ids: np.ndarray, source: str, interval_min: float
) -> pd.Series:
    """One ladder score per track id (index = id), for the chosen source only.

    The column rungs are a grouped median of the finite values (the same number as
    ``_median_of_finite`` per track); the slope rung is the per-track fit.
    """
    rows = table.loc[table["trackID"].isin(track_ids)]
    if source in COLUMN_MEDIAN_SOURCES:
        values = pd.to_numeric(rows[source], errors="coerce")
        values = values.where(np.isfinite(values))
        return values.groupby(rows["trackID"]).median().reindex(track_ids)
    return pd.Series(
        {
            int(tid): _fitted_log2_slope_h(group.sort_values("frame"), interval_min)
            for tid, group in rows.groupby("trackID", sort=True)
        }
    ).reindex(track_ids)


def _score_source_for(table: pd.DataFrame, track_ids: np.ndarray) -> str | None:
    """The first ladder rung any of these tracks has a finite value for."""
    rows = table.loc[table["trackID"].isin(track_ids)]
    for source in COLUMN_MEDIAN_SOURCES:
        if source in rows.columns:
            values = pd.to_numeric(rows[source], errors="coerce").to_numpy(
                dtype=np.float64
            )
            if np.isfinite(values).any():
                return source
    return SLOPE_SOURCE if len(rows) else None


def _best_combination(
    scores: np.ndarray,
    lengths: np.ndarray,
    present: np.ndarray,
    track_ids: np.ndarray,
    *,
    growth_range: float,
    length_lo: float,
    length_hi: float,
    min_shared: int,
    length_weight: float,
) -> tuple[tuple[int, int, int], float, float, float, int] | None:
    """Best triple of pool members: ((i, j, k), combination, spread, length, shared).

    Every triple of the pool is scored at once. ``present`` is a (pool, frame)
    boolean matrix: a triple's shared frames are the frames all three have. Ties
    break on the sorted trackIDs, so a rerun picks the same three.
    """
    from itertools import combinations

    n = len(scores)
    if n < 3:
        return None
    combos = np.array(list(combinations(range(n), 3)), dtype=np.int64)
    pres = present.astype(np.int32)
    shared = (pres[combos[:, 0]] * pres[combos[:, 1]] * pres[combos[:, 2]]).sum(axis=1)
    keep = shared >= min_shared
    if not keep.any():
        return None
    combos, shared = combos[keep], shared[keep]
    triple_scores = np.sort(scores[combos], axis=1)
    min_gap = np.minimum(
        triple_scores[:, 1] - triple_scores[:, 0],
        triple_scores[:, 2] - triple_scores[:, 1],
    )
    spread = 2.0 * min_gap / growth_range if growth_range > 0 else np.zeros(len(combos))
    mean_len = lengths[combos].mean(axis=1)
    length = (
        (mean_len - length_lo) / (length_hi - length_lo)
        if length_hi > length_lo
        else np.zeros(len(combos))
    )
    combination = (1.0 - length_weight) * spread + length_weight * length
    ids_sorted = np.sort(track_ids[combos], axis=1)
    # lexsort: the LAST key is primary. Score desc (rounded: float noise must not
    # decide), then the sorted trackIDs ascending.
    order = np.lexsort(
        (
            ids_sorted[:, 2],
            ids_sorted[:, 1],
            ids_sorted[:, 0],
            -np.round(combination, 10),
        )
    )
    best = int(order[0])
    i, j, k = (int(v) for v in combos[best])
    return (
        (i, j, k),
        float(combination[best]),
        float(spread[best]),
        float(length[best]),
        int(shared[best]),
    )


def _triple_for_dataset(
    table: pd.DataFrame,
    *,
    position: str,
    split_token: str,
    table_path: Path,
    stack_path: Path,
    channel: str,
    min_frames: int,
    max_frames: int | None,
    min_shared: int,
    length_weight: float,
    min_growth_rate: float | None,
    max_growth_rate: float | None,
    interval_min: float,
) -> tuple[_TrackTriple | None, str]:
    """The best triple of one dataset, or (None, why not)."""
    lengths = table.groupby("trackID").size()
    floor = max(min_frames, min_shared)
    eligible_len = lengths[lengths >= floor]
    if max_frames is not None:
        eligible_len = eligible_len[eligible_len <= max_frames]
    if len(eligible_len) < 3:
        return None, (
            f"{len(eligible_len)} track(s) with at least {floor} finite-area "
            "frame(s) (three are needed)"
        )
    ids = eligible_len.index.to_numpy(dtype=np.int64)
    source = _score_source_for(table, ids)
    if source is None:
        return None, "no usable growth score"
    score_series = _track_scores(table, ids, source, interval_min)
    finite = score_series.notna() & np.isfinite(score_series.to_numpy(dtype=float))
    if min_growth_rate is not None:
        finite &= score_series >= min_growth_rate
    if max_growth_rate is not None:
        finite &= score_series <= max_growth_rate
    ids = ids[finite.to_numpy()]
    if len(ids) < 3:
        return None, (
            f"{len(ids)} track(s) with a finite growth score ({source}) inside the "
            "growth-rate thresholds (three are needed)"
        )
    scores = score_series.loc[ids].to_numpy(dtype=np.float64)
    track_len = eligible_len.loc[ids].to_numpy(dtype=np.float64)
    growth_range = float(scores.max() - scores.min())

    # Terciles by rank over the eligible tracks (score, then id: a total order).
    rank = np.lexsort((ids, scores))
    cut1, cut2 = len(ids) // 3, (2 * len(ids)) // 3
    pool: list[int] = []
    for part in (rank[:cut1], rank[cut1:cut2], rank[cut2:]):
        # The longest TERCILE_POOL of the tercile; ties on length by id.
        by_length = part[np.lexsort((ids[part], -track_len[part]))]
        pool.extend(int(x) for x in by_length[:TERCILE_POOL])
    pool_arr = np.array(sorted(pool, key=lambda x: int(ids[x])), dtype=np.int64)

    pool_ids = ids[pool_arr]
    pool_rows = table.loc[table["trackID"].isin(pool_ids)]
    frame_lo = int(pool_rows["frame"].min())
    n_cols = int(pool_rows["frame"].max()) - frame_lo + 1
    present = np.zeros((len(pool_ids), n_cols), dtype=bool)
    position_of = {int(t): r for r, t in enumerate(pool_ids)}
    rows_idx = pool_rows["trackID"].map(position_of).to_numpy(dtype=np.int64)
    present[rows_idx, pool_rows["frame"].to_numpy(dtype=np.int64) - frame_lo] = True

    found = _best_combination(
        scores[pool_arr],
        track_len[pool_arr],
        present,
        pool_ids,
        growth_range=growth_range,
        length_lo=float(track_len.min()),
        length_hi=float(track_len.max()),
        min_shared=min_shared,
        length_weight=length_weight,
    )
    if found is None:
        return None, (
            f"no three of the {len(pool_ids)} pooled tracks (the {TERCILE_POOL} "
            f"longest of each growth tercile, from {len(ids)} eligible) share "
            f"{min_shared} frame(s)"
        )
    (i, j, k), combination, spread, length, n_shared = found
    # Slowest → fastest; equal scores fall back to the id.
    chosen = sorted(
        (i, j, k), key=lambda m: (float(scores[pool_arr][m]), int(pool_ids[m]))
    )
    track_ids = tuple(int(pool_ids[m]) for m in chosen)
    rows = tuple(
        table.loc[table["trackID"] == t].sort_values("frame").reset_index(drop=True)
        for t in track_ids
    )
    triple = _TrackTriple(
        position=position,
        channel=channel,
        split_token=split_token,
        table_path=table_path,
        stack_path=stack_path,
        tracks=(track_ids[0], track_ids[1], track_ids[2]),
        rows=(rows[0], rows[1], rows[2]),
        scores=tuple(float(scores[pool_arr][m]) for m in chosen),  # ty: ignore[invalid-argument-type]
        score_source=source,
        n_frames=tuple(len(r) for r in rows),  # ty: ignore[invalid-argument-type]
        n_shared=n_shared,
        combination_score=combination,
        spread=spread,
        length=length,
        first_shared=max(int(r["frame"].iloc[0]) for r in rows),
        last_shared=min(int(r["frame"].iloc[-1]) for r in rows),
        n_eligible=len(ids),
        n_pool=len(pool_ids),
    )
    return triple, ""


def _choose_triple(
    tracking_root: Path,
    *,
    channel: str,
    positions: list[str],
    requested_pos: str | None = None,
    requested_split: str | None = None,
    min_frames: int = 20,
    max_frames: int | None = None,
    min_shared_frames: int = 20,
    length_weight: float = 0.3,
    min_growth_rate: float | None = None,
    max_growth_rate: float | None = None,
    time_between_images_min: float = NOMINAL_INTERVAL_MIN,
    config: Mapping[str, Any] | None = None,
) -> _TrackTriple:
    """The three tracks to draw; raises ValueError / RuntimeError with the reason.

    Each dataset (position × split) is searched on its own, normalised on its own
    tracks, and the dataset with the highest combination score wins (ties: position
    then split, as strings). Datasets are never concatenated. ``config`` names the
    declared splits and holds each one's cut to the window it declares
    (`_offered_lineage_dirs`).
    """
    if min_frames < 1:
        raise ValueError("min_track_length must be >= 1")
    if min_shared_frames < 1:
        raise ValueError("min_shared_frames must be >= 1")
    if max_frames is not None and max_frames < max(min_frames, min_shared_frames):
        raise ValueError("max_track_length must be >= min_track_length")
    if not 0.0 <= length_weight <= 1.0:
        raise ValueError("length_weight must be between 0 and 1")
    if (
        min_growth_rate is not None
        and max_growth_rate is not None
        and max_growth_rate < min_growth_rate
    ):
        raise ValueError("max_growth_rate must be >= min_growth_rate")

    best: _TrackTriple | None = None
    n_scanned = 0
    reasons: list[str] = []
    for position, token, table_path, stack_path in _offered_datasets(
        tracking_root,
        channel,
        positions,
        requested_pos,
        requested_split,
        config=config,
    ):
        try:
            table = _read_lineage_rows(table_path)
        except Exception as exc:  # noqa: BLE001 - besteffort
            logger.warning("Skipping %s: %s", _dataset_label(position, token), exc)
            continue
        if table.empty:
            continue
        n_scanned += 1
        triple, why = _triple_for_dataset(
            table,
            position=position,
            split_token=token,
            table_path=table_path,
            stack_path=stack_path,
            channel=channel,
            min_frames=min_frames,
            max_frames=max_frames,
            min_shared=min_shared_frames,
            length_weight=length_weight,
            min_growth_rate=min_growth_rate,
            max_growth_rate=max_growth_rate,
            interval_min=time_between_images_min,
        )
        if triple is None:
            reasons.append(f"{_dataset_label(position, token)}: {why}")
            continue
        if best is None or (
            -triple.combination_score,
            triple.position,
            triple.split_token,
        ) < (
            -best.combination_score,
            best.position,
            best.split_token,
        ):
            best = triple

    if best is None:
        if not n_scanned:
            raise RuntimeError(f"No {channel} lineage dataset with tracks was found.")
        shown = "; ".join(reasons[:5]) + (" ..." if len(reasons) > 5 else "")
        raise RuntimeError(
            f"No eligible {channel} track triple (scanned {n_scanned} dataset(s)): "
            f"{shown}. Lower --min-shared-frames or widen the track filters."
        )
    return best


def _rolling_mean(values: np.ndarray, window: int = ROLLING_WINDOW) -> np.ndarray:
    """Centred rolling mean over rows; the ends average the rows they have."""
    return (
        pd.Series(values)
        .rolling(window, center=True, min_periods=1)
        .mean()
        .to_numpy(dtype=np.float64)
    )


def _triple_stem(triple: _TrackTriple) -> str:
    a, b, c = triple.tracks
    return f"{triple.position}_{triple.channel}_tracks{a}_{b}_{c}"


def _triple_path(out_dir: Path, triple: _TrackTriple, kind: str) -> Path:
    """``<stem>_<kind>[_<split>].png`` — the split last, through the one door."""
    return out_dir / (
        f"{_triple_stem(triple)}_{kind}{split_file_suffix(triple.split_token)}.png"
    )


def _draw_log_area_figure(
    triple: _TrackTriple, interval_min: float, path: Path
) -> None:
    """The log2(area) figure: thin raw line, thick centred rolling mean per track."""
    fig = Figure(figsize=_LOG_AREA_FIGSIZE_IN)
    FigureCanvasAgg(fig)
    ax = fig.subplots()
    for rows, track, score, n, colour in zip(
        triple.rows,
        triple.tracks,
        triple.scores,
        triple.n_frames,
        TRACK_COLOURS,
        strict=True,
    ):
        minutes, log_area = _trajectory_series(rows, interval_min)
        ax.plot(
            minutes, log_area, color=colour, linewidth=_RAW_LINE_WIDTH, alpha=_RAW_ALPHA
        )
        ax.plot(
            minutes,
            _rolling_mean(log_area),
            color=colour,
            linewidth=_MEAN_LINE_WIDTH,
            label=f"track {track}  ({triple.score_source}={score:.3g}, n={n})",
        )
    ax.legend(fontsize=8, frameon=False, loc="best")
    _apply_plot_style(
        ax,
        xlabel="Time (min)",
        ylabel=LOG_AREA_YLABEL,
        title=f"{triple.label} {triple.channel}: three tracks, "
        f"{triple.n_shared} shared frames",
    )
    fig.tight_layout()
    _save_figure_atomic(fig, path, dpi=PLOT_DPI, facecolor="white")


def _tint_cells(
    image: np.ndarray, labels: np.ndarray, cells: list[tuple[int, str]]
) -> tuple[np.ndarray, list[bool]]:
    """Grey RGB with each (label, colour) cell filled; which cells were found."""
    from matplotlib.colors import to_rgb

    grey = _grey_level(image)
    rgb = np.stack([grey, grey, grey], axis=-1)
    found: list[bool] = []
    for label, colour in cells:
        mask = np.asarray(labels) == label
        found.append(bool(mask.any()))
        if mask.any():
            fill = np.array(to_rgb(colour), dtype=np.float64)
            rgb[mask] = (1.0 - _FIGURE_FILL_ALPHA) * rgb[
                mask
            ] + _FIGURE_FILL_ALPHA * fill
    return rgb, found


def _label_at(rows: pd.DataFrame, frame: int, fallback: int) -> int:
    """The label-stack id this track carries at ``frame`` (per row: a renumbered
    segment keeps its source id)."""
    at = rows.loc[rows["frame"] == frame, "label_id"]
    return int(at.iloc[0]) if len(at) else fallback


def _draw_frame_figure(
    triple: _TrackTriple,
    frame: int,
    image: np.ndarray,
    labels: np.ndarray,
    path: Path,
) -> list[bool]:
    """One stack slice with the three cells filled; returns which were found."""
    from matplotlib.lines import Line2D

    cells = [
        (_label_at(rows, frame, int(rows["label_id"].iloc[0])), colour)
        for rows, colour in zip(triple.rows, TRACK_COLOURS, strict=True)
    ]
    rgb, found = _tint_cells(image, labels, cells)
    fig = Figure(figsize=_FRAME_FIGSIZE_IN)
    FigureCanvasAgg(fig)
    ax = fig.subplots()
    ax.imshow(rgb, interpolation="nearest")
    ax.axis("off")
    ax.set_title(_fit_title(ax, f"{triple.label} {triple.channel} | frame {frame}"))
    handles = [
        Line2D(
            [],
            [],
            marker="s",
            linestyle="",
            color=colour,
            markersize=8,
            label=f"track {track}" + ("" if ok else " (mask not found)"),
        )
        for track, colour, ok in zip(triple.tracks, TRACK_COLOURS, found, strict=True)
    ]
    ax.legend(
        handles=handles,
        loc="upper center",
        bbox_to_anchor=(0.5, 0.0),
        ncol=3,
        fontsize=8,
        frameon=False,
    )
    fig.tight_layout()
    _save_figure_atomic(fig, path, dpi=PLOT_DPI, facecolor="white")
    return found


def _write_triple_figures(
    triple: _TrackTriple,
    out_dir: Path,
    interval_min: float,
    config: Mapping[str, Any] | None = None,
) -> tuple[list[Path], int]:
    """Write the log-area figure and the two frame figures; (paths, masks missing).

    Only the two slices drawn are read from the stack.
    """
    import h5py  # type: ignore[import-untyped]

    out_dir.mkdir(parents=True, exist_ok=True)
    frame_index = load_frame_index(triple.stack_path)
    written: list[Path] = []
    n_missing = 0
    with h5py.File(str(triple.stack_path), "r") as fh:
        if "images" not in fh or "labels" not in fh:
            raise ValueError(
                f"{triple.stack_path} must contain 'images' and 'labels' datasets."
            )
        images, labels = fh["images"], fh["labels"]
        if images.shape != labels.shape or len(images.shape) != 3:
            raise ValueError(
                "H5 images/labels must be matching (frames, H, W); "
                f"got {images.shape} / {labels.shape}"
            )
        slices = {}
        for kind, frame in (
            ("initial", triple.first_shared),
            ("final", triple.last_shared),
        ):
            index = frame_index.to_index(int(frame))
            if not 0 <= index < images.shape[0]:
                raise RuntimeError(
                    f"frame {frame} is not in {triple.stack_path.name} "
                    f"({images.shape[0]} slice(s))."
                )
            slices[kind] = (frame, np.asarray(images[index]), np.asarray(labels[index]))
    shown = _shown_images(
        config,
        triple.position,
        triple.channel,
        [int(frame) for frame, _image, _labels in slices.values()],
        [image for _frame, image, _labels in slices.values()],
    )

    log_path = _triple_path(out_dir, triple, "log_area")
    _draw_log_area_figure(triple, interval_min, log_path)
    written.append(log_path)
    for (kind, (frame, _image, label_slice)), image in zip(
        slices.items(), shown, strict=True
    ):
        path = _triple_path(out_dir, triple, f"{kind}_frame{frame}")
        found = _draw_frame_figure(triple, int(frame), image, label_slice, path)
        n_missing += found.count(False)
        written.append(path)
    return written, n_missing


def _run_multi_track(
    config: Mapping[str, Any],
    tracking_root: Path,
    out_dir: Path,
    positions: list[str],
    *,
    progress_callback: ProgressCallback | None,
    channel: str,
    pos: str | None,
    split: str | None,
    min_frames: int | None,
    max_frames: int | None,
    min_shared_frames: int,
    length_weight: float,
    min_growth_rate: float | None,
    max_growth_rate: float | None,
    interval_min: float,
) -> StageResult:
    try:
        triple = _choose_triple(
            tracking_root,
            channel=channel,
            positions=positions,
            requested_pos=pos,
            requested_split=split,
            min_frames=min_shared_frames if min_frames is None else min_frames,
            max_frames=max_frames,
            min_shared_frames=min_shared_frames,
            length_weight=length_weight,
            min_growth_rate=min_growth_rate,
            max_growth_rate=max_growth_rate,
            time_between_images_min=interval_min,
            config=config,
        )
    except (ValueError, RuntimeError) as exc:
        return StageResult(STAGE, 1, str(exc))
    _emit(progress_callback, f"Selected {triple.summary()}")
    details = {
        "position": triple.position,
        "split": triple.split_token,
        "tracks": list(triple.tracks),
        "mask_labels": [int(r["label_id"].iloc[0]) for r in triple.rows],
        "scores": list(triple.scores),
        "score_source": triple.score_source,
        "n_frames": list(triple.n_frames),
        "shared_frames": triple.n_shared,
        "combination_score": triple.combination_score,
        "spread": triple.spread,
        "length": triple.length,
        "initial_frame": triple.first_shared,
        "final_frame": triple.last_shared,
    }
    try:
        written, n_missing = _write_triple_figures(
            triple, out_dir, interval_min, config
        )
    except Exception as exc:  # the render reports its own failure
        logger.error("Render failed: %s", exc, exc_info=True)
        return StageResult(STAGE, 1, f"Render failed: {exc}", details)
    empty = [p for p in written if not p.exists() or p.stat().st_size == 0]
    if empty:
        return StageResult(
            STAGE,
            1,
            f"Figure not created or empty: {', '.join(map(str, empty))}",
            details,
        )
    details["masks_not_found"] = n_missing
    if n_missing == 2 * 3:
        msg = (
            f"Wrote {len(written)} figure(s) under {out_dir}, but none of the three "
            "cells' masks was found on either frame — nothing is highlighted"
        )
        logger.error(msg)
        return StageResult(STAGE, 1, msg, details)
    if n_missing:
        logger.warning("%d cell mask(s) not found on the frame figures.", n_missing)
    return StageResult(
        STAGE,
        0,
        f"Wrote {len(written)} figure(s) to {out_dir} for {triple.summary()}",
        details,
    )


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def run(
    config: Mapping[str, Any],
    *,
    test: bool = False,
    progress_callback: ProgressCallback | None = None,
    channel: str = CHANNEL_DEFAULT,
    pos: str | None = None,
    split: str | None = None,
    track_id: int | None = None,
    min_frames: int | None = None,
    max_frames: int | None = None,
    min_growth_rate: float | None = None,
    max_growth_rate: float | None = None,
    time_between_images_min: float | None = None,
    multi_track: bool = False,
    min_shared_frames: int = 20,
    length_weight: float = 0.3,
) -> StageResult:
    """Render a single-track log2(area) movie for the highest-growth eligible track.

    ``split`` pins one split directory (refused on a channel growth_analysis does
    not read: it has no cut), also where a root ``lineage/`` sits beside
    it; left unset, every declared split's cut is scanned on a channel tracked over
    the whole movie (one not cut yet refuses the run, naming growth_analysis);
    otherwise each position's root ``lineage/`` when it has one, else every split.
    The winner's split is carried into the message and the
    output filename — a trackID is only unique within one independently-tracked
    split, and in two cuts of one movie it has two scores.

    ``multi_track`` draws the three-track figure instead (module docstring). There
    ``min_frames`` defaults to ``min_shared_frames`` and ``max_frames`` to no
    limit; ``track_id`` is refused. ``min_frames`` / ``max_frames`` left None mean
    10 / 20 for the movie.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`);
            `paths.source_directory`, the position selection and
            `growth_analysis.time_between_images_min` are read.
        test: Test mode (`--test`): one position, `pos` or the first found, at full
            quality, under `Movies/single_track/Verifications/`.
        progress_callback: Called with each progress message (one string) on the driver;
            `None` sends them to the log at INFO instead.
        channel: The channel to pick tracks from (a channel folder name; common
            spellings are normalised, others pass through).
        pos: Only scan this position (a name like `Pos03` or its number); `None` scans
            every position.
        split: Scan only this split, matched ignoring case and separators. `None` scans
            every declared split's cut, else the root `lineage/`, else every split.
        track_id: Draw this track if it passes the filters; where several hold the id,
            the best-scoring one. Refused with `multi_track`. `None` chooses.
        min_frames: The fewest finite-area frames a track may have; `None` means 10.
            With `multi_track`, at least `min_shared_frames`.
        max_frames: The most finite-area frames a track may have; `None` means 20 for
            the movie and no limit for `multi_track`.
        min_growth_rate: The lowest growth score to keep, in the score's unit: ln per
            hour, or doublings per hour for the log2(area) slope. `None` sets no floor.
        max_growth_rate: Keep only tracks whose growth score (as for
            `min_growth_rate`, in the same unit) is at most this; `None` sets no
            ceiling.
        time_between_images_min: The frame interval in minutes for the time axis and the
            score; `None` reads `growth_analysis.time_between_images_min` (else the
            nominal interval).
        multi_track: Draw the three-track figure (one log2(area) PNG and two frame PNGs)
            instead of the movie.
        min_shared_frames: With `multi_track`, how many frames the three tracks must
            share (at least 1).
        length_weight: With `multi_track`, the weight W in `(1 - W) * spread + W *
            length` that scores each triple, between 0 and 1.
    """
    src_str = source_directory(config)
    if not src_str:
        return StageResult(STAGE, 1, "source_directory not set in config")
    source_dir = Path(src_str)
    tracking_root = source_dir / TRACKING_DIR_NAME
    if not tracking_root.is_dir():
        return StageResult(
            STAGE,
            1,
            f"Tracking directory not found: {tracking_root}. Run tracking + lineage first.",
        )

    channel = _normalise_channel_name(channel)
    if time_between_images_min is None:
        try:
            time_between_images_min = frame_interval_min(config)
        except ValueError as exc:
            return StageResult(STAGE, 1, str(exc))

    positions = _discover_positions(
        tracking_root, _resolve_positions(config), config=config
    )
    if not positions:
        return StageResult(STAGE, 1, f"No positions found under {tracking_root}")
    if test:
        # The requested position first, then the reduction: cutting to
        # the first position before `pos` was applied left `--test --pos Pos03`
        # with nothing to scan whenever Pos03 was not the first one on disk.
        positions = [p for p in positions if _position_requested(p, pos)][:1] or (
            positions[:1]
        )

    if multi_track:
        if track_id is not None:
            return StageResult(
                STAGE,
                1,
                "--track-id cannot be combined with --multi-track "
                "(the three tracks are chosen, not named).",
            )
        figure_dir = source_dir / MOVIE_ROOT / OUTPUT_SUBDIR
        if test:
            figure_dir = figure_dir / VERIFICATIONS_DIR_NAME
        return _run_multi_track(
            config,
            tracking_root,
            figure_dir,
            positions,
            progress_callback=progress_callback,
            channel=channel,
            pos=pos,
            split=split,
            min_frames=min_frames,
            max_frames=max_frames,
            min_shared_frames=min_shared_frames,
            length_weight=length_weight,
            min_growth_rate=min_growth_rate,
            max_growth_rate=max_growth_rate,
            interval_min=time_between_images_min,
        )
    min_frames = 10 if min_frames is None else min_frames
    max_frames = 20 if max_frames is None else max_frames

    try:
        choice = _choose_track(
            tracking_root,
            channel=channel,
            positions=positions,
            requested_pos=pos,
            requested_split=split,
            requested_track_id=track_id,
            min_frames=min_frames,
            max_frames=max_frames,
            min_growth_rate=min_growth_rate,
            max_growth_rate=max_growth_rate,
            time_between_images_min=time_between_images_min,
            config=config,
        )
    except (ValueError, RuntimeError) as exc:
        return StageResult(STAGE, 1, str(exc))

    _emit(
        progress_callback,
        f"Selected {choice.label} {choice.channel} track "
        f"{choice.track} (n={choice.n_frames}, "
        f"{choice.score_source}={choice.score:.3g})",
    )

    # Test mode only narrows the position list here — the render itself is full
    # quality, so unlike the growth_radius_movies case nothing on disk
    # would be *degraded*. It is still redirected: a --test run must be a run the
    # user can throw away, and a movie for a track they did not ask about landing
    # in their real Movies/ tree is output they now have to identify and delete.
    out_dir = source_dir / MOVIE_ROOT / OUTPUT_SUBDIR
    if test:
        out_dir = out_dir / VERIFICATIONS_DIR_NAME
    # Split last, through the one door — a trackID means nothing without it, and
    # without the token two splits' track 7 write the same filename.
    out_path = out_dir / (
        f"{choice.position}_{choice.channel}_track{choice.track}"
        f"_log_area_movie{split_file_suffix(choice.split_token)}.mp4"
    )
    try:
        _write_track_movie(
            choice,
            out_path,
            time_between_images_min,
            progress_callback,
            config=config,
        )
    except Exception as exc:
        logger.error("Render failed: %s", exc, exc_info=True)
        return StageResult(STAGE, 1, f"Render failed: {exc}")

    # Kept as a second, independent check: `_write_track_movie` refuses to return
    # unless THIS attempt encoded, and this says the artifact it named is really
    # on disk and non-empty. Neither implies the other, which is why both stay.
    if not out_path.exists() or out_path.stat().st_size == 0:
        return StageResult(
            STAGE,
            1,
            f"Movie not created or empty (is ffmpeg installed?): {out_path}",
        )
    # A movie of a cell that is never highlighted is not a success: the encode
    # worked, the point of the movie did not (the renumbered-track defect,
    # produced exactly this at rc 0).
    details = {
        "track": choice.track,
        "mask_label": choice.stack_label,
        "frames_rendered": choice.n_rendered,
        "frames_without_mask": choice.n_without_mask,
    }
    if choice.n_rendered and choice.n_without_mask == choice.n_rendered:
        msg = (
            f"Wrote {out_path}, but the track's mask (label {choice.stack_label}) "
            f"was not found on any of its {choice.n_rendered} frame(s) — nothing is "
            "highlighted"
        )
        logger.error(msg)
        return StageResult(STAGE, 1, msg, details)
    return StageResult(STAGE, 0, f"Wrote single-track movie to {out_path}", details)
