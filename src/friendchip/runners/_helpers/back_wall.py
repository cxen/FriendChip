"""Where a chamber's back wall sits inside its crop.

Depth is measured from the true chamber opening (`scope._opening_depth_um`):
the depth inside the crop plus ``chamber_depth − crop_height``, which assumed the
crop's closed edge IS the back wall. A crop drawn with a background buffer past
the wall, to keep the cells against it, put every depth that buffer too close to
the opening. This module measures the buffer from the images and records it.

The measurement: stabilised Phase frames spread over the movie, the crop widened
along the chamber axis, the per-row texture (mean absolute pixel difference over
the crop's central half of columns) taken as its median over the frames. Inside
the chamber the cells make texture; past the wall the substrate is flat. Walking
in from the substrate, the wall is the first row where the texture rises through
the midpoint between the substrate's level and the chamber interior's, to a
fraction of a pixel.

A chamber whose texture does not stand above the substrate's by
`BACK_WALL_MIN_CONTRAST` (an empty chamber), or whose reading falls outside the
window or past `BACK_WALL_MAX_PX`, is UNMEASURED: its buffer is 0, the crop's
closed edge taken as the wall as before, and the record says why.

The two side walls are read the same way across the columns, over the back half
of the crop's rows (a chamber empties from the mouth), and recorded beside the back
wall. A crop drawn with a margin past a wall holds background there, which
a density disk would count as empty chamber; `chamber_window` gives the whole pixels
of the crop past the back and side walls that the density disks leave out. Only a
measured margin past the wall clips: a crop that stops inside the cell layer
(a negative reading) clips nothing, as before. The opening side is never clipped.

`measure_back_walls` measures, on a stage's run path, and records the reading in
``Tiff/<PosNN>/meta/back_wall.json`` (a chamber's under its own name, as the
stabilisation shifts are), keyed by the crop and stabilisation rectangles, the turn
and the method: a redrawn crop re-measures. `chamber_anchor` and `chamber_window`
only read it.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np

from .density import ChamberFrame, chamber_bounds
from .imaging import (
    _apply_shift_and_crop,
    _find_phase_channel_dir,
    _load_image,
    _read_stab_shifts_cached,
    _shift_for_frame,
)
from .io import save_json_atomic
from .scope import (
    _chamber_orientation,
    _crop_roi_from_config,
    _frame_number_from_name,
    _list_tiff_files,
    _rotation_from_config,
    _section,
    _stab_rect_from_config,
    _tiff_root,
    source_position,
)

logger = logging.getLogger("friendchip.runners")

# Checked against the images: on co-culture experiments of
# 2026-08-27 and 2026-10-29, cropped against the wall (-1.0 to +0.3 µm; the wall's
# dark line sits a pixel or two past where those crops stopped, and the second
# had chambers emptied from the mouth), and two of 2026-12-10 cropped with a
# margin (0.4 to 1.6 µm). The side walls, on the same experiments: the
# 2026-12-10 one reads 3.4-10.2 px of margin a side, and its 20 chambers measure
# 459.2-460.5 px (59.8 µm) between the walls; the tight crops read -12.8 to +3.6 px.

#: The method's name, in every record: a changed method re-measures.
BACK_WALL_METHOD = "texture-midpoint/v2"
#: Phase frames read, spread evenly over the movie.
BACK_WALL_FRAMES = 12
#: Pixels read past each end of the crop along the chamber axis (fewer where the
#: frame ends first).
BACK_WALL_MARGIN_PX = 40
#: The fewest rows past the crop that make an outside level.
BACK_WALL_MIN_OUTSIDE_ROWS = 10
#: The chamber's interior texture over the outside's below which no wall is read.
BACK_WALL_MIN_CONTRAST = 2.0
#: The largest buffer, either way, read as a wall: drawn crops measure -8 to +13 px;
#: past this a reading is a cell front or a feature in the substrate, not the wall.
BACK_WALL_MAX_PX = 20

_RECORD_NAME = "back_wall.json"


class SideWall(NamedTuple):
    """One side wall's reading: how far the crop's side edge lies past the wall
    (negative: the crop stops inside the chamber), 0 when unmeasured."""

    buffer_px: float
    measured: bool
    contrast: float | None
    reason: str | None


class BackWall(NamedTuple):
    """One chamber's reading. ``buffer_px`` is how far the crop's closed edge
    lies past the back wall (negative: the crop stops short of it); 0 when
    ``measured`` is false, with ``reason`` saying why. ``left`` and ``right``
    are the side walls' readings."""

    buffer_px: float
    measured: bool
    contrast: float | None
    reason: str | None
    stabilised: bool = True
    left: SideWall | None = None
    right: SideWall | None = None


class ChamberWindow(NamedTuple):
    """Whole pixels of the crop past each wall, which the density disks leave
    out: ``top`` / ``bottom`` rows and ``left`` / ``right`` columns.
    All 0 is the whole crop, the rule before the walls were measured."""

    top: int
    bottom: int
    left: int
    right: int

    def clips(self) -> bool:
        """Whether any edge is cut."""
        return any(self)


class ChamberAnchor(NamedTuple):
    """Everything a depth needs from the crop: which edge opens, the crop's height
    and the back-wall buffer, all in pixels of the turned frame."""

    opening_side: str
    crop_height_px: float
    back_buffer_px: float
    wall_measured: bool


def back_wall_record_path(tiff_root: Path, config: Mapping[str, Any], pos_name: str) -> Path:
    """Where *pos_name*'s reading is cached: its image's ``meta/``, a chamber's
    file named for the chamber (two chambers of one image have their own crops).

    Args:
        tiff_root: The experiment's TIFF root (`_tiff_root`).
        config: The experiment's config.
        pos_name: The analysed position (a chamber's ``PosNN-kk`` too).
    """
    source = source_position(config, pos_name)
    if source != pos_name:
        # chamber-source-exempt: `source` is the resolved source image
        return tiff_root / source / "meta" / f"back_wall_{pos_name}.json"
    # chamber-source-exempt: a plain position is its own source
    return tiff_root / pos_name / "meta" / _RECORD_NAME


def _texture_profile(
    frames: list[Path],
    shifts: Any,
    first_frame: int,
    roi: tuple[int, int, int, int],
    rotation_deg: float,
) -> np.ndarray | None:
    """Per-row texture of *roi* (already widened), median over *frames*."""
    _x, _y, w, _h = roi
    rows: list[np.ndarray] = []
    for path in frames:
        image = _load_image(path)
        if image is None or image.ndim != 2:
            continue
        number = _frame_number_from_name(path)
        tx, ty = (
            _shift_for_frame(shifts, number, first_frame) if shifts else (0.0, 0.0)
        )
        cut = _apply_shift_and_crop(
            image.astype(np.float32), tx, ty, roi, rotation_deg=rotation_deg
        )
        cut = cut[:, w // 4 : 3 * w // 4]
        if cut.shape[0] < 3 or cut.shape[1] < 3:
            continue
        # Row-centred on purpose: a difference between rows r and r+1 sits on
        # their shared edge, so each row takes the mean of its two, and a
        # mirrored chamber reads the mirrored profile (no half-row bias between
        # the two orientations).
        down = np.abs(np.diff(cut, axis=0)).mean(axis=1)
        centred = np.empty(cut.shape[0], dtype=np.float64)
        centred[1:-1] = (down[:-1] + down[1:]) / 2.0
        centred[0], centred[-1] = down[0], down[-1]
        across = np.abs(np.diff(cut, axis=1)).mean(axis=1)
        rows.append(centred + across)
    if not rows:
        return None
    return np.median(np.asarray(rows), axis=0)


def _first_rise(texture: np.ndarray, start: int, step: int, stop: int, level: float) -> float | None:
    """Walking from *start* by *step* (never reaching *stop*), the fractional
    index where *texture* first rises to *level*; ``None`` when it never does."""
    k = start
    while k != stop:
        nxt = k + step
        if texture[nxt] >= level:
            rise = float(texture[nxt] - texture[k])
            frac = (level - float(texture[k])) / rise if rise > 0 else 1.0
            return k + step * frac
        k = nxt
    return None


def _column_texture_profile(
    frames: list[Path],
    shifts: Any,
    first_frame: int,
    roi: tuple[int, int, int, int],
    rotation_deg: float,
    opening_side: str,
) -> np.ndarray | None:
    """Per-column texture of *roi* (already widened across), over the back half
    of its rows, median over *frames*: `_texture_profile` turned a quarter."""
    _x, _y, _w, h = roi
    cols: list[np.ndarray] = []
    for path in frames:
        image = _load_image(path)
        if image is None or image.ndim != 2:
            continue
        number = _frame_number_from_name(path)
        tx, ty = (
            _shift_for_frame(shifts, number, first_frame) if shifts else (0.0, 0.0)
        )
        cut = _apply_shift_and_crop(
            image.astype(np.float32), tx, ty, roi, rotation_deg=rotation_deg
        )
        # The back half: a chamber empties from the mouth, and its level read
        # there would put the threshold in the substrate (the back wall's lesson).
        cut = cut[h // 2 :, :] if opening_side == "top" else cut[: h // 2, :]
        if cut.shape[0] < 3 or cut.shape[1] < 3:
            continue
        across = np.abs(np.diff(cut, axis=1)).mean(axis=0)
        centred = np.empty(cut.shape[1], dtype=np.float64)
        centred[1:-1] = (across[:-1] + across[1:]) / 2.0
        centred[0], centred[-1] = across[0], across[-1]
        down = np.abs(np.diff(cut, axis=0)).mean(axis=0)
        cols.append(centred + down)
    if not cols:
        return None
    return np.median(np.asarray(cols), axis=0)


def side_from_profile(
    texture: np.ndarray, *, side: str, crop_width_px: int, before: int, after: int
) -> SideWall:
    """Read one side wall's buffer from a per-column texture profile, as
    `wall_from_profile` reads the back wall: walking in from the substrate, the
    first column through the midpoint between the outside's level and the
    chamber's (its central half of columns), bounded by `BACK_WALL_MAX_PX`.

    Args:
        texture: The texture per column of the crop widened by *before* columns
            to its left and *after* to its right.
        side: ``"left"`` or ``"right"``.
        crop_width_px: The crop's width in columns.
        before: Columns read left of the crop.
        after: Columns read right of the crop.
    """
    w = int(crop_width_px)
    interior = float(np.median(texture[before + w // 4 : before + 3 * w // 4]))
    outside_cols = before if side == "left" else after
    if outside_cols < BACK_WALL_MIN_OUTSIDE_ROWS:
        return SideWall(0.0, False, None, f"too little image {side} of the crop")
    if side == "left":
        outside = float(np.median(texture[: before - before // 2]))
        start, step, stop = 0, 1, before + w // 2
    else:
        outside = float(np.median(texture[before + w + after // 2 :]))
        start, step, stop = texture.size - 1, -1, before + w // 2
    contrast = interior / outside if outside > 0 else float("inf")
    if not contrast >= BACK_WALL_MIN_CONTRAST:
        return SideWall(0.0, False, round(contrast, 2),
                        "the chamber's texture does not stand above the substrate's")
    edge = _first_rise(texture, start, step, stop, (interior + outside) / 2.0)
    if edge is None:
        return SideWall(0.0, False, round(contrast, 2), "no wall inside the window")
    wall = edge + 0.5 - before
    buffer = round(float(wall if side == "left" else w - wall), 2)
    if abs(buffer) > BACK_WALL_MAX_PX:
        return SideWall(0.0, False, round(contrast, 2),
                        f"a {side} wall {buffer:g} px from the crop edge is too far "
                        "for a wall")
    return SideWall(buffer, True, round(contrast, 2), None)


def wall_from_profile(
    texture: np.ndarray, *, opening_side: str, crop_height_px: int, before: int, after: int
) -> BackWall:
    """Read the back-wall buffer from a per-row texture profile.

    The walk starts in the substrate past the crop and moves toward the chamber,
    so the wall is the OUTERMOST row the cells reach: a hole in the cell layer
    further in cannot end it early. A reading past `BACK_WALL_MAX_UM`
    is not a wall (a chamber whose back has emptied reads its cell front) and is
    left unmeasured.

    Args:
        texture: The texture per row of the crop widened by *before* rows above
            and *after* rows below it.
        opening_side: ``"top"`` (the back wall is at the crop's bottom) or
            ``"bottom"`` (at its top).
        crop_height_px: The crop's height in rows.
        before: Rows read above the crop.
        after: Rows read below the crop.
    """
    h = int(crop_height_px)
    # The chamber's level from the crop's back quarter: a chamber empties from
    # the mouth, so its middle can hold a few cells while the back stays packed,
    # and a level read there put the threshold out in the substrate's halo.
    back_quarter = (
        texture[before + 3 * h // 4 : before + h] if opening_side == "top"
        else texture[before : before + h // 4]
    )
    interior = float(np.median(back_quarter))
    back_rows = after if opening_side == "top" else before
    if back_rows < BACK_WALL_MIN_OUTSIDE_ROWS:
        return BackWall(0.0, False, None, "too little image past the crop's closed edge")
    if opening_side == "top":
        outside_rows = texture[before + h + after // 2 :]
        start, step, stop = texture.size - 1, -1, before + h // 2
    else:
        outside_rows = texture[: before - before // 2]
        start, step, stop = 0, 1, before + h // 2
    outside = float(np.median(outside_rows))
    contrast = interior / outside if outside > 0 else float("inf")
    if not contrast >= BACK_WALL_MIN_CONTRAST:
        return BackWall(0.0, False, round(contrast, 2),
                        "the chamber's texture does not stand above the substrate's")
    edge = _first_rise(texture, start, step, stop, (interior + outside) / 2.0)
    if edge is None:
        return BackWall(0.0, False, round(contrast, 2), "no wall inside the window")
    wall = edge + 0.5 - before  # row centre -> edge coordinate, crop-relative
    buffer = round(float((h - wall) if opening_side == "top" else wall), 2)
    if buffer > BACK_WALL_MAX_PX:
        return BackWall(0.0, False, round(contrast, 2),
                        f"the cells end {buffer:g} px inside the crop's closed edge, "
                        "too far for a wall (an emptied back?)")
    if buffer < -BACK_WALL_MAX_PX:
        return BackWall(0.0, False, round(contrast, 2),
                        f"texture {-buffer:g} px past the crop's closed edge, too far "
                        "for a wall (something in the substrate?)")
    return BackWall(buffer, True, round(contrast, 2), None)


def _record_key(config: Mapping[str, Any], pos_name: str) -> dict[str, Any]:
    """What a reading depends on, apart from the TIFFs: the crop, the
    stabilisation rectangle, the turn and the method. The TIFFs are not in it, so
    a record still reads where the TIFFs have been moved away."""
    return {
        "method": BACK_WALL_METHOD,
        "frames": BACK_WALL_FRAMES,
        "margin_px": BACK_WALL_MARGIN_PX,
        "max_px": BACK_WALL_MAX_PX,
        "crop_rect": list(_crop_roi_from_config(config, pos_name) or ()),
        "stab_rect": list(_stab_rect_from_config(config, pos_name) or ()),
        "rotation_deg": float(_rotation_from_config(config, pos_name)),
    }


def _side_from_record(stored: Any) -> SideWall | None:
    if not isinstance(stored, dict):
        return None
    return SideWall(float(stored.get("buffer_px", 0.0)), bool(stored.get("measured")),
                    stored.get("contrast"), stored.get("reason"))


def _read_record(path: Path, key: Mapping[str, Any]) -> BackWall | None:
    try:
        stored = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(stored, dict) or stored.get("key") != key:
        return None
    sides = stored.get("sides") if isinstance(stored.get("sides"), dict) else {}
    return BackWall(float(stored.get("buffer_px", 0.0)), bool(stored.get("measured")),
                    stored.get("contrast"), stored.get("reason"),
                    bool(stored.get("stabilised", True)),
                    _side_from_record(sides.get("left")),
                    _side_from_record(sides.get("right")))


def _record_body(key: Mapping[str, Any], reading: BackWall) -> dict[str, Any]:
    body: dict[str, Any] = {"key": dict(key)}
    body.update({k: v for k, v in reading._asdict().items() if k not in ("left", "right")})
    body["sides"] = {
        name: (wall._asdict() if wall is not None else None)
        for name, wall in (("left", reading.left), ("right", reading.right))
    }
    return body


def _experiment_tiff_root(config: Mapping[str, Any]) -> Path | None:
    from friendchip.config.adapters import source_directory

    src = source_directory(config)
    return _tiff_root(config, Path(src)) if src else None


def cropped_positions(config: Mapping[str, Any]) -> list[str]:
    """Every position the config draws a crop for, sorted by name.

    Args:
        config: The experiment's config.
    """
    entries = _section(config, "crop_stabilisation").get("positions") or {}
    return sorted(str(p) for p in entries if _crop_roi_from_config(config, str(p)))


def anchor_record(anchor: ChamberAnchor | None) -> list[Any]:
    """An anchor as a stage's record holds it: ``[side, crop height]`` while the
    wall is unmeasured, exactly what a record held before the wall was measured,
    and ``[side, crop height, buffer]`` once it is, so a measured buffer (0
    included) reads every earlier record as stale and an unmeasured one does not.

    Args:
        anchor: The position's anchor (`chamber_anchor`); ``None`` = ``[]``.
    """
    if anchor is None:
        return []
    head = [anchor.opening_side, float(anchor.crop_height_px)]
    return [*head, float(anchor.back_buffer_px)] if anchor.wall_measured else head


def chamber_anchors_record(config: Mapping[str, Any]) -> dict[str, list[Any]]:
    """Every cropped position's MEASURED anchor (`anchor_record`), for a stage
    whose depths pool positions it does not list (partner_effect); empty while
    no wall is measured.

    Args:
        config: The experiment's config.
    """
    return {
        pos: anchor_record(anchor)
        for pos in cropped_positions(config)
        if (anchor := chamber_anchor(config, pos)) is not None and anchor.wall_measured
    }


def measure_back_walls(
    config: Mapping[str, Any], pos_names: Iterable[str] | None = None
) -> dict[str, BackWall]:
    """Measure each position's back wall where its record is missing or stale, and
    write the record. The RUN path's call, on the driver, before any depth is
    computed; every other reader (`chamber_anchor`) only reads the record. A
    ``--test`` run does not call it: a test writes only under ``Verifications/``.
    A reading taken before the stabilisation shifts existed is taken again once
    they do.

    Args:
        config: The experiment's config.
        pos_names: The analysed positions (a chamber's ``PosNN-kk`` too); ``None``
            measures every position with a crop (`cropped_positions`).
    """
    if pos_names is None:
        pos_names = cropped_positions(config)
    tiff_root = _experiment_tiff_root(config)
    readings: dict[str, BackWall] = {}
    if tiff_root is None:
        return readings
    for pos_name in pos_names:
        orient = _chamber_orientation(config, pos_name)
        roi = _crop_roi_from_config(config, pos_name)
        if orient is None or roi is None:
            continue
        key = _record_key(config, pos_name)
        path = back_wall_record_path(tiff_root, config, pos_name)
        reading = _read_record(path, key)
        if reading is not None and not reading.stabilised and (
            _read_stab_shifts_cached(config, pos_name, tiff_root).shifts is not None
        ):
            reading = None  # read before the shifts existed: measure on them now
        if reading is None:
            reading = _measure(config, pos_name, tiff_root, orient[0], roi)
            if reading.reason != "no Phase frames":
                try:
                    save_json_atomic(path, _record_body(key, reading))
                except OSError as exc:
                    logger.warning("%s: back-wall reading not recorded (%s)", pos_name, exc)
            if reading.measured:
                logger.info("%s: the crop runs %.1f px past the back wall", pos_name,
                            reading.buffer_px)
            else:
                logger.warning(
                    "%s: back wall not found (%s); its depths take the crop's closed "
                    "edge as the wall", pos_name, reading.reason,
                )
            for name, wall in (("left", reading.left), ("right", reading.right)):
                if wall is not None and wall.measured:
                    logger.info("%s: the crop runs %.1f px past the %s wall",
                                pos_name, wall.buffer_px, name)
        readings[pos_name] = reading
    return readings


def _measure(
    config: Mapping[str, Any], pos_name: str, tiff_root: Path, opening_side: str,
    roi: tuple[int, int, int, int],
) -> BackWall:
    pos_dir = tiff_root / source_position(config, pos_name)
    phase_dir = _find_phase_channel_dir(pos_dir) if pos_dir.is_dir() else None
    files = _list_tiff_files(phase_dir) if phase_dir is not None else []
    if not files:
        return BackWall(0.0, False, None, "no Phase frames")
    first = _frame_number_from_name(files[0])
    pick = sorted({int(i) for i in np.linspace(0, len(files) - 1, BACK_WALL_FRAMES).round()})
    probe = _load_image(files[pick[0]])
    if probe is None or probe.ndim != 2:
        return BackWall(0.0, False, None, "Phase frame unreadable")
    height, width = probe.shape
    x, y, w, h = roi
    before = max(0, min(BACK_WALL_MARGIN_PX, int(y)))
    after = max(0, min(BACK_WALL_MARGIN_PX, int(height - (y + h))))
    shifts = _read_stab_shifts_cached(config, pos_name, tiff_root).shifts
    frames = [files[i] for i in pick]
    rotation = float(_rotation_from_config(config, pos_name))
    texture = _texture_profile(
        frames, shifts, first, (x, y - before, w, h + before + after), rotation,
    )
    if texture is None:
        return BackWall(0.0, False, None, "Phase frames unreadable")
    reading = wall_from_profile(
        texture, opening_side=opening_side, crop_height_px=h, before=before, after=after
    )._replace(stabilised=shifts is not None)
    left = max(0, min(BACK_WALL_MARGIN_PX, int(x)))
    right = max(0, min(BACK_WALL_MARGIN_PX, int(width - (x + w))))
    columns = _column_texture_profile(
        frames, shifts, first, (x - left, y, w + left + right, h), rotation, opening_side,
    )
    if columns is None:
        return reading
    return reading._replace(
        left=side_from_profile(
            columns, side="left", crop_width_px=w, before=left, after=right
        ),
        right=side_from_profile(
            columns, side="right", crop_width_px=w, before=left, after=right
        ),
    )


def chamber_anchor(config: Mapping[str, Any], pos_name: str) -> ChamberAnchor | None:
    """`_chamber_orientation` with the back-wall buffer: everything a reported
    depth needs (`scope._opening_depth_um`). ``None`` when the orientation is
    undecidable. Reads the record `measure_back_walls` wrote and never measures:
    without a current record the buffer is 0 and ``wall_measured`` false, which
    every record holding an anchor tells apart from a measured one.

    Args:
        config: The experiment's config.
        pos_name: The analysed position.
    """
    orient = _chamber_orientation(config, pos_name)
    if orient is None:
        return None
    side, height = orient
    tiff_root = _experiment_tiff_root(config)
    reading = (
        _read_record(back_wall_record_path(tiff_root, config, pos_name),
                     _record_key(config, pos_name))
        if tiff_root is not None else None
    )
    if reading is None or not reading.measured:
        return ChamberAnchor(side, float(height), 0.0, False)
    return ChamberAnchor(side, float(height), float(reading.buffer_px), True)


def _margin_px(wall: BackWall | SideWall | None) -> int:
    """A measured margin past a wall in whole pixels: a pixel is left out when
    its centre lies past the wall. A crop that stops inside the chamber clips
    nothing."""
    if wall is None or not wall.measured or wall.buffer_px <= 0:
        return 0
    return int(np.floor(float(wall.buffer_px) + 0.5))


def chamber_window(config: Mapping[str, Any], pos_name: str) -> ChamberWindow:
    """The pixels of *pos_name*'s crop past its back and side walls, which the
    density disks leave out. Reads the record `measure_back_walls`
    wrote and never measures; with no current record, an undecidable
    orientation or no measured margin, the whole crop (all 0). The opening side
    is never clipped.

    Args:
        config: The experiment's config.
        pos_name: The analysed position (a chamber's ``PosNN-kk`` too).
    """
    whole = ChamberWindow(0, 0, 0, 0)
    orient = _chamber_orientation(config, pos_name)
    tiff_root = _experiment_tiff_root(config)
    if orient is None or tiff_root is None:
        return whole
    reading = _read_record(back_wall_record_path(tiff_root, config, pos_name),
                           _record_key(config, pos_name))
    if reading is None:
        return whole
    back = _margin_px(reading)
    return ChamberWindow(
        top=back if orient[0] == "bottom" else 0,
        bottom=back if orient[0] == "top" else 0,
        left=_margin_px(reading.left),
        right=_margin_px(reading.right),
    )


def chamber_frames(
    config: Mapping[str, Any], positions: Iterable[int]
) -> dict[int, ChamberFrame]:
    """``{position: (chamber bounds, frame shape)}`` where the crop runs past a wall.

    The window is the walls' record (`chamber_window`; never measured here), the
    frame the crop's size, which is the frame every mask and centroid of the
    position is in. A position with no measured margin, or no crop, is left out:
    every reader keeps all its rows (`rows_outside_chamber`).

    Args:
        config: The experiment's config.
        positions: Position numbers (a chamber's too, `position_name`).
    """
    from friendchip.io.names import position_name

    frames: dict[int, ChamberFrame] = {}
    for pos in positions:
        name = position_name(int(pos))
        window = tuple(chamber_window(config, name))
        roi = _crop_roi_from_config(config, name)
        if not any(window) or roi is None:
            continue
        shape = (int(roi[3]), int(roi[2]))
        frames[int(pos)] = (chamber_bounds(window, shape), shape)
    return frames


def walls_recorded(config: Mapping[str, Any], pos_name: str) -> bool:
    """Whether *pos_name* has a current walls' record, which `chamber_window`
    reads: without one its window is the whole crop because nobody measured,
    not because the crop holds no margin.

    Args:
        config: The experiment's config.
        pos_name: The analysed position (a chamber's ``PosNN-kk`` too).
    """
    tiff_root = _experiment_tiff_root(config)
    if _chamber_orientation(config, pos_name) is None or tiff_root is None:
        return False
    return _read_record(back_wall_record_path(tiff_root, config, pos_name),
                        _record_key(config, pos_name)) is not None
