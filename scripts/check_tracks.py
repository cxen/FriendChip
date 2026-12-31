#!/usr/bin/env python
"""Track a stored series of masks and compare links and divisions with a recorded result.

Why this exists
---------------
``check-masks`` sees a change to the ``omnipose`` environment that moves masks. The
``tracking`` environment had no such check: a new CuPy, cuCIM, scikit-image or pandas
could link cells differently, and with them move every lineage and growth rate, while
``verify-env`` and ``check-lock`` stay green.

Run it in the ``tracking`` environment after any change to that environment::

    pixi run -e tracking check-tracks                 # on the GPU
    pixi run -e tracking check-tracks --device cpu

What it checks
--------------
The stored masks (``scripts/track_check/``, whose README says where they come from) go
through the tracking stage's own per-channel function in a temporary folder, with the
default settings. The masks are fixed, so a cell keeps its label from run to run and two
things are compared exactly, frame by frame: the cell each cell is linked to in the
frame before (its mother, or none), and the divisions (a mother with two daughters).

The GPU computes in float32 with cuCIM, the CPU in float64 with scikit-image, and the
two may settle a near-tie differently; on the stored series they do not. Each
has its own recorded result, and the check says which one it compared with. A GPU run
that fell back to the CPU, for one frame or for all, is refused: it would be neither.

It cannot be a unit test: the suite runs in the ``bioio`` environment, which has no
cuCIM. The comparison itself is plain numpy and is covered there.

When it fails
-------------
Look at what changed (the versions are printed beside the recorded ones) and at the
cells it names before anything else. If the new links are as good, record them for both
devices, in a commit that says why::

    pixi run -e tracking check-tracks --record
    pixi run -e tracking check-tracks --record --device cpu

The results were recorded on one Linux machine with an NVIDIA GPU, and other hardware has
not been measured. To compare two environments there, do it on one machine, with
``--record --reference my.npz`` in the old one and ``--reference my.npz`` in the new.

Exit status: 0 the links and divisions agree, 1 at least one moved, 2 the check could
not run (no reference, no GPU, the wrong environment): a setup fact, not a verdict.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# The sibling check: one config for the demo's channels, one way to say what changed.
import check_masks
import numpy as np

CannotCheck = check_masks.CannotCheck

ROOT = Path(__file__).resolve().parents[1]
STORE = ROOT / "scripts" / "track_check"
MASKS = STORE / "masks.npz"
#: One recorded result per device: the two arithmetics need not agree.
REFERENCES = {device: STORE / f"reference_{device}.npz" for device in ("gpu", "cpu")}

POSITION = check_masks.POSITION

# No tolerance, because none was needed. Measured on the stored series (54 frames, 32599
# cells, 555 divisions), each run in a fresh process (RTX 3060, cupy 14.2.0, cucim
# 26.10.0; 2026-12-23): four GPU runs, four CPU runs and GPU against CPU gave
# the same link for every cell.
# What a changed setting moves: tracking.max_angle 30 to 29, 2 links and 1 division;
# momentum_weight 0.5 to 0.6, 23 links; no momentum, 188 links and 12 divisions; no
# division_area_band, 751 links and 725 divisions. max_distance 50 to 49 moves nothing.

#: How many moved links, and how many moved divisions, the report names in one frame.
MAX_NAMED = 5

#: One frame's links: a row ``(cell, mother)`` per cell, mother 0 for a cell with none.
Links = np.ndarray


# ── the comparison: numpy only ──────────────────────────────────────────────


def divisions(links: Links) -> dict[int, tuple[int, ...]]:
    """``{mother: its daughters}`` for every mother with more than one.

    Args:
        links: One frame's ``(cell, mother)`` rows.
    """
    daughters: dict[int, list[int]] = {}
    for cell, mother in links.tolist():
        if mother:
            daughters.setdefault(mother, []).append(cell)
    return {m: tuple(sorted(cells)) for m, cells in daughters.items() if len(cells) > 1}


@dataclass(frozen=True)
class FrameResult:
    """How one frame's links and divisions differ from the recorded ones."""

    name: str
    n_cells: int
    n_divisions: int
    #: One sentence per cell whose mother is not the recorded one.
    moved_links: list[str]
    #: One sentence per division that is not the recorded one.
    moved_divisions: list[str]

    @property
    def agrees(self) -> bool:
        """No link and no division moved."""
        return not self.moved_links and not self.moved_divisions


def _mother(mother: int | None) -> str:
    if mother is None:
        return "not in the frame"
    return f"linked to {mother}" if mother else "linked to none"


def _daughters(cells: tuple[int, ...] | None) -> str:
    return "into " + " and ".join(map(str, cells)) if cells else "none"


def compare_frame(name: str, reference: Links, now: Links) -> FrameResult:
    """Hold one frame's links and divisions to the recorded ones, exactly.

    Args:
        name: What to call the frame in the report.
        reference: The recorded ``(cell, mother)`` rows, in any order.
        now: This run's rows.
    """
    old, new = dict(reference.tolist()), dict(now.tolist())
    old_div, new_div = divisions(reference), divisions(now)
    return FrameResult(
        name=name,
        n_cells=len(new),
        n_divisions=len(new_div),
        moved_links=[
            f"cell {cell}: recorded {_mother(old.get(cell))}, now {_mother(new.get(cell))}"
            for cell in sorted(set(old) | set(new))
            if old.get(cell) != new.get(cell)
        ],
        moved_divisions=[
            f"division of {mother}: recorded {_daughters(old_div.get(mother))}, "
            f"now {_daughters(new_div.get(mother))}"
            for mother in sorted(set(old_div) | set(new_div))
            if old_div.get(mother) != new_div.get(mother)
        ],
    )


def compare_sets(
    reference: Mapping[str, Links], now: Mapping[str, Links]
) -> tuple[list[FrameResult], list[str]]:
    """Compare every recorded frame; also name the frames only one side has.

    Args:
        reference: ``{"<channel>/<frame>": links}`` as recorded.
        now: The same, from this run.
    """
    unpaired = [f"{key}: recorded, not tracked now" for key in sorted(set(reference) - set(now))]
    unpaired += [f"{key}: tracked now, not recorded" for key in sorted(set(now) - set(reference))]
    results = [
        compare_frame(key, reference[key], now[key])
        for key in sorted(set(reference) & set(now))
    ]
    return results, unpaired


def report(results: list[FrameResult], unpaired: list[str]) -> bool:
    """Name what moved, then one line per channel; True when nothing did.

    Args:
        results: `compare_sets`' frames.
        unpaired: `compare_sets`' frames that only one side has.
    """
    for r in results:
        if r.agrees:
            continue
        print(
            f"  FAIL {r.name}: {len(r.moved_links)} link(s) and "
            f"{len(r.moved_divisions)} division(s) moved"
        )
        for moved in (r.moved_links, r.moved_divisions):
            for line in moved[:MAX_NAMED]:
                print(f"         {line}")
            if len(moved) > MAX_NAMED:
                print(f"         ... and {len(moved) - MAX_NAMED} more")
    for line in unpaired:
        print(f"  FAIL {line}")
    for channel in sorted({r.name.split("/")[0] for r in results}):
        frames = [r for r in results if r.name.split("/")[0] == channel]
        print(
            f"  {'ok  ' if all(r.agrees for r in frames) else 'FAIL'} {channel}: "
            f"{len(frames)} frames, {sum(r.n_cells for r in frames)} cells, "
            f"{sum(r.n_divisions for r in frames)} divisions; moved: "
            f"{sum(len(r.moved_links) for r in frames)} link(s), "
            f"{sum(len(r.moved_divisions) for r in frames)} division(s)"
        )
    return bool(results) and not unpaired and all(r.agrees for r in results)


def verdict(good: bool, recorded: Mapping[str, Any], now: Mapping[str, Any]) -> str:
    """The closing line: whether the tracks agree and, if not, what to do about it.

    Args:
        good: `report`'s answer.
        recorded: The facts stored with the reference.
        now: The same facts of this run.
    """
    if good:
        return "The links and divisions agree with the recorded result."
    text = "Links or divisions MOVED: look at them before using this environment."
    if recorded.get("device") != now.get("device"):
        return (
            f"{text}\nThe result was recorded on the "
            f"{str(recorded.get('device')).upper()} and this run used the "
            f"{str(now.get('device')).upper()}: the two need not agree."
        )
    if recorded.get("hardware") == now.get("hardware"):
        return text
    return (
        f"{text}\nThe result was recorded on {recorded.get('hardware')}, and this is "
        f"{now.get('hardware')}. Other hardware has not been measured, so a small "
        "difference may be the hardware and not the environment. To compare two "
        "environments, do it on this machine: "
        "--record --reference my.npz in the old one, --reference my.npz in the new one."
    )


# ── the files ───────────────────────────────────────────────────────────────


def load_reference(path: Path) -> tuple[dict[str, Links], dict[str, Any]]:
    """The recorded links and the facts stored with them.

    Args:
        path: The reference file `save_reference` wrote.
    """
    if not path.is_file():
        raise CannotCheck(f"there is no recorded result at {path}: record one with --record")
    with np.load(path) as stored:
        links = {key: stored[key] for key in stored.files if key != "facts"}
        facts = json.loads(str(stored["facts"]))
    return links, facts


def save_reference(path: Path, links: Mapping[str, Links], facts: Mapping[str, Any]) -> None:
    """Write the links and the facts as the new recorded result.

    Args:
        path: The reference file, replaced whole.
        links: ``{"<channel>/<frame>": links}``.
        facts: The versions, settings and device that made them.
    """
    partial = path.with_name(path.name + ".partial")
    with partial.open("wb") as handle:
        arrays = {key: np.asarray(links[key], dtype=np.uint16) for key in sorted(links)}
        np.savez_compressed(handle, facts=np.array(json.dumps(facts, sort_keys=True)), **arrays)
    partial.replace(path)


# ── the run: needs the tracking environment ─────────────────────────────────


class _Warnings(logging.Handler):
    """Keeps the stage's warnings: each step that falls back to the CPU logs one."""

    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


def _facts(device: str, params: Mapping[str, Any]) -> dict[str, Any]:
    """What made these links: the versions, the settings, the device."""
    from importlib.metadata import version

    packages = ["numpy", "scipy", "scikit-image", "pandas"]
    if device == "gpu":
        packages += ["cupy-cuda12x", "cucim-cu12"]
    return {
        "device": device,
        "hardware": check_masks._hardware(device),
        **{package: version(package) for package in packages},
        # Through JSON, as the reference stores them: a tuple is no changed setting.
        **{f"setting {k}": v for k, v in json.loads(json.dumps(dict(params))).items()},
    }


def _wrong_environment(exc: ImportError) -> check_masks.CannotCheck:
    return CannotCheck(
        f"{exc}: run this in the tracking environment (pixi run -e tracking check-tracks)"
    )


def _write_masks(folder: Path) -> dict[str, list[str]]:
    """The stored masks as the segmentation stage names them; ``{channel: frames}``."""
    import tifffile

    frames: dict[str, list[str]] = {}
    with np.load(MASKS) as stored:
        for key in sorted(stored.files):
            channel, frame = key.split("/")
            frames.setdefault(channel, []).append(frame)
            (folder / channel).mkdir(parents=True, exist_ok=True)
            name = f"demo_{POSITION}_{channel}_{frame}_cp_masks.tif"
            tifffile.imwrite(folder / channel / name, stored[key])
    return frames


def track(
    device: str, overrides: Mapping[str, Any] | None = None
) -> tuple[dict[str, Links], dict[str, Any]]:
    """Run the stage's per-channel function on the stored masks.

    Args:
        device: ``"gpu"`` or ``"cpu"``; a GPU that is not there, or that a step of the
            run fell back from, is refused, never replaced by the CPU.
        overrides: ``{"section.key": value}`` config settings to change.

    Returns:
        ``{"<channel>/<frame>": links}`` for every tracked frame, and the facts that
        made them.
    """
    try:
        import pandas as pd

        from friendchip.runners import tracking as stage
        from friendchip.runners._helpers import _resolve_channels
    except ImportError as exc:
        raise _wrong_environment(exc) from exc

    warned = _Warnings()
    stage.logger.addHandler(warned)
    try:
        if device == "gpu" and not (stage._ensure_cupy() and stage._warmup_gpu_kernels()):
            why = "; ".join(warned.messages) or "CuPy did not load"
            raise CannotCheck(
                f"the GPU cannot be used ({why}); --device cpu runs the check without one"
            )
        with tempfile.TemporaryDirectory(prefix="fc-check-tracks-") as tmp:
            directory = Path(tmp)
            config = check_masks._config(directory, overrides or {})
            # The recorded tracks are this method's, and so is the device question.
            config["tracking"]["method"] = (overrides or {}).get(
                "tracking.method", "strack"
            )
            max_distance, max_angle = stage._tracking_limits(config)
            options = {**stage._tracking_options(config), "use_gpu": device == "gpu"}
            params = stage._tracking_job_params(max_distance, max_angle, options)
            try:
                facts = _facts(device, params)
            except ImportError as exc:  # torch or cuCIM is not there to be named
                raise _wrong_environment(exc) from exc
            masks_root = directory / "Segmentation_masks"
            frames = _write_masks(masks_root / POSITION)
            channels = _resolve_channels(config, "tracking")
            if set(channels) != set(frames):
                raise CannotCheck(
                    f"the stage tracks {sorted(channels)}, the stored masks are {sorted(frames)}"
                )
            links: dict[str, Links] = {}
            for channel in channels:
                done = stage._process_channel(
                    POSITION, channel, masks_root, directory / "Tracking", directory,
                    [], options, max_distance, max_angle, resume=False,
                )
                if not done:
                    raise RuntimeError(
                        f"the tracking stage failed on {channel}: {'; '.join(warned.messages)}"
                    )
                tables = stage._split_output_dir(directory / "Tracking" / POSITION / channel, "")
                for tp, frame in enumerate(frames[channel]):
                    table = pd.read_csv(tables / f"tracking_table_time{tp}.csv")
                    rows = table[["Mask_nb", "Mother_mask"]].to_numpy(dtype=np.int64)
                    links[f"{channel}/{frame}"] = rows[np.argsort(rows[:, 0])]
        if device == "gpu" and warned.messages:
            raise CannotCheck(
                "the GPU run was not all on the GPU, so it is neither device's result: "
                + "; ".join(warned.messages)
            )
    finally:
        stage.logger.removeHandler(warned)
    return links, facts


def main(argv: list[str] | None = None) -> int:
    """Track, compare, report; see the module docstring for the exit status.

    Args:
        argv: The command line.
    """
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--device", choices=("gpu", "cpu"), default="gpu")
    ap.add_argument(
        "--record", action="store_true",
        help="replace this device's recorded result with this run's, after printing what moved",
    )
    ap.add_argument(
        "--reference", type=Path,
        help="the recorded result to compare with, or to write under --record "
        "(default: this device's, in scripts/track_check/)",
    )
    ap.add_argument(
        "--set", type=check_masks._setting, action="append", default=[],
        metavar="SECTION.KEY=VALUE",
        help="run with another setting, to see that the check notices",
    )
    args = ap.parse_args(argv)
    if args.record and args.set:
        ap.error("--record keeps the default settings' tracks: it takes no --set")
    path = args.reference or REFERENCES[args.device]

    try:
        recorded = None
        if not args.record or path.is_file():
            recorded = load_reference(path)
        links, facts = track(args.device, dict(args.set))
        good = False
        if recorded is not None:
            changes = check_masks.describe_changes(recorded[1], facts)
            print("What changed since the result was recorded:" if changes
                  else "Same versions, settings and hardware as recorded.")
            for line in changes:
                print(f"  {line}")
            print(
                f"Tracked on the {args.device.upper()}, against {path.name}, "
                f"recorded on the {str(recorded[1].get('device')).upper()}:"
            )
            good = report(*compare_sets(recorded[0], links))
        if args.record and not any(divisions(frame) for frame in links.values()):
            raise CannotCheck("this run holds no division, so it is not recorded")
    except CannotCheck as exc:
        print(f"cannot check the tracks: {exc}", file=sys.stderr)
        return 2
    except RuntimeError as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        return 1
    if args.record:
        save_reference(path, links, facts)
        print(f"Recorded {len(links)} frame(s) in {path}. Say why in the commit.")
        return 0
    print("\n" + verdict(good, recorded[1], facts))
    return 0 if good else 1


if __name__ == "__main__":
    raise SystemExit(main())
