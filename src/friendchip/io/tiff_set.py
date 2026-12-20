"""A folder of TIFFs read as one raw recording, beside ``.lif`` and ``.nd2``.

``friendchip import-tiffs`` maps file names to position, channel and frame
(`plan_tiff_set`) and writes the mapping as ``<name>.tiffset`` in the experiment
folder. That file is then a raw source like any other: `open_raw_image` opens it
as an image object with scenes, channels and frames, so the export, its resume,
its verification and the webapp's scan read it with the code they already have,
and one writer still owns ``Tiff/``.

The TIFFs themselves are only ever read. A ``.tiffset`` names them relative to its
own folder when they lie inside it, and by absolute path otherwise.
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import json
import math
import os
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np

from friendchip.image.channels import NamingInputs, is_phase_channel
from friendchip.io.discovery import TIFF_SET_SUFFIX
from friendchip.io.names import CHAMBER_NUMBER_OFFSET, position_name
from friendchip.io.tempnames import is_temp_name

TIFF_SET_SCHEMA = 1

#: What a name pattern may hold between braces, and what each part matches.
PATTERN_FIELDS = {
    "pos": r"[^/]+?",
    "channel": r"[^/]+?",
    "frame": r"\d+",
    "z": r"\d+",
    "any": r"[^/]*?",
}
#: Patterns tried when none is given, the more specific first. Only one that gives
#: every file its own place is suggested.
KNOWN_PATTERNS = (
    "img_channel{channel}_position{pos}_time{frame}_z{z}",
    "{pos}/img_{frame}_{channel}_{z}",
    "{any}_w{channel}_s{pos}_t{frame}",
    "{any}_s{pos}_w{channel}_t{frame}",
    "{any}_s{pos}_t{frame}_w{channel}",
    "{any}xy{pos}c{channel}t{frame}",
    "{any}t{frame}xy{pos}c{channel}",
    "{pos}/{channel}/{any}{frame}",
    "{channel}/{pos}/{any}{frame}",
    "{pos}_{channel}_{frame}",
    "{pos}_t{frame}_{channel}",
    "{pos}/{channel}",
    "{pos}_{channel}",
    "{pos}",
)
_TIFF_EXT = re.compile(r"\.tiff?$", re.IGNORECASE)
#: How many names a message spells out before "and N more".
_SHOWN = 5
_PLANE_DTYPES = ("uint8", "uint16")


def _shown(items: Sequence[object]) -> str:
    extra = len(items) - _SHOWN
    return ", ".join(map(str, items[:_SHOWN])) + (
        f" and {extra} more" if extra > 0 else ""
    )


def _natural(text: str) -> list[tuple[int, int, str]]:
    return [
        (0, int(part), "") if part.isdigit() else (1, 0, part)
        for part in re.split(r"(\d+)", text)
        if part
    ]


# ── The pattern ───────────────────────────────────────────────────────────────


def compile_name_pattern(pattern: str) -> re.Pattern[str]:
    """The regular expression a name pattern stands for, over a path without its
    extension.

    Raises ``ValueError`` on an unknown part, an unmatched brace, two parts with nothing
    between them (unless one is ``{any}``), or no ``{pos}``, ``{channel}`` or
    ``{frame}``. A part used twice must hold the same text both times.

    Args:
        pattern: One TIFF's path relative to its folder, with ``{pos}``, ``{channel}``,
            ``{frame}``, ``{z}`` and ``{any}``, such as
            ``{pos}/{channel}/t{frame}.tif``. A trailing ``.tif`` is optional.
    """
    text = _TIFF_EXT.sub("", pattern.strip().replace("\\", "/")).removeprefix("./")
    out: list[str] = []
    seen: set[str] = set()
    previous: str | None = None
    for piece in re.split(r"(\{[^{}]*\})", text):
        if not piece:
            continue
        if not (piece.startswith("{") and piece.endswith("}")):
            if "{" in piece or "}" in piece:
                raise ValueError(f"the pattern has an unmatched brace: {pattern}")
            out.append(re.escape(piece))
            previous = None
            continue
        name = piece[1:-1]
        if name not in PATTERN_FIELDS:
            parts = ", ".join(f"{{{f}}}" for f in PATTERN_FIELDS)
            raise ValueError(f"{piece} is not a part of a pattern; use {parts}")
        if previous is not None and "any" not in (previous, name):
            raise ValueError(
                f"{{{previous}}}{piece} has nothing between its two parts, so a name "
                "cannot be split between them"
            )
        if name == "any":
            out.append(PATTERN_FIELDS[name])
        elif name in seen:
            out.append(f"(?P={name})")
        else:
            out.append(f"(?P<{name}>{PATTERN_FIELDS[name]})")
            seen.add(name)
        previous = name
    if not seen & {"pos", "channel", "frame"}:
        raise ValueError(
            f"the pattern names no {{pos}}, {{channel}} or {{frame}}: {pattern}"
        )
    return re.compile("".join(out))


def list_tiffs(folder: Path) -> list[str]:
    """Every TIFF under a folder, as sorted paths relative to it (``/`` between parts).

    Args:
        folder: The folder to search, subfolders included. Hidden files and folders
            and half-written files are left out.
    """
    found: list[str] = []
    for here, dirs, names in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        rel = Path(here).relative_to(folder)
        found.extend(
            (rel / n).as_posix()
            for n in names
            # By name alone: a stat per file is minutes over a network share.
            if _TIFF_EXT.search(n) and not n.startswith(".") and not is_temp_name(n)
        )
    return sorted(found, key=_natural)


def suggest_patterns(names: Sequence[str], *, stacked: bool = False) -> list[str]:
    """The known patterns that give every one of these files a place of its own.

    Args:
        names: The TIFFs' paths relative to their folder (`list_tiffs`).
        stacked: Whether each file holds several images, so its name says no frame.
    """
    good: list[str] = []
    stems = [_TIFF_EXT.sub("", n) for n in names]
    for pattern in KNOWN_PATTERNS:
        regex = compile_name_pattern(pattern)
        if stacked == ("frame" in regex.groupindex):
            continue
        places = set()
        for stem in stems:
            match = regex.fullmatch(stem)
            if match is None:
                break
            places.add(tuple(sorted(match.groupdict().items())))
        else:
            if stems and len(places) == len(stems):
                good.append(f"{pattern}.tif")
    return good


# ── What one file holds ───────────────────────────────────────────────────────


@dataclass(frozen=True)
class TiffLayout:
    """One TIFF's planes: how many frames and channels, and what it says of itself."""

    height: int
    width: int
    dtype: str
    #: ``(letter, length)`` of every axis longer than 1 but Y and X, in file order.
    leading: tuple[tuple[str, int], ...]
    channel_names: tuple[str, ...] = ()
    pixel_size_um: float | None = None
    interval_min: float | None = None
    #: The ISO acquisition time of each frame, when every one is recorded.
    times: tuple[str, ...] = ()


_LENGTH_UM = {
    "µm": 1.0,
    "μm": 1.0,
    "um": 1.0,
    "micron": 1.0,
    "microns": 1.0,
    "\\u00B5m": 1.0,
    "nm": 1e-3,
    "mm": 1e3,
}
_TIME_MIN = {"s": 1 / 60, "sec": 1 / 60, "ms": 1 / 60000, "min": 1.0, "h": 60.0}


def _ome_facts(xml: str) -> dict[str, Any]:
    """Pixel size, interval, channel names and frame times of an OME-TIFF's first image."""
    import datetime as dt
    import xml.etree.ElementTree as ET

    root = ET.fromstring(xml)
    ns = root.tag.partition("}")[0] + "}" if root.tag.startswith("{") else ""
    image = root.find(f"{ns}Image")
    pixels = image.find(f"{ns}Pixels") if image is not None else None
    if image is None or pixels is None:
        return {}
    out: dict[str, Any] = {}
    size = pixels.get("PhysicalSizeX")
    unit = _LENGTH_UM.get(pixels.get("PhysicalSizeXUnit", "µm"))
    if size and unit and float(size) > 0:
        out["pixel_size_um"] = float(size) * unit
    step = pixels.get("TimeIncrement")
    unit = _TIME_MIN.get(pixels.get("TimeIncrementUnit", "s"))
    if step and unit and float(step) > 0:
        out["interval_min"] = float(step) * unit
    names = [c.get("Name") or "" for c in pixels.findall(f"{ns}Channel")]
    if names and all(names) and len(set(names)) == len(names):
        out["channel_names"] = tuple(names)
    started = image.findtext(f"{ns}AcquisitionDate")
    deltas: dict[int, float] = {}
    for plane in pixels.findall(f"{ns}Plane"):
        unit = _TIME_MIN.get(plane.get("DeltaTUnit", "s"))
        if plane.get("TheC", "0") == "0" and plane.get("DeltaT") and unit:
            deltas[int(plane.get("TheT", "0"))] = float(plane.get("DeltaT", "0")) * unit
    n_frames = int(pixels.get("SizeT", "1"))
    if started and n_frames > 1 and sorted(deltas) == list(range(n_frames)):
        zero = dt.datetime.fromisoformat(started.strip().replace("Z", "+00:00"))
        out["times"] = tuple(
            (zero + dt.timedelta(minutes=deltas[t])).isoformat(timespec="milliseconds")
            for t in range(n_frames)
        )
    return out


def _imagej_facts(tif: Any) -> dict[str, Any]:
    """Pixel size and interval ImageJ / Fiji saved in a TIFF."""
    meta = tif.imagej_metadata or {}
    out: dict[str, Any] = {}
    unit = _LENGTH_UM.get(str(meta.get("unit") or "").strip())
    tag = tif.pages[0].tags.get("XResolution")
    if unit and tag is not None:
        pixels, per = tag.value
        if pixels and per:
            out["pixel_size_um"] = per / pixels * unit
    step = meta.get("finterval")
    scale = _TIME_MIN.get(str(meta.get("tunit") or "s").strip())
    if step and scale and float(step) > 0:
        out["interval_min"] = float(step) * scale
    return out


def _open_series(path: Path) -> tuple[Any, Any]:
    """``(TiffFile, its one image series)``; the caller closes the file.

    Only the planes in THIS file: an OME-TIFF that is one of a set describes the
    whole set, and read as such every file would repeat every plane.
    """
    import tifffile

    tif = tifffile.TiffFile(path, _multifile=False)
    try:
        if tif.series and getattr(tif.series[0], "is_multifile", False):
            tif.close()
            tif = tifffile.TiffFile(path, _multifile=False, is_ome=False)
        if len(tif.series) != 1:
            raise ValueError(
                f"{path.name} holds {len(tif.series)} separate image series; export "
                "one file per position"
            )
        return tif, tif.series[0]
    except BaseException:
        tif.close()
        raise


def read_tiff_layout(path: Path) -> TiffLayout:
    """What one TIFF holds, from its headers (no pixel is read).

    Args:
        path: The TIFF. Raises ``ValueError`` naming it when it is a colour image, a
            z-stack, or not 8- or 16-bit whole numbers.
    """
    tif, series = _open_series(path)
    try:
        sizes = [(a, int(n)) for a, n in zip(series.axes, series.shape, strict=True)]
        named = dict(sizes)
        if "S" in named and named["S"] > 1:
            raise ValueError(f"{path.name} is a colour image, not one channel's counts")
        if named.get("Z", 1) > 1:
            raise ValueError(
                f"{path.name} is a z-stack of {named['Z']} slices; give one slice"
            )
        if "Y" not in named or "X" not in named:
            raise ValueError(f"{path.name} holds no 2D image (axes {series.axes})")
        dtype = np.dtype(series.dtype).newbyteorder("=").name
        if dtype not in _PLANE_DTYPES:
            raise ValueError(
                f"{path.name} holds {dtype} values; save it as 16-bit whole numbers"
            )
        facts: dict[str, Any] = {}
        # The images are readable whatever their metadata says: an unreadable note
        # about itself leaves the size and interval to the user, who is asked.
        with contextlib.suppress(Exception):
            if tif.is_ome and tif.ome_metadata:
                facts = _ome_facts(tif.ome_metadata)
            elif tif.is_imagej:
                facts = _imagej_facts(tif)
        return TiffLayout(
            height=named["Y"],
            width=named["X"],
            dtype=dtype,
            leading=tuple((a, n) for a, n in sizes if a not in "YX" and n > 1),
            **facts,
        )
    finally:
        tif.close()


def read_tiff_planes(path: Path, planes: Sequence[Mapping[str, int]]) -> np.ndarray:
    """Some 2D planes of one TIFF, stacked in the order asked.

    Args:
        path: The TIFF.
        planes: For each plane, its index along every axis longer than 1 except Y and X
            (``{"T": 4, "C": 0}``); ``{}`` for a one-image file.
    """
    tif, series = _open_series(path)
    try:
        axes = [(a, int(n)) for a, n in zip(series.axes, series.shape, strict=True)]
        lead = [(a, n) for a, n in axes if a not in "YX"]
        in_order = [a for a, n in axes if n > 1 or a in "YX"][-2:] == ["Y", "X"]
        n_planes = math.prod(n for _a, n in lead)
        pages = series.pages
        whole: np.ndarray | None = None
        if in_order and series.dataoffset is not None:
            # One uncompressed block (an ImageJ stack may have a single page header
            # for thousands of planes): map it, so a plane costs its own bytes.
            whole = np.memmap(
                path,
                mode="r",
                dtype=np.dtype(tif.byteorder + series.dtype.char),
                offset=series.dataoffset,
                shape=tuple(n for _a, n in axes),
            )
        elif not in_order or len(pages) != n_planes:
            whole = series.asarray()
        out = []
        for wanted in planes:
            index = [int(wanted.get(a, 0)) for a, _n in lead]
            if whole is not None:
                at = iter(index)
                key = tuple(slice(None) if a in "YX" else next(at) for a, _n in axes)
                plane = np.asarray(whole[key])
                if [a for a, _n in axes if a in "YX"] == ["X", "Y"]:
                    plane = plane.T
            else:
                flat = (
                    int(np.ravel_multi_index(index, [n for _a, n in lead]))
                    if lead
                    else 0
                )
                plane = pages[flat].asarray()
            out.append(plane.reshape(plane.shape[-2:]) if plane.ndim > 2 else plane)
        stacked = np.stack(out)
        return stacked.astype(stacked.dtype.newbyteorder("="), copy=False)
    finally:
        tif.close()


# ── The plan ──────────────────────────────────────────────────────────────────


@dataclass
class PlannedPosition:
    """One position of a TIFF set: where each channel's frames are."""

    number: int
    token: str
    height: int = 0
    width: int = 0
    dtype: str = "uint16"
    last_frame: int = 0
    #: ``{raw channel: [[first frame, frames, file, channel index or None, axis], …]}``
    files: dict[str, list[list[Any]]] = field(default_factory=dict)
    times: list[str] = field(default_factory=list)

    def frames(self, channel: str) -> set[int]:
        """The frames one channel has an image for, as exported frame numbers.

        Args:
            channel: The channel as the file names spell it.
        """
        return {
            f
            for first, n, *_rest in self.files.get(channel, ())
            for f in range(first, first + n)
        }


@dataclass
class TiffSetPlan:
    """What a folder and a pattern come to, before anything is written."""

    folder: Path
    pattern: str
    n_files: int = 0
    positions: list[PlannedPosition] = field(default_factory=list)
    #: Raw channel -> the name it is exported under, or None (nobody named it).
    channels: dict[str, str | None] = field(default_factory=dict)
    pixel_size_um: float | None = None
    interval_min: float | None = None
    frame_note: str = ""
    notes: list[str] = field(default_factory=list)
    #: Why nothing may be written; empty when the import can go ahead.
    problems: list[str] = field(default_factory=list)
    #: Names, and the size and time of every file opened: a changed source re-exports.
    content: str = ""

    @property
    def first_frame(self) -> int:
        return min(
            (min(p.frames(c)) for p in self.positions for c in p.files), default=1
        )

    @property
    def last_frame(self) -> int:
        return max((p.last_frame for p in self.positions), default=1)


def _number_positions(tokens: Iterable[str]) -> dict[str, int]:
    """``{position text: number}``: the number in the text when every text has its own,
    else 1, 2, 3 in natural order. Numbers that start at 0 all move up by one."""
    order = sorted(set(tokens), key=_natural)
    found = [re.findall(r"\d+", t) for t in order]
    numbers = [int(f[-1]) for f in found if f]
    if len(numbers) == len(order) == len(set(numbers)):
        shift = 1 if 0 in numbers else 0
        return {t: n + shift for t, n in zip(order, numbers, strict=True)}
    return {t: i for i, t in enumerate(order, 1)}


def _frame_rule(numbers: set[int]) -> tuple[int, int, str]:
    """``(subtract, step, what to tell the user)`` from file number to frame number.

    Numbers already counting frames are kept, so a movie cut at frame 200 stays at
    200. Numbers from 0 move up by one; numbers with a common step (a time in
    minutes, every other frame kept) become 1, 2, 3.
    """
    lo, hi = min(numbers), max(numbers)
    step = math.gcd(*(n - lo for n in numbers)) or 1
    if step > 1:
        return (
            lo - step,
            step,
            (
                f"the numbers step by {step} ({lo}, {lo + step}, … {hi}); they become frames "
                f"1 to {(hi - lo) // step + 1}"
            ),
        )
    if lo == 0:
        return -1, 1, f"the numbers start at 0; they become frames 1 to {hi + 1}"
    return 0, 1, f"frames {lo} to {hi}, as numbered in the names"


def _layout_axes(
    name: str, layout: TiffLayout, *, has_frame: bool, has_channel: bool
) -> tuple[tuple[str, int] | None, int]:
    """``((time axis, frames) or None, channels)`` of one file under the pattern,
    or a ``ValueError`` saying which part of the pattern disagrees with the file."""
    time: tuple[str, int] | None = None
    n_channels = 1
    for letter, n in layout.leading:
        if letter == "C":
            if has_channel:
                raise ValueError(
                    f"{name} holds {n} channels, but the pattern takes the channel from "
                    "the name: leave {channel} out"
                )
            n_channels = n
        elif time is None:
            time = (letter, n)  # a plain stack names no axis: its images are the frames
        else:
            raise ValueError(
                f"{name} holds {n} images along an axis nothing names ({letter})"
            )
    if has_frame and time is not None:
        raise ValueError(
            f"{name} holds {time[1]} images, but the pattern takes the frame from the "
            "name: leave {frame} out if each file is a whole timelapse"
        )
    if not has_frame and time is None:
        raise ValueError(
            f"{name} holds one image, so its name must say which {{frame}} it is"
        )
    return time, n_channels


def _one_value(
    values: Iterable[float | None], what: str, notes: list[str]
) -> float | None:
    """The one value the files agree on (to 0.1%), or None and a note when they differ."""
    known = [v for v in values if v]
    if not known:
        return None
    if max(known) > min(known) * 1.001:
        notes.append(
            f"the files disagree on the {what} ({min(known):g} to {max(known):g})"
        )
        return None
    return round(known[0], 6)


def plan_tiff_set(
    folder: Path,
    pattern: str,
    *,
    naming: NamingInputs | None = None,
    leave_out: Sequence[str] = (),
) -> TiffSetPlan:
    """Map a folder of TIFFs to positions, channels and frames. Nothing is written.

    Headers are read (one file at each end of a channel, every file when each is a
    whole timelapse), pixels are not.

    Args:
        folder: The folder holding the TIFFs.
        pattern: How a file's path inside the folder is spelled
            (`compile_name_pattern`); a malformed one raises ``ValueError``.
        naming: How a channel in the names becomes the name it is exported under;
            ``None`` names only a phase-contrast channel.
        leave_out: Positions (``Pos03`` or as the names spell them) and channels (as
            the names spell them) to leave out of the import.
    """
    regex = compile_name_pattern(pattern)
    plan = TiffSetPlan(folder=folder, pattern=pattern)
    names = list_tiffs(folder)
    if not names:
        plan.problems.append(f"no .tif or .tiff file under {folder}")
        return plan
    matched: list[tuple[str, dict[str, str]]] = []
    unmatched: list[str] = []
    for name in names:
        match = regex.fullmatch(_TIFF_EXT.sub("", name))
        if match:
            matched.append((name, match.groupdict()))
        else:
            unmatched.append(name)
    if not matched:
        plan.problems.append(
            f"no file matches {pattern}; the first names are {_shown(names)}"
        )
        return plan
    if unmatched:
        plan.notes.append(
            f"{len(unmatched)} file(s) do not match and are left out: {_shown(unmatched)}"
        )
    has_frame, has_channel = "frame" in regex.groupindex, "channel" in regex.groupindex
    slices = {int(parts["z"]) for _n, parts in matched if "z" in parts}
    if len(slices) > 1:
        plan.problems.append(
            f"the files hold {len(slices)} z slices ({{z}} from {min(slices)} to "
            f"{max(slices)}); give one slice per frame"
        )
        return plan

    numbers = _number_positions(parts.get("pos", "") for _n, parts in matched)
    dropped = {t.strip() for t in leave_out}
    unused = (
        dropped
        - {p.get("channel", "") for _n, p in matched}
        - set(numbers)
        - {position_name(n) for n in numbers.values()}
    )
    by_place: dict[str, dict[str, list[tuple[int | None, str]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for name, parts in matched:
        token, channel = parts.get("pos", ""), parts.get("channel", "")
        if (
            token in dropped
            or position_name(numbers[token]) in dropped
            or channel in dropped
        ):
            continue
        by_place[token][channel].append(
            (int(parts["frame"]) if has_frame else None, name)
        )
        plan.n_files += 1
    if max(numbers.values()) >= CHAMBER_NUMBER_OFFSET:
        plan.problems.append(
            f"position numbers must stay below {CHAMBER_NUMBER_OFFSET}; "
            f"{max(numbers, key=lambda t: numbers[t])} does not"
        )
    digest = hashlib.sha256(json.dumps(names).encode())
    subtract, step = 0, 1
    if has_frame:
        counted = {
            f
            for p in by_place.values()
            for c in p.values()
            for f, _n in c
            if f is not None
        }
        if counted:
            subtract, step, plan.frame_note = _frame_rule(counted)

    sizes: list[TiffLayout] = []
    for token in sorted(by_place, key=lambda t: numbers[t]):
        here = PlannedPosition(number=numbers[token], token=token)
        shapes: dict[tuple[int, int, str], str] = {}
        for channel, entries in sorted(
            by_place[token].items(), key=lambda kv: _natural(kv[0])
        ):
            entries.sort(key=lambda e: (e[0] or 0, e[1]))
            doubled = [
                f"{a[1]} and {b[1]}"
                for a, b in zip(entries, entries[1:], strict=False)
                if a[0] == b[0]
            ]
            if doubled:
                plan.problems.append(
                    f"{position_name(here.number)}: two files for one "
                    + ("frame" if has_frame else "channel")
                    + f": {_shown(doubled)}"
                )
                continue
            opened = (
                {entries[0][1]: None, entries[-1][1]: None}
                if has_frame
                else {name: None for _f, name in entries}
            )
            try:
                for name in opened:
                    path = folder / name
                    stat = path.stat()
                    digest.update(
                        f"{name}:{stat.st_size}:{int(stat.st_mtime)}".encode()
                    )
                    layout = read_tiff_layout(path)
                    time, n_channels = _layout_axes(
                        name, layout, has_frame=has_frame, has_channel=has_channel
                    )
                    sizes.append(layout)
                    shapes.setdefault((layout.height, layout.width, layout.dtype), name)
            except (OSError, ValueError) as exc:
                plan.problems.append(f"{position_name(here.number)}: {exc}")
                continue
            inside = (
                list(layout.channel_names)
                if len(layout.channel_names) == n_channels
                else [f"Channel{i}" for i in range(1, n_channels + 1)]
            )
            for c, raw in enumerate([channel] if has_channel else inside):
                if raw in dropped:
                    unused.discard(raw)
                    continue
                axis = time[0] if time else None
                at = c if n_channels > 1 else None
                here.files[raw] = [
                    [1, time[1], name, at, axis]
                    if time
                    else [((f or 0) - subtract) // step, 1, name, at, axis]
                    for f, name in entries
                ]
            if (
                time
                and layout.times
                and len(layout.times) == time[1]
                and not here.times
            ):
                here.times = list(layout.times)
        if len(shapes) > 1:
            plan.problems.append(
                f"{position_name(here.number)}: images of different sizes or bit depths: "
                + "; ".join(
                    f"{name} is {h} x {w}, {d}" for (h, w, d), name in shapes.items()
                )
            )
        if here.files and shapes:
            here.height, here.width, here.dtype = next(iter(shapes))
            plan.positions.append(here)

    plan.content = digest.hexdigest()
    raw_channels = sorted({c for p in plan.positions for c in p.files}, key=_natural)
    named = (naming or NamingInputs()).name(raw_channels)
    plan.channels = dict(zip(raw_channels, named.labels, strict=True))
    if unused:
        plan.problems.append(f"nothing to leave out is called {_shown(sorted(unused))}")
    _check_channels(plan, named.unresolved)
    _check_frames(plan)
    plan.pixel_size_um = _one_value(
        (s.pixel_size_um for s in sizes), "pixel size", plan.notes
    )
    plan.interval_min = _one_value(
        (s.interval_min for s in sizes), "frame interval", plan.notes
    )
    if any(s.dtype == "uint8" for s in sizes):
        plan.notes.append(
            "the images are 8-bit: fine for finding cells, but most cameras count in "
            "12 or 16 bits, so do not measure brightness on them"
        )
    return plan


def _check_channels(plan: TiffSetPlan, unresolved: Sequence[str]) -> None:
    """Refuse a channel nobody named or two sharing a name; name what is uneven."""
    if unresolved:
        plan.problems.append(
            "no name for channel "
            + "; ".join(unresolved)
            + ". Say what each one is, --channel <as in the file names>=<name>, or "
            "--leave-out it"
        )
    labels = [n for n in plan.channels.values() if n]
    if (
        plan.positions
        and not unresolved
        and not any(is_phase_channel(n) for n in labels)
    ):
        plan.notes.append(
            "no channel is phase contrast: cells are outlined on phase, and the drift of "
            "the image is measured on it"
        )
    for raw in plan.channels:
        lacking = [
            position_name(p.number) for p in plan.positions if raw not in p.files
        ]
        if lacking:
            plan.notes.append(
                f"{plan.channels[raw] or raw} has no image at {_shown(lacking)}: the export "
                "refuses such a position unless the sample sheet says the channel is absent"
            )


def _check_frames(plan: TiffSetPlan) -> None:
    """Set each position's last frame, and refuse one whose main channel has a gap.

    The main channel is phase contrast (else the one with most frames): the cells are
    followed on it, so a frame it lacks is a hole in the movie. Another channel may
    have fewer frames; those are exported as not acquired.
    """
    starts = [min(p.frames(c)) for p in plan.positions for c in p.files]
    first = min(starts, default=1)
    for pos in plan.positions:
        main = max(
            pos.files,
            key=lambda c: (
                is_phase_channel(plan.channels.get(c) or ""),
                len(pos.frames(c)),
            ),
        )
        have = pos.frames(main)
        pos.last_frame = max(have)
        missing = sorted(set(range(first, pos.last_frame + 1)) - have)
        where = (
            f"{position_name(pos.number)} ({pos.token})"
            if pos.token
            else position_name(pos.number)
        )
        if missing:
            plan.problems.append(
                f"{where}: {plan.channels.get(main) or main} has no image for frame "
                f"{_shown(missing)}. Add it, or --leave-out {position_name(pos.number)}"
            )
        if len(pos.times) != pos.last_frame:
            pos.times = []
        for channel in pos.files:
            extra = [f for f in pos.frames(channel) if f > pos.last_frame]
            if extra:
                plan.notes.append(
                    f"{where}: {plan.channels.get(channel) or channel} has {len(extra)} "
                    f"frame(s) after the last of {plan.channels.get(main) or main}; they "
                    "are left out"
                )


# ── The .tiffset file ─────────────────────────────────────────────────────────


def tiff_set_record(plan: TiffSetPlan, home: Path) -> dict[str, Any]:
    """The ``.tiffset`` file's content for a plan.

    Args:
        plan: A plan with no problem left, its pixel size and interval settled.
        home: The folder the file is written in. A TIFF folder inside it is named
            relative to it, so both can be moved together.
    """
    folder = plan.folder.resolve()
    home = home.resolve()
    return {
        "schema": TIFF_SET_SCHEMA,
        "folder": folder.relative_to(home).as_posix()
        if folder.is_relative_to(home)
        else str(folder),
        "pattern": plan.pattern,
        "pixel_size_um": plan.pixel_size_um,
        "interval_min": plan.interval_min,
        "first_frame": plan.first_frame,
        "last_frame": plan.last_frame,
        "channels": list(plan.channels),
        "content": plan.content,
        "positions": [
            {
                "number": p.number,
                "token": p.token,
                "shape": [p.height, p.width],
                "dtype": p.dtype,
                "last_frame": p.last_frame,
                "files": p.files,
                **({"times": p.times} if p.times else {}),
            }
            for p in plan.positions
        ],
    }


@functools.lru_cache(maxsize=4)
def _load_record(path: str, _mtime_ns: int, _size: int) -> dict[str, Any]:
    record = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(record, dict) or record.get("schema") != TIFF_SET_SCHEMA:
        raise ValueError(f"{path} is not a TIFF set this version can read")
    return record


def read_tiff_set(path: str | Path) -> dict[str, Any]:
    """The content of a ``.tiffset`` file (shared between readers: do not change it).

    Args:
        path: The ``.tiffset`` file. Raises ``ValueError`` when it is not one.
    """
    path = Path(path)
    stat = path.stat()
    return _load_record(str(path), stat.st_mtime_ns, stat.st_size)


def tiff_set_bytes(path: str | Path) -> int:
    """How many bytes of pixels a ``.tiffset`` stands for (nothing but it is read).

    Args:
        path: The ``.tiffset`` file.
    """
    return sum(
        n * p["shape"][0] * p["shape"][1] * np.dtype(p["dtype"]).itemsize
        for p in read_tiff_set(path)["positions"]
        for segments in p["files"].values()
        for _first, n, *_rest in segments
    )


class _Deferred:
    """What the export reads of a lazy array: ``compute()``."""

    def __init__(self, read: Any) -> None:
        self.compute = read


class TiffSetImage:
    """A ``.tiffset`` opened like a ``.lif`` / ``.nd2`` (the parts of bioio's image
    object the pipeline uses). Scene ``n - 1`` is position ``n``; a number no file
    has is an empty scene, so positions keep the numbers in their names."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.record = read_tiff_set(self.path)
        self.folder = self.path.parent / self.record["folder"]
        self._positions = {int(p["number"]): p for p in self.record["positions"]}
        self.position_numbers = tuple(sorted(self._positions))
        self.first_frame = int(self.record["first_frame"])
        self.last_frame = int(self.record["last_frame"])
        self.channel_names = [str(c) for c in self.record["channels"]]
        self.scenes = tuple(
            position_name(n) for n in range(1, max(self.position_numbers) + 1)
        )
        size = self.record.get("pixel_size_um")
        self.physical_pixel_sizes = SimpleNamespace(X=size, Y=size, Z=None)
        self.reader = SimpleNamespace(close=lambda: None)
        self.set_scene(0)

    def set_scene(self, scene: int | str) -> None:
        """Choose the position the next reads are from.

        Args:
            scene: The scene's index, or its name (``Pos03``).
        """
        index = self.scenes.index(scene) if isinstance(scene, str) else int(scene)
        if not 0 <= index < len(self.scenes):
            raise IndexError(f"{self.path.name} has no scene {scene}")
        self.current_scene = self.scenes[index]
        self._here = self._positions.get(index + 1)
        about = self._here or next(iter(self._positions.values()))
        height, width = about["shape"]
        frames = int(about["last_frame"]) if self._here else self.last_frame
        self.dtype = np.dtype(about["dtype"])
        self.shape = (frames, len(self.channel_names), 1, height, width)
        self.dims = SimpleNamespace(
            T=frames, C=len(self.channel_names), Z=1, Y=height, X=width, order="TCZYX"
        )

    def _segments(self, channel: int) -> list[list[Any]]:
        if self._here is None:
            raise ValueError(f"{self.path.name} holds no {self.current_scene}")
        raw = self.channel_names[channel]
        if raw not in self._here["files"]:
            raise ValueError(f"{self.current_scene} has no image of channel {raw}")
        return self._here["files"][raw]

    def missing_frames(self, channel: int) -> frozenset[int]:
        """The frame numbers of this position the channel has no image for: not
        acquired (a channel taken every few frames, a range from before the first
        file), so nothing is exported for them.

        Args:
            channel: The channel's index in ``channel_names``.
        """
        if self._here is None or self.channel_names[channel] not in self._here["files"]:
            return frozenset()
        have = {
            f
            for first, n, *_r in self._segments(channel)
            for f in range(first, first + n)
        }
        return frozenset(range(1, self.dims.T + 1)) - have

    def _read(self, frames: Sequence[int], channel: int) -> np.ndarray:
        """Planes by 0-based frame index; a frame the channel lacks reads as zeros."""
        wanted: dict[str, list[tuple[int, dict[str, int]]]] = defaultdict(list)
        segments = self._segments(channel)
        for at, index in enumerate(frames):
            for first, n, name, c, axis in segments:
                if first <= index + 1 < first + n:
                    plane = {axis: index + 1 - first} if axis else {}
                    wanted[name].append(
                        (at, plane | ({"C": c} if c is not None else {}))
                    )
                    break
        out = np.zeros((len(frames), self.dims.Y, self.dims.X), dtype=self.dtype)
        for name, planes in wanted.items():
            got = read_tiff_planes(self.folder / name, [p for _at, p in planes])
            if got.shape[1:] != out.shape[1:] or got.dtype != out.dtype:
                raise ValueError(
                    f"{name} is {got.shape[1]} x {got.shape[2]}, {got.dtype}; the position's "
                    f"other images are {out.shape[1]} x {out.shape[2]}, {out.dtype}"
                )
            out[[at for at, _p in planes]] = got
        return out

    def get_image_dask_data(
        self, _order: str, *, T: Sequence[int], C: int
    ) -> _Deferred:
        """Frames of one channel, read when ``compute()`` is called.

        Args:
            _order: Always ``"TYX"``.
            T: The 0-based frame indices.
            C: The channel's index.
        """
        return _Deferred(functools.partial(self._read, list(T), int(C)))

    def get_image_data(self, _order: str, *, C: int, T: int = 0) -> np.ndarray:
        """One frame of one channel, for a preview. A frame the channel lacks shows the
        one before it, as a raw file that skips frames stores it.

        Args:
            _order: Always ``"YX"``.
            C: The channel's index.
            T: The 0-based frame index.
        """
        lacking, frame = self.missing_frames(int(C)), int(T) + 1
        held = max((f for f in range(1, frame + 1) if f not in lacking), default=frame)
        return self._read([held - 1], int(C))[0]


def open_raw_image(path: str | Path) -> Any:
    """Open one raw recording: a ``.tiffset`` here, any other file through bioio.

    The one door (``RawImagesOpenThroughOneDoorTests``): a second reader would know
    ``.lif`` and ``.nd2`` only.

    Args:
        path: The raw file.
    """
    if Path(path).suffix.lower() == TIFF_SET_SUFFIX:
        return TiffSetImage(path)
    import bioio  # type: ignore[import-untyped]

    return bioio.BioImage(path)
