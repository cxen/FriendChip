"""Per-frame acquisition times, recorded beside the TIFF export.

`growth_analysis.time_between_images_min` is ONE number for the whole timelapse,
and real acquisitions deviate from it: after a LAS X break the microscope runs
catch-up cycles (one experiment: three at 2.6 min inside one split), and a single
delayed cycle is caught up a few frames later (another: frames 308-311 at 10, 3,
3, 4.3 min).
A growth window over those frames reads up to 2x slow or fast. The raw file
records when each frame was taken, so this module keeps that record:

- :func:`build_frame_times` reads every source file's timestamps
  (:func:`friendchip.inspect.read_frame_timestamps`) and keys them the way the
  export names its TIFFs: ``PosNN`` -> absolute frame number -> minutes since
  that position's first recorded frame.
- :func:`write_frame_times` puts the result at ``Tiff/_frame_times.json``,
  beside ``_bio2tiff_export.json``. ``bio2tiff`` writes it on every run (a fully
  resumed export included), and ``growth_analysis`` backfills it for a tree
  exported before the record existed, so a re-analysis carries it without a
  re-export.
- :func:`frame_minutes_by_position` is the reader; a position it cannot vouch
  for is simply absent, and the caller falls back to the constant interval.
  :func:`load_frame_minutes` is the read-only door for the stages downstream of
  ``growth_analysis``, and :func:`frame_hours` turns a frame list into hours,
  recorded or constant, all or nothing.
- :func:`irregular_interval_warnings` is the guard: every interval inside a
  configured analysis window that is off the nominal interval by more than
  :data:`IRREGULAR_INTERVAL_FRACTION`.

Times are per POSITION: positions are visited in sequence, so a break lands at
frame N for some positions and N+1 for others.
"""
# The two examples: 20250612 (three 2.6 min cycles inside starvedDrug) and
# an experiment of 2026-07-29, f308-311.
from __future__ import annotations

import contextlib
import datetime as dt
import json
import logging
import os
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

from friendchip.io.names import parse_position_index, position_name
from friendchip.io.tempnames import temp_path

logger = logging.getLogger(__name__)

FRAME_TIMES_NAME = "_frame_times.json"
#: Bumped when the record's meaning changes; a reader refuses any other value.
FRAME_TIMES_SCHEMA = 1
#: The guard's threshold: an interval more than this fraction off the nominal
#: one. Every in-window interval of the 39-experiment corpus is within 8% (+/-25 s
#: at 5 min) except the catch-up and delayed cycles, which are 48-100% off,
#: so 25% separates the two with room on both sides.
IRREGULAR_INTERVAL_FRACTION = 0.25

TimestampReader = Callable[[Path], Mapping[str, Any]]


def _minutes(times: Iterable[str]) -> list[float]:
    parsed = [dt.datetime.fromisoformat(t) for t in times]
    if not parsed:
        return []
    t0 = parsed[0]
    return [round((t - t0).total_seconds() / 60.0, 5) for t in parsed]


def build_frame_times(
    microscopy_files: Iterable[Path],
    *,
    timestamps: TimestampReader | None = None,
) -> dict[str, Any]:
    """The frame-times record for ``microscopy_files`` (nothing is written).

    A position is recorded only when exactly ONE source file times it: the
    export names a frame by its index inside its own file, so two files writing
    the same ``PosNN`` would give one frame number two times. Such a position
    is listed under ``ambiguous`` and left out, and so is a position whose
    timestamps are not strictly increasing (a reader or acquisition fault that
    no fit should divide by). A file the reader calls ``undated`` (valid times,
    no valid absolute date) keeps its positions' minutes without a ``start``,
    and is listed under ``undated`` with the reader's reason.

    Args:
        microscopy_files: The raw ``.lif`` / ``.nd2`` files to time, each opened
            once. A position with fewer than two timestamps is skipped.
        timestamps: The per-file reader, returning ``{"positions": [...],
            "error": ...}``; ``None`` uses
            `friendchip.inspect.read_frame_timestamps`. Tests pass a stub.
    """
    if timestamps is None:
        from friendchip.inspect import read_frame_timestamps

        timestamps = read_frame_timestamps
    positions: dict[str, dict[str, Any]] = {}
    seen_in: dict[str, list[str]] = {}
    errors: list[str] = []
    undated: list[str] = []
    rejected: dict[str, str] = {}
    for path in microscopy_files:
        path = Path(path)
        stamps = timestamps(path)
        if stamps.get("error"):
            errors.append(f"{path.name}: {stamps['error']}")
        dated = not stamps.get("undated")
        if not dated:
            undated.append(f"{path.name}: {stamps['undated']}")
        for pos in stamps.get("positions") or []:
            times = list(pos.get("times") or [])
            if len(times) < 2:
                continue
            name = position_name(int(pos.get('index', 0)))
            seen_in.setdefault(name, []).append(path.name)
            frames = [int(f) for f in (pos.get("frame_numbers") or range(1, len(times) + 1))]
            minutes = _minutes(times)
            if any(b <= a for a, b in zip(minutes, minutes[1:], strict=False)):
                rejected[name] = f"{path.name}: timestamps not strictly increasing"
                continue
            entry: dict[str, Any] = {
                "source": path.name,
                "scene": str(pos.get("scene") or ""),
            }
            if dated:
                entry["start"] = times[0]
            positions[name] = {**entry, "frames": frames, "minutes": minutes}
    ambiguous = {name: files for name, files in seen_in.items() if len(files) > 1}
    for name in ambiguous:
        positions.pop(name, None)
    return {
        "schema": FRAME_TIMES_SCHEMA,
        "positions": dict(sorted(positions.items())),
        "ambiguous": dict(sorted(ambiguous.items())),
        "rejected": dict(sorted(rejected.items())),
        "errors": errors,
        "undated": undated,
    }


def write_frame_times(
    tiff_root: Path,
    microscopy_files: Iterable[Path],
    *,
    timestamps: TimestampReader | None = None,
) -> Path | None:
    """Build the record and write it to ``<tiff_root>/_frame_times.json``.

    Best-effort by contract: a source that cannot be timed must never fail an
    export or an analysis, so every failure is logged and ``None`` returned.
    Nothing is written when no position could be timed.

    Args:
        tiff_root: The experiment's ``Tiff/`` directory (created if absent). An
            existing record there keeps the positions this run does not time,
            except any it finds ambiguous.
        microscopy_files: The raw files to time, as for `build_frame_times`.
        timestamps: The per-file reader; ``None`` uses the real one.
    """
    try:
        record = build_frame_times(microscopy_files, timestamps=timestamps)
    except Exception as exc:  # noqa: BLE001 - besteffort: timing never fails a stage
        logger.warning("Frame times: could not read the acquisition times: %s", exc)
        return None
    for err in record["errors"]:
        logger.warning("Frame times: %s", err)
    for note in record["undated"]:
        logger.warning(
            "Frame times: %s — each position's times are kept relative to the "
            "acquisition start, with no start date", note,
        )
    for name, files in record["ambiguous"].items():
        logger.warning(
            "Frame times: %s is timed by %d source files (%s) — left out; growth "
            "uses the constant interval there", name, len(files), ", ".join(files),
        )
    for name, why in record["rejected"].items():
        logger.warning("Frame times: %s left out — %s", name, why)
    if not record["positions"]:
        return None
    path = Path(tiff_root) / FRAME_TIMES_NAME
    # A partial export (some files, some positions) must not make the other
    # positions untimed: keep what an earlier record holds for positions this one
    # does not time, except any this one found ambiguous.
    previous = read_frame_times(tiff_root)
    if previous:
        kept = {
            name: entry
            for name, entry in (previous.get("positions") or {}).items()
            if name not in record["positions"] and name not in record["ambiguous"]
        }
        record["positions"] = dict(sorted({**kept, **record["positions"]}.items()))
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Atomic (temp file + os.replace) without importing the runner helpers:
        # `friendchip.io` sits below `friendchip.runners`.
        tmp = temp_path(path)
        tmp.write_text(json.dumps(record, indent=1), encoding="utf-8")
        os.replace(tmp, path)
    except OSError as exc:
        logger.warning("Frame times: could not write %s: %s", path, exc)
        # A failed write must not leave its temp beside the record.
        with contextlib.suppress(OSError):
            temp_path(path).unlink(missing_ok=True)
        return None
    logger.info(
        "Frame times: recorded %d position(s) -> %s", len(record["positions"]), path
    )
    return path


def read_frame_times(tiff_root: Path) -> dict[str, Any] | None:
    """The record at ``<tiff_root>/_frame_times.json``, or ``None``.

    Args:
        tiff_root: The experiment's ``Tiff/`` directory. A missing, unreadable or
            other-schema record gives ``None`` (the last two with a warning).
    """
    path = Path(tiff_root) / FRAME_TIMES_NAME
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Unreadable frame-times record at %s: %s", path, exc)
        return None
    if not isinstance(data, dict) or data.get("schema") != FRAME_TIMES_SCHEMA:
        logger.warning("Frame-times record at %s has an unknown schema; ignored", path)
        return None
    return data


def _with_aliases(out: dict[int, Any], aliases: Mapping[int, int] | None) -> dict[int, Any]:
    """Each aliased number given its source's entry, where it has none."""
    for number, source in (aliases or {}).items():
        if number not in out and source in out:
            out[number] = out[source]
    return out


def frame_minutes_by_position(
    record: Mapping[str, Any] | None, aliases: Mapping[int, int] | None = None
) -> dict[int, dict[int, float]]:
    """``{position number: {absolute frame: minutes}}`` from a record.

    Args:
        record: A frame-times record as `read_frame_times` returns it; ``None``
            or empty gives ``{}``. A malformed position entry, or one whose
            frame and minute lists differ in length, is left out.
        aliases: ``{position number: acquired number}``: a chamber cut from an
            acquired position's image keeps that position's clock.
    """
    out: dict[int, dict[int, float]] = {}
    if not record:
        return out
    for name, entry in (record.get("positions") or {}).items():
        try:
            pos_num = _record_position(name)
            frames = [int(f) for f in entry["frames"]]
            minutes = [float(m) for m in entry["minutes"]]
        except (KeyError, TypeError, ValueError):
            continue
        if len(frames) != len(minutes):
            continue
        out[pos_num] = dict(zip(frames, minutes, strict=True))
    return _with_aliases(out, aliases)


def session_offset_minutes(
    record: Mapping[str, Any] | None, aliases: Mapping[int, int] | None = None
) -> dict[int, float]:
    """``{position number: minutes}`` from the imaging SESSION's first frame to
    each position's own first frame.

    A record's minutes count from each position's first frame, so an experiment
    whose analysed positions are a SECOND acquisition in the same file (a LAS X
    restart: the first acquisition's positions are recorded too, and left
    unanalysed) put that acquisition's frame 1 at 0 h, on top of another date's
    first split. The session is every position the record times, so the offset
    puts each position on one clock for the whole experiment. A position
    without a readable ``start`` is left out (its caller adds nothing).

    Args:
        record: A frame-times record as `read_frame_times` returns it; ``None``
            or empty gives ``{}``.
        aliases: ``{position number: acquired number}``, as in
            `frame_minutes_by_position`.
    """
    starts: dict[int, dt.datetime] = {}
    for name, entry in ((record or {}).get("positions") or {}).items():
        try:
            pos_num = _record_position(name)
            starts[pos_num] = dt.datetime.fromisoformat(str(entry["start"]))
        except (KeyError, TypeError, ValueError):
            continue
    if not starts:
        return {}
    t0 = min(starts.values())
    return _with_aliases(
        {p: round((t - t0).total_seconds() / 60.0, 5) for p, t in starts.items()},
        aliases,
    )


def load_frame_minutes(
    tiff_root: Path, aliases: Mapping[int, int] | None = None
) -> dict[int, dict[int, float]]:
    """``{position number: {absolute frame: minutes}}`` read from ``tiff_root``.

    The read-only door for a stage downstream of ``growth_analysis`` (which
    backfills the record): no record, or an unreadable one, is ``{}`` and every
    position falls back to the constant interval.

    Args:
        tiff_root: The experiment's ``Tiff/`` directory, where the record lives.
        aliases: ``{position number: acquired number}``, as in
            `frame_minutes_by_position`.
    """
    return frame_minutes_by_position(read_frame_times(tiff_root), aliases)


def frame_hours(
    frames: Iterable[int],
    frame_minutes: Mapping[int, float] | None,
    nominal_min: float,
) -> tuple[list[float], str]:
    """``(hours, source)`` for ``frames``, in the order given.

    The recorded acquisition time when ``frame_minutes`` times EVERY frame, else
    ``frame x nominal_min`` — all or nothing, like ``growth_analysis``' window
    axis, so one fit never mixes recorded and assumed time. ``source`` is
    ``"acquisition"`` or ``"constant"``. Only differences between the hours are
    meaningful: recorded times count from the position's first recorded frame,
    the constant from frame 0.

    Args:
        frames: Absolute frame numbers, in the order the hours are wanted.
        frame_minutes: One position's ``{absolute frame: minutes}`` (from
            `load_frame_minutes`); ``None`` or empty means the constant interval.
        nominal_min: The configured interval between frames, in minutes
            (``growth_analysis.time_between_images_min``).
    """
    frames = [int(f) for f in frames]
    if frame_minutes and frames and all(f in frame_minutes for f in frames):
        return [float(frame_minutes[f]) / 60.0 for f in frames], "acquisition"
    return [f * float(nominal_min) / 60.0 for f in frames], "constant"


def ensure_frame_times(
    tiff_root: Path,
    image_dir: Path,
    *,
    timestamps: TimestampReader | None = None,
) -> dict[str, Any] | None:
    """Read the record, backfilling it from the raw files when it is absent.

    The backfill is what lets an experiment exported before this record existed
    get real frame times on a re-analysis, without re-exporting its TIFFs.

    Args:
        tiff_root: The experiment's ``Tiff/`` directory, where the record is read
            and, on a backfill, written.
        image_dir: The directory holding the raw acquisition files (the origin
            under "Work locally" staging). Missing or empty means no backfill
            and ``None``.
        timestamps: The per-file reader; ``None`` uses the real one.
    """
    record = read_frame_times(tiff_root)
    if record is not None:
        return record
    from friendchip.io.discovery import iter_microscopy_files

    image_dir = Path(image_dir)
    if not image_dir.is_dir():
        return None
    files = list(iter_microscopy_files(image_dir))
    if not files:
        return None
    logger.info(
        "Frame times: no %s under %s — backfilling from %d source file(s)",
        FRAME_TIMES_NAME, tiff_root, len(files),
    )
    if write_frame_times(tiff_root, files, timestamps=timestamps) is None:
        return None
    return read_frame_times(tiff_root)


def irregular_interval_warnings(
    record: Mapping[str, Any] | None,
    windows: Mapping[str, tuple[int, int]],
    nominal_min: float,
    *,
    fraction: float = IRREGULAR_INTERVAL_FRACTION,
) -> list[str]:
    """One line per analysis window holding an interval off ``nominal_min``.

    ``windows`` is ``{split label: (first frame, last frame)}``. An interval is
    "inside" a window when both its frames are. Positions that share the same
    irregular frames are reported together, so a catch-up cycle visible at all
    twenty positions is one line, not twenty.

    No windows (an experiment without ``splits.split_ranges``) means one window,
    the whole run: such an experiment is fitted over every frame, so the guard
    reads every frame too. It was silent there.

    Args:
        record: The frame-times record; ``None`` or empty gives no lines.
        windows: ``{split label: (first frame, last frame)}``, absolute and
            inclusive; empty means the whole run.
        nominal_min: The configured interval, in minutes; ``<= 0`` gives no
            lines.
        fraction: How far off ``nominal_min`` (as a fraction of it) a per-frame
            interval must be to be reported; default
            `IRREGULAR_INTERVAL_FRACTION` (0.25).
    """
    if not record or nominal_min <= 0:
        return []
    lines: list[str] = []
    by_pos = frame_minutes_by_position(record)
    if not windows:
        every = [f for times in by_pos.values() for f in times]
        if not every:
            return []
        windows = {"": (min(every), max(every))}
    for label, (lo, hi) in windows.items():
        hits: dict[tuple[tuple[int, float], ...], list[int]] = {}
        for pos_num, times in sorted(by_pos.items()):
            frames = sorted(f for f in times if lo <= f <= hi)
            odd: list[tuple[int, float]] = []
            for a, b in zip(frames, frames[1:], strict=False):
                step = (times[b] - times[a]) / (b - a)
                if abs(step - nominal_min) > fraction * nominal_min:
                    odd.append((b, round(times[b] - times[a], 1)))
            if odd:
                hits.setdefault(tuple(odd), []).append(pos_num)
        for found, pos_nums in hits.items():
            shown = ", ".join(f"f{f} after {m:g} min" for f, m in found[:4])
            more = f" (+{len(found) - 4} more)" if len(found) > 4 else ""
            where = ", ".join(position_name(p) for p in pos_nums[:6])
            if len(pos_nums) > 6:
                where += f" (+{len(pos_nums) - 6} more)"
            span = f"split '{label}'" if label else "the whole run"
            lines.append(
                f"{span} (frames {lo}-{hi}): {len(found)} interval(s) more than "
                f"{fraction:.0%} off the nominal {nominal_min:g} min at {where}: "
                f"{shown}{more}. Growth fits use the recorded times there."
            )
    return lines


def frame_time_axis(
    frames: Any,
    frame_minutes: Mapping[int, float] | None,
    nominal_min: float,
) -> tuple[Any, dict[str, Any]]:
    """``(to_x, record)``: the fit/gate abscissa for a table's frames.

    The ONE door for it: ``growth_analysis`` fits and gates on it, and
    ``data_quality``'s growth recompute must use the same axis or it flags every
    window that spans an irregular interval. Moved from
    ``growth_analysis``.

    ``to_x`` maps absolute frame numbers to the acquisition time in units of the
    nominal interval when ``frame_minutes`` times EVERY frame in the table, and
    is the identity otherwise — one table never mixes the two, so a window can
    not straddle recorded and assumed time. ``record`` says which was used.

    Args:
        frames: The table's absolute frame numbers (array-like, repeats allowed).
        frame_minutes: One position's ``{absolute frame: minutes}``; ``None`` or
            empty gives the identity axis.
        nominal_min: The configured interval, in minutes; recorded times are
            divided by it, so ``to_x`` stays in frame units.
    """
    # Local: the read-only CLI (`validate`) imports this module and must not
    # pull in numpy (the maintainers' test suite pins it).
    import numpy as np

    frames = np.asarray(frames)
    if not frame_minutes:
        return (lambda f: f), {"source": "constant", "reason": "no recorded times"}
    if frames.size == 0:
        return (lambda f: f), {"source": "constant", "reason": "empty table"}
    present = {int(f) for f in np.unique(frames)}
    missing = sorted(present - set(frame_minutes))
    if missing:
        return (lambda f: f), {
            "source": "constant",
            "reason": f"{len(missing)} frame(s) not timed, first {missing[0]}",
        }
    lo, hi = min(present), max(present)
    lut = np.full(hi - lo + 1, np.nan)
    for f in range(lo, hi + 1):
        if f in frame_minutes:
            lut[f - lo] = float(frame_minutes[f]) / nominal_min

    def to_x(f: Any) -> Any:
        return lut[np.asarray(f, dtype=np.int64) - lo]

    steps = np.diff(np.array([frame_minutes[f] for f in sorted(present)]))
    gaps = np.diff(np.array(sorted(present)))
    per_frame = steps / gaps
    off = np.abs(per_frame - nominal_min) > IRREGULAR_INTERVAL_FRACTION * nominal_min
    return to_x, {
        "source": "acquisition",
        "nominal_min": float(nominal_min),
        "median_interval_min": float(np.median(per_frame)) if per_frame.size else None,
        "irregular_intervals": int(off.sum()),
    }


def _record_position(name: object) -> int:
    """A frame-clock record key's position number (``"Pos03"`` → 3), through the
    one parser (a chamber's ``Pos04-02`` is 10402); `ValueError` when
    the key names no position."""
    number = parse_position_index(name)
    if number is None:
        raise ValueError(f"{name!r} names no position")
    return number
