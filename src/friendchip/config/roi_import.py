"""Read crop/stabilisation rectangles out of a file another tool wrote.

The rectangles are the one thing in an experiment nothing can regenerate, and
three generations of tooling have written them in three shapes:

* a FriendChip config — ``crop_stabilisation.positions.PosNN.{cropping_rect,
  stabilization_rect}``;
* the old Microfluidics-analyses pipeline's ``crop_stab_config.json`` — the same
  per-position keys under a bare ``positions`` map;
* the old pipeline's / the Applet's ``config.json`` — ``PosNN: {stabilization,
  cropping}`` at the top level, beside a ``__frame_range__`` entry.

All three are ``[x0, y0, x1, y1]`` in raw-frame pixels of the same 1024×1024
export, so the numbers transfer without conversion (measured on one experiment:
the old pipeline's rects and the hand-drawn FriendChip ones agree within 5 px on
every position). What differs is only the spelling, which is why this
module exists: the webapp's Crop/Stab tab could previously only *draw* a rect,
so a chip whose rects existed in any other file cost twenty hand-draws.

This module reads and normalises; it validates nothing about the experiment.
The [INV-06] overlap check and the "does this position exist on disk" question
belong to the endpoint that turns the result into proposals.
"""

# The 5 px agreement was measured 2026-08-30 on 20260528 (Abhishek's rects).

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from friendchip.io.names import chamber_parts, parse_position_index, position_name

__all__ = [
    "RoiImport",
    "normalise_position_name",
    "read_roi_file",
    "rect_outside_frame",
]

_POS_RE = re.compile(r"^(?:pos(?:ition)?)?[\s_-]*0*(\d+)$", re.IGNORECASE)


def normalise_position_name(name: object) -> str | None:
    """``Pos1`` / ``Position001`` / ``pos_07`` / ``7`` → ``Pos01``-style, else None.

    Args:
        name: A position key as another tool spelled it: a string (case-insensitive
            ``pos``/``position`` prefix optional) or a positive int. Zero, a
            negative number, a bool or anything else gives ``None``.
    """
    if isinstance(name, int) and not isinstance(name, bool):
        return position_name(name) if name > 0 else None
    if not isinstance(name, str):
        return None
    if re.fullmatch(r"(?i)(pos(ition)?)?\s*\d+-\d+", name.strip()):
        # A chamber's name (``Pos04-02``): the whole name, or none.
        chamber = parse_position_index(name.strip())
        return position_name(chamber) if chamber_parts(chamber) is not None else None
    match = _POS_RE.match(name.strip())
    if not match:
        return None
    number = int(match.group(1))
    return position_name(number) if number > 0 else None


def rect_outside_frame(
    rect: list[int], bounds: tuple[int, int], rotation_deg: float = 0.0
) -> bool:
    """True when ``[left, top, right, bottom]`` is not inside the frame.

    The frame is given as ``(height, width)``. With a ``rotation_deg`` (the
    image's turn, `friendchip.image.rotation`), the rect is in the turned frame
    and must also stay off the corners the turn leaves empty
    (`rect_leaves_source`).

    THE bounds test: the webapp's doors and the stages that apply the rect both
    ask it (`CropStabBoundsHaveOneDefinitionTests`). Numpy slicing
    truncates silently (``_helpers.imaging``), so a rect reaching past the frame
    gives a smaller crop with no error. ``coerce_rect`` already
    refuses a negative origin or an empty rect on the way in; a hand-edited
    config reaches a stage without it, so those are checked here too.

    Args:
        rect: ``[left, top, right, bottom]`` in raw-frame pixels, right and bottom
            exclusive.
        bounds: The raw frame's ``(height, width)`` in pixels.
        rotation_deg: The image's turn in degrees; 0 for none.
    """
    height, width = bounds
    if (
        rect[0] < 0
        or rect[1] < 0
        or rect[2] <= rect[0]
        or rect[3] <= rect[1]
        or rect[2] > width
        or rect[3] > height
    ):
        return True
    if not rotation_deg:
        return False
    from friendchip.image.rotation import rect_leaves_source

    return rect_leaves_source(rect, rotation_deg, bounds)


def coerce_rect(
    raw: object, bounds: tuple[int, int] | None = None
) -> list[int] | None:
    """Four numbers → ``[left, top, right, bottom]`` ints, or None if not a rect.

    The ONE geometry policy for a crop/stabilisation rectangle, for both doors a
    rectangle comes in by — an imported file and the webapp's Crop tab save —
    which each carried a copy. Corners in either order, rounded to
    whole pixels; negative coordinates and empty rectangles are refused. Every
    reader (``_helpers.scope._stab_rect_from_config``) relies on this having
    run: it does ``int(v)`` with no reordering. Overlap between a position's two
    rectangles ([INV-06]) is the save endpoint's question, not this one's.
    ``bounds=(height, width)`` adds the upper bound: a rect reaching past the
    frame is refused. Without it nothing is known about the frame and nothing
    is checked.
    """
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        return None
    try:
        values = [int(round(float(v))) for v in raw]
    except (TypeError, ValueError):
        return None
    x0, y0, x1, y1 = values
    left, right = min(x0, x1), max(x0, x1)
    top, bottom = min(y0, y1), max(y0, y1)
    if left < 0 or top < 0 or right <= left or bottom <= top:
        return None
    rect = [left, top, right, bottom]
    if bounds is not None and rect_outside_frame(rect, bounds):
        return None
    return rect


@dataclass
class RoiImport:
    """What a rect file held, in FriendChip's own spelling."""

    source: Path
    format: str  # "friendchip" | "crop_stab_config" | "old_pipeline"
    rects: dict[str, dict[str, list[int]]] = field(default_factory=dict)
    skipped: list[dict[str, str]] = field(default_factory=list)
    #: A FriendChip config's per-image turn, ``crop_stabilisation.image_rotation_deg``:
    #: its rects are in the turned frames; the older spellings never turn.
    rotations: dict[str, float] = field(default_factory=dict)

    def rotation_of(self, name: str) -> float:
        """The turn the file's rects for ``name`` were drawn under (a chamber: its image's).

        Args:
            name: A position or chamber name as `normalise_position_name` gives it.
        """
        parts = chamber_parts(parse_position_index(name))
        image = position_name(parts[0]) if parts is not None else name
        return self.rotations.get(image, 0.0)


def _entry_rects(entry: object) -> tuple[list[int] | None, list[int] | None, str | None]:
    """(crop, stab, reason) for one position's record in any of the three spellings."""
    if not isinstance(entry, Mapping):
        return None, None, "not a mapping"
    crop_raw = entry.get("cropping_rect", entry.get("cropping"))
    stab_raw = entry.get("stabilization_rect", entry.get("stabilization"))
    crop, stab = coerce_rect(crop_raw), coerce_rect(stab_raw)
    if crop is None and stab is None:
        return None, None, "no rectangle"
    if crop is None:
        return None, stab, "cropping rectangle missing or malformed"
    if stab is None:
        return crop, None, "stabilisation rectangle missing or malformed"
    return crop, stab, None


def _detect(data: Mapping[str, Any]) -> tuple[str, Mapping[str, Any]]:
    """Name the spelling and return the per-position map."""
    crop_stab = data.get("crop_stabilisation")
    if isinstance(crop_stab, Mapping) and isinstance(crop_stab.get("positions"), Mapping):
        return "friendchip", crop_stab["positions"]
    positions = data.get("positions")
    if isinstance(positions, Mapping) and positions:
        return "crop_stab_config", positions
    per_position = {
        k: v for k, v in data.items() if normalise_position_name(k) is not None
    }
    if per_position:
        return "old_pipeline", per_position
    raise ValueError(
        "No crop/stabilisation rectangles found: expected a FriendChip config "
        "(crop_stabilisation.positions), a crop_stab_config.json (positions), or an "
        "old-pipeline config.json (PosNN: {stabilization, cropping})"
    )


def read_roi_file(path: str | Path) -> RoiImport:
    """Parse *path* into a :class:`RoiImport`.

    Raises ``FileNotFoundError`` / ``ValueError`` for a missing, unreadable or
    unrecognised file; a position with an unusable rect is *skipped with a
    reason*, never dropped silently.

    Args:
        path: The JSON file to read (``~`` is expanded): a FriendChip config, a
            legacy ``crop_stab_config.json`` or an Applet ``config.json``, told
            apart by their keys. Nothing is written.
    """
    source = Path(path).expanduser()
    if not source.is_file():
        raise FileNotFoundError(f"No such file: {source}")
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Could not read {source.name} as JSON: {exc}") from exc
    if not isinstance(data, Mapping):
        raise ValueError(f"{source.name} is not a JSON object")

    fmt, per_position = _detect(data)
    result = RoiImport(source=source, format=fmt)
    if fmt == "friendchip":
        from friendchip.image.rotation import ROTATION_KEY, rotation_refusal

        turns = data["crop_stabilisation"].get(ROTATION_KEY)
        for raw_name, angle in (turns.items() if isinstance(turns, Mapping) else ()):
            name = normalise_position_name(raw_name)
            if name is not None and rotation_refusal(angle) is None and angle:
                result.rotations[name] = float(angle)
    for raw_name, entry in per_position.items():
        name = normalise_position_name(raw_name)
        if name is None:
            continue  # `__frame_range__` and friends
        crop, stab, reason = _entry_rects(entry)
        if reason is not None:
            result.skipped.append({"name": name, "reason": reason})
            continue
        assert crop is not None and stab is not None
        result.rects[name] = {"cropping_rect": crop, "stabilization_rect": stab}
    return result
