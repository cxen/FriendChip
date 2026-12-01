#!/usr/bin/env python3
"""Smoke test: FriendChip imports, its CLI answers, and one stage runs end to end.

Run it in the ``bioio`` environment, from the repository root::

    pixi run -e bioio smoke

It checks, in order, and stops at the first failure (exit 1):

1. ``friendchip`` imports, and which copy of it was imported (printed, so a run
   meant for one checkout cannot silently test another);
2. ``python -m friendchip --help`` exits 0 and lists the stages;
3. one CPU-only stage runs on a tiny synthetic experiment: two 64x64 Phase
   frames in a temporary directory, its config saved where FriendChip keeps it
   (``<experiment>/friendchip_config.json``), then ``friendchip denoising`` as a
   subprocess, which must exit 0 and write one denoised frame per input frame;
4. with ``--public-copy`` only, that none of the maintainers' files is present
   (``scripts/public_file_set.py``): the release build passes it on the copy it
   has just cut, never an install, where a ``docs/`` or ``.claude/`` may be the
   user's own.

No network, no GPU, no microscope file, and nothing written outside the
temporary directory. The test suite is not part of the public copy; this is its
check that an install works.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRAMES = 2


class SmokeFailure(RuntimeError):
    """A smoke check failed; the message says which and why."""


def _public_file_set():
    spec = importlib.util.spec_from_file_location(
        "_public_file_set", Path(__file__).with_name("public_file_set.py")
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return module


def _cli(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "friendchip", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=600,
    )


def check_import() -> Path:
    """Import the package and say which copy it is."""
    import friendchip

    path = Path(friendchip.__file__).resolve()
    print(f"ok   import friendchip {friendchip.__version__} from {path.parent}")
    return path


def check_help(workdir: Path) -> None:
    """The CLI answers ``--help`` and lists a stage."""
    proc = _cli("--help", cwd=workdir)
    if proc.returncode != 0 or "denoising" not in proc.stdout:
        raise SmokeFailure(
            f"`friendchip --help` exited {proc.returncode}:\n{proc.stderr[-2000:]}"
        )
    print("ok   friendchip --help")


def make_experiment(directory: Path) -> Path:
    """A tiny experiment: two synthetic Phase frames and a saved config.

    Args:
        directory: An empty directory to build it in.
    """
    import numpy as np
    import tifffile

    from friendchip.config.store import default_config, save_config
    from friendchip.runners._helpers import _tiff_root

    config = default_config(directory)
    config["positions"]["selected"] = ["Pos01"]
    config["channels"]["selected"] = ["Phase"]
    # Every stage needs a position's crop and stabilisation rectangles
    # ([x0, y0, x1, y1], apart and inside the frame), drawn in the webapp.
    config["crop_stabilisation"]["positions"] = {
        "Pos01": {"cropping_rect": [4, 4, 40, 60], "stabilization_rect": [44, 8, 60, 56]}
    }
    phase = _tiff_root(config, directory) / "Pos01" / "Phase"
    phase.mkdir(parents=True)
    rng = np.random.default_rng(0)
    # Smooth blobs plus a little noise, so stabilisation has structure to lock on.
    yy, xx = np.mgrid[0:64, 0:64]
    base = 20000 + 30000 * np.exp(-((xx - 20) ** 2 + (yy - 30) ** 2) / 60.0)
    base += 30000 * np.exp(-((xx - 52) ** 2 + (yy - 32) ** 2) / 40.0)
    for i in range(FRAMES):
        frame = (base + rng.normal(0, 200, base.shape)).clip(0, 65535)
        tifffile.imwrite(
            phase / f"smoke_Pos01_Phase_{i + 1:03d}.tif", frame.astype(np.uint16)
        )
    path = directory / "friendchip_config.json"
    save_config(path, config)
    return path


def check_stage(directory: Path) -> None:
    """``friendchip denoising`` runs on the tiny experiment and writes its frames.

    Args:
        directory: An empty directory to build the experiment in.
    """
    config = make_experiment(directory)
    proc = _cli("denoising", "--config", str(config), cwd=directory)
    if proc.returncode != 0:
        raise SmokeFailure(
            f"`friendchip denoising` exited {proc.returncode}:\n"
            f"{(proc.stdout + proc.stderr)[-3000:]}"
        )
    written = sorted((directory / "Denoised_images").glob("*/Pos01/Phase/*.tif"))
    if len(written) != FRAMES:
        raise SmokeFailure(
            f"`friendchip denoising` wrote {len(written)} frames, not {FRAMES}"
        )
    print(f"ok   friendchip denoising on a {FRAMES}-frame synthetic experiment")


def check_public_copy(root: Path = ROOT) -> None:
    """None of the maintainers' files is present in a freshly built public copy.

    Args:
        root: The tree to check.
    """
    file_set = _public_file_set()
    if not file_set.is_public_copy(root):
        raise SmokeFailure(f"{root} is the maintainers' checkout, not a public copy")
    present = file_set.present_dev_only_paths(root)
    if present:
        raise SmokeFailure(f"the public copy still holds: {', '.join(present)}")
    print("ok   the public copy holds none of the maintainers' files")


def main(argv: list[str] | None = None) -> int:
    """Run every check; 0 when all pass, 1 at the first failure.

    Args:
        argv: The command line; ``--public-copy`` adds the public-copy check.
    """
    import argparse

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--public-copy",
        action="store_true",
        help="also check that a freshly built public copy holds no maintainer file",
    )
    args = parser.parse_args(argv)
    try:
        check_import()
        with tempfile.TemporaryDirectory(prefix="friendchip-smoke-") as tmp:
            check_help(Path(tmp))
            experiment = Path(tmp) / "experiment"
            experiment.mkdir()
            check_stage(experiment)
        if args.public_copy:
            check_public_copy()
    except SmokeFailure as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        return 1
    print("SMOKE OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
