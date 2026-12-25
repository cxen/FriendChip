#!/usr/bin/env python
"""Segment a few stored frames and compare the masks with a recorded result.

Why this exists
---------------
``verify-env`` shows that the ``omnipose`` environment's packages import and
``check-lock`` that none moved backwards. Neither looks at a mask. A new torch,
Omnipose or scikit-image can move masks, and with them every growth rate, while
both stay green.

Run it in the ``omnipose`` environment after any change to that environment::

    pixi run -e omnipose check-masks                 # on the GPU
    pixi run -e omnipose check-masks --device cpu

What it checks
--------------
The stored frames (``scripts/mask_check/``, whose README says where they come from)
go through the segmentation stage's own per-position function in a temporary folder,
with the default settings: the Phase and the fluorescence network, the derivation of
the two strains' masks from them, and the edge cleaning. Every mask folder the stage
writes is compared, frame by frame. Cells are paired by how much they overlap (IoU,
the shared area over the joint area), never by label number, so a renumbered but
equal mask passes.

It cannot be a unit test: the suite runs in the ``bioio`` environment, which has no
Omnipose. The comparison itself is plain numpy and is covered there.

When it fails
-------------
Look at what changed (the versions are printed beside the recorded ones) before
anything else. If the new masks are as good, record them, in a commit that says why::

    pixi run -e omnipose check-masks --record

The result was recorded on one Linux machine with an NVIDIA GPU. An Apple M6 gives the
same masks pixel for pixel, on its GPU and on its CPU. Other hardware has not
been measured, so a small difference there may be the hardware: compare two environments
on one machine instead, with
``--record --reference my.npz`` in the old one and ``--reference my.npz`` in the new.

Exit status: 0 the masks agree, 1 they differ past the tolerance, 2 the check could
not run (no reference, no network weights, no GPU): a setup fact, not a verdict.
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

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
STORE = ROOT / "scripts" / "mask_check"
FRAMES = STORE / "frames.npz"
REFERENCE = STORE / "reference.npz"

POSITION = "Pos01"
#: The channel names the stored frames are exported under, and the recording's own
#: names for the two fluorescence ones: the derivation reads the role from these.
CHANNELS = ("Phase", "Green", "Red")
CHANNEL_NAMES = [{"name": "Green", "raw": "FITC"}, {"name": "Red", "raw": "mCherry"}]
PIXEL_SIZE_UM = 0.129617
SHEET = "Position;Species;Channel\n01;Strain A + Strain B;Green + Red\n"

# The three tolerances, set from runs of the stored frames (2288 cells in 15 masks, each
# run in a fresh process; RTX 3060, omnipose 1.1.4, torch 2.5.1; 2026-12-20).
# No difference at all, every mask equal pixel for pixel: three GPU runs, two CPU runs,
# GPU against CPU, the CPU with 3 threads and with an older processor's instructions
# (Omnipose itself turns off the inexact GPU arithmetic).
# The largest harmless difference found, that arithmetic turned back on
# (CELLPOSE_OMNI_ALLOW_TF32=1): no cell lost or new, 9 of 2288 cells changed (lowest IoU
# 0.982), the worst frame's mean IoU 0.9997.
# The smallest real change tried, the Phase mask_threshold moved by 0.1: no cell lost or
# new, every Phase and derived frame's mean IoU 0.9979 to 0.9987. Moved by 1: 0.980 to
# 0.985, and up to one cell lost or new in a frame.

#: A pair of cells below this overlap is not the same cell any more: a split, a merge or
#: a cell that moved. An unsplit cell kept 0.88 or more in every run above.
SAME_CELL_IOU = 0.8
#: Cells lost plus cells new that one frame may have. No harmless run had any.
MAX_CHANGED_CELLS = 0
#: The lowest mean IoU of one frame's paired cells: between the harmless 0.9997 and the
#: 0.9987 of a real change.
MIN_MEAN_IOU = 0.999


class CannotCheck(RuntimeError):
    """The check could not run; the message says what is missing."""


# ── the comparison: numpy only ──────────────────────────────────────────────


@dataclass(frozen=True)
class FrameResult:
    """How one frame's masks differ from the recorded ones."""

    name: str
    n_reference: int
    n_now: int
    #: IoU of each pair of cells that overlap by more than half of their joint area.
    ious: np.ndarray
    #: Pairs at or above `SAME_CELL_IOU`.
    n_same: int

    @property
    def n_changed(self) -> int:
        """Cells with no counterpart: recorded ones lost plus new ones."""
        return self.n_reference + self.n_now - 2 * self.n_same

    @property
    def mean_iou(self) -> float:
        """Mean IoU of the paired cells; 1 when there is nothing to pair."""
        return float(self.ious.mean()) if self.ious.size else 1.0

    def problems(self) -> list[str]:
        """What is past a tolerance, in words; empty when the frame agrees."""
        found = []
        if self.n_changed > MAX_CHANGED_CELLS:
            found.append(
                f"{self.n_reference - self.n_same} recorded cell(s) lost, "
                f"{self.n_now - self.n_same} new (tolerance {MAX_CHANGED_CELLS})"
            )
        if self.mean_iou < MIN_MEAN_IOU:
            found.append(
                f"the paired cells' mean IoU is {self.mean_iou:.4f} "
                f"(tolerance {MIN_MEAN_IOU})"
            )
        return found


def compare_masks(name: str, reference: np.ndarray, now: np.ndarray) -> FrameResult:
    """Pair the cells of two label images by overlap.

    Two cells are a pair when their IoU is above 0.5; above a half the partner is
    unique, so no assignment is needed.

    Args:
        name: What to call the frame in the report.
        reference: The recorded label image, 0 = background.
        now: The label image to hold to it, the same shape.
    """
    if reference.shape != now.shape:
        raise CannotCheck(
            f"{name}: the mask is {now.shape}, the recorded one {reference.shape}"
        )
    ref_ids, ref = np.unique(reference, return_inverse=True)
    now_ids, new = np.unique(now, return_inverse=True)
    ref, new = ref.ravel(), new.ravel()
    table = np.bincount(
        ref * now_ids.size + new, minlength=ref_ids.size * now_ids.size
    ).reshape(ref_ids.size, now_ids.size)
    joint = table.sum(axis=1)[:, None] + table.sum(axis=0)[None, :] - table
    iou = (table / joint)[np.ix_(ref_ids != 0, now_ids != 0)]
    paired = iou[iou > 0.5]
    return FrameResult(
        name=name,
        n_reference=iou.shape[0],
        n_now=iou.shape[1],
        ious=paired,
        n_same=int((paired >= SAME_CELL_IOU).sum()),
    )


def compare_sets(
    reference: Mapping[str, np.ndarray], now: Mapping[str, np.ndarray]
) -> tuple[list[FrameResult], list[str]]:
    """Compare every recorded mask; also name the masks only one side has.

    Args:
        reference: ``{"<folder>/<frame>": label image}`` as recorded.
        now: The same, from this run.
    """
    unpaired = [f"{key}: recorded, not written now" for key in sorted(set(reference) - set(now))]
    unpaired += [f"{key}: written now, not recorded" for key in sorted(set(now) - set(reference))]
    results = [
        compare_masks(key, reference[key], now[key])
        for key in sorted(set(reference) & set(now))
    ]
    return results, unpaired


def report(results: list[FrameResult], unpaired: list[str]) -> bool:
    """Print one line per frame and what is past a tolerance; True when all agree.

    Args:
        results: `compare_sets`' frames.
        unpaired: `compare_sets`' masks that only one side has.
    """
    good = not unpaired and bool(results)
    for r in results:
        problems = r.problems()
        good = good and not problems
        low = f"{r.ious.min():.3f}" if r.ious.size else "-"
        print(
            f"  {'FAIL' if problems else 'ok  '} {r.name:24s} "
            f"cells {r.n_reference} -> {r.n_now}, "
            f"mean IoU {r.mean_iou:.4f} (lowest {low}), "
            f"no counterpart {r.n_changed}"
        )
        for problem in problems:
            print(f"         {problem}")
    for line in unpaired:
        print(f"  FAIL {line}")
    return good


def describe_changes(recorded: Mapping[str, Any], now: Mapping[str, Any]) -> list[str]:
    """One line per recorded fact (a version, a setting, a network) that moved.

    Args:
        recorded: The facts stored with the reference.
        now: The same facts of this run.
    """
    return [
        f"{key}: recorded {recorded.get(key, '-')}, now {now.get(key, '-')}"
        for key in sorted(set(recorded) | set(now))
        if recorded.get(key) != now.get(key)
    ]


# ── the run: needs the omnipose environment ─────────────────────────────────


def load_masks(path: Path) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
    """The recorded masks and the facts stored with them.

    Args:
        path: The reference file `save_reference` wrote.
    """
    if not path.is_file():
        raise CannotCheck(f"there is no recorded result at {path}: record one with --record")
    with np.load(path) as stored:
        masks = {key: stored[key] for key in stored.files if key != "facts"}
        facts = json.loads(str(stored["facts"]))
    return masks, facts


def save_reference(path: Path, masks: Mapping[str, np.ndarray], facts: Mapping[str, Any]) -> None:
    """Write the masks and the facts as the new recorded result.

    Args:
        path: The reference file, replaced whole.
        masks: ``{"<folder>/<frame>": label image}``.
        facts: The versions, settings, networks and device that made them.
    """
    partial = path.with_name(path.name + ".partial")
    with partial.open("wb") as handle:
        arrays = {key: np.asarray(masks[key], dtype=np.uint16) for key in sorted(masks)}
        np.savez_compressed(handle, facts=np.array(json.dumps(facts, sort_keys=True)), **arrays)
    partial.replace(path)


def _config(directory: Path, overrides: Mapping[str, Any]) -> dict[str, Any]:
    """The default config for the stored frames, with ``--set`` applied."""
    from friendchip.config.store import default_config

    config = default_config(directory)
    config["positions"]["selected"] = [POSITION]
    config["channels"]["selected"] = list(CHANNELS)
    config["acquisition"]["channel_names"] = CHANNEL_NAMES
    config["growth_analysis"]["pixel_size_um"] = PIXEL_SIZE_UM
    for dotted, value in overrides.items():
        *sections, key = dotted.split(".")
        node = config
        for section in sections:
            node = node.get(section) if isinstance(node, dict) else None
        if not isinstance(node, dict) or key not in node:
            raise CannotCheck(f"--set {dotted}: the config has no such setting")
        node[key] = value
    return config


def _networks(config: Mapping[str, Any]) -> dict[str, str]:
    """``{network: start of its weights' sha256}``, refusing one not on this machine.

    Asked before Omnipose is, which would download a missing file without a word and
    so compare new weights with the recorded ones'.
    """
    import hashlib

    from cellpose_omni import models  # ty: ignore[import-not-found]

    from friendchip.runners.segmentation import _omnipose_model

    found = {}
    for name in sorted({_omnipose_model(config, channel) for channel in CHANNELS}):
        weights = Path(models.MODEL_DIR) / f"{name}torch_0"
        if not weights.is_file():
            raise CannotCheck(
                f"the weights of the network {name} are not on this machine "
                f"({weights}); a `friendchip segmentation` run downloads them"
            )
        found[name] = hashlib.sha256(weights.read_bytes()).hexdigest()[:16]
    return found


def _hardware(device: str) -> str:
    """The GPU's name, or the CPU's platform; no kernel version, which is no hardware."""
    import platform

    import torch  # ty: ignore[import-not-found]

    machine = f"{platform.system()} {platform.machine()}"
    if device == "cpu":
        return f"{machine} CPU"
    if torch.cuda.is_available():
        return torch.cuda.get_device_name(0)
    return f"{machine} GPU"


def _facts(config: Mapping[str, Any], device: str) -> dict[str, Any]:
    """What made these masks: the versions, the settings, the networks, the device."""
    from importlib.metadata import version

    import torch  # ty: ignore[import-not-found]

    from friendchip.runners.segmentation import _omnipose_eval_settings

    facts: dict[str, Any] = {
        "device": device,
        "hardware": _hardware(device),
        "torch": torch.__version__,
    }
    for package in ("omnipose", "numpy", "scipy", "scikit-image", "scikit-learn", "numba"):
        facts[package] = version(package)
    for name, digest in _networks(config).items():
        facts[f"network {name}"] = digest
    for channel in CHANNELS:
        for key, value in _omnipose_eval_settings(config, channel).items():
            facts[f"{channel} {key}"] = value
    return facts


def segment(
    device: str, overrides: Mapping[str, Any] | None = None
) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
    """Run the stage's per-position function on the stored frames.

    Args:
        device: ``"gpu"`` or ``"cpu"``; a GPU that is not there is refused, never
            replaced by the CPU.
        overrides: ``{"section.key": value}`` config settings to change.

    Returns:
        ``{"<folder>/<frame>": label image}`` for every mask the stage wrote, and the
        facts that made them.
    """
    import tifffile

    try:
        import cellpose_omni  # noqa: F401  # ty: ignore[import-not-found]

        from friendchip.runners import segmentation as stage
    except ImportError as exc:
        raise CannotCheck(
            f"{exc}: run this in the omnipose environment "
            "(pixi run -e omnipose check-masks)"
        ) from exc
    from friendchip.io.discovery import is_real_data_file
    from friendchip.runners._helpers import (
        _frame_number_from_name,
        _tiff_root,
        source_position,
    )

    if device == "gpu" and not stage._detect_gpu():
        raise CannotCheck("no GPU was found; --device cpu runs the check without one")
    with tempfile.TemporaryDirectory(prefix="fc-check-masks-") as tmp:
        directory = Path(tmp)
        config = _config(directory, overrides or {})
        facts = _facts(config, device)
        (directory / "Metadata.txt").write_text(SHEET, encoding="utf-8")
        tiffs = _tiff_root(config, directory)
        with np.load(FRAMES) as frames:
            for key in frames.files:
                channel, frame = key.split("/")
                folder = tiffs / source_position(config, POSITION) / channel
                folder.mkdir(parents=True, exist_ok=True)
                tifffile.imwrite(folder / f"demo_{POSITION}_{channel}_{frame}.tif", frames[key])
        output = directory / "Segmentation_masks"
        logging.disable(logging.INFO)  # the stage's progress; its warnings stay
        try:
            result = stage._process_position(
                POSITION, tiffs, output, list(CHANNELS), config, device == "gpu", None
            )
        finally:
            logging.disable(logging.NOTSET)
        if not result.get("ok"):
            raise RuntimeError(f"the segmentation stage failed: {result.get('error')}")
        masks = {
            f"{path.parent.name}/{_frame_number_from_name(path):03d}": tifffile.imread(path)
            for path in sorted((output / POSITION).rglob("*_cp_masks.tif"))
            if is_real_data_file(path)
        }
    return masks, facts


def verdict(good: bool, recorded: Mapping[str, Any], now: Mapping[str, Any]) -> str:
    """The closing line: whether the masks agree and, if not, what to do about it.

    Args:
        good: `report`'s answer.
        recorded: The facts stored with the reference.
        now: The same facts of this run.
    """
    if good:
        return "The masks agree with the recorded result."
    text = "The masks MOVED past the tolerance: look at them before using this environment."
    if recorded.get("hardware") == now.get("hardware"):
        return text
    return (
        f"{text}\nThe result was recorded on {recorded.get('hardware')}, and this is "
        f"{now.get('hardware')}. Of other hardware only an Apple M6 has been measured "
        "(it gives the same masks), so a small "
        "difference may be the hardware and not the environment. To compare two "
        "environments, do it on this machine: "
        "--record --reference my.npz in the old one, --reference my.npz in the new one."
    )


def _setting(text: str) -> tuple[str, Any]:
    key, sep, value = text.partition("=")
    if not sep:
        raise argparse.ArgumentTypeError(f"{text!r} is not section.key=value")
    try:
        return key, json.loads(value)
    except json.JSONDecodeError:
        return key, value


def main(argv: list[str] | None = None) -> int:
    """Segment, compare, report; see the module docstring for the exit status.

    Args:
        argv: The command line.
    """
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--device", choices=("gpu", "cpu"), default="gpu")
    ap.add_argument(
        "--record", action="store_true",
        help="replace the recorded result with this run's, after printing what moved",
    )
    ap.add_argument(
        "--reference", type=Path, default=REFERENCE,
        help="the recorded result to compare with, or to write under --record",
    )
    ap.add_argument(
        "--set", type=_setting, action="append", default=[], metavar="SECTION.KEY=VALUE",
        help="run with another setting, to see that the check notices",
    )
    args = ap.parse_args(argv)
    if args.record and args.set:
        ap.error("--record keeps the default settings' masks: it takes no --set")

    try:
        recorded = None
        if not args.record or args.reference.is_file():
            recorded = load_masks(args.reference)
        masks, facts = segment(args.device, dict(args.set))
        good = False
        if recorded is not None:
            changes = describe_changes(recorded[1], facts)
            print("What changed since the result was recorded:" if changes
                  else "Same versions, settings, networks and hardware as recorded.")
            for line in changes:
                print(f"  {line}")
            print(f"Masks on the {args.device.upper()}, against {args.reference.name}:")
            good = report(*compare_sets(recorded[0], masks))
    except CannotCheck as exc:
        print(f"cannot check the masks: {exc}", file=sys.stderr)
        return 2
    except RuntimeError as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        return 1
    if args.record:
        save_reference(args.reference, masks, facts)
        print(f"Recorded {len(masks)} mask(s) in {args.reference}. Say why in the commit.")
        return 0
    print("\n" + verdict(good, recorded[1], facts))
    return 0 if good else 1


if __name__ == "__main__":
    raise SystemExit(main())
