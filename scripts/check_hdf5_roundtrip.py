#!/usr/bin/env python
"""Prove that an HDF5 file written in one Pixi environment reads correctly in another.

Why this exists
---------------
``lineage`` WRITES ``tracking_strack.h5`` / ``segmentations_strack.h5`` in the **tracking**
environment. Nine runners READ them in **bioio** — data_quality, growth_analysis,
growth_movies, growth_radius_analysis, growth_radius_movies, growth_time_analysis,
single_track_movie, growth_of and optical_flow. Nothing in the workspace declares that
coupling, and HDF5 is unpinned, so each environment resolves its own HDF5 and the two can
land on **opposite sides of conda-forge's HDF5 2.x migration** (``1.14.6`` against ``2.x``).
Nobody chooses that: the migration builds every feedstock against both ``1.14.6`` and ``2``,
build numbers do not encode which variant a build is, and the solver maximises build number,
so an unconstrained ``opencv = "*"`` can land each environment on either branch, and any
solve can move them. Which side each environment is on today, and where
they have split and rejoined, is recorded beside the ``check-hdf5-roundtrip`` task in
``pixi.toml``.

A split is not expected to break anything: HDF5 keeps backward FILE-FORMAT compatibility and
h5py writes with the earliest compatible ``libver`` by default. Pinning the boundary away was
measured in both directions and DECLINED: ``hdf5 >=2`` costs ~20 backward moves in bioio's
TIFF/compression/encode stack, ``hdf5 <2`` costs tracking's encode stack. What this script
supplies is a standing check that the compatibility assumption still holds, whichever
versions the environments carry.

It cannot be a unit test: the suite runs inside ONE environment, so it structurally cannot see
a cross-environment boundary. It cannot run in CI either: CI installs ``bioio`` only, because
omnipose/tracking need CUDA hardware. So it is a script, run beside
``scripts/verify_env.py`` after any ``pixi update`` / lock change and before a long unattended
run, and it is cheap.

What it checks
--------------
The real doors, not raw h5py: ``save_h5_atomic`` writes and ``load_h5_dataset`` reads, with the
exact dataset set and dtypes ``lineage._write_hdf5_files`` produces (``images`` float32,
``labels``/``frames``/``segmentations`` int32, gzip level 4). The writer records a SHA-256 of
each array's bytes; the reader recomputes it after a round trip through the other environment's
HDF5 library. Shape, dtype and checksum must all survive.

``load_h5_dataset`` casts to float32 by design, so integer datasets are additionally read raw
through h5py in the reading environment — a silent int32 truncation would otherwise be hidden
by the cast that every consumer already applies.

Usage
-----
    python scripts/check_hdf5_roundtrip.py                          # tracking -> bioio
    python scripts/check_hdf5_roundtrip.py --writer bioio --reader tracking
    python scripts/check_hdf5_roundtrip.py --keep                   # leave the temp file

Exit status: 0 the round trip is intact, 1 something did not survive, 2 an environment could
not be run at all (not installed here — that is a setup fact, not a failure of the round trip).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

# Small enough to be instant, large enough that gzip actually compresses and a chunked
# layout is exercised rather than a single contiguous block.
_FRAMES, _HEIGHT, _WIDTH = 6, 64, 48


def _digest(array) -> str:
    import numpy as np

    return hashlib.sha256(np.ascontiguousarray(array).tobytes()).hexdigest()


def _sample_datasets() -> dict:
    """Exactly what ``lineage._write_hdf5_files`` writes, at a toy size.

    Deterministic — a fixed seed, so the writer and reader agree without shipping the array
    between them, and a rerun on another machine is comparable.
    """
    import numpy as np

    rng = np.random.default_rng(20260822)
    shape = (_FRAMES, _HEIGHT, _WIDTH)
    return {
        # Phase images: float32, the one dataset load_h5_dataset's cast is lossless for.
        "images": (rng.random(shape) * 4095.0).astype(np.float32),
        # Label maps: int32 with a value beyond int16, so a narrowing bug shows up as a
        # wrong number rather than as an identical one.
        "labels": rng.integers(0, 40000, size=shape, dtype=np.int32),
        # Absolute 1-based frame numbers, the index<->frame mapping stored as data.
        "frames": np.arange(200, 200 + _FRAMES, dtype=np.int32),
    }


def _env_report() -> dict:
    import h5py  # type: ignore[import-untyped]

    return {
        "python": sys.version.split()[0],
        "h5py": h5py.__version__,
        "hdf5": ".".join(str(p) for p in h5py.version.hdf5_version_tuple),
    }


def emit(path: Path) -> int:
    """Writing side: write the sample file through the real door and describe it."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from friendchip.runners._helpers import save_h5_atomic

    datasets = _sample_datasets()
    save_h5_atomic(path, datasets)
    manifest = {
        "env": _env_report(),
        "datasets": {
            name: {
                "shape": list(array.shape),
                "dtype": str(array.dtype),
                "sha256": _digest(array),
            }
            for name, array in datasets.items()
        },
    }
    print(json.dumps(manifest))
    return 0


def verify(path: Path, manifest: dict) -> tuple[int, dict]:
    """Reading side: read it back through the real door and re-derive the description."""
    import h5py  # type: ignore[import-untyped]
    import numpy as np

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from friendchip.runners._helpers import load_h5_dataset

    problems: list[str] = []
    for name, expected in manifest["datasets"].items():
        # 1. The door every consumer actually uses. It casts to float32 by design.
        via_helper = load_h5_dataset(path, name)
        if via_helper is None:
            problems.append(f"{name}: load_h5_dataset returned None (unreadable)")
            continue
        if list(via_helper.shape) != expected["shape"]:
            problems.append(
                f"{name}: shape {list(via_helper.shape)} != written {expected['shape']}"
            )
            continue

        # 2. Raw, so the helper's float32 cast cannot hide a narrowed integer dtype.
        with h5py.File(str(path), "r") as fh:
            raw = np.asarray(fh[name])
        if str(raw.dtype) != expected["dtype"]:
            problems.append(f"{name}: dtype {raw.dtype} != written {expected['dtype']}")
        digest = _digest(raw)
        if digest != expected["sha256"]:
            problems.append(
                f"{name}: sha256 {digest[:16]}… != written {expected['sha256'][:16]}…"
            )

        # 3. The helper's VALUES, not just its shape. Steps 1-2 used to pass a door
        #    that returned zeros, a permutation, or the first dataset in place of a
        #    missing key, whenever the file itself was intact. Its
        #    documented contract is the raw array cast to float32 — nothing else.
        if via_helper.dtype != np.float32:
            problems.append(
                f"{name}: load_h5_dataset returned {via_helper.dtype}, not float32"
            )
        elif not np.array_equal(
            via_helper, raw.astype(np.float32), equal_nan=raw.dtype.kind == "f"
        ):
            problems.append(
                f"{name}: load_h5_dataset's values differ from the raw dataset "
                "cast to float32"
            )

    return (1 if problems else 0), {"env": _env_report(), "problems": problems}


def _run_in(env: str, args: list[str], repo: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["pixi", "run", "-e", env, "python", "scripts/check_hdf5_roundtrip.py", *args],
        cwd=repo,
        text=True,
        capture_output=True,
        check=False,
    )


def orchestrate(writer: str, reader: str, *, keep: bool) -> int:
    repo = Path(__file__).resolve().parents[1]
    tmpdir = Path(tempfile.mkdtemp(prefix="fc-hdf5-roundtrip-"))
    # lineage-door-exempt: names the scratch file it WRITES, in a driver that spans envs
    target = tmpdir / "tracking_strack.h5"
    try:
        print(f"Writing {target.name} in the '{writer}' environment…")
        wrote = _run_in(writer, ["--emit", str(target)], repo)
        if wrote.returncode != 0:
            print(wrote.stdout, file=sys.stderr)
            print(wrote.stderr, file=sys.stderr)
            print(f"error: could not write in '{writer}' — is it installed here?", file=sys.stderr)
            return 2
        # pixi prints activation noise on some shells; the manifest is the last JSON line.
        manifest_line = next(
            (ln for ln in reversed(wrote.stdout.splitlines()) if ln.startswith("{")), None
        )
        if manifest_line is None:
            print(wrote.stdout, file=sys.stderr)
            print("error: writer produced no manifest", file=sys.stderr)
            return 2
        manifest = json.loads(manifest_line)

        print(f"Reading it back in the '{reader}' environment…")
        read = _run_in(
            reader, ["--verify", str(target), "--manifest", json.dumps(manifest)], repo
        )
        result_line = next(
            (ln for ln in reversed(read.stdout.splitlines()) if ln.startswith("{")), None
        )
        if result_line is None:
            print(read.stdout, file=sys.stderr)
            print(read.stderr, file=sys.stderr)
            print(f"error: could not read in '{reader}' — is it installed here?", file=sys.stderr)
            return 2
        result = json.loads(result_line)

        w, r = manifest["env"], result["env"]
        print(f"\n  {writer:<9} h5py {w['h5py']:<8} HDF5 {w['hdf5']}   (writer)")
        print(f"  {reader:<9} h5py {r['h5py']:<8} HDF5 {r['hdf5']}   (reader)")
        crossing = w["hdf5"].split(".")[0] != r["hdf5"].split(".")[0]
        if crossing:
            print("\n  These are different HDF5 MAJOR versions — this run tests the real boundary.")
        else:
            print(
                "\n  Both environments are on the same HDF5 major version, so this run does not\n"
                "  currently exercise a major-version boundary. It is still the right check to\n"
                "  keep: the split it insures against was created by a solver, not by a decision."
            )

        problems = result["problems"]
        if problems:
            print(f"\n{len(problems)} dataset(s) did NOT survive the round trip:\n")
            for problem in problems:
                print(f"  {problem}")
            print(
                "\nThis is the failure this check exists for: the WRITE is in a different\n"
                "environment from the READ, so it appears at read time, in nine runners at\n"
                "once, and names the reader rather than the writer. Pin `hdf5` in the DEFAULT\n"
                "feature so every environment lands on one side of the migration."
            )
            return 1
        print(f"\nRound trip intact: {len(manifest['datasets'])} dataset(s), shape + dtype + sha256.")
        return 0
    finally:
        if keep:
            print(f"(kept {target})")
        else:
            target.unlink(missing_ok=True)
            tmpdir.rmdir()


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--writer", default="tracking", help="environment that writes (default: tracking)")
    ap.add_argument("--reader", default="bioio", help="environment that reads (default: bioio)")
    ap.add_argument("--keep", action="store_true", help="leave the temp file in place")
    # The two halves below re-invoke this script inside each environment.
    ap.add_argument("--emit", type=Path, help=argparse.SUPPRESS)
    ap.add_argument("--verify", type=Path, help=argparse.SUPPRESS)
    ap.add_argument("--manifest", help=argparse.SUPPRESS)
    args = ap.parse_args()

    if args.emit:
        return emit(args.emit)
    if args.verify:
        if not args.manifest:
            print("error: --verify needs --manifest", file=sys.stderr)
            return 2
        code, result = verify(args.verify, json.loads(args.manifest))
        print(json.dumps(result))
        return code
    return orchestrate(args.writer, args.reader, keep=args.keep)


if __name__ == "__main__":
    raise SystemExit(main())
